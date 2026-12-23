"""The memory branch holds only plain notes, checked as a commit is made: every onboarded repo's managed pre-commit
(bin/render-project-settings.py pre_commit_hook -> bin/memory_paths.py staged) refuses, on that branch, a commit adding
what it may not hold, and says how to leave it out; every other branch commits as before; gate() keeps a pre-commit the
project had, and the platform's runs it first.

    bin/py -m unittest tests.test_memory_commit_check
"""
import os
import pathlib
import re
import shlex
import subprocess
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import test_memory_push_guard as guard  # noqa: E402

rps, BIN, PY = guard.rps, guard.BIN, guard.PY


class Repo(guard.Base):
    def setUp(self):
        super().setUp()
        self.install("pre-commit", rps.pre_commit_hook(shlex.quote(PY), BIN))
        self.mem = self.ws / ".agent-memory"
        self.git(self.ws, "worktree", "add", "-q", self.mem, "agent-memory")

    def put(self, path, text="x\n", mode=0o644):
        f = self.mem / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
        f.chmod(mode)

    def commit(self, *args, cwd=None):
        return self.git(cwd or self.mem, "commit", "-q", "-m", "notes", *args, check=False)

    def leave_out(self, said):
        """The command the refusal names, run from the project's folder."""
        self.git(self.ws, *shlex.split(re.search(r"^  git (-C .*)$", said, re.M)[1]))

    def tip(self):
        return self.git(self.mem, "rev-parse", "HEAD").stdout

    def refused(self, *args):
        before = self.tip()
        r = self.commit(*args)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.tip(), before)
        return r.stderr


class Check(Repo):
    def test_a_cache_among_the_notes_is_refused_and_the_command_it_names_works(self):
        self.put("memory/2026-01-01.md")
        for n in range(8):
            self.put(f"memory/raw/run 1/.cache/shaders/0{n}/{n}")
        self.put("memory/raw/run 1/out.log")
        self.git(self.mem, "add", "memory")
        said = self.refused()
        self.assertIn('"memory/raw/run 1/.cache" (a hidden name), 8 files', said)
        self.assertEqual(said.count(".cache"), 2, "the folder once, and once in the command")
        self.leave_out(said)
        self.assertEqual(self.commit().returncode, 0)
        self.assertEqual(self.git(self.mem, "show", "--format=", "--name-only", "HEAD").stdout.splitlines(),
                         ["memory/2026-01-01.md", "memory/raw/run 1/out.log"])
        self.assertTrue((self.mem / "memory/raw/run 1/.cache/shaders/00/0").exists(), "left in the folder")

    def test_each_kind_is_refused_and_named(self):
        for path, mode, why in (("notes.md", 0o644, "outside what a memory branch holds"), ("memory/.env", 0o644, "a hidden name"),
                                ("memory/x/CLAUDE.md", 0o644, "a rules file's name"), ("memory/run.sh", 0o755, "mode 100755")):
            with self.subTest(path=path):
                self.put(path, mode=mode)
                self.git(self.mem, "add", "-f", path)
                said = self.refused()
                self.assertIn(f'"{path}" ({why})', said)
                self.assertEqual("chmod -x" in said, mode == 0o755)
                self.git(self.mem, "rm", "-qf", "--cached", path)

    def test_the_command_takes_names_as_they_are(self):
        for n in ("memory/a.md", "memory/\u7b46\u8a18.md", "memory/.*", ":x"):
            self.put(n)
        self.git(self.mem, "--literal-pathspecs", "add", "-f", "memory", ":x")
        self.leave_out(self.refused())
        self.assertEqual(self.commit().returncode, 0)
        self.assertEqual(self.git(self.mem, "show", "--format=", "--name-only", "-z", "HEAD").stdout.strip("\0").split("\0"),
                         ["memory/a.md", "memory/\u7b46\u8a18.md"])

    def test_on_a_branch_with_no_commit_yet(self):
        self.git(self.mem, "update-ref", "-d", "HEAD")
        self.put("memory/.x")
        self.git(self.mem, "add", "-f", "memory")
        r = self.commit()
        self.assertNotEqual(r.returncode, 0)
        self.leave_out(r.stderr)
        self.assertEqual(self.commit().returncode, 0)

    def test_the_index_the_commit_is_written_from_is_read(self):
        """commit <path> and commit -a write from an index of their own."""
        self.put("memory/a.md")
        self.put("memory/.b")
        self.git(self.mem, "add", "-f", "memory")
        self.assertEqual(self.commit("--", "memory/a.md").returncode, 0, "only the note named")
        self.git(self.mem, "rm", "-q", "--cached", "memory/.b")
        os.chmod(self.mem / "memory/a.md", 0o755)
        self.assertIn("mode 100755", self.refused("-a"))

    def test_what_is_there_already_stops_no_note_and_can_be_removed(self):
        self.put("memory/.cache/a")
        self.git(self.mem, "add", "-f", "memory")
        self.assertEqual(self.commit("--no-verify").returncode, 0)
        self.put("memory/n.md")
        self.git(self.mem, "add", "memory/n.md")
        self.assertEqual(self.commit().returncode, 0)
        self.put("memory/.cache/a", "changed\n")
        self.assertIn("memory/.cache", self.refused("-a"))
        self.git(self.mem, "rm", "-rqf", "memory/.cache")
        self.assertEqual(self.commit().returncode, 0)

    def test_another_branch_starts_no_python(self):
        ran = self.tmp / "ran"
        self.install("pre-commit", rps.pre_commit_hook(f"touch {ran}; {shlex.quote(PY)}", BIN))
        (self.ws / ".hidden").write_text("x")
        self.git(self.ws, "add", ".hidden")
        self.assertEqual(self.commit(cwd=self.ws).returncode, 0)
        self.assertFalse(ran.exists())
        self.put("memory/a.md")
        self.git(self.mem, "add", "memory")
        self.assertEqual(self.commit().returncode, 0)
        self.assertTrue(ran.exists())

    def test_the_projects_own_runs_first_and_what_it_stages_is_checked(self):
        self.install("own/pre-commit", '#!/bin/sh\n[ "$(basename "$0")" = pre-commit ] || exit 1\n'
                                       'mkdir -p memory && echo x > memory/.made && git add -f memory/.made\n')
        self.put("memory/a.md")
        self.git(self.mem, "add", "memory")
        self.assertIn("memory/.made", self.refused())
        self.install("own/pre-commit", "#!/bin/sh\nexit 1\n")
        self.assertNotEqual(self.commit(cwd=self.ws).returncode, 0, "its refusal still stops a commit")


