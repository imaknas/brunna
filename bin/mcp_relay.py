"""A service's MCP server as a child of `brunna mcp` (docs/design/service-ecosystem.md, step 3, "Relaying").

The child runs in a process group of its own (killed with stop(), and when `brunna mcp` exits: its stdin closes and
an MCP server ends on that); its stdout is read on a thread (a line that isn't JSON is skipped, one over MAX_LINE kills
it); its stderr is drained to a capped log. Requests to it carry this server's own ids, and several may be out at once:
each answer goes to the request that waits for its id (a client's parallel tool calls run in parallel). A request it
makes to the client (sampling, elicitation, roots) is answered with an error; its notifications are dropped.
Standard library only.

Both eras of MCP (docs/design/service-ecosystem.md, step 13a). handshake() first probes with server/discover (the
child's first request, so its wait is the child's start: up to the caller's timeout, START_S):
  - a DiscoverResult (supportedVersions and capabilities) naming a modern version brunna speaks: modern. Every request
    then carries the per-request _meta (protocol version, client info, empty client capabilities), its capabilities are
    kept on the child (caps), and tools/list is asked with no initialize;
  - -32022 (the child speaks only versions brunna doesn't): reported as such, never a fallback;
  - any other error, or an answer that isn't a DiscoverResult: legacy, initialize on the same connection;
  - the child exits on the probe: started again and served legacy;
  - no answer by the timeout: started again and served legacy, never sent initialize on the connection that read the
    probe (a slow child may have fixed its era by it).
The verdict is kept in era_file (set by the caller: one file per service and version, written then renamed; one that
can't be read is no entry), except a silence, which is probed again at the next start. A cached era skips the probe;
when its first request fails the entry is dropped and the child started again and probed.
"""
from __future__ import annotations

import json
import os
import pathlib
import queue
import signal
import subprocess
import threading
import time

MAX_LINE = 4 << 20
MAX_TOOLS = 200
LOG_MAX = 1 << 20
PROTOCOL = "2025-06-18"          # the legacy era's version, asked at initialize
MODERN = ("2026-07-28",)         # the modern era's versions brunna speaks, oldest first
M_VERSION = "io.modelcontextprotocol/protocolVersion"
M_INFO = "io.modelcontextprotocol/clientInfo"
M_CAPS = "io.modelcontextprotocol/clientCapabilities"
UNSUPPORTED_VERSION = -32022
TASKS = "io.modelcontextprotocol/tasks"   # the tasks extension (step 13b): declared on a call that may become a task
AFTER_PROBE_S = 2.0   # what is left of the timeout after a late probe answer, at least, for the tool list
DRAIN = "notifications/brunna/drain"   # its name and v1 are part of the service contract (docs/service-authors.md)


class ChildError(Exception):
    """code and data: the child's JSON-RPC error as it came (None when the child gave none)."""

    def __init__(self, message: str, code=None, data=None):
        super().__init__(message)
        self.code, self.data = code, data


class NoAnswer(ChildError):
    """No answer within the time given."""


class Stopped(ChildError):
    """Its server has stopped (or its stdin can't be written)."""


class Cancelled(ChildError):
    """The caller stopped waiting (its call was cancelled; the child was told)."""


class Draining(ChildError):
    """The child is draining (a newer version took its place): the call goes to the one that took it."""


