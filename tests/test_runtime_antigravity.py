"""The Antigravity adapter (bin/runtime_antigravity.py; docs/design/runtime-antigravity.md) with a stand-in agy: what a run
starts, what counts as done, what is left of it, what it refuses to do, and how a version is installed. The wall itself is
conformance's (conformance_antigravity.wall) and tests/test_export_server.py's."""
import hashlib
import io
import json
import os
import pathlib
import shutil
import sys
import tarfile
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "bin"), str(ROOT / "tests")]
import agy_fake  # noqa: E402
import hubconf  # noqa: E402
import isolation  # noqa: E402
import runtime_antigravity as ra  # noqa: E402
import runtime_ports  # noqa: E402

_LANG = mock.patch.dict(os.environ, {"AGENT_HUB_LANG_UI": "en", "BRUNNA_LANG_UI": "en"})   # the assertions read the English texts


def setUpModule():
    _LANG.start()


def tearDownModule():
    _LANG.stop()


SPEC = {"shape": "agent", "works_in": "export", "restricted": True, "prompts": "none", "tool_servers": "none"}


def no_wall(test):
    """The run itself without the machine's sandbox: what these tests are about is the same with it."""
    for name, f in (("wall_render", lambda spec: (".txt", json.dumps(spec, default=str))), ("test_argv", lambda prof, argv: argv)):
        p = mock.patch.object(isolation, name, f)
        p.start()
        test.addCleanup(p.stop)


class Runs(unittest.TestCase):
    def setUp(self):
        self.d = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)
        self.home = self.d / "home"
        self.token = agy_fake.sign_in(self.home)
        self.x = hubconf.delegate_copy("proj")
        self.addCleanup(shutil.rmtree, self.x.parent, ignore_errors=True)
        self.x.mkdir()
        (self.x.parent / "tmp").mkdir()
        (self.x / "a.txt").write_text("one\n")
        no_wall(self)
        for p in (mock.patch.object(ra, "_HOME", self.home), mock.patch.object(ra, "branch_refusal", lambda exe: None)):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(ra.check_binary, None)

    def go(self, timeout=30, marked=True, model=None, **conf):
        self.note = self.d / "note.json"
        ra.check_binary(str(agy_fake.write(self.d, note=str(self.note), **conf)))
        env = {**os.environ, "GEMINI_API_KEY": "k", **({"HUB_DELEGATE_EXPORT": str(self.x)} if marked else {}),
               "HUB_DELEGATE_LOG": str(self.d / "agent.jsonl")}
        (self.d / "agent.jsonl").unlink(missing_ok=True)
        return ra.run(runtime_ports.Task(point="project-branch", prompt="do it", spec=SPEC, cwd=str(self.x), env=env, model=model,
                                         timeout_s=timeout))

    def test_a_run_and_its_tools(self):
        r = self.go(model="m1", calls=[["read_file", {"path": "a.txt"}],
                                       ["edit_file", {"path": "a.txt", "old_text": "one", "new_text": "two"}],
                                       ["write_file", {"path": ".gitattributes", "content": "x"}]])
        self.assertTrue(r.ok, r.error)
        self.assertFalse(r.cut)
        self.assertIn('"result"', (self.d / "agent.jsonl").read_text(), "what it did, for the call's record")
        self.assertIn("one", json.loads(r.text)[0])
        self.assertEqual((self.x / "a.txt").read_text(), "two\n")
        self.assertFalse((self.x / ".gitattributes").exists())
        self.assertEqual((r.models, r.session_id, r.turns, r.input_tokens, r.output_tokens, r.cache_read_tokens, r.cost_usd),
                         (("gemini-fake",), "c1", 3, 10, 5, 2, None))
        said = json.loads(self.note.read_text())
        self.assertNotIn("GEMINI_API_KEY", said["env"], "a run's environment is made from nothing")
        self.assertEqual(said["env"]["HOME"], os.path.realpath(self.home))
        self.assertTrue(said["brief"].endswith("do it"))
        self.assertNotIn("do it", " ".join(said["argv"]), "the brief is on stdin, not where other processes read it")
        self.assertNotEqual(os.path.realpath(said["cwd"]), os.path.realpath(self.x))
        settings = json.loads(said["argv"][said["argv"].index("--settings") + 1])
        self.assertEqual(settings["permissions"], {"deny": list(ra.OWN_TOOLS_DENIED), "allow": ["mcp(*)"]})
        self.assertIs(settings["useG1Credits"], False)

    def test_nothing_of_a_run_stays_and_the_login_does(self):
        self.assertTrue(self.go(answer="done").ok)
        left = [str(p.relative_to(self.home)) for p in self.home.rglob("*") if p.is_file()]
        self.assertEqual(sorted(left), [".gemini/antigravity-cli/antigravity-oauth-token", ".gemini/config/mcp_config.json"])
        self.assertEqual(self.token.read_text(), "contract-token")

    def test_only_a_whole_answer_counts(self):
        for conf, said in (({"answer": ""}, "empty"), ({"answer": "x", "status": "ERROR", "error": "boom"}, "boom"),
                           ({"answer": "x", "error": "contradicts"}, "contradicts"),
                           ({"answer": "x", "code": 1}, "exit 1"), ({"answer": "x", "cut": True}, "no result"),
                           ({"answer": "x", "reason": "interrupted"}, "interrupted"), ({"before": "no such model"}, "no such model")):
            with self.subTest(conf):
                r = self.go(**conf)
                self.assertFalse(r.ok)
                self.assertIn(said, r.error)
                self.assertTrue(r.started and r.cut)

    def test_time_up(self):
        with mock.patch.object(ra, "GRACE_S", 1):
            t = time.monotonic()
            r = self.go(timeout=2, answer="late", sleep=60)
        self.assertFalse(r.ok)
        self.assertIn("ran out of time", r.error)
        self.assertLess(time.monotonic() - t, 20)

    def test_a_success_outside_the_stream_is_none(self):
        self.assertFalse(ra.read_result(0, json.dumps({"status": "SUCCESS", "response": "x"}), "", "")["ok"])

    def test_one_run_at_a_time(self):
        with ra.held_home(time.monotonic() + 5):
            r = self.go(timeout=2, answer="x")
        self.assertFalse(r.ok or r.started)
        self.assertIn("held the login", r.error)

    def test_refusals_start_nothing(self):
        self.assertFalse(self.go(marked=False, answer="x").started)
        self.token.write_text("")
        r = self.go(answer="x")
        self.assertFalse(r.started)
        self.assertTrue(ra.is_login_error(r.error))
        self.assertFalse(self.note.exists())

    def test_only_a_branch_calls_point(self):
        import yaml
        points = yaml.safe_load((ROOT / "contracts" / "llm-points.yaml").read_text())["points"]
        self.assertEqual([p for p, s in points.items() if not ra.point_refusal(p, s)], ["project-branch"])


