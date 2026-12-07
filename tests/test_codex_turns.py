"""runtime_codex's turn judging for switched-on projects (docs/design/git-broker.md, slice 6, 6b): the hook's alert
(turn_reach) and the rollout scan (scan_turns), against a scratch Codex home and a scratch platform state."""
import json
import os
import pathlib
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "bin"))
import git_broker  # noqa: E402
import git_marks  # noqa: E402
import policy  # noqa: E402
import runtime_codex as rx  # noqa: E402

_LANG = mock.patch.dict(os.environ, {"AGENT_HUB_LANG_UI": "en", "BRUNNA_LANG_UI": "en"})   # the assertions read English


def setUpModule():
    _LANG.start()


def tearDownModule():
    _LANG.stop()


SINCE = "2026-12-01T09:00:00+00:00"
OFFERED = {"functions.exec_command", "functions.apply_patch", "functions.exec"}
SLUGS = {"gpt-x"}


def entry(key, access):
    if key.startswith("special:"):
        return {"path": {"type": "special", "value": {"kind": key[len("special:"):]}}, "access": access}
    if any(c in key for c in "*?["):
        return {"path": {"type": "glob_pattern", "pattern": key}, "access": access}
    return {"path": {"type": "path", "path": key}, "access": access}


class Base(unittest.TestCase):
    def setUp(self):
        self.top = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.top, True)
        self.state = self.top / "state"
        self.home = self.top / "codex"
        self.day = self.home / "sessions" / "2026" / "12" / "08"
        self.day.mkdir(parents=True)
        self.ws = str(self.top / "workspace" / "p")
        os.makedirs(self.ws + "/.git")
        self.fence = {"names": list(policy.GIT_FENCE_NAMES), "files": list(policy.GIT_FENCE_FILES),
                      "platform_dir": self.ws + "/.brunna", "uv_root": None, "markers": []}
        self.pol = {"workspace": self.ws, "write": [], "git_fence": self.fence}
        self.targets = {"p": {"since": SINCE, "pol": self.pol, "gits": []}}
        self.passed = (True, OFFERED, SLUGS, "")
        self.config = []
        for p in (mock.patch.object(rx, "reach_targets", lambda state=None: self.targets),
                  mock.patch.object(rx, "_version_facts", lambda cache, cli: self.passed),
                  mock.patch.object(git_broker, "last_scan", lambda p: None),
                  mock.patch.object(git_broker, "alert_marks", lambda p, s=None: True),
                  mock.patch.object(git_broker, "fence_check_gaps", lambda p=None: []),
                  mock.patch.object(rx, "project_config_problems", lambda p: list(self.config))):
            p.start()
            self.addCleanup(p.stop)

    def fenced(self):
        es = {"special:root": "read", self.ws: "write", **rx.readable_fence(self.ws, self.fence, False)}
        return [entry(k, a) for k, a in es.items()]

    def tc(self, turn="t1", cwd=None, entries=None, model="gpt-x", kind="workspace-write"):
        return {"turn_id": turn, "cwd": cwd or self.ws, "model": model, "sandbox_policy": {"type": kind},
                "permission_profile": {"file_system": {"entries": self.fenced() if entries is None else entries}}}

    def line(self, kind, payload, ts="2026-12-02T10:00:00Z"):
        return json.dumps({"timestamp": ts, "type": kind, "payload": payload}) + "\n"

    def rollout(self, name="rollout-a.jsonl", sid="s1", cli="0.172.0", lines=(), where=None):
        f = (where or self.day) / name
        f.write_text(self.line("session_meta", {"id": sid, "cli_version": cli}) + "".join(lines))
        return f

    def scan(self, now=None):
        out = rx.scan_turns(state=self.state, now=now if now is not None else time.time(), homes=[self.home])
        self.assertEqual(out, 0)

    def marks(self, p="p"):
        return [(m["kind"], m["open"]) for m in git_marks.read(p, self.state)]


