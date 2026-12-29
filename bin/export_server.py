"""The tools of a branch call whose agent has none of its own (docs/design/runtime-antigravity.md A2): a tool server (MCP)
made for one export, on one unix socket, living in the adapter's process outside the agent's wall.

  with ExportServer(export, sock) as s:   s.tools → the names offered; s.done → how many calls went well, by name
  run_line(export, line, limit_s, check)  one shell line in the export under policy.command_profile, as the server's
                                          run_command and the runtime's run_command port both run it → run_exec's answer
  profile_key(export)                     a digest of what run_line runs under, the same for two exports of one commit

The export is the one the platform made and marked: the caller has checked the mark (hubconf.is_delegate_copy). Files are
read and written by bin/run_files.py, a call at a time, no link followed; .git* is never written there, and a command writes
one only by moving in a folder that holds it from its temp folder (what the call's result is read back by refuses those: D3).
Closing the server ends the command under way, with every process of it that was seen.
"""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import selectors
import socket
import subprocess
import sys
import threading
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import hubconf  # noqa: E402
import i18n  # noqa: E402
import isolation  # noqa: E402
import policy  # noqa: E402
import proc_tree  # noqa: E402
import run_tools  # noqa: E402

_ = i18n.domain(__file__)

LINE_MAX = 16 << 20   # one message: a whole file of run_files.FILE_MAX, escaped
AT_ONCE = 16          # calls under way
CONNS = 4             # connections open: the agent makes one
COMMAND_S = 3600      # a command, when the server has no deadline
PROTOCOL = "2025-06-18"
COMMAND_TOOL = {"name": "run_command", "description": (
    "Run one shell line (sh) in the project's folder and get its output and exit code: tests, linters, generators, anything "
    "that reads or changes the project. It has no network, 127.0.0.1 included, and there is no git. A temporary folder is in "
    "$TMPDIR. One runs at a time, and what it leaves in the background ends with it."),
    "inputSchema": {"type": "object", "required": ["command"], "properties": {"command": {"type": "string"}}}}
TOOLS = [*run_tools.TOOLS, *run_tools.EDIT_TOOLS, COMMAND_TOOL]


class Stopped(Exception):
    """The server is closing, or the caller took the call back."""


class Files(run_tools.Files):
    """run_tools.Files for an export: no project's folder and no job's rules. Everything in it is the commit's, so it is
    read whole; what is written is held to D2's one deny."""

    def __init__(self, export):   # noqa: super's takes a registered project's folder
        self.project, self.folder, self.sandboxed = None, os.path.realpath(export), False
        self.refused = {"paths": [], "names": [".git"]}
        self.writes = ["**"]
        self.write = {"patterns": self.writes, "notes_only": False, "paths": [], "names": [".git*"]}


def _profile(export) -> tuple[str, str, dict]:
    """(suffix, text, environment) of a command in this export. OSError where this machine can't confine it."""
    export = pathlib.Path(os.path.realpath(export))
    spec = policy.command_profile(export, export.parent / hubconf.DELEGATE_TMP)
    suffix, text = isolation.test_render(spec)
    return suffix, text, isolation.test_env(spec)


