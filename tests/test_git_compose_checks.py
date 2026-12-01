"""The git broker, slice b (docs/design/git-broker.md, "Step 2 build list"): repos and worktrees made by the broker, and
the slice's refusals, each with its positive control: control files, S-c's put-back, B2, S1, the folder named HEAD,
the check after a stop, the exec guard in a rebase, S-a's init race, P2's working copy (K1) and the bundles (S3).
Throwaway projects only (tests/test_git_broker.py's Fixture). Skipped where the sandbox doesn't fence git dirs.

    bin/run-tests   (or brunna test)
"""
import os
import pathlib
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "bin"))
import git_compose  # noqa: E402
import seatbelt  # noqa: E402
from test_git_broker import FENCED, plain_env  # noqa: E402
from test_git_compose import Base  # noqa: E402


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
        for files in ({"TOOL.md": "{}\n", "a1": "1\n"}, {".tool/settings": "s\n", "a1": "1\n"}):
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
        self.commit_on("ctl", {"TOOL.md": "{}\n", "a1": "1\n"}, base="main")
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
        self.assertFalse((self.ws / "TOOL.md").exists())
        self.assertIn("TOOL.md", r.stderr, "control: git failed on the control file")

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

    def test_a_timeout_while_p2_writes_puts_it_back_and_leaves_no_lock(self):
        self.made()
        self.commit_on("b", {"g": "g\n", "f": "b\n"}, base="main")
        before = self.head()

        def late(c, *a, **k):
            c.deadline = 0   # the call's time runs out right after P2 wrote
            return c.p2("diff-files")
        with mock.patch.object(git_compose.Compose, "check", late):
            r = self.wrapped("switch", "b")
        self.assertEqual(r.returncode, 124, r.stderr)
        self.assertEqual(self.head(), before)
        self.assertEqual((self.ws / "f").read_text(), "x\n")
        self.assertFalse((self.ws / "g").exists())
        self.assertEqual(self.status(), "")
        self.assertFalse((self.ws / ".git" / "index.lock").exists())
        self.ok("switch", "b")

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



@unittest.skipUnless(FENCED, "needs Seatbelt with git-dirs-fenced (the broker refuses elsewhere)")
class ReviewFindings(Base):
    """The blind code review's findings (12-01), each fixed and tested."""

    def scratch_and_victim(self):
        self.made()
        run = self.ws / ".hub-run" / "tmp"
        run.mkdir(parents=True)
        self.ok("init", "-q", "s", cwd=run)
        victim = self.tmp / "victim"
        (victim / "s").mkdir(parents=True)
        self.owner_git("init", "-q", "-b", "main", cwd=victim / "s")
        (victim / "s" / "v").write_text("v\n")
        self.owner_git("add", "v", cwd=victim / "s")
        self.owner_git("commit", "-q", "-m", "v", cwd=victim / "s")
        self.owner_git("branch", "other", cwd=victim / "s")
        return run, victim

    def swapped(self, run, victim):
        """The broker's own context, then the scratch repo's folder swapped for a link to the victim's (as a fenced
        process can between the broker's check and its later opens)."""
        real = type(self.broker).context

        def context(b, *a, **k):
            ctx = real(b, *a, **k)
            os.rename(run, run.parent / "tmp.away")
            os.symlink(victim, run)
            return ctx
        return mock.patch.object(type(self.broker), "context", context)

    def test_1_a_swapped_scratch_repo_never_leads_the_owners_writes_elsewhere(self):
        run, victim = self.scratch_and_victim()
        before = (victim / "s" / ".git" / "config").read_text()
        with self.swapped(run, victim):
            r = self.wrapped("branch", "-u", "other", "main", cwd=run / "s")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("replaced", r.stderr.decode())
        self.assertEqual((victim / "s" / ".git" / "config").read_text(), before)
        # the control: the owner-side open without the record's check edits the victim's config
        os.unlink(run)
        os.rename(run.parent / "tmp.away", run)
        import git_broker
        with self.swapped(run, victim), mock.patch.object(git_broker.Broker, "common_fd",
                                                          lambda b, ctx: os.open(ctx["common"], git_broker.DIRF)):
            self.wrapped("branch", "-u", "other", "main", cwd=run / "s")
        self.assertIn("branch \"main\"", (victim / "s" / ".git" / "config").read_text(),
                      "control: without the check the owner's write lands in the victim's repo")

    def test_3_prune_keeps_a_worktree_outside_the_projects_folders(self):
        self.made()
        owners = self.tmp / "owners-wt"
        self.owner_git("worktree", "add", "-q", "--detach", str(owners))
        admin = next((self.ws / ".git" / "worktrees").iterdir())
        self.ok("worktree", "prune")
        self.assertTrue(admin.exists(), "the owner's own worktree's admin dir is kept")
        import shutil
        shutil.rmtree(owners)
        self.ok("worktree", "prune")
        self.assertTrue(admin.exists(), "outside the project's folders: never pruned through the broker")

    def test_4_b2_on_reset_mixed_restore_staged_and_branch_writes(self):
        self.made()
        oid = self.owner_git("hash-object", "-w", "--stdin", inp="ref: refs/heads/main\n").stdout.strip()
        self.owner_git("checkout", "-q", "-b", "evil")
        self.owner_git("update-index", "--add", "--cacheinfo", f"100644,{oid},x/HEAD")
        self.owner_git("commit", "-q", "-m", "x/HEAD")
        evil = self.head()
        self.owner_git("checkout", "-q", "-f", "main")
        before = self.head()
        for args in (("reset", evil), ("reset", "--mixed", evil), ("reset", "--soft", evil),
                     ("restore", "--staged", "--source", evil, "f"),
                     ("update-ref", "refs/heads/x", evil), ("branch", "y", evil)):
            with self.subTest(args):
                r = self.wrapped(*args)
                self.assertEqual(r.returncode, 2, (args, r.stderr))
                self.assertEqual(self.head(), before)
                self.assertNotIn("HEAD", self.owner_git("ls-files").stdout)
        self.assertEqual(self.owner_git("branch", "--format=%(refname:short)").stdout.split(), ["evil", "main"])

    def test_5_branches_checked_out_in_another_worktree(self):
        self.made()
        self.ok("worktree", "add", "-q", "-b", "wt", "wts/one")
        for args in (("branch", "-D", "wt"), ("branch", "-f", "wt", "HEAD"), ("branch", "-m", "wt", "zz"),
                     ("update-ref", "refs/heads/wt", "HEAD")):
            with self.subTest(args):
                r = self.wrapped(*args)
                self.assertNotEqual(r.returncode, 0, args)
        self.assertEqual(self.branch(cwd=self.ws / "wts" / "one"), "wt")
