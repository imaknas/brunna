"""A new version taken up by a session already open (bin/service_tools.py, docs/design/service-ecosystem.md step 11):
the relay's swap and drain, with fake children (no service is started).

    bin/py -m unittest tests.test_service_drain
"""
import os
import pathlib
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "bin"))
import mcp_relay  # noqa: E402
import service_tools  # noqa: E402


class Fake:
    def __init__(self, version, tools=("a",), drains=True, kind="installed", start_fails=False):
        self.version = self.commit = version
        self.kind, self.drains, self.held = kind, drains, None
        self.tools = [{"name": t, "inputSchema": {"type": "object"}} for t in tools]
        self.start_fails = start_fails
        self.drained = self.stopped = False
        self.dead = False
        self.drain_seen = __import__("threading").Event()
        self.calls = []
        self.log = "x"
        self.idle = self.used = 0.0

    def idle_s(self):
        return self.idle - self.used

    def start(self):
        if self.start_fails:
            raise RuntimeError("won't start")

    def handshake(self, _t):
        pass

    def alive(self):
        return not self.dead and not self.stopped

    def stop(self, wait=5):
        self.stopped = True

    def serves_tasks(self):
        return False

    def drain(self):
        self.drained = True
        self.drain_seen.set()

    def request(self, method, params, timeout, while_waiting=None, tasks=False, abort=None):
        if self.drained:
            raise mcp_relay.Draining("draining")
        self.calls.append(params["name"])
        self.session = (params.get("_meta") or {}).get(service_tools.M_CALLER_SESSION)
        return {"content": [{"type": "text", "text": f"from {self.version}"}]}


class Svc:
    def __init__(self, name="svc", blocked=None):
        self.name, self.blocked, self.kind, self.drain, self.cwd = name, blocked, "installed", True, pathlib.Path("/x")


class Base(unittest.TestCase):
    def setUp(self):
        self.entry = {"name": "svc", "commit": "c1"}
        self.next = []
        for p in (mock.patch.object(service_tools, "SWAP_JITTER_S", 0),
                  mock.patch.object(service_tools, "svc_entries", lambda: {"svc": self.entry} if self.entry else {}),
                  mock.patch("service_withdrawn.blocks", lambda e: None),
                  mock.patch("service_index.services", lambda *a, **k: {"svc": Svc()} if self.entry else {}),
                  mock.patch("service_index.record_call", lambda *a, **k: None)):
            p.start()
            self.addCleanup(p.stop)
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        (self.dir / "svc.yaml").write_text("x")   # its entry's file: there unless a test removes it
        p = mock.patch("hubconf.services_dir", lambda: self.dir)
        p.start()
        self.addCleanup(p.stop)
        self.s = service_tools.Services("proj", None)
        self.s.started = True
        self.old = Fake("c1")
        self.s.children["svc"] = self.old
        self.s.commits["svc"] = "c1"
        self.s._route("svc", self.old)
        self.s._child = lambda s: self.next.pop(0)
        self.told = []
        self.s.on_tools_changed = lambda: self.told.append(1)

    def update(self, commit, child):
        self.entry = {"name": "svc", "commit": commit}
        self.next.append(child)


