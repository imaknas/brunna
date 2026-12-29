"""Quiet times (bin/quiet.py; docs/design/quiet-times.md): who may register what, what waits for one, and the ways round midnight, a
lock and an outbox.

    bin/py -m unittest tests.test_quiet
"""
import contextlib
import datetime
import io
import json
import pathlib
import queue
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
sys.path.insert(1, str(ROOT / "tests"))
import hubconf  # noqa: E402
import quiet  # noqa: E402
import registry  # noqa: E402
from test_merge_memory import BIN, PY, Project  # noqa: E402
from test_scheduler_tick import DAY, Tick  # noqa: E402
import test_test_runner  # noqa: E402  as a module: its own tests stay its own

H = 3600
NOW = 1_800_000_000.0


def op(n, start, end, why="speed", **more):
    return {"do": "add", "id": f"q01010000-{n:08x}", "start": NOW + start * H, "end": NOW + end * H, "why": why, **more}


class Kept(unittest.TestCase):
    def setUp(self):
        import shutil
        import tempfile
        d = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        for p in (mock.patch.object(quiet, "path", lambda: d / "quiet.json"), mock.patch.object(quiet, "_", lambda s, **kw: s.format(**kw)),
                  mock.patch.object(hubconf, "former_names", lambda p: [f"old-{p}"])):
            p.start()
            self.addCleanup(p.stop)
        self.file = d / "quiet.json"

    def add(self, project, *a, owner=False, now=NOW, **kw):
        return quiet.apply(project, op(*a, **kw), now, owner)

    def refused(self, words, call, *a, **kw):
        with self.assertRaises(quiet.Refused) as e:
            call(*a, **kw)
        self.assertIn(words, str(e.exception))


