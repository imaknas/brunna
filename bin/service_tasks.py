"""Long service calls as MCP tasks (docs/design/service-ecosystem.md, step 13b): `brunna mcp`'s own task table.

`brunna mcp` is a task host toward its client and a task client toward each service. The table is this process's own,
in memory (r4: a service's tasks end with their session): brunna's task id -> the service, the tool, the service's task
id or the call brunna holds itself, status, times, and the result once it is filtered as a call's is.

Ids: brunna-<marker>-<128 random bits>, the marker a short hash of the project's name (never the name). An id with this
project's marker that this process doesn't hold (a brunna mcp before a reconnect made it) answers a failed task, as an
evicted or expired one does (12-03: Claude Code polls an id answered -32602 until its session ends); an id without
the marker is unknown (-32602).

Two kinds of task:
  - a service's own (it declares the extension, and drain, and serves the call as a task): brunna declares tasks on
    every call to it while TASK_OPEN has room, and polls each open one itself, one poller per service, at the
    service's pollIntervalMs (at least POLL_MIN_S), on the service's current child (a swap's new one; a dead one is
    started again, at most RESTARTS times in TASK_MAX_S). The poller ends it: completed (its result filtered), failed
    (the service's error as it came), cancelled; an input_required is cancelled at the service and ends completed with
    a tool error; a -32602 for it ends it lost_on_restart, a -32601 no_tasks_in_new_version; past its ttlMs or
    TASK_MAX_S it is cancelled at the service and ends time_limit.
  - a held one: a call to a service without tasks that took a TASK_SLOTS slot at its start and is still running at
    TASK_AFTER_S. Its call goes on, to TASK_MAX_S, on the thread that made it, which ends the task.
Admission is decided at the call's start (r4): a placeholder counted against TASK_OPEN (and TASK_SLOTS for a held
call) at once, dropped if the call is answered inline. A finished task is kept TASK_KEEP_S after it ended (its ttlMs
extended to cover that), the oldest evicted past TASK_KEEP_MB.

Every task ends in one call record (service_index.record_call, with ended), written by whatever ended it, once;
stop() writes "session" for the open ones first, then sends tasks/cancel for the service's without waiting past
STOP_GRACE_S (12-03).
"""
from __future__ import annotations

import collections
import datetime
import hashlib
import json
import pathlib
import secrets
import sys
import threading
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import i18n  # noqa: E402

_ = i18n.domain(__file__)

EXT = "io.modelcontextprotocol/tasks"
TASK_AFTER_S = 290.0     # the owner's rule (12-03): the shortest client call timeout measured (Codex's 300 s) less 10 s
TASK_WAIT_S = 290.0      # task_result's wait: under every measured client's call timeout, as TASK_AFTER_S
TASK_MAX_S = 7200.0      # as DRAIN_S: how long a task may run
TASK_SLOTS = 8           # held calls at once (each also holds a SERVICE_CALLS slot)
TASK_OPEN = 32           # open tasks at once, both kinds, placeholders included
TASK_KEEP_S = 3600.0     # a finished task's result kept this long after it ended
TASK_KEEP_MB = 64        # finished results kept, at most; the oldest evicted past it
TASK_WAITS = 8           # task_result calls waiting at once
POLL_MIN_S = 2.0
POLL_S = 5.0             # the pollIntervalMs brunna gives for its own tasks, and a service's when it gives none
ASK_S = 30.0             # one tasks/get or tasks/cancel to a service
STOP_GRACE_S = 0.3       # stop(): how long the cancels' sending may take (12-03)
RESTARTS = 3             # a dead child started again for its tasks at most this often in TASK_MAX_S
GONE_KEEP = 4096         # ids of tasks dropped (expired), remembered so they answer "expired"
INTERNAL = -32603
MISSING_CAPABILITY = -32021
INVALID_PARAMS = -32602


def marker(project: str) -> str:
    return hashlib.sha256(f"brunna-tasks:{project}".encode()).hexdigest()[:8]


def iso(t: float) -> str:
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def failure(reason: str, message: str) -> dict:
    """brunna's own ending of a task, as failed must carry: a JSON-RPC error with a stable reason."""
    return {"code": INTERNAL, "message": message, "data": {"reason": reason}}


