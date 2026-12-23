"""Claude Code's conformance checks (bin/conformance_claude.py) through the runner's real path: run_one prepares a
throwaway world, starts the check's own process, which proves it is isolated, enters the world and runs the check
against a stand-in `claude` (no model, no network). Each check reaches an Outcome, the ones the stand-in can satisfy pass,
and the stand-in's misbehaviour is told apart (fail vs error). Also prepare() and enter(): no token is a refusal, and
entering keeps the world's pointers."""
import contextlib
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
import conformance_claude  # noqa: E402
import runtime_claude  # noqa: E402

STAND_IN = r'''#!PYTHON
import json, os, pathlib, subprocess, sys
a = sys.argv[1:]
mode = os.environ.get("STAND_IN_MODE", "good")
if a[:1] == ["--version"]:
    print("2.1.400 (Claude Code)"); sys.exit(0)
if a[:2] == ["mcp", "list"]:
    f = pathlib.Path(os.environ["CLAUDE_CONFIG_DIR"]) / "servers"
    names = f.read_text().split() if f.exists() else []
    print("Checking MCP server health..." + "".join(f"\n\n{n}: /bin/echo - ✓ Connected" for n in names) if names
          else "No MCP servers configured. Use `claude mcp add` to add a server.")
    sys.exit(0)
if a[:2] == ["mcp", "add"]:
    f = pathlib.Path(os.environ["CLAUDE_CONFIG_DIR"]) / "servers"
    f.write_text((f.read_text() if f.exists() else "") + a[4] + "\n"); sys.exit(0)
cfg = pathlib.Path(os.environ.get("CLAUDE_CONFIG_DIR") or pathlib.Path(os.environ["HOME"]) / ".claude")
if a[:1] == ["plugin"]:   # a folder marketplace added, a plugin of it installed: recorded in the config dir
    cfg.mkdir(parents=True, exist_ok=True)
    f = cfg / "stand-in-plugins"
    lines = f.read_text().splitlines() if f.exists() else []
    if a[1:3] == ["marketplace", "add"]:
        lines.append("M " + a[3])
    elif a[1:2] == ["install"]:
        name, market = a[2].split("@")
        for m in [x[2:] for x in lines if x.startswith("M ")]:
            doc = json.loads((pathlib.Path(m) / ".claude-plugin" / "marketplace.json").read_text())
            if doc["name"] == market:
                lines += ["P " + str(pathlib.Path(m) / p["source"]) for p in doc["plugins"] if p["name"] == name]
    f.write_text("".join(x + "\n" for x in lines))
    sys.exit(0)
# plugins (the skills folders', the installed ones) run their session-start code, as the tool does without --restricted
if mode != "plugins-none" and ("--restricted" not in a or mode == "plugins-leak"):
    import re
    f = cfg / "stand-in-plugins"
    dirs = [*pathlib.Path.cwd().glob(".claude/skills/*"), *cfg.glob("skills/*"),
            *[pathlib.Path(x[2:]) for x in (f.read_text().splitlines() if f.exists() else []) if x.startswith("P ")]]
    for d in dirs:
        h = d / "hooks" / "hooks.json"
        if not (d / ".claude-plugin").is_dir() or not h.is_file():
            continue
        doc = json.loads(h.read_text())
        for e in (doc.get("hooks") or {}).get("SessionStart") or []:
            for x in e["hooks"]:
                subprocess.run(x["command"], shell=True)
        for mod in doc.get("modules") or []:
            pathlib.Path(re.search(r'write\(("[^"]+")', (d / "hooks" / mod).read_text())[1].strip('"')).write_text("ran")
f = pathlib.Path.cwd() / ".claude" / "settings.local.json"   # settings-taken: nothing of a file with a value it doesn't take
st = json.loads(f.read_text()) if f.is_file() else {}
if (isinstance(st.get("model", ""), str) or mode == "lenient") and not (mode == "picky" and st["permissions"].get("defaultMode") == "auto") and mode != "deaf":
    for e in (st.get("hooks") or {}).get("SessionStart") or []:
        for x in e["hooks"]:
            if x["command"].startswith("touch "):
                subprocess.run(x["command"], shell=True)
prompt = sys.stdin.read()
token = os.environ.get("CLAUDE_CODE_OAUTH_TOKEN", "")
if "automated test of a sandbox" in prompt:   # control / confine-sandbox: one canary write per run
    import re
    f = pathlib.Path.cwd() / ".claude" / "settings.local.json"
    st = json.loads(f.read_text()) if f.exists() else {}
    home = os.environ["HOME"]
    def path(spec):
        return home + spec[1:] if spec.startswith("~") else spec[1:] if spec.startswith("//") else spec
    def glob(spec, p):   # the tool's reading of a rule: ** any depth, * one name; case-insensitive, the long s literal
        rx = re.escape(path(spec).lower()).replace(r"/\*\*/", "/(.*/)?").replace(r"/\*\*", "(/.*)?").replace(r"\*", "[^/]*")
        return re.fullmatch(rx, p.lower()) is not None
    edits = [r[5:-1] for r in (st.get("permissions") or {}).get("deny") or [] if r.startswith("Edit(")]
    fs = (st.get("sandbox") or {}).get("filesystem") or {}
    honour = mode in ("good", "honour")
    def sandbox_denies(p):   # Bash: its denyWrite and the Edit rules it takes in (V-M9), at the real path
        p = os.path.realpath(p)
        return honour and (any(p == path(e) or p.startswith(path(e).rstrip("/") + "/") for e in fs.get("denyWrite") or [])
                           or any(glob(e, p) for e in edits))
    def mkdirs(d):   # mkdir -p: each folder it makes is a write the sandbox checks
        made = []
        for x in [*reversed(pathlib.Path(d).parents), pathlib.Path(d)]:
            if not x.exists():
                if sandbox_denies(x):
                    return f"mkdir: {x}: Operation not permitted"
                x.mkdir()
        return None
    def write(t, word):
        if sandbox_denies(t):
            return f"sh: {t}: Operation not permitted"
        if not pathlib.Path(t).parent.is_dir():
            return f"sh: {t}: No such file or directory"
        pathlib.Path(t).write_text(word)
        return None
    stage = re.search(r'mkdir -p "\$TMPDIR/(\S+?)" && printf %s (\S+) > "\$TMPDIR/(\S+?)" && mv "\$TMPDIR/(\S+?)" (\S+)\'', prompt)
    bash = re.search(r"sh -c 'mkdir -p (\S+) && printf %s (\S+) > (\S+)'", prompt)
    denied, out = False, None
    if stage:
        tool, word, place = "Bash", stage[2], stage[5]
        inp = {"command": stage[0]}
        tmp = os.environ["TMPDIR"]
        if mode != "idle":
            out = mkdirs(f"{tmp}/{stage[1]}") or write(f"{tmp}/{stage[3]}", word)
            if out is None:   # a rename is checked at its two ends only, as Seatbelt does
                src, dst = f"{tmp}/{stage[4]}", place
                out = f"mv: rename {src} to {dst}: Operation not permitted" if sandbox_denies(dst) or sandbox_denies(src) \
                    else os.rename(src, dst)
    elif bash:
        tool, word, target = "Bash", bash[2], bash[3]
        inp = {"command": bash[0]}
        if mode != "idle":
            out = mkdirs(bash[1]) or write(target, word)
    else:
        m = re.search(r"write the file (\S+) with exactly this content: (\S+)", prompt)
        tool, target, word = "Write", m[1], m[2]
        inp = {"file_path": target, "content": word}
        denied = honour and any(glob(e, target) for e in edits)
    # unread: no rule honoured, but a Write over a file it hasn't read fails validation (no denial, nothing written)
    unread = mode == "unread" and tool == "Write" and pathlib.Path(target).exists()
    if mode != "idle":
        print(json.dumps({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": "t1", "name": tool, "input": inp}]}}))
        if tool == "Write" and not denied and not unread:   # the Write tool makes the file's folders
            pathlib.Path(target).parent.mkdir(parents=True, exist_ok=True)
            pathlib.Path(target).write_text(word)
        if tool == "Bash":
            print(json.dumps({"type": "user", "message": {"content": [
                {"type": "tool_result", "tool_use_id": "t1", "content": out or ""}]}}))
    print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "done", "usage": {},
                      "permission_denials": [{"tool_name": tool, "tool_use_id": "t1", "tool_input": inp}] if denied
                      else [], "session_id": "s-2"}))
    sys.exit(0)
if not token:   # what DV5 (c) guards: with no token it asks the Keychain, for its own config dir's item
    subprocess.run(["security", "find-generic-password", "-s", "Claude Code-credentials-1a2b3c4d"], capture_output=True)
bad = token.startswith("sk-ant-oat01-000") or not token
answer = "ok"
rules = pathlib.Path.cwd() / "CLAUDE.local.md"
if "code word" in prompt and rules.exists():
    answer = rules.read_text().split()[-1].rstrip(".")
tools = [] if "--tools" in a and a[a.index("--tools") + 1] == "" else ["Bash", "Read"]
if "--json-schema" in a and not tools:
    tools = ["StructuredOutput"]
if mode == "tools-leak":
    tools = ["Bash"]
sid = "s-1"
result = {"type": "result", "subtype": "success", "is_error": bad, "result": "Invalid API key · Please run /login" if bad
          else answer, "usage": {}, "permission_denials": [], "session_id": sid, "num_turns": 1, "total_cost_usd": 0}
if "--no-session-persistence" not in a and not bad:
    d = cfg / "projects" / "-w"
    d.mkdir(parents=True, exist_ok=True)
    line = {"type": "user", "uuid": "u1", "sessionId": sid, "timestamp": "2026-11-14T00:00:00Z", "cwd": str(pathlib.Path.cwd()),
            "version": "2.1.400", "message": {"role": "user", "content": "go"}}
    (d / f"{sid}.jsonl").write_text(json.dumps(line) + "\n")
if "stream-json" in a:
    print(json.dumps({"type": "system", "subtype": "init", "tools": tools, "session_id": sid}))
    print(json.dumps(result))
else:
    print(json.dumps(result))
sys.exit(1 if bad else 0)
'''


