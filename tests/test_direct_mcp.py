"""Another project's MCP server registered directly in a coding agent's settings (bin/check-direct-mcp.py): what counts,
whom it is told to, and the adapters' readers of each tool's own settings files. Temporary folders only.

    bin/py -m unittest tests.test_direct_mcp
"""
import importlib.machinery
import importlib.util
import json
import os
import pathlib
import shutil
import sys
import tempfile
import unittest
from unittest import mock

BIN = pathlib.Path(__file__).resolve().parents[1] / "bin"
sys.path.insert(0, str(BIN))
import hubconf  # noqa: E402

loader = importlib.machinery.SourceFileLoader("check_direct_mcp", str(BIN / "check-direct-mcp.py"))
spec = importlib.util.spec_from_loader("check_direct_mcp", loader)
cdm = importlib.util.module_from_spec(spec)
loader.exec_module(cdm)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.ws = {p: self.tmp / "ws" / p for p in ("svc", "asker", "other")}
        for w in self.ws.values():
            w.mkdir(parents=True)
        for p in (mock.patch.object(hubconf, "projects", lambda: {k: {} for k in self.ws}),
                  mock.patch.object(hubconf, "workspace", lambda n: self.ws.get(n))):
            p.start()
            self.addCleanup(p.stop)
        self.roots = {"svc": [self.ws["svc"]]}

    def reg(self, **kw):
        return {"name": "crucible", "scope": "local", "folder": str(self.ws["asker"]), "words": ["uv"], "cwd": None,
                "env_values": [], **kw}


class Findings(Base):
    def test_a_path_into_a_services_folder_is_found_wherever_it_is(self):
        for r in (self.reg(words=["uv", "--directory", str(self.ws["svc"] / "backend"), "run", "x"]),
                  self.reg(cwd=str(self.ws["svc"])),
                  self.reg(env_values=[str(self.ws["svc"] / "app.py")])):
            got = cdm.findings({"claude": [r]}, self.roots)
            self.assertEqual([(f["project"], f["service"]) for f in got], [("asker", "svc")], r)

    def test_the_services_own_registration_in_its_own_folder_is_its_development(self):
        r = self.reg(folder=str(self.ws["svc"]), words=["python", str(self.ws["svc"] / "mcp.py")])
        self.assertEqual(cdm.findings({"claude": [r]}, self.roots), [])

    def test_nothing_inside_a_service_is_nothing(self):
        r = self.reg(words=["npx", "some-package", str(self.ws["other"] / "x")])
        self.assertEqual(cdm.findings({"claude": [r]}, self.roots), [])

    def test_the_users_own_scope_has_no_project(self):
        r = self.reg(scope="user", folder=None, words=["python", str(self.ws["svc"] / "m.py")])
        got = cdm.findings({"codex": [r]}, self.roots)
        self.assertEqual([(f["runtime"], f["project"]) for f in got], [("codex", None)])

    def test_a_runtime_whose_settings_cant_be_read_is_skipped(self):
        self.assertEqual(cdm.findings({"claude": "cannot read it"}, self.roots), [])


class Telling(Base):
    def test_a_project_gets_a_request_the_user_a_task_and_each_once(self):
        sent = []
        regs = {"claude": [self.reg(words=["x", str(self.ws["svc"])]),
                           self.reg(scope="user", folder=None, name="global", words=["x", str(self.ws["svc"])])]}
        state = self.tmp / "direct-mcp.json"
        with mock.patch.object(cdm, "STATE", state), \
                mock.patch.object(cdm, "service_roots", return_value=self.roots), \
                mock.patch("runtime_ports.mcp_registrations", return_value=regs), \
                mock.patch("alert._hubbus", side_effect=lambda *a: sent.append(a) or True):
            cdm.main([])
            cdm.main([])
        to = [(a[a.index("--to") + 1], a[a.index("--type") + 1]) for a in sent]
        self.assertEqual(sorted(to), [("asker", "request"), ("owner", "task")])
        with mock.patch.object(cdm, "STATE", state), \
                mock.patch.object(cdm, "service_roots", return_value=self.roots), \
                mock.patch("runtime_ports.mcp_registrations", return_value={"claude": []}), \
                mock.patch("alert._hubbus", side_effect=lambda *a: sent.append(a) or True):
            cdm.main([])
        self.assertEqual(json.loads(state.read_text()), {}, "a registration that went is forgotten")


