"""commit-hub-files.sh commits exactly the paths it is given, a removed one's deletion included.

    bin/py -m unittest tests.test_commit_hub_files
"""
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout


class Removed(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.cfg = self.tmp / "config"
        (self.cfg / "projects").mkdir(parents=True)
        git(self.cfg, "init", "-q")
        git(self.cfg, "config", "user.email", "t@t")
        git(self.cfg, "config", "user.name", "t")
        (self.cfg / "projects" / "old.yaml").write_text("name: old\n")
        (self.cfg / "projects" / "other.yaml").write_text("x: 1\n")
        git(self.cfg, "add", "-A")
        git(self.cfg, "commit", "-q", "-m", "first")
        # a hub of its own, a git repo (the script locks in the hub's git dir; the tier's tree is an export, not a repo)
        self.hub = self.tmp / "hub"
        shutil.copytree(ROOT / "bin", self.hub / "bin", ignore=shutil.ignore_patterns("__pycache__"), symlinks=True)
        git(self.hub, "init", "-q")

    def commit(self, *paths):
        env = {**os.environ, "AGENT_HUB_CONFIG": str(self.cfg)}
        return subprocess.run([str(self.hub / "bin" / "commit-hub-files.sh"), "renamed", *paths], env=env,
                              capture_output=True, text=True, timeout=120)

    def test_a_rename_whose_removal_an_earlier_refused_commit_staged(self):
        """The rename of a registry entry, retried after its first commit was refused: the old file is in neither the
        folder nor the index (the first try staged its removal), and still goes out of the commit."""
        (self.cfg / "projects" / "old.yaml").rename(self.cfg / "projects" / "new.yaml")
        git(self.cfg, "add", "-A", "projects")   # what the refused first try left staged
        (self.cfg / "projects" / "other.yaml").write_text("x: 2\n")   # someone else's change: not committed
        r = self.commit("projects/old.yaml", "projects/new.yaml")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(git(self.cfg, "ls-tree", "--name-only", "HEAD", "projects/").split(),
                         ["projects/new.yaml", "projects/other.yaml"])
        self.assertEqual(git(self.cfg, "show", "HEAD:projects/other.yaml"), "x: 1\n", "only the paths given")

    def test_a_path_never_tracked_is_skipped(self):
        (self.cfg / "projects" / "other.yaml").write_text("x: 3\n")
        r = self.commit("projects/other.yaml", "projects/nosuch.yaml")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(git(self.cfg, "show", "HEAD:projects/other.yaml"), "x: 3\n")


if __name__ == "__main__":
    unittest.main()
