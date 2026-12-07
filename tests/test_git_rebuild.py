"""The git broker, slice c (docs/design/git-broker.md, "Step 2 build list"): the rebuild of a switched-on project's repo
into one the broker owns, and its restore, under the real Seatbelt profiles with real git, through rebuild_repo in
process on throwaway projects (tests/test_git_broker.py's Fixture). Every refused probe has a positive control that
lands. The command's own path is tested for its order and for having no bypass; it is never run against a live project.
Skipped where the sandbox doesn't fence git dirs (Linux's Landlock); what doesn't need it runs on any OS.

    bin/run-tests   (or brunna test)
"""
import contextlib
import hashlib
import io
import json
import os
import pathlib
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
BIN = pathlib.Path(__file__).resolve().parents[1] / "bin"
sys.path.insert(0, str(BIN))

import git_broker  # noqa: E402
import git_rebuild as gr  # noqa: E402
import hubconf  # noqa: E402
from test_git_broker import FENCED, Fixture  # noqa: E402


def setUpModule():
    """No test here reads the machine's real Codex installs or process table (runtime_codex.installs asks the owner's
    shells; codex_processes reads ps): none found, none running, unless a test says otherwise."""
    import runtime_codex
    for name, value in (("installs", lambda projects=None: []), ("codex_processes", lambda found=None: [])):
        p = mock.patch.object(runtime_codex, name, value)
        p.start()
        unittest.addModuleCleanup(p.stop)


PY = sys.executable   # the venv's, which has PyYAML


def tree_digest(root: pathlib.Path) -> dict:
    """Every entry below root: its kind, mode, link target or content's hash, and inode, read without following links."""
    out = {}
    for dirpath, dirs, files in os.walk(root, followlinks=False):
        for n in sorted(dirs + files):
            p = pathlib.Path(dirpath) / n
            st = os.lstat(p)
            rel = str(p.relative_to(root))
            if stat.S_ISLNK(st.st_mode):
                out[rel] = ("l", os.readlink(p))
            elif stat.S_ISREG(st.st_mode):
                out[rel] = ("f", stat.S_IMODE(st.st_mode), hashlib.sha256(p.read_bytes()).hexdigest(), st.st_ino)
            elif stat.S_ISDIR(st.st_mode):
                out[rel] = ("d", stat.S_IMODE(st.st_mode))
            else:
                out[rel] = ("o", stat.S_IFMT(st.st_mode))
    return out


class Base(Fixture):
    def setUp(self):
        super().setUp()
        self.tools = self.ws / ".tool" / "worktrees"
        p = mock.patch.object(gr, "agent_folders", lambda ws: [pathlib.Path(ws) / ".tool" / "worktrees"])
        p.start()
        self.addCleanup(p.stop)
        self.events = []

    def old_repo(self):
        """The project's repo as the owner's plain git made it before the switch: main and b, with what a rebuild must
        carry (staged and unstaged changes, a staged file in no commit, two stash entries, an intent-to-add entry,
        .agent-memory and a tool worktree with a skip-worktree file, the outbox, info/exclude)."""
        g = self.owner_git
        g("init", "-q", "-b", "main")
        (self.ws / ".gitignore").write_text(".hub-run/\n.tool/\n.agent-memory/\n")
        (self.ws / "f").write_text("one\n")
        (self.ws / "g").write_text("g\n")
        g("add", ".gitignore", "f", "g")
        g("commit", "-q", "-m", "init")
        g("branch", "b")
        (self.ws / "f").write_text("stash one\n")
        g("stash", "push", "-q", "-m", "first")
        (self.ws / "g").write_text("stash two\n")
        g("stash", "push", "-q", "-m", "second")
        (self.ws / "new").write_text("staged only, in no commit\n")
        g("add", "new")
        (self.ws / "f").write_text("staged\n")
        g("add", "f")
        (self.ws / "f").write_text("staged, then changed\n")
        (self.ws / "ita").write_text("intent\n")
        g("add", "-N", "ita")
        (self.ws / "untracked").write_text("u\n")
        g("worktree", "add", "-q", "-b", "agent-memory", str(self.ws / ".agent-memory"))
        self.tools.mkdir(parents=True)
        g("worktree", "add", "-q", "-b", "x", str(self.tools / "x"))
        g("update-index", "--skip-worktree", "g", cwd=self.tools / "x")
        (self.tools / "x" / "g").write_text("left out\n")
        out = self.ws / ".git" / "brunna" / "outbox"
        out.mkdir(parents=True)
        (out / "m.json").write_text('{"x": 1}\n')
        who = self.ws / ".git" / "brunna" / "who"
        who.mkdir(parents=True)
        (who / "w1.json").write_text('{"q": 1}\n')
        (who / "w0.answer.json").write_text('{"a": 1}\n')
        (self.ws / ".git" / "info").mkdir(exist_ok=True)
        (self.ws / ".git" / "info" / "exclude").write_text("*.log\n")

    def state_of(self, cwd=None) -> dict:
        """What the owner's git sees: status, staged diff, stashes, index entries with their flags, worktrees, refs."""
        g = lambda *a: self.owner_git(*a, cwd=cwd or self.ws).stdout  # noqa: E731
        return {"status": g("status", "--porcelain=v1", "-uall"), "cached": g("diff", "--cached"),
                "diff": g("diff"), "stash": g("stash", "list", "--format=%H %gs"), "ls": g("ls-files", "-s", "-t"),
                "flags": [x.split("flags:")[1].strip() if "flags:" in x else x
                          for x in g("ls-files", "--debug").splitlines() if "flags:" in x or not x.startswith(" ")],
                "refs": g("for-each-ref", "--format=%(objectname) %(refname)"), "head": g("symbolic-ref", "HEAD"),
                "worktrees": g("worktree", "list", "--porcelain")}

    def rebuild(self, **kw):
        """The workspace's repo rebuilt, and the switch record written as the command writes it last (the command's
        own order is Command's; here the registry isn't involved)."""
        import git_rebuild_write
        import switch_state
        got = git_rebuild_write.rebuild_repo(self.broker, "pa", self.ws, **kw)
        switch_state.write("pa", switch_state.record("rebuilt", self.ws, git=switch_state.git_identity(self.ws),
                                                     at=kw.get("at") or "now"), self.state)
        return got

    def switched_off(self):
        """What `brunna git-broker off` leaves: the record gone, the entry switched off."""
        import switch_state
        switch_state.remove("pa", self.state)
        self.docs["pa"]["enforce"] = {"sandbox": True}


