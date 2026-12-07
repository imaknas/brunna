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


if __name__ == "__main__":
    unittest.main()
