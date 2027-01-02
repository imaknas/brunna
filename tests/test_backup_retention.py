"""backup.py's retention rules run on Sundays, and after a missed Sunday at the next backup (docs/design/newcomer-path.md
B7: a machine that sleeps through Sunday doesn't wait a whole week).

    bin/py -m unittest tests.test_backup_retention
"""
import datetime
import importlib.machinery
import importlib.util
import json
import os
import pathlib
import shutil
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("backup_retention", str(ROOT / "bin" / "backup.py"))
spec = importlib.util.spec_from_loader("backup_retention", loader)
backup = importlib.util.module_from_spec(spec)
loader.exec_module(backup)

SUN = datetime.date(2026, 11, 1)


class RetentionDue(unittest.TestCase):
    def test_table(self):
        d = datetime.timedelta
        for today, last, due in [
                (SUN, SUN - d(7), True),            # an ordinary Sunday
                (SUN, SUN, False),                  # already ran today
                (SUN + d(1), SUN - d(7), True),     # slept through Sunday: Monday catches up
                (SUN + d(1), SUN, False),           # ran on Sunday: not again on Monday
                (SUN + d(3), SUN - d(2), False),    # less than a week since the last run, not Sunday
                (SUN + d(2), None, True)]:          # never ran (or the record is gone)
            with self.subTest(today=today, last=last):
                self.assertEqual(backup.retention_due(today, last), due)


class VerifyFolder(unittest.TestCase):
    """The whole latest backup is restored for the check: into the platform's private temp folder, never .state, which a
    sandboxed project is denied only entry by entry (docs/design/capabilities.md 11-08, A1 point 8)."""

    def test_restored_into_the_private_temp_folder(self):
        import tempfile
        from unittest import mock
        made = []
        real = tempfile.mkdtemp

        def mkdtemp(**kw):
            made.append(pathlib.Path(kw["dir"]))
            return real(**kw)
        with tempfile.TemporaryDirectory() as out, tempfile.TemporaryDirectory() as top, \
                mock.patch.object(backup, "OUT", pathlib.Path(out)), \
                mock.patch.object(backup.hubconf, "private_tmp", lambda: pathlib.Path(top)), \
                mock.patch.object(backup.tempfile, "mkdtemp", mkdtemp), \
                mock.patch.object(backup, "restic", mock.Mock(side_effect=RuntimeError("no restic here"))), \
                mock.patch.object(backup, "fail", lambda stage, err: 1):
            self.assertEqual(backup.cmd_verify(), 1)
            self.assertEqual(made, [pathlib.Path(top)])
            self.assertEqual(list(pathlib.Path(top).iterdir()), [], "removed afterwards")


class VerifyRoom(unittest.TestCase):
    """The projects' declared data (hundreds of GB) isn't restored, only looked up in the snapshot, and nothing is
    restored that the disk has no room for: a whole restore filled the disk twice while others were working on it."""

    def verify(self, free: int, data_held: bool = True) -> tuple[int, list, list]:
        import sqlite3
        import subprocess
        top = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        kept, data, private = top / "kept", top / "data[1]", top / "private"
        for d in (kept, data, private):
            d.mkdir()
        calls, said = [], []

        def restic(*a, **k):
            calls.append(a)
            out = ""
            if a[0] == "restore" and "--dry-run" in a:
                out = json.dumps({"message_type": "summary", "total_bytes": 5 << 30})
            elif a[0] == "restore":
                to = pathlib.Path(a[a.index("--target") + 1])
                staged = to / "s" / "backup-staging"
                (staged / "sqlite").mkdir(parents=True)
                (staged / "git").mkdir()
                with sqlite3.connect(staged / "sqlite" / "bus.db") as c:
                    c.execute("create table t (x)")
                c.close()
                (staged / "manifest.json").write_text(json.dumps({"sqlite": ["bus"], "bundles": []}))
                there = to / str(kept).lstrip("/")
                there.mkdir(parents=True)
                (there / "f").write_text("x")
                there.chmod(0o500)   # a read-only folder is removed too
            elif a[0] == "ls" and data_held:
                out = json.dumps({"path": str(data), "type": "dir"})
            return subprocess.CompletedProcess(a, 0, out, "")
        entry = mock.Mock(path=data)
        (private / f"{backup.VERIFY_PREFIX}old" / "x").mkdir(parents=True)
        (private / f"{backup.VERIFY_PREFIX}old" / "x").chmod(0o500)
        with mock.patch.object(backup.hubconf, "private_tmp", lambda: private), mock.patch.object(backup, "restic", restic), \
                mock.patch.object(backup, "declared", lambda: [entry]), mock.patch.object(backup, "included", lambda: [kept, data]), \
                mock.patch.object(backup, "OUT", top / "out"), mock.patch.object(backup, "say", lambda m: None), \
                mock.patch.object(backup, "fail", lambda stage, err: said.append(err) or 1), \
                mock.patch.object(backup.shutil, "disk_usage", lambda p: mock.Mock(free=free)):
            code = backup.cmd_verify()
        self.assertEqual(list(private.iterdir()), [], "nothing is left behind, a killed test's folder included")
        return code, calls, said

    def test_the_declared_data_is_looked_up_not_restored(self):
        code, calls, said = self.verify(100 << 30)
        self.assertEqual((code, said), (0, []))
        real = next(a for a in calls if a[0] == "restore" and "--dry-run" not in a)
        self.assertTrue(real[real.index("--exclude") + 1].endswith("data\\[1]"), real)
        self.assertEqual([a[0] for a in calls], ["restore", "restore", "ls", "check"])

    def test_declared_data_the_snapshot_lacks_is_missing(self):
        code, _calls, said = self.verify(100 << 30, data_held=False)
        self.assertEqual(code, 1)
        self.assertIn("data[1]", said[0])

    def test_one_at_a_time(self):
        import fcntl
        with tempfile.TemporaryDirectory() as top, mock.patch.object(backup, "OUT", pathlib.Path(top)), \
                mock.patch.object(backup, "say", lambda m: None), mock.patch.object(backup, "verify") as verify, \
                (pathlib.Path(top) / "verify.lock").open("w") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            self.assertEqual(backup.cmd_verify(), 1)
            verify.assert_not_called()

    def test_a_link_in_a_leftovers_place_is_only_unlinked(self):
        with tempfile.TemporaryDirectory() as top:
            there, link = pathlib.Path(top, "there"), pathlib.Path(top, "link")
            (there / "sub").mkdir(parents=True)
            (there / "sub").chmod(0o755)
            link.symlink_to(there)
            backup.remove_tree(link)
            self.assertFalse(link.is_symlink())
            self.assertEqual((there / "sub").stat().st_mode & 0o777, 0o755)

    def test_no_room_restores_nothing(self):
        code, calls, said = self.verify(24 << 30)
        self.assertEqual((code, len(said), len(calls)), (1, 1, 1))
        self.assertIn("--dry-run", calls[0])


