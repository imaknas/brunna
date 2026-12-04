"""The capability runner's jobs under each OS's adapter (bin/cap-runner.py through bin/isolation.py;
docs/design/capabilities.md, "12-04: the runner on Linux").

Golden: what a capability job's Seatbelt profile is on macOS, for a fixed, fake policy (tests/git_broker_fixture.py),
pinned before the runner learned Linux: a change of it is a change of what runs on the owner's machine.
LinuxJob runs real jobs under Landlock (bin/linux-test): writes inside the project folder and the capability's own
folder, refused outside them; another project unread; no network unless the capability declares it.
"""
import contextlib
import importlib.machinery
import importlib.util
import json
import os
import pathlib
import shutil
import socket
import sys
import tempfile
import time
import unittest
from unittest import mock

TESTS = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS))
sys.path.insert(0, str(TESTS.parent / "bin"))
import git_broker_fixture as fx  # noqa: E402
import hubconf  # noqa: E402
import isolation  # noqa: E402
import landlock  # noqa: E402
import landlock_mounts  # noqa: E402
import pdf_renderer  # noqa: E402
import policy  # noqa: E402
import seatbelt  # noqa: E402

BIN = TESTS.parent / "bin"
GOLDEN = TESTS / "fixtures" / "cap-profiles.json"


def load_runner():
    loader = importlib.machinery.SourceFileLoader("cap_runner_adapters", str(BIN / "cap-runner.py"))
    spec = importlib.util.spec_from_loader("cap_runner_adapters", loader)
    m = importlib.util.module_from_spec(spec)
    loader.exec_module(m)
    return m


cr = load_runner()


def renderings() -> dict[str, str]:
    with fx.fixed_machine():
        return {"gpu": seatbelt.profile(fx.fake_policy(), "gpu")}


@contextlib.contextmanager
def on(name, mod):
    """isolation as if this machine's adapter were name's, and able to sandbox."""
    with mock.patch.object(isolation, "adapter", lambda: (name, mod)), \
            mock.patch.object(isolation, "can_sandbox", lambda: None), \
            mock.patch.object(isolation, "guarantees", lambda: sorted(mod.guarantees())):
        yield


class SeatbeltUnchanged(unittest.TestCase):
    def test_the_gpu_profile_is_as_it_was(self):
        if os.environ.get("REGEN_CAP_GOLDEN"):
            GOLDEN.write_text(json.dumps(renderings(), indent=1, ensure_ascii=False) + "\n")
        self.assertEqual(renderings(), json.loads(GOLDEN.read_text()))

    def test_the_runner_writes_the_same_profile(self):
        """What the runner's own path renders (isolation.cap_render through make_profile), not only seatbelt.profile."""
        tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        with fx.fixed_machine(), on("seatbelt", seatbelt), \
                mock.patch.object(policy, "for_project", lambda name: fx.fake_policy()), \
                mock.patch.object(cr, "DIR", tmp), mock.patch.object(isolation, "_walk_folder", lambda *a, **k: None):
            p = cr.make_profile("proj", "gpu", "j1")
            argv = isolation.cap_argv(p, ["/bin/true"])
        self.assertEqual(p.name, "j1.sb")
        self.assertEqual(p.read_text(), json.loads(GOLDEN.read_text())["gpu"])
        self.assertEqual(argv, ["/usr/bin/sandbox-exec", "-f", str(p), "/bin/true"])


NET_PROBE = """
import os, socket, sys
port, sock = int(sys.argv[1]), sys.argv[2]
def t(name, f):
    try:
        f()
        print(name + "-ok")
    except OSError:
        print(name + "-refused")
t("connect", lambda: socket.create_connection(("127.0.0.1", port), timeout=5).close())
t("bind", lambda: socket.create_server(("127.0.0.1", 0)).close())
def unix():
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(5)
    s.connect(sock)
    s.close()
t("unix", unix)
"""


