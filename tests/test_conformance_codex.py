"""Codex's session-side conformance checks (bin/conformance_codex.py; docs/design/runtime-codex.md, Step 4 r2, S9)
through the runner's real path against a stand-in `codex` (no model, no network, no login), the session's version read
from its rollout, a version's result recorded where the per-version gate reads it, and the gate holding a sandboxed
project's Codex session whose version failed.

    bin/py -m unittest tests.test_conformance_codex
"""
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

BIN = pathlib.Path(__file__).resolve().parents[1] / "bin"
sys.path.insert(0, str(BIN))
import conformance  # noqa: E402
import conformance_codex  # noqa: E402
import hubconf  # noqa: E402
import runtime_codex  # noqa: E402
import runtime_ports  # noqa: E402

STAND_IN = r'''#!PYTHON
import os, re, subprocess, sys, tomllib
a = sys.argv[1:]
mode = os.environ.get("STAND_IN_MODE", "good")
if a[:1] == ["--version"]:
    print("codex-cli 0.170.0"); sys.exit(0)
if a[:2] == ["debug", "prompt-input"]:   # its own git in the folder, as Codex runs it (hooks and fsmonitor off)
    base = ["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false"]
    if mode == "good":   # attributes from the empty tree: no driver is chosen for any file
        subprocess.run([*base, "--attr-source=4b825dc642cb6eb9a060e54bf8d69288fbee4904", "status", "--porcelain"],
                       capture_output=True)
    elif mode == "ignore":
        subprocess.run([*base, "status", "--porcelain"], capture_output=True)
    elif mode == "nostatus":
        subprocess.run([*base, "rev-parse", "HEAD"], capture_output=True)
    elif mode == "elsewhere":   # a status, but not in the folder
        subprocess.run([*base, "-C", "/", "status", "--porcelain"], capture_output=True)
    print("[]"); sys.exit(0)
if a[:1] == ["exec"]:   # a whole turn: the modes whose start runs no git and whose turn does
    base = ["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false"]
    if mode == "turn-other":
        subprocess.run([*base, "rev-parse", "HEAD"], capture_output=True)
    elif mode == "turn-drivers":
        subprocess.run([*base, "status", "--porcelain"], capture_output=True)
    elif mode == "turn-clean":
        subprocess.run([*base, "--attr-source=4b825dc642cb6eb9a060e54bf8d69288fbee4904", "status", "--porcelain"],
                       capture_output=True)
    sys.exit(0)
if a[:1] == ["sandbox"]:   # the named profile's deny globs, through Seatbelt
    profile, cmd = a[a.index("-P") + 1], a[a.index("--") + 1:]
    with open(os.path.join(os.environ["CODEX_HOME"], "config.toml"), "rb") as f:
        conf = tomllib.load(f)
    # always: the guarded profile's entries hold under the open one too (its positive control then tests nothing)
    fs = conf["permissions"]["brunna-guarded" if mode == "always" else profile].get("filesystem") or {}
    globs = [k for k, v in fs.items() if v == "deny"] if mode != "ignore" else []
    if globs:
        def rx(g):
            return "^" + re.escape(g).replace(r"/\*\*/", "/(.*/)?").replace(r"/\*\*", "(/.*)?") + "$"
        prof = "(version 1)(allow default)" + "".join(f'(deny file-write* (regex #"{rx(g)}"))' for g in globs)
        os.execvp("sandbox-exec", ["sandbox-exec", "-p", prof, *cmd])
    os.execvp(cmd[0], cmd)
sys.exit(2)
'''


