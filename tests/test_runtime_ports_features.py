"""doctor's feature table (runtime_ports.features) asks for the ports the code needs, derived here from the judgment points'
declarations (contracts/llm-points.yaml) the way llm.py reads them, not written down twice (docs/design/runtime-codex.md, the
11-08 blind review's second finding).

    bin/py -m unittest tests.test_runtime_ports_features
"""
import pathlib
import sys
import unittest
from unittest import mock

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
import runtime_ports  # noqa: E402

POINTS = yaml.safe_load((ROOT / "contracts" / "llm-points.yaml").read_text())["points"]


def librarian_parts() -> dict:
    """librarian.PARTS ({part: (agent point, completion point)}), read from the file, not imported (it is a script)."""
    import ast
    tree = ast.parse((ROOT / "bin" / "librarian.py").read_text())
    [node] = [n for n in tree.body if isinstance(n, ast.Assign) and any(getattr(t, "id", "") == "PARTS" for t in n.targets)]
    return ast.literal_eval(node.value)


# Each row the code serves through judgment points: its position in features(), the points it runs, and whether dispatch
# has to know which sessions run before it starts one (hubbus dispatch loads agent + sessions). A librarian part runs its
# agent point where it can, else its completion point (librarian.completion_in_charge): what the row needs from the runtime is
# what its fallback needs.
ROWS = {
    0: ((*(completion for _agent, completion in librarian_parts().values()), "reflect-week"), False),
    1: (("consolidate",), False),   # no answer-only fallback
    2: (("mailbox-escalation",), True),
    3: (("agent-job-confined", "agent-job-event"), False),
    4: (("mailbox-conversation",), True),
}
LEASING = 5
# agent-job-confined when a job opts in to the mail (mail_from_env)
JOB_MAIL = -3
# a project's declared agent calls (project-agent), always at a tier the project chose, so the billing gate asks the
# login interface how it is paid for (llm.billing_gate: no auth port = unknown = refused)
AGENT = -2
# the last row: agent-job-confined with credentials: (credentials_from_env), the platform's bridge attached as a tool
# server, its tools from the job's rules (docs/design/platform-credentials.md C5)
CREDENTIALS = -1


def needs(points, providers: bool) -> set:
    """What llm.py asks a runtime for to run these points."""
    out = set()
    for name in points:
        spec = POINTS[name]
        if spec.get("shape") == "completion":
            if not providers:   # llm.completion_target: else the runtime's completion interface
                out.add("completion")
            continue
        out.add("agent")
        if spec.get("settings") or spec.get("allow_from_env"):   # llm.py: ports=("agent", "confine")
            out.add("confine")
        if spec.get("settings") == "platform":                   # llm.py: and "rule_check"
            out.add("rule_check")
        if spec.get("mail") == "tools" and not spec.get("mail_from_env"):   # llm.mail_tools: always, "run_server"
            out.add("run_server")
        if spec.get("tool_servers") == "allowed_only":           # llm.deny_unnamed_servers
            out.add("tool_servers")
    return out


class RefusedPoints(unittest.TestCase):
    """A runtime with the ports may still refuse the point a feature starts (Codex runs only some): the row is off, and says
    which."""

    def test_the_points_are_the_ones_the_rows_ports_come_from(self):
        for propose in (False, True):
            table = runtime_ports.features(providers=False, propose=propose)
            points = runtime_ports.feature_points(propose)
            self.assertLessEqual(set(points), {f for f, _n in table})
            for feat, names in points.items():
                self.assertLessEqual(set(names), set(POINTS), feat)
        points = runtime_ports.feature_points(False)
        table = runtime_ports.features(providers=False, propose=False)
        for i in (1, 2, 3, 4):
            self.assertEqual(points[table[i][0]], ROWS[i][0])

    def test_codex_says_what_it_cant_run(self):
        table = {f: (ok, miss) for f, ok, miss in runtime_ports.feature_table("codex")}
        rows = [f for f, _n in runtime_ports.features()]
        self.assertTrue(table[rows[1]][0], "consolidation")
        self.assertTrue(table[rows[4]][0], "a background fork")
        self.assertTrue(table[rows[2]][0], "a letter nobody took")
        self.assertTrue(table[rows[3]][0], "jobs with allow:")
        self.assertTrue(table[rows[AGENT]][0], "brunna agent")
        self.assertFalse(table[rows[-1]][0], "credentials jobs")
        with mock.patch.object(runtime_ports._module("codex"), "point_refusal", lambda point, spec: point == "project-agent" and "no"):
            refused = {f: (ok, miss) for f, ok, miss in runtime_ports.feature_table("codex")}
        self.assertFalse(refused[rows[AGENT]][0])
        self.assertIn("project-agent", refused[rows[AGENT]][1])
        self.assertTrue(all(ok for _f, ok, _m in runtime_ports.feature_table("claude")))