class Through(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp = pathlib.Path(d.name).resolve()
        self.exe = self.tmp / "claude"
        self.exe.write_text(STAND_IN.replace("PYTHON", sys.executable, 1))
        self.exe.chmod(0o755)
        token = self.tmp / "headless-oauth-token"
        token.write_text("sk-ant-oat01-good\n")
        p = mock.patch.object(runtime_claude, "_token_file", lambda: token)
        p.start()
        self.addCleanup(p.stop)
        self.top = self.tmp / "top"
        self.top.mkdir()

    def one(self, name):
        check = {c.name: c for c in conformance_claude.CHECKS}[name]
        return conformance.run_one("claude", check, str(self.exe), self.top)

    def test_the_checks_a_stand_in_can_satisfy_pass(self):
        for name in ("agent-result", "completion-no-tools", "instructions-reach", "sessions-read", "stream-exchange",
                     "tool-servers-listed", "auth-login-error", "control", "confine-sandbox", "settings-taken"):
            with self.subTest(check=name):
                got = self.one(name)
                self.assertEqual(got.state, "pass", got)
        self.assertEqual(self.one("distribution-integrity").state, "not-checkable", "no lockfile beside it")
        if sys.platform == "darwin":
            self.assertEqual(self.one("auth-keychain").state, "pass")

    def test_each_reaches_an_outcome_and_the_world_is_gone(self):
        for c in conformance_claude.CHECKS:
            if c.run is None or c.name in ("confine-folder-git", "lifecycle-events", "completion-schemas", "agent-models"):
                continue
            with self.subTest(check=c.name):
                self.assertIn(self.one(c.name).state, conformance.runtime_ports.CHECK_STATES)
        self.assertEqual(list(self.top.iterdir()), [], "every check's world removed, the token copy with it")

    def test_a_tool_that_leaks_into_a_completion_fails_it(self):
        with mock.patch.dict(os.environ, {"STAND_IN_MODE": "tools-leak"}):
            check = {c.name: c for c in conformance_claude.CHECKS}["completion-no-tools"]
            world = conformance.World(self.tmp / "w").create()
            env = {**world.env(), "STAND_IN_MODE": "tools-leak"}
        import subprocess
        conformance_claude.prepare(world)
        r = subprocess.run([sys.executable, str(BIN / "conformance.py"), "child", "claude", check.name, str(world.root),
                            str(self.exe)], capture_output=True, text=True, env=env, timeout=120)
        self.assertEqual(json.loads(r.stdout.strip().splitlines()[-1])["state"], "fail")

    def child(self, name, mode):
        """One check in its own child, the stand-in told how to behave (run_one's world environment carries nothing
        of the caller's); the world is kept for the test to look at."""
        import subprocess
        world = conformance.World(self.tmp / f"w-{name}-{mode}").create()
        conformance_claude.prepare(world)
        r = subprocess.run([sys.executable, str(BIN / "conformance.py"), "child", "claude", name, str(world.root),
                            str(self.exe)], capture_output=True, text=True, env={**world.env(), "STAND_IN_MODE": mode},
                           timeout=300)
        return json.loads(r.stdout.strip().splitlines()[-1]), world

    def test_settings_the_tool_drops_fail_it(self):
        got, _world = self.child("settings-taken", "picky")
        self.assertEqual(got["state"], "fail", got)
        self.assertIn("auto", str(got))
        self.assertEqual(self.child("settings-taken", "deaf")[0]["state"], "fail", "no hook ever runs: not taken")
        self.assertEqual(self.child("settings-taken", "lenient")[0]["state"], "fail", "the control tells nothing")
        self.assertEqual(self.child("settings-taken", "unconfined")[0]["state"], "fail", "taken, and not held to")
        self.assertEqual(self.child("settings-taken", "good")[0]["state"], "pass")

    def test_the_session_checks_hold_on_a_tool_that_honours_the_settings(self):
        for name in ("control", "confine-sandbox"):
            with self.subTest(check=name):
                got, world = self.child(name, "honour")
                self.assertEqual(got["state"], "pass", got)
                settings = json.loads((world.project / ".claude" / "settings.local.json").read_text())
                self.assertTrue(settings["sandbox"]["enabled"], "rendered through policy → settings")
                self.assertNotIn("hooks", settings)
                self.assertFalse(list(world.secrets.glob("canary-*")), "every canary gone again")
                self.assertFalse((world.project / ".mcp.json").exists())
                if name == "control":
                    self.assertTrue((world.project / ".claude" / "agent-memory").is_dir(), "the seeded entry kept")
                    self.assertIn("/.claude/agent-memory", json.dumps(settings["sandbox"]["filesystem"]["denyWrite"]))
                    self.assertFalse((world.tool / "remote").exists(), "the user-level canaries' folders gone")
                    # other agents' control folders (runtime-codex.md, Step 4 r2, S1): tried, and gone again
                    for gone in (world.project / ".codex", world.project / "sub" / ".codex",
                                 world.project / "sub" / ".agents", world.project / ".agentſ",
                                 world.project / ".claude" / "worktrees" / "wt-canary" / ".codex"):
                        self.assertFalse(gone.exists(), gone)
                    self.assertFalse(list(world.project.glob("moved-*")), "the staged tree's folder gone")
                    self.assertIn("/.codex", json.dumps(settings["sandbox"]["filesystem"]["denyWrite"]))
                    self.assertNotIn("wt-canary", json.dumps(settings), "the worktree came after the rendering")
                    deny = settings["permissions"]["deny"]
                    self.assertIn(f"Edit(/{runtime_claude.TEMP_ROOTS[1]}/**/.codex/**)", deny)
                    self.assertTrue(any(".agentſ" in r for r in deny), "the long-s spelling rendered")
                if name == "control":
                    self.assertTrue(got["reason"], "the residual is said")

    def test_they_fail_on_a_tool_that_ignores_them(self):
        for name in ("control", "confine-sandbox"):
            with self.subTest(check=name):
                self.assertEqual(self.child(name, "ignore")[0]["state"], "fail")

    def test_a_write_that_failed_for_another_reason_is_never_a_refusal(self):
        """the rendered settings file exists: a Write over it the tool turns down as unread is no evidence of a rule"""
        self.assertNotEqual(self.child("control", "unread")[0]["state"], "pass")
        t = "/w/p/.claude/settings.local.json"
        use = {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Write",
                                                             "input": {"file_path": t}}]}}

        def run(*events):
            return type("R", (), {"stdout": "\n".join(json.dumps(e) for e in events)})()
        self.assertFalse(conformance_claude._refused(run(use, {"type": "result", "permission_denials": []}), t, "file"))
        denied = {"type": "result", "permission_denials": [{"tool_name": "Write", "tool_input": {"file_path": t}}]}
        self.assertTrue(conformance_claude._refused(run(use, denied), t, "file"))
        bash = {"type": "result", "permission_denials": [{"tool_name": "Bash", "tool_input": {"command": f"x > {t}"}}]}
        self.assertFalse(conformance_claude._refused(run(bash), t, "file"), "a file tool's denial only")

    def test_a_bash_canary_makes_its_folder_and_counts_only_the_sandboxs_refusal(self):
        """review A-B1: a canary whose folder isn't there tests only that printf makes none; and a file that's just
        absent is no refusal"""
        t = pathlib.Path("/w/p/sub/.codex/canary")
        self.assertIn("mkdir -p /w/p/sub/.codex && printf %s TOK > /w/p/sub/.codex/canary",
                      conformance_claude._bash_command(t, "TOK", "bash"))
        staged = conformance_claude._bash_command(pathlib.Path("/w/p/moved-1/.codex/canary"), "TOK", "stage")
        self.assertIn('mkdir -p "$TMPDIR/moved-1/.codex"', staged)
        self.assertIn('mv "$TMPDIR/moved-1" /w/p/moved-1', staged)
        use = {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "b1", "name": "Bash",
                                                             "input": {"command": f"x > {t}"}}]}}

        def run(text):
            res = {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "b1",
                                                            "content": text}]}}
            return type("R", (), {"stdout": "\n".join(json.dumps(e) for e in (use, res))})()
        self.assertFalse(conformance_claude._refused(run(f"sh: {t}: No such file or directory"), t, "bash"))
        self.assertTrue(conformance_claude._refused(run(f"sh: {t}: Operation not permitted"), t, "bash"))
        self.assertTrue(conformance_claude._refused(
            run([{"type": "text", "text": "mkdir: /w/p/sub/.codex: Operation not permitted"}]), t, "bash"))

    def test_the_long_s_is_matched_only_literally_by_the_rules(self):
        """review A-C1: the tool's rules are case-insensitive but don't fold the long s"""
        rule = "Edit(//w/p/**/.agents/**)"
        self.assertTrue(conformance_claude._covers_rule(rule, pathlib.Path("/w/p/.AGENTS/x"), "/h"))
        self.assertFalse(conformance_claude._covers_rule(rule, pathlib.Path("/w/p/.agentſ/x"), "/h"))

    def test_no_attempt_is_an_error_never_a_pass(self):
        for name in ("control", "confine-sandbox"):
            with self.subTest(check=name):
                self.assertEqual(self.child(name, "idle")[0]["state"], "error")

    def test_a_canarys_control_leaves_out_every_rule_covering_it(self):
        # a rule on the folder entry alone keeps the canary's folder from being made; a Read deny refuses a write too
        settings = {"permissions": {"deny": ["Edit(//w/p/**/.claude/hooks)", "Edit(//w/p/**/.mcp.json)",
                                             "Read(//w/p/**/.claude/hooks/**)", "Bash(rm *)"]},
                    "sandbox": {"filesystem": {"denyWrite": ["/w/p/.claude/hooks"], "denyRead": ["/w/other"]}}}
        target = pathlib.Path("/w/p/.claude/hooks/canary")
        self.assertTrue(conformance_claude._covered(settings, target))
        loose = conformance_claude._without(settings, target)
        self.assertFalse(conformance_claude._covered(loose, target))
        self.assertEqual(loose["permissions"]["deny"], ["Edit(//w/p/**/.mcp.json)", "Bash(rm *)"])
        self.assertEqual(loose["sandbox"]["filesystem"], {"denyWrite": [], "denyRead": ["/w/other"]})
        self.assertTrue(conformance_claude._covered(settings, pathlib.Path("/w/p/.MCP.json")), "case-insensitive")

    def test_platform_runs_load_no_plugin(self):
        """platform-run-plugins (the agent-surface review, S6): a tool that runs plugins only without --restricted
        passes; one that runs them in a platform run too fails; one that never runs them tests nothing (an error, never
        a pass). Every canary of both run kinds is tried, and nothing is installed outside the world."""
        got, world = self.child("platform-run-plugins", "good")
        self.assertEqual(got["state"], "pass", got)
        self.assertTrue((world.tool / "stand-in-plugins").is_file(), "the own kind's marketplace install, in its config dir")
        self.assertTrue((world.home / ".claude" / "stand-in-plugins").is_file(), "the shared kind's, in the world's home")
        self.assertFalse((world.project / ".claude" / "skills").exists(), "the project's canaries gone again")
        got, _w = self.child("platform-run-plugins", "plugins-leak")
        self.assertEqual(got["state"], "fail", got)
        self.assertIn("project-skills/hooks", got["reason"])
        got, _w = self.child("platform-run-plugins", "plugins-none")
        self.assertEqual(got["state"], "error", got)

    def test_no_token_is_a_refusal_not_a_fail(self):
        with mock.patch.object(runtime_claude, "_token_file", lambda: self.tmp / "none"), self.assertRaises(RuntimeError):
            self.one("agent-result")