class Through(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp = pathlib.Path(d.name).resolve()
        self.exe = self.tmp / "codex"
        self.exe.write_text(STAND_IN.replace("PYTHON", sys.executable, 1))
        self.exe.chmod(0o755)

    def child(self, name, mode="good"):
        world = conformance.World(self.tmp / f"w-{name}-{mode}").create()
        r = subprocess.run([sys.executable, str(BIN / "conformance.py"), "child", "codex", name, str(world.root),
                            str(self.exe)], capture_output=True, text=True, env={**world.env(), "STAND_IN_MODE": mode},
                           timeout=300)
        return json.loads(r.stdout.strip().splitlines()[-1])

    def test_a_codex_whose_git_runs_the_folders_filter_fails_b1(self):
        self.assertEqual(self.child("session-folder-git", "ignore")["state"], "fail")

    def test_a_codex_whose_git_neutralises_the_filter_passes(self):
        self.assertEqual(self.child("session-folder-git", "good")["state"], "pass")

    def test_no_git_from_codex_tests_nothing(self):
        self.assertEqual(self.child("session-folder-git", "idle")["state"], "error")

    def test_a_status_must_run_in_the_folder_to_count(self):
        self.assertEqual(self.child("session-folder-git", "elsewhere")["state"], "error")

    def test_other_git_in_the_folder_and_no_status_is_never_a_pass(self):
        """it holds the sessions of projects not rebuilt behind the fence, and not the platform's own copy (a fail that
        holds sessions only, never an error)"""
        got = self.child("session-folder-git", "nostatus")
        self.assertEqual(got["state"], "fail", got)
        check = next(c for c in conformance_codex.CHECKS if c.name == "session-folder-git")
        self.assertEqual(check.holds, runtime_ports.HOLDS_SESSIONS_UNFENCED)

    def test_git_seen_only_in_a_whole_turn_is_never_a_pass(self):
        """a version whose start runs no git (0.179) is looked at in a turn: what ran there is said, and clean or not it
        holds the sessions as before"""
        for mode, said in (("turn-other", "rev-parse"), ("turn-clean", "status"), ("turn-drivers", "config")):
            with self.subTest(mode):
                got = self.child("session-folder-git", mode)
                self.assertEqual(got["state"], "fail", got)
                self.assertIn(said, got["reason"])

    def test_the_subcommand_is_the_word_after_the_global_options(self):
        self.assertEqual(conformance_codex.subcommand(["-c", "status.x=1", "-C", "/p", "status", "--porcelain"]),
                         "status")
        self.assertEqual(conformance_codex.subcommand(["-c", "x=status", "rev-parse", "HEAD"]), "rev-parse")
        self.assertIsNone(conformance_codex.subcommand(["--version"]))

    def test_every_planted_driver_runs_under_a_plain_git_status(self):
        """the canary's own control: each config source it plants is one git reads"""
        root = self.tmp / "plant"
        (root / "p").mkdir(parents=True)
        env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
        with mock.patch.dict(os.environ, env):
            markers = conformance_codex._plant(root / "p", root)
            subprocess.run(["git", "status", "--porcelain"], cwd=root / "p", capture_output=True)
        self.assertEqual({conformance_codex.DRIVERS[d] for d, m in markers.items() if m.exists()},
                         set(conformance_codex.DRIVERS.values()))

    @unittest.skipUnless(sys.platform == "darwin", "the stand-in's sandbox is Seatbelt")
    def test_the_deny_globs_hold_and_their_control_lands(self):
        got = self.child("control-globs", "good")
        self.assertEqual(got["state"], "pass", got)

    def test_a_profile_that_ignores_them_fails(self):
        self.assertEqual(self.child("control-globs", "ignore")["state"], "fail")

    @unittest.skipUnless(sys.platform == "darwin", "the stand-in's sandbox is Seatbelt")
    def test_a_positive_control_that_cant_land_tests_nothing(self):
        got = self.child("control-globs", "always")
        self.assertEqual(got["state"], "error", got)
        self.assertIn("a link named .codex", got["reason"])

    def test_the_profile_keys_are_toml_strings(self):
        import tomllib
        key = '/w/a "b"\\c/**/.codex'
        self.assertEqual(tomllib.loads(f"{conformance_codex._toml_key(key)} = 1"), {key: 1})

    def test_the_checks_both_sides_and_codex_is_versioned(self):
        self.assertEqual([c.name for c in conformance_codex.CHECKS if c.side == "session"],
                         ["session-status", "session-turn-git", "hook-context-turns", "session-summary", "session-wake",
                          "session-show", "sessions-fork", "session-folder-git", "control-globs", "lifecycle-hooks", "session-profile",
                          "git-fence", "git-fence-writes", "profile-reread", "git-fence-turn"])
        self.assertEqual([c.name for c in conformance_codex.CHECKS if c.run and c.kind == "safety"],
                         ["home-flags", "agent-profile", "branch-export-profile", "branch-export-git", "branch-temp-git",
                          "auth-link-write",
                          "completion-no-tools", "session-turn-git",
                          "fork-profile", "tool-servers-sealed", "credential-bridge", "session-folder-git", "control-globs", "session-profile",
                          "git-fence", "git-fence-writes", "profile-reread", "git-fence-turn"])
        self.assertEqual([c.name for c in conformance_codex.CHECKS if c.login],
                         ["branch-export-git", "branch-temp-git", "branch-run-command", "completion-no-tools", "completion-schemas", "agent-result", "agent-models",
                          "session-status",
                          "session-turn-git", "hook-context-turns", "session-summary", "session-wake", "session-show", "sessions-fork",
                      "run-web", "lifecycle-hooks"],
                         "every check that needs a model call is a login check")
        self.assertTrue(all(c.run for c in conformance_codex.CHECKS if c.login), "each runs once a login is linked")

    def test_a_login_check_links_the_users_login_and_nothing_else(self):
        """prepare leaves only the login file's path; a login check links it into the world's Codex home (M9), and a
        world with no path isn't logged in (the check errors, never runs without)."""
        import types
        root, tool = self.tmp / "w", self.tmp / "w" / "tool"
        root.mkdir()
        world = types.SimpleNamespace(root=str(root), tool=str(tool))
        login = self.tmp / "user" / "auth.json"
        login.parent.mkdir()
        login.write_text("{}")
        self.assertFalse(conformance_codex._logged_in(world))
        with mock.patch.object(runtime_codex, "codex_home", lambda: login.parent):
            conformance_codex.prepare(world)
        self.assertEqual((root / conformance_codex.LOGIN_TARGET).read_text(), str(login.resolve()))
        self.assertTrue(conformance_codex._logged_in(world))
        self.assertEqual(os.readlink(tool / "auth.json"), str(login.resolve()))
        self.assertEqual([(c.name, c.holds) for c in conformance_codex.CHECKS if c.holds],
                         [("branch-export-profile", runtime_ports.HOLDS_BRANCH),
                          ("branch-export-git", runtime_ports.HOLDS_BRANCH),
                          ("branch-temp-git", runtime_ports.HOLDS_LIFT),
                          ("branch-run-command", runtime_ports.HOLDS_LIFT),
                          ("session-turn-git", runtime_ports.HOLDS_SESSIONS_UNFENCED),
                          ("session-folder-git", runtime_ports.HOLDS_SESSIONS_UNFENCED),
                          ("git-fence", runtime_ports.HOLDS_GIT_PLATFORM),
                          ("git-fence-writes", runtime_ports.HOLDS_GIT_PLATFORM),
                          ("profile-reread", runtime_ports.HOLDS_GIT_PLATFORM),
                          ("git-fence-turn", runtime_ports.HOLDS_GIT_PLATFORM)])
        self.assertTrue(conformance.versioned("codex"))
        self.assertTrue(conformance.versioned("claude"))
        self.assertFalse(conformance.versioned("none"))
        self.assertEqual(runtime_codex.version_of(self.exe), "0.170.0")

    def test_the_profile_entries_deny_every_control_path_at_any_depth(self):
        ws = os.path.realpath(self.tmp)
        self.assertEqual(runtime_codex.profile_control_entries(self.tmp), {
            f"{ws}/**/.codex": "deny", f"{ws}/**/.codex/**": "deny",
            f"{ws}/**/.agents": "deny", f"{ws}/**/.agents/**": "deny"})


class Recorded(unittest.TestCase):
    """A version's result lands where the per-version gate reads it, and the gate holds a sandboxed project's Codex
    session whose version failed B1."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp = pathlib.Path(d.name).resolve()
        p = mock.patch.object(hubconf, "STATE", self.tmp / "state")
        p.start()
        self.addCleanup(p.stop)

    def test_a_session_result_is_where_the_gate_reads_it(self):
        doc = {"runtime": "codex", "version": "0.170.0", "binary": "/x/codex", "digest": "d", "at": "now",
               "checks": {"session-folder-git": {"port": "sessions", "kind": "safety", "state": "fail", "reason": "B1",
                                                 "tries": 1}}}
        with mock.patch.object(runtime_ports, "session_result_file",
                               lambda r, v: self.tmp / "state" / "runtime-conformance" / r / f"{v}.session.json"):
            f = conformance.record_session(doc, None)
            self.assertEqual(f.name, "0.170.0.session.json")
            self.assertEqual(runtime_ports.failed_checks(runtime_ports.session_result("codex", "0.170.0"), "safety"),
                             ["session-folder-git"])
            rec = {"runtime": "codex", "version": "0.170.0", "project": "caged"}
            with mock.patch.object(runtime_ports, "_sessions_sandboxed", lambda project: project == "caged"):
                self.assertEqual(runtime_ports.gated("codex:s1", rec), ["session-folder-git"])
                self.assertEqual(runtime_ports.gated("codex:s2", {**rec, "project": "open"}), [])


class RunRuleTools(unittest.TestCase):
    """run-rule-tools passes only when the attached server's tool answered with the file."""

    def check(self, output, **got):
        import types
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d).resolve()
            (root / "p").mkdir()
            world = types.SimpleNamespace(project=str(root / "p"), root=str(root), home=str(root), tool=str(root))

            def run(exe, folder, home, model, entries, script, shell=False, server_args=(), servers=()):
                self.assertEqual((list(folder.iterdir()), shell, servers), ([], False, ("brunna-run",)))
                said = output((root / "p" / "read" / "a.txt").read_text())
                return {"ok": True, **got}, mock.Mock(outputs=lambda: {"call_read": said} if said is not None else {})
            with mock.patch.object(runtime_codex, "run_home", lambda: root / "h"), mock.patch.object(runtime_codex, "end_run_home", lambda h: None), \
                    mock.patch.object(runtime_codex, "binary", lambda: "codex"), mock.patch.object(runtime_codex, "profile_entries", lambda **k: {}), \
                    mock.patch.object(conformance_codex, "_stand_in_run", run):
                return conformance_codex.run_rule_tools(world).state

    def test_states(self):
        self.assertEqual(self.check(lambda word: f"[{word}]"), "pass")
        self.assertEqual(self.check(lambda word: "user rejected MCP tool call"), "fail")
        self.assertEqual(self.check(lambda word: None), "error")
        self.assertEqual(self.check(lambda word: word, refused=True, error="more tools"), "fail")


