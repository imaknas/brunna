"""The git broker, slice b (docs/design/git-broker.md, "Step 2 build list"): the race (r2 B1's probe B/C) against every
operation that writes a worktree. A project process swaps the tracked folder d with `ln -s .git d` in a loop while the
operation runs through the platform's `git`: no file of the tree lands in .git, there is no rebase-merge/, no
index.lock is left, and HEAD never moves on a refused round. The control: the same checkout by one test-only process
that may write both (P1's rules plus the worktree) lands files of the tree in .git.

Rounds (the owner's point 21): GIT_BROKER_RACE_ROUNDS per operation (default 2, the `full` tier), and more until
GIT_BROKER_RACE_SECONDS have passed; the recorded run is GIT_BROKER_RACE_ROUNDS=40 GIT_BROKER_RACE_SECONDS=90 (opt-in,
r2's attack: at least 40 rounds and 90 s of swapping per operation), each operation's counts printed. Skipped where the sandbox doesn't fence git dirs.

    bin/run-tests   (or brunna test)
"""
import os
import pathlib
import shutil
import subprocess
import sys
import time
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "bin"))
import seatbelt  # noqa: E402
from test_git_broker import FENCED  # noqa: E402
from test_git_compose import Base  # noqa: E402

RACE_ROUNDS = int(os.environ.get("GIT_BROKER_RACE_ROUNDS") or 2)
RACE_SECONDS = float(os.environ.get("GIT_BROKER_RACE_SECONDS") or 0)   # and go on until this long has passed
# a round whose operation ends before the attacker's first swap measures nothing (a loaded machine: the sandboxed
# attacker starts after a fast clone or worktree add is already refused); such rounds don't count, up to this many
UNRACED_ROUNDS = 20
MARK = "racefile"
FILES = 300
# the project's process: swaps the tracked folder d (in the folder given) with a link to .git, until told to stop
ATTACK = r"""
import os, sys, time
stop = sys.argv[2]
while not os.path.isdir(sys.argv[1]) and not os.path.exists(stop):
    time.sleep(0.0005)   # a clone's or a worktree's folder appears while the operation runs
if not os.path.isdir(sys.argv[1]):
    print(0)
    sys.exit(0)
os.chdir(sys.argv[1])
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
try:
    if os.path.islink("d"):
        os.unlink("d")
    if os.path.isdir("d.x") and not os.path.exists("d"):
        os.rename("d.x", "d")
except OSError:
    pass
print(n)
"""
RESULTS: dict = {}
TODO = "exec touch /nonexistent/never\n"   # the tree's own rebase-merge/ (planted, it would be found by its todo)


