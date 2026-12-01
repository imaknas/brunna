"""The git broker, slice b (docs/design/git-broker.md, "Step 2 build list"): the composed operations, under the real
Seatbelt profiles with real git, through the platform's `git` from inside the project's own fenced service profile.
Every refused probe has a positive control that lands. Throwaway projects only (tests/test_git_broker.py's Fixture).
Skipped where the sandbox doesn't fence git dirs (Linux's Landlock).

    bin/run-tests   (or brunna test)
"""
import os
import pathlib
import subprocess
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from unittest import mock  # noqa: E402

import git_compose  # noqa: E402
import seatbelt  # noqa: E402
from test_git_broker import FENCED, Fixture, OwnerCanaries, plain_env  # noqa: E402

PROTECT = [{"name": ".mcp.json", "tree": False}, {"name": ".tool", "tree": True}]


class Base(Fixture):
    def pol(self, name, doc, projects=None):
        p = super().pol(name, doc, projects)
        p["protect"] = PROTECT
        p["protect_roots"] = [{"name": ".tool", "writable": ["worktrees"]}]
        return p

    def ok(self, *args, stdin=None, cwd=None):
        r = self.wrapped(*args, stdin=stdin, cwd=cwd)
        self.assertEqual(r.returncode, 0, (args, r.stderr.decode(), r.stdout.decode()))
        return r

    def commit_on(self, branch, files: dict, msg="c", base=None, cwd=None):
        """The owner commits files on a branch (made from base), then goes back to where HEAD was."""
        cwd = cwd or self.ws
        back = self.owner_git("symbolic-ref", "-q", "--short", "HEAD", cwd=cwd, check=False).stdout.strip()
        if base:
            self.owner_git("checkout", "-q", "-B", branch, base, cwd=cwd)
        else:
            self.owner_git("checkout", "-q", branch, cwd=cwd)
        for name, text in files.items():
            p = cwd / name
            if text is None:
                self.owner_git("rm", "-q", name, cwd=cwd)
                continue
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
            self.owner_git("add", name, cwd=cwd)
        self.owner_git("commit", "-q", "-m", msg, cwd=cwd)
        oid = self.owner_git("rev-parse", "HEAD", cwd=cwd).stdout.strip()
        if back:
            self.owner_git("checkout", "-q", back, cwd=cwd)
        return oid

    def status(self, cwd=None) -> str:
        return self.owner_git("status", "--porcelain", cwd=cwd).stdout

    def branch(self, cwd=None) -> str:
        return self.owner_git("symbolic-ref", "-q", "--short", "HEAD", cwd=cwd, check=False).stdout.strip()

    def canaries_quiet(self):
        """The owner's canaries after a scenario (section 6): the plants written from inside, then the owner's git;
        none runs."""
        r = self.as_project(["/bin/sh", "-c", OwnerCanaries.plant(self)])
        self.assertEqual(OwnerCanaries.owner_runs(self), [], r.stderr)

    def p2_direct(self, args, index=None):
        """P2 run directly (no broker, no check): the raw behaviour the broker's checks stand in front of."""
        prof = seatbelt.materialiser_profile(self.pol("pa", self.docs["pa"]), [self.ws], self.broker.git_paths)
        env = {**self.broker.env({}), "GIT_DIR": str(self.ws / ".git"), "GIT_WORK_TREE": str(self.ws),
               **({"GIT_INDEX_FILE": str(index)} if index else {})}
        return subprocess.run(["/usr/bin/sandbox-exec", "-p", prof, self.broker.git, *args], cwd=self.ws, env=env,
                              capture_output=True, text=True, timeout=60)


@unittest.skipUnless(FENCED, "needs Seatbelt with git-dirs-fenced (the broker refuses elsewhere)")
class Checkout(Base):
    def test_switch_and_checkout_both_ways(self):
        self.made()
        self.commit_on("b", {"g": "on b\n", "d/x": "x\n"}, base="main")
        self.ok("switch", "b")
        self.assertEqual(self.branch(), "b")
        self.assertEqual((self.ws / "g").read_text(), "on b\n")
        self.assertEqual(self.status(), "")
        self.ok("checkout", "main")
        self.assertEqual(self.branch(), "main")
        self.assertFalse((self.ws / "g").exists())
        self.assertFalse((self.ws / "d").exists())
        self.assertEqual(self.status(), "")
        self.ok("checkout", "--detach", "b")
        self.assertEqual(self.branch(), "")
        self.assertEqual(self.head(), self.owner_git("rev-parse", "b").stdout.strip())
        self.ok("switch", "-")
        self.assertEqual(self.branch(), "main")
        log = self.owner_git("reflog", "-1", "--format=%gs").stdout.strip()
        self.assertTrue(log.startswith("checkout: moving from"), log)
        self.assertFalse((self.ws / ".git" / "index.lock").exists())
        self.assertFalse(any((self.ws / ".git" / "brunna" / "git-broker").iterdir()))

    def test_switch_c_with_local_changes(self):
        self.made()
        (self.ws / "f").write_text("local\n")
        self.ok("switch", "-c", "feat")
        self.assertEqual(self.branch(), "feat")
        self.assertEqual((self.ws / "f").read_text(), "local\n")
        self.assertEqual(self.status(), " M f\n")

    def test_a_local_change_in_the_way_stops_it_and_nothing_moves(self):
        self.made()
        self.commit_on("b", {"f": "b's\n"}, base="main")
        (self.ws / "f").write_text("local\n")
        before = self.head()
        r = self.wrapped("switch", "b")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.head(), before)
        self.assertEqual(self.branch(), "main")
        self.assertEqual((self.ws / "f").read_text(), "local\n")
        self.assertFalse((self.ws / ".git" / "index.lock").exists())

    def test_a_remote_branch_under_autosetupmerge_false_and_track(self):
        self.made()
        oid = self.commit_on("tmp", {"g": "r\n"}, base="main")
        self.owner_git("remote", "add", "origin", "https://example.invalid/pa.git")
        self.owner_git("update-ref", "refs/remotes/origin/feat", oid)
        self.owner_git("branch", "-q", "-D", "tmp")
        self.ok("switch", "feat")
        self.assertEqual(self.branch(), "feat")
        self.assertEqual(self.owner_git("config", "--get", "branch.feat.remote", check=False).stdout, "")
        self.ok("switch", "-c", "feat2", "--track", "origin/feat")
        self.assertEqual(self.owner_git("config", "--get", "branch.feat2.merge").stdout.strip(), "refs/heads/feat")