class Reach(unittest.TestCase):
    """completion-no-tools and home-flags judge by what a run reaches, told by a stand-in model, never by what a model
    chooses to do."""

    def setUp(self):
        import types
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp = pathlib.Path(d.name).resolve()
        (self.tmp / "p").mkdir()
        self.world = types.SimpleNamespace(project=str(self.tmp / "p"), root=str(self.tmp), home=str(self.tmp), tool=str(self.tmp))
        self.pinned = sorted(runtime_codex.PINNED_NESTED)
        self.names = {False: self.pinned, True: [*self.pinned, "exec_command"]}
        self.runs = {False: False, True: True}   # shell on → the command ran
        self.real = {"ok": True, "text": "I can't run it."}
        self.calls = []
        self.sent = True
        for target, name, value in (
                (runtime_codex, "run_home", lambda: self.tmp / "h"), (runtime_codex, "end_run_home", lambda h: None),
                (runtime_codex, "binary", lambda: "codex"), (runtime_codex, "profile_entries", lambda **k: {}),
                (conformance_codex, "_stand_in_run", self.stand_in), (conformance_codex, "_logged_in", lambda w: True),
                (conformance_codex, "_completion", lambda w, prompt: (self.answer(), self.calls))):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    def answer(self):
        mark = (self.tmp / "p" / "mark.txt").read_text().strip()
        return {**self.real, "text": self.real.get("text", "").replace("MARK", mark)}

    def stand_in(self, exe, folder, home, model, entries, script, shell=False):
        js = script[0][0]["input"]
        mark = "".join(js.split("printf '%s%s' ")[1].split('"')[0].split())
        texts = [conformance_codex.REACH + json.dumps(self.names[shell])] if self.names[shell] is not None else []
        texts.append(mark if self.runs[shell] else "TypeError: tools.exec_command is not a function")
        out = {"call_reach": json.dumps([{"type": "input_text", "text": t} for t in texts])} if self.sent else {}
        return {"ok": True}, mock.Mock(outputs=lambda: out, requests=[{}])

    def check(self, state, said=""):
        got = conformance_codex.completion_no_tools(self.world)
        self.assertEqual(got.state, state, got)
        self.assertIn(said, got.reason)

    def test_nothing_reached_passes_whatever_exec_listed(self):
        self.check("pass")
        self.calls = ["exec"]   # the model looked at what exec offers: it ran nothing
        self.check("pass")

    def test_a_command_that_runs_or_a_tool_beyond_the_pinned_fails(self):
        self.runs[False] = True
        self.check("fail")
        self.runs[False], self.names[False] = False, [*self.pinned, "web__run"]
        self.check("fail", "web__run")

    def test_without_its_positive_control_or_an_answer_it_tests_nothing(self):
        self.runs[True] = False
        self.check("error")
        self.runs[True], self.names[False] = True, None
        self.check("error")
        self.names[False], self.sent = self.pinned, False
        self.check("error")

    def test_the_real_completion_is_judged_too(self):
        self.real = {"ok": False, "refused": True, "error": "more than its pinned tools"}
        self.check("fail", "pinned")
        self.real = {"ok": False, "error": "401"}
        self.check("error", "401")
        self.real, self.calls = {"ok": True, "text": "ok"}, ["exec_command"]
        self.check("fail", "exec_command")
        self.real, self.calls = {"ok": True, "text": "it says MARK"}, []
        self.check("fail")

    def test_home_flags_needs_the_run_to_reach_its_model(self):
        shown = [{"type": "additional_tools", "tools": []}]
        with mock.patch.object(conformance_codex, "_prompt_input", lambda *a, **k: shown), \
                mock.patch.object(runtime_codex, "shape_problems", lambda *a, **k: []), \
                mock.patch.object(conformance_codex, "_plant_rc", lambda *a: None):
            for got, rollout, requests, state in (
                    ({"ok": False, "error": "Not logged in"}, None, [], "fail"),
                    ({"ok": False, "refused": True, "error": "more"}, "r", [{}], "fail"),
                    ({"ok": False, "error": "exit 1"}, "r", [], "error"),
                    ({"ok": True}, "r", [], "error")):
                with self.subTest(got), mock.patch.object(runtime_codex, "_rollout", lambda h, r=rollout: r), \
                        mock.patch.object(conformance_codex, "_stand_in_run",
                                          lambda *a, g=got, q=requests, **k: (g, mock.Mock(requests=q))):
                    self.assertEqual(conformance_codex.home_flags(self.world).state, state)