class Child:
    def __init__(self, name: str, argv: list[str], cwd: pathlib.Path, env: dict[str, str], log: pathlib.Path):
        self.name, self.argv, self.cwd, self.env, self.log = name, argv, cwd, env, log
        self.p: subprocess.Popen | None = None
        self.lock = threading.Lock()   # ids, the waiting requests and eof together; writes to its stdin
        self.write_lock = threading.Lock()
        self.waiting: dict[str, queue.Queue] = {}
        self.draining = False   # set by drain(): no request is sent after it, and the notice follows every one before
        self.order = threading.Lock()   # requests and the drain notice, sent one at a time in order (never the reader's
                                        # lock: holding that through a blocked write would stall the reader)
        self.next_id = 0
        self.tools: list[dict] = []
        self.eof = False
        self.too_many = False   # it listed more than MAX_TOOLS (the rest not served)
        self.gen = 0            # which start this is: a reader of an earlier process never marks this one stopped
        self.era = None         # "modern" or "legacy", once handshake() has settled it
        self.protocol = None    # the version its requests are at
        self.caps: dict = {}    # a modern child's capabilities, from its DiscoverResult
        self.how = None         # how the era was found: probed, cached, exited, silent
        self.probe_s = None     # how long the probe's answer took (None: not probed)
        self.era_file: pathlib.Path | None = None
        self.used = time.monotonic()   # when a request to it last began or ended

    def idle_s(self) -> float:
        """How long nothing has been asked of it; 0 while a request waits."""
        with self.lock:
            return 0.0 if self.waiting else time.monotonic() - self.used

    # ---------- process ----------
    def start(self) -> None:
        p = subprocess.Popen(self.argv, cwd=str(self.cwd), env=self.env, stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
        with self.lock:
            self.gen += 1
            self.p, self.eof = p, False
            gen = self.gen
        threading.Thread(target=self._read_out, args=(p, gen), daemon=True).start()
        threading.Thread(target=self._drain_err, args=(p,), daemon=True).start()

    def alive(self) -> bool:
        return self.p is not None and self.p.poll() is None and not self.eof

    def stop(self, wait: float = 5) -> None:
        """Its process group killed, waited for up to wait seconds (0: not waited for: the session's end, which has
        half a second in all)."""
        if self.p is None:
            return
        try:
            os.killpg(self.p.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            self.p.wait(timeout=wait)
        except subprocess.TimeoutExpired:
            pass

    def _read_out(self, p: subprocess.Popen, gen: int) -> None:
        stream = p.stdout
        while True:
            line = stream.readline(MAX_LINE + 1)
            if not line or len(line) > MAX_LINE:
                if line and gen == self.gen:
                    self.stop()
                with self.lock:
                    if gen != self.gen:   # an earlier process of this child (started again since): nothing of now's
                        return
                    self.eof = True
                    for q in self.waiting.values():
                        q.put(None)
                return
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if not isinstance(msg, dict):
                continue
            if "method" in msg:   # its own request to the client, or a notification
                if msg.get("id") is not None:
                    try:
                        self._send({"jsonrpc": "2.0", "id": msg["id"],
                                    "error": {"code": -32601, "message": "not supported through brunna"}})
                    except ChildError:
                        pass
                continue
            with self.lock:
                q = self.waiting.get(msg.get("id")) if isinstance(msg.get("id"), str) else None
            if q is not None:
                q.put(msg)

    def _drain_err(self, p: subprocess.Popen) -> None:
        self.log.parent.mkdir(parents=True, exist_ok=True)
        stream = p.stderr
        while (chunk := stream.read1(65536) if hasattr(stream, "read1") else stream.read(65536)):
            try:
                if self.log.exists() and self.log.stat().st_size > LOG_MAX:
                    os.replace(self.log, self.log.with_suffix(self.log.suffix + ".1"))
                with open(self.log, "ab") as fh:
                    fh.write(chunk)
            except OSError:
                pass

    # ---------- messages ----------
    def _send(self, msg: dict) -> None:
        try:
            with self.write_lock:
                self.p.stdin.write((json.dumps(msg, ensure_ascii=False) + "\n").encode())
                self.p.stdin.flush()
        except (OSError, ValueError) as e:
            raise Stopped(f"{self.name}: its server has stopped ({e})") from None

    def request(self, method: str, params: dict, timeout: float, while_waiting=None, tasks: bool = False,
                abort=None) -> dict:
        """Send a request; its result, or ChildError. while_waiting(child, our_id) is called once it is sent (the
        caller records where a cancel goes). A modern child's request carries the _meta; with tasks, its client
        capabilities declare the tasks extension (a call that may become a task, tasks/get, tasks/cancel). abort (an
        Event): set, the wait ends with Cancelled (a held call cancelled: the child was told; nothing waits for it)."""
        q: queue.Queue = queue.Queue()
        if self.era == "modern":
            params = {**params, "_meta": {**(params.get("_meta") or {}), **self.meta(tasks)}}
        with self.order:   # drain() takes it too: the drain notice never overtakes a request
            if self.draining:
                raise Draining(f"{self.name}: draining")
            with self.lock:
                if self.eof:
                    raise Stopped(f"{self.name}: its server has stopped")
                self.next_id += 1
                rid = f"brunna-{self.next_id}"
                self.waiting[rid] = q
                self.used = time.monotonic()
            try:
                self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
            except ChildError:
                with self.lock:
                    self.waiting.pop(rid, None)
                raise
        try:
            end = time.monotonic() + timeout
            if while_waiting:
                while_waiting(self, rid)
            while True:
                left = end - time.monotonic()
                if abort is not None and abort.is_set():
                    raise Cancelled(f"{self.name}: {method} cancelled")
                if left <= 0:
                    raise NoAnswer(f"{self.name}: no answer to {method} in {int(timeout)} s")
                try:
                    msg = q.get(timeout=min(0.2, left))
                except queue.Empty:
                    continue
                if msg is None:
                    raise Stopped(f"{self.name}: its server has stopped")
                if "error" in msg:
                    err = msg["error"] if isinstance(msg["error"], dict) else {}
                    code = err.get("code") if isinstance(err.get("code"), int) else None
                    raise ChildError(f"{self.name}: {err.get('message') or 'error'}", code, err.get("data"))
                return msg.get("result") if isinstance(msg.get("result"), dict) else {}
        finally:
            with self.lock:
                self.waiting.pop(rid, None)
                self.used = time.monotonic()

    def drain(self) -> None:
        """No more requests to it; then notifications/brunna/drain (v1): it finishes what it holds and exits."""
        with self.order:
            self.draining = True
            try:
                self._send({"jsonrpc": "2.0", "method": DRAIN, "params": {"v": 1}})
            except ChildError:
                pass

    def notify(self, method: str, params: dict) -> None:
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    def cancel(self, rid: str, reason: str = "") -> None:
        try:
            self.notify("notifications/cancelled", {"requestId": rid, "reason": reason})
        except ChildError:
            pass

    # ---------- MCP ----------
    def meta(self, tasks: bool = False) -> dict:
        """The per-request _meta of the modern era: brunna declares no client capability to a service but the tasks
        extension, on the requests that may make or touch a task."""
        return {M_VERSION: self.protocol or MODERN[-1], M_INFO: {"name": "brunna", "version": "1"},
                M_CAPS: {"extensions": {TASKS: {}}} if tasks else {}}

    def serves_tasks(self) -> bool:
        """Whether a call to it may become a task: a modern child declaring the extension, whose version drains (r3
        item 12: a task outlives a swap only on a service that drains; checked here, at run time)."""
        ext = self.caps.get("extensions") if isinstance(self.caps, dict) else None
        return self.era == "modern" and isinstance(ext, dict) and TASKS in ext and bool(getattr(self, "drains", False))

    def handshake(self, timeout: float) -> None:
        """The child's era settled (cached, or probed), then every page of tools/list, within timeout; a child that
        stays silent on the probe is started again and given timeout once more."""
        era = read_era(self.era_file)
        if era is not None and era.get("era") == "modern" and era.get("protocol") not in MODERN:
            era = None   # a -32022 kept, or a version brunna no longer speaks: probed again, on this same start
        if era is not None:
            try:
                self._bring_up(era, timeout)
                self.how = "cached"
                return
            except ChildError:   # its version's server changed (a project's own, run from its tree): probed again
                drop_era(self.era_file)
                self.stop()
                self.start()
        self._probe(timeout)

    def _probe(self, timeout: float) -> None:
        start = time.monotonic()
        self.era, self.how = None, "probed"
        try:
            res = self.request("server/discover", {"_meta": self.meta()}, timeout)
        except NoAnswer:   # never initialize on this connection; its silence isn't kept
            self.probe_s = None
            self.how = "silent"
            self.stop()
            self.start()
            self._bring_up({"era": "legacy"}, timeout)
            return
        except Stopped:   # it exits on a request it doesn't know: that is its version's answer, kept only once the
            # legacy start has worked (a crash at start that had nothing to do with the probe isn't taken for one)
            self.probe_s = time.monotonic() - start
            self.how = "exited"
            self.stop()
            self.start()
            self._bring_up({"era": "legacy"}, timeout)
            write_era(self.era_file, {"era": "legacy"})
            return
        except ChildError as e:
            self.probe_s = time.monotonic() - start
            if e.code == UNSUPPORTED_VERSION:
                supported = (e.data or {}).get("supported") if isinstance(e.data, dict) else None
                write_era(self.era_file, {"era": "modern", "supported": supported})
                raise ChildError(f"{self.name}: its server speaks only {supported or 'other versions'}, none of "
                                 f"{', '.join(MODERN)} (-32022)", e.code, e.data) from None
            era = {"era": "legacy"}
        else:
            self.probe_s = time.monotonic() - start
            era = discovered(res)
            if era is None:   # modern, but at no version brunna speaks: reported, never initialize after it
                raise ChildError(f"{self.name}: its server speaks only {res.get('supportedVersions')}, none of "
                                 f"{', '.join(MODERN)}")
        write_era(self.era_file, era)
        self._bring_up(era, max(AFTER_PROBE_S, start + timeout - time.monotonic()))

    def _bring_up(self, era: dict, timeout: float) -> None:
        end = time.monotonic() + timeout
        if era.get("era") == "modern":
            if era.get("protocol") not in MODERN:   # a -32022 kept, or a version brunna no longer speaks
                raise ChildError(f"{self.name}: its era as kept names no version brunna speaks")
            self.era, self.protocol = "modern", era["protocol"]
            self.caps = era.get("caps") if isinstance(era.get("caps"), dict) else {}
        else:
            self.era, self.protocol, self.caps = "legacy", PROTOCOL, {}
            self.request("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                        "clientInfo": {"name": "brunna", "version": "1"}}, timeout)
            self.notify("notifications/initialized", {})
        tools, cursor = [], None
        for _page in range(50):
            res = self.request("tools/list", {"cursor": cursor} if cursor else {}, max(0.1, end - time.monotonic()))
            tools += [t for t in res.get("tools") or [] if isinstance(t, dict) and isinstance(t.get("name"), str)]
            if len(tools) > MAX_TOOLS:
                tools = tools[:MAX_TOOLS]
                self.too_many = True
                break
            cursor = res.get("nextCursor")
            if not cursor:
                break
        self.tools = tools


def discovered(res: dict) -> dict | None:
    """A probe's answer as an era: modern for a DiscoverResult naming a version brunna speaks; None for one naming
    none (a modern server brunna can't speak to: no fallback, as for -32022); legacy for anything that isn't a
    DiscoverResult (an empty {} included: brunna mcp itself answered that before 13a)."""
    vs = res.get("supportedVersions")
    if isinstance(vs, list) and isinstance(res.get("capabilities"), dict):
        mutual = [v for v in MODERN if v in vs]
        if mutual:
            return {"era": "modern", "protocol": mutual[-1], "caps": res["capabilities"]}
        return None
    return {"era": "legacy"}


def read_era(path: pathlib.Path | None) -> dict | None:
    if path is None:
        return None
    try:
        got = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return got if isinstance(got, dict) and got.get("era") in ("modern", "legacy") else None


def write_era(path: pathlib.Path | None, era: dict) -> None:
    if path is None:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}")
        tmp.write_text(json.dumps(era))
        os.replace(tmp, path)
    except OSError:   # not kept: the next start probes again
        pass


def drop_era(path: pathlib.Path | None) -> None:
    if path is not None:
        try:
            path.unlink()
        except OSError:
            pass
