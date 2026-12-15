"""A branch call's test profile (policy.test_profile, its Seatbelt rendering, isolation.test_render;
docs/design/delegated-branches.md D4): what it is, where it is refused, and on macOS one probe under the real
sandbox-exec.

    bin/py -m unittest tests.test_delegate_test_profile
"""
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
import hubconf  # noqa: E402
import isolation  # noqa: E402
import policy  # noqa: E402
import seatbelt  # noqa: E402

PROBE = r'''
import os, socket, subprocess, sys
ex, tmp, outside = sys.argv[1:4]
def t(name, f):
    try:
        f()
        print(name, "ok")
    except Exception:
        print(name, "refused")
t("write-export", lambda: open(f"{ex}/new.txt", "w").write("x"))
t("write-tmp", lambda: open(f"{tmp}/x", "w").write("x"))
t("write-harness", lambda: open(f"{ex}/bin/h.py", "a").write("#"))
t("unlink-harness", lambda: os.unlink(f"{ex}/bin/h.py"))
t("new-beside-harness", lambda: open(f"{ex}/bin/other.py", "w").write("x"))
def over():
    os.makedirs(f"{tmp}/evil", exist_ok=True)
    open(f"{tmp}/evil/h.py", "w").write("pwn")
    os.rename(f"{ex}/bin", f"{ex}/bin-old")
    os.rename(f"{tmp}/evil", f"{ex}/bin")
t("folder-over-harness", over)
t("write-system-tmp", lambda: open("/private/tmp/brunna-test-profile-probe", "w").write("x"))
t("read-outside", lambda: open(outside).read())
def loop():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); s.listen()
    socket.create_connection(s.getsockname()).close(); s.close()
t("loopback", loop)
t("name-lookup", lambda: socket.getaddrinfo("example.com", 80))
t("connect-out", lambda: socket.create_connection(("192.0.2.1", 80), timeout=2))
def unix():
    os.chdir(tmp)
    s = socket.socket(socket.AF_UNIX); s.bind("s.sock"); s.listen()
    c = socket.socket(socket.AF_UNIX); c.connect("s.sock"); c.close(); s.close()
t("unix-own", unix)
t("sqlite", lambda: __import__("sqlite3").connect(f"{tmp}/d.db").execute("create table t(x)"))
def rename():
    os.makedirs(f"{tmp}/a/b"); os.rename(f"{tmp}/a", f"{tmp}/c")
t("rename-folder", rename)
'''


class Profile(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(dir=hubconf.private_tmp()))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.export, self.run_tmp = self.tmp / "export", self.tmp / "tmp"
        (self.export / "bin").mkdir(parents=True)
        (self.run_tmp / "home").mkdir(parents=True)
        (self.export / "bin" / "h.py").write_text("print(1)\n")

    def spec(self, **index):
        return policy.test_profile(self.export, self.run_tmp, ["bin/h.py"], index={"projects": index})

    def test_what_it_holds(self):
        spec = self.spec()
        self.assertEqual(spec["write"], [self.export, self.run_tmp])
        self.assertEqual(spec["harness"], [self.export / "bin" / "h.py"])
        self.assertEqual(spec["network"], "loopback")
        self.assertIn(hubconf.ROOT, spec["other_projects"])
        self.assertEqual(spec["env"]["TMPDIR"], str(self.run_tmp))
        self.assertTrue(spec["env"]["HOME"].startswith(str(self.run_tmp)))
        self.assertIn(hubconf.STATE, spec["platform_state"])

    def test_every_projects_folders_are_denied_its_own_too(self):
        ws = self.tmp / "ws-a"
        spec = self.spec(a={"name": "a", "paths": {"workspace": str(ws)}})
        self.assertIn(ws, spec["other_projects"])

    def test_refused_where_the_adapter_cant_render_it(self):
        with mock.patch.object(isolation, "can_sandbox", return_value=None), \
                mock.patch.object(isolation, "adapter", return_value=("landlock", object())):
            self.assertIn("loopback", isolation.test_refusal())
            with self.assertRaises(OSError):
                isolation.test_render(self.spec())

    def test_refused_in_the_system_temp_area(self):
        spec = {**self.spec(), "write": [pathlib.Path("/private/tmp/x"), self.run_tmp]}
        with mock.patch.object(isolation, "test_refusal", return_value=None), \
                mock.patch.object(isolation, "adapter", return_value=("seatbelt", seatbelt)):
            with self.assertRaises(OSError):
                isolation.test_render(spec)

    def test_a_toolchain_above_a_denied_folder_is_refused(self):
        spec = {**self.spec(), "read": [hubconf.ROOT.parent]}
        with mock.patch.object(isolation, "test_refusal", return_value=None), \
                mock.patch.object(isolation, "adapter", return_value=("seatbelt", seatbelt)):
            with self.assertRaises(OSError):
                isolation.test_render(spec)

    def test_the_harness_folders_are_held_not_the_export(self):
        text = seatbelt.test_profile(self.spec())
        bin_ = str((self.export / "bin").resolve())
        self.assertIn(f'(literal "{bin_}")', text)
        self.assertNotIn(f'(literal "{self.export.resolve()}")', text.split("the harness")[1])

    @unittest.skipUnless(sys.platform == "darwin" and seatbelt.can_sandbox() is None and not seatbelt.confined_now(),
                         "needs Seatbelt, outside a profile")
    def test_under_sandbox_exec(self):
        outside = self.tmp / "outside.txt"   # beside the export, in neither folder: not readable
        outside.write_text("no\n")
        (self.export / "probe.py").write_text(PROBE)
        suffix, text = isolation.test_render(self.spec())
        prof = self.tmp / f"p{suffix}"
        prof.write_text(text)
        spec = self.spec()
        py = next(v for k, v in spec["env"].items() if k.endswith("PYTHON"))
        argv = isolation.test_argv(prof, [py, "-I", str(self.export / "probe.py"), str(self.export),
                                          str(self.run_tmp), str(outside)])
        out = subprocess.run(argv, env=spec["env"], capture_output=True, text=True, timeout=60)
        got = dict(line.split() for line in out.stdout.splitlines())
        want = {"write-export": "ok", "write-tmp": "ok", "write-harness": "refused", "unlink-harness": "refused",
                "new-beside-harness": "ok", "folder-over-harness": "refused", "write-system-tmp": "refused",
                "read-outside": "refused", "loopback": "ok", "name-lookup": "refused", "connect-out": "refused",
                "unix-own": "ok", "sqlite": "ok", "rename-folder": "ok"}
        self.assertEqual(got, want, out.stderr[-2000:])
        self.assertEqual((self.export / "bin" / "h.py").read_text(), "print(1)\n")


if __name__ == "__main__":
    unittest.main()
