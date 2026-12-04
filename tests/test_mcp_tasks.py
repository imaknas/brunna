"""Long service calls as MCP tasks (docs/design/service-ecosystem.md, step 13b): bin/service_tasks.py's table and
poller and bin/service_tools.py's task paths against a stand-in server (tests/fixtures/mcp_child.py, its tasks mode
modelled on what M3 measured of the-crucible), and whole sessions through brunna mcp (bin/mcp_server.py) with a
project's own service run by that stand-in: the native path, the fallback tools, the ids, the session's end.

    bin/py -m unittest tests.test_mcp_tasks
"""
import json
import os
import pathlib
import queue
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
import mcp_relay  # noqa: E402
import names  # noqa: E402
import service_tasks  # noqa: E402
import service_tools  # noqa: E402

CHILD = ROOT / "tests" / "fixtures" / "mcp_child.py"


def until(cond, limit=10.0):
    end = time.monotonic() + limit
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


class Base(unittest.TestCase):
    """A Services of the project proj consuming svc, whose children are the stand-in; constants made short."""

    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.logf = self.dir / "child.log"
        self.records = []
        for p in (mock.patch.object(service_tasks, "POLL_MIN_S", 0.05),
                  mock.patch.object(service_tasks, "TASK_AFTER_S", 1.0),
                  mock.patch.object(service_tools, "svc_entries", lambda: {})):
            p.start()
            self.addCleanup(p.stop)

    def child(self, mode, **env):
        c = mcp_relay.Child("svc", [sys.executable, str(CHILD), mode], self.dir,
                            {"PATH": os.environ.get("PATH", ""), "CHILD_LOG": str(self.logf), "POLL_MS": "100", **env},
                            self.dir / "svc.mcp.log")
        c.era_file, c.drains, c.kind, c.version = None, True, "project", None
        self.addCleanup(c.stop)
        return c

    def services(self, mode, **env):
        s = service_tools.Services("proj", None)
        svc = mock.Mock()
        svc.name, svc.kind, svc.drain, svc.blocked = "svc", "project", True, None
        self.svc = svc
        s._child = lambda _s: self.child(mode, **env)
        s._withdrawn = lambda *a, **k: None
        s._record = s.tasks.record = lambda *a: self.records.append(a)
        for p in (mock.patch.object(s, "_consumed", lambda _p: ([svc], [])), mock.patch.object(s, "_timer", lambda: None)):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(s.stop)
        s.start()
        self.assertIn("svc__work", s.routes)
        return s

    def seen(self, method=None):
        got = [json.loads(x) for x in self.logf.read_text().splitlines()] if self.logf.exists() else []
        return [m for m in got if method is None or m["method"] == method]


