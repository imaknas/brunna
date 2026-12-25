"""agenthub test (bin/test-runner.py; docs/design/test-waiting.md B4) on a real git repo with its own config, state
and registry index: what it exports, what a tier sees, results and hits, failures with their complete output, and
that nothing a tier started outlives it.

    bin/py -m unittest discover -s tests
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
RUNNER = ROOT / "bin" / "test-runner.py"
sys.path.insert(0, str(ROOT / "bin"))
import names  # noqa: E402
PY = os.environ.get("AGENT_HUB_PYTHON") or os.environ.get("BRUNNA_PYTHON") or sys.executable
import isolation  # noqa: E402
_ADAPTER = isolation.adapter()
# this test process inside some sandbox already (a session's): the wrap tests can't show anything here
ALREADY_CONFINED = bool(_ADAPTER and getattr(_ADAPTER[1], "confined_now", lambda m=False: False)(True))
# (projects_refused: on Linux, also no user namespace for the protected files' binds)
SANDBOX_HERE = isolation.projects_refused() is None and not ALREADY_CONFINED


class Runner(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        for d in ("home", "config/projects", "state/shared/registry", "bus"):
            (self.tmp / d).mkdir(parents=True)
        (self.tmp / "config" / "hub.json").write_text(json.dumps({"bus_dir": str(self.tmp / "bus"),
                                                                  "registry_dir": "projects"}))
        self.env = {**{k: v for k, v in os.environ.items() if not k.startswith(("BRUNNA_", "AGENT_HUB_", "GIT_"))},
                    "AGENT_HUB_PYTHON": PY, "HOME": str(self.tmp / "home"), "GIT_CONFIG_GLOBAL": "/dev/null",
                    "AGENT_HUB_CONFIG": str(self.tmp / "config"), "AGENT_HUB_STATE": str(self.tmp / "state"),
                    "AGENT_HUB_DATA": str(self.tmp / "data"), "AGENT_HUB_SECRETS": str(self.tmp / "secrets"),
                    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                    "GIT_COMMITTER_EMAIL": "t@t", "AGENT_HUB_LANG_UI": "en"}
        self.ws = self.tmp / "ws"
        self.git(self.tmp, "init", "-q", "-b", "main", str(self.ws))
        (self.ws / "check.sh").write_text("test -f ok\n")
        (self.ws / "ok").write_text("")
        self.git(self.ws, "add", "-A")
        self.git(self.ws, "commit", "-q", "-m", "a")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def git(self, cwd, *args):
        r = subprocess.run(["git", "-C", str(cwd), *args], env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def declare(self, **doc):
        """The validated registry index, as registry.refresh would write it (a v1 entry, or a v2 one)."""
        d = {"v": 1, "name": "demo", "paths": {"workspace": str(self.ws)}, **doc}
        (self.tmp / "state" / "shared" / "registry" / "index.json").write_text(json.dumps({"v": 1, "projects": {"demo": d}}))

    def run_(self, *args, cwd=None, **env):
        return subprocess.run([PY, str(RUNNER), *args], cwd=cwd or self.ws, env={**self.env, **env},
                              capture_output=True, text=True, timeout=120)

    def test_v1_runtime_test_runs_hits_and_reruns_on_a_change(self):
        self.declare(runtime={"test": "sh check.sh"})
        (self.tmp / "services" / "demo").mkdir(parents=True)
        r = self.run_("--when", "nightly")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("demo/full passed", r.stdout)
        r = self.run_("--when", "nightly")
        self.assertIn("already passed", r.stdout)
        (self.ws / "new.txt").write_text("uncommitted")
        r = self.run_("--when", "nightly")
        self.assertIn("demo/full passed", r.stdout, "an uncommitted change is a new tree")
        self.assertEqual(list((names.resolve(self.ws, "product", ".{}") / "test").iterdir()), [], "run folders are removed")
        self.assertIn("/.brunna/", (self.ws / ".git" / "info" / "exclude").read_text().splitlines())
        self.assertEqual(self.git(self.ws, "status", "--porcelain", "--untracked-files=all"), "?? new.txt",
                         "the run folder is not an untracked file")

    def test_run_log_records_runs_and_hits_with_their_caller(self):
        """B7's measurements: every tier per invocation, hits included, beside the store; a hit leaves the store as
        it was (a pass's age is the store's alone)."""
        self.declare(v=2, tests=[{"tier": "full", "run": "sh check.sh", "when": ["merge", "commit"]}])
        self.assertEqual(self.run_("--tier", "full", AGENTHUB_TEST_CALLER="merge-branch").returncode, 0)
        store = names.repo_dir(self.ws / ".git") / "test-results.jsonl"
        before = store.read_text()
        self.assertEqual(self.run_("--tier", "full").returncode, 0)
        self.assertEqual(store.read_text(), before, "a hit writes nothing to the store")
        self.git(self.ws, "add", "-A")
        (self.ws / "ok").unlink()
        self.git(self.ws, "add", "-A")
        self.assertEqual(self.run_("--index", "--tier", "full", AGENTHUB_TEST_CALLER="anything else").returncode, 1)
        log = [json.loads(x) for x in (names.repo_dir(self.ws / ".git") / "test-runs.jsonl").read_text().splitlines()]
        self.assertEqual([(r["result"], r["caller"], r["source"]) for r in log],
                         [("pass", "merge-branch", "worktree"), ("hit", "session", "worktree"),
                          ("fail", "commit-gate", "index")])
        self.assertEqual({r["project"] + "/" + r["tier"] for r in log}, {"demo/full"})
        self.assertTrue(all(r["total"] >= r["secs"] >= 0 and r["run"] and r["tree"] for r in log))
        self.assertEqual(len({r["run"] for r in log}), 3)

    def tier_tmpdir(self, env=None, **doc):
        """The run, and the TMPDIR its tier saw (None: no tier ran)."""
        out = self.ws / ".git" / "tmpdir-was"   # where a sandboxed tier may write (not the test's temp folder: under
        # `brunna test` that is the private one, which no sandbox reaches), and outside the tested tree
        # the path is in the command, not an env: input (a sandboxed project's aren't passed)
        self.declare(v=2, tests=[{"tier": "t", "when": ["merge"], "run": f'echo "$TMPDIR" > "{out}" && echo x > "$TMPDIR/f"'}], **doc)
        out.unlink(missing_ok=True)
        r = self.run_("--tier", "t", "--force", **(env or {}))
        return r, pathlib.Path(out.read_text().strip()) if out.exists() else None

    def counted(self):
        """A sandboxed project whose one tier counts its runs (in its own git dir, which its sandbox writes)."""
        ran = self.ws / ".git" / "ran"
        # and fails if it was handed the relay: its variable, or any pipe beyond its own three descriptors
        leak = 'env | grep -q TIER_RELAY_FDS && exit 7; for n in $(seq 3 64); do [ -p /dev/fd/$n ] && exit 8; done; '
        self.declare(v=2, enforce={"sandbox": True},
                     tests=[{"tier": "t", "when": ["merge"], "run": leak + f'echo x >> "{ran}"'}])
        return ran

    def runs(self, ran):
        return len(ran.read_text().splitlines()) if ran.exists() else 0

    @unittest.skipUnless(SANDBOX_HERE, "needs this machine's sandbox adapter, outside any sandbox")
    def test_a_pass_in_the_projects_own_git_dir_is_no_hit_for_a_run_started_outside_its_sandbox(self):
        """Open point E (docs/design/git-broker.md): the repo's store is the project's to write; a run the platform
        starts takes hits only from the platform's own."""
        ran = self.counted()
        platform = self.tmp / "state" / "test-results" / "demo.jsonl"
        repo = names.repo_dir(self.ws / ".git") / "test-results.jsonl"
        r = self.run_("--tier", "t")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.runs(ran), 1)
        kept = [json.loads(x) for x in platform.read_text().splitlines()]
        self.assertEqual([(x["project"], x["tier"], x["ok"], x["moment"]) for x in kept], [("demo", "t", True, "merge")])
        # the inner run also left its word in the repo's store, for the project's own runs inside its sandbox
        self.assertIn(kept[0]["key"], repo.read_text())
        r = self.run_("--tier", "t")
        self.assertIn("already passed", r.stdout, "the platform's own pass is a hit")
        self.assertEqual(self.runs(ran), 1)
        # what the project can write: a pass for this very key in its git dir. Without the platform's, no hit
        platform.unlink()
        r = self.run_("--tier", "t")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("already passed", r.stdout)
        self.assertEqual(self.runs(ran), 2, "the tier ran again")

    @unittest.skipUnless(sys.platform == "darwin" and SANDBOX_HERE,
                         "Seatbelt: an unmarked run in the sandbox is told confined (Landlock can't tell its own)")
    def test_a_run_inside_the_projects_sandbox_keeps_the_repos_store(self):
        """A session's own run (already confined): it can't reach the platform's store, and takes the project's own
        claims, as everything else it decides is the project's."""
        ran = self.counted()
        platform = self.tmp / "state" / "test-results" / "demo.jsonl"
        argv = isolation.wrap("demo", self.ws, [PY, str(RUNNER), "--tier", "t"])
        env = {**self.env, "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"}
        for n in (1, 1):
            r = subprocess.run(argv, cwd=self.ws, env=env, capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(self.runs(ran), n)
        self.assertIn("already passed", r.stdout, "its own earlier pass")
        self.assertFalse(platform.exists(), "nothing written where only the platform writes")

    def test_a_tiers_temp_folder_is_private_and_goes_with_the_run(self):
        """Tests execute what they write there: in the system's temp folder a sandboxed project's process ran its code as the user."""
        r, tmp = self.tier_tmpdir()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(tmp.is_relative_to(self.tmp / "secrets" / "tmp"), tmp)
        self.assertEqual(list((self.tmp / "secrets" / "tmp").iterdir()), [], "removed with the run")

    def test_no_private_folder_is_a_failed_run_not_the_systems_folder(self):
        (self.tmp / "secrets").write_text("in the way")
        r, tmp = self.tier_tmpdir()
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIsNone(tmp, "no tier ran")
        self.assertIn("private temp folder", r.stderr)

    def test_a_private_folder_inside_a_repo_is_refused(self):
        """The old layout's <hub>/.secrets: tests that strip the git ceiling would find that repo."""
        r, tmp = self.tier_tmpdir(env={"AGENT_HUB_SECRETS": str(self.ws / ".secrets")})
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIsNone(tmp, "no tier ran")
        self.assertIn("move-instance", r.stderr)

    def test_a_sandboxed_projects_run_keeps_it_in_its_own_folder(self):
        """Its sandbox can't reach the private folder, and the system's would let another project's process into this one's sandbox."""
        if (why := isolation.projects_refused()):   # its tiers are refused before anything else is said
            self.skipTest(why)
        r, tmp = self.tier_tmpdir(enforce={"sandbox": True})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(tmp.is_relative_to(names.resolve(self.ws, "product", ".{}") / "test"), tmp)
        self.assertFalse(tmp.exists(), "removed with the run")
        self.assertFalse((self.tmp / "secrets").exists(), "the private folder isn't asked for")

    PROBE = 'if cat "{canary}" >/dev/null 2>&1; then echo as-starter; else echo sandboxed; fi > "{out}"'

    def sandbox_probe(self, tier_when=("merge",), **doc):
        """A sandboxed project whose tier reports whether it could read the platform's state (every sandbox denies it;
        the owner can read it). Paths in the command: a sandboxed project's env: inputs aren't passed."""
        canary = self.tmp / "state" / "canary.txt"
        canary.write_text("platform state\n")
        out = self.ws / ".git" / "probe-out"   # as tier_tmpdir's
        self.declare(v=2, enforce={"sandbox": True},
                     tests=[{"tier": "t", "when": list(tier_when), "run": self.PROBE.format(canary=canary, out=out)}], **doc)
        return out

    @unittest.skipUnless(SANDBOX_HERE, "needs this machine's sandbox adapter, outside any sandbox")
    def test_a_sandboxed_projects_tiers_run_in_its_sandbox_whoever_starts_them(self):
        """r2 B3 (docs/design/git-config-fence.md): the project's own commands never run with the starter's authority."""
        out = self.sandbox_probe()
        r = self.run_("--tier", "t", "--force")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(out.read_text().strip(), "sandboxed")
        # the positive control: the same tier of a project that isn't sandboxed runs as the starter and reads it
        idx = self.tmp / "state" / "shared" / "registry" / "index.json"
        doc = json.loads(idx.read_text())
        doc["projects"]["demo"].pop("enforce")
        idx.write_text(json.dumps(doc))
        r = self.run_("--tier", "t", "--force")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(out.read_text().strip(), "as-starter")

    @unittest.skipUnless(SANDBOX_HERE, "needs this machine's sandbox adapter, outside any sandbox")
    def test_the_owners_commit_runs_a_sandboxed_projects_tiers_in_its_sandbox(self):
        """The commit gate's hook, as the owner's own `git commit` starts it from a terminal or an editor."""
        out = self.sandbox_probe(("commit",))
        hook = self.ws / ".git" / "hooks" / "pre-commit"
        hook.write_text(f"#!/bin/sh\nexec '{PY}' '{RUNNER}' --index --when commit\n")
        hook.chmod(0o755)
        (self.ws / "more.txt").write_text("x")
        self.git(self.ws, "add", "more.txt")
        r = subprocess.run(["git", "-C", str(self.ws), "commit", "-q", "-m", "b"], env=self.env,
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(out.read_text().strip(), "sandboxed")

    @unittest.skipUnless(SANDBOX_HERE, "needs this machine's sandbox adapter, outside any sandbox")
    def test_the_starters_environment_stays_out(self):
        """Review F2: neither an env: input nor the environment sandboxed-run is started with hands the tier a token
        from the owner's shell."""
        out = self.ws / ".git" / "leak"
        self.declare(v=2, enforce={"sandbox": True}, inputs=["env:OWNER_TOKEN"],
                     tests=[{"tier": "t", "when": ["merge"], "run": f'echo "tok=$OWNER_TOKEN" > "{out}"'}])
        r = self.run_("--tier", "t", "--force", OWNER_TOKEN="s3cret-from-owner-shell")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(out.read_text().strip(), "tok=")
        self.assertIn("OWNER_TOKEN: env inputs aren't passed", r.stdout)

    def test_the_repos_own_pointers_dont_decide_which_project_it_is(self):
        """Review F1: a sandboxed project points its .git/commondir at another project's git dir; the run is still
        its own (by folder), and it refuses rather than run the other project's tiers or as the starter."""
        ws2 = self.tmp / "ws2"
        self.git(self.tmp, "init", "-q", "-b", "main", str(ws2))
        (ws2 / "x").write_text("x")
        self.git(ws2, "add", "-A")
        self.git(ws2, "commit", "-q", "-m", "b")
        canary = self.tmp / "state" / "canary.txt"
        canary.write_text("platform state\n")
        out = self.ws / "probe-out"
        (self.tmp / "state" / "shared" / "registry" / "index.json").write_text(json.dumps({"v": 1, "projects": {
            "demo": {"v": 2, "name": "demo", "paths": {"workspace": str(self.ws)}, "enforce": {"sandbox": True},
                     "tests": [{"tier": "t", "when": ["merge"], "run": "true"}]},
            "other": {"v": 2, "name": "other", "paths": {"workspace": str(ws2)},
                      "tests": [{"tier": "t", "when": ["merge"], "run": self.PROBE.format(canary=canary, out=out)}]}}}))
        (self.ws / ".git" / "commondir").write_text(str(ws2 / ".git") + "\n")
        r = self.run_("--tier", "t", "--force")
        # refused either way: inside the sandbox git can't reach the other repo, or it can and the repo isn't its own
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertFalse(out.exists(), "the other project's tier didn't run")

    def test_a_checkout_outside_the_projects_folders_is_refused(self):
        """A worktree a tool keeps in its own folder (Codex's app does) is out of the project's sandbox's reach: said
        plainly, nothing run, rather than a failure inside the sandbox."""
        out = self.sandbox_probe()
        wt = self.tmp / "toolhome" / "worktrees" / "w1"
        self.git(self.ws, "worktree", "add", "-q", "--detach", str(wt))
        r = self.run_("--tier", "t", "--force", cwd=wt)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("outside its folders", r.stderr)
        self.assertFalse(out.exists())

    def test_an_unsandboxed_project_inside_a_sandboxed_ones_folders_is_refused_and_told_why(self):
        """Review 2 nit: said as what it is, not as a repo that isn't its own."""
        if (why := isolation.projects_refused()):   # its tiers are refused before anything else is said
            self.skipTest(why)
        inner = self.ws / "inner"
        self.git(self.ws, "init", "-q", "-b", "main", str(inner))
        (inner / "check.sh").write_text("true\n")
        self.git(inner, "add", "-A")
        self.git(inner, "commit", "-q", "-m", "a")
        tiers = [{"tier": "t", "run": "sh check.sh", "when": ["merge"]}]
        projects = {"demo": {"v": 2, "name": "demo", "paths": {"workspace": str(self.ws)}, "enforce": {"sandbox": True},
                             "tests": tiers},
                    "inner": {"v": 2, "name": "inner", "paths": {"workspace": str(inner)}, "tests": tiers}}
        (self.tmp / "state" / "shared" / "registry" / "index.json").write_text(json.dumps({"v": 1, "projects": projects}))
        r = self.run_("--tier", "t", "--force", cwd=inner)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("isn't sandboxed, but this checkout", r.stderr)
        self.assertIn("demo's folders", r.stderr)

    @unittest.skipUnless(sys.platform == "darwin" and SANDBOX_HERE, "a permissive Seatbelt profile: macOS")
    def test_some_other_sandbox_is_not_the_projects(self):
        """Review F4: under a permissive profile the platform's state is readable, so the run is wrapped; inside a
        profile sandboxed-run can't apply its own here or can, but the tier never runs as the starter."""
        out = self.sandbox_probe()
        r = subprocess.run(["/usr/bin/sandbox-exec", "-p", "(version 1)(allow default)", PY, str(RUNNER), "--tier", "t",
                            "--force"], cwd=self.ws, env=self.env, capture_output=True, text=True, timeout=120)
        if r.returncode == 0:
            self.assertEqual(out.read_text().strip(), "sandboxed")
        else:   # measured: sandbox-exec can't apply a profile inside this one
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn("nothing was run", r.stderr)
            self.assertNotIn("service or job", r.stderr)
            self.assertFalse(out.exists())

    @unittest.skipIf(ALREADY_CONFINED, "this process already runs in a sandbox")
    def test_a_forged_wrapped_mark_is_refused_not_trusted(self):
        """The inner run's mark only stops a loop: outside a sandbox it refuses, it never skips the wrap."""
        out = self.sandbox_probe()
        r = self.run_("--tier", "t", "--force", **{names.env_names("TEST_WRAPPED")[1]: "1"})
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("nothing was run", r.stderr)
        self.assertFalse(out.exists())

    def test_a_project_whose_jobs_are_exempt_runs_as_the_user_in_the_private_folder(self):
        """service_sandbox_exempt: its nightly tiers run as the user, so not in a folder its own sandboxed sessions write; a session of it,
        sandboxed, can't have the private folder and takes the run folder."""
        cfg = self.tmp / "config" / "hub.json"
        cfg.write_text(json.dumps({**json.loads(cfg.read_text()), "service_sandbox_exempt": ["demo"]}))
        r, tmp = self.tier_tmpdir(enforce={"sandbox": True})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(tmp.is_relative_to(self.tmp / "secrets" / "tmp"), tmp)
        (self.tmp / "secrets").rename(self.tmp / "secrets-gone")
        (self.tmp / "secrets").write_text("as a sandbox finds it: no way in")
        r, tmp = self.tier_tmpdir(enforce={"sandbox": True})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(tmp.is_relative_to(names.resolve(self.ws, "product", ".{}") / "test"), tmp)

    def test_the_temp_folder_removed_is_the_one_made_not_one_a_file_names(self):
        """The run folder is in the project's workspace: a path written into it is the project's word, not the runner's."""
        victim = self.tmp / "users-own"
        victim.mkdir()
        (victim / "keep").write_text("x")
        self.declare(v=2, tests=[{"tier": "t", "when": ["merge"], "run": f"echo '{victim}' > ../tmpdir"}])
        r = self.run_("--tier", "t", "--force")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue((victim / "keep").exists(), "a folder named in the run folder was removed")
        self.assertEqual(list((self.tmp / "secrets" / "tmp").iterdir()), [], "the one made is gone")

    def test_failure_keeps_the_complete_output(self):
        self.declare(v=2, tests=[{"tier": "full", "run": "echo first-line; i=0; while [ $i -lt 100 ]; do echo $i; "
                                                         "i=$((i+1)); done; exit 3", "when": ["merge"]}])
        r = self.run_("--tier", "full")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        out = pathlib.Path(r.stdout.split("complete output: ")[1].splitlines()[0])
        self.assertIn("first-line", out.read_text(), "the whole output, not a tail")
        self.assertNotIn("first-line", r.stdout, "the terminal gets the tail")

    def test_what_a_tier_sees(self):
        self.declare(v=2, inputs=["env:WANTED"], tests=[{"tier": "env", "when": ["merge"], "run":
                     'test "$HOME" != "$CALLER_HOME" && test -z "$LEAKED" && test "$WANTED" = yes '
                     '&& test -z "$AGENT_HUB_STATE" && test -f ok && ! test -e .git'}])
        r = self.run_("--tier", "env", CALLER_HOME=self.env["HOME"], LEAKED="x", WANTED="yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_a_tier_cache_outlives_the_run(self):
        self.declare(v=2, tests=[{"tier": "c", "when": ["merge"], "run":
                                  'n=$(cat "$AGENTHUB_TIER_CACHE/n" 2>/dev/null || echo 0); echo $((n+1)) > "$AGENTHUB_TIER_CACHE/n"'}])
        self.run_("--tier", "c")
        self.run_("--tier", "c", "--force")
        self.assertEqual((names.repo_dir(self.ws / ".git") / "tier-cache" / "demo-c" / "n").read_text().strip(), "2")

    def test_rev_and_index(self):
        self.declare(v=2, tests=[{"tier": "full", "run": "test -f staged", "when": ["merge"]}])
        (self.ws / "staged").write_text("")
        self.git(self.ws, "add", "staged")
        self.assertEqual(self.run_("--tier", "full", "--index").returncode, 0)
        self.assertEqual(self.run_("--tier", "full", "--rev", "HEAD").returncode, 1, "HEAD has no staged file")

    def test_a_nightly_tier_may_run_longer_than_one_somebody_waits_for(self):
        """The scheduler's processes run in a lower class than the user's, so a nightly tier can take several times as
        long; the runner's own limits, shortened, on a real run."""
        self.declare(v=2, tests=[{"tier": "slow", "run": "sleep 3", "when": ["merge", "nightly"]}])
        short = ("import importlib.machinery, sys; sys.path.insert(0, sys.argv[1]); "
                 "m = importlib.machinery.SourceFileLoader('runner', sys.argv[2]).load_module(); "
                 "m.TIMEOUT, m.NIGHTLY_TIMEOUT = 1, 60; sys.exit(m.main(sys.argv[3:]))")
        for when, code in (("merge", 1), ("nightly", 0)):
            with self.subTest(when):
                r = subprocess.run([PY, "-c", short, str(ROOT / "bin"), str(RUNNER), "--when", when, "--tier", "slow", "--force"],
                                   cwd=self.ws, env=self.env, capture_output=True, text=True, timeout=120)
                self.assertEqual(r.returncode, code, r.stdout + r.stderr)
                self.assertEqual("(stopped: over" in r.stdout, code == 1, r.stdout)

    def test_nothing_it_started_outlives_it(self):
        pidfile = self.tmp / "pid"
        self.declare(v=2, inputs=["env:PIDFILE"], tests=[{"tier": "bg", "when": ["merge"],
                                                          "run": 'sleep 300 & echo $! > "$PIDFILE"; exit 0'}])
        r = self.run_("--tier", "bg", PIDFILE=str(pidfile))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        pid = int(pidfile.read_text())
        time.sleep(0.5)
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)

    def test_a_detached_server_doesnt_outlive_its_tier(self):
        """A server started in its own session (Playwright's webServer) left two running for days after the-crucible's
        nightly tiers (11-25): one whose parent already exited is found by its working folder in the run's tree."""
        pidfile = self.tmp / "pid"
        spawn = ("import os, subprocess, sys; p = subprocess.Popen(['sleep', '300'], start_new_session=True); "
                 "open(sys.argv[1], 'w').write(str(p.pid))")
        self.declare(v=2, inputs=["env:PIDFILE"], tests=[{"tier": "bg", "when": ["merge"],
                                                          "run": f'python3 -c "{spawn}" "$PIDFILE"; exit 0'}])
        r = self.run_("--tier", "bg", PIDFILE=str(pidfile))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        pid = int(pidfile.read_text())
        time.sleep(0.5)
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)

    def test_stop_takes_a_child_in_its_own_session_while_its_parent_lives(self):
        """The time limit's path: the tree is read before the first signal, so a child in another group goes too."""
        import importlib.util
        spec = importlib.util.spec_from_file_location("tr", ROOT / "bin" / "test-runner.py")
        tr = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tr)
        pidfile = self.tmp / "pid2"
        code = ("import subprocess, sys, time; p = subprocess.Popen(['sleep', '300'], start_new_session=True); "
                "open(sys.argv[1], 'w').write(str(p.pid)); time.sleep(300)")
        p = subprocess.Popen([sys.executable, "-c", code, str(pidfile)], start_new_session=True)
        for _ in range(50):
            if pidfile.exists() and pidfile.read_text():
                break
            time.sleep(0.1)
        child = int(pidfile.read_text())
        tr.stop(p, grace=1)
        p.wait(timeout=10)
        time.sleep(0.3)
        with self.assertRaises(ProcessLookupError):
            os.kill(child, 0)

    def test_only_affected_tiers_run_at_merge(self):
        self.git(self.ws, "checkout", "-q", "-b", "work")
        self.declare(v=2, code=["src/**"], tests=[{"tier": "full", "run": "true", "when": ["merge"]}])
        (self.ws / "docs.md").write_text("x")
        r = self.run_()
        self.assertIn("nothing to run", r.stdout, r.stderr)
        (self.ws / "src").mkdir()
        (self.ws / "src" / "a.py").write_text("x")
        r = self.run_()
        self.assertIn("demo/full passed", r.stdout)

    def test_config_inputs(self):
        """hub.json tests.config_inputs: a listed file is passed in by its variable (and keyed), a listed one that is
        missing fails the run, an unlisted name counts as absent (the test that needs it skips)."""
        names = self.tmp / "config" / "private-names.txt"
        tier = {"tier": "pn", "when": ["merge"], "run": 'test "$AGENT_HUB_PRIVATE_NAMES" = "$WANT"'}
        self.declare(v=2, inputs=["config:private-names.txt", "env:WANT"], tests=[tier])
        hub = {"bus_dir": str(self.tmp / "bus"), "registry_dir": "projects"}
        (self.tmp / "config" / "hub.json").write_text(json.dumps(hub))
        self.assertEqual(self.run_("--tier", "pn", WANT="").returncode, 0, "unlisted: not passed")
        hub["tests"] = {"config_inputs": [{"file": "private-names.txt", "env": "AGENT_HUB_PRIVATE_NAMES"}]}
        (self.tmp / "config" / "hub.json").write_text(json.dumps(hub))
        r = self.run_("--tier", "pn", WANT=str(names))
        self.assertEqual(r.returncode, 2, "listed but missing")
        self.assertIn("tests.config_inputs", r.stderr)
        names.write_text("secretproj\n")
        self.assertEqual(self.run_("--tier", "pn", WANT=str(names)).returncode, 0, "listed: passed in")

    def test_not_a_registered_repo(self):
        other = self.tmp / "other"
        self.git(self.tmp, "init", "-q", str(other))
        self.declare()
        r = self.run_(cwd=other)
        self.assertEqual(r.returncode, 2)


