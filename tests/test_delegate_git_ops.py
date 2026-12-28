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
from unittest import mock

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
                d = self.dest()
                code, _got, err = self.op("export", self.repo, self.git("rev-parse", "HEAD").strip(), d)
                self.assertEqual(code, 1)
                self.assertIn("refused", err)
                self.assertEqual(os.listdir(d), [])
                (self.repo / "out").unlink()

    def layout(self, objects: str, refs: str) -> str:
        blob = self.git("hash-object", "-w", "--stdin", input="ref: refs/heads/main\n").strip()
        inner = self.git("mktree", input=f"100644 blob {blob}\tHEAD\n{objects}\tobjects\n{refs}\tREFS\n").strip()
        return self.git("commit-tree", self.git("mktree", input=f"040000 tree {inner}\tx\n").strip(), "-m", "l").strip()

    def test_a_repo_layout_refuses_it_whole(self):
        sub = self.git("mktree", input=f"100644 blob {self.git('rev-parse', self.base + ':a.txt').strip()}\tf\n").strip()
        d = self.dest()
        code, _got, err = self.op("export", self.repo, self.layout(f"040000 tree {sub}", f"040000 tree {sub}"), d)
        self.assertEqual(code, 1)
        self.assertIn("x", err)
        self.assertEqual(os.listdir(d), [])

    def test_submodules_make_no_layout(self):   # archive writes each as an empty folder, which goes
        d = self.dest()
        code, _got, err = self.op("export", self.repo, self.layout(f"160000 commit {self.base}",
                                                                   f"160000 commit {self.base}"), d)
        self.assertEqual(code, 0, err)
        self.assertEqual(os.listdir(d / "x"), ["HEAD"])

    def test_a_submodule_leaves_no_folder(self):
        top = self.git("mktree", input=f"160000 commit {self.base}\tsub\n100644 blob "
                                       f"{self.git('rev-parse', self.base + ':a.txt').strip()}\ta.txt\n").strip()
        commit = self.git("commit-tree", top, "-m", "sub").strip()
        d = self.dest()
        code, got, err = self.op("export", self.repo, commit, d)
        self.assertEqual(code, 0, err)
        self.assertEqual(sorted(os.listdir(d)), ["a.txt"])
        self.assertEqual(got["manifest"], got["tree"])

    def test_a_noisy_filter_doesnt_stall_it(self):
        (self.repo / ".gitattributes").write_text("*.txt filter=loud\n")
        self.git("config", "filter.loud.smudge", "head -c 200000 /dev/zero >&2; cat")
        self.git("config", "filter.loud.clean", "cat")
        for i in range(3):
            (self.repo / f"f{i}.txt").write_text(str(i))
        self.git("add", "-A")
        self.git("commit", "-qm", "loud")
        r = subprocess.run([sys.executable, str(JOB), "export", str(self.repo), self.git("rev-parse", "HEAD").strip(),
                            str(self.dest())], env=ENV, capture_output=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[-300:])

    def test_what_isnt_a_commit_id_is_refused(self):
        for ref in ("HEAD", "--output=/tmp/x", "main"):
            with self.subTest(ref=ref):
                self.assertEqual(self.op("export", self.repo, ref, self.dest())[0], 1)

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

    def test_a_crafted_tree_never_writes_outside_the_scratch_folder(self):
        blob = self.git("hash-object", "-w", "--stdin", input="PWNED\n").strip()
        # a tree no git would write, which a fetch with fsck off takes as it is
        raw = b"100644 ..\0" + bytes.fromhex(self.git("mktree", input=f"100644 blob {blob}\t.gitignore\n").strip())
        raw = b"40000 ..\0" + bytes.fromhex(
            subprocess.run(["git", "-C", str(self.repo), "hash-object", "-w", "-t", "tree", "--literally", "--stdin"],
                           input=b"100644 .gitignore\0" + bytes.fromhex(blob), env=ENV, check=True,
                           capture_output=True).stdout.decode().strip())
        top = subprocess.run(["git", "-C", str(self.repo), "hash-object", "-w", "-t", "tree", "--literally", "--stdin"],
                             input=raw, env=ENV, check=True, capture_output=True).stdout.decode().strip()
        commit = self.git("commit-tree", top, "-m", "crafted").strip()
        d = self.scratch()
        code, _got, err = self.op("ignored-new", self.repo, commit, d, input="a\0")
        self.assertEqual(code, 1, err)
        self.assertFalse((d.parent / ".gitignore").exists())

    def test_only_in_an_empty_scratch_folder(self):
        d = self.scratch()
        (d / "x").write_text("")
        self.assertEqual(self.op("ignored-new", self.repo, self.base, d, input="a\0")[0], 1)


