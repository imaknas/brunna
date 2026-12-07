"""The git broker's hooks, step 3 slice 1 (docs/design/git-broker.md, "Step 3 build list"): the forwarder built and
run under the exec guard, the platform's checks answered by the broker for a commit through the wrapper (gate strict,
commit_gate with the in-flight index's bytes, commits: conventional), B2 on the in-flight index, the commit put back
when its hook didn't run, scratch repos ungated, the slot given back while a check runs, the build reading nothing of
xcrun's. Throwaway projects only (the Fixture of tests/test_git_broker.py), under the real Seatbelt; skipped where the
sandbox doesn't fence git dirs.

    bin/run-tests   (or brunna test)
"""
import os
import pathlib
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from test_git_broker import FENCED, PY, WRAPPER, Fixture, plain_env  # noqa: E402

BIN = pathlib.Path(__file__).resolve().parents[1] / "bin"
sys.path.insert(0, str(BIN))
import git_allow  # noqa: E402
import git_broker  # noqa: E402
import git_hooks  # noqa: E402
import policy  # noqa: E402


def setUpModule():
    """No test here reads the machine's real Codex installs or process table (runtime_codex.installs asks the owner's
    shells; codex_processes reads ps): none found, none running, unless a test says otherwise."""
    import runtime_codex
    for name, value in (("installs", lambda projects=None: []), ("codex_processes", lambda found=None: [])):
        p = mock.patch.object(runtime_codex, name, value)
        p.start()
        unittest.addModuleCleanup(p.stop)


REAL_SANDBOXED = git_hooks.Gate.sandboxed

# stands in for the test runner: the tree of the index bytes on its stdin (written into a throwaway object folder, as
# the runner's export does), recorded; its verdict from a file
FAKE_RUNNER = textwrap.dedent("""\
    import os, subprocess, sys, tempfile
    d = tempfile.mkdtemp(dir=os.environ["FAKE_TMP"])
    open(os.path.join(d, "index"), "wb").write(sys.stdin.buffer.read())
    os.mkdir(os.path.join(d, "objects"))
    alt = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-path", "objects"], capture_output=True,
                         text=True, check=True).stdout.strip()
    tree = subprocess.run(["git", "write-tree"], capture_output=True, text=True, check=True,
                          env={**os.environ, "GIT_INDEX_FILE": os.path.join(d, "index"),
                               "GIT_OBJECT_DIRECTORY": os.path.join(d, "objects"),
                               "GIT_ALTERNATE_OBJECT_DIRECTORIES": alt}).stdout.strip()
    open(os.environ["FAKE_SEEN"], "a").write(" ".join(sys.argv[1:]) + " " + tree + "\\n")
    if os.environ.get("FAKE_PID"):
        open(os.environ["FAKE_PID"], "w").write(str(os.getpid()))
    if os.environ.get("FAKE_SLEEP"):
        import time
        time.sleep(float(os.environ["FAKE_SLEEP"]))
    if os.environ.get("FAKE_CALL"):
        r = subprocess.run(os.environ["FAKE_CALL"].split("|"), capture_output=True, text=True)
        open(os.environ["FAKE_SEEN"], "a").write("call " + str(r.returncode) + " " + r.stderr.strip() + "\\n")
    print("the fake tiers ran")
    sys.exit(int(open(os.environ["FAKE_VERDICT"]).read()))
""")


class HooksBase(Fixture):
    """The fake runner in place of the test runner (its verdict from a file); no tests of its own."""

    def setUp(self):
        super().setUp()
        self.made()
        self.fake = self.tmp / "fake-runner.py"
        self.fake.write_text(FAKE_RUNNER)
        self.seen, self.verdict = self.tmp / "seen", self.tmp / "verdict"
        self.verdict.write_text("0")
        (self.tmp / "fake-tmp").mkdir()
        p = mock.patch.object(git_hooks.Gate, "runner_argv", lambda g, moment: [PY, str(self.fake), "--project",
                                                                                g.ctx["project"], "--when", moment])
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.dict(os.environ, {"FAKE_SEEN": str(self.seen), "FAKE_VERDICT": str(self.verdict),
                                         "FAKE_TMP": str(self.tmp / "fake-tmp")})
        p.start()
        self.addCleanup(p.stop)

    def ran(self) -> list[str]:
        return self.seen.read_text().splitlines() if self.seen.exists() else []

    def staged_tree(self) -> str:
        return self.owner_git("write-tree").stdout.strip()


