"""brunna migrate-names stopped where a resume has to finish a step's own half-done work, and asked to verify or finish
before the units are started again (docs/design/rename-migrate.md). On the fake instance of tests/migrate_fixture.py.

    bin/py -m unittest tests.test_migrate_names_interrupts
"""
from __future__ import annotations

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

    def test_an_unreadable_claude_json_refuses_the_dry_run(self):
        (self.home / ".claude.json").write_text("{not json\n")
        rc, out = self.migrate()
        self.assertNotEqual(rc, 0, out)
        self.assertIn("claude", out)
        rc, out = self.migrate("--apply")
        self.assertNotEqual(rc, 0, out)
        self.assertFalse((self.home / NEW).exists(), "nothing moved")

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