class SlotsTest(unittest.TestCase):
    """Worker slots (B5): read-only, no links followed, and a wait that always ends."""

    def setUp(self):
        import importlib.machinery
        import importlib.util
        loader = importlib.machinery.SourceFileLoader("test_runner_mod", str(RUNNER))
        self.mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
        loader.exec_module(self.mod)
        self.dir = pathlib.Path(tempfile.mkdtemp()) / "slots"

    def tearDown(self):
        shutil.rmtree(self.dir.parent, ignore_errors=True)

    def test_take_and_release(self):
        s = self.mod.Slots(self.dir)
        n = len(list(self.dir.glob("slot-*")))   # one per CPU: 2 on a small CI runner
        self.assertEqual(s.take(1), 1)
        other = self.mod.Slots(self.dir)
        # only the free ones; with none free a run still starts with one worker (test_all_held_starts_with_one_worker)
        self.assertEqual(other.take(n, wait=0.3), max(n - 1, 1), "only the free ones")
        other.release()
        s.release()

    def test_all_held_starts_with_one_worker(self):
        s = self.mod.Slots(self.dir)
        n = len(list(self.dir.glob("slot-*")))
        s.take(n)
        t0 = time.monotonic()
        self.assertEqual(self.mod.Slots(self.dir).take(1, wait=0.5), 1)
        self.assertLess(time.monotonic() - t0, 5)
        s.release()

    def test_planted_links_and_fifos_are_not_slots(self):
        self.dir.mkdir(parents=True)
        target = self.dir.parent / "target"
        target.write_text("keep")
        os.symlink(target, self.dir / "slot-00")
        os.mkfifo(self.dir / "slot-01")
        s = self.mod.Slots(self.dir)
        got = s.take(1000, wait=0.2)
        self.assertEqual(len(s.fds), len(list(self.dir.glob("slot-*"))) - 2)
        self.assertGreaterEqual(got, 1)
        self.assertEqual(target.read_text(), "keep")
        s.release()


