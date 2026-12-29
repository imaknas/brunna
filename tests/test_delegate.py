"""A branch call's export and its result (bin/delegate.py; docs/design/delegated-branches.md D2, D3): made from a
scratch repo through the project's git job, changed as a run would, read back and committed.

    bin/py -m unittest tests.test_delegate
"""
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
import delegate  # noqa: E402
import hubconf  # noqa: E402

ENV = {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")}, "GIT_CONFIG_GLOBAL": "/dev/null",
       "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
       "GIT_COMMITTER_EMAIL": "t@t"}
PROJECT = "scratch-delegate"   # in no registry: its job runs with the test's authority


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        files = {"bin/a.py": "a = 1\n", "bin/b.py": "b = 1\n", "docs/x.md": "x\n", "top.txt": "t\n",
                 ".gitignore": "__pycache__/\n", "bin/sub/AGENTS.md": "rules\n"}
        for rel, text in files.items():
            (self.repo / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / rel).write_text(text)
        self.extra()
        self.git("add", "-A")
        self.git("commit", "-qm", "base")
        self.base = self.git("rev-parse", "HEAD").strip()

    def extra(self):
        pass

    def git(self, *args, **kw) -> str:
        return subprocess.run(["git", "-C", str(self.repo), *args], env=ENV, check=True, capture_output=True,
                              text=True, **kw).stdout

    def export(self) -> delegate.Export:
        x = delegate.make(PROJECT, self.repo, self.base)
        self.addCleanup(delegate.remove, x.path)
        return x

    def read(self, x, paths=("bin/**",)):
        return delegate.read_back(x, list(paths), delegate.ignored_by(PROJECT, self.repo, self.base))


class Make(Base):
    def test_an_export_and_its_temp_folder_in_a_run_folder_of_their_own(self):
        x = self.export()
        self.assertTrue(hubconf.is_delegate_copy(x.path))
        self.assertEqual(x.tmp, x.path.parent / hubconf.DELEGATE_TMP)
        self.assertTrue(x.tmp.is_dir())
        self.assertEqual(x.commit, self.base)
        self.assertEqual((x.path / "bin" / "a.py").read_text(), "a = 1\n")
        self.assertIn("bin/a.py", x.manifest)
        self.assertFalse((x.path / ".git").exists())

    def test_the_base_is_a_commit_on_a_branch(self):
        self.assertEqual(delegate.base(PROJECT, self.repo, "main")["commit"], self.base)
        with self.assertRaises(delegate.Refused):
            delegate.base(PROJECT, self.repo, "no-such-ref")

    def test_remove_takes_only_a_run_folder_it_made_never_through_a_link(self):
        x = delegate.make(PROJECT, self.repo, self.base)
        victim = self.tmp / "victim"
        victim.mkdir()
        (victim / "keep").write_text("k")
        os.symlink(x.path, victim / "export")
        (x.path / "bin" / "sealed").mkdir()
        (x.path / "bin" / "sealed" / "f").write_text("f")
        (x.path / "bin" / "sealed").chmod(0)
        delegate.remove(victim / "export")
        self.assertTrue((victim / "keep").exists())
        self.assertFalse(x.path.parent.exists())
        delegate.remove(self.tmp)   # not one of its run folders: left alone
        self.assertTrue(self.tmp.exists())

    def test_a_refused_export_leaves_nothing(self):
        # only the run folder this call made: the private temp area is shared with the modules running beside it
        made = []
        real = hubconf.delegate_copy

        def copy(project):
            made.append(real(project))
            return made[-1]
        with mock.patch.object(hubconf, "delegate_copy", copy):
            with self.assertRaises(delegate.Refused):
                delegate.make(PROJECT, self.repo, "0" * 40)
        self.assertEqual(len(made), 1)
        self.assertFalse(made[0].parent.exists())


