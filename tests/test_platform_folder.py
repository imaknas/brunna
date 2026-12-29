"""A switched-on project's platform folder leaves its git dir (docs/design/git-broker.md, step 4): for a project whose git
goes through the platform (enforce.git: platform) every place a sandbox of it wrote under .git/<platform>/ is under
<top>/.brunna/, its sessions are rendered whole-tree denies on every .git and HEAD with no exception, and they run uv
with no cache; for every other project each path, rendering and environment is as before. Switching on refuses while
the platform's checked copy failed the session git fence.

    bin/py -m unittest tests.test_platform_folder
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import pathlib
import shutil
import sys
import tempfile
import unittest
from unittest import mock

BIN = pathlib.Path(__file__).resolve().parents[1] / "bin"
sys.path.insert(0, str(BIN))
import hubconf  # noqa: E402
import names  # noqa: E402
import policy  # noqa: E402
import runtime_claude as rc  # noqa: E402
import runtime_codex  # noqa: E402
import runtime_ports  # noqa: E402
import tiers  # noqa: E402
import who  # noqa: E402

ON = {"enforce": {"sandbox": True, "git": "platform"}}
OFF = {"enforce": {"sandbox": True}}
TOP = f".{names.current('product')}"
OLD = f".git/{names.current('repo_dir')}"


def load(path: pathlib.Path, name: str):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    m = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(m)
    return m


class Workspaces(unittest.TestCase):
    """Two registered projects: `on` (switched on) and `off` (sandboxed, not switched on)."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.ws = {n: self.tmp / n for n in ("on", "off")}
        for ws in self.ws.values():
            (ws / ".git").mkdir(parents=True)
        self.docs = {n: {"v": 2, "name": n, "paths": {"workspace": str(ws)}, **(ON if n == "on" else OFF)}
                     for n, ws in self.ws.items()}
        self.uv = lambda name: self.tmp / "cache" / "uv" / name
        for name, fn in (("projects", lambda: self.docs), ("uv_cache_root", self.uv)):
            p = mock.patch.object(hubconf, name, fn)
            p.start()
            self.addCleanup(p.stop)

    def pol(self, name: str) -> dict:
        return policy.policy(name, self.docs[name], {"projects": self.docs})


class Paths(Workspaces):
    def test_the_platform_folder(self):
        on, off = self.ws["on"], self.ws["off"]
        self.assertEqual(policy.platform_dir(on, self.docs["on"]), on / TOP)
        self.assertEqual(policy.platform_dir(off, self.docs["off"]), off / OLD)
        # a worktree: its own top for a switched-on project, its git dir for any other
        self.assertEqual(policy.platform_dir(on / "wt", self.docs["on"], on / ".git" / "worktrees" / "wt"), on / "wt" / TOP)
        self.assertEqual(policy.platform_dir(off / "wt", self.docs["off"], off / ".git" / "worktrees" / "wt"),
                         off / ".git" / "worktrees" / "wt" / names.current("repo_dir"))
        # found by a folder, through the registry
        self.assertEqual(policy.project_at(on / "sub")["name"], "on")
        self.assertIsNone(policy.project_at(self.tmp))

    def test_one_spelling_never_chosen_by_what_the_project_made(self):
        on = self.ws["on"]
        (on / f".{names.other('product')}").mkdir()
        self.assertEqual(policy.platform_dir(on, self.docs["on"]), on / TOP)
        # the registry lookup compares resolved paths, the nearest workspace first
        nested = on / "inner"
        nested.mkdir()
        self.docs["inner"] = {"v": 2, "name": "inner", "paths": {"workspace": str(nested)}}
        self.assertEqual(policy.project_at(nested / "x")["name"], "inner")
        import project_git
        self.assertEqual(project_git.project_at(nested / "x")[0], "inner")

    def test_the_owners_lock_refuses_a_link_at_the_platform_folder(self):
        import memory_paths
        import subprocess
        on = self.ws["on"]
        shutil.rmtree(on / ".git")
        subprocess.run(["git", "init", "-q", str(on)], check=True, capture_output=True)
        elsewhere = self.tmp / "elsewhere"
        elsewhere.mkdir()
        (on / TOP).symlink_to(elsewhere)
        with self.assertRaises(memory_paths.Blocked):
            with memory_paths._locked(on, on / TOP / names.REPO_LOCK):
                pass
        self.assertEqual(list(elsewhere.iterdir()), [], "nothing made through the link")
        (on / TOP).unlink()
        with memory_paths._locked(on, on / TOP / names.REPO_LOCK):
            self.assertTrue((on / TOP / names.REPO_LOCK).is_dir())
        self.assertFalse((on / TOP / names.REPO_LOCK).exists())

    def test_the_tool_caches(self):
        on = policy.cache_env(self.ws["on"], self.docs["on"])
        self.assertEqual(on["UV_CACHE_DIR"], str(self.uv("on")), "its own uv root, outside the workspace")
        self.assertEqual(on["PIP_CACHE_DIR"], str(self.ws["on"] / TOP / "cache" / "pip"))
        self.assertEqual(policy.cache_env(self.ws["off"], self.docs["off"])["UV_CACHE_DIR"],
                         str(self.ws["off"] / OLD / "cache" / "uv"))
        self.assertEqual(policy.cache_env(self.ws["off"]), policy.cache_env(self.ws["off"], self.docs["off"]))
        self.assertEqual(self.pol("on")["env"], {**policy.SANDBOX_ENV, **policy.cache_env(self.ws["on"], self.docs["on"]),
                                                 "PRE_COMMIT_HOME": str(self.ws["on"] / TOP / "pre-commit")})
        self.assertEqual(self.pol("off")["env"], {**policy.SANDBOX_ENV, **policy.cache_env(self.ws["off"])})

    def test_who_requests(self):
        self.assertEqual(who.folder_rel(self.ws["on"]), f"{TOP}/who")
        self.assertEqual(who.folder_rel(self.ws["off"]), f"{OLD}/who")

    def test_codex_session_tmp(self):
        self.assertEqual(runtime_codex.session_tmp(self.pol("on")), self.ws["on"] / TOP / "tmp")
        self.assertEqual(runtime_codex.session_tmp(self.pol("off")), self.ws["off"] / OLD / "tmp")

    def test_the_test_store_run_log_and_flaky_logs(self):
        common = self.ws["on"] / ".git"
        at = policy.platform_dir(self.ws["on"], self.docs["on"], common)
        self.assertEqual(tiers.Store(common, at=at).path, self.ws["on"] / TOP / "test-results.jsonl")
        self.assertEqual(tiers.RunLog(common, at).path, self.ws["on"] / TOP / "test-runs.jsonl")
        self.assertEqual(tiers.Store(common).path, common / names.current("repo_dir") / "test-results.jsonl")
        self.assertEqual(tiers.RunLog(common).path, common / names.current("repo_dir") / "test-runs.jsonl")
        flaky = at / "tier-cache" / "on-full"
        flaky.mkdir(parents=True)
        (flaky / "flaky.jsonl").write_text(json.dumps({"at": "x", "module": "m"}) + "\n")
        self.assertEqual(tiers.flaky_records(common, at), [{"at": "x", "module": "m", "tier": "on-full"}])
        self.assertEqual(tiers.flaky_records(common), [])

    def test_the_test_runners_environment(self):
        tr = load(BIN / "test-runner.py", "test_runner_platform_folder")
        for name, where in (("on", TOP), ("off", OLD)):
            with self.subTest(name):
                run = pathlib.Path(tempfile.mkdtemp(dir=self.tmp))
                with mock.patch.object(tr, "tier_tmp", lambda run, doc: str(run)):
                    env, _identity = tr.base_env(self.ws[name], run, False, self.docs[name])
                self.assertEqual(env["UV_CACHE_DIR"], str(self.uv("on")) if name == "on"
                                 else str(self.ws[name] / where / "cache" / "uv"))
                self.assertEqual(env["PLAYWRIGHT_BROWSERS_PATH"], str(self.ws[name] / where / "cache" / "playwright"))
                self.assertNotIn("UV_NO_CACHE", env)


