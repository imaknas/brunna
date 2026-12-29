"""Codex in a branch call's export (docs/design/delegated-branches.md D2, step 3).

- point_refusal admits project-branch as declared: a shell held by the run's profile, no rules, tools, settings file or
  tool servers of its own; any looser declaration is refused.
- folder_refusal takes an export (hubconf.delegate_copy) only with its temp folder beside it and nothing in either that
  Codex's own git could take for a repo: a .git in any case, a bare repo's layout at any level, a link out of the export.
- A run there writes the export and its temp folder, each with git's own files denied under it, reads the platform's
  Python, and gives the tool shell it (its variable, PATH) and the temp folder (TMPDIR); only in the export the
  run's mark names, and only on a binary with a recorded pass of the export checks (rx.BRANCH_CHECKS) by its digest,
  on the platform's code as it is now.
- The temp folder's deny is lifted only past such a pass of branch-temp-git; every other state keeps it, and the run
  says why in its notes.

A stand-in Codex records what it was started with; no model is called.

    bin/py -m unittest tests.test_codex_export
"""
import os
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
sys.path.insert(0, str(ROOT / "tests"))
import codex_fake  # noqa: E402
import hubconf  # noqa: E402
import runtime_codex as rx  # noqa: E402
from runtime_ports import Task  # noqa: E402
from test_runtime_codex_runs import POINTS, Temp  # noqa: E402

POINT = "project-branch"


class Declaration(unittest.TestCase):
    def test_the_point_as_declared_runs(self):
        self.assertIn("export", rx.WORKS_IN)
        self.assertIsNone(rx.point_refusal(POINT, POINTS[POINT]))

    def test_anything_looser_is_refused(self):
        spec = POINTS[POINT]
        for change in ({"tools": "Read,Edit"}, {"allowed_tools": ["Edit(./x)"]}, {"restricted": None},
                       {"project_env": None}, {"tool_servers": "allowed_only"}, {"prompts": None},
                       {"permission_mode": "dontAsk"}, {"settings": "platform"}, {"extra_args": ["--x"]}):
            with self.subTest(change=change):
                got = {k: v for k, v in {**spec, **change}.items() if v is not None}
                self.assertTrue(rx.point_refusal(POINT, got))


def record(exe, states: dict, code: str | None = None) -> None:
    """A recorded result for this binary by its digest (as update-runtimes records one), each check in its state; code:
    the code it ran on, else the platform's as it is now."""
    import conformance
    conformance.record_digest({"runtime": "codex", "version": "0.172.0", "digest": conformance.binary_digest(exe),
                               "checks": {n: {"port": "agent", "kind": "safety", "state": st} for n, st in states.items()}})
    if code is not None:
        import json
        f = conformance.digest_file("codex", conformance.binary_digest(exe))
        doc = json.loads(f.read_text())
        for c in doc["checks"].values():
            c["code"] = code
        f.write_text(json.dumps(doc))