def tool_error(text: str) -> dict:
    return {"content": [{"type": "text", "text": text}], "isError": True}


class Unknown(Exception):
    """A task id this project never made (-32602)."""


class Reservation:
    """A call's place against TASK_OPEN (and TASK_SLOTS for a held one), taken at its start."""

    def __init__(self, tasks: "Tasks", held: bool):
        self.tasks, self.held = tasks, held
        self.open, self.slot = True, held

    def drop_open(self) -> None:
        with self.tasks.lock:
            if self.open:
                self.open = False
                self.tasks.open_n -= 1

    def drop_slot(self) -> None:
        with self.tasks.lock:
            if self.slot:
                self.slot = False
                self.tasks.slots_n -= 1

    def drop(self) -> None:
        self.drop_open()
        self.drop_slot()


class Task:
    def __init__(self, tid: str, service: str, tool: str, kind: str, res: Reservation, start: float):
        self.id, self.service, self.tool, self.kind, self.res = tid, service, tool, kind, res
        self.start = start                    # monotonic: the call's start
        self.created = self.updated = time.time() - (time.monotonic() - start)
        self.status = "working"
        self.remote = None                    # the service's task id (a service's task)
        self.version = None                   # the child's version it was made on
        self.ttl_ms: int | None = int(TASK_MAX_S * 1000)
        self.poll_ms = int(POLL_S * 1000)
        self.message: str | None = None
        self.result: dict | None = None
        self.error: dict | None = None
        self.ended_at: float | None = None    # monotonic
        self.size = 0
        self.written = False                  # its call record
        self.done = threading.Event()
        self.next_poll = 0.0
        self.out = None                       # a held call: (child, our id there), for a cancel
        self.promoted = False                 # a held call: answered as a task (else answered inline)
        self.abort = threading.Event()        # a held call: set when it is cancelled (its wait ends, its slots freed)
        self.inline = None                    # a held call that ended before TASK_AFTER_S: (result, error text)

    def cap_s(self) -> float:
        ttl = self.ttl_ms / 1000 if isinstance(self.ttl_ms, int) and self.ttl_ms > 0 else TASK_MAX_S
        return min(ttl, TASK_MAX_S)