class Register(Kept):
    def test_kept_and_shown_in_order(self):
        self.add("a", 1, 10, 11)
        self.add("b", 2, 1, 2)
        self.assertEqual([t["project"] for t in quiet.coming(NOW)], ["b", "a"])
        self.assertEqual([t["project"] for t in quiet.coming(NOW + 3 * H)], ["a"])
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o644, "every sandbox reads it")

    def test_no_overlap(self):
        self.add("a", 1, 1, 3)
        self.refused("overlaps", self.add, "b", 2, 2, 4)
        self.refused("overlaps", self.add, "a", 2, 0, 2)
        self.refused("overlaps", self.add, "c", 2, 0, 2, owner=True)

    def test_two_projects_taking_turns_cant_keep_a_third_out(self):
        self.add("a", 1, 0, 4)
        self.refused("everyone's", self.add, "b", 2, 5, 8)
        self.add("b", 3, 5, 7 - 1)          # 0 to 6, the 1 hour between included
        self.refused("everyone's", self.add, "a", 4, 7, 8)
        self.add("a", 5, 8, 14)
        self.refused("everyone's", self.add, "a", 6, 20, 27)

    def test_one_in_between_joins_both_sides(self):
        self.add("a", 1, 0, 3)
        self.add("a", 2, 6, 8)
        self.refused("everyone's", self.add, "b", 3, 4, 5)

    def test_ended_early_leaves_room(self):
        self.add("a", 1, 0, 6)
        quiet.apply("a", {"do": "end", "id": "q01010000-00000001"}, NOW + H)
        self.assertEqual(quiet.coming(NOW + H), [])
        self.add("b", 2, 2, 6, now=NOW + H)
        self.refused("everyone's", self.add, "b", 3, 7, 8, now=NOW + H)

    def test_the_owner_has_no_limit_and_ends_any(self):
        self.add("a", 1, 0, 30, owner=True)
        quiet.apply(None, {"do": "end", "id": "q01010000-00000001"}, NOW, owner=True)
        self.assertEqual(quiet.coming(NOW), [])

    def test_only_its_own_ends_it(self):
        self.add("old-a", 1, 0, 2)
        self.refused("no quiet time", quiet.apply, "b", {"do": "end", "id": "q01010000-00000001"}, NOW)
        self.assertTrue(quiet.apply("a", {"do": "end", "id": "q01010000-00000001"}, NOW)["ended"], "under its name before a rename")

    def test_an_operation_taken_twice(self):
        self.add("a", 1, 0, 2)
        quiet.apply("a", {"do": "end", "id": "q01010000-00000001"}, NOW + H)
        self.assertTrue(self.add("a", 1, 0, 2, now=NOW + H).get("ended"), "not back again")
        self.assertEqual(quiet.apply("a", {"do": "end", "id": "q01010000-00000001"}, NOW + H + 60)["ended"], NOW + H)
        self.refused("kept already", self.add, "b", 1, 10, 11)

    def test_what_is_no_quiet_time(self):
        for words, o in (("over already", op(1, -3, -1)), ("over already", op(1, 2, 1)), ("days ahead", op(1, 24 * 31, 24 * 31 + 1)),
                         ("say why", op(1, 0, 1, why=" \n\x1b")), ("needs a project", {**op(1, 0, 1), "end": float("nan")}),
                         ("needs a project", {**op(1, 0, 1), "start": True}), ("needs a project", {**op(1, 0, 1), "why": 3}),
                         ("an id looks", {**op(1, 0, 1), "id": "../x"}), ("only add", {**op(1, 0, 1), "do": "clear"})):
            with self.subTest(words, o=o):
                self.refused(words, quiet.apply, "a", o, NOW)

    def test_a_why_is_one_clean_line(self):
        self.assertEqual(self.add("a", 1, 0, 1, why="a\n\x1b[31mb" + "x" * 999)["why"][:8], "a [31mbx")

    def test_a_file_that_cant_be_read_holds_nothing(self):
        self.file.write_text("{")
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertIsNone(quiet.hold("a", 60, NOW))
        self.assertIn("can't be read", err.getvalue())
        self.add("a", 1, 0, 1)
        self.assertEqual(len(quiet.coming(NOW)), 1)

    def test_impossible_times_hold_nothing(self):
        t = {"id": "q", "project": "a", "start": NOW, "end": NOW + H, "why": "x"}
        for change in ({"end": 1e100}, {"end": 10 ** 400}, {"ended": "soon"}, {"start": None}, {"project": 3}):
            with self.subTest(change):
                self.file.write_text(json.dumps({"v": 1, "times": [{**t, **change}]}))
                self.assertIsNone(quiet.hold("b", 60, NOW))
        self.add("a", 1, 0, 1)

    def test_times_and_lengths(self):
        at = datetime.datetime(2027, 1, 31, 21, 0).timestamp()
        self.assertEqual(quiet.moment("21:45", at) - at, 45 * 60)
        self.assertEqual(quiet.moment("01:00", at) - at, 4 * H)
        self.assertEqual(quiet.moment("2027-01-31 21:30", at) - at, 30 * 60)
        self.assertEqual([quiet.length(x) for x in ("90m", "2h", "1h30m")], [5400, 7200, 5400])
        for bad in ("", "25:00", "2027-01-31", "soon"):
            self.refused("no time", quiet.moment, bad, at)
        for bad in ("", "2", "h", "-1h"):
            self.refused("no length", quiet.length, bad)