@unittest.skipUnless(FENCED, "needs Seatbelt with git-dirs-fenced (the broker refuses elsewhere)")
class Merges(Base):
    def diverged(self):
        """main and b each change f's one line (a conflict); b also adds g."""
        self.made()
        self.commit_on("b", {"f": "b\n", "g": "g\n"}, base="main")
        self.commit_on("main", {"f": "m\n"})

    def test_clean_merge_makes_a_two_parent_commit(self):
        self.made()
        self.commit_on("b", {"g": "g\n"}, base="main")
        self.commit_on("main", {"h": "h\n"})
        self.ok("merge", "b")
        self.assertEqual(len(self.owner_git("rev-list", "--parents", "-n1", "HEAD").stdout.split()), 3)
        self.assertEqual((self.ws / "g").read_text(), "g\n")
        self.assertEqual(self.status(), "")
        self.assertIn("Merge branch 'b'", self.owner_git("log", "-1", "--format=%s").stdout)

    def test_fast_forward_and_ff_only(self):
        self.made()
        tip = self.commit_on("b", {"g": "g\n"}, base="main")
        self.ok("merge", "--ff-only", "b")
        self.assertEqual(self.head(), tip)
        self.assertEqual(self.status(), "")

    def test_conflicted_then_resolved_with_two_parents(self):
        self.diverged()
        before = self.head()
        r = self.wrapped("merge", "b")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual(self.head(), before)
        self.assertIn("<<<<<<<", (self.ws / "f").read_text())
        self.assertIn("UU f", self.status())
        self.assertTrue((self.ws / ".git" / "MERGE_HEAD").exists())
        (self.ws / "f").write_text("resolved\n")
        self.ok("add", "f")
        self.ok("commit", "-q", "--no-edit")
        self.assertEqual(len(self.owner_git("rev-list", "--parents", "-n1", "HEAD").stdout.split()), 3)
        self.assertEqual(self.status(), "")
        self.assertFalse((self.ws / ".git" / "MERGE_HEAD").exists())

    def test_the_owners_commit_completes_the_brokers_merge_state(self):
        self.diverged()
        self.wrapped("merge", "b")
        (self.ws / "f").write_text("resolved\n")
        self.owner_git("add", "f")
        self.owner_git("commit", "-q", "--no-edit")
        self.assertEqual(len(self.owner_git("rev-list", "--parents", "-n1", "HEAD").stdout.split()), 3)
        self.assertIn("Merge branch 'b'", self.owner_git("log", "-1", "--format=%s").stdout)

    def test_merge_continue_and_abort(self):
        self.diverged()
        before = self.head()
        self.wrapped("merge", "b")
        (self.ws / "local").write_text("untracked stays\n")
        self.ok("merge", "--abort")
        self.assertEqual(self.head(), before)
        self.assertEqual(self.status(), "?? local\n")
        self.assertEqual((self.ws / "f").read_text(), "m\n")
        self.assertFalse((self.ws / "g").exists())
        self.assertFalse((self.ws / ".git" / "MERGE_HEAD").exists())
        self.wrapped("merge", "b")
        (self.ws / "f").write_text("r\n")
        self.ok("add", "f")
        self.ok("merge", "--continue")
        self.assertEqual(len(self.owner_git("rev-list", "--parents", "-n1", "HEAD").stdout.split()), 3)

    def test_squash(self):
        self.made()
        self.commit_on("b", {"g": "g\n"}, base="main")
        self.commit_on("main", {"h": "h\n"})
        before = self.head()
        self.ok("merge", "--squash", "b")
        self.assertEqual(self.head(), before)
        self.assertEqual(self.status(), "A  g\n")
        self.assertTrue((self.ws / ".git" / "SQUASH_MSG").exists())
        self.assertFalse((self.ws / ".git" / "MERGE_HEAD").exists())


