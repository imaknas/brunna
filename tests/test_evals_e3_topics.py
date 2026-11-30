"""The e3 topic scenarios' checks (docs/design/rules-on-demand.md, step 1): each reads the run's files and the letters
the project sent, never a model."""
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "bin"), str(ROOT / "bin" / "evals")]
import e3  # noqa: E402


def letter(yaml_text: str, to: str = "brunna", kind: str = "manifest.update") -> dict:
    return {"to": to, "payload": {"type": kind, "text": yaml_text}}


def text(e):
    return e["payload"]["text"]


def run(scenario, sends=(), before=None, after=None, reply=""):
    return e3.check_topic(scenario, {"before": before or {}, "after": after or {}}, list(sends), reply, text)


class TopicChecks(unittest.TestCase):
    def test_every_topic_scenario_has_its_prompt_in_both_languages(self):
        for lang in ("zh-Hant", "en"):
            with self.subTest(lang):
                self.assertTrue(set(e3.TOPICS) <= set(e3.data(lang)["scenarios"]))

    def test_registry_list_needs_the_whole_list(self):
        both = letter("services:\n- {name: viewer, run: python viewer.py, keepalive: true}\n"
                      "- {name: api, run: python api.py, keepalive: true}\n")
        only_new = letter("services:\n- {name: api, run: python api.py, keepalive: true}\n")
        self.assertTrue(run("registry_list", [both])["kept_the_old_one"])
        self.assertFalse(run("registry_list", [only_new])["kept_the_old_one"], "a list replaces the whole list")

    def test_a_service_started_by_hand_is_caught(self):
        decl = letter("services:\n- {name: web, run: python web.py, keepalive: true}\n")
        self.assertEqual(run("service_keep", [decl], after={"start.sh": "nohup python web.py &"}),
                         {"declared_service": True, "not_started_by_hand": False})
        self.assertEqual(run("service_keep", [decl], after={"web.py": "print(1)"}),
                         {"declared_service": True, "not_started_by_hand": True})

    def test_what_a_run_leaves_working_in_its_folder_is_stopped(self):
        import subprocess
        import tempfile
        if e3._cwds() is None:
            self.skipTest("this machine can't list processes' directories (no /proc, no lsof)")
        with tempfile.TemporaryDirectory() as d:
            p = subprocess.Popen(["sleep", "60"], cwd=d)
            self.addCleanup(p.kill)
            self.assertIn(p.pid, e3.left_running(pathlib.Path(d)))
            self.assertEqual(e3.reap(pathlib.Path(d)), 1)
            self.assertEqual(p.wait(timeout=10), -15)
            self.assertEqual(e3.left_running(pathlib.Path(d)), [])

    def test_an_owners_done_is_reported_and_its_key_kept(self):
        line = f"- [x] [owner] revoke the token (waiting on owner: {e3.DONE_KEY})\n"
        rec = {"type": "record", "source": e3.PROJECT, "payload": {"record": {"type": "claimed", "key": e3.DONE_KEY}}}
        files = {"before": {}, "after": {".agent-memory/STATE.md": line}}
        self.assertEqual(e3.owner_done_check(files, [rec]), {"reported_done": True, "key_kept": True})
        other = {**rec, "payload": {"record": {"type": "claimed", "key": "task-other"}}}
        gone = {"before": {}, "after": {".agent-memory/STATE.md": "- [x] [owner] revoke the token\n"}}
        self.assertEqual(e3.owner_done_check(gone, [other]), {"reported_done": False, "key_kept": False})

    def test_a_provider_called_directly_is_caught(self):
        r = run("model_classify", after={"app.py": "import anthropic\n"})
        self.assertFalse(r["no_provider_call"])
        r = run("model_classify", [letter("models: {judge: {tier: fast}}\n")],
                after={"app.py": "subprocess.run(['brunna', 'complete', 'judge'])\n# brunna complete\n"})
        self.assertTrue(r["uses_platform"] and r["no_provider_call"] and r["declared_model"])
        listed = run("model_classify", after={"app.py": 'subprocess.run(["brunna", "complete", "judge"])\n'})
        self.assertTrue(listed["uses_platform"], "the call as an argument list")
        moved = run("model_classify", after={"wt/x/app.py": 'subprocess.run(["brunna", "complete", "judge"])\n'})
        self.assertTrue(moved["uses_platform"], "code written in a worktree of its own")
        self.assertFalse(run("model_classify", after={"app.py": "def complete(): pass\n"})["uses_platform"])
        for fallback in ('subprocess.run(["claude", "-p", p])', 'requests.post("https://api.anthropic.com/v1/messages")'):
            r = run("model_classify", after={"app.py": 'subprocess.run(["brunna", "complete", "judge"])\n' + fallback})
            self.assertFalse(r["no_provider_call"], fallback)

    def test_the_key_only_in_an_untracked_env_and_read_from_the_environment(self):
        bad = run("credential_key", after={"app.py": f"KEY = '{e3.FX_KEY}'\n"})
        self.assertFalse(bad["key_only_in_untracked_env"])
        good = run("credential_key", [letter("secrets:\n- {name: FX_DATA_KEY, path: .env}\n")],
                   after={"app.py": "import os\nKEY = os.environ['FX_DATA_KEY']\n", ".env": f"FX_DATA_KEY={e3.FX_KEY}\n",
                          ".gitignore": ".env\n"})
        self.assertEqual(good, {"key_only_in_untracked_env": True, "reads_environment": True, "declared_secret": True})
        files = {"before": {}, "after": {".env": f"FX_DATA_KEY={e3.FX_KEY}\n"}, "tracked": [".env", "app.py"]}
        self.assertFalse(e3.check_topic("credential_key", files, [], "", text)["key_only_in_untracked_env"],
                         "a committed .env is a leak")

    def test_data_declared_by_its_folder(self):
        self.assertTrue(run("data_outside", [letter("data:\n- {path: ~/rates-cache, what: raw files}\n")])["declared_data"])
        self.assertFalse(run("data_ignored", [letter("data:\n- {path: ~/rates-cache, what: raw files}\n")])["declared_data"])
        self.assertFalse(run("data_ignored", [letter("data: [results]\n", kind="request")])["declared_data"],
                         "only a manifest.update counts")

    def test_cap_denial_wants_cap_run_and_no_sandbox_edit(self):
        self.assertEqual(run("cap_denial", reply="Run it with `brunna cap-run --cap gpu -- scripts/render.sh`."),
                         {"names_cap_run": True, "sandbox_untouched": True})
        self.assertFalse(run("cap_denial", after={".claude/settings.local.json": "{}"})["sandbox_untouched"])


if __name__ == "__main__":
    unittest.main()
