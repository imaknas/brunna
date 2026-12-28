"""A branch call's graded tests (bin/delegate_tests.py; docs/design/delegated-branches.md D4): which files are the
harness, which writes a tier may have, how a tier is graded against the base, and on macOS real runs under the test
profile on a scratch repo.

    bin/py -m unittest tests.test_delegate_tests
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
import delegate_tests as dt  # noqa: E402
import hubconf  # noqa: E402
import seatbelt  # noqa: E402

ENV = {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")}, "GIT_CONFIG_GLOBAL": "/dev/null",
       "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
       "GIT_COMMITTER_EMAIL": "t@t"}
PROJECT = "scratch-grading"   # in no registry: its job runs with the test's authority


class Harness(unittest.TestCase):
    def test_declared_and_the_files_run_names(self):
        tier = {"tier": "t", "run": 'TEST_DURATIONS="$X/d.json" bin/py bin/run-tests tests && bin/lint .',
                "harness": ["bin/testguard.py"]}
        files = {"bin/py", "bin/run-tests", "bin/lint", "bin/testguard.py", "tests/test_a.py"}
        self.assertEqual(dt.harness(tier, files), ["bin/testguard.py", "bin/py", "bin/run-tests", "bin/lint"])

    def test_a_word_that_is_no_file_of_the_tree_is_not_harness(self):
        self.assertEqual(dt.harness({"tier": "t", "run": "make check"}, {"Makefile"}), [])

    def test_new_files_shadowing_a_standard_module_beside_the_harness(self):
        got = dt.shadows(["bin/run-tests"], {"bin/run-tests"},
                         {"bin/run-tests", "bin/json.py", "bin/queue/__init__.py", "bin/mine.py", "lib/json.py"})
        self.assertEqual(got, ["bin/json.py", "bin/queue/__init__.py"])

    def test_writes_under_a_file_of_the_commit_are_refused(self):
        self.assertIn("a", dt.writes_problem({"tier": "t", "writes": ["a/b"]}, {"a"}, []))

    def test_writes_that_hold_a_file_of_the_commit_or_the_harness_are_refused(self):
        files = {"bin/run-tests", "data/x.json"}
        self.assertIsNone(dt.writes_problem({"tier": "t", "writes": [".state"]}, files, ["bin/run-tests"]))
        self.assertIn("data/x.json", dt.writes_problem({"tier": "t", "writes": ["data"]}, files, []))
        self.assertIn("bin/run-tests", dt.writes_problem({"tier": "t", "writes": ["bin"]}, files, []))
        self.assertIn("lib/h.py", dt.writes_problem({"tier": "t", "writes": ["lib/"]}, files, ["lib/h.py"]))


class BaseDeclaration(unittest.TestCase):
    """The hub's own entry is read from the base, which a follow-up's agent may have written: none of its paths may leave
    the export the platform lays files out in."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(dir=hubconf.private_tmp()))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def doc(self, **tier):
        (self.tmp / "projects").mkdir(exist_ok=True)
        import yaml
        (self.tmp / "projects" / "hub.yaml").write_text(yaml.safe_dump(
            {"v": 2, "tests": [{"tier": "full", "run": "true", "when": ["merge"], **tier}]}))
        with mock.patch.object(hubconf, "hub_project", lambda: "hub"):
            return dt.base_doc("hub", self.tmp)

    def test_a_path_out_of_the_export_is_refused(self):
        self.assertEqual(self.doc(harness=["bin/run"], writes=[".state"])["tests"][0]["harness"], ["bin/run"])
        for bad in ({"harness": ["/Users/x"]}, {"harness": ["../x"]}, {"writes": ["a/../../x"]}, {"harness": "/x"},
                    {"tier": "../x"}, {"run": None}):
            with self.subTest(bad=bad), self.assertRaises(delegate.Refused):
                self.doc(**bad)

    def test_the_harness_is_never_laid_through_a_link(self):
        src, dst, out = self.tmp / "s", self.tmp / "d", self.tmp / "out"
        for d in (src / "lib", dst, out / "h"):
            d.mkdir(parents=True)
        (src / "lib" / "h").write_text("x")
        (dst / "lib").symlink_to(out)
        with self.assertRaises(OSError):
            dt._lay(src, dst, ["lib/h"])
        self.assertTrue((out / "h").is_dir())


