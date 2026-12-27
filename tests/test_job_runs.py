"""`brunna runs` (bin/job_runs.py): the scheduler records each run, and a project reads its own jobs' only.

    bin/py -m unittest tests.test_job_runs
"""
import contextlib
import datetime
import importlib.machinery
import importlib.util
import io
import json
import os
import pathlib
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
import hubconf  # noqa: E402
import job_runs  # noqa: E402

NOW = datetime.datetime(2026, 10, 30, 12, 0, 0)


def script(name: str, file: str):
    loader = importlib.machinery.SourceFileLoader(name, str(ROOT / "bin" / file))
    m = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(m)
    return m


class Base(unittest.TestCase):
    ENTRY = {"name": "alpha", "jobs": [{"name": "daily", "run": "x", "at": "08:40"}]}

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.state, self.logs, self.ws = self.tmp / "state", self.tmp / "logs", self.tmp / "ws"
        for d in (self.state / "runs", self.logs, self.ws / ".git"):
            d.mkdir(parents=True)
        self.entry = json.loads(json.dumps(self.ENTRY))
        for p in (mock.patch.object(hubconf, "projects", lambda: {"alpha": self.entry, "beta": {"name": "beta"}}),
                  mock.patch.object(hubconf, "workspace", lambda name: self.ws),
                  mock.patch.object(hubconf, "former_names", lambda name: ["was"] if name == "alpha" else []),
                  mock.patch.object(hubconf, "STATE", self.state)):
            p.start()
            self.addCleanup(p.stop)
        self.log = self.logs / "alpha__daily-2026-10-30.log"

    def ran(self, text: str, code: int = 0, name: str = "alpha/daily") -> None:
        rid = job_runs.begin(self.state, name, self.log, 10)
        with open(self.log, "a") as f:
            f.write(text)
        job_runs.end(self.state, name, rid, code, code == 0)

    def job(self) -> dict:
        return job_runs.view("alpha")["jobs"][0]


