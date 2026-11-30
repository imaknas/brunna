"""A new version taken up by a session already open (bin/service_tools.py, docs/design/service-ecosystem.md step 11):
the relay's swap and drain, with fake children (no service is started).

    bin/py -m unittest tests.test_service_drain
"""
import pathlib
import sys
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
        self.calls = []
        self.log = "x"

    def start(self):
        if self.start_fails:
            raise RuntimeError("won't start")

    def handshake(self, _t):
        pass

    def alive(self):
        return not self.dead and not self.stopped

    def stop(self):
        self.stopped = True

    def drain(self):
        self.drained = True

    def request(self, method, params, timeout, while_waiting=None):
        if self.drained:
            raise mcp_relay.Draining("draining")
        self.calls.append(params["name"])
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
        self.assertTrue(self.old.drained)
        self.assertIs(self.s.draining["svc"]["child"], self.old)
        self.assertEqual(self.told, [], "the same tools: the client isn't told")
        res = self.s.call("svc__a" if "svc__a" in self.s.routes else next(iter(self.s.routes)), {})
        self.assertIn("from c2", res["content"][1]["text"])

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
        with mock.patch.object(service_tools.threading, "Thread") as t:
            self.s._maybe_swap("svc", self.old)
        t.assert_not_called()

    def test_one_draining_at_most_and_a_floor_between_swaps(self):
        self.update("c2", Fake("c2"))
        self.s._swap("svc", "c2")
        self.update("c3", Fake("c3"))
        self.s._swap("svc", "c3")
        self.assertEqual(self.s.children["svc"].version, "c2", "the next waits until the draining one has gone")
        self.s._end_drain("svc")
        self.s._swap("svc", "c3")
        self.assertEqual(self.s.children["svc"].version, "c2", "and the floor between swaps")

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
        self.s._tick(True)
        self.assertTrue(self.old.stopped)
        self.assertNotIn("svc", self.s.children)

    def test_the_sessions_end_stops_the_draining_one_too(self):
        self.s.stop()
        self.assertTrue(self.old.stopped)


class Child(unittest.TestCase):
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