class Scan(Base):
    def test_nothing_switched_on_lists_and_opens_nothing(self):
        self.targets = {}
        with mock.patch.object(rx, "_rollouts", side_effect=AssertionError("listed")), \
                mock.patch("builtins.open", side_effect=AssertionError("opened")):
            self.assertEqual(rx.scan_turns(state=self.state, homes=[self.home]), 0)
        self.assertFalse((self.state / "git-broker" / "rollout-cursors.json").exists())

    def test_a_clean_fenced_turn_marks_nothing_and_a_wide_one_marks(self):
        self.rollout(lines=[self.line("turn_context", self.tc())])
        self.scan()
        self.assertEqual(self.marks(), [])
        self.rollout("rollout-b.jsonl", sid="s2", lines=[self.line("turn_context", self.tc(
            entries=[entry("special:root", "read"), entry(self.ws, "write")]))])
        self.scan()
        self.assertEqual(self.marks(), [("rollout", True)])

    def test_a_turn_before_the_bound_isnt_judged_and_a_moved_bound_reads_again(self):
        wide = [entry("special:root", "read"), entry(self.ws, "write")]
        self.rollout(lines=[self.line("turn_context", self.tc(entries=wide), ts="2026-12-01T08:00:00Z")])
        self.scan()
        self.assertEqual(self.marks(), [])
        self.targets["p"]["since"] = "2026-12-01T07:00:00+00:00"
        self.scan()
        self.assertEqual(self.marks(), [("rollout", True)], "the bound moved before the line: read again from the start")

    def test_a_partial_line_waits_and_truncation_reads_from_the_start(self):
        f = self.rollout()
        wide = self.line("turn_context", self.tc(entries=[entry("special:root", "read"), entry(self.ws, "write")]))
        with open(f, "a") as fh:
            fh.write(wide[:40])
        self.scan()
        self.assertEqual(self.marks(), [])
        with open(f, "a") as fh:
            fh.write(wide[40:])
        self.scan()
        self.assertEqual(self.marks(), [("rollout", True)])
        git_marks.drop("p", lambda m: True, self.state)
        f.write_text(self.line("session_meta", {"id": "s1", "cli_version": "0.172.0"}))   # shorter: a new file's start
        self.scan()
        with open(f, "a") as fh:
            fh.write(wide)
        self.scan()
        self.assertEqual(self.marks(), [("rollout", True)])

    def test_archiving_keeps_the_cursor(self):
        f = self.rollout(lines=[self.line("turn_context", self.tc())])
        self.scan()
        arch = self.home / "archived_sessions"
        arch.mkdir()
        g = arch / f.name
        os.rename(f, g)
        with open(g, "a") as fh:
            fh.write(self.line("response_item", {"type": "function_call", "name": "unknown_tool"}))
        self.scan()
        self.assertEqual(self.marks(), [("shape", True)], "the open turn was kept across the move")

    def test_a_turns_shape_across_two_ticks(self):
        f = self.rollout(lines=[self.line("turn_context", self.tc())])
        self.scan()
        with open(f, "a") as fh:
            fh.write(self.line("response_item", {"type": "function_call", "name": "exec_command"}))
        self.scan()
        self.assertEqual(self.marks(), [], "an offered tool")
        with open(f, "a") as fh:
            fh.write(self.line("response_item", {"type": "function_call", "name": "new_tool"}))
        self.scan()
        self.assertEqual(self.marks(), [("shape", True)])

    def test_a_model_the_checks_didnt_drive_and_a_pass_without_offered_mark_shape(self):
        self.rollout(lines=[self.line("turn_context", self.tc(model="remote-only"))])
        self.scan()
        self.assertEqual(self.marks(), [("shape", True)])
        git_marks.drop("p", lambda m: True, self.state)
        self.passed = (True, None, None, "")
        self.rollout("rollout-b.jsonl", sid="s2", lines=[self.line("turn_context", self.tc())])
        self.scan()
        self.assertEqual(self.marks(), [("shape", True)])

    def test_a_version_without_a_pass_marks_no_pass_only_where_the_turn_reaches(self):
        self.passed = (False, None, None, "Codex 0.1 has no binary installed with every fence check passed")
        elsewhere = str(self.top / "elsewhere")
        self.rollout(lines=[self.line("turn_context", self.tc(cwd=elsewhere, entries=[
            entry("special:root", "read"), entry(elsewhere, "write")]))])
        self.scan()
        self.assertEqual(self.marks(), [], "a turn that doesn't reach the project")
        self.rollout("rollout-b.jsonl", sid="s2", lines=[self.line("turn_context", self.tc())])
        self.scan()
        self.assertIn(("no-pass", True), self.marks())

    def test_mcp_calls(self):
        def item(server, **kw):
            return self.line("event_msg", {"type": "item_completed", "item": {"type": "McpToolCall", "server": server,
                                                                              "tool": "w", **kw}})
        refused = item("t", status="failed", error={"message": "MCP tool call requires approval, but approval policy "
                                                               "is never"})
        self.rollout(lines=[refused, item("brunna", status="completed", result={})])
        self.scan()
        self.assertEqual(self.marks(), [], "refused, or the platform's own")
        self.rollout("rollout-b.jsonl", sid="s2", lines=[item("t", status="completed", result={"content": []})])
        self.scan()
        self.assertEqual(self.marks(), [("shape", True)], "a call that ran, in any session")

    def test_an_overlong_line_marks(self):
        f = self.rollout()
        with mock.patch.object(rx, "TURN_LINE_MAX", 200):
            with open(f, "a") as fh:
                fh.write(self.line("turn_context", {**self.tc(), "pad": "x" * 400}))
            self.scan()
        self.assertEqual(self.marks(), [("rollout", True)])

    def test_the_turns_end_closes_its_marks_once_idle_at_the_end_events_time(self):
        wide = [entry("special:root", "read"), entry(self.ws, "write")]
        f = self.rollout(lines=[self.line("turn_context", self.tc(entries=wide)),
                                self.line("event_msg", {"type": "task_complete", "turn_id": "t1"},
                                          ts="2026-12-02T10:05:00Z")])
        self.scan(now=f.stat().st_mtime + 60)
        self.assertEqual(self.marks(), [("rollout", True)], "not idle yet")
        self.scan(now=f.stat().st_mtime + rx.TURN_IDLE_S + 1)
        got = git_marks.read("p", self.state)
        self.assertEqual([(m["kind"], m["open"], m["ended"]) for m in got], [("rollout", False, "2026-12-02T10:05:00Z")])

    def test_a_finished_session_read_whole_ends_closed(self):
        wide = [entry("special:root", "read"), entry(self.ws, "write")]
        f = self.rollout(lines=[self.line("turn_context", self.tc(entries=wide)),
                                self.line("event_msg", {"type": "task_complete", "turn_id": "t1"})])
        old = time.time() - rx.TURN_IDLE_S - 60
        os.utime(f, (old, old))
        self.scan()
        self.assertEqual(self.marks(), [("rollout", False)])

    def test_a_turn_with_no_end_closes_once_stale(self):
        f = self.rollout(lines=[self.line("turn_context", self.tc(entries=[entry("special:root", "read"),
                                                                           entry(self.ws, "write")]))])
        self.scan(now=f.stat().st_mtime + rx.TURN_IDLE_S + 1)
        self.assertEqual(self.marks(), [("rollout", True)])
        self.scan(now=f.stat().st_mtime + rx.TURN_STALE_S + 1)
        self.assertEqual(self.marks(), [("rollout", False)])

    def test_a_link_named_as_a_rollout_isnt_read_and_marks_listing_until_gone(self):
        secret = self.top / "auth.json"
        secret.write_text("{}")
        (self.day / "rollout-x.jsonl").symlink_to(secret)
        with mock.patch.object(rx, "_read_rollout", side_effect=AssertionError("read")):
            self.scan()
        self.assertEqual(self.marks(), [("listing", False)])
        (self.day / "rollout-x.jsonl").unlink()
        self.scan()
        self.assertEqual(self.marks(), [], "the source answered")

    def test_an_unreadable_rollout_marks_listing_then_gone_marks_rollout(self):
        f = self.rollout(lines=[self.line("turn_context", self.tc())])
        real = rx._read_rollout
        with mock.patch.object(rx, "_read_rollout", side_effect=PermissionError(13, "denied")):
            self.scan()
        self.assertEqual(self.marks(), [("listing", False)])
        f.unlink()
        with mock.patch.object(rx, "_read_rollout", real):
            self.scan()
        self.assertEqual(self.marks(), [("rollout", False)], "never judged and gone: a rollout mark, closed")

    def test_a_gone_rollout_closes_its_sessions_marks(self):
        f = self.rollout(lines=[self.line("turn_context", self.tc(entries=[entry("special:root", "read"),
                                                                           entry(self.ws, "write")]))])
        self.scan()
        self.assertEqual(self.marks(), [("rollout", True)])
        f.unlink()
        self.scan()
        self.assertEqual(self.marks(), [("rollout", False)])

    def test_another_projects_moved_bound_keeps_the_open_turns_watch(self):
        q = str(self.top / "workspace" / "q")
        os.makedirs(q + "/.git")
        self.targets["q"] = {"since": SINCE, "pol": {"workspace": q, "write": [], "git_fence": self.fence}, "gits": []}
        f = self.rollout(lines=[self.line("turn_context", self.tc())])
        self.scan()
        self.targets["q"] = dict(self.targets["q"], since="2026-12-02T09:00:00+00:00")
        with open(f, "a") as fh:
            fh.write(self.line("response_item", {"type": "function_call", "name": "new_tool"}, ts="2026-12-02T10:05:00Z"))
        self.scan()
        self.assertEqual(self.marks(), [("shape", True)], "the re-read from the start rebuilt p's watch")

    def test_a_turn_begun_before_the_bound_is_marked_by_its_first_line_after_it(self):
        wide = [entry("special:root", "read"), entry(self.ws, "write")]
        f = self.rollout(lines=[self.line("turn_context", self.tc(entries=wide), ts="2026-12-01T08:00:00Z")])
        self.scan()
        self.assertEqual(self.marks(), [], "nothing of the turn after the bound yet")
        with open(f, "a") as fh:
            fh.write(self.line("response_item", {"type": "function_call", "name": "exec_command"}))
        self.scan()
        self.assertEqual(self.marks(), [("rollout", True)])

    def test_a_turn_ended_before_the_bound_isnt_marked_by_a_later_line(self):
        wide = [entry("special:root", "read"), entry(self.ws, "write")]
        self.rollout(lines=[self.line("turn_context", self.tc(entries=wide), ts="2026-12-01T08:00:00Z"),
                                self.line("event_msg", {"type": "task_complete", "turn_id": "t1"},
                                          ts="2026-12-01T08:05:00Z"),
                                self.line("event_msg", {"type": "token_count"})])
        self.scan()
        self.assertEqual(self.marks(), [])

    def test_a_re_read_never_reopens_an_ended_turns_closed_mark(self):
        q = str(self.top / "workspace" / "q")
        os.makedirs(q + "/.git")
        self.targets["q"] = {"since": SINCE, "pol": {"workspace": q, "write": [], "git_fence": self.fence}, "gits": []}
        wide = [entry("special:root", "read"), entry(self.ws, "write")]
        f = self.rollout(lines=[self.line("turn_context", self.tc(entries=wide)),
                                self.line("event_msg", {"type": "task_complete", "turn_id": "t1"})])
        self.scan(now=f.stat().st_mtime + rx.TURN_IDLE_S + 1)
        self.assertEqual(self.marks(), [("rollout", False)])
        self.targets["q"] = dict(self.targets["q"], since="2026-12-02T09:00:00+00:00")
        with open(f, "a") as fh:
            fh.write(self.line("event_msg", {"type": "token_count"}))
        self.scan(now=f.stat().st_mtime + 60)
        self.assertEqual(self.marks(), [("rollout", False)], "not reopened by a line after the turn's end")

    def test_a_first_read_that_marks_then_fails_closes_its_marks_once_gone(self):
        wide = [entry("special:root", "read"), entry(self.ws, "write")]
        f = self.rollout(lines=[self.line("turn_context", self.tc(entries=wide)),
                                self.line("turn_context", self.tc(turn="t2", model=["a", "list"]))])
        real, n = rx._judge_line, []

        def judge(*a, **kw):
            n.append(1)
            if len(n) == 3:
                raise TypeError("odd")
            return real(*a, **kw)
        with mock.patch.object(rx, "_judge_line", judge):
            self.scan()
        self.assertIn(("rollout", True), self.marks())
        f.unlink()
        self.scan()
        self.assertEqual([k for k in self.marks() if k[0] == "rollout"], [("rollout", False)])

    def test_a_list_as_a_turns_model_is_judged_not_raised(self):
        self.rollout(lines=[self.line("turn_context", self.tc(model=["a"]))])
        self.scan()
        self.assertEqual(self.marks(), [("shape", True)])

    def test_a_rollout_with_no_session_id_closes_under_the_key_it_marked(self):
        f = self.day / "rollout-x.jsonl"
        f.write_text(self.line("session_meta", {"cli_version": "0.172.0"})
                     + self.line("turn_context", self.tc(entries=[entry("special:root", "read"), entry(self.ws, "write")]))
                     + self.line("event_msg", {"type": "task_complete", "turn_id": "t1"}))
        old = time.time() - 3 * 86400
        os.utime(f, (old, old))
        self.scan()
        self.assertEqual(self.marks(), [("rollout", False)])
        self.scan()
        self.assertEqual(self.marks(), [("rollout", False)], "not read again and reopened")
        g = self.rollout("rollout-y.jsonl", sid="", lines=[self.line("turn_context", self.tc(
            entries=[entry("special:root", "read"), entry(self.ws, "write")]))])
        self.scan()
        g.unlink()
        self.scan()
        self.assertEqual(self.marks(), [("rollout", False), ("rollout", False)], "gone: closed too")

    def test_content_it_doesnt_expect_holds_the_projects_and_the_scan_goes_on(self):
        (self.day / "rollout-x.jsonl").write_text("[1]\n")
        self.rollout(lines=[self.line("event_msg", {"type": "item_completed", "item": {
            "type": "McpToolCall", "server": "t", "status": "failed", "error": "a string"}})])
        self.rollout("rollout-b.jsonl", sid="s2", lines=[self.line("turn_context", self.tc(
            entries=[entry("special:root", "read"), entry(self.ws, "write")]))])
        self.scan()
        self.assertEqual(sorted(self.marks()), [("rollout", True), ("shape", True)],
                         "a list as the first line is no session: read as one; the string error isn't the refusal")
        with mock.patch.object(rx, "_judge_line", side_effect=TypeError("odd")):
            self.rollout("rollout-c.jsonl", sid="s3", lines=[self.line("turn_context", self.tc())])
            self.scan()
        self.assertIn(("listing", False), self.marks())

    def test_a_shell_that_doesnt_answer_leaves_its_homes_rollouts_alone(self):
        f = self.rollout(lines=[self.line("turn_context", self.tc(entries=[entry("special:root", "read"),
                                                                           entry(self.ws, "write")]))])
        self.scan()
        with mock.patch.object(rx, "_shell_env", side_effect=rx.Unlistable("no answer")), \
                mock.patch.object(rx, "codex_homes", lambda extra=(): []):
            self.assertEqual(rx.scan_turns(state=self.state, now=time.time()), 0)
        self.assertIn(("rollout", True), self.marks(), "its home unlisted: the session isn't taken as gone")
        self.assertIn(("listing", False), self.marks())
        self.assertTrue(f.exists())

    def test_a_gone_rollout_closes_the_marks_of_a_project_whose_policy_cant_be_computed(self):
        self.targets["q"] = dict(self.targets["p"])
        f = self.rollout(lines=[self.line("turn_context", self.tc(entries=[entry("special:root", "read"),
                                                                           entry(self.ws, "write")]))])
        self.scan()
        self.assertEqual(self.marks("q"), [("rollout", True)])
        self.targets["q"] = {"since": SINCE, "error": "broken"}
        f.unlink()
        self.scan()
        self.assertIn(("rollout", False), self.marks("q"))

    def test_a_config_problem_after_the_switch_marks_listing_until_it_is_gone(self):
        self.config = ["the MCP server t could be called without asking"]
        self.scan()
        got = git_marks.read("p", self.state)
        self.assertEqual([(m["kind"], m["key"]) for m in got], [("listing", "config")])
        self.assertIn("MCP server t", got[0]["why"])
        self.config = []
        self.scan()
        self.assertEqual(self.marks(), [])

    def test_a_running_scan_is_skipped_by_the_job(self):
        import fcntl
        (self.state / "git-broker").mkdir(parents=True)
        fd = os.open(self.state / "git-broker" / "rollout-scan.lock", os.O_RDWR | os.O_CREAT, 0o600)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX)
        with mock.patch.object(rx, "_scan_locked", side_effect=AssertionError("ran")), mock.patch("sys.stderr"):
            self.assertEqual(rx.scan_turns(state=self.state, homes=[self.home]), 0)
            self.assertEqual(rx.scan_turns(state=self.state, homes=[self.home], wait=1), 1, "the rebuild is told")