class ReadBack(Base):
    def test_d3s_rules(self):
        x = self.export()
        e = x.path
        (e / "bin" / "a.py").write_text("a = 2\n")                       # changed, in paths: taken
        (e / "bin" / "new.py").write_text("n\n")                         # new, in paths: taken
        (e / "bin" / "b.py").unlink()                                    # removed, in paths
        (e / "docs" / "x.md").unlink()                                   # removed, outside paths
        (e / "top.txt").write_text("t2\n")                               # outside paths
        (e / "bin" / "__pycache__").mkdir()
        (e / "bin" / "__pycache__" / "a.pyc").write_bytes(b"\0")         # ignored by the base's rules: dropped
        (e / "bin" / ".hidden").write_text("h")                          # a dot component
        os.symlink("a.py", e / "bin" / "l.py")                           # a link
        os.link(e / "bin" / "new.py", e / "bin" / "hard.py")             # a hard link (new.py too, now)
        os.mkfifo(e / "bin" / "pipe")                                    # never opened
        (e / "bin" / "STATE.md").write_text("s")                         # not the memory branch's (not at the top)
        (e / "STATE.md").write_text("s")                                 # the memory branch's
        (e / "bin" / "sub" / "AGENTS.md").write_text("new rules\n")      # a rules file: taken, listed
        (e / "bin" / "x.sh").write_text("#!/bin/sh\n")
        (e / "bin" / "x.sh").chmod(0o755)
        r = self.read(x)
        self.assertEqual(sorted(r.taken), ["bin/STATE.md", "bin/a.py", "bin/sub/AGENTS.md", "bin/x.sh"])
        self.assertEqual(r.taken["bin/a.py"], ("100644", b"a = 2\n"))
        self.assertEqual(r.taken["bin/x.sh"][0], "100755")
        self.assertEqual(r.removed, ["bin/b.py"])
        self.assertEqual(r.ignored, ["bin/__pycache__/a.pyc"])
        why = {f["path"]: f["why"] for f in r.refused}
        self.assertEqual(sorted(why), ["STATE.md", "bin/.hidden", "bin/hard.py", "bin/l.py", "bin/new.py", "bin/pipe",
                                       "docs/x.md", "top.txt"])
        self.assertEqual(r.instructions_changed, ["bin/sub/AGENTS.md"])

    def test_a_link_or_dot_under_an_ignored_folder_is_still_refused(self):
        x = self.export()
        (x.path / "bin" / "__pycache__").mkdir()
        os.symlink("../a.py", x.path / "bin" / "__pycache__" / "l")   # inside: one out refuses the whole result
        (x.path / "bin" / "__pycache__" / ".d").write_text("")
        r = self.read(x)
        self.assertEqual(sorted(f["path"] for f in r.refused), ["bin/__pycache__/.d", "bin/__pycache__/l"])
        self.assertEqual(r.ignored, [])

    def test_a_repo_made_in_the_export_or_its_temp_folder_refuses_the_whole_result(self):
        for where in ("path", "tmp"):
            with self.subTest(where=where):
                x = self.export()
                d = getattr(x, where) / "r"
                (d / "objects").mkdir(parents=True)
                (d / "refs").mkdir()
                (d / "HEAD").write_text("ref: refs/heads/main\n")
                with self.assertRaises(delegate.Refused):
                    self.read(x)

    def test_the_links_a_test_runner_leaves_in_the_temp_folder(self):
        """pytest's tmp_path names its newest folder by a whole path: in the temp folder it stays there; one that leaves it, or
        one in the export, still refuses."""
        for name, to, taken in (("inside", "{tmp}/pytest-0", True), ("the folder itself", "{tmp}", True),
                                ("beside it", "{tmp}-other/x", False), ("back out", "{tmp}/../export", False), ("elsewhere", "/etc", False)):
            with self.subTest(name):
                x = self.export()
                (x.tmp / "pytest-0").mkdir()
                (x.path / "bin" / "a.py").write_text("a = 3\n")
                os.symlink(to.format(tmp=x.tmp), x.tmp / "pytest-current")
                if taken:
                    self.assertIn("bin/a.py", self.read(x).taken)
                else:
                    with self.assertRaises(delegate.Refused):
                        self.read(x)
        x = self.export()
        os.symlink(str(x.path / "bin"), x.path / "bin" / "l")
        with self.assertRaises(delegate.Refused):
            self.read(x)

    def test_a_layout_of_files_a_link_out_or_a_deep_tree_refuses_the_whole_result(self):
        def files_layout(e):
            (e / "r").mkdir()
            for n in ("HEAD", "objects", "refs"):
                (e / "r" / n).write_text("x")
                (e / "r" / n).chmod(0o755)   # git asks only that it can enter them

        def link_out(e):
            os.symlink("../../../elsewhere", e / "bin" / "out")

        def chain_out(e):   # each link reads as inside; through l1 the second one leaves
            os.symlink("..", e / "bin" / "l1")
            os.symlink("l1/../../x", e / "bin" / "l2")

        def deep(e):
            d = e
            for _ in range(delegate.DEPTH_LIMIT + 5):
                d = d / "d"
            os.makedirs(d)
        for make in (files_layout, link_out, chain_out, deep):
            with self.subTest(make=make.__name__):
                x = self.export()
                make(x.path)
                with self.assertRaises(delegate.Refused):
                    self.read(x)

    def test_what_cant_be_read_or_named_is_refused_on_its_own(self):
        x = self.export()
        (x.path / "bin" / "locked.py").write_text("x")
        (x.path / "bin" / "locked.py").chmod(0)
        self.addCleanup(os.chmod, x.path / "bin" / "locked.py", 0o600)
        (x.path / "bin" / "a\nb.py").write_text("x")
        (x.path / "bin" / "ok.py").write_text("x")
        r = self.read(x)
        self.assertEqual(sorted(r.taken), ["bin/ok.py"])
        self.assertEqual(sorted(f["path"] for f in r.refused), ["bin/a\nb.py", "bin/locked.py"])

    def test_case_variants_of_memory_and_rules_files(self):
        x = self.export()
        (x.path / "state.md").write_text("s")
        (x.path / "Memory").mkdir()
        (x.path / "Memory" / "n.md").write_text("n")
        (x.path / "bin" / "claude.md").write_text("rules")
        r = self.read(x, paths=("*",))
        self.assertEqual(sorted(f["path"] for f in r.refused), ["Memory/n.md", "state.md"])
        self.assertEqual(r.instructions_changed, ["bin/claude.md"])

    def test_a_file_too_many_doesnt_refuse_the_ones_after_it(self):
        from unittest import mock
        x = self.export()
        (x.path / "bin" / "big.py").write_text("x" * 100)
        (x.path / "bin" / "c.py").write_text("x")
        with mock.patch.object(delegate, "TOTAL_LIMIT", 50):
            r = self.read(x)
        self.assertEqual(sorted(r.taken), ["bin/c.py"])
        self.assertEqual([f["path"] for f in r.refused], ["bin/big.py"])

    def test_unchanged_is_nothing(self):
        r = self.read(self.export())
        self.assertEqual((r.taken, r.removed, r.refused, r.ignored), ({}, [], [], []))


