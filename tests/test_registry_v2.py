"""Project v2 (contracts/project.v2.schema.json, bin/registry.py validate_v2; docs/design/test-waiting.md B1, step
2.1): tests leave runtime for a top-level tests list with code and inputs. Since the switch (step 2.3) the live
validator reads v2 and upgrades v1 as it reads it.

    bin/py -m unittest discover -s tests
"""
import json
import os
import pathlib
import shlex
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
import hubconf  # noqa: E402
import minischema  # noqa: E402
import registry  # noqa: E402

SCHEMA = json.loads((ROOT / "contracts" / "project.v2.schema.json").read_text())


class V2(unittest.TestCase):
    def setUp(self):
        self.ws = pathlib.Path(tempfile.mkdtemp()).resolve()
        # a config of its own (registry.dirs needs services_root for a project with a runtime), for this test only
        (self.ws / "cfg" / "services" / "demo").mkdir(parents=True)
        (self.ws / "cfg" / "hub.json").write_text(json.dumps({"services_root": str(self.ws / "cfg" / "services")}))
        self.saved = os.environ.get("AGENT_HUB_CONFIG"), hubconf._cfg
        os.environ["AGENT_HUB_CONFIG"] = str(self.ws / "cfg")
        hubconf._cfg = None

    def tearDown(self):
        env, hubconf._cfg = self.saved
        if env is None:
            os.environ.pop("AGENT_HUB_CONFIG", None)
        else:
            os.environ["AGENT_HUB_CONFIG"] = env
        shutil.rmtree(self.ws, ignore_errors=True)

    def doc(self, **extra) -> dict:
        d = {"v": 2, "name": "demo", "paths": {"workspace": str(self.ws)},
             "code": ["src/**", "tests/**", "uv.lock"], "inputs": ["cmd:sh -c true", "env:TZ", "config:private-names.txt"],
             "tests": [{"tier": "full", "run": "sh -c 'exit 0' -n {jobs}", "when": ["merge", "nightly", "deploy"]},
                       {"tier": "e2e", "run": "sh -c 'exit 0'", "paths": ["src/web/**"], "when": ["merge"],
                        "jobs": {"max": 8, "env": "WORKERS"}}]}
        d.update(extra)
        return d

    def errs(self, **extra) -> list[str]:
        return registry.validate_v2(self.doc(**extra), "demo")

    def test_valid_document(self):
        self.assertEqual(self.errs(), [])
        self.assertEqual(minischema.errors(SCHEMA, self.doc()), [])

    def test_schemas_name_every_field_the_registry_takes(self):
        """the contract and the code accept the same top-level fields: the nightly contract check validates real
        registry files against the schema, so a field only the code knows fails there (models, 11-01)"""
        v1 = json.loads((ROOT / "contracts" / "project.v1.schema.json").read_text())
        self.assertEqual(set(v1["properties"]), registry.TOP)
        self.assertEqual(set(SCHEMA["properties"]), registry.TOP_V2)
        doc = self.doc() | {"models": {"summarize": {"tier": "fast"}}, "metered_models": False}
        self.assertEqual(minischema.errors(SCHEMA, doc), [])
        self.assertNotEqual(minischema.errors(SCHEMA, doc | {"models": {"summarize": {"tier": "huge"}}}), [])

    def test_test_setup_is_one_command(self):
        self.assertEqual(self.errs(test_setup="uv sync --frozen"), [])
        for bad in ("", 3, ["uv sync"], "a\nb"):
            self.assertTrue(any("test_setup" in e for e in self.errs(test_setup=bad)), bad)

    def test_commit_tier_needs_the_commit_gate(self):
        lint = {"tier": "lint", "run": "sh -c true", "when": ["commit", "merge"]}
        self.assertTrue(any("commit_gate" in e for e in self.errs(tests=[lint])))
        self.assertEqual(self.errs(tests=[lint], commit_gate=True), [])

    def test_git_hooks_is_a_folder_inside_the_repo(self):
        """git-broker.md step 3 slice 2: the project's own hooks folder, relative to a worktree's top, outside .git"""
        for good in (".husky/_", "githooks", "tools/hooks"):
            self.assertEqual(self.errs(git_hooks=good), [], good)
            self.assertEqual(minischema.errors(SCHEMA, self.doc(git_hooks=good)), [])
        for bad in ("/abs/hooks", "../other", "a/../b", ".git/hooks", "sub/.GIT", "", ".", "a//b", "a/", "a\\b", 3):
            self.assertTrue(any("git_hooks" in e for e in self.errs(git_hooks=bad)), bad)
        self.assertNotIn("git_hooks", registry.PLATFORM_OWNED)   # manifest.update may set it

    def test_runtime_keeps_only_deploy(self):
        errs = self.errs(runtime={"test": "sh -c true"})
        self.assertTrue(any("deploy" in e and "test" in e for e in errs), errs)
        self.assertNotEqual(minischema.errors(SCHEMA, self.doc(runtime={"test": "x"})), [])

    def test_the_live_validator_reads_v2_and_upgrades_v1(self):
        self.assertEqual(registry.validate(self.doc(), "demo"), [])
        v1 = {"v": 1, "name": "demo", "paths": {"workspace": str(self.ws)}, "runtime": {"test": "sh -c true"}}
        (self.ws / "cfg" / "services" / "demo").mkdir(parents=True, exist_ok=True)
        self.assertEqual(registry.validate(v1, "demo"), [])
        self.assertTrue(registry.validate({**v1, "runtime": {"test": "no-such-command-anywhere"}}, "demo"),
                        "a v1 runtime.test is checked as the full tier it becomes")
        self.assertTrue(registry.validate({**self.doc(), "v": 3}, "demo"))
        self.assertTrue(any("2" in e for e in registry.validate_v2({**self.doc(), "v": 1}, "demo")))

    def test_inputs(self):
        for bad in ("file:/etc/passwd", "file:../other/x", "config:sub/x.txt", "env:lower", "url:x", "cmd:"):
            with self.subTest(bad=bad):
                self.assertNotEqual(self.errs(inputs=[bad]), [])
        self.assertEqual(self.errs(inputs=["file:tools/version.txt", "cmd:sh -c true"]), [])

    def test_tiers(self):
        ok = {"tier": "full", "run": "sh -c true", "when": ["merge"]}
        cases = {
            "duplicate name": [ok, ok],
            "no when": [{"tier": "a", "run": "sh -c true"}],
            "unknown moment": [{**ok, "when": ["push"]}],
            "unknown field": [{**ok, "repo": "x"}],
            "bad name": [{**ok, "tier": "Full"}],
            "run not found": [{**ok, "run": "no-such-command-anywhere"}],
            "max without a way to pass it": [{**ok, "jobs": {"max": 2}}],
            "max not a number": [{**ok, "run": "sh -c true {jobs}", "jobs": {"max": True}}],
            "paths not patterns": [{**ok, "paths": "src/**"}],
        }
        for what, tiers in cases.items():
            with self.subTest(what=what):
                self.assertNotEqual(self.errs(tests=tiers), [])

    def test_unknown_top_level_field(self):
        self.assertTrue(any("testz" in e for e in self.errs(testz=[])))

    def test_connectors_job_needs_an_allow_list(self):
        """its run denies every MCP server the allow list doesn't name: without one it could use nothing"""
        job = {"name": "check", "kind": "agent", "prompt": "p.md", "at": "09:00", "connectors": True}
        ok = job | {"allow": ["mcp__claude_ai_Example__read"]}
        without, with_ = (registry.validate(self.doc(jobs=[j]), "demo") for j in (job, ok))
        self.assertEqual(len(set(without) - set(with_)), 1, without)   # exactly one more error without the list
        self.assertTrue(set(with_) <= set(without), with_)


    def test_a_projects_job_text_is_refused_where_it_would_widen_a_run(self):
        """docs/design/project-agent-calls.md, round 2 hardening: through validate() itself"""
        base = {"name": "check", "kind": "agent", "at": "09:00", "allow": ["Read"]}
        cases = {"an option as a rule": base | {"allow": ["Read", "--dangerously-skip-permissions"]},
                 "a prompt outside jobs/": base | {"prompt": "../../other/jobs/a.md"},
                 "a legacy_name that is a path": base | {"legacy_name": "../../.."}}
        for what, job in cases.items():
            with self.subTest(what), mock.patch.object(registry.hubconf, "registry_dir", lambda: self.ws):
                (self.ws / "demo" / "jobs").mkdir(parents=True, exist_ok=True)
                (self.ws / "demo" / "jobs" / "check.md").write_text("x")
                errs = registry.validate(self.doc(jobs=[job]), "demo")
                ok = registry.validate(self.doc(jobs=[base]), "demo")
                self.assertEqual(ok, [])
                self.assertEqual(len(errs), 1, errs)


