"""The platform's rules for a project's agents as topics (docs/design/rules-on-demand.md, step 2): the template names
each procedure with an include line and the block is assembled from the topic files (tests.test_agent_rules_golden
pins it byte for byte); `brunna rules` and the MCP server's rules tool serve a topic from the platform's templates
only; a lease gets with its instructions the topics the block no longer carries.

    bin/py -m unittest tests.test_rules_topics
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import pathlib
import re
import sys
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
import policy  # noqa: E402
import prompts  # noqa: E402
import rules  # noqa: E402

TOPIC_FILES = sorted(p.stem for p in (ROOT / prompts.TOPICS).glob("*.md"))
LEFT = re.compile(r"\{\{[^}]*\}\}")


def load(name: str, file: str):
    loader = importlib.machinery.SourceFileLoader(name, str(ROOT / "bin" / file))   # the CLI's file has no .py
    m = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(m)
    return m


class Topics(unittest.TestCase):
    def test_each_topic_says_when_to_read_it_and_the_block_leaves_that_out(self):
        self.assertTrue(TOPIC_FILES)
        about = prompts.topics()
        for name in TOPIC_FILES:
            with self.subTest(name=name):
                self.assertTrue(about[name], "the topic file's first line says when to read it")
        text, _missing = prompts.agent_rules([], lang="en")
        self.assertNotIn("<!-- about", text)
        self.assertNotIn("<!-- topic", text)

    def test_the_optional_rules_are_topics_too(self):
        for p in (ROOT / "templates" / "rules").glob("*.md"):
            self.assertIn(p.stem, prompts.topics())
            self.assertEqual(prompts.topic(p.stem, lang="en"), prompts.fill(p.read_text().strip("\n"), lang="en"))

    def test_a_topic_is_filled(self):
        for name in prompts.topics():
            with self.subTest(name=name):
                self.assertEqual(LEFT.findall(prompts.topic(name, lang="en")), [])

    def test_only_a_topics_name_reads_a_file(self):
        for name in ("../agent-instructions", "topics/tests", "", "Tests", "no-such-topic", "a b"):
            with self.subTest(name=name):
                self.assertIsNone(prompts.topic(name))

    def test_an_include_without_its_file_is_an_error_not_a_gap(self):
        files = {"templates/agent-instructions.md": "# t\n\nbefore\n<!-- topic: gone -->\nafter\n"}
        with self.assertRaises(FileNotFoundError):
            prompts.agent_rules([], read=files.get, lang="en")

    def test_an_include_is_replaced_by_its_procedure_without_the_about_line(self):
        files = {"templates/agent-instructions.md": "# t\n\nbefore\n\n<!-- topic: x -->\n\nafter\n",
                 f"{prompts.TOPICS}/x.md": "<!-- about: when -->\n## X\n\nbody\n"}
        text, _missing = prompts.agent_rules([], read=files.get, lang="en")
        self.assertEqual(text, "before\n\n## X\n\nbody\n\nafter")

    def test_an_older_template_with_no_includes_renders_as_it_did(self):
        files = {"templates/agent-instructions.md": "# t\n\nall of it\n"}
        self.assertEqual(prompts.agent_rules([], read=files.get, lang="en")[0], "all of it")

    def test_moved_topics_are_those_the_template_doesnt_include(self):
        included = set(prompts.INCLUDE.findall((ROOT / "templates" / "agent-instructions.md").read_text()))
        self.assertEqual(prompts.moved_topics(), [t for t in TOPIC_FILES if t not in included])


class Command(unittest.TestCase):
    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = rules.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_the_list_names_every_topic(self):
        code, out, _err = self.run_main()
        self.assertEqual(code, 0)
        for name in prompts.topics():
            self.assertRegex(out, rf"(?m)^  {re.escape(name)} ")

    def test_one_topic(self):
        code, out, _err = self.run_main("tests")
        self.assertEqual(code, 0)
        self.assertEqual(out, prompts.topic("tests") + "\n")

    def test_no_such_topic(self):
        code, out, err = self.run_main("../agent-instructions")
        self.assertEqual((code, out), (2, ""))
        self.assertTrue(err)
        self.assertEqual(self.run_main("a", "b")[0], 2)

    def test_a_session_may_run_it(self):
        self.assertIn("rules", policy.SESSION_SUBCOMMANDS)
        self.assertEqual(load("agenthub_rules", "agenthub").SESSION_COMMANDS["rules"], ("rules.py", None))


class Tool(unittest.TestCase):
    def setUp(self):
        self.m = load("mcp_server_rules", "mcp_server.py")

    def test_a_session_reads_a_topic_and_the_list(self):
        ok, text = self.m.call("demo", "", "rules", {"topic": "data"})
        self.assertEqual((ok, text), (True, prompts.topic("data")))
        ok, text = self.m.call("demo", "", "rules", {})
        self.assertTrue(ok)
        self.assertIn(rules.rows(), text)
        ok, _why = self.m.call("demo", "", "rules", {"topic": "../x"})
        self.assertFalse(ok)
        ok, _why = self.m.call("demo", "", "rules", {"topic": 3})
        self.assertFalse(ok)

    def test_a_mail_handler_has_it_and_a_job_doesnt(self):
        self.assertIn("rules", self.m.HANDLER_TOOLS)
        self.assertNotIn("rules", self.m.JOB_TOOLS)
        run = self.m.Run.__new__(self.m.Run)
        run.project, run.refusal, run.tools, run.workspace = "demo", None, self.m.HANDLER_TOOLS, pathlib.Path("/x")
        hb = mock.Mock(project_of=lambda p: "demo")
        with mock.patch.object(self.m, "hb", lambda: hb):
            self.assertEqual(self.m.run_call(run, "rules", {"topic": "mailbox"}), (True, prompts.topic("mailbox")))
        run.tools = self.m.JOB_TOOLS
        with mock.patch.object(self.m, "hb", lambda: hb):
            self.assertFalse(self.m.run_call(run, "rules", {})[0])


class Triggers(unittest.TestCase):
    """Each platform message that meets an agent at the moment it needs a procedure names the topic (step 3). Those
    the i18n goldens pin (merge-branch, hub-run, the mailbox's footer) are not repeated here."""

    def test_the_hint_names_only_topics_that_exist(self):
        self.assertIn("`", prompts.rules_hint("merge", "tests"))
        for bad in ((), ("no-such-topic",), ("multi-agent-review",)):   # an optional rule isn't a procedure topic
            with self.subTest(bad=bad), self.assertRaises(KeyError):
                prompts.rules_hint(*bad)

    def test_the_mailbox_notices(self):
        hb = load("hubbus_rules", "hubbus")
        self.assertIn(prompts.rules_hint("mailbox"), hb.wake_notice("demo", []))
        self.assertIn(prompts.rules_hint("mailbox"), hb.footer())
        old = [{"id": "m11300000-abcd"}]
        self.assertIn(prompts.rules_hint("mailbox"), hb.letters_notice("demo", [], old), "open letters only")
        q = {"id": "m11300000-abcd", "ts": "2026-11-30T00:00:00Z", "text": "which one?", "project": "demo"}
        with mock.patch.object(hb, "open_questions", return_value=[q]):
            self.assertTrue(hb.questions_note(None, "demo").endswith(prompts.rules_hint("owner-tasks")))

    def test_a_refused_question(self):
        import question_check
        out = question_check.explain(question_check.Verdict(False, ["Nothing says what the work is."]), ["brunna", "send"])
        self.assertTrue(out.endswith(prompts.rules_hint("owner-tasks")))

    def test_the_data_checks_letters(self):
        cd = load("check_data_rules", "check-data.py")
        for text in (cd.ask_text("demo", pathlib.Path("/x")), cd.ask_ignored_text("demo", pathlib.Path("/x"))):
            self.assertTrue(text.endswith(prompts.rules_hint("data")))


class Lease(unittest.TestCase):
    def test_a_lease_carries_the_topics_the_block_doesnt(self):
        m = load("lease_runner_rules", "lease-runner.py")
        with mock.patch.object(prompts, "moved_topics", return_value=[]):
            plain = m.preamble("zz-none", "discuss")
        with mock.patch.object(prompts, "moved_topics", return_value=["data", "services"]):
            more = m.preamble("zz-none", "discuss")
        self.assertTrue(more.startswith(plain))
        self.assertIn(prompts.topic("data"), more)
        self.assertIn(prompts.topic("services"), more)
        self.assertEqual(LEFT.findall(more), [])


if __name__ == "__main__":
    unittest.main()