class Holds(Kept):
    def test_others_wait_and_its_own_dont(self):
        self.add("a", 1, 1, 2)
        self.assertIsNone(quiet.hold("b", 0, NOW))
        self.assertIsNone(quiet.hold("b", 1800, NOW + 0.4 * H), "done before it begins")
        self.assertTrue(quiet.hold("b", 1800, NOW + 0.6 * H))
        self.assertTrue(quiet.hold(None, 0, NOW + 1.5 * H))
        self.assertIsNone(quiet.hold("a", 1800, NOW + 1.5 * H))
        self.assertIsNone(quiet.hold("b", 1800, NOW + 2 * H))

    def test_what_merges_take(self):
        rec = lambda run, secs, result="pass", moment="merge": {"run": run, "secs": secs, "result": result, "moment": moment}  # noqa: E731
        self.assertEqual(quiet.usual([]), quiet.USUAL_S)
        self.assertEqual(quiet.usual([rec("1", 0, "hit"), rec("2", 9999, moment="nightly"), {}, 3, rec("3", "x")]), quiet.USUAL_S)
        self.assertEqual(quiet.usual([rec("1", 100), rec("1", 200, "fail"), rec("2", 250), rec("3", 0, "hit")]), 300)
        self.assertEqual(quiet.usual([rec("1", 99999)]), quiet.USUAL_MAX_S)
        self.assertEqual(quiet.usual([rec("1", 2000), *(rec(str(i), 70) for i in range(2, 7))]), 70, "the last five")

    def test_waits_until_it_is_ended(self):
        now = time.time()
        t = quiet.apply("a", {"do": "add", "id": "q01010000-00000001", "start": now, "end": now + 600, "why": "speed"})
        threading.Timer(0.5, quiet.apply, ("a", {"do": "end", "id": t["id"]})).start()
        with contextlib.redirect_stderr(io.StringIO()) as err, mock.patch.object(quiet, "POLL_S", 0.1):
            self.assertTrue(quiet.wait("b", 60, "x"))
        self.assertEqual(err.getvalue().count(t["id"]), 2, "said once")
        self.assertFalse(quiet.wait("b", 60, "x"))


