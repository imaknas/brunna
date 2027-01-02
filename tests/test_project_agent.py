"""A project's own confined agent calls (docs/design/project-agent-calls.md A): `brunna agent <name> < prompt`.

- The registry takes `agents: {<name>: {tier, allow, timeout?}}` and `agents_per_day`, the shape only; the rules each
  declared agent's runs would refuse are listed, never an error.
- A run that loads no tool servers (tool_servers: none) refuses a rule naming one.
- `llm.py agent <project> <name>` runs judgment point project-agent with the declared rules, tier and timeout (never
  the request's), in one of the project's registry folders, behind the billing gate, under the name <project>/<name>.
- cap-runner takes `kind: agent` requests: only declared names, one call per project at a time, daily minutes reserved
  and settled however a call ends, its own pool (one job per project per pool, the least recently served first), a
  deadline of the declared timeout plus a minute, the prompt through platform state.

No agent is started.

    bin/py -m unittest tests.test_project_agent
"""
import contextlib
import importlib.util
import io
import json
import os
import pathlib
import shutil
import signal
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
import hubconf  # noqa: E402
import registry  # noqa: E402
import runtime_claude  # noqa: E402


def load_llm():
    spec = importlib.util.spec_from_file_location("llm_agent", ROOT / "bin" / "llm.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def tmpdir(test) -> pathlib.Path:
    d = pathlib.Path(tempfile.mkdtemp()).resolve()
    test.addCleanup(shutil.rmtree, d, True)
    return d


class Registry(unittest.TestCase):
    def errs(self, **doc):
        return registry.validate_agents(doc)

    def test_a_declared_agent(self):
        self.assertEqual(self.errs(agents={"research": {"tier": "strong", "allow": ["Edit(./data/log.md)",
                                                                                    "WebFetch(domain:example.org)"],
                                                        "timeout": "45m"}}, agents_per_day=60), [])
        self.assertEqual(self.errs(agents={"a-1": {"tier": "fast", "allow": ["Read"]}}), [])

    def test_its_shape(self):
        bad = {"name": {"Bad_Name": {"tier": "fast", "allow": ["Read"]}},
               "keys": {"a": {"tier": "fast", "allow": ["Read"], "model": "x"}},
               "tier": {"a": {"tier": "opus", "allow": ["Read"]}},
               "no allow": {"a": {"tier": "fast"}},
               "empty allow": {"a": {"tier": "fast", "allow": []}},
               "an option": {"a": {"tier": "fast", "allow": ["--dangerously-skip-permissions"]}},
               "two lines": {"a": {"tier": "fast", "allow": ["Edit(x)\nBash"]}},
               "timeout": {"a": {"tier": "fast", "allow": ["Read"], "timeout": "90s"}},
               "no time": {"a": {"tier": "fast", "allow": ["Read"], "timeout": "0m"}}}
        for what, agents in bad.items():
            with self.subTest(what):
                self.assertTrue(self.errs(agents=agents))
        self.assertTrue(self.errs(agents=["a"]))
        for per_day in (0, -5, "60", True, 1.5):
            with self.subTest(per_day=per_day):
                self.assertTrue(self.errs(agents_per_day=per_day))

    BRANCH = {"output": "branch", "tier": "standard", "paths": ["bin/**", "tests/*.py", "docs/**"], "review": "review",
              "timeout": "45m"}

    def test_a_branch_call(self):
        """delegated-branches.md D1: output: branch, the paths it may change, a review that is one of its models:"""
        models = {"review": {"tier": "standard"}}
        self.assertEqual(self.errs(agents={"implement": self.BRANCH}, models=models), [])
        self.assertEqual(self.errs(agents={"a": {"tier": "fast", "allow": ["Read"], "output": "in-place"}}), [])
        self.assertEqual(self.errs(agents={"implement": {**self.BRANCH, "tests": False}}, models=models), [])
        self.assertEqual(self.errs(agents={"implement": {**self.BRANCH, "review": "none"}}), [])
        self.assertTrue(self.errs(agents={"implement": {**self.BRANCH, "review": "none"}}, models={"none": {"tier": "fast"}}))
        b = self.BRANCH
        bad = {"no review": {k: v for k, v in b.items() if k != "review"},
               "review isn't a model": {**b, "review": "other"},
               "allow": {**b, "allow": ["Read"]},
               "no paths": {**b, "paths": []},
               "paths not a list": {**b, "paths": "bin/**"},
               "absolute": {**b, "paths": ["/etc/**"]},
               "up": {**b, "paths": ["../x/**"]},
               "a dot folder": {**b, "paths": [".github/**"]},
               "a dot file": {**b, "paths": ["bin/.env"]},
               "two lines": {**b, "paths": ["bin/**\nx"]},
               "tests": {**b, "tests": "no"},
               "tier": {**b, "tier": "opus"},
               "timeout": {**b, "timeout": "90s"},
               "output": {**b, "output": "elsewhere"},
               "no tier": {k: v for k, v in b.items() if k != "tier"},
               "a folder's slash": {**b, "paths": ["bin/"]},
               "a space": {**b, "paths": [" bin/x"]}}
        for what, decl in bad.items():
            with self.subTest(what):
                self.assertTrue(self.errs(agents={"implement": decl}, models=models))

    def test_in_place_takes_no_branch_keys_and_a_name_is_one_kind(self):
        models = {"review": {"tier": "standard"}}
        self.assertTrue(self.errs(agents={"a": {"tier": "fast", "allow": ["Read"], "output": "in-place",
                                                "paths": ["bin/**"]}}, models=models))
        self.assertTrue(self.errs(agents={"review": {**self.BRANCH}}, models=models))

    def test_a_branch_calls_paths_are_no_security_field(self):
        """only the top level's paths: is the owner's (PLATFORM_OWNED); a call's own paths: are the project's"""
        self.assertIn("paths", registry.PLATFORM_OWNED)
        self.assertNotIn("agents", registry.PLATFORM_OWNED)

    def test_a_tiers_timeout_and_report(self):
        d = {"workspace": pathlib.Path("/nonexistent")}
        ok = {"tier": "full", "run": "true", "when": ["merge"], "timeout": "20m", "report": "build/junit.xml"}
        with mock.patch.object(registry, "resolves", lambda *a, **k: None):
            self.assertEqual(registry.validate_tests({"tests": [ok]}, d), [])
            for what, bad in {"timeout": {**ok, "timeout": "20s"}, "report up": {**ok, "report": "../x.xml"},
                              "report absolute": {**ok, "report": "/tmp/x.xml"}, "report empty": {**ok, "report": ""}}.items():
                with self.subTest(what):
                    self.assertTrue(registry.validate_tests({"tests": [bad]}, d))

    def test_a_tiers_harness_and_writes(self):
        d = {"workspace": pathlib.Path("/nonexistent")}
        ok = {"tier": "full", "run": "true", "when": ["merge"], "harness": ["bin/run-tests", "ruff.toml"],
              "writes": [".state", "build/out"]}
        with mock.patch.object(registry, "resolves", lambda *a, **k: None):
            self.assertEqual(registry.validate_tests({"tests": [ok]}, d), [])
            for what, bad in {"empty": {**ok, "harness": []}, "a pattern": {**ok, "harness": ["bin/*"]},
                              "up": {**ok, "writes": ["../x"]}, "absolute": {**ok, "writes": ["/tmp"]},
                              "the whole tree": {**ok, "writes": ["."]}, "not a list": {**ok, "writes": ".state"},
                              "a harness file in it": {**ok, "writes": ["bin"]}}.items():
                with self.subTest(what):
                    self.assertTrue(registry.validate_tests({"tests": [bad]}, d))

    def test_a_valid_entry_with_agents_and_the_timeout(self):
        self.assertIn("agents", registry.TOP)
        self.assertIn("agents_per_day", registry.TOP)
        self.assertEqual(registry.agent_timeout_s({}), 1800)
        self.assertEqual(registry.agent_timeout_s({"timeout": "45m"}), 2700)
        self.assertEqual(registry.agent_timeout_s({"timeout": "1h"}), 3600)

    def test_both_schemas(self):
        import json
        import minischema
        doc = {"agents": {"research": {"tier": "strong", "allow": ["Read"], "timeout": "45m"}}, "agents_per_day": 60}
        for v in (1, 2):
            schema = json.loads((ROOT / "contracts" / f"project.v{v}.schema.json").read_text())
            props = schema["properties"]
            with self.subTest(v=v):
                self.assertEqual(minischema.errors(props["agents"], doc["agents"]), [])
                self.assertEqual(minischema.errors(props["agents_per_day"], 60), [])
                self.assertTrue(minischema.errors(props["agents"], {"research": {"tier": "strong"}}))
        props = json.loads((ROOT / "contracts" / "project.v2.schema.json").read_text())["properties"]
        self.assertEqual(minischema.errors(props["agents"], {"implement": self.BRANCH}), [])
        self.assertTrue(minischema.errors(props["agents"], {"implement": {**self.BRANCH, "allow": ["Read"]}}))
        for bad in ({"implement": {"tier": "fast", "allow": ["Read"], "output": "in-place", "paths": ["x"]}},
                    {"implement": {k: v for k, v in self.BRANCH.items() if k != "review"}},
                    {"implement": {**self.BRANCH, "paths": [".github/**"]}},
                    {"implement": {**self.BRANCH, "paths": ["bin/.env"]}},
                    {"implement": {**self.BRANCH, "paths": ["../x"]}},
                    {"implement": {**self.BRANCH, "paths": ["bin/"]}}):
            with self.subTest(bad=bad):
                self.assertTrue(minischema.errors(props["agents"], bad))
        tier = {"tier": "full", "run": "true", "when": ["merge"], "timeout": "20m", "report": "build/junit.xml"}
        self.assertEqual(minischema.errors(props["tests"], [tier]), [])

    def test_the_rules_a_run_would_refuse_are_listed(self):
        import runtime_ports
        index = {"projects": {"p": {"name": "p", "agents": {
            "ok": {"tier": "fast", "allow": ["Edit(./data/x.md)"]},
            "server": {"tier": "fast", "allow": ["mcp__github__create_issue"]},
            "outside": {"tier": "fast", "allow": ["Edit(~/x)"]}}}}}
        with mock.patch.object(runtime_ports, "load", lambda *a, **k: runtime_claude):
            out = registry.rules_refused(index)
        self.assertEqual(sorted(out), ["p/agents.outside", "p/agents.server"])
        self.assertIn("mcp__github__create_issue", out["p/agents.server"])

    def test_a_call_pinned_to_another_runtime_is_checked_by_that_one(self):
        """the rule check of a declared agent uses the runtime the owner pinned the call to (runtime_ports.call_runtime),
        as the run does: its refusal of the point, or its rules"""
        import types
        import runtime_ports
        index = {"projects": {"p": {"name": "p", "agents": {
            "ok": {"tier": "fast", "allow": ["Edit(./data/x.md)"]},
            "pinned": {"tier": "fast", "allow": ["Edit(./data/x.md)"]}}}}}
        other = types.SimpleNamespace(point_refusal=lambda point, spec: "it runs no project-agent",
                                      rules_problems=lambda *a, **k: [])
        get = hubconf.get
        conf = {"llm": {"points": {"p/pinned": {"runtime": "codex"}}}}
        with mock.patch.object(runtime_ports, "load", lambda name=None, **k: other if name == "codex" else runtime_claude), \
                mock.patch.object(runtime_ports, "default_name", lambda: "claude"), \
                mock.patch.object(hubconf, "get", lambda k, d=None: conf.get(k, get(k, d))):
            out = registry.rules_refused(index)
        self.assertEqual(sorted(out), ["p/agents.pinned"])
        self.assertIn("codex", out["p/agents.pinned"])

    def test_the_secrets_report_names_an_agents_commands(self):
        import runtime_ports
        ws = tmpdir(self)
        doc = {"name": "p", "paths": {"workspace": str(ws)}, "secrets": [{"name": "t", "path": "secrets/token"}],
               "agents": {"run": {"tier": "fast", "allow": ["Read", "Bash(.venv/bin/python x.py)"]}}}
        out = io.StringIO()
        with mock.patch.object(registry, "sandbox_enforced", lambda doc: False), \
                mock.patch.object(runtime_ports, "load", lambda *a, **k: runtime_claude), contextlib.redirect_stdout(out):
            registry.secrets_report({"projects": {"p": doc}})
        self.assertIn("agents.run", out.getvalue())
        self.assertIn("Bash(.venv/bin/python x.py)", out.getvalue())


class NoServers(unittest.TestCase):
    def test_a_run_that_loads_none_refuses_a_rule_naming_one(self):
        rules = ["Read", "mcp__github", "mcp__github__create_issue"]
        self.assertEqual(runtime_claude.rules_problems(rules, sandboxed=False, network=[], untrusted=False), [])
        problems = runtime_claude.rules_problems(rules, sandboxed=False, network=[], untrusted=False, servers=False)
        self.assertEqual(len(problems), 2)

    def test_the_point_seals_the_run(self):
        import runtime_ports
        task = runtime_ports.Task(point="project-agent", prompt="x", spec={"tool_servers": "none"}, cwd=None,
                                  model=None, output_schema=None, timeout_s=60, env={})
        self.assertTrue(runtime_claude._sealed(task))
        self.assertIsNone(runtime_claude.ambient_servers(task))


class Call(unittest.TestCase):
    def setUp(self):
        import completion
        import runtime_fake
        self.fake, self.completion = runtime_fake, completion
        runtime_fake.reset()
        self.addCleanup(runtime_fake.reset)
        self.fake.set_billing("subscription")
        self.llm = load_llm()
        self.state, self.ws, self.rt = tmpdir(self), tmpdir(self), tmpdir(self)
        self.failed, self.loaded = [], []
        self.doc = {"name": "p", "paths": {"workspace": str(self.ws)}, "agents": {
            "research": {"tier": "strong", "allow": ["Edit(./data/log.md)"], "timeout": "45m"}}}
        for target, attr, value in ((completion, "USAGE", self.state / "llm-usage.jsonl"),
                                    (self.llm, "job_failed", lambda *a: self.failed.append(a)),
                                    (hubconf, "STATE", self.state)):
            p = mock.patch.object(target, attr, value)
            p.start()
            self.addCleanup(p.stop)

    def call(self, request: dict, name="research", cwd=None, env=None, conf=None):
        import runtime_ports
        req = self.state / "req.json"
        req.write_text(json.dumps(request))
        out = io.StringIO()
        get = hubconf.get
        with mock.patch.dict(os.environ, {"AGENT_JOB_MAIL": "1", "LLM_AUTH": "subscription", **(env or {})}), \
                mock.patch.object(runtime_ports, "load", self.load), \
                mock.patch.object(registry, "refresh", lambda *a, **k: {"projects": {"p": self.doc}}), \
                mock.patch.object(hubconf, "get", lambda k, d=None: (conf or {}).get(k, get(k, d))), \
                contextlib.redirect_stdout(out):
            rc = self.llm.project_agent("p", name, req, str(cwd or self.ws))
        return rc, json.loads(out.getvalue())

    def load(self, name=None, *a, **k):
        self.loaded.append(name)
        return self.fake

    def rows(self):
        f = self.completion.USAGE
        return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []

    def test_a_provider_pin_on_an_agent_call_is_refused_not_ignored(self):
        """llm.points.<project>/<agent> naming a provider (a local model, say): an agent call runs on the runtime, so it
        would go where the owner pinned it away from. It doesn't run"""
        rc, out = self.call({"prompt": "look"}, conf={"llm": {"points": {"p/research": {"provider": "local"}}}})
        self.assertEqual(rc, 1)
        self.assertIn("local", out["llm_error"])
        self.assertEqual(self.fake._ran, [], "nothing ran")
        self.assertEqual(self.rows(), [])

    def test_it_runs_what_the_registry_declares(self):
        schema = {"type": "object"}
        rc, out = self.call({"prompt": "look", "schema": schema, "allow": ["Bash"], "timeout": "1h"})
        self.assertEqual(rc, 0, out)
        [task] = self.fake._ran
        self.assertEqual((task.point, task.prompt, task.cwd), ("project-agent", "look", str(self.ws)))
        self.assertEqual(json.loads(task.env["AGENT_JOB_ALLOW"]), ["Edit(./data/log.md)"])   # never the request's
        self.assertEqual((task.env["AGENT_JOB_PROJECT"], task.env["AGENT_JOB_TIER"]), ("p", "strong"))
        self.assertNotIn("AGENT_JOB_MAIL", task.env)
        self.assertEqual(task.timeout_s, 2700)
        self.assertEqual(task.output_schema, schema)
        spec = self.llm.points()["points"]["project-agent"]
        self.assertEqual(task.model, self.llm.model_for("p/research", {**spec, "model_group": "strong"}))
        self.assertEqual(out["llm_point"], "p/research")
        [row] = self.rows()
        self.assertEqual((row["point"], row["billing"], row["project"]), ("p/research", "subscription", "p"))

    def test_the_runtime_folder_too_but_nowhere_else(self):
        self.doc["paths"]["runtime"] = str(self.rt)
        with mock.patch.object(registry, "dirs", lambda doc: {"workspace": self.ws, "runtime": self.rt}):
            self.assertEqual(self.call({"prompt": "x"}, cwd=self.rt)[0], 0)
            for elsewhere in (self.ws / "sub", self.state):
                elsewhere.mkdir(exist_ok=True)
                with self.subTest(cwd=elsewhere):
                    rc, out = self.call({"prompt": "x"}, cwd=elsewhere)
                    self.assertEqual(rc, 1)
                    self.assertTrue(out["llm_error"])
        self.assertEqual(len(self.fake._ran), 1)

    def test_refused_before_anything_runs(self):
        cases = {"undeclared": ({"prompt": "x"}, "other", None),
                 "empty prompt": ({"prompt": "  "}, "research", None),
                 "schema not an object": ({"prompt": "x", "schema": []}, "research", None),
                 "over the limit": ({"prompt": "x"}, "research", {"cap_runner.agent_max_timeout_s": 1800}),
                 "no tier": ({"prompt": "x"}, "untiered", None)}
        self.doc["agents"]["untiered"] = {"allow": ["Read"]}
        for what, (req, name, conf) in cases.items():
            with self.subTest(what):
                rc, out = self.call(req, name=name, conf=conf)
                self.assertEqual(rc, 1)
                self.assertTrue(out["llm_error"])
        self.assertEqual(self.fake._ran, [])
        self.assertEqual(len(self.failed), len(cases))

    def test_a_branch_call_never_runs_in_place(self):
        """delegated-branches.md D6: it runs only as its chain, never its agent alone, without tests or review."""
        self.doc["agents"]["implement"] = {"output": "branch", "tier": "standard", "paths": ["bin/**"],
                                           "review": "review"}
        self.doc["models"] = {"review": {"tier": "standard"}}
        rc, out = self.call({"prompt": "do it"}, name="implement")
        self.assertEqual(rc, 1)
        self.assertIn("p/implement", out["llm_error"])
        self.assertEqual(self.fake._ran, [])

    def test_the_billing_gate(self):
        self.fake.set_billing("unknown")
        rc, out = self.call({"prompt": "x"})
        self.assertEqual(rc, 1)
        self.assertEqual(self.fake._ran, [])
        self.fake.set_billing("metered")
        self.assertEqual(self.call({"prompt": "x"})[0], 1)
        self.doc["metered_models"] = True
        self.assertEqual(self.call({"prompt": "x"})[0], 0)

    def test_the_owners_pin_is_per_call_else_the_points(self):
        rc, _out = self.call({"prompt": "x"}, conf={"llm": {"points": {"p/research": {"model": "pinned"},
                                                                        "project-agent": {"model": "point"}}}})
        self.assertEqual(rc, 0)
        self.assertEqual(self.fake._ran[-1].model, "pinned")
        rc, _out = self.call({"prompt": "x"}, conf={"llm": {"points": {"project-agent": {"model": "point"}}}})
        self.assertEqual(self.fake._ran[-1].model, "point")

    def test_the_owners_runtime_pin_is_per_call_else_the_points(self):
        """llm.points.<project>/<name>.runtime chooses the runtime a call runs on (docs/design/delegated-branches.md
        D1): the project names the work, the owner who does it"""
        pins = {"p/research": {"runtime": "fake"}, "project-agent": {"runtime": "claude"}}
        rc, out = self.call({"prompt": "x"}, conf={"llm": {"points": pins}})
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.loaded[-1], "fake")
        self.assertEqual(self.rows()[-1]["provider"], "fake")
        rc, out = self.call({"prompt": "x"}, conf={"llm": {"points": {"project-agent": {"runtime": "fake"}}}})
        self.assertEqual((rc, self.loaded[-1]), (0, "fake"))

    def test_a_provider_pin_naming_the_calls_own_runtime_runs(self):
        rc, out = self.call({"prompt": "x"}, conf={"llm": {"points": {
            "p/research": {"runtime": "fake", "provider": "fake", "model": "m"}}}})
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.fake._ran[-1].model, "m")

    def test_a_runtime_pin_naming_no_runtime_is_refused_with_why(self):
        rc, out = self.call({"prompt": "x"}, conf={"llm": {"points": {"p/research": {"runtime": "nosuch"}}}})
        self.assertEqual(rc, 1)
        self.assertIn("nosuch", out["llm_error"])
        self.assertEqual(self.fake._ran, [])

    def test_doctor_sees_the_runtime_a_call_runs_on(self):
        """project_calls: a provider pin on an agent call is listed as refused unless it names the call's runtime"""
        get = hubconf.get
        conf = {"llm": {"points": {"p/research": {"runtime": "fake", "provider": "fake"}}}}
        with mock.patch.object(hubconf, "projects", lambda: {"p": self.doc}), \
                mock.patch.object(hubconf, "get", lambda k, d=None: conf.get(k, get(k, d))):
            _calls, stale, agent_pins = self.llm.project_calls()
        self.assertEqual((stale, agent_pins), ([], []))

    def test_rules_the_runtime_refuses(self):
        self.fake.set_rule_problems(["Edit(~/x) names a path that isn't relative to the run's folder"])
        rc, out = self.call({"prompt": "x"})
        self.assertEqual(rc, 1)
        self.assertIn("Edit(~/x)", out["llm_error"])
        self.assertEqual(self.fake._ran, [])

    def test_no_coding_agent(self):
        import runtime_ports

        def unsupported(*a, **k):
            raise runtime_ports.Unsupported("no coding agent here")
        req = self.state / "req.json"
        req.write_text(json.dumps({"prompt": "x"}))
        out = io.StringIO()
        with mock.patch.object(runtime_ports, "load", unsupported), contextlib.redirect_stdout(out), \
                mock.patch.object(registry, "refresh", lambda *a, **k: {"projects": {"p": self.doc}}), \
                mock.patch.dict(os.environ, {}):
            self.assertEqual(self.llm.project_agent("p", "research", req, str(self.ws)), 1)
        self.assertIn("no coding agent here", json.loads(out.getvalue())["llm_error"])


