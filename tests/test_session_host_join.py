"""The join (session_host_ports.join, docs/design/session-hosts.md step 3): a pane to one recorded session, only when the
operating system says that session's process (started when its record says) is in the foreground of the terminal held
by a shell the host's own server started, and not stopped; a host's claims only pick candidates; a session or terminal
two panes share is ambiguous. Shown as counts.

    bin/py -m unittest tests.test_session_host_join
"""
import os
import pathlib
import sys
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
import hubconf  # noqa: E402
import runtime_ports  # noqa: E402
import session_host_fake as fake  # noqa: E402
import session_host_ports as shp  # noqa: E402
from session_host_ports import HostPane, Proc  # noqa: E402

TTY = "ttys004"
SERVER = 1   # the fake host's server pid


def rec(pid):
    return {"pid": pid, "start": f"s{pid}", "runtime": "claude"}


class Join(unittest.TestCase):
    def setUp(self):
        fake.reset()
        self.addCleanup(fake.reset)
        self.shells, self.procs, self.starts = {}, {}, None
        for p in (mock.patch.object(shp, "call", self.call),
                  mock.patch.object(shp, "processes", lambda pids: dict(self.procs)),
                  mock.patch.object(shp, "commands", lambda pids: {SERVER: "fake-server", 2: "zsh"}),
                  mock.patch.object(runtime_ports, "process_starts",
                                    lambda pids, strict=False: self.starts if self.starts is not None
                                    else {p: f"s{p}" for p in pids}),
                  mock.patch.object(hubconf, "lang_ui", lambda: "en")):
            p.start()
            self.addCleanup(p.stop)

    def call(self, name, cap, fn, pane_id, deadline=None):
        return self.shells.get(pane_id), None

    def pane(self, pid="p1", shell=100, **kw):
        self.shells[pid] = shell
        return HostPane(pid, cwd="/w", **{"claimed_kind": "claude", **kw})

    def run_(self, panes, sessions, deadline=None):
        return [(p.pane_id, state, sid) for p, state, sid in shp.join("fake", panes, sessions, deadline)]

    def test_the_session_in_the_foreground_of_the_panes_terminal_is_joined(self):
        self.procs = {100: Proc(TTY, 100, 200, False, SERVER), 200: Proc(TTY, 200, 200, False, 100)}
        got = self.run_([self.pane()], {"s1": rec(200), "s2": rec(999)})
        self.assertEqual(got, [("p1", "joined", "s1")])

    def test_a_claimed_session_must_still_pass_the_os_check(self):
        self.procs = {100: Proc(TTY, 100, 100, False, SERVER), 300: Proc("ttys009", 300, 300, False, 1)}
        got = self.run_([self.pane(claimed_session="s3")], {"s3": rec(300)})
        self.assertEqual(got, [("p1", "unverified", None)], "a session on another terminal is never this pane's")

    def test_a_shell_the_hosts_server_didnt_start_is_not_its_panes(self):
        # the host names some other terminal's shell: an iTerm tab, say, with a session in front
        self.procs = {100: Proc(TTY, 100, 200, False, 2), 200: Proc(TTY, 200, 200, False, 100)}
        self.assertEqual(self.run_([self.pane()], {"s1": rec(200)}), [("p1", "unverified", None)])

    def test_a_stopped_or_background_session_is_not_joined(self):
        self.procs = {100: Proc(TTY, 100, 100, False, SERVER), 200: Proc(TTY, 200, 100, True, 100)}
        self.assertEqual(self.run_([self.pane()], {"s1": rec(200)}), [("p1", "unverified", None)])
        self.procs[200] = Proc(TTY, 200, 100, False, 100)   # not the foreground group
        self.assertEqual(self.run_([self.pane()], {"s1": rec(200)}), [("p1", "unverified", None)])

    def test_a_reused_pid_is_not_the_session(self):
        self.procs = {100: Proc(TTY, 100, 200, False, SERVER), 200: Proc(TTY, 200, 200, False, 100)}
        self.starts = {200: "another start"}
        self.assertEqual(self.run_([self.pane()], {"s1": rec(200)}), [("p1", "unverified", None)])

    def test_two_in_the_foreground_are_ambiguous(self):
        self.procs = {100: Proc(TTY, 100, 200, False, SERVER), 200: Proc(TTY, 200, 200, False, 100),
                      201: Proc(TTY, 200, 200, False, 200)}
        self.assertEqual(self.run_([self.pane()], {"s1": rec(200), "s2": rec(201)}), [("p1", "ambiguous", None)])

    def test_two_panes_on_one_terminal_are_both_ambiguous(self):
        # a host that names the same shell for two panes (a bug, or a forged answer)
        self.procs = {100: Proc(TTY, 100, 200, False, SERVER), 200: Proc(TTY, 200, 200, False, 100)}
        got = self.run_([self.pane("p1", 100), self.pane("p2", 100)], {"s1": rec(200)})
        self.assertEqual(got, [("p1", "ambiguous", None), ("p2", "ambiguous", None)])

    def test_no_terminal_joins_nothing(self):
        for none in ("??", "?", "-"):
            self.procs = {100: Proc(none, 100, 200, False, SERVER), 200: Proc(none, 200, 200, False, 100)}
            self.assertEqual(self.run_([self.pane()], {"s1": rec(200)}), [("p1", "unverified", None)], none)

    def test_a_shell_pane_is_not_asked(self):
        shell = HostPane("p9", cwd="/w")
        self.assertEqual(self.run_([shell], {"s1": rec(200)}), [("p9", "none", None)])
        self.assertNotIn("p9", self.shells)

    def test_remote_panes_are_never_joined(self):
        p = HostPane("p1", machine="laptop", claimed_kind="claude")
        self.assertEqual(self.run_([p], {"s1": rec(200)}), [("p1", "none", None)])

    def test_the_os_unreadable_joins_nothing(self):
        def broken(pids):
            raise OSError
        with mock.patch.object(shp, "processes", broken):
            self.assertEqual(self.run_([self.pane()], {"s1": rec(200)}), [("p1", "unverified", None)])

    def test_past_the_deadline_nothing_partial(self):
        with self.assertRaises(shp.OutOfTime):
            self.run_([self.pane()], {"s1": rec(200)}, deadline=time.monotonic() - 1)


