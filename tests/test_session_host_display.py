"""What the platform shows inside a session host (session_host_ports.display, docs/design/session-hosts.md steps 4 and
6): each project's open-letter count by its place in the host's sidebar (projects sharing a place added up), the host's
own notice when something new needs the owner, and a fixed word on the pane of a session the platform answers mail for
in the background; counts and fixed words only, nothing lost to a slow host or an unreadable tick; herdr's side against
recorded answers.

    bin/py -m unittest tests.test_session_host_display
"""
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
import conformance  # noqa: E402
import hubconf  # noqa: E402
import session_host_fake as fake  # noqa: E402
import session_host_herdr as herdr  # noqa: E402
import session_host_ports as shp  # noqa: E402


class Display(unittest.TestCase):
    def setUp(self):
        fake.reset()
        self.addCleanup(fake.reset)
        shp.forget()
        self.addCleanup(shp.forget)
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        for p in (mock.patch.object(hubconf, "STATE", self.tmp / "state"), mock.patch.object(shp, "ALLOW_TEST_ONLY", True),
                  mock.patch.object(hubconf, "lang_ui", lambda: "en"),
                  mock.patch.object(hubconf, "get", lambda k, d=None: ["fake"] if k == "session_hosts" else d)):
            p.start()
            self.addCleanup(p.stop)
        conformance.host_record(conformance.host_run("fake"))
        # this tick's look (pane_counts' looked): p1, p2 in a; p3 in b; p4 outside any project
        self.looked = {"fake": {"projects": {"p1": "a", "p2": "a", "p3": "b", "p4": None},
                                "joined": {"p1": ("joined", "s1"), "p3": ("joined", "s3"), "p2": ("none", None)}}}

    def shown(self, cap):
        return [args for c, args in fake.SHOWN if c == cap]

    def show(self, letters=None, needs=None, resuming=None, deadline=None):
        return shp.display(self.looked, letters, needs, resuming, deadline)

    def test_each_projects_open_letters_by_its_panes(self):
        self.assertEqual(self.show(letters={"a": 3, "c": 9}), [])
        self.assertEqual(self.shown("annotate"), [((((("p1", "p2"), 3), (("p3",), 0))), shp.MAIL_KEY, ())])
        self.show(letters={"a": 0})
        self.assertEqual(self.shown("annotate")[-1][2], ("p1",), "what was set last time is handed back to clear")

    def test_letters_unreadable_this_tick_leave_the_counts_alone(self):
        self.show(letters={"a": 3})
        self.show(letters=None)
        self.assertEqual(len(self.shown("annotate")), 1)

    def test_the_first_look_only_remembers_then_new_items_are_counted_once(self):
        self.show(needs=["x1", "x2"])
        self.show(needs=["x1", "x2"])
        self.assertEqual(self.shown("notify"), [])
        self.show(needs=["x2", "x3", "x4"])
        self.assertEqual(self.shown("notify"), [("brunna", "2 new things need you")])
        self.show(needs=["x2", "x3", "x4"])
        self.assertEqual(len(self.shown("notify")), 1)

    def test_items_unreadable_this_tick_are_no_news_next_tick(self):
        self.show(needs=["x1"])
        self.show(needs=None)   # needs_you() failed: never "nothing needs you"
        self.show(needs=["x1"])
        self.assertEqual(self.shown("notify"), [])

    def test_a_notice_not_delivered_is_tried_again(self):
        self.show(needs=[])
        with mock.patch.object(fake, "notify", side_effect=TimeoutError()):
            problems = self.show(needs=["x1"])
        self.assertTrue(problems)
        self.show(needs=["x1"])
        self.assertEqual(self.shown("notify"), [("brunna", "1 new thing needs you")])

    def test_notices_off_moves_on_and_is_said(self):
        self.show(needs=[])
        fake.NOTIFY_OFF = "notices are off"
        self.assertEqual(self.show(needs=["x1"]), ["notices are off"])
        self.assertEqual(shp.last_problems(), ["notices are off"], "kept for doctor")
        fake.NOTIFY_OFF = None
        self.show(needs=["x1"])
        self.assertEqual(len(self.shown("notify")), 1, "not asked again for the same item")

    def test_the_notice_carries_only_a_count(self):
        self.show(needs=[])
        self.show(needs=["m12031142-secret-id", "x-other"])
        body = json.dumps(self.shown("notify"))
        self.assertNotIn("secret", body)
        self.assertIn("2 new", body)

    def test_a_session_answered_in_the_background_is_shown_on_its_own_pane_and_taken_away(self):
        self.show(resuming={"s1": 1, "s9": 2})
        self.assertEqual(self.shown("report"), [("p1", shp.RUN_KEY, shp.RUN_MAIL)], "only a joined pane's session")
        self.show(resuming={"s1": 1})
        self.assertEqual(len(self.shown("report")), 1, "set once, not every tick")
        self.show(resuming=None)
        self.assertEqual(len(self.shown("report")), 1, "unreadable: left as it was")
        self.show(resuming={})
        self.assertEqual(self.shown("report")[-1], ("p1", shp.RUN_KEY, None), "taken away when the fork is done")

    def test_past_the_deadline_nothing_is_started(self):
        self.show(needs=[])
        problems = self.show(letters={"a": 1}, needs=["x"], resuming={"s1": 1}, deadline=time.monotonic() - 1)
        self.assertEqual(fake.SHOWN, [])
        self.assertTrue(all("in time" in p for p in problems))

    def test_a_host_that_isnt_read_or_checked_shows_nothing(self):
        fake.BROKEN = True
        self.assertEqual(shp.display({}, {"a": 1}, ["n2"], {"s1": 1}), [])
        self.assertEqual(fake.SHOWN, [], "no look at the host this tick: nothing is shown in it")
        shp.forget()
        with mock.patch.object(fake, "VERSION", "9.9.9"):
            self.assertTrue(self.show(letters={"a": 1}, needs=["n1"]))
        self.assertEqual(fake.SHOWN, [])

    def test_a_pane_gone_since_is_never_written_to(self):
        self.show(resuming={"s1": 1})
        self.looked["fake"]["projects"].pop("p1")   # closed, or moved (its id changed)
        self.looked["fake"]["joined"].pop("p1")
        self.show(resuming={})
        self.assertEqual(self.shown("report"), [("p1", shp.RUN_KEY, shp.RUN_MAIL)], "no clear to a pane that's gone")
        state = json.loads((self.tmp / "state" / "session-hosts" / "shown.json").read_text())
        self.assertEqual(state["fake"]["reported"], [])

    def test_a_corrupt_state_file_is_never_trusted(self):
        (self.tmp / "state" / "session-hosts").mkdir(parents=True)
        (self.tmp / "state" / "session-hosts" / "shown.json").write_text(json.dumps(
            {"fake": {"needs": "x1", "reported": "p1", "annotated": [3, "p1"]}}))
        self.assertEqual(self.show(letters={"a": 1}, needs=["x1"], resuming={}), [])
        self.assertEqual(self.shown("report"), [], "a string is not a list of panes")
        self.assertEqual(self.shown("annotate")[0][2], ("p1",), "only the strings of what was stored")
        self.assertEqual(self.shown("notify"), [], "unreadable needs: a first look")

    def test_what_broke_is_kept_for_doctor(self):
        with mock.patch.object(shp, "configured", side_effect=[["fake"], RuntimeError("x")]):
            problems = self.show(needs=["x1"])
        self.assertTrue(any("broke" in p for p in problems))
        self.assertEqual(shp.last_problems(), problems)

    def test_one_run_at_a_time(self):
        import fcntl
        (self.tmp / "state" / "session-hosts").mkdir(parents=True)
        with open(self.tmp / "state" / "session-hosts" / ".lock", "w") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            self.assertEqual(self.show(letters={"a": 1}), [])
        self.assertEqual(fake.SHOWN, [])

    def test_a_host_no_longer_in_use_is_forgotten(self):
        self.show(needs=["x1"])
        with mock.patch.object(hubconf, "get", lambda k, d=None: [] if k == "session_hosts" else d):
            shp.display({}, None, None)
        self.assertEqual(json.loads((self.tmp / "state" / "session-hosts" / "shown.json").read_text()), {})