class Jobs(unittest.TestCase):
    """A heavy job held over midnight still runs for its own day, and today's turn comes too."""

    def setUp(self):
        self.t = Tick(self)
        self.held = {"project": "a", "end": 0}
        p = mock.patch.object(quiet, "hold", lambda project, seconds=0, now=None: self.held)
        p.start()
        self.addCleanup(p.stop)
        self.job = {"name": "p/big", "time": "23:30", "command": "echo big", "heavy": True, "max_attempts_per_day": 1}

    def at(self, h, m=0, day=0):
        self.t.tick([self.job, {"name": "p/small", "time": "23:30", "command": "echo small"}],
                    DAY.replace(hour=h, minute=m) + datetime.timedelta(days=day))

    def test_over_midnight(self):
        self.at(23, 30)
        self.at(23, 45)
        self.assertEqual(self.t.commands(), ["echo small"], "only heavy work waits")
        self.assertNotIn("p/big.attempts", self.t.state())
        self.at(0, 15, day=1)
        self.held = None
        self.at(0, 30, day=1)
        self.at(0, 45, day=1)
        self.assertEqual(self.t.commands(), ["echo small", "echo big"])
        self.assertEqual(self.t.state()["p/big"], "2026-10-30")
        self.at(23, 30, day=1)
        self.assertEqual(self.t.commands().count("echo big"), 2, "today's own turn")

    def test_the_same_day(self):
        self.at(23, 30)
        self.held = None
        self.at(23, 45)
        self.at(0, 0, day=1)
        self.at(0, 15, day=1)
        self.assertEqual(self.t.commands().count("echo big"), 1)
        self.assertNotIn("p/big.owed", self.t.state())

    def test_given_up_after_its_tries_or_a_day(self):
        self.job["command"] = "exit 3"
        self.at(23, 30)
        self.held = None
        self.at(0, 15, day=1)
        self.at(0, 30, day=1)
        self.assertEqual(self.t.commands().count("exit 3"), 1)
        self.held = {"project": "a", "end": 0}
        self.at(23, 30, day=1)
        self.held = None
        self.at(1, 0, day=4)
        self.assertEqual(self.t.commands().count("exit 3"), 1)

    def test_what_comes_after_a_held_one(self):
        after = {"name": "p/after", "time": "23:30", "command": "echo after", "after": ["p/big"]}
        tick = lambda h, m, day: self.t.tick([after, self.job], DAY.replace(hour=h, minute=m) + datetime.timedelta(days=day))  # noqa: E731
        tick(23, 45, 0)                     # one tick, and what comes after is listed first
        self.held = None
        for m in (0, 15, 30):
            tick(0, m, 1)
        self.assertEqual(self.t.commands(), ["echo big", "echo after"])
        self.assertEqual(self.t.state()["p/after"], "2026-10-30")

    def test_what_comes_after_waits_for_its_own_day(self):
        """Today's turn has replaced the held one's and is held too: what came after yesterday's doesn't go ahead of it."""
        self.job["time"] = "00:15"
        after = {"name": "p/after", "time": "12:00", "command": "echo after", "after": ["p/big"]}
        tick = lambda h, m, day: self.t.tick([after, self.job], DAY.replace(hour=h, minute=m) + datetime.timedelta(days=day))  # noqa: E731
        tick(12, 0, 0)
        tick(0, 15, 1)
        tick(0, 30, 1)
        self.assertEqual(self.t.commands(), [])
        self.held = None
        for h, m in ((0, 45), (1, 0), (12, 0), (12, 15)):
            tick(h, m, 1)
        self.assertEqual(self.t.commands(), ["echo big", "echo after", "echo after"])
        self.assertEqual(self.t.state()["p/after"], "2026-10-31")

    def test_a_weekly_one_is_counted_for_its_own_day(self):
        self.job.update(days_of_week=[DAY.strftime("%a").lower()], catch_up="period")
        self.at(23, 30)
        self.held = None
        self.at(0, 15, day=1)
        self.at(0, 30, day=1)
        self.assertEqual(self.t.commands().count("echo big"), 1)
        self.assertEqual(self.t.state()["p/big"], "2026-10-30")

    def test_a_catch_up_doesnt_go_ahead_of_what_it_comes_after(self):
        """Both of one weekday only, the later one with catch_up: held over midnight, it still waits for that day's first."""
        day = DAY.strftime("%a").lower()
        self.job.update(days_of_week=[day])
        after = {"name": "p/after", "time": "23:30", "command": "echo after", "after": ["p/big"], "days_of_week": [day], "catch_up": "period"}
        tick = lambda h, m, day: self.t.tick([after, self.job], DAY.replace(hour=h, minute=m) + datetime.timedelta(days=day))  # noqa: E731
        tick(23, 30, 0)
        tick(0, 0, 1)
        self.assertEqual(self.t.commands(), [])
        self.held = None
        for m in (15, 30, 45):
            tick(0, m, 1)
        self.assertEqual(self.t.commands(), ["echo big", "echo after"])

    def test_held_past_its_next_turn_it_runs_once(self):
        self.job["time"] = "00:15"
        self.at(0, 15)
        self.at(0, 30, day=1)
        self.held = None
        self.at(0, 45, day=1)
        self.at(1, 0, day=1)
        self.assertEqual(self.t.commands().count("echo big"), 1)
        self.assertEqual(self.t.state()["p/big"], "2026-10-31")

    def test_declared(self):
        hub = hubconf.hub_project()
        doc = {"name": hub, "jobs": [{"name": "x", "every": "1h", "run": "true", "heavy": "yes"}]}
        self.assertTrue([e for e in registry.validate_runs(doc, hub, registry.dirs(doc)) if "heavy" in e])
        doc["jobs"][0]["heavy"] = True
        self.assertFalse([e for e in registry.validate_runs(doc, hub, registry.dirs(doc)) if "heavy" in e])
        jobs, _s, _r = registry.scheduler_jobs({"projects": {hub: doc}, "modules": {}}, set())
        self.assertIs(jobs[0]["heavy"], True)


def said(test, p, stream):
    """The first line of a run that waits, within a minute."""
    lines = queue.Queue()
    threading.Thread(target=lambda: lines.put(stream.readline()), daemon=True).start()
    try:
        return lines.get(timeout=60)
    except queue.Empty:
        p.kill()
        test.fail("it never said it waits")


def write(state: pathlib.Path, project="other", start=-60.0, end=600.0):
    f = state / "shared" / "quiet.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    now = time.time()
    tmp = f.with_name("quiet.new")
    tmp.write_text(json.dumps({"v": 1, "times": [{"id": "q01010000-00000001", "project": project, "start": now + start, "end": now + end,
                                                  "why": "speed"}]}))
    tmp.replace(f)