def run_line(export, line: str, limit_s: float, check=None, env: dict | None = None) -> dict:
    """{"code", "text", "ended": "time" | None} or {"error"}: run_exec's answer. check: called while waiting; what it
    raises ends the command and goes on up. OSError when it can't be confined here."""
    export = pathlib.Path(os.path.realpath(export))
    suffix, text, own = _profile(export)
    prof = export.parent / f"profile-command{suffix}"   # beside the export and its temp folder, where no command writes
    hubconf.write_atomic(prof, text)
    py, script = hubconf.launch(hubconf.ROOT / "bin" / "run_exec.py")
    req = {"argv": isolation.test_argv(prof, ["/bin/sh", "-c", line]), "cwd": str(export), "env": {**own, **(env or {})},
           "limit_s": limit_s}
    # a session of its own, as run_tools.Commands': the command ends when this process closes its side, killed or not
    p = subprocess.Popen([py, "-I", "-B", script], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                         env={"PATH": os.defpath}, cwd="/", start_new_session=True)
    out, seen = b"", proc_tree.Seen(p.pid)
    try:
        p.stdin.write(json.dumps(req).encode() + b"\n")
        p.stdin.flush()
        with selectors.DefaultSelector() as sel:
            sel.register(p.stdout, selectors.EVENT_READ)
            while True:
                if check is not None:
                    check()
                seen.look()
                if sel.select(0.2):
                    if not (chunk := os.read(p.stdout.fileno(), 1 << 16)):
                        break
                    out += chunk
    except BrokenPipeError:
        pass
    finally:
        seen.look(now=True)
        try:
            p.stdin.close()
        except OSError:
            pass
        p.stdout.close()
        p.wait()
        seen.kill()
    try:
        return json.loads(out)
    except ValueError:
        return {"error": _("the command's runner ended without an answer")}


def profile_key(export) -> str:
    export = pathlib.Path(os.path.realpath(export))
    _suffix, text, env = _profile(export)
    # the run folder's own random word (hubconf.delegate_copy), which a pattern made of the path holds as it is
    said = json.dumps([text, sorted(env.items())]).replace(export.parent.name.rpartition("-")[2], "<run>")
    code = [(hubconf.ROOT / "bin" / f).read_bytes() for f in ("export_server.py", "run_exec.py")]
    return hashlib.sha256(b"\0".join([said.encode(), *code])).hexdigest()


