"""brunna migrate-names' units and stop, in process (bin/migrate_names.py): the commands the service manager is given,
through a stand-in that records them (never launchctl or systemctl themselves), and a stop that can't finish putting
the units back.

    bin/py -m unittest tests.test_migrate_names_units
"""
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
import hubconf  # noqa: E402
import migrate_names as mn  # noqa: E402
import migrate_paths as mp  # noqa: E402
import names  # noqa: E402

UID = os.getuid()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        p = mock.patch.dict(os.environ, {**names.env_strip(os.environ), "HOME": str(self.tmp)}, clear=True)
        p.start()
        self.addCleanup(p.stop)
        self.units_dir = self.tmp / "units"
        self.units_dir.mkdir()
        self.state = self.tmp / "state"
        self.state.mkdir()
        # what render-services recorded as its own (a project's units carry no platform prefix)
        (self.state / "service-units.json").write_text('{"local.alpha.web": {}, "local.alpha.tick": {}}')
        self.calls = []
        patches = [mock.patch.object(mn.inv, "unit_folder", return_value=self.units_dir),
                   mock.patch.object(hubconf, "home_is_the_accounts", return_value=True),
                   mock.patch.object(hubconf, "STATE", self.state),
                   mock.patch.object(mn.Units, "_run", side_effect=self.run_)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.watchdog = names.unit_label(names.CORE_UNITS[1])
        self.scheduler = names.unit_label(names.CORE_UNITS[0])

    def run_(self, *argv):
        self.calls.append(list(argv))
        return subprocess.CompletedProcess(list(argv), 0, "", "")

    def units(self, kind: str) -> mn.Units:
        u = mn.Units()
        u.kind = kind
        self.assertFalse(u.sim)
        return u


class Launchd(Base):
    def setUp(self):
        super().setUp()
        for label in (self.scheduler, self.watchdog, "local.alpha.web"):
            (self.units_dir / f"{label}.plist").write_text("x")

    def test_stop_disables_before_it_boots_out(self):
        self.units("launchd").stop("local.alpha.web")
        self.assertEqual(self.calls, [["launchctl", "disable", f"gui/{UID}/local.alpha.web"],
                                      ["launchctl", "bootout", f"gui/{UID}/local.alpha.web"]])

    def test_start_enables_then_bootstraps_the_file(self):
        self.units("launchd").start("local.alpha.web")
        self.assertEqual(self.calls, [["launchctl", "enable", f"gui/{UID}/local.alpha.web"],
                                      ["launchctl", "bootstrap", f"gui/{UID}",
                                       str(self.units_dir / "local.alpha.web.plist")]])

    def test_the_stop_leaves_the_watchdog_and_the_start_reloads_it_last(self):
        with mock.patch.object(sys, "platform", "darwin"), mock.patch.object(mn, "say"), \
                mock.patch.object(mn, "take_lock", return_value=0), \
                mock.patch.object(mn, "still_running", return_value=[]):
            j = {"plan": {}, "done": []}
            mn.do_stop(j)
            stopped = {c[2].rsplit("/", 1)[1] for c in self.calls if c[1] == "bootout"}
            self.assertEqual(stopped, {self.scheduler, "local.alpha.web"})
            self.assertTrue(mp.mark_path().is_file(), "the maintenance mark")
            self.calls.clear()
            with mock.patch.object(mn, "release"), mock.patch.object(mn, "TICK_WAIT_S", 0):
                mn.do_start(j)
        boots = [c[3].rsplit("/", 1)[1][:-len(".plist")] for c in self.calls if c[1] == "bootstrap"]
        self.assertEqual(boots[-1], self.watchdog, "the watchdog is reloaded last")
        self.assertIn(["launchctl", "bootout", f"gui/{UID}/{self.watchdog}"], self.calls)


class Systemd(Base):
    def setUp(self):
        super().setUp()
        for name in ("local.alpha.tick.service", "local.alpha.tick.timer", "local.alpha.web.service"):
            (self.units_dir / name).write_text("x")

    def test_a_timer_pair_is_stopped_whole(self):
        self.units("systemd").stop("local.alpha.tick")
        self.assertEqual(self.calls, [
            ["systemctl", "--user", "disable", "--", "local.alpha.tick.timer"],
            ["systemctl", "--user", "stop", "--", "local.alpha.tick.timer"],
            ["systemctl", "--user", "disable", "--", "local.alpha.tick.service"],
            ["systemctl", "--user", "stop", "--", "local.alpha.tick.service"]])

    def test_a_timer_pair_starts_by_its_timer(self):
        self.units("systemd").start("local.alpha.tick")
        self.assertEqual(self.calls[-1], ["systemctl", "--user", "enable", "--now", "--", "local.alpha.tick.timer"])
        self.calls.clear()
        self.units("systemd").start("local.alpha.web")
        self.assertEqual(self.calls[-1], ["systemctl", "--user", "enable", "--now", "--", "local.alpha.web.service"])


class StopThatCantFinish(Base):
    def test_the_units_come_back_and_the_migration_is_rolled_back(self):
        for label in (self.scheduler, self.watchdog, "local.alpha.web"):
            (self.units_dir / f"{label}.plist").write_text("x")
        j = {"status": "running", "plan": {"checkout": {"old": str(self.tmp / "co"), "new": None}},
             "answers": {}, "done": []}
        mn.save(j)
        with mock.patch.object(sys, "platform", "darwin"), mock.patch.object(mn, "say"), \
                mock.patch.object(mn, "still_running", return_value=["pid 1 works in /x"]), \
                mock.patch.object(mn, "DETACHED_WAIT_S", 0), mock.patch.object(mn, "say"):
            with self.assertRaises(mn.Refuse):
                mn.run_steps(j)
        started = {c[2].rsplit("/", 1)[1] for c in self.calls if c[1] == "enable"}
        self.assertEqual(started, {self.scheduler, "local.alpha.web"})
        self.assertEqual(mp.read_journal()["status"], "rolled-back")
        self.assertFalse(mp.mark_path().exists(), "the mark is cleared")
        self.assertFalse(mp.migration_open())


class FakeAgentHub:
    """bin/agenthub's registration helpers, for a tool whose commands are only recorded."""
    def __init__(self, found=True, fail=None):
        self.found, self.fail, self.ran = found, fail, []

    def agent_presets(self):
        return {"claude": {"mcp_register": ["claude", "mcp", "add", "{server}", "--", "{cli}", "mcp"],
                           "mcp_unregister": ["claude", "mcp", "remove", "{server}"]}}

    def agent_found(self, info):
        return pathlib.Path("/stand-in/claude") if self.found else None

    def agent_env(self, info):
        return {}

    def mcp_argv(self, template, server):
        return [server if a == "{server}" else "cli" if a == "{cli}" else a for a in template]


class McpRegistration(Base):
    def setUp(self):
        super().setUp()
        self.ah = FakeAgentHub()
        cfg = self.tmp / "config"
        cfg.mkdir()
        self.ran = []
        for p in (mock.patch.object(mn, "_agenthub", return_value=self.ah),
                  mock.patch.object(mn, "say"),
                  mock.patch.object(hubconf, "config_dir", return_value=cfg),
                  mock.patch.object(hubconf, "MAIN", self.tmp / "co"),
                  mock.patch("runtime_ports.settings_files", return_value=[]),
                  mock.patch.object(mn.subprocess, "run", side_effect=self.sub)):
            p.start()
            self.addCleanup(p.stop)
        self.j = {"plan": {"checkout": {"old": "/x", "new": None}, "projects": []}, "answers": {}, "done": []}

    def sub(self, argv, **kw):
        self.ran.append(argv)
        bad = self.ah.fail and self.ah.fail in argv
        return subprocess.CompletedProcess(argv, 1 if bad else 0, "", "refused" if bad else "")

    def regs(self, name):
        return mock.patch("runtime_ports.mcp_registrations",
                          return_value={"claude": [{"name": name, "scope": "user"}], "codex": []})

    def test_the_old_name_is_registered_again_under_the_new_one_on_a_yes(self):
        with self.regs(names.old("cli")), mock.patch.object(mn, "ask", return_value=True):
            left = mn.owners_class(self.j, [], back=False)
        self.assertEqual(left, [])
        self.assertEqual(self.ran, [["claude", "mcp", "add", names.new("cli"), "--", "cli", "mcp"],
                                    ["claude", "mcp", "remove", names.old("cli")]], "the new one first")
        self.assertTrue(self.j["owners"]["mcp"])

    def test_a_no_leaves_it_and_says_so(self):
        with self.regs(names.old("cli")), mock.patch.object(mn, "ask", return_value=False):
            left = mn.owners_class(self.j, [], back=False)
        self.assertEqual(self.ran, [])
        self.assertTrue(any(names.old("cli") in x for x in left), left)

    def test_a_failed_registration_keeps_the_old_one(self):
        self.ah.fail = "add"
        with self.regs(names.old("cli")), mock.patch.object(mn, "ask", return_value=True):
            left = mn.owners_class(self.j, [], back=False)
        self.assertEqual([a[2] for a in self.ran], ["add"], "the old one isn't removed")
        self.assertTrue(left)

    def test_nothing_is_asked_when_it_is_registered_under_the_new_name(self):
        with self.regs(names.new("cli")), mock.patch.object(mn, "ask", side_effect=AssertionError("asked")):
            self.assertEqual(mn.owners_class(self.j, [], back=False), [])

    def test_the_rollback_puts_back_only_what_it_moved(self):
        with self.regs(names.new("cli")), mock.patch.object(mn, "ask", side_effect=AssertionError("asked")):
            mn.owners_class(self.j, [], back=True)
        self.j["owners"] = {"mcp": True}
        with self.regs(names.new("cli")), mock.patch.object(mn, "ask", return_value=True):
            mn.owners_class(self.j, [], back=True)
        self.assertEqual([a[2:4] for a in self.ran], [["add", names.old("cli")], ["remove", names.new("cli")]])


class AppArmor(unittest.TestCase):
    def setUp(self):
        import landlock_mounts as lm
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.sysctl = self.tmp / "restrict"
        self.sysctl.write_text("1\n")
        self.dir = self.tmp / "apparmor.d"
        self.dir.mkdir()
        self.real = self.tmp / "cpython" / "python3.13"
        self.real.parent.mkdir()
        self.real.write_text("")
        self.venv = self.tmp / "venv" / "bin"
        self.venv.mkdir(parents=True)
        (self.venv / "python3").symlink_to(self.real)
        for p in (mock.patch.object(lm, "SYSCTL", self.sysctl), mock.patch.object(lm, "APPARMOR_DIR", self.dir),
                  mock.patch.object(lm, "apparmor_command", return_value="sudo the-command"),
                  mock.patch.object(sys, "platform", "linux")):
            p.start()
            self.addCleanup(p.stop)

    def profile(self, product, py):
        (self.dir / f"{product}-userns").write_text(f'abi <abi/4.0>,\nprofile {product}-userns "{py}" flags=(unconfined) {{\n}}\n')

    def test_a_profile_for_another_interpreter_gives_the_owners_command(self):
        self.profile(names.old("product"), "/elsewhere/python3.12")
        gap = mn.apparmor_gap(str(self.venv / "python3"))
        self.assertIn("sudo the-command", gap)
        self.assertIn(str(self.real), gap, "the realpath, not the venv's link")

    def test_the_same_interpreter_under_either_name_needs_nothing(self):
        for product in names.all("product"):
            with self.subTest(product=product):
                for f in self.dir.iterdir():
                    f.unlink()
                self.profile(product, str(self.real))
                self.assertIsNone(mn.apparmor_gap(str(self.venv / "python3")))

    def test_no_restriction_no_profile_or_not_linux_needs_nothing(self):
        self.assertIsNone(mn.apparmor_gap(str(self.venv / "python3")), "no profile installed: doctor's to say")
        self.profile(names.old("product"), "/elsewhere/python3.12")
        self.sysctl.write_text("0\n")
        self.assertIsNone(mn.apparmor_gap(str(self.venv / "python3")))
        self.sysctl.write_text("1\n")
        with mock.patch.object(sys, "platform", "darwin"):
            self.assertIsNone(mn.apparmor_gap(str(self.venv / "python3")))

    def test_verify_counts_it(self):
        self.profile(names.old("product"), "/elsewhere/python3.12")
        j = {"plan": {"venv": {"old": "/old", "new": str(self.venv.parent)}}, "units": [], "done": []}
        with mock.patch.object(mn.inv, "scan", return_value=[]), mock.patch.object(mn.inv, "blocking", return_value=[]), \
                mock.patch.object(mn.inv, "unit_files", return_value=[]), mock.patch.object(mn, "Units") as U, \
                mock.patch.object(mn, "say") as say, mock.patch.object(mn, "save"):
            U.return_value.platform.return_value = []
            self.assertEqual(mn.verify(j), mn.FAILED)
        self.assertEqual(j["status"], "verify-failed")
        self.assertTrue(any("sudo the-command" in str(c) for c in say.call_args_list))


if __name__ == "__main__":
    unittest.main()