class ServiceTasks(Base):
    def test_a_call_to_a_service_serving_tasks_declares_them_and_its_task_is_polled_to_its_end_unasked(self):
        s = self.services("tasks", JOB_S="0.5")
        t = s.call("svc__work", {})
        self.assertIsInstance(t, service_tasks.Task)
        self.assertTrue(t.id.startswith(f"brunna-{service_tasks.marker('proj')}-"))
        self.assertNotIn("job-", t.id, "the service's own id never reaches the client")
        call = self.seen("tools/call")[0]
        self.assertEqual(call["meta"]["io.modelcontextprotocol/clientCapabilities"],
                         {"extensions": {"io.modelcontextprotocol/tasks": {}}})
        self.assertTrue(t.done.wait(10), "the poller ends it with no client asking")
        d = s.tasks.detail(t)
        self.assertEqual(d["status"], "completed")
        texts = [c.get("text") for c in d["result"]["content"]]
        self.assertIn("work done", texts)
        self.assertTrue(texts[0].startswith("(") and "svc" in texts[0], "the service-output note in front")
        self.assertNotIn("resource_link", json.dumps(d["result"]), "filtered as a call's result is")
        for m in self.seen("tasks/get"):
            self.assertIn("io.modelcontextprotocol/tasks",
                          m["meta"]["io.modelcontextprotocol/clientCapabilities"]["extensions"])
        self.assertEqual(self.records, [(*self.records[0][:2], self.records[0][2], True, "completed")])
        self.assertEqual(self.records[0][:2], ("svc", "work"))
        self.assertGreaterEqual(self.records[0][2], 0.5, "its whole time")

    def test_a_plain_answer_from_a_task_service_is_inline(self):
        s = self.services("tasks")
        res = s.call("svc__echo", {})
        self.assertEqual(res["content"][1]["text"], "echo answered")
        self.assertEqual(s.tasks.open_n, 0, "its place given back")
        self.assertEqual(self.records[0][3:], (True,), "inline: no ended")

    def test_a_service_task_s_failure_passes_as_it_came(self):
        s = self.services("tasks")
        t = s.call("svc__fails", {})
        self.assertTrue(t.done.wait(10))
        self.assertEqual(t.status, "failed")
        self.assertEqual(t.error, {"code": -32603, "message": "the job's process ended"})
        self.assertEqual(self.records[0][3:], (False, "failed"))

    def test_input_required_is_cancelled_at_the_service_and_ends_completed_with_a_tool_error(self):
        s = self.services("tasks")
        t = s.call("svc__asks", {})
        self.assertTrue(t.done.wait(10))
        self.assertEqual(t.status, "completed")
        self.assertTrue(t.result["isError"])
        self.assertIn("sampling", t.result["content"][1]["text"])
        self.assertEqual(len(self.seen("tasks/cancel")), 1)

    def test_past_its_ttl_it_is_cancelled_at_the_service_and_ends_time_limit(self):
        s = self.services("tasks", TTL_MS="400")
        t = s.call("svc__forever", {})
        self.assertTrue(t.done.wait(10))
        self.assertEqual((t.status, t.error["data"]["reason"]), ("failed", "time_limit"))
        self.assertEqual(len(self.seen("tasks/cancel")), 1)

    def test_after_a_swap_tasks_get_reaches_the_new_child(self):
        for mode, reason in (("tasks", "lost_on_restart"), ("legacy", "no_tasks_in_new_version")):
            with self.subTest(mode):
                s = self.services("tasks")
                t = s.call("svc__forever", {})
                new = self.child(mode)
                new.start()
                new.handshake(10)
                with s.lock:
                    s.children["svc"] = new   # as a swap leaves it: the old one draining, the new one current
                self.assertTrue(t.done.wait(10))
                self.assertEqual((t.status, t.error["data"]["reason"]), ("failed", reason))
                self.assertIn(new.p.pid, {m["pid"] for m in self.seen("tasks/get")})
                s.stop()
                self.logf.unlink(missing_ok=True)

    def test_a_dead_child_is_started_again_for_its_tasks_and_bounded(self):
        s = self.services("tasks")
        t = s.call("svc__forever", {})
        with mock.patch("service_index.services", lambda *a: {"svc": self.svc}):
            s.children["svc"].stop()
            self.assertTrue(t.done.wait(10))
        self.assertEqual(t.error["data"]["reason"], "lost_on_restart", "the new server doesn't know it (-32602)")
        self.assertTrue(s.children["svc"].alive(), "started again by the poller")
        s2 = self.services("tasks")
        t2 = s2.call("svc__forever", {})
        s2.tasks.restarts["svc"] = [time.monotonic()] * service_tasks.RESTARTS
        s2.children["svc"].stop()
        self.assertTrue(t2.done.wait(10))
        self.assertEqual(t2.error["data"]["reason"], "server_stopped", "no restart left: ended, never left working")

    def test_a_service_stopped_as_no_longer_consumed_ends_its_tasks_with_that_reason(self):
        s = self.services("tasks")
        t = s.call("svc__forever", {})
        s._stop_service("svc", "svc: proj no longer consumes it: stopped", note=False, reason="not_consumed")
        self.assertEqual((t.status, t.error["code"], t.error["data"]["reason"]), ("failed", -32603, "not_consumed"))
        self.assertEqual(len(self.records), 1)

    def test_admission_at_the_cap_sends_the_call_without_the_declaration(self):
        s = self.services("tasks", JOB_S="30")
        with mock.patch.object(service_tasks, "TASK_OPEN", 2):
            got = []
            ths = [threading.Thread(target=lambda: got.append(s.call("svc__work", {}))) for _ in range(3)]
            for th in ths:
                th.start()
            for th in ths:
                th.join(10)
        tasks = [g for g in got if isinstance(g, service_tasks.Task)]
        self.assertEqual(len(tasks), 2)
        inline = [g for g in got if not isinstance(g, service_tasks.Task)]
        self.assertEqual(len(inline), 1, "the third ran inline: no place for a task")
        undeclared = [m for m in self.seen("tools/call") if not m["meta"]["io.modelcontextprotocol/clientCapabilities"]]
        self.assertEqual(len(undeclared), 1)
        self.assertEqual(s.tasks.open_n, 2)