class CommitFiles(Repo):
    def commit(self, files=None, removed=(), ref="refs/heads/agent/implement/r1", message="feat: one thing", **kw):
        req = {"files": {p: {"mode": m, "data": base64.b64encode(b).decode()} for p, (m, b) in (files or {}).items()},
               "removed": list(removed), "message": message, "name": "p/implement (codex)", "email": "p@brunna", **kw}
        code, got, err = self.op("commit-files", self.repo, self.base, self.scratch(), input=json.dumps(req))
        if code != 0:
            return code, got, err
        code, _set, err = self.op("branch-set", self.repo, ref, got["commit"])
        return code, got, err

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
        one = {"a.txt": ("100644", b"1")}
        for files, removed, ref in (({".git/hooks/x": ("100755", b"")}, [], None), ({"a/.GIT/x": ("100644", b"")}, [], None),
                                    ({"../x": ("100644", b"")}, [], None), ({"/x": ("100644", b"")}, [], None),
                                    ({}, ["a/../b"], None), ({"a.txt": ("160000", b"")}, [], None),
                                    ({"l": ("120000", b"/etc/passwd")}, [], None), ({"a\0b": ("100644", b"")}, [], None),
                                    ({}, ["not-there.txt"], None), ({}, ["src"], None), ({}, [], None),
                                    (one, [], "refs/tags/x"), (one, [], "refs/heads/agent/a..b"),
                                    (one, [], "refs/heads/main"), (one, [], "refs/heads/HEAD")):
            with self.subTest(files=files, removed=removed, ref=ref):
                kw = {"ref": ref} if ref else {}
                self.assertEqual(self.commit(files, removed, **kw)[0], 1)
        self.assertEqual(self.commit({"a.txt": ("100644", b"1")}, name="a\nb")[0], 1)
        self.assertEqual(self.commit({"a.txt": ("100644", b"1")}, name="..")[0], 1)
        req = {"files": {"a.txt": {"mode": "100644", "data": "not base64!"}}, "removed": [], "message": "m", "name": "n",
               "email": "e"}
        self.assertEqual(self.op("commit-files", self.repo, self.base, self.scratch(),
                                 input=json.dumps(req))[0], 1)
        self.assertEqual(self.git("for-each-ref", "refs/heads/agent"), "")


    def test_advance_moves_the_branch_on_only_from_the_commit_it_fixed(self):
        code, first, err = self.commit({"a.txt": ("100644", b"1\n")})
        self.assertEqual(code, 0, err)
        req = {"files": {"a.txt": {"mode": "100644", "data": base64.b64encode(b"2\n").decode()}}, "removed": [],
               "message": "fix: a", "name": "n", "email": "e"}
        ref = "refs/heads/agent/implement/r1"
        code, onto_base, err = self.op("commit-files", self.repo, self.base, self.scratch(), input=json.dumps(req))
        self.assertEqual(code, 0, err)
        self.assertEqual(self.git("rev-parse", ref).strip(), first["commit"], "a commit alone moves no branch")
        # from another commit than the branch's: refused, the branch unmoved
        self.assertEqual(self.op("branch-set", self.repo, ref, onto_base["commit"], self.base)[0], 1)
        self.assertEqual(self.git("rev-parse", ref).strip(), first["commit"])
        code, got, err = self.op("commit-files", self.repo, first["commit"], self.scratch(), input=json.dumps(req))
        self.assertEqual(code, 0, err)
        # a branch that isn't there isn't made by an advance
        self.assertEqual(self.op("branch-set", self.repo, "refs/heads/agent/implement/r9", got["commit"],
                                 first["commit"])[0], 1)
        self.assertEqual(self.op("branch-set", self.repo, ref, got["commit"], first["commit"])[0], 0)
        self.assertEqual(self.git("rev-parse", ref).strip(), got["commit"])
        self.assertEqual(self.git("rev-parse", f"{ref}^").strip(), first["commit"])

    def test_a_drop_keeps_the_branch_when_the_worktrees_cant_be_read(self):
        _code, got, _err = self.commit({"a.txt": ("100644", b"1\n")})
        ref = "refs/heads/agent/implement/r1"
        (self.tmp / "stub").mkdir()
        git = self.tmp / "stub" / "git"
        real = shutil.which("git")
        git.write_text(f'#!/bin/sh\ncase " $* " in *" worktree list "*) exit 1;; esac\nexec {real} "$@"\n')
        git.chmod(0o755)
        with mock.patch.dict(ENV, {"BRUNNA_GIT_BIN": str(git)}):
            self.assertNotEqual(self.op("branch-drop", self.repo, ref, got["commit"])[0], 0)
        self.assertEqual(self.git("rev-parse", ref).strip(), got["commit"])
        self.assertTrue(self.op("branch-drop", self.repo, ref, got["commit"])[1]["dropped"])

    def test_a_diff_too_large_hides_no_other(self):
        big = b"".join(b"%d\n" % i for i in range(300_000))
        _code, got, err = self.commit({"a.txt": ("100644", big), "b.txt": ("100644", b"1\n")})
        code, d, err = self.op("branch-diff", self.repo, self.base, got["commit"])
        self.assertEqual(code, 0, err)
        rows = dict(d["files"])
        self.assertIsNone(rows["a.txt"])
        self.assertIn("+1", rows["b.txt"])


class Sha256(Repo):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main", "--object-format=sha256")
        (self.repo / "a.txt").write_text("a\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "base")
        self.base = self.git("rev-parse", "HEAD").strip()

    def test_export_and_commit(self):
        d = self.tmp / "e"
        d.mkdir()
        code, got, err = self.op("export", self.repo, self.base, d)
        self.assertEqual((code, got and got["differs"]), (0, []), err)
        req = {"files": {"a.txt": {"mode": "100644", "data": base64.b64encode(b"b\n").decode()}}, "removed": [],
               "message": "m", "name": "n", "email": "e"}
        code, got, err = self.op("commit-files", self.repo, self.base, self.scratch(),
                                 input=json.dumps(req))
        self.assertEqual(code, 0, err)
        self.assertEqual(len(got["commit"]), 64)


if __name__ == "__main__":
    unittest.main()