class Record(Base):
    def test_each_run_has_its_own_part_of_the_days_log(self):
        self.ran("first\n", 1)
        self.ran("second\n")
        runs = self.job()["runs"]
        self.assertEqual([(r["result"], r["exit"], r["output"]["text"]) for r in runs],
                         [("ok", 0, "second\n"), ("failed", 1, "first\n")])
        ok, text = job_runs.report("alpha", "daily", 1)
        self.assertTrue(ok)
        self.assertIn("\nfirst", text)
        self.assertNotIn("second", text)

    def test_only_the_newest_are_kept(self):
        for i in range(job_runs.KEEP + 3):
            self.ran(f"{i}\n")
        runs = self.job()["runs"]
        self.assertEqual(len(runs), job_runs.KEEP)
        self.assertEqual(sum("output" in r for r in runs), job_runs.OUTPUTS)
        self.assertFalse(job_runs.report("alpha", "daily", job_runs.OUTPUTS)[0])
        self.assertFalse(job_runs.report("alpha", "daily", -1)[0])

    def test_a_long_output_is_cut_to_its_end_and_control_characters_go(self):
        self.ran("x" * job_runs.OUTPUT_CAP + "\x1b[31mend \u5b8c\n")
        out = self.job()["runs"][0]["output"]
        self.assertTrue(out["cut"])
        self.assertTrue(out["text"].endswith("end \u5b8c\n"))
        text = job_runs.report("alpha", "daily")[1]
        self.assertNotIn("\x1b", text)
        self.assertIn("end \u5b8c", text)

    def test_a_log_that_is_gone(self):
        self.ran("text\n")
        self.log.unlink()
        self.assertEqual(self.job()["runs"][0]["output"], {"gone": True})
        self.assertTrue(job_runs.report("alpha", "daily")[0])

    def test_a_run_with_no_end(self):
        job_runs.begin(self.state, "alpha/daily", self.log, 10)
        self.assertEqual(self.job()["runs"][0]["result"], "running")
        f = self.state / "job-runs" / "alpha__daily.json"
        d = json.loads(f.read_text())
        for change in ({"pid": 2 ** 22 + 12345}, {"started": "2026-10-30T08:00:00"}):   # its process gone; past its limit
            f.write_text(json.dumps({**d, "runs": [{**d["runs"][0], **change}]}))
            self.assertEqual(self.job()["runs"][0]["result"], "lost", change)

    def test_two_runs_by_hand_each_get_their_own_end(self):
        a = job_runs.begin(self.state, "alpha/daily", self.log, by="hand")
        b = job_runs.begin(self.state, "alpha/daily", self.log, by="hand")
        job_runs.end(self.state, "alpha/daily", a, 3, False)
        self.assertEqual([r["result"] for r in self.job()["runs"]], ["running", "failed"])
        job_runs.end(self.state, "alpha/daily", b, 0, True)
        self.assertEqual([r["result"] for r in self.job()["runs"]], ["ok", "failed"])
        job_runs.drop(self.state, "alpha/daily", a)
        self.assertEqual([r["result"] for r in self.job()["runs"]], ["ok"])

    def test_a_run_by_hand_that_replaces_another(self):
        job_runs.begin(self.state, "alpha/daily", self.log, by="hand")
        scheduled = job_runs.begin(self.state, "alpha/daily", self.log, 10)
        job_runs.replaced(self.state, "alpha/daily", job_runs.begin(self.state, "alpha/daily", self.log, by="hand"))
        self.assertEqual([r["result"] for r in self.job()["runs"]], ["running", "running", "lost"])
        job_runs.end(self.state, "alpha/daily", scheduled, 0, True)

    def test_a_lost_runs_output_ends_where_the_next_run_begins(self):
        job_runs.begin(self.state, "alpha/daily", self.log, by="hand")
        self.log.write_text("its half\n")
        rid = job_runs.begin(self.state, "alpha/daily", self.log, by="hand")
        job_runs.replaced(self.state, "alpha/daily", rid)
        self.ran("all good\n")
        lost = self.job()["runs"][2]
        self.assertEqual((lost["result"], lost["output"]["text"]), ("lost", "its half\n"))

    def test_a_reused_process_number_is_not_the_run(self):
        job_runs.begin(self.state, "alpha/daily", self.log, 10, proc="another boot's")
        self.assertEqual(self.job()["runs"][0]["result"], "lost")

    def test_a_record_that_cannot_be_read_counts_as_none(self):
        d = self.state / "job-runs"
        d.mkdir()
        for text in ("{", "[]", '{"runs": 3}', '{"runs": [1, {}]}'):
            (d / "alpha__daily.json").write_text(text)
            self.assertEqual(self.job()["runs"], [], text)
        self.ran("again\n")
        self.assertEqual(len(self.job()["runs"]), 1)

    def test_runs_under_the_projects_old_name(self):
        self.ran("old\n", name="was/daily")
        self.ran("new\n")
        self.assertEqual([r["output"]["text"] for r in self.job()["runs"]], ["new\n", "old\n"])
        both = {"alpha": self.entry, "was": {"name": "was"}}
        with mock.patch.object(hubconf, "projects", lambda: both):   # the name is another project's now
            self.assertEqual([r["output"]["text"] for r in self.job()["runs"]], ["new\n"])