class Installed(guard.Gate):
    """gate(): the project's own pre-commit kept and chained (the rest of gate() is test_memory_push_guard's, run here too)."""

    def test_the_projects_own_pre_commit_is_kept_even_as_a_relative_link(self):
        (self.ws / "scripts").mkdir()
        script = self.ws / "scripts" / "check.sh"
        script.write_text(f"#!/bin/sh\necho ran >> {self.tmp}/rec\n")
        script.chmod(0o755)
        self.hook("pre-commit").symlink_to("../../scripts/check.sh")
        acts, said = self.gate()
        self.assertEqual(acts, guard.BOTH)
        self.assertIn("own/pre-commit", said)
        self.git(self.ws, "commit", "-q", "--allow-empty", "-m", "x")
        self.assertEqual((self.tmp / "rec").read_text(), "ran\n")
        self.assertEqual(self.gate()[0], [])
        r = subprocess.run([PY, "-c", guard.GATE.replace("sys.argv[4] == 'report')", "False, remove_all=True)"), str(BIN),
                            guard.json.dumps({"v": 2, "name": "shop", "paths": {"workspace": str(self.ws)}}), "shop", "x"],
                           env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(os.readlink(self.hook("pre-commit")), "../../scripts/check.sh")

    def test_one_that_may_depend_on_its_folder_stays_and_works_as_before(self):
        beside = self.hook("helper.sh")
        beside.write_text(f"echo ran >> {self.tmp}/rec\n")
        for own in ('#!/bin/sh\n. "$(dirname "$0")/helper.sh"\n', '#!/usr/bin/env bash\n. "$(dirname "${BASH_SOURCE[0]}")/helper.sh"\n',
                    f"#!{PY}\nimport os, subprocess\nsubprocess.run(['sh', os.path.join(os.path.dirname(__file__), 'helper.sh')])\n"):
            with self.subTest(own=own):
                for f in (self.tmp / "rec", self.hook("pre-push")):
                    f.unlink(missing_ok=True)
                self.install("pre-commit", own)
                acts, said = self.gate()
                self.assertEqual(acts, [("add", "pre-push")])
                self.assertIn("pre-commit", said)
                self.assertEqual(self.hook("pre-commit").read_text(), own)
                self.git(self.ws, "commit", "-q", "--allow-empty", "-m", "x")
                self.assertEqual((self.tmp / "rec").read_text(), "ran\n")

    def test_a_linked_hooks_folder_is_the_projects(self):
        tracked = self.ws / "githooks"
        self.hook("").rename(tracked)
        (self.ws / ".git" / "hooks").symlink_to("../githooks")
        (tracked / "pre-commit").write_text("#!/bin/sh\nexit 0\n")
        before = sorted(p.name for p in tracked.iterdir())
        self.assertEqual(self.gate()[0], [])
        self.assertEqual(sorted(p.name for p in tracked.iterdir()), before)
        self.assertEqual((tracked / "pre-commit").read_text(), "#!/bin/sh\nexit 0\n")


if __name__ == "__main__":
    unittest.main()