class Swap(Base):
    def test_a_newer_commit_swaps_and_drains_the_old(self):
        new = Fake("c2")
        self.update("c2", new)
        self.s._swap("svc", "c2")
        self.assertIs(self.s.children["svc"], new)
        self.assertTrue(self.old.drain_seen.wait(5), "told on a thread of its own")
        self.assertIs(self.s.draining["svc"]["child"], self.old)
        self.assertEqual(self.told, [], "the same tools: the client isn't told")
        res = self.s.call("svc__a" if "svc__a" in self.s.routes else next(iter(self.s.routes)), {})
        self.assertIn("from c2", res["content"][1]["text"])

    def test_a_call_keeps_its_session_on_every_way_to_the_service(self):
        """Held as a task or not, straight through or sent again to the new version while the old one drains."""
        served = next(iter(self.s.routes))
        for held in (True, False):
            for draining in (False, True):
                with self.subTest(held=held, draining=draining):
                    new, old = Fake("c2"), Fake("c1")
                    old.drained = draining
                    lookups = iter([(("svc", "a"), old), (("svc", "a"), new)])
                    reserve = self.s.tasks.reserve if held else (lambda held: None)
                    with mock.patch.object(self.s, "_lookup", lambda _t: next(lookups)), \
                            mock.patch.object(self.s, "_maybe_swap", lambda *a: None), \
                            mock.patch.object(self.s.tasks, "reserve", reserve), \
                            mock.patch.object(self.s.session, "id", lambda: "s-1"):
                        res = self.s.call(served, {})
                    self.assertFalse(res["isError"], res)
                    self.assertEqual((new if draining else old).session, "s-1")

    def test_other_tools_tell_the_client(self):
        self.update("c2", Fake("c2", tools=("a", "b")))
        self.s._swap("svc", "c2")
        self.assertEqual(self.told, [1])
        self.assertEqual(len([r for r in self.s.routes.values() if r[0] == "svc"]), 2)

    def test_a_failed_start_keeps_the_old_and_isnt_tried_again(self):
        self.update("c2", Fake("c2", start_fails=True))
        self.s._swap("svc", "c2")
        self.assertIs(self.s.children["svc"], self.old)
        self.assertFalse(self.old.drained)
        self.assertEqual(self.s.failed["svc"], "c2")
        self.s.last_swap.clear()   # the floor alone would hold it back: the failed version must
        with mock.patch.object(service_tools.threading, "Thread") as t:
            self.s._maybe_swap("svc", self.old)
        t.assert_not_called()

    def test_one_draining_at_most_and_a_floor_between_swaps(self):
        self.update("c2", Fake("c2"))
        self.s._swap("svc", "c2")
        self.update("c3", Fake("c3"))
        self.s.last_swap.clear()   # the draining slot alone holds it back
        self.s._swap("svc", "c3")
        self.assertEqual(self.s.children["svc"].version, "c2", "the next waits until the draining one has gone")
        self.s._end_drain("svc")
        self.s.last_swap["svc"] = time.monotonic()   # a swap just now: the floor holds the next back
        self.s._swap("svc", "c3")
        self.assertEqual(self.s.children["svc"].version, "c2", "and the floor between swaps")
        self.s.last_swap["svc"] = time.monotonic() - service_tools.SWAP_FLOOR_S - 1
        self.s._swap("svc", "c3")
        self.assertEqual(self.s.children["svc"].version, "c3", "past the floor, with no draining one, it swaps")

    def test_a_service_that_doesnt_drain_isnt_swapped(self):
        self.old.drains = False
        self.update("c2", Fake("c2"))
        with mock.patch.object(service_tools.threading, "Thread") as t:
            self.s._maybe_swap("svc", self.old)
        t.assert_not_called()

    def test_a_call_refused_for_draining_goes_to_the_new(self):
        new = Fake("c2")
        self.update("c2", new)
        route = next(iter(self.s.routes))
        self.old.drained = True   # drained between its lookup and its request
        with self.s.lock:
            self.s.children["svc"] = new
        with mock.patch.object(self.s, "_lookup", side_effect=[(self.s.routes[route], self.old),
                                                               (self.s.routes[route], new)]):
            res = self.s.call(route, {})
        self.assertIn("from c2", res["content"][1]["text"])


    def test_a_service_stopped_during_the_swap_stays_stopped(self):
        new = Fake("c2")
        self.update("c2", new)
        real = new.handshake

        def stopped_meanwhile(t):
            self.s._stop_service("svc", "withdrawn")
            real(t)
        new.handshake = stopped_meanwhile
        self.s._swap("svc", "c2")
        self.assertNotIn("svc", self.s.children)
        self.assertTrue(new.stopped)

    def test_an_idle_session_takes_an_installed_update_up(self):
        self.update("c2", Fake("c2"))
        with mock.patch.object(self.s, "_maybe_swap") as m:
            self.s._tick(False)
        m.assert_called_once_with("svc", self.old)

    def test_a_tool_the_new_version_dropped_is_no_longer_served(self):
        self.update("c2", Fake("c2", tools=("b",)))
        self.s._swap("svc", "c2")
        dropped = next(served for served in ("svc__a",))
        self.assertNotIn(dropped, self.s.routes)
        self.assertTrue(self.s.owns(dropped), "still the relay's: it says no longer served, not no such tool")
        self.assertEqual(self.s.call(dropped, {})["content"][0]["text"],
                         service_tools._("{tool} is no longer served", tool=dropped))

    def test_holds_moved_not_closed(self):
        r, w = os.pipe()
        os.close(w)
        self.s.held["svc"] = r
        self.update("c2", Fake("c2"))
        self.s._swap("svc", "c2")
        self.assertEqual(self.s.draining["svc"]["held"], r, "the draining child keeps its hold")
        os.fstat(r)   # still open
        self.s._end_drain("svc")
        with self.assertRaises(OSError):
            os.fstat(r)