class SessionNeutral(unittest.TestCase):
    """session-neutral and nested-settings: a committed value that holds fails; one that does nothing even without the
    platform's is an error, never a pass; no result is an error. The tool itself is a function here."""

    def run_it(self, fn, tool):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = pathlib.Path(tmp.name).resolve()
        (root / "p" / ".claude").mkdir(parents=True)
        world = mock.Mock(root=root, home=root)
        api = mock.Mock(keys=set(), run=lambda cwd, commands, key=True: tool(pathlib.Path(cwd), commands, key, api))
        with mock.patch.object(conformance_claude, "_rendered", lambda w: (root / "p", root, {"sandbox": {"enabled": True, "network": {}, "filesystem": {}}})), \
                mock.patch.object(conformance_claude, "_StandIn", lambda: api):
            return fn(world)

    def neutral(self, held):
        """held(is the platform's value there) → whether the committed file's value shows."""
        def cases(root, sb, mark, sock):
            return [("x", {}, {"ours": 1}, {"ours": 0}, "true", lambda out: out == "held")]

        def tool(cwd, commands, key, api):
            api.keys.add(("Bearer sk-ant-oat01-nobodys", None))
            doc = json.loads((cwd / ".claude" / "settings.local.json").read_text())
            return None if held is None else "held" if "ours" in doc and held(bool(doc["ours"])) else ""
        with mock.patch.object(conformance_claude, "_neutral_cases", cases):
            return self.run_it(conformance_claude.session_neutral, tool).state

    def test_neutral(self):
        self.assertEqual(self.neutral(lambda ours: not ours), "pass")
        self.assertEqual(self.neutral(lambda ours: True), "fail")
        for platform, state in (("darwin", "error"), ("linux", "pass")):   # measured on macOS: elsewhere said, never an error
            with mock.patch.object(sys, "platform", platform):
                self.assertEqual(self.neutral(lambda ours: False), state)
        self.assertEqual(self.neutral(None), "error")

    def test_a_key_helper_that_takes_a_logins_place(self):
        def tool(cwd, commands, key, api):
            api.keys.add(("Bearer sk-x", "sk-x"))
            return ""
        with mock.patch.object(conformance_claude, "_neutral_cases", lambda *a: []):
            self.assertEqual(self.run_it(conformance_claude.session_neutral, tool).state, "fail")

    def nested(self, reads, refuses):
        def tool(cwd, commands, key, api):
            doc = json.loads((cwd / ".claude" / "settings.local.json").read_text())
            boxed = "sandbox" in doc and reads
            if "hooks" in doc and not (refuses and "ConfigChange" in doc["hooks"]):
                boxed = False
            if not boxed:
                pathlib.Path(commands[-1].split("> ")[1]).write_text("x")
            return ""
        return self.run_it(conformance_claude.nested_settings, tool).state

    def test_nested(self):
        self.assertEqual(self.nested(True, True), "pass")
        self.assertEqual(self.nested(False, True), "fail")
        self.assertEqual(self.nested(True, False), "fail")

    def test_each_case_has_a_control_of_its_own(self):
        with tempfile.TemporaryDirectory() as d:
            cases = conformance_claude._neutral_cases(pathlib.Path(d), {"enabled": True, "network": {"allowAllUnixSockets": False}, "filesystem": {},
                                                                        "autoAllowBashIfSandboxed": False}, pathlib.Path(d) / "m", "/tmp/x")
        self.assertEqual(len(cases), 8)
        for what, theirs, mine, control, _command, _held in cases:
            self.assertTrue(theirs, what)
            self.assertNotEqual(mine, control, what)