class Rendering(Workspaces):
    def test_a_switched_on_projects_session_fence(self):
        sandbox, deny, _allow = rc.settings(self.pol("on"))
        ws = str(self.ws["on"])
        for spelled in rc._case_folds(".git"):
            self.assertIn(f"Edit(/{ws}/**/{spelled})", deny)
            self.assertIn(f"Edit(/{ws}/**/{spelled}/**)", deny)
        for spelled in rc._case_folds("HEAD"):
            self.assertIn(f"Edit(/{ws}/**/{spelled})", deny)
            self.assertNotIn(f"Edit(/{ws}/**/{spelled}/**)", deny, "a folder named HEAD isn't a tree deny")
        for root in rc.temp_roots():
            self.assertIn(f"Edit(/{root}/**/.git)", deny)
            self.assertIn(f"Edit(/{root}/**/HEAD)", deny)
        # nothing under a .git is in allowWrite, nor its uv root (the owner's "uv-via-runner": uv runs in the runner)
        self.assertFalse([w for w in sandbox["filesystem"]["allowWrite"] if "/.git" in str(w)])
        self.assertEqual(sandbox["filesystem"]["allowWrite"], list(self.pol("on")["write"]))
        root = str(self.uv("on"))
        self.assertNotIn(root, [os.path.expanduser(w) for w in self.pol("on")["write"]])
        # and denied whole to the file tools, which only denies hold (a git dir planted there, moved by the runner)
        whole = rc._edit(root, True)
        self.assertTrue(whole and all(r in deny for r in whole), whole)
        _s, off_deny, _a = rc.settings(self.pol("off"))
        self.assertFalse([r for r in off_deny if str(self.uv("off")) in r])

    def test_case_spellings_stay_out_of_the_shared_folds(self):
        self.assertEqual(len(rc._case_folds(".git")), 8)
        self.assertEqual(len(rc._case_folds("HEAD")), 16)
        self.assertEqual(rc._folds(".git"), [".git"])

    def test_nothing_changes_for_a_project_not_switched_on(self):
        pol = self.pol("off")
        self.assertIsNone(pol["git_fence"])
        self.assertEqual(rc._fence_rules(pol), [])
        sandbox, deny, _allow = rc.settings(pol)
        self.assertFalse([r for r in deny if ".git)" in r or r.endswith("/HEAD)")])
        self.assertEqual(sandbox["filesystem"]["allowWrite"], list(pol["write"]))

    def test_uv_runs_through_the_runner_only_for_a_switched_on_project(self):
        import git_broker
        import isolation
        with mock.patch.object(isolation, "cap_refusal", lambda cap, pol=None: None), \
                mock.patch.object(git_broker, "unsupported", lambda: None):   # a machine whose runner and broker can
            env = rc.session_env(self.pol("on"))
        self.assertEqual(env["UV_CACHE_DIR"], str(self.uv("on")))
        self.assertNotIn("UV_NO_CACHE", env)
        self.assertEqual(env["PATH"].split(":")[:2], [str(BIN / "git-wrapper"), str(BIN / "uv-wrapper")])
        self.assertEqual(sorted(p.name for p in (BIN / "uv-wrapper").iterdir()), ["uv"])
        self.assertIn("--cap uv -- uv", (BIN / "uv-wrapper" / "uv").read_text())
        self.assertNotIn("PATH", rc.session_env(self.pol("off")))
        run = self.pol("on")["runner_caps"]["uv"]
        cache = policy.cache_env(self.ws["on"], self.docs["on"])
        self.assertEqual((run["write"], run["network"]), ([str(self.uv("on"))], {"proxy": "uv.on"}))
        self.assertEqual(run["env"], {k: cache[k] for k in ("UV_CACHE_DIR", "UV_PYTHON_INSTALL_DIR", "UV_TOOL_DIR")} | policy.SANDBOX_ENV)
        self.assertEqual(policy.runner_allowlists(), {"uv.on": sorted(set(policy.DOMAINS))})
        self.assertNotIn("runner_caps", self.pol("off"))
        self.assertEqual(policy.implied_capabilities(self.docs["on"]), ["uv"])
        self.assertEqual(policy.implied_capabilities(self.docs["off"]), [])
        self.assertEqual(rc.session_env(self.pol("off"))["UV_CACHE_DIR"], str(self.ws["off"] / OLD / "cache" / "uv"))
        self.assertNotIn(str(self.uv("off")), [os.path.expanduser(w) for w in self.pol("off")["write"]])

    def test_another_project_never_reaches_its_uv_root(self):
        self.assertIn(self.uv("on"), self.pol("off")["other_projects"])
        self.assertNotIn(self.uv("on"), self.pol("on")["other_projects"])
        _sandbox, deny, _allow = rc.settings(self.pol("off"))
        self.assertIn(f"Edit(/{self.uv('on')}/**)", deny)

    def test_the_root_lies_outside_every_other_place_the_session_writes(self):
        """A deny under another root can't be narrowed (M9): the real root is under none of them."""
        root = hubconf.user_cache_dir() / names.current("product") / "uv" / "on"
        # each, unless this run put the home inside it (a throwaway test platform, a container's temp home)
        home = pathlib.Path.home()
        for other in [p for p in [*rc.temp_roots(), *policy.instance_dirs()] if not home.is_relative_to(p)] \
                + list(self.ws.values()):
            self.assertFalse(root.is_relative_to(pathlib.Path(other)), other)


