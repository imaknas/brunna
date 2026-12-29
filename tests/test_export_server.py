"""The tools of a branch call whose agent has none of its own (bin/export_server.py), over the relay as the agent uses them, and
the profile its commands run under (policy.command_profile; macOS only: Linux refuses, tested too)."""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
sys.path.insert(1, str(ROOT / "tests"))
import agy_fake  # noqa: E402
import export_server  # noqa: E402
import hubconf  # noqa: E402
import isolation  # noqa: E402

CONFINED = isolation.test_refusal() is None


class Base(unittest.TestCase):
    def setUp(self):
        self.x = hubconf.delegate_copy("proj")
        self.addCleanup(shutil.rmtree, self.x.parent, ignore_errors=True)
        self.x.mkdir()
        (self.x.parent / "tmp").mkdir()
        (self.x / "a.txt").write_text("one\n")
        self.sock = self.x.parent / "s"


class Tools(Base):
    def setUp(self):
        super().setUp()
        self.s = export_server.ExportServer(self.x, self.sock)

    def test_reads_all_and_writes_all_but_gits_files(self):
        (self.x / "docs").mkdir()
        self.assertIn("one", self.s.call("read_file", {"path": "a.txt"})[1])
        for p in ("deep/er/new.txt", "docs/x.py", "AGENTS.md", ".env"):
            ok, said = self.s.call("write_file", {"path": p, "content": "x\n"})
            self.assertTrue(ok, f"{p}: {said}")
        for p in (".git/config", ".gitattributes", "docs/.GITignore", "../out.txt", "/etc/x"):
            self.assertFalse(self.s.call("write_file", {"path": p, "content": "x"})[0], p)

    def test_no_link_is_followed(self):
        (self.x / "l").symlink_to("/etc/hosts")
        self.assertFalse(self.s.call("read_file", {"path": "l"})[0])

    def test_unknown_tool_and_bad_command(self):
        self.assertFalse(self.s.call("nope", {})[0])
        self.assertFalse(self.s.call("run_command", {"command": 3})[0])


