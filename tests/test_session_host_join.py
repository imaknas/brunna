"""The join (session_host_ports.join, docs/design/session-hosts.md step 3): a pane to one recorded session, only when the
operating system says that session's process is in the foreground of the pane's terminal and not stopped; a host's
claims only pick candidates. Shown as counts.

    bin/py -m unittest tests.test_session_host_join
"""
import pathlib
import sys
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
import hubconf  # noqa: E402
import session_host_fake as fake  # noqa: E402
import session_host_ports as shp  # noqa: E402
from session_host_ports import HostPane, Proc  # noqa: E402

TTY = "ttys004"


class Join(unittest.TestCase):
    def setUp(self):
        fake.reset()
        self.addCleanup(fake.reset)
        self.shells = {}
        self.procs = {}
        for p in (mock.patch.object(shp, "call", self.call), mock.patch.object(shp, "processes", lambda pids: dict(self.procs)),
                  mock.patch.object(hubconf, "lang_ui", lambda: "en")):
            p.start()
            self.addCleanup(p.stop)

    def call(self, name, cap, fn, pane_id, deadline=None):
        return self.shells.get(pane_id), None

    def pane(self, pid="p1", shell=100, **kw):
        self.shells[pid] = shell
        return HostPane(pid, cwd="/w", **{"claimed_kind": "claude", **kw})

    def run_(self, panes, sessions):
        return [(p.pane_id, state, sid) for p, state, sid in shp.join("fake", panes, sessions)]

    def test_the_session_in_the_foreground_of_the_panes_terminal_is_joined(self):
        self.procs = {100: Proc(TTY, 100, 200, False), 200: Proc(TTY, 200, 200, False)}
        got = self.run_([self.pane()], {"s1": {"pid": 200}, "s2": {"pid": 999}})
        self.assertEqual(got, [("p1", "joined", "s1")])

    def test_a_claimed_session_must_still_pass_the_os_check(self):
        self.procs = {100: Proc(TTY, 100, 100, False), 300: Proc("ttys009", 300, 300, False)}
        got = self.run_([self.pane(claimed_session="s3")], {"s3": {"pid": 300}})
        self.assertEqual(got, [("p1", "unverified", None)], "a session on another terminal is never this pane's")

    def test_a_stopped_or_background_session_is_not_joined(self):
        self.procs = {100: Proc(TTY, 100, 100, False), 200: Proc(TTY, 200, 100, True)}
        self.assertEqual(self.run_([self.pane()], {"s1": {"pid": 200}}), [("p1", "unverified", None)])
        self.procs[200] = Proc(TTY, 200, 100, False)   # not the foreground group
        self.assertEqual(self.run_([self.pane()], {"s1": {"pid": 200}}), [("p1", "unverified", None)])

    def test_two_in_the_foreground_are_ambiguous(self):
        self.procs = {100: Proc(TTY, 100, 200, False), 200: Proc(TTY, 200, 200, False), 201: Proc(TTY, 200, 200, False)}
        self.assertEqual(self.run_([self.pane()], {"s1": {"pid": 200}, "s2": {"pid": 201}}), [("p1", "ambiguous", None)])

    def test_no_terminal_joins_nothing(self):
        self.procs = {100: Proc("??", 100, 0, False), 200: Proc("??", 200, 0, False)}
        self.assertEqual(self.run_([self.pane()], {"s1": {"pid": 200}}), [("p1", "unverified", None)])

    def test_a_shell_pane_is_not_asked(self):
        shell = HostPane("p9", cwd="/w")
        self.assertEqual(self.run_([shell], {"s1": {"pid": 200}}), [("p9", "none", None)])
        self.assertNotIn("p9", self.shells)

    def test_remote_panes_are_never_joined(self):
        p = HostPane("p1", machine="laptop", claimed_kind="claude")
        self.assertEqual(self.run_([p], {"s1": {"pid": 200}}), [("p1", "none", None)])

    def test_the_os_unreadable_joins_nothing(self):
        def broken(pids):
            raise OSError
        with mock.patch.object(shp, "processes", broken):
            self.assertEqual(self.run_([self.pane()], {"s1": {"pid": 200}}), [("p1", "unverified", None)])


class Processes(unittest.TestCase):
    def test_reads_this_process(self):
        import os
        got = shp.processes([os.getpid(), 0, -1, True, "x"])
        self.assertEqual(list(got), [os.getpid()])
        self.assertIsInstance(got[os.getpid()], Proc)


if __name__ == "__main__":
    unittest.main()
