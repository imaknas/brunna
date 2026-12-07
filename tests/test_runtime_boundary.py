"""Neutral files may not contain a runtime's (Claude Code's, Codex's) syntax or paths: translation happens only in
its adapter, runtime_<name>.py (docs/design/capabilities.md).

What is checked is code and strings, not the word "Claude": explanatory text may say where the translation lives, but
may not write out Claude's settings format itself.
New neutral files go into NEUTRAL; add lease-runner.py once m10251446 (contracts independent of the runtime) is done.
"""
import json
import pathlib
import re
import subprocess
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
BIN = ROOT / "bin"
NEUTRAL = ["policy.py", "seatbelt.py", "landlock.py", "landlock_mounts.py", "isolation.py", "sandboxed-run",
           "cap-runner.py", "hub-run", "appliers.py", "applier_scheduler.py", "config-check", "hub",
           # the session reader and its callers: they read every tool's sessions through sessions_<tool>.py only
           "sessions.py", "weekly-reflect.py", "check-memory-gaps.py", "test-waiting-report.py",
           # the hooks' entry point and the settings applier: each runtime's syntax is its adapter's
           # (docs/design/runtime-codex.md, Step 4 r2, S12)
           "hub-event", "render-project-settings.py",
           # the owner's skills review: each tool's skill folders are its adapter's SKILL_DIRS
           "skills_sync.py",
           # the platform's credentials and its bridge to a remote server: a job's rules are read through the adapter
           # (credential_tools), never here (docs/design/platform-credentials.md C6)
           "credentials.py", "credential_bridge.py",
           # the platform's git: what a tool's own sandbox sets for git is its adapter's declaration (sandbox_git_env)
           "git_allow.py", "git_wrapper.py", "git_broker.py"]
PATTERNS = [
    (re.compile(r"(?<![\w])\.claude\b"), "Claude's settings/credentials directory"),
    (re.compile(r"\b(Read|Edit|Write|MultiEdit|NotebookEdit|Bash|WebFetch|WebSearch|Glob|Grep)\("),
     "Claude's permission rule syntax"),
    (re.compile(r"settings\.local\.json"), "Claude's settings file"),
    (re.compile(r"\bclaude\s+-p\b|[\"']claude[\"']\s*,"), "calling claude directly"),
    (re.compile(r"--(resume|session-id|permission-prompt-tool|allowedTools|append-system-prompt)\b"), "claude's flags"),
    (re.compile(r"\bCLAUDE_[A-Z_]+"), "Claude's environment variables"),
    # its tool servers' names in rules and its flag for them (docs/design/confined-mail-tools.md, "What goes away")
    (re.compile(r"\bmcp__"), "Claude's tool server rule names"),
    (re.compile(r"--mcp-config\b"), "Claude's tool server flag"),
    # its sandbox's own variables (the ssh proxy command it sets for git: runtime_claude.sandbox_git_env)
    (re.compile(r"\bSRT_[A-Z_]+"), "Claude's sandbox runtime variables"),
]


class TestRuntimeBoundary(unittest.TestCase):
    def test_neutral_files_have_no_runtime_syntax(self):
        checked = 0
        for name in NEUTRAL:
            f = BIN / name
            if not f.exists():
                continue
            checked += 1
            for i, line in enumerate(f.read_text().splitlines(), 1):
                for pat, what in PATTERNS + CODEX_PATTERNS:
                    self.assertIsNone(pat.search(line), f"{name}:{i} contains {what}: {line.strip()}")
        self.assertGreater(checked, 0)

    def test_codex_patterns_catch_examples(self):
        for bad in ['p = home / ".codex"', "os.environ['CODEX_THREAD_ID']", 'd["turn_context"]',
                    '"[permissions.brunna]"']:
            self.assertTrue(any(p.search(bad) for p, _ in CODEX_PATTERNS), bad)
        for ok in ["runtime_codex.session_version(pid)", "a codex session"]:
            self.assertFalse(any(p.search(ok) for p, _ in CODEX_PATTERNS), ok)

    def test_patterns_catch_examples(self):
        for bad in ['deny += ["Read(~/x/**)"]', 'p = home / ".claude"', "settings.local.json",
                    'cmd = ["claude", "-p"]', '"--resume", sid', "os.environ['CLAUDE_CODE_OAUTH_TOKEN']"]:
            self.assertTrue(any(p.search(bad) for p, _ in PATTERNS), bad)
        for ok in ["runtime_claude.settings(pol)", "translated into Claude Code's settings"]:
            self.assertFalse(any(p.search(ok) for p, _ in PATTERNS), ok)



# ---------- ratchet: runtime syntax elsewhere in the platform may only go down (docs/design/llm-providers.md step 1) --
# The goal is "Claude appears only in runtime_claude.py"; there are still many, too many to clear at once, so like
# test_personal_boundary it records a baseline that may only go down.
# One more Claude-specific model name counts too (a judgment point names a tier, not haiku/sonnet/opus).
RATCHET_SCOPE = ("bin", "modules", "agent-jobs", "contracts/llm-points.yaml")
RATCHET_EXEMPT = {"bin/runtime_claude.py",   # the translation lives only here
                  "bin/runtime_codex.py",    # and Codex's here
                  "modules/claude.yaml",    # Claude Code-only upkeep (login check, update, token):
                  "modules/codex.yaml"}     # and Codex's preset
                  # someone not using Claude leaves this module off
