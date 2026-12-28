"""The point a branch call runs under (docs/design/delegated-branches.md D1, D2): project-branch, works_in: export.

- It runs only on a runtime whose WORKS_IN names the export (runtime_ports.works_in_refusal); any other refuses it, saying
  to pin the call to one, in llm.py and in llm_ready alike.
- It runs only in the export the platform made and marked for the run (hubconf.delegate_copy, HUB_DELEGATE_EXPORT), never
  in propose's throwaway copy or anywhere else.
- It runs only for a project in the registry that isn't sandboxed.

No agent is started: the fake runtime records what it was given.

    bin/py -m unittest tests.test_delegate_point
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
import hubconf  # noqa: E402
import registry  # noqa: E402
import runtime_fake  # noqa: E402
import runtime_ports  # noqa: E402

POINT = "project-branch"


def load_llm():
    spec = importlib.util.spec_from_file_location("llm_delegate", ROOT / "bin" / "llm.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class FolderClass(unittest.TestCase):
    def export(self, project="p") -> pathlib.Path:
        d = hubconf.delegate_copy(project)
        self.addCleanup(shutil.rmtree, d.parent, True)
        d.mkdir()
        return d

    def test_an_export_and_its_mark(self):
        d = self.export()
        self.assertEqual(d.name, hubconf.DELEGATE_LEAF)
        self.assertTrue(hubconf.is_delegate_copy(d))
        self.assertTrue(hubconf.is_delegate_copy(d, marked=str(d)))
        self.assertFalse(hubconf.is_delegate_copy(d, marked=""), "an empty mark is none")
        self.assertFalse(hubconf.is_delegate_copy(d, marked=str(self.export())), "another run's export")
        self.assertFalse(hubconf.is_delegate_copy(d / "sub"))
        self.assertFalse(hubconf.is_delegate_copy(d.parent / hubconf.DELEGATE_TMP), "the run's temp folder")

    def test_never_propose_s_copy_nor_the_other_way(self):
        copy = hubconf.throwaway_copy("p")
        self.addCleanup(shutil.rmtree, copy.parent, True)
        copy.mkdir()
        d = self.export()
        self.assertFalse(hubconf.is_delegate_copy(copy))
        self.assertFalse(hubconf.is_throwaway_copy(d))

    def test_outside_the_private_temp_area(self):
        top = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, top, True)
        fake = top / f"{hubconf.DELEGATE_PREFIX}p-x" / hubconf.DELEGATE_LEAF
        fake.mkdir(parents=True)
        self.assertFalse(hubconf.is_delegate_copy(fake))


class Refusal(unittest.TestCase):
    def test_a_runtime_that_doesnt_say_it_runs_there(self):
        spec = {"works_in": "export"}
        why = runtime_ports.works_in_refusal("fake", POINT, spec)
        self.assertIn("llm.points.<project>/<call>.runtime", why)
        with mock.patch.object(runtime_fake, "WORKS_IN", ("export",), create=True):
            self.assertIsNone(runtime_ports.works_in_refusal("fake", POINT, spec))
        self.assertIsNone(runtime_ports.works_in_refusal("fake", "x", {"works_in": "memory"}))
        self.assertIsNone(runtime_ports.works_in_refusal("fake", "x", {}))

    def test_llm_ready_says_it_is_off(self):
        import llm_ready
        with mock.patch.object(runtime_ports, "default_name", lambda: "fake"), \
                mock.patch.object(runtime_ports, "no_checked_copy", lambda *a: None):
            self.assertIn("llm.points.<project>/<call>.runtime", llm_ready.unsupported(POINT) or "")
            with mock.patch.object(runtime_fake, "WORKS_IN", ("export",), create=True):
                self.assertIsNone(llm_ready.unsupported(POINT))


class Run(unittest.TestCase):
    def setUp(self):
        runtime_fake.reset()
        self.addCleanup(runtime_fake.reset)
        self.llm = load_llm()
        self.failed = []
        p = mock.patch.object(self.llm, "job_failed", lambda *a: self.failed.append(a))
        p.start()
        self.addCleanup(p.stop)
        self.doc = {"name": "p", "paths": {"workspace": "/nowhere"}}
        self.loaded = []
        self.export = hubconf.delegate_copy("p")
        self.addCleanup(shutil.rmtree, self.export.parent, True)
        self.export.mkdir()

    def test_the_chains_run_takes_the_tier_the_call_was_taken_with(self):
        """llm.py branch: the declaration may have changed since; the caller's environment chooses nothing."""
        self.doc["agents"] = {"implement": {"output": "branch", "tier": "fast"}, "quick": {"tier": "fast"}}
        req = self.export.parent / "request.json"
        req.write_text('{"prompt": "do it"}')
        ran = []
        with mock.patch.object(hubconf, "projects", lambda: {"p": self.doc}), \
                mock.patch.object(self.llm, "run", lambda a: ran.append((a, dict(os.environ))) or 0), \
                mock.patch.dict(os.environ, {"AGENT_JOB_ALLOW": "Bash", "LLM_AUTH": "x"}), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.llm.branch_agent("p", "implement", "strong", req, str(self.export), 60), 0)
            for name in ("quick", "gone"):   # in place, and not declared (any more)
                self.assertEqual(self.llm.branch_agent("p", name, "strong", req, str(self.export), 60), 1)
        [(a, env)] = ran
        self.assertEqual((a.point, a.key, a.prompt, a.cwd, a.timeout_s),
                         (POINT, "p/implement", "do it", str(self.export), 60))
        self.assertEqual((env["AGENT_JOB_PROJECT"], env["AGENT_JOB_TIER"]), ("p", "strong"))
        self.assertFalse({"AGENT_JOB_ALLOW", "LLM_AUTH"} & set(env))

    def run_point(self, cwd, mark=None, project="p", works=("export",), sandboxed=False):
        a = argparse.Namespace(cmd="run", point=POINT, cwd=str(cwd), model=None, prompt_file=None, extra=[],
                               dry_run=False, key=f"{project}/implement", prompt="brief", schema=None, timeout_s=60)
        env = {"AGENT_JOB_PROJECT": project, "HUB_DELEGATE_EXPORT": str(cwd) if mark is None else mark}
        out = io.StringIO()
        get = hubconf.get
        # the owner's pin on the call chooses the runtime (runtime_ports.call_runtime), as it would in hub.json
        conf = {"llm": {"points": {f"{project}/implement": {"runtime": "fake"}}}}
        with mock.patch.dict(os.environ, env), \
                mock.patch.object(hubconf, "get", lambda k, d=None: conf.get(k, get(k, d))), \
                mock.patch.object(runtime_fake, "WORKS_IN", works, create=True), \
                mock.patch.object(runtime_ports, "load", self.load), \
                mock.patch.object(registry, "refresh", lambda *a, **k: {"projects": {"p": self.doc}}), \
                mock.patch.object(registry, "sandbox_enforced", lambda doc: sandboxed), \
                contextlib.redirect_stdout(out):
            rc = self.llm.run(a)
        text = out.getvalue().strip()
        return rc, (json.loads(text.splitlines()[-1]) if text else {})

    def load(self, name=None, *a, **k):
        self.loaded.append(name)
        return runtime_fake

    def test_it_runs_in_its_marked_export(self):
        rc, out = self.run_point(self.export)
        self.assertEqual(len(runtime_fake._ran), 1, out)
        self.assertEqual(self.loaded, ["fake"], "the call's pin chose the runtime")
        self.assertEqual(runtime_fake._ran[0].cwd, str(self.export))

    def test_refused_before_anything_runs(self):
        elsewhere = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, elsewhere, True)
        cases = {"a runtime that can't": dict(cwd=self.export, works=()),
                 "not an export": dict(cwd=elsewhere, mark=str(elsewhere)),
                 "no mark": dict(cwd=self.export, mark=""),
                 "another run's mark": dict(cwd=self.export, mark=str(elsewhere)),
                 "the run's temp folder": dict(cwd=self.export.parent),
                 "not in the registry": dict(cwd=self.export, project="q"),
                 "no project named": dict(cwd=self.export, project=""),
                 "sandboxed": dict(cwd=self.export, sandboxed=True)}
        for what, kw in cases.items():
            with self.subTest(what):
                rc, out = self.run_point(**kw)
                self.assertEqual(rc, 1)
                self.assertTrue(out.get("llm_error"))
        self.assertEqual(runtime_fake._ran, [])
        self.assertEqual(len(self.failed), len(cases))


if __name__ == "__main__":
    unittest.main()