class Installs(Base):
    """scan_installs (6c): the installs job's marks."""
    def setUp(self):
        super().setUp()
        import conformance
        self.q = str(self.top / "workspace" / "q")
        os.makedirs(self.q + "/.git")
        self.targets["q"] = {"since": SINCE, "pol": {"workspace": self.q, "write": [], "git_fence": self.fence},
                             "gits": []}
        self.gaps = []
        self.procs = []
        for p in (mock.patch.object(conformance, "fence_gaps", lambda rt, p=None: self.gaps),
                  mock.patch.object(conformance, "binary_digest", lambda path: f"d-{os.path.basename(path)}"),
                  mock.patch.object(rx, "codex_processes", lambda found=None: self.procs)):
            p.start()
            self.addCleanup(p.stop)

    def run_(self):
        self.assertEqual(rx.scan_installs(state=self.state), 0)

    def keyed(self, p="p"):
        return sorted((m["kind"], m["key"], m["open"]) for m in git_marks.read(p, self.state))

    def test_nothing_switched_on_lists_nothing(self):
        import conformance
        self.targets = {}
        with mock.patch.object(conformance, "fence_gaps", side_effect=AssertionError("listed")):
            self.run_()
        self.assertFalse((self.state / "git-broker" / rx.INSTALLS_RESULT).exists())

    def test_a_machine_install_marks_every_project_and_a_projects_own_that_project(self):
        self.gaps = [({"kind": "npm", "path": "/m/codex", "version": "0.173.0", "digest": "m1"}, {"git-fence": "not run"}),
                     ({"kind": "npm", "path": "/q/codex", "version": "0.173.0", "digest": "q1", "project": "q"},
                      {"git-fence": "fail"}),
                     ({"kind": "npm", "path": "/ok/codex", "version": "0.172.0", "digest": "ok"}, {})]
        self.run_()
        self.assertEqual(self.keyed("p"), [("install", "install:m1", False)])
        self.assertEqual(self.keyed("q"), [("install", "install:m1", False), ("install", "install:q1", False)])

    def test_a_running_codex_with_no_pass_marks_until_it_ends(self):
        self.gaps = [({"kind": "npm", "path": "/ok/codex", "version": "0.172.0", "digest": "d-codex"}, {})]
        self.procs = [{"pid": 1, "exe": "/x/codex", "command": "codex", "why": "location"},
                      {"pid": 2, "exe": "/y/other", "command": "other", "why": "signature"},
                      {"pid": 3, "exe": None, "command": "codex-ish", "why": "name"}]
        self.run_()
        self.assertEqual(self.keyed(), [("no-pass", "process:d-other", True)], "the passed digest and a name hit aren't")
        got = json.loads((self.state / "git-broker" / rx.INSTALLS_RESULT).read_text())
        self.assertEqual(len(got["residual"]), 1)
        self.procs = []
        self.run_()
        self.assertEqual(self.keyed(), [("no-pass", "process:d-other", False)])

    def test_a_marked_process_stays_open_while_its_pid_runs_however_it_is_seen(self):
        """Replaced while it ran it is unresolvable; a signature read that timed out is unreadable: the pid that
        produced the mark still runs. Another standing residual hit (a program updated while it ran) holds nothing."""
        self.procs = [{"pid": 2, "exe": "/y/other", "command": "other", "why": "signature"}]
        self.run_()
        self.procs = [{"pid": 2, "exe": None, "command": "other", "why": "unresolvable"},
                      {"pid": 7, "exe": None, "command": "ollama serve", "why": "unresolvable"}]
        self.run_()
        self.run_()
        self.assertEqual(self.keyed(), [("no-pass", "process:d-other", True)])
        self.procs = [{"pid": 7, "exe": None, "command": "ollama serve", "why": "unresolvable"}]
        self.run_()
        self.assertEqual(self.keyed(), [("no-pass", "process:d-other", False)], "its pid is gone")

    def test_listings_that_fail_mark_until_they_answer(self):
        self.gaps = None
        self.run_()
        self.assertEqual(self.keyed(), [("listing", "installs", False), ("listing", "processes", False)])
        self.gaps = [({"kind": "x", "path": None, "via": "q", "version": None, "digest": None, "project": "q",
                       "why": "denied"}, {})]
        self.run_()
        self.assertEqual(self.keyed("p"), [])
        self.assertEqual(self.keyed("q"), [("listing", "installs:q", False)], "a project's own folders: that one alone")
        self.gaps = []
        self.run_()
        self.assertEqual(self.keyed("q"), [])

    def test_the_command_runs_the_checks_first_and_nothing_when_none_is_on(self):
        import git_rebuild
        import runtime_ports
        order = []
        with mock.patch.object(runtime_ports, "git_platform_on", lambda: False), \
                mock.patch.object(git_rebuild, "checks_command", side_effect=AssertionError("ran")):
            self.assertEqual(git_rebuild.installs_command(state=self.state), 0)
        with mock.patch.object(runtime_ports, "git_platform_on", lambda: True), \
                mock.patch.object(runtime_ports, "switch_runtimes", lambda: ["codex"]), \
                mock.patch.object(git_rebuild, "checks_command", lambda rts: order.append(("checks", rts)) or 0), \
                mock.patch.object(rx, "scan_installs", lambda state=None: order.append("scan") or 0):
            self.assertEqual(git_rebuild.installs_command(state=self.state), 0)
        self.assertEqual(order, [("checks", ["codex"]), "scan"])


