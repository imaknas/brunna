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

    def __init__(self, sessions=SESSIONS, snapshots=None, version="herdr 0.9.5\n", rc=0, process_info=None):
        self.sessions, self.snapshots, self.version, self.rc, self.calls = sessions, snapshots or {}, version, rc, []
        self.process_info = process_info or {}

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
        elif args[:3] == ["pane", "process-info", "--pane"]:
            got = self.process_info.get((session, args[3]))
            out = got if isinstance(got, str) else json.dumps(got)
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
    def test_it_is_an_adapter_with_everything_but_wake_and_watch(self):
        self.assertIs(shp.load("herdr"), herdr)
        self.assertEqual(shp.capabilities("herdr"), {"panes", "join", "annotate", "notify", "report"})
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

    def test_pane_shell_from_process_info(self):
        info = {"id": "cli:pane:process_info", "result": {"type": "pane_process_info", "process_info": {
            "foreground_process_group_id": 40027, "foreground_processes": [{"pid": 40027, "name": "claude"}],
            "pane_id": "w3:p1", "shell_pid": 15141}}}
        f = self.herdr(process_info={("work", "w3:p1"): info, ("work", "w3:p2"): {"result": {"process_info": {"shell_pid": True}}},
                                     ("work", "w3:p3"): {"result": {"process_info": {"shell_pid": 1}}}})
        self.assertEqual(herdr.pane_shell("work/w3:p1"), 15141)
        self.assertEqual(f.calls[-1][0][1:], ["--session", "work", "pane", "process-info", "--pane", "w3:p1"])
        self.assertIsNone(herdr.pane_shell("work/w3:p2"), "a bool is no pid")
        self.assertIsNone(herdr.pane_shell("work/w3:p3"), "pid 1 is no pane's shell")
        n = len(f.calls)
        for bad in ("w3:p1", "--evil/w3:p1", "work/--pane", "work/", "", None):
            self.assertIsNone(herdr.pane_shell(bad), bad)
        self.assertEqual(len(f.calls), n, "a pane id not of panes()' form is never passed on")

    def test_the_server_is_herdrs_own(self):
        for ok in ("herdr --session brunna-probe server", "/opt/homebrew/bin/herdr server"):
            self.assertTrue(herdr.server_process(ok), ok)
        for bad in ("-zsh", "herdr agent list", "notherdr server", "", None):
            self.assertFalse(herdr.server_process(bad), bad)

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

    def test_no_pane_anywhere_is_an_error_never_a_pass(self):
        self.herdr(snapshots={"work": snap([])})
        self.assertEqual(self.outcomes()["snapshot-shape"].state, "error")

    def test_every_running_session_is_checked(self):
        two = {"sessions": [{"name": "a", "running": True}, {"name": "b", "running": True}]}
        bad = pane("w1:p1", "/w")
        del bad["foreground_cwd"]
        self.herdr(sessions=two, snapshots={"a": snap([]), "b": snap([bad])})
        self.assertEqual(self.outcomes()["snapshot-shape"].state, "fail")

    def test_a_look_stays_inside_its_budget(self):
        many = {"sessions": [{"name": f"s{i}", "running": True} for i in range(3)]}
        f = self.herdr(sessions=many, snapshots={f"s{i}": snap([]) for i in range(3)})
        herdr.panes()
        self.assertTrue(all(kw["timeout"] <= shp.CALL_TIMEOUT_S for _a, kw in f.calls))
        with mock.patch.object(herdr, "CALL_BUDGET_S", -1), self.assertRaises(shp.HostUnknown):
            herdr.panes()   # nothing is started past the budget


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
                  mock.patch("runtime_ports.open_sessions", lambda: {}),   # no session on record: never the live ones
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
        join = {"joined": 0, "ambiguous": 0}
        self.assertEqual(got, [{"host": "fake", "state": "ok", "why": None,
                                "projects": {"a": {"panes": 2, "agents": 1, **join, "unverified": 1}},
                                "elsewhere": {"panes": 2, "agents": 1, **join, "unverified": 1}}])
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
        self.assertEqual(hosts[0]["projects"], {"b": {"panes": 1, "agents": 1, "joined": 0, "ambiguous": 0,
                                                      "unverified": 1}})
        self.assertIn("Panes in session hosts", html)
        self.assertNotIn(str(self.tmp), html)
        glance_file = self.tmp / "glance.json"
        with mock.patch.object(gsp, "GLANCE", glance_file):
            gsp.write_glance(__import__("datetime").datetime.now(), [], ([], ""), hosts)
        import glance
        with mock.patch.object(glance, "SNAPSHOT", glance_file):
            self.assertEqual(glance.host_panes("b")["fake"]["panes"], 1)
            self.assertEqual(glance.host_panes("a"), {"fake": {"panes": 0, "agents": 0}})
        import minischema
        schema = json.loads((ROOT / "contracts" / "glance.v1.schema.json").read_text())
        self.assertEqual(minischema.errors(schema, {"v": 1, "set_up": True, "session_hosts": hosts}), [])
        surface_schema = json.loads((ROOT / "contracts" / "session-surface.v1.schema.json").read_text())
        self.assertEqual(minischema.errors(surface_schema["properties"]["host_panes"], {"fake": {"panes": 1, "agents": 1}}), [])