class SwitchOn(unittest.TestCase):
    """Switching on needs, for each runtime its sessions may use, a recorded pass of every check that holds switched-on
    projects, made on the platform's code as it is now, for every binary its sessions may run, by that binary's digest
    (git-broker.md step 6d, "Step 4, Codex: what is left" slice 2): Codex's every install on the machine, Claude's
    checked copy. The owner's `brunna git-broker checks` runs what lacks one and records it by digest."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        import conformance
        import git_broker
        import runtime_store
        self.gb, self.conformance = git_broker, conformance
        self.claude = self.binary("claude", b"claude-2.1.400")
        entry = type("E", (), {"version": "2.1.400", "exe": self.claude})()
        self.codex = []   # Codex's installs: None can't be listed, else [(kind, path, version)]
        for target, name, value in ((runtime_store, "current", lambda rt: entry if rt == "claude" else None),
                                    (conformance, "_results", lambda: self.tmp / "results"),
                                    (hubconf, "STATE", self.tmp / "state"),
                                    (conformance, "code_digest", lambda rt: "code1"),
                                    (runtime_ports, "installed", lambda: ["claude"]),
                                    (runtime_ports, "platform_work", lambda: ["claude"]),
                                    (runtime_ports, "default_name", lambda: "claude"),
                                    (runtime_codex, "installs", self.codex_installs)):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.dict(os.environ, {"AGENT_HUB_LANG_UI": "en", "BRUNNA_LANG_UI": "en"})
        p.start()
        self.addCleanup(p.stop)

    def binary(self, name, body) -> pathlib.Path:
        f = self.tmp / "bin" / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(body)
        return f

    def codex_installs(self):
        if self.codex is None:
            return None
        return [{"kind": k, "path": str(p) if p else None, "version": v, "via": str(p or "/somewhere"),
                 **({"project": rest[0]} if rest else {})} for k, p, v, *rest in self.codex]

    def sha(self, path) -> str:
        return self.conformance.digest(path)

    def result(self, digest=None, code="code1", **checks):
        """The claude copy's version-keyed full result (what the nightly job records)."""
        f = self.conformance.results_file("claude", "2.1.400")
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"runtime": "claude", "version": "2.1.400", "digest": digest or self.sha(self.claude),
                                 "code": code, "checks": checks}))

    def test_only_a_recorded_pass_on_this_code_for_this_binary_counts(self):
        held = {"port": "control", "kind": "safety", "holds": runtime_ports.HOLDS_GIT_PLATFORM}
        got = self.gb.fence_check_gaps()
        self.assertEqual(len(got), 1, "no result recorded refuses too")
        self.assertIn("git-fence (not run)", got[0])
        for state in ("error", "not-checkable", "fail"):
            self.result(**{"git-fence": {**held, "state": state}})
            got = self.gb.fence_check_gaps()
            self.assertEqual(len(got), 1, state)
            self.assertIn(f"git-fence ({state})", got[0])
            self.assertIn("2.1.400", got[0])
            self.assertIn("brunna git-broker checks claude", got[0])
        self.result(**{"git-fence": {**held, "state": "pass"}, "control": {"kind": "safety", "state": "fail"}})
        self.assertEqual(self.gb.fence_check_gaps(), [], "another check's fail isn't this")
        self.result(code="older", **{"git-fence": {**held, "state": "pass"}})
        self.assertIn("passed on older code", self.gb.fence_check_gaps()[0])
        self.result(digest="0" * 64, **{"git-fence": {**held, "state": "pass"}})
        self.assertIn("git-fence (not run)", self.gb.fence_check_gaps()[0], "a result of another binary counts for nothing")

    def test_every_codex_install_needs_its_own_pass(self):
        npm = self.binary("codex-npm", b"codex 0.172.0")
        daemon = self.binary("codex-daemon", b"codex 0.174.0")
        same = self.binary("codex-store", b"codex 0.172.0")   # another copy of npm's binary: one digest
        with mock.patch.object(runtime_ports, "installed", lambda: ["claude", "codex"]):
            self.result(**{"git-fence": {"kind": "safety", "state": "pass", "holds": runtime_ports.HOLDS_GIT_PLATFORM}})
            self.codex = None
            got = self.gb.fence_check_gaps()
            self.assertTrue(any("installs of codex" in w and "can't be listed" in w for w in got), got)
            self.codex = []
            self.assertTrue(any("no copy of codex" in w for w in self.gb.fence_check_gaps()))
            self.codex = [("npm", npm, "0.172.0"), ("store", same, "0.172.0"), ("daemon", daemon, "0.174.0"),
                          ("app", None, None)]
            got = self.gb.fence_check_gaps()
            self.assertEqual(len([w for w in got if w.startswith("codex 0.172.0 at")]), 2, got)
            self.assertTrue(any(w.startswith("codex 0.174.0 at") for w in got), got)
            self.assertTrue(any("can't be found or read" in w for w in got), got)
            self.codex = self.codex[:3]
            # a pass recorded for npm's digest covers the store's copy of the same binary, never the daemon's
            for n in self.conformance.fence_checks("codex"):
                self.conformance.record_digest({"runtime": "codex", "version": "0.172.0", "digest": self.sha(npm),
                                                "checks": {n: {"state": "pass"}}})
            got = self.gb.fence_check_gaps()
            self.assertEqual([w for w in got if w.startswith("codex")], [w for w in got if "0.174.0" in w], got)
            self.assertEqual(len(got), 1, got)

    def test_a_projects_own_install_holds_that_project_alone_and_is_never_run_as_the_owner(self):
        """git-broker.md slice 5b (and the second design review's B-a): a binary in one project's node_modules counts
        for that project's switch alone, and `git-broker checks` never runs it as the owner."""
        import git_rebuild
        npm = self.binary("codex-npm", b"codex 0.172.0")
        planted = self.binary("codex-planted", b"whatever project a put there")
        with mock.patch.object(runtime_ports, "installed", lambda: ["claude", "codex"]):
            self.result(**{"git-fence": {"kind": "safety", "state": "pass", "holds": runtime_ports.HOLDS_GIT_PLATFORM}})
            for n in self.conformance.fence_checks("codex"):
                self.conformance.record_digest({"runtime": "codex", "version": "0.172.0", "digest": self.sha(npm),
                                                "checks": {n: {"state": "pass"}}})
            self.codex = [("npm", npm, "0.172.0"), ("project", planted, "0.160.0", "a")]
            self.assertEqual(self.gb.fence_check_gaps("b"), [], "a's install holds nothing of b's")
            got = self.gb.fence_check_gaps("a")
            self.assertEqual(len(got), 1, got)
            self.assertIn("a's own codex install", got[0])
            self.assertEqual(len(self.gb.fence_check_gaps()), 1, "with no project: every one")
            ran = []
            with mock.patch.object(self.conformance, "run", lambda *a, **k: ran.append(a) or {}):
                self.assertEqual(git_rebuild.checks_command(["codex"]), 1)
            self.assertEqual(ran, [], "never run as the owner")
            # the same binary as a machine copy that passed, at another path: counted by its digest, nothing to run
            copy = self.binary("codex-copy", b"codex 0.172.0")
            self.codex = [("npm", npm, "0.172.0"), ("project", copy, "0.172.0", "a")]
            self.assertEqual(self.gb.fence_check_gaps("a"), [])
            # a project's folders that can't be listed: said as that, for it alone
            self.codex = [("npm", npm, "0.172.0")]
            listing = self.codex_installs
            with mock.patch.object(runtime_codex, "installs", lambda: listing() + [
                    {"kind": "project", "path": None, "version": None, "via": None, "project": "a", "why": "boom"}]):
                got = self.gb.fence_check_gaps("a")
                self.assertEqual(len(got), 1, got)
                self.assertIn("a's folders can't be listed", got[0])
                self.assertEqual(self.gb.fence_check_gaps("b"), [])
            # in either order, and whatever listed it: a binary inside a sandboxed project's folders never runs as you
            ws = self.tmp / "ws-a"
            ws.mkdir()
            reached = ws / "node_modules" / ".bin" / "codex"
            reached.parent.mkdir(parents=True)
            reached.write_bytes(b"reached through the owner's PATH")
            fresh = self.binary("codex-fresh", b"codex 0.180.0")
            docs = {"a": {"name": "a", "paths": {"workspace": str(ws)}, "enforce": {"sandbox": True}}}
            for order in ([("path", reached, "0.180.0"), ("npm", npm, "0.172.0")],
                          [("project", fresh, "0.180.0", "a"), ("npm", fresh, "0.180.0")]):
                self.codex = order
                ran = []
                with mock.patch.object(hubconf, "projects", lambda: docs), \
                        mock.patch.object(self.conformance, "run", lambda rt, path, **k: ran.append(path) or
                                          {"digest": self.sha(path), "runtime": rt, "version": "0.180.0", "checks": {}}), \
                        mock.patch.object(self.conformance, "record_digest", lambda doc: None):
                    code = git_rebuild.checks_command(["codex"])
                self.assertNotIn(str(reached), ran, order)
                if order[0][0] == "project":
                    self.assertEqual(ran, [str(fresh)], "the machine's copy of the same binary runs, as the machine's")
                    self.assertEqual(code, 1, "its checks recorded nothing here (record_digest stood in)")

    def test_a_codex_found_counts_whatever_runtime_installed_says(self):
        self.result(**{"git-fence": {"kind": "safety", "state": "pass", "holds": runtime_ports.HOLDS_GIT_PLATFORM}})
        self.assertEqual(self.gb.fence_check_gaps(), [], "none found, none listed: only Claude's")
        daemon = self.binary("codex-daemon", b"codex 0.174.0")
        self.codex = [("daemon", daemon, "0.174.0")]
        self.assertEqual(runtime_ports.switch_runtimes(), ["claude", "codex"])
        self.assertTrue(any(w.startswith("codex 0.174.0 at") for w in self.gb.fence_check_gaps()))
        self.codex = None
        self.assertTrue(any("installs of codex" in w for w in self.gb.fence_check_gaps()), "can't list: never none")

    def test_not_ready_says_it(self):
        self.result(**{"git-fence": {"kind": "safety", "state": "fail", "holds": runtime_ports.HOLDS_GIT_PLATFORM}})
        with mock.patch.object(self.gb, "driver_gaps", lambda project, doc: []), \
                mock.patch.object(self.gb, "broker_gaps", lambda project: []), \
                mock.patch.object(self.gb, "owner_setting", lambda k: "explicit"):
            why = self.gb.not_ready("proj", {"name": "proj", **ON})
        self.assertTrue(any("git-fence" in w for w in why), why)

    def test_record_digest_keeps_the_other_checks_stamps_the_code_and_needs_a_digest(self):
        sha = self.sha(self.claude)
        self.conformance.record_digest({"runtime": "claude", "version": "2.1.400", "digest": sha,
                                        "checks": {"control": {"state": "pass"}}})
        self.conformance.record_digest({"runtime": "claude", "version": "2.1.400", "digest": sha,
                                        "checks": {"git-fence": {"state": "pass"}}})
        got = json.loads(self.conformance.digest_file("claude", sha).read_text())
        self.assertEqual({k: {f: x for f, x in v.items() if f != "at"} for k, v in got["checks"].items()},
                         {"control": {"state": "pass", "code": "code1"},
                                         "git-fence": {"state": "pass", "code": "code1"}})
        self.assertFalse(self.conformance.results_file("claude", "2.1.400").exists(), "the version's result untouched")
        for bad in (None, "d1", "../" + "0" * 61):
            with self.assertRaises(RuntimeError):
                self.conformance.record_digest({"runtime": "claude", "version": "2.1.400", "digest": bad,
                                                "checks": {"git-fence": {"state": "pass"}}})
        # the digest result over a version-keyed one of the same binary, each entry with its own code
        self.result(code="old", **{"git-fence": {"state": "fail"}, "other": {"state": "pass"}})
        got = self.conformance.digest_result("claude", sha, "code1")
        self.assertEqual({k: v for k, v in got["git-fence"].items() if k != "at"}, {"state": "pass", "code": "code1"})
        self.assertEqual({k: v for k, v in got["other"].items() if k != "at"}, {"state": "pass", "code": "old"})

    def test_the_newest_on_this_code_counts(self):
        sha = self.sha(self.claude)
        f = self.conformance.results_file("claude", "2.1.400")
        f.parent.mkdir(parents=True, exist_ok=True)

        def version_result(at, state, code):
            f.write_text(json.dumps({"runtime": "claude", "version": "2.1.400", "digest": sha, "code": code, "at": at,
                                     "checks": {"git-fence": {"state": state, "holds": runtime_ports.HOLDS_GIT_PLATFORM}}}))
        # the nightly job's not-checkable (no project switched on yet), then the owner's checks: the pass counts
        version_result("2026-12-07T01:00", "not-checkable", "code1")
        self.conformance.record_digest({"runtime": "claude", "version": "2.1.400", "digest": sha, "at": "2026-12-07T10:00",
                                        "checks": {"git-fence": {"state": "pass"}}})
        self.assertEqual(self.gb.fence_check_gaps(), [])
        # a later fail of the same code on the same binary: it counts, the older pass doesn't hide it
        version_result("2026-12-08T09:00", "fail", "code1")
        self.assertIn("git-fence (fail)", self.gb.fence_check_gaps()[0])
        # a later fail on older code doesn't outweigh a pass on this one
        version_result("2026-12-09T09:00", "fail", "older")
        self.assertEqual(self.gb.fence_check_gaps(), [])
        self.assertEqual(self.conformance.digest_result("claude", sha)["git-fence"]["state"], "fail", "no code: newest")

    def test_the_checks_command_runs_only_what_lacks_a_pass_once_per_binary(self):
        import git_rebuild
        npm = self.binary("codex-npm", b"codex 0.172.0")
        store = self.binary("codex-store", b"codex 0.172.0")
        self.codex = [("npm", npm, "0.172.0"), ("store", store, "0.172.0")]
        self.result(**{"control": {"state": "pass"}})
        asked = []

        def run(rt, exe, only=None, pair=None, named=None):
            asked.append((rt, exe, only, named))
            return {"runtime": rt, "version": "x", "digest": self.sha(exe),
                    "checks": {n: {"state": "pass", "reason": ""} for n in only}}
        with mock.patch.object(runtime_ports, "installed", lambda: ["claude", "codex"]), \
                mock.patch.object(self.conformance, "run", run), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(git_rebuild.checks_command([]), 0)
            self.assertEqual(asked[0], ("claude", str(self.claude), ["git-fence"], ["git-fence"]))
            self.assertEqual([a[1] for a in asked[1:]], [str(npm)], "npm's and the store's binary are one: run once")
            self.assertEqual(self.conformance.digest_result("claude", self.sha(self.claude))["git-fence"]["state"], "pass")
            self.assertEqual(self.gb.fence_check_gaps(), [])
            self.assertEqual(git_rebuild.checks_command(["claude", "codex"]), 0)
        self.assertEqual(len(asked), 2, "a pass isn't run again")

    def test_the_checks_command_fails_on_a_check_that_didnt_pass_or_a_binary_that_changed(self):
        import git_rebuild
        self.result()

        def run(rt, exe, only=None, pair=None, named=None):
            return {"runtime": rt, "version": "2.1.400", "digest": self.sha(exe),
                    "checks": {n: {"state": "not-checkable", "reason": "no room"} for n in only}}
        out = io.StringIO()
        with mock.patch.object(self.conformance, "run", run), contextlib.redirect_stdout(out):
            self.assertEqual(git_rebuild.checks_command(["claude"]), 1)
        self.assertIn("not-checkable", out.getvalue())
        self.assertIn("no room", out.getvalue())
        err = io.StringIO()
        with mock.patch.object(self.conformance, "run", lambda rt, exe, **k: {**run(rt, exe, **k), "digest": "f" * 64}), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            self.assertEqual(git_rebuild.checks_command(["claude"]), 1)
        self.assertIn("changed while the checks ran", err.getvalue())
        self.assertFalse(self.conformance.digest_file("claude", "f" * 64).exists(), "nothing recorded")