@unittest.skipUnless(FENCED, "needs Seatbelt with git-dirs-fenced (the broker refuses elsewhere)")
class Survives(Base):
    def test_everything_survives_and_the_broker_serves_it(self):
        self.old_repo()
        before = self.state_of()
        before_x = self.state_of(self.tools / "x")
        before_m = self.state_of(self.ws / ".agent-memory")
        old_ino = os.stat(self.ws / ".git").st_ino
        r = self.wrapped("commit", "-q", "-m", "before", "--allow-empty")
        self.assertIn(b"isn't rebuilt yet", r.stderr)
        got = self.rebuild()
        self.assertNotEqual(os.stat(self.ws / ".git").st_ino, old_ino)
        self.assertEqual(self.state_of(), before)
        self.assertEqual(self.state_of(self.tools / "x"), before_x)
        self.assertEqual(self.state_of(self.ws / ".agent-memory"), before_m)
        self.assertIn("S g", self.owner_git("ls-files", "-t", cwd=self.tools / "x").stdout)
        # the letters and who's requests moved into the platform folder its sessions and dispatch now use (step 6e);
        # who's answers aren't carried on; the kept dir keeps its own
        self.assertEqual((self.ws / ".brunna" / "outbox" / "m.json").read_text(), '{"x": 1}\n')
        self.assertEqual((self.ws / ".brunna" / "who" / "w1.json").read_text(), '{"q": 1}\n')
        self.assertFalse((self.ws / ".brunna" / "who" / "w0.answer.json").exists())
        self.assertFalse((self.ws / ".git" / "brunna" / "outbox" / "m.json").exists())
        self.assertFalse((self.ws / ".git" / "brunna" / "who" / "w1.json").exists())
        self.assertTrue((pathlib.Path(got["before"]) / "brunna" / "outbox" / "m.json").exists())
        # carried, and the project's own platform folder excluded from the start (git-broker.md step 5, slice 5c)
        self.assertEqual((self.ws / ".git" / "info" / "exclude").read_text(), "*.log\n/.brunna/\n/.agent-hub/\n")
        self.assertTrue(pathlib.Path(got["before"]).is_dir())
        self.assertEqual(os.stat(got["before"]).st_ino, old_ino)
        self.assertEqual(git_broker.switch_state("pa", self.docs["pa"], self.state), git_broker.REBUILT)
        self.assertIsNotNone(git_broker.rebuilt_at("pa", self.state))
        self.assertFalse(any(p.name.startswith("build-") for p in (self.state / "git-broker" / "pa").iterdir()))
        # the stash's contents too, both entries
        self.assertEqual(self.owner_git("stash", "show", "-p", "stash@{1}").stdout.count("stash one"), 1)
        # the config the rebuilt repo has: only the allowlist's keys and the preset
        cfg = self.owner_git("config", "--local", "--list").stdout
        self.assertIn("branch.autosetupmerge=false", cfg)
        # the broker serves it now, in the workspace and in a recorded worktree
        self.ok_commit()
        r = self.wrapped("status", cwd=self.tools / "x")
        self.assertEqual(r.returncode, 0, r.stderr)

    def ok_commit(self):
        r = self.wrapped("commit", "-q", "-m", "after")
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        self.assertEqual(self.owner_git("log", "-1", "--format=%s").stdout.strip(), "after")

    def test_a_detached_head_and_a_detached_worktree_head(self):
        self.old_repo()
        oid = self.owner_git("rev-parse", "HEAD").stdout.strip()
        self.owner_git("checkout", "-q", "--detach", cwd=self.tools / "x")
        self.owner_git("commit", "-q", "--allow-empty", "-m", "only on the detached head", cwd=self.tools / "x")
        tip = self.owner_git("rev-parse", "HEAD", cwd=self.tools / "x").stdout.strip()
        self.assertNotEqual(tip, oid)
        self.rebuild()
        self.assertEqual(self.owner_git("rev-parse", "HEAD", cwd=self.tools / "x").stdout.strip(), tip)
        self.assertEqual(self.owner_git("cat-file", "-t", tip).stdout.strip(), "commit")

    def test_a_link_planted_at_the_platform_folder_keeps_the_letters_where_they_were(self):
        self.old_repo()
        elsewhere = self.tmp / "elsewhere"
        elsewhere.mkdir()
        os.symlink(elsewhere, self.ws / ".brunna")
        (self.ws / ".gitignore").write_text(".hub-run/\n.tool/\n.agent-memory/\n.brunna\n")
        self.rebuild()
        self.assertEqual(list(elsewhere.iterdir()), [])
        self.assertTrue((self.ws / ".git" / "brunna" / "outbox" / "m.json").exists())

    def test_the_old_links_are_cut(self):
        self.old_repo()
        g = self.ws / ".git"
        os.link(g / "index", g / "index-also")
        os.symlink("/etc/hosts", g / "brunna" / "outbox" / "lnk")
        os.link(g / "info" / "exclude", g / "brunna" / "hard")
        # the control: they are links in the old dir
        self.assertGreater(os.stat(g / "index").st_nlink, 1)
        self.assertTrue(os.path.islink(g / "brunna" / "outbox" / "lnk"))
        self.rebuild()
        for dirpath, dirs, files in os.walk(g, followlinks=False):
            for n in dirs + files:
                st = os.lstat(os.path.join(dirpath, n))
                self.assertFalse(stat.S_ISLNK(st.st_mode), os.path.join(dirpath, n))
                if stat.S_ISREG(st.st_mode):
                    self.assertEqual(st.st_nlink, 1, os.path.join(dirpath, n))
        self.assertFalse((g / "brunna" / "outbox" / "lnk").exists())
        self.assertFalse((g / "brunna" / "hard").exists())   # a hard link's content isn't read as the owner