class Counts(unittest.TestCase):
    def test_out_of_time_or_a_broken_join_is_said_not_counted(self):
        import json
        with mock.patch.object(shp, "capabilities", lambda n: {"panes", "join"}), \
                mock.patch.object(runtime_ports, "open_sessions", lambda: {}), \
                mock.patch.object(hubconf, "lang_ui", lambda: "en"):
            with mock.patch.object(shp, "join", side_effect=shp.OutOfTime()):
                self.assertEqual(shp._joins("fake", [], None), (None, "matching panes to sessions didn't finish in time"))
            with mock.patch.object(shp, "join", side_effect=KeyError("pane text")):
                got = shp._joins("fake", [], None)
            self.assertIn("KeyError", got[1])
            self.assertNotIn("pane text", json.dumps(got))
            with mock.patch.object(runtime_ports, "open_sessions", side_effect=runtime_ports.SessionsUnknown()):
                self.assertEqual(shp._joins("fake", [], None)[1], "the platform's session records can't be read now")


class Processes(unittest.TestCase):
    def test_reads_this_process(self):
        got = shp.processes([os.getpid(), 0, -1, True, "x"])
        self.assertEqual(list(got), [os.getpid()])
        self.assertIsInstance(got[os.getpid()], Proc)
        self.assertEqual(got[os.getpid()].ppid, os.getppid())

    def test_reads_command_lines(self):
        self.assertIn(os.getpid(), shp.commands([os.getpid()]))


if __name__ == "__main__":
    unittest.main()