class Wrapped(unittest.TestCase):
    def test_a_run_killed_by_a_signal_isnt_called_a_sandbox_that_couldnt_start(self):
        """Review 2 nit: the sandbox had started; the run stopped."""
        import importlib.machinery
        import importlib.util
        import io
        from contextlib import redirect_stderr
        loader = importlib.machinery.SourceFileLoader("test_runner_wrapped", str(RUNNER))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        m = importlib.util.module_from_spec(spec)
        loader.exec_module(m)
        err = io.StringIO()
        with redirect_stderr(err):
            code = m.run_wrapped("demo", ["/bin/sh", "-c", "kill -TERM $$"], {"PATH": "/usr/bin:/bin"})
        self.assertEqual(code, 1)
        self.assertIn("15", err.getvalue())
        self.assertNotIn("can't be done here", err.getvalue())


class Relay(unittest.TestCase):
    """The pipes between a run started outside a sandboxed project's sandbox and the run inside it (git-broker.md,
    "Open point E"): the outer believes only what the inner says on them, and nothing when it says nothing."""

    INNER = r"""
import json, os, sys
k, v = (int(x) for x in os.environ["TIER_RELAY_FDS"].split(","))
keys = json.loads(os.read(k, 1 << 20) or b"[]")
out = os.fdopen(v, "w")
for line in json.loads(sys.argv[1]):
    out.write(json.dumps(line).replace("SENT", keys[0] if keys else "") + "\n")
sys.exit(int(sys.argv[2]))
"""

    def setUp(self):
        import importlib.machinery
        import importlib.util
        loader = importlib.machinery.SourceFileLoader("test_runner_relay", str(RUNNER))
        self.m = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
        loader.exec_module(self.m)
        self.m._ = lambda msgid, **kw: msgid.format(**kw)   # the messages as written, whatever the UI language
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.store = self.m.tiers.Store(path=self.tmp / "demo.jsonl")

    def wrapped(self, lines, rc=0, keys=()):
        import io
        from contextlib import redirect_stderr
        err = io.StringIO()
        with redirect_stderr(err):
            code = self.m.run_wrapped("demo", [sys.executable, "-c", self.INNER, json.dumps(lines), str(rc)],
                                      {"PATH": "/usr/bin:/bin"}, relay=self.store, keys=set(keys), moment="merge")
        return code, err.getvalue()

    K = "a" * 64

    def test_a_run_that_says_nothing_passes_nothing(self):
        code, err = self.wrapped([])
        self.assertEqual(code, 2)
        self.assertIn("didn't report", err)

    def test_its_results_go_into_the_platforms_store(self):
        code, _err = self.wrapped([{"relay": 1}, {"key": self.K, "project": "demo", "tier": "t", "result": "pass",
                                                  "moment": "merge", "output": "/x.log"}])
        self.assertEqual(code, 0)
        self.assertTrue(self.store.passed(self.K))
        self.assertEqual(self.store.passing(), {self.K})

    def test_a_hit_it_wasnt_handed_is_a_refusal(self):
        code, err = self.wrapped([{"relay": 1}, {"key": self.K, "project": "demo", "tier": "t", "result": "hit"},
                                  {"key": "c" * 64, "project": "demo", "tier": "u", "result": "pass", "moment": "merge"}])
        self.assertEqual(code, 2)
        self.assertIn("wasn't handed over", err)
        self.assertEqual(self.store.records(), [], "no pass of a run whose word can't be taken")
        code, _err = self.wrapped([{"relay": 1}, {"key": "SENT", "project": "demo", "tier": "t", "result": "hit"}],
                                  keys=["b" * 64])
        self.assertEqual(code, 0, "a key it was handed")

    def test_another_projects_or_moments_result_isnt_taken(self):
        code, err = self.wrapped([{"relay": 1},
                                  {"key": self.K, "project": "other", "tier": "t", "result": "pass", "moment": "merge"},
                                  {"key": self.K, "project": "demo", "tier": "t", "result": "pass", "moment": "nightly"},
                                  {"key": "zz", "project": "demo", "tier": "t", "result": "pass", "moment": "merge"}])
        self.assertEqual(code, 0)
        self.assertEqual(self.store.records(), [])
        self.assertEqual(err.count("not taken"), 3)

    def test_a_run_that_never_said_hello_records_no_pass(self):
        code, _err = self.wrapped([{"key": self.K, "project": "demo", "tier": "t", "result": "pass",
                                    "moment": "merge"}], rc=1)
        self.assertEqual(code, 1)
        self.assertEqual(self.store.records(), [])

    def test_a_relay_that_cant_be_read_runs_nothing(self):
        with unittest.mock.patch.object(self.m, "_RELAY", "999,998"):
            with self.assertRaises(self.m.SetupError):
                self.m.relay_in("demo")

    def test_a_platform_store_that_cant_be_kept_runs_nothing(self):
        """Outside every sandbox: never the repo's store instead, which is the project's word."""
        (self.tmp / "file").write_text("")
        with unittest.mock.patch.object(self.m.hubconf, "test_results", lambda p: self.tmp / "file" / "x" / f"{p}.jsonl"), \
                unittest.mock.patch.object(self.m.isolation, "reads_blocked", lambda: False):
            with self.assertRaises(self.m.SetupError):
                self.m.platform_store("demo")

    def test_a_failed_run_still_records_its_failure(self):
        self.store.record(self.K, "demo", "t", True, "merge")
        code, _err = self.wrapped([{"relay": 1}, {"key": self.K, "project": "demo", "tier": "t", "result": "fail",
                                                  "moment": "merge"}], rc=1)
        self.assertEqual(code, 1)
        self.assertFalse(self.store.passed(self.K))