class HeldTasks(Base):
    def test_a_call_past_task_after_s_becomes_a_task_and_its_slot_is_freed_when_its_call_ends(self):
        s = self.services("legacy", NAP_S="2")
        released = []
        t = s.call("svc__nap", {}, release=lambda: released.append(1))
        self.assertIsInstance(t, service_tasks.Task)
        self.assertEqual((t.kind, t.status), ("held", "working"))
        self.assertEqual(released, [], "the SERVICE_CALLS slot is held while the call runs")
        self.assertEqual(s.tasks.slots_n, 1)
        self.assertTrue(t.done.wait(10))
        self.assertTrue(until(lambda: released == [1]))
        self.assertEqual(t.status, "completed")
        self.assertEqual(t.result["content"][1]["text"], "nap answered")
        self.assertEqual((s.tasks.slots_n, s.tasks.open_n), (0, 0))
        self.assertEqual([r[3:] for r in self.records], [(True, "completed")], "one record, at its end")

    def test_a_call_ending_before_task_after_s_is_inline(self):
        s = self.services("legacy", NAP_S="0.2")
        released = []
        res = s.call("svc__nap", {}, release=lambda: released.append(1))
        self.assertEqual(res["content"][1]["text"], "nap answered")
        self.assertEqual(released, [1])
        self.assertEqual((s.tasks.slots_n, s.tasks.open_n), (0, 0))
        self.assertEqual([r[3:] for r in self.records], [(True,)], "inline: no ended")

    def test_task_cancel_cancels_the_held_call_and_frees_its_slots(self):
        s = self.services("legacy", NAP_S="30")
        released = []
        t = s.call("svc__nap", {}, release=lambda: released.append(1))
        self.assertEqual(s.tasks.cancel(t.id)["status"], "cancelled")
        # the server logs what it was sent as it reads it: on a slow machine (CI) after cancel() has returned
        self.assertTrue(until(lambda: "notifications/cancelled" in [m["method"] for m in self.seen()], 10),
                        [m["method"] for m in self.seen()])
        self.assertTrue(until(lambda: released == [1], 3), "a server needn't answer a cancelled request: not waited for")
        self.assertEqual((s.tasks.slots_n, s.tasks.open_n), (0, 0))
        self.assertEqual([r[3:] for r in self.records], [(False, "cancelled")])

    def test_a_client_cancel_before_task_after_s_ends_the_held_call_inline(self):
        s = self.services("legacy", NAP_S="30")
        released = []

        class Hook:   # as brunna mcp's: a cancel naming the request reaches the child and the held call's wait
            def between(self, c, rid, abort=None):
                threading.Timer(0.3, lambda: (c.cancel(rid, "x"), abort.set())).start()
        res = s.call("svc__nap", {}, Hook(), release=lambda: released.append(1))
        self.assertIsInstance(res, dict, "never promoted to a task")
        self.assertTrue(res["isError"])
        self.assertTrue(until(lambda: released == [1], 3))
        self.assertEqual((s.tasks.slots_n, s.tasks.open_n), (0, 0))

    def test_admission_at_the_slot_cap_with_parallel_calls(self):
        s = self.services("legacy", NAP_S="2")
        got = []
        with mock.patch.object(service_tasks, "TASK_SLOTS", 1):
            ths = [threading.Thread(target=lambda: got.append(s.call("svc__nap", {}))) for _ in range(2)]
            for th in ths:
                th.start()
            for th in ths:
                th.join(10)
        self.assertEqual(sorted(isinstance(g, service_tasks.Task) for g in got), [False, True],
                         "one held task; the other, with no slot, ran inline to its end")

    def test_a_held_call_runs_to_task_max_s(self):
        s = self.services("legacy", NAP_S="30")
        with mock.patch.object(service_tasks, "TASK_MAX_S", 2.0):
            t = s.call("svc__nap", {})
            self.assertTrue(t.done.wait(10))
        self.assertEqual((t.status, t.error["data"]["reason"]), ("failed", "time_limit"))

    def test_with_no_slot_a_call_runs_inline_as_before(self):
        s = self.services("legacy", NAP_S="1.5")
        with mock.patch.object(service_tasks, "TASK_SLOTS", 0):
            res = s.call("svc__nap", {})
        self.assertEqual(res["content"][1]["text"], "nap answered", "inline past TASK_AFTER_S: no slot was free")