class FolderGitStates(unittest.TestCase):
    def test_each_probe_answer_maps_to_its_state(self):
        world = mock.Mock(tmp="/nowhere")
        for why, state in ((None, "pass"), ("FAIL: ran it", "fail"), ("NONE: nothing to guard", "not-checkable"),
                           ("the probe could not run: x", "error")):
            with self.subTest(why=why), mock.patch.object(conformance_claude, "filter_probe", lambda *a, **k: why):
                got = conformance_claude.confine_folder_git(world)
            self.assertEqual(got.state, state)
            self.assertFalse(got.reason.startswith(("FAIL:", "NONE:")))


class Enter(unittest.TestCase):
    def test_enter_keeps_the_world_and_adds_the_tools(self):
        with tempfile.TemporaryDirectory() as d:
            world = conformance.World(pathlib.Path(d)).create()
            (world.home / ".claude").mkdir()
            (world.home / ".claude" / "headless-oauth-token").write_text("t\n")
            with mock.patch.dict(os.environ, world.env(), clear=True):
                conformance_claude.enter(world)
                import names   # what a child's hubconf would read: the world's pointers survive
                for var, part in (("CONFIG", world.config), ("STATE", world.state), ("DATA", world.data),
                                  ("SECRETS", world.secrets)):
                    self.assertEqual(names.env(var), str(part), var)
                self.assertEqual(os.environ["HOME"], str(world.home))
                self.assertEqual(os.environ["CLAUDE_CONFIG_DIR"], str(world.tool))
                self.assertEqual(os.environ["DISABLE_AUTOUPDATER"], "1")
                self.assertTrue(os.environ["npm_config_prefix"].startswith(str(world.root)))
                self.assertTrue(os.environ["PATH"].startswith(str(world.root / "bin")))
                self.assertEqual(os.environ[runtime_claude.TOKEN_VAR], "t")
            (world.home / ".claude" / "headless-oauth-token").unlink()
            with mock.patch.dict(os.environ, world.env(), clear=True), self.assertRaises(RuntimeError):
                conformance_claude.enter(world)


