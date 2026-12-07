"""Codex's sessions in a sandboxed project (docs/design/runtime-codex.md, Step 4 layer 1, r2 steps 3-5; D10, 12-01): the
profile the platform renders into .codex/config.toml, render-project-settings writing, checking and taking it out, the
confined check (on disk and per turn), and the owner's trust entry.

The turn settings are what codex-cli 0.172.0 recorded in a session under the rendered profile (tests/fixtures/codex/
session-turn-context.json, measured 12-01, paths scrubbed). Every Codex home, project and state folder here is a temporary
one; no Codex runs.

    bin/py -m unittest tests.test_codex_session_files
"""
import contextlib
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
BIN = ROOT / "bin"
sys.path.insert(0, str(BIN))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import hubconf  # noqa: E402
import runtime_codex as rc  # noqa: E402
import runtime_ports  # noqa: E402
import test_runtime_installed as ti  # noqa: E402

FIX = ROOT / "tests" / "fixtures" / "codex" / "session-turn-context.json"
PROTECT = [{"name": ".claude/settings.json", "tree": True}, {"name": ".mcp.json", "tree": True},
           {"name": ".codex", "tree": True}, {"name": ".agents", "tree": True}, {"name": ".claude", "tree": False}]


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


class World(unittest.TestCase):
    """A scratch Codex home, a project repo, the hub's state."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home = self.tmp / "codex-home"
        self.home.mkdir()
        self.state = self.tmp / "state"
        self.state.mkdir()
        self.ws = self.tmp / "ws"
        self.ws.mkdir()
        subprocess.run(["git", "init", "-q", str(self.ws)], check=True)
        for p in (mock.patch.object(rc, "codex_home", lambda: self.home),
                  mock.patch.object(hubconf, "STATE", self.state),
                  mock.patch.object(hubconf, "lang_ui", lambda: "en"),   # the reasons are matched in English
                  mock.patch.object(runtime_ports, "agent_homes", lambda but: [str(self.tmp / "claude-home")])):
            p.start()
            self.addCleanup(p.stop)

    def pol(self, **more):
        return {"workspace": self.ws, "write": [str(self.tmp / "rt")], "session_write": [str(self.tmp / "push")],
                "env": {"UV_CACHE_DIR": str(self.ws / ".git" / "brunna" / "cache" / "uv")}, "protect": PROTECT,
                "other_projects": [str(self.tmp / "other")], "deny_read": [str(self.tmp / "copies" / "*" / "memory")],
                "credentials": [str(self.home)], "credential_files": [str(self.tmp / "netrc")],
                "platform_state": [str(self.state)], "network": ["github.com", "*.githubusercontent.com", "bad domain",
                                                                   "https://x.org"], "local_bind": True, **more}

    def render(self, folder=None):
        """The config written as render-project-settings would, and its record."""
        text = rc.session_config(self.pol(), folder or self.ws).encode()
        (self.ws / ".codex").mkdir(exist_ok=True)
        (self.ws / ".codex" / "config.toml").write_bytes(text)
        self.record({str(self.ws): {rc.SESSION_CONFIG: sha(text)}}, text)
        return text

    def record(self, folders, *texts, **more):
        f = self.state / "rendered-settings" / "sessions" / "proj.codex.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"workspace": str(self.ws), "folders": folders, "foreign": [], "notes": [], **more}))
        for t in texts:
            (f.with_suffix("")).mkdir(exist_ok=True)
            (f.with_suffix("") / f"{sha(t)}.txt").write_bytes(t)
        return f

    def trust(self, level="trusted", folder=None):
        (self.home / "config.toml").write_text(f'[projects."{folder or self.ws}"]\ntrust_level = "{level}"\n')


class Renderer(World):
    def config(self):
        return tomllib.loads(rc.session_config(self.pol(), self.ws))

    def test_the_settings_it_holds(self):
        c = self.config()
        self.assertEqual(c["default_permissions"], rc.SESSION_PROFILE)
        self.assertEqual(c["approval_policy"], "never", "D7")
        self.assertEqual(c["web_search"], "disabled", "S8")
        self.assertEqual(c["features"], {"apps": False, "network_proxy": {"enabled": True}}, "S8; D8: the proxy")
        self.assertEqual(c["permissions"][rc.SESSION_PROFILE]["extends"], ":workspace")
        for never in ("hooks", "mcp_servers", "projects"):
            self.assertNotIn(never, c)
        self.assertNotIn("hooks", c["features"], "a project's features.hooks = false turns the platform's off too")

    def test_every_entry_absolute_and_what_each_kind_gets(self):
        fs = self.config()["permissions"][rc.SESSION_PROFILE]["filesystem"]
        for k in fs:
            self.assertTrue(k.startswith("/") or k in rc.SPECIAL_READ, k)
        ws, git = str(self.ws), str(self.ws / ".git")
        self.assertEqual(fs[git], "write", "the outbox and commits (naming only config and hooks made .git read-only)")
        for n in ("config", "hooks", "info", "commondir", "gitdir", "modules", "objects/info/alternates"):
            self.assertEqual(fs[f"{git}/{n}"], "read", "a pointer git follows, made or not (review)")
        self.assertEqual(fs[":tmpdir"], "read")
        self.assertEqual(fs[":slash_tmp"], "read")
        self.assertEqual(fs[str(self.tmp / "rt")], "write")
        self.assertNotIn(str(self.tmp / "push"), fs, "no push requests from Codex sessions (no session_write port)")
        for denied in ("other", "netrc", "claude-home", "codex-home", "state"):
            self.assertEqual(fs[str(self.tmp / denied)], "deny", denied)
        self.assertEqual(fs[f"{self.tmp}/copies/*/memory"], "deny")
        for root in (ws, str(self.tmp / "rt")):
            for n in (".codex", ".agents", ".agentſ", ".mcp.json", ".claude/settings.json"):
                self.assertEqual(fs[f"{root}/**/{n}"], "deny", (root, n))
                self.assertEqual(fs[f"{root}/**/{n}/**"], "deny", (root, n))
        self.assertNotIn(f"{ws}/**/.claude", fs, "a folder that isn't a tree: the entries inside hold it")

    def test_what_no_sandbox_writes_stays_read_only_inside_a_writable_place(self):
        fs = rc.session_entries(self.pol(write=[str(self.tmp)], deny_write=[str(self.tmp / "hub")],
                                          deny_write_files=[str(self.tmp / "gitconfig")]), self.ws)
        self.assertEqual(fs[str(self.tmp)], "write")
        self.assertEqual(fs[str(self.tmp / "hub")], "read")
        self.assertEqual(fs[str(self.tmp / "gitconfig")], "read")

    def test_the_proxy_names_only_what_it_can(self):
        c = self.config()
        self.assertEqual(c["permissions"][rc.SESSION_PROFILE]["network"], {
            "enabled": True, "allow_local_binding": True,
            "domains": {"github.com": "allow", "*.githubusercontent.com": "allow"}})
        self.assertEqual(len(rc.session_notes(self.pol())), 1)
        self.assertIn("bad domain", rc.session_notes(self.pol())[0])

    def test_tool_caches_and_temp_in_the_git_dir(self):
        env = self.config()["shell_environment_policy"]["set"]
        self.assertEqual(env["TMPDIR"], str(rc.session_tmp(self.pol())))
        self.assertTrue(env["TMPDIR"].startswith(str(self.ws / ".git") + "/"))
        self.assertIn("UV_CACHE_DIR", env)
        self.assertEqual(rc.session_dirs(self.pol()), [rc.session_tmp(self.pol())])

    def test_a_linked_worktree_gets_its_own_git_entries(self):
        subprocess.run(["git", "-C", str(self.ws), "-c", "user.email=a@b", "-c", "user.name=t", "commit", "-q",
                        "--allow-empty", "-m", "x"], check=True)
        wt = self.tmp / "wt"
        subprocess.run(["git", "-C", str(self.ws), "worktree", "add", "-q", str(wt)], check=True)
        e = rc._git_entries(str(wt), str(self.ws))
        gd = os.path.realpath(self.ws / ".git" / "worktrees" / "wt")
        self.assertEqual(e[gd], "write")
        self.assertEqual(e[os.path.realpath(self.ws / ".git")], "write")
        self.assertEqual(e[str(wt / ".git")], "read")
        self.assertEqual(e[os.path.join(gd, "config.worktree")], "read")
        (wt / ".git").write_text(f"gitdir: {self.tmp}\n")
        with self.assertRaises(ValueError, msg="a gitfile pointing anywhere else makes nothing writable"):
            rc._git_entries(str(wt), str(self.ws))

    def test_the_folder_must_be_a_repo(self):
        with self.assertRaises(ValueError):
            rc.session_entries(self.pol(), self.tmp)


class Foreign(World):
    def test_the_rendered_file_is_the_platforms_while_it_is_as_written(self):
        text = self.render()
        written = {rc.SESSION_CONFIG: sha(text)}
        self.assertEqual(rc.foreign_controls(self.ws, None, written=written), [])
        self.assertEqual(len(rc.foreign_controls(self.ws, None)), 1, "with no record it is foreign (S11)")
        (self.ws / ".codex" / "config.toml").write_bytes(text + b"\n# more")
        self.assertEqual(len(rc.foreign_controls(self.ws, None, written=written)), 1, "changed")
        (self.ws / ".codex" / "config.toml").write_bytes(text)
        (self.ws / ".codex" / "hooks.json").write_text("{}")
        self.assertEqual(len(rc.foreign_controls(self.ws, None, written=written)), 1, "anything beside it")


class Static(World):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(rc, "user_missing", lambda: None)
        p.start()
        self.addCleanup(p.stop)

    @unittest.skipUnless(sys.platform == "darwin", "Codex's sandbox is measured on macOS only")
    def test_the_matrix(self):
        why = lambda cwd=None: rc.static_confinement("proj", self.ws, cwd or self.ws)  # noqa: E731
        self.assertIn("render-project-settings", why(), "nothing rendered")
        text = self.render()
        self.assertIn("--trust", why(), "untrusted")
        self.trust("untrusted")
        self.assertIn("--trust", why())
        self.trust()
        self.assertIsNone(why())
        (self.ws / "sub").mkdir()
        self.assertIsNone(why(self.ws / "sub"), "a session below the checkout loads its profile")
        self.assertIn("no profile", why(self.tmp), "a folder outside it")
        (self.ws / ".codex" / "rules").mkdir()
        self.assertIn(".codex", why(), "more than the platform's file (S2: at every hook)")
        (self.ws / ".codex" / "rules").rmdir()
        (self.ws / ".codex" / "config.toml").write_bytes(text + b"#")
        self.assertIn("changed", why())
        (self.ws / ".codex" / "config.toml").write_bytes(text)
        f = self.state / "rendered-settings" / "sessions" / "proj.codex.json"
        rec = json.loads(f.read_text())
        f.write_text(json.dumps({**rec, "foreign": ["sub/.agents would be loaded"]}))
        self.assertIn("sub/.agents", why())
        f.write_text(json.dumps(rec))
        with mock.patch.object(rc, "user_missing", lambda: "hooks not installed"):
            self.assertEqual(why(), "hooks not installed")
        self.assertIsNone(rc.static_confinement("proj", self.ws, self.ws, files_only=True))

    def test_not_on_linux(self):
        self.render()
        self.trust()
        with mock.patch.object(sys, "platform", "linux"):
            self.assertIsNotNone(rc.static_confinement("proj", self.ws, self.ws))

    def test_the_version_needs_a_passing_control_check(self):
        with mock.patch.object(runtime_ports, "check_state", lambda r, v, c: {"0.172.0": "pass"}.get(v)):
            self.assertIsNone(rc.version_confinement("0.172.0"))
            self.assertIn("control-globs", rc.version_confinement("0.173.0"))
        with mock.patch.object(runtime_ports, "check_state", lambda r, v, c: "pass" if c == "control-globs" else "fail"):
            self.assertIn("session-profile", rc.version_confinement("0.172.0"))
            self.assertIsNotNone(rc.version_confinement(None))


class Turn(World):
    """The hook's own turn, read from its rollout (S7): the fixture is a real session under the rendered profile."""

    def setUp(self):
        super().setUp()
        doc = json.loads(FIX.read_text().replace("@S@", str(self.tmp)).replace("@HOME@", str(pathlib.Path.home())))
        self.hook, self.tc, self.rendered = doc["hook"], doc["turn_context"], doc["rendered"]
        sid = self.hook["session_id"]
        self.rollout = self.home / "sessions" / "2026" / "12" / "01" / f"rollout-x-{sid}.jsonl"
        self.rollout.parent.mkdir(parents=True)
        self.hook["transcript_path"] = str(self.rollout)

    def write(self, *turns):
        meta = {"type": "session_meta", "payload": {"id": self.hook["session_id"], "cli_version": "0.172.0"}}
        self.rollout.write_text("\n".join(json.dumps(x) for x in
                                          [meta, *({"type": "turn_context", "payload": t} for t in turns)]) + "\n")

    def test_the_measured_turn_passes(self):
        self.assertEqual(rc.turn_problems(self.tc, self.rendered), [])

    def test_the_turn_is_judged_with_the_working_folder_gone(self):
        """A special entry isn't a path: nothing resolves it against the working folder (a Linux run whose earlier test
        removed it raised FileNotFoundError here)."""
        gone = pathlib.Path(tempfile.mkdtemp())
        here = os.getcwd()
        self.addCleanup(os.chdir, here)
        os.chdir(gone)
        gone.rmdir()
        self.assertEqual(rc.turn_problems(self.tc, self.rendered), [])

    def test_what_fails_it(self):
        cases = {
            "profile": {**self.tc, "active_permission_profile": {"id": "wide", "extends": ":workspace"}},
            "flag": {k: v for k, v in self.tc.items() if k != "active_permission_profile"},   # --sandbox / bypass
            "approval": {**self.tc, "approval_policy": "on-request"},
            "full": {**self.tc, "sandbox_policy": {"type": "danger-full-access"}},
        }
        for what, tc in cases.items():
            self.assertTrue(rc.turn_problems(tc, self.rendered), what)
        fewer = json.loads(json.dumps(self.tc))
        fewer["permission_profile"]["file_system"]["entries"] = [
            e for e in fewer["permission_profile"]["file_system"]["entries"] if e.get("access") != "deny"][:]
        self.assertTrue(rc.turn_problems(fewer, self.rendered), "a deny the turn didn't have")
        more = json.loads(json.dumps(self.tc))
        more["permission_profile"]["file_system"]["entries"].append(
            {"path": {"type": "path", "path": "/Users"}, "access": "write"})
        self.assertTrue(rc.turn_problems(more, self.rendered), "a write beside them")

    def test_codexs_own_arg0_folder_is_allowed_only_read_and_only_in_its_home(self):
        home = self.tmp / "codex-home"
        def plus(path, access):
            tc = json.loads(json.dumps(self.tc))
            tc["permission_profile"]["file_system"]["entries"].append(
                {"path": {"type": "path", "path": str(path)}, "access": access})
            return tc
        arg0 = home / "tmp" / "arg0-macos" / "codex-arg0RP4iMQ"   # what a `codex exec` turn listed (12-07)
        self.assertEqual(rc.turn_problems(plus(arg0, "read"), self.rendered, home), [])
        self.assertTrue(rc.turn_problems(plus(arg0, "write"), self.rendered, home), "written, not read")
        self.assertTrue(rc.turn_problems(plus(self.tmp / "other" / "tmp" / "arg0-macos" / "x", "read"), self.rendered,
                                         home), "another home's")
        with mock.patch.object(rc, "codex_home", lambda: home):
            self.assertEqual(rc.turn_problems(plus(arg0, "read"), self.rendered), [], "the user's home by default")

    def test_only_the_hooks_own_turn_and_only_from_codexs_home(self):
        raw = json.dumps(self.hook)
        self.write({**self.tc, "turn_id": "another"})
        self.assertEqual(rc._turn_context(raw), (None, None), "not in the rollout yet: nothing told (S7)")
        self.write({**self.tc, "turn_id": "another"}, self.tc)
        self.assertEqual(rc._turn_context(raw), (self.tc, None))
        elsewhere = self.tmp / self.rollout.name
        shutil.copy(self.rollout, elsewhere)
        got, why = rc._turn_context(json.dumps({**self.hook, "transcript_path": str(elsewhere)}))
        self.assertIsNone(got)
        self.assertTrue(why, "a transcript anyone may have written")
        start = {k: v for k, v in self.hook.items() if k != "turn_id"}
        self.assertEqual(rc._turn_context(json.dumps(start)), (None, None), "SessionStart names no turn")

    @unittest.skipUnless(sys.platform == "darwin", "Codex's sandbox is measured on macOS only")
    def test_confinement_end_to_end(self):
        ws = pathlib.Path(self.tc["cwd"])
        self.assertEqual(ws, self.ws, "the measured session ran in the scratch folder's ws")
        def text(entries):
            return (rc.SESSION_HEAD + f'default_permissions = "{rc.SESSION_PROFILE}"\n[permissions.{rc.SESSION_PROFILE}.'
                    "filesystem]\n" + "".join(f"{json.dumps(k)} = {json.dumps(v)}\n" for k, v in entries.items())).encode()
        cfg = text(self.rendered)
        (ws / ".codex").mkdir()
        (ws / ".codex" / "config.toml").write_bytes(cfg)
        self.record({str(ws): {rc.SESSION_CONFIG: sha(cfg)}}, cfg)
        self.trust(folder=ws)
        raw = json.dumps(self.hook)
        with mock.patch.object(rc, "user_missing", lambda: None), mock.patch.object(rc, "unconfined", lambda project=None, state=None: None), \
                mock.patch.object(runtime_ports, "check_state", lambda r, v, c: "pass"):
            self.write(self.tc)
            self.assertFalse(runtime_ports.session_confinement("codex", "proj", ws, ws, raw, None)[0],
                             "a version that can't be read isn't confined (review)")
            # a routine re-render since the session started: the profile it started with still counts (review)
            newer = text({**self.rendered, str(self.tmp / "onboarded"): "deny"})
            (ws / ".codex" / "config.toml").write_bytes(newer)
            self.record({str(ws): {rc.SESSION_CONFIG: sha(newer)}}, cfg, newer,
                        history={str(ws): [sha(newer), sha(cfg)]})
            self.assertEqual(runtime_ports.session_confinement("codex", "proj", ws, ws, raw, "0.172.0"), (True, None))
            self.record({str(ws): {rc.SESSION_CONFIG: sha(newer)}}, newer, history={str(ws): [sha(newer)]})
            self.assertFalse(runtime_ports.session_confinement("codex", "proj", ws, ws, raw, "0.172.0")[0],
                             "one it never wrote")
            (ws / ".codex" / "config.toml").write_bytes(cfg)
            self.record({str(ws): {rc.SESSION_CONFIG: sha(cfg)}}, cfg)
            self.write()
            self.assertEqual(runtime_ports.session_confinement("codex", "proj", ws, ws, raw, "0.172.0"), (None, None))
            self.write(self.tc)
            self.assertEqual(runtime_ports.session_confinement("codex", "proj", ws, ws, raw, "0.172.0"), (True, None))
            self.write({**self.tc, "approval_policy": "on-request"})
            ok, why = runtime_ports.session_confinement("codex", "proj", ws, ws, raw, "0.172.0")
            self.assertFalse(ok)
            self.assertIn("on-request", why)
            start = json.dumps({k: v for k, v in self.hook.items() if k != "turn_id"})
            self.assertEqual(runtime_ports.session_confinement("codex", "proj", ws, ws, start, "0.172.0"), (True, None),
                             "at its start the files decide")
        self.assertEqual(runtime_ports.session_confinement("claude", "proj", ws, ws), (True, None), "Claude: its ports")
        ok, why = runtime_ports.session_confinement("codex", "proj", ws, ws, raw, "0.172.0")
        self.assertFalse(ok, "B1: never confined before the git broker's fence (the owner, 12-01)")
        self.assertEqual(why, rc.unconfined())