class Wire(Base):
    def relay(self):
        p = subprocess.Popen([sys.executable, "-I", "-S", str(ROOT / "bin" / "stdio_relay.py"), str(self.sock)],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(lambda: (p.stdin.close(), p.wait(10), p.stdout.close()))
        return p

    def say(self, p, **m):
        p.stdin.write(json.dumps({"jsonrpc": "2.0", **m}) + "\n")
        p.stdin.flush()

    def test_the_protocol(self):
        with export_server.ExportServer(self.x, self.sock):
            p = self.relay()
            self.say(p, id=1, method="initialize", params={"protocolVersion": "2025-03-26"})
            self.assertEqual(json.loads(p.stdout.readline())["result"]["protocolVersion"], "2025-03-26")
            self.say(p, method="notifications/initialized")
            self.say(p, id=2, method="tools/list")
            self.assertEqual({t["name"] for t in json.loads(p.stdout.readline())["result"]["tools"]},
                             {"read_file", "find_files", "search_files", "edit_file", "write_file", "run_command"})
            self.say(p, id="x", method="tools/call", params={"name": "read_file", "arguments": {"path": "a.txt"}})
            m = json.loads(p.stdout.readline())
            self.assertEqual((m["id"], m["result"]["isError"]), ("x", False))
            p.stdin.write("not json\n[1]\n")
            self.say(p, id=3, method="nope")
            self.assertEqual(json.loads(p.stdout.readline())["error"]["code"], -32700)
            self.assertEqual(json.loads(p.stdout.readline())["error"]["code"], -32601)
            self.assertEqual(os.stat(self.sock).st_mode & 0o777, 0o600)

    def test_a_line_too_long_closes(self):
        with mock.patch.object(export_server, "LINE_MAX", 100), export_server.ExportServer(self.x, self.sock):
            p = self.relay()
            p.stdin.write("x" * 300 + "\n")
            p.stdin.flush()
            self.assertEqual(p.stdout.readline(), "")

    def test_too_many_at_once_are_told_so(self):
        """And the take-back of one under way is still read."""
        with mock.patch.object(export_server, "AT_ONCE", 1), mock.patch.object(export_server.ExportServer, "call", self.until_gone), \
                export_server.ExportServer(self.x, self.sock):
            p = self.relay()
            for i in (1, 2):
                self.say(p, id=i, method="tools/call", params={"name": "read_file", "arguments": {}})
            m = json.loads(p.stdout.readline())
            self.assertEqual((m["id"], m["result"]["isError"]), (2, True))
            self.say(p, method="notifications/cancelled", params={"requestId": 1})
            m = json.loads(p.stdout.readline())
            self.assertEqual((m["id"], m["result"]["isError"]), (1, False))

    @staticmethod
    def until_gone(server, name, args, gone):
        gone.wait(20)
        return gone.is_set(), "x"

    def test_taken_back_or_closed_ends_the_command(self):
        """The command under way ends when the caller takes it back, and when the server closes."""
        ended, started = [], []

        def held(export, line, limit, check=None, env=None):
            started.append(line)
            try:
                while True:
                    check()
                    time.sleep(0.02)
            finally:
                ended.append(line)
        began = lambda: len(started)  # noqa: E731
        with mock.patch.object(export_server, "run_line", held):
            with export_server.ExportServer(self.x, self.sock):
                p = self.relay()
                self.say(p, id=7, method="tools/call", params={"name": "run_command", "arguments": {"command": "a"}})
                self.wait(lambda: began() == 1)
                self.say(p, method="notifications/cancelled", params={"requestId": 7})
                self.wait(lambda: ended == ["a"])
                self.say(p, id=8, method="tools/call", params={"name": "run_command", "arguments": {"command": "b"}})
                self.wait(lambda: began() == 2)
            self.assertEqual(ended, ["a", "b"], "closed only once nothing is under way")

    def wait(self, f):
        end = time.monotonic() + 10
        while not f():
            self.assertLess(time.monotonic(), end)
            time.sleep(0.02)


@unittest.skipUnless(CONFINED, "this machine's adapter can't render the profile")
class Commands(Base):
    def test_output_code_and_time(self):
        got = export_server.run_line(self.x, "echo hi; exit 3", 30)
        self.assertEqual((got["code"], got["text"]), (3, "hi\n"))
        self.assertEqual(export_server.run_line(self.x, "sleep 30", 1)["ended"], "time")

    def test_what_a_command_may_not_do(self):
        import conformance_antigravity as ca
        self.assertEqual(ca.command_profile(None).state, "pass")

    def test_git_files_in_a_folder_with_marks_in_its_name(self):
        """The deny is a pattern made of the export's path: whatever is in the name is matched as it is."""
        import policy
        import seatbelt
        odd = self.x.parent / "a+b (c).d-e" / "export"
        odd.mkdir(parents=True)
        spec = policy.command_profile(odd, self.x.parent / "tmp")
        prof = self.x.parent / "p.sb"
        prof.write_text(seatbelt.test_profile(spec))
        r = subprocess.run(isolation.test_argv(prof, ["/bin/sh", "-c", "echo x > agitation.txt; echo x > .gitignore; mkdir .Git; ls -A"]), cwd=odd,
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.stdout.split(), ["agitation.txt"])

    def test_a_detached_process_ends_with_the_command(self):
        got = export_server.run_line(self.x, "\"$P\" -c \"import subprocess; print(subprocess.Popen(['sleep','60'], start_new_session=True, "
                                             "stdout=subprocess.DEVNULL, cwd='/').pid, flush=True); import time; time.sleep(3)\"", 30,
                                     env={"P": sys.executable})
        self.assertEqual(got["code"], 0, got)
        agy_fake.gone(self, int(got["text"]))

    def test_the_key_is_the_same_for_two_exports(self):
        y = hubconf.delegate_copy("proj")
        self.addCleanup(shutil.rmtree, y.parent, ignore_errors=True)
        y.mkdir()
        self.assertEqual(export_server.profile_key(self.x), export_server.profile_key(y))

    def test_the_wall(self):
        import conformance_antigravity as ca
        import runtime_antigravity as ra
        ra.check_binary("/usr/bin/true")
        self.addCleanup(ra.check_binary, None)
        self.addCleanup(shutil.rmtree, pathlib.Path(os.path.realpath(hubconf.private_tmp())) / "w", ignore_errors=True)
        got = ca.wall(None)
        self.assertEqual(got.state, "pass", got)


@unittest.skipIf(CONFINED, "this machine can")
class Refused(Base):
    def test_never_run_unconfined(self):
        with self.assertRaises(OSError):
            export_server.run_line(self.x, "true", 5)


if __name__ == "__main__":
    unittest.main()
