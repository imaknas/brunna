"""The memory branch never reaches a code remote by a push from the project's repo: every onboarded repo's managed
pre-push (bin/render-project-settings.py pre_push_hook → bin/project_git.py memory-push-guard) refuses a push that names
it, to any URL but the platform's memory repo; gate() keeps a pre-push the project had and runs it after; brunna push
refuses the memory branch (bin/git_remote.py prepare).

    bin/py -m unittest tests.test_memory_push_guard
"""
import importlib.machinery
import importlib.util
import json
import os
import pathlib
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
BIN = ROOT / "bin"
PY = os.environ.get("AGENT_HUB_PYTHON") or os.environ.get("BRUNNA_PYTHON") or sys.executable
sys.path.insert(0, str(BIN))
_loader = importlib.machinery.SourceFileLoader("render_project_settings_mpg", str(BIN / "render-project-settings.py"))
rps = importlib.util.module_from_spec(importlib.util.spec_from_loader(_loader.name, _loader))
_loader.exec_module(rps)

GATE = ("import importlib.machinery, importlib.util, json, sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "loader = importlib.machinery.SourceFileLoader('rps', sys.argv[1] + '/render-project-settings.py')\n"
        "mod = importlib.util.module_from_spec(importlib.util.spec_from_loader('rps', loader))\n"
        "loader.exec_module(mod)\n"
        "acts = mod.gate(sys.argv[3], json.loads(sys.argv[2]), sys.argv[4] == 'report')\n"
        "print(json.dumps(acts))\n")


BOTH = [("add", "pre-commit"), ("add", "pre-push")]   # every repo gets both (tests/test_memory_commit_check.py)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="mpg-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home = self.tmp / "home"
        for d in ("home/git-origin", "config/projects", "state", "bus", "remotes"):
            (self.tmp / d).mkdir(parents=True)
        (self.tmp / "config" / "hub.json").write_text(json.dumps({
            "bus_dir": str(self.tmp / "bus"), "registry_dir": "projects", "git_origin": str(self.home / "git-origin"),
            "language": {"ui": "en", "content": "en"}}))
        self.env = {**{k: v for k, v in os.environ.items() if not k.startswith(("BRUNNA_", "AGENT_HUB_", "GIT_"))},
                    "AGENT_HUB_PYTHON": PY, "HOME": str(self.home), "GIT_CONFIG_GLOBAL": "/dev/null",
                    "AGENT_HUB_ROOT": str(ROOT), "AGENT_HUB_CONFIG": str(self.tmp / "config"),
                    "AGENT_HUB_STATE": str(self.tmp / "state"), "AGENT_HUB_DATA": str(self.tmp / "data"),
                    "AGENT_HUB_SECRETS": str(self.tmp / "secrets"), "AGENT_HUB_LANG_UI": "en",
                    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                    "GIT_COMMITTER_EMAIL": "t@t"}
        self.ws = self.tmp / "workspace" / "shop"
        self.git(self.tmp, "init", "-q", "-b", "main", str(self.ws))
        (self.ws / "a.txt").write_text("a\n")
        self.git(self.ws, "add", "a.txt")
        self.git(self.ws, "commit", "-q", "-m", "first")
        self.git(self.ws, "checkout", "-q", "--orphan", "agent-memory")
        self.git(self.ws, "rm", "-rq", "--cached", ".")
        (self.ws / "a.txt").unlink()
        (self.ws / "STATE.md").write_text("private notes\n")
        self.git(self.ws, "add", "STATE.md")
        self.git(self.ws, "commit", "-q", "-m", "notes")
        (self.ws / "STATE.md").unlink()
        self.git(self.ws, "checkout", "-q", "-f", "main")
        self.code = self.tmp / "remotes" / "shop.git"
        self.memory = self.home / "git-origin" / "shop-memory.git"
        for bare in (self.code, self.memory):
            self.git(self.tmp, "init", "-q", "--bare", str(bare))
        self.git(self.ws, "remote", "add", "origin", str(self.code))
        self.git(self.ws, "remote", "add", "memory", str(self.memory))

    def git(self, cwd, *args, check=True):
        r = subprocess.run(["git", "-C", str(cwd), *map(str, args)], env=self.env, capture_output=True, text=True,
                           timeout=60)
        if check:
            self.assertEqual(r.returncode, 0, r.stderr)
        return r

    def hook_text(self, name="shop") -> str:
        return rps.pre_push_hook({"name": name}, shlex.quote(PY), BIN)

    def install(self, hook, text):
        f = self.ws / ".git" / "hooks" / hook
        f.parent.mkdir(exist_ok=True)
        f.write_text(text)
        f.chmod(0o755)

    def heads(self, bare) -> set[str]:
        out = self.git(self.tmp, "--git-dir", bare, "for-each-ref", "--format=%(refname)", "refs/heads").stdout
        return set(out.split())


