"""herdr as a session host (bin/session_host_herdr.py, docs/design/session-hosts.md step 2), against answers recorded
from herdr 0.9.5: its panes read from each running session's snapshot, only the operating system's folder, claims kept
as claims, any odd answer a HostUnknown in fixed words; the counts per project the status page, glance and brunna
surface show (counts only); the doctor row for rule 4.

    bin/py -m unittest tests.test_session_host_herdr
"""
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
import conformance  # noqa: E402
import conformance_session_host_herdr as checks  # noqa: E402
import hubconf  # noqa: E402
import session_host_fake as fake  # noqa: E402
import session_host_herdr as herdr  # noqa: E402
import session_host_ports as shp  # noqa: E402

SESSIONS = {"sessions": [
    {"default": True, "name": "default", "running": False, "socket_path": "/x/herdr.sock"},
    {"default": False, "name": "work", "running": True, "socket_path": "/x/sessions/work/herdr.sock"}]}


def pane(pid, fg, cwd=None, agent=None, status="unknown", session=None):
    p = {"agent_status": status, "cwd": cwd or fg, "foreground_cwd": fg, "pane_id": pid, "revision": 1,
         "tab_id": "w1:t1", "terminal_id": "term_1", "workspace_id": "w1"}
    if agent:
        p["agent"] = agent
    if session:
        p["agent_session"] = {"source": "herdr:claude", "agent": "claude", "kind": "id", "value": session}
    return p


def snap(panes, version="0.9.5"):
    return {"id": "cli:api:snapshot", "result": {"type": "session_snapshot", "snapshot": {
        "agents": [], "panes": panes, "protocol": 22, "version": version, "workspaces": []}}}


class Fake:
    """herdr's command line, answered from recorded JSON."""

    def __init__(self, sessions=SESSIONS, snapshots=None, version="herdr 0.9.5\n", rc=0):
        self.sessions, self.snapshots, self.version, self.rc, self.calls = sessions, snapshots or {}, version, rc, []

    def __call__(self, argv, **kw):
        self.calls.append((argv, kw))
        args = argv[1:]
        session = None
        if args[:1] == ["--session"]:
            session, args = args[1], args[2:]
        if args == ["--version"]:
            out = self.version
        elif args == ["session", "list", "--json"]:
            out = json.dumps(self.sessions)
        elif args == ["api", "snapshot"]:
            got = self.snapshots.get(session)
            out = got if isinstance(got, str) else json.dumps(got)
        else:
            raise AssertionError(argv)
        return subprocess.CompletedProcess(argv, self.rc, out, "")


class Base(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.object(herdr, "_exe", lambda: "/opt/bin/herdr"), mock.patch.object(hubconf, "lang_ui", lambda: "en")):
            p.start()
            self.addCleanup(p.stop)

    def herdr(self, **kw):
        f = Fake(**kw)
        p = mock.patch.object(herdr.subprocess, "run", f)
        p.start()
        self.addCleanup(p.stop)
        return f


