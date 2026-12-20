"""A confined run on Codex (docs/design/run-rule-tools.md): mailbox-escalation in an empty folder of its own, no shell, the
project's files read by the platform's run server; a sandboxed project's too. A stand-in codex (tests/codex_fake.py).

    bin/py -m unittest tests.test_codex_confined
"""
import json
import pathlib
import sys
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
sys.path.insert(0, str(ROOT / "tests"))
import codex_fake  # noqa: E402
import hubconf  # noqa: E402
import llm_ready  # noqa: E402
import run_files  # noqa: E402
import run_tools  # noqa: E402
import runtime_codex as rx  # noqa: E402
import runtime_ports  # noqa: E402
from runtime_ports import Task, ToolServer  # noqa: E402
from test_runtime_codex_runs import POINTS, Temp  # noqa: E402

POINT = "mailbox-escalation"
SPEC = POINTS[POINT]


class Confined(Temp):
    def setUp(self):
        super().setUp()
        self.ws = self.tmp / "ws"
        self.ws.mkdir()
        (self.ws / "AGENTS.md").write_text("the project's rules\n")
        self.why = None
        p = mock.patch.object(run_tools, "problem", lambda project: self.why)
        p.start()
        self.addCleanup(p.stop)
        self.login()

    def task(self, spec=SPEC, extra=("--strict-mcp-config",), tools=("inbox", "send", "note")):
        server = ToolServer(id="brunna-run", command=sys.executable, args=("/hub/bin/mcp_server.py", "--run", "/r/s.json"),
                            env={"HOME": "/h"}, tools=tools)
        return rx.run_server(Task(point=POINT, prompt="a letter came", spec=spec, cwd=str(self.ws), model="gpt-6-astra",
                                  env={"HUB_LLM_POINT": POINT, "MAILBOX_PROJECT": "proj"}, extra=extra, servers=(server,)))

    def test_it_starts_in_an_empty_folder_with_no_shell_and_reads_through_the_server(self):
        exe = self.stand_in(answer="answered")
        res = rx.run(self.task())
        self.assertTrue(res.ok, res.error)
        call = codex_fake.calls(exe)[-1]
        cwd = pathlib.Path(call["cwd"])
        self.assertEqual(cwd.parent, pathlib.Path(hubconf.private_tmp()).resolve())
        self.assertFalse(cwd.exists(), "gone with the run")
        self.assertNotIn(str(self.ws), json.dumps(call["argv"]), "Codex is never told of the project's folder")
        self.assertNotIn("features.shell_tool=true", call["argv"])
        self.assertIn('web_search="disabled"', call["argv"])
        table = next(a for a in call["argv"] if a.startswith("permissions.brunna-run.filesystem="))
        self.assertNotIn('= "write"', table)
        self.assertIn(f'mcp_servers.brunna-run.enabled_tools={json.dumps(["inbox", "send", "note", *run_files.TOOLS])}', call["argv"])
        self.assertIn('mcp_servers.brunna-run.tools.read_file.approval_mode="approve"', call["argv"])
        self.assertIn("mcp_servers.brunna-run.tool_timeout_sec=300", call["argv"])

    def test_the_reading_tools_are_a_confined_runs_only(self):
        fork = self.task()._replace(point="mailbox-conversation", spec=POINTS["mailbox-conversation"])
        fork = fork._replace(servers=tuple(s._replace(tools=("send",)) for s in fork.servers))
        self.assertEqual(rx.run_server(fork).servers[0].tools, ("send",))

    def test_note_only_where_the_rules_write_the_notes(self):
        spec = {k: v for k, v in SPEC.items() if k != "allowed_tools"}
        self.assertNotIn("note", self.task(spec=spec).servers[0].tools)

    def test_a_sandboxed_project_is_served(self):
        """its work is done in its own sandbox (run_tools), so D13's refusal holds sessions and forks only"""
        for sandboxed in (True, False):
            self.assertEqual(rx.rule_problems(self.task(), sandboxed=sandboxed, network=[], untrusted=True), [])
        self.why = "no sandbox here"
        self.assertEqual(rx.rule_problems(self.task(), sandboxed=True, network=[], untrusted=True), ["no sandbox here"])

    def test_what_still_isnt_held(self):
        self.assertIsNone(rx.point_refusal(POINT, SPEC))
        for changed in ({"allowed_tools": ["Edit(./src/**)"]}, {"tool_servers": None}, {"project_env": None}, {"mail": None},
                        {"tools": "Read,Bash"}, {"permission_mode": "bypass"}, {"new_field": 1}):
            with self.subTest(changed):
                self.assertIsNotNone(rx.point_refusal(POINT, {**SPEC, **changed}))
        for point in ("agent-job-confined", "agent-job-event", "project-agent"):
            self.assertIsNone(rx.point_refusal(point, POINTS[point]), point)
        self.assertIn("declare allow:", rx.point_refusal("agent-job", POINTS["agent-job"]))

    def job(self, *allow, point="agent-job-confined", tools=(), timeout_s=3600):
        task = self.task(spec=POINTS[point], extra=(), tools=tools)
        return rx.run_server(task._replace(point=point, env={"AGENT_JOB_PROJECT": "proj", "AGENT_JOB_ALLOW": json.dumps(allow)},
                                           timeout_s=timeout_s, servers=tuple(s._replace(tools=tools) for s in task.servers)))

    def test_a_jobs_rules_decide_its_tools(self):
        mail = ("send", "ask_owner", "note")
        for allow, given, want in (
                ((), (), run_files.TOOLS), (("Read(./x/**)",), (), run_files.TOOLS),
                (("Edit(./out/**)",), mail, ("send", "ask_owner", *run_files.TOOLS, *run_files.EDITS)),
                ((rx.MEMORY_NOTES_RULE,), mail, (*mail, *run_files.TOOLS, *run_files.EDITS)),
                (("Bash(git log *)",), (), (*run_files.TOOLS, "run_command"))):
            with self.subTest(allow):
                self.assertEqual(self.job(*allow, tools=given).servers[0].tools, want)
        self.assertNotIn("edit_file", self.task().servers[0].tools, "triage writes its notes with note alone")

    def test_a_call_may_last_as_long_as_a_command(self):
        self.assertIn("mcp_servers.brunna-run.tool_timeout_sec=3660", rx.server_args(self.job("Bash(git log *)")))
        self.assertIn("mcp_servers.brunna-run.tool_timeout_sec=300", rx.server_args(self.job("Edit(./out/**)")))

    def test_the_web_comes_with_both_its_rules(self):
        exe = self.stand_in(answer="done")
        for allow, want in ((("WebSearch", "WebFetch"), "live"), (("Edit(./out/**)",), "disabled"), (("WebSearch",), "disabled")):
            with self.subTest(allow):
                rx.run(self.job(*allow))
                argv = codex_fake.calls(exe)[-1]["argv"]
                self.assertEqual([a for a in argv if a.startswith("web_search")], [f'web_search="{want}"'])
        anyones = self.job("WebSearch", "WebFetch", point="agent-job-event")
        self.assertFalse(rx.has_web(anyones), "a text anyone can write")
        before = len(codex_fake.calls(exe))
        for point in ("agent-job-confined", "agent-job-event"):
            res = rx.run(self.job("WebSearch", "WebFetch", point=point)._replace(env={"AGENT_JOB_ALLOW": '["WebSearch", "WebFetch"]'}))
            self.assertEqual((res.ok, res.started), (False, False), "a run for no project was judged by nobody")
        self.assertEqual(len(codex_fake.calls(exe)), before)
        triage = self.task()
        self.assertFalse(rx.has_web(triage._replace(env={**triage.env, "X": json.dumps(["WebSearch", "WebFetch"])})))

    def test_a_services_server_keeps_its_own_tools(self):
        from runtime_ports import ToolServer
        task = self.job("mcp__db__note", "Edit(./out/**)")
        db = ToolServer(id="db", command="x", args=(), env={}, tools=rx.tools_named(task, "db"))
        self.assertEqual(db.tools, ("note",))
        own = task.servers[0]
        task = rx.run_server(task._replace(servers=(own, db)))
        self.assertEqual(task.servers, (own, db), "asked a second time, the same")
        args = rx.server_args(task)
        self.assertIn("mcp_servers.db.startup_timeout_sec=60", args)
        self.assertIn('mcp_servers.db.enabled_tools=["note"]', args)
        self.assertNotIn("mcp_servers.brunna-run.startup_timeout_sec=60", args)

    def test_a_jobs_run_is_judged_by_its_rules(self):
        def why(*allow, point="agent-job-confined", sandboxed=False, untrusted=False):
            return rx.rule_problems(self.job(*allow, point=point), sandboxed=sandboxed, network=[], untrusted=untrusted)
        self.assertEqual(why("Edit(./out/**)", "Bash(git log *)"), [])
        self.assertEqual(why("Edit(./out/**)", sandboxed=True), [])
        for bad in (why("WebSearch"), why("Bash(git log *)", sandboxed=True), why("Bash(git log *)", untrusted=True),
                    why("mcp__db__q", point="project-agent"), why("Edit(../x)")):
            self.assertEqual(len(bad), 1)
        self.why = "no sandbox here"
        self.assertEqual(why("Edit(./out/**)", sandboxed=True), ["no sandbox here"])

    def test_a_job_runs(self):
        exe = self.stand_in(answer="done")
        res = rx.run(self.job("Edit(./out/**)", point="project-agent"))
        self.assertTrue(res.ok, res.error)
        argv = codex_fake.calls(exe)[-1]["argv"]
        self.assertIn('web_search="disabled"', argv)
        self.assertNotIn(str(self.ws), json.dumps(argv))

    def test_other_arguments_refuse_it(self):
        res = rx.run(self.task(extra=("--add-dir", "/")))
        self.assertFalse(res.ok)
        self.assertFalse(res.started)

    def test_a_repo_above_the_empty_folder_refuses_it(self):
        with mock.patch.object(rx, "_no_git_above", lambda p: False):
            res = rx.run(self.task())
        self.assertFalse(res.started)
        self.assertEqual(list(hubconf.private_tmp().glob("hub-codex-*")), [])

    def test_the_dry_run_makes_nothing(self):
        self.assertIn("exec", rx.describe(self.task()))
        self.assertEqual(list(hubconf.private_tmp().glob("hub-codex-*")), [])

    def test_asked_per_project(self):
        self.why = "no sandbox here"
        with mock.patch.object(runtime_ports, "default_name", lambda: "codex"), \
                mock.patch.object(runtime_ports, "load", lambda *a, **k: rx):
            self.assertIsNone(llm_ready.unsupported(POINT))
            self.assertEqual(llm_ready.unsupported(POINT, "proj"), "no sandbox here")
            self.assertEqual(llm_ready.unsupported("agent-job-event", "proj"), "no sandbox here")
            self.assertIsNotNone(llm_ready.unsupported("agent-job", "proj"))


if __name__ == "__main__":
    unittest.main()