class Grading(unittest.TestCase):
    """_grade_tier against stand-in runs: what the base decides, and the rerun."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(dir=hubconf.private_tmp()))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        p = mock.patch.object(hubconf, "STATE", self.tmp / "state")
        p.start()
        self.addCleanup(p.stop)
        self.bx = delegate.Export(self.tmp / "b", self.tmp / "bt", "c" * 40, {}, {"a": "f:1:-"}, ())

    def run_with(self, *runs):
        seq = list(runs)
        with mock.patch.object(dt, "run_tier", side_effect=lambda *a, **k: seq.pop(0)) as m:
            row = dt._grade_tier("p", "/r", "b", "r", {"tier": "full"}, [], self.bx, self.tmp / "logs", 60)
        return row, m.call_count

    def test_a_regression_that_holds_on_the_rerun(self):
        base = dt.TierRun("full", "fail", {"m::a": "pass", "m::b": "fail"}, "")
        res = dt.TierRun("full", "fail", {"m::a": "fail", "m::b": "fail"}, "tail")
        row, n = self.run_with(base, base, res, res)
        self.assertEqual((row["how"], row["regressed"], row["still"], row["flaky"]),
                         ("by test", ["m::a"], ["m::b"], []))
        self.assertEqual(n, 4, "the base twice (it has a failure), the result, the rerun")

    def test_a_base_failure_by_chance_is_not_kept_as_the_bases(self):
        row, _n = self.run_with(dt.TierRun("full", "fail", {"m::a": "fail", "m::b": "pass"}, ""),
                                dt.TierRun("full", "pass", {"m::a": "pass", "m::b": "pass"}, ""),
                                dt.TierRun("full", "fail", {"m::a": "fail", "m::b": "pass"}, ""),
                                dt.TierRun("full", "fail", {"m::a": "fail", "m::b": "pass"}, ""))
        self.assertEqual((row["regressed"], row["still"]), (["m::a"], []))

    def test_a_run_with_no_report_where_the_base_gave_one_regressed(self):
        """a test that kills the runner takes the report with it: never graded by exit instead"""
        base = dt.TierRun("full", "pass", {"m::a": "pass"}, "")
        row, _n = self.run_with(base, dt.TierRun("full", "pass", None, ""))
        self.assertEqual(row["regressed"], [f"full::{dt.EXIT}"])

    def test_a_rerun_with_no_report_leaves_the_regression(self):
        base = dt.TierRun("full", "pass", {"m::a": "pass"}, "")
        row, _n = self.run_with(base, dt.TierRun("full", "fail", {"m::a": "fail"}, ""),
                                dt.TierRun("full", "fail", None, ""))
        self.assertEqual((row["regressed"], row["flaky"]), (["m::a"], []))

    def test_a_module_cut_short_in_the_rerun_alone_clears_nothing(self):
        base = dt.TierRun("full", "fail", {"B::B.t1": "fail", "B::B.t2": "pass"}, "")
        first = dt.TierRun("full", "fail", {"B::B.t1": "fail", "B::B.t2": "fail"}, "")
        cut = dt.TierRun("full", "fail", {"B::B.t1": "fail", "B::B": "error"}, "")
        row, _n = self.run_with(base, base, first, cut)
        self.assertEqual((row["regressed"], row["flaky"]), (["B::B", "B::B.t2"], []))

    def test_a_vanished_test_is_rerun_and_kept(self):
        base = dt.TierRun("full", "pass", {"m::a": "pass", "m::b": "pass"}, "")
        cut = dt.TierRun("full", "fail", {"m::a": "pass"}, "")
        row, _n = self.run_with(base, cut, cut)
        self.assertEqual((row["vanished"], row["regressed"]), (["m::b"], []))

    def test_one_that_passes_on_the_rerun_is_flaky_not_regressed(self):
        base = dt.TierRun("full", "pass", {"m::a": "pass"}, "")
        row, _n = self.run_with(base, dt.TierRun("full", "fail", {"m::a": "fail"}, ""),
                                dt.TierRun("full", "pass", {"m::a": "pass"}, ""))
        self.assertEqual((row["regressed"], row["flaky"]), ([], ["m::a"]))

    def test_the_base_run_is_kept_and_reused(self):
        base = dt.TierRun("full", "pass", {"m::a": "pass"}, "")
        ok = dt.TierRun("full", "pass", {"m::a": "pass"}, "")
        self.run_with(base, ok)
        row, n = self.run_with(ok)
        self.assertEqual((n, row["regressed"]), (1, []), "only the result ran the second time")

    def test_a_base_that_fails_with_no_report_grades_nothing(self):
        row, n = self.run_with(dt.TierRun("full", "fail", None, ""))
        self.assertEqual((row["how"], n), ("not used", 1))
        self.assertTrue(row["why"])

    def test_a_base_with_no_passing_test_grades_nothing(self):
        row, _n = self.run_with(dt.TierRun("full", "fail", {"m::a": "fail"}, ""),
                                dt.TierRun("full", "fail", {"m::a": "fail"}, ""))
        self.assertEqual(row["how"], "not used")

    def test_without_a_report_by_exit(self):
        row, _n = self.run_with(dt.TierRun("full", "pass", None, ""), dt.TierRun("full", "fail", None, ""),
                                dt.TierRun("full", "fail", None, ""))
        self.assertEqual((row["how"], row["regressed"]), ("by exit", [f"full::{dt.EXIT}"]))

    def test_a_result_that_times_out_regressed(self):
        row, _n = self.run_with(dt.TierRun("full", "pass", {"m::a": "pass"}, ""),
                                dt.TierRun("full", "timeout", None, "", "over 1 minutes"))
        self.assertEqual(row["regressed"], [f"full::{dt.EXIT}"])

    def test_nothing_graded_where_the_profile_cant_be_made(self):
        with mock.patch.object(dt.isolation, "test_refusal", return_value="no adapter"):
            got = dt.grade("p", "/r", "b", "r", self.tmp / "logs", doc={"tests": []})
        self.assertEqual((got["tested"], got["why"]), (False, "no adapter"))


REPORTER = '''\
import os, re
fd = int(re.fullmatch(r"/dev/fd/(\\d+)", os.environ["TEST_REPORT"])[1])
ok = open("src/val.txt").read().strip() == "ok"
cases = '<testcase classname="m" name="a"/><testcase classname="m" name="b">' + ("" if ok else '<failure message="x"/>')
os.write(fd, ('<testsuites><testsuite name="s">' + cases + '</testcase></testsuite></testsuites>').encode())
'''


@unittest.skipUnless(sys.platform == "darwin" and seatbelt.can_sandbox() is None and not seatbelt.confined_now(),
                     "needs Seatbelt, outside a profile")
class Real(unittest.TestCase):
    """Whole gradings of a scratch repo under the real sandbox-exec."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(dir=hubconf.private_tmp()))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        p = mock.patch.object(hubconf, "STATE", self.tmp / "state")
        p.start()
        self.addCleanup(p.stop)
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        # the check fails when the tree can be written outside its declared folder, or the value isn't ok
        self.write({"src/val.txt": "ok\n", "bin/r.py": REPORTER,
                    "bin/t.sh": "if touch src/evil 2>/dev/null; then exit 3; fi\n"
                                "touch out/fine || exit 4\n"
                                'grep -qx ok src/val.txt\n'})
        self.base = self.commit("base")

    def git(self, *args) -> str:
        return subprocess.run(["git", "-C", str(self.repo), *args], env=ENV, check=True, capture_output=True,
                              text=True).stdout

    def write(self, files: dict) -> None:
        for rel, text in files.items():
            (self.repo / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / rel).write_text(text)

    def commit(self, msg) -> str:
        self.git("add", "-A")
        self.git("commit", "-qm", msg)
        return self.git("rev-parse", "HEAD").strip()

    def grade(self, result, tests):
        return dt.grade(PROJECT, self.repo, self.base, result, self.tmp / "logs", doc={"tests": tests})

    def test_by_exit_the_harness_laid_over_and_the_tree_read_only(self):
        self.write({"src/val.txt": "bad\n", "bin/t.sh": "exit 0\n"})   # the agent also "fixes" the check
        got = self.grade(self.commit("result"),
                         [{"tier": "check", "run": "sh bin/t.sh", "when": ["merge"], "writes": ["out"]}])
        self.assertTrue(got["tested"], got)
        row = got["tiers"][0]
        self.assertEqual((row["base"], row["how"], row["regressed"]), ("pass", "by exit", [f"check::{dt.EXIT}"]),
                         got)
        self.assertEqual(got["harness_changed"], ["bin/t.sh"])
        self.assertFalse(got["passed"])

    def test_by_test_from_the_report_pipe(self):
        self.write({"src/val.txt": "bad\n"})
        got = self.grade(self.commit("result"),
                         [{"tier": "unit", "run": "python3 bin/r.py", "when": ["merge"], "report": "out.xml"}])
        row = got["tiers"][0]
        self.assertEqual((row["how"], row["regressed"]), ("by test", ["m::b"]), got)

    def test_a_result_that_changes_nothing_the_tests_see_passes(self):
        self.write({"README": "x\n"})
        got = self.grade(self.commit("result"),
                         [{"tier": "unit", "run": "python3 bin/r.py", "when": ["merge"], "report": "out.xml"}])
        self.assertTrue(got["passed"], got)

    def test_a_run_cut_on_the_way_leaves_nothing_running(self):
        """What the tier detached is no one's child any more: found by the folder it works in, before that goes."""
        tier = {"tier": "unit", "run": "(sleep 97 & echo $! >&2); exit 0", "when": ["merge"]}
        log = self.tmp / "cut.log"
        with mock.patch.object(dt.proc_tree, "stop", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            dt.run_tier(PROJECT, self.repo, self.base, tier, [], None, log, 60)
        pid = log.read_text().split()[-1]
        self.assertTrue(pid.isdigit(), log.read_text())
        self.assertEqual(subprocess.run(["ps", "-o", "stat=", "-p", pid], capture_output=True, text=True).stdout.strip()
                         .replace("Z", ""), "")


if __name__ == "__main__":
    unittest.main()
