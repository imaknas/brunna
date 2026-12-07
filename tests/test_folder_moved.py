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

    def test_claude_codes_own_rule_for_the_name(self):
        """Every character but a letter or digit is `-` (an underscore, a space): its records are found and moved."""
        o = self.records / "-w-first-last-app"
        o.mkdir()
        runtime_ports.folder_moved("/w/first_last app", "/w/renamed")
        self.assertTrue((self.records / "-w-renamed").is_dir() and o.is_symlink())

    def test_renamed_back_is_no_loop(self):
        runtime_ports.folder_moved(self.old, self.new)
        runtime_ports.folder_moved(self.new, self.old)
        self.assertTrue(self.o.is_dir() and not self.o.is_symlink(), "back at its old name")
        self.assertEqual((self.o / "a.jsonl").read_text(), "one\n")
        self.assertTrue(self.n.is_symlink() and self.n.resolve() == self.o.resolve())

    def test_a_path_too_long_for_the_rule_is_left_and_said(self):
        done = runtime_ports.folder_moved(self.old, "/w/" + "x" * 300)
        self.assertEqual(len(done), 1)
        self.assertIn("skipped", done[0])
        self.assertTrue(self.o.is_dir() and not self.o.is_symlink())


class UserFiles(unittest.TestCase):
    """The folder's entries in the user-level settings (migrate-names, on the owner's yes): Claude Code's ~/.claude.json
    per-folder entries, Codex's per-folder trust. Never by the default call rename-project.sh makes."""

    def setUp(self):
        self.home = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        p = mock.patch.dict(os.environ, {"HOME": str(self.home), "CODEX_HOME": str(self.home / "cx")})
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop("CLAUDE_CONFIG_DIR", None)
        import json
        self.cj = self.home / ".claude.json"
        self.cj.write_text(json.dumps({"numStartups": 3, "projects": {
            "/w/agent-hub": {"hasTrustDialogAccepted": True}, "/w/agent-hub/.claude/worktrees/x": {"a": 1},
            "/w/agent-hub-other": {"b": 2}}}, indent=2))
        (self.home / "cx").mkdir()
        self.toml = self.home / "cx" / "config.toml"
        self.toml.write_text('model = "m"\n\n[projects."/w/agent-hub"]\ntrust_level = "trusted"\n\n'
                             '[projects."/w/agent-hub-other"]\ntrust_level = "trusted"\n')
        st = self.home / "state"
        st.mkdir()
        import hubconf
        p = mock.patch.object(hubconf, "STATE", st)
        p.start()
        self.addCleanup(p.stop)

    def test_not_by_default(self):
        before = (self.cj.read_text(), self.toml.read_text())
        runtime_ports.folder_moved("/w/agent-hub", "/w/brunna")
        self.assertEqual((self.cj.read_text(), self.toml.read_text()), before)

    def test_planned_then_moved(self):
        import json
        plan = runtime_ports.folder_moved("/w/agent-hub", "/w/brunna", user_files=True, apply=False)
        self.assertEqual(sorted((r["runtime"], r["from"], r["to"]) for r in plan),
                         [("claude", "/w/agent-hub", "/w/brunna"),
                          ("claude", "/w/agent-hub/.claude/worktrees/x", "/w/brunna/.claude/worktrees/x"),
                          ("codex", "/w/agent-hub", "/w/brunna")])
        self.assertIn("/w/agent-hub", self.cj.read_text(), "a plan writes nothing")
        runtime_ports.folder_moved("/w/agent-hub", "/w/brunna", user_files=True)
        doc = json.loads(self.cj.read_text())
        self.assertEqual(sorted(doc["projects"]), ["/w/agent-hub-other", "/w/brunna", "/w/brunna/.claude/worktrees/x"])
        self.assertEqual(doc["numStartups"], 3)
        self.assertEqual(self.toml.read_text(), 'model = "m"\n\n[projects."/w/brunna"]\ntrust_level = "trusted"\n\n'
                                                '[projects."/w/agent-hub-other"]\ntrust_level = "trusted"\n')
        self.assertEqual(runtime_ports.folder_moved("/w/agent-hub", "/w/brunna", user_files=True), [], "done once")
        runtime_ports.folder_moved("/w/brunna", "/w/agent-hub", user_files=True)   # a rollback
        self.assertIn('"/w/agent-hub"]', self.toml.read_text())
        self.assertIn("/w/agent-hub", json.loads(self.cj.read_text())["projects"])

    def test_both_paths_there_is_left_and_said(self):
        import json
        doc = json.loads(self.cj.read_text())
        doc["projects"]["/w/brunna"] = {"c": 3}
        self.cj.write_text(json.dumps(doc))
        got = runtime_ports.folder_moved("/w/agent-hub", "/w/brunna", user_files=True)
        self.assertTrue(any("skipped" in r for r in got))
        self.assertEqual(json.loads(self.cj.read_text())["projects"]["/w/brunna"], {"c": 3})


if __name__ == "__main__":
    unittest.main()
