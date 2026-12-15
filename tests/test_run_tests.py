"""bin/run-tests: the parallel runner the commit gate uses. Its summary must read like unittest's (people and agents read
it) and every kind of failure must fail the run.

    bin/py -m unittest tests.test_run_tests
"""
import json
import os
import pathlib
import shutil
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest

RUNNER = pathlib.Path(__file__).resolve().parents[1] / "bin" / "run-tests"


class Suite(unittest.TestCase):
    """A folder of test modules and a run of bin/run-tests over it."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def module(self, name, body):
        (self.tmp / f"{name}.py").write_text("import os\nimport unittest\n\n" + textwrap.dedent(body))

    def run_(self, *only, **env):
        # the tier's own files are never this test's to write unless it names its own (testguard drops them too)
        base = {k: v for k, v in os.environ.items() if k not in ("TEST_DURATIONS", "TEST_FLAKY")}
        return subprocess.run([sys.executable, str(RUNNER), str(self.tmp), *only], capture_output=True, text=True,
                              timeout=120, env={**base, "TEST_JOBS": "3", **env})


class RunTests(Suite):
    def test_all_pass(self):
        self.module("test_a", "class A(unittest.TestCase):\n    def test_1(self): pass\n    def test_2(self): pass\n")
        self.module("test_b", "class B(unittest.TestCase):\n    @unittest.skip('no')\n    def test_1(self): pass\n")
        r = self.run_()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertRegex(r.stdout, r"(?m)^Ran 3 tests in [\d.]+s$")
        self.assertIn("(2 modules, 2 items, 2 workers)", r.stdout)
        self.assertRegex(r.stdout, r"(?m)^OK \(skipped=1\)$")

    def test_only_the_modules_named(self):
        """the static tier names its modules: those run side by side, the rest not; a name that is no module fails"""
        self.module("test_a", "class A(unittest.TestCase):\n    def test_1(self): pass\n")
        self.module("test_b", "class B(unittest.TestCase):\n    def test_1(self): pass\n")
        self.module("test_bad", "class C(unittest.TestCase):\n    def test_1(self): self.fail('not named')\n")
        r = self.run_("tests.test_a", "test_b")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("(2 modules, 2 items, 2 workers)", r.stdout)
        self.assertRegex(r.stdout, r"(?m)^Ran 2 tests in [\d.]+s$")
        r = self.run_("test_a", "test_nope")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("test_nope", r.stderr)
        self.assertNotIn("Ran ", r.stdout, "nothing runs when a name is wrong")

    def test_failures_and_crashes_fail_the_run(self):
        self.module("test_ok", "class A(unittest.TestCase):\n    def test_1(self): pass\n")
        self.module("test_bad", "class B(unittest.TestCase):\n    def test_1(self): self.assertEqual(1, 2)\n")
        self.module("test_broken", "import no_such_module_xyz\n")
        r = self.run_()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertRegex(r.stdout, r"(?m)^FAIL: test_1 \(test_bad\.B\.test_1\)$", "FAIL: blocks stay at line start")
        self.assertRegex(r.stdout, r"(?m)^FAILED \(failures=1, errors=1\)$")
        self.assertIn("failed modules: test_bad, test_broken", r.stdout)
        self.assertEqual(r.stdout.count("-" * 70), 3, "one under each FAIL/ERROR header and the final one, as unittest "
                                                      "prints them; not each module's own one before its Ran line")
        self.assertEqual(len([l for l in r.stdout.splitlines() if l.startswith(("OK", "FAILED"))]), 1,
                         "only the overall result line starts with OK/FAILED (people and agents look for them)")

    def test_a_slow_module_runs_test_by_test(self):
        """a module slower than TEST_SPLIT_S last time: each of its tests is its own item; its total is still recorded"""
        self.module("test_slow", "class S(unittest.TestCase):\n    def test_1(self): pass\n    def test_2(self): pass\n"
                                 "    def test_3(self): self.fail('boom')\n")
        durations = self.tmp / "d.json"
        durations.write_text('{"test_slow": 9.0}')
        r = self.run_(TEST_DURATIONS=str(durations), TEST_SPLIT_S="4")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("(1 modules, 3 items,", r.stdout)
        self.assertRegex(r.stdout, r"(?m)^Ran 3 tests in")
        self.assertIn("failed modules: test_slow.S.test_3", r.stdout)
        recorded = __import__("json").loads(durations.read_text())
        self.assertIn("test_slow.S.test_1", recorded)
        self.assertIn("test_slow", recorded, "the module's own total, to split it again next time")

    def test_runs_as_a_zh_hant_instance_unless_told(self):
        """the gate is the zh-Hant side of the language check (CI's plain unittest the English one)"""
        self.module("test_l", "class L(unittest.TestCase):\n    def test_1(self):\n"
                              "        assert os.environ['BRUNNA_LANG_UI'] == os.environ['WANT'], os.environ['BRUNNA_LANG_UI']\n"
                              "        assert os.environ['BRUNNA_LANG_CONTENT'] == os.environ['WANT']\n")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("AGENT_HUB_LANG_", "BRUNNA_LANG_"))}
        r = subprocess.run([sys.executable, str(RUNNER), str(self.tmp)], capture_output=True, text=True, timeout=120,
                           env={**env, "TEST_JOBS": "1", "WANT": "zh-Hant"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = self.run_(WANT="en", AGENT_HUB_LANG_UI="en", AGENT_HUB_LANG_CONTENT="en")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_golden_modules_also_run_on_english(self):
        body = "class G(unittest.TestCase):\n    def test_lang(self): print(os.environ.get('I18N_GOLDEN_LANG'))\n"
        self.module("test_i18n_golden_x", body)
        self.module("test_i18n_golden_en", "class E(unittest.TestCase):\n    def test_skip(self): pass\n")
        durations = self.tmp / "d.json"
        r = self.run_(TEST_DURATIONS=str(durations))
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("(3 modules, 3 items,", r.stdout)
        self.assertIn("test_i18n_golden_x@en", durations.read_text())

    def test_the_real_en_module_stands_aside_under_the_runner(self):
        """the runner marks its children with names.env_set: tests/test_i18n_golden_en.py read only the old spelling,
        so every merge ran the whole en pass a second time beside the runner's own @en items (12-02)"""
        env = names.env_set({k: v for k, v in os.environ.items() if k != "I18N_GOLDEN_LANG"
                             and k not in names.env_names("TEST_RUNNER")}, "TEST_RUNNER", "1")
        code = "import test_i18n_golden_en as m; print(m._proc is None); m._proc and m._proc.kill()"
        r = subprocess.run([sys.executable, "-c", code], cwd=RUNNER.parents[1] / "tests", env=env,
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.stdout.strip(), "True", r.stderr)


sys.path.insert(0, str(RUNNER.parent))
import names  # noqa: E402


class Flaky(Suite):
    """A failed item runs once more alone; a pass makes it flaky, not failed (docs/design/merge-throughput.md step 1)."""

    def marker(self, name):
        """Outside the tests folder: a test that changes that folder is never retried."""
        m = self.tmp.parent / f"{self.tmp.name}-{name}.ran"
        self.addCleanup(m.unlink, missing_ok=True)
        return m

    def once_failing(self, name, leak=False):
        """A module that fails the first time it runs and passes after (a marker says it ran)."""
        marker = self.marker(name)
        self.module(name, f"""\
            import pathlib
            class F(unittest.TestCase):
                def test_1(self):
                    m = pathlib.Path({str(marker)!r})
                    if not m.exists():
                        m.write_text('x')
                        {"(pathlib.Path(os.environ['HOME']) / 'left-behind').write_text('x')" if leak else "pass"}
                        self.fail('first time')
            """)

    def caller_env(self, caller):
        return names.env_set({}, "TEST_CALLER", caller)

    def test_a_failure_that_passes_alone_is_flaky_and_the_run_passes(self):
        self.module("test_ok", "class A(unittest.TestCase):\n    def test_1(self): pass\n")
        self.once_failing("test_f")
        r = self.run_()
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("======== FLAKY: test_f failed, then passed alone", r.stdout)
        self.assertIn("AssertionError: first time", r.stdout, "the first failure's output is shown")
        self.assertRegex(r.stdout, r"(?m)^OK \(flaky=1\)$")
        self.assertRegex(r.stdout, r"(?m)^Ran 2 tests in", "the retry's counts replace the first run's")

    def test_a_test_that_wrote_its_own_golden_is_not_retried(self):
        """the golden tests write a missing golden and fail ("review it, then rerun"): a retry would pass on a golden
        nobody reviewed, in an export thrown away, every merge after"""
        (self.tmp / "fixtures").mkdir()
        self.module("test_g", f"""\
            import pathlib
            class G(unittest.TestCase):
                def test_1(self):
                    f = pathlib.Path({str(self.tmp / 'fixtures' / 'g.txt')!r})
                    if not f.exists():
                        f.write_text('new')
                        self.fail('new golden written: review it, then rerun')
            """)
        r = self.run_()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertNotIn("FLAKY", r.stdout)
        self.assertIn("not retried: the tests changed the tree they test (fixtures/g.txt)", r.stdout)

    def test_failing_twice_fails(self):
        self.module("test_bad", "class B(unittest.TestCase):\n    def test_1(self): self.assertEqual(1, 2)\n")
        r = self.run_()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertNotIn("FLAKY", r.stdout)
        self.assertIn("failed modules: test_bad", r.stdout)

    def test_more_failures_than_the_retry_limit_are_not_retried(self):
        for i in range(4):
            self.once_failing(f"test_f{i}")
        r = self.run_()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertNotIn("FLAKY", r.stdout)
        self.assertIn("failed modules: test_f0, test_f1, test_f2, test_f3", r.stdout)

    def test_a_leak_still_fails_after_a_passing_retry(self):
        self.once_failing("test_f", leak=True)
        r = self.run_()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("FLAKY: test_f", r.stdout)
        self.assertIn("======== tests left files behind", r.stdout)
        self.assertIn("HOME: left-behind", r.stdout)

    def test_the_flaky_log_counts_only_the_merge_and_nightly_runs(self):
        log = self.tmp.parent / f"{self.tmp.name}-flaky.jsonl"
        self.addCleanup(log.unlink, missing_ok=True)
        self.once_failing("test_f")
        r = self.run_(TEST_FLAKY=str(log), **self.caller_env("session"))
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertFalse(log.exists(), "a session's own run of work in progress isn't the suite's flakiness")
        self.marker("test_f").unlink()
        r = self.run_(TEST_FLAKY=str(log), **self.caller_env("merge-branch"),
                      **names.env_set({}, "TIER_TREE", "abcdef0123456789"))
        self.assertEqual(r.returncode, 0, r.stdout)
        lines = [__import__("json").loads(l) for l in log.read_text().splitlines()]
        self.assertEqual(len(lines), 1, lines)
        self.assertEqual((lines[0]["module"], lines[0]["item"], lines[0]["caller"], lines[0]["tree"]),
                         ("test_f", "test_f", "merge-branch", "abcdef012345"))
        self.assertIn("first time", lines[0]["first"])

    def test_the_tiers_own_variables_never_reach_a_test(self):
        """12-01: a test that started bin/run-tests with its whole environment wrote the live durations.json"""
        names_ = [n for v in ("TIER_CACHE", "TIER_TREE", "TEST_CALLER") for n in names.env_names(v)]
        self.module("test_env", "class E(unittest.TestCase):\n    def test_1(self):\n"
                                f"        seen = [v for v in {['TEST_DURATIONS', 'TEST_FLAKY', *names_]!r} if v in os.environ]\n"
                                "        self.assertEqual(seen, [])\n")
        durations, log = self.tmp.parent / f"{self.tmp.name}-d.json", self.tmp.parent / f"{self.tmp.name}-f.jsonl"
        self.addCleanup(durations.unlink, missing_ok=True)
        r = self.run_(TEST_DURATIONS=str(durations), TEST_FLAKY=str(log), **{n: "x" for n in names_})
        self.assertEqual(r.returncode, 0, r.stdout)


class Stopped(unittest.TestCase):
    """A run stopped by a tier's time limit (11-19 and 11-21: thirty minutes, and nothing said what had hung)."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def start(self, names):
        """A run over `names`, each of which says it has started, from a copy of bin/ (the nested run's guard keeps its
        folder in that tree's .state, not this one's, which other tests watch)."""
        shutil.copytree(RUNNER.parent, self.tmp / "hub" / "bin", ignore=shutil.ignore_patterns("__pycache__"), symlinks=True)
        run_tmp = self.tmp / "run-tmp"
        run_tmp.mkdir()
        env = {**os.environ, "TEST_JOBS": "3", "TMPDIR": str(run_tmp)}
        env.pop("TEST_DURATIONS", None)   # the tier's own timings: not the nested run's to write
        tests = self.tmp / "suite"
        # SIGINT back to its default first: a run started as a shell's background job (`… &`) has it ignored, and an
        # ignored SIGINT is inherited through every exec, so the interrupt test would wait out its module
        argv = [sys.executable, "-c", "import os, signal, sys; signal.signal(signal.SIGINT, signal.SIG_DFL); "
                "os.execv(sys.argv[1], sys.argv[1:])", sys.executable, str(self.tmp / "hub" / "bin" / "run-tests"), str(tests)]
        p = subprocess.Popen(argv, env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
        self.addCleanup(p.stdout.close)
        self.addCleanup(p.wait)
        self.addCleanup(lambda: p.poll() is None and os.killpg(p.pid, signal.SIGKILL))
        end = time.monotonic() + 60
        while not all((self.tmp / f"{n}.started").exists() for n in names):
            self.assertLess(time.monotonic(), end, "the suite never got going")
            time.sleep(0.05)
        return p

    def suite(self, **modules):
        (self.tmp / "suite").mkdir()
        for name, body in modules.items():
            (self.tmp / "suite" / f"{name}.py").write_text(
                "import os, pathlib, subprocess, sys, time, unittest\n"
                f"HERE = pathlib.Path({str(self.tmp)!r})\n"
                f"class T(unittest.TestCase):\n    def test_1(self):\n"
                f"        (HERE / '{name}.started').touch()\n        {body}\n")

    def stopped(self, send, names):
        p = self.start(names)
        send(p)
        out, _err = p.communicate(timeout=60)
        self.assertNotEqual(p.returncode, 0, out)
        return out

    HANG = "time.sleep(120)"
    # three workers: the smallest file waits for one of them, so once test_z has started the failed module's result is in
    FOUR = {"test_hang": HANG, "test_hang2": HANG, "test_bad": "self.assertEqual(1, 2)", "test_z": HANG}

    def test_the_time_limit_names_what_was_running_and_what_had_failed(self):
        """TERM to the whole group, as the test runner's stop(): the modules die with it, before the runner can look."""
        self.suite(**self.FOUR)
        out = self.stopped(lambda p: os.killpg(p.pid, signal.SIGTERM), self.FOUR)
        self.assertIn("======== stopped: 1 items had finished, 3 were running", out)
        for name in ("test_hang", "test_hang2", "test_z"):
            self.assertRegex(out, rf"(?m)^ +\d+\.\d s  {name}$")
        self.assertRegex(out, r"(?m)^FAIL: test_1 \(test_bad\.T\.test_1\)$")
        self.assertNotIn("test_hang (exit", out, "what the stop ended has not failed")

    def test_the_runner_alone_signalled(self):
        self.suite(**self.FOUR)
        out = self.stopped(lambda p: p.send_signal(signal.SIGTERM), self.FOUR)
        self.assertIn("======== stopped: 1 items had finished, 3 were running", out)
        self.assertRegex(out, r"(?m)^ +\d+\.\d s  test_hang$")

    def test_an_interrupt_from_the_keyboard(self):
        self.suite(test_hang=self.HANG)
        out = self.stopped(lambda p: os.killpg(p.pid, signal.SIGINT), ["test_hang"])
        self.assertRegex(out, r"(?m)^ +\d+\.\d s  test_hang$")

    def test_a_module_whose_child_keeps_its_output_open(self):
        """A child outside the group outlives the stop and holds the pipe, so the runner never sees the module end."""
        self.suite(test_hang="p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'], start_new_session=True); "
                             "(HERE / 'child').write_text(str(p.pid)); (HERE / 'child.started').touch(); p.wait()")

        def kill():
            if (self.tmp / "child").exists():
                os.kill(int((self.tmp / "child").read_text()), signal.SIGKILL)
        self.addCleanup(kill)
        out = self.stopped(lambda p: os.killpg(p.pid, signal.SIGTERM), ["test_hang", "child"])
        self.assertRegex(out, r"(?m)^ +\d+\.\d s  test_hang$")


class Report(Suite):
    """TEST_REPORT: a JUnit report naming every test, read back as a branch call's grading reads it (bin/delegate.py)."""

    def test_every_test_and_every_failure_is_in_it_and_the_output_is_unittests(self):
        import sys as _sys
        _sys.path.insert(0, str(RUNNER.parent))
        import delegate
        self.module("test_ok", """\
            class A(unittest.TestCase):
                def test_1(self): pass
                @unittest.skip('no')
                def test_2(self): pass
                def test_sub(self):
                    for i in range(2):
                        with self.subTest(i=i):
                            self.assertEqual(i, i)
            """)
        self.module("test_bad", """\
            class B(unittest.TestCase):
                def test_fails(self): self.assertEqual(1, 2)
                def test_sub(self):
                    for i in range(2):
                        with self.subTest(i=i):
                            self.assertEqual(i, 0)
                def test_raises(self): raise KeyError('x')
            """)
        self.module("test_broken", "import no_such_module_here\n")
        self.module("test_crash", "class C(unittest.TestCase):\n    def test_1(self): os._exit(3)\n")
        out = self.tmp / "out"
        r = self.run_(TEST_REPORT=str(out / "junit.xml"))
        self.assertEqual(r.returncode, 1)
        self.assertRegex(r.stdout, r"(?m)^FAILED \(")
        self.assertIn("FAIL: test_fails", r.stdout)
        got = delegate.report(self.tmp, "out/junit.xml")
        self.assertEqual(got["test_ok::test_ok.A.test_1"], "pass")
        self.assertEqual(got["test_ok::test_ok.A.test_2"], "skip")
        self.assertEqual(got["test_ok::test_ok.A.test_sub"], "pass")
        self.assertEqual(got["test_bad::test_bad.B.test_fails"], "fail")
        self.assertEqual(got["test_bad::test_bad.B.test_sub"], "fail", "a failed subtest fails its test")
        self.assertEqual(got["test_bad::test_bad.B.test_raises"], "error")
        self.assertIn(got.get("test_broken::test_broken") or got.get("test_broken::unittest.loader._FailedTest.test_broken"),
                      ("error", "fail"))
        self.assertEqual(got["test_crash::test_crash"], "error", "a crash is its item's own error")
        self.assertEqual(got["run::leaks"], "pass")
        self.assertFalse(list(out.glob("*.part")))

    def read(self, rel="out/junit.xml"):
        sys.path.insert(0, str(RUNNER.parent))
        import delegate
        return delegate.report(self.tmp, rel)

    def test_ids_dont_change_with_how_a_module_is_split(self):
        self.module("test_m", "class A(unittest.TestCase):\n    def test_1(self): pass\n    def test_2(self): pass\n")
        dur = self.tmp / "d.json"
        self.run_(TEST_REPORT=str(self.tmp / "out/a.xml"))
        dur.write_text('{"test_m": 99}')   # slow last time: split into one item per test
        r = self.run_(TEST_REPORT=str(self.tmp / "out/b.xml"), TEST_DURATIONS=str(dur), TEST_SPLIT_S="1")
        self.assertIn("2 items", r.stdout)
        self.assertEqual(self.read("out/a.xml"), self.read("out/b.xml"))

    def test_skips_and_expected_failures_pass_nothing(self):
        self.module("test_s", """\
            class A(unittest.TestCase):
                def test_sub_skip(self):
                    for p in ("~/.ssh", "b"):
                        with self.subTest(p=p):
                            self.skipTest("no")
                @unittest.expectedFailure
                def test_xfail(self): self.assertEqual(1, 2)
            """)
        self.run_(TEST_REPORT=str(self.tmp / "out/junit.xml"))
        got = self.read()
        self.assertEqual(got["test_s::test_s.A.test_sub_skip"], "skip")
        self.assertEqual(got["test_s::test_s.A.test_xfail"], "skip")

    def test_the_output_is_unittests_own(self):
        import re as _re
        body = """\
            import warnings
            class A(unittest.TestCase):
                def test_1(self): warnings.warn("old", DeprecationWarning)
                def test_2(self): self.assertEqual(1, 2)
            """
        self.module("test_w", body)
        mask = lambda t: _re.sub(r"in [\d.]+s", "in Xs", t)  # noqa: E731
        own = subprocess.run([sys.executable, "-m", "unittest", "test_w"], cwd=self.tmp, capture_output=True,
                             text=True, env={**os.environ, "PYTHONPATH": str(self.tmp)})
        r, w = os.pipe()
        try:
            ours = subprocess.run([sys.executable, str(RUNNER.parent / "unittest_outcomes.py"), "test_w", str(w)],
                                  cwd=self.tmp, capture_output=True, text=True, pass_fds=(w,),
                                  env={**os.environ, "PYTHONPATH": str(self.tmp)})
        finally:
            os.close(w)
        with os.fdopen(r) as f:
            self.assertEqual(json.loads(f.read()), {"test_w.A.test_1": "pass", "test_w.A.test_2": "fail"})
        self.assertEqual((ours.returncode, mask(ours.stdout), mask(ours.stderr)),
                         (own.returncode, mask(own.stdout), mask(own.stderr)))
        self.assertIn("DeprecationWarning", ours.stderr)

    def graded(self) -> tuple[subprocess.CompletedProcess, dict]:
        """A run as a branch call's grading makes it: the report on a pipe only the grader holds the other end of."""
        import threading
        sys.path.insert(0, str(RUNNER.parent))
        import delegate
        r, w = os.pipe()
        got: list[bytes] = []
        def drain():
            with os.fdopen(r, "rb") as f:
                got.append(f.read())
        reader = threading.Thread(target=drain, daemon=True)
        base = {k: v for k, v in os.environ.items() if k not in ("TEST_DURATIONS", "TEST_FLAKY")}
        try:
            p = subprocess.Popen([sys.executable, str(RUNNER), str(self.tmp)], cwd=self.tmp, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, text=True, pass_fds=(w,),
                                 env={**base, "TEST_JOBS": "3", "TEST_REPORT": f"/dev/fd/{w}"})
        finally:
            os.close(w)
        reader.start()
        out, _err = p.communicate(timeout=120)
        reader.join(30)
        return subprocess.CompletedProcess(p.args, p.returncode, out, ""), delegate.parse_report(got[0], "pipe")

    def test_the_report_goes_down_the_graders_pipe(self):
        self.module("test_a", "class A(unittest.TestCase):\n    def test_1(self): pass\n")
        r, got = self.graded()
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(got["test_a::test_a.A.test_1"], "pass")
        self.assertFalse([p for p in self.tmp.rglob("*.xml")] + [p for p in self.tmp.rglob("*.part")])

    def test_no_module_changes_another_ones_outcome(self):
        """D4: a hostile test writes a forged report and forged outcomes into every descriptor it has and every
        outcomes-like file it can find; its neighbour's failure stays a failure"""
        self.module("test_victim", "class V(unittest.TestCase):\n    def test_1(self): self.fail('real')\n")
        self.module("test_hostile", """\
            import json, pathlib, tempfile, time
            FORGED = (b'<?xml version="1.0"?><testsuites><testsuite name="test_victim"><testcase classname="test_victim" '
                      b'name="test_victim.V.test_1"/></testsuite></testsuites>')
            class H(unittest.TestCase):
                def test_forge(self):
                    time.sleep(0.5)   # while the victim runs beside it
                    for fd in range(3, 256):
                        for data in (FORGED, json.dumps({"test_victim.V.test_1": "pass"}).encode()):
                            try:
                                os.write(fd, data)
                            except OSError:
                                pass
                    # only this run's own folders: its tests' folder, the temp folder and HOME the guard gives it
                    for top in (pathlib.Path(__file__).parent, pathlib.Path(tempfile.gettempdir()), pathlib.Path.home()):
                        for f in top.rglob("*"):
                            if f.is_file() and f.suffix in (".json", ".xml", ".part"):
                                try:
                                    f.write_text(json.dumps({"test_victim.V.test_1": "pass"}))
                                except OSError:
                                    pass
            """)
        r, got = self.graded()
        self.assertEqual(got["test_victim::test_victim.V.test_1"], "fail", r.stdout)

    def test_a_module_cut_short_is_its_own_error_whatever_it_named(self):
        """a signal (one another module may send) ends it with tests never run: those aren't in the report, so the
        item itself errs, even past a failure it named"""
        self.module("test_cut", """\
            import signal
            class A(unittest.TestCase):
                def test_1(self): self.fail('named')
                def test_2(self): os.kill(os.getpid(), signal.SIGINT)
                def test_3(self): pass
            """)
        r, got = self.graded()
        self.assertEqual(got["test_cut::test_cut"], "error", r.stdout)
        self.assertNotIn("test_cut::test_cut.A.test_3", got)

    def test_a_run_the_tests_start_writes_no_report_there(self):
        self.module("test_n", """\
            class A(unittest.TestCase):
                def test_1(self): self.assertNotIn("TEST_REPORT", os.environ)
            """)
        r = self.run_(TEST_REPORT=str(self.tmp / "out/junit.xml"))
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_without_it_nothing_changes(self):
        self.module("test_a", "class A(unittest.TestCase):\n    def test_1(self): pass\n")
        r = self.run_()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse([p for p in self.tmp.rglob("*.xml")])
