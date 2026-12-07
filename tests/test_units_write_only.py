"""The renderers' write-only mode (hubconf.units_write_only; docs/design/rename-migrate.md, step 4): unit files are
written and the service manager is never called, whatever HOME is, so brunna migrate-names can render every unit while
all of them are stopped and load them only in step 5.

    bin/py -m unittest tests.test_units_write_only
"""
import importlib.machinery
import importlib.util
import os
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
import hubconf  # noqa: E402
import names  # noqa: E402
import systemd_units  # noqa: E402


def load(name: str, file: str):
    loader = importlib.machinery.SourceFileLoader(name, str(ROOT / "bin" / file))
    spec = importlib.util.spec_from_loader(name, loader)
    m = importlib.util.module_from_spec(spec)
    loader.exec_module(m)
    return m


class NoManager:
    """subprocess.run that fails the test on any call of a service manager."""

    def __init__(self, case):
        self.case, self.real = case, subprocess.run

    def __call__(self, cmd, *a, **kw):
        words = [str(w) for w in (cmd if isinstance(cmd, (list, tuple)) else [cmd])]
        if any(os.path.basename(w) in ("launchctl", "systemctl") for w in words[:2]):
            self.case.fail(f"the service manager was called in write-only mode: {words}")
        return self.real(cmd, *a, **kw)


class WriteOnly(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        env = names.env_set({"HOME": str(self.tmp / "home")}, "UNITS_WRITE_ONLY", "1")
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(subprocess, "run", NoManager(self))
        p.start()
        self.addCleanup(p.stop)

    def test_the_systems_kind_whatever_home_is(self):
        self.assertFalse(hubconf.home_is_the_accounts())
        self.assertEqual(hubconf.service_manager(), {"darwin": "launchd"}.get(sys.platform, "systemd"))

    def test_the_answers(self):
        self.assertEqual(hubconf.write_only_answer("launchd", ["print", "gui/1/x"]).returncode, 113)
        self.assertEqual(hubconf.write_only_answer("launchd", ["bootstrap", "gui/1", "/x"]).returncode, 0)
        with mock.patch.object(systemd_units, "UNIT_DIR", self.tmp / "units"):
            self.assertFalse(systemd_units.active("local.brunna-scheduler.timer"))
            self.assertIsNone(systemd_units.fragment("local.brunna-scheduler"))
            plist = {"Label": "local.brunna-x", "ProgramArguments": ["/bin/echo"], "StartInterval": 60}
            self.assertEqual(systemd_units.install(plist).returncode, 0)
            self.assertEqual(sorted(p.name for p in (self.tmp / "units").iterdir()),
                             ["local.brunna-x.service", "local.brunna-x.timer"])

    def test_core_units_are_written_not_loaded(self):
        cli = load("agenthub_write_only", "agenthub")
        agents, units = self.tmp / "LaunchAgents", self.tmp / "units"
        with mock.patch.object(cli, "AGENTS", agents), mock.patch.object(systemd_units, "UNIT_DIR", units), \
                mock.patch.object(cli.hubconf, "MAIN", cli.hubconf.ROOT):
            failed = []
            cli.install_core_plists(False, failed)
            self.assertEqual(failed, [])
            if hubconf.service_manager() == "launchd":
                got = sorted(p.name for p in agents.iterdir())
                self.assertEqual(got, sorted(f"{label}.plist" for label in cli.CORE_PLISTS))
                doc = plistlib.loads((agents / got[0]).read_bytes())
                self.assertIn(str(cli.hubconf.ROOT), " ".join(doc["ProgramArguments"]))
            else:
                self.assertTrue(any(units.iterdir()))
            self.assertEqual(cli.install_core_plists(False, failed), [], "a written file is a match: nothing to do")

    def test_services_are_written_and_plan_is_empty(self):
        m = load("render_services_write_only", "render-services.py")
        m.AGENTS, m.RENDERED = self.tmp / "LaunchAgents", self.tmp / "state" / "rendered-services.json"
        (self.tmp / "ws").mkdir()
        index = {"v": 1, "errors": {}, "projects": {"demo": {
            "name": "demo", "paths": {"workspace": str(self.tmp / "ws")},
            "services": [{"name": "web", "run": "/bin/echo hi", "keepalive": True, "log": "web.log"}]}}}
        with mock.patch.object(m.hubconf, "cli_folder", lambda: self.tmp / "cli"), \
                mock.patch.object(m.hubconf, "STATE", self.tmp / "state"), \
                mock.patch.object(systemd_units, "UNIT_DIR", self.tmp / "units"), \
                mock.patch.object(m, "units_record", lambda: self.tmp / "state" / "service-units.json"):
            done = m.apply(index)
            self.assertEqual([c.op for c in done], ["add"])
            self.assertEqual(m.plan(index), [], "written, not loaded, is applied in write-only mode")


if __name__ == "__main__":
    unittest.main()