class ExportServer:
    """One connection after another is served; a call runs in a thread of its own, commands one at a time."""

    def __init__(self, export, sock, deadline: float | None = None):
        self.export, self.sock, self.deadline = os.path.realpath(export), str(sock), deadline
        self.files, self.tools, self.done = Files(export), tuple(t["name"] for t in TOOLS), {}
        self._stop, self._one, self._lock = threading.Event(), threading.Lock(), threading.Lock()
        self._room, self._busy, self._conns = threading.BoundedSemaphore(AT_ONCE), set(), set()

    def __enter__(self) -> "ExportServer":
        folder, name = os.path.split(self.sock)
        here = os.open(".", os.O_RDONLY | os.O_CLOEXEC)
        self._s = socket.socket(socket.AF_UNIX)
        try:
            os.chdir(folder)   # as stdio_relay: only the name has to fit
            self._s.bind(name)
            os.chmod(name, 0o600)
        finally:
            os.fchdir(here)
            os.close(here)
        self._s.listen(4)
        threading.Thread(target=self._accept, daemon=True).start()
        return self

    def __exit__(self, *_a) -> None:
        """Returns once no call is under way: nothing of the server writes the export after it."""
        self._stop.set()
        with self._lock:
            conns, busy = [self._s, *self._conns], list(self._busy)
        for c in conns:
            try:
                c.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            c.close()
        for t in busy:
            t.join()

    def _accept(self) -> None:
        while not self._stop.is_set():
            try:
                c, _addr = self._s.accept()
            except OSError:
                return
            with self._lock:   # a closing server has either seen it here or refuses it
                full = self._stop.is_set() or len(self._conns) >= CONNS
                if not full:
                    self._conns.add(c)
            if full:
                c.close()
                continue
            threading.Thread(target=self._serve, args=(c,), daemon=True).start()

    def _serve(self, c) -> None:
        out, taken_back = threading.Lock(), {}

        def say(doc: dict) -> None:
            with out:
                try:
                    c.sendall(json.dumps({"jsonrpc": "2.0", **doc}).encode() + b"\n")
                except OSError:
                    pass

        def one(mid, name, args, gone) -> None:
            try:
                ok, text = self.call(name, args, gone)
                if ok:
                    self.done[name] = self.done.get(name, 0) + 1
                say({"id": mid, "result": {"content": [{"type": "text", "text": text}], "isError": not ok}})
            except Stopped:
                pass
            except Exception as e:   # said by its kind: the run goes on
                say({"id": mid, "error": {"code": -32603, "message": type(e).__name__}})
            finally:
                taken_back.pop(mid, None)
                self._room.release()
                with self._lock:
                    self._busy.discard(threading.current_thread())
        try:
            with c.makefile("rb") as f:
                while (line := f.readline(LINE_MAX + 1)):
                    if len(line) > LINE_MAX:
                        break
                    try:
                        m = json.loads(line)
                    except ValueError:
                        say({"id": None, "error": {"code": -32700, "message": "not JSON"}})
                        continue
                    if not isinstance(m, dict):
                        continue
                    mid, method, params = m.get("id"), m.get("method"), m.get("params")
                    params = params if isinstance(params, dict) else {}
                    if method == "notifications/cancelled":
                        if isinstance(params.get("requestId"), (str, int)) and (e := taken_back.get(params["requestId"])):
                            e.set()
                    elif not isinstance(mid, (str, int)):
                        continue
                    elif method == "initialize":
                        v = params.get("protocolVersion")
                        say({"id": mid, "result": {"protocolVersion": v if isinstance(v, str) else PROTOCOL,
                                                   "capabilities": {"tools": {}}, "serverInfo": {"name": "project", "version": "1"}}})
                    elif method == "ping":
                        say({"id": mid, "result": {}})
                    elif method == "tools/list":
                        say({"id": mid, "result": {"tools": TOOLS}})
                    elif method == "tools/call":
                        args = params.get("arguments")
                        if not self._room.acquire(blocking=False):   # answered, never waited for: a take-back must still be read
                            say({"id": mid, "result": {"content": [{"type": "text", "text": _("too many calls at once; wait for one to end")}],
                                                       "isError": True}})
                            continue
                        gone = taken_back[mid] = threading.Event()
                        t = threading.Thread(target=one, args=(mid, params.get("name"), args if isinstance(args, dict) else {}, gone),
                                             daemon=True)
                        with self._lock:
                            if self._stop.is_set():
                                return
                            self._busy.add(t)
                            t.start()   # under the lock: a closing server joins only threads that began
                    else:
                        say({"id": mid, "error": {"code": -32601, "message": "no such method"}})
        except (OSError, ValueError):   # closed under it
            pass
        finally:
            for e in list(taken_back.values()):   # the agent is gone: nobody waits for what it asked
                e.set()
            with self._lock:
                self._conns.discard(c)
            c.close()

    def call(self, name, args: dict, gone: threading.Event | None = None) -> tuple[bool, str]:
        def check() -> None:
            if self._stop.is_set() or gone is not None and gone.is_set():
                raise Stopped
        if name not in self.tools:
            return False, _("there is no such tool; there are {tools}", tools=", ".join(self.tools))
        if name != COMMAND_TOOL["name"]:
            return self.files.call(name, args, check)
        line = args.get("command")
        if not isinstance(line, str) or not line.strip() or "\0" in line:
            return False, _("command is one shell line")
        while not self._one.acquire(timeout=0.2):
            check()
        try:
            check()
            limit = COMMAND_S if self.deadline is None else max(1.0, self.deadline - time.monotonic())
            try:
                got = run_line(self.export, line, limit, check)
            except OSError as e:
                return False, _("the command could not start: {error}", error=e.strerror or e)
        finally:
            self._one.release()
        if "error" in got:
            return False, _("the command could not start: {error}", error=got["error"])
        if got["ended"] == "time":
            return False, got["text"] + "\n" + _("[stopped: this run's time is up]")
        return got["code"] == 0, got["text"] + ("" if got["text"].endswith("\n") or not got["text"] else "\n") \
            + _("[exit code {code}]", code=got["code"])
