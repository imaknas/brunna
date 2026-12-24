"""A project's declared credentials go into the backup without the owner adding them to backup.include, when they are in
the project's own folders (bin/backup.py declared_secrets).

    bin/py -m unittest tests.test_backup_secrets
"""
import os
import pathlib
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
import backup  # noqa: E402
import hubconf  # noqa: E402


class DeclaredSecrets(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.ws, self.runtimes = self.tmp / "ws" / "app", self.tmp / "services"
        (self.runtimes / "app" / "secrets").mkdir(parents=True)
        self.ws.mkdir(parents=True)
        (self.runtimes / "app" / "secrets" / "key").write_text("k")
        (self.ws / ".token").write_text("t")
        (self.tmp / "elsewhere").mkdir()
        (self.tmp / "elsewhere" / "thing").write_text("x")
        self.docs = {"app": {"name": "app", "paths": {"workspace": str(self.ws)}, "runtime": {}, "secrets": []}}
        for p in (mock.patch.object(hubconf, "projects", lambda: self.docs),
                  mock.patch.object(hubconf, "p", lambda key: self.runtimes if key == "services_root" else None)):
            p.start()
            self.addCleanup(p.stop)

    def secrets(self, *entries):
        self.docs["app"]["secrets"] = list(entries)
        return backup.declared_secrets()

    def test_a_declared_secret_in_its_runtime_folder_is_taken(self):
        self.assertEqual(self.secrets({"name": "k", "path": "secrets/key"}), [self.runtimes / "app" / "secrets" / "key"])

    def test_one_in_its_workspace_given_in_full_is_taken(self):
        self.assertEqual(self.secrets({"name": "t", "path": str(self.ws / ".token")}), [self.ws / ".token"])

    def test_backup_false_a_platform_grant_and_a_missing_file_are_not(self):
        self.assertEqual(self.secrets({"name": "k", "path": "secrets/key", "backup": False, "why": "reissue"},
                                      {"name": "g", "kind": "oauth"}, {"name": "m", "path": "secrets/nope"}), [])

    def test_one_outside_its_own_folders_is_left_to_the_owner(self):
        """A project can't have a folder of the owner's taken by naming it: ~/… or an absolute path elsewhere stays
        for backup.include (check-secrets says so)."""
        self.assertEqual(self.secrets({"name": "x", "path": str(self.tmp / "elsewhere" / "thing")},
                                      {"name": "h", "path": str(self.tmp)}), [])

    def test_its_whole_folder_is_never_taken_as_a_secret(self):
        self.assertEqual(self.secrets({"name": "all", "path": str(self.runtimes / "app")}), [])

    @unittest.skipIf(os.geteuid() == 0, "root reads everything")
    def test_what_cannot_be_reached_is_left_out_and_the_rest_taken(self):
        shut = self.runtimes / "app" / "shut"
        (shut / "in").mkdir(parents=True)
        shut.chmod(0)
        self.addCleanup(shut.chmod, 0o700)
        self.assertEqual(self.secrets({"name": "x", "path": "shut/in/key"}, {"name": "k", "path": "secrets/key"}),
                         [self.runtimes / "app" / "secrets" / "key"])
        entries = [mock.Mock(path=p, backup=True) for p in (shut / "in", self.tmp / "elsewhere")]
        with mock.patch.object(backup.project_data, "entries", lambda include: entries):
            self.assertEqual([e.path for e in backup.declared()], [self.tmp / "elsewhere"])

    def test_the_same_path_twice_once(self):
        self.assertEqual(len(self.secrets({"name": "a", "path": "secrets/key"}, {"name": "b", "path": "secrets/key"})), 1)


if __name__ == "__main__":
    unittest.main()
