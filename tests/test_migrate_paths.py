"""Where migrate-names keeps what outlives the folders it moves (bin/migrate_paths.py), and the scheduler watchdog's
inline copy of it and its reading of the maintenance mark (docs/design/rename-migrate.md, step 2).

    bin/py -m unittest tests.test_migrate_paths
"""
import importlib.util
import json
import os
import pathlib
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
import migrate_paths  # noqa: E402
import names  # noqa: E402


class Watchdog(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        for d in ("hub/.state", "hub/.logs", "inst/config", "inst/secrets", "home"):
            (self.tmp / d).mkdir(parents=True)
        (self.tmp / "inst" / "config" / "brunna.json").write_text(json.dumps({"language": {"ui": "en"},
                                                                               "alerts": {"ntfy": {"topic": "t"}}}))
        (self.tmp / "hub" / ".hub-home").write_text(str(self.tmp / "inst") + "\n")
        p = mock.patch.dict(os.environ, {**names.env_strip(os.environ), "HOME": str(self.tmp / "home")}, clear=True)
        p.start()
        self.addCleanup(p.stop)

    def load(self):
        env = names.env_set({}, "ROOT", str(self.tmp / "hub"))
        names.env_set(env, "LANG_UI", "en")
        with mock.patch.dict(os.environ, env):
            spec = importlib.util.spec_from_file_location("watchdog_mark", ROOT / "bin" / "scheduler-watchdog.py")
            m = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(m)
        return m

    def test_inline_copy(self):
        m = self.load()
        self.assertEqual(m.MIGRATE, {"dir": names.new("product"), "journal": migrate_paths.JOURNAL,
                                     "mark": migrate_paths.MARK})
        self.assertEqual(m.migrate_file("journal"), migrate_paths.journal_path())
        self.assertEqual(m.migrate_file("mark"), migrate_paths.mark_path())

    def sent(self, m):
        out = []

        def send(text):
            out.append(text)
            return True
        with mock.patch.object(m, "send", side_effect=send), mock.patch.object(m, "details", return_value=""):
            rc = m.main()
        return rc, out

    def test_a_held_mark_keeps_a_stopped_scheduler_quiet(self):
        migrate_paths.write_atomic(migrate_paths.mark_path(), json.dumps({"until": time.time() + 3600}))
        m = self.load()
        rc, out = self.sent(m)   # no heartbeat at all: without the mark this would alert
        self.assertEqual((rc, out), (0, []))
        self.assertIn("migration is under way", (self.tmp / "hub" / ".logs" / "scheduler-watchdog.log").read_text())

    def test_an_expired_mark_tells_of_the_half_done_migration_once(self):
        migrate_paths.write_atomic(migrate_paths.mark_path(), json.dumps(
            {"until": time.time() - 1, "journal": str(migrate_paths.journal_path())}))
        m = self.load()
        rc, out = self.sent(m)
        self.assertEqual(rc, 0)
        self.assertEqual(len(out), 1)
        self.assertIn("migrate-names", out[0])
        self.assertIn(str(migrate_paths.journal_path()), out[0])
        self.assertEqual(self.sent(m)[1], [], "reminded only after REMIND_H hours")

    def test_the_alert_names_the_command_in_the_checkout_that_holds_it(self):
        """Stopped between the checkout's rename and its link: the command on PATH points at a folder that isn't there,
        so the alert names the new checkout's own."""
        old, new = self.tmp / "gone", self.tmp / "renamed"
        (new / "bin").mkdir(parents=True)
        (new / "bin" / "brunna").write_text("#!/bin/sh\n")
        migrate_paths.write_atomic(migrate_paths.journal_path(), json.dumps(
            {"plan": {"checkout": {"old": str(old), "new": str(new)}}}))
        migrate_paths.write_atomic(migrate_paths.mark_path(), json.dumps({"until": time.time() - 1}))
        m = self.load()
        rc, out = self.sent(m)
        self.assertEqual(rc, 0)
        self.assertIn(f"{new}/bin/brunna migrate-names --resume", out[0])

    def test_no_mark_is_the_ordinary_check(self):
        m = self.load()
        self.assertIsNone(m.maintenance())

    def test_the_journal_says_where_the_instance_is_while_it_moves(self):
        """.hub-home names a folder that isn't there (the instance renamed, the pointer not yet rewritten)."""
        moved = self.tmp / "moved"
        (self.tmp / "inst").rename(moved)
        migrate_paths.write_atomic(migrate_paths.journal_path(), json.dumps({"instance": str(moved)}))
        m = self.load()
        self.assertEqual(m.CONFIG_DIR, moved / "config")
        self.assertTrue(m.SETTINGS.is_file())

    def test_imports_nothing_of_the_platform(self):
        """The mark is read without bin/migrate_paths.py (tests/test_python_floor.py holds the rest)."""
        self.assertNotIn("import migrate_paths", (ROOT / "bin" / "scheduler-watchdog.py").read_text())


class Journal(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        p = mock.patch.dict(os.environ, {"HOME": self.home})
        p.start()
        self.addCleanup(p.stop)

    def test_outside_every_moving_folder(self):
        self.assertEqual(migrate_paths.journal_path().parent,
                         pathlib.Path(self.home) / ".local" / "state" / names.new("product"))

    def test_an_unreadable_journal_is_not_taken_for_none(self):
        migrate_paths.write_atomic(migrate_paths.journal_path(), "{half")
        with self.assertRaises(ValueError):
            migrate_paths.read_journal()
        self.assertTrue(migrate_paths.migration_open())

    def test_a_write_never_goes_through_a_file_found_at_its_temporary_name(self):
        """What the pid-named temporary file let happen: a file left at that name (or a link there) written through."""
        j = migrate_paths.journal_path()
        j.parent.mkdir(parents=True)
        other = pathlib.Path(self.home) / "other"
        other.write_text("theirs")
        os.symlink(other, j.with_name(f".{j.name}.{os.getpid()}.tmp"))
        migrate_paths.write_atomic(j, '{"status": "running"}\n')
        self.assertEqual(other.read_text(), "theirs")
        self.assertEqual(migrate_paths.read_journal(), {"status": "running"})
        self.assertFalse(j.is_symlink())

    def test_a_failed_write_leaves_the_journal_and_nothing_beside_it(self):
        j = migrate_paths.journal_path()
        migrate_paths.write_atomic(j, '{"status": "running"}\n')
        with mock.patch.object(os, "fsync", side_effect=OSError("disk")), self.assertRaises(OSError):
            migrate_paths.write_atomic(j, '{"status": "verified"}\n')
        self.assertEqual(migrate_paths.read_journal(), {"status": "running"})
        self.assertEqual(sorted(f.name for f in j.parent.iterdir()), [j.name])

    def test_mark_states(self):
        self.assertIsNone(migrate_paths.mark_state())
        migrate_paths.write_atomic(migrate_paths.mark_path(), json.dumps({"until": 100}))
        self.assertEqual(migrate_paths.mark_state(now=50), "held")
        self.assertEqual(migrate_paths.mark_state(now=150), "expired")


if __name__ == "__main__":
    unittest.main()