class TestRuns(test_test_runner.Runner):
    """`brunna test`: only what the base class sets up is used, its own tests run in their module."""

    def ask(self, *args, **env):
        self.declare(v=2, tests=[{"tier": "full", "run": "echo {jobs} > {out}; sh check.sh".replace("{out}", str(self.tmp / "jobs")),
                                  "jobs": {"max": 4}, "when": ["merge", "commit", "nightly"]}])
        p = subprocess.Popen([PY, str(BIN / "test-runner.py"), *args], cwd=self.ws, env={**self.env, **env}, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda: p.poll() is None and p.kill())
        return p

    def test_a_sessions_run_waits_and_tests_what_is_there_then(self):
        write(self.tmp / "state")
        (self.ws / "ok").unlink()
        p = self.ask()
        self.assertIn("other has the machine", said(self, p, p.stderr))
        (self.ws / "ok").write_text("")
        write(self.tmp / "state", end=-1)
        out, _err = p.communicate(timeout=60)
        self.assertEqual(p.returncode, 0, out)

    def test_who_goes_on(self):
        write(self.tmp / "state")
        (self.ws / "new").write_text("x")
        self.git(self.ws, "add", "-A")
        for args, env, jobs in ((("--index",), {}, "1"), (("--force",), {"BRUNNA_TEST_CALLER": "merge-branch"}, None),
                                (("--when", "nightly", "--force"), {"BRUNNA_JOB": "demo/nightly-tests"}, None)):
            with self.subTest(args):
                out, err = self.ask(*args, **env).communicate(timeout=60)
                self.assertIn("passed", out, err)
                if jobs:
                    self.assertEqual((self.tmp / "jobs").read_text().strip(), jobs, "one worker")

    def test_its_own_quiet_time(self):
        write(self.tmp / "state", project="demo")
        (self.ws / "new").write_text("x")
        out, err = self.ask().communicate(timeout=60)
        self.assertIn("passed", out, err)


for _n in [n for n in dir(test_test_runner.Runner) if n.startswith("test_")]:   # the base's own tests aren't this module's
    setattr(TestRuns, _n, None)


class Merges(Project):
    def setUp(self):
        super().setUp()
        self.env["AGENT_HUB_LANG_UI"] = "en"
        self.wt = self.worktree("feature")
        self.commit(self.wt, "b", "feat: b")
        self.state = pathlib.Path(self.env["AGENT_HUB_STATE"])

    def merge(self):
        p = subprocess.Popen([PY, str(BIN / "merge-branch")], cwd=self.wt, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True)
        self.addCleanup(p.stdout.close)
        self.addCleanup(lambda: p.poll() is None and p.kill())
        return p

    def test_waits_without_the_lock_then_merges(self):
        import fcntl
        self.with_tests()
        write(self.state)
        p = self.merge()
        self.assertIn("has the machine", said(self, p, p.stdout))
        with open(self.lock(), "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)   # nobody waits on it
        write(self.state, end=-1)
        out = p.communicate(timeout=90)[0]
        self.assertEqual(p.returncode, 0, out)

    def test_a_commit_made_meanwhile_stops_it(self):
        self.with_tests()
        write(self.state)
        p = self.merge()
        said(self, p, p.stdout)
        self.commit(self.wt, "c", "feat: c")
        write(self.state, end=-1)
        out = p.communicate(timeout=90)[0]
        self.assertEqual(p.returncode, 1, out)
        self.assertIn("the branch moved while the merge waited", out)

    def test_one_that_runs_no_tests_goes_on(self):
        write(self.state)
        out = self.merge().communicate(timeout=60)[0]
        self.assertNotIn("has the machine", out)

    def with_tests(self):
        self.index({"demo": {"v": 2, "name": "demo", "paths": {"workspace": str(self.ws)},
                             "tests": [{"tier": "full", "run": "true", "when": ["merge"]}]}})

    def lock(self):
        return pathlib.Path(self.git(self.wt, "rev-parse", "--path-format=absolute", "--git-common-dir")) / "merge-branch.lock"


if __name__ == "__main__":
    unittest.main()
