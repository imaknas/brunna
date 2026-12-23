"""The git hooks the platform writes into a repo from its registry entry (bin/render-project-settings.py
wanted_hooks; docs/design/test-waiting.md A1): gate: strict refuses commits on main, commit_gate runs the commit tiers
on a branch and the merge tiers on main through the main checkout's runner, commits: conventional checks titles.

    bin/py -m unittest discover -s tests
"""
import importlib.machinery
import importlib.util
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
_loader = importlib.machinery.SourceFileLoader("render_project_settings", str(ROOT / "bin" / "render-project-settings.py"))
rps = importlib.util.module_from_spec(importlib.util.spec_from_loader(_loader.name, _loader))
_loader.exec_module(rps)


class WantedHooks(unittest.TestCase):
    def test_strict_alone_is_todays_hook(self):
        want = rps.wanted_hooks({"gate": "strict"})
        self.assertEqual(set(want), {"pre-commit", "pre-merge-commit", "pre-push"})
        self.assertTrue(want["pre-commit"][0].endswith("fi\n" + rps.gate_hook()))

    def test_fields_choose_the_hooks(self):
        # pre-push and pre-commit: every repo's, its memory branch kept off its code remotes and to plain notes
        # (tests/test_memory_push_guard.py, tests/test_memory_commit_check.py)
        self.assertEqual(set(rps.wanted_hooks({})), {"pre-commit", "pre-push"})
        self.assertEqual(set(rps.wanted_hooks({"commits": "conventional"})), {"commit-msg", "pre-commit", "pre-push"})
        self.assertEqual(set(rps.wanted_hooks({"commit_gate": True})), {"pre-commit", "pre-push"})
        self.assertEqual(set(rps.wanted_hooks({"commit_gate": True, "gate": "strict"})),
                         {"pre-commit", "pre-merge-commit", "pre-push"})
        for text, _why in rps.wanted_hooks({"commit_gate": True, "gate": "strict", "commits": "conventional"}).values():
            self.assertTrue(text.startswith("#!/bin/sh\n" + rps.MARK))


    def test_a_project_puts_nothing_of_its_own_into_a_hook(self):
        """commit_gate, tests, gate and commits are a project's to set (manifest.update): the hooks they choose are
        the platform's fixed text, which runs only the platform's own scripts (the runner then runs a sandboxed
        project's tiers in its sandbox: docs/design/git-config-fence.md, r2 B3); nothing a project writes reaches one."""
        evil = "$(touch /tmp/pwned)`id`;evil"
        doc = {"name": evil, "commit_gate": True, "gate": "strict", "commits": "conventional",
               "tests": [{"tier": evil, "run": evil, "when": ["commit"]}], "runtime": {"test": evil}, "env": {evil: evil}}
        want = rps.wanted_hooks(doc)
        self.assertTrue(set(want) <= set(rps.HOOKS))
        allowed = {"test-runner.py", "commit_title.py", "private_names.py"}
        for hook, (text, _why) in want.items():
            self.assertNotIn("evil", text, hook)
            self.assertNotIn("pwned", text, hook)
            for line in text.splitlines():
                if line.startswith("exec "):
                    self.assertIn(pathlib.Path(line.split()[2].strip("'")).name, allowed, line)
        self.assertEqual(set(rps.wanted_hooks({**doc, "commit_gate": "yes", "gate": "x", "commits": "y"})),
                         {"pre-commit", "pre-push"}, "only the exact values choose a hook")
        self.assertEqual(rps.wanted_hooks({**doc, "commit_gate": "yes", "gate": "x"})["pre-commit"],
                         rps.wanted_hooks({})["pre-commit"])


class HooksInARepo(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.env = {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")}, "GIT_CONFIG_GLOBAL": "/dev/null",
                    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                    "GIT_COMMITTER_EMAIL": "t@t"}
        self.repo = self.tmp / "r"
        self.git(self.tmp, "init", "-q", "-b", "main", str(self.repo))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def git(self, cwd, *args, check=True):
        r = subprocess.run(["git", "-C", str(cwd), *args], env=self.env, capture_output=True, text=True)
        if check:
            self.assertEqual(r.returncode, 0, r.stderr)
        return r

    def install(self, hook, text):
        f = self.repo / ".git" / "hooks" / hook
        f.write_text(text)
        f.chmod(0o755)

    def commit(self, title):
        (self.repo / "f").write_text(title)
        self.git(self.repo, "add", "f")
        return self.git(self.repo, "commit", "-q", "-m", title, check=False)

    def test_commit_gate_runs_merge_tiers_on_main_and_commit_tiers_on_a_branch(self):
        text, _why = rps.wanted_hooks({"commit_gate": True})["pre-commit"]
        # the runner is the main checkout's; here a stand-in records what it was asked
        rec = self.tmp / "asked"
        exec_line = next(line for line in text.splitlines() if line.startswith("exec "))
        self.install("pre-commit", text.replace(exec_line, f'echo "$moment" >> {rec}'))
        self.assertEqual(self.commit("chore: a").returncode, 0)
        self.git(self.repo, "checkout", "-q", "-b", "work")
        self.assertEqual(self.commit("chore: b").returncode, 0)
        self.assertEqual(rec.read_text().split(), ["merge", "commit"])
        self.assertIn("test-runner.py", exec_line)
        self.assertIn("--index", exec_line)

    def test_strict_with_commit_gate_refuses_main(self):
        text, _why = rps.wanted_hooks({"commit_gate": True, "gate": "strict"})["pre-commit"]
        exec_line = next(line for line in text.splitlines() if line.startswith("exec "))
        self.install("pre-commit", text.replace(exec_line, "exit 0"))
        r = self.commit("chore: a")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("main", r.stderr, "the refusal names the branch")
        self.git(self.repo, "checkout", "-q", "-b", "work")
        self.assertEqual(self.commit("chore: b").returncode, 0)

    def test_commit_msg_checks_titles(self):
        text, _why = rps.wanted_hooks({"commits": "conventional"})["commit-msg"]
        self.install("commit-msg", text)
        self.assertNotEqual(self.commit("Update stuff").returncode, 0)
        self.assertEqual(self.commit("fix: stuff").returncode, 0)


if __name__ == "__main__":
    unittest.main()
