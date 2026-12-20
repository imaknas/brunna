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
        for changed in ({"allowed_tools": ["Edit(./src/**)"]}, {"allow_from_env": "AGENT_JOB_ALLOW"}, {"mail": "none"},
                        {"tool_servers": None}, {"project_env": None}, {"tools": "Read,Bash"}, {"permission_mode": "bypass"}):
            with self.subTest(changed):
                self.assertIsNotNone(rx.point_refusal(POINT, {**SPEC, **changed}))
        for point in ("agent-job", "agent-job-confined", "agent-job-event", "project-agent"):
            self.assertIsNotNone(rx.point_refusal(point, POINTS[point]), point)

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
            self.assertIsNotNone(llm_ready.unsupported("agent-job-event", "proj"))


if __name__ == "__main__":
    unittest.main()