class Agent(Base):
    ENTRY = {"name": "alpha", "jobs": [{"name": "daily", "kind": "agent", "prompt": "p", "at": "08:40"}]}

    def status(self, **kw) -> None:
        d = self.state / "agent-jobs" / "alpha-daily"
        d.mkdir(parents=True, exist_ok=True)
        (d / "status.json").write_text(json.dumps(kw))

    def test_its_command_only_starts_it(self):
        self.status(state="ok", started_at="2026-10-01T08:40:00+08:00", report="")
        self.ran("started in the background\n")
        run = self.job()["runs"][0]
        self.assertEqual(run["result"], "started", "never ok: the agent's own end isn't known")
        self.assertNotIn("agent", run, "an earlier run's status isn't this one's")

    def test_the_newest_runs_state_and_report(self):
        self.ran("started in the background\n")
        report = self.state / "agent-jobs" / "alpha-daily" / "2026-10-30-0840.md"
        report.parent.mkdir(parents=True)
        report.write_text("what it found\n")
        at = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
        self.status(state="failed", started_at=at, finished_at=at, error="no login", report=str(report))
        text = job_runs.report("alpha", "daily")[1]
        self.assertIn("what it found", text)
        self.assertIn("no login", text)


    def test_a_folder_the_job_can_write_opens_no_other_file(self):
        self.entry["enforce"] = {"sandbox": True}
        self.ran("started in the background\n")
        d, at = self.state / "agent-jobs" / "alpha-daily", datetime.datetime.now().astimezone().isoformat()
        d.mkdir(parents=True)
        secret = self.tmp / "2026-secret.md"
        secret.write_text("SECRET")
        (d / "2026-10-30.md").symlink_to(secret)
        (d / "2026-10-31.md").hardlink_to(secret)
        os.mkfifo(d / "2026-11-01.md")
        for report in (str(secret), "../../../2026-secret.md", "2026-10-30.md", "2026-10-31.md", "2026-11-01.md"):
            self.status(state="ok", started_at=at, report=report)
            job_runs.write_view("alpha", self.ws)
            self.assertNotIn(b"SECRET", (self.ws / job_runs.view_rel(self.ws, "alpha")).read_bytes(), report)
        (d / "status.json").unlink()
        os.mkfifo(d / "status.json")
        self.assertNotIn("agent", self.job()["runs"][0], "neither hangs nor is read")

    def test_a_status_left_running_is_not_running_for_ever(self):
        self.ran("started in the background\n")
        f = self.state / "job-runs" / "alpha__daily.json"
        old = (datetime.datetime.now() - datetime.timedelta(hours=job_runs.AGENT_LIMIT_H + 1)).isoformat()
        f.write_text(json.dumps({"runs": [{**job_runs.load(f.parent, "alpha/daily")[0], "started": old}]}))
        self.status(state="running", started_at=old)
        self.assertEqual(self.job()["runs"][0]["agent"]["state"], "lost")

    def test_a_job_that_stopped_itself_was_not_started(self):
        self.status(state="ok", started_at="2026-10-01T08:40:00+08:00")
        (self.state / "agent-jobs" / "alpha-daily" / "STOP").write_text("enough\n")
        self.ran("has stopped itself\n")
        self.assertEqual(self.job()["runs"][0]["agent"]["state"], "stopped")

    def test_an_event_jobs_result_is_its_own_and_its_report_is_shown(self):
        self.entry["jobs"][0]["trigger"] = {"events": ["merge.done"]}
        self.ran("")
        self.status(state="ok", started_at=datetime.datetime.now().astimezone().isoformat(), report="/x/2026-10-30.md")
        (self.state / "agent-jobs" / "alpha-daily" / "2026-10-30.md").write_text("the report\n")
        self.assertEqual(self.job()["runs"][0]["result"], "ok")
        self.assertIn("the report", job_runs.report("alpha", "daily")[1])


class Who(Base):
    def test_a_project_sees_only_its_own_jobs(self):
        self.ran("mine\n")
        self.assertEqual(job_runs.view("beta")["jobs"], [])
        self.assertFalse(job_runs.report("alpha", "beta/daily")[0])
        self.assertTrue(job_runs.report("alpha", "alpha/daily")[0])

    def test_a_sandboxed_project_reads_the_view_in_its_folder(self):
        self.entry["enforce"] = {"sandbox": True}
        self.assertFalse(job_runs.report("alpha")[0], "not written yet: said, never an empty list")
        self.ran("mine\n")
        job_runs.write_view("alpha", self.ws)
        f = self.ws / job_runs.view_rel(self.ws, "alpha")
        self.assertEqual(f.stat().st_mode & 0o777, 0o600)
        with mock.patch.object(job_runs, "view", side_effect=AssertionError("the platform's state is not in a sandbox")):
            self.assertIn("mine", job_runs.report("alpha", "daily")[1])
        before = f.stat().st_ino
        job_runs.write_view("alpha", self.ws)
        self.assertEqual(f.stat().st_ino, before, "not rewritten when nothing changed")
        f.write_text("{")
        self.assertFalse(job_runs.report("alpha")[0])

    def test_its_view_is_never_written_through_a_link(self):
        self.entry["enforce"] = {"sandbox": True}
        f = self.ws / job_runs.view_rel(self.ws, "alpha")
        f.parent.mkdir(parents=True)
        (self.tmp / "other").write_text("kept")
        f.symlink_to(self.tmp / "other")
        job_runs.write_view("alpha", self.ws)
        self.assertEqual((self.tmp / "other").read_text(), "kept")


