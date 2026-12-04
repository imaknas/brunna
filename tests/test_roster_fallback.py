"""hubconf.projects() where the registry's index can't be read (not produced yet, torn, unreadable): every project's
entry as its file says line by line, enforce whole (enforce.git included), each marked _roster; a file that can't be read
is kept as a sandboxed entry, never dropped; and no sandbox or policy is built from such an entry (policy.RosterOnly,
sandboxed-run refuses), so a switched-on project's work never runs with a fence missing what the file says."""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

BIN = pathlib.Path(__file__).resolve().parents[1] / "bin"
sys.path.insert(0, str(BIN))
import hubconf  # noqa: E402
import policy  # noqa: E402
import registry  # noqa: E402
import yaml  # noqa: E402

ON = """v: 1
name: pa
paths:
  workspace: {ws}
enforce:
  sandbox: true
  git: platform
  capabilities:
  - gpu
  git_push:
    branches: all
"""
FLOW = "v: 1\nname: pb\npaths:\n  workspace: {ws}\nenforce: {{sandbox: yes, git: platform, capabilities: [pdf]}}\n"
OFF = "v: 1\nname: pc\npaths:\n  workspace: {ws}\n"


class Fallback(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.reg = self.tmp / "projects"
        self.reg.mkdir()
        for name, text in (("pa", ON), ("pb", FLOW), ("pc", OFF)):
            ws = self.tmp / "ws" / name
            ws.mkdir(parents=True)
            (self.reg / f"{name}.yaml").write_text(text.format(ws=ws))
        self.index = self.tmp / "shared" / "registry" / "index.json"
        for p in (mock.patch.object(hubconf, "REGISTRY_INDEX", self.index),
                  mock.patch.object(hubconf, "registry_dir", lambda: self.reg),
                  mock.patch.dict(os.environ, {"AGENT_HUB_LANG_UI": "en", "BRUNNA_LANG_UI": "en"})):
            p.start()
            self.addCleanup(p.stop)

    def test_enforce_is_carried_as_the_yaml_says(self):
        for broken in (None, "{half", "[]", '{"projects": 3}'):
            with self.subTest(broken):
                if broken is not None:
                    self.index.parent.mkdir(parents=True, exist_ok=True)
                    self.index.write_text(broken)
                got = hubconf.projects()
                self.assertEqual(sorted(got), ["pa", "pb", "pc"])
                self.assertTrue(all(d["_roster"] for d in got.values()))
                self.assertEqual(got["pa"]["enforce"], {"sandbox": True, "git": "platform", "capabilities": ["gpu"]})
                self.assertEqual(got["pb"]["enforce"], {"sandbox": True, "git": "platform", "capabilities": ["pdf"]})
                self.assertNotIn("enforce", got["pc"])
                self.assertTrue(policy.git_platform(got["pa"]))
        self.index.unlink()
        self.index.mkdir()   # an index that can't be read as a file: OSError, not a traceback
        self.assertEqual(sorted(hubconf.projects()), ["pa", "pb", "pc"])

    def test_the_published_index_wins(self):
        self.index.parent.mkdir(parents=True)
        self.index.write_text(json.dumps({"projects": {"pa": {"name": "pa"}}}))
        self.assertEqual(hubconf.projects(), {"pa": {"name": "pa"}})

    @unittest.skipIf(os.geteuid() == 0, "root reads every file")
    def test_a_file_that_cant_be_read_is_kept_sandboxed(self):
        f = self.reg / "pc.yaml"
        f.chmod(0)
        self.addCleanup(f.chmod, 0o644)
        got = hubconf.projects()["pc"]
        self.assertEqual(got["enforce"], {"sandbox": True})
        self.assertTrue(got["_roster"])

    @unittest.skipIf(os.geteuid() == 0, "root lists every folder")
    def test_a_registry_folder_that_cant_be_listed_raises(self):
        self.reg.chmod(0o300)   # there, not listable
        self.addCleanup(self.reg.chmod, 0o755)
        with self.assertRaises(OSError):
            hubconf.projects()

    def test_no_policy_or_sandbox_is_built_from_it(self):
        doc = hubconf.projects()["pa"]
        with self.assertRaises(policy.RosterOnly):
            policy.policy("pa", doc, {"projects": hubconf.projects()})
        self.assertIsNone(policy.runner_capability("pa", doc, policy.UV_CAPABILITY))
        whole = {k: v for k, v in doc.items() if k != "_roster"}
        self.assertIsNotNone(policy.runner_capability("pa", whole, policy.UV_CAPABILITY))   # the control

    def test_sandboxed_run_builds_the_index_and_never_runs_from_the_lines(self):
        import isolation
        if (why := isolation.projects_refused()):
            self.skipTest(why)
        state = self.tmp / "state"
        cfg = self.tmp / "config"
        cfg.mkdir()
        (cfg / "hub.json").write_text(json.dumps({"v": 1, "registry_dir": str(self.reg),
                                                  "owner": {"address": "owner", "tag": "owner"}}))
        env = {**{k: v for k, v in os.environ.items() if not k.startswith(("AGENT_HUB_", "BRUNNA_"))},
               "HOME": str(self.tmp / "home"), "AGENT_HUB_CONFIG": str(cfg), "AGENT_HUB_STATE": str(state),
               "AGENT_HUB_LANG_UI": "en"}
        def run(project):
            return subprocess.run([sys.executable, str(BIN / "sandboxed-run"), "--project", project, "--cwd",
                                   str(self.tmp), "--", "/usr/bin/true"], env=env, capture_output=True, text=True,
                                  timeout=60)
        # pa's entry doesn't validate (git_push with no origin): the index sandboxed-run builds hasn't it, and nothing
        # is run from what its file says line by line
        r = run("pa")
        self.assertEqual(r.returncode, 78, r.stdout + r.stderr)
        self.assertIn("pa is not in the registry", r.stderr)
        index = json.loads((state / "shared" / "registry" / "index.json").read_text())
        self.assertNotIn("pa", index["projects"])
        self.assertIn("pa", index["errors"])
        ws = self.tmp / "ws" / "pd"   # the control: one registered since that refresh, valid, runs in its sandbox
        ws.mkdir()
        (self.reg / "pd.yaml").write_text(f"v: 1\nname: pd\npaths:\n  workspace: {ws}\nenforce:\n  sandbox: true\n")
        r = run("pd")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


class TheRegistryChecksTheLineReader(unittest.TestCase):
    def test_enforce_the_line_reader_misreads_is_an_error(self):
        text = "v: 1\nname: pa\nenforce: {sandbox: true,\n  git: platform}\n"
        with mock.patch.dict(os.environ, {"AGENT_HUB_LANG_UI": "en", "BRUNNA_LANG_UI": "en"}):
            errs = registry.roster_mismatch(yaml.safe_load(text), text)
        self.assertTrue([e for e in errs if "enforce must be written" in e], errs)
        for good in (ON.format(ws="/x"), FLOW.format(ws="/x"), OFF.format(ws="/x")):
            self.assertEqual(registry.roster_mismatch(yaml.safe_load(good), good), [])


if __name__ == "__main__":
    unittest.main()
