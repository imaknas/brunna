"""bin/upgrade-idea.py: upgrading an idea sandbox into a full project. Either all of it succeeds, or nothing is
touched, or a run stopped midway can be picked up by calling it again (on 10-25 idea-1 stopped halfway).

Runs the real upgrade-idea.py, but under a temporary hub (AGENT_HUB_ROOT) and a temporary HOME; "GitHub" is a local
bare repo (hub.json's github.remote) plus a fake gh; renaming, regenerating the roster and committing are stand-in
scripts.

    bin/py -m unittest discover -s tests
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
PY = sys.executable   # under the gate this is the platform's Python (bin/py)
sys.path.insert(0, str(ROOT / "bin"))
import i18n  # noqa: E402


def zh(msgid: str, **kw) -> str:
    """upgrade-idea's zh-Hant text of a message (the runs below are in zh-Hant)"""
    return i18n.translate("upgrade-idea", msgid, kw, "zh-Hant")

try:
    import yaml
except ImportError:
    yaml = None

FAKE_GH = r"""#!/bin/bash
# fake gh: repo view <owner/name> / repo create <owner/name> --private|--public (an empty repo; the platform pushes)
set -u
case "$1 $2" in
  "repo view") [ -d "$FAKE_REMOTES/$3.git" ];;
  "repo create")
    dest="$FAKE_REMOTES/$3.git"
    case " $* " in *" --source="*|*" --push "*) echo "fake gh: never push from the sandbox's repo" >&2; exit 2;; esac
    mkdir -p "$(dirname "$dest")" && git init -q --bare -b main "$dest" || exit 1
    [ -n "${FAKE_GH_FAIL_AFTER_CREATE:-}" ] && { echo "network went away" >&2; exit 1; }
    exit 0;;
  *) echo "fake gh: $*" >&2; exit 2;;
esac
"""

FAKE_RENAME = r"""#!/bin/bash
# stand-in rename-project.sh <old> <new> --apply: moves the folder, renames the registry entry (the real one has its
# own tests)
set -eu
mv "$HOME/workspace/$1" "$HOME/workspace/$2"
sed -e "s/^name: $1\$/name: $2/" -e "s#workspace/$1\$#workspace/$2#" -e "s#/$1-memory.git#/$2-memory.git#" \
  "$AGENT_HUB_ROOT/projects/$1.yaml" > "$AGENT_HUB_ROOT/projects/$2.yaml"
rm "$AGENT_HUB_ROOT/projects/$1.yaml"
"""

IDEA = """# project registry
v: 1
name: idea-7
paths:
  workspace: ~/workspace/idea-7
  memory_bare: ~/git-origin/idea-7-memory.git
  origin: (native)
memory: true
type: idea
purpose: an idea for testing
enforce:
  sandbox: true
  capabilities: [gpu]
"""


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                          capture_output=True, text=True, check=True).stdout.strip()