class Hook(Base):
    def setUp(self):
        super().setUp()
        self.install("pre-push", self.hook_text())

    def refused(self, *args):
        r = self.git(self.ws, "push", *args, check=False)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("agent-memory", r.stderr)
        self.assertIn("not the platform's memory repo", r.stderr)
        return r

    def test_refuses_the_memory_branch_to_a_code_remote_every_way(self):
        for args in (["origin", "agent-memory"], ["origin", "agent-memory:main"], ["origin", "refs/heads/agent-memory"],
                     ["--all", "origin"], ["--mirror", "origin"]):
            with self.subTest(args=args):
                self.refused(*args)
                self.assertNotIn("refs/heads/agent-memory", self.heads(self.code))
        self.assertEqual(self.heads(self.code), set(), "a refused push pushes nothing, the other branches neither")

    def test_refuses_the_notes_under_another_name(self):
        """The branch is an orphan: a commit sharing its history is the notes, whatever name it is pushed under."""
        mem = self.tmp / "notes-worktree"
        self.git(self.ws, "worktree", "add", "-q", mem, "agent-memory")
        self.git(self.ws, "fetch", "-q", self.memory, "+agent-memory:refs/remotes/memory/agent-memory", check=False)
        self.git(self.ws, "push", "-q", "memory", "agent-memory")
        self.git(self.ws, "fetch", "-q", "memory")
        tip = self.git(self.ws, "rev-parse", "agent-memory").stdout.strip()
        for cwd, args in ((mem, ["origin", "HEAD:refs/heads/notes"]), (self.ws, ["origin", f"{tip}:refs/heads/x"]),
                          (self.ws, ["origin", "refs/remotes/memory/agent-memory:refs/heads/x"])):
            with self.subTest(args=args):
                r = self.git(cwd, "push", *args, check=False)
                self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertIn("not the platform's memory repo", r.stderr)
        # a branch made on top of the notes is the notes too
        self.git(mem, "checkout", "-q", "-b", "drafts")
        (mem / "d.md").write_text("d\n")
        self.git(mem, "add", "d.md")
        self.git(mem, "commit", "-q", "-m", "d")
        self.assertNotEqual(self.git(mem, "push", "origin", "drafts", check=False).returncode, 0)
        # with only a remote's copy of the notes here, the same
        self.git(mem, "checkout", "-q", "--detach")
        self.git(self.ws, "branch", "-D", "drafts")
        self.git(self.ws, "worktree", "remove", "--force", mem)
        self.git(self.ws, "branch", "-D", "agent-memory")
        self.assertNotEqual(self.git(self.ws, "push", "origin", f"{tip}:refs/heads/x", check=False).returncode, 0)
        self.assertEqual(self.heads(self.code), set())
        # code still goes, by any name
        self.git(self.ws, "push", "origin", "main", "HEAD:refs/heads/other")
        self.assertEqual(self.heads(self.code), {"refs/heads/main", "refs/heads/other"})

    def test_an_ordinary_push_starts_no_python(self):
        guard = self.tmp / "guard-ran"
        self.install("pre-push", self.hook_text().replace(shlex.quote(PY), f"touch {guard}; {shlex.quote(PY)}"))
        self.git(self.ws, "push", "origin", "main")
        self.assertFalse(guard.exists())
        self.git(self.ws, "push", "memory", "agent-memory")
        self.assertTrue(guard.exists(), "the memory branch's push is judged")

    def test_refuses_deleting_it_there(self):
        self.git(self.ws, "push", "--no-verify", "origin", "agent-memory")   # one that got there before the guard
        self.refused("origin", ":agent-memory")
        self.refused("origin", "--delete", "agent-memory")
        self.assertIn("refs/heads/agent-memory", self.heads(self.code))

    def test_allows_the_memory_remote_and_ordinary_branches(self):
        self.git(self.ws, "push", "memory", "agent-memory")
        self.assertEqual(self.heads(self.memory), {"refs/heads/agent-memory"})
        self.git(self.ws, "push", "origin", "main")
        self.git(self.ws, "checkout", "-q", "-b", "work")
        self.git(self.ws, "push", "-u", "origin", "work")
        self.git(self.ws, "push", "origin", ":work")
        self.assertEqual(self.heads(self.code), {"refs/heads/main"})
        # its URL, however the remote is named
        self.git(self.ws, "push", str(self.memory), "agent-memory")

    def test_another_projects_memory_repo_is_not_this_ones(self):
        (self.tmp / "config" / "projects" / "cafe.yaml").write_text("v: 2\nname: cafe\n")
        other = self.home / "git-origin" / "cafe-memory.git"
        self.git(self.tmp, "init", "-q", "--bare", str(other))
        with mock.patch.dict(os.environ, self.env):
            import project_git
            with mock.patch.object(project_git.hubconf, "projects", lambda: {
                    "shop": {"paths": {"workspace": str(self.ws), "memory": str(self.memory)}},
                    "cafe": {"paths": {"memory": str(other)}}}):
                lines = f"refs/heads/agent-memory {'1' * 40} refs/heads/agent-memory {'0' * 40}\n"
                self.assertIsNone(project_git.memory_push_refusal(lines, "memory", str(self.memory), self.ws))
                self.assertIsNotNone(project_git.memory_push_refusal(lines, "x", str(other), self.ws))
                self.assertIsNone(project_git.memory_push_refusal("refs/heads/main a refs/heads/main b\n", "origin",
                                                                  str(self.code), self.ws))

    def test_chains_to_the_projects_own_hook(self):
        rec = self.tmp / "asked"
        # under its own name: a hook manager (husky, overcommit) reads its hook's type from it
        self.install("own/pre-push", f'#!/bin/sh\necho "$(basename "$0") $1 $2" >> {rec}\ncat >> {rec}\n'
                                     '[ "$(basename "$0")" = pre-push ] || exit 1\n'
                                     '[ "$(git rev-parse --abbrev-ref HEAD)" != refuse ] || exit 1\n')
        self.git(self.ws, "push", "origin", "main")
        got = rec.read_text().splitlines()
        self.assertEqual(got[0], f"pre-push origin {self.code}")
        self.assertTrue(got[1].startswith("refs/heads/main ") and got[1].endswith(" refs/heads/main " + "0" * 40), got)
        self.git(self.ws, "checkout", "-q", "-b", "refuse")
        self.assertNotEqual(self.git(self.ws, "push", "origin", "refuse", check=False).returncode, 0,
                            "the project's own refusal still stops the push")
        # the platform's refusal comes first: the project's hook isn't asked
        rec.write_text("")
        self.refused("origin", "agent-memory")
        self.assertEqual(rec.read_text(), "")

    def test_hub_repo_runs_both_checks(self):
        text = rps.pre_push_hook({"name": rps.hubconf.hub_project()}, shlex.quote(PY), BIN)
        self.assertIn("memory-push-guard", text)
        self.assertIn("private_names.py", text)
        self.assertTrue(text.startswith("#!/bin/sh\n" + rps.MARK))