class UpgradeFiles(unittest.TestCase):
    """registry.py upgrade-files: v1 files rewritten as v2 by editing their text (comments stay), only when the result
    reads exactly as tiers.upgrade() of the old one."""

    def test_block_runtime_with_deploy(self):
        old = "# kept comment\nv: 1\nname: p\nruntime:\n  deploy: bin/deploy.sh   # deploys\n  test: uv run pytest -q\njobs: []\n"
        new = registry.upgrade_text(old)
        self.assertIn("# kept comment", new)
        self.assertIn("# deploys", new)
        self.assertTrue(new.startswith("# kept comment\nv: 2\n"))
        self.assertEqual(registry.yaml.safe_load(new)["tests"][0]["run"], "uv run pytest -q")

    def test_runtime_with_only_test_stays_as_an_empty_mapping(self):
        new = registry.upgrade_text("v: 1\nname: p\nruntime:\n  test: make test\n")
        self.assertEqual(registry.yaml.safe_load(new)["runtime"], {})

    def test_flow_runtime(self):
        new = registry.upgrade_text("v: 1\nname: p\nruntime: {deploy: d.sh, test: 'make check'}\n")
        doc = registry.yaml.safe_load(new)
        self.assertEqual((doc["runtime"], doc["tests"][0]["run"]), ({"deploy": "d.sh"}, "make check"))

    def test_no_runtime_changes_only_the_version(self):
        self.assertEqual(registry.upgrade_text("v: 1\nname: p\n"), "v: 2\nname: p\n")

    def test_not_v1_or_unknown_form(self):
        self.assertIsNone(registry.upgrade_text("v: 2\nname: p\n"))
        self.assertIsNone(registry.upgrade_text("v: 1\nname: p\nruntime:\n  test: >-\n    a\n    b\n"),
                          "a folded value the edit cannot carry over is left for a person")