class Doctor(Base):
    def test_config_stale_scans_and_residuals_are_said(self):
        self.config = ["the MCP server t could be called without asking"]
        rows = rx.broker_doctor(["p"], state=self.state)
        self.assertIn(("bad", "p: Codex's config: the MCP server t could be called without asking", None), rows)
        self.assertEqual(sum(1 for r in rows if "hasn't finished a run" in r[1]), 2)
        self.config = []
        self.scan()
        root = self.state / "git-broker"
        (root / rx.INSTALLS_RESULT).write_text(json.dumps({"at": git_marks.now(), "residual": ["x (9, name)"]}))
        rows = rx.broker_doctor(["p"], state=self.state)
        self.assertFalse([r for r in rows if r[0] == "bad"], rows)
        self.assertTrue([r for r in rows if r[0] == "warn" and "x (9, name)" in r[1]])


class ShellHomes(Base):
    def test_the_config_check_reads_the_homes_the_shell_named(self):
        """The config is read in the shell's CODEX_HOME too, by the scan and by later processes from its record."""
        seen = []
        with mock.patch.object(rx, "_shell_env", lambda: {"CODEX_HOME": [str(self.home)]}), \
                mock.patch.object(rx, "codex_homes", lambda extra=(): [pathlib.Path(h) for h in extra]), \
                mock.patch.object(rx, "project_config_problems", lambda p: seen.append(rx._known_homes()) or []), \
                mock.patch.object(rx, "_LAST_HOMES", []):
            self.assertEqual(rx.scan_turns(state=self.state, now=time.time()), 0)
        self.assertEqual(seen, [[str(self.home)]])
        got = json.loads((self.state / "git-broker" / rx.SCAN_RESULT).read_text())
        self.assertEqual(got["shell_homes"], [str(self.home)])


