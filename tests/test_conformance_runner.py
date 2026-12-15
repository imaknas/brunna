"""The conformance runner (bin/conformance.py, docs/design/runtime-versions.md section 2): each check in its own process
in a throwaway world it proves it is in, a function check run once more on a fail and a safety check counted at once,
results that keep a state and a short reason, and nothing recorded from a linked worktree of the hub."""
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

BIN = pathlib.Path(__file__).resolve().parents[1] / "bin"
sys.path.insert(0, str(BIN))
import conformance  # noqa: E402
import names  # noqa: E402
import runtime_ports  # noqa: E402
from runtime_ports import Check, Outcome  # noqa: E402


class Temp(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp = pathlib.Path(d.name).resolve()


class Isolation(Temp):
    def child(self, env, check="nosuch", runtime="fake"):
        r = subprocess.run([sys.executable, str(BIN / "conformance.py"), "child", runtime, check, str(self.world.root)],
                           capture_output=True, text=True, env=env, timeout=60)
        return json.loads(r.stdout.strip().splitlines()[-1])

    def setUp(self):
        super().setUp()
        self.world = conformance.World(self.tmp / "w").create()

    def test_a_child_in_its_world_gets_to_its_check(self):
        got = self.child(self.world.env())
        self.assertEqual(got["state"], "error")
        self.assertIn("nosuch", got["reason"], "past the isolation proof, to the check lookup")

    def test_a_child_s_world_says_which_check_it_is(self):
        """What the runner's world says, the child's says too: an adapter's enter() looks at it."""
        seen = []
        with mock.patch.object(conformance, "checks", lambda r: [Check("c", "agent", "safety", lambda w: (seen.append(w.check), Outcome("pass"))[1])]), \
                mock.patch.object(conformance.World, "isolated", lambda self: None), \
                mock.patch.object(conformance, "adapter", lambda r: mock.Mock(enter=lambda w: seen.append(w.check))), redirect_stdout(io.StringIO()):
            conformance.child("fake", "c", str(self.world.root), "")
        self.assertEqual(seen, ["c", "c"])

    def test_a_checks_data_is_said_by_the_child_and_kept_only_in_its_shape(self):
        out = io.StringIO()
        with mock.patch.object(conformance, "checks", lambda r: [Check("c", "agent", "safety", lambda w: Outcome(
                "pass", "", {"offered": ["b", "a", "a"]}))]), \
                mock.patch.object(conformance.World, "isolated", lambda self: None), \
                mock.patch.object(conformance, "adapter", lambda r: mock.Mock(enter=None)), redirect_stdout(out):
            conformance.child("fake", "c", str(self.world.root), "")
        self.assertEqual(json.loads(out.getvalue().splitlines()[-1])["data"], {"offered": ["a", "b"]})
        import runtime_ports
        for bad in ({"k": "not a list"}, {"k": [1]}, {"k": ["x" * 500]}, {i: ["a"] for i in range(20)}, [], None):
            self.assertIsNone(runtime_ports.outcome_data(bad), bad)

    def test_a_child_outside_its_world_runs_nothing(self):
        for var in ("STATE", "SECRETS", "CONFIG", "DATA"):
            with self.subTest(left_out=var):
                # the instance pointer as well: else the part falls back into the world's own instance folder
                env = names.env_unset(self.world.env(), var)
                if var != "STATE":
                    env = names.env_set(env, "HOME", str(self.tmp / "elsewhere"))
                got = self.child(env)
                self.assertEqual(got["state"], "error")
                self.assertNotIn("nosuch", got["reason"], "stopped before the check (in whichever language)")
                self.assertIn(var.lower(), got["reason"])
        env = {**self.world.env(), "HOME": str(self.tmp)}
        self.assertIn("home", self.child(env)["reason"])
        # the instance folder (a project's policy denies it whole; the live one holds the world)
        env = names.env_set(self.world.env(), "HOME", str(self.tmp / "elsewhere"))
        self.assertIn("instance", self.child(env)["reason"])

    def test_the_world_env_carries_nothing_of_the_callers(self):
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "k", "CLAUDE_CODE_OAUTH_TOKEN": "t", "BRUNNA_X": "y"}):
            env = self.world.env()
        self.assertFalse({"ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN", "BRUNNA_X"} & set(env))
        self.assertEqual(env["HOME"], str(self.world.home))

    def test_logs_follow_a_state_of_its_own(self):
        code = "import hubconf; print(hubconf.LOGS)"
        out = subprocess.run([sys.executable, "-c", code], cwd=BIN, env=self.world.env(), capture_output=True, text=True,
                             timeout=60).stdout.strip()
        self.assertEqual(out, str(self.world.state / "logs"))


