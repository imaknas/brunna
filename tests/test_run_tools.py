"""What a confined run reads through the platform's run server (docs/design/run-rule-tools.md): bin/run_files.py, which keeps the
rules, and bin/run_tools.py, which decides them outside the sandbox and starts it as the project.

    bin/py -m unittest tests.test_run_tools
"""
import json
import os
import pathlib
import subprocess
import sys
import unicodedata
import unittest
from unittest import mock

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
BIN = ROOT / "bin"
sys.path.insert(0, str(BIN))
sys.path.insert(0, str(ROOT / "tests"))
import hubconf  # noqa: E402
import isolation  # noqa: E402
import policy  # noqa: E402
import registry  # noqa: E402
import run_files as rf  # noqa: E402
import run_tools  # noqa: E402
from test_confined_mail_server import Base  # noqa: E402
from test_confined_secrets import Scratch  # noqa: E402


class Names(unittest.TestCase):
    """Refused: one table, whoever asks."""

    def test_the_table(self):
        r = rf.Refused("/w/p.env", ["/w/p.env/conf/key", "/w/p.env/nested"], [".git", ".env*", "*.env", "deep/key.txt"])
        for path, want in {
                "README.md": False, "conf/key": True, "conf/key/in": True, "conf/keys": False, "CONF/Key": True, "nested/a/b": True,
                ".git": True, ".git/config": True, "sub/.git/HEAD": True, ".GIT/config": True, ".gitignore": False, "src/.Env.local": True,
                "x.ENV": True, ".g\u200cit/config": True, "deep/key.txt": True, "copy/of/deep/key.txt": True, "key.txt": False,
                "deep/KEY.txt": True}.items():
            with self.subTest(path):
                self.assertEqual(r.hit(rf.components(path)), want)

    def test_the_long_s_is_an_s(self):
        self.assertTrue(rf.Refused("/w", [], ["secrets"]).hit(("ſecrets",)))

    def test_a_copy_whose_path_begins_in_the_run_s_own_folder(self):
        self.assertTrue(rf.Refused("/w/tree/conf", [], ["conf/key.txt"]).hit(("key.txt",)))

    def test_patterns(self):
        for pattern, path, want in (("*.py", "a/b/c.py", True), ("*.py", "c.pyc", False), ("docs/*.md", "docs/a.md", True),
                                    ("docs/*.md", "docs/a/b.md", False), ("docs/**/*.md", "docs/b.md", True),
                                    ("docs/**/*.md", "docs/a/c/b.md", True), ("docs/**", "docs/a/c", True), ("a?b", "a/b", False),
                                    ("**/*.{ts,tsx}", "x/y.tsx", True), ("{a", "{a", True), ("a.c", "abc", False),
                                    ("***.py", "x.py", True)):
            with self.subTest(pattern=pattern, path=path):
                self.assertEqual(bool(rf.glob_regex(pattern).fullmatch(path)), want)
        for bad in ("", "../x", "/etc/*", None, "."):
            with self.subTest(bad), self.assertRaises(rf.No):
                rf.glob_regex(bad)