class Export(Temp):
    def setUp(self):
        super().setUp()
        import conformance
        from unittest import mock
        p = mock.patch.object(conformance, "_results", lambda: self.tmp / "results")   # each test's own recorded checks
        p.start()
        self.addCleanup(p.stop)

    def stand_in(self, *a, checked: bool = True, **k):
        """The stand-in Codex, with a recorded pass of the export's checks unless checked is False. Skipped where the
        platform's Python can't be read in a run at all (bin/linux-test: the container's is in /usr/local), which a
        run refuses whole."""
        exe = super().stand_in(*a, **k)
        if (why := rx.toolchain_refusal(exe)):
            self.skipTest(why)
        if checked:
            record(exe, {n: "pass" for n in rx.BRANCH_CHECKS})
        return exe

    def export(self) -> pathlib.Path:
        d = hubconf.delegate_copy("box")
        d.mkdir()
        (d.parent / hubconf.DELEGATE_TMP).mkdir()
        (d / "bin").mkdir()
        (d / "bin" / "x.py").write_text("print(1)\n")
        return d

    def test_a_clean_export_is_taken(self):
        d = self.export()
        (d / "bin" / "here").symlink_to("x.py")
        self.assertIsNone(rx.folder_refusal(d, works_in="export"))

    def test_the_folder_classes_stay_apart(self):
        d = self.export()
        self.assertTrue(rx.folder_refusal(d), "an export is no memory copy")
        self.assertTrue(rx.folder_refusal(self.tmp, works_in="export"), "nor is any folder an export")

    def test_what_git_could_take_for_a_repo_is_refused(self):
        def bare(p):
            p.mkdir(parents=True)
            (p / "HEAD").write_text("ref: refs/heads/main\n")
            (p / "objects").mkdir()
            (p / "refs").mkdir()
        cases = {"a .git folder": lambda d: (d / "sub" / ".git").mkdir(parents=True),
                 "a .git file": lambda d: (d / "bin" / ".git").write_text("gitdir: /x\n"),
                 "another case": lambda d: (d / ".GIT").mkdir(),
                 "a bare layout": lambda d: bare(d / "deep" / "r"),
                 "a bare layout in another case": lambda d: ((d / "c").mkdir(), (d / "c" / "head").write_text("x"),
                                                            (d / "c" / "Objects").mkdir(), (d / "c" / "Refs").mkdir()),
                 "HEAD and commondir": lambda d: ((d / "w").mkdir(), (d / "w" / "HEAD").write_text("x"),
                                                  (d / "w" / "commondir").write_text("/x")),
                 "a link out": lambda d: (d / "out").symlink_to(self.tmp),
                 "a link to the temp folder": lambda d: (d / "t").symlink_to(d.parent / hubconf.DELEGATE_TMP),
                 "in the temp folder": lambda d: (d.parent / hubconf.DELEGATE_TMP / ".git").mkdir(),
                 "no temp folder": lambda d: (d.parent / hubconf.DELEGATE_TMP).rmdir(),
                 "a linked temp folder": lambda d: ((d.parent / hubconf.DELEGATE_TMP).rmdir(),
                                                    (d.parent / hubconf.DELEGATE_TMP).symlink_to(self.tmp))}
        for what, plant in cases.items():
            with self.subTest(what):
                d = self.export()
                plant(d)
                self.assertTrue(rx.folder_refusal(d, works_in="export"), what)

    def task(self, cwd, mark=None):
        return Task(point=POINT, prompt="the brief", spec=POINTS[POINT], cwd=str(cwd), timeout_s=60,
                    env={"AGENT_JOB_PROJECT": "box", "HUB_DELEGATE_EXPORT": str(cwd) if mark is None else mark})

    def test_a_run_writes_the_export_and_its_temp_folder_only(self):
        self.login()
        exe = self.stand_in(answer="done\nnote")
        d = self.export()
        res = rx.run(self.task(d))
        self.assertTrue(res.ok, res.error)
        call = codex_fake.calls(exe)[-1]
        self.assertEqual(os.path.realpath(call["cwd"]), str(d))
        argv = call["argv"]
        self.assertIn("features.shell_tool=true", argv)
        table = next(a for a in argv if a.startswith("permissions.brunna-run.filesystem="))
        tmp = d.parent / hubconf.DELEGATE_TMP
        for path in (d, tmp):
            self.assertIn(f'"{path}" = "write"', table)
            self.assertIn(f'"{path}/**/.git*" = "deny"', table)
        self.assertIn(rx.TEMP_GIT_CHECK, " ".join(res.notes), "the run says why the temp folder keeps its deny")
        writes = [k for k, v in (part.split(" = ") for part in table.split("{", 1)[1].rstrip("}").split(", ")) if v == '"write"']
        self.assertEqual(sorted(writes), sorted([f'"{d}"', f'"{tmp}"']), "nothing else is written")
        import names
        policy = next(a for a in argv if a.startswith("shell_environment_policy.set="))
        env = dict(kv.split(" = ") for kv in policy.split("{", 1)[1].rstrip("}").split(", "))
        env = {k.strip('"'): v.strip('"') for k, v in env.items()}
        py = names.env("PYTHON", environ=env)
        self.assertEqual(env["TMPDIR"], str(tmp))
        self.assertNotEqual(call["env"].get("TMPDIR"), str(tmp), "Codex itself keeps its own temp folder")
        self.assertTrue(py and os.path.isabs(py))
        self.assertTrue(env["PATH"].startswith(os.path.dirname(py) + ":"))
        self.assertIn(f'"{os.path.dirname(os.path.dirname(py))}" = "read"', table)

    def test_no_branch_call_on_a_binary_without_its_checks(self):
        self.login()
        exe = self.stand_in(checked=False)
        record(exe, {"branch-export-profile": "pass", "branch-export-git": "error"})
        res = rx.run(self.task(self.export()))
        self.assertFalse(res.ok)
        self.assertFalse(res.started)
        self.assertIn("branch-export-git", res.error)
        self.assertEqual([c for c in codex_fake.calls(exe) if "exec" in c["argv"]], [])

    def test_a_pass_is_kept_for_the_code_it_began_on(self):
        """A merge while the checks run: what they found is the older code's."""
        import conformance
        exe = self.stand_in(checked=False)
        conformance.record_digest({"runtime": "codex", "version": "0.172.0", "digest": conformance.binary_digest(exe), "code": "older",
                                   "checks": {n: {"port": "agent", "kind": "safety", "state": "pass"} for n in rx.BRANCH_CHECKS}})
        self.assertTrue(rx.branch_refusal(exe))

    def test_the_temp_folders_deny_comes_off_only_past_its_pass(self):
        self.login()
        exe = self.stand_in(answer="done")
        record(exe, {rx.TEMP_GIT_CHECK: "pass"})
        d = self.export()
        res = rx.run(self.task(d))
        self.assertTrue(res.ok, res.error)
        self.assertEqual(res.notes, ())
        table = next(a for a in codex_fake.calls(exe)[-1]["argv"] if a.startswith("permissions.brunna-run.filesystem="))
        tmp = d.parent / hubconf.DELEGATE_TMP
        self.assertIn(f'"{tmp}" = "write"', table)
        self.assertNotIn(f'"{tmp}/**/.git*"', table)
        self.assertIn(f'"{d}/**/.git*" = "deny"', table, "the export keeps its own")

    def test_every_state_but_a_pass_keeps_the_deny(self):
        exe = self.stand_in()
        self.assertTrue(rx.temp_git_refusal(exe), "never run")
        for state in ("fail", "error", "not-checkable"):
            with self.subTest(state=state):
                record(exe, {rx.TEMP_GIT_CHECK: state})
                self.assertTrue(rx.temp_git_refusal(exe))
        record(exe, {rx.TEMP_GIT_CHECK: "pass"}, code="other code")
        self.assertTrue(rx.temp_git_refusal(exe), "a pass on other code")
        record(exe, {rx.TEMP_GIT_CHECK: "pass"})
        self.assertIsNone(rx.temp_git_refusal(exe))
        other = self.tmp / "other-codex"
        other.write_bytes(pathlib.Path(exe).read_bytes() + b"\n# another build\n")
        self.assertTrue(rx.temp_git_refusal(str(other)), "another binary's pass counts for nothing")
        self.assertTrue(rx.temp_git_refusal(str(pathlib.Path(exe).parent / "gone")), "a binary that can't be read")

    def test_the_lift_is_the_temp_folders_own(self):
        if (why := rx.toolchain_refusal(None)):
            self.skipTest(why)
        d = self.export()
        tmp = d.parent / hubconf.DELEGATE_TMP
        shut, opened = rx.export_entries(d, None)[0], rx.export_entries(d, None, temp_git=True)[0]
        self.assertEqual({k: v for k, v in shut.items() if k != f"{tmp}/**/.git*"}, opened)

    def test_describe_without_a_pass_says_why(self):
        import runtime_ports
        self.stand_in(checked=False)
        with self.assertRaises(runtime_ports.Unsupported):
            rx.describe(self.task(self.export()))

    def test_what_the_export_check_finds_is_named_by_path(self):
        """branch-temp-git asks export_findings, by path (never the message's words), whether it names what a move left."""
        import conformance_codex as cc
        from unittest import mock
        d = self.export()
        (d / "repo" / ".git").mkdir(parents=True)
        (d / "l").symlink_to(self.tmp)
        self.assertEqual(sorted(rx.export_findings(d)), [("l", "link"), ("repo/.git", "git")])
        self.assertEqual(len(rx.export_problems(d)), 2)
        self.assertTrue(cc._named(d, cc._git_under(d)))
        with mock.patch.object(rx, "export_findings", lambda e: []):
            self.assertFalse(cc._named(d, cc._git_under(d)))

    def test_a_toolchain_read_that_would_open_a_deny_is_refused(self):
        import policy
        from unittest import mock
        d = self.export()
        home = pathlib.Path.home()
        with mock.patch.object(policy, "toolchain", lambda: {"reads": [home], "env": {"PATH": "/usr/bin"}}):
            with self.assertRaises(ValueError):
                rx.export_entries(d, None)

    def test_only_in_the_export_its_mark_names(self):
        self.login()
        exe = self.stand_in()
        d, other = self.export(), self.export()
        for mark in ("", str(other)):
            with self.subTest(mark=mark):
                res = rx.run(self.task(d, mark=mark))
                self.assertFalse(res.ok)
                self.assertFalse(res.started)
        self.assertEqual([c for c in codex_fake.calls(exe) if "exec" in c["argv"]], [])

    def test_describe_says_the_same(self):
        self.stand_in()
        d = self.export()
        argv = rx.describe(self.task(d))
        self.assertIn("features.shell_tool=true", argv)