@unittest.skipUnless(FENCED, "needs Seatbelt with git-dirs-fenced")
class Hooks(HooksBase):
    def test_commit_gate_runs_on_the_in_flight_index_and_its_verdict_decides(self):
        self.docs["pa"]["commit_gate"] = True
        self.owner_git("checkout", "-q", "-b", "work")
        (self.ws / "g").write_text("1\n")
        (self.ws / "h").write_text("1\n")
        self.owner_git("add", "g", "h")
        before = self.head()
        # plain: what is staged
        want = self.staged_tree()
        self.verdict.write_text("1")
        r = self.wrapped("commit", "-q", "-m", "plain")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("the fake tiers ran", r.stderr.decode())
        self.assertEqual(self.head(), before, "refused: nothing committed")
        self.assertEqual(self.ran()[-1], f"--project pa --when commit {want}")
        self.verdict.write_text("0")
        r = self.wrapped("commit", "-q", "-m", "plain")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.owner_git("rev-parse", "HEAD^{tree}").stdout.strip(), want)
        # -a: the index git writes for it (index.lock), not the repo's index
        (self.ws / "g").write_text("2\n")
        r = self.wrapped("commit", "-q", "-a", "-m", "all")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.ran()[-1].split()[-1], self.owner_git("rev-parse", "HEAD^{tree}").stdout.strip())
        # a pathspec commit: next-index-<pid>.lock
        (self.ws / "g").write_text("3\n")
        (self.ws / "h").write_text("3\n")
        r = self.wrapped("commit", "-q", "-m", "only g", "--", "g")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.ran()[-1].split()[-1], self.owner_git("rev-parse", "HEAD^{tree}").stdout.strip())
        self.assertEqual(self.owner_git("show", "HEAD:h").stdout, "1\n")
        # on main, the merge tiers
        self.owner_git("checkout", "-q", "--", "h")
        self.owner_git("checkout", "-q", "main")
        r = self.wrapped("commit", "-q", "--allow-empty", "-m", "on main")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("--when merge", self.ran()[-1])

    def test_a_linked_worktree_is_gated_too(self):
        self.docs["pa"]["commit_gate"] = True
        r = self.wrapped("worktree", "add", "-q", "-b", "side", "wt")
        self.assertEqual(r.returncode, 0, r.stderr)
        (self.ws / "wt" / "k").write_text("k\n")
        r = self.wrapped("add", "k", cwd=self.ws / "wt")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.verdict.write_text("1")
        r = self.wrapped("commit", "-q", "-m", "k", cwd=self.ws / "wt")
        self.assertNotEqual(r.returncode, 0)
        self.verdict.write_text("0")
        r = self.wrapped("commit", "-q", "-m", "k", cwd=self.ws / "wt")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self.ran()), 2)

    def test_gate_strict_refuses_main_whatever_the_request_says(self):
        self.docs["pa"]["gate"] = "strict"
        before = self.head()
        code, _out, err = self.client(["commit", "--allow-empty", "-q", "-m", "x"], env={"MERGE_GATE": "1"})
        self.assertEqual(code, 1, err)
        self.assertIn("no direct commits to main", err)
        self.assertEqual(self.head(), before)
        self.owner_git("checkout", "-q", "-b", "work")
        r = self.wrapped("commit", "--allow-empty", "-q", "-m", "x")
        self.assertEqual(r.returncode, 0, r.stderr)   # control: another branch commits

    def test_commit_titles_under_conventional(self):
        self.docs["pa"]["commits"] = "conventional"
        before = self.head()
        r = self.wrapped("commit", "--allow-empty", "-q", "-m", "no type here")
        self.assertEqual(r.returncode, 1)
        self.assertIn("commit title", r.stderr.decode())
        self.assertEqual(self.head(), before)
        r = self.wrapped("commit", "--allow-empty", "-q", "-m", "feat: a title")
        self.assertEqual(r.returncode, 0, r.stderr)
        del self.docs["pa"]["commits"]
        r = self.wrapped("commit", "--allow-empty", "-q", "-m", "no type here")
        self.assertEqual(r.returncode, 0, r.stderr)   # control: without the field, any title

    def test_b2_and_gitlinks_on_the_index_commit_a_writes(self):
        (self.ws / "sub").write_text("a file\n")
        self.owner_git("add", "sub")
        self.owner_git("commit", "-q", "-m", "sub")
        before = self.head()
        # the tracked file becomes a nested repo: commit -a records it as a gitlink (the review measured it)
        (self.ws / "sub").unlink()
        self.owner_git("init", "-q", str(self.ws / "sub"))
        self.owner_git("commit", "-q", "--allow-empty", "-m", "inner", cwd=self.ws / "sub")
        r = self.wrapped("commit", "-q", "-a", "-m", "all")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("submodule", r.stderr.decode())
        self.assertEqual(self.head(), before)
        # --no-verify skips the hooks (as today), and the commit is put back after it
        r = self.wrapped("commit", "-q", "-a", "--no-verify", "-m", "all")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("taken back", r.stderr.decode())
        self.assertEqual(self.head(), before)
        # control: the owner's own git commits the gitlink
        self.assertEqual(self.owner_git("commit", "-q", "-a", "-m", "all", check=False).returncode, 0)
        self.assertIn("160000", self.owner_git("ls-tree", "HEAD", "sub").stdout)

    def test_a_commit_whose_hook_didnt_run_is_put_back(self):
        before = self.head()
        real = git_broker.Broker.hardened
        with mock.patch.object(git_broker.Broker, "hardened", lambda b, hooks=False, ctx=None, land=None: real(b, False, ctx, land)):
            r = self.wrapped("commit", "--allow-empty", "-q", "-m", "x")
        self.assertEqual(r.returncode, 1)
        self.assertIn("hooks didn't run", r.stderr.decode())
        self.assertEqual(self.head(), before)
        r = self.wrapped("commit", "--allow-empty", "-q", "-m", "x")
        self.assertEqual(r.returncode, 0, r.stderr)   # control: with them, it is made
        self.assertNotEqual(self.head(), before)

    def test_a_detached_head_is_put_back_too(self):
        self.owner_git("checkout", "-q", "--detach")
        before = self.head()
        real = git_broker.Broker.hardened
        with mock.patch.object(git_broker.Broker, "hardened", lambda b, hooks=False, ctx=None, land=None: real(b, False, ctx, land)):
            r = self.wrapped("commit", "--allow-empty", "-q", "-m", "x")
        self.assertEqual(r.returncode, 1)
        self.assertIn("taken back", r.stderr.decode())
        self.assertEqual(self.head(), before)
        self.assertNotEqual(self.owner_git("symbolic-ref", "-q", "HEAD", check=False).returncode, 0, "still detached")

    def test_commit_msg_must_have_run_under_conventional(self):
        self.docs["pa"]["commits"] = "conventional"
        before = self.head()
        hooks = self.broker.etc / "hooks"
        (hooks / "commit-msg").rename(hooks / "commit-msg.away")   # git skips it: as if the guard refused it (M2)
        self.addCleanup(lambda: (hooks / "commit-msg.away").rename(hooks / "commit-msg"))
        r = self.wrapped("commit", "--allow-empty", "-q", "-m", "no type here")
        self.assertEqual(r.returncode, 1)
        self.assertIn("hooks didn't run", r.stderr.decode())
        self.assertEqual(self.head(), before)

    def test_the_calls_timeout_waits_for_the_gate(self):
        self.settings["timeout_s"] = 2
        self.docs["pa"]["commit_gate"] = True
        self.owner_git("checkout", "-q", "-b", "work")
        with mock.patch.dict(os.environ, {"FAKE_SLEEP": "4"}):
            r = self.wrapped("commit", "--allow-empty", "-q", "-m", "slow", timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_a_caller_gone_stops_the_gate(self):
        self.docs["pa"]["commit_gate"] = True
        self.owner_git("checkout", "-q", "-b", "work")
        pidfile = self.tmp / "runner.pid"
        with mock.patch.dict(os.environ, {"FAKE_SLEEP": "120", "FAKE_PID": str(pidfile)}):
            p = subprocess.Popen(["/usr/bin/sandbox-exec", "-p", self.service_profile(), str(WRAPPER), "commit",
                                  "--allow-empty", "-q", "-m", "x"], cwd=str(self.ws), env=self.project_env(),
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            for _i in range(200):
                if pidfile.exists() and pidfile.read_text():
                    break
                __import__("time").sleep(0.1)
            pid = int(pidfile.read_text())
            p.kill()
            p.wait()
            for _i in range(300):
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    break
                __import__("time").sleep(0.1)
            else:
                os.kill(pid, 9)
                self.fail("the gate's runner outlived its caller")

    def test_a_scratch_repo_runs_no_hook(self):
        self.docs["pa"]["gate"] = "strict"
        self.docs["pa"]["commit_gate"] = True
        scratch = self.broker.make_repo("pa", self.ws / "scratch")
        r = self.wrapped("commit", "--allow-empty", "-q", "-m", "x", cwd=scratch)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.ran(), [])

    def test_the_slot_is_given_back_while_the_gate_runs(self):
        """concurrency 1: the gate's tests call the broker themselves (hash-object -w, a P1 call) and get through."""
        self.settings["concurrency"] = 1
        self.settings["queue"] = 1
        self.docs["pa"]["commit_gate"] = True
        self.owner_git("checkout", "-q", "-b", "work")
        call = "|".join([str(WRAPPER), "hash-object", "-w", str(self.ws / "f")])
        env = {"FAKE_CALL": call, git_broker_socket(): self.sock("pa"), "PATH": "/usr/bin:/bin"}
        with mock.patch.dict(os.environ, env):
            r = self.wrapped("commit", "--allow-empty", "-q", "-m", "x", timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("call 0", self.ran()[-1])


def git_broker_socket() -> str:
    import names
    return names.env_names("GIT_SOCKET")[1]


class ProjectHooksBase(HooksBase):
    """Step 3 slice 2: the project's own hooks folder (registry git_hooks), each hook run by bin/project-hook.py inside
    the project's own service profile (the real Seatbelt; sandboxed-run's wrapping is what Gate.sandboxed does live,
    tested apart below)."""

    def setUp(self):
        super().setUp()
        self.docs["pa"]["git_hooks"] = "hooks"
        (self.ws / "hooks").mkdir()
        self.out = self.t / "out"
        self.out.mkdir()
        p = mock.patch.object(git_hooks.Gate, "sandboxed", lambda g, argv: (
            ["/usr/bin/sandbox-exec", "-p", self.service_profile("pa"), *argv],
            self.project_env("pa", extra={"OUT": str(self.out)})))
        p.start()
        self.addCleanup(p.stop)
        self.owner_git("checkout", "-q", "-b", "work")

    def hook(self, name: str, body: str, mode: int = 0o755) -> None:
        f = self.ws / "hooks" / name
        f.write_text("#!/bin/sh\n" + textwrap.dedent(body))
        f.chmod(mode)

    def out_of(self, name: str) -> str:
        f = self.out / name
        return f.read_text() if f.exists() else ""


@unittest.skipUnless(FENCED, "needs Seatbelt with git-dirs-fenced")
class ProjectHooks(ProjectHooksBase):
    def test_pre_commit_decides_and_sees_the_in_flight_index(self):
        self.hook("pre-commit", """\
            git diff --cached --name-only > "$OUT/staged.$$"
            cat "$OUT/staged.$$" >> "$OUT/staged"; echo -- >> "$OUT/staged"
            echo "$TMPDIR $GIT_INDEX_FILE" > "$OUT/where"
            exit "$(cat "$OUT/verdict")"
            """)
        (self.out / "verdict").write_text("1")
        (self.ws / "g").write_text("1\n")
        self.owner_git("add", "g")
        before = self.head()
        r = self.wrapped("commit", "-q", "-m", "plain")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("pre-commit hook refused the commit", r.stderr.decode())
        self.assertEqual(self.head(), before)
        (self.out / "verdict").write_text("0")
        r = self.wrapped("commit", "-q", "-m", "plain")
        self.assertEqual(r.returncode, 0, r.stderr)
        # -a and a pathspec commit: the hook's index is the one git writes the commit from
        (self.ws / "f").write_text("changed\n")
        r = self.wrapped("commit", "-q", "-a", "-m", "all")
        self.assertEqual(r.returncode, 0, r.stderr)
        (self.ws / "g").write_text("2\n")
        (self.ws / "f").write_text("again\n")
        r = self.wrapped("commit", "-q", "-m", "only g", "--", "g")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.out_of("staged").split("--\n"), ["g\n", "g\n", "f\n", "g\n", ""])
        # its TMPDIR is in the project's own folder, never the temp area every sandboxed project shares; its index is
        # git's own in-flight one (step 3 slice 3), read in place
        tmpdir, index = self.out_of("where").split()
        hooks_dir = str(self.ws / ".brunna" / "hook")
        self.assertTrue(tmpdir.startswith(hooks_dir + "/"), tmpdir)
        self.assertRegex(index, "^" + str(self.ws / ".git") + r"/next-index-[0-9]+\.lock$")
        self.assertEqual(list((self.ws / ".brunna" / "hook").iterdir()), [], "each run's folder is removed")

    def test_message_hooks_edit_the_message_and_the_title_is_checked_after(self):
        self.hook("prepare-commit-msg", """\
            echo "$# $2 $3" >> "$OUT/prepare"
            printf 'prepared: ' | cat - "$1" > "$TMPDIR/m" && cat "$TMPDIR/m" > "$1"
            git diff --cached --name-only >> "$OUT/prepare-index"
            """)
        self.hook("commit-msg", """\
            printf '\\nTrailer: yes\\n' >> "$1"
            """)
        (self.ws / "f").write_text("y\n")
        r = self.wrapped("commit", "-q", "-a", "-m", "msg")
        self.assertEqual(r.returncode, 0, r.stderr)
        body = self.owner_git("log", "-1", "--format=%B").stdout
        self.assertTrue(body.startswith("prepared: msg"), body)
        self.assertIn("Trailer: yes", body)
        self.assertEqual(self.out_of("prepare-index"), "f\n", "the message hooks get the in-flight index too")
        r = self.wrapped("commit", "-q", "--amend", "-C", "HEAD")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.out_of("prepare").splitlines(), ["2 message ", "3 commit HEAD"])
        # under commits: conventional the title is checked as the project's hook left it
        self.docs["pa"]["commits"] = "conventional"
        self.hook("prepare-commit-msg", "")
        self.hook("commit-msg", """\
            printf 'not conventional\\n' > "$1"
            """)
        before = self.head()
        r = self.wrapped("commit", "-q", "--allow-empty", "-m", "feat: fine")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.head(), before)
        self.hook("commit-msg", "true\n")
        r = self.wrapped("commit", "-q", "--allow-empty", "-m", "feat: fine")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_no_verify_runs_prepare_and_post_but_not_pre_commit(self):
        for name in ("pre-commit", "prepare-commit-msg", "commit-msg", "post-commit"):
            self.hook(name, f'echo {name} >> "$OUT/ran"\n')
        r = self.wrapped("commit", "-q", "--no-verify", "--allow-empty", "-m", "x")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.out_of("ran").split(), ["prepare-commit-msg", "post-commit"])
        r = self.wrapped("commit", "-q", "--allow-empty", "-m", "y")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.out_of("ran").split()[2:], ["pre-commit", "prepare-commit-msg", "commit-msg",
                                                          "post-commit"])

    def test_post_commit_can_fail_and_leave_a_child_without_holding_the_commit(self):
        self.hook("post-commit", """\
            echo "post said this" >&2
            sleep 120 &
            exit 3
            """)
        import time
        t = time.monotonic()
        r = self.wrapped("commit", "-q", "--allow-empty", "-m", "x")
        self.assertLess(time.monotonic() - t, 30, "a child the hook left running doesn't hold the commit")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("post said this", r.stderr.decode())
        self.assertEqual(self.owner_git("log", "-1", "--format=%s").stdout.strip(), "x")

    def test_missing_or_not_executable_hooks_pass_as_in_git(self):
        self.hook("pre-commit", "exit 1\n", mode=0o644)
        r = self.wrapped("commit", "-q", "--allow-empty", "-m", "x")
        self.assertEqual(r.returncode, 0, r.stderr)
        (self.ws / "hooks" / "pre-commit").unlink()
        r = self.wrapped("commit", "-q", "--allow-empty", "-m", "y")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.docs["pa"].pop("git_hooks")
        self.hook("pre-commit", "exit 1\n")
        r = self.wrapped("commit", "-q", "--allow-empty", "-m", "z")
        self.assertEqual(r.returncode, 0, "without git_hooks the folder isn't run")

    def test_the_hook_writes_no_git_dir_and_changes_nothing_while_the_commit_runs(self):
        self.hook("pre-commit", """\
            ( echo x > .git/evil ) 2>/dev/null; echo "gitdir $?" >> "$OUT/r"
            echo x > "$TMPDIR/ok"; echo "tmp $?" >> "$OUT/r"
            env -u GIT_INDEX_FILE git add g 2>>"$OUT/err"; echo "add $?" >> "$OUT/r"
            git symbolic-ref HEAD refs/heads/main 2>>"$OUT/err"; echo "symref $?" >> "$OUT/r"
            git commit -q --allow-empty -m nested 2>>"$OUT/err"; echo "commit $?" >> "$OUT/r"
            """)
        self.hook("post-commit", """\
            git switch -q main 2>>"$OUT/err"; echo "switch $?" >> "$OUT/r"
            """)
        (self.ws / "g").write_text("g\n")
        r = self.wrapped("commit", "-q", "--allow-empty", "-m", "x")
        self.assertEqual(r.returncode, 0, r.stderr)
        got = dict(line.split() for line in self.out_of("r").splitlines())
        self.assertEqual(got["tmp"], "0")
        for k in ("gitdir", "add", "symref", "commit", "switch"):
            self.assertNotEqual(got[k], "0", k)
        self.assertIn("a commit is under way in this worktree", self.out_of("err"))
        self.assertFalse((self.ws / ".git" / "evil").exists())
        self.assertEqual(self.owner_git("ls-tree", "--name-only", "HEAD").stdout.split(), [".gitignore", "f"])
        self.assertEqual(self.owner_git("symbolic-ref", "HEAD").stdout.strip(), "refs/heads/work")
        # the control: the same calls once the commit has ended go through
        for name in ("pre-commit", "post-commit"):
            (self.ws / "hooks" / name).unlink()
        self.assertEqual(self.wrapped("add", "g").returncode, 0)
        self.assertEqual(self.wrapped("switch", "-q", "main").returncode, 0)

    def test_a_sandbox_that_doesnt_start_refuses_the_commit(self):
        self.hook("pre-commit", "exit 0\n")
        with mock.patch.object(git_hooks.Gate, "sandboxed", lambda g, argv: (["/usr/bin/false"], {})):
            before = self.head()
            r = self.wrapped("commit", "-q", "--allow-empty", "-m", "x")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("couldn't be run in its sandbox", r.stderr.decode())
        self.assertEqual(self.head(), before)