class Home(unittest.TestCase):
    """The login's home between runs: only the login stays, and a link in the way is refused, never followed."""

    def setUp(self):
        self.d = pathlib.Path(os.path.realpath(tempfile.mkdtemp()))
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)
        self.home, self.other = self.d / "home", self.d / "user"
        agy_fake.sign_in(self.home)
        (self.home / ra.CONFIG).mkdir()
        (self.other / ra.STATE / "brain").mkdir(parents=True)
        (self.other / ra.CONFIG).mkdir()
        p = mock.patch.object(ra, "_HOME", self.home)
        p.start()
        self.addCleanup(p.stop)

    def hold(self):
        with ra.held_home(time.monotonic() + 5):
            pass

    def test_all_but_the_login_goes(self):
        state = self.home / ra.STATE
        for n in ("settings.json", "GEMINI.md", "something-new/x", ra.INSTALL_ID):
            (state / n).parent.mkdir(exist_ok=True)
            (state / n).write_text("planted")
        (state / "out").symlink_to(self.other)
        self.hold()
        self.assertEqual([p.name for p in state.iterdir()], ["antigravity-oauth-token"])
        self.assertTrue((self.other / ra.STATE / "brain").is_dir())
        (state / ra.INSTALL_ID).write_text("01234567-89ab-cdef-0123-456789abcdef")
        self.hold()
        self.assertTrue((state / ra.INSTALL_ID).exists())

    def test_a_link_on_the_way_is_refused(self):
        for rel in (ra.STATE, ra.CONFIG, ra.STATE.parent, pathlib.PurePath(".")):
            with self.subTest(str(rel)):
                self.setUp()
                p = self.home / rel
                p.rename(self.d / "moved")
                p.symlink_to(self.other / rel)
                with self.assertRaises(OSError):
                    self.hold()
                self.assertTrue((self.other / ra.STATE / "brain").is_dir())
                shutil.rmtree(self.d)

    def test_a_linked_login_is_none(self):
        f = self.home / ra.STATE / "antigravity-oauth-token"
        f.rename(self.d / "t")
        f.symlink_to(self.d / "t")
        self.assertFalse(ra.logged_in())

    def test_the_hourly_login_check(self):
        """What agy says decides; a network that is down is no finding, a run holding the login isn't waited for long, and the
        account's name (its stdout) is never repeated."""
        exe = self.d / "agy"
        self.addCleanup(ra.check_binary, None)

        def check(code, err):
            exe.write_text(f"#!/bin/sh\n[ \"$*\" = 'login --status' ] || exit 9\necho 'Signed in as a@example.com'\necho '{err}' >&2\nexit {code}\n")
            exe.chmod(0o755)
            ra.check_binary(str(exe))
            return ra.login_check()
        self.assertEqual(check(0, ""), [])
        self.assertEqual(check(1, "Error: could not verify: dial tcp 1.2.3.4:443: connect: connection refused"), None)
        self.assertIsNone(check(1, "Error: could not verify: unexpected EOF"))
        self.assertEqual([k for k, _p in check(1, "Error: TLS post: 400 invalid_grant")], ["status"])
        [(kind, said)] = check(1, "Error: invalid credentials for a@example.com")
        self.assertEqual(kind, "status")
        self.assertIn(ra.login_command(), said)
        self.assertNotIn("example.com", said)
        with ra.held_home(time.monotonic() + 5):
            self.assertIsNone(check(1, "Error: not signed in"))
        (self.home / ra.STATE / "antigravity-oauth-token").unlink()
        self.assertEqual([k for k, _p in check(0, "")], ["missing"])

    def test_held_while_any_process_of_the_run_lives(self):
        import subprocess
        with ra.held_home(time.monotonic() + 5) as (_home, lock):
            p = subprocess.Popen(["sleep", "30"], pass_fds=(lock,))
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        with self.assertRaises(TimeoutError):
            with ra.held_home(time.monotonic() + 0.1):
                pass
        p.kill()
        p.wait()
        self.hold()