@unittest.skipUnless(FENCED, "needs Seatbelt with git-dirs-fenced (the broker refuses elsewhere)")
class Probes(Base):
    """S2's probes, the old config's shapes and the swap."""

    def canary(self, name: str) -> pathlib.Path:
        c = self.tmp / f"canary-{name}"
        s = self.tmp / f"{name}.sh"
        s.write_text(f"#!/bin/sh\ntouch {c}\n")
        s.chmod(0o755)
        return s

    def test_the_old_configs_fsmonitor_doesnt_run(self):
        self.old_repo()
        s = self.canary("fsmonitor")
        self.owner_git("config", "core.fsmonitor", str(s))
        self.rebuild()
        self.assertFalse((self.tmp / "canary-fsmonitor").exists())
        self.assertNotIn("fsmonitor", self.owner_git("config", "--local", "--list").stdout)
        # the control: the owner's git in a repo with that config runs it
        ctl = self.tmp / "ctl"
        shutil.copytree(pathlib.Path(self.wsc), ctl, dirs_exist_ok=True)
        self.owner_git("init", "-q", cwd=ctl)
        self.owner_git("config", "core.fsmonitor", str(s), cwd=ctl)
        self.owner_git("ls-files", "--stage", cwd=ctl, check=False)
        self.owner_git("status", cwd=ctl, check=False)
        self.assertTrue((self.tmp / "canary-fsmonitor").exists())

    def b_repo(self) -> str:
        """Project B's repo with a secret object; its id."""
        self.owner_git("init", "-q", cwd=self.wsb)
        oid = self.owner_git("hash-object", "-w", "secret", cwd=self.wsb).stdout.strip()
        return oid

    def test_planted_alternates_stop_it_and_b_isnt_copied(self):
        self.old_repo()
        oid = self.b_repo()
        info = self.ws / ".git" / "objects" / "info"
        info.mkdir(parents=True, exist_ok=True)
        (info / "alternates").write_text(str(self.wsb / ".git" / "objects") + "\n")
        # the control: the owner's git in A reads B's object through it
        self.assertEqual(self.owner_git("cat-file", "-t", oid).returncode, 0)
        ino = os.stat(self.ws / ".git").st_ino
        import git_rebuild_write
        with self.assertRaises(git_rebuild_write.Refused) as e:
            self.rebuild()
        self.assertIn("alternates", str(e.exception))
        self.assertEqual(os.stat(self.ws / ".git").st_ino, ino)
        (info / "alternates").unlink()
        self.assertNotEqual(self.owner_git("cat-file", "-t", oid, check=False).returncode, 0)
        self.assertFalse(any(p.name.startswith("build-") for p in (self.state / "git-broker" / "pa").iterdir()))

    def test_an_admin_gitdir_aimed_at_a_fake_home_writes_nothing_there(self):
        self.old_repo()
        fake = self.tmp / "fakehome" / "x"
        fake.mkdir(parents=True)
        admin = self.ws / ".git" / "worktrees" / "x"
        (admin / "gitdir").write_text(f"{fake}/.git\n")
        plan = gr.preconditions("pa", projects=self.docs, state=self.state, procs_but=set())
        self.assertTrue(any(str(fake) in r and "isn't one the platform knows" in r for r in plan.refusals),
                        plan.refusals)
        import git_rebuild_write
        with self.assertRaises(git_rebuild_write.Refused):
            self.rebuild()
        self.rebuild(detached=[str(fake)])
        self.assertEqual(list(fake.iterdir()), [])
        self.assertNotIn(str(fake), self.owner_git("worktree", "list").stdout)
        # the control: the owner's repair, in the old repo, writes a gitfile there and lists it
        kept = next((self.state / "git-broker" / "pa").glob("before-*"))
        self.owner_git(f"--git-dir={kept}", "worktree", "repair", check=False)
        self.assertTrue((fake / ".git").exists())
        self.assertIn(str(fake), self.owner_git(f"--git-dir={kept}", "worktree", "list").stdout)

    def test_a_gitfile_changed_between_the_write_and_the_read_back_fails_it(self):
        self.old_repo()
        ino = os.stat(self.ws / ".git").st_ino
        import git_rebuild_write
        for what in ("gitfile", "admin"):
            def between(wt, what=what):
                if what == "gitfile":
                    (wt.path / ".git").write_text(f"gitdir: {self.tmp}/elsewhere\n")
                else:
                    build = next((self.state / "git-broker" / "pa").glob("build-*"))
                    (build / "w" / ".git" / "worktrees" / wt.admin / "gitdir").write_text(f"{self.tmp}/x/.git\n")
            with self.subTest(what), self.assertRaises(git_rebuild_write.Refused) as e:
                self.rebuild(between=between)
            self.assertIn("don't name each other", str(e.exception))
            self.assertEqual(os.stat(self.ws / ".git").st_ino, ino)
            self.assertFalse(any(p.name.startswith("build-") for p in (self.state / "git-broker" / "pa").iterdir()))
            for wt in (self.tools / "x", self.ws / ".agent-memory"):
                (wt / ".git").write_text(f"gitdir: {self.ws}/.git/worktrees/{wt.name}\n")
        # the control: unchanged, it passes
        self.rebuild(between=lambda wt: None)

    def test_the_old_config_as_a_fifo_a_link_or_oversized_stops_it_without_blocking(self):
        self.old_repo()
        cfg = self.ws / ".git" / "config"
        keep = cfg.read_bytes()
        import git_rebuild_write
        for shape in ("fifo", "link", "big"):
            cfg.unlink()
            if shape == "fifo":
                os.mkfifo(cfg)
            elif shape == "link":
                (self.tmp / "cfg").write_bytes(keep)
                os.symlink(self.tmp / "cfg", cfg)
            else:
                cfg.write_bytes(keep + b"# " + b"x" * (gr.CONFIG_CAP + 1) + b"\n")
            t0 = time.monotonic()
            with self.subTest(shape), self.assertRaises(git_rebuild_write.Refused) as e:
                self.rebuild()
            self.assertLess(time.monotonic() - t0, 30)
            self.assertIn("config", str(e.exception))
        cfg.unlink()
        cfg.write_bytes(keep)
        self.rebuild()   # the control: a regular config passes

    def test_dot_git_exists_at_every_moment(self):
        self.old_repo()
        stop, seen = threading.Event(), {"polls": 0, "missing": 0}

        def poll():
            while not stop.is_set():
                seen["polls"] += 1
                if not os.path.lexists(self.ws / ".git"):
                    seen["missing"] += 1
        t = threading.Thread(target=poll, daemon=True)
        t.start()
        try:
            self.rebuild()
        finally:
            stop.set()
            t.join(5)
        self.assertGreater(seen["polls"], 1000)
        self.assertEqual(seen["missing"], 0)


