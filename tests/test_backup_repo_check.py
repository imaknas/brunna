"""The backup makes its restic repository only when restic says there is none (12-04: with the B2 storage cap reached,
the check that reads the config couldn't write its lock, failed, and init ran against the existing repository; the
alert then said "init failed" instead of why).

    bin/py -m unittest tests.test_backup_repo_check
"""
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
import backup  # noqa: E402

CAP = "Save(<lock/4fe6d7e2d6>) returned error: b2_get_upload_url: 403: Cannot upload files, storage cap exceeded."
MISSING = ("Fatal: repository does not exist: unable to open config file: stat /x/config: no such file or directory\n"
           "Is there a repository at the following location?\n/x\n")


class RepoCheck(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        (self.tmp / "pw").write_text("x\n")
        self.calls = []
        for p in (mock.patch.object(backup, "PASSWORD", self.tmp / "pw"), mock.patch.object(backup, "say", lambda m: None),
                  mock.patch.dict(backup.CFG, {"repo": "b2:bucket:path"})):
            p.start()
            self.addCleanup(p.stop)

    def run_with(self, check_rc, stderr):
        def fake(*args, check=True, capture=False):
            self.calls.append(args)
            rc = check_rc if args[0] == "cat" else 0
            return subprocess.CompletedProcess(["restic", *args], rc, "", stderr if args[0] == "cat" else "")
        with mock.patch.object(backup, "restic", fake):
            backup.ensure_repo()

    def test_the_check_takes_no_lock(self):
        self.run_with(0, "")
        self.assertEqual(self.calls, [("cat", "config", "--no-lock")])

    def test_a_repository_that_isnt_there_is_made(self):
        self.run_with(1, MISSING)
        self.assertEqual([c[0] for c in self.calls], ["cat", "init"])

    def test_any_other_failure_is_said_and_nothing_is_made(self):
        with self.assertRaises(RuntimeError) as e:
            self.run_with(1, CAP)
        self.assertIn("storage cap exceeded", str(e.exception))
        self.assertEqual([c[0] for c in self.calls], ["cat"])


if __name__ == "__main__":
    unittest.main()