class Attributes(Base):
    def extra(self):
        (self.repo / ".gitattributes").write_text("bin/subst.py export-subst\nbin/hidden.py export-ignore\n")
        (self.repo / "bin" / "subst.py").write_text("v = '$Format:%h$'\n")
        (self.repo / "bin" / "hidden.py").write_text("h\n")

    def test_a_file_the_export_wrote_otherwise_or_left_out(self):
        x = self.export()
        self.assertEqual(x.differs, ("bin/subst.py",))
        (x.path / "bin" / "subst.py").write_text("v = 2\n")
        (x.path / "bin" / "hidden.py").write_text("h2\n")
        r = self.read(x)
        self.assertEqual(r.taken, {})
        self.assertEqual(sorted(f["path"] for f in r.refused), ["bin/hidden.py", "bin/subst.py"])

    def test_left_alone_they_are_no_change(self):
        r = self.read(self.export())
        self.assertEqual((r.taken, r.removed, r.refused), ({}, [], []))


class Commit(Base):
    def test_one_commit_of_what_was_taken(self):
        x = self.export()
        (x.path / "bin" / "a.py").write_text("a = 2\n")
        (x.path / "bin" / "b.py").unlink()
        (x.path / "top.txt").write_text("refused\n")
        got = delegate.commit(PROJECT, self.repo, x, self.read(x), "implement", "r1", "codex", "feat: two\nmore",
                              conventional=True)
        self.assertEqual(got["branch"], "agent/implement/r1")
        self.assertEqual(got["title"], "feat: two")
        self.assertEqual(self.git("show", "agent/implement/r1:bin/a.py"), "a = 2\n")
        self.assertEqual(self.git("show", "agent/implement/r1:top.txt"), "t\n")
        self.assertEqual(self.git("ls-tree", "--name-only", "agent/implement/r1", "bin/b.py"), "")
        self.assertEqual(self.git("rev-parse", "agent/implement/r1^").strip(), self.base)
        msg = self.git("log", "-1", "--format=%B", "agent/implement/r1")
        self.assertNotIn("more", msg)
        self.assertIn(f"{PROJECT}/implement (codex), run r1", msg)

    def test_nothing_taken_is_no_commit(self):
        x = self.export()
        (x.path / "top.txt").write_text("refused\n")
        with self.assertRaises(delegate.Refused):
            delegate.commit(PROJECT, self.repo, x, self.read(x), "implement", "r2", "codex", "x", conventional=False)
        self.assertEqual(self.git("for-each-ref", "refs/heads/agent"), "")