class Readers(Base):
    def test_claude_reads_the_user_and_folder_scopes_and_mcp_json(self):
        import runtime_claude
        home = self.tmp / "cfg"
        home.mkdir()
        (home / ".claude.json").write_text(json.dumps({
            "mcpServers": {"u": {"command": "python", "args": ["a.py"]}},
            "projects": {str(self.ws["asker"]): {"mcpServers": {"l": {"command": "uv", "args": ["run"],
                                                                         "env": {"X": "/p"}}}}}}))
        (self.ws["other"] / ".mcp.json").write_text(json.dumps({"mcpServers": {"p": {"command": "node"}}}))
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(home)}):
            got = runtime_claude.mcp_registrations([str(self.ws["other"])])
        self.assertEqual(sorted((r["name"], r["scope"]) for r in got), [("l", "local"), ("p", "project"), ("u", "user")])
        self.assertEqual(next(r for r in got if r["name"] == "l")["env_values"], ["/p"])

    def test_codex_reads_its_config(self):
        import runtime_codex
        (self.tmp / "codex").mkdir()
        (self.tmp / "codex" / "config.toml").write_text('[mcp_servers.c]\ncommand = "uv"\nargs = ["run", "x"]\n')
        with mock.patch.dict(os.environ, {"CODEX_HOME": str(self.tmp / "codex")}):
            got = runtime_codex.mcp_registrations()
        self.assertEqual(got[0]["words"], ["uv", "run", "x"])
        self.assertEqual((got[0]["env"], got[0]["plain"], got[0]["other_keys"]), (False, True, []))

    def codex_everywhere(self):
        home = self.tmp / "codex"
        home.mkdir()
        ws, named = self.tmp / "trusted", self.tmp / "named"
        for d in (ws, named):
            (d / ".codex").mkdir(parents=True)
        (home / "config.toml").write_text(
            '[mcp_servers.u]\ncommand = "python"\nargs = ["/x/m.py"]\n'
            '[profiles.work.mcp_servers.p]\ncommand = "uv"\n'
            f'[projects."{ws}"]\ntrust_level = "trusted"\n')
        (ws / ".codex" / "config.toml").write_text('[mcp_servers.t]\ncommand = "uv"\n')
        (named / ".codex" / "config.toml").write_text('[mcp_servers.n]\ncommand = "uv"\n')
        return home, ws, named

    def test_codex_everywhere_reads_its_profiles_and_the_folders_configs(self):
        """The migration's reader: a profile's servers (its name in profile, no folder) and a trusted (or named)
        folder's own .codex/config.toml load too, each with its scope; one that can't be read is named by file, the
        rest still read."""
        import runtime_codex
        home, ws, named = self.codex_everywhere()
        with mock.patch.dict(os.environ, {"CODEX_HOME": str(home)}):
            recs, bad = runtime_codex.mcp_registrations_everywhere([str(named)])
            self.assertEqual({r["name"]: (r["scope"], r["folder"], r.get("profile")) for r in recs},
                             {"u": ("user", None, None), "p": ("profile", None, "work"), "t": ("project", str(ws), None),
                              "n": ("project", str(named), None)})
            self.assertEqual(bad, [])
            (named / ".codex" / "config.toml").write_text("[mcp_servers\n")
            recs, bad = runtime_codex.mcp_registrations_everywhere([str(named)])
            self.assertEqual(sorted(r["name"] for r in recs), ["p", "t", "u"])
            self.assertEqual([(b["file"], b["scope"]) for b in bad], [(str(named / ".codex" / "config.toml"), "project")])
            (home / "config.toml").write_text("[mcp_servers\n")
            recs, bad = runtime_codex.mcp_registrations_everywhere([str(named)])
            self.assertEqual((recs, [(b["file"], b["scope"]) for b in bad]), ([], [(str(home / "config.toml"), "user")]))

    def test_the_nightly_check_reads_codexs_user_servers_only_whatever_a_folder_holds(self):
        """The ordinary reader (check-direct-mcp's) is the user's servers alone, as before: a profile and a trusted
        folder's config are none of its, and one of those that can't be read changes nothing it finds."""
        import runtime_codex
        import runtime_ports
        home, ws, _named = self.codex_everywhere()
        (ws / ".codex" / "config.toml").write_text("[mcp_servers\n")
        roots = {"svc": [pathlib.Path("/x")]}
        with mock.patch.dict(os.environ, {"CODEX_HOME": str(home)}):
            got = runtime_codex.mcp_registrations([str(ws)])
            self.assertEqual([(r["name"], r["scope"], r["folder"]) for r in got], [("u", "user", None)])
            with mock.patch.object(runtime_ports, "RUNTIMES", {"codex": "runtime_codex"}):
                regs = runtime_ports.mcp_registrations([str(ws)])
        self.assertIsInstance(regs["codex"], list)
        self.assertEqual([(f["runtime"], f["name"], f["project"]) for f in cdm.findings(regs, roots)],
                         [("codex", "u", None)])

    def test_what_words_leave_out_is_reported(self):
        """Keys the neutral record doesn't carry (Codex's env_vars, enabled, a timeout; Claude's other keys), any
        variable, and arguments that aren't plain text are each said: a reader can't take words for the whole entry."""
        import runtime_claude
        import runtime_codex
        (self.tmp / "codex").mkdir()
        (self.tmp / "codex" / "config.toml").write_text(
            '[mcp_servers.a]\ncommand = "uv"\nenv_vars = ["K"]\nenabled = false\nstartup_timeout_sec = 9\n'
            '[mcp_servers.b]\ncommand = "uv"\nargs = ["x", 3]\nenv = {}\n'
            '[mcp_servers.c]\ncommand = "uv"\nenv = {N = 1}\n')
        with mock.patch.dict(os.environ, {"CODEX_HOME": str(self.tmp / "codex")}):
            got = {r["name"]: r for r in runtime_codex.mcp_registrations()}
        self.assertEqual(got["a"]["other_keys"], ["enabled", "env_vars", "startup_timeout_sec"])
        self.assertEqual((got["b"]["plain"], got["b"]["env"], got["b"]["other_keys"]), (False, False, []))
        self.assertTrue(got["c"]["env"])
        home = self.tmp / "cfg"
        home.mkdir()
        (home / ".claude.json").write_text(json.dumps({"mcpServers": {
            "own": {"type": "stdio", "command": "x", "args": ["mcp"], "env": {}},
            "web": {"type": "http", "url": "https://x"}, "t": {"command": "x", "timeout": 5}}}))
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(home)}):
            got = {r["name"]: r for r in runtime_claude.mcp_registrations()}
        self.assertEqual((got["own"]["other_keys"], got["own"]["env"], got["own"]["plain"]), ([], False, True))
        self.assertEqual(got["web"]["other_keys"], ["type", "url"])
        self.assertEqual(got["t"]["other_keys"], ["timeout"])


if __name__ == "__main__":
    unittest.main()