class SharedState(unittest.TestCase):
    """The renames record left .state for hubconf.shared() (11-08): a backup of .state takes it too."""

    def test_state_in_include_takes_the_shared_state(self):
        from unittest import mock
        with mock.patch.object(backup, "CFG", {"include": [".state", "~/elsewhere"]}):
            got = backup.included()
            self.assertIn(backup.hubconf.shared(), got)
            self.assertTrue(backup.covers(backup.hubconf.shared() / backup.hubconf.RENAMES_FILE))
        with mock.patch.object(backup, "CFG", {"include": ["~/elsewhere"]}):
            self.assertNotIn(backup.hubconf.shared(), backup.included())


class Grouping(unittest.TestCase):
    """Retention groups by host and tags, never by paths: after migrate-names moves the folders, the old snapshots and
    the new ones are one group (docs/design/rename-migrate.md, "Backups")."""

    def instance(self) -> pathlib.Path:
        """A fake HOME and state folder: no journal and no migrated stamp to begin with."""
        home = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, home, ignore_errors=True)
        env = mock.patch.dict(os.environ, {"HOME": str(home)})
        env.start()
        self.addCleanup(env.stop)
        stamp = mock.patch.object(backup.hubconf, "migrated_stamp", lambda: home / "names-migrated.json")
        stamp.start()
        self.addCleanup(stamp.stop)
        return home

    def test_an_unmigrated_instance_keeps_restics_default_grouping(self):
        self.instance()
        args = backup.forget_args({"daily": 3})
        self.assertNotIn("--group-by", args)
        self.assertEqual(args[args.index("--keep-daily") + 1], "3")
        self.assertIn("--prune", args)
        mp = backup.migrate_paths
        for status in ("planned", "running", "rolled-back", "rolled-back-except"):
            mp.write_atomic(mp.journal_path(), json.dumps({"status": status}))
            self.assertNotIn("--group-by", backup.forget_args({}), status)
        mp.write_atomic(mp.journal_path(), "{not json")
        self.assertNotIn("--group-by", backup.forget_args({}), "a journal it can't read isn't a migrated instance")

    def test_a_migrated_instance_groups_by_host_and_tags(self):
        home = self.instance()
        mp = backup.migrate_paths
        for status in ("verified", "finished"):
            mp.write_atomic(mp.journal_path(), json.dumps({"status": status}))
            args = backup.forget_args({"daily": 3})
            self.assertEqual(args[args.index("--group-by") + 1], "host,tags", status)
            self.assertEqual(args[args.index("--keep-daily") + 1], "3")
        mp.journal_path().unlink()
        self.assertNotIn("--group-by", backup.forget_args({}))
        (home / "names-migrated.json").write_text(json.dumps({"release": "1", "by": "verify"}))
        args = backup.forget_args({})
        self.assertEqual(args[args.index("--group-by") + 1], "host,tags", "the migrated stamp")

    def test_held_while_a_migration_is_open(self):
        import json
        import os
        import shutil
        import tempfile
        from unittest import mock
        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home, ignore_errors=True)
        with mock.patch.dict(os.environ, {"HOME": home}):
            mp = backup.migrate_paths
            self.assertFalse(mp.migration_open())
            mp.write_atomic(mp.journal_path(), json.dumps({"status": "running"}))
            self.assertTrue(mp.migration_open())
            mp.write_atomic(mp.journal_path(), json.dumps({"status": "verified"}))
            self.assertTrue(mp.migration_open(), "the forget waits until --finish")
            mp.write_atomic(mp.journal_path(), json.dumps({"status": "finished"}))
            self.assertFalse(mp.migration_open())


if __name__ == "__main__":
    unittest.main()