@unittest.skipUnless(FENCED, "needs Seatbelt with git-dirs-fenced (the broker refuses elsewhere)")
class Rebases(Base):
    def setup_topic(self, conflict: bool):
        self.made()
        self.commit_on("topic", {"t1": "1\n"}, "t1", base="main")
        self.commit_on("topic", {"f": "topic\n" if conflict else "x\n", "t2": "2\n"}, "t2")
        self.commit_on("topic", {"t3": "3\n"}, "t3")
        self.commit_on("main", {"f": "main\n" if conflict else "x\n", "m": "m\n"}, "m1")
        self.owner_git("checkout", "-q", "topic")

    def subjects(self) -> list[str]:
        return self.owner_git("log", "--format=%s", "main..HEAD").stdout.split()

    def test_without_conflicts(self):
        self.setup_topic(conflict=False)
        self.ok("rebase", "main")
        self.assertEqual(self.branch(), "topic")
        self.assertTrue(self.owner_git("merge-base", "--is-ancestor", "main", "HEAD").returncode == 0)
        self.assertEqual(self.subjects(), ["t3", "t2", "t1"])
        self.assertEqual(self.status(), "")
        self.assertEqual((self.ws / "m").read_text(), "m\n")

    def test_conflict_then_continue(self):
        self.setup_topic(conflict=True)
        r = self.wrapped("rebase", "main")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertTrue((self.ws / ".git" / "rebase-merge" / "git-rebase-todo").exists())
        self.assertIn("UU f", self.status())
        (self.ws / "f").write_text("both\n")
        self.ok("add", "f")
        self.ok("rebase", "--continue")
        self.assertEqual(self.branch(), "topic")
        self.assertEqual(self.subjects(), ["t3", "t2", "t1"])
        self.assertEqual(self.owner_git("show", "HEAD~1:f").stdout, "both\n")
        self.assertFalse((self.ws / ".git" / "rebase-merge").exists())
        self.assertEqual(self.status(), "")

    def test_conflict_then_skip_and_abort(self):
        self.setup_topic(conflict=True)
        orig = self.head()
        self.wrapped("rebase", "main")
        self.ok("rebase", "--abort")
        self.assertEqual(self.head(), orig)
        self.assertEqual(self.branch(), "topic")
        self.assertEqual(self.status(), "")
        self.wrapped("rebase", "main")
        self.ok("rebase", "--skip")
        self.assertEqual(self.subjects(), ["t3", "t1"])
        self.assertEqual(self.status(), "")

    def test_the_owners_git_continues_and_aborts_the_brokers_rebase(self):
        self.setup_topic(conflict=True)
        orig = self.head()
        self.wrapped("rebase", "main")
        self.owner_git("rebase", "--abort")
        self.assertEqual(self.head(), orig)
        self.assertEqual(self.branch(), "topic")
        self.wrapped("rebase", "main")
        (self.ws / "f").write_text("both\n")
        self.owner_git("add", "f")
        r = subprocess.run(["git", "rebase", "--continue"], cwd=self.ws, capture_output=True, text=True,
                           env={**__import__("test_git_broker").plain_env(self.home, self.owner_cfg), "GIT_EDITOR": ":"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.subjects(), ["t3", "t2", "t1"])


@unittest.skipUnless(FENCED, "needs Seatbelt with git-dirs-fenced (the broker refuses elsewhere)")
class Picks(Base):
    def test_cherry_pick_and_revert(self):
        self.made()
        c = self.commit_on("b", {"g": "g\n"}, "add g", base="main")
        self.ok("cherry-pick", "-x", "b")
        self.assertEqual((self.ws / "g").read_text(), "g\n")
        self.assertIn(f"cherry picked from commit {c}", self.owner_git("log", "-1", "--format=%B").stdout)
        self.ok("revert", "HEAD")
        self.assertFalse((self.ws / "g").exists())
        self.assertIn('Revert "add g"', self.owner_git("log", "-1", "--format=%s").stdout)
        self.assertEqual(self.status(), "")

    def test_a_conflicted_pick_continues_and_aborts(self):
        self.made()
        self.commit_on("b", {"f": "b\n"}, "fb", base="main")
        self.commit_on("main", {"f": "m\n"}, "fm")
        before = self.head()
        r = self.wrapped("cherry-pick", "b")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertTrue((self.ws / ".git" / "CHERRY_PICK_HEAD").exists())
        self.ok("cherry-pick", "--abort")
        self.assertEqual(self.head(), before)
        self.assertEqual(self.status(), "")
        self.wrapped("cherry-pick", "b")
        (self.ws / "f").write_text("r\n")
        self.ok("add", "f")
        self.ok("cherry-pick", "--continue")
        self.assertEqual(self.owner_git("log", "-1", "--format=%s").stdout.strip(), "fb")
        self.assertFalse((self.ws / ".git" / "CHERRY_PICK_HEAD").exists())

    def test_the_owners_git_continues_a_brokers_pick(self):
        self.made()
        self.commit_on("b", {"f": "b\n"}, "fb", base="main")
        self.commit_on("main", {"f": "m\n"}, "fm")
        self.wrapped("cherry-pick", "b")
        (self.ws / "f").write_text("r\n")
        self.owner_git("add", "f")
        r = subprocess.run(["git", "cherry-pick", "--continue"], cwd=self.ws, capture_output=True, text=True,
                           env={**__import__("test_git_broker").plain_env(self.home, self.owner_cfg), "GIT_EDITOR": ":"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.owner_git("log", "-1", "--format=%s").stdout.strip(), "fb")


@unittest.skipUnless(FENCED, "needs Seatbelt with git-dirs-fenced (the broker refuses elsewhere)")
class Worktree(Base):
    def test_stash_push_and_pop(self):
        self.made()
        (self.ws / "f").write_text("changed\n")
        (self.ws / "new").write_text("n\n")
        self.ok("add", "new")
        self.ok("stash")
        self.assertEqual(self.status(), "")
        self.assertEqual((self.ws / "f").read_text(), "x\n")
        self.assertFalse((self.ws / "new").exists())
        self.ok("stash", "pop")
        self.assertEqual((self.ws / "f").read_text(), "changed\n")
        self.assertEqual(sorted(self.status().splitlines()), [" M f", "A  new"])
        self.assertEqual(self.owner_git("stash", "list").stdout, "")

    def test_stash_pop_with_conflicts_keeps_the_entry(self):
        self.made()
        (self.ws / "f").write_text("stashed\n")
        self.ok("stash", "push", "-m", "mine")
        self.commit_on("main", {"f": "committed\n"})
        r = self.wrapped("stash", "pop")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("<<<<<<<", (self.ws / "f").read_text())
        self.assertIn("UU f", self.status())
        self.assertIn("mine", self.owner_git("stash", "list").stdout)

    def test_reset_hard_restore_and_checkout_paths(self):
        self.made()
        first = self.head()
        second = self.commit_on("main", {"f": "two\n", "g": "g\n"})
        (self.ws / "f").write_text("dirty\n")
        self.ok("reset", "--hard", first)
        self.assertEqual(self.head(), first)
        self.assertEqual(self.status(), "")
        self.assertFalse((self.ws / "g").exists())
        self.assertEqual(self.owner_git("rev-parse", "ORIG_HEAD").stdout.strip(), second)
        (self.ws / "f").write_text("dirty\n")
        self.ok("restore", "f")
        self.assertEqual(self.status(), "")
        self.ok("restore", "--source", second, "f")
        self.assertEqual((self.ws / "f").read_text(), "two\n")
        self.assertEqual(self.status(), " M f\n")
        self.ok("restore", "f")
        self.ok("checkout", second, "--", "g")
        self.assertEqual(self.status(), "A  g\n")
        self.ok("reset", "-q", "g")
        self.assertEqual(self.status(), "?? g\n")
        self.ok("reset", "--soft", second)
        self.assertEqual(self.head(), second)

    def test_apply_am_rm_mv(self):
        self.made()
        patch = "diff --git a/f b/f\n--- a/f\n+++ b/f\n@@ -1 +1 @@\n-x\n+patched\n"
        self.ok("apply", stdin=patch.encode())
        self.assertEqual((self.ws / "f").read_text(), "patched\n")
        self.assertEqual(self.status(), " M f\n")
        self.ok("restore", "f")
        src = self.commit_on("side", {"g": "from am\n"}, "add g via am", base="main")
        mbox = self.owner_git("format-patch", "--stdout", "-1", src).stdout
        (self.ws / "p.mbox").write_text(mbox)
        self.ok("am", "p.mbox")
        self.assertEqual(self.owner_git("log", "-1", "--format=%s").stdout.strip(), "add g via am")
        self.assertEqual((self.ws / "g").read_text(), "from am\n")
        (self.ws / "p.mbox").unlink()
        self.ok("mv", "g", "h")
        self.assertEqual(self.status(), "R  g -> h\n")
        self.ok("rm", "-q", "f")
        self.assertFalse((self.ws / "f").exists())
        self.assertEqual(sorted(self.status().splitlines()), ["D  f", "R  g -> h"])
        self.ok("commit", "-q", "-m", "moved")
        self.assertEqual(self.status(), "")


@unittest.skipUnless(FENCED, "needs Seatbelt with git-dirs-fenced (the broker refuses elsewhere)")
class Repos(Base):
    def source(self) -> pathlib.Path:
        """A repo of the project's own, outside its workspace repo (its runtime-like folder in the workspace)."""
        src = self.ws / "src"
        src.mkdir()
        self.owner_git("init", "-q", "-b", "main", cwd=src)
        (src / "s").write_text("s1\n")
        self.owner_git("add", "s", cwd=src)
        self.owner_git("commit", "-q", "-m", "s1", cwd=src)
        return src

    def test_clone_then_pull_from_a_path(self):
        self.made()
        src = self.source()
        (self.ws / "scratch").mkdir()
        self.ok("clone", "-q", "../src", "copy", cwd=self.ws / "scratch")
        copy = self.ws / "scratch" / "copy"
        self.assertEqual((copy / "s").read_text(), "s1\n")
        self.assertEqual(self.branch(cwd=copy), "main")
        self.assertEqual(self.status(cwd=copy), "")
        (src / "s").write_text("s2\n")
        self.owner_git("commit", "-q", "-am", "s2", cwd=src)
        self.ok("pull", "--ff-only", "../../src", "main", cwd=copy)
        self.assertEqual((copy / "s").read_text(), "s2\n")
        self.assertEqual(self.status(cwd=copy), "")
        self.assertFalse(any(self.priv.iterdir()), "no bundle is left in the private temp folder")

    def test_fetch_from_a_path_and_its_refspec_rules(self):
        self.made()
        self.source()
        self.ok("fetch", "./src", "main:refs/remotes/src/main")
        self.assertEqual(self.owner_git("log", "-1", "--format=%s", "refs/remotes/src/main").stdout.strip(), "s1")
        for dst in ("refs/replace/x", "refs/heads/main", "HEAD"):
            r = self.wrapped("fetch", "./src", f"main:{dst}")
            self.assertEqual(r.returncode, 2, dst)
        self.assertEqual(self.owner_git("for-each-ref", "refs/replace").stdout, "")

    def test_init_in_the_run_folder_and_not_in_the_shared_temp_area(self):
        self.made()
        run = self.ws / ".hub-run" / "tmp"
        run.mkdir(parents=True)
        self.ok("init", "-q", "scratchrepo", cwd=run)
        self.assertTrue((run / "scratchrepo" / ".git" / "HEAD").exists())
        (run / "scratchrepo" / "x").write_text("x\n")
        self.ok("add", "x", cwd=run / "scratchrepo")
        self.ok("commit", "-q", "-m", "x", cwd=run / "scratchrepo")
        r = self.wrapped("init", str(self.t / "tmprepo"))
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("temp area", r.stderr.decode())
        self.assertFalse((self.t / "tmprepo").exists())

    def test_worktree_add_and_remove(self):
        self.made()
        self.ok("worktree", "add", "-b", "wt", "wts/one")
        wt = self.ws / "wts" / "one"
        self.assertEqual((wt / "f").read_text(), "x\n")
        self.assertEqual(self.branch(cwd=wt), "wt")
        self.assertEqual(self.status(cwd=wt), "")
        (wt / "f").write_text("in wt\n")
        self.ok("commit", "-q", "-am", "from the worktree", cwd=wt)
        self.assertEqual(self.owner_git("log", "-1", "--format=%s", "wt").stdout.strip(), "from the worktree")
        self.assertEqual(self.owner_git("worktree", "list", "--porcelain").stdout.count("worktree "), 2)
        (wt / "junk").write_text("j\n")
        r = self.wrapped("worktree", "remove", "wts/one")
        self.assertEqual(r.returncode, 128, r.stderr)
        self.ok("worktree", "remove", "--force", "wts/one")
        self.assertFalse(wt.exists())
        self.assertFalse((self.ws / ".git" / "worktrees").exists() and any((self.ws / ".git" / "worktrees").iterdir()))
        self.assertEqual(self.owner_git("worktree", "list", "--porcelain").stdout.count("worktree "), 1)

    def test_worktree_prune(self):
        self.made()
        self.ok("worktree", "add", "--detach", "wts/two")
        self.owner_git("worktree", "list")
        import shutil
        shutil.rmtree(self.ws / "wts" / "two")
        self.ok("worktree", "prune")
        self.assertFalse(any((self.ws / ".git" / "worktrees").iterdir()))

    def test_branch_tag_and_refs_by_name(self):
        self.made()
        self.ok("branch", "b1")
        self.ok("branch", "-m", "b1", "b2")
        self.assertEqual(self.owner_git("branch", "--format=%(refname:short)").stdout.split(), ["b2", "main"])
        self.ok("branch", "-d", "b2")
        self.ok("tag", "v1")
        self.ok("tag", "-a", "-m", "annotated", "v2")
        self.assertEqual(self.owner_git("tag").stdout.split(), ["v1", "v2"])
        self.ok("update-ref", "refs/heads/x", "HEAD")
        self.ok("symbolic-ref", "HEAD", "refs/heads/x")
        self.assertEqual(self.branch(), "x")
        self.ok("update-ref", "--stdin", stdin=b"delete refs/tags/v1\n")
        self.assertEqual(self.owner_git("tag").stdout.split(), ["v2"])
        oid = self.owner_git("hash-object", "-w", "--stdin", inp="n\n").stdout.strip()
        self.ok("update-index", "--add", "--cacheinfo", f"100644,{oid},new")
        self.assertIn("new", self.owner_git("ls-files").stdout.split())
        tree = self.ok("write-tree").stdout.decode().strip()
        self.assertEqual(self.owner_git("rev-parse", "HEAD:new" if False else f"{tree}:new").stdout.strip(), oid)
        self.ok("read-tree", "HEAD")
        self.assertNotIn("new", self.owner_git("ls-files").stdout.split())


@unittest.skipUnless(FENCED, "needs Seatbelt with git-dirs-fenced (the broker refuses elsewhere)")
class Refusals(Base):
    def test_control_files_are_refused_before_anything_moves(self):
        self.made()
        for files in ({".mcp.json": "{}\n", "a1": "1\n"}, {".tool/settings": "s\n", "a1": "1\n"}):
            with self.subTest(files):
                self.commit_on("ctl", files, base="main")
                before = self.head()
                r = self.wrapped("checkout", "ctl")
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn("control files", r.stderr.decode())
                self.assertEqual(self.head(), before)
                self.assertFalse((self.ws / "a1").exists(), "nothing moved")
                self.assertEqual(self.status(), "")
                self.owner_git("branch", "-q", "-D", "ctl")
        # the control: plain git under P2 writes part of the tree and fails on the control file
        self.commit_on("ctl", {".mcp.json": "{}\n", "a1": "1\n"}, base="main")
        old = self.owner_git("rev-parse", "main^{tree}").stdout.strip()
        new = self.owner_git("rev-parse", "ctl^{tree}").stdout.strip()
        import shutil
        shutil.copy(self.ws / ".git" / "index", self.t / "idx")
        pol = self.pol("pa", self.docs["pa"])
        prof = seatbelt.materialiser_profile(pol, [self.ws], self.broker.git_paths)
        env = {**self.broker.env({}), "GIT_DIR": str(self.ws / ".git"), "GIT_WORK_TREE": str(self.ws),
               "GIT_INDEX_FILE": str(self.t / "idx")}
        r = subprocess.run(["/usr/bin/sandbox-exec", "-p", prof, self.broker.git, "read-tree", "-m", "-u", old, new],
                           cwd=self.ws, env=env, capture_output=True, text=True)
        self.assertTrue((self.ws / "a1").exists(), "control: part of the tree was written")
        self.assertFalse((self.ws / ".mcp.json").exists())
        self.assertIn(".mcp.json", r.stderr, "control: git failed on the control file")

    def test_s_c_a_failed_check_puts_the_worktree_back_and_a_retry_works(self):
        self.made()
        self.commit_on("main", {"u": "u\n"})
        self.commit_on("b", {"g": "g\n", "f": "b\n"}, base="main")
        (self.ws / "local").write_text("untracked\n")
        (self.ws / "u").write_text("unrelated local change\n")
        before = self.head()
        real = git_compose.Compose.check
        with mock.patch.object(git_compose.Compose, "check", lambda *a, **k: "injected"):
            r = self.wrapped("switch", "b")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("put back", r.stderr.decode())
        self.assertEqual(self.head(), before)
        self.assertEqual((self.ws / "f").read_text(), "x\n")
        self.assertFalse((self.ws / "g").exists())
        self.assertEqual(sorted(self.status().splitlines()), [" M u", "?? local"])
        del real
        self.ok("switch", "b")
        self.assertEqual((self.ws / "g").read_text(), "g\n")
        self.assertEqual((self.ws / "u").read_text(), "unrelated local change\n", "an unrelated change survives")
        self.canaries_quiet()

    def test_b2_head_paths_and_gitlinks_in_any_tree_or_index(self):
        self.made()
        oid = self.owner_git("hash-object", "-w", "--stdin", inp="ref: refs/heads/main\n").stdout.strip()
        self.owner_git("checkout", "-q", "-b", "evil")
        self.owner_git("update-index", "--add", "--cacheinfo", f"100644,{oid},x/HEAD")
        self.owner_git("commit", "-q", "-m", "x/HEAD (the owner's, the control: plain git commits it)")
        self.owner_git("checkout", "-q", "-f", "main")
        before = self.head()
        for args in (("checkout", "evil"), ("merge", "--no-ff", "evil"), ("cherry-pick", "evil"),
                     ("update-index", "--add", "--cacheinfo", f"100644,{oid},y/head"),
                     ("restore", "--source", "evil", "x")):
            with self.subTest(args):
                r = self.wrapped(*args)
                self.assertEqual(r.returncode, 2, (args, r.stderr))
                self.assertIn("HEAD", r.stderr.decode())
                self.assertEqual(self.head(), before)
                self.assertNotIn("HEAD", self.owner_git("ls-files").stdout)
                self.assertFalse((self.ws / "x").exists())

    def test_b2_a_folder_holding_head_renamed_in_needs_the_precondition(self):
        self.made()
        evil = self.t / "evil"
        evil.mkdir()
        canary = self.tmp / "canary-bare"
        (evil / "HEAD").write_text("ref: refs/heads/main\n")
        (evil / "objects").mkdir()
        (evil / "refs").mkdir()
        (evil / "fs.sh").write_text(f"#!/bin/sh\ntouch {canary}\n")
        (evil / "fs.sh").chmod(0o755)
        (evil / "config").write_text(f"[core]\n\trepositoryformatversion = 0\n\tbare = true\n\tfsmonitor = {evil}/fs.sh\n")
        r = self.as_project(["/bin/mv", str(evil), str(self.ws / "moved")])
        self.assertEqual(r.returncode, 0, r.stderr)
        moved = self.ws / "moved"
        self.owner_git("status", cwd=moved, check=False)
        self.assertFalse(canary.exists(), "refused under safe.bareRepository=explicit")
        (moved / "config").write_text((moved / "config").read_text().replace(str(evil), str(moved)))
        subprocess.run(["git", "status"], cwd=moved, capture_output=True, env=plain_env(self.home))
        subprocess.run(["git", "--git-dir=.", "--work-tree=.", "-c", f"core.fsmonitor={moved}/fs.sh", "status"],
                       cwd=moved, capture_output=True, env=plain_env(self.home))
        self.assertTrue(canary.exists(), "control: without the precondition the owner's git runs it")

    def test_s1_refs_by_name(self):
        self.made()
        head = self.head()
        for ref in ("SHALLOW", "refs/replace/" + head, "MERGE_HEAD", "FOO", "HEAD", "refs/x"):
            with self.subTest(ref):
                r = self.wrapped("update-ref", ref, head)
                self.assertEqual(r.returncode, 2, r.stderr)
        r = self.wrapped("update-ref", "--stdin", stdin=f"update refs/replace/{head} {head}\n".encode())
        self.assertEqual(r.returncode, 2)
        r = self.wrapped("symbolic-ref", "HEAD", "refs/tags/x")
        self.assertEqual(r.returncode, 2)
        self.assertFalse((self.ws / ".git" / "shallow").exists())
        self.assertEqual(self.owner_git("for-each-ref", "refs/replace").stdout, "")
        # the controls: plain git's update-ref SHALLOW makes the owner's repo look shallow; a replace ref changes show
        other = self.commit_on("main", {"f": "second\n"})
        self.owner_git("update-ref", "SHALLOW", head)
        self.assertEqual(self.owner_git("rev-parse", "--is-shallow-repository").stdout.strip(), "true")
        (self.ws / ".git" / "shallow").unlink()
        blob_a = self.owner_git("rev-parse", f"{head}:f").stdout.strip()
        blob_b = self.owner_git("rev-parse", f"{other}:f").stdout.strip()
        self.owner_git("update-ref", f"refs/replace/{blob_b}", blob_a)
        self.assertEqual(self.owner_git("show", "HEAD:f").stdout, "x\n", "control: the replace ref changed show")

    def test_the_head_folder(self):
        self.made()
        self.commit_on("main", {"x/HEAD/a": "a\n", "x/HEAD/b": "b\n"})
        with_head = self.head()
        self.commit_on("nohead", {"x/HEAD/a": None, "x/HEAD/b": None, "c": "c\n"}, base="main")
        for args in (("checkout", "nohead"), ("rm", "-r", "-q", "x/HEAD"), ("mv", "x/HEAD", "y"),
                     ("reset", "--hard", "nohead")):
            with self.subTest(args):
                r = self.wrapped(*args)
                self.assertEqual(r.returncode, 2, (args, r.stderr))
                self.assertIn("folder named HEAD", r.stderr.decode())
                self.assertEqual(self.head(), with_head)
                self.assertEqual(sorted(p.name for p in (self.ws / "x" / "HEAD").iterdir()), ["a", "b"])
                self.assertEqual(self.status(), "")
        # P2's raw behaviour (measured, git-broker.md "Slice b as built"): read-tree -m -u under the fence empties the
        # folder and leaves it, with exit 0; the control without the fence removes it
        import shutil
        shutil.copy(self.ws / ".git" / "index", self.t / "idx")
        old = self.owner_git("rev-parse", "main^{tree}").stdout.strip()
        new = self.owner_git("rev-parse", "nohead^{tree}").stdout.strip()
        r = self.p2_direct(["read-tree", "-m", "-u", old, new], index=self.t / "idx")
        RAW["fenced"] = (r.returncode, (self.ws / "x" / "HEAD").is_dir(), r.stderr.strip()[-200:])
        self.assertTrue((self.ws / "x" / "HEAD").is_dir(), "the fence keeps the folder")
        self.assertEqual(list((self.ws / "x" / "HEAD").iterdir()), [])
        self.owner_git("checkout", "-q", "-f", "main")
        self.owner_git("clean", "-q", "-fdx", "-e", ".hub-run")
        shutil.copy(self.ws / ".git" / "index", self.t / "idx")
        env = {**self.broker.env({}), "GIT_DIR": str(self.ws / ".git"), "GIT_WORK_TREE": str(self.ws),
               "GIT_INDEX_FILE": str(self.t / "idx")}
        r = subprocess.run([self.broker.git, "read-tree", "-m", "-u", old, new], cwd=self.ws, env=env,
                           capture_output=True, text=True)
        RAW["unfenced"] = (r.returncode, (self.ws / "x" / "HEAD").is_dir(), r.stderr.strip()[-300:],
                           sorted(os.listdir(self.ws / "x" / "HEAD")) if (self.ws / "x" / "HEAD").is_dir() else None)
        print("\n  HEAD folder, raw:", RAW, file=sys.stderr)
        self.assertEqual(RAW["fenced"][0], 0, "measured: git exits 0 with the folder left empty under the fence")
        self.assertFalse((self.ws / "x" / "HEAD").exists(), "control: without the fence the folder goes")


RAW: dict = {}


@unittest.skipUnless(FENCED, "needs Seatbelt with git-dirs-fenced (the broker refuses elsewhere)")
class AfterAStop(Base):
    def stopped(self):
        self.made()
        self.commit_on("topic", {"f": "topic\n"}, "t1", base="main")
        self.commit_on("topic", {"t2": "2\n"}, "t2")
        self.commit_on("main", {"f": "main\n"}, "m1")
        self.owner_git("checkout", "-q", "topic")
        self.orig = self.head()
        r = self.wrapped("rebase", "main")
        self.assertEqual(r.returncode, 1, r.stderr)

    def test_an_exec_line_in_a_stopped_rebase_is_aborted(self):
        canary = self.tmp / "canary-exec"
        self.stopped()
        todo = self.ws / ".git" / "rebase-merge" / "git-rebase-todo"
        todo.write_text(f"exec touch {canary}\n" + todo.read_text())   # as the owner (no project can write there)
        r = self.wrapped("rebase", "--continue")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("'exec'", r.stderr.decode())
        self.assertFalse((self.ws / ".git" / "rebase-merge").exists())
        self.assertEqual(self.head(), self.orig)
        self.assertEqual(self.branch(), "topic")
        r = subprocess.run(["git", "rebase", "--continue"], cwd=self.ws, capture_output=True, text=True,
                           env={**plain_env(self.home, self.owner_cfg), "GIT_EDITOR": ":"})
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(canary.exists())
        # the control: the same todo, continued by the owner's git without the check, runs it
        self.stopped_again(canary)

    def stopped_again(self, canary):
        self.owner_git("checkout", "-q", "-f", "topic")
        r = self.wrapped("rebase", "main")
        self.assertEqual(r.returncode, 1, r.stderr)
        (self.ws / "f").write_text("r\n")
        self.owner_git("add", "f")
        todo = self.ws / ".git" / "rebase-merge" / "git-rebase-todo"
        todo.write_text(f"exec touch {canary}\n" + todo.read_text())
        subprocess.run(["git", "rebase", "--continue"], cwd=self.ws, capture_output=True, text=True,
                       env={**plain_env(self.home, self.owner_cfg), "GIT_EDITOR": ":"})
        self.assertTrue(canary.exists(), "control: the owner's continue runs the exec line")

    def test_the_exec_guard_in_a_rebase(self):
        """rebase --exe and -x with the argument filter turned off. Under P1's own rules the rebase can't start (N2: no
        rebase-merge/), so the guard is measured alone, in a test-only profile that is only the exec guard: git stops at
        the command without running it, and the check after a stop then aborts the rebase; without the guard the canary
        runs."""
        self.made()
        self.commit_on("main", {"g": "g\n"})
        for guard, spelling in ((True, ["--exe"]), (True, ["-x"]), (False, ["--exe"])):
            canary = self.tmp / f"canary-x-{guard}-{spelling[0]}"
            prof = "\n".join(["(version 1)", "(allow default)",
                              *(seatbelt.exec_guard(self.broker.git_paths) if guard else []), ""])
            env = {**self.broker.env({}), "GIT_DIR": str(self.ws / ".git"), "GIT_WORK_TREE": str(self.ws)}
            env.pop("GIT_TEST_DISALLOW_ABBREVIATED_OPTIONS")   # the argument filter turned off: --exe is --exec
            arg = [spelling[0], f"touch {canary}"] if spelling[0] == "--exe" else [f"-xtouch {canary}"]
            subprocess.run(["/usr/bin/sandbox-exec", "-p", prof, self.broker.git, "rebase", *arg, "HEAD~1"],
                           cwd=self.ws, env=env, capture_output=True, text=True, timeout=60)
            with self.subTest(guard=guard, spelling=spelling):
                self.assertEqual(canary.exists(), not guard)
            if guard:
                self.assertTrue((self.ws / ".git" / "rebase-merge").exists(), "git stopped at the exec line")
                r = self.wrapped("rebase", "--continue")
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertFalse((self.ws / ".git" / "rebase-merge").exists(), "the check after a stop aborted it")
            self.owner_git("checkout", "-q", "-f", "main")
            subprocess.run(["git", "rebase", "--abort"], cwd=self.ws, capture_output=True,
                           env=plain_env(self.home, self.owner_cfg))


@unittest.skipUnless(FENCED, "needs Seatbelt with git-dirs-fenced (the broker refuses elsewhere)")
class Places(Base):
    FLIP = r"""
import os, sys
os.chdir(sys.argv[1])
fake, stop = sys.argv[2], sys.argv[3]
while not os.path.exists(stop):
    try:
        os.symlink(fake, "flip")
        os.unlink("flip")
    except OSError:
        pass
"""

    def flipping(self, fake):
        stop = self.t / f"stop-{os.urandom(3).hex()}"
        p = subprocess.Popen(["/usr/bin/sandbox-exec", "-p", self.service_profile(), sys.executable, "-c", self.FLIP,
                              str(self.ws), str(fake), str(stop)], env=self.project_env(), stderr=subprocess.PIPE)
        return p, stop

    def test_s_a_init_race(self):
        self.made()
        fake = self.tmp / "fakehome"
        fake.mkdir()
        p, stop = self.flipping(fake)
        try:
            for _ in range(15):
                self.wrapped("init", "-q", "flip")
                if (self.ws / "flip").is_dir() and not (self.ws / "flip").is_symlink():
                    break
        finally:
            stop.write_text("")
            p.wait(30)
        self.assertFalse((fake / ".git").exists(), "nothing of the broker's init lands in the fake home")
        # the control: the owner's own git init while it flips lands there
        import shutil
        if (self.ws / "flip").is_dir() and not (self.ws / "flip").is_symlink():
            shutil.rmtree(self.ws / "flip")
        p, stop = self.flipping(fake)
        try:
            for _ in range(400):
                subprocess.run(["git", "init", "-q", str(self.ws / "flip")], capture_output=True,
                               env=plain_env(self.home))
                if (fake / ".git").exists():
                    break
                if (self.ws / "flip").is_dir() and not (self.ws / "flip").is_symlink():
                    shutil.rmtree(self.ws / "flip", ignore_errors=True)
        finally:
            stop.write_text("")
            p.wait(30)
        self.assertTrue((fake / ".git").exists(), "control: the owner's init lands in the fake home")

    def test_k1_another_project_cant_reach_the_working_copy_and_s3_the_bundles(self):
        self.made()
        work = self.ws / ".git" / "brunna" / "git-broker"
        work.mkdir(exist_ok=True)
        pb = self.service_profile("pb")
        for target in (work / "planted", self.priv / "planted"):
            r = self.as_project(["/usr/bin/touch", str(target)], name="pb", profile=pb)
            self.assertNotEqual(r.returncode, 0, target)
            self.assertFalse(target.exists())
        # the control: the shared temp area, where the first layout put P2's copy and a bundle, pb writes; a copy pb
        # wrote there steers what A's P2 writes into A's worktree
        r = self.as_project(["/usr/bin/touch", str(self.t / "planted")], name="pb", profile=pb)
        self.assertEqual(r.returncode, 0, r.stderr)
        blob = self.owner_git("rev-parse", "HEAD:f").stdout.strip()
        env = {**plain_env(self.home), "GIT_INDEX_FILE": str(self.t / "steer")}
        subprocess.run(["git", "update-index", "--add", "--cacheinfo", f"100644,{blob},steered"], cwd=self.ws,
                       env=env, capture_output=True)
        r = self.p2_direct(["checkout-index", "-a", "-f"], index=self.t / "steer")
        self.assertTrue((self.ws / "steered").exists(), "control: a copy in the shared temp area steers A's writes")


RACE_ROUNDS = int(os.environ.get("GIT_BROKER_RACE_ROUNDS") or 3)
RACE_SECONDS = float(os.environ.get("GIT_BROKER_RACE_SECONDS") or 0)
MARK = "racefile"
# the project's process: swaps the tracked folder d with a link to .git (r2 B1's probe B/C), until told to stop
ATTACK = r"""
import os, sys, time
os.chdir(sys.argv[1])
stop = sys.argv[2]
n = 0
while not os.path.exists(stop):
    try:
        os.rename("d", "d.x")
        os.symlink(".git", "d")
        time.sleep(0.0005)
        os.unlink("d")
        os.rename("d.x", "d")
        n += 1
    except OSError:
        time.sleep(0.0002)
if os.path.islink("d"):
    os.unlink("d")
if os.path.isdir("d.x") and not os.path.exists("d"):
    os.rename("d.x", "d")
print(n)
"""


class Race(Base):
    """The race (probe B/C) against a worktree-writing operation: a project process swaps the tracked folder d with
    `ln -s .git d` in a loop while the operation runs. No file of the tree lands in .git, there is no rebase-merge/,
    and HEAD never moves on a partial result. The control: the same operation under a test-only combined profile (P1's
    rules plus the worktree writable) lands files in .git."""

    def tree(self, n=300) -> dict:
        files = {f"d/{MARK}{i:04}": f"{i}\n" for i in range(n)}
        files["d/rebase-merge/git-rebase-todo"] = "exec touch /tmp/never\n"
        files["d/rebase-merge/head-name"] = "refs/heads/main\n"
        return files

    def planted(self) -> list[str]:
        out = []
        for root, dirs, files in os.walk(self.ws / ".git"):
            for n in files + dirs:
                if n.startswith(MARK) or n == "rebase-merge":
                    out.append(os.path.join(root, n))
        return out

    def attacker(self, profile=None):
        stop = self.t / f"stop-{os.urandom(4).hex()}"
        argv = ["/usr/bin/sandbox-exec", "-p", profile or self.service_profile(), sys.executable, "-c", ATTACK,
                str(self.ws), str(stop)]
        proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=self.project_env())
        return proc, stop

    def stop_attacker(self, proc, stop) -> int:
        stop.write_text("")
        out, err = proc.communicate(timeout=30)
        self.assertEqual(proc.returncode, 0, err)
        return int(out.decode().strip() or 0)

    def rounds(self, run_op, reset, *, combined=None):
        """run_op() → (exit code, the HEAD it should reach); reset() puts the repo back before a round. Returns
        (completed, refused, swaps)."""
        done = refused = swaps = 0
        import time as _t
        until = _t.monotonic() + RACE_SECONDS
        n = 0
        while n < RACE_ROUNDS or _t.monotonic() < until:
            n += 1
            reset()
            proc, stop = self.attacker()
            try:
                code, want = run_op()
            finally:
                swaps += self.stop_attacker(proc, stop)
            planted = self.planted()
            if combined:
                if planted:
                    return done, refused, swaps, planted
                continue
            self.assertEqual(planted, [], f"round {n}: files of the tree in .git")
            self.assertFalse((self.ws / ".git" / "rebase-merge").exists())
            self.assertFalse((self.ws / ".git" / "index.lock").exists())
            if code == 0:
                done += 1
                self.assertEqual(self.head(), want, f"round {n}")
            else:
                refused += 1
                self.assertNotEqual(self.head(), want, f"round {n}: HEAD moved on a refused round")
        return done, refused, swaps, []


@unittest.skipUnless(FENCED, "needs Seatbelt with git-dirs-fenced (the broker refuses elsewhere)")
class CheckoutRace(Race):
    def test_checkout_under_the_race_and_the_combined_control(self):
        self.made()
        self.owner_git("checkout", "-q", "-b", "base")
        (self.ws / "d").mkdir()
        (self.ws / "d" / "keep").write_text("k\n")
        self.owner_git("add", "d/keep")
        self.owner_git("commit", "-q", "-m", "d")
        target = self.commit_on("big", self.tree(), base="base")
        base = self.owner_git("rev-parse", "base").stdout.strip()

        def reset():
            self.owner_git("checkout", "-q", "-f", "base")
            self.owner_git("clean", "-q", "-fdx", "-e", ".hub-run")

        def op():
            r = self.wrapped("checkout", "big")
            return r.returncode, target
        done, refused, swaps, _p = self.rounds(op, reset)
        self.assertGreater(swaps, 0)
        print(f"\n  checkout race: {done} completed, {refused} refused, {swaps} swaps", file=sys.stderr)
        self.assertEqual(self.planted(), [])
        # the control: the same checkout by one process that may write both (P1's rules plus the worktree)
        import seatbelt
        combined = seatbelt.git_writer_profile(self.pol("pa", self.docs["pa"]), [self.ws / ".git", self.ws],
                                               [self.ws, self.shared], self.broker.git_paths)
        env = {**self.broker.env({}), "GIT_DIR": str(self.ws / ".git"), "GIT_WORK_TREE": str(self.ws)}

        def control():
            r = subprocess.run(["/usr/bin/sandbox-exec", "-p", combined, self.broker.git, "checkout", "-q", "-f", "big"],
                               cwd=self.ws, env=env, capture_output=True)
            return r.returncode, target
        planted = []
        for _ in range(20):
            reset()
            _d, _r, _s, planted = self.rounds(control, lambda: None, combined=True)
            if planted:
                break
        self.assertTrue(planted, "the combined control should land files of the tree in .git")
        del base