class Adapter(Base):
    def test_it_is_an_adapter_with_panes_only(self):
        self.assertIs(shp.load("herdr"), herdr)
        self.assertEqual(shp.capabilities("herdr"), {"panes"})
        self.assertIn("herdr", shp.adapters())

    def test_panes_of_each_running_session_with_the_os_folder_and_claims(self):
        f = self.herdr(snapshots={"work": snap([
            pane("w1:p1", "/w/a", cwd="/etc", agent="claude", status="working", session="sid-1"),
            pane("w1:p2", "/w/b", status="idle")])})
        got = herdr.panes()
        self.assertEqual(got, [
            shp.HostPane("work/w1:p1", None, "/w/a", None, "claude", "busy", "sid-1"),
            shp.HostPane("work/w1:p2", None, "/w/b", None, None, "idle", None)])
        self.assertNotIn("/etc", repr(got), "the folder a program printed is never read")
        for argv, kw in f.calls:
            self.assertEqual(kw["timeout"], shp.CALL_TIMEOUT_S)
            self.assertFalse(any(k.startswith("HERDR_") for k in kw["env"]), "a pane's own variables never pick the session")

    def test_states_map_to_the_platforms_words(self):
        self.herdr(snapshots={"work": snap([pane(f"w1:p{i}", "/w", status=s) for i, s in
                                            enumerate(("working", "blocked", "idle", "done", "unknown", "odd"))])})
        self.assertEqual([p.claimed_state for p in herdr.panes()], ["busy", "waiting", "idle", "idle", "unknown", "unknown"])

    def test_a_path_session_identity_is_not_a_session_id(self):
        p = pane("w1:p1", "/w", agent="claude")
        p["agent_session"] = {"source": "s", "agent": "claude", "kind": "path", "value": "/some/file"}
        self.herdr(snapshots={"work": snap([p])})
        self.assertIsNone(herdr.panes()[0].claimed_session)

    def test_no_running_session_is_a_state(self):
        self.herdr(sessions={"sessions": [SESSIONS["sessions"][0]]})
        self.assertEqual(herdr.available(), "no herdr server is running")

    def test_not_installed(self):
        with mock.patch.object(herdr, "_exe", lambda: None):
            self.assertEqual(herdr.available(), "herdr is not installed")
            with self.assertRaises(shp.HostUnknown):
                herdr.panes()

    def test_odd_answers_are_host_unknown_in_fixed_words(self):
        for kw in ({"snapshots": {"work": "not json <secret pane text>"}}, {"snapshots": {"work": {"result": []}}},
                   {"rc": 1}, {"sessions": {"sessions": "x"}}):
            self.herdr(**kw)
            with self.assertRaises(shp.HostUnknown) as e:
                herdr.panes()
            self.assertNotIn("secret", str(e.exception))

    def test_a_session_that_cant_be_read_fails_the_whole_look(self):
        two = {"sessions": [{"name": "a", "running": True}, {"name": "b", "running": True}]}
        self.herdr(sessions=two, snapshots={"a": snap([pane("w1:p1", "/w")]), "b": "broken"})
        with self.assertRaises(shp.HostUnknown):
            herdr.panes()

    def test_a_session_name_that_isnt_plain_is_never_passed_on(self):
        self.herdr(sessions={"sessions": [{"name": "--evil", "running": True}, {"name": "a b", "running": True}]})
        self.assertEqual(herdr.running_sessions(), [])

    def test_too_many_sessions_are_said_not_half_read(self):
        many = {"sessions": [{"name": f"s{i}", "running": True} for i in range(herdr.MAX_SESSIONS + 1)]}
        self.herdr(sessions=many)
        with self.assertRaises(shp.HostUnknown):
            herdr.panes()

    def test_a_timeout_is_host_unknown(self):
        def slow(argv, **kw):
            raise subprocess.TimeoutExpired(argv, kw["timeout"])
        with mock.patch.object(herdr.subprocess, "run", slow), self.assertRaises(shp.HostUnknown):
            herdr.version()

    def test_remote_machines_are_not_read(self):
        with self.assertRaises(shp.HostUnknown):
            herdr.panes(machine="laptop")

    def test_version(self):
        self.herdr()
        self.assertEqual(herdr.version(), "0.9.5")
        self.herdr(version="something else\n")
        with self.assertRaises(shp.HostUnknown):
            herdr.version()


class Checks(Base):
    def outcomes(self):
        return {c.name: c.run() for c in checks.CHECKS}

    def test_a_good_herdr_passes(self):
        self.herdr(snapshots={"work": snap([pane("w1:p1", "/w", status="idle")])})
        self.assertEqual({n: o.state for n, o in self.outcomes().items()}, {"version-floor": "pass", "snapshot-shape": "pass"})

    def test_an_older_version_fails(self):
        self.herdr(version="herdr 0.9.4\n", snapshots={"work": snap([], version="0.9.4")})
        self.assertEqual(self.outcomes()["version-floor"].state, "fail")

    def test_a_snapshot_without_the_os_folder_fails(self):
        p = pane("w1:p1", "/w")
        del p["foreground_cwd"]
        self.herdr(snapshots={"work": snap([p])})
        self.assertEqual(self.outcomes()["snapshot-shape"].state, "fail")

    def test_a_snapshot_of_another_version_fails(self):
        self.herdr(snapshots={"work": snap([], version="0.9.6")})
        self.assertEqual(self.outcomes()["snapshot-shape"].state, "fail")