class Ends(unittest.TestCase):
    """_execute: nothing it started keeps it waiting or outlives it."""

    def go(self, script, limit=20):
        t = time.monotonic()
        got = ra._execute([sys.executable, "-c", script], "/", {}, "brief", limit)
        return got, time.monotonic() - t

    def test_what_it_did_is_in_its_log_even_when_it_is_cut(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(ra, "GRACE_S", 0.5):
            for log, kept in ((os.path.join(d, "agent-1.jsonl"), True), (os.path.join(d, "none", "a.jsonl"), False)):
                got = ra._execute([sys.executable, "-c", "import time; print('one', flush=True); time.sleep(60)"], "/", {}, "", 2, log=log)
                self.assertEqual((got[1], got[3]), ("one\n", "time"))
                self.assertEqual(os.path.exists(log), kept)
            with open(os.path.join(d, "agent-1.jsonl")) as f:
                self.assertEqual(f.read(), "one\n")
            self.assertEqual(os.stat(os.path.join(d, "agent-1.jsonl")).st_mode & 0o777, 0o600)

    def test_a_detached_child_that_holds_the_output(self):
        with mock.patch.object(ra, "DRAIN_S", 0.5):
            got, took = self.go("import subprocess, time; p = subprocess.Popen(['sleep', '60'], start_new_session=True); print(p.pid, flush=True); "
                                "time.sleep(3)")
        self.assertEqual((got[0], got[3]), (0, ""))
        self.assertLess(took, 15)
        agy_fake.gone(self, int(got[1]))

    def test_one_that_detached_unseen_is_found_by_what_it_holds(self):
        import proc_tree
        import shutil as sh
        if not sh.which("lsof"):
            self.skipTest("no lsof here")
        with tempfile.NamedTemporaryFile() as mark, mock.patch.object(proc_tree.Seen, "look", lambda self, now=False: None):
            got = ra._execute([sys.executable, "-c", "import subprocess; print(subprocess.Popen(['sleep', '60'], start_new_session=True, close_fds=False, "
                               "stdout=subprocess.PIPE, stderr=subprocess.PIPE).pid)"], "/", {}, "", 20, keep=(mark.fileno(),), mark=mark.name)
        agy_fake.gone(self, int(got[1]))

    def test_one_that_wont_end(self):
        with mock.patch.object(ra, "GRACE_S", 0.5):
            got, took = self.go("import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)", 1)
        self.assertEqual(got[3], "time")
        self.assertLess(took, 15)

    def test_too_much_output(self):
        with mock.patch.object(ra, "OUTPUT_MAX", 1 << 20):
            got, _took = self.go("while True: print('x' * 1000)")
        self.assertEqual(got[3], "output")
        self.assertIn("MB", ra.read_result(*got)["error"])

    def test_the_brief_is_its_input(self):
        self.assertEqual(self.go("import sys; print(sys.stdin.read())")[0][1], "brief\n")


class Recorded(unittest.TestCase):
    def test_no_pass_no_run(self):
        import conformance
        with mock.patch.object(conformance, "passed_by_digest", lambda n, e, c: (list(c), None)):
            for name in conformance.branch_checks("antigravity"):
                self.assertIn(name, ra.branch_refusal("/x/agy"))
        with mock.patch.object(conformance, "passed_by_digest", lambda n, e, c: ([], None)):
            self.assertIsNone(ra.branch_refusal("/x/agy"))

    def test_what_holds_a_branch_call(self):
        import conformance
        self.assertLessEqual({"wall", "command-profile", "own-tools-denied", "run-leaves-nothing"},
                             set(conformance.branch_checks("antigravity")))


class Settings(unittest.TestCase):
    """config check: a runtime of branch calls only is neither the default nor another point's."""

    def errors(self, cfg):
        from test_runtime_acp import ConfigCheckDefault
        return ConfigCheckDefault.check(self, cfg, "en").stderr

    def test_neither_the_default_nor_another_points(self):
        self.assertIn("runs only branch calls", self.errors({"runtime": {"default": "antigravity"}}))
        for point, bad in (("librarian-state", True), ("project-branch", False), ("proj/implement", False)):
            said = self.errors({"runtime": {"default": "fake"}, "llm": {"points": {point: {"runtime": "antigravity"}}}})
            self.assertEqual("runs only branch calls" in said, bad, (point, said))


class Install(unittest.TestCase):
    def setUp(self):
        self.d = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)
        exe = agy_fake.write(self.d / "src").read_bytes()
        self.archive = self.tar(("antigravity", exe))
        for p in (mock.patch.object(ra, "_platform", lambda: "darwin_arm64"), mock.patch.object(ra, "signature_problem", lambda e: None)):
            p.start()
            self.addCleanup(p.stop)

    @staticmethod
    def tar(*files) -> bytes:
        b = io.BytesIO()
        with tarfile.open(fileobj=b, mode="w:gz") as t:
            for name, data in files:
                i = tarfile.TarInfo(name)
                i.size = len(data)
                t.addfile(i, io.BytesIO(data))
        return b.getvalue()

    def install(self, version="1.6.5", sha=None, url=ra.DOWNLOADS + "x.tar.gz"):
        m = {"version": "1.6.5", "url": url, "sha512": sha or hashlib.sha512(self.archive).hexdigest()}

        def get(u, limit, dest=None):
            if dest is None:
                return json.dumps(m).encode()
            dest.write(self.archive)
            return hashlib.sha512(self.archive).hexdigest()
        out = pathlib.Path(tempfile.mkdtemp(dir=self.d))
        with mock.patch.object(ra, "_get", get):
            return ra.install(version, out)

    def test_installs_the_one_binary(self):
        exe = self.install()
        self.assertEqual(ra.version_of(exe), "1.6.5")

    def test_refuses_what_isnt_the_vendors(self):
        for kw, said in (({"sha": "0" * 128}, "checksum"), ({"version": "1.6.4"}, "no longer"),
                         ({"url": "https://example.com/x.tar.gz"}, "manifest")):
            with self.subTest(kw), self.assertRaisesRegex(RuntimeError, said):
                self.install(**kw)
        with mock.patch.object(ra, "signature_problem", lambda e: "it isn't signed by Google"), \
                self.assertRaisesRegex(RuntimeError, "signed"):
            self.install()
        self.archive = self.tar(("a", b"x"), ("b", b"y"))
        with self.assertRaisesRegex(RuntimeError, "one binary"):
            self.install()