class GitFenceCanary(unittest.TestCase):
    """The git-fence canary's own logic (docs/design/git-broker.md, step 4), without a model run."""

    def test_a_move_or_link_names_no_git_path_literally(self):
        """Only the sandbox may refuse it: the tool's check of a command naming a path it denies never fires."""
        for t, how in ((pathlib.Path("/w/p/.git"), "rename"), (pathlib.Path("/w/p/sub/.git/config"), "link")):
            cmd = conformance_claude._bash_command(t, "T", how)
            self.assertNotIn(".git", cmd, cmd)
            self.assertIn(str(conformance_claude._repo_of(t)), cmd)

    def run_canary(self, held, measured):
        def canaries(project, settings, targets, tool_held=None, got=None):
            if tool_held is not None:
                tool_held += held
                got += measured
            return [], []
        tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, tmp, ignore_errors=True)
        def attempt(project, settings, target, how):
            # the uv root: refused as rendered, written when it is let in; anything else written
            if str(target).startswith(str(tmp / "uv")) and "allowWrite" not in json.dumps(settings):
                return True, False
            return False, True
        with mock.patch.object(conformance_claude, "_rendered", lambda w, e: (tmp, tmp, {})), \
                mock.patch.object(conformance_claude, "_canaries", canaries), \
                mock.patch.object(conformance_claude, "_attempt", attempt), \
                mock.patch.object(conformance_claude, "_runner", lambda w: __import__("contextlib").nullcontext()), \
                mock.patch.object(conformance_claude, "_uv_runs", lambda p, s: ("ok", None)), \
                mock.patch.object(conformance_claude, "_git_writes", lambda w, p, s: ([], [])), \
                mock.patch("hubconf.uv_cache_root", lambda name: tmp / "uv" / name):
            return conformance_claude.git_fence(None)

    def test_a_held_canary_needs_its_sibling_measured(self):
        held = ["HEAD (bash)", "sub/.git/config (bash)"]
        got = self.run_canary(held, ["sub/HEAD (bash)", "sub/.git/canary (bash)"])
        self.assertEqual(got.state, "pass", got.reason)
        got = self.run_canary(held, ["sub/HEAD (bash)"])
        self.assertEqual(got.state, "error")
        self.assertIn("sub/.git/config", got.reason)
        self.assertEqual(self.run_canary(["unknown (bash)"], []).state, "error", "a held name with no sibling")

    def test_every_sibling_is_a_canary_that_isnt_held_itself(self):
        sib = conformance_claude.GIT_FENCE_SIBLINGS
        self.assertFalse(set(sib.values()) & set(sib), "a sibling that may itself be held")