class HostsJob(unittest.TestCase):
    """conformance.py hosts (the job brunna/session-hosts)."""

    def setUp(self):
        fake.reset()
        self.addCleanup(fake.reset)
        shp.forget()
        self.addCleanup(shp.forget)
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.runs = 0
        real = conformance.host_run

        def counted(name):
            self.runs += 1
            return real(name)
        for p in (mock.patch.object(hubconf, "STATE", self.tmp), mock.patch.object(shp, "ALLOW_TEST_ONLY", True),
                  mock.patch.object(hubconf, "lang_ui", lambda: "en"), mock.patch.object(hubconf, "worktree_lookup", lambda: None),
                  mock.patch.object(hubconf, "get", lambda k, d=None: ["fake"] if k == "session_hosts" else d),
                  mock.patch.object(conformance, "host_run", counted), mock.patch("sys.stdout", __import__("io").StringIO()),
                  mock.patch("sys.stderr", __import__("io").StringIO())):
            p.start()
            self.addCleanup(p.stop)

    def test_a_new_version_is_checked_once(self):
        self.assertEqual(conformance.hosts_main(), 0)
        self.assertEqual(conformance.hosts_main(), 0)
        self.assertEqual(self.runs, 1)

    def test_not_running_waits(self):
        fake.UNAVAILABLE = "no server"
        self.assertEqual(conformance.hosts_main(), 0)
        self.assertEqual(self.runs, 0)

    def test_a_failed_version_keeps_failing_the_job_and_is_not_redone(self):
        fake.BROKEN = True
        self.assertEqual(conformance.hosts_main(), 1)
        fake.BROKEN = False
        self.assertEqual(conformance.hosts_main(), 1, "the installed version hasn't passed")
        self.assertEqual(self.runs, 1)

    def test_checks_that_erred_are_tried_again(self):
        from runtime_ports import Check, Outcome
        flaky = [Outcome("error", "slow"), Outcome("pass")]
        with mock.patch.object(conformance, "host_checks", lambda n: [Check("c", "panes", "safety", lambda: flaky.pop(0))]):
            self.assertEqual(conformance.hosts_main(), 1)
            self.assertEqual(conformance.hosts_main(), 0)
        self.assertEqual(self.runs, 2)


class GlanceAndSurface(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.snapfile = self.tmp / "glance.json"
        self.snapfile.write_text(json.dumps({"v": 1, "as_of": "2026-12-03T22:00:00+08:00", "alerts": [], "needs_you": [],
                                             "session_hosts": [{"host": "herdr", "state": "ok", "why": None,
                                                                "projects": {"box": {"panes": 2, "agents": 1}},
                                                                "elsewhere": {"panes": 0, "agents": 0}}]}))

    def test_glance_passes_the_counts_through(self):
        import glance
        with mock.patch.object(glance, "SNAPSHOT", self.snapfile), mock.patch.object(glance, "mail", lambda: {}), \
                mock.patch.object(glance, "scheduler", lambda now: {"alive": True}), \
                mock.patch.object(glance, "jobs_failed", lambda: []), mock.patch.object(glance, "status_page", lambda: {}), \
                mock.patch.object(glance.upgrade, "pending", lambda: None), \
                mock.patch.object(hubconf, "config_path", lambda: self.snapfile):
            g = glance.glance()
        self.assertEqual(g["session_hosts"][0]["projects"], {"box": {"panes": 2, "agents": 1}})

    def test_surface_adds_its_projects_counts(self):
        import glance
        import surface
        hb = mock.Mock()
        hb.project_of.return_value = "box"
        hb.now_named.side_effect = lambda n: n
        hb.outboxed.return_value = False
        hb.DB = self.snapfile
        rec = self.tmp / "s.live"
        rec.write_text("{}")
        with mock.patch.object(glance, "SNAPSHOT", self.snapfile), mock.patch.object(glance, "_hubbus", lambda: hb), \
                mock.patch.object(hubconf, "config_path", lambda: self.snapfile), \
                mock.patch.object(hubconf, "session_file", lambda s, k: rec), \
                mock.patch.object(surface.runtime_ports, "_read_record", lambda f: {"runtime": "claude", "project": "box"}), \
                mock.patch.object(surface.runtime_ports, "gated", lambda s, r: False), \
                mock.patch.object(surface, "mail", lambda hb, p, s: {"held": []}), \
                mock.patch.object(surface, "band", lambda *a, **k: {}), mock.patch.object(surface, "held_show_min", lambda hb: 10), \
                mock.patch.object(glance, "owner", lambda: {}):
            out = surface.surface("claude", "abc", "/w/box")
        self.assertEqual(out["host_panes"], {"herdr": {"panes": 2, "agents": 1}})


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
