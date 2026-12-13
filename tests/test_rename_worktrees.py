"""Renaming a project moves its folder; every worktree of its repo keeps working, the user's as well as the notes'.

    bin/py -m unittest tests.test_rename_worktrees
"""
import os
import pathlib
import shutil
import subprocess
import sys
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
import test_onboard_push  # noqa: E402

git = test_onboard_push.git


class Rename(unittest.TestCase):
    setUp = test_onboard_push.Onboard.setUp
    onboard, repo = test_onboard_push.Onboard.onboard, test_onboard_push.Onboard.repo

    def rename(self, *args):
        r = subprocess.run(["bash", str(ROOT / "bin" / "rename-project.sh"), *map(str, args)], capture_output=True, text=True,
                           env=self.env, timeout=120, cwd=self.home)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def test_worktrees_inside_the_folder_and_elsewhere(self):
        p = self.repo("shop")
        self.assertEqual(self.onboard("--no-remote", p).returncode, 0)
        (self.hub / "legacy-paths.tsv").write_text("name\tpath\tnote\n")
        inside, outside = p / ".claude" / "worktrees" / "fix", self.home / "elsewhere" / "try out"
        gone = self.home / "unplugged"
        for n, wt in (("fix", inside), ("try", outside), ("gone", gone)):
            git(p, "worktree", "add", "-q", "-b", n, str(wt), env=self.env)
        with open(p / ".git" / "info" / "exclude", "a") as f:
            f.write(".claude/\n.agent-memory\n")
        gone.rename(self.home / "unplugged-disk")
        for wt in (inside, outside):
            (wt / ".agent-memory").symlink_to(p / ".agent-memory")
        (outside / "wip.txt").write_text("not committed\n")
        out = self.rename("shop", "store", "--apply")
        new = self.ws / "store"
        self.assertTrue(p.is_symlink() and p.resolve() == new.resolve(), "the old path is a link to the new one (sessions)")
        for wt in (new / ".claude" / "worktrees" / "fix", outside, new / ".agent-memory"):
            with self.subTest(worktree=wt):
                common = git(wt, "rev-parse", "--path-format=absolute", "--git-common-dir", env=self.env).strip()
                self.assertEqual(os.path.realpath(common), os.path.realpath(new / ".git"))
                git(wt, "status", env=self.env)
        listed = git(new, "worktree", "list", "--porcelain", env=self.env)
        for wt in (new / ".claude" / "worktrees" / "fix", outside):
            self.assertIn(f"worktree {wt.resolve()}\n", listed)
            self.assertTrue((wt / ".agent-memory" / "STATE.md").exists(), "its link to the notes follows")
        self.assertNotIn(str(p) + "/", listed)
        self.assertEqual((outside / "wip.txt").read_text(), "not committed\n")
        # the one that wasn't there is named, with the command that puts it right
        line = next(x for x in out.splitlines() if str(gone) in x)
        (self.home / "unplugged-disk").rename(gone)
        subprocess.run(line[line.index("git -C"):], shell=True, check=True, env=self.env, capture_output=True)
        git(gone, "status", env=self.env)

    def bare(self, rel) -> pathlib.Path:
        b = self.home / "remotes" / rel
        git(self.home, "init", "-q", "--bare", str(b), env=self.env)
        return b

    def onboarded_with_origin(self) -> tuple[pathlib.Path, pathlib.Path]:
        old = self.bare("o/shop.git")
        p = self.repo("shop", str(old))
        git(p, "push", "-q", "origin", "HEAD:main", env=self.env)
        r = self.onboard(p)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        (self.hub / "legacy-paths.tsv").write_text("")
        return p, old

    def test_origin_given_is_re_pointed_fetch_and_push(self):
        p, old = self.onboarded_with_origin()
        git(p, "config", "remote.origin.pushurl", str(old), env=self.env)   # push URLs of its own go too
        git(p, "config", "--add", "remote.origin.pushurl", str(self.bare("o/backup.git")), env=self.env)
        git(p, "config", "--add", "remote.origin.url", str(self.bare("o/second.git")), env=self.env)   # every url line
        new = self.bare("n/store.git")
        out = self.rename("shop", "store", "--origin", new)
        self.assertIn(f"origin {old} {self.home / 'remotes' / 'o' / 'backup.git'} → {new} (fetch and push)", out)
        self.assertEqual(git(p, "remote", "get-url", "origin", env=self.env).strip(), str(old), "a dry-run changes nothing")
        self.rename("shop", "store", "--origin", new, "--apply")
        s = self.ws / "store"
        self.assertEqual(git(s, "remote", "get-url", "origin", env=self.env).strip(), str(new))
        self.assertEqual(git(s, "remote", "get-url", "--push", "--all", "origin", env=self.env).split(), [str(new)])
        self.assertEqual(git(s, "config", "--get-all", "remote.origin.url", env=self.env).split(), [str(new)])
        self.assertEqual(subprocess.run(["git", "-C", str(s), "config", "--get-all", "remote.origin.pushurl"],
                                        env=self.env, capture_output=True).returncode, 1, "no pushurl left")
        self.assertIn(str(new), (self.hub / "projects" / "store.yaml").read_text())

    def rename_fails(self, *args, env=None) -> str:
        r = subprocess.run(["bash", str(ROOT / "bin" / "rename-project.sh"), *map(str, args)], capture_output=True,
                           text=True, env={**self.env, **(env or {})}, timeout=120, cwd=self.home)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout + r.stderr

    def test_a_hub_step_that_stops_leaves_origin_as_it_was(self):
        """Its message says nothing was moved: origin is re-pointed only after the hub machine's step."""
        p, old = self.onboarded_with_origin()
        new = self.bare("n/store.git")
        record = self.home / "state" / "restore" / "shop" / "record.json"
        record.parent.mkdir(parents=True)
        record.write_text("{}")
        out = self.rename_fails("shop", "store", "--origin", new, "--apply", env={"AGENT_HUB_STATE": str(self.home / "state")})
        self.assertIn("nothing was moved on the hub machine", out)
        self.assertEqual(git(p, "remote", "get-url", "origin", env=self.env).strip(), str(old))

    def test_a_repo_left_without_origin_touches_no_mirror(self):
        p, old = self.onboarded_with_origin()
        mirrors = self.home / "git-origin" / "mirrors"
        git(self.home, "clone", "-q", "--mirror", str(old), str(mirrors / "shop.git"), env=self.env)
        (self.hub / "mirror-list.txt").write_text(f"{old}\n")
        git(p, "remote", "remove", "origin", env=self.env)
        out = self.rename("shop", "store")
        self.assertNotIn("moved aside to", out)
        self.rename("shop", "store", "--apply")
        self.assertEqual((self.hub / "mirror-list.txt").read_text(), f"{old}\n", "no (native) line")
        self.assertTrue((mirrors / "shop.git").is_dir())

    def test_no_old_mirror_is_said(self):
        p, old = self.onboarded_with_origin()
        new = self.bare("n/store.git")
        out = self.rename("shop", "store", "--origin", new, "--apply")
        self.assertIn("no mirror shop.git in ~/git-origin/mirrors", out)

    def test_without_origin_a_mismatch_is_said(self):
        p, old = self.onboarded_with_origin()
        other = self.bare("o/elsewhere.git")
        git(p, "remote", "set-url", "origin", str(other), env=self.env)
        out = self.rename("shop", "store")
        self.assertIn(f"origin ({other}, pushes to {other}) is not the registry's paths.origin ({old})", out)
        self.assertNotIn("(fetch and push)", out, "nothing to re-point: no --origin")
        # the same URL given again: nothing to re-point, nothing said
        out = self.rename("shop", "store", "--origin", other)
        self.assertNotIn("(fetch and push)", out)
        self.assertNotIn("is not the registry's", out)

    def test_the_old_mirror_is_kept_not_pruned(self):
        p, old = self.onboarded_with_origin()
        git(p, "push", "-q", "origin", "HEAD:only-in-the-old", env=self.env)
        mirrors = self.home / "git-origin" / "mirrors"
        git(self.home, "clone", "-q", "--mirror", str(old), str(mirrors / "shop.git"), env=self.env)
        (self.hub / "mirror-list.txt").write_text(f"{old}\n")
        new = self.bare("n/store.git")
        git(p, "push", "-q", str(new), "HEAD:main", env=self.env)
        out = self.rename("shop", "store", "--origin", new)
        self.assertIn("moved aside to shop.before-store.git", out)
        self.rename("shop", "store", "--origin", new, "--apply")
        aside = mirrors / "shop.before-store.git"
        self.assertFalse((mirrors / "shop.git").exists())
        self.assertEqual(git(self.home, "--git-dir", str(aside), "remote", "get-url", "origin", env=self.env).strip(),
                         str(old), "never re-pointed")
        self.assertEqual((self.hub / "mirror-list.txt").read_text(), f"{new}\n")
        # the next mirror backup leaves it as it was: the branch only the old repo had is still there
        r = subprocess.run(["bash", str(ROOT / "bin" / "mirror-backup.sh")], env=self.env, capture_output=True,
                           text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("refs/heads/only-in-the-old", git(self.home, "--git-dir", str(aside), "for-each-ref", env=self.env))
        self.assertTrue((mirrors / "store.git").is_dir(), "the new URL got its own mirror")
        self.assertNotIn("only-in-the-old", git(self.home, "--git-dir", str(mirrors / "store.git"), "for-each-ref",
                                                env=self.env))

    def test_the_memory_sync_gets_through_the_pre_push_guard(self):
        """An onboarded project's own memory sync, through the managed pre-push (tests/test_memory_push_guard.py): its
        registered memory repo is let through, its code remote is not."""
        import importlib.machinery
        import importlib.util
        import shlex
        loader = importlib.machinery.SourceFileLoader("rps_rename", str(ROOT / "bin" / "render-project-settings.py"))
        rps = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
        loader.exec_module(rps)
        p, old = self.onboarded_with_origin()
        hook = p / ".git" / "hooks" / "pre-push"
        hook.write_text(rps.pre_push_hook({"name": "shop"}, shlex.quote(sys.executable), self.hub / "bin"))
        hook.chmod(0o755)
        mem = p / ".agent-memory"
        (mem / "memory" / "2026-12-09.md").write_text("a note\n")
        r = subprocess.run(["bash", str(self.hub / "bin" / "git-sync-memory.sh")], cwd=mem, env=self.env,
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        bare = self.home / "git-origin" / "shop-memory.git"
        self.assertEqual(git(bare, "rev-parse", "agent-memory", env=self.env), git(mem, "rev-parse", "HEAD", env=self.env))
        r = subprocess.run(["git", "-C", str(mem), "push", "origin", "agent-memory"], env=self.env, capture_output=True,
                           text=True, timeout=60)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("not the platform's memory repo", r.stderr)

    # data outside its folder, its own by a folder named after it (registry data:, project_data.named_folder) ----------

    def with_data(self) -> pathlib.Path:
        p = self.repo("shop")
        self.assertEqual(self.onboard("--no-remote", p).returncode, 0)
        (self.hub / "legacy-paths.tsv").write_text("")
        entry = self.hub / "projects" / "shop.yaml"
        entry.write_text(entry.read_text() + "data:\n- path: ~/shop/models\n  what: weights\n"
                         "- path: ~/shop/bench\n  what: results\n- path: ~/workspace/shop/out\n  what: its output\n"
                         "- path: ~/.cache/shop/dl\n  what: downloads\n"
                         "secrets:\n- name: shop-key\n  path: ~/shop/keys/k\n")
        (self.home / "shop" / "models").mkdir(parents=True)
        (self.home / "shop" / "models" / "w.bin").write_text("w\n")
        (self.home / "shop" / "bench").mkdir()
        (self.home / ".cache" / "shop" / "dl").mkdir(parents=True)
        return p

    def check_registry(self) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(ROOT / "bin" / "registry.py"), "check"], env=self.env,
                              capture_output=True, text=True, timeout=120, cwd=self.home)

    def test_a_data_folder_named_after_it_is_planned_and_moved(self):
        self.with_data()
        out = self.rename("shop", "store")
        lines = [x for x in out.splitlines() if "data folder" in x]
        self.assertEqual(lines, ["  data folder             mv ~/shop → ~/store, and ~/shop left as a link to it; its "
                                 "data: and secrets: paths follow",
                                 "  data folder             mv ~/.cache/shop → ~/.cache/store, and ~/.cache/shop left as a "
                                 "link to it; its data: and secrets: paths follow"], "two paths in one folder move it once")
        self.assertTrue((self.home / "shop").is_dir() and not (self.home / "shop").is_symlink(), "a dry-run moves nothing")
        self.rename("shop", "store", "--apply")
        self.assertEqual((self.home / "store" / "models" / "w.bin").read_text(), "w\n")
        self.assertTrue((self.home / "shop").is_symlink())
        self.assertEqual(os.readlink(self.home / "shop"), "store")
        self.assertTrue((self.home / ".cache" / "store" / "dl").is_dir() and (self.home / ".cache" / "shop").is_symlink())
        self.assertEqual((self.home / "shop" / "models" / "w.bin").read_text(), "w\n", "a path handed out still reads")
        doc = yaml.safe_load((self.hub / "projects" / "store.yaml").read_text())
        self.assertEqual([d["path"] for d in doc["data"]],
                         ["~/store/models", "~/store/bench", "~/workspace/store/out", "~/.cache/store/dl"])
        self.assertEqual(doc["secrets"][0]["path"], "~/store/keys/k")
        r = self.check_registry()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_a_data_folder_whose_new_path_exists_is_refused_before_anything_moves(self):
        p = self.with_data()
        (self.home / ".cache" / "store").mkdir()   # the second folder's new path: the first doesn't move either
        for args in ([], ["--apply"]):
            with self.subTest(args=args):
                out = self.rename_fails("shop", "store", *args)
                self.assertIn("on the hub machine, ~/.cache/store already exists; nothing was changed", out)
        self.assertTrue((self.home / "shop").is_dir() and not (self.home / "shop").is_symlink())
        self.assertFalse((self.home / "store").exists())
        self.assertTrue(p.is_dir() and not p.is_symlink(), "the project's folder stayed")
        self.assertFalse((self.ws / "store").exists())
        self.assertTrue((self.home / "shop" / "models" / "w.bin").is_file())
        self.assertTrue((self.home / "git-origin" / "shop-memory.git").is_dir())
        self.assertTrue((self.hub / "projects" / "shop.yaml").is_file())

    def test_a_refused_registry_commit_is_said_with_the_command_to_finish(self):
        p = self.repo("shop")
        self.assertEqual(self.onboard("--no-remote", p).returncode, 0)
        (self.hub / "legacy-paths.tsv").write_text("")
        stub = self.hub / "bin" / "commit-hub-files.sh"
        stub.unlink()
        stub.symlink_to(ROOT / "bin" / "commit-hub-files.sh")
        git(self.hub, "init", "-q", env=self.env)
        git(self.hub, "add", "projects", env=self.env)
        git(self.hub, "commit", "-q", "-m", "registry", env=self.env)
        hook = self.hub / ".git" / "hooks" / "pre-commit"
        hook.write_text("#!/bin/sh\necho 'config-check: refused' >&2\nexit 1\n")
        hook.chmod(0o755)
        out = self.rename_fails("shop", "store", "--apply")
        self.assertIn(f"the registry change is staged in {self.hub} but not committed", out)
        self.assertIn("projects/store.yaml", git(self.hub, "diff", "--cached", "--name-only", env=self.env))
        self.assertTrue((self.ws / "store").is_dir(), "the rest of the rename is done")
        # the command it gives finishes it once what refused it is fixed
        hook.unlink()
        command = next(x for x in out.splitlines() if "but not committed" in x).split("then: ", 1)[1]
        r = subprocess.run(command, shell=True, env=self.env, capture_output=True, text=True, timeout=120, cwd=self.home)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(git(self.hub, "diff", "--cached", "--name-only", env=self.env), "")
        self.assertIn("projects/store.yaml", git(self.hub, "show", "--name-only", "HEAD", env=self.env))

    def test_without_other_worktrees(self):
        p = self.repo("shop")
        self.assertEqual(self.onboard("--no-remote", p).returncode, 0)
        (self.hub / "legacy-paths.tsv").write_text("")
        self.rename("shop", "store", "--apply")
        git(self.ws / "store" / ".agent-memory", "status", env=self.env)
        shutil.rmtree(self.ws / "store")


if __name__ == "__main__":
    unittest.main()