# session sources: each is the one place that reads its tool's session files (bin/sessions.py); the neutral reader
# itself, bin/sessions.py, is in NEUTRAL above
# and the conformance adapters: each holds its tool's checks (bin/conformance.py runs them; runtime-versions.md section 2)
RATCHET_EXEMPT_GLOBS = ("bin/sessions_*.py", "bin/conformance_*.py")
# Codex's syntax too (docs/design/runtime-codex.md, Step 4 r2, S12): its folders, its environment variables, its rollout's
# turn records and its permission profiles' tables
CODEX_PATTERNS = [
    (re.compile(r"(?<![\w])\.codex\b"), "Codex's settings/credentials directory"),
    (re.compile(r"\bCODEX_[A-Z]+"), "Codex's environment variables"),
    (re.compile(r"\bturn_context\b"), "Codex's rollout turn records"),
    (re.compile(r"\[permissions\."), "Codex's permission profile tables"),
]
RATCHET = PATTERNS + CODEX_PATTERNS + [(re.compile(r"\b(haiku|sonnet|opus)\b", re.I), "Claude's model names")]
RUNTIME_BASELINE = ROOT / "tests" / "fixtures" / "runtime-baseline.json"


def ratchet_files() -> list[pathlib.Path]:
    try:
        out = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z", "--", *RATCHET_SCOPE],
                             capture_output=True, text=True, check=True).stdout
        paths = [ROOT / p for p in out.split("\0") if p]
    except (OSError, subprocess.CalledProcessError):
        paths = []
    if not paths:  # the test runner's exported copy is not a git repo
        paths = [p for d in RATCHET_SCOPE for p in ((ROOT / d).rglob("*") if (ROOT / d).is_dir() else [ROOT / d])]
    return sorted(p for p in paths if p.is_file() and "__pycache__" not in p.parts
                  and str(p.relative_to(ROOT)) not in RATCHET_EXEMPT
                  and not any(p.relative_to(ROOT).match(g) for g in RATCHET_EXEMPT_GLOBS))


# brunna migrate-names' own --resume flag is the platform's, not Claude's: in the command's two files, and on a line
# that names the command (or its --rollback beside it)
OWN_RESUME_FILES = {"bin/migrate_names.py", "bin/migrate_paths.py"}
OWN_RESUME_LINE = re.compile(r"migrate-names|--rollback")


def own_flags_out(rel: str, text: str) -> str:
    if rel in OWN_RESUME_FILES:
        return re.sub(r"--resume\b", "", text)
    return "\n".join(re.sub(r"--resume\b", "", line) if OWN_RESUME_LINE.search(line) else line
                     for line in text.splitlines())


def ratchet_counts() -> dict[str, int]:
    out = {}
    for f in ratchet_files():
        try:
            text = own_flags_out(str(f.relative_to(ROOT)), f.read_text())
        except (UnicodeDecodeError, OSError):
            continue
        if n := sum(len(p.findall(text)) for p, _ in RATCHET):
            out[str(f.relative_to(ROOT))] = n
    return out


class TestRuntimeRatchet(unittest.TestCase):
    def test_scans_something(self):
        self.assertGreater(len(ratchet_files()), 50)

    def test_session_sources_are_the_only_exempt_pattern(self):
        names = {str(p.relative_to(ROOT)) for p in ratchet_files()}
        self.assertIn("bin/sessions.py", names, "the neutral reader is scanned")
        self.assertNotIn("bin/sessions_claude.py", names)

    def test_only_migrate_names_own_flag_is_left_out(self):
        self.assertEqual(own_flags_out("bin/x.py", "run brunna migrate-names --resume\n"), "run brunna migrate-names ")
        self.assertEqual(own_flags_out("bin/x.py", "--rollback, or --resume"), "--rollback, or ")
        self.assertEqual(own_flags_out("bin/x.py", 'cmd += ["--resume", sid]'), 'cmd += ["--resume", sid]',
                         "a coding agent's --resume still counts")
        self.assertEqual(own_flags_out("bin/migrate_names.py", 'p = home / ".claude"'), 'p = home / ".claude"')

    def test_counts_only_go_down(self):
        base = json.loads(RUNTIME_BASELINE.read_text())
        worse = [f"{f}:{n} (baseline {base.get(f, 0)})" for f, n in ratchet_counts().items() if n > base.get(f, 0)]
        self.assertEqual(worse, [], "runtime-specific (Claude or Codex) syntax went up: move it into its adapter (runtime_<name>.py), "
                                    "or have the judgment point name a tier; edit "
                                    "tests/fixtures/runtime-baseline.json by hand only for a real reason")


def update() -> int:
    """The baseline only goes down (same as test_personal_boundary)."""
    now = ratchet_counts()
    base = json.loads(RUNTIME_BASELINE.read_text()) if RUNTIME_BASELINE.exists() else dict(now)
    for f in list(base):
        n = now.get(f, 0)
        if n == 0:
            del base[f]
        elif n < base[f]:
            base[f] = n
    RUNTIME_BASELINE.write_text(json.dumps(dict(sorted(base.items())), ensure_ascii=False, indent=1) + "\n")
    print(f"{len(base)} files, {sum(base.values())} occurrences in all")
    return 0


if __name__ == "__main__":
    if sys.argv[1:] == ["--update"]:
        sys.exit(update())
    unittest.main()