class NightlyJobs(unittest.TestCase):
    def test_a_project_with_a_nightly_tier_gets_one_job(self):
        ws = pathlib.Path(tempfile.mkdtemp())
        try:
            idx = {"projects": {
                "a": {"v": 2, "name": "a", "paths": {"workspace": str(ws)},
                      "tests": [{"tier": "full", "run": "x", "when": ["merge", "nightly"]}]},
                "b": {"v": 2, "name": "b", "paths": {"workspace": str(ws)},
                      "tests": [{"tier": "full", "run": "x", "when": ["merge"]}]},
                "c": {"v": 2, "name": "c", "paths": {"workspace": str(ws)}}}}
            jobs = registry.nightly_test_jobs(idx, set())
            self.assertEqual([j["name"] for j in jobs], ["a/nightly-tests"])
            self.assertIn("--when nightly --force --rev HEAD", jobs[0]["command"])
            # even a sandboxed project's: the runner wraps its own run, so its results reach the platform's store
            # (docs/design/git-broker.md, "Open point E")
            idx["projects"]["a"]["enforce"] = {"sandbox": True}
            cmd = registry.nightly_test_jobs(idx, set())[0]["command"]
            self.assertTrue(cmd.startswith(f"cd {shlex.quote(str(ws))} && "), cmd)
            self.assertIn(" -I -B ", cmd)
            self.assertNotIn("sandboxed-run", cmd)
            self.assertTrue(jobs[0]["background"])
            self.assertEqual(registry.nightly_test_jobs(idx, {"a/nightly-tests"}), [], "a job of that name wins")
        finally:
            shutil.rmtree(ws, ignore_errors=True)

    def test_the_nightly_runs_go_one_after_another(self):
        """every project's suite started at the same minute took the machine to a load of 50 and timed out (12-04)"""
        ws = pathlib.Path(tempfile.mkdtemp())
        try:
            idx = {"projects": {name: {"v": 2, "name": name, "paths": {"workspace": str(ws)},
                                       "tests": [{"tier": "full", "run": "x", "when": ["nightly"]}]}
                                for name in ("a", "b", "c")}}
            jobs = registry.nightly_test_jobs(idx, set())
            self.assertEqual([j.get("after") for j in jobs], [None, ["a/nightly-tests"], ["b/nightly-tests"]])
            self.assertEqual({j["max_attempts_per_day"] for j in jobs}, {1}, "a failed one stops being waited for")
            jobs = registry.nightly_test_jobs(idx, {"b/nightly-tests"})
            self.assertEqual(jobs[1]["after"], ["a/nightly-tests"], "the chain skips one of that name taken elsewhere")
        finally:
            shutil.rmtree(ws, ignore_errors=True)

    def test_the_platform_tests_itself_only_where_its_owner_said_so(self):
        """No install runs the platform's own suite at night unless its settings say so (found on a clean macOS, 11-03, at a
        release tag; 11-25: a user's checkout on main ran it too, disk images included)."""
        ws = pathlib.Path(tempfile.mkdtemp())
        try:
            hub = hubconf.hub_project()
            idx = {"projects": {name: {"v": 2, "name": name, "paths": {"workspace": str(ws)},
                                       "tests": [{"tier": "full", "run": "x", "when": ["nightly"]}]}
                                for name in (hub, "a")}}
            real = hubconf.get
            for said in (None, False, "true", 1):   # only true itself: the schema refuses the others, this doesn't rely on it
                with mock.patch.object(hubconf, "get", lambda k, d=None: said if k == "tests.platform_nightly" else real(k, d)):
                    self.assertEqual([j["name"] for j in registry.nightly_test_jobs(idx, set())], ["a/nightly-tests"], said)
            with mock.patch.object(hubconf, "get", lambda k, d=None: True if k == "tests.platform_nightly" else real(k, d)):
                self.assertEqual(sorted(j["name"] for j in registry.nightly_test_jobs(idx, set())),
                                 sorted(["a/nightly-tests", f"{hub}/nightly-tests"]))
        finally:
            shutil.rmtree(ws, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