class Removal(Base):
    def test_an_unreadable_entry_isnt_a_removal(self):
        self.entry = None   # entries() leaves it out, but its file is there
        self.assertIsNone(self.s._withdrawn("svc"))

    def test_a_gone_file_is(self):
        self.entry = None
        (self.dir / "svc.yaml").unlink()
        self.assertIsNotNone(self.s._withdrawn("svc"))


class Project(Base):
    def test_a_first_reading_that_failed_is_taken_as_its_version(self):
        child = Fake(None, kind="project")
        with self.s.lock:
            self.s.children = {"proj-svc": child}
        with mock.patch.object(self.s, "_head", return_value="h1"), mock.patch.object(self.s, "_maybe_swap") as m:
            self.s._tick(False)
        self.assertEqual(child.version, "h1")
        m.assert_not_called()

    def test_a_failed_read_changes_nothing(self):
        child = Fake("h1", kind="project")
        with self.s.lock:
            self.s.children = {"proj-svc": child}
        with mock.patch.object(self.s, "_head", return_value=None), mock.patch.object(self.s, "_maybe_swap") as m:
            self.s._tick(False)
        m.assert_not_called()


class Drain(Base):
    def setUp(self):
        super().setUp()
        self.update("c2", Fake("c2"))
        self.s._swap("svc", "c2")

    def test_gone_by_itself_frees_its_slot(self):
        self.old.dead = True
        self.s._tick(False)
        self.assertNotIn("svc", self.s.draining)

    def test_out_of_time_is_stopped(self):
        self.s.draining["svc"]["deadline"] = time.monotonic() - 1
        self.s._tick(False)
        self.assertTrue(self.old.stopped)
        self.assertNotIn("svc", self.s.draining)

    def test_withdrawn_at_its_own_commit_is_stopped_at_once(self):
        with mock.patch("service_withdrawn.blocks", lambda e: "unsafe" if e["commit"] == "c1" else None):
            self.s._tick(False)
        self.assertTrue(self.old.stopped)
        self.assertFalse(self.s.children["svc"].stopped, "the new one runs another commit")

    def test_a_removed_service_stops_both(self):
        self.entry = None
        (self.dir / "svc.yaml").unlink()
        self.s._tick(True)
        self.assertTrue(self.old.stopped)
        self.assertNotIn("svc", self.s.children)

    def test_the_sessions_end_stops_the_draining_one_too(self):
        self.s.stop()
        self.assertTrue(self.old.stopped)


