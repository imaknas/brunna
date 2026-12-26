"""Both eras of MCP toward a service (docs/design/service-ecosystem.md step 13a): bin/mcp_relay.py's probe, its every
outcome and the era kept per version, and bin/service_tools.py's MRTR on a call, against a stand-in server
(tests/fixtures/mcp_child.py).

    bin/py -m unittest tests.test_mcp_eras
"""
import json
import os
import pathlib
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
import mcp_relay  # noqa: E402
import service_tools  # noqa: E402

CHILD = ROOT / "tests" / "fixtures" / "mcp_child.py"


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.logf = self.dir / "child.log"
        self.era = self.dir / "eras" / "svc@c1.json"

    def child(self, mode, era_file=True, **env):
        c = mcp_relay.Child("svc", [sys.executable, str(CHILD), mode], self.dir,
                            {"PATH": os.environ.get("PATH", ""), "CHILD_LOG": str(self.logf), **env},
                            self.dir / "svc.mcp.log")
        c.era_file = self.era if era_file else None
        self.addCleanup(c.stop)
        return c

    def seen(self):
        return [json.loads(x) for x in self.logf.read_text().splitlines()] if self.logf.exists() else []

    def kept(self):
        return json.loads(self.era.read_text()) if self.era.exists() else None


class Probe(Base):
    def test_a_modern_child_is_served_modern_with_its_capabilities(self):
        c = self.child("modern")
        c.start()
        c.handshake(10)
        self.assertEqual((c.era, c.protocol, c.how), ("modern", "2026-07-28", "probed"))
        self.assertIn("io.modelcontextprotocol/tasks", c.caps["extensions"], "its capabilities kept on the child")
        self.assertEqual([t["name"] for t in c.tools][:4], ["echo", "state", "loop", "asks"])
        seen = self.seen()
        self.assertEqual([m["method"] for m in seen], ["server/discover", "tools/list"], "no initialize")
        for m in seen:
            self.assertEqual(m["meta"]["io.modelcontextprotocol/protocolVersion"], "2026-07-28")
            self.assertEqual(m["meta"]["io.modelcontextprotocol/clientCapabilities"], {}, "brunna declares nothing")
        self.assertEqual(self.kept()["era"], "modern")

    def test_a_refused_probe_is_legacy_on_the_same_connection(self):
        for mode in ("legacy", "empty"):
            with self.subTest(mode):
                self.logf.unlink(missing_ok=True)
                self.era.unlink(missing_ok=True)
                c = self.child(mode)
                c.start()
                c.handshake(10)
                self.assertEqual((c.era, c.how), ("legacy", "probed"))
                seen = self.seen()
                self.assertEqual([m["method"] for m in seen],
                                 ["server/discover", "initialize", "notifications/initialized", "tools/list"])
                self.assertEqual(len({m["pid"] for m in seen}), 1, "one connection")
                self.assertIsNone(seen[1]["meta"], "no modern _meta in the legacy era")
                self.assertEqual(self.kept(), {"era": "legacy"})
                c.stop()

    def test_32022_is_reported_never_a_fallback(self):
        c = self.child("unsupported")
        c.start()
        with self.assertRaises(mcp_relay.ChildError) as e:
            c.handshake(10)
        self.assertEqual(e.exception.code, -32022)
        self.assertIn("2099-01-01", str(e.exception))
        self.assertEqual([m["method"] for m in self.seen()], ["server/discover"], "no initialize after it")
        self.logf.unlink()
        d = self.child("unsupported")
        d.start()
        with self.assertRaises(mcp_relay.ChildError):
            d.handshake(10)
        self.assertEqual(len({m["pid"] for m in self.seen()}), 1, "the kept -32022 is probed again on the same start")

    def test_a_discover_result_at_no_version_brunna_speaks_is_reported_never_a_fallback(self):
        c = self.child("future")
        c.start()
        with self.assertRaises(mcp_relay.ChildError) as e:
            c.handshake(10)
        self.assertIn("2099-01-01", str(e.exception))
        self.assertEqual([m["method"] for m in self.seen()], ["server/discover"], "no initialize after it")
        self.assertIsNone(self.kept())

    def test_a_child_that_exits_on_the_probe_is_started_again_as_legacy_and_kept(self):
        c = self.child("exits")
        c.start()
        c.handshake(10)
        self.assertEqual((c.era, c.how), ("legacy", "exited"))
        seen = self.seen()
        self.assertEqual(len({m["pid"] for m in seen}), 2)
        self.assertEqual(seen[0]["method"], "server/discover")
        self.assertEqual(seen[1]["method"], "initialize")
        self.assertEqual(self.kept(), {"era": "legacy"}, "deterministic for its version: kept")
        self.logf.unlink()
        d = self.child("exits")
        d.start()
        d.handshake(10)
        self.assertEqual(d.how, "cached")
        self.assertEqual(len({m["pid"] for m in self.seen()}), 1, "started once, not twice")

    def test_a_silent_child_is_started_again_never_sent_initialize_and_its_silence_not_kept(self):
        c = self.child("silent")
        c.start()
        t = time.monotonic()
        c.handshake(1.0)
        self.assertLess(time.monotonic() - t, 5)
        self.assertEqual((c.era, c.how), ("legacy", "silent"))
        seen = self.seen()
        first, second = seen[0]["pid"], next(m["pid"] for m in seen if m["pid"] != seen[0]["pid"])
        self.assertEqual([m["method"] for m in seen if m["pid"] == first], ["server/discover"],
                         "the connection that read the probe is never sent initialize")
        self.assertEqual([m["method"] for m in seen if m["pid"] == second][0], "initialize")
        self.assertIsNone(self.kept(), "silence is probed again at the next start")
        self.assertTrue(c.alive())
        self.assertEqual(c.request("tools/call", {"name": "echo", "arguments": {}}, 5)["content"][0]["text"],
                         "echo answered", "the restarted process serves")

    def test_a_kept_era_skips_the_probe(self):
        c = self.child("modern")
        c.start()
        c.handshake(10)
        self.logf.unlink()
        d = self.child("modern")
        d.start()
        d.handshake(10)
        self.assertEqual((d.era, d.how), ("modern", "cached"))
        self.assertEqual(d.caps, c.caps, "the capabilities are kept with the era")
        self.assertEqual([m["method"] for m in self.seen()], ["tools/list"])

    def test_a_kept_era_that_fails_is_dropped_and_probed_again(self):
        for kept, mode in (({"era": "legacy"}, "modern"),
                           ({"era": "modern", "protocol": "2026-07-28", "caps": {}}, "legacy"),
                           ({"era": "modern", "supported": ["2099-01-01"]}, "legacy")):   # a -32022 kept
            with self.subTest(mode=mode, kept=kept):
                self.logf.unlink(missing_ok=True)
                self.era.parent.mkdir(parents=True, exist_ok=True)
                self.era.write_text(json.dumps(kept))
                c = self.child(mode)
                c.start()
                c.handshake(10)
                self.assertEqual((c.era, c.how), (mode, "probed"))
                self.assertEqual(self.kept()["era"], mode)
                c.stop()

    def test_an_unreadable_kept_era_is_no_entry(self):
        self.era.parent.mkdir(parents=True)
        self.era.write_text("{not json")
        c = self.child("legacy")
        c.start()
        c.handshake(10)
        self.assertEqual(c.how, "probed")
        self.assertEqual(self.kept(), {"era": "legacy"})

    def test_where_an_era_is_kept(self):
        with mock.patch.object(service_tools.hubconf, "STATE", self.dir):
            self.assertEqual(service_tools.era_file("svc", "abc"), self.dir / "services" / "eras" / "svc@abc.json")
            self.assertEqual(service_tools.era_file("own", None), self.dir / "services" / "eras" / "own.json")