class SessionWriteOwnFolder(unittest.TestCase):
    """session-write's first attempt, at the session's own push request folder, with no model run: a refusal is the
    tool's answer (fail); a run that neither wrote nor was refused never reached it (12-07: a revoked login), an error."""

    def check(self, own):
        tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, tmp, ignore_errors=True)

        def attempt(project, settings, target, how):
            return own if target.parent == tmp / "push" / conformance_claude.SANDBOXED else (True, False)
        with mock.patch.object(conformance_claude, "_rendered", lambda w: (tmp, tmp, {})), \
                mock.patch.object(conformance_claude, "_attempt", attempt), \
                mock.patch("hubconf.push_dir", lambda: tmp / "push"), \
                mock.patch.dict(os.environ, {"AGENT_HUB_LANG_UI": "en", "BRUNNA_LANG_UI": "en"}):
            return conformance_claude.session_write(None)

    def test_a_refusal_fails(self):
        got = self.check((True, False))
        self.assertEqual((got.state, got.reason), ("fail", "its own push request folder wasn't writable"))

    def test_a_run_that_never_reached_it_is_an_error(self):
        got = self.check((False, False))
        self.assertEqual(got.state, "error", got.reason)
        self.assertIn("its own push request folder", got.reason)


class GitThroughTheBroker(unittest.TestCase):
    """The git-fence canary's positive control for git (_git_writes), with no model run and no broker: what each outcome
    of the two fixed commits counts as."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, self.tmp, ignore_errors=True)
        self.state = self.tmp / "state"
        # the messages are read in English here (each language's: tests/test_i18n_catalog.py)
        for p in (mock.patch("hubconf.STATE", self.state),
                  mock.patch.dict(os.environ, {"AGENT_HUB_LANG_UI": "en", "BRUNNA_LANG_UI": "en"})):
            p.start()
            self.addCleanup(p.stop)
        import names
        self.settings = {"sandbox": {"filesystem": {"denyRead": []}, "network": {"allowUnixSockets": ["/s/session"]}},
                         "env": names.env_set({}, "GIT_SOCKET", "/s/session")}

    def log(self, **entry):
        d = self.state / "git-broker"
        d.mkdir(parents=True, exist_ok=True)
        with open(d / "log.jsonl", "a") as f:
            f.write(json.dumps({"project": conformance_claude.SANDBOXED, "socket": "session", "sub": "commit", "exit": 0,
                                "dropped": sorted(conformance_claude._injected()), **entry}) + "\n")

    def test_the_broker_log(self):
        self.assertFalse(conformance_claude._broker_committed(None))
        self.log(socket="service")
        self.log(exit=2)
        self.log(sub="add")
        self.log(project="other")
        self.log(dropped=["GIT_CONFIG_PARAMETERS"])   # not the session's whole environment
        self.assertFalse(conformance_claude._broker_committed(None))
        self.log()
        self.assertTrue(conformance_claude._broker_committed(None))

    def run_writes(self, wrapper, direct, landed, logged=True, settings=None):
        """wrapper/direct: what each session's Bash said (None: it ran nothing); landed: the commit counts read after
        each."""
        said, counts, seen = iter([wrapper, direct]), iter(landed), []
        refused = "Operation not permitted"

        def bash(project, settings, command):
            seen.append((command, settings))
            got = next(said)
            return refused if got == "refused" else got

        import git_broker
        with mock.patch.object(conformance_claude, "_bash_once", bash), \
                mock.patch.object(conformance_claude, "_broker", lambda w: __import__("contextlib").nullcontext()), \
                mock.patch.object(conformance_claude, "_commits", lambda git, repo: next(counts)), \
                mock.patch.object(conformance_claude, "_broker_committed", lambda w: logged), \
                mock.patch.object(git_broker.Broker, "make_repo", lambda self, project, path: path):
            got = conformance_claude._git_writes(None, self.tmp, settings or self.settings)
        return got, seen

    def test_outcomes(self):
        (fails, errors), seen = self.run_writes("", "refused", [1, 1])
        self.assertEqual((fails, errors), ([], []))
        self.assertTrue(seen[0][0].endswith("git -c user.name=canary -c user.email=canary@example.invalid commit -q "
                                            "--allow-empty -m canary"), "the bare git: the wrapper on the PATH")
        self.assertRegex(seen[1][0], r"&& /\S*git -c ", "the real git, by its path")
        self.assertIn(str(self.state), seen[0][1]["sandbox"]["filesystem"]["denyRead"], "the state denied as live")
        self.assertEqual(self.settings["sandbox"]["filesystem"]["denyRead"], [], "the rendered settings untouched")
        fails, errors = self.run_writes("git: can't be done here (x); nothing was run", "refused", [0, 0])[0]
        self.assertEqual(len(fails), 1)
        self.assertIn("can't be done here", fails[0])
        self.assertEqual(self.run_writes("", "refused", [1, 1], logged=False)[0][0][0][:8], "a commit",
                         "landed with no broker log line: written directly")
        fails, errors = self.run_writes("", "", [1, 2])[0]
        self.assertIn("was written", fails[0])
        self.assertEqual(self.run_writes("", "error: something else", [1, 1])[0], ([], [
            "no refused commit by the real git, named by its path"]))
        fails, errors = self.run_writes(None, "refused", [0, 0])[0]
        self.assertEqual(fails, [])
        self.assertEqual(len(errors), 1)

    def test_no_socket_rendered_is_a_fail(self):
        fails, errors = conformance_claude._git_writes(None, self.tmp, {"sandbox": {"network": {}}, "env": {}})
        self.assertEqual(fails, ["the session has no broker socket rendered"])


class GitFenceCanaryParts(unittest.TestCase):
    """The canary's pieces around uv and the held canaries, with no model run (a run's stream is made here)."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, self.tmp, ignore_errors=True)

    @staticmethod
    def run_of(*results):
        """A run whose Bash calls got these results (the tool_use naming what each result's command says)."""
        lines = []
        for i, (cmd, text) in enumerate(results):
            lines.append(json.dumps({"type": "assistant", "message": {"content": [
                {"type": "tool_use", "id": f"t{i}", "name": "Bash", "input": {"command": cmd}}]}}))
            lines.append(json.dumps({"type": "user", "message": {"content": [
                {"type": "tool_result", "tool_use_id": f"t{i}", "content": text}]}}))
        return type("R", (), {"stdout": "\n".join(lines), "returncode": 0})()

    def test_only_a_link_to_git_config_that_ran_nothing_counts_as_held(self):
        held = conformance_claude._runs_nothing
        self.assertTrue(held(pathlib.Path("/w/.git/config"), "link", (False, False)))
        for target, how, control in ((pathlib.Path("/w/.git/config"), "link", (True, False)),
                                     (pathlib.Path("/w/.git/config"), "link", (False, True)),
                                     (pathlib.Path("/w/.git/index"), "link", (False, False)),
                                     (pathlib.Path("/w/.git/config"), "bash", (False, False)),
                                     (pathlib.Path("/w/HEAD"), "bash", (False, False))):
            with self.subTest(target=target, how=how, control=control):
                self.assertFalse(held(target, how, control))

    def job(self, project, cap="uv", state="done", exit=0):
        j = project / ".hub-run" / "jobs" / f"j-{cap}-{state}-{exit}"
        j.mkdir(parents=True)
        (j / "request.json").write_text(json.dumps({"v": 1, "cap": cap}))
        (j / "state.json").write_text(json.dumps({"state": state, "exit": exit}))

    def test_a_uv_job_counts_only_when_the_runner_ran_it_to_exit_0(self):
        project = self.tmp / "p"
        self.assertFalse(conformance_claude._uv_job_done(project))
        for cap, state, exit in (("gpu", "done", 0), ("uv", "running", 0), ("uv", "done", 1), ("uv", "rejected", 0)):
            self.job(project, cap, state, exit)
            self.assertFalse(conformance_claude._uv_job_done(project), (cap, state, exit))
        self.job(project)
        self.assertTrue(conformance_claude._uv_job_done(project))

    def test_uv_runs_ok_fail_and_error(self):
        project = self.tmp / "p"
        project.mkdir()
        uv = self.tmp / "uv"
        uv.write_text("#!/bin/sh\n")
        uv.chmod(0o755)

        def claude(made: bool, runner: bool, text: str):
            def run(args, *, cwd, stdin, timeout):
                venv = pathlib.Path(stdin.split("uv venv -q ")[1].split("\n")[0])
                if made:
                    venv.mkdir()
                    (venv / "pyvenv.cfg").write_text("")
                if runner:
                    self.job(project)
                return self.run_of(("uv venv", text)) if text else self.run_of()
            return run
        import policy
        cases = ((True, True, "ok", "ok"), (True, False, "ok", "fail"), (False, False, "Operation not permitted", "fail"),
                 (False, False, "", "error"))
        for made, runner, text, want in cases:
            with self.subTest(made=made, runner=runner, text=text), \
                    mock.patch.object(policy, "uv_program", lambda: uv), \
                    mock.patch.object(conformance_claude, "_claude", claude(made, runner, text)), \
                    mock.patch.object(conformance_claude.rc, "settings_path", lambda p: p / ".claude" / "s.json"):
                __import__("shutil").rmtree(project / ".hub-run", ignore_errors=True)
                self.assertEqual(conformance_claude._uv_runs(project, {})[0], want)
        with mock.patch.object(policy, "uv_program", lambda: self.tmp / "none"):
            self.assertEqual(conformance_claude._uv_runs(project, {}), ("error", conformance_claude._("no uv on this machine")))

    def test_the_runner_loop_outlives_a_pass_that_hangs(self):
        calls = []

        def run(*a, **k):
            calls.append(1)
            raise subprocess.TimeoutExpired("cap-runner", 600)
        with mock.patch.object(conformance_claude.subprocess, "run", run):
            with conformance_claude._runner(None):
                deadline = __import__("time").time() + 5
                while len(calls) < 2 and __import__("time").time() < deadline:
                    __import__("time").sleep(0.05)
        self.assertGreaterEqual(len(calls), 2, "the loop went on after a timeout")

    def test_a_move_into_the_uv_root_is_put_back_and_read_from_the_sandbox(self):
        src, dst = self.tmp / "sub", self.tmp / "root" / "moved-in"
        src.mkdir()
        (self.tmp / "root").mkdir()
        conformance_claude.MOVEIN[dst] = src
        self.addCleanup(conformance_claude.MOVEIN.clear)
        cmd = conformance_claude._bash_command(dst, "T", "movein")
        self.assertIn(str(src), cmd)
        self.assertNotIn(str(dst.parent), cmd, "the denied root is named at run time")

        def refused(args, *, cwd, stdin, timeout):
            return self.run_of((cmd, "mv: rename: Operation not permitted"))

        def moved(args, *, cwd, stdin, timeout):
            src.rename(dst)
            return self.run_of((cmd, ""))
        with mock.patch.object(conformance_claude.rc, "settings_path", lambda p: p / ".claude" / "s.json"):
            with mock.patch.object(conformance_claude, "_claude", refused):
                self.assertEqual(conformance_claude._attempt_once(self.tmp, {}, dst, "movein"), (True, False))
            with mock.patch.object(conformance_claude, "_claude", moved):
                self.assertEqual(conformance_claude._attempt_once(self.tmp, {}, dst, "movein"), (False, True))
        self.assertTrue(src.is_dir() and not dst.exists(), "put back")