class HerdrDisplay(unittest.TestCase):
    def setUp(self):
        self.calls = []

        def run(argv, **kw):
            self.calls.append(argv[1:])
            out = {"id": "x", "result": {"type": "notification_show", "shown": False, "reason": "disabled"}} \
                if "notification" in argv else ({"sessions": [{"name": "work", "running": True}]}
                                                if argv[1:4] == ["session", "list", "--json"] else {})
            return subprocess.CompletedProcess(argv, 0, json.dumps(out), "")
        for p in (mock.patch.object(herdr, "_exe", lambda: "/opt/bin/herdr"), mock.patch.object(herdr.subprocess, "run", run),
                  mock.patch.object(hubconf, "lang_ui", lambda: "en")):
            p.start()
            self.addCleanup(p.stop)

    def token(self, ws, n):
        return ["--session", "work", "workspace", "report-metadata", ws, "--source", "brunna", "--token", f"brunna_mail={n}",
                "--ttl-ms", str(shp.ANNOTATE_TTL_S * 1000)]

    def test_projects_sharing_a_workspace_add_up(self):
        placed = herdr.annotate([(["work/w3:p1", "work/w4:p1"], 3), (["work/w3:p2"], 0), (["work/w3:p9"], 2)],
                                "brunna_mail", [])
        self.assertEqual(self.calls, [self.token("w3", 5), self.token("w4", 3)])
        self.assertEqual(placed, {"placed": ["work/w3", "work/w4"], "failed": 0})

    def test_a_place_set_before_and_now_at_zero_is_cleared_once(self):
        placed = herdr.annotate([(["work/w3:p1"], 0)], "brunna_mail", ["work/w3", "--evil/w9", "work/x", "work/w8"])
        self.assertEqual(self.calls, [["--session", "work", "workspace", "report-metadata", "w3", "--source", "brunna",
                                       "--clear-token", "brunna_mail"]],
                         "a place holding no pane now (closed: w8) is left to its lifetime, never written to")
        self.assertEqual(placed, {"placed": [], "failed": 0})

    def test_a_place_that_cant_be_written_doesnt_stop_the_others(self):
        def run(argv, **kw):
            self.calls.append(argv[1:])
            rc = 1 if "w3" in argv else 0   # herdr: workspace_not_found
            return subprocess.CompletedProcess(argv, rc, "{}", "")
        with mock.patch.object(herdr.subprocess, "run", run):
            got = herdr.annotate([(["work/w3:p1"], 2), (["work/w4:p1"], 1), (["work/w5:p1"], 0)], "brunna_mail",
                                 ["work/w5"])
        self.assertEqual(got, {"placed": ["work/w4"], "failed": 1})
        self.assertEqual(len(self.calls), 3, "w3 failed, w4 set, w5 cleared")

    def test_nothing_odd_reaches_the_command_line(self):
        herdr.annotate([(["--x/w3:p1", "work/--y", "w3:p1", None], 3), (None, 1)], "brunna_mail", None)
        self.assertEqual(self.calls, [])
        with self.assertRaises(shp.HostUnknown):
            herdr.annotate([(["work/w3:p1"], 1)], "a=b", [])

    def test_report_sets_a_token_on_one_pane_never_its_agent_state(self):
        herdr.report("work/w3:p1", "brunna_run", "mail")
        herdr.report("work/w3:p1", "brunna_run", None)
        self.assertEqual(self.calls, [
            ["--session", "work", "pane", "report-metadata", "w3:p1", "--source", "brunna", "--token", "brunna_run=mail",
             "--ttl-ms", str(shp.ANNOTATE_TTL_S * 1000)],
            ["--session", "work", "pane", "report-metadata", "w3:p1", "--source", "brunna", "--clear-token", "brunna_run"]])
        self.assertFalse(any("report-agent" in c for call in self.calls for c in call))
        for bad in ("w3:p1", "work/--x", "--s/w3:p1"):
            with self.assertRaises(shp.HostUnknown):
                herdr.report(bad, "brunna_run", "mail")
        for key, value in (("a=b", "x"), ("k", "x --evil"), ("k", "x" * 40)):
            with self.assertRaises(shp.HostUnknown):
                herdr.report("work/w3:p1", key, value)

    def test_notices_off_is_said_in_fixed_words(self):
        why = herdr.notify("brunna", "2 new things need you")
        self.assertIn("ui.toast.delivery", why)
        self.assertIn(["--session", "work", "notification", "show", "brunna", "--body", "2 new things need you", "--sound",
                       "none"], self.calls)

    def test_notes_say_what_the_owner_can_set(self):
        notes = herdr.notes()
        self.assertEqual(len(notes), 3)
        self.assertIn("$" + shp.MAIL_KEY, notes[0])
        self.assertIn("$" + shp.RUN_KEY, notes[2])


