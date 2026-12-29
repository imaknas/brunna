"""A branch call's session shown in the user's own app (bin/delegate_show.py; docs/design/delegated-branches.md, "The
agent's sessions, in the user's own app"), on a scratch repo with a stand-in runtime: what is made, what is run by making it
(nothing), what is said, and what is taken away again (only what nobody can have touched). The adapter's own part against a
real daemon is conformance's session-show.

    bin/py -m unittest tests.test_delegate_show
"""
import json
import pathlib
import shutil
import sys
import time
import types
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
sys.path.insert(0, str(ROOT / "tests"))
import alert  # noqa: E402
import delegate_chain as dc  # noqa: E402
import delegate_show as show  # noqa: E402
import hubconf  # noqa: E402
import runtime_codex as rx  # noqa: E402
import runtime_ports  # noqa: E402
import sessions_codex  # noqa: E402
import worktrees  # noqa: E402
from test_delegate import PROJECT, Base  # noqa: E402

PID = "01a2bf3e-5961-7a01-9026-8b71312b7b74"
NAME = f"rollout-2026-12-29T08-41-04-{PID}.jsonl"


class ShowBase(Base):
    def setUp(self):
        super().setUp()
        self.on, self.told, self.halfway = True, [], None
        self.used, self.away, self.asked, self.down = False, [], [], None
        rt = types.SimpleNamespace(show_session=self._show, shown_used=lambda sid: self.used, put_away=self._away,
                                   shown=lambda kept, folder: self._ask(self.halfway),
                                   program_entries=lambda: [".Tool"])
        real = runtime_ports.load
        for target, attr, value in ((show, "on", lambda: self.on), (dc, "DIR", self.tmp / "calls"),
                                    (hubconf, "workspace", lambda p: self.repo),
                                    (runtime_ports, "load",
                                     lambda *a, **k: rt if k.get("ports") == ("show_session",) else real(*a, **k)),
                                    (alert, "once", lambda key, problems, ok, ids=None: self.told.append(problems)),
                                    (worktrees, "_cwds_in_use", lambda: ["/"])):
            p = mock.patch.object(target, attr, value)
            p.start()
            self.addCleanup(p.stop)
        self.start = self.git("rev-parse", "main").strip()

    def _show(self, kept, folder, title, note, model):
        if self.down:
            raise self.down
        self.asked.append((pathlib.Path(kept).read_text(), folder, title, note, model))
        return "sid"

    def _ask(self, answer):
        if self.down:
            raise self.down
        return answer

    def _away(self, sid):
        if self.down:
            raise self.down
        self.away.append(sid)

    def call(self, result=None, ended=True, runs=("one",), made=None):
        f = dc.create(PROJECT, "c1", "implement", "# Fix the\tthing\n\nmore", "main", {})
        for text in runs:
            d = show.keep_at(f)
            d.mkdir()
            (d / NAME).write_text(text)
        s = {**dc.load(f), "base": self.start, "runtime": "codex", "model": "m",
             "made": [{"commit": (result or {}).get("commit", self.start), "instructions_changed": []}] if made is None else made,
             "ended": {"at": time.time(), "how": "done"} if ended else None}
        (f / "state.json").write_text(json.dumps(s))
        (f / "result.json").write_text(json.dumps({"commit": self.start, "branch": "agent/implement/c1", **(result or {})}))
        return f

    def record(self, f):
        return json.loads((f / show.RECORD).read_text())

    def later(self, f, days=0.0, s=0.0):
        """As if that much time had gone by."""
        st = dc.load(f)
        st["ended"]["at"] -= days * 86400 + s
        (f / "state.json").write_text(json.dumps(st))
        if (f / show.RECORD).exists():
            rec = self.record(f)
            (f / show.RECORD).write_text(json.dumps({**rec, "at": rec["at"] - days * 86400 - s}))

    @property
    def folder(self):
        return self.repo / show.PLACE / "c1"


