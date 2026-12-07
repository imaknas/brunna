"""brunna migrate-names when the owner answers no to moving the checkout, or to renaming its origin
(docs/design/rename-migrate.md, "The command"): the rest is migrated and verified, what was refused keeps its name, and
--finish removes only the links of what moved. On the fake instance of tests/migrate_fixture.py.

    bin/py -m unittest tests.test_migrate_names_answers
"""
from __future__ import annotations

import os
import pathlib
import subprocess
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import test_migrate_names_e2e as e2e  # noqa: E402

OLD, NEW = e2e.OLD, e2e.NEW


class Answers(e2e.Base):
    def origin_url(self, checkout: str) -> str:
        return subprocess.run(["git", "-C", str(self.home / checkout), "remote", "get-url", "origin"],
                              capture_output=True, text=True, check=True).stdout.strip()

    def test_no_to_the_checkout(self):
        h = self.home
        # the questions in order: the checkout, the origin, then every later one
        rc, out = self.migrate("--apply", answers=["n", "y"])
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.journal()["status"], "verified", out)
        self.assertTrue((h / OLD).is_dir() and not (h / OLD).is_symlink(), "the checkout keeps its name")
        self.assertFalse(os.path.lexists(h / NEW))
        self.assertEqual(self.pointer(OLD), h / f".{NEW}", "the instance moved all the same")
        self.assertTrue((h / "git-origin" / f"{NEW}.git").is_dir())
        self.assertEqual(self.origin_url(OLD), str(h / "git-origin" / f"{NEW}.git"))
        self.assertEqual([n for n, t in e2e.unit_texts(h).items() if str(h / NEW) + "/" in t], [])
        rc, out = self.migrate("--finish")
        self.assertEqual(rc, 0, out)
        self.assertTrue((h / OLD).is_dir() and not (h / OLD).is_symlink(), "--finish leaves the checkout")
        self.assertFalse(os.path.lexists(h / "git-origin" / f"{OLD}.git"), "the origin's link is gone")
        self.assertEqual(self.journal()["status"], "finished")
        # with the journal finished, the plan is made from the instance again: the checkout's no still holds
        rc, out = self.migrate("--verify")
        self.assertEqual(rc, 0, out)
        rc, out = self.migrate("--apply")
        self.assertEqual(rc, 0, out)
        self.assertNotIn(f"{h / NEW}", out, "the checkout's move isn't planned again")

    def test_no_to_the_origin(self):
        h = self.home
        rc, out = self.migrate("--apply", answers=["y", "n"])
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.journal()["status"], "verified", out)
        self.assertTrue((h / NEW).is_dir() and (h / OLD).is_symlink())
        self.assertTrue((h / "git-origin" / f"{OLD}.git").is_dir()
                        and not (h / "git-origin" / f"{OLD}.git").is_symlink(), "the origin keeps its name")
        self.assertFalse(os.path.lexists(h / "git-origin" / f"{NEW}.git"))
        self.assertEqual(self.origin_url(NEW), str(h / "git-origin" / f"{OLD}.git"))
        rc, out = self.migrate("--finish")
        self.assertEqual(rc, 0, out)
        self.assertFalse(os.path.lexists(h / OLD), "the checkout's link is gone")
        self.assertTrue((h / "git-origin" / f"{OLD}.git").is_dir(), "--finish leaves the origin")
        self.assertEqual(self.journal()["status"], "finished")


if __name__ == "__main__":
    unittest.main()