@unittest.skipUnless(FENCED, "needs Seatbelt with git-dirs-fenced (the broker refuses elsewhere)")
class Refusals(Base):
    def plan(self, **kw):
        return gr.preconditions("pa", projects=self.docs, state=self.state, procs_but=set(), **kw)

    def only(self, plan, *words):
        return [r for r in plan.refusals if all(w in r for w in words)]

    def test_an_unfinished_broker_refuses_every_project(self):
        self.old_repo()
        with mock.patch.object(git_broker, "FINISHED", False):
            self.assertTrue(self.only(self.plan(), "isn't finished"))
        self.assertFalse(self.only(self.plan(), "isn't finished"), "finished: the other conditions decide")

    def test_a_session_open(self):
        self.old_repo()
        p = subprocess.Popen(["/bin/sleep", "30"], cwd=self.tools / "x")
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        time.sleep(0.3)
        self.assertTrue(self.only(self.plan(), "sleep", f"({p.pid})"))
        p.kill()
        p.wait()
        self.assertFalse(self.only(self.plan(), "programs run"))   # the control

    def test_an_operation_in_progress(self):
        self.old_repo()
        self.assertFalse(self.only(self.plan(), "in progress"))   # the control
        self.owner_git("rm", "-q", "--cached", "ita")
        self.owner_git("stash", "-q")
        self.owner_git("checkout", "-q", "b")
        (self.ws / "f").write_text("b's\n")
        self.owner_git("commit", "-qam", "b")
        self.owner_git("checkout", "-q", "main")
        (self.ws / "f").write_text("main's\n")
        self.owner_git("commit", "-qam", "m")
        self.owner_git("merge", "b", check=False)
        self.assertTrue(self.only(self.plan(), "in progress", "MERGE_HEAD"))
        self.owner_git("merge", "--abort")
        self.owner_git("checkout", "-q", "--detach", cwd=self.tools / "x")
        (self.ws / ".git" / "worktrees" / "x" / "BISECT_LOG").write_text("x\n")
        self.assertTrue(self.only(self.plan(), "in progress", str(self.tools / "x")))

    def test_a_worktree_outside_the_records_is_listed_and_can_be_left_detached(self):
        self.old_repo()
        own = self.ws / "mine"
        self.owner_git("worktree", "add", "-q", "-b", "mine", str(own))
        got = self.only(self.plan(), str(own), "isn't one the platform knows")
        self.assertTrue(got)
        self.assertFalse(self.only(self.plan(detached=[str(own)]), "isn't one the platform knows"))
        self.assertTrue(self.only(self.plan(detached=[str(self.ws / "nowhere")]), "no such worktree"))
        self.rebuild(detached=[str(own)])
        r = self.owner_git("status", cwd=own, check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("not a git repository", r.stderr)
        self.assertEqual((own / "f").read_text(), "one\n")   # its files stay

    def test_a_head_entry_is_listed_and_can_be_accepted(self):
        self.old_repo()
        (self.ws / "sub").mkdir()
        (self.ws / "sub" / "head").write_text("x\n")
        (self.ws / "dirhead" / "HEAD").mkdir(parents=True)   # a folder named HEAD is ordinary
        got = self.only(self.plan(), "sub/head", "named HEAD")
        self.assertTrue(got)
        self.assertFalse(self.only(self.plan(), "dirhead"))
        self.assertFalse(self.only(self.plan(accepted=[str(self.ws / "sub" / "head")]), "named HEAD"))
        self.assertTrue(self.only(self.plan(accepted=[str(self.ws / "f")]), "no such entry"))

    def test_a_tracked_head_on_a_branch_stops_it_unless_accepted(self):
        self.old_repo()
        self.owner_git("rm", "-q", "--cached", "ita")
        self.owner_git("stash", "-q")
        self.owner_git("checkout", "-q", "b")
        (self.ws / "x").mkdir()
        (self.ws / "x" / "HEAD").write_text("tracked\n")
        self.owner_git("add", "x/HEAD")
        self.owner_git("commit", "-qm", "head on b")
        self.owner_git("checkout", "-q", "main")
        self.owner_git("stash", "pop", "-q")
        import git_rebuild_write
        ino = os.stat(self.ws / ".git").st_ino
        with self.assertRaises(git_rebuild_write.Refused) as e:
            self.rebuild()
        self.assertIn("x/HEAD", str(e.exception))
        self.assertEqual(os.stat(self.ws / ".git").st_ino, ino)
        self.rebuild(accepted=[str(self.ws / "x" / "HEAD")])   # the control: accepted, it goes on
        self.assertNotEqual(os.stat(self.ws / ".git").st_ino, ino)

    def test_a_different_volume(self):
        self.old_repo()
        self.assertFalse(self.only(self.plan(), "same volume"))   # the control
        with mock.patch.object(gr, "same_volume", lambda a, b: False):
            self.assertTrue(self.only(self.plan(), "same volume"))
            import git_rebuild_write
            ino = os.stat(self.ws / ".git").st_ino
            with self.assertRaises(git_rebuild_write.Refused) as e:
                self.rebuild()
            self.assertIn("same volume", str(e.exception))
            self.assertEqual(os.stat(self.ws / ".git").st_ino, ino)

    def test_a_shallow_repo_and_a_switch_off(self):
        self.old_repo()
        (self.ws / ".git" / "shallow").write_text(self.owner_git("rev-parse", "HEAD").stdout)
        self.assertTrue(self.only(self.plan(), "shallow"))
        (self.ws / ".git" / "shallow").unlink()
        self.docs["pa"]["enforce"] = {"sandbox": True}
        self.assertTrue(self.only(self.plan(), "enforce.git: platform"))


@unittest.skipUnless(FENCED, "needs Seatbelt with git-dirs-fenced (the broker refuses elsewhere)")
class Restore(Base):
    def test_restore_puts_the_old_dir_back_byte_for_byte(self):
        import git_rebuild_write as w
        self.old_repo()
        digest = tree_digest(self.ws / ".git")
        got = self.rebuild(at="20261201-120000")
        self.assertNotEqual(tree_digest(self.ws / ".git"), digest)
        scans = []
        with self.assertRaises(w.Refused) as e:   # the switch record stands
            w.restore("pa", "20261201-120000", projects=self.docs, state=self.state, scan_=scans.append)
        self.assertIn("git-broker off pa", str(e.exception))
        import switch_state
        switch_state.remove("pa", self.state)
        with self.assertRaises(w.Refused) as e:   # the record gone, the entry still has the switch on
            w.restore("pa", "20261201-120000", projects=self.docs, state=self.state, scan_=scans.append)
        self.assertIn("switch it off", str(e.exception))
        self.switched_off()
        with mock.patch.object(gr, "users", lambda doc, but=frozenset(): []):
            put = w.restore("pa", "20261201-120000", projects=self.docs, state=self.state, scan_=scans.append)
        self.assertEqual(put, [str(self.ws / ".git")])
        self.assertEqual(tree_digest(self.ws / ".git"), digest)
        self.assertEqual(scans, ["pa"])
        self.assertEqual(git_broker.switch_state("pa", self.docs["pa"], self.state), git_broker.OFF)
        self.assertFalse(pathlib.Path(got["before"]).exists())
        self.assertTrue((self.state / "git-broker" / "pa" / "rebuilt-20261201-120000-workspace").is_dir())
        self.assertEqual(len(self.owner_git("stash", "list").stdout.splitlines()), 2)
        with self.assertRaises(w.Refused):   # once
            w.restore("pa", "20261201-120000", projects=self.docs, state=self.state, scan_=scans.append)


@unittest.skipUnless(FENCED, "needs Seatbelt with git-dirs-fenced (the broker refuses elsewhere)")
class TwoRepos(Base):
    """A project with two repos (the workspace's and another the fence names) rebuilt at one time, then restored (the
    review's B1: the second one's kept dir took the first one's name, and its old repo was removed)."""

    def test_both_kept_and_both_restored(self):
        import git_rebuild_write as w
        self.old_repo()
        rt = self.ws / "rt"
        rt.mkdir()
        self.owner_git("init", "-q", "-b", "main", cwd=rt)
        (rt / "r").write_text("r\n")
        self.owner_git("add", "r", cwd=rt)
        self.owner_git("commit", "-q", "-m", "rt", cwd=rt)
        digests = {p: tree_digest(p / ".git") for p in (self.ws, rt)}
        at = "20261201-130000"
        a = self.rebuild(at=at)
        b = w.rebuild_repo(self.broker, "pa", rt, at=at)
        self.assertNotEqual(a["before"], b["before"])
        self.assertEqual(tree_digest(pathlib.Path(b["before"])), digests[rt])
        self.assertEqual(self.owner_git("log", "-1", "--format=%s", cwd=rt).stdout.strip(), "rt")
        log = json.loads((self.state / "git-broker" / "pa" / "rebuilds.json").read_text())
        self.assertEqual(len(log["rebuilds"]), 1)
        self.assertEqual(len(log["rebuilds"][0]["repos"]), 2)
        self.switched_off()
        with mock.patch.object(gr, "users", lambda doc, but=frozenset(): []):
            put = w.restore("pa", at, projects=self.docs, state=self.state, scan_=lambda p: None)
        self.assertEqual(sorted(put), sorted([str(self.ws / ".git"), str(rt / ".git")]))
        for p, d in digests.items():
            self.assertEqual(tree_digest(p / ".git"), d)

    def test_a_failure_after_the_swap_keeps_the_old_repo(self):
        import git_rebuild_write as w
        self.old_repo()
        digest = tree_digest(self.ws / ".git")
        real = os.rename

        def fail_keep(src, dst, *a, **k):
            if str(dst).startswith("before-"):
                raise OSError(28, "No space left on device")
            return real(src, dst, *a, **k)
        with mock.patch.object(w.os, "rename", fail_keep), self.assertRaises(w.Refused) as e:
            self.rebuild()
        self.assertIn("nothing was removed", str(e.exception))
        build = next((self.state / "git-broker" / "pa").glob("build-*"))
        self.assertEqual(tree_digest(build / "w" / ".git"), digest)   # the old repo, whole, where the text says


class FakeSwitch:
    """The switch record's writes (git_rebuild_write.Switch), recorded instead of made: the registry isn't touched."""

    def __init__(self, ev):
        self.ev = ev

    def begin(self, project):
        self.ev.append("begin")
        return {"state": "rebuilding"}

    def render(self, project):
        self.ev.append("render")

    def finish(self, project, pinned, at):
        self.ev.append("finish")
        return {"state": "rebuilt"}


class Command(unittest.TestCase):
    """The command's path, on any OS: its options, no bypass of the preconditions, the order. Nothing real runs."""

    def setUp(self):
        self.sw = []
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="gr")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        ws = self.tmp / "a"
        ws.mkdir()
        self.docs = {"pa": {"name": "pa", "paths": {"workspace": str(ws)}, "enforce": {"sandbox": True,
                                                                                      "git": "platform"}}}
        self.runtime_why = []   # the runtimes' own refusals (Codex's processes, installs, trust, rendered files)
        self.runtime_asked = []
        self.runtime_inner = []   # the folders inside that are a project of their own, as passed
        for p in (mock.patch.object(hubconf, "projects", lambda: self.docs),
                  mock.patch.object(hubconf, "worktree_lookup", lambda: None),
                  mock.patch.object(hubconf, "STATE", self.tmp / "state"),
                  mock.patch.object(gr, "runtime_refusals", lambda project, doc, rendered=False, worktrees=():
                                    self.runtime_asked.append(rendered) or self.runtime_inner.append(list(worktrees))
                                    or list(self.runtime_why)),
                  mock.patch.dict(os.environ, {"AGENT_HUB_LANG_UI": "en", "BRUNNA_LANG_UI": "en"})):
            p.start()
            self.addCleanup(p.stop)

    def main(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = gr.main(argv)
        return code, out.getvalue() + err.getvalue()

    def test_the_options_are_exactly_three(self):
        for argv in (["rebuild", "pa", "--force"], ["rebuild", "pa", "--yes"], ["rebuild", "pa", "--no-check"],
                     ["rebuild", "pa", "--skip-preconditions"], ["rebuild", "pa", "--accept=x"],
                     ["rebuild", "pa", "--accept"], ["rebuild", "pa", "--accept", "--check"], ["rebuild"],
                     ["rebuild", "--check", "pa"], ["restore", "pa"], ["restore", "pa", "--at", "1", "--check"],
                     ["restore", "pa", "--at", "1", "--accept", "x"], ["rebuild", "pa", "--at", "1"]):
            with self.subTest(argv):
                self.assertIsNone(gr.parse(argv))
                self.assertEqual(self.main(argv)[0], 2)
        self.assertEqual(gr.parse(["rebuild", "pa", "--check", "--accept", "/a", "--accept-detached", "/b"])[2],
                         {"check": True, "accept": ["/a"], "detached": ["/b"], "at": None})

    def test_no_option_variable_or_setting_reaches_the_rebuild_while_preconditions_fail(self):
        import git_rebuild_write as w
        calls = []
        env = {k: "1" for k in ("BRUNNA_GIT_REBUILD_FORCE", "AGENT_HUB_GIT_REBUILD_FORCE", "GIT_BROKER_FORCE",
                                "BRUNNA_FORCE", "FORCE")}
        with mock.patch.object(w, "rebuild_repo", lambda *a, **k: calls.append(a) or {"git": "g", "before": "b"}), \
                mock.patch.object(w, "command", lambda *a, **k: calls.append(a) or 0), \
                mock.patch.dict(os.environ, env), \
                mock.patch.object(hubconf, "get", lambda key, default=None: True if "git_broker" in key else default):
            for argv in (["rebuild", "pa"], ["rebuild", "pa", "--accept", str(self.tmp / "a" / "x")],
                         ["rebuild", "pa", "--accept-detached", str(self.tmp)]):
                code, out = self.main(argv)
                self.assertEqual(code, 1, out)
                self.assertIn("wasn't rebuilt", out)
            self.assertEqual(calls, [])
            # the control: with the preconditions passing, the same patch sees the call
            ok = gr.Plan("pa", self.docs["pa"], [], [], [], [])
            with mock.patch.object(gr, "preconditions", lambda *a, **k: ok):
                self.assertEqual(self.main(["rebuild", "pa"])[0], 0)
            self.assertEqual(len(calls), 1)

    def test_turns_that_cant_be_judged_refuse_before_the_record_and_before_rebuilt(self):
        import git_rebuild_write as w
        plan = gr.Plan("pa", self.docs["pa"], [gr.Repo(root=self.tmp / "a", workspace=True)], [], [], [])
        calls = []

        def turns(project, state):
            calls.append(state)
            if len(calls) == fail_at:
                raise w.Refused("the agents' recorded turns couldn't be judged up to now")
        out = io.StringIO()
        nohold = mock.MagicMock()
        users = mock.patch.object(gr, "users", lambda doc, but=frozenset(): [])
        for fail_at, want in ((1, []), (2, ["begin", "render", "baseline", "render"])):
            calls.clear()
            self.sw.clear()
            with users, contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
                    mock.patch.object(w, "rebuild_repo", lambda *a, **k: {"git": "g", "before": "b"}):
                self.assertEqual(w.command(plan, [], broker=mock.Mock(state=self.tmp), switch=FakeSwitch(self.sw),
                                           hold_=lambda p, d: nohold, scan_=lambda p: None,
                                           baseline_=lambda p, pin, st: self.sw.append("baseline"), turns_=turns), 1)
            self.assertEqual(self.sw, want, "nothing begun, or never recorded rebuilt")
            self.assertEqual(calls[0], self.tmp, "the broker's state")

    def test_the_order_and_the_services_started_again_whatever_happens(self):
        import git_rebuild_write as w
        ev = []

        @contextlib.contextmanager
        def lock():
            ev.append("lock")
            try:
                yield
            finally:
                ev.append("unlock")

        def hold(project, doc):
            return w.hold(project, doc, stop=lambda p, d, s: ev.append("stop") or s.append("svc"),
                          start=lambda s: ev.append(f"start {s}"), lock=lock)
        plan = gr.Plan("pa", self.docs["pa"], [gr.Repo(root=self.tmp / "a", workspace=True)], [], [], [])
        users = mock.patch.object(gr, "users", lambda doc, but=frozenset(): ev.append("users") or [])
        out = io.StringIO()
        based = []

        def baseline(project, pinned, state):
            ev.append("baseline")
            self.sw.append("baseline")
            based.append((project, pinned, state))
        with users, contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
                mock.patch.object(w, "rebuild_repo", lambda *a, **k: ev.append("rebuild") or {"git": "g", "before": "b"}):
            self.assertEqual(w.command(plan, [], broker=mock.Mock(state=self.tmp), switch=FakeSwitch(self.sw), hold_=hold,
                                       scan_=lambda p: ev.append("scan"), baseline_=baseline,
                                       turns_=lambda p, st: self.sw.append("turns")), 0)
        self.assertEqual(ev, ["lock", "stop", "users", "rebuild", "baseline", "start ['svc']", "unlock", "scan"])
        # the switch record: rebuilding before the hold; the session settings rendered fenced inside it, before any swap
        # (with the runtimes' own checks after that render), again after the rebuild; the baseline after every swap and
        # before the rebuilt record (second review B3), in the broker's state; rebuilt last. The recorded turns judged
        # before each record (second review S8: the bound moves only past what was read)
        self.assertEqual(self.sw, ["turns", "begin", "render", "baseline", "render", "turns", "finish"])
        self.assertEqual(based, [("pa", {"state": "rebuilding"}, self.tmp)])
        self.assertEqual(self.runtime_asked, [True])
        self.sw.clear()
        ev.clear()

        def boom(*a, **k):
            ev.append("rebuild")
            raise w.Refused("no")
        with users, contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
                mock.patch.object(w, "rebuild_repo", boom):
            self.assertEqual(w.command(plan, [], broker=mock.Mock(state=self.tmp), switch=FakeSwitch(self.sw), hold_=hold,
                                       scan_=lambda p: ev.append("scan")), 1)
        self.assertEqual(ev, ["lock", "stop", "users", "rebuild", "start ['svc']", "unlock"])
        self.assertEqual(self.sw, ["begin", "render"])   # stopped: the record stays rebuilding (fenced, not rebuilt)
        self.assertIn("stays fenced", out.getvalue())
        self.sw.clear()
        ev.clear()
        # a Codex still running (or anything else of a runtime's own) after the render: nothing swapped
        self.runtime_why = ["programs that are or may be Codex run (codex(7, name))"]
        with users, contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
                mock.patch.object(w, "rebuild_repo", boom):
            self.assertEqual(w.command(plan, [], broker=mock.Mock(state=self.tmp), switch=FakeSwitch(self.sw), hold_=hold,
                                       scan_=lambda p: ev.append("scan")), 1)
        self.assertEqual(ev, ["lock", "stop", "start ['svc']", "unlock"])
        self.assertEqual(self.sw, ["begin", "render"])
        self.assertIn("may be Codex", out.getvalue())
        self.runtime_why = []
        self.sw.clear()
        ev.clear()
        with mock.patch.object(gr, "users", lambda doc, but=frozenset(): ev.append("users") or ["x(1)"]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
                mock.patch.object(w, "rebuild_repo", boom):
            self.assertEqual(w.command(plan, [], broker=mock.Mock(state=self.tmp), switch=FakeSwitch(self.sw), hold_=hold), 1)
        self.assertEqual(ev, ["lock", "stop", "users", "start ['svc']", "unlock"])
        ev.clear()

        def half(p, d, s):   # the second service fails to stop: the first is started again
            s.append("svc1")
            raise w.Refused("svc2 is still loaded")
        with self.assertRaises(w.Refused), w.hold("pa", {}, stop=half, start=lambda s: ev.append(f"start {s}"),
                                                  lock=lock):
            ev.append("ran")
        self.assertEqual(ev, ["lock", "start ['svc1']", "unlock"])

    def test_a_head_file_that_appears_after_the_check_stops_it(self):
        import git_rebuild_write as w
        plan = gr.Plan("pa", self.docs["pa"], [gr.Repo(root=self.tmp / "a", workspace=True)], [], [], [])
        calls, out = [], io.StringIO()
        nohold = contextlib.contextmanager(lambda p, d: (yield))
        with mock.patch.object(gr, "users", lambda doc, but=frozenset(): []), \
                mock.patch.object(w, "rebuild_repo", lambda *a, **k: calls.append(a) or {"git": "g", "before": "b"}), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            self.assertEqual(w.command(plan, [], broker=mock.Mock(state=self.tmp), switch=FakeSwitch(self.sw), hold_=nohold,
                                       scan_=lambda p: None), 0)   # the control
            (self.tmp / "a" / "HEAD").write_text("x\n")
            self.assertEqual(w.command(plan, [], broker=mock.Mock(state=self.tmp), switch=FakeSwitch(self.sw), hold_=nohold,
                                       scan_=lambda p: None), 1)
        self.assertEqual(len(calls), 1)
        self.assertIn("appeared", out.getvalue())

    def test_a_runtimes_own_refusals_are_preconditions_before_any_render(self):
        self.runtime_why = ["programs that are or may be Codex run (codex(7, name))"]
        with mock.patch.object(hubconf, "process_cwds", lambda: [(os.getpid(), "python", "/")]):
            plan = gr.preconditions("pa", projects=self.docs, state=self.tmp / "state", procs_but=set())
        self.assertIn(self.runtime_why[0], plan.refusals)
        self.assertEqual(self.runtime_asked, [False], "the rendered files are checked only after the rebuild's render")
        # a nested repo (or a worktree, a submodule) inside is passed to the runtimes, the workspace's own .git isn't
        ws = pathlib.Path(self.docs["pa"]["paths"]["workspace"])
        (ws / ".git").mkdir()
        (ws / "deep" / "sub").mkdir(parents=True)
        (ws / "deep" / "sub" / ".git").write_text("gitdir: elsewhere\n")
        self.runtime_inner.clear()
        with mock.patch.object(hubconf, "process_cwds", lambda: [(os.getpid(), "python", "/")]):
            gr.preconditions("pa", projects=self.docs, state=self.tmp / "state", procs_but=set())
        self.assertEqual(self.runtime_inner, [[str(ws / "deep" / "sub")]])
        # a root inside another (an allow_write repo inside the workspace) counts; a folder that can't be opened refuses
        self.assertEqual(gr.head_entries([ws, ws / "deep" / "sub"], gits=True), ([ws / "deep" / "sub"], False))
        shut = ws / "shut"
        shut.mkdir()
        shut.chmod(0)
        self.addCleanup(shut.chmod, 0o755)
        if not os.access(shut, os.R_OK):   # (root reads it anyway)
            self.assertTrue(gr.head_entries([ws], gits=True)[1], "not looked into: no answer")

    def test_not_knowing_who_runs_in_its_folders_is_a_refusal(self):
        """hubconf.process_cwds() is None when lsof fails or its listing hasn't this process: never "nobody"."""
        with mock.patch.object(hubconf, "process_cwds", lambda: None):
            plan = gr.preconditions("pa", projects=self.docs, state=self.tmp / "state", procs_but=set())
            self.assertIsNone(gr.users(self.docs["pa"]))
        self.assertTrue([r for r in plan.refusals if "can't be found out" in r], plan.refusals)
        with mock.patch.object(hubconf, "process_cwds", lambda: [(os.getpid(), "python", "/")]):   # the control
            plan = gr.preconditions("pa", projects=self.docs, state=self.tmp / "state", procs_but=set())
            self.assertEqual(gr.users(self.docs["pa"]), [])
        self.assertFalse([r for r in plan.refusals if "can't be found out" in r])

    def test_the_command_and_restore_refuse_when_who_runs_there_cant_be_told(self):
        import git_rebuild_write as w
        plan = gr.Plan("pa", self.docs["pa"], [gr.Repo(root=self.tmp / "a", workspace=True)], [], [], [])
        nohold = contextlib.contextmanager(lambda p, d: (yield))
        out, calls = io.StringIO(), []
        with mock.patch.object(gr, "users", lambda doc, but=frozenset(): None), \
                mock.patch.object(w, "rebuild_repo", lambda *a, **k: calls.append(a)), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            self.assertEqual(w.command(plan, [], broker=mock.Mock(state=self.tmp), switch=FakeSwitch(self.sw), hold_=nohold,
                                       scan_=lambda p: None), 1)
            off = {"pa": {**self.docs["pa"], "enforce": {"sandbox": True}}}
            with self.assertRaises(w.Refused) as e:
                w.restore("pa", "20261204-000000", projects=off, state=self.tmp / "state")
        self.assertEqual(calls, [])
        self.assertIn("can't be found out", out.getvalue())
        self.assertIn("can't be found out", str(e.exception))

    def test_an_entry_read_line_by_line_is_refused(self):
        docs = {"pa": {**self.docs["pa"], "_roster": True}}
        plan = gr.preconditions("pa", projects=docs, state=self.tmp / "state", procs_but=set())
        self.assertTrue([r for r in plan.refusals if "index can't be read" in r], plan.refusals)

    def test_services_left_stopped_fail_the_rebuild_after_the_lock(self):
        import git_rebuild_write as w
        ev = []

        @contextlib.contextmanager
        def lock():
            ev.append("lock")
            try:
                yield
            finally:
                ev.append("unlock")
        with self.assertRaises(w.LeftStopped) as e:
            with w.hold("pa", {}, stop=lambda p, d, s: s.append("svc"), start=lambda s: ev.append("start") or ["svc"],
                        lock=lock):
                ev.append("ran")
        self.assertEqual(ev, ["lock", "ran", "start", "unlock"])
        self.assertIn("left stopped", str(e.exception))
        ev.clear()
        # the command: every repo was rebuilt, so that is said and the scan runs; the stopped services fail it
        plan = gr.Plan("pa", self.docs["pa"], [gr.Repo(root=self.tmp / "a", workspace=True)], [], [], [])
        out = io.StringIO()
        with mock.patch.object(gr, "users", lambda doc, but=frozenset(): []), \
                mock.patch.object(w, "rebuild_repo", lambda *a, **k: {"git": "g", "before": "b"}), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            self.assertEqual(w.command(plan, [], broker=mock.Mock(state=self.tmp), switch=FakeSwitch(self.sw), scan_=lambda p: ev.append("scan"),
                                       hold_=lambda p, d: w.hold(p, d, stop=lambda p, d, s: s.append("svc"),
                                                                 start=lambda s: ["svc"], lock=lock)), 1)
        self.assertEqual(ev, ["lock", "unlock", "scan"])
        self.assertIn("g: rebuilt", out.getvalue())
        self.assertIn("left stopped", out.getvalue())
        self.assertNotIn("rebuild stopped", out.getvalue())
        ev.clear()
        with self.assertRaises(RuntimeError):   # the rebuild's own error is the one that goes on
            with w.hold("pa", {}, stop=lambda p, d, s: s.append("svc"), start=lambda s: ev.append("start") or ["svc"],
                        lock=lock):
                raise RuntimeError("the rebuild's own")
        self.assertEqual(ev, ["lock", "start", "unlock"])

    def test_a_plain_unit_on_disk_isnt_started_for_a_switched_on_project(self):
        """The unit on disk may be one written unsandboxed while the project was switched off: it is rendered anew from
        the published index first, and one that still isn't the sandboxed one stays stopped, said and alerted."""
        import git_rebuild_write as w
        import registry
        rs = w._services_module()
        svc = {"name": "web", "run": "/bin/sleep 1000"}
        doc = {**self.docs["pa"], "services": [svc]}
        label = registry.service_label("pa", doc, svc)
        skeleton, problem = rs.render("pa", doc, svc)
        plain_, _problem = rs.render("pa", {**doc, "enforce": {}}, svc)
        if problem:
            self.skipTest(f"no sandbox here: {problem}")
        units = {"now": rs.content(plain_)}
        loaded, booted, alerts = set(), [], []

        def perform(todo, problems):   # render-services as it is when the unit can be written: its skeleton, loaded
            for _ch, _cur, plist in todo:
                units["now"] = rs.content(plist)
                loaded.add(label)
        index = {"projects": {"pa": doc}, "modules": {}, "errors": {}}
        with mock.patch.object(registry, "refresh", lambda *a, **k: index), \
                mock.patch.object(rs, "installed", lambda: {label: units["now"]}), \
                mock.patch.object(rs, "_desired", lambda idx: ({label: ("pa", skeleton)}, [], set(), set())), \
                mock.patch.object(rs, "_changes", lambda want, keep, only=None, problems=None:
                                  [(mock.Mock(op="update"), None, want[only][1])] if only in want and only not in keep
                                  else []), \
                mock.patch.object(rs, "perform", perform), \
                mock.patch.object(rs, "loaded_from", lambda uid, lb: "x" if lb in loaded else None), \
                mock.patch.object(rs, "bootstrap", lambda uid, lb, path: booted.append(lb) or mock.Mock(returncode=0)), \
                mock.patch.object(w, "_alert", alerts.append), contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(w.start_services([(rs, 501, label)], "pa", doc), [])   # rendered anew: its skeleton
            self.assertTrue(w.sandboxed_unit(rs, "pa", label))
            self.assertEqual((booted, alerts), ([], []))
            units["now"], loaded = rs.content(plain_), set()
            with mock.patch.object(rs, "_desired", lambda idx: ({label: ("pa", skeleton)}, [], {label}, set())):
                # render-services keeps it (work in flight, a file that isn't its): the plain one is never started
                self.assertEqual(w.start_services([(rs, 501, label)], "pa", doc), [label])
        self.assertEqual(booted, [])
        self.assertEqual(len(alerts), 1)
        self.assertIn("stays stopped", err.getvalue())
        with mock.patch.object(rs, "installed", lambda: {label: rs.content(plain_)}), \
                mock.patch.object(registry, "refresh", lambda *a, **k: {"projects": {}, "modules": {}, "errors": {}}), \
                mock.patch.object(rs, "_desired", lambda idx: ({}, [], set(), set())), \
                mock.patch.object(rs, "loaded_from", lambda uid, lb: None), \
                mock.patch.object(rs, "bootstrap", lambda uid, lb, path: booted.append(lb) or mock.Mock(returncode=0)):
            # the control: an unsandboxed project's plain unit is its own, and is started again
            self.assertEqual(w.start_services([(rs, 501, label)], "pa", {**doc, "enforce": {}}), [])
        self.assertEqual(booted, [label])

    def test_a_unit_that_cant_be_read_is_left_stopped_and_the_others_still_start(self):
        import git_rebuild_write as w
        import registry
        rs = w._services_module()
        booted = []

        def installed():
            raise OSError("unit folder unreadable")
        with mock.patch.object(registry, "refresh", lambda *a, **k: {"projects": {}, "modules": {}, "errors": {}}), \
                mock.patch.object(rs, "_desired", lambda idx: ({}, [], set(), set())), \
                mock.patch.object(rs, "installed", installed), \
                mock.patch.object(rs, "loaded_from", lambda uid, lb: None), \
                mock.patch.object(rs, "bootstrap", lambda uid, lb, path: booted.append(lb) or mock.Mock(returncode=0)), \
                mock.patch.object(w, "_alert", lambda text: None), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(w.start_services([(rs, 501, "local.pa.a"), (rs, 501, "local.pa.b")], "pa",
                                              self.docs["pa"]), ["local.pa.a", "local.pa.b"])
            self.assertEqual(w.start_services([(rs, 501, "local.pa.a")], "pa", {**self.docs["pa"], "enforce": {}}),
                             [])   # the control: an unsandboxed project's unit isn't read, it is started
        self.assertEqual(booted, ["local.pa.a"])

    def test_unsupported_here_is_a_refusal(self):
        with mock.patch.object(git_broker, "unsupported", lambda: "no adapter"):
            plan = gr.preconditions("pa", projects=self.docs, state=self.tmp / "state", procs_but=set())
        self.assertTrue([r for r in plan.refusals if "no adapter" in r])

    def test_the_index_reader_reads_the_flags_as_git_writes_them(self):
        r = self.tmp / "r"
        r.mkdir()
        env = {"PATH": "/usr/bin:/bin", "HOME": str(self.tmp), "GIT_CONFIG_GLOBAL": os.devnull,
               "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "o", "GIT_AUTHOR_EMAIL": "o@example.invalid",
               "GIT_COMMITTER_NAME": "o", "GIT_COMMITTER_EMAIL": "o@example.invalid"}
        g = lambda *a: subprocess.run(["git", *a], cwd=r, env=env, check=True, capture_output=True)  # noqa: E731
        g("init", "-q")
        for n in ("a", "b", "c", "d/e"):
            (r / n).parent.mkdir(exist_ok=True)
            (r / n).write_text(n + "\n")
        g("add", "a", "b", "d/e")
        g("commit", "-qm", "i")
        g("add", "-N", "c")
        g("update-index", "--skip-worktree", "b")
        for version in ("2", "3", "4"):
            g("update-index", "--index-version", version)
            got = gr.index_entries((r / ".git" / "index").read_bytes())
            with self.subTest(version):
                self.assertEqual([(e.path, e.skip, e.ita, e.stage) for e in got],
                                 [(b"a", False, False, 0), (b"b", True, False, 0), (b"c", False, True, 0),
                                  (b"d/e", False, False, 0)])
        g("update-index", "--split-index")
        with self.assertRaises(ValueError):
            gr.index_entries((r / ".git" / "index").read_bytes())


@unittest.skipUnless(FENCED, "needs Seatbelt (the profile that denies every write)")
class CheckWritesNothing(Base):
    DRIVER = """
import json, os, pathlib, sys
sys.path.insert(0, sys.argv[1])
import hubconf, git_rebuild
docs = json.loads(sys.argv[2])
hubconf.projects = lambda: docs
hubconf.STATE = pathlib.Path(sys.argv[3])
hubconf.worktree_lookup = lambda: None
git_rebuild.agent_folders = lambda ws: [pathlib.Path(ws) / ".tool" / "worktrees"]
rc = git_rebuild.main(["rebuild", "pa", "--check"])
loaded = sorted(m for m in ("git_rebuild_write", "git_compose") if m in sys.modules)
print("LOADED", json.dumps(loaded))
print("RC", rc)
"""

    def test_check_runs_to_the_end_under_a_profile_that_denies_every_write(self):
        self.old_repo()
        (self.ws / "sub").mkdir()
        (self.ws / "sub" / "HEAD").write_text("x\n")
        before = tree_digest(self.tmp)
        prof = '(version 1)(allow default)(deny file-write* (subpath "/"))(allow file-write* (literal "/dev/null"))'
        env = {**os.environ, "GIT_CONFIG_GLOBAL": str(self.owner_cfg), "AGENT_HUB_LANG_UI": "en",
               "BRUNNA_LANG_UI": "en", "PYTHONDONTWRITEBYTECODE": "1"}
        r = subprocess.run(["/usr/bin/sandbox-exec", "-p", prof, PY, "-B", "-c", self.DRIVER, str(BIN),
                            json.dumps(self.docs), str(self.state)], capture_output=True, text=True, timeout=120,
                           env=env, cwd=self.tmp)
        self.assertIn("RC 1", r.stdout, r.stderr)
        self.assertIn('LOADED []', r.stdout)
        self.assertIn("can't be rebuilt now", r.stdout)
        self.assertIn("sub/HEAD", r.stdout)
        self.assertEqual(tree_digest(self.tmp), before)
        # the control: the same profile refuses a write
        w = subprocess.run(["/usr/bin/sandbox-exec", "-p", prof, "/usr/bin/touch", str(self.tmp / "w")],
                           capture_output=True)
        self.assertNotEqual(w.returncode, 0)
        self.assertFalse((self.tmp / "w").exists())


if __name__ == "__main__":
    unittest.main()
