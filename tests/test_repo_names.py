"""The platform's per-repo folders and refs moved from one spelling to the other (bin/repo_names.py, the
rename-platform-dirs op of project-git-job.py; docs/design/rename-migrate.md, step 3.1).

    bin/py -m unittest tests.test_repo_names
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
import names  # noqa: E402
import repo_names  # noqa: E402

OLD, NEW = names.old("repo_dir"), names.new("repo_dir")


def git(cwd, *args) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True, env={
        **env, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@t"}).stdout


class Moves(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.ws = self.tmp / "ws"
        self.ws.mkdir()
        git(self.ws, "init", "-q", "-b", "main")
        git(self.ws, "commit", "-q", "--allow-empty", "-m", "one")
        git(self.ws, "worktree", "add", "-q", "-b", "side", str(self.tmp / "wt"))
        self.common = self.ws / ".git"
        (self.common / OLD / "outbox").mkdir(parents=True)
        (self.common / OLD / "outbox" / "m1.json").write_text("{}")
        (self.common / "worktrees" / "wt" / OLD / "cache").mkdir(parents=True)
        git(self.ws, "update-ref", f"refs/{OLD}/incoming", "HEAD")
        git(self.ws, "update-ref", f"refs/{OLD}/kept", "HEAD")
        git(self.ws, "pack-refs", "--all")
        git(self.ws, "update-ref", f"refs/{OLD}/loose", "HEAD")
        (self.common / "info").mkdir(exist_ok=True)
        (self.common / "info" / "exclude").write_text(f"# local\n.{OLD}/\n.agent-memory\n")
        (self.ws / f".{OLD}").mkdir()
        (self.ws / f".{OLD}" / "merge-branch.lock").write_text("")
        (self.tmp / "wt" / f".{OLD}").mkdir()

    def refs(self) -> set[str]:
        return {line.split()[1] for line in git(self.ws, "show-ref").splitlines()}

    def test_moved_and_back(self):
        before = self.refs()
        self.assertIsNone(repo_names.plan(self.common, self.ws, OLD, NEW)["refused"])
        out = repo_names.move(self.common, self.ws, OLD, NEW)
        self.assertTrue((self.common / NEW / "outbox" / "m1.json").is_file())
        self.assertFalse(os.path.lexists(self.common / OLD))
        self.assertTrue((self.common / "worktrees" / "wt" / NEW / "cache").is_dir())
        self.assertTrue((self.ws / f".{NEW}" / "merge-branch.lock").is_file())
        self.assertTrue((self.tmp / "wt" / f".{NEW}").is_dir())
        self.assertEqual(self.refs(), {r.replace(f"refs/{OLD}/", f"refs/{NEW}/") for r in before})
        self.assertIn(f".{NEW}/\n", (self.common / "info" / "exclude").read_text())
        self.assertTrue(out["exclude"])
        git(self.ws, "fsck", "--no-progress")
        self.assertEqual(repo_names.plan(self.common, self.ws, OLD, NEW)["steps"], [], "a second run has nothing to do")
        repo_names.move(self.common, self.ws, NEW, OLD)   # the rollback
        self.assertEqual(self.refs(), before)
        self.assertTrue((self.common / OLD / "outbox" / "m1.json").is_file())
        self.assertIn(f".{OLD}/\n", (self.common / "info" / "exclude").read_text())

    def test_a_stray_cache_beside_the_new_folder_goes(self):
        shutil.rmtree(self.common / OLD)
        (self.common / OLD / "test-output").mkdir(parents=True)
        (self.common / NEW / "outbox").mkdir(parents=True)
        out = repo_names.move(self.common, self.ws, OLD, NEW)
        self.assertIn(str(self.common / OLD), out["deleted"])
        self.assertTrue((self.common / NEW / "outbox").is_dir())

    def test_a_new_folder_holding_only_caches_gives_way(self):
        """A renderer of the new spelling made <workspace>/.brunna/tmp since the switch (a fenced project): the old
        folder, which holds the state, takes its place."""
        (self.ws / f".{NEW}" / "tmp").mkdir(parents=True)
        out = repo_names.move(self.common, self.ws, OLD, NEW)
        self.assertIn(str(self.ws / f".{NEW}"), out["deleted"])
        self.assertTrue((self.ws / f".{NEW}" / "merge-branch.lock").is_file())
        self.assertFalse((self.ws / f".{NEW}" / "tmp").exists())
        self.assertFalse((self.ws / f".{OLD}").exists())

    def test_both_holding_state_refuses_and_writes_nothing(self):
        (self.common / NEW / "outbox").mkdir(parents=True)
        p = repo_names.plan(self.common, self.ws, OLD, NEW)
        self.assertIn("both", p["refused"])
        with self.assertRaises(repo_names.Refused):
            repo_names.move(self.common, self.ws, OLD, NEW)
        self.assertTrue((self.common / OLD / "outbox" / "m1.json").is_file())
        self.assertTrue((self.common / "refs" / OLD / "loose").is_file())

    def test_the_same_ref_in_both_spellings_keeps_one(self):
        git(self.ws, "update-ref", f"refs/{NEW}/incoming", "HEAD")
        repo_names.move(self.common, self.ws, OLD, NEW)
        self.assertNotIn(f"refs/{OLD}/incoming", self.refs())
        git(self.ws, "commit", "-q", "--allow-empty", "-m", "two")
        git(self.ws, "update-ref", f"refs/{OLD}/loose", "HEAD")   # a differing one
        self.assertIn("differ", repo_names.plan(self.common, self.ws, OLD, NEW)["refused"])

    def test_a_link_is_refused_not_followed(self):
        shutil.rmtree(self.common / OLD)
        (self.tmp / "elsewhere").mkdir()
        (self.common / OLD).symlink_to(self.tmp / "elsewhere")
        self.assertIn("link", repo_names.plan(self.common, self.ws, OLD, NEW)["refused"])

    def test_the_op_as_a_job(self):
        """project-git-job.py's op, which project_git runs as the project: JSON back."""
        job = [sys.executable, str(ROOT / "bin" / "project-git-job.py"), "rename-platform-dirs", str(self.common),
               str(self.ws), OLD, NEW]
        r = subprocess.run([*job, "git,workspace", "--check"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(json.loads(r.stdout)["steps"])
        r = subprocess.run(job, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertGreater(json.loads(r.stdout)["refs"], 0)
        bad = subprocess.run([*job[:-2], OLD, "other"], capture_output=True, text=True)
        self.assertEqual(bad.returncode, 2)


class Records(Moves):
    """The record of a move undoes exactly that move: never a folder or ref that was in the new spelling before it."""
    def test_back_by_the_record_leaves_what_was_there_before(self):
        # already in the new spelling before the move: a worktree's folder, a ref, and the exclude's line
        (self.common / "worktrees" / "wt" / NEW).mkdir()
        (self.common / "worktrees" / "wt" / NEW / "live").write_text("x")
        shutil.rmtree(self.common / "worktrees" / "wt" / OLD)
        git(self.ws, "update-ref", f"refs/{NEW}/theirs", "HEAD")
        shutil.rmtree(self.tmp / "wt" / f".{OLD}")
        (self.tmp / "wt" / f".{NEW}").mkdir()
        (self.tmp / "wt" / f".{NEW}" / "live").write_text("x")
        planned = repo_names.plan(self.common, self.ws, OLD, NEW)["record"]
        out = repo_names.move(self.common, self.ws, OLD, NEW)
        self.assertEqual(out["record"]["folders"], planned["folders"])
        self.assertEqual(sorted(out["record"]["folders"]), ["git:.", "top"])
        back = repo_names.move(self.common, self.ws, NEW, OLD, only=out["record"])
        self.assertTrue((self.common / OLD / "outbox" / "m1.json").is_file())
        self.assertTrue((self.ws / f".{OLD}" / "merge-branch.lock").is_file())
        self.assertTrue((self.common / "worktrees" / "wt" / NEW / "live").is_file(), "never moved: left")
        self.assertTrue((self.tmp / "wt" / f".{NEW}" / "live").is_file(), "never moved: left")
        refs = self.refs()
        self.assertIn(f"refs/{NEW}/theirs", refs)
        self.assertTrue({f"refs/{OLD}/incoming", f"refs/{OLD}/kept", f"refs/{OLD}/loose"} <= refs, refs)
        self.assertEqual((self.common / "info" / "exclude").read_text(), f"# local\n.{OLD}/\n.agent-memory\n")
        self.assertGreater(back["refs"], 0)

    def test_a_ref_dropped_as_the_same_is_written_again_in_its_spelling(self):
        git(self.ws, "update-ref", f"refs/{NEW}/loose", "HEAD")   # the same value in both
        out = repo_names.move(self.common, self.ws, OLD, NEW)
        self.assertEqual(out["record"]["refs"]["loose"], "dropped")
        repo_names.move(self.common, self.ws, NEW, OLD, only=out["record"])
        self.assertTrue({f"refs/{OLD}/loose", f"refs/{NEW}/loose"} <= self.refs())

    def test_an_exclude_changed_since_is_left(self):
        out = repo_names.move(self.common, self.ws, OLD, NEW)
        (self.common / "info" / "exclude").write_text(f".{NEW}/\nmine\n")
        repo_names.move(self.common, self.ws, NEW, OLD, only=out["record"])
        self.assertEqual((self.common / "info" / "exclude").read_text(), f".{NEW}/\nmine\n")

    def test_a_stale_old_workspace_folder_is_kept_beside_the_live_one(self):
        (self.ws / f".{NEW}").mkdir()
        (self.ws / f".{NEW}" / "outbox").mkdir()
        self.assertIsNotNone(repo_names.plan(self.common, self.ws, OLD, NEW, ("workspace",))["refused"])
        got = repo_names.plan(self.common, self.ws, OLD, NEW, ("workspace",), stale=True)
        self.assertIsNone(got["refused"])
        self.assertEqual(got["kept"], [str(self.ws / f".{OLD}")])
        out = repo_names.move(self.common, self.ws, OLD, NEW, ("workspace",), stale=True)
        self.assertEqual(out["kept"], [str(self.ws / f".{OLD}")])
        self.assertTrue((self.ws / f".{OLD}" / "merge-branch.lock").is_file())
        self.assertNotIn("top", out["record"]["folders"])

    def test_a_live_new_folder_holding_only_caches_isnt_replaced_by_a_stale_old_one(self):
        (self.ws / f".{NEW}" / "tmp").mkdir(parents=True)
        out = repo_names.move(self.common, self.ws, OLD, NEW, ("workspace",), stale=True)
        self.assertEqual(out["kept"], [str(self.ws / f".{OLD}")])
        self.assertTrue((self.ws / f".{NEW}" / "tmp").is_dir())
        self.assertFalse((self.ws / f".{NEW}" / "merge-branch.lock").exists())

    def test_the_op_takes_the_record(self):
        out = repo_names.move(self.common, self.ws, OLD, NEW)
        r = subprocess.run([sys.executable, str(ROOT / "bin" / "project-git-job.py"), "rename-platform-dirs",
                            str(self.common), str(self.ws), NEW, OLD, "git,workspace",
                            f"--only={json.dumps(out['record'])}"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.common / OLD / "outbox" / "m1.json").is_file())


if __name__ == "__main__":
    unittest.main()