class Tasks:
    def __init__(self, project: str | None, services):
        self.project, self.services = project, services
        self.marker = marker(project or "")
        self.lock = threading.Lock()
        self.tasks: dict[str, Task] = {}
        self.gone: collections.OrderedDict[str, str] = collections.OrderedDict()   # id -> why it is no longer held
        self.open_n = 0
        self.slots_n = 0
        self.pollers: dict[str, threading.Thread] = {}
        self.restarts: dict[str, list[float]] = {}
        self.waits = threading.BoundedSemaphore(TASK_WAITS)
        self.on_change = None                 # set by brunna mcp: notifications/tasks for a task whose status changed
        self.record = None                    # (service, tool, seconds, ok, ended): set by Services
        self.stopped = False

    # ---------- admission ----------
    def reserve(self, held: bool) -> Reservation | None:
        """A place for a call that may become a task, or None: no room (it runs inline, as before 13b)."""
        with self.lock:
            if self.stopped or self.open_n >= TASK_OPEN or (held and self.slots_n >= TASK_SLOTS):
                return None
            self.open_n += 1
            if held:
                self.slots_n += 1
            return Reservation(self, held)

    def new_id(self) -> str:
        return f"brunna-{self.marker}-{secrets.token_hex(16)}"

    def adopt(self, res: Reservation, service: str, tool: str, child, created: dict, start: float) -> Task | None:
        """A service's CreateTaskResult, made brunna's task (in the table before the client is answered); None when
        it names no task."""
        remote = created.get("taskId")
        if not isinstance(remote, str) or not remote:
            return None
        t = Task(self.new_id(), service, tool, "service", res, start)
        t.remote, t.version = remote, getattr(child, "version", None)
        self._take(t, created)
        with self.lock:
            stopped = self.stopped
            if not stopped:
                self.tasks[t.id] = t
                t.next_poll = time.monotonic() + t.poll_ms / 1000
        if stopped:   # made after stop() took its snapshot: its record and cancel now, as stop() does
            self._write(t, "session")
            threading.Thread(target=self._cancel_remote, args=(t, STOP_GRACE_S), daemon=True).start()
            return t
        self._ensure_poller(service)
        return t

    def held(self, res: Reservation, service: str, tool: str, start: float) -> Task:
        """A held call's task, in the table only once promoted (answered as a task at TASK_AFTER_S)."""
        return Task(self.new_id(), service, tool, "held", res, start)

    def promote(self, t: Task) -> bool:
        """Whether the held call became a task (False: it ended first and is answered inline)."""
        with self.lock:
            if t.done.is_set() or self.stopped:
                return False
            t.promoted = True
            self.tasks[t.id] = t
            return True

    def held_ended(self, t: Task, result: dict | None, why: str | None, reason: str | None = None) -> None:
        """The held call's thread is done: its task ended, or, not yet promoted, its answer kept for the caller."""
        with self.lock:
            promoted = t.promoted
            if not promoted:
                t.inline = (result, why)
                t.done.set()
        t.res.drop_slot()
        if not promoted:
            return
        if result is not None:
            self.end(t, "completed", result=result)
        else:
            self.end(t, "failed", error=failure(reason or "server_stopped", why or _("the call failed")))

    def _take(self, t: Task, got: dict) -> None:
        """What a service says of its task: its ttl (capped at TASK_MAX_S), its poll interval, its status message."""
        ttl = got.get("ttlMs")
        if isinstance(ttl, int) and not isinstance(ttl, bool) and ttl > 0:
            t.ttl_ms = min(ttl, int(TASK_MAX_S * 1000))
        poll = got.get("pollIntervalMs")
        if isinstance(poll, int) and not isinstance(poll, bool) and poll > 0:
            t.poll_ms = max(int(POLL_MIN_S * 1000), poll)
        msg = got.get("statusMessage")
        if isinstance(msg, str) and msg:
            t.message = _("(from the service {service}) {message}", service=t.service, message=msg[:500])

    # ---------- ending ----------
    def end(self, t: Task, status: str, result: dict | None = None, error: dict | None = None,
            ended: str | None = None) -> bool:
        """The task ends (once): its record written, the client told, the oldest results evicted."""
        now = time.monotonic()
        with self.lock:
            if t.status != "working":
                return False
            t.status, t.result, t.error = status, result, error
            t.updated, t.ended_at = time.time(), now
            t.size = len(json.dumps(result or error or {}, ensure_ascii=False))
            kept_ms = int((t.updated - t.created + TASK_KEEP_S) * 1000)
            t.ttl_ms = max(t.ttl_ms or 0, kept_ms)
            t.done.set()
        t.res.drop_open()
        self._write(t, ended or status)
        self._changed(t)
        self._evict()
        return True

    def _write(self, t: Task, ended: str) -> None:
        with self.lock:
            if t.written:
                return
            t.written = True
        if self.record:
            ok = ended == "completed"
            try:
                self.record(t.service, t.tool, time.monotonic() - t.start, ok, ended)
            except Exception:   # noqa: BLE001 (a record that can't be written ends nothing)
                pass

    def _changed(self, t: Task) -> None:
        if self.on_change and t.id in self.tasks:
            try:
                self.on_change(t.id, self.detail(t))
            except Exception:   # noqa: BLE001 (the client gone: nothing to tell)
                pass

    def _evict(self) -> None:
        now = time.monotonic()
        with self.lock:
            ended = sorted((t for t in self.tasks.values() if t.ended_at is not None), key=lambda t: t.ended_at)
            total = sum(t.size for t in ended)
            for t in ended:
                if now - t.ended_at > TASK_KEEP_S or total > TASK_KEEP_MB << 20:
                    total -= t.size
                    del self.tasks[t.id]
                    self.gone[t.id] = "expired"
            while len(self.gone) > GONE_KEEP:
                self.gone.popitem(last=False)

    def end_service(self, service: str, reason: str, why: str) -> None:
        """A service stopped as removed, withdrawn or no longer consumed (steps 8, 12): its open tasks end failed."""
        with self.lock:
            open_ = [t for t in self.tasks.values() if t.service == service and t.status == "working"]
        for t in open_:
            self.end(t, "failed", error=failure(reason, why))

    # ---------- the client's side ----------
    def detail(self, t: Task) -> dict:
        """The task as tasks/get gives it (DetailedTask): the result inlined once completed, the error once failed;
        read under the table's lock, so an ending is seen whole."""
        with self.lock:
            return self._detail(t)

    def _detail(self, t: Task) -> dict:
        d = {"taskId": t.id, "status": t.status, "createdAt": iso(t.created), "lastUpdatedAt": iso(t.updated),
             "ttlMs": t.ttl_ms, "pollIntervalMs": t.poll_ms}
        if t.message:
            d["statusMessage"] = t.message
        if t.status == "completed" and t.result is not None:
            d["result"] = t.result
        if t.status == "failed" and t.error is not None:
            d["error"] = t.error
        return d

    def mine(self, tid) -> bool:
        return isinstance(tid, str) and tid.startswith(f"brunna-{self.marker}-")

    def find(self, tid) -> Task | None:
        """The task held here; None for one of this project's no longer held; Unknown for any other id."""
        if not self.mine(tid):
            raise Unknown(tid)
        self._evict()   # a result past TASK_KEEP_S is gone when asked for, not only when another task ends
        with self.lock:
            return self.tasks.get(tid)

    def look(self, tid) -> dict:
        """tasks/get's answer for tid (Unknown: -32602)."""
        t = self.find(tid)
        if t is not None:
            return self.detail(t)
        return self.lost(tid)

    def lost(self, tid: str) -> dict:
        """A task of this project's that this process doesn't hold: failed with why (12-03), never -32602."""
        with self.lock:
            why = self.gone.get(tid)
        now = iso(time.time())
        err = failure("expired", _("its result expired after {s} seconds", s=int(TASK_KEEP_S))) if why == "expired" \
            else failure("brunna_restarted", _("lost when brunna mcp restarted: a task is kept only by the process "
                                               "that made it"))
        return {"taskId": tid, "status": "failed", "createdAt": now, "lastUpdatedAt": now,
                "ttlMs": int(TASK_KEEP_S * 1000), "pollIntervalMs": int(POLL_S * 1000), "error": err}

    def cancel(self, tid) -> dict | None:
        """tasks/cancel and task_cancel: the task's state after it (None: it was held and is ended now). Runs on a
        thread of its own: a service's tasks/cancel waits up to ASK_S."""
        t = self.find(tid)
        if t is None:
            return self.lost(tid)
        if t.status != "working":
            return self.detail(t)
        if t.kind == "service":
            self._cancel_remote(t, ASK_S)
        else:
            if t.out is not None:
                t.out[0].cancel(t.out[1], "cancelled by its client")
            t.abort.set()   # the held call stops waiting: a server need not answer a cancelled request
        self.end(t, "cancelled")
        return self.detail(t)

    def _cancel_remote(self, t: Task, limit: float) -> None:
        child = self.services.task_child(t.service, restart=False) if self.services else None
        if child is None:
            return
        try:
            child.request("tasks/cancel", {"taskId": t.remote}, limit, tasks=True)
        except Exception:   # noqa: BLE001 (cancelling is cooperative: the service's own ttl ends it otherwise)
            pass

    def wait(self, t: Task, limit: float) -> bool:
        return t.done.wait(limit)

    # ---------- polling a service's tasks ----------
    def open_for(self, service: str) -> bool:
        """Whether a task of this service is still under way."""
        with self.lock:
            return any(t.service == service and t.status == "working" for t in self.tasks.values())

    def _ensure_poller(self, service: str) -> None:
        with self.lock:
            if self.stopped or service in self.pollers:
                return
            th = threading.Thread(target=self._poll_loop, args=(service,), daemon=True)
            self.pollers[service] = th
        th.start()

    def _poll_loop(self, service: str) -> None:
        while True:
            with self.lock:
                open_ = [t for t in self.tasks.values()
                         if t.service == service and t.kind == "service" and t.status == "working"]
                if self.stopped or not open_:
                    self.pollers.pop(service, None)
                    return
            now = time.monotonic()
            for t in open_:
                if t.next_poll <= now:
                    try:
                        self.poll(t)
                    except Exception:   # noqa: BLE001 (one bad answer never ends the poller)
                        t.next_poll = time.monotonic() + t.poll_ms / 1000
            with self.lock:
                nxt = min((t.next_poll for t in self.tasks.values()
                           if t.service == service and t.kind == "service" and t.status == "working"), default=0)
            time.sleep(min(max(0.05, nxt - time.monotonic()), 1.0))

    def _may_restart(self, service: str) -> bool:
        now = time.monotonic()
        with self.lock:
            times = [x for x in self.restarts.get(service, []) if now - x < TASK_MAX_S]
            if len(times) >= RESTARTS:
                self.restarts[service] = times
                return False
            self.restarts[service] = [*times, now]
            return True

    def poll(self, t: Task) -> None:
        """One tasks/get for t on its service's current child, and what its answer means."""
        import mcp_relay
        if time.monotonic() - t.start > t.cap_s():
            self._cancel_remote(t, ASK_S)
            self.end(t, "failed", error=failure("time_limit", _("{service}'s task ran past its time limit ({s} s) "
                                                                "and was cancelled", service=t.service,
                                                                s=int(t.cap_s()))))
            return
        child = self.services.task_child(t.service, restart=False)
        if child is None and self.services.task_child_dead(t.service):
            child = self.services.task_child(t.service, restart=self._may_restart(t.service))
        if child is None:
            self._server_stopped(t.service)
            return
        t.next_poll = time.monotonic() + t.poll_ms / 1000
        try:
            got = child.request("tasks/get", {"taskId": t.remote}, ASK_S, tasks=True)
        except (mcp_relay.NoAnswer, mcp_relay.Stopped, mcp_relay.Draining):
            return   # transient: asked again
        except mcp_relay.ChildError as e:
            if e.code == INVALID_PARAMS:
                self.end(t, "failed", error=failure("lost_on_restart", _(
                    "{service}: lost when the service restarted (its tasks aren't kept where a new server reads them)",
                    service=t.service)))
            elif e.code == -32601:
                self.end(t, "failed", error=failure("no_tasks_in_new_version", _(
                    "{service}: its new version doesn't serve tasks", service=t.service)))
            return   # another error: asked again (the time limit ends it at worst)
        self._take(t, got)
        status = got.get("status")
        if status == "working":
            with self.lock:
                t.updated = time.time()
            return
        if status == "input_required":
            self._cancel_remote(t, ASK_S)
            asks = got.get("inputRequests")
            import service_tools
            what = service_tools.asked_for(asks)
            self.end(t, "completed", result=self.services.filtered(t.service, tool_error(_(
                "{service} asked for {what} from the user, which brunna doesn't relay; the task was cancelled",
                service=t.service, what=what))))
            return
        if status == "completed":
            res = got.get("result") if isinstance(got.get("result"), dict) else {}
            self.end(t, "completed", result=self.services.filtered(t.service, res))
            return
        if status == "failed":
            err = got.get("error")
            if not (isinstance(err, dict) and isinstance(err.get("code"), int)):
                err = {"code": INTERNAL, "message": _("{service}: its task failed", service=t.service)}
            self.end(t, "failed", error=err)
            return
        if status == "cancelled":
            self.end(t, "cancelled")
        # anything else: asked again

    def _server_stopped(self, service: str) -> None:
        with self.lock:
            open_ = [t for t in self.tasks.values()
                     if t.service == service and t.kind == "service" and t.status == "working"]
        for t in open_:
            self.end(t, "failed", error=failure("server_stopped", _("{service}'s server stopped", service=service)))

    # ---------- the session's end ----------
    def stop(self) -> None:
        """12-03: every open task's record first ("session"), then tasks/cancel to the service's, without waiting
        past STOP_GRACE_S; the children are stopped after this by the caller."""
        with self.lock:
            self.stopped = True
            open_ = [t for t in self.tasks.values() if t.status == "working"]
        for t in open_:
            self._write(t, "session")
        sends = []
        for t in open_:
            if t.kind == "service":
                sends.append(threading.Thread(target=self._cancel_remote, args=(t, STOP_GRACE_S), daemon=True))
            else:
                t.abort.set()
                if t.out is not None:
                    sends.append(threading.Thread(target=t.out[0].cancel, args=(t.out[1], "its session ended"),
                                                  daemon=True))
        end = time.monotonic() + STOP_GRACE_S
        for th in sends:
            th.start()
        for th in sends:
            th.join(max(0.0, end - time.monotonic()))