class Unconfined(unittest.TestCase):
    def test_a_rebuilt_project_with_an_mcp_server_unasked_isnt_confined(self):
        import git_marks as gm
        gb = rx._git_broker()
        with mock.patch.object(rx.sys, "platform", "darwin"), mock.patch.object(gm, "reason", lambda p, s=None: None), \
                mock.patch.object(rx, "mcp_problems", lambda: ["the MCP server t …"]):
            self.assertIn("MCP server t", rx.unconfined("p", gb.REBUILT))
        with mock.patch.object(rx.sys, "platform", "darwin"), mock.patch.object(gm, "reason", lambda p, s=None: None), \
                mock.patch.object(rx, "mcp_problems", lambda: []):
            self.assertIsNone(rx.unconfined("p", gb.REBUILT))
        with mock.patch.object(rx.sys, "platform", "darwin"), mock.patch.object(gm, "reason", lambda p, s=None: None), \
                mock.patch.object(rx, "mcp_problems", side_effect=ValueError("odd")):
            self.assertIn("can't be read", rx.unconfined("p", gb.REBUILT), "the hook path gets a reason, not a raise")


class Names(unittest.TestCase):
    def test_calls_and_offered_tools_are_named_alike(self):
        self.assertEqual(rx.call_name({"type": "function_call", "name": "exec_command"}), "functions.exec_command")
        self.assertEqual(rx.call_name({"type": "custom_tool_call", "name": "exec"}), "functions.exec")
        self.assertEqual(rx.call_name({"type": "function_call", "namespace": "collaboration", "name": "spawn_agent"}),
                         "collaboration.spawn_agent")
        self.assertEqual(rx.call_name({"type": "web_search_call"}), "functions.web_search_call")
        self.assertIsNone(rx.call_name({"type": "function_call", "namespace": "mcp__t", "name": "w"}), "an MCP call")
        self.assertIsNone(rx.call_name({"type": "message"}))
        self.assertEqual(rx.offered_names(
            [{"type": "function", "name": "apply_patch"}, {"type": "namespace", "name": "ns", "tools": [{"name": "x"}]},
             {"type": "web_search"}], {"functions": "h", "functions.exec": "h"}),
            ["functions.apply_patch", "functions.exec", "functions.web_search_call", "ns.x"])


