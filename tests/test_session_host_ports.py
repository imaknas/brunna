"""The session-host port (bin/session_host_ports.py, docs/design/session-hosts.md step 1): adapters found by name,
capabilities inferred from what an adapter implements, a version used only once its checks passed, every call caught per
host, and doctor's rows (none in use is a state).

    bin/py -m unittest tests.test_session_host_ports
"""
import io
import json
import pathlib
import shutil
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
import conformance  # noqa: E402
import hubconf  # noqa: E402
import session_host_fake as fake  # noqa: E402
import session_host_ports as shp  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        fake.reset()
        self.addCleanup(fake.reset)
        self.state = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.state, ignore_errors=True)
        p = mock.patch.object(hubconf, "STATE", self.state)
        p.start()
        self.addCleanup(p.stop)

    def checked(self, name="fake"):
        conformance.host_record(conformance.host_run(name))


class Adapters(Base):
    def test_found_by_name_and_the_fake_is_not_offered(self):
        self.assertIs(shp.module("fake"), fake)
        self.assertNotIn("fake", shp.adapters())
        self.assertIn("fake", shp.adapters(listed_only=False))
        self.assertNotIn("ports", shp.adapters(listed_only=False))

    def test_no_adapter_and_odd_names_are_key_errors(self):
        for name in ("nosuch", "ports", "../x", "_x", ""):
            with self.assertRaises(KeyError, msg=name):
                shp.module(name)

    def test_capabilities_are_what_it_implements(self):
        self.assertEqual(shp.capabilities("fake"), {"panes", "annotate", "notify", "report"})

    def test_a_capability_half_implemented_is_a_bug(self):
        half = types.ModuleType("session_host_half")
        half.available, half.version, half.wake = (lambda: None), (lambda: "1.0"), (lambda p, t: True)
        with mock.patch.dict(sys.modules, {"session_host_half": half}):
            with self.assertRaises(shp.MissingFunctions):
                shp.load("half")

    def test_a_capability_it_lacks_is_unsupported_in_words(self):
        with self.assertRaises(shp.Unsupported) as e:
            shp.load("fake", ("wake",))
        self.assertIn("fake", str(e.exception))

    def test_configured_reads_the_settings(self):
        with mock.patch.object(hubconf, "get", lambda k, d=None: ["fake", "fake", 3, "x"] if k == "session_hosts" else d):
            self.assertEqual(shp.configured(), ["fake", "x"])
        with mock.patch.object(hubconf, "get", lambda k, d=None: {"fake": 1} if k == "session_hosts" else d):
            self.assertEqual(shp.configured(), [])

    def test_a_claimed_state_outside_the_platforms_words_is_unknown(self):
        self.assertEqual(shp.checked_state("busy"), "busy")
        self.assertEqual(shp.checked_state("working"), "unknown")


class Gate(Base):
    def test_an_unchecked_version_is_off_and_says_how_to_check(self):
        why = shp.reads_off("fake")
        self.assertIn("1.0.0", why)
        self.assertIn("conformance.py host fake", why)
        self.assertEqual(shp.call("fake", "panes", "panes"), (None, why))

    def test_a_checked_version_is_used(self):
        self.checked()
        self.assertIsNone(shp.reads_off("fake"))
        fake.PANES.append(shp.HostPane("p1", cwd="/w/a"))
        got, why = shp.call("fake", "panes", "panes")
        self.assertEqual((got, why), ([shp.HostPane("p1", cwd="/w/a")], None))

    def test_a_failed_version_is_off(self):
        fake.BROKEN = True
        doc = conformance.host_run("fake")
        self.assertEqual(conformance.verdict(doc), "fail")
        self.assertEqual(doc["checks"]["panes-read"]["tries"], 2, "a function check runs once more")
        conformance.host_record(doc)
        fake.BROKEN = False
        self.assertIn("failed its checks", shp.reads_off("fake"))

    def test_a_new_version_is_checked_again(self):
        self.checked()
        with mock.patch.object(fake, "VERSION", "1.1.0"):
            self.assertIn("1.1.0", shp.reads_off("fake"))

    def test_unreachable_is_said_and_never_raises(self):
        self.checked()
        fake.UNAVAILABLE = "no server running"
        self.assertEqual(shp.reads_off("fake"), "no server running")
        self.assertEqual(shp.call("fake", "panes", "panes"), (None, "no server running"))
        self.assertIn("no session host adapter", shp.reads_off("nosuch"))

    def test_a_host_that_fails_mid_call_is_caught(self):
        self.checked()
        fake.BROKEN = True
        got, why = shp.call("fake", "panes", "panes")
        self.assertIsNone(got)
        self.assertIn("can't be read", why)
        with mock.patch.object(fake, "notify", side_effect=ValueError("text of a pane")):
            got, why = shp.call("fake", "notify", "notify", "t", "b")
        self.assertIsNone(got)
        self.assertIn("ValueError", why)
        self.assertNotIn("text of a pane", why, "an adapter's error is said by kind")

    def test_a_capability_it_lacks_is_not_called(self):
        self.checked()
        got, why = shp.call("fake", "wake", "wake", "p1", "x")
        self.assertIsNone(got)
        self.assertIn("fake", why)

    def test_a_version_that_isnt_one_is_never_a_file_name(self):
        self.assertIsNone(conformance.host_results_file("fake", "../../x"))
        with mock.patch.object(fake, "VERSION", "../../x"), self.assertRaises(RuntimeError):
            conformance.host_run("fake")