class BrokerAnswers(unittest.TestCase):
    """not_ready's probe (step 6d): both sockets answer with the broker's first frame, or it says why."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="b")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        import git_broker
        self.gb = git_broker
        for p in (mock.patch.object(hubconf, "projects", lambda: {"proj": {"name": "proj", **ON}}),
                  mock.patch.dict(os.environ, {"AGENT_HUB_LANG_UI": "en", "BRUNNA_LANG_UI": "en"})):
            p.start()
            self.addCleanup(p.stop)

    def serve(self, kinds, frame):
        import threading
        d = self.tmp / "git-broker" / "proj"
        d.mkdir(parents=True, exist_ok=True)
        for kind in kinds:
            s = self.gb.unix_bind(d / kind)
            s.listen(1)
            self.addCleanup(s.close)

            def answer(s=s):
                c, _a = s.accept()
                self.gb.send(c, *frame)
                c.close()
            threading.Thread(target=answer, daemon=True).start()

    def test_both_answering_is_ready(self):
        self.serve(("service", "session"), (b"N", b"{}"))
        self.assertEqual(self.gb.broker_gaps("proj", self.tmp), [])

    def test_a_missing_socket_says_the_broker_isnt_running(self):
        self.serve(("service",), (b"N", b"{}"))
        got = self.gb.broker_gaps("proj", self.tmp, timeout=1)
        self.assertEqual(len(got), 1)
        self.assertIn("isn't running", got[0])
        self.assertNotIn("config apply", got[0])
        with mock.patch.object(hubconf, "projects", lambda: {"proj": {"name": "proj", "enforce": {"sandbox": True}}}):
            self.assertIn("config apply", self.gb.broker_gaps("proj", self.tmp, timeout=1)[0])

    def test_a_refusal_is_said(self):
        self.serve(("service", "session"), (b"E", b"not on\n"))
        got = self.gb.broker_gaps("proj", self.tmp)
        self.assertTrue(got and "not on" in got[0], got)


class UvRootLife(unittest.TestCase):
    """The uv root goes with its project: renamed with it, removed by uninstall --purge; one fixed place."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        p = mock.patch.object(hubconf, "uv_cache_base", lambda: self.tmp / "uv")
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(hubconf, "uv_cache_root", lambda name: self.tmp / "uv" / name)
        p.start()
        self.addCleanup(p.stop)

    def test_renamed_with_the_project(self):
        rps = load(BIN / "render-project-settings.py", "rps_uv_root")
        (self.tmp / "uv" / "old").mkdir(parents=True)
        (self.tmp / "uv" / "old" / "f").write_text("x")
        rps.uv_renamed("old", "new")
        self.assertTrue((self.tmp / "uv" / "new" / "f").is_file())
        self.assertFalse((self.tmp / "uv" / "old").exists())
        (self.tmp / "uv" / "gone").symlink_to(self.tmp)
        rps.uv_renamed("gone", "other")
        self.assertFalse(os.path.lexists(self.tmp / "uv" / "gone"))
        self.assertFalse(os.path.lexists(self.tmp / "uv" / "other"), "a link is removed, never followed")

    def test_purged_with_the_projects(self):
        un = load(BIN / "uninstall.py", "uninstall_uv_root")
        (self.tmp / "uv" / "p").mkdir(parents=True)
        with mock.patch.object(hubconf, "projects", lambda: {}), mock.patch.object(hubconf, "instance_home", lambda: None):
            self.assertIn(self.tmp / "uv", un.purge_paths())
            self.assertEqual(un.purge_one(self.tmp / "uv"), ([], []))
        self.assertFalse((self.tmp / "uv").exists())

    def test_one_fixed_place_whatever_a_process_says(self):
        with mock.patch.dict("os.environ", {"XDG_CACHE_HOME": str(self.tmp / "elsewhere")}):
            self.assertFalse(str(hubconf.__dict__["user_cache_dir"]()).startswith(str(self.tmp)))


