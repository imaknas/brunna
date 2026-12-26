"""A project's own service run from a prepared copy (bin/service_copies.py, docs/design/own-service-copies.md).

    bin/py -m unittest tests.test_service_copies
"""
import json
import os
import pathlib
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
import hubconf  # noqa: E402
import installed_services as svc  # noqa: E402
import registry  # noqa: E402
import service_copies as sc  # noqa: E402
import service_index  # noqa: E402
import service_tools  # noqa: E402

# a server that starts only when what setup installed is what the code needs
SERVER = r"""use strict; use JSON::PP; $| = 1; my $j = JSON::PP->new->canonical;
sub slurp { open(my $f, "<", $_[0]) or die "no $_[0]"; local $/; <$f> }
die "packages are not the code's" unless slurp("env/installed") eq slurp("lock");
while (my $l = <STDIN>) {
  my $m = eval { $j->decode($l) } or next;
  my ($id, $me) = ($m->{id}, $m->{method} // "");
  next unless defined $id;
  my $r = $me eq "initialize" ? {protocolVersion=>"2025-06-18", capabilities=>{tools=>{}}, serverInfo=>{name=>"o", version=>"1"}}
    : $me eq "tools/list" ? {tools=>[{name=>"where", description=>"d", inputSchema=>{type=>"object"}}]}
    : $me eq "tools/call" ? {content=>[{type=>"text", text=>"lock=" . slurp("lock") . " folder=$ENV{BRUNNA_SERVICE_FOLDER}"}]}
    : undef;
  print $j->encode($r ? {jsonrpc=>"2.0", id=>$id, result=>$r} : {jsonrpc=>"2.0", id=>$id, error=>{code=>-32601, message=>"no"}}), "\n";
}
"""
MANIFEST = """v: 3
name: own
what: "a test service"
interface: {v}
drain: true
setup:
- sh setup.sh
cli: {{run: "/bin/cat lock"}}
mcp: {{run: "/usr/bin/perl server.pl"}}
"""


def git(ws, *a):
    return subprocess.run(["git", "-C", str(ws), "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c",
                           "maintenance.auto=false", "-c", "gc.auto=0", *a], check=True, capture_output=True, text=True).stdout.strip()