class Scheduler(Base):
    def setUp(self):
        super().setUp()
        spec = importlib.util.spec_from_file_location("scheduler_job_runs", ROOT / "bin" / "scheduler.py")
        self.m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.m)
        self.m.RUNS_DIR, self.m.LOG_DIR = self.state / "runs", self.logs
        self.m.STATE_FILE, self.m.FAILING_FILE = self.state / "last-run.json", self.state / "failing.json"
        self.m.job_failed = lambda *a, **k: None

    def run_job(self, **kw) -> None:
        job = {"name": "alpha/daily", "project": "alpha", "command": "echo out; exit 3", "time": "08:40", **kw}
        self.m.run_job(job, None, {}, set(), NOW, "2026-10-30")

    def test_a_foreground_and_a_background_run(self):
        self.run_job()
        self.run_job(background=True)
        for _i in range(200):
            runs = self.job()["runs"]
            if len(runs) == 2 and "ended" in runs[0] and "exit" in (self.state / "runs" / "alpha__daily.json").read_text():
                break
            time.sleep(0.1)
        time.sleep(0.2)   # the background process's last log line
        self.assertEqual([(r["result"], r["exit"]) for r in runs], [("failed", 3)] * 2)
        self.assertTrue(all("out" in r["output"]["text"] for r in runs))

    def test_a_record_that_cannot_be_written_never_stops_a_job(self):
        (self.state / "job-runs").write_text("in the way")
        self.run_job(command="echo out")
        self.assertIn("out", self.log.read_text())
        self.assertIn("finished OK", (self.logs / "scheduler.log").read_text())
        self.assertIn("could not be recorded", (self.logs / "scheduler.log").read_text())

    def test_a_run_by_hand_ends_its_record(self):
        rid = job_runs.begin(self.state, "alpha/daily", self.log, by="hand")
        self.m.record_run("alpha/daily", 0)
        self.assertEqual(self.job()["runs"][0]["result"], "running", "a run whose record failed ends no other's")
        self.m.record_run("alpha/daily", 0, rid)
        self.assertEqual(self.job()["runs"][0]["result"], "ok")

    def test_schedulectl_run(self):
        ctl = script("schedulectl_job_runs", "schedulectl")
        (self.tmp / ".state").symlink_to(self.state)
        (self.tmp / ".logs").symlink_to(self.logs)
        job = {"name": "alpha/daily", "project": "alpha", "command": "echo by hand; exit 3", "time": "08:40"}
        got = []
        with mock.patch.multiple(ctl, HUB=self.tmp, all_jobs=lambda: [job], run_env=lambda j: {},
                                 _mark_ran_today=lambda n: None, edit_state=lambda f: None,
                                 scheduler_module=lambda: self.m, start=lambda *a: got.append(a)):
            with mock.patch.object(hubconf, "service_manager", lambda: None), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(ctl.cmd_run("alpha/daily"), 3)
            run = self.job()["runs"][0]
            self.assertEqual((run["by"], run["result"], run["output"]["text"]), ("hand", "failed", "by hand\n"))
            with mock.patch.object(hubconf, "service_manager", lambda: "launchd"):
                ctl.cmd_run("alpha/daily")
                self.assertIn(got[0][3], ctl.recorded("alpha/daily", job, got[0][3]))
                ctl.start = mock.Mock(side_effect=OSError("no"))
                with self.assertRaises(OSError):
                    ctl.cmd_run("alpha/daily")
        self.assertEqual([r["result"] for r in self.job()["runs"]], ["running", "failed"], "one not started leaves none")

    def test_dispatch_goes_on_when_a_view_cannot_be_written(self):
        hb, said = script("hubbus_job_runs", "hubbus"), []
        with mock.patch.object(hb, "log_once", lambda key, msg: said.append(msg)), \
                mock.patch.object(job_runs, "write_view", side_effect=OSError("disk full")):
            hb.write_job_runs("alpha", self.ws)
        self.assertIn("disk full", said[0])


class Session(unittest.TestCase):
    def test_a_sessions_permissions_allow_it(self):
        import policy
        self.assertIn("runs", policy.SESSION_SUBCOMMANDS)


if __name__ == "__main__":
    unittest.main()