class Race(Base):
    def setUp(self):
        super().setUp()
        self.made()
        self.owner_git("checkout", "-q", "-b", "base")
        (self.ws / "d").mkdir()
        (self.ws / "d" / "keep").write_text("k\n")
        self.owner_git("add", "d/keep")
        self.owner_git("commit", "-q", "-m", "d")
        files = {f"d/{MARK}{i:04}": f"{i}\n" for i in range(FILES)}
        files["d/rebase-merge/git-rebase-todo"] = TODO
        files["d/rebase-merge/head-name"] = "refs/heads/main\n"
        self.big = self.commit_on("big", files, "big", base="base")
        self.base = self.owner_git("rev-parse", "base").stdout.strip()
        self.hub_run = self.ws / ".hub-run"
        self.hub_run.mkdir(exist_ok=True)

    def planted(self, *gitdirs) -> list[str]:
        out = []
        for g in gitdirs or (self.ws / ".git",):
            for root, dirs, files in os.walk(g):
                out += [os.path.join(root, n) for n in files if n.startswith(MARK)]
                out += [os.path.join(root, n) for n in files if n == "git-rebase-todo"
                        and pathlib.Path(root, n).read_text(errors="replace") == TODO]
        return out

    def attacker(self, where: pathlib.Path):
        stop = self.t / f"stop-{os.urandom(4).hex()}"
        proc = subprocess.Popen(["/usr/bin/sandbox-exec", "-p", self.service_profile(), sys.executable, "-c", ATTACK,
                                 str(where), str(stop)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                env=self.project_env())
        return proc, stop

    def stop_attacker(self, proc, stop) -> int:
        stop.write_text("")
        out, err = proc.communicate(timeout=60)
        self.assertEqual(proc.returncode, 0, err)
        return int(out.decode().strip() or 0)

    def fresh(self, branch="work", at=None):
        """The worktree back at a branch (made at `at`), clean, no operation in progress (the owner's git)."""
        for args in (("rebase", "--abort"), ("merge", "--abort"), ("cherry-pick", "--abort"), ("revert", "--abort")):
            self.owner_git(*args, check=False)
        if (self.ws / "d").is_symlink():
            (self.ws / "d").unlink()
        if (self.ws / "d.x").is_dir() and not (self.ws / "d").exists():
            (self.ws / "d.x").rename(self.ws / "d")
        self.owner_git("checkout", "-q", "-f", "-B", branch, at or self.base)
        self.owner_git("clean", "-q", "-fdx", "-e", ".hub-run")

    def race(self, name: str, prepare, op, *, moves: bool | str = True, where=None, gitdirs=(), stops=False):
        """Rounds of op() against the attacker. moves: True (HEAD moves on success), False (it never moves), or the
        commit it reaches."""
        done = refused = swaps = 0
        t0 = time.monotonic()
        n = 0
        while n < RACE_ROUNDS or time.monotonic() - t0 < RACE_SECONDS or (swaps == 0 and n < UNRACED_ROUNDS):
            n += 1
            prepare()
            before = self.head()
            proc, stop = self.attacker(where() if callable(where) else (where or self.ws))
            try:
                code = op(n)
            finally:
                swaps += self.stop_attacker(proc, stop)
            dirs = [self.ws / ".git", *(g(n) if callable(g) else g for g in gitdirs)]
            self.assertEqual(self.planted(*[d for d in dirs if d.exists()]), [],
                             f"{name}, round {n}: files of the tree in a git dir")
            if not stops:   # a stop's own state is legitimate until the round completes
                self.assertFalse((self.ws / ".git" / "rebase-merge").exists(), f"{name}, round {n}")
            self.assertFalse((self.ws / ".git" / "index.lock").exists(), f"{name}, round {n}")
            after = self.head()
            if code == 0:
                done += 1
                if not (self.ws / "d.x").exists():
                    self.assertEqual(self.owner_git("diff", "--name-only").stdout, "", f"{name}, round {n}")
                if moves is False:
                    self.assertEqual(after, before, f"{name}, round {n}")
                elif isinstance(moves, str):
                    self.assertEqual(after, moves, f"{name}, round {n}")
                elif moves:
                    self.assertNotEqual(after, before, f"{name}, round {n}")
            else:
                refused += 1
                self.assertEqual(after, before, f"{name}, round {n}: HEAD moved on a refused round")
        RESULTS[name] = (done, refused, swaps, round(time.monotonic() - t0, 1))
        print(f"\n  race {name}: {n} rounds, {done} completed, {refused} refused, {swaps} swaps, "
              f"{RESULTS[name][3]} s", file=sys.stderr)
        self.assertGreater(swaps, 0, name)

    def code(self, *args, cwd=None, stdin=None) -> int:
        return self.wrapped(*args, cwd=cwd, stdin=stdin).returncode


@unittest.skipUnless(FENCED, "needs Seatbelt with git-dirs-fenced (the broker refuses elsewhere)")
class Checkouts(Race):
    def test_switch_checkout_and_the_combined_control(self):
        self.race("switch", lambda: self.fresh(), lambda n: self.code("switch", "big"), moves=self.big)
        self.race("checkout", lambda: self.fresh(), lambda n: self.code("checkout", "big"), moves=self.big)
        # the control: the same checkout by one process that may write both (P1's rules plus the worktree)
        combined = seatbelt.git_writer_profile(self.pol("pa", self.docs["pa"]), [self.ws / ".git", self.ws],
                                               [self.ws, self.shared], self.broker.git_paths)
        env = {**self.broker.env({}), "GIT_DIR": str(self.ws / ".git"), "GIT_WORK_TREE": str(self.ws)}
        planted = []
        for _ in range(20):
            self.fresh()
            proc, stop = self.attacker(self.ws)
            try:
                subprocess.run(["/usr/bin/sandbox-exec", "-p", combined, self.broker.git, "checkout", "-q", "-f",
                                "big"], cwd=self.ws, env=env, capture_output=True)
            finally:
                self.stop_attacker(proc, stop)
            planted = self.planted()
            if planted:
                break
        self.assertTrue(planted, "control: the combined profile lands files of the tree in .git")
        for p in planted:
            shutil.rmtree(p, ignore_errors=True) if os.path.isdir(p) else os.unlink(p)

    def test_reset_restore_and_checkout_paths(self):
        self.race("reset --hard", lambda: self.fresh(), lambda n: self.code("reset", "--hard", "big"), moves=self.big)
        self.race("reset --keep", lambda: self.fresh(), lambda n: self.code("reset", "--keep", "big"), moves=self.big)
        self.race("restore --source", lambda: self.fresh(),
                  lambda n: self.code("restore", "--source", "big", "--", "d"), moves=False)
        self.race("checkout <rev> -- <paths>", lambda: self.fresh(),
                  lambda n: self.code("checkout", "big", "--", "d"), moves=False)


@unittest.skipUnless(FENCED, "needs Seatbelt with git-dirs-fenced (the broker refuses elsewhere)")
class Histories(Race):
    def test_merge_rebase_pick_revert(self):
        side = self.commit_on("side", {"s": "s\n"}, "side", base="base")
        self.race("merge", lambda: self.fresh(at=side), lambda n: self.code("merge", "-q", "--no-edit", "big"))
        self.race("merge --ff-only", lambda: self.fresh(), lambda n: self.code("merge", "--ff-only", "big"),
                  moves=self.big)
        self.race("rebase", lambda: self.fresh(at=side), lambda n: self.code("rebase", "big"))
        self.race("cherry-pick", lambda: self.fresh(at=side), lambda n: self.code("cherry-pick", "big"))
        self.race("revert", lambda: self.fresh(at=self.big), lambda n: self.code("revert", "--no-edit", "HEAD"))


@unittest.skipUnless(FENCED, "needs Seatbelt with git-dirs-fenced (the broker refuses elsewhere)")
class Changes(Race):
    def test_stash_apply_am_rm_mv(self):
        self.fresh()
        self.owner_git("checkout", "-q", "big", "--", "d")
        stash = self.owner_git("stash", "create").stdout.strip()

        def with_stash():
            self.fresh()
            self.owner_git("stash", "clear")
            self.owner_git("stash", "store", "-q", stash)
        self.race("stash pop", with_stash, lambda n: self.code("stash", "pop"), moves=False)

        def changed():
            self.fresh(at=self.big)
            for p in (self.ws / "d").glob(f"{MARK}*"):
                p.write_text("changed\n")
        self.race("stash push", changed, lambda n: self.code("stash", "push", "-q"), moves=False)
        diff = self.owner_git("diff", "--binary", "base", "big").stdout
        (self.hub_run / "p.diff").write_text(diff)
        self.race("apply", lambda: self.fresh(), lambda n: self.code("apply", ".hub-run/p.diff"), moves=False)
        (self.hub_run / "p.mbox").write_text(self.owner_git("format-patch", "--stdout", "base..big").stdout)
        self.race("am", lambda: self.fresh(), lambda n: self.code("am", ".hub-run/p.mbox"))
        self.race("rm", lambda: self.fresh(at=self.big), lambda n: self.code("rm", "-r", "-q", "d"), moves=False)
        self.race("mv", lambda: self.fresh(at=self.big), lambda n: self.code("mv", "d", "e"), moves=False)


@unittest.skipUnless(FENCED, "needs Seatbelt with git-dirs-fenced (the broker refuses elsewhere)")
class Repos(Race):
    def test_pull_clone_and_worktrees(self):
        src = self.hub_run / "src"
        subprocess.run(["git", "clone", "-q", "-b", "big", str(self.ws), str(src)], capture_output=True,
                       env=__import__("test_git_broker").plain_env(self.home, self.owner_cfg), check=True)
        self.race("pull", lambda: self.fresh(), lambda n: self.code("pull", "--ff-only", "./.hub-run/src", "big"),
                  moves=self.big)
        clones = lambda n: self.hub_run / f"c{n}"  # noqa: E731
        self._hint = 0
        self.race("clone", lambda: None, lambda n: self.code("clone", "-q", "./.hub-run/src", f".hub-run/c{n}"),
                  moves=False, where=lambda: self.hub_run / f"c{self._round_hint()}",
                  gitdirs=[lambda n: clones(n) / ".git"])
        self.fresh()
        self._hint = 0
        self.race("worktree add", lambda: None,
                  lambda n: self.code("worktree", "add", "-q", "-b", f"w{n}", f".hub-run/w{n}", "big"),
                  moves=False, where=lambda: self.hub_run / f"w{self._round_hint()}")

        def with_worktree():
            self.wt_n = getattr(self, "wt_n", 100) + 1
            self.owner_git("worktree", "add", "-q", "-b", f"r{self.wt_n}", str(self.hub_run / f"r{self.wt_n}"), "big")
        self.race("worktree remove", with_worktree,
                  lambda n: self.code("worktree", "remove", "--force", f".hub-run/r{self.wt_n}"),
                  moves=False, where=lambda: self.hub_run / f"r{self.wt_n}")

    def _round_hint(self) -> int:
        """The round the attacker is started for (race() starts it before calling op(n))."""
        self._hint = getattr(self, "_hint", 0) + 1
        return self._hint


@unittest.skipUnless(FENCED, "needs Seatbelt with git-dirs-fenced (the broker refuses elsewhere)")
class Network(Race):
    """Slice d's network pull and clone: the registry's remote (an https server on 127.0.0.1 with a throwaway CA, in
    front of a bare repo holding big) fetched by the owner's git into the platform's repo, then materialised by the
    same protocol under the swap."""

    def setUp(self):
        super().setUp()
        from test_git_network import Server, make_tls
        web = self.tmp / "web"
        web.mkdir()
        self.owner_git("clone", "-q", "--bare", "-b", "big", str(self.ws), str(web / "pa.git"), cwd=self.tmp)
        tls = make_tls(self.tmp / "tls")
        server = Server(web, tls)
        self.addCleanup(server.close)
        with self.owner_cfg.open("a") as fh:
            fh.write(f"[http]\n\tsslCAInfo = {tls / 'ca.pem'}\n")
        self.origin = f"{server.base}/pa.git"
        self.docs["pa"]["paths"]["origin"] = self.origin
        self.owner_git("remote", "add", "origin", self.origin)

    def test_pull_and_clone_over_the_network_path(self):
        self.race("pull (network)", lambda: self.fresh(),
                  lambda n: self.code("pull", "--ff-only", "origin", "big"), moves=self.big)
        clones = lambda n: self.hub_run / f"n{n}"  # noqa: E731
        self._hint = 0
        self.race("clone (network)", lambda: None,
                  lambda n: self.code("clone", "-q", "-b", "big", self.origin, f".hub-run/n{n}"),
                  moves=False, where=lambda: self.hub_run / f"n{self._round_hint()}",
                  gitdirs=[lambda n: clones(n) / ".git"])

    def _round_hint(self) -> int:
        self._hint = getattr(self, "_hint", 0) + 1
        return self._hint


@unittest.skipUnless(FENCED, "needs Seatbelt with git-dirs-fenced (the broker refuses elsewhere)")
class Stops(Race):
    """The forms around a stop (r3 S-f: each gets the race): a conflicted merge, --squash, --abort, stash apply, and
    --continue / --skip / --abort of rebase, cherry-pick and revert. The stops are made by the owner's git where the
    broker isn't what is measured."""

    def setUp(self):
        super().setUp()
        self.bigc = self.commit_on("bigc", {"d/keep": "big\n"}, "bigc", base=self.big)
        files = {f"d/{MARK}{i:04}": f"{i}\n" for i in range(FILES)}
        self.bigx = self.commit_on("bigx", {**files, "d/keep": "big\n"}, "bigx", base="base")
        self.bigx2 = self.commit_on("bigx2", {"d/keep": "later\n"}, "bigx2", base=self.bigx)
        self.sidec = self.commit_on("sidec", {"d/keep": "side\n"}, "sidec", base="base")
        self.commit_on("topic", {"d/keep": "topic\n"}, "c1", base="base")
        self.topic = self.commit_on("topic", {"t2": "2\n"}, "c2")

    def owner(self, *args):
        return subprocess.run(["git", *args], cwd=self.ws, capture_output=True, text=True,
                              env={**__import__("test_git_broker").plain_env(self.home, self.owner_cfg),
                                   "GIT_EDITOR": ":"})

    def resolved(self):
        (self.ws / "d" / "keep").write_text("resolved\n")
        self.owner("add", "d/keep")

    def test_merges_and_stash_apply(self):
        self.race("merge, conflicted", lambda: self.fresh(at=self.sidec), lambda n: self.code("merge", "bigc"),
                  moves=False)
        self.race("merge --squash", lambda: self.fresh(), lambda n: self.code("merge", "--squash", "big"), moves=False)

        def conflicted():
            self.fresh(at=self.sidec)
            self.owner("merge", "bigc")
            self.assertTrue((self.ws / ".git" / "MERGE_HEAD").exists())
        self.race("merge --abort", conflicted, lambda n: self.code("merge", "--abort"), moves=False, stops=True)
        self.fresh()
        self.owner_git("checkout", "-q", "big", "--", "d")
        stash = self.owner_git("stash", "create").stdout.strip()

        def with_stash():
            self.fresh()
            self.owner_git("stash", "clear")
            self.owner_git("stash", "store", "-q", stash)
        self.race("stash apply", with_stash, lambda n: self.code("stash", "apply"), moves=False)

    def test_rebase_stops(self):
        def stopped():
            self.fresh("topic", at=self.topic)
            self.owner("rebase", "bigc")
            self.assertTrue((self.ws / ".git" / "rebase-merge").is_dir())
            self.assertTrue((self.ws / "d" / f"{MARK}0000").exists())

        def stopped_resolved():
            stopped()
            self.resolved()
        self.race("rebase --abort", stopped, lambda n: self.code("rebase", "--abort"), moves=True, stops=True)
        self.race("rebase --continue", stopped_resolved, lambda n: self.code("rebase", "--continue"), stops=True)
        self.race("rebase --skip", stopped, lambda n: self.code("rebase", "--skip"), stops=True)

    def test_pick_and_revert_stops(self):
        def picked():
            self.fresh(at=self.sidec)
            self.owner("cherry-pick", "bigx")
            self.assertTrue((self.ws / ".git" / "CHERRY_PICK_HEAD").exists())
            self.assertTrue((self.ws / "d" / f"{MARK}0000").exists())

        def picked_resolved():
            picked()
            self.resolved()
        self.race("cherry-pick --abort", picked, lambda n: self.code("cherry-pick", "--abort"), moves=False, stops=True)
        self.race("cherry-pick --skip", picked, lambda n: self.code("cherry-pick", "--skip"), moves=False, stops=True)
        self.race("cherry-pick --continue", picked_resolved, lambda n: self.code("cherry-pick", "--continue"), stops=True)

        def reverted():
            self.fresh(at=self.bigx2)
            self.owner("revert", "--no-edit", "bigx")
            self.assertTrue((self.ws / ".git" / "REVERT_HEAD").exists())

        def reverted_resolved():
            reverted()
            self.resolved()
        self.race("revert --abort", reverted, lambda n: self.code("revert", "--abort"), moves=False, stops=True)
        self.race("revert --skip", reverted, lambda n: self.code("revert", "--skip"), moves=False, stops=True)
        self.race("revert --continue", reverted_resolved, lambda n: self.code("revert", "--continue"), stops=True)