class UvNetwork(Workspaces):
    """The uv capability's way out is the platform's allowlisting proxy only, with the project's session domains."""

    def test_the_runner_profile_reaches_only_its_proxy_socket(self):
        import installed_services
        import seatbelt
        pol = self.pol("on")
        with mock.patch.object(installed_services, "proxy_endpoint",
                               lambda key, phase: {"port": 41234, "token": "t"} if (key, phase) == ("uv.on", "run")
                               else None), mock.patch.object(seatbelt, "TMP", []):
            text = seatbelt.profile(pol, "uv")
        net = [line for line in text.splitlines() if line.startswith(("(allow network-outbound", "(deny network-outbound"))]
        self.assertEqual(net[-1], '(allow network-outbound (remote ip "localhost:41234"))', "its proxy, the last rule")
        self.assertEqual([x for x in net if x.startswith("(allow")], [net[-1]])
        with mock.patch.object(installed_services, "proxy_endpoint", lambda key, phase: None), \
                mock.patch.object(seatbelt, "TMP", []):
            text = seatbelt.profile(pol, "uv")
        self.assertFalse([line for line in text.splitlines() if line.startswith("(allow network-outbound")],
                         "no socket for it: no network")

    def test_the_proxy_opens_a_socket_for_it_with_the_session_domains(self):
        proxy = load(BIN / "service-proxy.py", "service_proxy_uv")
        self.docs["on"]["network"] = ["files.example.com"]
        got = proxy.sockets({})
        self.assertEqual(set(got), {("uv.on", "run")})
        self.assertEqual(got[("uv.on", "run")], sorted({*policy.DOMAINS, "files.example.com"}))