@unittest.skipUnless(FENCED, "needs Seatbelt with git-dirs-fenced")
class ProjectHooksReview(ProjectHooksBase):
    """The code review's findings on the project's hooks (git-broker.md, "Slice 2 as built")."""

    def test_a_call_that_passed_the_early_check_is_still_refused_once_it_runs(self):
        """1: a call accepted before the commit began (waiting for its stdin or its slot) is checked again as it
        starts, under the same lock as the commit's hold."""
        self.hook("pre-commit", """\
            env -u GIT_INDEX_FILE git add g 2>>"$OUT/err"; echo "add $?" >> "$OUT/r"
            """)
        (self.ws / "g").write_text("g\n")
        with mock.patch.object(git_broker.Broker, "in_commit", lambda b, gd: False):
            r = self.wrapped("commit", "-q", "--allow-empty", "-m", "x")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotEqual(self.out_of("r").split(), ["add", "0"])
        self.assertIn("a commit is under way in this worktree", self.out_of("err"))
        self.assertEqual(self.owner_git("ls-tree", "--name-only", "HEAD").stdout.split(), [".gitignore", "f"])

    def test_the_hold_and_the_count_exclude_each_other(self):
        gd = self.ws / ".git"
        call = mock.Mock(op="add", sub="add", index_file=None)
        with self.broker.holding(gd):
            with self.assertRaises(git_broker.Answer):
                with self.broker.writing({"git_dir": gd}, call):
                    pass
        with self.broker.writing({"git_dir": gd}, call):
            with self.assertRaises(git_broker.Answer) as cm:
                with self.broker.holding(gd):
                    pass
            self.assertIn("another git call", str(cm.exception))
        with self.broker.holding(gd):   # the control: both released
            pass
        self.assertEqual((self.broker.writers, self.broker.committing), ({}, set()))

    def test_a_hook_past_its_limit_is_stopped_with_its_copies(self):
        """2: the launcher stops its hook when the broker stops it."""
        self.hook("pre-commit", """\
            echo $$ > "$OUT/pid"
            sleep 300
            """)
        before = self.head()
        with mock.patch.object(git_hooks, "GATE_TIMEOUT", 4), mock.patch.object(git_hooks, "GATE_GRACE", 5):
            r = self.wrapped("commit", "-q", "--allow-empty", "-m", "x")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.head(), before)
        pid = int(self.out_of("pid"))
        import time
        for _i in range(50):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.1)
        else:
            self.fail("the hook is still running")
        self.assertEqual(list((self.ws / ".brunna" / "hook").iterdir()), [])

    def test_a_post_commit_that_moves_the_branch_from_another_worktree_hides_nothing(self):
        """3: the commit checked is the one git made, as post-commit saw it, not whatever the branch names after."""
        r = self.wrapped("worktree", "add", "-q", "-b", "side", "wt")
        self.assertEqual(r.returncode, 0, r.stderr)
        (self.ws / "sub").write_text("a file\n")
        self.owner_git("add", "sub")
        self.owner_git("commit", "-q", "-m", "sub")
        before = self.head()
        other = self.owner_git("commit-tree", "HEAD^{tree}", "-m", "elsewhere").stdout.strip()
        (self.ws / "sub").unlink()
        self.owner_git("init", "-q", str(self.ws / "sub"))
        self.owner_git("commit", "-q", "--allow-empty", "-m", "inner", cwd=self.ws / "sub")
        self.hook("post-commit", f"""\
            env -u GIT_INDEX_FILE git -C "{self.ws / 'wt'}" update-ref refs/heads/work {other} 2>>"$OUT/err"
            echo "moved $?" >> "$OUT/r"
            """)
        r = self.wrapped("commit", "-q", "-a", "--no-verify", "-m", "all")
        # the broker already refuses to move a branch checked out elsewhere; and the commit checked is git's own
        self.assertNotEqual(self.out_of("r").split(), ["moved", "0"])
        self.assertIn("checked out in a worktree", self.out_of("err"))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("submodule", r.stderr.decode())
        self.assertEqual(self.head(), before)
        # the control: the same move from the other worktree once the branch isn't checked out there
        self.owner_git("checkout", "-q", "--detach")
        r = self.wrapped("update-ref", "refs/heads/work", other, cwd=self.ws / "wt")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_the_live_wrapping_refusing_refuses_the_commit(self):
        """The live seam (isolation.wrap → sandboxed-run): this throwaway project isn't in the machine's registry, so
        sandboxed-run refuses it; that is a hook that couldn't be run, never a pass."""
        self.hook("pre-commit", "exit 0\n")
        before = self.head()
        with mock.patch.object(git_hooks.Gate, "sandboxed", REAL_SANDBOXED):
            r = self.wrapped("commit", "-q", "--allow-empty", "-m", "x")
        self.assertNotEqual(r.returncode, 0)
        err = r.stderr.decode()
        self.assertIn("couldn't be run in its sandbox", err)
        self.assertIn("sandboxed-run", err)
        self.assertEqual(self.head(), before)

    def test_a_fifo_left_for_the_message_doesnt_hold_the_commit(self):
        self.hook("commit-msg", """\
            rm "$1"; mkfifo "$1"
            """)
        import time
        t = time.monotonic()
        before = self.head()
        r = self.wrapped("commit", "-q", "--allow-empty", "-m", "x")
        self.assertLess(time.monotonic() - t, 30)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.head(), before)


# lint-staged 16's writes in a pre-commit hook, as M6 recorded them (git-broker.md step 3 slice 3), with
# --no-hide-partially-staged (its patch inside the git dir is refused): its backup stash, the fixer, its add (and a
# pathspec commit's second add, into the real index's lock), the backup dropped
LINT_STAGED = r"""
G="git -c submodule.recurse=false"
top=$($G rev-parse --show-toplevel)
$G diff --diff-filter=ACMR --staged --raw -z > /dev/null || exit 9
files=$($G diff --diff-filter=ACMR --staged --name-only | grep '\.js$')
h=$($G stash create) || exit 10
[ -z "$h" ] || $G stash store --quiet --message "lint-staged automatic backup" "$h" || exit 11
for f in $files; do sed -e 's/  */ /g' "$f" > "$TMPDIR/x" && cat "$TMPDIR/x" > "$f"; done
abs=""; for f in $files; do abs="$abs $top/$f"; done
[ -z "$abs" ] || $G add -- $abs || exit 12
case "$GIT_INDEX_FILE" in */next-index-*.lock)
  [ -z "$abs" ] || GIT_INDEX_FILE="$(dirname "$GIT_INDEX_FILE")/index.lock" $G add -- $abs || exit 13;;
esac
$G diff --diff-filter=ACMR --staged --name-only -z > /dev/null || exit 14
[ -z "$h" ] || $G stash drop --quiet 0 || exit 15
"""

# pre-commit 4.7's staged-files-only dance (M6): its tree, its patch of the unstaged changes, checkout -- ., the
# checks, the patch applied back
PRE_COMMIT = r"""
tree=$(git write-tree) || exit 20
git diff-index --ignore-submodules --binary --exit-code --no-color --no-ext-diff "$tree" -- > "$TMPDIR/patch"
if [ $? = 1 ]; then
  git -c submodule.recurse=0 checkout -- . || exit 21
  grep -q unstaged a.js && exit 22   # the checks see only what is staged
  git apply --whitespace=nowarn "$TMPDIR/patch" || exit 23
fi
"""


@unittest.skipUnless(FENCED, "needs Seatbelt with git-dirs-fenced")
class HookTools(ProjectHooksBase):
    """Step 3 slice 3: the writes hook tools make to the in-flight index, served in pre-commit's window."""

    def spaced(self, *names):
        for n in names:
            (self.ws / n).write_text(f"{n[0]}  =  1\n")

    def test_lint_staged_fixes_reach_the_commit_in_every_form(self):
        self.docs["pa"]["commit_gate"] = True
        self.hook("pre-commit", LINT_STAGED)
        self.spaced("a.js", "b.js")
        self.owner_git("add", "a.js", "b.js")
        r = self.wrapped("commit", "-q", "-m", "plain")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.owner_git("show", "HEAD:a.js").stdout, "a = 1\n")
        # the platform's checks read what the window left: the commit gate's tree is the commit's
        self.assertEqual(self.ran()[-1].split()[-1], self.owner_git("rev-parse", "HEAD^{tree}").stdout.strip())
        self.assertEqual(self.owner_git("stash", "list").stdout, "", "the backup is dropped")
        # -a
        self.spaced("a.js")
        r = self.wrapped("commit", "-q", "-a", "-m", "all")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.owner_git("show", "HEAD:a.js").stdout, "a = 1\n")
        # a pathspec commit: the commit and the real index both get the fix (lint-staged's second add)
        self.spaced("a.js", "b.js")
        self.owner_git("add", "b.js")
        r = self.wrapped("commit", "-q", "-m", "path", "--", "a.js")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.owner_git("show", "HEAD:a.js").stdout, "a = 1\n")
        self.assertEqual(self.owner_git("show", ":a.js").stdout, "a = 1\n")
        self.assertEqual(self.owner_git("show", ":b.js").stdout, "b  =  1\n", "b stays staged as it was")
        # a linked worktree's window
        r = self.wrapped("worktree", "add", "-q", "-b", "side", "wt")
        self.assertEqual(r.returncode, 0, r.stderr)
        (self.ws / "wt" / "hooks").mkdir()
        (self.ws / "wt" / "hooks" / "pre-commit").write_text("#!/bin/sh\n" + LINT_STAGED)
        (self.ws / "wt" / "hooks" / "pre-commit").chmod(0o755)
        (self.ws / "wt" / "c.js").write_text("c  =  1\n")
        self.assertEqual(self.wrapped("add", "c.js", cwd=self.ws / "wt").returncode, 0)
        r = self.wrapped("commit", "-q", "-m", "wt", cwd=self.ws / "wt")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.owner_git("show", "side:c.js").stdout, "c = 1\n")

    def test_pre_commit_frameworks_staged_files_only(self):
        self.hook("pre-commit", PRE_COMMIT)
        # a tracked control file the sandbox may not write: checkout -- . leaves it alone, since it didn't change
        (self.ws / ".claude").mkdir()
        (self.ws / ".claude" / "settings.json").write_text("{}\n")
        self.owner_git("add", "-f", ".claude/settings.json")
        self.owner_git("commit", "-q", "-m", "control")
        (self.ws / "a.js").write_text("staged\n")
        self.owner_git("add", "a.js")
        (self.ws / "a.js").write_text("staged\nunstaged\n")
        r = self.wrapped("commit", "-q", "-m", "x")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.owner_git("show", "HEAD:a.js").stdout, "staged\n")
        self.assertEqual((self.ws / "a.js").read_text(), "staged\nunstaged\n", "the unstaged part survives")

    def test_the_window_serves_only_its_forms(self):
        """Each refused form with a real target, refused by the window (its own message), not by a missing argument."""
        stash = self.owner_git("stash", "create").stdout.strip() or None
        self.assertIsNone(stash)   # nothing to stash yet: one is made below
        (self.ws / "f").write_text("stashed\n")
        stash = self.owner_git("stash", "create").stdout.strip()
        self.owner_git("stash", "store", "-m", "s", stash)
        self.owner_git("checkout", "-q", "--", "f")
        form = "isn't one of the writes a commit's pre-commit hook may make"
        cases = {"reset --hard HEAD~1": form, "reset --soft HEAD": form, "switch -q -c other": form,
                 "symbolic-ref HEAD refs/heads/main": form, "update-ref refs/heads/work HEAD~1": form,
                 "commit -q --allow-empty -m nested": form, "checkout HEAD -- f": form, "stash apply": form,
                 "branch other": form, "apply --index $TMPDIR/p": "can't be done here (--index", "checkout --force -- f": form,
                 "checkout -fq -- f": form}
        lines = "\n".join(f'git {c} 2>"$OUT/e.{i}"; echo "$? {i}" >> "$OUT/r"' for i, c in enumerate(cases))
        self.hook("pre-commit", f"""\
            git diff HEAD -- f > "$TMPDIR/p"; [ -s "$TMPDIR/p" ] || exit 30
            {lines}
            GIT_INDEX_FILE="$(dirname "$GIT_INDEX_FILE")/index" git add g 2>"$OUT/e.other"; echo "$? other" >> "$OUT/r"
            GIT_INDEX_FILE=.git/index.lock git add g 2>"$OUT/e.relative"; echo "$? relative" >> "$OUT/r"
            GIT_INDEX_FILE="$TMPDIR/own" git read-tree HEAD 2>"$OUT/e.temp"; echo "$? temp" >> "$OUT/r"
            """)
        self.hook("commit-msg", """\
            git add g 2>"$OUT/e.msg"; echo "$? msg" >> "$OUT/r"
            """)
        (self.ws / "g").write_text("g\n")
        (self.ws / "f").write_text("changed\n")
        before = self.head()
        r = self.wrapped("commit", "-q", "-a", "-m", "x")
        self.assertEqual(r.returncode, 0, r.stderr)
        got = dict(reversed(line.split(" ", 1)) for line in self.out_of("r").splitlines())
        for i, (c, why) in enumerate(cases.items()):
            with self.subTest(c):
                self.assertNotEqual(got[str(i)], "0")
                self.assertIn(why, self.out_of(f"e.{i}"))
        window = "only a commit's own pre-commit hook writes its in-flight index"
        self.assertIn(window, self.out_of("e.other"))
        self.assertIn(window, self.out_of("e.msg"))
        self.assertNotEqual(got["relative"], "0")   # in place: the fence
        self.assertEqual(got["temp"], "0", "a temp index outside every git dir still works in place")
        self.assertEqual(self.owner_git("rev-parse", "HEAD~1").stdout.strip(), before)
        self.assertEqual(self.owner_git("symbolic-ref", "HEAD").stdout.strip(), "refs/heads/work")
        self.assertEqual(self.owner_git("ls-tree", "--name-only", "HEAD").stdout.split(), [".gitignore", "f"])
        self.assertEqual((self.ws / "f").read_text(), "changed\n", "nothing was reset")
        self.assertEqual(self.owner_git("stash", "list").stdout.count("\n"), 1, "the stash wasn't applied or dropped")

    def test_another_worktrees_process_doesnt_get_the_window(self):
        r = self.wrapped("worktree", "add", "-q", "-b", "side", "wt")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.hook("pre-commit", f"""\
            cd "{self.ws / 'wt'}" && git add -- "{self.ws / 'g'}" 2>"$OUT/e"; echo "$?" > "$OUT/r"
            """)
        (self.ws / "g").write_text("g\n")
        r = self.wrapped("commit", "-q", "--allow-empty", "-m", "x")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotEqual(self.out_of("r").strip(), "0")
        self.assertIn("only a commit's own pre-commit hook writes its in-flight index", self.out_of("e"))
        self.assertEqual(self.owner_git("ls-tree", "--name-only", "HEAD").stdout.split(), [".gitignore", "f"])

    def test_lint_staged_revert_puts_index_and_worktree_back(self):
        """lint-staged's failure path (a task failed): reset --hard HEAD, then its backup stash applied with --index, then
        dropped; the commit is refused and both the staged and the unstaged parts are as they were."""
        self.hook("pre-commit", r"""
            G="git -c submodule.recurse=false"
            h=$($G stash create) && $G stash store --quiet --message "lint-staged automatic backup" "$h" || exit 10
            sed -e 's/  */ /g' a.js > "$TMPDIR/x" && cat "$TMPDIR/x" > a.js
            $G add -- "$PWD/a.js" || exit 11
            echo "a task failed" >&2
            $G reset --hard HEAD 2>>"$OUT/err" || exit 12
            $G stash apply --quiet --index "refs/stash@{0}" 2>>"$OUT/err" || exit 13
            $G stash drop --quiet "refs/stash@{0}" 2>>"$OUT/err" || exit 14
            exit 1
            """)
        for form in ("plain", "all", "path"):
            with self.subTest(form):
                (self.ws / "a.js").write_text("a  =  staged\n")
                self.owner_git("add", "a.js")
                (self.ws / "a.js").write_text("a  =  staged\nb  =  unstaged\n")
                (self.ws / "f").write_text("f  =  only in the worktree\n")
                before = self.head()
                args = {"plain": [], "all": ["-a"], "path": ["--", "a.js"]}[form]
                r = self.wrapped("commit", "-q", "-m", "x", *args)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("a task failed", r.stderr.decode())
                self.assertEqual(self.out_of("err"), "")
                self.assertEqual(self.head(), before)
                self.assertEqual(self.owner_git("show", ":a.js").stdout, "a  =  staged\n")
                self.assertEqual((self.ws / "a.js").read_text(), "a  =  staged\nb  =  unstaged\n")
                self.assertEqual((self.ws / "f").read_text(), "f  =  only in the worktree\n")
                self.assertEqual(self.owner_git("stash", "list").stdout, "")
                self.assertEqual(self.owner_git("diff", "--cached", "--name-only").stdout, "a.js\n",
                                 "f stays unstaged, a.js staged")
                self.owner_git("reset", "-q")

    def test_the_window_closes_and_drains(self):
        gd = self.ws / ".git"
        call = git_allow.classify(["add", "g"], {"GIT_INDEX_FILE": str(gd / "index.lock")})
        ctx = {"git_dir": gd}
        self.broker.open_window(gd, {"index.lock"})
        with self.broker.writing(ctx, call):
            self.assertFalse(self.broker.close_window(gd, 0.2), "a call still running: not drained")
        with self.assertRaises(git_broker.Answer):   # closed: a call that arrives after isn't admitted
            with self.broker.writing(ctx, call):
                pass
        self.assertTrue(self.broker.close_window(gd, 0.2))
        self.broker.open_window(gd, {"index.lock"})
        with self.assertRaises(git_broker.Answer):   # another name
            with self.broker.writing(ctx, git_allow.classify(["add", "g"], {"GIT_INDEX_FILE": str(gd / "index")})):
                pass
        self.assertTrue(self.broker.close_window(gd, 0.2))