if __name__ == "__main__":
    unittest.main()


class SandboxedExport(unittest.TestCase):
    """A sandboxed project's run folder is in its own workspace, where its sandbox may create no control file at any
    depth: those are left out of the tested copy, and the pass is still recorded for the whole tree."""

    def setUp(self):
        import importlib.machinery
        import importlib.util
        loader = importlib.machinery.SourceFileLoader("test_runner_export", str(RUNNER))
        self.mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
        loader.exec_module(self.mod)
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.repo = self.tmp / "repo"
        for rel in ("src/a.py", ".claude/skills/x/SKILL.md", "sub/.claude/settings.json", ".mcp.json", "notclaude/b.py"):
            (self.repo / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / rel).write_text(rel)
        env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x", "GIT_COMMITTER_NAME": "t",
               "GIT_COMMITTER_EMAIL": "t@x"}
        for cmd in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "x"]):
            subprocess.run(["git", "-C", str(self.repo), *cmd], check=True, env=env, capture_output=True)

    def files(self, run):
        return sorted(str(p.relative_to(run / "tree")) for p in (run / "tree").rglob("*") if p.is_file())

    def test_control_files_are_left_out_and_the_tree_id_is_the_whole_trees(self):
        whole = subprocess.run(["git", "-C", str(self.repo), "rev-parse", "HEAD^{tree}"], capture_output=True,
                               text=True, check=True).stdout.strip()
        for skip, want in (((), [".claude/skills/x/SKILL.md", ".mcp.json", "notclaude/b.py", "src/a.py",
                                 "sub/.claude/settings.json"]),
                           ([".claude", ".mcp.json"], ["notclaude/b.py", "src/a.py"])):
            with self.subTest(skip=skip):
                run = pathlib.Path(tempfile.mkdtemp(dir=self.tmp))
                self.assertEqual(self.mod.export(self.repo, "rev", "HEAD", run, skip), whole)
                self.assertEqual(self.files(run), want)

    def test_only_a_sandboxed_project_leaves_anything_out(self):
        self.assertEqual(self.mod.sandbox_controls({}), [])
        self.assertEqual(self.mod.sandbox_controls({"enforce": {"sandbox": False}}), [])
        import policy
        with unittest.mock.patch.object(policy, "protect", lambda: [{"name": ".claude", "tree": False}]):
            self.assertEqual(self.mod.sandbox_controls({"enforce": {"sandbox": True}}), [".claude"])


