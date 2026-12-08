"""brunna migrate-names stopped where a resume has to finish a step's own half-done work, and asked to verify or finish
before the units are started again (docs/design/rename-migrate.md). On the fake instance of tests/migrate_fixture.py.

    bin/py -m unittest tests.test_migrate_names_interrupts
"""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import test_migrate_names_e2e as e2e  # noqa: E402

OLD, NEW = e2e.OLD, e2e.NEW


class Interrupts(e2e.Base):
    def test_verify_and_finish_refuse_before_the_start(self):
        rc, out = self.migrate("--apply", stop_at="venv")
        self.assertEqual(rc, 75, out)
        rc, out = self.migrate("--verify")
        self.assertEqual(rc, 1, out)
        self.assertIn("--resume", out)
        self.assertEqual(self.journal()["status"], "running", "not taken for verified")
        self.assertFalse((self.home / NEW / ".state" / "names-migrated.json").exists(), "no migrated stamp")
        rc, out = self.migrate("--finish")
        self.assertEqual(rc, 1, out)
        self.assertTrue((self.home / OLD).is_symlink(), "the links stay")
        rc, out = self.migrate("--resume")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.journal()["status"], "verified")
        self.assertMigrated()

    def test_a_step_refused_after_the_stop_says_the_platform_is_stopped_and_how_to_go_on(self):
        """The new venv's build fails after the stop: the refusal names the stop and both ways on, each by the full
        path of the checkout's command (the bare name may point at a folder that isn't there); --resume goes on."""
        good = self.i.env["MIGRATE_TEST_BASE_PY"]
        self.i.env["MIGRATE_TEST_BASE_PY"] = "/nonexistent/python3"
        try:
            rc, out = self.migrate("--apply")
        finally:
            self.i.env["MIGRATE_TEST_BASE_PY"] = good
        self.assertEqual(rc, 1, out)
        tail = out[out.index("building the new venv failed"):]
        cli = str(self.home / NEW / "bin" / e2e.mf.names.current("cli"))
        self.assertIn("stays stopped (step venv not done)", tail)
        self.assertIn(f"{cli} migrate-names --resume", tail)
        self.assertIn(f"{cli} migrate-names --rollback", tail)
        self.assertEqual(self.journal()["status"], "running")
        rc, out = self.migrate("--resume")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.journal()["status"], "verified")

    def test_an_unreadable_claude_json_refuses_the_dry_run(self):
        (self.home / ".claude.json").write_text("{not json\n")
        rc, out = self.migrate()
        self.assertNotEqual(rc, 0, out)
        self.assertIn("claude", out)
        rc, out = self.migrate("--apply")
        self.assertNotEqual(rc, 0, out)
        self.assertFalse((self.home / NEW).exists(), "nothing moved")

    def test_a_unit_the_owner_had_stopped_stays_stopped(self):
        units = e2e.unit_folder(self.home)
        web = next(f.name.rsplit(".", 1)[0] for f in sorted(units.iterdir()) if ".alpha." in f.name
                   and f.name.rsplit(".", 1)[0].endswith(".web"))
        sim = self.home / ".local" / "state" / NEW / "units-simulated.json"
        sim.parent.mkdir(parents=True, exist_ok=True)
        # the service manager as the migration first finds it: every unit loaded but the one the owner stopped
        labels = {f.name.rsplit(".", 1)[0] for f in units.iterdir() if f.suffix in (".plist", ".service", ".timer")}
        sim.write_text(json.dumps({x: "stopped" if x == web else "started" for x in labels}) + "\n")
        rc, out = self.migrate("--apply")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.journal()["status"], "verified", out)
        self.assertEqual(json.loads(sim.read_text())[web], "stopped", "started by the migration")
        self.assertEqual(self.journal()["units_off"], [web])

    @unittest.skipUnless(e2e.mf.Instance._can_sandbox() and sys.platform == "darwin", "a fenced project: macOS")
    def test_a_fenced_projects_stale_old_folder_is_left_and_named(self):
        """Its live workspace folder is the new spelling's; an old one beside it holding more than caches doesn't refuse
        the whole migration: it is left, said, and --verify names it until the owner deletes it."""
        ws = self.home / "workspace" / "gamma"
        (ws / f".{OLD}" / "outbox").mkdir(parents=True)
        (ws / f".{OLD}" / "outbox" / "old.json").write_text("{}\n")
        rc, out = self.migrate()
        self.assertEqual(rc, 0, out)
        rc, out = self.migrate("--apply")
        self.assertEqual(rc, 2, out)
        self.assertEqual(self.journal()["status"], "verify-failed")
        self.assertIn(str(ws / f".{OLD}"), out)
        self.assertTrue((ws / f".{OLD}" / "outbox" / "old.json").is_file(), "left as it was")
        self.assertTrue((ws / f".{NEW}" / "outbox" / "note.json").is_file())
        import shutil
        shutil.rmtree(ws / f".{OLD}")
        rc, out = self.migrate("--verify")
        self.assertEqual(rc, 0, out)

    def test_a_projects_linked_worktree_settings_are_verified(self):
        """The coding agents' settings in a project's linked worktree are looked at by --verify too."""
        rc, out = self.migrate("--apply")
        self.assertEqual(rc, 0, out)
        f = self.home / "workspace" / "alpha-wt" / ".claude" / "settings.local.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text('{"hooks": {"x": "%s/bin/hook"}}\n' % (self.home / OLD))
        rc, out = self.migrate("--verify")
        self.assertEqual(rc, 2, out)
        self.assertIn("alpha-wt", out)

    def test_a_stop_inside_the_settings_step(self):
        cfg = self.home / f".{NEW}" / "config"
        for point in ("settings:written", "settings:removed"):
            with self.subTest(point=point):
                self.i.restore()
                rc, out = self.migrate("--apply", stop_at=point)
                self.assertEqual(rc, 75, out)
                rc, out = self.migrate("--resume")
                self.assertEqual(rc, 0, out)
                self.assertEqual(self.journal()["status"], "verified", out)
                self.assertMigrated()
                status = subprocess.run(["git", "-C", str(cfg), "status", "--porcelain"], capture_output=True,
                                        text=True, check=True).stdout
                self.assertEqual(status, "", "both names committed")


if __name__ == "__main__":
    unittest.main()
