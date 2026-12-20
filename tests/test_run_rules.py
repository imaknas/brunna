"""A confined run's rules, read once for every runtime (docs/design/run-rule-tools.md): bin/run_rules.py.

    bin/py -m unittest tests.test_run_rules
"""
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
import hubconf  # noqa: E402
import run_files as rf  # noqa: E402
import run_rules as rr  # noqa: E402
import runtime_claude  # noqa: E402
import runtime_codex  # noqa: E402

# rule → (what it lets through, what it doesn't); None: it can't be kept whole, so it refuses the run
WRITES = {
    "Edit(./docs/**)": (["docs/a.md", "docs/a/b.md"], ["docs", "src/docs/a.md", "Docs/a.md", "x"]),
    "Write(docs/*.md)": (["docs/a.md"], ["docs/a/b.md", "docs/a.txt"]),
    "Edit(notes.md)": (["notes.md"], ["sub/notes.md", "notes.mdx"]),
    "Edit(*.md)": (["a.md"], ["sub/a.md"]),
    "Edit(**/*.md)": (["a.md", "sub/x/a.md"], ["a.txt"]),
    "Edit(out/)": (["out/a", "out/b/c"], ["out"]),
    "Edit": (["a", "b/c"], []),
    "Write(a?.txt)": (["ab.txt"], ["a.txt", "a/.txt"]),
    "Edit(docs/[ab].md)": None, "Edit({a,b}.md)": None, "Edit(!x)": None, "Edit()": None, "Edit(a\tb)": None, "Edit(a\\*b)": None, "Edit(" + "a" * 600 + ")": None,
}
COMMANDS = {
    "Bash(git log *)": (["git log", "git log -5", "git log --output=x"], ["git logs", "git", "git status", "/usr/bin/git log"]),
    "Bash(git log:*)": (["git log", "git log -5"], ["git logs"]),
    "Bash(git log)": (["git log"], ["git log -5"]),
    "Bash(.venv/bin/python tools/x.py)": ([".venv/bin/python tools/x.py"], [".venv/bin/python tools/x.py --all", "python tools/x.py"]),
    "Bash(npm run test*)": (["npm run test", "npm run test:unit", "npm run test -- -k"], ["npm run lint", "npm run"]),
    "Bash(./tools/*)": (["./tools/a", "./tools/a/b x", "./tools/..a"], ["./tools/../x", "./tools/a/../../x", "./other"]),
    "Bash(*)": (["anything at all"], []),
    "Bash": (["anything"], []),
    "Bash(git * log)": None, "Bash(a; b)": None, "Bash(a | b)": None, "Bash(a > b)": None, "Bash(echo $HOME)": None, "Bash(a && b *)": None,
    "Bash(echo `x`)": None, "Bash(echo 'x)": None, "Bash()": None, 'Bash(echo "x"*)': None, "Bash(a\nb)": None, "Bash(~/x)": None,
}


class Held(unittest.TestCase):
    def test_writes(self):
        for rule, want in WRITES.items():
            got = rr.held([rule])
            with self.subTest(rule):
                if want is None:
                    self.assertEqual((got.writes, len(got.problems)), ([], 1))
                    continue
                self.assertEqual(got.problems, [])
                fits = [p for p in (*want[0], *want[1]) if rf.glob_regex(got.writes[0], anywhere=False).fullmatch(p)]
                self.assertEqual(fits, want[0])

    def test_commands(self):
        for rule, want in COMMANDS.items():
            got = rr.held([rule])
            with self.subTest(rule):
                if want is None:
                    self.assertEqual((got.commands, len(got.problems)), ([], 1))
                    continue
                self.assertEqual(got.problems, [])
                self.assertEqual([c for c in (*want[0], *want[1]) if rr.admits(got.commands, c.split())], want[0])

    def test_one_word_is_one_word(self):
        """what a shell would split or read stays one word of the command"""
        got = rr.held(["Bash(git log *)"]).commands
        self.assertFalse(rr.admits(got, ["git log", "-5"]))
        self.assertTrue(rr.admits(got, ["git", "log", "; rm -rf x"]), "a word git is given, no shell's")
        self.assertFalse(rr.admits(got, []))

    def test_reading_narrows_nothing_and_the_rest_refuses(self):
        self.assertEqual(rr.held(["Read(./tools/**)", "Grep", "Glob(x)", "ToolSearch", "TodoWrite"]), rr.Held([], [], []))
        for rule in ("PushNotification", "mcp__db__q(x)", "Task", "not a rule", 3):
            with self.subTest(rule):
                self.assertEqual(len(rr.held([rule]).problems), 1)

    def test_the_webs_and_other_servers_rules_are_the_adapters(self):
        got = rr.held(["WebSearch", "WebFetch(domain:x.org)", "mcp__db__q", "WebSearch"])
        self.assertEqual((got.problems, got.web, got.tools), ([], ("WebSearch", "WebFetch(domain:x.org)"), ("mcp__db__q",)))

    def test_a_jobs_own_folder_by_its_full_path(self):
        with tempfile.TemporaryDirectory() as t:
            state = pathlib.Path(os.path.realpath(t))
            job = state / "agent-jobs" / "p-x"
            job.mkdir(parents=True)
            with mock.patch.object(hubconf, "STATE", state):
                self.assertEqual(rr.held([f"Edit(/{job}/out/**)", f"Write(/{job}/a.json)"], job).writes, ["out/**", "a.json"])
                self.assertEqual(len(rr.held([f"Edit(/{state}/agent-jobs/p-y/**)"], job).problems), 1)