class Sandboxed(unittest.TestCase):
    def test_the_hook_runs_through_sandboxed_run_with_nothing_of_the_brokers_environment(self):
        gate = git_hooks.Gate(mock.Mock(), None, {"project": "pa", "top": pathlib.Path("/w/top"), "git_dir": "/w/.git",
                                                  "doc": {}}, None)
        with mock.patch.dict(os.environ, {"BROKER_MARKER": "1", "GIT_DIR": "/x", "HOOK_FORWARDER_FDS": "3,4"}), \
                mock.patch("isolation.wrap", lambda project, cwd, argv: ["sandboxed-run", project, str(cwd), *argv]):
            argv, env = gate.sandboxed(["hook"])
        self.assertEqual(argv, ["sandboxed-run", "pa", "/w/top", "hook"])
        self.assertNotIn("BROKER_MARKER", env)
        self.assertFalse([k for k in env if k.startswith("GIT_") or k == "HOOK_FORWARDER_FDS"], env)


@unittest.skipUnless(FENCED, "needs Seatbelt with git-dirs-fenced")
class WriteBack(Fixture):
    def test_the_message_is_written_only_into_a_plain_file_of_the_git_dirs(self):
        self.made()
        gd = self.ws / ".git"
        st = os.stat(gd)
        ctx = {"project": "pa", "git_dir": gd, "common": gd, "top": self.ws, "doc": self.docs["pa"],
               "record": {"dev": st.st_dev, "ino": st.st_ino}}
        msg = gd / "COMMIT_EDITMSG"
        msg.write_text("old\n")
        self.broker.write_message(ctx, b"new\n")
        self.assertEqual(msg.read_text(), "new\n")
        victim = self.tmp / "victim"
        for kind in ("symlink", "hardlink", "fifo"):
            with self.subTest(kind):
                victim.write_text("owner's\n")
                msg.unlink()
                if kind == "symlink":
                    msg.symlink_to(victim)
                elif kind == "hardlink":
                    os.link(victim, msg)
                else:
                    os.mkfifo(msg)
                with self.assertRaises(OSError):
                    self.broker.write_message(ctx, b"evil\n")
                self.assertEqual(victim.read_text(), "owner's\n")
        msg.unlink()
        with self.assertRaises(FileNotFoundError):   # never created
            self.broker.write_message(ctx, b"x\n")
        self.assertFalse(msg.exists())


@unittest.skipUnless(FENCED, "needs Seatbelt with git-dirs-fenced")
class SelfCheck(Fixture):
    def test_a_forwarder_off_the_guard_stops_the_broker(self):
        self.broker.git_paths = [p for p in self.broker.git_paths if p not in self.broker.hook_paths]
        with self.assertRaises(git_broker.Answer) as cm:
            self.broker.self_check()
        # the control is in the message: git skipped the hook and committed (M2)
        self.assertIn("([], 0)", str(cm.exception))


class Forwarder(unittest.TestCase):
    """The forwarder alone: anything but a whole exchange refuses (125)."""

    @classmethod
    def setUpClass(cls):
        if not FENCED:
            raise unittest.SkipTest("macOS only (the broker's platform)")
        cls.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        (cls.tmp / "etc").mkdir()
        (cls.tmp / "priv").mkdir()
        cls.hooks = git_hooks.build(cls.tmp / "etc", lambda: cls.tmp / "priv")

    @classmethod
    def tearDownClass(cls):
        import shutil
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def run_hook(self, fds_value=None, verdict: bytes | None = b"\x07", close_req=False):
        req_r, req_w = os.pipe()
        ver_r, ver_w = os.pipe()
        if verdict is not None:
            os.write(ver_w, verdict)
        os.close(ver_w)
        if close_req:
            os.close(req_r)
        env = {"PATH": "/usr/bin:/bin", "GIT_INDEX_FILE": "/x/index",
               git_hooks.FDS_VAR: fds_value if fds_value is not None else f"{req_w},{ver_r}"}
        p = subprocess.run([self.hooks[0]], env=env, pass_fds=(req_w, ver_r), capture_output=True, timeout=20)
        os.close(req_w)
        os.close(ver_r)
        data = b"" if close_req else os.read(req_r, 1 << 16)
        if not close_req:
            os.close(req_r)
        return p, data

    def test_a_whole_exchange_passes_the_verdict(self):
        p, data = self.run_hook()
        self.assertEqual(p.returncode, 7)
        self.assertEqual(git_hooks.parse(data[4:]), ("pre-commit", "/x/index", []))
        self.assertEqual(p.stdout + p.stderr, b"")

    def test_everything_else_refuses(self):
        for label, kw in (("no variable", {"fds_value": ""}), ("garbage", {"fds_value": "3;4"}),
                          ("stdio", {"fds_value": "1,0"}), ("closed descriptors", {"fds_value": "900,901"}),
                          ("no verdict", {"verdict": None}), ("nobody reading", {"close_req": True})):
            with self.subTest(label):
                p, _data = self.run_hook(**kw)
                self.assertEqual(p.returncode, 125)


class Requests(unittest.TestCase):
    """What the broker reads for a request: only <GIT_DIR>/<an accepted name>, never through a link."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(__import__("shutil").rmtree, self.tmp, ignore_errors=True)
        self.gd = self.tmp / "repo" / ".git"
        subprocess.run(["git", "init", "-q", str(self.tmp / "repo")], check=True, env=plain_env(self.tmp))
        (self.gd / "index").write_bytes(b"DIRC")
        (self.tmp / "elsewhere").write_bytes(b"DIRC")
        broker = mock.Mock()
        broker.git_dir_fd = lambda ctx: os.open(self.gd, os.O_RDONLY | os.O_DIRECTORY)
        broker.slot.return_value = mock.Mock()
        self.gate = git_hooks.Gate(broker, None, {"git_dir": self.gd, "doc": {}, "project": "pa"}, None)
        self.gate.say = lambda text: None

    def test_only_accepted_names_in_the_git_dir_are_read(self):
        ok = lambda n: git_hooks.INDEX_NAME.fullmatch(n) is not None   # noqa: E731
        self.assertEqual(self.gate.read(f"{self.gd}/index", ok, 100), b"DIRC")
        for path in (f"{self.tmp}/elsewhere", f"{self.gd}/../.git/index", ".git/index", f"{self.gd}/config",
                     f"{self.gd}/index.lock.x", f"{self.gd}/next-index-x.lock", None):
            with self.subTest(path):
                self.assertIsNone(self.gate.read(path, ok, 100))
        os.symlink(self.tmp / "elsewhere", self.gd / "index.lock")
        self.assertIsNone(self.gate.read(f"{self.gd}/index.lock", ok, 100), "a link is never followed")

    def test_unserved_hooks_and_malformed_requests_refuse(self):
        for payload in (b"pre-push\x000\x00\x00origin\x00", b"post-merge\x000\x00\x00", b"pre-commit\x002\x00\x00",
                        b"garbage", b"pre-commit\x000\x00\x00extra\x00", b"commit-msg\x000\x00\x00",
                        b"prepare-commit-msg\x000\x00\x00a\x00b\x00c\x00d\x00", b"post-commit\x000\x00\x00x\x00"):
            with self.subTest(payload):
                self.assertEqual(self.gate.answer(payload), git_hooks.FAIL)


class Build(unittest.TestCase):
    def test_the_build_never_goes_through_xcrun_or_the_users_temp(self):
        if not FENCED:
            self.skipTest("macOS only")
        tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(__import__("shutil").rmtree, tmp, ignore_errors=True)
        (tmp / "priv").mkdir()
        calls = []
        real = subprocess.run

        def spy(argv, **kw):
            calls.append((argv, kw.get("env")))
            return real(argv, **kw)
        with mock.patch.dict(git_hooks._BUILT, clear=True), mock.patch.object(git_hooks.subprocess, "run", spy):
            paths = git_hooks.build(tmp / "etc", lambda: tmp / "priv")
        self.assertEqual([pathlib.Path(p).name for p in paths],
                         [*git_hooks.SERVED, git_hooks.GUARD_HOOK, git_hooks.GUARD_HOOK])   # hooks/, then guard/
        self.assertTrue(calls)
        for argv, env in calls:
            self.assertNotIn("xcrun", " ".join(map(str, argv)))
            self.assertTrue(os.path.isabs(argv[0]))
            for k in ("TMPDIR", "HOME"):
                if env and k in env:
                    self.assertTrue(env[k].startswith(str(tmp / "priv")), (k, env[k]))
        self.assertEqual(list((tmp / "priv").iterdir()), [], "the build folder is removed")
        # reused, not rebuilt
        calls.clear()
        with mock.patch.object(git_hooks.subprocess, "run", spy):
            git_hooks.build(tmp / "etc", lambda: tmp / "priv")
        self.assertFalse([a for a, _e in calls if "clang" in str(a[0])])



class Drivers(unittest.TestCase):
    """Step 3 slice 4: the drivers git, in a project's repo, defines and its attributes select, which the broker's git
    doesn't run. The op asks git itself (the review: includes, includeIf, the XDG and system configs, the global
    attributes file and the worktree's .gitattributes all count)."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="drv")).resolve()
        self.addCleanup(__import__("shutil").rmtree, self.tmp, ignore_errors=True)
        p = mock.patch.dict(os.environ, {"AGENT_HUB_LANG_UI": "en", "BRUNNA_LANG_UI": "en"})   # the English texts
        p.start()
        self.addCleanup(p.stop)

    def op(self, repo, env):
        out = subprocess.run([PY, str(BIN / "project-git-job.py"), "drivers", str(repo)], capture_output=True,
                             text=True, env=env)
        self.assertEqual(out.returncode, 0, out.stderr)
        return __import__("json").loads(out.stdout)

    def test_the_op_asks_git_for_every_scope_and_every_attributes_source(self):
        home = self.tmp / "home"
        (home / ".config" / "git").mkdir(parents=True)
        r = self.tmp / "r"
        env = {**plain_env(home, home / ".gitconfig"), "HOME": str(home), "XDG_CONFIG_HOME": str(home / ".config")}
        env.pop("GIT_CONFIG_GLOBAL", None)
        (home / "inc").write_text('[filter "lfs"]\n\tclean = git-lfs clean -- %f\n')
        (home / ".gitconfig").write_text(f'[user]\n\tname = t\n\temail = t@x\n[include]\n\tpath = {home / "inc"}\n'
                                         f'[includeIf "gitdir:{r}/"]\n\tpath = {home / "cond"}\n'
                                         '[merge "ours"]\n\tdriver = true\n[diff "lfs"]\n\ttextconv = cat\n')
        (home / "cond").write_text('[filter "crypt+v2"]\n\tsmudge = x\n')
        (home / ".config" / "git" / "config").write_text('[filter "xdg"]\n\tprocess = y\n')
        (home / ".config" / "git" / "attributes").write_text("*.glob filter=xdg\n")
        subprocess.run(["git", "init", "-q", str(r)], check=True, env=env, capture_output=True)
        (r / ".gitattributes").write_text("*.bin filter=lfs merge=ours\n")
        (r / "sub").mkdir()
        (r / "sub" / ".gitattributes").write_text("*.enc filter=crypt+v2\n")   # untracked: git reads it on add
        for f in ("a.bin", "sub/x.enc", "z.glob", "plain.txt"):
            (r / f).write_text("x\n")
        subprocess.run(["git", "add", ".gitattributes", "a.bin"], cwd=r, check=True, env=env, capture_output=True)
        got = self.op(r, env)
        self.assertEqual(got["defined"], {"filter": ["crypt+v2", "lfs", "xdg"], "merge": ["ours"]})
        self.assertEqual(got["selected"], {"filter": ["crypt+v2", "lfs", "xdg"], "merge": ["ours"]})
        self.assertFalse(got["partial"])

    def test_gaps_name_what_differs_and_refuse_switching_on(self):
        import project_git
        doc = {"name": "pa", "paths": {"workspace": str(self.tmp)}, "enforce": {"sandbox": True, "git": "platform"}}
        answer = {"defined": {"filter": ["lfs"], "merge": ["ours"]},
                  "selected": {"filter": ["lfs", "undefined"], "merge": ["ours"]}, "partial": False}
        with mock.patch.object(project_git, "data", lambda *a, **k: answer):
            gaps = git_broker.driver_gaps("pa", doc)
            self.assertEqual(len(gaps), 2, gaps)
            self.assertIn("the filter driver lfs", gaps[0])
            self.assertIn("the merge driver ours", gaps[1])
            named = git_broker.driver_gaps("pa", {**doc, "enforce": {**doc["enforce"], "git_drivers": ["lfs"]}})
            self.assertIn("named in enforce.git_drivers, but running a named driver isn't built yet", named[0])
            self.assertTrue(any("filter driver lfs" in w for w in git_broker.not_ready("pa", doc)))
        with mock.patch.object(project_git, "data", lambda *a, **k: {**answer, "selected": {}, "partial": True}):
            [why] = git_broker.driver_gaps("pa", doc)
            self.assertIn("weren't checked", why)
        with mock.patch.object(project_git, "data", side_effect=project_git.Unavailable("sandbox refused")):
            [why] = git_broker.driver_gaps("pa", doc)
            self.assertIn("couldn't be read", why)

    def test_the_registry_key_is_owner_only_and_needs_the_platform_git(self):
        import registry
        base = {"name": "pa", "enforce": {"sandbox": True, "git": "platform", "git_drivers": ["lfs"]}}
        self.assertEqual(registry.validate_enforce(base), [])
        self.assertIn("git_drivers", registry.validate_enforce({**base, "enforce": {"sandbox": True,
                                                                                    "git_drivers": ["lfs"]}})[0])
        self.assertTrue(registry.validate_enforce({**base, "enforce": {**base["enforce"], "git_drivers": ["a b"]}}))
        self.assertIn("enforce", registry.PLATFORM_OWNED)