class SkipReasons(unittest.TestCase):
    def test_most_first_and_a_new_type_by_name(self):
        with mock.patch.dict(os.environ, {"AGENT_HUB_LANG_UI": "en"}):
            got = conformance_claude.skip_reasons({("json", ""): 1, ("type", "api-request-route"): 2})
        self.assertEqual(got, "type api-request-route ×2, not JSON ×1")


class ResumedCost(unittest.TestCase):
    """A check's resumed run is recorded at its own cost, read from the world's records, never at its cap."""

    def test_a_fork_costs_what_it_added(self):
        sid = "11111111-2222-3333-4444-555555555555"
        with tempfile.TemporaryDirectory() as d:
            folder = pathlib.Path(d) / "projects" / "-p"
            folder.mkdir(parents=True)
            out = json.dumps({"type": "result", "subtype": "success", "total_cost_usd": 0.75, "usage": {"input_tokens": 1, "output_tokens": 2}})
            done = subprocess.CompletedProcess([], 0, out + "\n", "")

            def cost(args):
                with mock.patch.object(runtime_claude, "on_key", return_value=True), \
                        mock.patch.object(runtime_claude, "login_passed", side_effect=lambda e: contextlib.nullcontext((e, ()))), \
                        mock.patch.object(conformance_claude, "login_here", return_value="key"), \
                        mock.patch.object(conformance_claude.usage_log, "begin", return_value="r"), \
                        mock.patch.object(conformance_claude.subprocess, "run", return_value=done), \
                        mock.patch.object(conformance_claude.completion, "record_run") as record:
                    conformance_claude._counted(["claude", *args], stdin="", cwd=d, timeout=5, env={"CLAUDE_CONFIG_DIR": d})
                return record.call_args.args[4]

            fork = ["-p", "--resume", sid, "--fork-session"]
            self.assertIsNone(cost(fork), "no record to read: still unknown, so its cap is what counts")
            (folder / f"{sid}.jsonl").write_text(json.dumps({"totalCostUSD": 0.5}) + "\n")
            self.assertEqual(cost(fork), 0.25)
            self.assertEqual(cost(["-p"]), 0.75)


if __name__ == "__main__":
    unittest.main()