class Trust(World):
    def test_the_writer_adds_changes_and_takes_out_only_that(self):
        before = '# mine\nmodel = "x"\r\n\n[projects."/a"]\ntrust_level = "untrusted"\n'
        out = rc.set_project_trust(before, str(self.ws), "trusted")
        self.assertTrue(out.startswith(before))
        self.assertEqual(tomllib.loads(out)["projects"][str(self.ws)], {"trust_level": "trusted"})
        self.assertEqual(rc.set_project_trust(out, str(self.ws), None).rstrip("\r\n"), before.rstrip("\r\n"))
        self.assertIn('"/a"]\ntrust_level = "trusted"', rc.set_project_trust(before, "/a", "trusted"))
        with self.assertRaises(rc.Refused):
            rc.set_project_trust('[projects."/a"]\ntrust_level = "trusted"\nother = 1\n', "/a", None)
        with self.assertRaises(rc.Refused):
            rc.set_project_trust('projects = { "/a" = { trust_level = "x" } }\n', "/a", "trusted")

    def docs(self):
        return {"proj": {"enforce": {"sandbox": True}, "paths": {"workspace": str(self.ws)}}, "open": {}}

    @unittest.skipUnless(sys.platform == "darwin", "Codex's sandbox is measured on macOS only")
    def test_trust_refused_as_s2_says_then_written_and_cleaned_up(self):
        import registry
        with mock.patch.object(hubconf, "projects", self.docs), \
                mock.patch.object(registry, "dirs", lambda doc: {"workspace": pathlib.Path(doc["paths"]["workspace"])}):
            with self.assertRaises(rc.Refused, msg="not sandboxed"):
                rc.user_trust("open", True)
            with self.assertRaises(rc.Refused, msg="nothing rendered"):
                rc.user_trust("proj", True)
            self.render()
            (self.ws / ".codex" / "hooks.json").write_text("{}")
            with self.assertRaises(rc.Refused, msg="more than the platform's file"):
                rc.user_trust("proj", True)
            (self.ws / ".codex" / "hooks.json").unlink()
            (self.home / "config.toml").write_text('model = "m"\n')
            self.assertTrue(rc.user_trust("proj", True))
            self.assertEqual(rc.folder_trust(self.ws), "trusted")
            self.assertEqual(rc.user_trust("proj", True), [], "once")
            self.assertEqual(rc.trust_problems("proj", self.ws), [])
            (self.ws / ".codex" / "rules").mkdir()
            self.assertEqual(len(rc.trust_problems("proj", self.ws)), 1, "S2: a trusted folder that isn't the record")
            self.assertEqual(rc.keeps_session_files(self.ws) is not None, True, "S3: kept while trusted")
            mine = self.tmp / "mine"
            (self.home / "config.toml").write_text((self.home / "config.toml").read_text()
                                                   + f'\n[projects."{mine}"]\ntrust_level = "trusted"\n')
            self.assertEqual(len(rc._trust_cleanup(True)), 1)
            self.assertIsNone(rc.folder_trust(self.ws))
            self.assertEqual(rc.folder_trust(mine), "trusted", "the user's own entry stays")
            self.assertIn('model = "m"', (self.home / "config.toml").read_text())
            self.assertIsNone(rc.keeps_session_files(self.ws))

    def test_nothing_else_writes_a_projects_entry(self):
        """The platform never writes trust on its own (D5): only set_project_trust builds a [projects."…"] header, and
        only user_trust and the cleanup of what it wrote call it."""
        hits = []
        for f in BIN.iterdir():
            if f.is_file() and not f.name.endswith((".pyc", ".mo")):
                try:
                    text = f.read_text()
                except (UnicodeDecodeError, OSError):
                    continue
                for i, line in enumerate(text.splitlines(), 1):
                    if re.search(r"\[projects\.", line) and "f\"" in line or re.search(r"set_project_trust\(", line):
                        hits.append(f"{f.name}:{line.strip()[:60]}")
        # conformance_codex writes one into its throwaway world's tool folder only (session-profile)
        hits = [h for h in hits if not (h.startswith("conformance_codex.py:") and "world.tool" in h)]
        self.assertEqual(sorted(h.split(":")[0] for h in hits), ["runtime_codex.py"] * len(hits), hits)
        callers = [h for h in hits if "def set_project_trust" not in h]
        # the header it writes, user_trust's call, the cleanup's call, and folder_moved's rename of a header (a folder
        # migrate-names moved, on the owner's own yes)
        self.assertEqual(len(callers), 4, hits)


