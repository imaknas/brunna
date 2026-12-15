"""A branch call's git ops (bin/project-git-job.py resolve-base, export, ignored-new, commit-files;
docs/design/delegated-branches.md D2, D3), run against scratch repos as the job runs them.

    bin/py -m unittest tests.test_delegate_git_ops
"""
import base64
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
JOB = ROOT / "bin" / "project-git-job.py"
ENV = {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")}, "GIT_CONFIG_GLOBAL": "/dev/null",
       "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
       "GIT_COMMITTER_EMAIL": "t@t"}


class Repo(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        (self.repo / "a.txt").write_text("a\n")
        (self.repo / "run.sh").write_text("#!/bin/sh\n")
        (self.repo / "run.sh").chmod(0o755)
        (self.repo / "src").mkdir()
        (self.repo / "src" / "m.py").write_text("x = 1\n")
        os.symlink("m.py", self.repo / "src" / "link.py")
        (self.repo / ".gitignore").write_text("__pycache__/\n*.o\n")
        (self.repo / "src" / ".gitignore").write_text("*.log\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "base")
        self.base = self.git("rev-parse", "HEAD").strip()

    def scratch(self) -> pathlib.Path:
        d = pathlib.Path(tempfile.mkdtemp(dir=self.tmp))
        return d

    def git(self, *args, **kw) -> str:
        return subprocess.run(["git", "-C", str(self.repo), *args], env=ENV, check=True, capture_output=True, text=True,
                              **kw).stdout

    def op(self, *args, input=None, env=None):
        r = subprocess.run([sys.executable, str(JOB), *map(str, args)], env={**ENV, **(env or {})}, input=input,
                           capture_output=True, text=True)
        return r.returncode, (json.loads(r.stdout) if r.returncode == 0 and r.stdout else None), r.stderr


class ResolveBase(Repo):
    def test_a_branch_or_its_commit(self):
        for ref in ("main", self.base, "HEAD"):
            with self.subTest(ref=ref):
                code, got, _e = self.op("resolve-base", self.repo, ref, "agent-memory")
                self.assertEqual(code, 0)
                self.assertEqual(got["commit"], self.base)
                self.assertEqual(got["tree"], self.git("rev-parse", f"{self.base}^{{tree}}").strip())

    def test_a_tag_is_peeled_to_its_commit(self):
        self.git("tag", "-a", "-m", "t", "v1")
        self.assertEqual(self.op("resolve-base", self.repo, "v1", "agent-memory")[1]["commit"], self.base)

    def test_what_isnt_a_commit_on_a_branch_is_refused(self):
        self.git("checkout", "-q", "--orphan", "agent-memory")
        (self.repo / "STATE.md").write_text("s\n")
        self.git("add", "STATE.md")
        self.git("commit", "-qm", "notes")
        notes = self.git("rev-parse", "HEAD").strip()
        self.git("checkout", "-q", "main")
        self.git("tag", "loose", self.git("commit-tree", f"{self.base}^{{tree}}", "-m", "loose").strip())
        for ref in ("agent-memory", notes, "loose", "nope", "--all", "-h", f"{self.base}:a.txt"):
            with self.subTest(ref=ref):
                self.assertEqual(self.op("resolve-base", self.repo, ref, "agent-memory")[0], 1)


class Export(Repo):
    def dest(self):
        d = self.tmp / f"export-{len(list(self.tmp.iterdir()))}"
        d.mkdir()
        return d

    def test_the_tree_is_written_with_its_manifest(self):
        d = self.dest()
        code, got, err = self.op("export", self.repo, self.base, d)
        self.assertEqual(code, 0, err)
        self.assertEqual(set(got["manifest"]), {"a.txt", "run.sh", "src/m.py", "src/link.py", ".gitignore",
                                                "src/.gitignore"})
        self.assertEqual(got["manifest"], {p: s for p, s in got["tree"].items()})
        self.assertEqual(got["differs"], [])
        self.assertTrue(os.access(d / "run.sh", os.X_OK))
        self.assertEqual(os.readlink(d / "src" / "link.py"), "m.py")
        self.assertFalse((d / ".git").exists())

    def test_export_attributes_are_applied_and_said(self):
        (self.repo / ".gitattributes").write_text("hidden.txt export-ignore\nsubst.txt export-subst\n")
        (self.repo / "hidden.txt").write_text("h\n")
        (self.repo / "subst.txt").write_text("$Format:%H$\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "attrs")
        head = self.git("rev-parse", "HEAD").strip()
        d = self.dest()
        code, got, err = self.op("export", self.repo, head, d)
        self.assertEqual(code, 0, err)
        self.assertNotIn("hidden.txt", got["manifest"])
        self.assertIn("hidden.txt", got["tree"])
        self.assertEqual(got["differs"], ["subst.txt"])
        self.assertEqual((d / "subst.txt").read_text(), head + "\n")

    def test_a_link_out_of_the_export_refuses_it_whole(self):
        for target in ("../../outside", "/etc/passwd"):
            with self.subTest(target=target):
                self.git("rm", "-q", "--ignore-unmatch", "out")
                os.symlink(target, self.repo / "out")
                self.git("add", "out")
                self.git("commit", "-qm", "link")
                code, _got, err = self.op("export", self.repo, "HEAD", self.dest())
                self.assertEqual(code, 1)
                self.assertIn("refused", err)
                (self.repo / "out").unlink()

    def test_only_into_an_empty_folder(self):
        d = self.dest()
        (d / "x").write_text("x")
        self.assertEqual(self.op("export", self.repo, self.base, d)[0], 1)
        os.symlink(self.dest(), self.tmp / "via-link")
        self.assertEqual(self.op("export", self.repo, self.base, self.tmp / "via-link")[0], 1)


class IgnoredNew(Repo):
    def ask(self, *paths, env=None):
        code, got, err = self.op("ignored-new", self.repo, self.base, self.scratch(), input="\0".join(paths) + "\0", env=env)
        self.assertEqual(code, 0, err)
        return got

    def test_only_the_bases_own_rules(self):
        home = self.tmp / "home"
        (home / ".config" / "git").mkdir(parents=True)
        (home / ".config" / "git" / "ignore").write_text("keep.py\n")
        (self.repo / ".git" / "info").mkdir(exist_ok=True)
        (self.repo / ".git" / "info" / "exclude").write_text("also.py\n")
        (self.repo / "loose.txt").write_text("")
        (self.repo / ".gitignore").write_text("*\n")   # the working tree's, not the base's
        got = self.ask("a/__pycache__/m.pyc", "x.o", "src/y.log", "y.log", "keep.py", "also.py", "new.py",
                       env={"HOME": str(home), "XDG_CONFIG_HOME": str(home / ".config")})
        self.assertEqual(got, ["a/__pycache__/m.pyc", "src/y.log", "x.o"])

    def test_none(self):
        self.assertEqual(self.ask("new.py"), [])

    def test_only_in_an_empty_scratch_folder(self):
        d = self.scratch()
        (d / "x").write_text("")
        self.assertEqual(self.op("ignored-new", self.repo, self.base, d, input="a\0")[0], 1)


class CommitFiles(Repo):
    def commit(self, files=None, removed=(), ref="refs/heads/agent/implement/r1", message="feat: one thing", **kw):
        req = {"files": {p: {"mode": m, "data": base64.b64encode(b).decode()} for p, (m, b) in (files or {}).items()},
               "removed": list(removed), "message": message, "name": "p/implement (codex)", "email": "p@brunna", **kw}
        return self.op("commit-files", self.repo, self.base, ref, self.scratch(), input=json.dumps(req))

    def test_exactly_these_bytes_on_the_base(self):
        code, got, err = self.commit({"a.txt": ("100644", b"changed\r\n"), "new/b.sh": ("100755", b"#!/bin/sh\n")},
                                     removed=["src/m.py"])
        self.assertEqual(code, 0, err)
        ref = "agent/implement/r1"
        self.assertEqual(self.git("rev-parse", ref).strip(), got["commit"])
        self.assertEqual(self.git("rev-parse", f"{ref}^").strip(), self.base)
        self.assertEqual(subprocess.run(["git", "-C", str(self.repo), "show", f"{ref}:a.txt"], env=ENV, check=True,
                                        capture_output=True).stdout, b"changed\r\n")
        self.assertIn("100755 blob", self.git("ls-tree", ref, "new/b.sh"))
        self.assertEqual(self.git("ls-tree", "--name-only", ref, "src/m.py"), "")
        self.assertEqual(self.git("show", f"{ref}:src/link.py"), "m.py")   # untouched: the base's
        self.assertEqual(self.git("log", "-1", "--format=%an <%ae>|%cn|%s", ref).strip(),
                         "p/implement (codex) <p@brunna>|p/implement (codex)|feat: one thing")
        self.assertEqual(self.git("status", "--porcelain"), "")   # no checkout touched
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "HEAD").strip(), "main")

    def test_no_filter_of_the_repo_runs(self):
        (self.repo / ".gitattributes").write_text("*.txt filter=up\n")
        self.git("config", "filter.up.clean", "tr a-z A-Z")
        mark = self.tmp / "ran"
        self.git("config", "filter.up.smudge", f"touch {mark}; cat")
        code, got, err = self.commit({"a.txt": ("100644", b"lower\n")})
        self.assertEqual(code, 0, err)
        self.assertEqual(self.git("show", f"{got['commit']}:a.txt"), "lower\n")
        self.assertFalse(mark.exists())

    def test_an_existing_ref_is_never_moved(self):
        self.assertEqual(self.commit({"a.txt": ("100644", b"1\n")})[0], 0)
        first = self.git("rev-parse", "agent/implement/r1").strip()
        code, _got, err = self.commit({"a.txt": ("100644", b"2\n")})
        self.assertEqual(code, 1)
        self.assertIn("not created", err)
        self.assertEqual(self.git("rev-parse", "agent/implement/r1").strip(), first)
        self.assertEqual(self.commit({"a.txt": ("100644", b"2\n")}, ref="refs/heads/main")[0], 1)

    def test_what_isnt_a_path_or_a_branch_is_refused(self):
        for files, removed, ref in (({".git/hooks/x": ("100755", b"")}, [], None), ({"a/.GIT/x": ("100644", b"")}, [], None),
                                    ({"../x": ("100644", b"")}, [], None), ({"/x": ("100644", b"")}, [], None),
                                    ({}, ["a/../b"], None), ({"a.txt": ("160000", b"")}, [], None),
                                    ({}, [], "refs/tags/x"), ({}, [], "refs/heads/a..b")):
            with self.subTest(files=files, removed=removed, ref=ref):
                kw = {"ref": ref} if ref else {}
                self.assertEqual(self.commit(files, removed, **kw)[0], 1)
        self.assertEqual(self.commit(name="a\nb")[0], 1)
        self.assertEqual(self.git("for-each-ref", "refs/heads/agent"), "")


if __name__ == "__main__":
    unittest.main()