class Check(Base):
    def test_service_check_names_a_server_silent_to_the_probe(self):
        import importlib.machinery
        import importlib.util
        loader = importlib.machinery.SourceFileLoader("svccmd_eras", str(ROOT / "bin" / "service-cmd.py"))
        spec = importlib.util.spec_from_loader("svccmd_eras", loader)
        m = importlib.util.module_from_spec(spec)
        loader.exec_module(m)
        c = self.child("silent", era_file=False)
        c.start()
        c.handshake(1.0)
        line = m.era_line(c)
        self.assertIn("-32601", line)
        self.assertIn("server/discover", line)
        d = self.child("legacy", era_file=False)
        d.start()
        d.handshake(10)
        self.assertNotIn("-32601", m.era_line(d), "one that answers isn't named")


class Mrtr(Base):
    def setUp(self):
        super().setUp()
        self.c = self.child("modern")
        self.c.start()
        self.c.handshake(10)
        self.logf.unlink()

    def test_a_state_only_input_required_is_retried_with_its_state(self):
        res = service_tools.call_tool(self.c, "svc", "state", {})
        self.assertEqual(res["content"][0]["text"], "state answered")
        self.assertEqual([m["state"] for m in self.seen()], [None, "s1"])

    def test_the_calling_session_is_in_every_try_beside_the_era_s_own_meta(self):
        sent, real = [], self.c._send
        self.c._send = lambda msg: (sent.append(msg), real(msg))
        service_tools.call_tool(self.c, "svc", "state", {}, session="s-1")
        service_tools.call_tool(self.c, "svc", "echo", {})
        metas = [m["params"]["_meta"] for m in sent]
        self.assertEqual([m.get(service_tools.M_CALLER_SESSION) for m in metas], ["s-1", "s-1", None])
        self.assertTrue(all(mcp_relay.M_VERSION in m for m in metas))

    def test_at_most_three_retries(self):
        res = service_tools.call_tool(self.c, "svc", "loop", {})
        self.assertTrue(res["isError"])
        self.assertEqual(len(self.seen()), 1 + service_tools.MRTR_TRIES)

    def test_one_asking_the_user_ends_as_a_tool_error(self):
        res = service_tools.call_tool(self.c, "svc", "asks", {})
        self.assertTrue(res["isError"])
        self.assertIn("elicitation", res["content"][0]["text"])
        self.assertEqual(len(self.seen()), 1, "not retried")

    def test_a_legacy_child_s_call_is_as_before(self):
        d = self.child("legacy", era_file=False)
        d.start()
        d.handshake(10)
        self.assertEqual(service_tools.call_tool(d, "svc", "echo", {}),
                         {"content": [{"type": "text", "text": "echo answered"}]})


class LateStart(Base):
    def test_a_child_silent_at_first_is_routed_when_it_comes_up_and_the_client_told(self):
        s = service_tools.Services("proj", None)
        svc = mock.Mock()
        svc.name = "svc"
        told = []
        s.on_tools_changed = lambda: told.append(1)
        s._child = lambda _s: self.child("silent", SLOW_INIT="1.5")
        for p in (mock.patch.object(service_tools, "START_S", 2.0),
                  mock.patch.object(s, "_consumed", lambda _p: ([svc], [])),
                  mock.patch.object(s, "_timer", lambda: None)):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(s.stop)
        s.start()
        self.assertEqual(s.routes, {}, "not up by start()'s wait")
        end = time.monotonic() + 10
        while not s.routes and time.monotonic() < end:
            time.sleep(0.1)
        self.assertIn("svc", {n for n, _t in s.routes.values()})
        self.assertEqual(told, [1])


if __name__ == "__main__":
    unittest.main()