class Version(unittest.TestCase):
    def facts(self, gaps, data=None):
        import conformance
        with mock.patch.object(conformance, "fence_gaps", lambda rt, p=None: gaps), \
                mock.patch.object(conformance, "digest_result", lambda rt, sha, code=None: {
                    "git-fence-turn": {"state": "pass", **({"data": data} if data else {})}}):
            return rx._version_facts({}, "0.172.0")

    def test_a_version_passes_only_when_every_installed_binary_of_it_did(self):
        ok = ({"version": "0.172.0", "digest": "a"}, {})
        bad = ({"version": "0.172.0", "digest": "b"}, {"git-fence-turn": "fail"})
        other = ({"version": "0.171.0", "digest": "c"}, {})
        got = self.facts([ok, other], {"offered": ["functions.exec"], "slugs": ["m"]})
        self.assertEqual(got[:3], (True, {"functions.exec"}, {"m"}))
        self.assertFalse(self.facts([ok, bad])[0], "one installed binary of it hasn't passed")
        self.assertFalse(self.facts([other])[0], "none of it installed")
        self.assertFalse(self.facts(None)[0], "installs not listed")
        self.assertEqual(self.facts([ok])[1:3], (None, None), "a pass recorded without its names")
        self.assertFalse(rx._version_facts({}, None)[0], "no version")


