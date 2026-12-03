"""The worktrees of a sandboxed project that are outside its own folder (bin/worktrees.py outside_its_folder): the ones an
app such as Paseo, Orca or herdr makes elsewhere. The start hook leaves them alone, so a session there has no sandbox
(docs/design/workspace-apps.md, "Sandboxed projects"); the status page and glance say so. Only what is listed, and only
for a project that runs in a sandbox.

    bin/py -m unittest tests.test_outside_worktrees
"""
import pathlib
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
import hubconf  # noqa: E402
import worktrees  # noqa: E402


class Outside(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.ws = self.tmp / "workspace" / "box"
        self.ws.mkdir(parents=True)
        self.docs = {"box": {"name": "box", "paths": {"workspace": str(self.ws)}, "enforce": {"sandbox": True}},
                     "open": {"name": "open", "paths": {"workspace": str(self.tmp / "workspace" / "open")}}}
        for patch in (mock.patch.object(hubconf, "projects", lambda: self.docs),
                      mock.patch.object(hubconf, "get", lambda k, d=None: d)):
            patch.start()
            self.addCleanup(patch.stop)

    def w(self, path, exists=True):
        return {"path": str(path), "branch": "b", "exists": exists}

    def test_a_worktree_elsewhere_is_listed_and_one_in_the_folder_is_not(self):
        inside = self.w(self.ws / ".claude" / "worktrees" / "w")
        elsewhere = self.w(self.tmp / "apps" / "worktrees" / "box" / "x")
        self.assertEqual(worktrees.outside_its_folder("box", [inside, elsewhere]), [elsewhere])

    def test_a_folder_that_only_starts_with_the_projects_name_is_outside(self):
        near = self.w(str(self.ws) + "-copy/x")
        self.assertEqual(worktrees.outside_its_folder("box", [near]), [near])

    def test_dots_in_the_path_do_not_hide_it(self):
        sneaky = self.w(str(self.ws / ".." / ".." / "apps" / "x"))
        self.assertEqual(worktrees.outside_its_folder("box", [sneaky]), [sneaky])

    def test_a_worktree_whose_folder_is_gone_is_not_listed(self):
        self.assertEqual(worktrees.outside_its_folder("box", [self.w(self.tmp / "gone", exists=False)]), [])

    def test_a_project_without_a_sandbox_has_none(self):
        elsewhere = self.w(self.tmp / "apps" / "x")
        self.assertEqual(worktrees.outside_its_folder("open", [elsewhere]), [])
        self.assertEqual(worktrees.outside_its_folder("unknown", [elsewhere]), [])

    def test_the_folder_through_a_link_is_the_same_folder(self):
        link = self.tmp / "link"
        link.symlink_to(self.ws)
        self.docs["box"]["paths"]["workspace"] = str(link)
        inside = self.w(self.ws / "sub" / "w")
        self.assertEqual(worktrees.outside_its_folder("box", [inside]), [])

    def test_the_summary_carries_it(self):
        elsewhere = self.w(self.tmp / "apps" / "x")
        elsewhere.update({"merged": False, "files": [], "age_days": 1.0, "clean": True, "hidden": [], "base": "main"})
        with mock.patch.object(worktrees, "ungated_main_commits", lambda shas, project: 0):
            s = worktrees.summary("box", {"worktrees": [elsewhere], "main": []})
        self.assertEqual(s["outside"], [elsewhere])


if __name__ == "__main__":
    unittest.main()
