"""`python -m unittest <name>`, with each test's outcome also written to a pipe: what bin/run-tests runs per item when
it is asked for a report (TEST_REPORT), so the report names every test, the ones that passed too (unittest's own
output names only the failures; docs/design/delegated-branches.md D4, grading by test). Its output is unittest's own,
unchanged.

    unittest_outcomes.py <name> <descriptor>

The descriptor is the write end of a pipe only run-tests holds the other end of, never a file: a file would be in a
folder the tests write, so one module's test could rewrite another's outcomes. It is made uninheritable before any test
runs, so nothing the tests start gets it (what this process's own tests do with it is theirs, as their outcomes are).
JSON, {"<test id>": "pass" | "fail" | "error" | "skip" | "xfail" | "xpass"}, written when the run ends; none (a crash,
a kill) means the run gave no outcomes. Standard library only: it runs under the tests' interpreter.
"""
import json
import os
import sys

if __name__ == "__main__":
    os.set_inheritable(int(sys.argv[2]), False)

# as `python -m`: the current folder first on the path, not this script's (bin/ would make the platform's modules
# importable by a bare name for tests that run without it)
sys.path[0] = os.getcwd()
import unittest  # noqa: E402


class Recording(unittest.TextTestResult):
    outcomes: dict[str, str] = {}

    def _set(self, test, what):
        Recording.outcomes[test.id()] = what

    def addSuccess(self, test):
        super().addSuccess(test)
        if Recording.outcomes.get(test.id()) not in ("fail", "error", "skip"):   # a failed or skipped subtest stays
            self._set(test, "pass")

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self._set(test, "fail")

    def addError(self, test, err):
        super().addError(test, err)
        # an error in a class or module fixture comes as a _ErrorHolder: its description is the id
        self._set(test, "error")

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        # a skip inside a subTest is its test's (the subtest's own id carries its parameters, any text)
        parent = getattr(test, "test_case", None)
        if parent is not None:
            if Recording.outcomes.get(parent.id()) is None:
                Recording.outcomes[parent.id()] = "skip"
            return
        self._set(test, "skip")

    def addExpectedFailure(self, test, err):
        super().addExpectedFailure(test, err)
        self._set(test, "xfail")

    def addUnexpectedSuccess(self, test):
        super().addUnexpectedSuccess(test)
        self._set(test, "xpass")

    def addSubTest(self, test, subtest, err):
        super().addSubTest(test, subtest, err)
        if err is not None:   # a failed subtest fails its test
            self._set(test, "fail" if issubclass(err[0], test.failureException) else "error")


class Runner(unittest.TextTestRunner):
    resultclass = Recording


def main(name: str, fd: int) -> int:
    try:
        # the runner as a class, as unittest's own: TestProgram then gives it its warnings, tb_locals and durations
        prog = unittest.main(module=None, argv=["python -m unittest", name], exit=False, testRunner=Runner)
        r = prog.result
        # as unittest's own exit: 5 when nothing ran (no test, none skipped)
        code = 5 if r.testsRun == 0 and not r.skipped else 0 if r.wasSuccessful() else 1
    finally:
        with os.fdopen(fd, "w") as f:
            json.dump(Recording.outcomes, f)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], int(sys.argv[2])))
