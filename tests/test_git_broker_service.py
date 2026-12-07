"""The git broker as the service runs it (docs/design/git-broker.md, step 6f): bin/git-broker.py as a process of its
own, its projects read from a file this test edits (a stand-in for the published index; the in-process tests cover the
registry, the rebuild and the commits through the wrapper). With nothing switched on it binds nothing; a project
switched on gets both sockets within a rescan, which answer with the broker's first frame; switched off, they go; a
second broker of the same state waits and binds nothing; SIGTERM ends it cleanly.

    bin/run-tests   (or brunna test)
"""
import json
import os
import pathlib
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
import unittest

BIN = pathlib.Path(__file__).resolve().parents[1] / "bin"
sys.path.insert(0, str(BIN))
import git_broker  # noqa: E402
import isolation  # noqa: E402
import seatbelt  # noqa: E402

FENCED = seatbelt.can_sandbox() is None and "git-dirs-fenced" in isolation.guarantees()

# the service script run as the service manager runs it, with only its Broker's places pointed at this test's world
LAUNCH = """
import json, pathlib, runpy, sys
bin_, state, shared, priv, docs = sys.argv[1:6]
sys.path.insert(0, bin_)
import code_watch, git_broker
code_watch.record_path = lambda name: pathlib.Path(state) / "services" / f"{name}.json"
real = git_broker.Broker
git_broker.Broker = lambda: real(pathlib.Path(state), pathlib.Path(shared),
                                 projects=lambda: json.loads(pathlib.Path(docs).read_text()),
                                 tmp=lambda: pathlib.Path(priv))
git_broker.RESCAN_S, git_broker.RETRY_S = 0.1, 0.2
sys.argv = [bin_ + "/git-broker.py"]
runpy.run_path(bin_ + "/git-broker.py", run_name="__main__")
"""


@unittest.skipUnless(FENCED, "needs Seatbelt with git-dirs-fenced (the broker refuses elsewhere)")
class Service(unittest.TestCase):
    def setUp(self):
        # outside the temp area every sandboxed project writes, as an install's workspaces are: the broker refuses one
        # there, and a clone that isn't an install (CI) keeps its temp folders there. HOME (the run's own) or skip
        base = None if isolation.in_system_tmp(tempfile.gettempdir()) else tempfile.gettempdir()
        if base is None and not isolation.in_system_tmp(pathlib.Path.home()) and pathlib.Path.home().is_dir():
            base = str(pathlib.Path.home())
        if base is None:
            self.skipTest("the temp folder and HOME are both in the temp area every sandboxed project writes")
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="gs", dir=base)).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.state, self.shared, self.priv = self.tmp / "s", self.tmp / "sh", self.tmp / "p"
        self.ws = self.tmp / "a"
        for d in (self.state, self.shared, self.priv, self.ws):
            d.mkdir()
        self.docs = self.tmp / "docs.json"
        self.write({"pa": {"name": "pa", "paths": {"workspace": str(self.ws)}, "enforce": {"sandbox": True}}})
        cfg = self.tmp / "gitconfig"
        cfg.write_text("[user]\n\tname = Owner\n\temail = owner@example.invalid\n")
        self.env = {**os.environ, "GIT_CONFIG_GLOBAL": str(cfg), "GIT_CONFIG_NOSYSTEM": "1",
                    "AGENT_HUB_LANG_UI": "en", "BRUNNA_LANG_UI": "en"}

    def write(self, docs):
        new = self.docs.with_suffix(".new")
        new.write_text(json.dumps(docs))
        os.replace(new, self.docs)

    def start(self):
        p = subprocess.Popen([sys.executable, "-c", LAUNCH, str(BIN), str(self.state), str(self.shared), str(self.priv),
                              str(self.docs)], env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             stdin=subprocess.DEVNULL)

        def end():
            if p.poll() is None:
                p.kill()
            p.communicate(timeout=30)
        self.addCleanup(end)
        return p

    def sock(self, kind="service"):
        return self.state / "git-broker" / "pa" / kind

    def is_sock(self, p):
        try:
            return stat.S_ISSOCK(os.lstat(p).st_mode)
        except OSError:
            return False

    def wait(self, cond, what, limit=60.0):
        end = time.monotonic() + limit
        while time.monotonic() < end:
            if cond():
                return
            time.sleep(0.05)
        self.fail(what)

    def first_frame(self, kind="service"):
        c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            git_broker.unix_connect(c, self.sock(kind))
            return git_broker.recv(c, time.monotonic() + 10)
        finally:
            c.close()

    def test_the_service_follows_the_projects_serves_alone_and_stops(self):
        p = self.start()
        lock = self.state / "git-broker" / git_broker.LOCK_NAME
        self.wait(lambda: lock.exists() and lock.read_text().strip() == str(p.pid), "started, holding its lock")
        time.sleep(0.5)
        self.assertFalse(self.sock().exists(), "nothing switched on: nothing bound")
        self.write({"pa": {"name": "pa", "paths": {"workspace": str(self.ws)},
                           "enforce": {"sandbox": True, "git": "platform"}}})
        self.wait(lambda: self.is_sock(self.sock()) and self.is_sock(self.sock("session")), "bound once switched on")
        self.assertEqual(self.first_frame()[0], b"N")
        self.assertEqual(self.first_frame("session")[0], b"N")
        # a second broker of the same state waits, says why, and leaves the first one's sockets alone
        ino = os.lstat(self.sock()).st_ino
        q = self.start()
        time.sleep(1.5)
        self.assertIsNone(q.poll(), "it waits, it doesn't exit")
        q.send_signal(signal.SIGTERM)
        _out, err = q.communicate(timeout=30)
        self.assertEqual(q.returncode, 0)
        self.assertEqual(err.decode().count("another git broker is serving this platform"), 1, err.decode())
        self.assertEqual(os.lstat(self.sock()).st_ino, ino)
        # switched off: the sockets go
        self.write({"pa": {"name": "pa", "paths": {"workspace": str(self.ws)}, "enforce": {"sandbox": True}}})
        self.wait(lambda: not self.sock().exists() and not self.sock("session").exists(), "unbound once off")
        p.send_signal(signal.SIGTERM)
        _out, err = p.communicate(timeout=30)
        self.assertEqual(p.returncode, 0, err.decode())


if __name__ == "__main__":
    unittest.main()