class Park(Base):
    def setUp(self):
        super().setUp()
        for name in ("_reconsume", "_head"):
            p = mock.patch.object(self.s, name, lambda *a: None)
            p.start()
            self.addCleanup(p.stop)
        self.old.idle = service_tools.IDLE_S + 1
        self.served = next(iter(self.s.routes))

    def test_an_idle_server_is_told_to_drain_and_its_tools_stay_listed(self):
        before = self.s.tools()
        self.s._tick(False)
        self.assertTrue(self.old.drain_seen.wait(5))
        self.assertFalse(self.old.stopped, "it exits by itself, once it has finished")
        self.assertEqual(self.s.tools(), before)
        self.assertEqual(self.told, [])
        self.old.dead = True
        self.s._tick(False)
        self.assertNotIn("svc", self.s.draining)
        self.assertIsInstance(self.s.children["svc"], service_tools.Parked)

    def test_the_next_call_starts_one(self):
        self.s._tick(False)
        self.next.append(Fake("c1"))
        for held in (True, False):
            with self.subTest(held=held), mock.patch.object(
                    self.s.tasks, "reserve", self.s.tasks.reserve if held else (lambda held: None)):
                res = self.s.call(self.served, {})
                self.assertIn("from c1", res["content"][1]["text"])
        self.assertEqual(self.next, [], "one start serves both")
        self.assertEqual(self.old.calls, [])

    def test_a_call_that_took_it_just_before_goes_to_a_new_one(self):
        for held in (True, False):
            with self.subTest(held=held):
                old, new = Fake("c1"), Fake("c1")
                old.drained = True
                self.s.children["svc"] = service_tools.Parked(old)
                self.next.append(new)
                first = iter([(("svc", "a"), old)])
                real = self.s._lookup
                with mock.patch.object(self.s, "_lookup", lambda t: next(first, None) or real(t)), \
                        mock.patch.object(self.s.tasks, "reserve",
                                          self.s.tasks.reserve if held else (lambda held: None)):
                    res = self.s.call(self.served, {})
                self.assertFalse(res["isError"], res)
                self.assertEqual(new.calls, ["a"])

    def test_not_parked_while_used_or_without_drain_or_with_a_task_or_one_leaving(self):
        def stays():
            self.s._tick(False)
            self.assertIs(self.s.children["svc"], self.old)
        self.old.idle = 5
        stays()
        self.old.idle = service_tools.IDLE_S + 1
        self.old.drains = False
        stays()
        self.old.drains = True
        with mock.patch.object(self.s.tasks, "open_for", lambda n: True):
            stays()
        self.s.draining["svc"] = {"child": Fake("c0"), "held": None, "commit": "c0", "deadline": time.monotonic() + 99}
        stays()

    def test_its_hold_moves_and_is_closed_once(self):
        r, w = os.pipe()
        self.addCleanup(os.close, w)
        self.s.held["svc"] = r
        self.s._tick(False)
        self.assertEqual(self.s.held, {})
        os.fstat(r)
        self.old.dead = True
        self.s._tick(False)
        with self.assertRaises(OSError):
            os.fstat(r)

    def test_a_new_version_is_taken_up_over_a_parked_one(self):
        self.s._tick(False)
        self.old.dead = True
        new = Fake("c2", tools=("a", "b"))
        self.update("c2", new)
        self.s._tick(False)
        end = time.monotonic() + 5
        while self.s.children["svc"] is not new and time.monotonic() < end:
            time.sleep(0.01)
        self.assertIs(self.s.children["svc"], new)
        self.assertTrue(any(n.endswith("__b") for n in self.s.routes))
        self.s._tick(False)   # started for its tool list alone: it doesn't stay for half an hour
        self.assertIsInstance(self.s.children["svc"], service_tools.Parked)
        self.assertTrue(new.drain_seen.wait(5))

    def test_the_session_ends_and_a_removal_with_one_parked(self):
        self.s._tick(False)
        self.entry = None
        (self.dir / "svc.yaml").unlink()
        self.s._recheck_once()
        self.assertTrue(self.old.stopped)
        self.assertNotIn("svc", self.s.children)
        self.s.children["svc"] = service_tools.Parked(self.old)
        self.s.stop()