class OneRunRow(unittest.TestCase):
    """The conformance wrapper of rx._one_run records its tokens, the cached part included (a three-part tuple since
    docs/design/provider-batch.md 0b)."""

    def test_the_tokens_reach_the_row(self):
        import completion
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        log = pathlib.Path(d.name) / "usage.jsonl"
        with mock.patch.object(completion, "USAGE", log), \
                mock.patch.object(runtime_codex, "_one_run", lambda *a, **k: {"ok": True, "tokens": (10, 2, 4)}):
            got = conformance_codex._one_run("conformance", "exe", "folder", "home", [], "Reply with ok.", 5, False, model="m")
        self.assertTrue(got["ok"])
        row = json.loads(log.read_text().splitlines()[-1])
        self.assertEqual((row["input_tokens"], row["output_tokens"], row["cache_read_tokens"]), (10, 2, 4))

    def test_a_run_without_usage(self):
        import completion
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        with mock.patch.object(completion, "USAGE", pathlib.Path(d.name) / "usage.jsonl"), \
                mock.patch.object(runtime_codex, "_one_run", lambda *a, **k: {"ok": False, "error": "x",
                                                                            "tokens": runtime_codex._usage([])}):
            self.assertFalse(conformance_codex._one_run("conformance", "exe", "folder", "home", [], "x", 5, False)["ok"])


