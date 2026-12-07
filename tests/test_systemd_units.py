"""The Linux service manager (bin/systemd_units.py): the launchd plists the platform generates → systemd user units;
what render-services' plan / apply look like on systemd (systemctl is fake, it only records what was called).
Verification on a real systemd is in docs/design/tool-agnostic.md step 6.

    bin/py -m unittest discover -s tests
"""
import importlib.util
import pathlib
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
import systemd_units  # noqa: E402


class Files(unittest.TestCase):
    def test_a_control_character_is_refused_in_every_line(self):
        """one newline would begin another line of the unit"""
        base = {"Label": "local.x.y", "ProgramArguments": ["/bin/echo"], "WorkingDirectory": "/w",
                "EnvironmentVariables": {"A": "b"}, "StandardOutPath": "/o", "StandardErrorPath": "/e"}
        self.assertTrue(systemd_units.files(base))
        for key, bad in (("Label", "a\nb"), ("Label", "a\u2028b"), ("Label", "a\x85b"), ("ProgramArguments", ["/bin/echo", "a\nExecStartPre=/bin/x"]),
                         ("WorkingDirectory", "/w\nx"), ("EnvironmentVariables", {"A": "b\nc"}),
                         ("EnvironmentVariables", {"A\nB": "c"}), ("StandardOutPath", "/o\nx"),
                         ("StandardErrorPath", "/e\x7f")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                systemd_units.files({**base, key: bad})

    def test_the_commands_read_back_are_the_ones_written(self):
        argv = ["/bin/sh", "-c", 'PATH="${PATH:+$PATH:}"/x; exec "$@"', "sh", "50%", "%%", "$$", "back\\slash", "a b", "", "é"]
        unit = systemd_units.files({"Label": "l", "ProgramArguments": argv})["l.service"]
        self.assertEqual(systemd_units.written(unit, "l"), (argv, None))
        plist = {"Label": "l", "ProgramArguments": argv, "WorkingDirectory": "/w", "EnvironmentVariables": {"A": "b"}}
        unit = systemd_units.files(plist)["l.service"]
        self.assertEqual(systemd_units.written(unit, "l"), (argv, "/w"))
        # as an older version wrote what a value held: a separator some readers split at, a newline
        for bad in ("\u2028", "\x85", "\x0c", "\r", "\n"):
            self.assertEqual(systemd_units.written(unit.replace("a b", f"a{bad}b"), "l"),
                             ([a.replace("a b", f"a{bad}b") for a in argv], "/w"), repr(bad))
            self.assertEqual(systemd_units.written(unit.replace('"A=b"', f'"A=b{bad}ExecStart=/x"'), "l"), (argv, "/w"))
        for other in (unit.replace("agent-hub l", "agent-hub m"), unit.replace("[Service]", "[Service]\nX=1"), "", "[Unit]",
                      unit.replace('ExecStart="', "ExecStart=-"), "\n" + unit):
            self.assertIsNone(systemd_units.written(other, "l"))

    def test_keepalive_service(self):
        f = systemd_units.files({"Label": "local.demo.web", "ProgramArguments": ["/usr/bin/node", "server.js", "--x=a b"],
                                 "WorkingDirectory": "/w", "EnvironmentVariables": {"PATH": "/usr/bin", "MSG": '50% "ok" $HOME'},
                                 "RunAtLoad": True, "KeepAlive": True, "ThrottleInterval": 30,
                                 "StandardOutPath": "/w/web.log", "StandardErrorPath": "/w/web.log"})
        self.assertEqual(list(f), ["local.demo.web.service"])
        self.assertEqual(f["local.demo.web.service"], "\n".join([
            "[Unit]", "Description=agent-hub local.demo.web", "", "[Service]", "Type=simple",
            'ExecStart="/usr/bin/node" "server.js" "--x=a b"', "WorkingDirectory=/w",
            'Environment="MSG=50%% \\"ok\\" $HOME"', 'Environment="PATH=/usr/bin"',
            "StandardOutput=append:/w/web.log", "StandardError=append:/w/web.log", "Restart=always", "RestartSec=30",
            "", "[Install]", "WantedBy=default.target"]) + "\n")

    def test_interval_job_is_a_timer(self):
        f = systemd_units.files({"Label": "local.x.tick", "ProgramArguments": ["/bin/echo", "cost $5"], "StartInterval": 900,
                                 "RunAtLoad": True})
        self.assertEqual(sorted(f), ["local.x.tick.service", "local.x.tick.timer"])
        self.assertIn("Type=oneshot", f["local.x.tick.service"])
        self.assertIn('ExecStart="/bin/echo" "cost $$5"', f["local.x.tick.service"], "$ in ExecStart is escaped")
        self.assertNotIn("[Install]", f["local.x.tick.service"],
                         "the timer calls it, the service itself is not enabled")
        self.assertIn("OnActiveSec=1\nOnUnitActiveSec=900", f["local.x.tick.timer"],
                      "runs once on load (RunAtLoad), then every 900 seconds")
        self.assertEqual(systemd_units.target({"Label": "local.x.tick", "StartInterval": 900}), "local.x.tick.timer")

    def test_a_tick_doesnt_take_what_it_started_to_outlive_it(self):
        """Dispatch and the scheduler are interval units, and start runs that outlive the tick in a new session: systemd's
        default (KillMode=control-group) would kill them when the oneshot ends, a new session or not. An always-running
        service keeps the default: what it starts goes when it is stopped or restarted."""
        import yaml
        dispatch = next(s for s in yaml.safe_load((ROOT / "projects" / "brunna.yaml").read_text())["services"]
                        if s["name"] == "mailbox-dispatch")
        self.assertEqual(dispatch["interval_s"], 60)
        tick = systemd_units.files({"Label": "local.x.tick", "ProgramArguments": ["/bin/true"], "StartInterval": 60})
        self.assertIn("KillMode=process", tick["local.x.tick.service"].splitlines())
        for label in ("local.agent-hub-scheduler",):
            plist = plistlib.loads((ROOT / "launchd" / f"{label}.plist").read_text().replace("{{hub}}", "/hub").encode())
            self.assertIn("KillMode=process", systemd_units.files(plist)[f"{label}.service"].splitlines())
        web = systemd_units.files({"Label": "local.x.web", "ProgramArguments": ["/bin/true"], "KeepAlive": True})
        self.assertNotIn("KillMode", web["local.x.web.service"])

    def test_core_templates_translate(self):
        for label in ("local.agent-hub-scheduler", "local.agent-hub-scheduler-watchdog"):
            plist = plistlib.loads((ROOT / "launchd" / f"{label}.plist").read_text().replace("{{hub}}", "/hub").encode())
            f = systemd_units.files(plist)
            self.assertEqual(sorted(f), [f"{label}.service", f"{label}.timer"], label)
            self.assertIn("/hub/bin/", f[f"{label}.service"])


class Answers(unittest.TestCase):
    """What systemd says is taken only when it is an answer."""

    def says(self, **answers):
        def systemctl(*args):
            rc, out = answers.get(args[0].replace("-", "_"), (0, ""))
            return subprocess.CompletedProcess(args, rc, out, "Failed to connect to bus" if rc else "")
        return mock.patch.object(systemd_units, "systemctl", systemctl)

    def test_which_file_a_unit_comes_from(self):
        for rc, out, want in ((0, "LoadState=loaded\nFragmentPath=/x\n", "/x"), (0, "LoadState=not-found\nFragmentPath=\n", None)):
            with self.says(show=(rc, out)):
                self.assertEqual(systemd_units.fragment("l"), want)
        for rc, out in ((0, ""), (0, "FragmentPath=\n"), (0, "LoadState=\nFragmentPath=\n"), (0, "LoadState=loaded\n"), (1, "LoadState=x\nFragmentPath=\n")):
            with self.subTest(out=out, rc=rc), self.says(show=(rc, out)), self.assertRaises(RuntimeError):
                systemd_units.fragment("l")

    def test_stopped_means_it_did_it_and_says_so(self):
        for kill in (False, True):
            with self.says(is_active=(3, "inactive\n")):
                systemd_units.stop("x.service", kill)
        for answers in ({"disable": (1, ""), "is_active": (3, "inactive\n")}, {"is_active": (0, "active\n")}, {"is_active": (1, "")},
                        {"is_active": (0, "?\n")}, {"kill": (1, ""), "is_active": (3, "inactive\n")}):
            with self.subTest(**answers), self.says(**answers), self.assertRaises(RuntimeError):
                systemd_units.stop("x.service", True)
        with self.says(daemon_reload=(1, "")), self.assertRaises(RuntimeError):
            systemd_units.daemon_reload()


def load_render_services():
    spec = importlib.util.spec_from_file_location("rs_systemd", ROOT / "bin" / "render-services.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class RenderServicesOnSystemd(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.m = load_render_services()
        self.calls = []
        self.saved = (systemd_units.UNIT_DIR, systemd_units.systemctl, self.m.hubconf.service_manager, self.m.RENDERED)
        cli = mock.patch.object(self.m.hubconf, "cli_folder", lambda: self.tmp / "shared" / "cli")   # not the live hub's
        cli.start()
        self.addCleanup(cli.stop)
        systemd_units.UNIT_DIR = self.tmp / "units"
        systemd_units.systemctl = lambda *a: self.calls.append(a) or subprocess.CompletedProcess(
            a, 0, {"is-active": "inactive\n", "show": "LoadState=not-found\nFragmentPath=\n"}.get(a[0], ""), "")
        self.m.hubconf.service_manager = lambda: "systemd"
        self.m.RENDERED = self.tmp / "rendered.json"
        (self.tmp / "ws").mkdir()
        self.index = {"v": 1, "errors": {}, "projects": {"demo": {
            "name": "demo", "paths": {"workspace": str(self.tmp / "ws")},
            "services": [{"name": "web", "run": "/bin/echo hi", "keepalive": True, "log": "web.log"}]}}}

    def tearDown(self):
        systemd_units.UNIT_DIR, systemd_units.systemctl, self.m.hubconf.service_manager, self.m.RENDERED = self.saved

    def test_plan_apply_then_nothing_left(self):
        first = self.m.plan(self.index)
        self.assertEqual([c.op for c in first], ["add"])
        self.assertFalse([c for c in self.calls if c[0] != "show"], "plan only asks systemd")
        self.m.apply(self.index)
        unit = (self.tmp / "units" / "local.demo.web.service").read_text()
        self.assertIn('ExecStart="/bin/sh" "-c" ', unit)   # through render-services.cli_last (a service started by path)
        self.assertIn('"sh" "/bin/echo" "hi"\n', unit)
        self.assertIn(("enable", "--now", "--", "local.demo.web.service"), self.calls)
        self.assertEqual(self.m.plan(self.index), [], "plan after apply is empty")
        self.index["projects"]["demo"]["services"] = []
        self.assertEqual([c.op for c in self.m.plan(self.index)], ["remove"])
        self.m.apply(self.index)
        self.assertFalse((self.tmp / "units" / "local.demo.web.service").exists())


class Linger(unittest.TestCase):
    def test_no_loginctl_is_cant_tell(self):
        """A system without logind (a container) has no loginctl: init says nothing of linger there, never fails."""
        with mock.patch.object(systemd_units.subprocess, "run", side_effect=FileNotFoundError("loginctl")):
            self.assertIsNone(systemd_units.linger())

    def test_its_answer(self):
        for out, want in (("Linger=yes\n", True), ("Linger=no\n", False)):
            with mock.patch.object(systemd_units.subprocess, "run",
                                   return_value=subprocess.CompletedProcess([], 0, out, "")):
                self.assertIs(systemd_units.linger(), want)


if __name__ == "__main__":
    unittest.main()
