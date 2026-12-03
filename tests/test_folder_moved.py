"""A moved project folder's agent records (runtime_ports.folder_moved; Claude Code's adapter): moved, the old name left
as a link, one copy whichever path a session opens.

    bin/py -m unittest tests.test_folder_moved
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
import runtime_ports  # noqa: E402


class FolderMoved(unittest.TestCase):
    def setUp(self):
        self.home = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        p = mock.patch.dict(os.environ, {"HOME": str(self.home)})
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop("CLAUDE_CONFIG_DIR", None)
        self.records = self.home / ".claude" / "projects"
        self.old, self.new = "/w/old.app", "/w/new.app"
        self.o, self.n = self.records / "-w-old-app", self.records / "-w-new-app"
        (self.o / "memory").mkdir(parents=True)
        (self.o / "a.jsonl").write_text("one\n")
        (self.records / "-w-old-app--claude-worktrees-fix").mkdir()
        (self.records / "-w-old-app-other").mkdir()   # another project whose name starts the same: not touched

    def test_moved_and_linked(self):
        done = runtime_ports.folder_moved(self.old, self.new)
        self.assertEqual((self.n / "a.jsonl").read_text(), "one\n")
        self.assertTrue(self.o.is_symlink() and self.o.resolve() == self.n.resolve())
        self.assertTrue((self.records / "-w-old-app--claude-worktrees-fix").is_symlink(), "a worktree's record too")
        self.assertFalse((self.records / "-w-old-app-other").is_symlink())
        self.assertEqual(len(done), 2)

    def test_a_record_already_at_the_new_name_gets_what_it_lacks(self):
        self.n.mkdir()
        (self.n / "a.jsonl").write_text("one\ntwo\n")   # opened at the new path already: newer, kept
        (self.o / "b.jsonl").write_text("b\n")
        done = runtime_ports.folder_moved(self.old, self.new)
        self.assertEqual((self.n / "a.jsonl").read_text(), "one\ntwo\n")
        self.assertEqual((self.n / "b.jsonl").read_text(), "b\n")
        backup = self.records / "-w-old-app.before-rename"
        self.assertEqual((backup / "a.jsonl").read_text(), "one\n")
        self.assertTrue(self.o.is_symlink())
        self.assertEqual(done[0]["backup"], str(backup))

    def test_a_second_run_changes_nothing(self):
        runtime_ports.folder_moved(self.old, self.new)
        self.assertEqual(runtime_ports.folder_moved(self.old, self.new), [])


if __name__ == "__main__":
    unittest.main()