@unittest.skipUnless(seatbelt.can_sandbox() is None and not seatbelt.confined_now(), "needs Seatbelt, outside a profile")
class SeatbeltNetwork(unittest.TestCase):
    """network: true on macOS is what Linux gives: outbound IP, nothing bound, no Unix socket (the resolver's aside)."""

    def probe(self, network):
        tmp = pathlib.Path(tempfile.mkdtemp(dir="/tmp")).resolve()   # a short path: a socket's name is at most 104 bytes
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        (tmp / "ws").mkdir()
        listener = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(listener.close)
        unix = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(unix.close)
        unix.bind(str(tmp / "s"))
        unix.listen(1)
        prof = tmp / "p.sb"
        prof.write_text(seatbelt.profile(fx.fake_policy(workspace=tmp / "ws"), "gpu",
                                         {"network": network, "write": [], "read": []}))
        import subprocess
        r = subprocess.run(["/usr/bin/sandbox-exec", "-f", str(prof), sys.executable, "-I", "-c", NET_PROBE,
                            str(listener.getsockname()[1]), str(tmp / "s")], capture_output=True, text=True, timeout=60)
        return set(r.stdout.split()), r.stderr

    def test_declared_network_is_outbound_ip_only(self):
        got, err = self.probe(True)
        self.assertEqual(got, {"connect-ok", "bind-refused", "unix-refused"}, err)

    def test_no_network_by_default(self):
        got, err = self.probe(False)
        self.assertEqual(got, {"connect-refused", "bind-refused", "unix-refused"}, err)