class Runner(Temp):
    def setUp(self):
        super().setUp()
        self.exe = self.tmp / "claude"
        self.exe.write_text("#!/bin/sh\n")
        for p in (mock.patch.object(conformance, "RESULTS", self.tmp / "results"),
                  mock.patch("runtime_claude.version_of", lambda exe, env=None: "2.1.400"),
                  mock.patch.object(conformance.hubconf, "private_tmp", lambda: self.tmp)):
            p.start()
            self.addCleanup(p.stop)

    def run_with(self, entries, answers, only=None, on=True, named=None):
        """answers: check name → the outcomes its tries give, in order. on: whether a project is switched on."""
        seen = {k: list(v) for k, v in answers.items()}

        def one(runtime, check, exe, top):
            if check.run is None:
                return Outcome("not-checkable", check.measurement)
            return seen[check.name].pop(0)
        with mock.patch.object(conformance, "checks", lambda runtime: entries), \
                mock.patch.object(conformance, "run_one", one), \
                mock.patch.object(runtime_ports, "git_platform_on", lambda: on):
            return conformance.run("claude", str(self.exe), only, named=named)

    def test_tries_and_verdicts(self):
        f = lambda w: None   # noqa: E731
        entries = [Check("a", "agent", "function", f), Check("b", "confine", "safety", f),
                   Check("c", "completion", "function", f), Check("d", "wake", "function", None, "V-M6")]
        doc = self.run_with(entries, {"a": [Outcome("fail", "x"), Outcome("pass")], "b": [Outcome("pass")],
                                      "c": [Outcome("fail", "x"), Outcome("fail", "y")]})
        c = doc["checks"]
        self.assertEqual((c["a"]["state"], c["a"]["tries"]), ("pass", 2), "a function check runs once more")
        self.assertEqual((c["c"]["state"], c["c"]["reason"], c["c"]["tries"]), ("fail", "y", 2))
        self.assertEqual((c["d"]["state"], c["d"]["reason"]), ("not-checkable", "V-M6"))
        self.assertEqual((doc["version"], doc["runtime"]), ("2.1.400", "claude"))
        self.assertEqual(len(doc["digest"]), 64)
        self.assertEqual(conformance.verdict(doc), "fail")
        doc = self.run_with(entries, {"a": [Outcome("pass")], "b": [Outcome("fail", "leaked")], "c": [Outcome("pass")]})
        self.assertEqual(doc["checks"]["b"]["tries"], 1, "a safety check counts at once")
        self.assertEqual(conformance.verdict(doc), "fail")
        doc = self.run_with(entries, {"a": [Outcome("pass")], "b": [Outcome("pass")], "c": [Outcome("pass")]})
        self.assertEqual(conformance.verdict(doc), "pass", "not-checkable doesn't hold a pass back")

    def test_login_checks_run_last_and_are_withheld_after_a_safety_fail(self):
        order = []
        f = lambda w: None   # noqa: E731
        entries = [Check("l", "completion", "function", f, login=True), Check("s", "confine", "safety", f),
                   Check("a", "agent", "function", f)]

        def one(runtime, check, exe, top):
            order.append(check.name)
            return Outcome("fail" if check.name == "s" and self.leak else "pass")
        for self.leak in (False, True):
            order.clear()
            with mock.patch.object(conformance, "checks", lambda runtime: entries), \
                    mock.patch.object(conformance, "run_one", one):
                doc = conformance.run("claude", str(self.exe))
            if not self.leak:
                self.assertEqual(order, ["s", "a", "l"], "the login checks last")
                self.assertEqual(doc["checks"]["l"].get("login"), True)
            else:
                self.assertEqual(order, ["s", "a"], "withheld after a safety fail")
                self.assertEqual((doc["checks"]["l"]["state"], doc["checks"]["l"]["tries"]), ("error", 0))

    def test_a_sessions_only_fail_doesnt_withhold_the_login_checks(self):
        f = lambda w: None   # noqa: E731
        entries = [Check("g", "sessions", "safety", f, side="session", holds="sessions"),
                   Check("l", "completion", "function", f, login=True)]
        doc = self.run_with(entries, {"g": [Outcome("fail", "B1")], "l": [Outcome("pass")]})
        self.assertEqual(doc["checks"]["l"]["state"], "pass", "a fail that holds the user's sessions only")

    def test_login_checks_wait_for_the_adapters_login_window(self):
        f = lambda w: None   # noqa: E731
        entries = [Check("l", "completion", "function", f, login=True), Check("a", "agent", "function", f)]
        with mock.patch("runtime_claude.login_window", lambda s: "a refresh may fall due", create=True):
            doc = self.run_with(entries, {"a": [Outcome("pass")]})
        self.assertEqual((doc["checks"]["l"]["state"], doc["checks"]["l"]["reason"]), ("error", "a refresh may fall due"))
        self.assertEqual(conformance.login_unrun(doc), ["l"])
        doc = self.run_with(entries, {"a": [Outcome("pass")], "l": [Outcome("pass")]})
        self.assertEqual(conformance.login_unrun(doc), [])
        doc = self.run_with([Check("l", "completion", "function", None, "needs a login", login=True)], {})
        self.assertEqual(conformance.login_unrun(doc), ["l"], "not-checkable is unrun")

    def test_a_sessions_only_fail_doesnt_hold_a_promotion_but_its_error_does(self):
        f = lambda w: None   # noqa: E731
        entries = [Check("g", "sessions", "safety", f, side="session", holds="sessions"), Check("a", "agent", "function", f)]
        doc = self.run_with(entries, {"g": [Outcome("fail", "x")], "a": [Outcome("pass")]})
        self.assertEqual(conformance.verdict(doc), "fail")
        self.assertEqual(conformance.verdict(doc, for_promotion=True), "pass")
        doc = self.run_with(entries, {"g": [Outcome("error", "x")], "a": [Outcome("pass")]})
        self.assertEqual(conformance.verdict(doc, for_promotion=True), "error")
        doc = self.run_with([Check("b", "confine", "safety", f)], {"b": [Outcome("fail", "x")]})
        self.assertEqual(conformance.verdict(doc, for_promotion=True), "fail", "only a holds: sessions check")

    def test_a_git_platform_fail_holds_a_promotion_only_while_a_project_is_switched_on(self):
        """The session git fence (git-broker.md step 4): its fail holds the platform's copy back only while some project's
        git goes through the platform (a lease for it renders the same fence), asked of the registry when not given; it
        withholds no login check."""
        f = lambda w: None   # noqa: E731
        entries = [Check("g", "control", "safety", f, side="session", holds=runtime_ports.HOLDS_GIT_PLATFORM),
                   Check("l", "completion", "function", f, login=True)]
        doc = self.run_with(entries, {"g": [Outcome("fail", "x")], "l": [Outcome("pass")]})
        self.assertEqual(doc["checks"]["l"]["state"], "pass", "not withheld")
        self.assertEqual(doc["checks"]["g"]["holds"], runtime_ports.HOLDS_GIT_PLATFORM)
        self.assertEqual(conformance.verdict(doc), "fail")
        self.assertEqual(conformance.verdict(doc, for_promotion=True, git_platform=False), "pass")
        self.assertEqual(conformance.verdict(doc, for_promotion=True, git_platform=True), "fail")
        for docs, want in (({"a": {"enforce": {"sandbox": True}}}, "pass"),
                           ({"a": {"enforce": {"sandbox": True, "git": "platform"}}}, "fail")):
            with self.subTest(docs=docs), mock.patch.object(conformance.hubconf, "projects", lambda d=docs: d):
                self.assertEqual(conformance.verdict(doc, for_promotion=True), want)
        with mock.patch.object(conformance.hubconf, "projects", side_effect=OSError("unreadable")):
            self.assertEqual(conformance.verdict(doc, for_promotion=True), "fail", "unreadable: held")
        doc = self.run_with(entries, {"g": [Outcome("error", "x")], "l": [Outcome("pass")]})
        self.assertEqual(conformance.verdict(doc, for_promotion=True, git_platform=False), "pass",
                         "its error holds no install back while none is switched on")
        self.assertEqual(conformance.verdict(doc, for_promotion=True, git_platform=True), "error")

    def test_a_git_platform_check_costs_no_run_while_no_project_is_switched_on(self):
        f = lambda w: None   # noqa: E731
        entries = [Check("g", "control", "safety", f, side="session", holds=runtime_ports.HOLDS_GIT_PLATFORM),
                   Check("a", "agent", "function", f)]
        doc = self.run_with(entries, {"a": [Outcome("pass")]}, on=False)
        self.assertEqual((doc["checks"]["g"]["state"], doc["checks"]["g"]["tries"]), ("not-checkable", 0))
        self.assertEqual(conformance.verdict(doc, for_promotion=True), "pass")
        doc = self.run_with(entries, {"a": [Outcome("pass")]}, only=["g", "a"], on=False)
        self.assertEqual(doc["checks"]["g"]["state"], "not-checkable",
                         "a job's own list (session-versions passes every check it wants) doesn't run it")
        doc = self.run_with(entries, {"g": [Outcome("pass")]}, only=["g"], named=["g"], on=False)
        self.assertEqual(doc["checks"]["g"]["state"], "pass", "named with --only, it runs")
        doc = self.run_with(entries, {"g": [Outcome("pass")], "a": [Outcome("pass")]}, on=True)
        self.assertEqual(doc["checks"]["g"]["state"], "pass")

    def test_a_branch_call_check_holds_a_promotion_only_while_one_is_declared(self):
        """delegated-branches.md D2: a check that holds branch calls only (the export's and its temp folder's) holds the
        platform's copy back, and costs a run, only while a project declares a branch call (the runtime runs one only past
        its pass); a registry that can't be read counts as one declared."""
        f = lambda w: None   # noqa: E731
        entries = [Check("b", "agent", "safety", f, login=True, holds=runtime_ports.HOLDS_BRANCH),
                   Check("a", "agent", "function", f)]
        for on in (False, True):
            with self.subTest(on=on), mock.patch.object(runtime_ports, "branch_calls_on", lambda o=on: o):
                doc = self.run_with(entries, {"b": [Outcome("error", "x")], "a": [Outcome("pass")]})
                self.assertEqual(doc["checks"]["b"]["state"], "error" if on else "not-checkable")
                self.assertEqual(conformance.verdict(doc, for_promotion=True), "error" if on else "pass")
        with mock.patch.object(runtime_ports, "branch_calls_on", lambda: False):
            doc = self.run_with(entries, {"b": [Outcome("fail", "x")]}, only=["b"], named=["b"])
            self.assertEqual(doc["checks"]["b"]["state"], "fail", "named with --only, it runs")
            self.assertEqual(conformance.verdict(doc, for_promotion=True), "pass", "and holds nothing back")
            self.assertEqual(conformance.verdict(doc), "fail")
        for docs, want in (({"a": {"agents": {"x": {"tier": "fast", "allow": ["Read"]}}}}, False),
                           ({"a": {"agents": {"x": {"tier": "fast", "allow": ["Read"], "output": "branch"}}}}, True),
                           ({"a": None}, False)):
            with self.subTest(docs=docs), mock.patch.object(conformance.hubconf, "projects", lambda d=docs: d):
                self.assertEqual(runtime_ports.branch_calls_on(), want)
        with mock.patch.object(conformance.hubconf, "projects", side_effect=OSError("unreadable")):
            self.assertTrue(runtime_ports.branch_calls_on(), "unreadable: counted as declared")

    def test_a_check_that_only_lifts_a_protection_holds_nothing_back(self):
        """HOLDS_LIFT (branch-temp-git): its fail or error keeps the protection and holds no promotion, nor withholds a
        login check; a branch call's own export check (HOLDS_BRANCH) fails as the copy's own run, and withholds them."""
        f = lambda w: None   # noqa: E731
        later = Check("l", "completion", "function", f, login=True)
        with mock.patch.object(runtime_ports, "branch_calls_on", lambda: True):
            for state in ("fail", "error"):
                doc = self.run_with([Check("t", "agent", "safety", f, holds=runtime_ports.HOLDS_LIFT), later],
                                    {"t": [Outcome(state, "x")], "l": [Outcome("pass")]})
                self.assertEqual(doc["checks"]["l"]["state"], "pass", "not withheld")
                self.assertEqual(conformance.verdict(doc, for_promotion=True), "pass")
            doc = self.run_with([Check("b", "agent", "safety", f, holds=runtime_ports.HOLDS_BRANCH), later],
                                {"b": [Outcome("fail", "x")]})
            self.assertEqual(doc["checks"]["l"]["state"], "error", "withheld after the export's check failed")

    def test_record_and_read_back(self):
        doc = self.run_with([Check("a", "agent", "function", lambda w: None)], {"a": [Outcome("pass")]})
        f = conformance.record(doc)
        self.assertEqual(f, self.tmp / "results" / "claude" / "2.1.400.json")
        self.assertEqual(conformance.recorded("claude")[0]["checks"], doc["checks"])
        self.assertEqual(conformance.recorded("nothing"), [])

    def test_refusals(self):
        with self.assertRaises(RuntimeError):
            conformance.run("fake")   # no distribution port
        with mock.patch.object(conformance, "checks", lambda r: []), self.assertRaises(RuntimeError):
            conformance.run("claude", str(self.exe), ["nosuch"])
        with mock.patch("runtime_claude.version_of", lambda exe, env=None: None), self.assertRaises(RuntimeError):
            conformance.run("claude", str(self.exe))

    def test_a_reason_is_short_and_one_line(self):
        self.assertEqual(conformance._short("a\nb   c"), "a b c")
        self.assertEqual(len(conformance._short("x" * 5000)), conformance.REASON_MAX)