class Table(Base):
    def setUp(self):
        super().setUp()
        self.t = service_tasks.Tasks("proj", None)
        self.t.record = lambda *a: self.records.append(a)

    def held(self, result=None):
        res = self.t.reserve(held=True)
        task = self.t.held(res, "svc", "nap", time.monotonic())
        self.assertTrue(self.t.promote(task))
        if result is not None:
            self.t.held_ended(task, result, None)
        return task

    def test_ids_of_another_project_are_unknown_and_this_project_s_not_held_are_failed(self):
        other = service_tasks.Tasks("other", None)
        with self.assertRaises(service_tasks.Unknown):
            self.t.look(other.new_id())
        with self.assertRaises(service_tasks.Unknown):
            self.t.look("job-1")
        d = self.t.look(self.t.new_id())   # this project's, made by an earlier brunna mcp
        self.assertEqual((d["status"], d["error"]["code"], d["error"]["data"]["reason"]),
                         ("failed", -32603, "brunna_restarted"))
        self.assertNotIn("proj", self.t.new_id(), "the marker is a hash, never the name")

    def test_a_result_kept_task_keep_s_then_answers_expired(self):
        task = self.held({"content": [], "isError": False})
        self.assertEqual(self.t.look(task.id)["status"], "completed")
        self.assertGreaterEqual(self.t.look(task.id)["ttlMs"], int(service_tasks.TASK_KEEP_S * 1000),
                                "its ttl extended to cover the time its result is kept")
        with mock.patch.object(service_tasks, "TASK_KEEP_S", 0.0):
            self.t._evict()
        d = self.t.look(task.id)
        self.assertEqual((d["status"], d["error"]["data"]["reason"]), ("failed", "expired"))

    def test_past_task_keep_mb_the_oldest_result_is_evicted(self):
        with mock.patch.object(service_tasks, "TASK_KEEP_MB", 0):
            first = self.held({"content": [{"type": "text", "text": "x" * 100}], "isError": False})
        self.assertEqual(self.t.look(first.id)["error"]["data"]["reason"], "expired")

    def test_admission_counts_placeholders_at_once(self):
        with mock.patch.object(service_tasks, "TASK_OPEN", 2), mock.patch.object(service_tasks, "TASK_SLOTS", 1):
            a = self.t.reserve(held=True)
            self.assertIsNone(self.t.reserve(held=True), "TASK_SLOTS")
            b = self.t.reserve(held=False)
            self.assertIsNone(self.t.reserve(held=False), "TASK_OPEN")
            a.drop()
            a.drop()
            self.assertIsNotNone(self.t.reserve(held=False))
            b.drop()

    def test_stop_writes_every_open_record_first_and_sends_cancels_within_stop_grace_s(self):
        open_ = self.held()
        sent = []
        child = mock.Mock()
        child.cancel = lambda rid, why: (time.sleep(5), sent.append(rid))
        open_.out = (child, "brunna-1")
        start = time.monotonic()
        self.t.stop()
        self.assertLess(time.monotonic() - start, service_tasks.STOP_GRACE_S + 0.2, "a hung cancel isn't waited for")
        self.assertEqual([r[3:] for r in self.records], [(False, "session")])
        self.t.end(open_, "cancelled")
        self.assertEqual(len(self.records), 1, "one record per task")


class Timeouts(unittest.TestCase):
    def test_task_after_s_is_under_every_declared_client_timeout(self):
        import runtime_ports
        declared = {n: getattr(runtime_ports._module(n), "MCP_CALL_TIMEOUT_S", None) for n in runtime_ports.RUNTIMES}
        declared = {n: v for n, v in declared.items() if v is not None}
        self.assertTrue({"claude", "codex"} <= set(declared))
        self.assertEqual(service_tasks.TASK_AFTER_S, min(declared.values()) - 10, "the owner's rule (12-03)")
        self.assertLessEqual(service_tasks.TASK_WAIT_S, min(declared.values()) - 10)


# ---------- whole sessions through brunna mcp ----------
META = "io.modelcontextprotocol/protocolVersion"