def load_cap_runner():
    import importlib.machinery
    loader = importlib.machinery.SourceFileLoader("cap_runner_agent", str(ROOT / "bin" / "cap-runner.py"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    m = importlib.util.module_from_spec(spec)
    loader.exec_module(m)
    return m


class Runner(unittest.TestCase):
    def setUp(self):
        self.cr = cr = load_cap_runner()
        self.tmp = tmpdir(self)
        self.ws, self.state = self.tmp / "ws", self.tmp / "state"
        self.ws.mkdir()
        self.state.mkdir()
        self.agents = {"research": {"tier": "strong", "allow": ["Read"], "timeout": "45m"},
                       "quick": {"tier": "fast", "allow": ["Read"], "timeout": "10m"}}
        self.elig = {"p": {"dirs": [self.ws], "caps": [], "models": {"m": {"tier": "fast"}}, "agents": self.agents,
                           "agents_per_day": None}}
        self.started, self.conf = [], {}
        test = self

        class FakeProc:
            def __init__(self):
                self.pid = 4242 + len(test.started)
                self.rc = None

            def poll(self):
                return self.rc

        def popen(argv, **kw):
            proc = FakeProc()
            self.started.append((argv, kw, proc))
            return proc
        for target, value in (("eligible", lambda: self.elig), ("DIR", self.state), ("LOG", self.state / "log.jsonl"),
                              ("MINUTES", self.state / "agent-minutes.json"), ("ACTIVE", self.state / "active.json"),
                              ("exclude_hub_run", lambda project, ws: None),
                              ("conf", lambda key, default: self.conf.get(key, default))):
            p = mock.patch.object(cr, target, value)
            p.start()
            self.addCleanup(p.stop)
        self.real_popen = cr.subprocess.Popen
        import proc_tree
        for target, attr, value in ((cr.subprocess, "Popen", popen), (proc_tree, "descendants", lambda pid: []), (cr, "process_started", lambda pid: None),
                                    (cr.Runner, "kill", staticmethod(lambda pgid, sig: None))):
            p = mock.patch.object(target, attr, value)
            p.start()
            self.addCleanup(p.stop)

    def put(self, job_id, ws=None, **req):
        d = (ws or self.ws) / ".hub-run" / "requests"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{job_id}.json").write_text(json.dumps({"v": 1, "id": job_id, "kind": "agent", **req}))

    def state_of(self, job_id, ws=None):
        return json.loads(((ws or self.ws) / ".hub-run" / "jobs" / job_id / "state.json").read_text())

    def ledger(self):
        """{<project>/<id>: entry}: the runner's own keys carry a suffix of their own"""
        f = self.state / "agent-minutes.json"
        jobs = json.loads(f.read_text())["jobs"] if f.exists() else {}
        return {k.rsplit("/", 1)[0]: v for k, v in jobs.items()}

    def entries(self):
        f = self.state / "agent-minutes.json"
        return list(json.loads(f.read_text())["jobs"].values()) if f.exists() else []

    def test_a_declared_call_runs_llm_agent_in_the_folder_it_came_from(self):
        self.put("a1", name="research", prompt="look", schema={"type": "object"})
        r = self.cr.Runner()
        r.scan()
        r.start_ready()
        [(argv, kw, _proc)] = self.started
        self.assertNotIn("sandbox-exec", " ".join(argv))
        i = argv.index("agent")
        self.assertEqual(argv[i:i + 3], ["agent", "p", "research"])
        self.assertEqual(argv[argv.index("--cwd") + 1], str(self.ws))
        inp = pathlib.Path(argv[argv.index("--request") + 1])
        self.assertEqual(inp.parent, self.state / "p", "the prompt is read from platform state")
        self.assertEqual(json.loads(inp.read_text()), {"prompt": "look", "schema": {"type": "object"}})
        self.assertNotIn("LLM_AUTH", kw["env"])
        self.assertEqual(self.state_of("a1")["state"], "running")
        job = r.running[0]
        self.assertAlmostEqual(job.deadline - job.started, 45 * 60 + 60)
        self.assertEqual(self.ledger()["p/a1"]["reserved"], 45)

    def test_refused_by_the_runner(self):
        cases = {"b1": {"name": "other", "prompt": "x"}, "b2": {"name": "research", "prompt": " "},
                 "b3": {"name": "research", "prompt": "x", "schema": "no"},
                 "b6": {"name": "research", "prompt": "x", "base": "main"}}   # only a branch call takes a base
        for job_id, req in cases.items():
            self.put(job_id, **req)
        self.conf["agent_max_timeout_s"] = 1800
        self.put("b4", name="research", prompt="x")
        r = self.cr.Runner()
        r.scan()
        for job_id in [*cases, "b4"]:
            with self.subTest(job_id):
                self.assertEqual(self.state_of(job_id)["state"], "rejected")
        self.assertEqual(self.ledger(), {})

    def test_one_call_per_project_at_a_time(self):
        self.put("c1", name="quick", prompt="x")
        r = self.cr.Runner()
        r.scan()
        self.put("c2", name="quick", prompt="y")
        r.scan()
        self.assertEqual(self.state_of("c2")["state"], "rejected")
        r.start_ready()
        self.put("c3", name="quick", prompt="z")   # a nested call, from the running one's script
        r.scan()
        self.assertEqual(self.state_of("c3")["state"], "rejected")
        self.assertEqual(list(self.ledger()), ["p/c1"])

    def test_an_agent_doesnt_hold_up_its_projects_other_requests(self):
        self.put("d1", name="quick", prompt="x")
        r = self.cr.Runner()
        r.scan()
        r.start_ready()
        d = self.ws / ".hub-run" / "requests"
        (d / "d2.json").write_text(json.dumps({"v": 1, "id": "d2", "kind": "complete", "point": "m", "prompt": "q"}))
        r.scan()
        r.start_ready()
        self.assertEqual([j.id for j in r.running], ["d1", "d2"])

    def test_the_agent_pool_and_who_goes_first(self):
        ws2, ws3 = self.tmp / "ws2", self.tmp / "ws3"
        for name, ws in (("q", ws2), ("s", ws3)):
            ws.mkdir()
            self.elig[name] = {**self.elig["p"], "dirs": [ws]}
        r = self.cr.Runner()
        r.served[("agent", "p")] = 1.0   # p was served before, q and s never
        for job_id, ws in (("e1", self.ws), ("e2", ws2), ("e3", ws3)):
            self.put(job_id, ws=ws, name="quick", prompt="x")
        r.scan()
        r.start_ready()
        self.assertEqual(len(r.running), 1, "one agent call at a time across projects")
        self.assertNotEqual(r.running[0].project, "p", "p was served most recently")

    def test_minutes_reserved_then_settled_however_it_ends(self):
        r = self.cr.Runner()
        self.put("f1", name="quick", prompt="x")
        r.scan()
        r.start_ready()
        job = r.running[0]
        job.started -= 125
        self.started[0][2].rc = 0
        r.poll()
        self.assertEqual(self.ledger()["p/f1"]["used"], 3)
        self.assertEqual(self.state_of("f1")["kind"], "agent")
        # a runner that restarts settles what the gone one reserved, up to now
        self.put("f2", name="quick", prompt="x")
        r.scan()
        self.cr.Runner().recover()
        self.assertEqual(self.ledger()["p/f2"]["used"], 0)

    def test_a_deadline_kill_is_124_and_settled(self):
        r = self.cr.Runner()
        self.put("g1", name="quick", prompt="x")
        r.scan()
        r.start_ready()
        job = r.running[0]
        job.deadline = 0
        r.poll()
        self.assertTrue(job.timed_out)
        self.started[0][2].rc = -15
        job.started -= 11 * 60
        r.poll()
        st = self.state_of("g1")
        self.assertEqual((st["exit"], st["timed_out"]), (124, True))
        self.assertEqual(self.ledger()["p/g1"]["used"], 10, "never more than it reserved")

    def test_queued_past_its_timeout_is_refused_and_settled(self):
        self.conf["agent_concurrency"] = 0
        r = self.cr.Runner()
        self.put("h1", name="quick", prompt="x")
        r.scan()
        r.queue[0].queued -= 11 * 60
        r.start_ready()
        self.assertEqual(self.state_of("h1")["state"], "rejected")
        self.assertEqual(self.ledger()["p/h1"]["used"], 0)

    def ask_stop(self, r, job_id, target, ws=None):
        d = (ws or self.ws) / ".hub-run" / "requests"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{job_id}.json").write_text(json.dumps({"v": 1, "id": job_id, "kind": "stop", "job": target}))
        r.scan()
        return self.state_of(job_id, ws)

    def test_a_project_stops_its_own_running_call(self):
        killed = []
        r = self.cr.Runner()
        self.put("k1", name="quick", prompt="x")
        r.scan()
        r.start_ready()
        with mock.patch.object(self.cr.Runner, "kill", staticmethod(lambda pgid, sig: killed.append((pgid, sig)))):
            self.assertEqual(self.ask_stop(r, "s1", "k1")["state"], "done")
            pid = self.started[0][2].pid
            self.assertEqual(killed, [(pid, signal.SIGTERM)])
            r.poll()
            self.assertEqual(len(killed), 1, "it has a moment to end")
            r.running[0].killed_at -= 6
            r.poll()
            self.assertEqual(killed[-1], (pid, signal.SIGKILL))
            self.started[0][2].rc = -15
            r.poll()
        st = self.state_of("k1")
        self.assertEqual((st["state"], st["exit"], st["stopped"], st["timed_out"]), ("done", 143, True, False))
        self.assertEqual(self.ask_stop(r, "s2", "k1")["state"], "rejected", "it is over")

    def test_another_projects_job_is_as_one_that_isnt_there(self):
        ws2 = self.tmp / "ws2"
        ws2.mkdir()
        self.elig["q"] = {**self.elig["p"], "dirs": [ws2]}
        r = self.cr.Runner()
        self.put("k1", name="quick", prompt="x")
        r.scan()
        r.start_ready()
        theirs, none = self.ask_stop(r, "s1", "k1", ws2), self.ask_stop(r, "s2", "nope", ws2)
        self.assertEqual((theirs["state"], theirs["reason"]), ("rejected", none["reason"]))
        self.assertFalse(r.running[0].stopping)

    def test_a_tool_in_a_session_of_its_own_goes_with_the_call(self):
        killed = []
        self.put("k1", name="quick", prompt="x")
        r = self.cr.Runner()
        r.scan()
        r.start_ready()
        import proc_tree
        began = {71: 5.0, 72: 5.0}
        below = {71: [73]}   # started after it was told to end
        with mock.patch.object(proc_tree, "descendants", lambda pid: below.get(pid, [71, 72])), \
                mock.patch.object(self.cr, "process_started", began.get), \
                mock.patch.object(self.cr.os, "kill", lambda pid, sig: killed.append((pid, sig))):
            self.ask_stop(r, "s1", "k1")
            self.assertEqual(killed, [], "it has a moment to end")
            began[72] = 900.0   # its number is another process's by now
            self.started[0][2].rc = -15
            r.poll()
        self.assertEqual(killed, [(73, signal.SIGKILL), (71, signal.SIGKILL)])

    def test_a_job_that_ended_by_itself_isnt_called_stopped(self):
        r = self.cr.Runner()
        self.put("k1", name="quick", prompt="x")
        r.scan()
        r.start_ready()
        self.started[0][2].rc = 0
        self.assertEqual(self.ask_stop(r, "s1", "k1")["state"], "rejected")
        r.poll()
        self.assertNotIn("stopped", self.state_of("k1"))

    def test_a_stop_sent_right_after_its_job_finds_it(self):
        r = self.cr.Runner()
        self.conf["agent_concurrency"] = 0
        self.put("z1", name="quick", prompt="x")
        d = self.ws / ".hub-run" / "requests"
        (d / "a1.json").write_text(json.dumps({"v": 1, "id": "a1", "kind": "stop", "job": "z1"}))
        r.scan()
        self.assertEqual((self.state_of("a1")["state"], self.state_of("z1")["stopped"]), ("done", True))

    def test_a_queued_call_is_stopped_before_it_starts(self):
        self.conf["agent_concurrency"] = 0
        r = self.cr.Runner()
        self.put("k1", name="quick", prompt="x")
        r.scan()
        self.ask_stop(r, "s1", "k1")
        r.start_ready()
        self.assertEqual((r.queue, self.started), ([], []))
        self.assertEqual((self.state_of("k1")["state"], self.state_of("k1")["stopped"]), ("rejected", True))
        self.assertEqual(self.ledger()["p/k1"]["used"], 0)

    def test_the_daily_minutes(self):
        m = self.cr.Minutes()

        def why(*a):
            return m.reserve(*a)[0]
        self.assertEqual(why("p", "1", 45 * 60, None), "")
        two = m.reserve("p", "2", 45 * 60, None)
        self.assertEqual(two[0], "")
        self.assertTrue(why("p", "3", 60, None), "90 minutes a project by default")
        m.settle(two[1], 10 * 60)
        self.assertEqual(why("p", "3", 30 * 60, None), "")
        self.assertTrue(why("q", "1", 60, 0) == "" and why("s", "1", 60, 1) == "")
        self.assertTrue(why("s", "2", 60, 1), "agents_per_day lowers the share")
        self.assertTrue(why("t", "1", 60, 500) == "" and why("t", "2", 90 * 60, 500), "never raises it")
        self.conf["agent_minutes_per_day"] = 90
        self.assertTrue(why("u", "1", 10 * 60, None), "the platform's day is full")

    def test_an_id_used_again_doesnt_replace_what_was_spent(self):
        r = self.cr.Runner()
        for ws in (self.ws, self.tmp / "rt"):
            ws.mkdir(exist_ok=True)
        self.elig["p"]["dirs"] = [self.ws, self.tmp / "rt"]
        for _round in range(3):
            self.put("k1", name="research", prompt="x")   # 45 minutes each
            r.scan()
            r.start_ready()
            if r.running:
                r.running[0].started -= 45 * 60
                self.started[-1][2].rc = 0
                r.poll()
            import shutil as sh
            sh.rmtree(self.ws / ".hub-run" / "jobs", ignore_errors=True)   # the project removes its job folders
        self.assertEqual(sum(e["used"] for e in self.entries()), 90, "two calls fit the day's 90 minutes, not three")
        self.put("k2", ws=self.tmp / "rt", name="quick", prompt="x")
        r.scan()
        self.assertEqual(self.state_of("k2", ws=self.tmp / "rt")["state"], "rejected")

    def test_a_job_folder_that_cant_be_written_wedges_nothing(self):
        import shutil as sh
        r = self.cr.Runner()
        self.put("w1", name="quick", prompt="x")
        r.scan()
        r.start_ready()
        sh.rmtree(self.ws / ".hub-run")   # the project removes it while the agent runs
        self.started[0][2].rc = 0
        r.poll()
        self.assertEqual(r.running, [])
        self.assertIsNotNone(self.entries()[0]["used"])
        self.put("w2", name="quick", prompt="y")
        r.scan()
        r.start_ready()
        self.assertEqual([j.id for j in r.running], ["w2"])

    def test_a_start_whose_state_cant_be_written_leaves_no_run_behind(self):
        killed = []
        r = self.cr.Runner()
        self.put("x1", name="quick", prompt="x")
        r.scan()
        with mock.patch.object(self.cr, "write_state", mock.Mock(side_effect=OSError("planted link"))), \
                mock.patch.object(self.cr.Runner, "kill", staticmethod(lambda pgid, sig: killed.append(pgid))):
            r.start_ready()
        self.assertEqual(r.running, [])
        self.assertEqual(killed, [self.started[0][2].pid])
        self.assertEqual(self.entries()[0]["used"], 0)

    def test_a_restart_kills_only_what_the_runner_recorded(self):
        killed = []
        self.put("y1", name="quick", prompt="x")
        r = self.cr.Runner()
        r.scan()
        r.start_ready()
        mine = r.running[0]
        # the project writes another pid into its own state.json: never killed on its word
        d = self.ws / ".hub-run" / "jobs" / "y1"
        (d / "state.json").write_text(json.dumps({"state": "running", "pid": 1}))
        with mock.patch.object(self.cr, "process_started", lambda pid: mine.started if pid == mine.proc.pid else None), \
                mock.patch.object(self.cr.Runner, "kill", staticmethod(lambda pgid, sig: killed.append(pgid))):
            self.cr.Runner().recover()
        self.assertEqual(killed, [mine.proc.pid])
        self.assertEqual(self.state_of("y1")["state"], "lost")
        # a pid that started at another time (reused after a reboot) is left alone
        killed.clear()
        with mock.patch.object(self.cr, "process_started", lambda pid: mine.started + 3600), \
                mock.patch.object(self.cr.Runner, "kill", staticmethod(lambda pgid, sig: killed.append(pgid))):
            self.cr.Runner().recover()
        self.assertEqual(killed, [])

    def test_process_started(self):
        import time
        cr = load_cap_runner()   # its own process_started, and the real Popen for ps
        with mock.patch.object(cr.subprocess, "Popen", self.real_popen):
            here = cr.process_started(os.getpid())
            gone = cr.process_started(2 ** 22 + 12345)
        self.assertIsNotNone(here)
        self.assertLess(here, time.time() + 2)
        self.assertIsNone(gone)

    def test_eligible_takes_a_project_that_only_declares_agents(self):
        import types
        cr = load_cap_runner()
        rt = self.tmp / "rt"
        rt.mkdir()
        doc = {"name": "a", "agents": self.agents}
        fake = types.SimpleNamespace(dirs=lambda d: {"workspace": self.ws, "runtime": rt})
        with mock.patch.object(cr.hubconf, "projects", lambda: {"a": doc}), mock.patch.dict(sys.modules, {"registry": fake}):
            out = cr.eligible()
        self.assertEqual(out["a"]["dirs"], [self.ws, rt])
        self.assertEqual(out["a"]["agents"], self.agents)


class Branch(Runner):
    """A branch call's job (docs/design/delegated-branches.md D6): its pool, its minutes, restarts. Runner's own tests run
    again here with one declared beside them."""

    def setUp(self):
        super().setUp()
        import delegate_chain
        self.dc = delegate_chain
        self.agents["implement"] = {"output": "branch", "tier": "strong", "paths": ["bin/**"], "review": "m",
                                    "timeout": "45m"}
        self.refused, self.hub, self.cleaned = None, {}, []
        real = hubconf.get
        for target, attr, value in (
                (delegate_chain, "DIR", self.state), (delegate_chain, "refusal", lambda p, n: self.refused),
                (delegate_chain, "clean", lambda f: self.cleaned.append(f.name)), (self.cr, "BRANCH_MINUTES", self.state / "branch.json"),
                (self.cr, "RESTART_WAITS", self.state / "waits.json"),
                (hubconf, "get", lambda k, d=None: self.hub[k] if k in self.hub else
                 d if k.startswith("agents.") else real(k, d))):
            p = mock.patch.object(target, attr, value)
            p.start()
            self.addCleanup(p.stop)

    def ask(self, job_id, **req):
        self.put(job_id, name="implement", prompt="do it", base="abc", **req)

    def branch_ledger(self):
        f = self.state / "branch.json"
        return {k.split("/")[1]: v for k, v in json.loads(f.read_text())["jobs"].items()} if f.exists() else {}

    def test_its_chain_is_started_from_platform_state(self):
        self.ask("i1")
        r = self.cr.Runner()
        r.scan()
        r.start_ready()
        [(argv, _kw, proc)] = self.started
        folder = self.dc.folder_of("p", "i1")
        self.assertEqual(argv[-2:], ["run", str(folder)])
        s = self.dc.load(folder)
        self.assertEqual((s["brief"], s["ref"], s["decl"]["paths"]), ("do it", "abc", ["bin/**"]))
        self.assertEqual(self.branch_ledger()["i1"]["reserved"], 90, "the first run and one fix round")
        self.assertEqual(self.ledger(), {}, "not counted with in-place calls")
        (folder / "state.json").write_text(json.dumps({**s, "agent_s": 200}))
        proc.rc = 0
        r.poll()
        self.assertEqual(self.branch_ledger()["i1"]["used"], 4, "what its agent runs took")
        self.assertEqual((self.state_of("i1")["kind"], self.state_of("i1")["exit"]), ("branch", 0))
        self.assertTrue(self.dc.load(folder)["ended"])

    def test_a_call_without_tests_has_no_fix_round_to_reserve(self):
        self.agents["implement"]["tests"] = False
        self.ask("i1")
        r = self.cr.Runner()
        r.scan()
        r.start_ready()
        self.assertEqual(self.branch_ledger()["i1"]["reserved"], 45)
        self.assertIs(self.dc.load(self.dc.folder_of("p", "i1"))["decl"]["tests"], False)

    def test_refused_before_anything_is_kept(self):
        self.ask("i1", schema={"type": "object"})
        self.put("i2", name="implement", prompt="x", base="--upload-pack=x")
        r = self.cr.Runner()
        r.scan()
        self.refused = "no runtime runs it"
        self.ask("i3")
        r.scan()
        self.refused, self.hub = None, {"agents.branch_minutes_per_project": 60}
        self.ask("i4")
        r.scan()
        for i in ("i1", "i2", "i3", "i4"):
            self.assertEqual(self.state_of(i)["state"], "rejected", i)
        self.assertIn("no runtime runs it", self.state_of("i3")["reason"])
        self.assertEqual(self.branch_ledger(), {})
        self.assertEqual(list(self.state.glob("p/*.branch")), [])

    def test_two_of_a_project_beside_an_in_place_call(self):
        self.hub = {"agents.branch_minutes_per_project": 900}
        self.conf.update(branch_minutes_per_day=900, branch_concurrency=3)
        self.put("q1", name="quick", prompt="x")
        for i in ("i1", "i2", "i3"):
            self.ask(i)
        r = self.cr.Runner()
        r.scan()
        r.start_ready()
        self.assertEqual(sorted(j.id for j in r.running), ["i1", "i2", "q1"])

    def test_what_a_queued_call_waits_for(self):
        self.hub = {"agents.branch_minutes_per_project": 900}
        self.conf.update(branch_minutes_per_day=900, branch_concurrency=3)
        ws2 = self.tmp / "ws2"
        ws2.mkdir()
        self.elig["q"] = {**self.elig["p"], "dirs": [ws2]}
        for i in ("i1", "i2", "i3", "i4"):
            self.ask(i)
        self.ask("j1", ws=ws2)
        r = self.cr.Runner()
        r.scan()
        r.start_ready()
        self.assertEqual({k: self.state_of("i4")[k] for k in ("state", "ahead", "own", "others", "held")},
                         {"state": "queued", "ahead": 1, "own": ["i1", "i2"], "others": 1, "held": False})
        self.assertNotIn("j1", json.dumps(self.state_of("i4")), "another project's is a number")
        with mock.patch.object(self.cr, "write_state") as write:
            r.start_ready()
            self.assertFalse(write.called, "said when it changes")
        self.started[0][2].rc = 0
        r.poll()
        r.start_ready()
        self.assertEqual((self.state_of("i4")["ahead"], self.state_of("i4")["own"]), (0, ["i2", "i3"]))

    def test_a_quiet_time_keeps_a_new_one_queued(self):
        """Another project's (docs/design/quiet-times.md): one a restart cut goes on, its time counting since it began."""
        import quiet
        held = {"id": "q1", "project": "other", "start": time.time() - 60, "end": time.time() + 600, "why": "speed"}
        with mock.patch.object(quiet, "hold", lambda project, seconds=0, now=None: held):
            self.ask("i1")
            r = self.cr.Runner()
            r.scan()
            r.start_ready()
            self.assertEqual((self.started, self.state_of("i1")["state"]), ([], "queued"))
            self.assertIn("other", self.state_of("i1")["quiet"])
            folder = self.dc.folder_of("p", "i1")
            (folder / "state.json").write_text(json.dumps({**self.dc.load(folder), "began": time.time() - 60}))
            r.start_ready()
            self.assertEqual(len(self.started), 1)

    def test_a_stopped_chain_is_told_why_and_a_restart_keeps_the_wish(self):
        self.ask("i1")
        r = self.cr.Runner()
        r.scan()
        r.start_ready()
        folder = self.dc.folder_of("p", "i1")
        self.ask_stop(r, "s1", "i1")
        self.assertEqual(self.dc.stop_asked(folder), self.dc.ASKED)
        again = self.cr.Runner()   # the runner went before the chain had answered
        again.recover()
        self.conf["branch_concurrency"] = 0
        again.start_ready()
        self.assertEqual([j.id for j in again.running], ["i1"], "whatever the limits: it only says what stands")
        self.assertEqual(self.dc.stop_asked(folder), self.dc.ASKED)
        again.running[0].deadline = 0
        again.poll()
        self.assertFalse(again.running[0].timed_out)
        self.started[-1][2].rc = 0
        again.poll()
        self.assertEqual((self.state_of("i1")["stopped"], self.state_of("i1")["exit"]), (True, 0))
        self.assertTrue(self.dc.load(folder)["ended"])

    def test_a_chain_killed_as_it_started_is_asked_once_more(self):
        self.ask("i1")
        r = self.cr.Runner()
        r.scan()
        r.start_ready()
        self.ask_stop(r, "s1", "i1")
        for n in (1, 2):
            self.assertEqual(len(self.started), n)
            self.started[-1][2].rc = -15
            r.poll()
            r.start_ready()
        self.assertEqual((len(self.started), r.queue, r.running), (2, [], []))
        self.assertEqual(self.state_of("i1")["state"], "done")

    def test_a_stop_beside_the_limit_outlives_a_restart(self):
        self.ask("i1")
        r = self.cr.Runner()
        r.scan()
        r.start_ready()
        folder = self.dc.folder_of("p", "i1")
        r.running[0].deadline = 0
        r.poll()
        self.assertEqual(self.dc.stop_asked(folder), self.dc.LIMIT)
        killed = []
        with mock.patch.object(self.cr.Runner, "kill", staticmethod(lambda *a: killed.append(a))):
            self.assertEqual(self.ask_stop(r, "s1", "i1")["state"], "done")
        self.assertEqual((killed, self.dc.stop_asked(folder)), ([], self.dc.ASKED), "it was told to end already")
        again = self.cr.Runner()
        again.recover()
        again.start_ready()
        self.assertTrue(again.running[0].stopping)

    def test_a_kept_result_is_still_handed_over_and_a_worn_chain_says_what_stands(self):
        for i, kept in (("i1", True), ("i2", False)):
            with self.subTest(i):
                self.ask(i)
                r = self.cr.Runner()
                r.scan()
                r.start_ready()
                folder = self.dc.folder_of("p", i)
                s = self.dc.load(folder)
                (folder / "state.json").write_text(json.dumps({**s, "starts": self.dc.MAX_STARTS}))
                if kept:
                    (folder / "result.json").write_text("{}")
                self.ask_stop(r, f"s{i}", i)
                again = self.cr.Runner()
                again.recover()
                again.start_ready()
                self.assertEqual([j.id for j in again.running], [i])
                self.started[-1][2].rc = -15   # as it started
                again.poll()
                again.start_ready()
                self.assertEqual([j.id for j in again.running], [i], "once more")
                self.started[-1][2].rc = 0
                again.poll()
                self.assertEqual(self.state_of(i)["exit"], 0)

    def test_a_limit_from_before_a_restart_is_no_wish(self):
        self.ask("i1")
        r = self.cr.Runner()
        r.scan()
        r.start_ready()
        folder = self.dc.folder_of("p", "i1")
        self.dc.ask_stop(folder, self.dc.LIMIT)
        again = self.cr.Runner()
        again.recover()
        again.start_ready()
        self.assertIsNone(self.dc.stop_asked(folder))
        self.assertFalse(again.running[0].stopping)

    def test_no_new_chain_while_a_restart_waits(self):
        import time
        self.ask("i1")
        r = self.cr.Runner()
        r.scan()
        waits = self.state / "waits.json"
        waits.write_text(json.dumps({"local.brunna.cap-runner": time.time() - 60}))
        r.start_ready()
        r.note_active()
        self.assertEqual((r.running, len(r.queue)), ([], 1))
        self.assertEqual(json.loads((self.state / "active.json").read_text())["jobs"], 0, "it holds no restart back")
        waits.write_text(json.dumps({"local.brunna.cap-runner": time.time() - 5 * 3600, "local.x": time.time()}))
        r.leaving = True
        r.start_ready()
        self.assertEqual(r.running, [])
        r.leaving = False   # a record render-services no longer keeps doesn't hold it for good
        r.start_ready()
        self.assertEqual([j.id for j in r.running], ["i1"])

    def test_a_restart_goes_on_with_it(self):
        self.ask("i1")
        self.ask("i2")
        r = self.cr.Runner()
        r.scan()
        r.start_ready()
        gone = self.dc.folder_of("p", "i2")
        shutil.rmtree(self.ws / ".hub-run" / "jobs" / "i2")   # its asker's folder is gone: nobody reads the result
        again = self.cr.Runner()
        again.recover()
        self.assertEqual([j.id for j in again.queue], ["i1"])
        self.assertEqual(self.state_of("i1")["state"], "queued")
        self.assertIsNone(self.branch_ledger()["i1"]["used"], "its reservation stands")
        self.assertEqual(self.branch_ledger()["i2"]["used"], 0)
        self.assertTrue(self.dc.load(gone)["ended"])
        again.start_ready()
        self.assertEqual(self.state_of("i1")["state"], "running")

    def test_one_that_finished_with_no_runner_is_handed_over(self):
        self.ask("i1")
        r = self.cr.Runner()
        r.scan()
        r.start_ready()
        folder = self.dc.folder_of("p", "i1")
        s = json.loads((folder / "state.json").read_text())
        (folder / "state.json").write_text(json.dumps({**s, "agent_s": 120, "ended": {"at": 1, "how": "done"}}))
        (folder / "result.json").write_text("{}")
        again = self.cr.Runner()
        again.recover()
        again.start_ready()
        self.assertEqual([j.id for j in again.running], ["i1"], "started again, to print it")
        again.running[0].proc.rc = 0
        again.poll()
        self.assertEqual((self.state_of("i1")["state"], self.state_of("i1")["exit"]), ("done", 0))
        self.assertEqual(self.branch_ledger()["i1"]["used"], 2, "what its agent took, not the time since")

    def test_a_restart_stops_the_cut_one_now_keeps_its_limit_and_counts_it_all(self):
        import time
        self.ask("i1")
        r = self.cr.Runner()
        r.scan()
        r.start_ready()
        f = self.dc.folder_of("p", "i1") / "state.json"
        f.write_text(json.dumps({**json.loads(f.read_text()), "began": time.time() - 3 * 3600, "agent_s": 120 * 60}))
        again = self.cr.Runner()
        again.leaving = True   # it may wait long for its turn
        again.recover()
        self.assertEqual(self.cleaned, ["i1.branch"])
        again.leaving = False
        again.start_ready()
        self.assertAlmostEqual(again.running[0].deadline - time.time(), 3600, delta=5)
        again.running[0].proc.rc = 0
        again.poll()
        self.assertEqual(self.branch_ledger()["i1"]["used"], 120, "past the 90 reserved")

    def test_two_job_folders_of_one_id_are_one_call(self):
        self.ask("i1")
        r = self.cr.Runner()
        r.scan()
        other = self.tmp / "rt"
        shutil.copytree(self.ws / ".hub-run", other / ".hub-run")
        self.elig["p"]["dirs"].append(other)
        again = self.cr.Runner()
        again.recover()
        self.assertEqual([j.id for j in again.queue], ["i1"])

    def test_at_its_limit_a_commit_that_stands_is_exit_0(self):
        self.ask("i1")
        r = self.cr.Runner()
        r.scan()
        r.start_ready()
        r.running[0].deadline = 0
        with mock.patch.object(r, "kill"):
            r.poll()
            self.assertTrue((self.dc.folder_of("p", "i1") / self.dc.STOP).exists())
            r.running[0].proc.rc = 0
            r.poll()
        self.assertEqual((self.state_of("i1")["exit"], self.state_of("i1")["timed_out"]), (0, True))

    def test_one_that_is_cut_again_and_again_is_given_up(self):
        self.ask("i1")
        r = self.cr.Runner()
        r.scan()
        f = self.dc.folder_of("p", "i1") / "state.json"
        f.write_text(json.dumps({**json.loads(f.read_text()), "starts": self.dc.MAX_STARTS}))
        again = self.cr.Runner()
        again.recover()
        self.assertEqual((again.queue, self.state_of("i1")["state"]), ([], "lost"))


if __name__ == "__main__":
    unittest.main()