class PlatformFolder(unittest.TestCase):
    """Step 5 slice 5c: a switched-on project's platform flows write no git dir: the op lock, the pruned marker and the
    hook installer (here), info/exclude through the broker (PlatformOp below)."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="pf")).resolve()
        self.addCleanup(__import__("shutil").rmtree, self.tmp, ignore_errors=True)
        self.ws = self.tmp / "ws"
        subprocess.run(["git", "init", "-q", str(self.ws)], check=True, capture_output=True)
        self.docs = {"pa": {"name": "pa", "paths": {"workspace": str(self.ws)}, "enforce": {"sandbox": True}}}
        import hubconf
        p = mock.patch.object(hubconf, "projects", lambda: self.docs)
        p.start()
        self.addCleanup(p.stop)

    def test_the_op_lock_leaves_the_git_dir_for_a_switched_on_project(self):
        import project_git
        import names
        self.assertEqual(project_git.op_lock(self.ws), self.ws / ".git" / names.REPO_LOCK)
        self.docs["pa"]["enforce"]["git"] = "platform"
        self.assertEqual(project_git.op_lock(self.ws), names.resolve(self.ws, "product", ".{}") / names.REPO_LOCK)
        self.docs.pop("pa")
        self.assertEqual(project_git.op_lock(self.ws), self.ws / ".git" / names.REPO_LOCK, "no project: as before")

    def test_memory_paths_takes_the_lock_it_is_given(self):
        import memory_paths
        at = self.tmp / "elsewhere" / "op.lock"
        with memory_paths.locked(self.ws, at):
            self.assertTrue(at.is_dir())
            self.assertFalse((self.ws / ".git" / "agent-hub-op.lock").exists())
        self.assertFalse(at.exists())

    def test_the_pruned_marker_goes_beside_the_git_dir_when_asked(self):
        (self.ws / ".venv").mkdir()
        r = subprocess.run([PY, str(BIN / "project-git-job.py"), "remove-dep", str(self.ws), ".venv", "top:m", "a line"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        import names
        self.assertEqual((names.resolve(self.ws, "product", ".{}") / "m").read_text(), "a line\n")
        self.assertFalse((self.ws / ".git" / "m").exists())
        (self.ws / ".venv").mkdir()
        r = subprocess.run([PY, str(BIN / "project-git-job.py"), "remove-dep", str(self.ws), ".venv", "top:a/b", "x"],
                           capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0, "a name only")
        for bad in ("top:.", "top:.."):
            (self.ws / ".venv").mkdir(exist_ok=True)
            r = subprocess.run([PY, str(BIN / "project-git-job.py"), "remove-dep", str(self.ws), ".venv", bad, "x"],
                               capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0, bad)

    def test_the_hook_installer_leaves_a_switched_on_projects_git_dir_alone(self):
        import importlib.machinery
        import importlib.util
        loader = importlib.machinery.SourceFileLoader("rps_t", str(BIN / "render-project-settings.py"))
        rps = importlib.util.module_from_spec(importlib.util.spec_from_loader("rps_t", loader))
        loader.exec_module(rps)
        import project_git
        doc = {**self.docs["pa"], "enforce": {"sandbox": True, "git": "platform"}, "commit_gate": True}
        with mock.patch.object(project_git, "data", side_effect=AssertionError("not read")), \
                mock.patch.object(project_git, "job", side_effect=AssertionError("not written")):
            self.assertEqual(rps.gate("pa", doc, report=False, quiet=True), [])


@unittest.skipUnless(FENCED, "needs Seatbelt with git-dirs-fenced")
class PlatformOp(Fixture):
    """exclude-add, asked by bin/broker_op.py from inside the project's own profile (as project-git-job's exclude op
    does for a switched-on project)."""

    def op(self, *args):
        return self.as_project([PY, str(BIN / "broker_op.py"), *args])

    def test_exclude_add_writes_one_line_once(self):
        self.made()
        ex = self.ws / ".git" / "info" / "exclude"
        before = ex.read_text() if ex.exists() else ""
        r = self.op("exclude-add", "/.brunna/")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(ex.read_text().splitlines()[-1], "/.brunna/")
        self.assertEqual(self.op("exclude-add", "/.brunna/").returncode, 0)
        self.assertEqual(ex.read_text().count("/.brunna/"), 1, "once")
        self.assertTrue(ex.read_text().startswith(before), "what was there stays")
        for bad in ("a\nb", "x" * 1100, "\x01"):
            with self.subTest(bad[:5]):
                r = self.op("exclude-add", bad)
                self.assertNotEqual(r.returncode, 0)
        # a lock a stopped broker left is no concurrency; bytes that aren't UTF-8 stay as they were
        (ex.parent / "exclude.lock").write_text("stale")
        ex.write_bytes(ex.read_bytes() + b"caf\xe9\n")
        r = self.op("exclude-add", "/new/")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(b"caf\xe9\n/new/\n", ex.read_bytes())
        self.assertFalse((ex.parent / "exclude.lock").exists())
        self.assertNotEqual(self.op("exclude-add", "a\u2028b").returncode, 0, "a line separator git doesn't split on")
        # a link in its place is never written through
        victim = self.tmp / "victim"
        victim.write_text("owner's\n")
        ex.unlink()
        ex.symlink_to(victim)
        r = self.op("exclude-add", "/other/")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(victim.read_text(), "owner's\n")
        # the control: written in place, the project's own fence refuses
        r = self.as_project(["/bin/sh", "-c", f"echo x >> {ex.parent / 'exclude2'}"])
        self.assertNotEqual(r.returncode, 0)


@unittest.skipUnless(FENCED, "needs Seatbelt with git-dirs-fenced")
class MemoryBranch(HooksBase):
    """Step 5 slice 5a: the platform's notes on the memory branch, written through the broker: project-git-job's memory
    sync as the project (its writes through the wrapper, the bare repo fetched by memory-fetch), no project hooks, only
    what a memory branch holds."""

    def setUp(self):
        super().setUp()
        import shutil as _sh
        self.docs["pa"]["commit_gate"] = True
        self.bare = self.tmp / "pa-memory.git"
        self.docs["pa"]["paths"]["memory_bare"] = str(self.bare)
        # the memory branch as onboarding makes it: an orphan worktree at .agent-memory, its notes in the bare repo
        self.owner_git("worktree", "add", "-q", "--orphan", "-b", "agent-memory", ".agent-memory")
        self.mem = self.ws / ".agent-memory"
        (self.mem / "memory").mkdir()
        (self.mem / "memory" / "a.md").write_text("one\n")
        self.owner_git("add", "memory", cwd=self.mem)
        self.owner_git("commit", "-q", "-m", "notes", cwd=self.mem)
        self.owner_git("clone", "-q", "--bare", "--single-branch", "-b", "agent-memory", str(self.ws), str(self.bare),
                       cwd=self.tmp)
        self.owner_git("remote", "add", "memory", str(self.bare))
        self.owner_git("fetch", "-q", "memory", cwd=self.mem)
        self.owner_git("branch", "-q", "--set-upstream-to=memory/agent-memory", cwd=self.mem)
        self.addCleanup(_sh.rmtree, self.bare, ignore_errors=True)
        self.verdict.write_text("1")   # the project's gate would refuse: a memory commit never asks it

    def job(self, *args):
        git = subprocess.run(["which", "git"], capture_output=True, text=True).stdout.strip()
        return self.as_project([PY, str(BIN / "project-git-job.py"), *args], cwd=self.mem,
                               env=self.project_env(extra={"BRUNNA_GIT_BIN": os.path.realpath(git),
                                                           "AGENT_HUB_GIT_BIN": os.path.realpath(git)}), timeout=120)

    def test_the_memory_sync_runs_through_the_broker(self):
        # the platform's side moved on meanwhile
        other = self.tmp / "other"
        self.owner_git("clone", "-q", "-b", "agent-memory", str(self.bare), str(other), cwd=self.tmp)
        (other / "memory" / "b.md").write_text("theirs\n")
        self.owner_git("add", "memory", cwd=other)
        self.owner_git("commit", "-q", "-m", "theirs", cwd=other)
        self.owner_git("push", "-q", "origin", "agent-memory", cwd=other)
        (self.mem / "memory" / "a.md").write_text("one\ntwo\n")
        r = self.job("memory-sync", str(self.mem), str(self.bare), "agent-memory")
        self.assertEqual(r.returncode, 0, r.stderr.decode()[-800:])
        self.assertTrue(r.stdout.startswith(b"# v2 git bundle") or r.stdout.startswith(b"# v3 git bundle"),
                        "a bundle of what the bare lacks")
        log = self.owner_git("log", "--format=%s", "agent-memory").stdout.split("\n")
        self.assertIn("brunna: sync memory/STATE.md", log)
        self.assertEqual((self.mem / "memory" / "b.md").read_text(), "theirs\n", "merged with the platform's")
        self.assertEqual(self.ran(), [], "no project gate on a memory commit")

    def test_a_memory_commit_holds_only_notes(self):
        (self.mem / "code.py").write_text("x\n")
        before = self.owner_git("rev-parse", "agent-memory").stdout.strip()
        r = self.wrapped("add", "code.py", cwd=self.mem)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.wrapped("-c", "core.hooksPath=/dev/null", "commit", "-q", "-m", "code", cwd=self.mem)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("a memory branch holds only plain notes", r.stderr.decode())
        self.assertEqual(self.owner_git("rev-parse", "agent-memory").stdout.strip(), before)

    def test_memory_fetch_takes_only_the_registrys_bare_into_the_tracking_ref(self):
        op = lambda *a, cwd=None: self.as_project([PY, str(BIN / "broker_op.py"), *a], cwd=cwd or self.mem)  # noqa: E731
        r = op("memory-fetch", "refs/remotes/memory/agent-memory")
        self.assertEqual(r.returncode, 0, r.stderr)
        for bad in ("refs/heads/agent-memory", "refs/heads/main", "refs/remotes/memory/main"):
            with self.subTest(bad):
                self.assertNotEqual(op("memory-fetch", bad).returncode, 0)
        r = op("memory-fetch", "refs/remotes/memory/agent-memory", cwd=self.ws)
        self.assertNotEqual(r.returncode, 0, "only in the memory checkout")
        self.assertIn("only in the project's memory checkout", r.stderr.decode())

    def test_a_memory_commit_holds_its_worktree(self):
        """5a's code review, 1: a call that moved HEAD to main between the look and the commit landed a hook-free commit
        there. The memory commit holds its worktree like any other, decided inside the hold."""
        seen = []
        real = git_broker.Broker.run
        gd = self.owner_git("rev-parse", "--absolute-git-dir", cwd=self.mem).stdout.strip()

        def run(b, conn, argv, cwd, env, timeout, *a, **k):
            if "commit" in argv:
                seen.append(b.in_commit(gd))
            return real(b, conn, argv, cwd, env, timeout, *a, **k)
        (self.mem / "memory" / "c.md").write_text("c\n")
        self.assertEqual(self.wrapped("add", "memory", cwd=self.mem).returncode, 0)
        with mock.patch.object(git_broker.Broker, "run", run):
            r = self.wrapped("commit", "-q", "-m", "notes", cwd=self.mem)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(seen, [True])

    def test_symbolic_ref_with_a_dashdash_isnt_a_read(self):
        self.assertNotEqual(git_allow.classify(["symbolic-ref", "HEAD", "--", "refs/heads/x"], {}).kind, "in_place")
        self.assertEqual(git_allow.classify(["symbolic-ref", "-q", "--short", "HEAD"], {}).kind, "in_place")

    def test_the_memory_flows_keys_are_dropped_and_others_kept(self):
        c = git_allow.classify(["-c", "core.hooksPath=/dev/null", "-c", "merge.autoStash=false", "-c",
                                "rebase.autoStash=false", "commit", "-m", "x"], {})
        self.assertEqual((c.kind, c.op, c.gopts), ("p1", "commit", []))
        self.assertEqual(git_allow.classify(["-c", "core.hooksPath=/elsewhere", "commit", "-m", "x"], {}).kind,
                         "refused")


@unittest.skipUnless(FENCED, "needs Seatbelt with git-dirs-fenced")
class SessionWorktree(HooksBase):
    """Step 5 slice 5b: project-git-job's session-worktree (the WorktreeCreate flow) as a switched-on project, through the
    broker: the worktree made, its files written but a control file the sandbox may not write, which stays skipped."""

    def test_a_session_worktree_is_made_through_the_broker(self):
        (self.ws / "ctl").mkdir()
        (self.ws / "ctl" / "settings.json").write_text("{}\n")
        (self.ws / "code.py").write_text("x\n")
        self.owner_git("add", "ctl/settings.json", "code.py")
        self.owner_git("commit", "-q", "-m", "files")
        git = os.path.realpath(subprocess.run(["which", "git"], capture_output=True, text=True).stdout.strip())
        wt = self.ws / "wts" / "one"
        r = self.as_project([PY, str(BIN / "project-git-job.py"), "session-worktree", str(self.ws), str(wt), "one",
                             '{"names": ["ctl"]}'],
                            env=self.project_env(extra={"BRUNNA_GIT_BIN": git, "AGENT_HUB_GIT_BIN": git}), timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr.decode()[-600:])
        got = __import__("json").loads(r.stdout)
        self.assertEqual(got["skipped"], ["ctl/settings.json"])
        self.assertEqual((wt / "code.py").read_text(), "x\n")
        self.assertFalse((wt / "ctl" / "settings.json").exists(), "skip-worktree: never written")
        self.assertEqual(self.owner_git("status", "--porcelain", cwd=wt).stdout, "", "clean")
        self.assertEqual(self.owner_git("rev-parse", "--abbrev-ref", "HEAD", cwd=wt).stdout.strip(), "one")


class RefGuardBase(HooksBase):
    """A switched-on project whose default branch is main (the registry names none), on a branch of its own."""

    def setUp(self):
        super().setUp()
        self.docs["pa"]["paths"].pop("branch")
        self.owner_git("commit", "-q", "--allow-empty", "-m", "second")
        self.owner_git("branch", "-q", "side", "HEAD~1")
        self.owner_git("checkout", "-q", "-b", "work")

    def main(self) -> str:
        return self.owner_git("rev-parse", "main").stdout.strip()


@unittest.skipUnless(FENCED, "needs Seatbelt with git-dirs-fenced")
class RefGuard(RefGuardBase):
    """Slice 5d: the ref guard on every git the broker runs in a switched-on project's repo. The default branch and the
    memory branch move only by land and from the memory checkout."""

    def test_every_way_to_move_main_is_refused(self):
        before = self.main()
        for args in (("update-ref", "refs/heads/MAIN", "side"), ("update-ref", "REFS/heads/main", "side"),
                     ("update-ref", "refs/heads/ma\u017fter", "side"), ("update-ref", "-d", "refs/heads/main"),
                     ("branch", "-f", "main", "side"), ("checkout", "-q", "-B", "main", "side"),
                     ("fetch", "-q", ".", "+side:refs/heads/main"), ("branch", "-m", "side", "MAIN")):
            with self.subTest(args):
                r = self.wrapped(*args)
                self.assertNotEqual(r.returncode, 0, r.stderr)
                self.assertEqual(self.main(), before)
        # through HEAD: a linked worktree pointed at main, then a commit
        self.assertEqual(self.wrapped("worktree", "add", "-q", "--detach", "wt").returncode, 0)
        self.wrapped("symbolic-ref", "HEAD", "refs/heads/main", cwd=self.ws / "wt")
        r = self.wrapped("commit", "-q", "--allow-empty", "-m", "onto main", cwd=self.ws / "wt")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.main(), before)
        # the control: another branch moves
        r = self.wrapped("update-ref", "refs/heads/other", "side")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_a_case_alias_of_another_branch_is_refused(self):
        self.owner_git("branch", "-q", "Feature", "HEAD")
        before = self.owner_git("rev-parse", "Feature").stdout.strip()
        r = self.wrapped("update-ref", "refs/heads/FEATURE", "side")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("another ref has the same name in another case", r.stderr.decode())
        self.assertEqual(self.owner_git("rev-parse", "Feature").stdout.strip(), before)
        self.assertEqual(self.wrapped("update-ref", "refs/heads/Feature", "side").returncode, 0, "spelled as it is")

    def test_the_memory_branch_moves_only_from_the_memory_checkout(self):
        self.owner_git("worktree", "add", "-q", "--orphan", "-b", "agent-memory", ".agent-memory")
        mem = self.ws / ".agent-memory"
        (mem / "memory").mkdir()
        (mem / "memory" / "a.md").write_text("a\n")
        self.owner_git("add", "memory", cwd=mem)
        self.owner_git("commit", "-q", "-m", "notes", cwd=mem)
        before = self.owner_git("rev-parse", "agent-memory").stdout.strip()
        r = self.wrapped("update-ref", "refs/heads/agent-memory", "side")
        self.assertNotEqual(r.returncode, 0, "not from the main checkout")
        self.assertEqual(self.owner_git("rev-parse", "agent-memory").stdout.strip(), before)
        (mem / "memory" / "b.md").write_text("b\n")
        self.assertEqual(self.wrapped("add", "memory", cwd=mem).returncode, 0)
        r = self.wrapped("commit", "-q", "-m", "more notes", cwd=mem)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotEqual(self.owner_git("rev-parse", "agent-memory").stdout.strip(), before)

    def test_a_request_cant_set_the_guards_settings(self):
        c = git_allow.classify(["-c", "refguard.land=x", "update-ref", "refs/heads/main", "side"], {})
        self.assertEqual(c.kind, "refused")
        r = self.wrapped("-c", "refguard.protected=refs/heads/none", "update-ref", "refs/heads/main", "side")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.main(), self.owner_git("rev-parse", "main").stdout.strip())
        r = self.as_project([str(WRAPPER), "update-ref", "refs/heads/main", "side"],
                            env=self.project_env(extra={"GIT_CONFIG_PARAMETERS": "'refguard.land'='x'"}))
        self.assertNotEqual(r.returncode, 0)

    def test_the_guard_fails_closed_when_its_copy_is_gone(self):
        guard = self.broker.etc / "guard" / git_hooks.GUARD_HOOK
        guard.chmod(0o644)
        self.addCleanup(guard.chmod, 0o755)
        r = self.wrapped("update-ref", "refs/heads/other", "side")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("ref guard isn't in place", r.stderr.decode())


@unittest.skipUnless(FENCED, "needs Seatbelt with git-dirs-fenced")
class Land(RefGuardBase):
    """Slice 5d: land, the one way the default branch moves; the broker's checks and the merge tiers decide."""

    def setUp(self):
        super().setUp()
        self.docs["pa"]["tests"] = [{"tier": "full", "run": "true", "when": ["merge"]}]
        fake = self.tmp / "fake-land.py"   # the runner on a commit: what it was asked, its verdict from a file
        fake.write_text("import os, sys\nopen(os.environ['FAKE_SEEN'], 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
                        "print('the fake tiers ran')\nsys.exit(int(open(os.environ['FAKE_VERDICT']).read()))\n")
        p = mock.patch.object(git_hooks.Gate, "land_argv", lambda g, commit: [PY, str(fake), "--rev", commit])
        p.start()
        self.addCleanup(p.stop)

    def land(self, commit, cwd=None):
        return self.as_project([PY, str(BIN / "broker_op.py"), "land", commit], cwd=cwd or self.ws)

    def commit_on_work(self, name="g", text="g\n", msg="feat: g"):
        (self.ws / name).write_text(text)
        self.assertEqual(self.wrapped("add", name).returncode, 0)
        r = self.wrapped("commit", "-q", "-m", msg)
        self.assertEqual(r.returncode, 0, r.stderr)
        return self.head()

    def test_land_fast_forwards_after_the_tiers_pass(self):
        new = self.commit_on_work()
        self.verdict.write_text("1")
        before = self.main()
        r = self.land(new)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("merge tiers didn't pass", r.stderr.decode())
        self.assertEqual(self.main(), before)
        self.verdict.write_text("0")
        r = self.land(new)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.main(), new)
        self.assertIn(f"--rev {new}", self.ran()[-1])

    def test_land_moves_the_checkout_that_has_the_branch(self):
        new = self.commit_on_work()
        self.assertEqual(self.wrapped("worktree", "add", "-q", "wt-main", "main").returncode, 0)
        r = self.land(new)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.main(), new)
        self.assertEqual((self.ws / "wt-main" / "g").read_text(), "g\n", "the files moved with the ref")
        self.assertEqual(self.owner_git("status", "--porcelain", cwd=self.ws / "wt-main").stdout, "")

    def test_main_moving_while_the_tiers_run_isnt_landed_past(self):
        """5d's code review, 1: two lands at once, or main moved meanwhile, never move main backwards."""
        new = self.commit_on_work()
        other = self.owner_git("commit-tree", "main^{tree}", "-p", "main", "-m", "meanwhile").stdout.strip()
        real = git_hooks.Gate.child

        def child(g, argv, *a, **k):
            code = real(g, argv, *a, **k)
            self.owner_git("update-ref", "refs/heads/main", other)   # another land got there first
            return code
        with mock.patch.object(git_hooks.Gate, "child", child):
            r = self.land(new)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("moved while", r.stderr.decode())
        self.assertEqual(self.main(), other)

    def test_the_guard_does_the_compare_and_swap_for_a_line_without_an_old_value(self):
        guard = self.broker.etc / "guard"
        old = self.main()
        a = self.owner_git("commit-tree", "main^{tree}", "-p", old, "-m", "a").stdout.strip()
        b = self.owner_git("commit-tree", "main^{tree}", "-p", old, "-m", "b").stdout.strip()
        self.owner_git("update-ref", "refs/heads/main", a)   # main moved on past old
        r = subprocess.run(["git", "-c", f"core.hooksPath={guard}", "-c", "refguard.protected=refs/heads/main",
                            "-c", f"refguard.land={old} {b} refs/heads/main", "update-ref", "refs/heads/main", b],
                           cwd=self.ws, capture_output=True, env=plain_env(self.home, self.owner_cfg))
        self.assertNotEqual(r.returncode, 0, "the old value isn't what main is now")
        self.assertEqual(self.main(), a)

    def test_a_bang_in_another_setting_doesnt_hide_the_guards(self):
        r = self.wrapped("-c", "user.name=Bo!b", "update-ref", "refs/heads/other", "side")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_land_refuses_what_merge_branch_refuses(self):
        before = self.main()
        side = self.owner_git("rev-parse", "side").stdout.strip()
        r = self.land(side)   # behind main: no fast-forward
        self.assertIn("isn't a fast-forward", r.stderr.decode())
        self.assertNotEqual(self.land("0" * 40).returncode, 0)
        self.assertNotEqual(self.land("HEAD").returncode, 0, "a full id only")
        bad = self.commit_on_work("h", "h\n", "not conventional")   # made before the rule: land checks it again
        self.docs["pa"]["commits"] = "conventional"
        r = self.land(bad)
        self.assertIn("not Conventional Commits", r.stderr.decode())
        self.assertEqual(self.main(), before)