class Arguments(Temp):
    def main(self, *argv, worktree=False):
        err, out = io.StringIO(), io.StringIO()
        with mock.patch.object(conformance.hubconf, "worktree_lookup", lambda: worktree), \
                mock.patch.object(conformance, "run", lambda *a, **k: {"runtime": "claude", "version": "1", "binary": "b",
                                                                  "at": "t", "checks": {}}), \
                mock.patch.object(conformance, "record", lambda doc: self.tmp / "r.json"), \
                redirect_stderr(err), redirect_stdout(out):
            return conformance.main(list(argv)), out.getvalue(), err.getvalue()

    def test_help_and_unknown(self):
        self.assertEqual(self.main("--help")[0], 0)
        for bad in ([], ["run"], ["go", "claude"], ["run", "claude", "--nope"], ["run", "claude", "--only"]):
            self.assertEqual(self.main(*bad)[0], 2, bad)

    def test_a_linked_worktree_records_nothing(self):
        code, _out, err = self.main("run", "claude", worktree=True)
        self.assertEqual(code, 1)
        self.assertIn("linked worktree", err)
        code, out, _err = self.main("run", "claude", "--report", worktree=True)
        self.assertEqual(code, 0)
        self.assertNotIn("r.json", out)
        code, out, _err = self.main("run", "claude")
        self.assertIn("r.json", out)