class ExportCharacterized(unittest.TestCase):
    """What export writes and which tree it names, pinned for the commit gate's move onto the git broker (git-broker.md,
    step 3): the tree id and the files of each source, computed by plain git in a copy of the repo."""

    ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@x",
           "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}

    def setUp(self):
        import importlib.machinery
        import importlib.util
        loader = importlib.machinery.SourceFileLoader("test_runner_export_c", str(RUNNER))
        self.mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
        loader.exec_module(self.mod)
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        patcher = unittest.mock.patch.dict(os.environ, self.ENV)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        self.git(self.repo, "init", "-q", "-b", "main")
        for rel in ("a.txt", "dir/b.txt", "c.txt"):
            (self.repo / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / rel).write_text(rel)
        self.git(self.repo, "add", "-A")
        self.git(self.repo, "commit", "-q", "-m", "x")
        # staged: a changed, d new; unstaged: c changed, e untracked
        (self.repo / "a.txt").write_text("staged change")
        (self.repo / "d.txt").write_text("staged new")
        self.git(self.repo, "add", "a.txt", "d.txt")
        (self.repo / "c.txt").write_text("unstaged change")
        (self.repo / "e.txt").write_text("untracked")

    def git(self, cwd, *args, env=None):
        return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True,
                              env={**os.environ, **(env or {})}).stdout.strip()

    def expected(self, source):
        """(tree id, {path: content}) by plain git in a copy, which may write what it likes."""
        copy = self.tmp / f"copy-{source}"
        shutil.copytree(self.repo, copy, symlinks=True)
        idx = {"GIT_INDEX_FILE": str(self.tmp / f"idx-{source}")}
        if source == "rev":
            tree = self.git(copy, "rev-parse", "HEAD^{tree}")
        elif source == "index":
            tree = self.git(copy, "write-tree")
        else:
            self.git(copy, "read-tree", "HEAD", env=idx)
            self.git(copy, "add", "-A", env=idx)
            tree = self.git(copy, "write-tree", env=idx)
        files = {}
        for line in self.git(copy, "ls-tree", "-r", "-z", tree).split("\0"):
            if line:
                meta, path = line.split("\t", 1)
                files[path] = self.git(copy, "cat-file", "blob", meta.split()[2])
        return tree, files

    def exported(self, run):
        return {str(p.relative_to(run / "tree")): p.read_text() for p in sorted((run / "tree").rglob("*")) if p.is_file()}

    def test_each_source_names_and_writes_the_tree_plain_git_does(self):
        for source in ("worktree", "index", "rev"):
            with self.subTest(source=source):
                tree, files = self.expected(source)
                run = pathlib.Path(tempfile.mkdtemp(dir=self.tmp))
                self.assertEqual(self.mod.export(self.repo, source, "HEAD" if source == "rev" else None, run), tree)
                self.assertEqual(self.exported(run), files)
        self.assertEqual(self.git(self.repo, "status", "--porcelain"), "M  a.txt\n M c.txt\nA  d.txt\n?? e.txt",
                         "the repo's index and worktree are as they were")

    def test_nothing_is_written_into_the_repo(self):
        def objects():
            return sorted(str(p.relative_to(self.repo / ".git" / "objects"))
                          for p in (self.repo / ".git" / "objects").rglob("*") if p.is_file())
        before, index = objects(), (self.repo / ".git" / "index").read_bytes()
        for source in ("worktree", "index", "rev"):
            with self.subTest(source=source):
                run = pathlib.Path(tempfile.mkdtemp(dir=self.tmp))
                self.mod.export(self.repo, source, "HEAD" if source == "rev" else None, run)
                self.assertEqual(objects(), before)
                self.assertEqual((self.repo / ".git" / "index").read_bytes(), index)

    def test_staged_bytes_are_tested_instead_of_the_repos_index(self):
        tree, files = self.expected("index")
        staged = (self.repo / ".git" / "index").read_bytes()
        self.git(self.repo, "reset", "-q")   # the repo's own index now differs from the bytes handed over
        run = pathlib.Path(tempfile.mkdtemp(dir=self.tmp))
        self.assertEqual(self.mod.export(self.repo, "index", None, run, index=staged), tree)
        self.assertEqual(self.exported(run), files)

    def test_its_own_git_is_never_the_platforms_wrapper(self):
        wrapper = ROOT / "bin" / "git-wrapper"
        with unittest.mock.patch.dict(os.environ, {"PATH": os.pathsep.join([str(wrapper), "/usr/bin", "/bin"])}):
            self.assertNotEqual(os.path.realpath(self.mod.real_git()), os.path.realpath(wrapper / "git"))
            self.assertTrue(os.path.realpath(self.mod.real_git()).startswith(("/usr/", "/bin/", "/Applications/",
                                                                                "/Library/", "/opt/")))


class ProjectNamed(unittest.TestCase):
    setUp, tearDown, git, declare, run_ = Runner.setUp, Runner.tearDown, Runner.git, Runner.declare, Runner.run_

    def test_a_folder_claimed_by_no_project_or_another_runs_nothing(self):
        self.declare(runtime={"test": "sh check.sh"})
        r = self.run_("--project", "other", "--when", "nightly")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("isn't other's", r.stderr)


class NoIndexYet(unittest.TestCase):
    def test_a_repo_with_no_index_exports_the_empty_tree(self):
        import importlib.machinery
        import importlib.util
        loader = importlib.machinery.SourceFileLoader("test_runner_noindex", str(RUNNER))
        mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
        loader.exec_module(mod)
        tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        env = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
        subprocess.run(["git", "init", "-q", str(tmp / "r")], check=True, env={**os.environ, **env})
        run = tmp / "run"
        run.mkdir()
        with unittest.mock.patch.dict(os.environ, env):
            self.assertEqual(mod.export(tmp / "r", "index", None, run), "4b825dc642cb6eb9a060e54bf8d69288fbee4904")