# the pre-commit framework's clone of a hook repo, as M8 measured it (pre-commit 4.7), with its GIT_* variables gone as
# its no_git_env leaves them: init and remote add, the shallow fetch (refused), then its whole-clone fallback
PRE_COMMIT_CLONE = r"""
for v in $(env | sed -n 's/^\(GIT_[A-Za-z0-9_]*\)=.*/\1/p'); do unset "$v"; done
d="$PRE_COMMIT_HOME/repoA1"
mkdir -p "$d" || exit 39
git -c core.useBuiltinFSMonitor=false init --template= "$d" > "$OUT/o.init" 2> "$OUT/e.init" || exit 40
cd "$d" || exit 47
git -c core.useBuiltinFSMonitor=false remote add origin "$HOOKS_URL" 2> "$OUT/e.remote" || exit 41
git -c protocol.version=2 fetch origin v1 --depth=1 2> "$OUT/e.shallow" && exit 42
git fetch origin --tags 2> "$OUT/e.fetch" || exit 43
git checkout v1 2> "$OUT/e.checkout" || exit 44
git -c protocol.version=2 submodule update --init --recursive --depth=1 2> "$OUT/e.sub1" || exit 45
git submodule update --init --recursive 2> "$OUT/e.sub2" || exit 46
"""