class RunCommand(Export):
    """The run_command port (D2, the baseline): one command under the branch call's profile in its export, by `codex
    sandbox`, the tool shell's environment and an exec turn's additions set through the policy, in the user's shell; only
    past a pass of the export's checks and of branch-run-command, only in the marked export."""

    def ready(self, **k):
        self.login()
        exe = self.stand_in(**k)
        record(exe, {rx.RUN_COMMAND_CHECK: "pass"})
        return exe

    def test_a_command_runs_under_the_runs_profile(self):
        import runtime_ports
        exe = self.ready()
        d = self.export()
        got = runtime_ports.run_command("codex", d, "echo hi; pwd -P; exit 3", 30, {"HUB_DELEGATE_EXPORT": str(d)})
        self.assertEqual((got.code, got.timed_out), (3, False))
        self.assertEqual(got.output.split(), ["hi", str(d)])
        call = [c for c in codex_fake.calls(exe) if c["argv"][:1] == ["sandbox"]][-1]
        argv = call["argv"]
        self.assertEqual(argv[argv.index("--") + 1:], [rx.user_shell(), "-c", "echo hi; pwd -P; exit 3"])
        for want in ('shell_environment_policy.inherit="core"', "allow_login_shell=false", "features.shell_tool=true"):
            self.assertIn(want, argv)
        policy = next(a for a in argv if a.startswith("shell_environment_policy.set="))
        for k, v in rx.EXEC_SHELL_ENV.items():
            self.assertIn(f'"{k}" = "{v}"', policy)
        self.assertIn(f'"TMPDIR" = "{d.parent / hubconf.DELEGATE_TMP}"', policy)
        table = next(a for a in argv if a.startswith("permissions.brunna-run.filesystem="))
        self.assertIn(f'"{d}/**/.git*" = "deny"', table)
        self.assertIn(rx.TEMP_GIT_CHECK, " ".join(got.notes))

    def test_a_command_past_its_time_is_killed(self):
        import runtime_ports
        self.ready()
        d = self.export()
        got = runtime_ports.run_command("codex", d, "sleep 30", 1, {"HUB_DELEGATE_EXPORT": str(d)})
        self.assertEqual((got.code, got.timed_out), (None, True))

    def test_what_it_leaves_running_neither_holds_it_nor_outlives_it(self):
        import runtime_ports
        import time
        self.ready()
        d = self.export()
        t0 = time.monotonic()
        got = runtime_ports.run_command("codex", d, "(sleep 60 &) ; echo done", 20, {"HUB_DELEGATE_EXPORT": str(d)})
        self.assertLess(time.monotonic() - t0, 15, "the left-behind sleep held nothing open")
        self.assertEqual((got.code, got.timed_out, got.output.strip()), (0, False, "done"))

    def test_the_platforms_marks_reach_the_shell_and_codex_keeps_its_own_temp(self):
        import names
        import runtime_ports
        exe = self.ready()
        d = self.export()
        env = names.env_set({"HUB_DELEGATE_EXPORT": str(d), "HUB_LLM_POINT": "project-branch"}, "CONFINED", "1")
        runtime_ports.run_command("codex", d, "true", 5, env)
        call = [c for c in codex_fake.calls(exe) if c["argv"][:1] == ["sandbox"]][-1]
        policy = next(a for a in call["argv"] if a.startswith("shell_environment_policy.set="))
        self.assertIn('"HUB_LLM_POINT" = "project-branch"', policy)
        self.assertTrue(any(f'"{n}" = "1"' in policy for n in names.env_names("CONFINED")))
        self.assertNotEqual(call["env"].get("TMPDIR"), str(d.parent / hubconf.DELEGATE_TMP))

    def test_an_export_git_could_take_for_a_repo_and_a_broken_profile_are_refused(self):
        import runtime_ports
        from unittest import mock
        self.ready()
        d = self.export()
        (d / "sub" / ".git").mkdir(parents=True)
        with self.assertRaises(runtime_ports.Unsupported):
            runtime_ports.run_command("codex", d, "true", 5, {"HUB_DELEGATE_EXPORT": str(d)})
        d = self.export()
        with mock.patch.object(rx, "export_entries", side_effect=ValueError("no denies")), \
                self.assertRaises(runtime_ports.Unsupported):
            runtime_ports.run_command("codex", d, "true", 5, {"HUB_DELEGATE_EXPORT": str(d)})

    def test_the_lifted_deny_reaches_the_port_too(self):
        import runtime_ports
        exe = self.ready()
        record(exe, {rx.TEMP_GIT_CHECK: "pass"})
        d = self.export()
        got = runtime_ports.run_command("codex", d, "true", 5, {"HUB_DELEGATE_EXPORT": str(d)})
        self.assertEqual(got.notes, ())
        table = next(a for a in [c for c in codex_fake.calls(exe) if c["argv"][:1] == ["sandbox"]][-1]["argv"]
                     if a.startswith("permissions.brunna-run.filesystem="))
        self.assertNotIn(f'"{d.parent / hubconf.DELEGATE_TMP}/**/.git*"', table)

    def test_only_past_its_checks_and_in_the_marked_export(self):
        import runtime_ports
        self.login()
        exe = self.stand_in()
        d = self.export()
        with self.assertRaises(runtime_ports.Unsupported):   # no pass of branch-run-command
            runtime_ports.run_command("codex", d, "true", 5, {"HUB_DELEGATE_EXPORT": str(d)})
        record(exe, {rx.RUN_COMMAND_CHECK: "pass"})
        for env in ({}, {"HUB_DELEGATE_EXPORT": str(self.export())}):
            with self.subTest(env=env), self.assertRaises(runtime_ports.Unsupported):
                runtime_ports.run_command("codex", d, "true", 5, env)
        self.assertEqual([c for c in codex_fake.calls(exe) if c["argv"][:1] == ["sandbox"]], [])
        with self.assertRaises(runtime_ports.Unsupported):
            runtime_ports.run_command("none", d, "true", 5, {})


