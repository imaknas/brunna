"""llm.py run <point> --session <id> (docs/design/runtime-codex.md, Step 3 r4): a mailbox fork runs on the session's own
runtime, with the arguments that runtime gives for it, never the caller's and never runtime.default's; and a pin on the
point that names no provider is for the runtime the point runs on, not a session's other runtime.

    bin/py -m unittest tests.test_llm_session
"""
import argparse
import contextlib
import importlib.util
import io
import json
import os
import pathlib
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
import runtime_ports  # noqa: E402


def load_llm():
    spec = importlib.util.spec_from_file_location("llm_session", ROOT / "bin" / "llm.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class FakeSessions:
    resumable = {"codex:01a23093-0fb1-7c63-9250-e01755415920": ["--fork", "01a23093-0fb1-7c63-9250-e01755415920"]}

    def can_resume(self, sid):
        return sid in self.resumable

    def resume_args(self, sid):
        if sid not in self.resumable:
            raise runtime_ports.Unsupported("no")
        return self.resumable[sid]


CODEX_SID = "codex:01a23093-0fb1-7c63-9250-e01755415920"


class SessionRun(unittest.TestCase):
    def setUp(self):
        self.llm = load_llm()
        p = mock.patch.object(runtime_ports, "Sessions", FakeSessions)
        p.start()
        self.addCleanup(p.stop)

    def test_the_sessions_runtime_and_its_own_arguments(self):
        self.assertEqual(self.llm.session_run("mailbox-conversation", CODEX_SID),
                         ("codex", ("--fork", "01a23093-0fb1-7c63-9250-e01755415920"), None))

    def test_a_session_that_cant_be_resumed_or_a_point_that_resumes_none_is_refused(self):
        for point, sid in (("mailbox-conversation", "codex:01a23093-0fb1-7c63-9250-e000000000ff"),
                           ("mailbox-conversation", "mcp:1:2"), ("mailbox-escalation", CODEX_SID)):
            with self.subTest(point=point, sid=sid):
                name, extra, why = self.llm.session_run(point, sid)
                self.assertEqual((name, extra), (None, ()))
                self.assertTrue(why)


class Run(unittest.TestCase):
    """Through run(): a refusal says why and starts nothing (dry run: exit 2)."""

    def setUp(self):
        self.cfg = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.cfg, ignore_errors=True)
        (self.cfg / "hub.json").write_text(json.dumps({"runtime": {"default": "claude"}}))
        for p in (mock.patch.dict(os.environ, {"AGENT_HUB_CONFIG": str(self.cfg)}),
                  mock.patch.object(runtime_ports, "Sessions", FakeSessions)):
            p.start()
            self.addCleanup(p.stop)
        import hubconf
        hubconf._cfg = None
        self.addCleanup(setattr, hubconf, "_cfg", None)
        self.llm = load_llm()

    def run_(self, extra=(), session=CODEX_SID):
        a = argparse.Namespace(cmd="run", point="mailbox-conversation", cwd=str(self.cfg), model=None,
                               prompt_file=None, dry_run=True, extra=list(extra), session=session)
        a.prompt = "x"
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            code = self.llm.run(a)
        return code, err.getvalue(), a

    def test_arguments_after_the_session_are_refused(self):
        code, err, _a = self.run_(extra=["--resume", "x"])
        self.assertEqual(code, 2)
        self.assertIn("--session", err)

    def test_a_session_that_cant_be_resumed_is_refused(self):
        code, err, _a = self.run_(session="codex:01a23093-0fb1-7c63-9250-e000000000ff")
        self.assertEqual(code, 2)
        self.assertTrue(err)

    def test_the_run_takes_the_sessions_runtime_and_arguments(self):
        _code, _err, a = self.run_()
        self.assertEqual(a.runtime, "codex")
        self.assertEqual(a.extra, ("--fork", "01a23093-0fb1-7c63-9250-e01755415920"))


class PinRule(unittest.TestCase):
    def setUp(self):
        self.llm = load_llm()

    def model(self, pin, runtime=None, session=True):
        with mock.patch.object(self.llm.hubconf, "get",
                               lambda k, d=None: {"llm": {"points": {"mailbox-conversation": pin}},
                                                  "runtime.default": "claude"}.get(k, d)):
            return self.llm.model_for("mailbox-conversation", {"model_group": "standard"}, runtime=runtime, session=session)

    def test_a_pin_with_no_provider_is_for_the_points_own_runtime_only(self):
        self.assertEqual(self.model({"model": "pinned"}), "pinned")
        self.assertEqual(self.model({"model": "pinned"}, runtime="claude"), "pinned")
        self.assertEqual(self.model({"model": "pinned"}, runtime="codex"), runtime_ports.models("codex")["standard"])
        self.assertEqual(self.model({"model": "p2", "provider": "codex"}, runtime="codex"), "p2")

    def test_outside_a_session_run_a_pin_with_no_provider_holds_as_before(self):
        """A call's own pin on a point pinned to another runtime (the review's finding 1): unchanged by --session's rule."""
        self.assertEqual(self.model({"model": "pinned"}, runtime="codex", session=False), "pinned")


if __name__ == "__main__":
    unittest.main()