class Gate(Base):
    def gate(self, mode="apply", doc=None):
        doc = doc or {"v": 2, "name": "shop", "paths": {"workspace": str(self.ws)}}
        r = subprocess.run([PY, "-c", GATE, str(BIN), json.dumps(doc), doc["name"], mode], env=self.env,
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        *said, last = r.stdout.strip().splitlines()
        return [tuple(a) for a in json.loads(last)], "\n".join(said)

    def hook(self, name) -> pathlib.Path:
        return self.ws / ".git" / "hooks" / name

    def test_every_project_gets_it_once(self):
        self.assertEqual(self.gate("report")[0], BOTH)
        self.assertFalse(self.hook("pre-push").exists(), "report writes nothing")
        self.assertEqual(self.gate()[0], BOTH)
        self.assertTrue(self.hook("pre-push").read_text().startswith("#!/bin/sh\n" + rps.MARK))
        self.assertEqual(self.gate()[0], [], "a second render changes nothing")
        self.assertEqual(self.gate("report")[0], [])

    def test_the_projects_own_pre_push_is_kept_and_chained(self):
        own = "#!/bin/sh\necho mine\n"
        self.install("pre-push", own)
        acts, said = self.gate()
        self.assertEqual(acts, BOTH)
        self.assertIn("own/pre-push", said)
        self.assertEqual(self.hook("own/pre-push").read_text(), own)
        self.assertTrue(os.access(self.hook("own/pre-push"), os.X_OK))
        self.assertIn('/own/$(basename "$0")', self.hook("pre-push").read_text())
        self.assertEqual(self.gate()[0], [], "idempotent")
        # uninstalled: the project's own comes back
        r = subprocess.run([PY, "-c", GATE.replace("sys.argv[4] == 'report')", "False, remove_all=True)"), str(BIN),
                            json.dumps({"v": 2, "name": "shop", "paths": {"workspace": str(self.ws)}}), "shop", "x"],
                           env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.hook("pre-push").read_text(), own)
        self.assertFalse(self.hook("own").exists(), "its folder goes once empty")

    def test_both_taken_the_platform_only_detects(self):
        self.install("pre-push", "#!/bin/sh\nexit 0\n")
        self.install("own/pre-push", "#!/bin/sh\nexit 0\n")
        acts, said = self.gate()
        self.assertEqual(acts, [("add", "pre-commit")])
        self.assertIn("not overwriting", said)
        self.assertEqual(self.hook("pre-push").read_text(), "#!/bin/sh\nexit 0\n")


    def test_an_own_folder_that_is_a_link_is_not_followed(self):
        elsewhere = self.tmp / "elsewhere"
        elsewhere.mkdir()
        self.install("pre-push", "#!/bin/sh\nexit 0\n")
        self.hook("own").symlink_to(elsewhere)
        r = subprocess.run([PY, "-c", GATE, str(BIN), json.dumps({"v": 2, "name": "shop", "paths": {
            "workspace": str(self.ws)}}), "shop", "apply"], env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(list(elsewhere.iterdir()), [])
        self.assertEqual(self.hook("pre-push").read_text(), "#!/bin/sh\nexit 0\n", r.stdout + r.stderr)


class Fence(unittest.TestCase):
    def test_the_projects_own_hook_is_named_by_its_place(self):
        import git_fence
        self.assertEqual(git_fence.OWN_HOOKS, rps.OWN)
        with tempfile.TemporaryDirectory() as tmp:
            gd = pathlib.Path(tmp) / ".git"
            (gd / "hooks" / "own").mkdir(parents=True)
            (gd / "hooks" / "own" / "pre-push").write_text("#!/bin/sh\n")
            scan = git_fence.Scan.__new__(git_fence.Scan)
            scan.findings, found = [], []
            scan.wanted_hooks, scan.deadline = {}, float("inf")
            scan.add = found.append
            scan.where = lambda p: str(p)
            scan.entries = lambda d, where=None: iter(sorted(os.scandir(d), key=lambda e: e.name))
            scan.hooks(gd)
            self.assertEqual([(f.get("kind"), f.get("name")) for f in found], [("hook", "own/pre-push")], found)


class BrunnaPush(unittest.TestCase):
    def test_the_memory_branch_is_refused(self):
        import git_remote
        owned = mock.Mock()
        owned.git.return_value = subprocess.CompletedProcess([], 0, "", "")
        doc = {"paths": {"origin": "git@github.com:o/shop.git", "workspace": str(ROOT)}}
        with mock.patch.object(git_remote, "check_origin", lambda o: o), \
                mock.patch.object(git_remote, "push_credential_env", lambda *a: {}), \
                mock.patch.object(git_remote, "Owned", lambda *a: owned), \
                mock.patch.object(git_remote, "broker_dir", lambda p: pathlib.Path("/nonexistent")), \
                mock.patch.object(git_remote, "remote_heads") as heads, tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(git_remote.Refused) as e:
                git_remote.prepare("shop", doc, "agent-memory", pathlib.Path(tmp), owner_form=True)
            self.assertIn("agent-memory", str(e.exception))
            self.assertEqual(e.exception.check, "ref")
            heads.assert_not_called()   # refused before the remote is contacted


if __name__ == "__main__":
    unittest.main()