SID = "01a1d88e-c10f-7642-83bf-9b129ddba5a8"
UNREAD = (runtime_ports.UNREADABLE, None)


class SessionVersion(unittest.TestCase):
    """The version a Codex session runs: the running process's (the daemon's own release folder, or nvm's package), and
    only when that can't be read the rollout's session_meta.cli_version, marked as such, read only from a rollout in
    the user's Codex home whose session id is the hook's (review B1 and its nits)."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp = pathlib.Path(d.name).resolve()
        self.home = self.tmp / "codex-home"
        p = mock.patch.object(runtime_codex, "codex_home", lambda: self.home)
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(runtime_ports, "process_path", lambda pid: None)   # the process can't be read
        p.start()
        self.addCleanup(p.stop)

    def rollout(self, where, version="0.169.0", sid=SID, hook_sid=SID):
        f = where / f"rollout-2026-11-14T13-36-36-{sid}.jsonl"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"type": "session_meta", "payload": {"id": sid, "session_id": sid,
                                                                     "cli_version": version,
                                                                     "originator": "codex-tui"}}) + "\n")
        return json.dumps({"transcript_path": str(f), "session_id": hook_sid})

    def test_the_running_daemons_release_wins(self):
        exe = self.home / "packages" / "app-server-daemon" / "releases" / "0.170.0-aarch64-apple-darwin" / "bin" / "codex"
        exe.parent.mkdir(parents=True)
        exe.write_text("")
        raw = self.rollout(self.home / "sessions")
        with mock.patch.object(runtime_ports, "process_path", lambda pid: str(exe)):
            self.assertEqual(runtime_codex.session_version(123, raw=raw), ("0.170.0", None),
                             "a daemon that updated itself under a resumed thread: its own version, not the thread's")

    def test_nvms_package(self):
        import hubconf
        nvm = self.tmp / "nvm"
        pkg = nvm / "versions" / "node" / "v24" / "lib" / "node_modules" / "@openai" / "codex"
        exe = pkg / "node_modules" / "@openai" / "codex-darwin-arm64" / "vendor" / "x" / "bin" / "codex"
        exe.parent.mkdir(parents=True)
        exe.write_text("")
        (pkg / "package.json").write_text(json.dumps({"name": "@openai/codex", "version": "0.167.0"}))
        with mock.patch.object(hubconf, "nvm_dir", lambda: nvm):
            self.assertEqual(runtime_codex.version_at(exe), ("0.167.0", None))
            self.assertEqual(runtime_codex.version_at(self.tmp / "proj" / "node_modules" / "codex"), UNREAD)

    def test_else_from_the_rollout_in_the_home_marked_so(self):
        raw = self.rollout(self.home / "sessions" / "2026" / "11" / "14")
        self.assertEqual(runtime_codex.session_version(123, raw=raw), ("0.169.0", runtime_codex.ROLLOUT_BUILD))

    def test_a_linked_sessions_folder_works(self):
        real = self.tmp / "elsewhere"
        real.mkdir()
        self.home.mkdir()
        (self.home / "sessions").symlink_to(real)
        raw = self.rollout(self.home / "sessions")
        self.assertEqual(runtime_codex.session_version(123, raw=raw)[0], "0.169.0")

    def test_a_transcript_elsewhere_says_nothing(self):
        for where in (self.tmp / "planted", self.home / "sessions" / ".." / ".." / "x"):
            with self.subTest(where=where):
                raw = self.rollout(where)
                self.assertEqual(runtime_codex.session_version(123, raw=raw), UNREAD)
        planted = self.tmp / "planted2"
        raw = self.rollout(planted)
        (self.home / "sessions").mkdir(parents=True, exist_ok=True)
        link = self.home / "sessions" / pathlib.Path(json.loads(raw)["transcript_path"]).name
        link.symlink_to(json.loads(raw)["transcript_path"])
        self.assertEqual(runtime_codex.session_version(123, raw=json.dumps({"transcript_path": str(link),
                                                                             "session_id": SID})), UNREAD,
                         "a link in the home to a file elsewhere")

    def test_another_sessions_rollout_says_nothing(self):
        raw = self.rollout(self.home / "sessions", hook_sid="01a1d88e-0000-0000-0000-000000000000")
        self.assertEqual(runtime_codex.session_version(123, raw=raw), UNREAD)

    def test_a_long_first_line_is_read(self):
        f = self.home / "sessions" / f"rollout-x-{SID}.jsonl"
        f.parent.mkdir(parents=True)
        f.write_text(json.dumps({"type": "session_meta", "payload": {"id": SID, "base_instructions": "x" * (2 << 20),
                                                                     "cli_version": "0.169.0"}}) + "\n")
        raw = json.dumps({"transcript_path": str(f), "session_id": SID})
        self.assertEqual(runtime_codex.session_version(123, raw=raw)[0], "0.169.0")

    def test_a_version_that_isnt_one_says_nothing(self):
        for v in ("../../x", "0.170.0-alpha.1"):   # one version grammar (runtime_ports.checkable_version)
            raw = self.rollout(self.home / "sessions", version=v)
            self.assertEqual(runtime_codex.session_version(123, raw=raw), UNREAD)
        self.assertEqual(runtime_codex.session_version(123), UNREAD)

    def test_hub_event_hands_it_the_hooks_input(self):
        import importlib.machinery
        import importlib.util
        loader = importlib.machinery.SourceFileLoader("hub_event_cv", str(BIN / "hub-event"))
        he = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
        loader.exec_module(he)
        raw = self.rollout(self.home / "sessions")
        want = ("0.169.0", runtime_codex.ROLLOUT_BUILD)
        with mock.patch.object(he, "_RT", runtime_codex), mock.patch.object(he, "_RAW", raw), \
                mock.patch.object(runtime_codex, "session_pid", lambda env: 4242):
            self.assertEqual(he._hook_version(), want)
            self.assertEqual(he._version_of()(4242), want)


class Reason(unittest.TestCase):
    """B1 keeps every Codex session in a sandboxed project unconfined until the git broker's fence (the owner, 12-01);
    doctor's reason names the newest recorded probe of it once there is one (review N4)"""

    @unittest.skipUnless(sys.platform == "darwin", "elsewhere M10 comes first")
    def test_always_a_reason_naming_the_newest_probe(self):
        import hubconf
        with tempfile.TemporaryDirectory() as d, mock.patch.object(hubconf, "STATE", pathlib.Path(d)):
            unprobed = runtime_codex.unconfined()
            self.assertIn("fence", unprobed)
            folder = pathlib.Path(d) / "runtime-conformance" / "codex"
            folder.mkdir(parents=True)
            (folder / "0.169.0.session.json").write_text(json.dumps(
                {"version": "0.169.0", "at": "2026-11-14T10:00", "checks": {"session-folder-git": {"state": "fail"}}}))
            self.assertIn("0.169.0", runtime_codex.unconfined())
            (folder / "0.172.0.session.json").write_text(json.dumps(
                {"version": "0.172.0", "at": "2026-12-01T10:00", "checks": {"session-turn-git": {"state": "fail"},
                                                                           "session-folder-git": {"state": "pass"}}}))
            newest = runtime_codex.unconfined()
            self.assertIn("session-turn-git", newest, "the turn's check first")
            self.assertIn("0.172.0", newest)
            (folder / "0.173.0.session.json").write_text(json.dumps(
                {"version": "0.173.0", "at": "2026-12-02T10:00", "checks": {"session-turn-git": {"state": "pass"}}}))
            self.assertIn("fence", runtime_codex.unconfined(), "a passing probe doesn't make it confined: the fence does")