class Render(World):
    """render-project-settings' part (S11, S3), with the project's git and the policy stood in for."""

    def setUp(self):
        super().setUp()
        self.rps = ti.load_file("rps_codex", BIN / "render-project-settings.py")
        self.jobs = []
        import project_git
        import skills_sync
        import registry
        self.tracked = []
        for p in (mock.patch.object(self.rps, "RENDERED", self.state / "rendered-settings"),
                  mock.patch.object(self.rps, "session_runtimes", lambda doc=None: ["codex"]),
                  mock.patch.object(self.rps.policy, "policy", lambda n, d, i: self.pol()),
                  mock.patch.object(registry, "dirs", lambda doc: {"workspace": self.ws}),
                  mock.patch.object(project_git, "data", lambda *a, **k: list(self.tracked)),
                  mock.patch.object(project_git, "job", lambda *a, **k: self.jobs.append(a)),
                  mock.patch.object(skills_sync, "owned", lambda *a: None)):
            p.start()
            self.addCleanup(p.stop)
        (self.state / "rendered-settings").mkdir()
        self.cfg = self.ws / ".codex" / "config.toml"

    def run_(self, report=False):
        return self.rps.write_session_files("proj", {}, {}, report)

    def test_written_recorded_and_quiet_the_second_time(self):
        self.assertEqual(self.run_(), [])
        self.assertTrue(self.cfg.is_file())
        rec = runtime_ports.rendered_session_files("proj", "codex")
        self.assertEqual(rec["folders"][str(self.ws)][rc.SESSION_CONFIG], sha(self.cfg.read_bytes()))
        self.assertEqual(rec["foreign"], [], "its own file isn't foreign")
        self.assertTrue(rc.session_tmp(self.pol()).is_dir(), "TMPDIR made")
        self.assertIn(("proj", self.ws, "exclude", self.ws, "/.codex/config.toml"), self.jobs)
        self.assertEqual(runtime_ports.rendered_session_text("proj", "codex", rec["history"][str(self.ws)][0]),
                         self.cfg.read_text(), "kept for the sessions started under it")
        self.assertEqual(self.run_(), [])
        self.assertFalse((self.state / "rendered-settings" / "proj.codex.json").exists(),
                         "never where Claude Code's record of a project called proj.codex would be (review)")

    def test_a_changed_one_is_drift_and_written_back(self):
        self.run_()
        good = self.cfg.read_bytes()
        self.cfg.write_text("default_permissions = \":danger-no-sandbox\"\n")
        self.assertEqual(len(self.run_()), 1)
        self.assertEqual(self.cfg.read_bytes(), good)
        self.cfg.unlink()
        self.assertEqual(len(self.run_()), 1, "missing")
        self.assertEqual(self.cfg.read_bytes(), good)

    def test_one_with_no_record_is_never_overwritten(self):
        self.cfg.parent.mkdir()
        self.cfg.write_text("# the project's own\n")
        drift = self.run_()
        self.assertEqual(len(drift), 1)
        self.assertEqual(self.cfg.read_text(), "# the project's own\n", "S11")
        self.assertNotIn(str(self.ws), runtime_ports.rendered_session_files("proj", "codex")["folders"])

    def test_a_tracked_one_gets_nothing(self):
        self.tracked = [".codex/config.toml"]
        self.assertEqual(len(self.run_()), 1)
        self.assertFalse(self.cfg.exists())

    def test_a_link_is_left(self):
        self.cfg.parent.mkdir()
        self.cfg.symlink_to(self.tmp / "elsewhere")
        self.assertEqual(len(self.run_()), 1)
        self.assertTrue(self.cfg.is_symlink())
        self.assertFalse((self.tmp / "elsewhere").exists())

    def test_report_writes_nothing(self):
        self.run_(report=True)
        self.assertFalse(self.cfg.exists())
        self.assertEqual(runtime_ports.rendered_session_files("proj", "codex"), {})

    def test_taken_out_only_as_written_and_never_while_trusted(self):
        self.run_()
        self.trust()
        self.rps.remove_session_files("proj", {})
        self.assertTrue(self.cfg.exists(), "S3: still trusted")
        (self.home / "config.toml").write_text("")
        self.cfg.write_text(self.cfg.read_text() + "# theirs\n")
        self.rps.remove_session_files("proj", {})
        self.assertTrue(self.cfg.exists(), "changed since: left")
        self.run_()
        self.rps.remove_session_files("proj", {}, keep=["codex"])
        self.assertTrue(self.cfg.exists(), "kept while installed")
        self.rps.remove_session_files("proj", {})
        self.assertFalse(self.cfg.exists())
        self.assertEqual(runtime_ports.rendered_session_files("proj", "codex"), {}, "the record goes with it")
        self.assertFalse((self.state / "rendered-settings" / "sessions" / "proj.codex").exists(), "and its texts")