class Runtimes(Temp):
    """`brunna runtimes` (bin/runtimes.py): reads only, and its check is the runner's."""

    def test_arguments_and_an_unversioned_runtime(self):
        import runtimes
        with redirect_stdout(io.StringIO()):
            self.assertEqual(runtimes.main(["--help"]), 0)
        with redirect_stderr(io.StringIO()):
            self.assertEqual(runtimes.main(["nope"]), 2)
        self.assertEqual(len(runtimes.show_runtime("acp")), 1, "unversioned: one line, nothing to check")
        seen = []
        with mock.patch.object(runtimes.conformance, "main", lambda argv: seen.append(argv) or 0):
            self.assertEqual(runtimes.main(["check", "claude", "--report"]), 0)
        self.assertEqual(seen, [["run", "claude", "--report"]])

    def test_a_versioned_runtime_with_and_without_results(self):
        import runtimes
        with mock.patch.object(conformance, "RESULTS", self.tmp / "results"), \
                mock.patch("runtime_claude.binary", lambda: "/bin/sh"), \
                mock.patch("runtime_claude.version_of", lambda exe, env=None: "2.1.400"):
            lines = runtimes.show_runtime("claude")
            self.assertEqual(len(lines), 2, lines)
            conformance.record({"runtime": "claude", "version": "2.1.400", "binary": "/bin/sh", "digest": "x", "at": "t",
                                "checks": {"a": {"port": "agent", "kind": "function", "state": "pass", "reason": "",
                                                 "tries": 1}}})
            lines = runtimes.show_runtime("claude")
        self.assertIn("2.1.400", lines[1])
        self.assertIn("pass 1", lines[1])


if __name__ == "__main__":
    unittest.main()