class Hook(Base):
    def raw(self, f, sid="s1", turn="t1"):
        return json.dumps({"session_id": sid, "turn_id": turn, "transcript_path": str(f)})

    def test_nothing_switched_on_reads_nothing(self):
        self.targets = {}
        with mock.patch.object(rx, "_turn_context", side_effect=AssertionError("read")):
            self.assertIsNone(rx.turn_reach("p", self.raw("/x"), state=self.state))

    def test_a_hooks_turn_that_reaches_marks_access_and_the_scan_closes_it(self):
        wide = [entry("special:root", "read"), entry(self.ws, "write")]
        f = self.rollout(lines=[self.line("turn_context", self.tc(entries=wide)),
                                self.line("event_msg", {"type": "task_complete", "turn_id": "t1"})])
        with mock.patch.object(rx, "codex_home", lambda: self.home):
            why = rx.turn_reach("p", self.raw(f), state=self.state)
        self.assertIn("could write p's git", why)
        got = git_marks.read("p", self.state)
        self.assertEqual([(m["kind"], m["open"]) for m in got], [("access", True)])
        self.assertEqual(got[0]["key"], rx.session_key(os.stat(f), "s1"), "one key for the hook and the scan")
        self.scan(now=f.stat().st_mtime + rx.TURN_IDLE_S + 1)
        self.assertIn(("access", False), self.marks())

    def test_a_mark_that_cant_be_written_says_so(self):
        f = self.rollout(lines=[self.line("turn_context", self.tc(entries=[entry("special:root", "read"),
                                                                           entry(self.ws, "write")]))])
        with mock.patch.object(rx, "codex_home", lambda: self.home), \
                mock.patch.object(rx, "_mark", side_effect=OSError(28, "no space")), mock.patch("sys.stderr"):
            why = rx.turn_reach("p", self.raw(f), state=self.state)
        self.assertIn("couldn't be marked", why)


if __name__ == "__main__":
    unittest.main()