class Reading(Scratch):
    def setUp(self):
        super().setUp()
        for path, text in {"README.md": "one\ntwo\nthree\n", "src/a.py": "import os\nx = 'needle'\n", "src/b.txt": "a needle too\n",
                           ".git/config": "needle\n", "sub/.git/config": "needle\n", "conf/key.txt": "needle\n", ".env": "needle\n",
                           "node_modules/m/a.py": "needle\n", "tree/.git": "gitdir: x\n", "tree/a.py": "needle\n",
                           ".agent-memory/.git": "gitdir: needle\n", ".agent-memory/STATE.md": "# needle\n"}.items():
            f = self.ws / path
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(text)
        (self.ws / "bin.dat").write_bytes(b"a\0needle")
        (self.ws / "back").symlink_to(self.ws / "README.md")
        (self.ws / "out").symlink_to(self.tmp)
        os.mkfifo(self.ws / "pipe")
        self.refused = rf.Refused(str(self.ws), [str(self.ws / "conf/key.txt")], [".git", ".env*"])

    def ask(self, op, **args):
        return rf.answer({"op": op, "args": args, "folder": str(self.ws),
                          "refused": {"paths": [str(self.ws / "conf/key.txt")], "names": [".git", ".env*"]}})

    def test_read(self):
        self.assertEqual(self.ask("read_file", path="README.md"), {"text": "one\ntwo\nthree\n"})
        self.assertEqual(self.ask("read_file", path="./src//a.py")["text"][:9], "import os")
        self.assertEqual(self.ask("read_file", path="README.md", offset=2, limit=1),
                         {"text": "two\n", "cut": "lines", "from": 2, "to": 2, "of": 3})

    def test_what_is_not_read(self):
        for path, why in {"/etc/hosts": "outside", "~/x": "outside", "src/../../x": "outside", "a\0b": "path", ".git/config": "refused",
                          ".git": "refused", "conf/key.txt": "refused", ".env": "refused", "tree/.git": "refused", "src": "folder",
                          "": "folder", "nope": "missing", "back": "link", "out/x": "not-folder", "README.md/x": "not-folder",
                          "pipe": "not-file", "bin.dat": "binary", "missing/.env": "missing"}.items():
            with self.subTest(path):
                self.assertEqual(self.ask("read_file", path=path).get("why"), why)
        self.assertEqual(self.ask("read_file", path=None)["why"], "path")
        self.assertEqual(self.ask("read_file", path="README.md", offset=0)["why"], "number")

    def test_only_the_name_the_folder_lists(self):
        """A volume that ignores case opens readme.md as README.md: here it is no file, whatever the volume."""
        self.assertEqual(self.ask("read_file", path="readme.md")["why"], "missing")
        f = self.ws / unicodedata.normalize("NFC", "é.md")
        f.write_text("x")
        self.assertEqual(self.ask("read_file", path=unicodedata.normalize("NFD", "é.md")), {"text": "x"})

    def test_a_long_file_in_parts(self):
        (self.ws / "long").write_text("".join(f"{i:09d}\n" for i in range(1, 10001)))
        got = self.ask("read_file", path="long")
        self.assertEqual((got["from"], got["to"], got["of"]), (1, rf.OUT_MAX // 10, 10000))
        self.assertEqual(self.ask("read_file", path="long", offset=got["to"] + 1)["text"][:9], f"{got['to'] + 1:09d}")
        (self.ws / "line").write_text("x" * (rf.OUT_MAX + 5))
        self.assertEqual(self.ask("read_file", path="line")["cut"], "line")
        with mock.patch.object(rf, "FILE_MAX", 10):
            self.assertEqual(self.ask("read_file", path="long")["why"], "too-large")

    def test_find(self):
        self.assertEqual(self.ask("find_files", pattern="*.py")["text"].split("\n"), ["src/a.py"])
        self.assertEqual(self.ask("find_files", pattern="*.py", path="tree")["text"], "tree/a.py", "named, so looked in")
        every = self.ask("find_files", pattern="**")["text"].split("\n")
        self.assertIn(".agent-memory/STATE.md", every)
        self.assertFalse([p for p in every if ".git" in p or ".env" in p or "key.txt" in p or p in ("back", "out")], every)
        self.assertEqual(self.ask("find_files", pattern="*", path=".git")["why"], "refused")
        with mock.patch.object(rf, "FOUND_MAX", 2):
            got = self.ask("find_files", pattern="**")
            self.assertEqual((got["cut"], len(got["text"].split("\n"))), ("found", 2))
        with mock.patch.object(rf, "ENTRIES_MAX", 3):
            self.assertEqual(self.ask("find_files", pattern="**")["cut"], "entries")

    def test_search(self):
        self.assertEqual(sorted(self.ask("search_files", pattern="needle")["text"].split("\n")),
                         [".agent-memory/STATE.md:1:# needle", "src/a.py:2:x = 'needle'", "src/b.txt:1:a needle too"])
        self.assertEqual(self.ask("search_files", pattern="needle", files="*.txt")["text"], "src/b.txt:1:a needle too")
        self.assertEqual(self.ask("search_files", pattern="needle", path="src/a.py")["text"], "src/a.py:2:x = 'needle'")
        self.assertEqual(self.ask("search_files", pattern="needle", path="conf/key.txt")["why"], "refused")
        self.assertEqual(self.ask("search_files", pattern="(")["why"], "regex")
        self.assertEqual(self.ask("search_files", pattern="absent"), {"text": ""})

    def test_a_file_of_more_than_one_name(self):
        os.link(self.ws / ".env", self.ws / "plain.txt")
        self.assertEqual(self.ask("read_file", path="plain.txt")["why"], "names")
        self.assertNotIn("plain.txt", self.ask("search_files", pattern=".")["text"])

    def test_a_listing_is_held_to_an_answers_size(self):
        with mock.patch.object(rf, "OUT_MAX", 12):
            got = self.ask("find_files", pattern="**")
        self.assertEqual(got["cut"], "found")
        self.assertLessEqual(len(got["text"]), 12)

    def test_repeated_crossings_are_one(self):
        self.assertIsNone(rf.glob_regex("**/" * 150 + "x").fullmatch("a/" * 200 + "b"))

    def test_a_pattern_that_never_ends_is_stopped(self):
        (self.ws / "src" / "evil").write_text("a" * 60 + "b\n")
        req = {"op": "search_files", "args": {"pattern": "(a|a)*$"}, "folder": str(self.ws), "refused": {"paths": [], "names": []},
               "limit_s": 1}
        r = subprocess.run([sys.executable, "-I", str(BIN / "run_files.py")], input=json.dumps(req), text=True, capture_output=True,
                           timeout=30)
        self.assertEqual(r.returncode, -14)


class Writing(Scratch):
    def setUp(self):
        super().setUp()
        for path, text in {"out/a.txt": "one two two\n", "src/b.py": "x\n", "out/.git/config": "x\n", "out/.claude/settings.json": "{}",
                           "out/sub/CLAUDE.md": "x\n", ".agent-memory/memory/d.md": "x\n", ".agent-memory/STATE.md": "x\n"}.items():
            f = self.ws / path
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(text)
        (self.ws / "out" / "link.txt").symlink_to(self.ws / "src" / "b.py")
        (self.ws / "out" / "away").symlink_to(self.tmp)
        os.link(self.ws / "src" / "b.py", self.ws / "out" / "twice.txt")
        self.patterns, self.untrusted = ["out/**"], False

    def ask(self, op, **args):
        return rf.answer({"op": op, "args": args, "folder": str(self.ws), "refused": {"paths": [], "names": [".git", ".env*"]},
                          "write": {"patterns": self.patterns, "paths": [str(self.ws / "out" / "kept")],
                                    "names": [".claude", *(["CLAUDE.md"] if self.untrusted else [])], "notes_only": self.untrusted}})

    def test_written(self):
        self.assertEqual(self.ask("write_file", path="out/new/deep/n.txt", content="né\n"), {"text": "", "wrote": "out/new/deep/n.txt", "new": True})
        self.assertEqual((self.ws / "out/new/deep/n.txt").read_text(), "né\n")
        (self.ws / "out" / "a.txt").chmod(0o750)
        self.assertFalse(self.ask("write_file", path="./out//a.txt", content="")["new"])
        self.assertEqual(((self.ws / "out/a.txt").read_text(), (self.ws / "out/a.txt").stat().st_mode & 0o777), ("", 0o750))
        self.assertFalse([p for p in (self.ws / "out").rglob("*hub-new*")])

    def test_edited(self):
        self.assertEqual(self.ask("edit_file", path="out/a.txt", old_text="one", new_text="1")["n"], 1)
        self.assertEqual(self.ask("edit_file", path="out/a.txt", old_text="two", new_text="2")["why"], "several")
        self.assertEqual(self.ask("edit_file", path="out/a.txt", old_text="two", new_text="2", all=True)["n"], 2)
        self.assertEqual((self.ws / "out/a.txt").read_text(), "1 2 2\n")
        for args, why in (({"old_text": "zz", "new_text": ""}, "absent"), ({"old_text": "", "new_text": "x"}, "nothing"),
                          ({"old_text": "1", "new_text": "1"}, "nothing"), ({"old_text": "1"}, "text"), ({"old_text": "1", "new_text": "\ud800"}, "text")):
            with self.subTest(args):
                self.assertEqual(self.ask("edit_file", path="out/a.txt", **args)["why"], why)
        self.assertEqual(self.ask("edit_file", path="out/none", old_text="a", new_text="b")["why"], "missing")

    REFUSED = {"src/b.py": "rule", "README.md": "rule", "out": "rule", "/etc/x": "outside", "out/../src/b.py": "outside", "": "folder",
               "out/.git/config": "refused", "out/.GIT/new": "refused", "out/x/.env": "refused", "out/.claude/settings.json": "kept",
               "out/.Claude/new": "kept", "out/kept/x": "kept", "out/link.txt": "link", "out/away/x": "not-folder", "out/twice.txt": "names",
               "out/A.txt": "spelling", "out/a.txt/x": "not-folder", "out/a\nb": "path", "OUT/new": "rule"}

    def test_never_written(self):
        before = {p: p.read_bytes() for p in self.ws.rglob("*") if p.is_file()}
        for path, why in self.REFUSED.items():
            with self.subTest(path):
                self.assertEqual(self.ask("write_file", path=path, content="PLANTED").get("why"), why)
                self.assertIn("why", self.ask("edit_file", path=path, old_text="x", new_text="PLANTED"))
        self.assertEqual({p: p.read_bytes() for p in self.ws.rglob("*") if p.is_file()}, before)

    def test_no_git_folder_under_another_name(self):
        for d in ("out/repo", "src/bare"):
            (self.ws / d).mkdir()
            (self.ws / d / "HEAD").write_text("ref: x\n")
        self.patterns = ["**"]
        for path in ("out/repo/config", "out/repo/hooks/pre-commit", "src/bare/config"):
            with self.subTest(path):
                self.assertEqual(self.ask("write_file", path=path, content="x")["why"], "kept")

    def test_a_replacement_too_large_is_never_made(self):
        (self.ws / "out" / "big").write_text("a" * 1_000_000)
        got = self.ask("edit_file", path="out/big", old_text="a", new_text="b" * 1_000_000, all=True)
        self.assertEqual((got["why"], got["size"]), ("too-large", 10 ** 12))

    def test_a_text_that_is_anyones_writes_no_instructions(self):
        self.patterns = ["**"]
        for path in ("out/sub/CLAUDE.md", ".agent-memory/STATE.md", ".agent-memory/memory", ".agent-memory/Memory/x.md", ".agent-memory/AGENT.md",
                     ".Agent-Memory/memory/x.md"):
            self.untrusted = True
            with self.subTest(path):
                self.assertIn(self.ask("write_file", path=path, content="x").get("why"), ("kept", "spelling", "not-file"))
        self.assertTrue(self.ask("write_file", path=".agent-memory/memory/new.md", content="x")["new"])
        self.untrusted = False
        self.assertIn("wrote", self.ask("write_file", path="out/sub/CLAUDE.md", content="x"))


class Starting(Scratch):
    """Commands: what a rule names, as a list of words, and nothing left when its server is gone."""

    def commands(self, *rules, limit=20, **doc):
        import run_rules
        with mock.patch.object(registry, "refresh", lambda *a, **k: {"projects": {"p": {**self.doc, **doc}}}):
            return run_tools.Commands("p", self.ws, run_rules.held([f"Bash({r})" for r in rules]).commands, False,
                                      {"PATH": os.environ["PATH"], "ONLY": "this"}, limit)

    def test_started_in_the_folder_with_its_own_environment(self):
        ok, text = self.commands("sh *").call({"command": ["sh", "-c", "pwd; env; echo err >&2"]})
        self.assertTrue(ok, text)
        self.assertIn(str(self.ws), text)
        self.assertIn("ONLY=this", text)
        self.assertNotIn("HOME=", text)
        self.assertIn("err", text)
        ok, text = self.commands("sh *").call({"command": ["sh", "-c", "echo out; exit 3"]})
        self.assertEqual((ok, "out" in text, "3" in text), (False, True, True))

    def test_words_are_no_shells(self):
        ok, text = self.commands("echo *").call({"command": ["echo", "$HOME", ";", "ls", "*", "a  b"]})
        self.assertEqual((ok, text), (True, "$HOME ; ls * a  b\n"))

    def test_not_started(self):
        c = self.commands("echo a", "agenthub-like")
        for words in (["echo", "b"], ["ls"], [], "echo a", None, ["echo", 1], ["echo", "a\0"], ["agenthub", "send"]):
            with self.subTest(words):
                self.assertFalse(c.call({"command": words})[0])
        self.assertFalse(self.commands("*").call({"command": ["brunna", "send"]})[0])
        self.assertFalse(self.commands("nope *").call({"command": ["nope"]})[0])

    def test_none_for_a_sandboxed_project_or_anyones_text(self):
        with self.assertRaises(ValueError):
            self.commands("echo *", enforce={"sandbox": True})
        with mock.patch.object(registry, "refresh", lambda *a, **k: {"projects": {"p": self.doc}}), self.assertRaises(ValueError):
            run_tools.Commands("p", self.ws, [], True, {}, 5)

    def gone(self, pid, within=10):
        import time
        end = time.monotonic() + within
        while time.monotonic() < end:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return True
            time.sleep(0.05)
        return False

    def test_its_time_and_its_group(self):
        ok, text = self.commands("sh *", limit=1).call({"command": ["sh", "-c", "sleep 100 & echo $!; wait"]})
        self.assertFalse(ok)
        self.assertIn("1", text.splitlines()[-1])
        self.assertTrue(self.gone(int(text.split()[0])))

    def test_what_it_leaves_running_ends_with_it(self):
        ok, text = self.commands("sh *").call({"command": ["sh", "-c", "sleep 100 & echo $!"]})
        self.assertTrue(ok)
        self.assertTrue(self.gone(int(text.split()[0])))

    def test_the_servers_end_is_the_commands(self):
        """The server killed outright: its runner sees the pipe close and ends the command's group."""
        pid = self.ws / "pid"
        code = (f"import sys; sys.path[:0] = {[str(BIN)]!r}\nimport run_tools, run_rules\n"
                f"c = object.__new__(run_tools.Commands); c.folder, c.env, c.limit_s, c.shown = {str(self.ws)!r}, "
                f"{{'PATH': {os.environ['PATH']!r}}}, 60, []\nc.commands = run_rules.held(['Bash(sh *)']).commands\n"
                "c.call({'command': ['sh', '-c', 'echo $$ > pid.new; mv pid.new pid; sleep 100']})")
        p = subprocess.Popen([sys.executable, "-c", code])
        self.addCleanup(lambda: (p.kill(), p.wait()))
        import time
        end = time.monotonic() + 20
        while not pid.exists() and time.monotonic() < end:
            time.sleep(0.05)
        p.kill()
        self.assertTrue(self.gone(int(pid.read_text())))

    def test_a_long_output_keeps_its_ends(self):
        ok, text = self.commands("seq *").call({"command": ["seq", "1", "50000"]})
        self.assertTrue(ok)
        self.assertEqual((text[:4], text[-6:]), ("1\n2\n", "50000\n"))
        self.assertLess(len(text), 61_000)


class Decided(Scratch):
    """run_tools.refused against what a Claude Code run of the same project is denied: the two come from the same lists, and
    neither may read what the other may not."""

    def setUp(self):
        super().setUp()
        self.other = self.ws / "vendor" / "other"
        self.other.mkdir(parents=True)
        self.docs = {"p": {**self.doc, "name": "p"}, "o": {"name": "o", "paths": {"workspace": str(self.other)}}}
        self.pol = {"other_projects": [self.other, self.tmp / "ws"], "deny_write": [], "deny_read": [self.ws / "x" / "*" / "memory"],
                    "platform_commands": [], "platform_cli": [], "write": [str(self.rt)], "network": [], "credential_files": [],
                    "credentials": [self.ws / "creds"], "workspace": self.ws}
        for patch in (mock.patch.object(policy, "policy", lambda n, d, i: self.pol),
                      mock.patch.object(registry, "refresh", lambda *a, **k: {"projects": self.docs})):
            patch.start()
            self.addCleanup(patch.stop)

    def decided(self, untrusted=True, folder=None):
        folder = folder or self.ws
        got = run_tools.refused("p", self.docs["p"], {"projects": self.docs}, folder, untrusted)
        return rf.Refused(str(folder), got["paths"], got["names"])

    def test_what_no_run_reads(self):
        for untrusted in (True, False):
            r = self.decided(untrusted)
            for path in ("secrets/token", ".env", "copy/secrets/token", ".git/config", "a/.git", ".hub-run/requests/1", "creds/a",
                         "vendor/other/README.md", "x/n/memory"):
                with self.subTest(path, untrusted=untrusted):
                    self.assertTrue(r.hit(rf.components(path)))
            self.assertFalse(r.hit(("README.md",)))
            self.assertEqual(r.hit(("certs", "a.pem")), untrusted)

    def test_a_place_configured_in_another_case(self):
        other = self.ws.parent / self.ws.name.swapcase()
        self.pol["credentials"] = [other / "Conf"]
        self.docs["o"]["paths"]["workspace"] = str(other / "vendor" / "other")
        self.pol["other_projects"] = [other / "vendor" / "other"]
        r = self.decided()
        self.assertTrue(r.hit(("conf", "key.txt")))
        self.assertTrue(r.hit(("vendor", "other", "README.md")))
        self.pol["credentials"] = [other]
        with self.assertRaises(ValueError):
            self.decided()

    def test_the_helper_imports_nothing_of_the_callers(self):
        with mock.patch.object(policy, "run_roots", lambda p: [self.ws]):
            self.assertIn("-I", run_tools.Files("p", self.ws, True).argv())

    def test_the_servers_end_is_the_calls(self):
        import time
        (self.ws / "evil").write_text("a" * 60 + "b\n")
        began = time.monotonic()

        def check():
            if time.monotonic() - began > 1:
                raise SystemExit(0)
        with mock.patch.object(policy, "run_roots", lambda p: [self.ws]), self.assertRaises(SystemExit):
            run_tools.Files("p", self.ws, True).call("search_files", {"pattern": "(a|a)*$"}, check=check)
        self.assertLess(time.monotonic() - began, 10)

    def test_everything_a_claude_code_run_is_denied(self):
        import runtime_claude
        run_dir = self.tmp / "run"
        run_dir.mkdir()
        with mock.patch.object(runtime_claude, "project_roots", lambda p: [self.ws]):
            f = runtime_claude.platform_settings("p", {"prompt_source": "untrusted"}, run_dir, None, self.ws)
        base, r, seen = runtime_claude._rule_path(self.ws), self.decided(), 0
        for rule in json.loads(f.read_text())["permissions"]["deny"]:
            if not rule.startswith(f"Read({base}/"):
                continue
            path = rule[len(f"Read({base}/"):-1].replace("/**/", "/some/").removeprefix("**/").replace("/**", "/in").replace("*", "x")
            seen += 1
            with self.subTest(rule):
                self.assertTrue(r.hit(rf.components(path)), path)
        self.assertGreater(seen, 30)

    def test_everything_a_claude_code_run_may_not_write(self):
        """Every Edit and Write deny of its settings, for a trusted and an untrusted run: no such path is written here."""
        import runtime_claude
        self.pol["deny_write"] = [self.ws / "ops", self.ws / "ops.toml"]
        (self.ws / ".agent-memory" / "memory").mkdir(parents=True)
        (self.ws / ".agent-memory" / "extra").mkdir()
        for untrusted in (True, False):
            run_dir = self.tmp / f"run{untrusted}"
            run_dir.mkdir()
            spec = {"prompt_source": "untrusted"} if untrusted else {}
            with mock.patch.object(runtime_claude, "project_roots", lambda p: [self.ws]), \
                    mock.patch.object(policy, "notes_dir", lambda p: self.ws / ".agent-memory" / "memory"), \
                    mock.patch.object(policy, "run_roots", lambda p: [self.ws]):
                f = runtime_claude.platform_settings("p", spec, run_dir, None, self.ws)
                files = run_tools.Files("p", self.ws, untrusted, writes=["**"])
            base, seen = runtime_claude._rule_path(self.ws), 0
            for rule in json.loads(f.read_text())["permissions"]["deny"]:
                tool, _, path = rule.partition("(")
                if tool not in ("Edit", "Write") or not path.startswith(f"{base}/"):
                    continue
                path = path[len(base) + 1:-1].replace("/**/", "/some/").removeprefix("**/").replace("/**", "/in").replace("*", "x")
                seen += 1
                got = rf.answer({"op": "write_file", "args": {"path": path, "content": "x"}, "folder": str(self.ws),
                                 "refused": files.refused, "write": files.write})
                with self.subTest(rule, untrusted=untrusted):
                    self.assertIn(got.get("why"), ("refused", "kept"), path)
            self.assertGreater(seen, 10)

    def test_a_jobs_own_folder_keeps_the_platforms_files(self):
        state = self.tmp / "state"
        job = state / "agent-jobs" / "p-j"
        job.mkdir(parents=True)
        self.docs["p"]["jobs"] = [{"name": "j", "kind": "agent"}]
        with mock.patch.object(hubconf, "STATE", state), mock.patch.object(policy, "run_roots", lambda p: [self.ws]):
            files = run_tools.Files("p", job, True, writes=["**"])
            with self.assertRaises(ValueError):
                run_tools.Files("p", state / "agent-jobs", True)

        def why(path):
            return rf.answer({"op": "write_file", "args": {"path": path, "content": "x"}, "folder": str(job), "refused": files.refused,
                              "write": files.write}).get("why")
        for path in ("status.json", "runner.log", ".2026-12-20-2110.json", ".footer", ".parsed", "HEAD", "x/head"):
            with self.subTest(path):
                self.assertEqual(why(path), "kept")
        for path in ("seen.json", "STOP", ".seen"):
            self.assertIsNone(why(path), path)

    def test_a_folder_inside_a_place_no_run_reads(self):
        (self.ws / "creds" / "in").mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "creds"):
            self.decided(folder=self.ws / "creds" / "in")

    def test_a_folder_that_isnt_the_projects(self):
        with mock.patch.object(policy, "run_roots", lambda p: [self.ws]), self.assertRaises(ValueError):
            run_tools.Files("p", self.tmp, True)

    def test_a_sandboxed_project_is_read_in_its_jobs_sandbox_or_not_at_all(self):
        self.docs["p"]["enforce"] = {"sandbox": True}
        with mock.patch.object(policy, "run_roots", lambda p: [self.ws]), \
                mock.patch.object(isolation, "unmet", lambda pol: None), \
                mock.patch.object(hubconf, "get", lambda k, d=None: ["p"] if k == "service_sandbox_exempt" else d):
            with mock.patch.object(isolation, "can_sandbox", lambda: None):
                argv = run_tools.Files("p", self.ws, True).argv()
                self.assertIsNone(run_tools.problem("p"))
            self.assertTrue(any(a.endswith("sandboxed-run") for a in argv), "the services' exemption doesn't count")
            self.assertIn("--job", argv)
            with mock.patch.object(isolation, "can_sandbox", lambda: "no sandbox here"):
                self.assertIn("no sandbox here", run_tools.problem("p"))
                with self.assertRaisesRegex(ValueError, "no sandbox here"):
                    run_tools.Files("p", self.ws, True)
        self.assertIsNotNone(run_tools.problem("unknown"), "one that can't be told is not read")


class Served(Base):
    """Through the server and the helper, as a run uses them."""

    MAIL = ["inbox", "show", "thread", "send", "done", "ask_owner", "note", "rules", "who_card"]

    def setUp(self):
        super().setUp()
        self.ws["demo"].joinpath("README.md").write_text("hello\n")
        self.ws["demo"].joinpath(".env").write_text("K=1\n")

    def read(self, calls, project="demo", folder=None, env=None):
        f = self.run_file(project=project, letters=["m1"], tools=[*self.MAIL, *rf.TOOLS], folder=str(folder or self.ws[project]))
        return self.serve(f, calls, env=env)

    def test_the_tools_are_listed_and_read_only_the_project(self):
        init, tools, res = self.read([("read_file", {"path": "README.md"}), ("read_file", {"path": ".env"}),
                                      ("read_file", {"path": "../other/x"}), ("find_files", {"pattern": "*"}),
                                      ("search_files", {"pattern": "K="}), ("read_file", {"path": "\ud800x"}), ("inbox", {})])
        self.assertEqual(tools[-3:], list(rf.TOOLS))
        self.assertIn("read_file", init["instructions"])
        self.assertEqual(res[0], (False, "hello\n"))
        self.assertEqual([bad for bad, _t in res[1:3]], [True, True])
        self.assertIn("README.md", res[3][1])
        self.assertNotIn(".env", res[3][1])
        self.assertNotIn("K=1", res[4][1])
        self.assertEqual((res[5][0], len(res)), (True, 7), "a name that is no Unicode ends nothing")

    def job(self, allow, calls, point="agent-job-confined", mail=(), tools=None, **extra):
        import run_rules
        held = run_rules.held(allow)
        tools = tools if tools is not None else [*mail, *rf.TOOLS, *(rf.EDITS if held.writes else ()), *(["run_command"] if held.commands else ())]
        f = self.run_file(point=point, tools=tools, folder=str(self.ws["demo"]), allow=allow, limit_s=30, **extra)
        return self.serve(f, calls)

    def test_a_jobs_rules(self):
        init, tools, res = self.job(["Edit(./out/**)"], [("write_file", {"path": "out/a", "content": "x"}),
                                                         ("write_file", {"path": "README.md", "content": "x"}), ("run_command", {"command": ["ls"]}),
                                                         ("send", {"to": "other", "type": "info", "text": "x"})])
        self.assertEqual(tools, [*rf.TOOLS, *rf.EDITS])
        self.assertNotIn("mail", init["instructions"])
        self.assertEqual([bad for bad, _t in res], [False, True, True, True])
        self.assertIn("out/**", res[1][1])
        self.assertEqual((self.ws["demo"] / "out" / "a").read_text(), "x")
        self.assertEqual((self.ws["demo"] / "README.md").read_text(), "hello\n")
        self.assertEqual(self.rows(), [])

    def test_a_file_that_names_more_than_its_point_or_rules_give_refuses_the_run(self):
        for point in ("agent-job-event", "project-agent"):
            for extra in ("send", "note", "ask_owner"):
                with self.subTest(point, tool=extra):
                    _i, _t, res = self.job([], [("read_file", {"path": "README.md"})], point=point, tools=[*rf.TOOLS, extra])
                    self.assertTrue(res[0][0])
            _i, _t, res = self.job([], [("read_file", {"path": "README.md"})], point=point)
            self.assertFalse(res[0][0], res)
        for allow, tools in (([], [*rf.TOOLS, "write_file"]), ([], [*rf.TOOLS, "run_command"]), (["WebSearch"], rf.TOOLS)):
            with self.subTest(allow, tools=tools):
                self.assertTrue(self.job(allow, [("read_file", {"path": "README.md"})], tools=list(tools))[2][0][0])
        _i, _t, res = self.job(["Bash(ls *)"], [("read_file", {"path": "README.md"})], point="agent-job-event")
        self.assertTrue(res[0][0], "anyone's text starts no command")

    def test_a_command_is_cancelled_and_the_server_still_answers(self):
        import time
        f = self.run_file(point="agent-job-confined", tools=[*rf.TOOLS, "run_command"], folder=str(self.ws["demo"]),
                          allow=["Bash(sh *)"], limit_s=60)
        p = subprocess.Popen([sys.executable, str(BIN / "mcp_server.py"), "--run", str(f)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             env={**self.env, "SECRET_OF_THE_SHELL": "x"}, text=True, cwd=self.tmp)
        self.addCleanup(lambda: (p.kill(), p.wait(), p.stdin.close(), p.stdout.close()))

        def say(**msg):
            p.stdin.write(json.dumps({"jsonrpc": "2.0", **msg}) + "\n")
            p.stdin.flush()

        def start(mid, sh):
            say(id=mid, method="tools/call", params={"name": "run_command", "arguments": {"command": ["sh", "-c", sh]}})
        say(id=0, method="initialize", params={"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}})
        self.assertIn("run_command", json.loads(p.stdout.readline())["result"]["instructions"])
        start(1, "echo $$ > pid.new; mv pid.new pid; sleep 100")
        pid, end = self.ws["demo"] / "pid", time.monotonic() + 30
        while not pid.exists() and time.monotonic() < end:
            time.sleep(0.05)
        say(method="notifications/cancelled", params={"requestId": 1})
        start(2, "env; echo done")
        got = json.loads(p.stdout.readline())
        text = got["result"]["content"][0]["text"]
        self.assertEqual((got["id"], got["result"]["isError"]), (2, False))
        self.assertIn("CONFINED=1", text)
        self.assertIn("HUB_LLM_POINT=agent-job-confined", text)
        self.assertNotIn("SECRET_OF_THE_SHELL", text)
        for _n in range(200):
            try:
                os.kill(int(pid.read_text()), 0)
                time.sleep(0.05)
            except ProcessLookupError:
                break
        else:
            self.fail("the cancelled command still runs")

    def test_another_projects_folder_refuses_the_run(self):
        _i, _t, res = self.read([("read_file", {"path": "README.md"}), ("inbox", {})], folder=self.ws["other"])
        self.assertEqual([bad for bad, _t in res], [True, True])

    def test_a_run_with_no_folder_has_none_of_them(self):
        f = self.run_file(letters=["m1"])
        init, tools, res = self.serve(f, [("read_file", {"path": "README.md"})])
        self.assertFalse(set(tools) & set(rf.TOOLS))
        self.assertTrue(res[0][0])
        self.assertNotIn("read_file", init["instructions"])

    @unittest.skipIf(isolation.can_sandbox(), "no sandbox on this machine")
    def test_a_sandboxed_project_through_its_sandbox(self):
        doc = yaml.safe_load((self.tmp / "config" / "projects" / "demo.yaml").read_text())
        (self.tmp / "config" / "projects" / "demo.yaml").write_text(yaml.safe_dump({**doc, "enforce": {"sandbox": True}}))
        (self.ws["demo"] / ".agent-memory" / "STATE.md").write_text("# state\n")
        _i, _t, res = self.read([("read_file", {"path": "README.md"}), ("read_file", {"path": ".agent-memory/STATE.md"}),
                                 ("search_files", {"pattern": "hell"}), ("read_file", {"path": ".env"})])
        self.assertEqual(res[:3], [(False, "hello\n"), (False, "# state\n"), (False, "README.md:1:hello")])
        self.assertTrue(res[3][0])


if __name__ == "__main__":
    unittest.main()