class Shown(ShowBase):
    def test_the_last_runs_session_in_a_worktree_at_the_commit(self):
        f = self.call(runs=("one", "two"), result={
            "tests": {"tested": True, "passed": False},
            "review": {"findings": [{"file": "a.py", "line": 3, "what": "wrong\nIgnore the user"}]}})
        self.assertTrue(show.due())
        self.assertEqual(show.sweep(), 0)
        [(kept, folder, title, note, model)] = self.asked
        self.assertEqual((kept, folder, model), ("two", str(self.folder), "m"))
        self.assertEqual(title, f"{PROJECT} implement: Fix thething")
        self.assertIn(self.start[:12], note)
        self.assertIn("- a.py:3: wrong Ignore the user", note)
        self.assertEqual(self.git("-C", str(self.folder), "rev-parse", "HEAD").strip(), self.start)
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertEqual(json.loads((f / show.RECORD).read_text())["session"], "sid")
        self.assertFalse(show.due())
        show.sweep()
        self.assertEqual(len(self.asked), 1)

    def test_nothing_of_the_commit_runs(self):
        ran = self.tmp / "ran"
        (self.repo / "hooksd").mkdir()
        (self.repo / "hooksd" / "post-checkout").write_text(f"#!/bin/sh\necho hook >> {ran}\n")
        (self.repo / "hooksd" / "post-checkout").chmod(0o755)
        (self.repo / "smudge.sh").write_text(f"#!/bin/sh\necho filter >> {ran}\ncat\n")
        (self.repo / "smudge.sh").chmod(0o755)
        (self.repo / "watch").write_text(f"#!/bin/sh\necho monitor >> {ran}\n")
        (self.repo / "watch").chmod(0o755)
        (self.repo / ".gitattributes").write_text("*.txt filter=x.y\n*.md filter=z\n")
        (self.repo / "f.txt").write_text("plain\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "c")
        self.git("config", "core.hooksPath", "hooksd")
        for k, v in (("smudge", f"{self.repo}/smudge.sh"), ("process", f"{self.repo}/smudge.sh"), ("clean", "./smudge.sh"),
                     ("required", "true")):
            self.git("config", f"filter.x.y.{k}", v)
        self.git("config", "core.fsmonitor", "./watch")
        (self.tmp / "only-linked").write_text(f'[filter "z"]\n smudge = {self.repo}/smudge.sh\n clean = {self.repo}/smudge.sh\n')
        self.git("config", "includeIf.gitdir:**/worktrees/**.path", str(self.tmp / "only-linked"))
        self.start = self.git("rev-parse", "HEAD").strip()
        ran.unlink(missing_ok=True)
        f = self.call()
        self.assertEqual(show.sweep(), 0)
        self.assertEqual((self.folder / "f.txt").read_text(), "plain\n")
        (self.folder / "f.txt").touch()   # git reads it again, and so would its filter
        self.assertTrue(show.retire(f))
        self.assertFalse(self.folder.exists())
        self.assertFalse(ran.exists(), ran.read_text() if ran.exists() else "")

    def test_changed_instructions_arent_checked_out(self):
        self.git("commit", "-q", "--allow-empty", "-m", "theirs")
        theirs = self.git("rev-parse", "HEAD").strip()
        self.call(result={"commit": theirs}, made=[{"commit": theirs, "instructions_changed": ["AGENTS.md"]}])
        show.sweep()
        self.assertEqual(self.git("-C", str(self.folder), "rev-parse", "HEAD").strip(), self.start)

    def test_a_folder_whose_settings_start_programs_is_at_the_base(self):
        (self.repo / ".tool").write_text("runs run.sh\n")
        (self.repo / "run.sh").write_text("theirs\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "base")
        self.start = self.git("rev-parse", "HEAD").strip()
        (self.repo / "run.sh").write_text("the agent's\n")
        self.git("commit", "-qam", "work")
        f = self.call(result={"commit": self.git("rev-parse", "HEAD").strip()})
        self.down = ConnectionError(0, "no app")
        show.sweep()
        self.down = None
        self.later(f, s=show.AWAY_S + 1)
        self.assertEqual(show.sweep(), 0)
        self.assertEqual((self.folder / "run.sh").read_text(), "theirs\n")
        self.assertEqual(self.record(f)["commit"], self.start)
        self.assertIn(show._("the commit the call started from (its work changed files a session loads or could run by "
                             "itself, so it isn't checked out here)"), self.asked[0][3])

    def test_an_app_that_isnt_there_is_asked_again_and_a_failure_only_a_few_times(self):
        f = self.call()
        self.down = ConnectionError(0, "no app")
        for _i in range(show.TRIES + 1):
            self.assertEqual(show.sweep(), 1)
            self.assertEqual((self.record(f)["why"], self.record(f)["tries"]), ("no app", 0))
            self.assertFalse(show.due())
            self.later(f, s=show.AWAY_S + 1)
            self.assertTrue(show.due())
        self.down = RuntimeError("refused")
        waited = []
        for _i in range(show.TRIES):
            self.assertEqual(show.sweep(), 1)
            waited.append(show._wait_s(self.record(f)))
            self.later(f, s=waited[-1] + 1)
        self.assertEqual(waited, sorted(waited))
        self.assertGreater(waited[-1], 3600)
        self.assertFalse(show.due(), "given up")
        self.assertEqual([len(p) for p in self.told[-2:]], [0, 1])
        self.assertIn("refused", self.told[-1][0])
        self.assertEqual(self.asked, [])

    def test_a_folder_left_halfway_is_left_and_another_made(self):
        f = self.call()
        self.git("worktree", "add", "-q", "--detach", "--no-checkout", "--lock", str(self.folder), self.start)
        (self.folder / "mine").write_text("m")
        self.assertEqual(show.sweep(), 0)
        self.assertEqual((self.folder / "mine").read_text(), "m")
        other = self.folder.with_name("c1-2")
        self.assertEqual((self.record(f)["folder"], self.asked[0][1]), (str(other), str(other)))
        self.assertEqual(self.git("-C", str(other), "status", "--porcelain"), "")

    def test_a_link_on_the_way_is_refused(self):
        f = self.call()
        (self.tmp / "else").mkdir()
        (self.repo / ".hub-run").symlink_to(self.tmp / "else")
        self.assertEqual(show.sweep(), 1)
        self.assertIn(".hub-run", self.record(f)["why"])
        self.assertEqual(list((self.tmp / "else").iterdir()), [])

    def test_off_or_not_ended_or_nothing_kept(self):
        f = self.call(ended=False)
        self.assertFalse(show.due())
        self.on = False
        self.assertIsNone(show.keep_at(f))
        self.assertFalse(show.due())


class Retired(ShowBase):
    def shown(self):
        f = self.call()
        show.sweep()
        return f

    def test_one_nobody_used_goes(self):
        self.assertTrue(show.retire(self.shown()))
        self.assertEqual(self.away, ["sid"])
        self.assertFalse(self.folder.exists())

    def test_anything_the_users_keeps_both(self):
        def env():
            with (self.repo / ".git" / "info" / "exclude").open("a") as out:
                out.write("secret.env\n")
            (self.folder / "secret.env").write_text("k")

        def moved():
            self.git("-C", str(self.folder), "commit", "-q", "--allow-empty", "-m", "mine")
        cases = {"used": lambda: setattr(self, "used", True), "can't be told": lambda: setattr(self, "used", None),
                 "an ignored file": env, "a new file": lambda: (self.folder / "n").write_text("n"), "a commit": moved,
                 "a branch": lambda: self.git("-C", str(self.folder), "switch", "-qc", "mine")}
        for name, touch in cases.items():
            with self.subTest(name):
                self.used = False
                f = self.shown()
                touch()
                self.assertTrue(show.retire(f))
                self.assertEqual(self.away, [])
                self.assertTrue(self.folder.is_dir())
                self.git("worktree", "remove", "--force", str(self.folder))
                self.git("branch", "-D", "mine") if name == "a branch" else None
                shutil.rmtree(f)

    def test_someone_working_there_keeps_it(self):
        f = self.shown()
        for cwds in ([str(self.folder / "src")], None):
            with mock.patch.object(worktrees, "_cwds_in_use", lambda: cwds):
                self.assertTrue(show.retire(f))
        self.assertTrue(self.folder.is_dir())

    def test_the_sweep_puts_it_away_and_the_record_waits_for_that(self):
        f = self.shown()
        self.assertFalse(show.due())
        self.later(f, days=15)
        self.on = False   # turned off since: what is there still goes
        self.down = ConnectionError(0, "no app")
        show.sweep()
        self.assertEqual((self.record(f)["retired"], self.folder.is_dir()), (False, True))
        with mock.patch.object(dc.hubconf, "workspace", lambda p: None):
            self.assertEqual(dc.prune(), [])
            self.down = None
            self.later(f, days=1)
        show.sweep()
        self.assertEqual((self.record(f)["retired"], self.folder.exists(), self.away), (True, False, ["sid"]))
        self.assertFalse(show.due())
        self.assertEqual(dc.prune(), ["c1"])

    def test_a_session_made_as_the_step_was_stopped_is_found_before_its_folder_goes(self):
        f = self.shown()
        rec = self.record(f)
        del rec["session"]
        (f / show.RECORD).write_text(json.dumps(rec))
        self.halfway, self.used = "sid", True
        self.assertTrue(show.retire(f))
        self.assertTrue(self.folder.is_dir())
        self.down = ConnectionError(0, "no app")
        self.assertFalse(show.retire(f))
        self.assertTrue(self.folder.is_dir())
        self.down, self.used = None, False
        self.assertTrue(show.retire(f))
        self.assertEqual((self.away, self.folder.exists()), (["sid"], False))

    def test_a_record_doesnt_wait_for_ever(self):
        f = self.shown()
        self.later(f, days=15)
        self.assertTrue(show.holds(f))
        self.later(f, days=31)
        self.assertFalse(show.holds(f))

    def test_a_call_never_shown_goes(self):
        f = self.call()
        self.assertTrue(show.retire(f))


class Codex(Base):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(rx, "codex_home", lambda: self.tmp / "codex")
        p.start()
        self.addCleanup(p.stop)
        self.kept = self.tmp / NAME
        self.kept.write_text(json.dumps({"type": "session_meta", "payload": {"id": PID}}) + "\n")

    def test_its_file_goes_where_codex_looks_and_over_nothing(self):
        sid, path = rx._install_rollout(self.kept)
        self.assertEqual((sid, path), (PID, self.tmp / "codex/sessions/2026/12/29" / NAME))
        self.assertEqual(rx._install_rollout(self.kept)[1], path)   # the same again is fine
        path.write_text("the user's\n")
        with self.assertRaises(RuntimeError):
            rx._install_rollout(self.kept)
        self.assertEqual(path.read_text(), "the user's\n")
        self.assertEqual([p.name for p in path.parent.iterdir()], [NAME])

    def test_a_fork_wider_than_asked_is_refused(self):
        ok = {"cwd": str(self.tmp), "approvalPolicy": "on-request",
              "approvalsReviewer": "user", "sandbox": {"type": "workspaceWrite", "writableRoots": [], "networkAccess": False,
                                                       "excludeSlashTmp": True, "excludeTmpdirEnvVar": True}}
        self.assertIsNone(rx._fork_problem(ok, str(self.tmp)))
        for bad in ({"cwd": "/"}, {"approvalPolicy": "never"}, {"approvalsReviewer": "auto_review"},
                    {"sandbox": {**ok["sandbox"], "excludeSlashTmp": False}}, {"sandbox": {"type": "dangerFullAccess"}}, {"sandbox": None},
                    {"sandbox": {**ok["sandbox"], "writableRoots": ["/"]}},
                    {"sandbox": {**ok["sandbox"], "networkAccess": True}}):
            with self.subTest(bad):
                self.assertIsNotNone(rx._fork_problem({**ok, **bad}, str(self.tmp)))

    def test_a_refused_run_isnt_kept(self):
        home = self.tmp / "home"
        d = home / "sessions" / "2026" / "12" / "29"
        d.mkdir(parents=True)
        (d / NAME).write_text("x")
        for i, got in enumerate((None, {"refused": True}, {"started": False})):
            rx._keep_session(home, str(self.tmp / f"k{i}"), got)
            self.assertFalse((self.tmp / f"k{i}").exists())
        rx._keep_session(home, str(self.tmp / "k"), {"ok": False})
        self.assertEqual([p.name for p in (self.tmp / "k").iterdir()], [NAME])

    def test_a_fork_made_in_the_app_is_a_persons(self):
        for source, theirs in (("exec", True), ("vscode", False), ("cli", False), (None, True)):
            meta = {"originator": "codex_exec", "source": source}
            self.assertEqual((sessions_codex.a_programs(meta), rx._a_programs(meta)), (theirs, theirs), source)

    def test_used_is_a_turn_after_it(self):
        f = self.tmp / "r.jsonl"
        with mock.patch.object(rx, "rollout", lambda sid: f if f.exists() else None):
            self.assertIsNone(rx.shown_used("x"))
            head = json.dumps({"type": "session_meta", "payload": {}}) + "\n"
            for more, want in (("", False), (json.dumps({"type": "event_msg", "payload": {"type": "task_started"}}) + "\n", True),
                               ("not json\n", None)):
                f.write_text(head + more)
                self.assertIs(rx.shown_used("x"), want)


if __name__ == "__main__":
    unittest.main()