class Title(unittest.TestCase):
    def test_only_a_fit_first_line(self):
        n = "neutral"
        for summary, conventional, want in (("feat: add x", True, "feat: add x"), ("add x", True, n),
                                            ("add x", False, "add x"), ("x" * 73, False, n), ("a b", False, n),
                                            ("a\x85b", False, n), ("a\x1b[31mb", False, n), ("", False, n),
                                            (None, False, n), ("fix: y\r\nTrailer: z", True, n),
                                            ("a\u202eb", False, n), ("fixup! feat: x", True, n),
                                            ("chore: changes", True, "chore: changes")):
            with self.subTest(summary=summary):
                self.assertEqual(delegate.title(summary, conventional, n), want)


class TheScanIsOne(unittest.TestCase):
    def test_codex_reads_the_platforms_scan(self):
        import runtime_codex
        d = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        (d / "a" / ".git").mkdir(parents=True)
        self.assertEqual(runtime_codex.export_findings(d), delegate.findings(d))
        self.assertEqual(runtime_codex.export_problems(d), delegate.problems(d))


class Report(unittest.TestCase):
    """A tier's JUnit report read as D3 reads a result, and grading by test."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        (self.tmp / "out").mkdir()

    def write(self, body, name="out/r.xml"):
        (self.tmp / name).write_text('<?xml version="1.0"?>\n<testsuites>' + body + "</testsuites>")

    def test_outcomes(self):
        self.write('<testsuite name="m"><testcase classname="m" name="m.A.t1"/>'
                   '<testcase classname="m" name="m.A.t2"><failure message="x"/></testcase>'
                   '<testcase classname="m" name="m.A.t3"><error/></testcase>'
                   '<testcase classname="m@en" name="m.A.t2"/>'
                   '<testcase classname="m" name="setUpClass (m.A)"><skipped/></testcase>'
                   """<testcase classname="m" name="m.A.t4 [read ~/.ssh] (name='b')"/></testsuite>""")
        self.assertEqual(delegate.report(self.tmp, "out/r.xml"),
                         {"m::m.A.t1": "pass", "m::m.A.t2": "fail", "m::m.A.t3": "error", "m@en::m.A.t2": "pass",
                          "m::setUpClass (m.A)": "skip", "m::m.A.t4 [read ~/.ssh] (name='b')": "pass"})

    def test_refused_whole(self):
        cases = {"dtd": lambda: (self.tmp / "out/r.xml").write_text(
                     '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><testsuites/>'),
                 "odd name": lambda: self.write('<testsuite><testcase classname="m" name="a&#10;b"/></testsuite>'),
                 "utf-16 dtd": lambda: (self.tmp / "out/r.xml").write_bytes(
                     '<?xml version="1.0" encoding="utf-16"?><!DOCTYPE x [<!ENTITY a "b">]><testsuites/>'
                     .encode("utf-16")),
                 "not xml": lambda: (self.tmp / "out/r.xml").write_text("<testsuites>"),
                 "a link": lambda: (self.tmp / "elsewhere.xml").write_text("<testsuites/>")
                 or os.symlink("../elsewhere.xml", self.tmp / "out/r.xml"),
                 "a folder link": lambda: os.symlink("out", self.tmp / "via")}
        for name, make in cases.items():
            with self.subTest(name):
                for p in (self.tmp / "out/r.xml", self.tmp / "via"):
                    if p.is_symlink() or p.exists():
                        p.unlink()
                make()
                rel = "via/r.xml" if name == "a folder link" else "out/r.xml"
                if name == "a folder link":
                    self.write("")
                with self.assertRaises(delegate.Refused):
                    delegate.report(self.tmp, rel)
        with self.assertRaises(delegate.Refused):
            delegate.report(self.tmp, "../r.xml")

    def test_grade(self):
        base = {"a": "pass", "b": "fail", "c": "pass", "gone": "pass", "run::leaks": "error", "hid": "pass",
                "was-skipped": "skip"}
        result = {"a": "pass", "b": "fail", "c": "error", "new": "fail", "run::leaks": "error", "crash": "error",
                  "hid": "skip", "was-skipped": "skip"}
        g = delegate.grade(base, result)
        self.assertEqual(g.regressed, ["c", "crash", "hid", "new"])
        self.assertEqual(g.vanished, ["gone"])
        self.assertEqual(g.still, ["b", "run::leaks"])


if __name__ == "__main__":
    unittest.main()