class Features(Base):
    def test_nothing_is_built_yet_and_what_it_lacks_is_off(self):
        rows = {f: (s, m) for f, s, m in shp.feature_table("fake")}
        states = [s for s, _m in rows.values()]
        self.assertNotIn("ok", states, "step 1 builds no feature")
        self.assertEqual(states.count("off"), 1, "the fake has no watch")
        self.assertIn("unbuilt", states)

    def test_a_built_capability_is_available(self):
        with mock.patch.object(shp, "BUILT", {"panes"}):
            self.assertEqual(shp.feature_table("fake")[0][1], "ok")


class Doctor(Base):
    def rows(self, hosts):
        import importlib.machinery
        import importlib.util
        loader = importlib.machinery.SourceFileLoader("agenthub_for_test", str(ROOT / "bin" / "agenthub"))
        spec = importlib.util.spec_from_loader("agenthub_for_test", loader)
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)
        out = []
        with mock.patch.object(hubconf, "get", lambda k, d=None: hosts if k == "session_hosts" else d):
            mod.doctor_session_hosts(lambda level, text, hint="": out.append((level, text)))
        return out

    def test_none_in_use_is_one_info_row(self):
        rows = self.rows([])
        self.assertEqual([lvl for lvl, _t in rows], ["info"])

    def test_an_unknown_name_is_bad(self):
        self.assertEqual(self.rows(["nosuch"])[0][0], "bad")

    def test_unchecked_is_no_route_and_checked_lists_the_features(self):
        self.assertEqual(self.rows(["fake"])[0][0], "info")
        self.checked()
        rows = self.rows(["fake"])
        self.assertEqual(rows[0][0], "ok")
        self.assertEqual(len(rows), 1 + len(shp.features()))


class ConformanceCli(Base):
    def test_host_form_reports_and_records(self):
        out = io.StringIO()
        with mock.patch("sys.stdout", out), mock.patch.object(hubconf, "worktree_lookup", lambda: None):
            self.assertEqual(conformance.main(["host", "fake"]), 0)
        self.assertIn("fake 1.0.0: pass", out.getvalue())
        doc = json.loads((self.state / "session-host-conformance" / "fake" / "1.0.0.json").read_text())
        self.assertEqual(doc["checks"]["panes-read"]["state"], "pass")

    def test_report_only_records_nothing(self):
        with mock.patch("sys.stdout", io.StringIO()):
            self.assertEqual(conformance.main(["host", "fake", "--report"]), 0)
        self.assertFalse((self.state / "session-host-conformance").exists())

    def test_no_adapter_is_said(self):
        err = io.StringIO()
        with mock.patch("sys.stderr", err):
            self.assertEqual(conformance.main(["host", "nosuch", "--report"]), 1)
        self.assertIn("nosuch", err.getvalue())


if __name__ == "__main__":
    unittest.main()