class Now:
    """threading.Thread that runs its target at start(): an admission's thread, in the test's own."""
    def __init__(self, target, args=(), daemon=None):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)


class Reconsume(Base):
    """What the project consumes, taken up while the session runs (step 12)."""
    def setUp(self):
        super().setUp()
        self.consumes = ["svc"]
        self.callers = None
        self.allowed = ["svc"]
        self.index = lambda: {"proj": {"consumes": [{"contract": "service", "from": n, "v": 1} for n in self.consumes]}}
        for p in (mock.patch.object(self.s, "_index", lambda: self.index()),
                  mock.patch("service_index.consumed", lambda *a, **k: ([self.svc(n) for n in self.allowed], [])),
                  mock.patch("service_index.services", lambda *a, **k: {n: self.svc(n) for n in ("svc", "two")}),
                  mock.patch.object(service_tools.threading, "Thread", Now)):
            p.start()
            self.addCleanup(p.stop)

    def svc(self, name):
        s = Svc(name)
        s.callers = self.callers
        return s

    def test_a_service_consumed_since_is_started_and_the_client_told(self):
        self.consumes, self.allowed = ["svc", "two"], ["svc", "two"]
        self.next.append(Fake("t1", tools=("b",)))
        self.s._reconsume()
        self.assertIn("two", self.s.children)
        self.assertIn(("two", "b"), self.s.routes.values())
        self.assertEqual(self.told, [1])
        self.s._reconsume()
        self.assertEqual(self.told, [1], "started once")

    def test_no_longer_consumed_is_stopped(self):
        self.consumes, self.allowed = [], []
        self.s._reconsume()
        self.assertTrue(self.old.stopped)
        self.assertNotIn("svc", self.s.children)
        self.assertEqual(self.told, [1])

    def test_a_callers_list_without_the_project_stops_it(self):
        self.callers, self.allowed = ["other"], []
        self.s._reconsume()
        self.assertTrue(self.old.stopped)

    def test_an_index_that_cant_be_read_changes_nothing(self):
        self.index = lambda: None
        self.allowed = []
        self.s._reconsume()
        self.assertFalse(self.old.stopped)

    def test_a_service_that_cant_be_read_just_now_keeps_running(self):
        self.allowed = []   # consumed() leaves it out (its manifest mid-edit), its consumes entry is still there
        with mock.patch("service_index.services", lambda *a, **k: {}):
            self.s._reconsume()
        self.assertFalse(self.old.stopped)

    def test_a_failed_start_waits_until_it_leaves_and_comes_back(self):
        self.consumes, self.allowed = ["svc", "two"], ["svc", "two"]
        self.next.append(Fake("t1", start_fails=True))
        self.s._reconsume()
        self.s._reconsume()   # not again: nothing left in self.next would raise here
        self.assertNotIn("two", self.s.children)
        self.consumes, self.allowed = ["svc"], ["svc"]
        self.s._reconsume()
        self.consumes, self.allowed = ["svc", "two"], ["svc", "two"]
        self.next.append(Fake("t2"))
        self.s._reconsume()
        self.assertIn("two", self.s.children)

    def dormant(self, why=None):
        s = service_tools.Services("proj", None, why_later=lambda: why)
        told = []
        s.on_tools_changed = lambda: told.append(1)
        s._child = lambda _s: self.next.pop(0)
        p = mock.patch.object(s, "_index", lambda: self.index())
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(s.stop)
        return s, told

    def test_a_project_that_consumes_nothing_asks_nothing(self):
        self.consumes, self.allowed = [], []
        s, told = self.dormant("confined here")
        with mock.patch("hubconf.projects", lambda: self.index()), \
                mock.patch("runtime_ports.session_runtime", side_effect=AssertionError("the process tree walked")), \
                mock.patch.object(service_tools.Services, "_timer", lambda self: None):
            self.assertFalse(s.listed())
            s._reconsume()
        self.assertFalse(s.listed(), "no services tool, no checks")
        self.assertEqual(told, [])

    def test_a_dormant_session_that_may_serve_starts_what_it_now_consumes(self):
        s, told = self.dormant(None)
        s.started = True
        self.consumes, self.allowed = ["two"], ["two"]
        self.next.append(Fake("t1", tools=("b",)))
        s._reconsume()
        self.assertIn(("two", "b"), s.routes.values())
        self.assertTrue(s.listed())
        self.assertEqual(told, [1, 1], "once for the services tool, once for the service's tools")

    def test_a_dormant_session_that_may_not_serve_says_why(self):
        s, told = self.dormant("confined here")
        s.started = True
        self.consumes = ["two"]
        with mock.patch("service_index.consumed", lambda *a, **k: ([], ["two: proj is not among its callers"])):
            s._reconsume()   # refused, too: the checks run all the same
        self.assertEqual((s.why_not, s.children), ("confined here", {}), "nothing started")
        self.assertTrue(s.listed(), "the services tool says why")
        self.assertEqual(told, [1])

    def test_a_start_finished_after_the_session_ended_is_stopped(self):
        late = Fake("t1")
        self.next.append(late)
        real = late.handshake

        def ended_meanwhile(t):
            self.s.stop()
            real(t)
        late.handshake = ended_meanwhile
        self.s._start_one(self.svc("two"), time.monotonic() + 5)
        self.assertNotIn("two", self.s.children)
        self.assertTrue(late.stopped)

    def test_a_service_back_again_loses_its_stopped_note(self):
        self.consumes, self.allowed = [], []
        self.s._reconsume()
        self.assertIn("svc", self.s.status())
        self.consumes, self.allowed = ["svc"], ["svc"]
        self.next.append(Fake("c1"))
        self.s._reconsume()
        self.assertEqual(self.s.gone, {})