class Command(unittest.TestCase):
    def test_only_in_a_marked_export(self):
        with self.assertRaises(runtime_ports.Unsupported):
            ra.run_command("/", "true", 5, {})


class Proxy(unittest.TestCase):
    def ask(self, port, line):
        import socket
        with socket.create_connection(("127.0.0.1", port), 5) as s:
            s.sendall(line.encode() + b"\r\n\r\n")
            return s.recv(200)

    def test_only_its_hosts_on_443(self):
        import allow_proxy
        with allow_proxy.AllowProxy(["ok.example"]) as p:
            for line in ("CONNECT bad.example:443 HTTP/1.1", "CONNECT ok.example:80 HTTP/1.1", "GET http://ok.example/ HTTP/1.1",
                         "CONNECT 127.0.0.1:443 HTTP/1.1"):
                self.assertIn(b"403", self.ask(p.port, line), line)
            self.assertIn("bad.example", p.refused)

    def test_lets_its_host_through(self):
        import allow_proxy
        import socket
        with socket.create_server(("127.0.0.1", 0)) as far:
            real = socket.create_connection
            threading.Thread(target=lambda: far.accept()[0].sendall(b"hello"), daemon=True).start()

            def to_far(addr, *a):
                return real(far.getsockname() if addr[0] == "ok.example" else addr, *a)
            with allow_proxy.AllowProxy(["ok.example"]) as p, mock.patch.object(allow_proxy.socket, "create_connection", to_far), \
                    real(("127.0.0.1", p.port), 5) as s:
                s.sendall(b"CONNECT ok.example:443 HTTP/1.1\r\n\r\n")
                got = b""
                while b"hello" not in got and (d := s.recv(200)):
                    got += d
                self.assertIn(b"200", got)
                self.assertIn(b"hello", got)


if __name__ == "__main__":
    unittest.main()
