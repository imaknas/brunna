"""doctor's CPU cores row (bin/cpu_cores.py, bin/agenthub doctor_cpu_cores): every core of a Mac takes work.

The verdict is judged from the numbers alone (which cores stayed idle, whether this process is held at background
priority, which keeps it off the performance cores on a healthy machine too), so it runs anywhere. The busy work itself
runs only in the one live test, which needs macOS. Texts are compared through the catalog in this process's language.

    bin/py -m unittest tests.test_cpu_cores
"""
import importlib.machinery
import importlib.util
import os
import pathlib
import sys
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
BIN = ROOT / "bin"
sys.path.insert(0, str(BIN))
import cpu_cores  # noqa: E402
import i18n  # noqa: E402

_LANG = mock.patch.dict(os.environ, {"AGENT_HUB_LANG_UI": "en", "AGENT_HUB_LANG_CONTENT": "en"})


def setUpModule():
    _LANG.start()


def tearDownModule():
    _LANG.stop()


def T(msgid: str, **kw) -> str:
    return i18n.translate("agenthub", msgid, kw)


class Verdict(unittest.TestCase):

    def test_a_core_under_the_floor_took_no_work(self):
        self.assertEqual(cpu_cores.idle([1.0, 0.98, 0.0, 0.04, 0.05, 0.6]), [2, 3])

    def test_all_busy_is_none_idle(self):
        self.assertEqual(cpu_cores.idle([0.97] * 14), [])

    def test_busy_share_from_two_readings(self):
        a, b = [(100, 1000), (50, 1000), (7, 7)], [(200, 1100), (50, 1100), (7, 7)]
        self.assertEqual(cpu_cores.busy_between(a, b), [1.0, 0.0, 0.0])

    def test_background_priority_holds_the_verdict(self):
        self.assertEqual(cpu_cores.held(1, 0x15), "darwin background")
        self.assertEqual(cpu_cores.held(0, 0x09), "QoS 0x9")
        self.assertEqual(cpu_cores.held(0, 0x05), "QoS 0x5")

    def test_default_utility_and_unspecified_are_judged(self):
        for qos in (0x21, 0x19, 0x15, 0x11, 0):
            self.assertIsNone(cpu_cores.held(0, qos), hex(qos))


class Check(unittest.TestCase):

    def test_off_macos_there_is_nothing(self):
        with mock.patch.object(cpu_cores.sys, "platform", "linux"):
            self.assertIsNone(cpu_cores.check())

    def test_held_runs_no_busy_work(self):
        libc = mock.Mock(getpriority=mock.Mock(return_value=1), qos_class_self=mock.Mock(return_value=0x15))
        with mock.patch.object(cpu_cores.sys, "platform", "darwin"), \
                mock.patch.object(cpu_cores, "_libc", lambda: libc), \
                mock.patch.object(cpu_cores, "probe", side_effect=AssertionError("ran busy work")):
            self.assertEqual(cpu_cores.check(), {"held": "darwin background"})

    def test_idle_cores_are_named(self):
        libc = mock.Mock(getpriority=mock.Mock(return_value=0), qos_class_self=mock.Mock(return_value=0x15))
        with mock.patch.object(cpu_cores.sys, "platform", "darwin"), \
                mock.patch.object(cpu_cores, "_libc", lambda: libc), \
                mock.patch.object(cpu_cores, "probe", lambda libc: [1.0] * 4 + [0.0] * 10):
            self.assertEqual(cpu_cores.check(), {"cores": 14, "idle": list(range(4, 14))})

    def test_a_failure_is_a_row_never_a_traceback(self):
        def boom():
            raise OSError("host_processor_info: 5")
        with mock.patch.object(cpu_cores.sys, "platform", "darwin"), mock.patch.object(cpu_cores, "_libc", boom):
            self.assertEqual(cpu_cores.check(), {"error": "host_processor_info: 5"})

    @unittest.skipUnless(sys.platform == "darwin", "the kernel's counters are mach's")
    def test_the_counters_have_a_row_per_core(self):
        rows = cpu_cores.ticks(cpu_cores._libc())
        self.assertEqual(len(rows), os.cpu_count())
        self.assertTrue(all(0 <= busy <= total for busy, total in rows))


class Rows(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        loader = importlib.machinery.SourceFileLoader("agenthub_cpu_cores", str(BIN / "agenthub"))
        cls.ah = importlib.util.module_from_spec(importlib.util.spec_from_loader("agenthub_cpu_cores", loader))
        loader.exec_module(cls.ah)

    def rows(self, seen):
        out = []
        self.ah.doctor_cpu_cores(lambda level, what, fix="": out.append((level, what, fix)), seen)
        return out

    def test_nothing_to_say_off_macos(self):
        self.assertEqual(self.rows(None), [])

    def test_all_cores_take_work(self):
        self.assertEqual(self.rows({"cores": 14, "idle": []}),
                         [("ok", T("CPU cores: all {cores} take work", cores=14), "")])

    def test_idle_cores_are_a_reminder_to_restart(self):
        [(level, what, fix)] = self.rows({"cores": 14, "idle": list(range(4, 14))})
        self.assertEqual(level, "warn")
        self.assertIn("10", what)
        self.assertIn("14", what)
        self.assertEqual(fix, T("restart this machine (that brought them back before)"))

    def test_held_says_why_and_judges_nothing(self):
        [(level, what, fix)] = self.rows({"held": "QoS 0x9"})
        self.assertEqual((level, fix), ("info", ""))
        self.assertIn("QoS 0x9", what)

    def test_an_error_is_said(self):
        [(level, what, _fix)] = self.rows({"error": "host_processor_info: 5"})
        self.assertEqual(level, "info")
        self.assertIn("host_processor_info: 5", what)


if __name__ == "__main__":
    unittest.main()