class Homes(unittest.TestCase):
    def test_another_agents_home_but_never_its_own(self):
        homes = runtime_ports.agent_homes("codex")
        self.assertIn(str(pathlib.Path.home() / ".claude"), homes)
        self.assertNotIn(str(pathlib.Path.home() / ".codex"), homes)
        self.assertIn(str(pathlib.Path.home() / ".codex"), runtime_ports.agent_homes("claude"))
        import runtime_claude
        self.assertNotIn(str(pathlib.Path.home() / ".claude"), runtime_claude.credential_paths()["dirs"],
                         "Claude's own sessions need their home")


if __name__ == "__main__":
    unittest.main()


class Switched(Turn):
    """git-broker.md "Confined" (slice 5a): a switched-on project's Codex sessions count as confined only when its switch
    record says rebuilt, the binary the session runs passed every fence check on the platform's code as it is now, and
    its turn ran under a text the renderer marked fenced; one under a pre-switch text is told so."""

    def text(self, entries):
        return (rc.SESSION_HEAD + f'default_permissions = "{rc.SESSION_PROFILE}"\n[permissions.{rc.SESSION_PROFILE}.'
                "filesystem]\n" + "".join(f"{json.dumps(k)} = {json.dumps(v)}\n" for k, v in entries.items())).encode()

    def switch(self, st):
        import git_broker
        return mock.patch.object(rc, "_switch", lambda project: getattr(git_broker, st))

    @unittest.skipUnless(sys.platform == "darwin", "Codex's sandbox is measured on macOS only")
    def test_unconfined_by_the_switch_state(self):
        base = rc.unconfined()
        self.assertTrue(base, "runtime-wide: B1, whatever is switched on")
        for st, want in (("OFF", base), ("NOT_REBUILT", "not rebuilt yet"), ("MISMATCH", "doesn't match"),
                         ("REBUILT", None)):
            with self.switch(st):
                got = rc.unconfined("proj")
                self.assertEqual(rc.unconfined(), base, "the no-project form is unchanged")
            if want is None:
                self.assertIsNone(got, st)
            else:
                self.assertIn(want, got, st)
                self.assertTrue(got.startswith(base), st)
        with self.switch("REBUILT"), mock.patch.object(sys, "platform", "linux"):
            self.assertIn("M10", rc.unconfined("proj"), "not measured off macOS, rebuilt or not")

    def test_version_by_the_binarys_digest_on_the_code_as_it_is(self):
        import conformance
        checks = conformance.fence_checks("codex")
        self.assertTrue(set(rc.CONFINED_CHECKS) | set(conformance.git_platform_checks("codex")) <= set(checks))
        got = {}
        patches = [self.switch("REBUILT"), mock.patch.object(conformance, "binary_digest_cached", lambda p: "d" * 64),
                   mock.patch.object(conformance, "code_digest", lambda r: "now"),
                   mock.patch.object(conformance, "digest_result", lambda r, s, c=None: got)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        with mock.patch.object(rc, "_running", lambda env=None: (None, None)):
            self.assertIn("can't be found", rc.version_confinement("0.174.0", "proj"))
        # found from the session's process: the file must be as it was when that process started (an upgrade in place)
        exe = self.tmp / "codex"
        exe.write_bytes(b"x")
        mtime = int(os.stat(exe).st_mtime)
        with mock.patch.object(rc, "_running", lambda env=None: (str(exe), mtime - 60)):
            self.assertIn("changed after this session started", rc.version_confinement("0.174.0", "proj"))
        with mock.patch.object(rc, "_running", lambda env=None: (str(exe), None)):
            self.assertIn("changed after this session started", rc.version_confinement("0.174.0", "proj"),
                          "a start that can't be read")
        with mock.patch.object(rc, "_running", lambda env=None: (str(exe), mtime + 60)):
            self.assertIn(checks[0], rc.version_confinement("0.174.0", "proj"), "unchanged: on to its passes")
        self.assertIn(checks[0], rc.version_confinement("0.174.0", "proj", "/x/codex"), "nothing recorded")
        got.update({c: {"state": "pass", "code": "now"} for c in checks})
        self.assertIsNone(rc.version_confinement(None, "proj", "/x/codex"), "the digest decides, not the version")
        for c in checks:
            for bad in ({"state": "fail", "code": "now"}, {"state": "pass", "code": "older"}, {"state": "error"}):
                with mock.patch.dict(got, {c: bad}):
                    self.assertIn(c, rc.version_confinement("0.174.0", "proj", "/x/codex"), (c, bad))
        def unreadable(p):
            raise PermissionError(13, "Permission denied")
        with mock.patch.object(conformance, "binary_digest_cached", unreadable):
            self.assertIn("can't be read", rc.version_confinement("0.174.0", "proj", "/x/codex"))
        with self.switch("OFF"), mock.patch.object(runtime_ports, "check_state", lambda r, v, c: "pass"):
            self.assertIsNone(rc.version_confinement("0.172.0", "proj"), "not switched on: by version, as before")

    @unittest.skipUnless(sys.platform == "darwin", "Codex's sandbox is measured on macOS only")
    def test_a_turn_counts_only_under_a_fenced_text(self):
        ws = self.ws
        cfg = self.text(self.rendered)
        (ws / ".codex").mkdir()
        (ws / ".codex" / "config.toml").write_bytes(cfg)
        self.trust(folder=ws)
        raw = json.dumps(self.hook)
        start = json.dumps({k: v for k, v in self.hook.items() if k != "turn_id"})
        self.write(self.tc)
        with mock.patch.object(rc, "proxy_unrecorded", lambda p, state=None: None), \
                mock.patch.object(rc, "unconfined", lambda project=None, state=None: None), \
                mock.patch.object(rc, "user_missing", lambda: None), \
                mock.patch.object(rc, "version_confinement", lambda v, project=None, exe=None, state=None: None), \
                self.switch("REBUILT"):
            self.record({str(ws): {rc.SESSION_CONFIG: sha(cfg)}}, cfg, fenced=[sha(cfg)])
            self.assertEqual(runtime_ports.session_confinement("codex", "proj", ws, ws, raw, "0.174.0"), (True, None))
            self.assertEqual(runtime_ports.session_confinement("codex", "proj", ws, ws, start, "0.174.0"), (True, None))
            self.record({str(ws): {rc.SESSION_CONFIG: sha(cfg)}}, cfg, fenced=[])
            ok, why = runtime_ports.session_confinement("codex", "proj", ws, ws, start, "0.174.0")
            self.assertFalse(ok)
            self.assertIn("doesn't hold proj's git fence", why, "at its start: the current file must be marked")
            ok, why = runtime_ports.session_confinement("codex", "proj", ws, ws, raw, "0.174.0")
            self.assertFalse(ok, "a turn under a text with no mark")
            self.assertIsInstance(why, runtime_ports.TurnRefusal)
            self.assertNotIsInstance(why, runtime_ports.PreSwitch, "no mark and not pre-switch: the generic refusal")
            # the session started under the pre-switch text: told so after the history rotated past it
            newer = self.text({**self.rendered, str(self.tmp / "fenced-now"): "deny"})
            (ws / ".codex" / "config.toml").write_bytes(newer)
            self.record({str(ws): {rc.SESSION_CONFIG: sha(newer)}}, newer, fenced=[sha(newer)],
                        history={str(ws): [sha(newer)]})
            pf = runtime_ports.prefence_file("proj", "codex")
            pf.write_text(json.dumps({"shas": [sha(cfg)]}))
            (pf.parent / "proj.codex" / f"{sha(cfg)}.txt").write_bytes(cfg)
            ok, why = runtime_ports.session_confinement("codex", "proj", ws, ws, raw, "0.174.0")
            self.assertFalse(ok)
            self.assertIsInstance(why, runtime_ports.PreSwitch)
            self.assertIn("before proj was switched on", why)
            # a nested repo below the folder loads no profile of the platform's
            sub = ws / "sub"
            subprocess.run(["git", "init", "-q", str(sub)], check=True)
            ok, why = runtime_ports.session_confinement("codex", "proj", ws, sub, start, "0.174.0")
            self.assertFalse(ok)
            self.assertIn("repo or worktree of its own", why)

    def test_holding_by_the_switch_record(self):
        import git_broker
        result = {"runtime": "codex", "checks": {"session-folder-git": {"state": "fail", "kind": "safety"},
                                                 "session-turn-git": {"state": "error", "kind": "safety"}}}
        failed = ["session-folder-git", "session-turn-git"]
        for st, want in ((git_broker.REBUILT, ["session-turn-git"]), (git_broker.NOT_REBUILT, failed),
                         (git_broker.MISMATCH, failed), (git_broker.OFF, failed)):
            with mock.patch.object(git_broker, "switch_state", lambda p, d=None, s=None: st):
                self.assertEqual(runtime_ports.holding(result, failed, {}, "proj"), want, st)
        with mock.patch.object(git_broker, "switch_state", lambda p, d=None, s=None: git_broker.REBUILT):
            self.assertEqual(runtime_ports.holding(result, failed, {}), failed, "no project named: not rebuilt")

    def test_promotion_spares_their_fail_never_their_error(self):
        import conformance
        for name in ("session-folder-git", "session-turn-git"):
            doc = {"runtime": "codex", "checks": {name: {"kind": "safety", "state": "fail", "holds": "sessions"}}}
            self.assertEqual(conformance.verdict(doc, for_promotion=True), "pass", name)
            self.assertEqual(conformance.verdict(doc), "fail", name)
            doc["checks"][name]["state"] = "error"
            self.assertEqual(conformance.verdict(doc, for_promotion=True), "error", name)

    def test_the_rebuild_refuses_texts_neither_fenced_nor_pre_switch(self):
        import git_rebuild_write
        self.record({str(self.ws): {rc.SESSION_CONFIG: "a"}}, history={str(self.ws): ["a", "b"]}, fenced=["a"])
        self.assertIn("1 of codex's session texts", git_rebuild_write.unsorted_texts("proj"))
        runtime_ports.prefence_file("proj", "codex").write_text(json.dumps({"shas": ["b"]}))
        self.assertIsNone(git_rebuild_write.unsorted_texts("proj"))


class SwitchedMore(Turn):
    """The blind code review's items (slice 5a)."""

    text = Switched.text
    switch = Switched.switch

    def prep(self):
        """The rendered file in place and the folder trusted (not in setUp: Turn's own tests run here too)."""
        self.ws_cfg = self.text(self.rendered)
        (self.ws / ".codex").mkdir()
        (self.ws / ".codex" / "config.toml").write_bytes(self.ws_cfg)
        self.trust(folder=self.ws)

    def others_pass(self):
        return [mock.patch.object(rc, "proxy_unrecorded", lambda p, state=None: None),
                mock.patch.object(rc, "unconfined", lambda project=None, state=None: None),
                mock.patch.object(rc, "user_missing", lambda: None),
                mock.patch.object(rc, "version_confinement", lambda v, project=None, exe=None, state=None: None)]

    def ask(self, raw, cwd=None):
        return runtime_ports.session_confinement("codex", "proj", self.ws, cwd or self.ws, raw, "0.174.0")

    @unittest.skipUnless(sys.platform == "darwin", "Codex's sandbox is measured on macOS only")
    def test_the_switch_state_is_read_once_and_handed_down(self):
        import git_broker
        seen = []
        def switch(project):
            seen.append(project)
            return git_broker.REBUILT if len(seen) == 1 else git_broker.OFF   # an `off` landing mid-way
        self.prep()
        self.record({str(self.ws): {rc.SESSION_CONFIG: sha(self.ws_cfg)}}, self.ws_cfg, fenced=[sha(self.ws_cfg)])
        self.write(self.tc)
        got = {}
        with mock.patch.object(rc, "_switch", switch), \
                mock.patch.object(rc, "user_missing", lambda: None), \
                mock.patch.object(rc, "version_confinement",
                                  lambda v, project=None, exe=None, state=None: got.setdefault("state", state)):
            rc.confinement("proj", self.ws, self.ws, json.dumps(self.hook), "0.174.0")
        self.assertEqual(seen, ["proj"], "one read")
        self.assertEqual(got.get("state", git_broker.REBUILT), git_broker.REBUILT)

    @unittest.skipUnless(sys.platform == "darwin", "Codex's sandbox is measured on macOS only")
    def test_a_turn_in_a_nested_repo_and_a_record_with_no_mark_yet(self):
        self.prep()
        self.write({**self.tc, "cwd": str(self.ws / "sub")})
        subprocess.run(["git", "init", "-q", str(self.ws / "sub")], check=True)
        with contextlib.ExitStack() as stack:
            for p in self.others_pass() + [self.switch("REBUILT")]:
                stack.enter_context(p)
            self.record({str(self.ws): {rc.SESSION_CONFIG: sha(self.ws_cfg)}}, self.ws_cfg, fenced=[sha(self.ws_cfg)])
            ok, why = self.ask(json.dumps(self.hook))
            self.assertFalse(ok, "the turn's own folder is a repo of its own: turn_problems would let it write there")
            self.assertIsInstance(why, runtime_ports.TurnRefusal)
            self.assertIn("plainly below", why)
            self.write(self.tc)
            self.record({str(self.ws): {rc.SESSION_CONFIG: sha(self.ws_cfg)}}, self.ws_cfg)   # no `fenced` key
            ok, why = self.ask(json.dumps(self.hook))
            self.assertFalse(ok)
            self.assertNotIsInstance(why, runtime_ports.TurnRefusal, "a render will mark it: never the session's mark")
            self.assertIn("fence mark", why)

    def test_the_digest_cache(self):
        import conformance
        b = self.tmp / "codex-bin"
        b.write_bytes(b"one")
        calls = []
        real = conformance.binary_digest
        with mock.patch.object(conformance, "binary_digest", lambda p: calls.append(p) or real(p)):
            first = conformance.binary_digest_cached(b)
            self.assertEqual(conformance.binary_digest_cached(b), first)
            self.assertEqual(len(calls), 1, "a hit")
            b.write_bytes(b"two!")
            self.assertNotEqual(conformance.binary_digest_cached(b), first, "size and times changed: digested again")
            self.assertEqual(len(calls), 2)
            os.replace(self.tmp / "codex-bin", self.tmp / "old")
            (self.tmp / "codex-bin").write_bytes(b"two!")
            conformance.binary_digest_cached(b)
            self.assertEqual(len(calls), 3, "another inode: digested again")
            (self.state / "runtime-conformance" / "digests.json").write_text("not json")
            self.assertEqual(conformance.binary_digest_cached(b), real(b), "a cache that can't be read: digested")
            self.assertEqual(len(calls), 4)
        with self.assertRaises(OSError):
            conformance.binary_digest_cached(self.tmp / "gone")

    def test_off_takes_the_pre_switch_sets(self):
        import git_rebuild_write
        import registry
        import switch_state
        for rt in ("codex", "claude"):
            runtime_ports.prefence_file("proj", rt).parent.mkdir(parents=True, exist_ok=True)
            runtime_ports.prefence_file("proj", rt).write_text('{"shas": ["a"]}')
        with mock.patch.object(registry, "switch_lock", contextlib.nullcontext), \
                mock.patch.object(registry, "publish_switch", lambda without=(): {}), \
                mock.patch.object(switch_state, "remove", lambda p, st=None: True):
            self.assertTrue(git_rebuild_write.Switch.__new__(git_rebuild_write.Switch).off.__func__(
                type("S", (), {"state": self.state})(), "proj"))
        self.assertEqual([runtime_ports.prefence_file("proj", rt).exists() for rt in ("codex", "claude")], [False, False])

    def test_gated_holds_when_the_switch_state_cant_be_read(self):
        import git_broker
        result = {"runtime": "codex", "checks": {"session-folder-git": {"state": "fail", "kind": "safety"}}}
        def broken(*a, **k):
            raise OSError("unreadable")
        with mock.patch.object(git_broker, "switch_state", broken), \
                mock.patch.object(runtime_ports, "session_version",
                                  lambda s, r=None: {"runtime": "codex", "version": "0.174.0", "project": "proj"}), \
                mock.patch.object(runtime_ports, "session_result", lambda r, v: result), \
                mock.patch.object(runtime_ports, "_project_doc", lambda p: {}), \
                mock.patch.object(runtime_ports, "_sessions_sandboxed", lambda p: True):
            self.assertEqual(runtime_ports.gated("codex:s"), ["session-folder-git"], "can't be told: held")


class RenderMarks(Render):
    """render-project-settings' `fenced` mark and the pre-switch set (git-broker.md "Confined")."""

    def test_marks_and_the_pre_switch_set(self):
        import git_broker
        fenced = {"on": False}
        with mock.patch.object(rc, "fenced_text", lambda text, pol, folder: fenced["on"]), \
                mock.patch.object(git_broker, "switch_state", lambda p, d=None, s=None: git_broker.OFF):
            self.run_()
            rec = runtime_ports.rendered_session_files("proj", "codex")
            self.assertEqual(rec["fenced"], [], "no fence: no mark")
            self.assertEqual(runtime_ports.rendered_prefence("proj", "codex"), [], "not switched on: no set")
            first = rec["folders"][str(self.ws)][rc.SESSION_CONFIG]
        fenced["on"] = True
        with mock.patch.object(rc, "fenced_text", lambda text, pol, folder: fenced["on"]), \
                mock.patch.object(git_broker, "switch_state", lambda p, d=None, s=None: git_broker.NOT_REBUILT), \
                mock.patch.object(rc, "session_config", lambda pol, folder: "# fenced\n" + "x" * 3):
            self.run_(report=True)
            self.assertEqual(runtime_ports.rendered_prefence("proj", "codex"), [], "report mode writes no set")
            self.run_()
            rec = runtime_ports.rendered_session_files("proj", "codex")
            now = rec["folders"][str(self.ws)][rc.SESSION_CONFIG]
            self.assertEqual(rec["fenced"], [now])
            self.assertEqual(runtime_ports.rendered_prefence("proj", "codex"), [first], "the text before the fence")
            fenced["on"] = False
            self.run_()
            self.assertEqual(runtime_ports.rendered_session_files("proj", "codex")["fenced"], [now],
                             "a mark stays while its text is in the record")
            self.assertEqual(runtime_ports.rendered_prefence("proj", "codex"), [first], "it only grows, by unmarked texts")