def meta(tasks=True):
    caps = {"extensions": {"io.modelcontextprotocol/tasks": {}}} if tasks else {}
    return {META: "2026-07-28", "io.modelcontextprotocol/clientCapabilities": caps,
            "io.modelcontextprotocol/clientInfo": {"name": "t", "version": "0"}}


class Sessions(unittest.TestCase):
    """A consumer project and a project's own service (the stand-in in tasks mode, drain declared), each session a
    brunna mcp process of its own."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(dir=os.environ.get("TMPDIR"))).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for d in ("config/projects", "state", "secrets", "consumer", "svc"):
            (self.tmp / d).mkdir(parents=True)
        (self.tmp / "config" / "brunna.json").write_text(json.dumps(
            {"v": 1, "services_root": str(self.tmp / "services"), "registry_dir": "projects"}))
        self.logf = self.tmp / "child.log"
        (self.tmp / "svc" / "run.sh").write_text(   # slow: a start that takes 3 s (a signal during Services.start)
            f'[ -f slow ] && sleep 3\nCHILD_LOG="{self.logf}" JOB_S=1 POLL_MS=100 exec "{sys.executable}" "{CHILD}" tasks\n')
        (self.tmp / "svc" / "brunna-service.yaml").write_text(
            'v: 3\nname: svc\nwhat: "a stand-in"\ninterface: 1\ncli: {run: "/bin/sh run.sh"}\n'
            'mcp: {run: "/bin/sh run.sh"}\ndrain: true\n')
        for name, doc in (("svc", {"provides": [{"contract": "service", "v": 1}]}),
                          ("consumer", {"consumes": [{"contract": "service", "from": "svc", "v": 1}]})):
            (self.tmp / "config" / "projects" / f"{name}.yaml").write_text(yaml.safe_dump(
                {"v": 2, "name": name, "paths": {"workspace": str(self.tmp / name)}, **doc}))
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(names.ENV_NEW)}
        for var, sub in (("CONFIG", "config"), ("STATE", "state"), ("SECRETS", "secrets")):
            names.env_set(self.env, var, str(self.tmp / sub))
        self.env.pop("CLAUDECODE", None)
        self.env.pop("CLAUDE_CODE_SESSION_ID", None)
        (self.tmp / "state" / "probe").write_text("x")
        import hubconf
        main_state = hubconf._main_checkout(ROOT) / ".state"
        if main_state.is_dir() and not any(e.is_file() for e in main_state.iterdir()):
            (main_state / "probe").write_text("x")
        subprocess.run([sys.executable, str(ROOT / "bin" / "registry.py"), "refresh"], env=self.env,
                       capture_output=True, text=True)

    def open(self):
        p = subprocess.Popen([sys.executable, str(ROOT / "bin" / "mcp_server.py")], cwd=self.tmp / "consumer",
                             env=self.env, text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: p.poll() is None and p.kill())
        q = queue.Queue()

        def read():
            for line in p.stdout:
                if line.strip().startswith("{"):
                    q.put(json.loads(line))
            q.put(None)
        threading.Thread(target=read, daemon=True).start()
        self.p, self.q, self.got = p, q, []
        return p

    def send(self, msg):
        self.p.stdin.write(json.dumps(msg) + "\n")
        self.p.stdin.flush()

    def wait(self, pred, limit=30):
        end = time.monotonic() + limit
        for m in self.got:
            if pred(m):
                return m
        while time.monotonic() < end:
            try:
                m = self.q.get(timeout=0.2)
            except queue.Empty:
                continue
            if m is None:
                break
            self.got.append(m)
            if pred(m):
                return m
        self.fail(f"no such message; got {self.got}")

    def ask(self, i, method, params=None, **kw):
        self.send({"jsonrpc": "2.0", "id": i, "method": method, **({"params": params} if params is not None else {})})
        return self.wait(lambda m: m.get("id") == i and "method" not in m, **kw)

    def calls(self):
        f = self.tmp / "state" / "services" / "calls.jsonl"
        return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []

    def test_a_declaring_request_gets_a_task_its_result_and_its_notification(self):
        self.open()
        m = meta()
        d = self.ask(1, "server/discover", {"_meta": m})["result"]
        self.assertEqual(d["capabilities"]["extensions"], {"io.modelcontextprotocol/tasks": {}})
        tools = {t["name"]: t for t in self.ask(2, "tools/list", {"_meta": m})["result"]["tools"]}
        self.assertTrue({"services", "task_status", "task_result", "task_cancel", "svc__work"} <= set(tools))
        self.assertEqual(tools["svc__work"]["execution"], {"taskSupport": "optional"})
        created = self.ask(3, "tools/call", {"_meta": m, "name": "svc__work", "arguments": {}})["result"]
        self.assertEqual((created["resultType"], created["status"]), ("task", "working"))
        tid = created["taskId"]
        self.assertIn("pollIntervalMs", created)
        # the request id is answered: a cancel naming it leaves the task running
        self.send({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 3}})
        self.send({"jsonrpc": "2.0", "id": 4, "method": "subscriptions/listen",
                   "params": {"_meta": m, "notifications": {"taskIds": [tid, "brunna-00000000-x"]}}})
        ack = self.wait(lambda x: x.get("method") == "notifications/subscriptions/acknowledged")
        self.assertEqual(ack["params"]["notifications"], {"taskIds": [tid]})
        note = self.wait(lambda x: x.get("method") == "notifications/tasks")
        self.assertEqual((note["params"]["taskId"], note["params"]["status"]), (tid, "completed"))
        self.assertEqual(note["params"]["_meta"], {"io.modelcontextprotocol/subscriptionId": 4})
        got = self.ask(5, "tasks/get", {"_meta": m, "taskId": tid})["result"]
        self.assertEqual((got["status"], got["resultType"]), ("completed", "complete"))
        self.assertIn("work done", [c.get("text") for c in got["result"]["content"]])
        self.assertEqual(self.ask(6, "tasks/cancel", {"_meta": m, "taskId": tid})["result"], {"resultType": "complete"})
        self.assertEqual(self.ask(7, "tasks/update", {"_meta": m, "taskId": tid, "inputResponses": {}})["error"]["code"],
                         -32602)
        self.assertEqual([(c["tool"], c["ok"], c.get("ended")) for c in self.calls()], [("work", True, "completed")])

    def test_ids_and_capabilities(self):
        self.open()
        import service_tasks as st
        mine = f"brunna-{st.marker('consumer')}-{'0' * 32}"
        lost = self.ask(1, "tasks/get", {"_meta": meta(), "taskId": mine})["result"]
        self.assertEqual((lost["status"], lost["error"]["code"]), ("failed", -32603), "this project's, not held")
        self.assertIn("brunna mcp", lost["error"]["message"])
        self.assertEqual(self.ask(2, "tasks/get", {"_meta": meta(), "taskId": "job-1"})["error"]["code"], -32602)
        other = f"brunna-{st.marker('svc')}-{'0' * 32}"
        self.assertEqual(self.ask(3, "tasks/get", {"_meta": meta(), "taskId": other})["error"]["code"], -32602)
        for i, method in enumerate(("tasks/get", "tasks/cancel", "tasks/update"), 10):
            err = self.ask(i, method, {"_meta": meta(tasks=False), "taskId": mine})["error"]
            self.assertEqual(err["code"], -32021, method)
        self.assertEqual(self.ask(20, "subscriptions/listen", {"_meta": meta(tasks=False),
                                                                "notifications": {"taskIds": [mine]}})["error"]["code"],
                         -32021)
        self.assertEqual(self.ask(21, "tasks/get", {"taskId": mine})["error"]["code"], -32601, "legacy: as before")
        lost = self.ask(22, "tasks/cancel", {"_meta": meta(), "taskId": mine})["result"]
        self.assertEqual((lost["status"], lost["resultType"]), ("failed", "complete"))

    def test_a_non_declaring_request_is_answered_inline_and_has_the_fallback_tools(self):
        self.open()
        self.ask(0, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}})
        tools = {t["name"]: t for t in self.ask(1, "tools/list")["result"]["tools"]}
        self.assertTrue({"task_status", "task_result", "task_cancel"} <= set(tools))
        self.assertNotIn("execution", tools["svc__work"], "a legacy tool list as before")
        res = self.ask(2, "tools/call", {"name": "svc__work", "arguments": {}})["result"]
        self.assertNotIn("resultType", res)
        self.assertIn("work done", [c.get("text") for c in res["content"]], "a task of the service's, ended inline")
        res = self.ask(3, "tools/call", {"name": "task_status", "arguments": {"task_id": "nope"}})["result"]
        self.assertTrue(res["isError"])
        modern = self.ask(4, "tools/call", {"_meta": meta(tasks=False), "name": "svc__work", "arguments": {}})["result"]
        self.assertEqual(modern["resultType"], "complete", "a modern request without the extension: never a task")

    def end_with(self, sig):
        self.open()
        m = meta()
        self.ask(1, "tools/list", {"_meta": m})
        tid = self.ask(2, "tools/call", {"_meta": m, "name": "svc__forever", "arguments": {}})["result"]["taskId"]
        self.assertTrue(until(lambda: len(self.calls()) == 0 and self.logf.exists()))
        time.sleep(0.3)
        start = time.monotonic()
        self.p.send_signal(sig)
        self.p.wait(5)
        took = time.monotonic() - start
        self.assertEqual([(c["tool"], c["ok"], c.get("ended")) for c in self.calls()], [("forever", False, "session")],
                         "every open task's record written")
        return took, tid

    def test_the_session_s_end_by_each_signal_within_half_a_second(self):
        for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            with self.subTest(sig):
                (self.tmp / "state" / "services" / "calls.jsonl").unlink(missing_ok=True)
                took, _tid = self.end_with(sig)
                self.assertLess(took, 0.5, f"{sig}: {took:.2f} s")
        cancels = [json.loads(x) for x in self.logf.read_text().splitlines()]
        self.assertTrue(any(c["method"] == "tasks/cancel" for c in cancels), "the cancels reached the stand-in")

    def test_a_signal_during_a_mail_tool_ends_the_process_too(self):
        self.open()
        self.ask(0, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}})
        self.ask(1, "tools/list")
        self.send({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "inbox", "arguments": {}}})
        time.sleep(0.1)
        start = time.monotonic()
        self.p.send_signal(signal.SIGTERM)
        self.p.wait(5)
        self.assertLess(time.monotonic() - start, 0.5)


    def test_a_signal_during_the_services_start(self):
        (self.tmp / "svc" / "slow").write_text("")
        self.open()
        self.ask(0, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}})
        self.send({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        time.sleep(0.5)
        start = time.monotonic()
        self.p.send_signal(signal.SIGTERM)
        self.p.wait(5)
        self.assertLess(time.monotonic() - start, 0.5)

    def test_a_signal_after_stdin_s_end_with_a_task_open(self):
        self.open()
        m = meta()
        self.ask(1, "tools/list", {"_meta": m})
        self.ask(2, "tools/call", {"_meta": m, "name": "svc__forever", "arguments": {}})
        self.p.stdin.close()
        start = time.monotonic()
        self.p.send_signal(signal.SIGTERM)
        self.p.wait(5)
        self.assertLess(time.monotonic() - start, 0.5)
        self.assertEqual([c.get("ended") for c in self.calls()], ["session"])

    def test_a_cancel_before_the_answer_cancels_the_service_s_task(self):
        """A client without the extension waits inline on a service's task: its notifications/cancelled reaches the
        service's tasks/cancel, and the cancelled request gets no answer."""
        self.open()
        self.ask(0, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}})
        self.ask(1, "tools/list")
        self.send({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "svc__forever",
                                                                                 "arguments": {}}})
        self.assertTrue(until(lambda: self.logf.exists() and "tools/call" in self.logf.read_text()))
        time.sleep(0.5)
        self.send({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 2}})
        self.assertTrue(until(lambda: "tasks/cancel" in self.logf.read_text(), 5), "the task cancelled at the service")
        self.assertTrue(until(lambda: [c.get("ended") for c in self.calls()] == ["cancelled"], 5))
        self.assertEqual(self.ask(3, "ping")["result"], {})
        self.assertFalse(any(x.get("id") == 2 for x in self.got), "the cancelled request isn't answered")


class Sliced(unittest.TestCase):
    def test_a_signal_during_a_subprocess_ends_the_wait_and_the_subprocess(self):
        """hubbus's and connect's subprocesses are waited for in slices (run_sliced): deterministic, unlike a race
        with a mail tool's real time."""
        import mcp_server
        self.addCleanup(mcp_server.SIGNALLED.clear)
        threading.Timer(0.3, mcp_server.SIGNALLED.set).start()
        start = time.monotonic()
        with self.assertRaises(SystemExit):
            mcp_server.run_sliced(["sleep", "30"], 60)
        self.assertLess(time.monotonic() - start, 0.6)


if __name__ == "__main__":
    unittest.main()