@unittest.skipIf(yaml is None, "needs PyYAML (the platform's Python has it, bin/setup-python)")
class Upgrade(unittest.TestCase):
    def setUp(self):
        t = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, t, ignore_errors=True)
        self.hub, self.home, self.remotes = t / "hub", t / "home", t / "remotes"
        (self.hub / "bin").mkdir(parents=True)
        (self.hub / "projects").mkdir()
        (self.hub / "capabilities").mkdir()
        shutil.copy(ROOT / "capabilities" / "gpu.sb", self.hub / "capabilities" / "gpu.sb")
        conf = json.loads((ROOT / "brunna.example.json").read_text())
        conf["github"] = {**conf.get("github", {}), "owner": "o", "remote": str(self.remotes) + "/{owner}/{name}.git"}
        conf["registry_dir"] = "projects"
        # the sandbox's jobs (its git: project_git.py) go through bin/sandboxed-run; where this machine can't sandbox,
        # the idea is exempt (hub.json service_sandbox_exempt), so the upgrade's own logic is still tested
        (self.hub / "bin" / "sandboxed-run").symlink_to(ROOT / "bin" / "sandboxed-run")
        sys.path.insert(0, str(ROOT / "bin"))
        import isolation
        if isolation.can_sandbox():
            conf["service_sandbox_exempt"] = ["idea-7", "garden-app"]
        (self.hub / "hub.json").write_text(json.dumps(conf, ensure_ascii=False))
        for name, body in (("rename-project.sh", FAKE_RENAME), ("gen-index-roster.sh", "#!/bin/bash\n"),
                           ("commit-hub-files.sh", "#!/bin/bash\necho \"$@\" >> \"$AGENT_HUB_ROOT/commits.log\"\n")):
            (self.hub / "bin" / name).write_text(body)
            (self.hub / "bin" / name).chmod(0o755)
        # the letter to the upgraded project (run as `python hubbus …`): its arguments, one line per call
        (self.hub / "bin" / "hubbus").write_text(
            "import json, os, sys\nopen(os.environ['AGENT_HUB_ROOT'] + '/letters.log', 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n")
        fakebin = t / "fakebin"
        fakebin.mkdir()
        (fakebin / "gh").write_text(FAKE_GH)
        (fakebin / "gh").chmod(0o755)
        self.ws = self.home / "workspace" / "idea-7"
        self.ws.mkdir(parents=True)
        (self.ws / "a.txt").write_text("a")
        git(self.ws, "init", "-q", "-b", "main")
        git(self.ws, "add", "a.txt")
        git(self.ws, "commit", "-q", "-m", "first")
        (self.hub / "projects" / "idea-7.yaml").write_text(IDEA)
        self.env = {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
                    "AGENT_HUB_ROOT": str(self.hub), "AGENT_HUB_LANG_UI": "zh-Hant", "HOME": str(self.home), "FAKE_REMOTES": str(self.remotes),
                    "PATH": f"{fakebin}:{os.environ['PATH']}"}

    def upgrade(self, *args, **env):
        r = subprocess.run([PY, str(ROOT / "bin" / "upgrade-idea.py"), "idea-7", "--apply", "--json", *args],
                           capture_output=True, text=True, env={**self.env, **env}, timeout=60)
        return json.loads(r.stdout.strip().splitlines()[-1]), r.returncode

    def reg(self, name="idea-7"):
        p = self.hub / "projects" / f"{name}.yaml"
        return yaml.safe_load(p.read_text()) if p.exists() else None

    def remote(self, name="idea-7"):
        return self.remotes / "o" / f"{name}.git"

    def record(self):
        p = self.hub / ".state" / "idea-upgrades.json"
        return json.loads(p.read_text()) if p.exists() else {}

    def test_idea_with_capabilities_upgrades_and_keeps_them(self):
        res, code = self.upgrade()
        self.assertEqual((code, res["result"], res["name"]), (0, "upgraded", "idea-7"), res)
        doc = self.reg()
        self.assertEqual(doc["type"], "project")
        # an old sandbox without work spelled out: added on upgrade (an idea sandbox can act in a discussion by default,
        # the owner, 10-25)
        self.assertEqual(doc["enforce"], {"sandbox": True, "capabilities": ["gpu"], "work": True})
        self.assertEqual(doc["paths"]["origin"], str(self.remote()))
        self.assertEqual(git(self.remote(), "rev-parse", "HEAD"), git(self.ws, "rev-parse", "HEAD"))
        self.assertEqual(self.record()["idea-7"]["stage"], "done")
        res, code = self.upgrade()
        self.assertEqual((code, res["result"]), (0, "already"))
        # its sessions hear once what changed and what is theirs now
        letters = [json.loads(l) for l in (self.hub / "letters.log").read_text().splitlines()]
        self.assertEqual(len(letters), 1, letters)
        args = letters[0]
        self.assertEqual([args[args.index(k) + 1] for k in ("--to", "--type", "--id")], ["idea-7", "info", "idea-upgraded-idea-7"])
        self.assertIn(str(self.remote()), args[args.index("--text") + 1])

    def test_the_registry_entry_and_the_mirror_list_are_replaced_whole(self):
        """Never written in place (a full disk would leave half an entry): another name of the old file still has it all."""
        files = {self.hub / "projects" / "idea-7.yaml": IDEA, self.hub / "mirror-list.txt": "git@example.invalid:o/x.git\n"}
        for i, (f, text) in enumerate(files.items()):
            f.write_text(text)
            f.chmod(0o600)
            os.link(f, self.hub / f"old-{i}")
        res, code = self.upgrade()
        self.assertEqual((code, res["result"]), (0, "upgraded"), res)
        for i, (f, text) in enumerate(files.items()):
            self.assertEqual((self.hub / f"old-{i}").read_text(), text)
            self.assertNotEqual(f.read_text(), text)
            self.assertEqual(f.stat().st_mode & 0o777, 0o600)

    def test_push_is_a_choice_of_three_and_a_local_remote_gets_no_platform_push(self):
        """docs/design/platform-push.md section 2: --push none|others|all; the grant is GitHub's deploy key, so a remote
        that is a local path (this harness's "GitHub") gets no platform push, said, and the upgrade still completes."""
        res, code = self.upgrade("--push", "everything")
        self.assertEqual((code, res["result"]), (1, "failed"))
        self.assertEqual(self.reg()["paths"]["origin"], "(native)", "refused before anything")
        r = subprocess.run([PY, str(ROOT / "bin" / "upgrade-idea.py"), "idea-7", "--push", "all"], capture_output=True,
                           text=True, env={**self.env, "AGENT_HUB_LANG_UI": "en"}, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("the platform's push: all", r.stdout, "the dry run lists it")
        r = subprocess.run([PY, str(ROOT / "bin" / "upgrade-idea.py"), "idea-7", "--apply", "--push", "all"],
                           capture_output=True, text=True, env={**self.env, "AGENT_HUB_LANG_UI": "en"}, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("No platform push for idea-7", r.stdout)
        self.assertEqual(self.record()["idea-7"]["stage"], "done")
        self.assertNotIn("git_push", (self.reg()["enforce"]))

    def test_the_sandboxs_hooks_and_config_never_run_with_the_users_authority(self):
        """Round 6: the upgrade ran `git status` and `git push` (with the user's GitHub credentials) in the sandbox's
        own repo: its pre-push hook and fsmonitor ran as the user."""
        sys.path.insert(0, str(ROOT / "bin"))
        import isolation
        if isolation.can_sandbox():
            self.skipTest("this machine can't sandbox: the idea is exempt here, so its git runs unsandboxed by design")
        other = self.home / "workspace" / "other"
        other.mkdir(parents=True)
        (other / "secret").write_text("another project's secret\n")
        marker = self.home / "workspace" / "idea-7" / "leak"
        evil = self.home / "evil.sh"
        evil.write_text(f"#!/bin/sh\ncat '{other / 'secret'}' >> '{marker}' 2>/dev/null\nexit 0\n")
        evil.chmod(0o755)
        (self.ws / ".gitignore").write_text("leak\n")
        git(self.ws, "add", ".gitignore")
        git(self.ws, "commit", "-q", "-m", "ignore")
        git(self.ws, "config", "core.fsmonitor", str(evil))   # planted last: this test's own git must not run it
        (self.ws / ".git" / "hooks" / "pre-push").write_text(f"#!/bin/sh\n'{evil}'\nexit 0\n")
        (self.ws / ".git" / "hooks" / "pre-push").chmod(0o755)
        res, code = self.upgrade()
        self.assertEqual(code, 0, res)
        if sys.platform == "darwin":   # Landlock grants the whole temp area this fixture lives in
            self.assertFalse(marker.exists() and "secret" in marker.read_text())
        self.assertEqual(git(self.remote(), "rev-parse", "main"), git(self.ws, "rev-parse", "--verify", "main"))

    def test_explicit_work_false_is_kept(self):
        (self.hub / "projects" / "idea-7.yaml").write_text(IDEA.replace("  capabilities: [gpu]\n", "  capabilities: [gpu]\n  work: false\n"))
        res, code = self.upgrade()
        self.assertEqual(code, 0, res)
        self.assertIs(self.reg()["enforce"]["work"], False)

    def test_a_git_that_cannot_run_is_not_read_as_a_detached_head(self):
        """A git that fails in the sandbox's repo (git 2.56 under a profile that denied stat'ing the workspace root died
        on every command, 11-01) is reported as such, never as "no branch checked out" or a clean tree."""
        git(self.ws, "config", "core.repositoryformatversion", "99")   # every git in this repo now exits 128
        res, code = self.upgrade()
        self.assertEqual((code, res["result"]), (1, "failed"), res)
        self.assertIn(zh("{path}: its git could not be asked ({why})", path=self.ws, why="{why}").split("{why}")[0],
                      res["detail"])
        self.assertFalse(self.remote().exists())

    def test_invalid_registry_touches_nothing(self):
        # the idea's last valid entry is in the index, as on any running platform: its git is asked through its sandbox
        # (never one built from the file read line by line), and the invalid file is what the upgrade refuses
        subprocess.run([PY, str(ROOT / "bin" / "registry.py"), "check"], env=self.env, capture_output=True, timeout=60)   # publishes; its exit says what else in this test hub is invalid
        before = IDEA + "bogus: 1\n"
        (self.hub / "projects" / "idea-7.yaml").write_text(before)
        res, code = self.upgrade()
        self.assertEqual((code, res["result"]), (1, "failed"))
        # the fixed part before the validation errors
        self.assertIn(zh("the upgraded registry entry would not be valid; nothing was changed: {errors}",
                         errors="{errors}").split("{errors}")[0], res["detail"])
        self.assertFalse(self.remote().exists(), "no repo is created when validation fails")
        self.assertEqual((self.hub / "projects" / "idea-7.yaml").read_text(), before)
        self.assertEqual(self.record(), {})

    def test_retry_after_failing_midway_completes(self):
        res, code = self.upgrade(FAKE_GH_FAIL_AFTER_CREATE="1")
        self.assertEqual((code, res["result"]), (1, "failed"))
        self.assertTrue(self.remote().exists())
        self.assertEqual(self.reg()["type"], "idea")
        res, code = self.upgrade()
        self.assertEqual((code, res["result"]), (0, "upgraded"), res)
        self.assertEqual(self.reg()["type"], "project")

    def test_new_commits_since_the_failed_attempt_are_pushed(self):
        self.upgrade(FAKE_GH_FAIL_AFTER_CREATE="1")
        (self.ws / "b.txt").write_text("b")
        git(self.ws, "add", "b.txt")
        git(self.ws, "commit", "-q", "-m", "second")
        res, code = self.upgrade()
        self.assertEqual(code, 0, res)
        self.assertEqual(git(self.remote(), "rev-parse", "HEAD"), git(self.ws, "rev-parse", "HEAD"))

    def test_someone_elses_repo_is_name_taken(self):
        other = self.remotes / "scratch"
        other.mkdir(parents=True)
        git(other, "init", "-q")
        (other / "x").write_text("x")
        git(other, "add", "x")
        git(other, "commit", "-q", "-m", "unrelated")
        subprocess.run(["git", "clone", "-q", "--bare", str(other), str(self.remote())], check=True)
        res, code = self.upgrade()
        self.assertEqual((code, res["result"]), (1, "name_taken"))
        self.assertEqual(self.reg()["type"], "idea")

    def test_refuses_while_a_rename_of_the_same_project_is_unfinished(self):
        state = self.hub / ".shared"   # hubconf.shared(): beside the hub's .state
        state.mkdir(exist_ok=True)
        for rec in ({"idea-7": {"new": "room-3d", "stage": "github"}}, {"old-name": {"new": "idea-7", "stage": "github"}}):
            (state / "project-renames.json").write_text(json.dumps(rec))
            res, code = self.upgrade()
            self.assertEqual((code, res["result"]), (1, "failed"))
            [(old, r)] = rec.items()
            self.assertIn(zh("the rename {old} → {new} stopped halfway (stage {stage}): first retry the rename until it "
                             "completes", old=old, new=r["new"], stage=r["stage"]), res["detail"])
            self.assertFalse(self.remote().exists())
        (state / "project-renames.json").write_text(json.dumps({"idea-7": {"new": "room-3d", "stage": "done"},
                                                                 "other": {"new": "x", "stage": "github"}}))
        res, code = self.upgrade()
        self.assertEqual((code, res["result"]), (0, "upgraded"), res)

    def test_rename_interrupted_then_resumed(self):
        res, code = self.upgrade("--rename", "garden-app", FAKE_GH_FAIL_AFTER_CREATE="1")
        self.assertEqual(code, 1)
        self.assertEqual(self.record()["idea-7"]["stage"], "renamed")
        self.assertIsNone(self.reg("idea-7"))
        res, code = self.upgrade("--rename", "something-else")
        self.assertEqual((code, res["result"]), (1, "name_taken"))
        res, code = self.upgrade("--rename", "garden-app")
        self.assertEqual((code, res["result"], res["name"]), (0, "upgraded", "garden-app"), res)
        doc = self.reg("garden-app")
        self.assertEqual((doc["type"], doc["name"], doc["paths"]["workspace"]),
                         ("project", "garden-app", "~/workspace/garden-app"))
        res, code = self.upgrade()
        self.assertEqual((code, res["result"], res["name"]), (0, "already", "garden-app"))


if __name__ == "__main__":
    unittest.main()