class SessionGit(Workspaces):
    """A switched-on project's sessions write their git through the broker (docs/design/git-broker.md, step 4): the
    platform's git first on their PATH, before its uv, GIT_SOCKET naming the broker's session socket, and that socket,
    as named and as it resolves, the one Unix socket of the broker's the sandbox lets them reach. Only its sessions'
    rendering: the shared settings (confined runs, services' policy) carry no socket, and no other project's changes."""

    def setUp(self):
        super().setUp()
        import git_broker
        import isolation
        self.state = self.tmp / "state"
        for name, obj, fn in (("cap_refusal", isolation, lambda cap, pol=None: None),
                              ("unsupported", git_broker, lambda: None)):
            p = mock.patch.object(obj, name, fn)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(hubconf, "STATE", self.state)
        p.start()
        self.addCleanup(p.stop)

    def sock(self, name="on") -> str:
        return str(self.state / "git-broker" / name / "session")

    def test_the_session_env(self):
        env = rc.session_env(self.pol("on"))
        self.assertEqual(env["PATH"], ":".join([str(BIN / "git-wrapper"), str(BIN / "uv-wrapper"), hubconf.LAUNCHD_PATH,
                                                "/usr/sbin", "/sbin"]))
        self.assertEqual(names.env("GIT_SOCKET", environ=env), self.sock())
        self.assertEqual(sorted(p.name for p in (BIN / "git-wrapper").iterdir()), ["git"])
        off = rc.session_env(self.pol("off"))
        self.assertNotIn("PATH", off)
        self.assertIsNone(names.env("GIT_SOCKET", environ=off))

    def test_the_socket_in_the_sandbox(self):
        sandbox, _deny, _allow = rc.session_settings(self.pol("on"))
        self.assertEqual(sandbox["network"]["allowUnixSockets"], [self.sock()])
        self.assertNotIn("allowUnixSockets", rc.session_settings(self.pol("off"))[0]["network"])
        # the shared rendering (a confined run's platform_settings, the services' policy) never carries it
        self.assertNotIn("allowUnixSockets", rc.settings(self.pol("on"))[0]["network"])

    def test_the_socket_as_it_resolves(self):
        real = self.tmp / "real-state"
        real.mkdir()
        self.state.symlink_to(real)
        got = rc.session_settings(self.pol("on"))[0]["network"]["allowUnixSockets"]
        self.assertEqual(got, [self.sock(), str(real / "git-broker" / "on" / "session")])

    def test_where_the_broker_cant_run(self):
        import git_broker
        with mock.patch.object(git_broker, "unsupported", lambda: "no broker here"):
            env = rc.session_env(self.pol("on"))
            self.assertEqual(env["PATH"].split(":")[0], str(BIN / "uv-wrapper"), "uv's wrapper all the same")
            self.assertNotIn(str(BIN / "git-wrapper"), env["PATH"].split(":"))
            self.assertIsNone(names.env("GIT_SOCKET", environ=env))
            self.assertNotIn("allowUnixSockets", rc.session_settings(self.pol("on"))[0]["network"])

    def test_where_the_runner_cant_run_uv(self):
        import isolation
        with mock.patch.object(isolation, "cap_refusal", lambda cap, pol=None: "no runner here"):
            env = rc.session_env(self.pol("on"))
        self.assertEqual(env["PATH"].split(":")[0], str(BIN / "git-wrapper"), "git's wrapper all the same")
        self.assertNotIn(str(BIN / "uv-wrapper"), env["PATH"].split(":"))
        self.assertEqual(names.env("GIT_SOCKET", environ=env), self.sock())

    def test_merge_branch_from_a_session_lands_through_the_broker(self):
        """GIT_SOCKET in the session env switches merge-branch onto the platform's land (slice 5d: a session is its
        sandbox), as it does test-runner's exclude-add, project-git-job and hubpaths.sh's memory_ff."""
        mb = load(BIN / "merge-branch", "merge_branch_session")
        on = rc.session_env(self.pol("on"))
        self.assertTrue(mb.lands(self.docs["on"], "on", on, False))
        self.assertFalse(mb.lands(self.docs["on"], "on", on, True), "a dry run never lands")
        self.assertFalse(mb.lands(self.docs["off"], "off", rc.session_env(self.pol("off")), False))
        self.assertFalse(mb.lands(self.docs["on"], "on", {}, False), "the owner's own terminal: no socket")

    def test_the_user_allowing_every_socket_keeps_the_list(self):
        with mock.patch.object(rc, "user_settings", lambda: {"sandbox": {"network": {"allowAllUnixSockets": True}}}):
            net = rc.session_settings(self.pol("on"))[0]["network"]
        self.assertIs(net["allowAllUnixSockets"], True)
        self.assertEqual(net["allowUnixSockets"], [self.sock()])