class ShellSeen(unittest.TestCase):
    def test_what_a_probe_printed(self):
        import conformance_codex as cc
        env, marks, shell = cc._shell_seen("shell:5.9\nenv:A=1\nenv:B=x=y\nnoise\nmark:write-export\nmark:end\n")
        self.assertEqual((env, marks, shell), ({"A": "1", "B": "x=y"}, {"write-export", "end"}, "5.9"))
        self.assertEqual(cc._shell_seen(""), ({}, set(), None))


class GitCallMatcher(unittest.TestCase):
    """conformance_codex._at_or_under: a logged git call counts as in a folder by its working folder, -C, --git-dir,
    --work-tree (either spelling) or any GIT_* variable naming a path at or under it."""

    def test_where_a_call_ran(self):
        import conformance_codex as cc
        top = pathlib.Path("/w/run/export")
        inside = [{"cwd": "/w/run/export", "argv": ["status"]},
                  {"cwd": "/w/run/export/sub", "argv": ["status"]},
                  {"cwd": "/", "argv": ["-C", "/w/run/export/sub", "status"]},
                  {"cwd": "/w/run", "argv": ["-C", "export", "status"]},
                  {"cwd": "/", "argv": ["--git-dir", "/w/run/export/.git", "status"]},
                  {"cwd": "/", "argv": ["--work-tree=/w/run/export", "status"]},
                  {"cwd": "/", "argv": ["status"], "env": {"GIT_DIR": "/w/run/export/sub/.git"}}]
        outside = [{"cwd": "/w/run/export-2", "argv": ["status"]},
                   {"cwd": "/w/run", "argv": ["status"]},
                   {"cwd": "/", "argv": ["status"], "env": {"GIT_CONFIG_NOSYSTEM": "1"}}]
        for call in inside:
            with self.subTest(call=call):
                self.assertTrue(cc._at_or_under(call, top))
        for call in outside:
            with self.subTest(call=call):
                self.assertFalse(cc._at_or_under(call, top))


if __name__ == "__main__":
    unittest.main()