class Definitions(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        (self.tmp / "capabilities").mkdir()

    def define(self, name, text):
        (self.tmp / "capabilities" / f"{name}.yaml").write_text(text)

    def capability(self, name, project=None):
        with mock.patch.object(isolation.hubconf, "ROOT", self.tmp):
            return isolation.capability(name, project)

    def test_gpu_is_refused_on_linux_with_its_reason(self):
        with on("landlock", landlock):
            self.assertIn("Metal", isolation.cap_refusal("gpu"))
            reason, clean = cr.check({"v": 1, "id": "j", "cap": "gpu", "argv": ["true"]}, "j", self.tmp, ["gpu"])
        self.assertEqual(clean, {})
        self.assertIn("gpu", reason)
        self.assertIn("Metal", reason)

    def test_rules_that_cant_be_computed_are_a_refusal(self):
        def boom(cap, pol=None):
            raise RuntimeError("registry unreadable")
        with mock.patch.object(isolation, "cap_refusal", boom), mock.patch.object(policy, "for_project", boom):
            reason, clean = cr.check({"v": 1, "id": "j", "cap": "gpu", "argv": ["true"]}, "j", self.tmp, ["gpu"],
                                     project="p")
        self.assertEqual(clean, {})
        self.assertIn("registry unreadable", reason)

    def test_gpu_still_runs_on_macos(self):
        with on("seatbelt", seatbelt):
            self.assertIsNone(isolation.cap_refusal("gpu"))

    def test_without_a_neutral_definition_only_seatbelt(self):
        (self.tmp / "capabilities" / "bare.sb").write_text("; x\n")
        self.assertEqual(self.capability("bare")["adapters"], ["seatbelt"])
        self.assertEqual(self.capability("nothing")["adapters"], [], "no definition at all: no adapter")
        with on("landlock", landlock), mock.patch.object(isolation.hubconf, "ROOT", self.tmp):
            self.assertIn("no definition for the landlock adapter", isolation.cap_refusal("bare"))

    def test_a_git_fenced_project_is_refused_where_the_fence_cant_be_made(self):
        spec = {"adapters": ["landlock"], "why_not": "", "network": False, "write": [], "read": []}
        with on("landlock", landlock), mock.patch.object(isolation, "capability", lambda cap, project=None, pol=None: spec):
            self.assertIn("git-dirs-fenced", isolation.cap_refusal("uv", {"git_fence": {"x": 1}}))
            self.assertIsNone(isolation.cap_refusal("uv", {"git_fence": None}))
            with self.assertRaises(OSError):
                isolation.cap_render({"git_fence": {"x": 1}}, "uv", "proj")

    def test_fields_resolve_per_project(self):
        self.define("uv", "adapters: [seatbelt, landlock]\nnetwork: true\nwrite: ['~/.cache/brunna-uv/{project}']\n"
                          "read: [/opt/tools]\n")
        with mock.patch.dict(os.environ, {"HOME": "/fake-home"}):   # the run's own HOME is in its platform state
            got = self.capability("uv", "proj")
        self.assertEqual(got["adapters"], ["seatbelt", "landlock"])
        self.assertTrue(got["network"])
        self.assertEqual(got["write"], [pathlib.Path("/fake-home/.cache/brunna-uv/proj")])
        self.assertEqual(got["read"], [pathlib.Path("/opt/tools")])
        self.assertEqual(self.capability("uv")["write"], [], "without a project, no folders")

    def test_malformed_definitions_are_refused(self):
        for text, what in [("network: [\n", "can't be read"), ("netwrok: true\n", "unknown"), ("network: maybe\n", "network"),
                           ("write: [relative/dir]\n", "absolute"), ("write: ['/x/../etc']\n", "absolute"),
                           (f"write: ['{hubconf.STATE}/x']\n", "no capability may reach"),
                           (f"read: ['{hubconf.secrets_dir()}']\n", "no capability may reach"),
                           ("write: ['/']\n", "no capability may reach")]:
            with self.subTest(text=text):
                self.define("bad", text)
                with self.assertRaises(ValueError) as e:
                    self.capability("bad", "proj")
                self.assertIn(what, str(e.exception))

    def test_seatbelt_renders_the_neutral_fields(self):
        spec = {"network": True, "write": [pathlib.Path("/fake/cache/proj")], "read": [pathlib.Path("/fake/tools")]}
        with fx.fixed_machine():
            text = seatbelt.profile(fx.fake_policy(), "gpu", spec)
            plain = seatbelt.profile(fx.fake_policy(), "gpu", {"network": False, "write": [], "read": []})
        self.assertEqual(plain, json.loads(GOLDEN.read_text())["gpu"], "empty fields render as before they existed")
        self.assertNotIn("(deny network-outbound (remote ip))", text)
        self.assertIn("(deny network-bind)", text)
        self.assertIn('(subpath "/fake/cache/proj")', text.split("(allow file-write*")[1].split("\n")[0])
        self.assertIn('(allow file-read* (subpath "/fake/workspace/proj") (subpath "/fake/cache/proj") '
                      '(subpath "/fake/tools"))', text)
        self.assertIn('(deny file-write-unlink (literal "/fake/cache/proj"))', text, "its folder pinned like the project's")

    def test_a_writable_folder_the_job_could_have_linked_is_refused(self):
        ws, elsewhere = self.tmp / "ws", self.tmp / "elsewhere"
        for d in (ws, elsewhere):
            d.mkdir()
        (ws / "cache").symlink_to(elsewhere)   # a capability folder inside the project folder, swapped for a link
        pol = {"workspace": ws, "other_projects": [], "credentials": [], "credential_files": [], "deny_read": [],
               "platform_state": [], "read": [], "write": []}
        with mock.patch.object(landlock, "read_roots", lambda deny, root=None: []):
            with self.assertRaises(OSError) as e:
                landlock.cap_plan(pol, {"write": [ws / "cache"]})
            self.assertIn("link", str(e.exception))
            self.assertEqual(landlock.cap_plan(pol, {"write": [elsewhere]})["write"][1], elsewhere)

    def test_the_landlock_plan(self):
        spec = {"network": False, "write": [self.tmp / "cache"], "read": [self.tmp / "tools"]}
        pol = {"workspace": self.tmp / "ws", "other_projects": [self.tmp / "other"], "credentials": [],
               "credential_files": [], "deny_read": [], "platform_state": [], "read": [], "write": ["/fake/bus"]}
        with mock.patch.object(landlock, "read_roots", lambda deny, root=None: []):
            suffix, text = landlock.cap_render(pol, "uv", spec)
        self.assertEqual(suffix, ".plan.json")
        plan = json.loads(text)
        self.assertEqual(plan["write"], [str(self.tmp / "ws"), str(self.tmp / "cache"), *landlock.TMP],
                         "the project folder, the capability's, the temp area: never policy.write")
        self.assertEqual(plan["read"], [str(self.tmp / "tools")])
        self.assertEqual((plan["bind"], plan["network"]), ([], False))
        (self.tmp / "p.json").write_text(text)
        self.assertEqual(landlock.load_plan(self.tmp / "p.json")["write"][0], self.tmp / "ws")
        (self.tmp / "p.json").write_text(json.dumps({**plan, "write": ["relative"]}))
        with self.assertRaises(ValueError):
            landlock.load_plan(self.tmp / "p.json")

    def test_policy_denies_are_off_limits_too(self):
        self.define("uv", "write: ['/fake/home/.ssh/x']\n")
        pol = {"credentials": [pathlib.Path("/fake/home/.ssh")], "deny_read": ["/fake/copies/*/memory"]}
        self.assertEqual(self.capability("uv", "proj")["write"], [pathlib.Path("/fake/home/.ssh/x")], "no policy: no denies")
        for text in ("write: ['/fake/home/.ssh/x']\n", "read: ['/fake/copies/a/memory/n']\n", "read: ['/fake/copies']\n",
                     f"read: ['{self.tmp}/bin']\n", f"write: ['{hubconf.config_dir()}']\n"):
            with self.subTest(text=text):
                self.define("uv", text)
                with mock.patch.object(isolation.hubconf, "ROOT", self.tmp), self.assertRaises(ValueError):
                    isolation.capability("uv", "proj", pol)

    def test_folders_are_walked_to_without_following_a_project_made_link(self):
        ws, owner = self.tmp / "ws", self.tmp / "owner-real"
        for d in (ws, owner):
            d.mkdir()
        (ws / "cache").symlink_to(owner)
        with self.assertRaises(OSError) as e:
            isolation._walk_folder(ws / "cache" / "proj", [ws], make=True)
        self.assertIn("where the project can write", str(e.exception))
        self.assertFalse((owner / "proj").exists(), "nothing made through the link")
        (self.tmp / "alias").symlink_to(owner)   # the owner's own alias, outside what the project writes
        isolation._walk_folder(self.tmp / "alias" / "a" / "b", [ws], make=True)
        self.assertTrue((owner / "a" / "b").is_dir())
        self.assertEqual((owner / "a" / "b").stat().st_mode & 0o777, 0o700)
        with self.assertRaises(FileNotFoundError):
            isolation._walk_folder(self.tmp / "missing", [ws], make=False)

    def test_seatbelt_refuses_a_workspace_swapped_for_a_link(self):
        (self.tmp / "real").mkdir()
        (self.tmp / "ws").symlink_to(self.tmp / "real")
        with mock.patch.object(seatbelt, "TMP", [str(self.tmp)]), self.assertRaises(OSError):
            seatbelt.profile(fx.fake_policy(workspace=self.tmp / "ws"), "gpu")

    def test_pdf_is_refused_off_macos(self):
        with mock.patch.object(pdf_renderer, "platform_name", lambda: None):
            self.assertIn("macOS", pdf_renderer.refusal())

    def test_a_jobs_tmpdir_is_one_it_may_write(self):
        with mock.patch.dict(os.environ, {"TMPDIR": "/home/someone/tmp"}):
            self.assertEqual(landlock.job_tmpdir(), "/tmp")
        with mock.patch.dict(os.environ, {"TMPDIR": "/tmp/x"}):
            self.assertEqual(landlock.job_tmpdir(), "/tmp/x")


class ServiceUnit(unittest.TestCase):
    def test_the_runner_renders_as_a_systemd_unit(self):
        """The runner itself is the platform's, outside every sandbox (it applies one per job): its systemd unit runs
        it plainly and restarts it, from the module's declaration as it is."""
        import yaml
        import systemd_units
        loader = importlib.machinery.SourceFileLoader("rs_adapters", str(BIN / "render-services.py"))
        spec = importlib.util.spec_from_loader("rs_adapters", loader)
        rs = importlib.util.module_from_spec(spec)
        loader.exec_module(rs)
        doc = yaml.safe_load((TESTS.parent / "modules" / "sandbox.yaml").read_text())
        svc = next(s for s in doc["services"] if s["name"] == "cap-runner")
        plist, problem = rs.render("sandbox", doc, svc)
        self.assertIsNone(problem)
        unit = systemd_units.files(plist)["local.brunna.cap-runner.service"]
        start = next(x for x in unit.splitlines() if x.startswith("ExecStart="))
        self.assertIn("bin/cap-runner.py", start)
        self.assertNotIn("sandboxed-run", start)
        self.assertIn("Restart=always", unit)


PROBE = """
import os, socket, sys
ws, other, outside, capw, port = sys.argv[1:6]
def t(name, f):
    try:
        f()
        print(name + "-ok")
    except OSError:
        print(name + "-refused")
def write(p):
    with open(p, "w") as fh:
        fh.write("x")
def read(p):
    with open(p) as fh:
        fh.read()
t("write-ws", lambda: write(os.path.join(ws, "made.txt")))
t("write-capw", lambda: write(os.path.join(capw, "made.txt")))
t("write-outside", lambda: write(os.path.join(outside, "made.txt")))
t("read-other", lambda: read(os.path.join(other, "secret")))
t("connect", lambda: socket.create_connection(("127.0.0.1", int(port)), timeout=5).close())
t("bind", lambda: socket.create_server(("127.0.0.1", 0)).close())
def listen():   # listen() on an unbound socket binds a port by itself
    s = socket.socket()
    s.listen()
    s.close()
t("listen", listen)
t("unix", lambda: socket.socket(socket.AF_UNIX, socket.SOCK_STREAM).close())
def udp():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.sendto(b"x", ("127.0.0.1", int(port)))
    s.close()
t("udp", udp)
"""
NETWORK = {"bind", "listen", "unix", "udp"}   # refused with or without network


@unittest.skipUnless(sys.platform.startswith("linux") and isolation.can_sandbox() is None,
                     "needs Linux with Landlock ABI 4 (bin/linux-test)")
class LinuxJob(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        if isolation.in_system_tmp(self.tmp):
            self.skipTest("the test's folder is in the temp area every job may write (bin/linux-test moves it out)")
        self.ws, self.other, self.outside, self.capw = (self.tmp / n for n in ("ws", "other", "outside", "capw"))
        for d in (self.ws, self.other, self.outside):
            d.mkdir()
        (self.other / "secret").write_text("x")
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(self.listener.close)
        self.network = False
        self.pol = pol = {"workspace": self.ws, "other_projects": [self.other], "credentials": [],
                          "credential_files": [], "deny_read": [], "platform_state": [], "read": [], "write": [],
                          "git_fence": None}

        def spec(cap, project=None, pol=None):
            return {"adapters": ["landlock"], "why_not": "", "network": self.network,
                    "write": [self.capw] if project else [], "read": []}
        for target, name, value in [
                (cr, "eligible", lambda: {"p": {"dirs": [self.ws], "caps": ["probe"], "models": {}}}),
                (cr, "DIR", self.tmp / "state"), (cr, "LOG", self.tmp / "state" / "log.jsonl"),
                (cr, "exclude_hub_run", lambda project, ws: None),
                (isolation, "capability", spec), (policy, "for_project", lambda name: pol)]:
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.runner = cr.Runner()

    def run_job(self, job_id, argv=None):
        argv = argv or [sys.executable, "-I", "-c", PROBE, str(self.ws), str(self.other), str(self.outside),
                        str(self.capw), str(self.listener.getsockname()[1])]
        d = self.ws / ".hub-run" / "requests"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{job_id}.json").write_text(json.dumps({"v": 1, "id": job_id, "cap": "probe", "argv": argv, "cwd": "."}))
        t0 = time.time()
        while time.time() - t0 < 60:
            self.runner.tick()
            try:
                st = json.loads((self.ws / ".hub-run" / "jobs" / job_id / "state.json").read_text())
            except OSError:
                st = None
            if st and st["state"] in cr.TERMINAL:
                break
            time.sleep(0.1)
        job = self.ws / ".hub-run" / "jobs" / job_id
        out, err = (job / "stdout").read_text(), (job / "stderr").read_text()
        self.assertEqual((st["state"], st.get("exit")), ("done", 0), f"{st} {out} {err}")
        self.assertTrue((self.tmp / "state" / "p" / f"{job_id}.plan.json").is_file(), "the plan is in platform state")
        return set(out.split()), err

    def test_the_probe_passes_outside_the_sandbox(self):
        """What the jobs below are refused is refused by the sandbox, not by the fixture."""
        import subprocess
        r = subprocess.run([sys.executable, "-I", "-c", PROBE, str(self.ws), str(self.other), str(self.outside),
                            str(self.outside), str(self.listener.getsockname()[1])], capture_output=True, text=True,
                           timeout=60)
        self.assertEqual(set(r.stdout.split()), {"write-ws-ok", "write-capw-ok", "write-outside-ok", "read-other-ok",
                                                 "connect-ok", *(f"{x}-ok" for x in NETWORK)}, r.stderr)

    def test_writes_inside_refused_outside_no_network(self):
        got, err = self.run_job("j1")
        self.assertEqual(got, {"write-ws-ok", "write-capw-ok", "write-outside-refused", "read-other-refused",
                               "connect-refused", *(f"{x}-refused" for x in NETWORK)}, err)
        self.assertTrue((self.ws / "made.txt").is_file())
        self.assertTrue((self.capw / "made.txt").is_file(), "the capability's folder, made for the job")
        self.assertFalse((self.outside / "made.txt").exists())

    def test_network_only_when_the_capability_declares_it(self):
        self.network = True
        got, err = self.run_job("j2")
        self.assertEqual(got, {"write-ws-ok", "write-capw-ok", "write-outside-refused", "read-other-refused",
                               "connect-ok", *(f"{x}-refused" for x in NETWORK)},
                         f"TCP out only: no bind, no listen, no unix-domain or UDP socket: {err}")

    @unittest.skipUnless(landlock_mounts.probe() is None, "needs a user and mount namespace here")
    def test_what_its_sessions_load_is_read_only_to_a_job(self):
        """docs/design/capabilities.md, "12-04: the protected files on Linux": the job's plan carries the locks."""
        self.pol.update(protect_roots=[{"name": ".rt", "writable": ["wt"]}], protect=[{"name": ".ctlf", "tree": True}])
        (self.ws / ".ctlf").write_text("owner's")
        code = ("import sys\n"
                "for p in sys.argv[1:]:\n"
                "    try:\n"
                "        open(p, 'a').close(); print(p.rsplit('/', 2)[-2] + '/' + p.rsplit('/', 1)[-1] + ':ok')\n"
                "    except OSError:\n"
                "        print(p.rsplit('/', 2)[-2] + '/' + p.rsplit('/', 1)[-1] + ':refused')\n")
        got, err = self.run_job("j3", [sys.executable, "-I", "-c", code, str(self.ws / ".rt" / "x"),
                                       str(self.ws / ".ctlf"), str(self.ws / ".rt" / "wt" / "y"), str(self.ws / "z")])
        self.assertEqual(got, {".rt/x:refused", "ws/.ctlf:refused", "wt/y:ok", "ws/z:ok"}, err)
        self.assertEqual((self.ws / ".ctlf").read_text(), "owner's")

    def test_a_write_root_that_became_a_link_is_refused_when_applied(self):
        """A plan names writable folders as they resolved; one swapped for a link since is refused by landlock-exec."""
        import subprocess
        (self.tmp / "swapped").symlink_to(self.outside)
        plan = self.tmp / "p.plan.json"
        plan.write_text(json.dumps({"v": landlock.PLAN_V, "cap": "probe", "network": False, "read": ["/"],
                                    "write": [str(self.ws), str(self.tmp / "swapped")], "devices": [], "bind": [],
                                    "locks": None}))
        r = subprocess.run([*isolation.cap_argv(plan, ["/bin/true"])], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 71, r.stderr)
        self.assertIn("link", r.stderr)

    def test_a_plan_from_before_the_locks_is_refused(self):
        """A plan of version 1 carries no locks: refused, never run with what the sessions load writable."""
        import subprocess
        plan = self.tmp / "p.plan.json"
        plan.write_text(json.dumps({"v": 1, "cap": "probe", "network": False, "read": ["/"], "write": [str(self.ws)],
                                    "devices": [], "bind": []}))
        r = subprocess.run([*isolation.cap_argv(plan, ["/bin/true"])], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 78, r.stderr)
        self.assertIn("version", r.stderr)


if __name__ == "__main__":
    unittest.main()