@unittest.skipUnless(FENCED, "needs Seatbelt with git-dirs-fenced")
class PreCommitRepos(ProjectHooksBase):
    """Step 3, the pre-commit framework's own repos (docs/design/git-broker.md): PRE_COMMIT_HOME in the project's
    platform folder, the framework's clone of a hook repo replayed by a pre-commit hook against an https server (the
    network tests' Server) through the broker, the scratch repo's remote, submodule update as a no-op, and the removal
    the framework can't do under the fence."""

    def setUp(self):
        super().setUp()
        from test_git_network import Server, make_tls
        seed = self.tmp / "hook-seed"
        self.owner_git("init", "-q", "-b", "main", str(seed), cwd=self.tmp)
        (seed / "r").write_text("remote\n")
        self.owner_git("add", "r", cwd=seed)
        self.owner_git("commit", "-q", "-m", "r1", cwd=seed)
        self.owner_git("tag", "v1", cwd=seed)
        self.r1 = self.owner_git("rev-parse", "HEAD", cwd=seed).stdout.strip()
        web = self.tmp / "web"
        web.mkdir()
        self.owner_git("init", "-q", "--bare", "-b", "main", str(web / "hooks.git"), cwd=self.tmp)
        self.owner_git("push", "-q", str(web / "hooks.git"), "main", "--tags", cwd=seed)
        tls = make_tls(self.tmp / "tls")
        self.server = Server(web, tls)
        self.addCleanup(self.server.close)
        self.broker.https_ca = str(tls / "ca.pem")
        self.url = f"{self.server.base}/hooks.git"
        self.home_ = pathlib.Path(policy.pre_commit_env(self.ws, {**self.docs["pa"], "name": "pa"})["PRE_COMMIT_HOME"])
        # the hook's environment as sandboxed-run gives it (policy()'s env, PolicyEnv below checks that wiring), plus
        # the test's own
        pol_env = policy.policy("pa", self.docs["pa"], {"projects": self.docs})["env"]
        p = mock.patch.object(git_hooks.Gate, "sandboxed", lambda g, argv: (
            ["/usr/bin/sandbox-exec", "-p", self.service_profile("pa"), *argv],
            self.project_env("pa", extra={**pol_env, "OUT": str(self.out), "HOOKS_URL": self.url})))
        p.start()
        self.addCleanup(p.stop)
        # what the rebuild writes at switch-on (git_rebuild_write.copy_files): the platform folder out of the status
        (self.ws / ".git" / "info").mkdir(exist_ok=True)
        (self.ws / ".git" / "info" / "exclude").write_text("/.brunna/\n/.agent-hub/\n")

    def pol(self, name, doc, projects=None):
        p = super().pol(name, doc, projects)
        p["network"] = ["127.0.0.1"]   # the registry's network for pa: the test server
        return p

    def scratch(self, name: str) -> pathlib.Path:
        d = self.home_ / name
        d.mkdir(parents=True)
        r = self.wrapped("init", "-q", "--template=", str(d))
        self.assertEqual(r.returncode, 0, r.stderr)
        return d

    def records(self) -> list[dict]:
        import json
        return json.loads((self.state / "git-broker" / "pa" / "repos.json").read_text())["repos"]

    def test_the_policy_names_it_only_for_a_switched_on_project(self):
        on = {**self.docs["pa"], "name": "pa"}
        self.assertEqual(self.home_, self.ws / ".brunna" / "pre-commit")
        self.assertEqual(policy.pre_commit_env(self.ws, {**on, "enforce": {"sandbox": True}}), {})
        self.assertNotIn("PRE_COMMIT_HOME", policy.cache_env(self.ws, on), "the runner's and services' caches")

    def test_the_frameworks_clone_runs_through_the_broker(self):
        self.hook("pre-commit", PRE_COMMIT_CLONE)
        (self.ws / "a.txt").write_text("a\n")
        self.owner_git("add", "a.txt")
        before = self.owner_git("rev-parse", "HEAD^{tree}").stdout
        r = self.wrapped("commit", "-q", "-m", "x")
        self.assertEqual(r.returncode, 0, (r.stderr, {n: self.out_of(n) for n in sorted(os.listdir(self.out))}))
        repo = self.home_ / "repoA1"
        self.assertEqual((repo / "r").read_text(), "remote\n")
        self.assertEqual(self.owner_git("rev-parse", "HEAD", cwd=repo).stdout.strip(), self.r1)
        self.assertEqual(self.owner_git("rev-parse", "refs/remotes/origin/main", cwd=repo).stdout.strip(), self.r1)
        self.assertEqual(self.owner_git("config", "remote.origin.url", cwd=repo).stdout.strip(), self.url)
        self.assertEqual(self.owner_git("config", "--get-regexp", r"remote\..*\.push", cwd=repo, check=False).stdout,
                         "", "fetch only")
        self.assertIn("a shallow repo isn't served", self.out_of("e.shallow"))
        self.assertEqual((self.out_of("e.sub1"), self.out_of("e.sub2")), ("", ""))
        rec = [x for x in self.records() if x["git"] == str(repo.resolve() / ".git")]
        self.assertEqual([x["workspace"] for x in rec], [False])
        # nothing landed in the project's own repo: the commit has only what was staged, and the status is clean
        self.assertEqual(self.owner_git("ls-tree", "-r", "--name-only", "HEAD").stdout.split(),
                         [".gitignore", "a.txt", "f"])
        self.assertNotEqual(self.owner_git("rev-parse", "HEAD^{tree}").stdout, before)
        self.assertEqual(self.owner_git("status", "--porcelain", "--untracked-files=all").stdout,
                         "?? hooks/pre-commit\n", "the test's own hooks folder only")
        self.assertEqual(self.wrapped("add", "-A").returncode, 0)
        self.assertEqual(self.owner_git("diff", "--cached", "--name-only").stdout, "hooks/pre-commit\n",
                         "no gitlink staged")

    def test_submodule_update_is_a_no_op_only_without_a_submodule(self):
        clean = self.scratch("clean")
        r = self.wrapped("submodule", "update", "--init", "--recursive", cwd=clean)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, b"", b""))
        # a gitlink, written another way (a checkout of one is refused before): the owner's own git
        linked = self.scratch("linked")
        self.owner_git("update-index", "--add", "--cacheinfo", f"160000,{self.r1},sub", cwd=linked)
        modules = self.scratch("modules")
        (modules / ".gitmodules").write_text('[submodule "s"]\n\tpath = s\n\turl = https://127.0.0.1/x\n')
        staged = self.scratch("staged")
        (staged / ".gitmodules").write_text("")
        self.owner_git("add", ".gitmodules", cwd=staged)
        (staged / ".gitmodules").unlink()
        link = self.scratch("link")
        (link / ".gitmodules").symlink_to(self.tmp / "nowhere")
        for d, path in ((linked, "sub"), (modules, ".gitmodules"), (staged, ".gitmodules"), (link, ".gitmodules")):
            with self.subTest(d.name):
                r = self.wrapped("submodule", "update", "--init", "--recursive", cwd=d)
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn(f"this repo has one ({path})", r.stderr.decode())
        r = self.wrapped("submodule", "update", "--init", "sub", cwd=linked)
        self.assertIn("submodules aren't served", r.stderr.decode())

    def test_a_scratch_repos_remote_is_https_on_the_network_list_only(self):
        d = self.scratch("r")
        for url, why in ((f"http://127.0.0.1:{self.server.httpd.server_port}/hooks.git", "plain http"),
                         ("https://u:p@127.0.0.1/hooks.git", "credentials or spaces"),
                         ("https://example.org/hooks.git", "example.org isn't in pa's network list"),
                         ("git@127.0.0.1:hooks.git", "https URL without"), (str(self.tmp / "web" / "hooks.git"),
                                                                             "https URL without")):
            with self.subTest(url):
                r = self.wrapped("remote", "add", "origin", url, cwd=d)
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn(why, r.stderr.decode())
        port = self.server.httpd.server_port
        for url, why in ((f"https://127.0.0.1@evil.invalid:{port}/hooks.git", "credentials or spaces"),
                         (f"https://127.0.0.1.evil.invalid:{port}/hooks.git", "isn't in pa's network list"),
                         (f"http://127.0.0.1:{port}/hooks.git", "plain http"),
                         (f"HTTPS://127.0.0.1:{port}/hooks.git", "write the scheme as https://")):
            with self.subTest(url):
                r = self.wrapped("remote", "add", "x", url, cwd=d)
                self.assertIn(why, r.stderr.decode())
        self.assertEqual(self.owner_git("config", "--get-regexp", "remote", cwd=d, check=False).stdout, "")
        for i, url in enumerate((f"https://127.0.0.1:{port}/x.git", f"https://127.0.0.1.:{port}/hooks.git",
                                 "https://127.0.0.1/hooks.git")):
            with self.subTest(url):
                r = self.wrapped("remote", "add", f"ok{i}", url, cwd=d)
                self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.wrapped("remote", "add", "origin", self.url, cwd=d).returncode, 0)
        # only remote add: set-url, a config set and a push URL stay the registry's
        for args in (("remote", "set-url", "origin", self.url + "x"), ("config", "remote.up.url", self.url),
                     ("config", "remote.origin.pushurl", self.url)):
            with self.subTest(args):
                self.assertEqual(self.wrapped(*args, cwd=d).returncode, 2)
        # never in the workspace's repo (nor its linked worktrees)
        r = self.wrapped("remote", "add", "up", self.url)
        self.assertIn("only the URL the registry declares", r.stderr.decode())
        self.assertEqual(self.wrapped("worktree", "add", "-q", "-b", "side", "wt").returncode, 0)
        r = self.wrapped("remote", "add", "up", self.url, cwd=self.ws / "wt")
        self.assertIn("only the URL the registry declares", r.stderr.decode())

    def test_scratch_remove_takes_away_what_the_framework_cant(self):
        d = self.scratch("repoX")
        (d / "env" / "a" / "b" / "c" / "d" / "e" / "f" / "g" / "h" / "i").mkdir(parents=True)
        (d / "env" / "a" / "b" / "c" / "d" / "e" / "f" / "g" / "h" / "i" / "x").write_text("x")
        (d / "ro").mkdir()
        (d / "ro" / "y").write_text("y")
        (d / "ro").chmod(0o500)
        (d / "lnk").symlink_to(self.tmp / "hook-seed")
        # the framework's own rmtree (a failed clone, gc, clean): refused below the .git under the fence
        r = self.as_project([PY, "-c", "import shutil, sys; shutil.rmtree(sys.argv[1])", str(d)])
        self.assertNotEqual(r.returncode, 0)
        self.assertTrue((d / ".git" / "HEAD").exists())
        op = lambda *a, **kw: self.as_project([PY, str(BIN / "broker_op.py"), *a], **kw)  # noqa: E731
        r = op("scratch-remove", "/.brunna/pre-commit/repoX".lstrip("/"))   # relative to the working folder
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(os.path.lexists(d))
        self.assertTrue((self.tmp / "hook-seed" / "r").exists(), "a link is removed, never followed")
        self.assertNotIn(str(d.resolve() / ".git"), [x["git"] for x in self.records()])
        # refused: the workspace's repo, a folder the platform didn't make, one with a linked worktree
        r = op("scratch-remove", ".")
        self.assertIn("only a hook repo of the pre-commit framework's", r.stderr.decode())
        self.assertTrue((self.ws / ".git").is_dir())
        (self.home_ / "plain").mkdir()
        self.assertIn("isn't a scratch repo", op("scratch-remove", str(self.home_ / "plain")).stderr.decode())
        w = self.scratch("withwt")
        (w / "f").write_text("f\n")
        self.owner_git("add", "f", cwd=w)
        self.owner_git("commit", "-q", "-m", "f", cwd=w)
        self.assertEqual(self.wrapped("worktree", "add", "-q", "-b", "o", str(self.home_ / "wt"), cwd=w).returncode, 0)
        r = op("scratch-remove", str(w))
        self.assertIn("has linked worktrees", r.stderr.decode())
        self.assertTrue((w / ".git" / "HEAD").exists())
        # only the framework's hook repos: a scratch repo elsewhere (a session's own clone) keeps its history
        other = self.ws / "mine"
        other.mkdir()
        self.assertEqual(self.wrapped("init", "-q", str(other)).returncode, 0)
        r = op("scratch-remove", str(other))
        self.assertIn("only a hook repo of the pre-commit framework's", r.stderr.decode())
        self.assertTrue((other / ".git" / "HEAD").exists())
        nested = self.scratch("outer") / "inner"
        nested.mkdir()
        self.assertEqual(self.wrapped("init", "-q", str(nested)).returncode, 0)
        self.assertIn("only a hook repo", op("scratch-remove", str(nested)).stderr.decode())

    def test_scratch_remove_answers_when_it_cant_and_holds_off_calls(self):
        d = self.scratch("repoY")
        key = os.path.realpath(d / ".git")
        op = lambda *a: self.as_project([PY, str(BIN / "broker_op.py"), *a])  # noqa: E731
        # a call running in it: nothing removed
        with self.broker.lock:
            self.broker.running[key] = 1
        r = op("scratch-remove", str(d))
        with self.broker.lock:
            del self.broker.running[key]
        self.assertIn("a git call is running", r.stderr.decode())
        self.assertTrue((d / ".git" / "HEAD").exists())
        # while it is removed, a call in it is refused
        (d / "x").write_text("x\n")
        with self.broker.lock:
            self.broker.removing.add(key)
        r = self.wrapped("add", "x", cwd=d)
        with self.broker.lock:
            self.broker.removing.discard(key)
        self.assertEqual(r.returncode, 2)
        self.assertIn("this repo is being removed", r.stderr.decode())
        # what can't be removed is said (an answer, never a dropped connection), and the record kept
        with mock.patch.object(git_broker, "remove_below", side_effect=PermissionError(1, "Operation not permitted")):
            r = op("scratch-remove", str(d))
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("couldn't be removed whole (Operation not permitted)", r.stderr.decode())
        self.assertIn(str(d.resolve() / ".git"), [x["git"] for x in self.records()])
        self.assertEqual(op("scratch-remove", str(d)).returncode, 0)
        self.assertFalse(os.path.lexists(d))

    def op(self, *a):
        return self.as_project([PY, str(BIN / "broker_op.py"), *a])

    def test_a_link_at_pre_commit_home_leads_nowhere(self):
        """A project-made link .brunna/pre-commit -> its own clones: a clone there is never removed through it."""
        clones = self.ws / "clones"
        clones.mkdir()
        mine = clones / "c"
        mine.mkdir()
        self.assertEqual(self.wrapped("init", "-q", str(mine)).returncode, 0)
        self.home_.parent.mkdir(parents=True, exist_ok=True)
        self.home_.symlink_to(clones)
        for path in (str(self.home_ / "c"), ".brunna/pre-commit/c"):
            with self.subTest(path):
                r = self.op("scratch-remove", path)
                self.assertIn("only a hook repo of the pre-commit framework's", r.stderr.decode())
        self.assertTrue((mine / ".git" / "HEAD").exists())

    def test_what_a_hook_repo_holds_of_git_keeps_it(self):
        outer = self.scratch("outer")
        inner = outer / "inner"
        inner.mkdir()
        self.assertEqual(self.wrapped("init", "-q", str(inner)).returncode, 0)
        r = self.op("scratch-remove", str(outer))
        self.assertIn("holds another repo or worktree (inner/.git)", r.stderr.decode())
        self.assertTrue((inner / ".git" / "HEAD").exists())
        # a linked worktree of the workspace's repo inside it
        other = self.scratch("other")
        r = self.wrapped("worktree", "add", "-q", "-b", "inwt", str(other / "wt"))
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.op("scratch-remove", str(other))
        self.assertIn("holds another repo or worktree", r.stderr.decode())
        self.assertTrue((other / "wt" / ".git").is_file())
        self.assertEqual(self.owner_git("worktree", "list").stdout.count("\n"), 2)
        # a gitdir file pointing there with its .git gone: still held (the admin dir says so)
        (other / "wt" / ".git").unlink()
        r = self.op("scratch-remove", str(other))
        self.assertIn("holds another repo or worktree", r.stderr.decode())
        # a .git in another case, anywhere below
        cased = self.scratch("cased")
        (cased / "a" / "b").mkdir(parents=True)
        (cased / "a" / "b" / ".Git").write_text("gitdir: /nowhere\n")
        self.assertIn("(a/b/.Git)", self.op("scratch-remove", str(cased)).stderr.decode())

    def test_a_replaced_git_dir_and_the_depth_cap(self):
        import shutil
        d = self.scratch("rep")
        shutil.rmtree(d / ".git")
        self.owner_git("init", "-q", str(d), cwd=self.tmp)   # another .git at the recorded path
        r = self.op("scratch-remove", str(d))
        self.assertIn("git dir was replaced since the platform recorded it", r.stderr.decode())
        self.assertTrue((d / ".git" / "HEAD").exists())
        deep = self.scratch("deep")
        (deep / "1" / "2" / "3" / "4" / "5").mkdir(parents=True)
        (deep / "1" / "2" / "3" / "4" / "5" / "x").write_text("x")
        with mock.patch.object(git_broker, "REMOVE_DEPTH", 3):
            r = self.op("scratch-remove", str(deep))
        self.assertIn("couldn't be removed whole (too deep)", r.stderr.decode())
        self.assertTrue((deep / "1" / "2" / "3" / "4" / "5" / "x").exists(), "nothing removed: checked first")
        self.assertIn(str(deep.resolve() / ".git"), [x["git"] for x in self.records()])

    def test_the_record_dropped_is_exactly_the_removed_repos(self):
        import json
        d = self.scratch("exact")
        f = self.state / "git-broker" / "pa" / "repos.json"
        recs = json.loads(f.read_text())["repos"]
        mine = next(r for r in recs if r["git"] == str(d.resolve() / ".git"))
        f.write_text(json.dumps({"repos": [*recs, {**mine, "ino": mine["ino"] + 1}]}))   # a stale twin
        self.assertEqual(self.op("scratch-remove", str(d)).returncode, 0)
        left = [r for r in self.records() if r["git"] == str(d.resolve() / ".git")]
        self.assertEqual([r["ino"] for r in left], [mine["ino"] + 1])

    def test_real_calls_are_counted_while_they_run(self):
        import threading
        d = self.scratch("busy")
        key = os.path.realpath(d / ".git")
        started, release, seen = threading.Event(), threading.Event(), []
        real = git_broker.Broker.config_op

        def held(b, conn, ctx, call):
            seen.append(dict(b.running))
            started.set()
            release.wait(30)
            return real(b, conn, ctx, call)
        out = {}
        with mock.patch.object(git_broker.Broker, "config_op", held):
            th = threading.Thread(target=lambda: out.update(r=self.wrapped("config", "user.name", "x", cwd=d)))
            th.start()
            self.assertTrue(started.wait(30))
            r = self.op("scratch-remove", str(d))
            release.set()
            th.join(60)
        self.assertEqual(seen[0].get(key), 1)
        self.assertIn("a git call is running", r.stderr.decode())
        self.assertEqual(out["r"].returncode, 0)
        self.assertNotIn(key, self.broker.running)
        # init is counted by the place of the repo it makes, before it is made
        made = []
        real_make = git_broker.Broker.make_repo

        def make(b, project, path, check=None):
            made.append(dict(b.running))
            return real_make(b, project, path, check)
        target = self.home_ / "fresh"
        with mock.patch.object(git_broker.Broker, "make_repo", make):
            self.assertEqual(self.wrapped("init", "-q", str(target)).returncode, 0)
        self.assertEqual(made[0].get(os.path.realpath(self.home_) + "/fresh/.git"), 1)
        self.assertEqual(self.broker.running, {})

    def test_a_gone_scratch_repos_record_is_dropped_when_the_next_is_made(self):
        import shutil
        gone = self.scratch("gone")
        self.assertIn(str(gone.resolve() / ".git"), [x["git"] for x in self.records()])
        shutil.rmtree(gone)   # as the owner, or a removal the platform didn't see
        self.scratch("next")
        gits = [x["git"] for x in self.records()]
        self.assertNotIn(str(gone.resolve() / ".git"), gits)
        self.assertIn(str((self.home_ / "next").resolve() / ".git"), gits)
        self.assertIn(str(self.ws.resolve() / ".git"), gits, "the workspace's record stays")