class Manifests(unittest.TestCase):
    def test_the_v2_and_v3_examples_are_valid_and_drain_is_read_from_v3_only(self):
        import service_index
        import service_manifest
        root = pathlib.Path(__file__).resolve().parents[1] / "contracts" / "fixtures"
        for v in (2, 3):
            doc, errs = service_manifest.parse((root / f"service-manifest.v{v}.example.yaml").read_text())
            self.assertEqual(errs + service_manifest.problems(doc), [], v)
            self.assertEqual(service_index.drain_of(doc), v == 3)
        self.assertFalse(service_index.drain_of({"v": 2, "drain": True}))


class Child(unittest.TestCase):
    def test_idle_counts_from_the_last_request_and_not_while_one_waits(self):
        import threading
        d = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        code = ("import sys, json, time\nfor l in sys.stdin:\n m = json.loads(l)\n time.sleep(0.6)\n"
                " print(json.dumps({'jsonrpc': '2.0', 'id': m['id'], 'result': {}}), flush=True)\n")
        c = mcp_relay.Child("x", [sys.executable, "-c", code], d, {}, d / "log")
        c.start()
        self.addCleanup(c.stop)
        c.used -= 100
        self.assertGreater(c.idle_s(), 99)
        t = threading.Thread(target=c.request, args=("ping", {}, 10))
        t.start()
        time.sleep(0.2)
        self.assertEqual(c.idle_s(), 0.0)
        t.join()
        self.assertLess(c.idle_s(), 5)

    def test_no_request_after_the_drain_notice(self):
        c = mcp_relay.Child("x", ["true"], pathlib.Path("/"), {}, pathlib.Path("/dev/null"))
        sent = []
        c._send = lambda msg: sent.append(msg.get("method"))
        c.drain()
        with self.assertRaises(mcp_relay.Draining):
            c.request("tools/call", {}, 1)
        self.assertEqual(sent, [mcp_relay.DRAIN])


if __name__ == "__main__":
    unittest.main()