class UvWhereTheRunnerCant(Workspaces):
    """Where the runner can't give the uv capability (Linux: every job of a switched-on project is refused), its
    sessions get no wrapper, and uv_path says why (runtime_ports.Unsupported); other projects are as before."""

    def test_no_wrapper_and_said(self):
        import git_broker
        import isolation
        why = "the git fence needs git-dirs-fenced"
        with mock.patch.object(isolation, "cap_refusal", lambda cap, pol=None: why), \
                mock.patch.object(git_broker, "unsupported", lambda: why):   # Linux: neither runs
            self.assertNotIn("PATH", rc.session_env(self.pol("on")))
            with self.assertRaises(runtime_ports.Unsupported) as got:
                rc.uv_path(self.pol("on"))
            self.assertIn("git-dirs-fenced", str(got.exception))
            self.assertNotIn("PATH", rc.session_env(self.pol("off")))
        with mock.patch.object(isolation, "cap_refusal", lambda cap, pol=None: None), \
                mock.patch.object(git_broker, "unsupported", lambda: why):
            self.assertEqual(rc.session_env(self.pol("on"))["PATH"].split(":")[0], str(BIN / "uv-wrapper"))

    def test_the_report_says_why(self):
        import isolation
        rps = load(BIN / "render-project-settings.py", "rps_uv_report")
        import git_broker
        idx = {"projects": self.docs}
        with mock.patch.object(isolation, "cap_refusal", lambda cap, pol=None: "no runner here"), \
                mock.patch.object(git_broker, "unsupported", lambda: None):
            got = rps.session_wrappers_unsupported("on", self.docs["on"], idx)
            self.assertEqual(len(got), 1)
            self.assertIn("no runner here", got[0])
            self.assertEqual(rps.session_wrappers_unsupported("off", self.docs["off"], idx), [])
        with mock.patch.object(isolation, "cap_refusal", lambda cap, pol=None: None), \
                mock.patch.object(git_broker, "unsupported", lambda: None):
            self.assertEqual(rps.session_wrappers_unsupported("on", self.docs["on"], idx), [])
        with mock.patch.object(isolation, "cap_refusal", lambda cap, pol=None: None), \
                mock.patch.object(git_broker, "unsupported", lambda: "no broker here"):
            got = rps.session_wrappers_unsupported("on", self.docs["on"], idx)
            self.assertEqual(len(got), 1)
            self.assertIn("no broker here", got[0])
            self.assertEqual(rps.session_wrappers_unsupported("off", self.docs["off"], idx), [])

    def test_a_bug_in_the_runners_check_is_not_hidden(self):
        import isolation

        def broken(cap, pol=None):
            raise KeyError("a bug")
        with mock.patch.object(isolation, "cap_refusal", broken), self.assertRaises(KeyError):
            rc.session_env(self.pol("on"))

    def test_the_neutral_definition_takes_the_root_from_the_policy(self):
        import isolation
        spec = isolation.capability("uv", "on", self.pol("on"))
        self.assertEqual((spec["adapters"], spec["network"]), (["seatbelt", "landlock"], False))
        self.assertEqual(spec["write"], [self.uv("on")])
        self.assertEqual(isolation.capability("uv", "off", self.pol("off"))["write"], [])



class OutboxPlaces(Workspaces):
    """hubbus.outbox_rels: one outbox for a project not switched on; for one that is, its own and the old one in its
    git dir, which its sessions wrote before the switch."""

    def test_both_branches(self):
        hb = load(BIN / "hubbus", "hubbus_outbox_places")
        with mock.patch.object(hb.hubconf, "projects", lambda: self.docs):
            self.assertEqual(hb.outbox_rels(self.ws["off"], "off"), [f"{OLD}/outbox"])
            self.assertEqual(hb.outbox_rels(self.ws["on"], "on"), [f"{TOP}/outbox", f"{OLD}/outbox"])
            self.assertEqual(hb.outbox_rels(self.ws["off"], None), [f"{OLD}/outbox"])


if __name__ == "__main__":
    unittest.main()