class FeatureNeeds(unittest.TestCase):
    def test_rows_ask_for_what_the_points_need(self):
        for providers in (False, True):
            table = runtime_ports.features(providers=providers, propose=False)
            for i, (points, dispatched) in ROWS.items():
                with self.subTest(table[i][0], providers=providers):
                    want = needs(points, providers) | ({"sessions"} if dispatched else set())
                    self.assertEqual(set(table[i][1]), want)

    def test_a_job_that_sends_mail_needs_the_server(self):
        for providers in (False, True):
            table = runtime_ports.features(providers=providers, propose=False)
            self.assertEqual(set(table[JOB_MAIL][1]), needs(("agent-job-confined",), providers) | {"run_server"})

    def test_a_projects_agent_calls(self):
        for providers in (False, True):
            table = runtime_ports.features(providers=providers, propose=False)
            self.assertEqual(set(table[AGENT][1]), needs(("project-agent",), providers) | {"auth"})

    def test_a_credentials_job_needs_the_server_and_the_tool_port(self):
        self.assertIn("credentials_from_env", POINTS["agent-job-confined"])
        for providers in (False, True):
            table = runtime_ports.features(providers=providers, propose=False)
            self.assertEqual(set(table[CREDENTIALS][1]),
                             needs(("agent-job-confined",), providers) | {"run_server", "credential_tools"})

    def test_no_row_asks_for_a_login_but_leasing_and_agent_calls(self):
        """llm.py takes auth_env only from a runtime that has the port: without it the tool logs in itself. An agent call
        always runs at its project's tier, which the billing gate refuses where the login can't say how it is paid for."""
        rows = runtime_ports.features(providers=False, propose=False)
        for i, (feature, need) in enumerate(rows):
            if i not in (LEASING, len(rows) + AGENT):
                self.assertNotIn("auth", need, feature)
        self.assertIn("auth", runtime_ports.features()[LEASING][1])

    def test_propose_needs_only_an_agent_and_the_session_state(self):
        """mailbox.handler: propose: letters go to mailbox-propose in the throwaway copy, which declares no settings: platform
        and no tool_servers (it may be pinned on a throwaway-only runtime)."""
        spec = POINTS["mailbox-propose"]
        self.assertFalse(spec.get("settings") or spec.get("tool_servers"))
        self.assertEqual(set(runtime_ports.features(providers=False, propose=True)[2][1]), {"agent", "sessions"})

    def test_settings_decide_when_not_given(self):
        import hubconf
        conf = {"llm": {"providers": {"x": {}}, "use": {"standard": "x"}}, "mailbox": {"handler": "propose"}}
        with mock.patch.object(hubconf, "get", lambda k, d=None: conf.get(k, d)):
            table = runtime_ports.features()
        self.assertEqual((set(table[0][1]), set(table[2][1])), (set(), {"agent", "sessions"}))
        with mock.patch.object(hubconf, "get", lambda k, d=None: d):
            table = runtime_ports.features()
        self.assertEqual(set(table[0][1]), {"completion"})

    def test_the_rows_are_the_ones_named(self):
        labels = [f for f, _n in runtime_ports.features(providers=False, propose=False)]
        for i, label in ((0, "judgment points (librarian, index, weekly report analysis)"),
                         (1, "memory consolidation (the consolidate module)"),
                         (2, "mailbox tasks (the platform sends an agent for letters nobody picked up)"),
                         (3, "unattended agent jobs with allow:, and event-triggered agent jobs"),
                         (4, "mailbox follow-up (replying with an idle session's context)"),
                         (LEASING, "channel leasing (also needs the assistant module)")):
            self.assertEqual(labels[i], runtime_ports._(label))


class ThrowawayOnlyRuntimes(unittest.TestCase):
    def test_no_feature_is_on_for_a_runtime_that_runs_only_in_the_copy(self):
        for name in ("command", "acp"):
            with self.subTest(name):
                self.assertTrue(runtime_ports.throwaway_only(name))
                self.assertIn("agent", runtime_ports.capabilities(name))
                with mock.patch.object(runtime_ports, "_feature_settings", lambda: (False, False)):   # no provider set
                    self.assertEqual([f for f, ok, _m in runtime_ports.feature_table(name) if ok], [])

    def test_with_a_provider_the_librarian_runs_on_any_runtime(self):
        """With llm.providers set, the librarian falls back to its -edits points where no agent can run (here: none, and a
        throwaway-only runtime), so its row is on; consolidate, with no fallback, stays off."""
        import hubconf
        conf = {"llm": {"providers": {"x": {}}, "use": {"standard": "x"}}}   # providers serve the points only with use
        with mock.patch.object(hubconf, "get", lambda k, d=None: conf.get(k, d)):
            for name in ("none", "command"):
                with self.subTest(name):
                    rows = runtime_ports.feature_table(name)
                    self.assertTrue(rows[0][1], rows[0])
                    self.assertFalse(rows[1][1], rows[1])

    def test_claude_has_every_row(self):
        self.assertTrue(all(ok for _f, ok, _m in runtime_ports.feature_table("claude")))


class UserTrustDeclared(unittest.TestCase):
    def test_an_adapter_with_user_hooks_says_whether_the_tool_trusts_them(self):
        """runtime_ports.user_hooks_behind: an adapter with user_refresh declares user_untrusted too (None for a tool
        with no trust step), never left implicit."""
        import runtime_ports
        for name in runtime_ports.RUNTIMES:
            mod = runtime_ports._module(name)
            if callable(getattr(mod, "user_refresh", None)):
                self.assertTrue(callable(getattr(mod, "user_untrusted", None)), name)

    def test_an_adapter_that_doesnt_say_is_said_never_taken_as_trusted(self):
        import types
        import runtime_ports
        bare = types.SimpleNamespace(user_refresh=lambda apply: [])
        with mock.patch.object(runtime_ports, "_module", return_value=bare):
            got = runtime_ports.user_hooks_behind(["x"])
        self.assertEqual(len(got), 1, got)
        self.assertIn("user_untrusted", got[0])
        self.assertNotIn("AttributeError", got[0])


if __name__ == "__main__":
    unittest.main()