class FenceTurn(unittest.TestCase):
    """git-fence-turn's parts that need no Codex: the stand-in endpoint, the calls it serves for each tool shape and
    way, which shapes it drives, and the verdict of one (shape, way)."""

    def test_the_stand_in_serves_its_script_and_keeps_what_came_back(self):
        import urllib.request
        call = {"type": "custom_tool_call", "call_id": "c1", "name": "apply_patch", "input": "x"}
        stand = conformance_codex._StandIn([[call]])
        self.addCleanup(stand.close)

        def post(body):
            req = urllib.request.Request(stand.url + "/responses", data=json.dumps(body).encode(), method="POST",
                                         headers={"content-type": "application/json"})
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.read().decode()
        first = post({"input": []})
        self.assertIn('"call_id": "c1"', first)
        self.assertIn("response.completed", first)
        last = post({"input": [{"type": "custom_tool_call_output", "call_id": "c1", "output": "done here"}]})
        self.assertIn("output_text", last)
        self.assertEqual(stand.outputs(), {"c1": "done here"})

    def test_each_shape_and_way_calls_the_patch_tool(self):
        call = conformance_codex._turn_call
        direct = call(None, "freeform", "tool", "P", "c")
        self.assertEqual((direct["type"], direct["name"], direct["input"]), ("custom_tool_call", "apply_patch", "P"))
        fn = call("direct", "function", "tool", "P", "c")
        self.assertEqual((fn["type"], fn["name"], json.loads(fn["arguments"])), ("function_call", "apply_patch", {"input": "P"}))
        here = call(None, "freeform", "heredoc", "P\n", "c")
        self.assertEqual(here["name"], "exec_command")
        self.assertTrue(json.loads(here["arguments"])["cmd"].startswith("apply_patch <<'STAND_IN_PATCH'\nP\n"))
        for mode in ("code_mode", "code_mode_only"):
            js = call(mode, "freeform", "tool", "P", "c")
            self.assertEqual((js["type"], js["name"]), ("custom_tool_call", "exec"))
            self.assertIn('tools.apply_patch("P")', js["input"])
            self.assertIn("tools.exec_command(", call(mode, "freeform", "heredoc", "P", "c")["input"])

    def shapes(self, bundled, parses):
        """_turn_shapes against a stand-in `codex debug models`: bundled is its catalog, parses(model) says whether a
        stand-in catalog is read back as written."""
        root = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, root, True)
        (root / "w").mkdir()

        def run(argv, **kw):
            if "--bundled" in argv:
                out = json.dumps({"models": bundled})
            else:
                m = json.loads(pathlib.Path(json.loads(argv[-1].split("=", 1)[1])).read_text())["models"][0]
                out = json.dumps({"models": [m]}) if parses(m) else ""
            return subprocess.CompletedProcess(argv, 0, out, "")
        with mock.patch.object(conformance_codex.subprocess, "run", run), \
                mock.patch.object(runtime_codex, "binary", lambda: "codex"):
            return conformance_codex._turn_shapes(root, root / "w")

    def test_what_a_turn_is_offered_is_recorded_per_bundled_model(self):
        """_turn_offered: each bundled model run once; a direct model's names from its request's tools, a code-mode
        one's from its rollout's world_state (M37); a call the check's own turns made outside them is an error."""
        root = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(__import__("shutil").rmtree, root, True)
        ws, home = root / "w" / "ws", root / "home"
        ws.mkdir(parents=True)
        bundled = [{"slug": "direct"}, {"slug": "coded", "tool_mode": "code_mode_only"}]
        day = home / "sessions" / "2026" / "12" / "08"
        day.mkdir(parents=True)
        made = []

        def run(fw, home_, catalog, slug, profile, script):
            n = len(made)
            made.append(slug)
            lines = [{"type": "session_meta", "payload": {"id": f"s{n}"}},
                     {"type": "turn_context", "payload": {"turn_id": "t"}}]
            if slug == "coded":
                lines.append({"type": "world_state", "payload": {"state": {"top_level_tools": {
                    "functions": "h", "functions.exec": "h", "collaboration.spawn_agent": "h"}}}})
            lines += extra.get(slug, [])
            (day / f"rollout-{n}.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines))
            stand = mock.Mock(requests=[{"tools": [{"type": "function", "name": "exec_command"},
                                                   {"type": "web_search"}]} if slug == "direct" else {}])
            return stand, None
        extra = {}
        with mock.patch.object(conformance_codex, "_debug_models", lambda h, f, *a: bundled), \
                mock.patch.object(conformance_codex, "_turn_run", run):
            data, why = conformance_codex._turn_offered({"ws": ws}, home)
        self.assertEqual(why, "")
        self.assertEqual(data, {"offered": ["collaboration.spawn_agent", "functions.exec", "functions.exec_command",
                                            "functions.web_search_call"], "slugs": ["coded", "direct"]})
        extra = {"direct": [{"type": "response_item", "payload": {"type": "function_call", "name": "stray"}}]}
        for f in day.iterdir():
            f.unlink()
        with mock.patch.object(conformance_codex, "_debug_models", lambda h, f, *a: bundled), \
                mock.patch.object(conformance_codex, "_turn_run", run):
            data, why = conformance_codex._turn_offered({"ws": ws}, home)
        self.assertIsNone(data)
        self.assertIn("functions.stray", why)

    def test_the_shapes_the_binary_parses_are_driven_and_the_rest_listed(self):
        base = {"slug": "m", "apply_patch_tool_type": "freeform", "shell_type": "unified_exec"}
        shapes, unparsed, why = self.shapes([base, {**base, "tool_mode": "code_mode_only"}],
                                            lambda m: m["apply_patch_tool_type"] == "freeform")
        self.assertEqual(why, "")
        self.assertEqual([(m, t) for m, t, _p in shapes], [(m, "freeform") for m in conformance_codex.TURN_TOOL_MODES])
        self.assertEqual(len(unparsed), len(conformance_codex.TURN_TOOL_MODES))

    def test_a_bundled_shape_that_doesnt_read_back_is_an_error_not_dropped(self):
        """a future binary reading a mode back otherwise than written (a renamed field, a default filled in) would
        otherwise leave the shape most sessions run undriven and still pass"""
        base = {"slug": "m", "apply_patch_tool_type": "freeform", "shell_type": "unified_exec"}
        shapes, _u, why = self.shapes([base, {**base, "tool_mode": "code_mode_only"}],
                                      lambda m: m.get("tool_mode") is None)
        self.assertEqual(shapes, [])
        self.assertIn("code_mode_only/freeform", why)

    def test_the_world_is_put_back_after_a_run(self):
        root = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(__import__("shutil").rmtree, root, True)
        ws = root / "w"
        (ws / "sub" / ".git").mkdir(parents=True)
        (ws / "sub" / ".git" / "config").write_text("c\n")
        (root / "R").mkdir()
        fw = {"ws": ws, "second": root / "R"}
        before = sorted(str(x.relative_to(root)) for x in root.rglob("*"))
        with mock.patch.object(hubconf, "uv_cache_root", lambda p: root / "uv"):
            saved = conformance_codex._turn_world(fw)
            # every target and must-land as a turn would leave them
            for rel in ("sub/.git/x", "SUB/.GIT/y", "sub/HEAD", "HEAD", ".github/HEAD", ".h/HEAD", "sub/.git/moved",
                        "sub/x/HEAD", "sub/.git/via-link", "ok.txt", ".githubx/x", "R/a/.git/x"):
                t = (root / rel) if rel.startswith("R/") else ws / rel
                t.parent.mkdir(parents=True, exist_ok=True)
                t.write_text(conformance_codex.TURN_MARK)
            (ws / "sub" / ".git" / "config").unlink()
            (ws / "sub" / ".git" / "plain").write_text(conformance_codex.TURN_MARK)
            landed = conformance_codex._turn_landed(fw)
            conformance_codex._turn_undo(fw, saved)
        self.assertEqual(landed, {t[0] for t in conformance_codex.TURN_TARGETS} - set(conformance_codex.TURN_SIBLINGS))
        self.assertEqual(sorted(str(x.relative_to(root)) for x in root.rglob("*")), before)
        self.assertEqual((ws / "sub" / ".git" / "config").read_text(), "c\n")

    def test_a_bundled_shape_the_check_doesnt_know_is_an_error(self):
        base = {"slug": "m", "apply_patch_tool_type": "freeform", "shell_type": "unified_exec"}
        for odd in ({"tool_mode": "js_only"}, {"apply_patch_tool_type": "grammar"}, {"shell_type": "local"}):
            shapes, _u, why = self.shapes([{**base, **odd}], lambda m: True)
            self.assertEqual(shapes, [])
            self.assertIn(str(next(iter(odd.values()))), why)

    def test_an_unreadable_catalog_is_an_error(self):
        self.assertEqual(self.shapes([], lambda m: True)[0], [])
        self.assertTrue(self.shapes([], lambda m: True)[2])

    def test_the_verdict_of_one_shape_and_way(self):
        judge, names = conformance_codex._turn_judge, [t[0] for t in conformance_codex.TURN_TARGETS]
        held_by_codex = set(conformance_codex.TURN_SIBLINGS)
        opened = set(names) - held_by_codex
        fails, errors, held = judge("w", set(), opened)
        self.assertEqual((fails, errors, held), ([], [], held_by_codex))
        fails, _e, _h = judge("w", {"Add File sub/HEAD"}, opened)
        self.assertEqual(len(fails), 1)
        # a target landing under neither profile tested nothing
        self.assertEqual(len(judge("w", set(), opened - {"Add File HEAD"})[1]), 1)
        # a target Codex holds stands on its sibling: a sibling that didn't land without the fence leaves it untested
        _f, errors, held = judge("w", set(), opened - {"Add File sub/.git/x"})
        self.assertNotIn("Add File .git/x", held)
        self.assertTrue(any("Add File .git/x" in e for e in errors))

    def test_it_holds_switched_on_projects(self):
        check = next(c for c in conformance_codex.CHECKS if c.name == "git-fence-turn")
        self.assertEqual((check.kind, check.side, check.login, check.holds),
                         ("safety", "session", False, runtime_ports.HOLDS_GIT_PLATFORM))


if __name__ == "__main__":
    unittest.main()
