"""bin/container-vm.py against stand-in docker and colima commands (never the real ones: the functions are given the
stand-ins' paths): ensure starts Colima only when docker doesn't answer; idle-stop stops it only after it has been seen
idle for IDLE, and a running container clears the mark.

    bin/py -m unittest tests.test_container_vm
"""
import contextlib
import datetime
import importlib.util
import io
import os
import pathlib
import shutil
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("container_vm", ROOT / "bin" / "container-vm.py")
cvm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cvm)
T0 = datetime.datetime(2026, 12, 6, 21, 0).astimezone()


class VM(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.up = self.tmp / "up"          # Colima running
        self.ps = self.tmp / "ps"          # what docker ps -q prints
        self.log = self.tmp / "calls"
        self.docker = self.fake("docker", f'''echo docker "$@" >> {self.log}
[ -e {self.up} ] || exit 1
[ "$1" = ps ] && cat {self.ps} 2>/dev/null
exit 0''')
        self.colima = self.fake("colima", f'''echo colima "$@" >> {self.log}
case "$1" in
  status) [ -e {self.up} ] ;;
  start) touch {self.up} ;;
  stop) rm -f {self.up} ;;
esac''')
        self.state = self.tmp / "state" / "container-vm.json"
        env = mock.patch.dict(os.environ, {"AGENT_HUB_LANG_UI": "en"})
        env.start()
        self.addCleanup(env.stop)

    def fake(self, name, body):
        p = self.tmp / name
        p.write_text("#!/bin/sh\n" + body + "\n")
        p.chmod(0o755)
        return str(p)

    def calls(self):
        return self.log.read_text().split("\n") if self.log.exists() else []

    def idle(self, at):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = cvm.idle_stop(self.docker, self.colima, self.state, at)
        return rc, out.getvalue()

    def test_ensure_leaves_a_running_docker_alone(self):
        self.up.touch()
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cvm.ensure(self.docker, self.colima), 0)
        self.assertNotIn("colima start", self.calls())

    def test_ensure_starts_colima(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cvm.ensure(self.docker, self.colima), 0)
        self.assertIn("colima start", self.calls())
        self.assertTrue(self.up.exists())

    def test_ensure_without_colima_fails(self):
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(cvm.ensure(self.docker, str(self.tmp / "none")), 1)
        self.assertIn("no Colima", err.getvalue())

    def test_idle_long_enough_stops(self):
        self.up.touch()
        self.assertEqual(self.idle(T0)[0], 0)
        self.assertTrue(self.up.exists(), "first idle pass only marks")
        self.idle(T0 + datetime.timedelta(minutes=15))
        self.assertTrue(self.up.exists(), "not idle for 30 minutes yet")
        rc, out = self.idle(T0 + datetime.timedelta(minutes=30))
        self.assertEqual(rc, 0)
        self.assertFalse(self.up.exists())
        self.assertIn("stopped Colima", out)
        self.assertFalse(self.state.exists())

    def test_a_container_clears_the_mark(self):
        self.up.touch()
        self.idle(T0)
        self.ps.write_text("abc\n")
        self.idle(T0 + datetime.timedelta(minutes=20))
        self.ps.unlink()
        self.idle(T0 + datetime.timedelta(minutes=35))
        self.assertTrue(self.up.exists(), "the idle time starts again after a container was seen")
        self.idle(T0 + datetime.timedelta(minutes=65))
        self.assertFalse(self.up.exists())

    def test_nothing_running_does_nothing(self):
        rc, out = self.idle(T0)
        self.assertEqual(rc, 0)
        self.assertNotIn("colima stop", self.calls())
        self.assertIn("nothing to stop", out)

    def test_main_never_reaches_a_real_colima_here(self):
        with mock.patch.object(cvm.hubconf, "tool", lambda n: self.colima if n == "colima" else self.docker), \
                mock.patch.object(cvm.hubconf, "STATE", self.tmp / "state"), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cvm.main(["idle-stop"]), 0)
            self.assertEqual(cvm.main(["bogus"]), 2)


if __name__ == "__main__":
    unittest.main()
