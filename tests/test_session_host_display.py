"""What the platform shows inside a session host (session_host_ports.display, docs/design/session-hosts.md step 4): each
project's open-letter count by its place in the host's sidebar, and the host's own notice when something new needs the
owner, counts and fixed words only; herdr's side against recorded answers.

    bin/py -m unittest tests.test_session_host_display
"""
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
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
        (self.tmp / "ws" / "a").mkdir(parents=True)
        (self.tmp / "ws" / "b").mkdir(parents=True)
        docs = {"a": {"paths": {"workspace": str(self.tmp / "ws" / "a")}},
                "b": {"paths": {"workspace": str(self.tmp / "ws" / "b")}}}
        for p in (mock.patch.object(hubconf, "STATE", self.tmp / "state"), mock.patch.object(shp, "ALLOW_TEST_ONLY", True),
                  mock.patch.object(hubconf, "projects", lambda: docs), mock.patch.object(hubconf, "lang_ui", lambda: "en"),
                  mock.patch.object(hubconf, "get", lambda k, d=None: ["fake"] if k == "session_hosts" else d)):
            p.start()
            self.addCleanup(p.stop)
        conformance.host_record(conformance.host_run("fake"))
        fake.PANES.extend([shp.HostPane("p1", cwd=str(self.tmp / "ws" / "a")),
                           shp.HostPane("p2", cwd=str(self.tmp / "ws" / "a")),
                           shp.HostPane("p3", cwd=str(self.tmp / "ws" / "b")),
                           shp.HostPane("p4", cwd=str(self.tmp / "elsewhere")),
                           shp.HostPane("p5", machine="laptop", cwd=str(self.tmp / "ws" / "a"))])

    def shown(self, cap):
        return [args for c, args in fake.SHOWN if c == cap]

    def test_each_projects_open_letters_by_its_panes(self):
        self.assertEqual(shp.display({"a": 3, "c": 9}, []), [])
        self.assertEqual(self.shown("annotate"), [(("p1", "p2"), shp.MAIL_KEY, "3"), (("p3",), shp.MAIL_KEY, None)],
                         "no letters takes the count away; a project with no panes and remote panes get nothing")

    def test_the_first_look_only_remembers_then_new_items_are_counted(self):
        shp.display({}, ["x1", "x2"])
        self.assertEqual(self.shown("notify"), [], "what was already there is not news")
        shp.display({}, ["x1", "x2"])
        self.assertEqual(self.shown("notify"), [])
        shp.display({}, ["x2", "x3", "x4"])
        self.assertEqual(self.shown("notify"), [("brunna", "2 new things need you")])
        shp.display({}, ["x2", "x3", "x4"])
        self.assertEqual(len(self.shown("notify")), 1, "once")

    def test_the_notice_never_carries_an_items_text_or_id(self):
        shp.display({}, [])
        shp.display({}, ["m12031142-secret-id"])
        self.assertNotIn("secret", json.dumps(self.shown("notify")))

    def test_a_host_that_shows_nothing_is_said_not_raised(self):
        shp.display({}, [])
        fake.NOTIFY_OFF = "notices are off"
        self.assertEqual(shp.display({}, ["n1"]), ["notices are off"])
        fake.BROKEN = True
        problems = shp.display({"a": 1}, ["n2"])
        self.assertTrue(any("can't be read" in p for p in problems))

    def test_a_host_not_checked_shows_nothing(self):
        shp.forget()
        with mock.patch.object(fake, "VERSION", "9.9.9"):
            problems = shp.display({"a": 1}, ["n1"])
        self.assertEqual(fake.SHOWN, [])
        self.assertTrue(problems)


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

    def test_annotate_sets_a_token_with_a_lifetime_on_each_workspace_once(self):
        herdr.annotate(["work/w3:p1", "work/w3:p2", "work/w4:p1"], "brunna_mail", "3")
        self.assertEqual(self.calls, [
            ["--session", "work", "workspace", "report-metadata", "w3", "--source", "brunna", "--token", "brunna_mail=3",
             "--ttl-ms", str(shp.ANNOTATE_TTL_S * 1000)],
            ["--session", "work", "workspace", "report-metadata", "w4", "--source", "brunna", "--token", "brunna_mail=3",
             "--ttl-ms", str(shp.ANNOTATE_TTL_S * 1000)]])

    def test_none_clears_it(self):
        herdr.annotate(["work/w3:p1"], "brunna_mail", None)
        self.assertEqual(self.calls[0][-2:], ["--clear-token", "brunna_mail"])

    def test_nothing_odd_reaches_the_command_line(self):
        for pane_ids, key, value in ((["--x/w3:p1", "work/--y", "w3:p1", None], "brunna_mail", "3"),):
            herdr.annotate(pane_ids, key, value)
        self.assertEqual(self.calls, [])
        for key, value in (("a=b", "3"), ("k", "3 --evil"), ("k", "x" * 40)):
            with self.assertRaises(shp.HostUnknown):
                herdr.annotate(["work/w3:p1"], key, value)

    def test_notices_off_is_said_in_fixed_words(self):
        why = herdr.notify("brunna", "2 new things need you")
        self.assertIn("ui.toast.delivery", why)
        self.assertIn(["--session", "work", "notification", "show", "brunna", "--body", "2 new things need you", "--sound",
                       "none"], self.calls)

    def test_notes_say_what_the_owner_can_set(self):
        self.assertEqual(len(herdr.notes()), 2)
        self.assertIn("$brunna_mail", herdr.notes()[0])
        self.assertEqual(shp.MAIL_KEY, "brunna_mail", "the note names the key annotate writes")


if __name__ == "__main__":
    unittest.main()