class Copies(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(os.path.realpath(tempfile.mkdtemp()))
        self.addCleanup(self.clean)
        self.ws = self.tmp / "ws"
        self.ws.mkdir()
        git(self.ws, "init", "-q", "-b", "main")
        (self.ws / "server.pl").write_text(SERVER)
        self.told = []
        self.doc = {"v": 2, "name": "own", "paths": {"workspace": str(self.ws)},
                    "provides": [{"contract": "service", "v": 1, "copies": True}]}
        self.index = self.tmp / "index.json"
        self.write_index()
        for p in (mock.patch.object(svc, "root", lambda: self.tmp / "services"),
                  mock.patch.object(sc, "FREE_MIN", 0),
                  mock.patch.object(hubconf, "REGISTRY_INDEX", self.index),
                  mock.patch.object(sc, "_tell", lambda n, c, w: self.told.append((c, w)) or True)):
            p.start()
            self.addCleanup(p.stop)
        self.a = self.commit("one")

    def clean(self):
        for d, _dirs, _f in os.walk(self.tmp):
            os.chmod(d, 0o700)
        shutil.rmtree(self.tmp)

    def write_index(self, **docs):
        self.index.write_text(json.dumps({"projects": {"own": self.doc, **docs}}))

    def commit(self, lock, setup="mkdir -p env && cp lock env/installed", v=1):
        (self.ws / "lock").write_text(lock)
        (self.ws / "setup.sh").write_text(setup + "\n")
        (self.ws / "brunna-service.yaml").write_text(MANIFEST.format(v=v))
        git(self.ws, "add", "-A")
        git(self.ws, "commit", "-qm", lock)
        return git(self.ws, "rev-parse", "HEAD")

    def now(self):
        got = sc.current("own", self.doc)
        return got[0] if got else None

    def service(self):
        return service_index._kind1("own", self.doc)

    def folder(self, commit):
        return sc.base("own") / commit

    def test_a_version_is_served_only_once_prepared(self):
        s = self.service()
        self.assertEqual((s.cwd, s.copy), (self.ws, None), "no copy yet: the live folder, as before")
        sc.prepare("own", self.doc)
        b = self.commit("two")
        s = self.service()
        self.assertEqual((s.cwd, s.copy, s.folder), (self.folder(self.a), self.a, self.ws))
        sc.prepare("own", self.doc)
        self.assertEqual(self.service().copy, b)
        self.assertTrue(self.folder(self.a).is_dir(), "the one before is kept")
        c = self.commit("three")
        sc.prepare("own", self.doc)
        self.assertEqual((self.now(), self.folder(self.a).exists(), self.folder(b).is_dir()), (c, False, True))

    def test_uncommitted_work_and_another_branch_reach_no_one(self):
        (self.ws / "lock").write_text("half done")
        git(self.ws, "checkout", "-q", "-b", "feature")
        self.commit("feature")
        sc.prepare("own", self.doc)
        self.assertEqual(self.now(), self.a)
        self.assertEqual((self.folder(self.a) / "lock").read_text(), "one")

    def test_a_failing_setup_keeps_the_version_before_and_tells_once(self):
        sc.prepare("own", self.doc)
        b = self.commit("two", setup="echo no such package; exit 3")
        with self.assertRaises(sc.Failed):
            sc.prepare("own", self.doc)
        self.assertEqual((self.now(), self.folder(b).exists()), (self.a, False))
        self.assertIn("no such package", (sc.base("own") / "build.log").read_text())
        self.assertIn(b[:12], sc.prepare("own", self.doc), "not due yet: said, not tried")
        with self.assertRaises(sc.Failed):
            sc.prepare("own", self.doc, again=True)
        self.assertEqual([c for c, _w in self.told], [b])
        self.commit("three")
        sc.prepare("own", self.doc)
        self.assertIsNone(sc.status("own"))

    def test_when_a_failed_version_is_tried_again(self):
        def rec(tries, ago):
            at = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - ago))
            return {"commit": "c", "tries": tries, "at": at}
        for tries, ago, due in ((1, 60, False), (2, 3700, True), (3, 3700, False), (9, 86500, True)):
            self.assertEqual(sc._due(rec(tries, ago), "c"), due, (tries, ago))
        self.assertTrue(sc._due(rec(1, 1), "another"))

    def test_a_server_that_does_not_start_is_a_failure(self):
        sc.prepare("own", self.doc)
        self.commit("two", setup="mkdir -p env && echo old > env/installed")
        with self.assertRaises(sc.Failed):
            sc.prepare("own", self.doc)
        self.assertEqual(self.now(), self.a)

    def test_the_code_is_read_only_and_what_setup_made_is_not(self):
        sc.prepare("own", self.doc)
        f = self.folder(self.a)
        self.assertFalse(os.stat(f).st_mode & 0o222)
        self.assertFalse(os.stat(f / "lock").st_mode & 0o222)
        self.assertTrue(os.stat(f / "env" / "installed").st_mode & 0o200)

    def test_a_link_setup_made_is_not_followed(self):
        out = self.tmp / "outside"
        out.write_text("x")
        self.commit("two", setup=f"mkdir -p env && cp lock env/installed && rm setup.sh && ln -s {out} setup.sh")
        sc.prepare("own", self.doc)
        self.assertTrue(os.stat(out).st_mode & 0o200)

    def test_low_disk_is_no_failure_of_the_version(self):
        with mock.patch.object(sc, "FREE_MIN", 1 << 62), self.assertRaises(sc.NotNow):
            sc.prepare("own", self.doc)
        with mock.patch.object(sc, "FREE_MIN", 1 << 62):
            self.assertEqual(sc.run_all(), 1, "the platform's job says it")
        self.assertEqual((self.told, sc.status("own")), ([], None))

    def test_a_new_interface_waits_for_the_registry(self):
        sc.prepare("own", self.doc)
        b = self.commit("two", v=2)
        with self.assertRaises(sc.Waiting):
            sc.prepare("own", self.doc)
        with mock.patch.object(sc, "_make", side_effect=AssertionError("tried again before the registry changed")):
            self.assertIn(b[:12], sc.prepare("own", self.doc))
        self.assertEqual([c for c, _w in self.told], [b])
        self.doc["provides"][0]["v"] = 2
        s = self.service()
        self.assertEqual((s.copy, s.interface), (self.a, 1), "the copy in use stays, at its own interface")
        sc.prepare("own", self.doc)
        self.assertEqual((self.service().copy, self.service().interface, sc.status("own")), (b, 2, None))

    def test_a_process_setup_left_behind_blocks_no_later_version(self):
        """One that left setup's process group still has the lock's descriptor."""
        pid = self.tmp / "pid"
        self.commit("two", setup="mkdir -p env && cp lock env/installed && /usr/bin/perl -MPOSIX -e "
                    f"'if (!fork) {{ POSIX::setsid(); open(F, \">{pid}\"); print F $$; close F; sleep 60 }}'; "
                    f"while [ ! -s {pid} ]; do sleep 0.05; done")
        sc.prepare("own", self.doc)
        self.addCleanup(lambda: os.kill(int(pid.read_text()), signal.SIGKILL))
        c = self.commit("three")
        sc.prepare("own", self.doc)
        self.assertEqual(self.now(), c)

    def test_a_served_copy_that_broke_is_made_again_beside_it(self):
        sc.prepare("own", self.doc)
        (self.folder(self.a) / "env" / "installed").unlink()
        fd = sc.hold("own", self.a)
        self.addCleanup(os.close, fd)
        sc.prepare("own", self.doc, again=True)
        self.assertEqual(self.now(), self.a + "-2")
        self.assertTrue((self.folder(self.now()) / "env" / "installed").is_file())
        self.assertTrue(self.folder(self.a).is_dir())
        held = sc.hold("own", self.now())
        self.assertIsNotNone(held)
        os.close(held)

    def test_a_copy_whose_manifest_is_refused_is_told_and_moves_no_session(self):
        import service_manifest
        sc.prepare("own", self.doc)
        s = service_tools.Services("consumer", None)
        child = mock.Mock(kind="project", version=sc.version_of(self.a))
        with mock.patch.object(service_manifest, "check", lambda f: (None, ["refused"])):
            self.assertIsNone(self.service(), "never the live folder instead")
            self.assertEqual(s._version_now("own", child), child.version)
            with self.assertRaises(sc.Failed):
                sc.prepare("own", self.doc)
            sc.prepare("own", self.doc)
        self.assertEqual(len(self.told), 1)
        self.index.write_text("not json")
        self.assertEqual(s._version_now("own", child), child.version)

    def test_a_commit_of_another_hash_is_refused_at_once(self):
        import project_git
        with mock.patch.object(project_git, "data", lambda *a, **k: {"commit": "a" * 64}), self.assertRaises(sc.NotNow):
            sc.prepare("own", self.doc)

    def test_a_held_copy_stays_and_going_back_reuses_it(self):
        sc.prepare("own", self.doc)
        fd = sc.hold("own", self.a)
        self.assertIsNotNone(fd)
        for x in ("two", "three", "four"):
            self.commit(x)
            sc.prepare("own", self.doc)
        self.assertTrue(self.folder(self.a).is_dir())
        inode = os.stat(self.folder(self.a)).st_ino
        git(self.ws, "reset", "-q", "--hard", self.a)
        sc.prepare("own", self.doc)
        self.assertEqual((self.now(), os.stat(self.folder(self.a)).st_ino), (self.a, inode))
        os.close(fd)

    def test_one_preparer_at_a_time(self):
        with sc._building("own") as lock:
            self.assertIsNotNone(lock)
            sc.prepare("own", self.doc)
            self.assertIsNone(self.now())

    def test_a_killed_preparer_leaves_nothing_taken_for_ready(self):
        """Its setup goes on holding the lock: no second one builds in the same folder beside it."""
        self.commit("two", setup="touch started; sleep 4; mkdir -p env; cp lock env/installed")
        code = (f"import sys; sys.path.insert(0, {str(ROOT / 'bin')!r}); import pathlib, json, installed_services as s, "
                f"service_copies as c; s.root = lambda: pathlib.Path({str(self.tmp / 'services')!r}); c.FREE_MIN = 0; "
                f"c.prepare('own', json.loads({json.dumps(self.doc)!r}))")
        p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        end = time.monotonic() + 30
        while not list(sc.base("own").glob("*/started")) and time.monotonic() < end:
            time.sleep(0.05)
        p.send_signal(signal.SIGKILL)
        p.wait()
        self.assertIsNone(self.now())
        with sc._building("own") as lock:
            self.assertIsNone(lock, "its setup still runs")
        while time.monotonic() < end:
            with sc._building("own") as lock:
                if lock is not None:
                    break
            time.sleep(0.2)
        sc.prepare("own", self.doc)
        self.assertIsNotNone(self.now())

    def test_without_copies_nothing_changes(self):
        sc.prepare("own", self.doc)
        del self.doc["provides"][0]["copies"]
        s = self.service()
        self.assertEqual((s.cwd, s.copy), (self.ws, None))
        _argv, _cwd, env = service_index.launch(s, "c", s.mcp)
        self.assertEqual(env[svc.FOLDER_ENV], str(self.ws))

    def test_the_job_prepares_and_removes_what_is_no_longer_wanted(self):
        self.assertEqual(sc.run_all(), 0)
        self.assertEqual(self.now(), self.a)
        self.index.write_text("not json")
        self.assertEqual(sc.run_all(), 1)
        self.assertEqual(self.now(), self.a, "a registry that can't be read removes nothing")
        self.doc["provides"][0]["copies"] = False
        self.write_index()
        fd = sc.hold("own", self.a)
        sc.run_all()
        self.assertTrue(self.folder(self.a).is_dir(), "a session still runs in it")
        os.close(fd)
        sc.run_all()
        self.assertFalse(sc.base("own").exists())

    def test_a_sandboxed_project_is_refused(self):
        self.doc["enforce"] = {"sandbox": True}
        self.assertFalse(sc.wanted(self.doc))
        self.assertTrue(registry.list_problems(self.doc))
        for bad in ("true", 1, None):
            self.assertTrue(registry.list_problems({"provides": [{"contract": "service", "copies": bad}]}), bad)
        self.assertEqual(registry.list_problems({"provides": [{"contract": "service", "v": 1, "copies": True}]}), [])

    def test_an_open_session_moves_to_each_copy_when_it_is_ready(self):
        """A real relay: live folder -> the copy of the same commit -> the next version's, calls answered throughout."""
        (self.ws / "env").mkdir()
        shutil.copy(self.ws / "lock", self.ws / "env" / "installed")
        s = service_tools.Services("consumer", None)
        self.addCleanup(s.stop)
        s.started = True
        with mock.patch.object(service_tools, "SWAP_JITTER_S", 0), mock.patch.object(service_tools, "SWAP_FLOOR_S", 0), \
                mock.patch.object(service_index, "services", lambda *a: {"own": self.service()}), \
                mock.patch.object(service_index, "record_call", lambda *a, **k: None), \
                mock.patch.object(hubconf, "STATE", self.tmp / "state"), \
                mock.patch.object(hubconf, "workspace", lambda n: self.ws):
            s._start_one(self.service(), time.monotonic() + 20)
            live = s.children["own"]
            s._route("own", live)

            def ask():
                return json.dumps(s.call("own__where", {}))
            self.assertIn("lock=one", ask())
            sc.prepare("own", self.doc)
            s._swap("own", s._version_now("own", live))
            first = s.children["own"]
            self.assertIsNot(first, live, "the same commit, now from its copy")
            self.assertIsNone(s._withdrawn("own"))
            s._end_drain("own")
            self.commit("two")
            self.assertEqual(s._version_now("own", first), first.version, "merged, not prepared: nothing to move to")
            self.assertIn("lock=one", ask())
            sc.prepare("own", self.doc)
            s._swap("own", s._version_now("own", first))
            got = ask()
            self.assertIn("lock=two", got)
            self.assertIn(f"folder={self.ws}", got)
            self.assertFalse(svc.unused("own", self.a, sc.base("own")), "the draining one still holds its copy")
            s._end_drain("own")
            self.assertTrue(svc.unused("own", self.a, sc.base("own")))


if __name__ == "__main__":
    unittest.main()