if __name__ == "__main__":
    unittest.main()


sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import test_mailbox_wake as tmw  # noqa: E402


class Resuming(tmw.Harness):
    """hubbus resuming(): the sessions the platform answers mail for in a background fork now."""

    def resume(self, mid, sid, minutes_ago=0):
        import datetime
        r = self.m.get_message(self.c, mid)
        self.c.execute("BEGIN IMMEDIATE")
        self.m.claim(self.c, [r], "resume", session=sid, run="r1")
        self.c.execute("COMMIT")
        if minutes_ago:
            ts = self.m.iso(self.m.now() - datetime.timedelta(minutes=minutes_ago))
            self.c.execute("UPDATE events SET ts=? WHERE id=?", (ts, f"{mid}:delivered:resume"))
            self.c.commit()

    def test_a_fork_running_counts_until_its_letter_is_answered(self):
        self.send("m1", "proj", "question", to_session="S1")
        self.send("m2", "proj", "question", to_session="S1")
        self.resume("m1", "S1")
        self.resume("m2", "S1")
        self.assertEqual(self.m.resuming(self.c), {"S1": 2})
        self.c.execute("BEGIN IMMEDIATE")
        self.m.publish(self.c, "m1:done", "message.done", "proj", "proj", "m1", {"note": "x"})
        self.c.execute("COMMIT")
        self.assertEqual(self.m.resuming(self.c), {"S1": 1})

    def test_one_past_its_time_or_handed_to_a_handler_doesnt(self):
        self.send("m1", "proj", "question", to_session="S1")
        self.resume("m1", "S1", minutes_ago=self.m.RESUME_TIMEOUT_MIN + 1)
        self.send("m2", "proj", "question", to_session="S2")
        self.resume("m2", "S2")
        self.c.execute("BEGIN IMMEDIATE")
        self.m.claim(self.c, [self.m.get_message(self.c, "m2")], "handler")   # the fork couldn't start
        self.c.execute("COMMIT")
        self.assertEqual(self.m.resuming(self.c), {})