class Counts(unittest.TestCase):
    def setUp(self):
        fake.reset()
        self.addCleanup(fake.reset)
        shp.forget()
        self.addCleanup(shp.forget)
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        (self.tmp / "ws" / "a" / "sub").mkdir(parents=True)
        (self.tmp / "ws" / "b").mkdir(parents=True)
        docs = {"a": {"paths": {"workspace": str(self.tmp / "ws" / "a")}},
                "b": {"paths": {"workspace": str(self.tmp / "ws" / "b")}}}
        for p in (mock.patch.object(hubconf, "STATE", self.tmp / "state"), mock.patch.object(shp, "ALLOW_TEST_ONLY", True),
                  mock.patch.object(hubconf, "projects", lambda: docs), mock.patch.object(hubconf, "lang_ui", lambda: "en"),
                  mock.patch.object(hubconf, "get", lambda k, d=None: ["fake"] if k == "session_hosts" else d)):
            p.start()
            self.addCleanup(p.stop)

    def test_counted_per_project_by_the_registrys_folders(self):
        conformance.host_record(conformance.host_run("fake"))
        fake.PANES.extend([shp.HostPane("p1", cwd=str(self.tmp / "ws" / "a" / "sub"), claimed_kind="claude"),
                           shp.HostPane("p2", cwd=str(self.tmp / "ws" / "a")),
                           shp.HostPane("p3", cwd=str(self.tmp / "elsewhere"), claimed_kind="claude"),
                           shp.HostPane("p4", cwd=None)])
        got = shp.pane_counts()
        self.assertEqual(got, [{"host": "fake", "state": "ok", "why": None,
                                "projects": {"a": {"panes": 2, "agents": 1}},
                                "elsewhere": {"panes": 2, "agents": 1}}])
        self.assertNotIn("p1", json.dumps(got), "counts only: no pane's id or folder")
        self.assertNotIn(str(self.tmp), json.dumps(got))

    def test_a_host_not_read_is_off_with_why(self):
        got = shp.pane_counts()
        self.assertEqual(got[0]["state"], "off")
        self.assertIn("hasn't been checked", got[0]["why"])

    def test_none_in_use_is_nothing(self):
        with mock.patch.object(hubconf, "get", lambda k, d=None: d):
            self.assertEqual(shp.pane_counts(), [])

    def test_the_status_page_and_glance_carry_counts(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("gsp_for_test", ROOT / "bin" / "gen-status-page.py")
        gsp = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(gsp)
        conformance.host_record(conformance.host_run("fake"))
        fake.PANES.append(shp.HostPane("p1", cwd=str(self.tmp / "ws" / "b"), claimed_kind="claude"))
        hosts, html = gsp.session_hosts_html()
        self.assertEqual(hosts[0]["projects"], {"b": {"panes": 1, "agents": 1}})
        self.assertIn("Panes in session hosts", html)
        self.assertNotIn(str(self.tmp), html)
        glance_file = self.tmp / "glance.json"
        with mock.patch.object(gsp, "GLANCE", glance_file):
            gsp.write_glance(__import__("datetime").datetime.now(), [], ([], ""), hosts)
        import glance
        with mock.patch.object(glance, "SNAPSHOT", glance_file):
            self.assertEqual(glance.host_panes("b"), {"fake": {"panes": 1, "agents": 1}})
            self.assertEqual(glance.host_panes("a"), {"fake": {"panes": 0, "agents": 0}})
        import minischema
        schema = json.loads((ROOT / "contracts" / "glance.v1.schema.json").read_text())
        self.assertEqual(minischema.errors(schema, {"v": 1, "set_up": True, "session_hosts": hosts}), [])
        surface_schema = json.loads((ROOT / "contracts" / "session-surface.v1.schema.json").read_text())
        self.assertEqual(minischema.errors(surface_schema["properties"]["host_panes"], {"fake": {"panes": 1, "agents": 1}}), [])


class SocketRow(unittest.TestCase):
    def rows(self, sandboxed: bool, open_: bool):
        import importlib.machinery
        import importlib.util
        import runtime_ports
        loader = importlib.machinery.SourceFileLoader("agenthub_for_test2", str(ROOT / "bin" / "agenthub"))
        spec = importlib.util.spec_from_loader("agenthub_for_test2", loader)
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)
        docs = {"box": {"enforce": {"sandbox": sandboxed}}}
        out = []
        rt = type(sys)("rt")
        rt.local_sockets_open = lambda: open_
        with mock.patch.object(hubconf, "projects", lambda: docs), \
                mock.patch.object(runtime_ports, "installed", lambda: ["claude"]), \
                mock.patch.object(runtime_ports, "_module", lambda n: rt), \
                mock.patch.object(hubconf, "lang_ui", lambda: "en"):
            mod.doctor_host_socket(lambda level, text, hint="": out.append(level), "herdr")
        return out

    def test_said_only_when_a_sandboxed_projects_sessions_can_reach_it(self):
        self.assertEqual(self.rows(True, True), ["warn"])
        self.assertEqual(self.rows(True, False), [])
        self.assertEqual(self.rows(False, True), [])

    def test_the_claude_adapter_reads_the_owners_setting(self):
        import runtime_claude
        for settings, want in (({"sandbox": {"network": {"allowAllUnixSockets": True}}}, True),
                               ({"sandbox": {"network": {"allowAllUnixSockets": "yes"}}}, False), ({}, False),
                               ({"sandbox": []}, False)):
            with mock.patch.object(runtime_claude, "user_settings", lambda s=settings: s):
                self.assertIs(runtime_claude.local_sockets_open(), want)


if __name__ == "__main__":
    unittest.main()