class Both(unittest.TestCase):
    """What no confined run may have is refused alike on each runtime."""
    BAD = [("Edit(~/x/**)", {}), ("Read(//etc/**)", {}), ("Edit(../x)", {}), ("Edit(.git/config)", {}), ("Edit(./.GIT/x)", {}),
           ("Edit(.hub-run/x)", {}), ("Bash(brunna send *)", {}), ("mcp__brunna-run__send", {}), ("mcp__x__y", {"servers": False}),
           ("Bash(git log *)", {"sandboxed": True}), ("Bash(git log *)", {"untrusted": True}), ("WebSearch", {"untrusted": True}),
           ("WebFetch(domain:x.org)", {"sandboxed": True}), ("Task", {"untrusted": True})]
    GOOD = ["Read(./tools/**)", "Edit(./out/**)", "Bash(git log *)", "Write(a.json)"]

    def test_alike(self):
        for rt in (runtime_claude, runtime_codex):
            for rule, how in self.BAD:
                with self.subTest(rule, runtime=rt.NAME, **how):
                    self.assertTrue(rt.rules_problems([rule], **{"sandboxed": False, "untrusted": False, "network": [], **how}))
            self.assertEqual(rt.rules_problems(self.GOOD, sandboxed=False, untrusted=False, network=[]), [])

    def test_codex_refuses_what_the_server_cant_keep_and_claude_codes_stays(self):
        for rule in ("WebSearch", "Edit(docs/[ab].md)", "Bash(git * log)", "mcp__db__q"):
            with self.subTest(rule):
                self.assertEqual(runtime_claude.rules_problems([rule], sandboxed=False, untrusted=False, network=[]), [])
                self.assertEqual(len(runtime_codex.rules_problems([rule], sandboxed=False, untrusted=False, network=[])), 1)

    def test_codexs_web_tool_is_both_rules_or_none(self):
        def bad(*rules, **how):
            return len(runtime_codex.rules_problems(list(rules), **{"sandboxed": False, "untrusted": False, "network": ["x.org"], **how}))
        self.assertEqual(bad("WebSearch", "WebFetch", "Edit(./out/**)"), 0)
        for rules in (["WebSearch"], ["WebFetch"], ["WebFetch(domain:x.org)"], ["WebSearch", "WebFetch(domain:x.org)"],
                      ["WebSearch", "WebFetch", "WebFetch(domain:x.org)"], ["WebSearch(x)", "WebFetch"]):
            with self.subTest(rules):
                self.assertEqual(bad(*rules), 1)
        for how in ({"sandboxed": True}, {"untrusted": True}):
            self.assertGreater(bad("WebSearch", "WebFetch", **how), 0)
            self.assertGreater(bad("WebFetch(domain:x.org)", **how), 0, "its domain rule can't be held by that tool")

    def test_a_services_tools_only_for_the_job_that_holds_its_credential(self):
        def bad(rule, servers):
            return len(runtime_codex.rules_problems([rule], sandboxed=False, untrusted=False, network=[], servers=servers))
        self.assertEqual([bad("mcp__db__q", s) for s in (("db",), True, False, ("d",), ("db-2",))], [0, 1, 1, 1, 1])
        self.assertEqual(bad("mcp__brunna-run__send", ("brunna",)), 1)
        both = ["mcp__a--b__c", "mcp__a__b__c"]
        for rules, want in ((both, 1), (["mcp__a--b__c", "mcp__a__d"], 0)):
            self.assertEqual(len(runtime_codex.rules_problems(rules, sandboxed=False, untrusted=False, network=[], servers=("a--b", "a"))), want)


if __name__ == "__main__":
    unittest.main()