class PolicyEnv(unittest.TestCase):
    """PRE_COMMIT_HOME reaches a switched-on project's hooks, services and jobs from policy()'s env through
    sandboxed-run (in process: the adapter's exec replaced by a probe of the environment it would hand on)."""

    def test_sandboxed_run_hands_on_pre_commit_home(self):
        import importlib.machinery
        import importlib.util
        import isolation
        loader = importlib.machinery.SourceFileLoader("sandboxed_run_pc", str(BIN / "sandboxed-run"))
        spec = importlib.util.spec_from_loader("sandboxed_run_pc", loader)
        sr = importlib.util.module_from_spec(spec)
        loader.exec_module(sr)
        tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(__import__("shutil").rmtree, tmp, ignore_errors=True)
        # sandboxed-run changes into the project's folder: back to where the run was before the folder goes (cleanups
        # run last first), or every later module in a one-process run has no working folder
        self.addCleanup(os.chdir, os.getcwd())
        got = {}
        for name, enforce in (("on", {"sandbox": True, "git": "platform"}), ("off", {"sandbox": True})):
            (tmp / name).mkdir()
            doc = {"name": name, "paths": {"workspace": str(tmp / name)}, "enforce": enforce}
            with mock.patch.dict(os.environ, {}), mock.patch.object(isolation, "can_sandbox", lambda: None), \
                    mock.patch.object(isolation, "unmet", lambda pol: None), \
                    mock.patch.object(sr.hubconf, "projects", lambda: {name: doc}), \
                    mock.patch.object(isolation, "exec_service",
                                      lambda *a, **k: got.__setitem__(name, dict(os.environ))):
                sr.main(["--project", name, "--cwd", str(tmp / name), "--", "true"])
        self.assertEqual(got["on"].get("PRE_COMMIT_HOME"), str(tmp / "on" / ".brunna" / "pre-commit"))
        self.assertNotIn("PRE_COMMIT_HOME", got["off"])


if __name__ == "__main__":
    unittest.main()
