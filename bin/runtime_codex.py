"""The runtime adapter (Codex): the only place the platform learns about Codex's hooks, sessions and settings format.
Design: docs/design/runtime-codex.md, Step 2 (a Codex session the owner opens is served by the platform). Standard library
only (tomllib needs Python 3.11, the platform's Python; nothing the system python3 imports loads this module).

Ports (runtime_ports infers them from the functions below):
  lifecycle    parse_event / unusable / inject / deny for Codex's hook input and output. Its hooks are user-level
               ($CODEX_HOME/hooks.json, docs/design/runtime-codex.md D1), installed only by the owner with `brunna
               user-settings --install --runtime codex`, never by the platform: install_lifecycle(ws) is a per-project
               no-op (r2 B1)
  sessions     alive / live_sessions / context_size / current_session. Every thread of the Desktop app and of the
               terminal UIs runs under one shared daemon (M7), so a session's record is keyed by Codex's session id, never by
               its process, and is live from its SessionStart until its SessionEnd or SESSION_STALE_S without a hook (a TUI
               that quits fires no SessionEnd, and the daemon lives for days; r2 B2). session_version: the rollout's
               cli_version (the daemon's)
  control      control_paths / control_root / session_folders / foreign_controls: .codex and .agents, protected in every
               sandbox whether or not Codex is installed (ALWAYS_PROTECTED; Step 4 r2, S1/S3)
  session_files session_files / session_dirs / session_notes / keeps_session_files: a sandboxed project's
               .codex/config.toml, the permission profile rendered from the policy (Step 4 layer 1); confinement() checks
               per project and per turn that it is what loads; none is confined until the git broker's fence closes B1
               (unconfined(), the owner's decision 12-01)
  distribution latest / publishes / install / version_of / pin_env / MIN_VERSION, executables: the store's copies, the
               vendor's release package checked and unpacked into a folder of its own, the native binary returned (no
               npm since 12-08)
  completion   complete / health: the platform's own runs on the store's checked copy, in a run home of their own
               (HOME_CONFIG), tool-free, checked before (prompt-input) and after (the rollout) against the pinned shape
  agent        run / describe: the judgment points that work in a copy of a memory branch (point_refusal), in a
               folder whose git config the platform owns (folder_refusal: Codex runs git as you there, B1), the shell
               under a per-run permission profile; and mailbox-conversation as a fork of a session (resume_args,
               FORK_POINTS; Step 3 r4): `exec fork` in a run home holding a copy of the parent's rollout, bound to the
               folder Codex recorded for it (session_origin), only in a project that isn't sandboxed, with no shell
  confine / rule_check / tool_servers / run_server   platform_settings (a settings: platform run's whole profile, from
               the policy), rules_problems, ambient_servers (none: sealed) and server_args (the platform's mail tools,
               each approved): only a fork uses them. Not the session gate: a sandboxed project's sessions are refused by
               confinement(), which asks unconfined() first
  auth         auth_env / clean_env / credentials / is_login_error / billing, login_window, login_check: the user's
               login file, linked into each run's home (M9); never `codex login` or `logout` with a run's home
Absent (Unsupported; doctor's feature table names each, with unsupported(port)'s reason): instructions (the rules arrive by
the SessionStart injection, so nothing writes the tracked AGENTS.md), stream.
  wake         can_wake / wake_gap / wake: asked of the user's daemon over its control socket (thread/read, thread/queue/add,
               thread/queue/delete; Step 3 r4): a session of a project that isn't sandboxed, from 0.172, whose thread the
               daemon has loaded; a message queued on a thread that unloaded meanwhile is taken back
  session_status / session_summary: from the session's rollout (M4): a turn runs from event_msg/task_started to
               task_complete (its last_agent_message the summary) or turn_aborted.

What hub-event and hubbus read from here besides the ports (each declared, never a runtime's name in their code):
  EVENTS_MAPPED            the platform events its hooks deliver (no open_session_attempt: no such tool)
  TELLS_ON                 where a letter shown by a hook is measured to reach the model: SessionStart (M2 on 0.165),
                           UserPromptSubmit and PostToolUse (12-01 on 0.172, the owner's login; conformance_codex's
                           hook-context-turns checks it on every version). SessionEnd records presence and tells nothing
  LETTERS_AS_NOTICE        its injected context is developer-role (it outranks the user): letters are a notice with ids
                           and the `brunna inbox` pointer, never a letter's body
  RULES_AT_START           the platform's rules arrive as SessionStart context (rules_note(doc) adds what is Codex's
                           own, and for a project whose git goes through the platform how its git and uv run)
  PLATFORM_RUNS_FIRE_HOOKS a platform run can't skip the user's hooks (M5 on 0.165): hub-event does nothing under
                           HUB_LLM_POINT
  SESSION_STALE_S          the records are shared-process ones (runtime_ports.record_session stale_s)
  END_BUDGET_S             Codex kills a SessionEnd hook after at most 3 s: a slow handler there (memory sync) is detached

Measured on codex-cli 0.169.0 with scratch CODEX_HOMEs and no login (docs/design/runtime-codex.md, "Measured 11-14"):
SessionStart (source "startup"), UserPromptSubmit and SessionEnd (reason "other") fire under `codex exec` around the failed
model call; the hook's parent is the native codex process, its environment the caller's (CODEX_HOME, HUB_LLM_POINT, a
Claude session's own id variable), with no CODEX_THREAD_ID; the trust key and hash below made the hooks fire, none or a
wrong hash skipped them silently, and a key naming a linked CODEX_HOME by its link didn't count.
"""
from __future__ import annotations

import datetime
import errno
import hashlib
import json
import os
import pathlib
import re
import stat
import threading

import i18n

_ = i18n.domain(__file__)
NAME = "codex"   # this runtime's name in runtime_ports.RUNTIMES: the hooks say whose they are
# a judgment point's model_group → model (runtime_ports.models, through models() below). What an account is served depends
# on its plan: measured 11-14 (0.169), a ChatGPT account with no subscription lists only gpt-6-luna, gpt-5.6-terra and
# gpt-5.6-luna, and the server refuses the others ("not supported when using Codex with a ChatGPT account"); measured 12-28,
# a Plus one lists the newer ones and hides terra. So a group takes the first of PREFERRED the account's catalog lists, and
# MODELS, what every plan has served, when none is or there is no catalog. agent-models checks each against the account.
# Each is code_mode_only, so its tools are seen before a run; sub-agents go with the run home's `[agents] enabled = false`
MODELS = {"fast": "gpt-6-luna", "standard": "gpt-5.6-terra", "strong": "gpt-5.6-terra"}
PREFERRED = {"fast": ("gpt-6-luna",), "standard": ("gpt-6.2-sol", "gpt-6.1-sol"), "strong": ("gpt-6.3-astra", "gpt-6.2-astra")}
# a model a version doesn't know yet (not in its bundled catalog) runs with its tools unseen, so it is refused: the first
# version measured to know it (12-28: 0.172 doesn't, 0.180 does)
MODEL_FROM = {"gpt-6.3-astra": "0.180.0"}
MODELS_CACHE = "models_cache.json"   # in the user's Codex home: the account's catalog as Codex last fetched it
MODELS_CACHE_MAX = 16 << 20
MODELS_CACHE_DAYS = 30   # nothing of the platform's refreshes it: past this a plan may have ended, and the floor is taken
# how long its client waits on an MCP tool call (docs/design/service-ecosystem.md M2, measured in 0.172.0): its
# tool_timeout_sec default. Read only to bound brunna mcp's TASK_AFTER_S (step 13b)
MCP_CALL_TIMEOUT_S = 300
# what its agent takes as rules from a folder it works in (one per directory, git root down to the cwd; the override
# replaces the other): never on a memory branch (runtime_ports.rules_file_names, bin/memory_paths.py)
RULES_FILE_NAMES = ("AGENTS.md", "AGENTS.override.md")

EVENTS_MAPPED = ("session_start", "prompt", "tool_used", "pre_compact", "session_end")
TELLS_ON = ("session_start", "prompt", "tool_used")
LETTERS_AS_NOTICE = True
RULES_AT_START = True
PLATFORM_RUNS_FIRE_HOOKS = True
SESSION_STALE_S = 2 * 3600
END_BUDGET_S = 3
USER_LEVEL_HOOKS = True

# (Codex hook event, its key in hooks.state, matcher, platform event); matcher None = every occurrence. Stop isn't mapped:
# it fires at the end of every turn (r2)
HOOK_TABLE = (
    ("SessionStart", "session_start", None, "session_start"),
    ("UserPromptSubmit", "user_prompt_submit", None, "prompt"),
    ("PostToolUse", "post_tool_use", "Bash", "tool_used"),   # exec_command and the shell tools: tool_name "Bash"
    ("PreCompact", "pre_compact", None, "pre_compact"),
    ("SessionEnd", "session_end", None, "session_end"),
)
_HOOK_NAME = {ev: name for name, _key, _m, ev in HOOK_TABLE}
# Codex's defaults the trust hash normalizes in (0.169 discovery.rs normalize_command_hook): SessionEnd 1 s (at most 3),
# every other event 600 s; additionalContext over 2,500 tokens is cut to a preview and the rest spilled to a temp file
# unless the handler sets additionalContextLimit (0: never), which the rules need (about 16 KB)
DEFAULT_TIMEOUT_S, END_TIMEOUT_S, MAX_END_TIMEOUT_S = 600, 1, 3
DEFAULT_CONTEXT_LIMIT = 2500
CONTEXT_EVENTS = ("SessionStart", "UserPromptSubmit", "PostToolUse")
# a platform-managed handler, wherever the hub was when it was written: it runs hub-event for this runtime
MANAGED = re.compile(r"/bin/hub-event['\"]?\s+--runtime\s+" + NAME + r"\s")


def codex_home() -> pathlib.Path:
    """The user's Codex folder: $CODEX_HOME, else ~/.codex (Codex's own rule)."""
    return pathlib.Path(os.environ.get("CODEX_HOME") or pathlib.Path.home() / ".codex").expanduser()


def _mcp_record(name, s: dict, scope: str, folder: str | None, profile: str | None = None) -> dict:
    words = [str(s.get("command") or ""), *[str(a) for a in s.get("args") or [] if isinstance(a, (str, int))]]
    args = s.get("args") or []
    r = {"name": str(name), "scope": scope, "folder": folder, "words": [w for w in words if w],
         "cwd": str(s.get("cwd") or "") or None,
         "env_values": [str(v) for v in (s.get("env") or {}).values() if isinstance(v, str)],
         "env": bool(s.get("env")),
         # words that are exactly its command and arguments (nothing in them left out or turned to text)
         "plain": isinstance(s.get("command"), str) and isinstance(args, list) and all(isinstance(a, str) for a in args),
         "other_keys": sorted(str(k) for k in s if k not in {"command", "args", "cwd", "env"})}
    if profile is not None:
        r["profile"] = profile
    return r


def _mcp_servers(servers, scope: str, folder: str | None, profile: str | None = None) -> list[dict]:
    return [_mcp_record(n, x, scope, folder, profile) for n, x in servers.items() if isinstance(x, dict)] \
        if isinstance(servers, dict) else []


def _toml_file(f: pathlib.Path) -> dict:
    """A config.toml: missing = empty; present but unreadable or not TOML → ValueError naming it."""
    import tomllib
    try:
        return tomllib.loads(f.read_text())
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        raise ValueError(f"cannot read {f}: {e}") from None


def mcp_registrations(folders=()) -> list[dict]:
    """runtime_ports.mcp_registrations: the user's config.toml [mcp_servers.<name>] (command, args, cwd, env), all of
    them user scope. Read only; ValueError when the file can't be read."""
    return _mcp_servers(_toml_file(codex_home() / "config.toml").get("mcp_servers"), "user", None)


def mcp_registrations_everywhere(folders=()) -> tuple[list[dict], list[dict]]:
    """runtime_ports.mcp_registrations_everywhere (the migration's reader): every MCP server a Codex session may load,
    and each file that couldn't be read ({file, why, scope}). The user's config.toml [mcp_servers.<name>] (scope user),
    its profiles' (scope profile, the profile's name in profile, folder None), and the .codex/config.toml of each folder
    the user's config trusts and of each of folders (scope project, folder: that folder). Read only."""
    out: list[dict] = []
    bad: list[dict] = []
    user = codex_home() / "config.toml"
    try:
        d = _toml_file(user)
    except ValueError as e:
        return out, [{"file": str(user), "why": str(e), "scope": "user"}]
    out += _mcp_servers(d.get("mcp_servers"), "user", None)
    for n, x in (d.get("profiles") or {}).items() if isinstance(d.get("profiles"), dict) else []:
        if isinstance(x, dict):
            out += _mcp_servers(x.get("mcp_servers"), "profile", None, str(n))
    projects = d.get("projects") if isinstance(d.get("projects"), dict) else {}
    trusted = [os.path.expanduser(str(k)) for k, e in projects.items()
               if isinstance(e, dict) and e.get("trust_level") == "trusted"]
    for folder in dict.fromkeys([*trusted, *map(str, folders)]):
        f = pathlib.Path(folder) / TOOL_FOLDER / "config.toml"
        if f.resolve() == user.resolve():
            continue   # ~ itself: the user's own config, read above
        try:
            out += _mcp_servers(_toml_file(f).get("mcp_servers"), "project", folder)
        except ValueError as e:
            bad.append({"file": str(f), "why": str(e), "scope": "project"})
    return out, bad


def credential_paths() -> dict:
    """Its whole home: the login (auth.json), and every project's conversations (runtime_ports.credential_paths, asked
    whether or not Codex is installed: ALWAYS_PROTECTED). The default ~/.codex always, and a $CODEX_HOME elsewhere where
    the process computing the policy has it. And the platform's own Codex folder in the store, whole: its run homes hold
    each run's rollout (a project's notes as the prompt, and the answer), last message and logs, and the login link
    (runtime-codex.md, Step 1 section 2; a review found them readable from a sandbox, B1)."""
    dirs = [str(pathlib.Path.home() / ".codex"), str(codex_home())]
    try:
        dirs.append(str(_store()))
    except Exception:   # noqa: BLE001 (no store to name: nothing of the platform's runs to deny)
        pass
    return {"dirs": list(dict.fromkeys(dirs)), "files": []}


def credential_override(env) -> tuple[str, list[str], list[str]] | None:
    """(variable, dirs, files) when env moves Codex's home away from ~/.codex: the platform's jobs (the scheduler's
    environment has no CODEX_HOME) then deny ~/.codex and not that folder, unless {settings} credentials.dirs names it
    (doctor says so)."""
    v = env.get("CODEX_HOME")
    if not v:
        return None
    home = os.path.realpath(os.path.expanduser(v))
    if home == os.path.realpath(pathlib.Path.home() / ".codex"):
        return None
    return "CODEX_HOME", [home], []


def unsupported(port: str) -> str | None:
    """Why it lacks a port (doctor's feature table)."""
    why = {
        "instructions": _("Codex reads no untracked rules file, so the platform's rules arrive by its session-start hook "
                          "instead"),
        "stream": _("leases stay on Claude Code"),
        "session_write": _("its sessions' profile doesn't give them the push request folder yet, so they can't ask the "
                           "platform to push: push requests are not supported for Codex sessions"),
    }
    return why.get(port)


def note(port: str) -> str | None:
    """What to know about a port it has (doctor, after "available")."""
    if port == "lifecycle":
        return _("Codex sessions get letters at their start only, as a notice to read them with brunna inbox; their hooks "
                 "are installed for your user with brunna user-settings --install --runtime codex")
    if port == "wake":
        return _("a session is woken while Codex's daemon has its thread loaded, which it keeps for about a minute after "
                 "its last window closes: a letter in that minute runs a turn nobody watches (Codex doesn't say whether a "
                 "window is attached); from Codex 0.172, never in a sandboxed project")
    return None


def rules_note(doc: dict | None = None) -> str:
    """What a Codex session gets after the platform's rules: its sandbox and the mailbox; and for a project whose git
    goes through the platform (doc: its registry entry), how its git and uv run (docs/design/git-broker.md, "Step 4,
    Codex": a shell's startup files can put the real git and uv first again, which then fail closed)."""
    text = _("In Codex: if a `brunna` command (send, inbox, done, ack) fails because this session's sandbox can't write "
             "the mailbox, use the same tools of the brunna MCP server instead; if this session has no such server, tell "
             "the user (brunna mcp config prints what to register). Letters are shown to a Codex session only when it "
             "starts: when you wait for a reply, or before you finish a task, run `brunna inbox` yourself.")
    import policy
    if not policy.git_platform(doc):
        return text
    return text + "\n\n" + _(
        "This project's git goes through the platform: `git status`, `diff`, `log` and the other reads run here, and "
        "writes (commit, branch, merge…) go to the platform's git broker. If a git write fails with \"Operation not "
        "permitted\", the shell found the real git first: run it as `brunna git …`. uv runs in the platform's runner: "
        "if `uv` fails, run `brunna cap-run --cap uv -- uv …`. Git in a repo nested in the project (a submodule's "
        "checkout, a worktree under it) can't run in a Codex session, and a file named HEAD outside the top .git can't "
        "be read or written: do that from a Claude Code session or ask the user.")


# ---------- control (runtime_ports' control port; docs/design/runtime-codex.md, Step 4 r2, S1/S3) ----------
# What Codex loads settings, hooks, tools and instructions from inside a project folder, measured 11-14: a trusted folder's
# .codex/ (config.toml: the permission profile, the approval policy, MCP servers, inline hooks, `features.hooks = false`,
# which switches off the platform's user-level hooks too; hooks.json; execpolicy rules/), at any depth (a nested
# .codex/config.toml loads for a session started below it), and .agents/skills (loaded as skills). Every sandbox the
# platform renders keeps a sandboxed project's own processes off both, whether or not Codex is installed: a planted one
# would run in the owner's later Codex session (ALWAYS_PROTECTED, runtime_ports.protected_runtimes).
CONTROL = ((".codex", True), (".agents", True))
TOOL_FOLDER = ".codex"
ALWAYS_PROTECTED = True
# Where it loads a project's skills from (the repo scope, measured 11-14 above; docs/design/skills-sync.md)
SKILLS_FOLDER = ".agents"
SKILL_DIRS = (f"{SKILLS_FOLDER}/skills",)


def control_paths() -> list[tuple[str, bool]]:
    return list(CONTROL)


def user_control_paths() -> list[tuple[pathlib.Path, bool]]:
    """What Codex loads for every session of the user's from the home folder, outside its own home (which every sandbox
    denies whole as a credential): ~/.agents (its skills; runtime_ports.user_controls; Step 4 r2, review S1)."""
    return [(pathlib.Path.home() / ".agents", True)]


def user_settings_files() -> list[pathlib.Path]:
    """runtime_ports.settings_files: its config.toml (per-folder trust, hook trust) and hooks.json."""
    hooks, cfg = _files()
    return [cfg, hooks]


def control_root() -> tuple[str, tuple[str, ...]]:
    """(the tool's folder in a project, the entries in it that stay writable): none (nothing of the project's makes or
    changes anything under .codex)."""
    return TOOL_FOLDER, ()


def control_folders() -> list[str]:
    """runtime_ports' control port (optional): its skills folder is a folder; made empty where it isn't there, so a
    sandboxed project's services can't make one first (landlock_mounts)."""
    return [SKILLS_FOLDER]


def session_folders(workspace) -> list[pathlib.Path]:
    """Where its sessions start: the folder itself (where Codex makes its own worktrees isn't measured; a nested .codex is
    covered by the control names at any depth)."""
    return [pathlib.Path(workspace)]


FOREIGN_SKIP = (".git", "node_modules", ".venv", "venv", "__pycache__")   # not walked into when looking for planted ones
FOREIGN_WALK_MAX = 50000   # folders looked through at most


def foreign_controls(workspace, owned=None, written=None) -> list[str]:
    """What in the folder its sessions would load that the platform didn't put there: every .codex and .agents folder at
    any depth (a nested one loads for a session started below it), in every spelling the volume opens as it, the top
    .codex's entries named one by one. The top .agents is looked into: a skill `brunna skills sync` installed and still
    exactly as installed (owned) is the platform's, anything else in it is named. Walked without following links (a
    link of the name is said as one), past FOREIGN_SKIP; planted before the protection came, or by hand
    (render-project-settings reports them as drift; Step 4 r2, review S5). written: {path relative to the folder: sha256}
    of the session files the platform rendered there (render-project-settings' record): such a file, still exactly as
    written, is the platform's (S11: one with no record, or changed, is foreign)."""
    ws = pathlib.Path(workspace)
    written = dict(written or {})
    names = {f for n, _t in CONTROL for f in _folds(n)}
    out, seen = [], 0
    for top, dirs, files in os.walk(ws):
        seen += 1
        if seen > FOREIGN_WALK_MAX:
            out.append(_("{folder} has too many folders to look through for planted ones", folder=str(ws)))
            break
        here = pathlib.Path(top)
        for n in sorted(set(dirs + files) & names):
            rel = str((here / n).relative_to(ws))
            if (here / n).is_symlink():
                out.append(_("{file} is a link", file=rel))
            elif rel == TOOL_FOLDER:
                try:
                    out += [_("{file} would be loaded by its Codex sessions", file=f"{rel}/{e}")
                            for e in sorted(os.listdir(here / n)) if not _as_written(ws, f"{rel}/{e}", written)]
                except OSError as e:
                    out.append(_("{file} can't be listed ({why})", file=rel, why=e))
            elif rel == SKILLS_FOLDER and owned:
                out += _skills_folder(ws, owned)
            elif rel == SKILLS_FOLDER and _empty_folder(here / n):
                pass   # nothing in it to load: the platform makes it empty (control_folders)
            else:
                out.append(_("{file} would be loaded by its Codex sessions", file=rel))
        dirs[:] = [d for d in dirs if d not in names and d not in FOREIGN_SKIP]
    return out


def _empty_folder(p: pathlib.Path) -> bool:
    """A real folder (not a link) with nothing in it."""
    try:
        return not p.is_symlink() and p.is_dir() and not any(p.iterdir())
    except OSError:
        return False


def _as_written(ws: pathlib.Path, rel: str, written: dict) -> bool:
    """rel is a plain file holding exactly what the platform recorded writing there."""
    if rel not in written:
        return False
    import nofollow
    try:
        got = nofollow.read(ws, rel, single=True)
    except (OSError, ValueError):
        return False
    return got is not None and hashlib.sha256(got).hexdigest() == written[rel]


def _skills_folder(ws: pathlib.Path, owned) -> list[str]:
    """The top .agents, entry by entry: only the skills sync installed (owned) in its skills folder are the platform's;
    every other entry, and a skills folder that is a link or can't be listed, is said."""
    out, top = [], ws / SKILLS_FOLDER
    try:
        entries = sorted(os.listdir(top))
    except OSError as e:
        return [_("{file} can't be listed ({why})", file=SKILLS_FOLDER, why=e)]
    skills = pathlib.PurePosixPath(SKILL_DIRS[0]).name
    for e in entries:
        rel = f"{SKILLS_FOLDER}/{e}"
        if e != skills or (top / e).is_symlink() or not (top / e).is_dir():
            out.append(_("{file} is a link", file=rel) if (top / e).is_symlink() else
                       _("{file} would be loaded by its Codex sessions", file=rel))
            continue
        try:
            names = sorted(os.listdir(top / e))
        except OSError as err:
            out.append(_("{file} can't be listed ({why})", file=rel, why=err))
            continue
        out += [_("{file} would be loaded by its Codex sessions", file=f"{rel}/{x}") for x in names
                if not owned(f"{rel}/{x}")]
    return out


def _folds(name: str) -> list[str]:
    """name and every spelling the volume opens as it (the long s, U+017F, folds to s; as runtime_claude._folds)."""
    out = [""]
    for ch in name:
        out = [x + c for x in out for c in ((ch, "ſ") if ch in "sS" else (ch,))]
    return out


def profile_control_entries(workspace) -> dict[str, str]:
    """The permission-profile entries that keep a session's tools off every control path at any depth (measured 11-14:
    a `read` entry can't be a glob, and `deny` globs on <ws>/**/<name> and <ws>/**/<name>/** refused making one by mkdir,
    cp, mv and a symlink, the top one included). What conformance_codex's control-globs check holds per version, and
    what the renderer of Step 4 r2 steps 3-5 writes."""
    ws = os.path.realpath(workspace)
    return {f"{ws}/**/{n}{tail}": "deny" for n, _tree in CONTROL for tail in ("", "/**")}


# ---------- session files (runtime_ports' session_files port; runtime-codex.md, Step 4 layer 1, r2 steps 3-5) ----------
# What render-project-settings writes into a sandboxed project's session folder for its Codex sessions: the trusted
# folder's .codex/config.toml, a permission profile rendered from the neutral policy. Codex loads it only where the folder
# is trusted in the user's config (D5: the owner's act); the platform never writes that. Measured on 0.172.0
# (runtime-codex.md, "Measured 12-01"): the project file's default_permissions, approval policy, web search, features and
# shell environment load for a session; features.network_proxy turns the profile's domains into an allowlist (without
# it the domains table is ignored and the network is whole); a tool shell can't reach the shared daemon's socket with the
# network on either way. Hardening only: Codex runs git as you in the folder (B1), so its sessions aren't confined until
# the git broker's fence is in effect (the owner, 12-01; unconfined()).
SESSION_PROFILE = "brunna"
SESSION_CONFIG = f"{TOOL_FOLDER}/config.toml"
# runtime_ports.rendered_tool_files: a sandboxed project's session config is the platform's whole (SESSION_HEAD); an
# unsandboxed project's .codex/config.toml is its own
RENDERED_TOOL_FILES_SANDBOXED = (SESSION_CONFIG,)
SESSION_HEAD = ("# Written by the platform (brunna) for this sandboxed project's Codex sessions; a change is written back,\n"
                "# and a file here the platform didn't write keeps it from writing any (render-project-settings).\n")
# Codex's domain grammar (0.172: "unsupported domain pattern syntax" otherwise): an exact name, or *. before one
DOMAIN = re.compile(r"^(?:\*\.)?(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]$")
SPECIAL_READ = (":tmpdir", ":slash_tmp")   # `:workspace` leaves both writable: a channel between projects (measured 11-14)


def _abs(p) -> str:
    return os.path.realpath(os.path.expanduser(str(p)))


def agent_home() -> list[str]:
    """Codex's own home for the user, denied whole to every other agent's sessions (runtime_ports.agent_homes; S10)."""
    return list(dict.fromkeys([str(pathlib.Path.home() / ".codex"), str(codex_home())]))


def session_domains(pol: dict) -> tuple[list[str], list[str]]:
    """(the policy's domains Codex's proxy can name, those it can't): left out, and said by the renderer."""
    ok, bad = [], []
    for d in pol.get("network") or []:
        name = str(d).strip().lower()
        (ok if DOMAIN.match(name) else bad).append(name if DOMAIN.match(name) else str(d))
    return list(dict.fromkeys(ok)), bad


def _gitfile(folder: str, ws: str) -> tuple[str, str] | None:
    """(its git dir, the common dir) of a linked worktree of the workspace's own repo, from the folder's .git file, read
    without following a link; None when it isn't one. Only a git dir under <ws>/.git/worktrees/ whose commondir is
    <ws>/.git counts: a gitfile the project wrote can point anywhere, and what it names is made writable."""
    import nofollow
    try:
        raw = (nofollow.read(folder, ".git", cap=4096) or b"").decode()
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    m = re.match(r"^gitdir: (.+?)\s*$", raw)
    if not m:
        return None
    common = os.path.join(ws, ".git")
    gd = os.path.realpath(os.path.join(folder, m.group(1)))
    if os.path.dirname(gd) != os.path.join(os.path.realpath(common), "worktrees"):
        return None
    try:
        rel = (nofollow.read(gd, "commondir", cap=4096) or b"").decode().strip()
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    if os.path.realpath(os.path.join(gd, rel)) != os.path.realpath(common):
        return None
    return gd, os.path.realpath(common)


# What git reads in a git dir as code, config or a pointer to another one: read-only inside the writable git dir, made
# or not (a review found .git/commondir pointing git at a writable config; the same names seatbelt.GIT_WRITER_DENIED
# pins for the git broker, where Codex can name them: exact paths, no globs for read)
GIT_READ_ONLY = ("config", "commondir", "gitdir", "shallow", "hooks", "modules", "remotes", "branches", "info",
                 "objects/info/alternates", "objects/info/http-alternates")


def _git_entries(folder: str, ws: str) -> dict[str, str]:
    """The folder's git dir writable (its outbox, the commits; naming only config and hooks `read` made the whole .git
    read-only, measured 11-14), with what git reads as code read-only inside it: config, hooks, info. A linked worktree
    (S4): its own git dir and the common dir, the common config, hooks and info and its config.worktree read-only, its .git
    file too. ValueError for a folder with neither (nothing rendered there)."""
    import nofollow
    st = nofollow.lstat(folder, ".git")
    import stat as _stat
    if st is not None and _stat.S_ISDIR(st.st_mode):
        gd = os.path.join(folder, ".git")
        return {gd: "write", **{os.path.join(gd, n): "read" for n in GIT_READ_ONLY}}
    wt = _gitfile(folder, ws) if st is not None and _stat.S_ISREG(st.st_mode) else None
    if not wt:
        raise ValueError(_("{folder} is neither the project's repo nor a worktree of it", folder=folder))
    gd, common = wt
    return {gd: "write", common: "write", os.path.join(folder, ".git"): "read",
            os.path.join(gd, "config.worktree"): "read",
            **{os.path.join(common, n): "read" for n in GIT_READ_ONLY}}


def _fenced_git_entries(folder: str, ws: str) -> dict[str, str]:
    """A switched-on project's session's git dir: read, never write (docs/design/git-broker.md, "Step 4, Codex"; its
    writes go to the platform's git broker). The folder's .git an exact read; a linked worktree's gitfile, its git dir
    and the common dir read too. ValueError for a folder with neither, as _git_entries."""
    import stat as _stat

    import nofollow
    st = nofollow.lstat(folder, ".git")
    if st is not None and _stat.S_ISDIR(st.st_mode):
        return {os.path.join(folder, ".git"): "read"}
    wt = _gitfile(folder, ws) if st is not None and _stat.S_ISREG(st.st_mode) else None
    if not wt:
        raise ValueError(_("{folder} is neither the project's repo nor a worktree of it", folder=folder))
    gd, common = wt
    return {os.path.join(folder, ".git"): "read", gd: "read", common: "read"}


# ---------- the git fence in a session's profile (docs/design/git-broker.md, "Step 4, Codex", M13 and M21) ----------
# A Codex `deny` is no access at all, reads included, and an exact `read` loses to a `deny` glob on the same path; `read`
# can't be a glob. So the top .git of a root whose repo the platform's broker made stays readable only through the
# "readable form": its .git an exact read, nested git-dir names denied by globs whose first component is a folder, and
# HEAD denied through a trie on the first component that skips exactly .git (M13's table; M21: a negated class holding
# `/` or `.` beside another character doesn't exclude the `.`, so each class names one letter, in both cases). Every
# other root gets the whole deny. `*` and `?` don't cross `/` (M13).
FENCE_CASE_PC = 11   # _PC_CASE_SENSITIVE on macOS: the platform's Python names no constant for it (12-04: 0 on the
                     # system volume, 1 on a case-sensitive APFS image)
_GLOB_CHARS = "*?[]{}!"


def _cls(ch: str) -> str:
    """One character as Codex's globs match it on a case-insensitive volume: a letter in both cases (s also as the long
    s, as _folds), a glob character inside a class, anything else as itself."""
    if ch.isascii() and ch.isalpha():
        return "[" + ch.lower() + ch.upper() + ("ſ" if ch in "sS" else "") + "]"
    return f"[{ch}]" if ch in _GLOB_CHARS else ch


def _spell(name: str) -> str:
    return "".join(_cls(c) for c in name)


def _skip(ch: str, sensitive: bool) -> str:
    """A character the HEAD trie skips over: only as named on a case-sensitive volume (another case is another name
    there, and its HEAD is denied), in both cases otherwise."""
    return ch if sensitive and ch not in _GLOB_CHARS else _cls(ch)


def _not(ch: str, sensitive: bool) -> str:
    """A negated class naming one character, a letter in both cases on a case-insensitive volume: never with `/` or a
    second non-letter in it (M21)."""
    if ch.isascii() and ch.isalpha() and not sensitive:
        return "[!" + ch.lower() + ch.upper() + "]"
    return f"[!{ch}]"


def _head_trie(root: str, name: str, heads: list[str], sensitive: bool) -> list[str]:
    """Globs denying every HEAD below root's first-level entries but the one named name (the readable .git): a first
    component that differs from name at some character, is longer than it, or is a proper prefix of it."""
    firsts = []
    for i, ch in enumerate(name):
        firsts.append("".join(_skip(c, sensitive) for c in name[:i]) + _not(ch, sensitive) + "*")
    firsts.append("".join(_skip(c, sensitive) for c in name) + "?*")
    # no folder is named . or .. (and Codex would read <root>/./** as the root itself)
    firsts += ["".join(_skip(c, sensitive) for c in name[:i]) for i in range(1, len(name)) if name[:i] not in (".", "..")]
    return [f"{root}/{first}/**/{h}" for first in firsts for h in heads]


def readable_fence(root: str, fence: dict, sensitive: bool) -> dict[str, str]:
    """The fence for a root whose top .git the session reads (a repo the platform's broker made): that .git an exact
    read, every git-dir name below a folder denied, HEAD at the top and through the trie denied."""
    names, heads = fence.get("names") or [], [_spell(h) for h in fence.get("files") or []]
    out = {f"{root}/{n}": "read" for n in names}
    for n in names:
        out[f"{root}/*/**/{_spell(n)}"] = "deny"
        out[f"{root}/*/**/{_spell(n)}/**"] = "deny"
    for h in heads:
        out[f"{root}/{h}"] = "deny"
    for n in names:
        out.update({g: "deny" for g in _head_trie(root, n, heads, sensitive)})
    return out


def whole_fence(root: str, fence: dict) -> dict[str, str]:
    """The fence for any other root: every git-dir name and every HEAD at any depth denied, the top included."""
    out = {}
    for n in fence.get("names") or []:
        out[f"{root}/**/{_spell(n)}"] = "deny"
        out[f"{root}/**/{_spell(n)}/**"] = "deny"
    for h in fence.get("files") or []:
        out[f"{root}/**/{_spell(h)}"] = "deny"
    return out


def _covered(pol: dict, root: str, ws: str) -> bool:
    """Whether root's top .git is one the platform's git broker made (git_broker.covered_git_dirs: the device and inode
    of each recorded .git still in place), found by lstat with no link followed: the folder's own .git recorded, or a
    linked worktree of the workspace (_gitfile) whose common dir is. A .git that is a link, or a root with no record,
    isn't: it gets the whole deny."""
    import stat as _stat

    import git_broker
    import nofollow
    recorded = git_broker.covered_git_dirs((pol.get("git_broker") or {}).get("dir"))
    if not recorded:
        return False
    try:
        st = nofollow.lstat(root, ".git")
    except OSError:
        return False
    if st is None:
        return False
    if _stat.S_ISDIR(st.st_mode):
        return (st.st_dev, st.st_ino) in recorded
    if _stat.S_ISREG(st.st_mode) and (wt := _gitfile(root, ws)):
        try:
            c = os.lstat(wt[1])
        except OSError:
            return False
        return _stat.S_ISDIR(c.st_mode) and (c.st_dev, c.st_ino) in recorded
    return False


def _existing(path: str) -> str | None:
    """path, or its nearest folder above that exists."""
    p = pathlib.Path(path)
    return next((str(q) for q in (p, *p.parents) if os.path.lexists(q)), None)


def _probe_case(folder: str) -> bool | None:
    """Whether the volume holding folder tells names apart by case: a scratch name made there in lower case, looked up
    in upper case and compared by device and inode, then removed; no link followed. None when it can't be told."""
    try:
        d = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        return None
    name = f"case-probe-{os.urandom(4).hex()}"
    try:
        os.close(os.open(name, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600, dir_fd=d))
        try:
            mine = os.stat(name, dir_fd=d, follow_symlinks=False)
            try:
                other = os.stat(name.upper(), dir_fd=d, follow_symlinks=False)
            except FileNotFoundError:
                return True
            return (other.st_dev, other.st_ino) != (mine.st_dev, mine.st_ino)
        finally:
            os.unlink(name, dir_fd=d)
    except OSError:
        return None
    finally:
        os.close(d)


def case_sensitive(root: str, platform_dir: str | None) -> bool:
    """Whether root's volume tells names apart by case: pathconf's _PC_CASE_SENSITIVE (macOS) of root, or of its nearest
    folder that exists; where that doesn't answer, the probe in the project's platform folder (_probe_case) when root
    shares its volume. Raises runtime_ports.Unsupported where neither answers: the fence's spelling depends on it."""
    import sys as _sys

    import runtime_ports
    here = _existing(root)
    if here and _sys.platform == "darwin":
        try:
            got = os.pathconf(here, FENCE_CASE_PC)
        except (OSError, ValueError):
            got = None
        if got in (0, 1):
            return bool(got)
    if here and platform_dir and os.path.isdir(platform_dir) and not os.path.islink(platform_dir):
        try:
            same = os.stat(here).st_dev == os.stat(platform_dir).st_dev
        except OSError:
            same = False
        if same and (got := _probe_case(platform_dir)) is not None:
            return got
    raise runtime_ports.Unsupported(_("whether {root}'s volume tells names apart by case can't be told, and the git "
                                      "fence's spelling depends on it", root=root))


def _inside(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip("/") + "/")


def _git_dir_writes(pol: dict, folder: str, gits: dict[str, str]) -> list[str]:
    """The policy's write places inside a git dir a switched-on project's session only reads."""
    dirs = [g for g, a in gits.items() if a == "read"]
    return [w for w in dict.fromkeys(_abs(p) for p in pol.get("write") or []) if any(_inside(w, g) for g in dirs)]


def fence_plan(pol: dict, folder) -> tuple[dict[str, str], list[str]]:
    """A switched-on project's git fence in a session's profile (policy git_fence; docs/design/git-broker.md, "Step 4,
    Codex"), and why git fails closed in such a session where it does: ({entry: access}, reasons). For each place the
    session writes, the folder and each of the policy's write places outside it (one inside it is covered by its
    entries; a linked worktree's session covers a place in the workspace as a root of its own):
    - the readable form only for the session folder itself, when the broker made its repo (_covered) and its volume's
      case can be told (the readable form under another root wasn't measured: a covered second root gets the whole
      deny too);
    - the whole deny everywhere else. Where it reaches the top .git (a write place that holds the workspace or the
      folder, a volume whose case can't be told), git's reads there fail too: closed, and said.
    ({}, []) for a project that isn't switched on. Raises runtime_ports.Unsupported, and nothing is rendered for the
    project, only on a system whose Codex sandbox isn't measured."""
    import sys as _sys

    import runtime_ports
    fence = pol.get("git_fence")
    if not fence:
        return {}, []
    if _sys.platform != "darwin":
        raise runtime_ports.Unsupported(_("Codex's sandbox isn't measured on this system, so a project whose git goes "
                                          "through the platform gets no Codex profile here"))
    ws, f = _abs(pol["workspace"]), _abs(folder)
    writes = list(dict.fromkeys(_abs(p) for p in pol.get("write") or []))
    notes = [_("{place} may be written and holds the project's folder: its fence denies the project's .git too, so git "
               "fails in these sessions", place=w)
             for w in writes if (w != ws and _inside(ws, w)) or (w != f and _inside(f, w))]
    own = _abs(fence["platform_dir"]) if fence.get("platform_dir") else None
    out: dict[str, str] = {}
    readable = False
    if _covered(pol, f, ws):
        try:
            out.update(readable_fence(f, fence, case_sensitive(f, own)))
            readable = True
        except runtime_ports.Unsupported as e:
            notes.append(_("{why}: the whole deny is rendered, so git fails in these sessions", why=e))
    if not readable:
        out.update(whole_fence(f, fence))
    for root in (w for w in writes if not _inside(w, f)):
        out.update(whole_fence(root, fence))
    return out, notes


def fence_entries(pol: dict, folder) -> dict[str, str]:
    """fence_plan's entries."""
    return fence_plan(pol, folder)[0]


def session_entries(pol: dict, folder) -> dict[str, str]:
    """The permission profile's filesystem entries for a session in folder (absolute and resolved: a relative one stops
    Codex at load, M8), from the neutral policy:
    - deny: other projects, the notes and secrets (deny_read), credentials (~/.codex among them), the platform's state, and
      every other agent's home (S10): what Claude's denyRead holds, plus those homes;
    - write: its runtime folder, allow_write, the git dir (_git_entries);
    - read: the shared temp folders (SPECIAL_READ), and git's own files in the git dir;
    - deny globs on every protected control name at any depth, under the folder and each place it may write (a tree
      staged there and moved in would carry one; Claude's renderer does the same, review A-B2).
    A switched-on project (policy git_fence): its git dir read only (_fenced_git_entries), and the git fence
    (fence_entries)."""
    ws, f = _abs(pol["workspace"]), _abs(folder)
    import runtime_ports
    out: dict[str, str] = {}
    denied = [x for k in ("other_projects", "deny_read", "credentials", "credential_files", "platform_state")
              for x in pol.get(k) or []]
    for p in [*denied, *runtime_ports.agent_homes(NAME)]:
        out[_abs(p)] = "deny"
    # not session_write (the push request folder): Codex has no session_write port, so its sessions don't ask to push
    writes = list(dict.fromkeys(_abs(p) for p in pol.get("write") or []))
    for p in writes:
        out[p] = "write"
    # what no sandbox writes even inside a place it may (the hub, the bare repos, the instance, the user's controls…):
    # read-only, the more specific entry winning over a write around it (Claude's renderer denies them the same way)
    for p in [x for k in ("deny_write", "deny_write_files") for x in pol.get(k) or []]:
        if out.get(_abs(p)) != "deny":
            out[_abs(p)] = "read"
    gits = _fenced_git_entries(f, ws) if pol.get("git_fence") else _git_entries(f, ws)
    out.update(gits)
    if pol.get("git_fence"):
        # a write place inside a git dir the session only reads (<ws>/.git/lfs, a worktree's git dir) would win over
        # that read, being more specific: kept read-only instead (said by session_notes)
        for p in _git_dir_writes(pol, f, gits):
            out[p] = "read"
    for s in SPECIAL_READ:
        out[s] = "read"
    names = [c["name"] for c in pol.get("protect") or [] if c.get("tree")]
    for root in dict.fromkeys([f, *writes]):
        for n in names:
            for spelled in _folds(n):
                out[f"{root}/**/{spelled}"] = "deny"
                out[f"{root}/**/{spelled}/**"] = "deny"
    out.update(fence_entries(pol, folder))
    return out


def session_env(pol: dict, folder) -> dict[str, str]:
    """What its tool shells get set: the policy's tool caches (in the repo's git dir, as Claude's sessions), and TMPDIR in
    the platform's folder there, since the shared temp folders are read-only (made by render-project-settings). folder:
    the session folder (unused: a worktree's caches are its common dir's, as the policy's). A switched-on project's
    sessions get the platform's git and uv first on PATH too, and the broker's socket (_platform_env)."""
    env = {k: str(v) for k, v in (pol.get("env") or {}).items()}
    env["TMPDIR"] = str(session_tmp(pol))
    env.update(_platform_env(pol))
    return env


# The shells' startup variables a switched-on project's sessions get pointed at the platform's folder (policy.session_shell):
# zsh reads its startup files from ZDOTDIR, bash a non-interactive one's from BASH_ENV, sh an interactive one's from ENV
# (measured 12-04 on 0.172 under the rendered profile: with them, `command -v git uv` named both wrappers in zsh -c, -lc
# and -ic, bash -c and -lc, sh -c and -ic; without them, zsh -lc and bash -lc found /usr/bin/git and the user's uv, and
# zsh -c the user's uv)
SHELL_STARTUP = {"ZDOTDIR": "", "BASH_ENV": "env.sh", "ENV": "env.sh"}


def _platform_env(pol: dict) -> dict[str, str]:
    """For a switched-on project (policy git_fence): PATH whole (policy.session_path: the platform's git wrapper, its uv
    wrapper, the platform's PATH; Codex leaves $PATH in a value unexpanded, M15), the broker's session socket the git
    wrapper forwards writes to (<prefix>GIT_SOCKET), and the shells' startup pointed at the platform's folder, whose
    files source the user's own and then put the wrappers first again (the owner's decision 2, 12-04). Raises
    runtime_ports.Unsupported where this machine's runner can't run uv for the project (policy.uv_wrapper): a session
    with the real uv first couldn't run it at all (M18). Nothing for any other project."""
    import names
    import policy
    if not pol.get("git_fence"):
        return {}
    policy.uv_wrapper(pol)
    out = {}
    if (path := policy.session_path(pol)):
        out["PATH"] = path
    if (git := policy.session_git(pol)):
        names.env_set(out, "GIT_SOCKET", git["socket"])
    shell = policy.session_shell()
    out.update({var: str(shell / f) if f else str(shell) for var, f in SHELL_STARTUP.items()})
    return out


# What Codex's own sandbox sets for git in every command its sessions run (measured 12-04 on 0.172 through `codex sandbox
# -P` under a profile with the network proxy on, several runs): GIT_SSH_COMMAND, ssh through its proxy's SOCKS port,
# which changes per run, and only when the caller's environment has none (a GIT_SSH_COMMAND of the user's was kept as
# it was). With the proxy off it sets no git variable; it sets no GIT_CONFIG_PARAMETERS or GIT_CONFIG_COUNT either way.
# The platform's git drops exactly this (runtime_ports.sandbox_git_env, git_allow.sandbox_set): the broker never runs
# git in the caller's environment
SANDBOX_SSH_COMMAND = (re.escape("CODEX_PROXY_GIT_SSH_COMMAND=1 ssh -o ProxyCommand='nc -X 5 -x 127.0.0.1:")
                       + "(?:[1-9][0-9]{0,3}|[1-5][0-9]{4}|6[0-4][0-9]{3}|65[0-4][0-9]{2}|655[0-2][0-9]|6553[0-5])"
                       + re.escape(" %h %p'"))


def sandbox_git_env() -> dict:
    """runtime_ports' sandbox_git_env: what Codex's sandbox sets for git (above)."""
    return {"ssh_command_patterns": [SANDBOX_SSH_COMMAND]}


def session_socket(pol: dict) -> tuple[str | None, str | None]:
    """(the broker's session socket as its unix_sockets entry names it, resolved; why there is none). None for a project
    that isn't switched on or whose broker isn't served here. A path longer than a socket address holds is reached by
    changing into its folder (git_broker.unix_connect), which the profile refuses: that folder is in the platform's
    state, denied (M14). Then no entry is rendered and the reason is said; <prefix>GIT_SOCKET stays set, so the
    wrapper's writes fail with the broker's "can't be reached"."""
    import git_broker
    import policy
    git = policy.session_git(pol)
    if not git:
        return None, None
    if len(os.fsencode(git["socket"])) > git_broker.SOCKET_MAX:
        return None, _("the git broker's session socket path is longer than a socket address holds ({path}): its Codex "
                       "sessions can't reach it, so their git writes fail", path=git["socket"])
    return os.path.realpath(git["socket"]), None


def session_tmp(pol: dict) -> pathlib.Path:
    """Its sessions' TMPDIR: tmp/ in the workspace's platform folder (worktrees share it): the policy's git fence names it
    for a project whose git goes through the platform (<workspace>/.brunna/, outside every .git), else the one in the
    workspace's git dir."""
    import names
    own = (pol.get("git_fence") or {}).get("platform_dir")
    if own:
        return pathlib.Path(_abs(own)) / "tmp"
    return names.repo_dir(pathlib.Path(_abs(pol["workspace"])) / ".git") / "tmp"


def session_config(pol: dict, folder) -> str:
    """.codex/config.toml for a session in folder (every key Codex's; render-project-settings and policy.py stay neutral).
    Never [hooks], features.hooks, mcp_servers, [projects] or hooks.state: a project's `features.hooks = false` turned off
    the platform's user-level hooks too (measured 11-14)."""
    t = _toml
    entries = session_entries(pol, folder)
    domains, _bad = session_domains(pol)
    lines = [SESSION_HEAD.rstrip("\n"),
             f"default_permissions = {t(SESSION_PROFILE)}",
             'approval_policy = "never"',   # D7: no escalation, even with the owner's yes (Claude's allowUnsandboxedCommands)
             'approvals_reviewer = "user"',
             'web_search = "disabled"',     # S8
             "",
             "[features]",
             "apps = false",                # S8
             "network_proxy = { enabled = true }",   # D8: the domains below are an allowlist only through Codex's proxy
             "",
             "[shell_environment_policy.set]",
             *(f"{t(k)} = {t(v)}" for k, v in sorted(session_env(pol, folder).items())),
             "",
             f"[permissions.{SESSION_PROFILE}]",
             'extends = ":workspace"',
             "",
             f"[permissions.{SESSION_PROFILE}.filesystem]",
             *(f"{t(k)} = {t(v)}" for k, v in entries.items()),
             "",
             f"[permissions.{SESSION_PROFILE}.network]",
             "enabled = true",
             f"allow_local_binding = {'true' if pol.get('local_bind') else 'false'}",
             "",
             f"[permissions.{SESSION_PROFILE}.network.domains]",
             *(f"{t(d)} = \"allow\"" for d in domains)]
    # a switched-on project's git wrapper reaches the broker's session socket, and with the proxy on only what this
    # table lists connects (M14): the service socket and every other project's stay refused
    sock, _why = session_socket(pol)
    if sock:
        lines += ["", f"[permissions.{SESSION_PROFILE}.network.unix_sockets]", f"{t(sock)} = \"allow\""]
    return "\n".join(lines) + "\n"


def session_files(pol: dict, folder) -> dict[str, str]:
    """runtime_ports' session_files port: {path relative to the folder: text} render-project-settings writes there."""
    return {SESSION_CONFIG: session_config(pol, folder)}


def fenced_text(text: str, pol: dict, folder) -> bool:
    """Whether a session file text holds the project's git fence for folder (render-project-settings' `fenced` mark,
    git-broker.md "Confined"): its profile's filesystem table has every entry fence_entries gives, as given. False for a
    policy with no fence, a text that doesn't parse, and a fence that can't be computed."""
    import tomllib
    if not pol.get("git_fence"):
        return False
    try:
        want = fence_entries(pol, folder)
        got = tomllib.loads(text)["permissions"][SESSION_PROFILE]["filesystem"]
    except Exception:   # noqa: BLE001 (can't be told: not fenced)
        return False
    return bool(want) and isinstance(got, dict) and all(got.get(k) == v for k, v in want.items())


def session_notes(pol: dict) -> list[str]:
    """What the renderer says of a project's Codex sessions beside writing: domains its proxy can't name."""
    _ok, bad = session_domains(pol)
    out = [_("network domains Codex's proxy can't name are left out of its sessions' allowlist: {domains}",
             domains=", ".join(bad))] if bad else []
    _sock, why = session_socket(pol)
    out += [why] if why else []
    if pol.get("git_fence"):
        import runtime_ports
        ws = _abs(pol["workspace"])
        try:
            out += fence_plan(pol, ws)[1]
            gits = _fenced_git_entries(ws, ws)
        except (runtime_ports.Unsupported, ValueError, OSError):
            gits = {}
        out += [_("{place} may be written but lies in a git dir its Codex sessions only read: rendered read-only",
                  place=w) for w in _git_dir_writes(pol, ws, gits)]
    return out


def session_dirs(pol: dict) -> list[pathlib.Path]:
    """Folders its rendered settings name that render-project-settings makes (as the user, no link followed)."""
    return [session_tmp(pol)]


# ---------- trust (read only: the platform never writes a [projects] entry but through the owner's --trust, D5/S2) ----------

def _user_config() -> dict:
    """The user's $CODEX_HOME/config.toml, read with tomllib (never written here). ValueError when it can't be read."""
    import tomllib
    f = codex_home() / "config.toml"
    try:
        return tomllib.loads(f.read_text())
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        raise ValueError(_("{file} can't be read ({why})", file=f, why=e)) from None


def folder_trust(folder, doc: dict | None = None) -> str | None:
    """The trust_level the user's Codex config gives folder (its key compared resolved, as the TUI writes either form), or
    None when it names none. ValueError when the config can't be read."""
    doc = _user_config() if doc is None else doc
    want = os.path.realpath(folder)
    for key, entry in (doc.get("projects") or {}).items():
        if isinstance(entry, dict) and os.path.realpath(os.path.expanduser(str(key))) == want:
            return str(entry.get("trust_level") or "") or None
    return None


def trusted_inside(ws) -> list[str]:
    """Every folder at or inside ws that the user's Codex config trusts (doctor's S2 row). ValueError as folder_trust."""
    top = os.path.realpath(ws)
    return [k for k, e in (_user_config().get("projects") or {}).items() if isinstance(e, dict)
            and e.get("trust_level") == "trusted" and (os.path.realpath(os.path.expanduser(str(k))) + "/").startswith(top + "/")]


TRUST_RECORD = "codex-trust.json"   # in the hub's state: the trust entries `--trust` wrote ({folder: project}), for cleanup
_PROJECT_HEADER = re.compile(r"^\s*\[\s*projects\s*\.\s*[\"']")
_TRUST_LINE = re.compile(r"^\s*trust_level\s*=")


def _project_key(line: str) -> str | None:
    import tomllib
    if not _PROJECT_HEADER.match(line):
        return None
    try:
        got = tomllib.loads(line + "\n").get("projects", {})
    except (tomllib.TOMLDecodeError, AttributeError):
        return None
    return next(iter(got)) if isinstance(got, dict) and len(got) == 1 else None


def set_project_trust(text: str, folder: str, level: str | None) -> str:
    """config.toml's text with [projects."<folder>"] trust_level = level (None: that table taken out, only when it holds
    nothing else). Everything else is kept byte for byte, and the result is checked to differ only there. Refused for a
    form this writer doesn't edit. The one place in the platform that writes a [projects] entry: only the owner's
    `brunna user-settings --trust` and uninstall's cleanup of what that wrote call it (a test holds that)."""
    import copy
    import tomllib
    try:
        before = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise Refused(_("config.toml doesn't parse ({error})", error=e)) from e
    import user_file
    nl = user_file.line_end(text)
    lines = text.splitlines(keepends=True)
    start = next((i for i, ln in enumerate(lines) if _project_key(ln.rstrip("\r\n")) == folder), None)
    if start is None and folder in (before.get("projects") or {}):
        raise Refused(_("config.toml sets {folder} in a form this writer doesn't edit", folder=folder))
    if start is None and level is not None:
        if lines and not lines[-1].endswith("\n"):
            lines[-1] += nl
        lines += [*([nl] if lines and lines[-1].strip() else []), f"[projects.{_toml_string(folder)}]{nl}",
                  f"trust_level = {_toml_string(level)}{nl}"]
    elif start is not None:
        end = next((j for j in range(start + 1, len(lines)) if _TABLE.match(lines[j])), len(lines))
        if level is None:
            body = [ln for ln in lines[start + 1:end] if ln.strip() and not ln.lstrip().startswith("#")]
            if len(body) != 1 or not _TRUST_LINE.match(body[0]):
                raise Refused(_("[projects.\"{folder}\"] holds more than its trust: edit it by hand", folder=folder))
            del lines[start:end]
        else:
            at = next((j for j in range(start + 1, end) if _TRUST_LINE.match(lines[j])), None)
            line = f"trust_level = {_toml_string(level)}{nl}"
            if at is None:
                lines.insert(start + 1, line)
            else:
                lines[at] = line
    out = "".join(lines)
    try:
        after = tomllib.loads(out)
    except tomllib.TOMLDecodeError as e:
        raise Refused(_("config.toml would not parse after the edit ({error})", error=e)) from e
    expect = copy.deepcopy(before)
    if level is None:
        (expect.get("projects") or {}).pop(folder, None)
        if expect.get("projects") == {} and "projects" not in after:
            expect.pop("projects")
    else:
        expect.setdefault("projects", {}).setdefault(folder, {})["trust_level"] = level
    if not _same(after, expect):
        raise Refused(_("config.toml would change more than that trust entry; nothing was written"))
    return out


def move_project_trust(text: str, old: str, new: str) -> tuple[str, list[tuple[str, str]], list[str]]:
    """config.toml's text with each [projects."<folder>"] table for old, or a folder under it, renamed to new's path
    (the table's header only; its body and everything else kept byte for byte, checked by parsing). (text, [(from,
    to)], [folders left because new's path has a table already]). Refused for a form this writer doesn't edit."""
    import copy
    import tomllib
    try:
        before = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise Refused(_("config.toml doesn't parse ({error})", error=e)) from e
    have = before.get("projects") or {}
    under = lambda k: k == old or k.startswith(old.rstrip("/") + "/")   # noqa: E731
    lines, moved, both = text.splitlines(keepends=True), [], []
    for i, ln in enumerate(lines):
        key = _project_key(ln.rstrip("\r\n"))
        if key is None or not under(key):
            continue
        to = new + key[len(old):]
        if to in have:
            both.append(key)
            continue
        end = ln[len(ln.rstrip("\r\n")):]
        lines[i] = f"[projects.{_toml_string(to)}]{end}"
        moved.append((key, to))
    if any(under(k) for k in have) and len(moved) + len(both) != sum(1 for k in have if under(k)):
        raise Refused(_("config.toml sets {folder} in a form this writer doesn't edit", folder=old))
    out = "".join(lines)
    expect = copy.deepcopy(before)
    for key, to in moved:
        expect["projects"][to] = expect["projects"].pop(key)
    try:
        after = tomllib.loads(out)
    except tomllib.TOMLDecodeError as e:
        raise Refused(_("config.toml would not parse after the edit ({error})", error=e)) from e
    if not _same(after, expect):
        raise Refused(_("config.toml would change more than those folders' entries; nothing was written"))
    return out, moved, both


def folder_moved(old: str, new: str, user_files: bool = False, apply: bool = True) -> list[dict]:
    """A folder moved from old to new (runtime_ports.folder_moved). Codex keeps no records named after a folder, so only
    user_files does anything: its per-folder trust in $CODEX_HOME/config.toml ([projects."<path>"]) moves to the new
    path, and the platform's record of the entries `--trust` wrote follows. A user-level file: only on the owner's own
    yes (brunna migrate-names asks; AGENTS.md), never by an unattended rename. apply False writes nothing.
    [{"file", "from", "to", "backup": None}], {"skipped": why} for a folder whose new path has an entry already."""
    if not user_files:
        return []
    _h, cfg = _files()
    before = _read(cfg)
    if not before:
        return []
    after, moved, both = move_project_trust(before, old, new)
    out = [{"file": str(cfg), "from": a, "to": b, "backup": None} for a, b in moved]
    out += [{"skipped": _("{file}: {folder} is trusted under both paths; left as it is", file=cfg, folder=k)} for k in both]
    if apply and moved:
        if cfg.is_symlink():
            raise Refused(_("{file} is a link", file=cfg))
        if _read(cfg) != before:
            raise Refused(_("{config} changed while this ran; nothing was written: run it again", config=cfg))
        _write(cfg, after)
        import hubconf
        rec = _trust_record()
        if any(a in rec for a, _b in moved):
            for a, b in moved:
                if a in rec:
                    rec[b] = rec.pop(a)
            hubconf.write_atomic(hubconf.STATE / TRUST_RECORD, json.dumps(rec, ensure_ascii=False, indent=1))
    return out


def _trust_record() -> dict:
    import hubconf
    try:
        got = json.loads((hubconf.STATE / TRUST_RECORD).read_text())
    except (OSError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def user_trust(project: str, apply: bool) -> list[str]:
    """`brunna user-settings --trust <project> --runtime codex`, run only by the owner (D5, AGENTS.md: a user-level change
    on the owner's own yes): the sandboxed project's folder trusted in $CODEX_HOME/config.toml, so Codex loads the
    profile the platform rendered there. Refused (S2) unless the project is sandboxed here and its .codex holds exactly
    the recorded file and nothing else, with nothing of the project's that Codex would load. What was (or would be)
    written; the entry is recorded so uninstall takes out only what this wrote."""
    import hubconf
    doc = hubconf.projects().get(project)
    if not isinstance(doc, dict) or not (doc.get("enforce") or {}).get("sandbox"):
        raise Refused(_("{project} isn't a sandboxed project here: trust its folder in Codex yourself if you want to",
                        project=project))
    import registry
    ws = registry.dirs(doc)["workspace"]
    if not ws:
        raise Refused(_("{project} has no folder on this machine", project=project))
    if (why := static_confinement(project, ws, ws, files_only=True)):
        raise Refused(_("not trusted: {why}", why=why))
    folder = os.path.realpath(ws)
    _h, cfg = _files()
    if cfg.is_symlink():
        raise Refused(_("{file} is a link", file=cfg))
    before = _read(cfg)
    after = set_project_trust(before, folder, "trusted")
    if after == before:
        return []
    if apply:
        if _read(cfg) != before:
            raise Refused(_("{config} changed while this ran; nothing was written: run it again", config=cfg))
        cfg.parent.mkdir(parents=True, exist_ok=True)
        _write(cfg, after)
        rec = _trust_record()
        rec[folder] = project
        hubconf.write_atomic(hubconf.STATE / TRUST_RECORD, json.dumps(rec, ensure_ascii=False, indent=1))
    return [_("{folder} trusted in {config}", folder=folder, config=cfg)]


def trust_problems(project: str, ws) -> list[str]:
    """For doctor (S2): each folder at or inside the sandboxed project's that Codex trusts while what is there isn't
    exactly what the platform rendered: a session opened there loads the project's own settings. Codex's own prompt can
    write such an entry ("Trust and continue"), which the platform can't prevent, so it is checked."""
    try:
        folders = trusted_inside(ws)
    except ValueError as e:
        return [str(e)]
    out = []
    for f in folders:
        why = static_confinement(project, ws, f, files_only=True)
        if why:
            out.append(_("{folder} is trusted in Codex, but {why}", folder=f, why=why))
    return out


def keeps_session_files(folder) -> str | None:
    """Why the rendered file in folder isn't taken out yet (r2 S3): the folder is still trusted, so a Codex session there
    would load whatever is put in its place. None when it may go."""
    try:
        t = folder_trust(folder)
    except ValueError as e:
        return str(e)
    return _("the folder is trusted in Codex's config ({file}): untrust it first", file=codex_home() / "config.toml") \
        if t == "trusted" else None


# ---------- whether a session is confined (runtime_ports.session_confinement; Step 4 layer 1, sections 5 and S7) ----------
# What would make a Codex session confined once B1 is closed (the owner, 12-01: not before the git broker's fence; until
# then unconfined() says why and confinement() refuses every session first). Built and tested now, as hardening.
# conformance_codex's session-side checks a version needs a recorded pass of before its sessions count as confined (S9):
# the deny globs, and the rendered profile as a session loads it (the proxy among them)
CONFINED_CHECKS = ("control-globs", "session-profile")
TURN_LINE_MAX = 64 << 20   # a rollout line longer than this isn't read


def _git_broker():
    import git_broker
    return git_broker


def _rendered(project: str) -> dict:
    import runtime_ports
    return runtime_ports.rendered_session_files(project, NAME)


def static_confinement(project: str, ws, cwd, files_only: bool = False) -> str | None:
    """Why a Codex session at cwd in this sandboxed project isn't confined by what is on disk, or None:
    - macOS only (no Codex layer measured on Linux, M10);
    - the rendered config is in a session folder holding cwd, exactly as recorded, alone in its .codex (S2: at every hook);
    - the last render found nothing of the project's that Codex would load (.codex, .agents at any depth);
    - the folder is trusted in the user's Codex config (else Codex ignores the file and reads everything);
    - the platform's user-level hooks are installed and trusted.
    files_only: the files alone (what --trust asks before it trusts the folder)."""
    import sys as _sys
    if _sys.platform != "darwin":
        return _("Codex's own sandbox isn't measured on this system")
    rec = _rendered(project)
    if not rec or rec.get("workspace") != str(ws):
        return _("no profile rendered for its Codex sessions yet (render-project-settings)")
    where = os.path.realpath(cwd)
    folder = next((f for f in rec.get("folders") or {} if (where + "/").startswith(os.path.realpath(f) + "/")), None)
    if folder is None:
        return _("this folder has no profile rendered for Codex (only the project's own checkout has one)")
    import nofollow
    try:
        there = sorted(nofollow.entries(folder, TOOL_FOLDER) or [])
    except OSError as e:
        return _("{file} can't be listed ({why})", file=TOOL_FOLDER, why=e)
    files = rec["folders"][folder]
    if there != sorted(pathlib.PurePosixPath(r).name for r in files if r.startswith(TOOL_FOLDER + "/")):
        return _("{folder} holds more than the platform's file, or less", folder=TOOL_FOLDER)
    if not all(_as_written(pathlib.Path(folder), rel, files) for rel in files):
        return _("the rendered profile was changed or is missing (written back at the next render)")
    if rec.get("foreign"):
        return _("the project holds files Codex would load: {what}", what="; ".join(map(str, rec["foreign"][:3])))
    if files_only:
        return None
    try:
        trust = folder_trust(folder)
    except ValueError as e:
        return str(e)
    if trust != "trusted":
        return _("the folder isn't trusted in Codex, so it doesn't load the platform's profile (brunna user-settings "
                 "--trust <project> --runtime codex)")
    return user_missing()


def _switch(project: str | None) -> str:
    """git_broker.switch_state of the project (OFF for none)."""
    import git_broker
    return git_broker.switch_state(project) if project else git_broker.OFF


def running_binary(env=None) -> str | None:
    """The native Codex binary the session this process's hook is for runs (session_pid's process, resolved through
    npm's node shim); None when it can't be found."""
    return _running(env)[0]


def _running(env=None) -> tuple[str | None, int | None]:
    """(running_binary, when its process started, seconds since the epoch, None when that can't be read)."""
    import runtime_ports
    pid = session_pid(env if env is not None else os.environ)
    real = runtime_ports.process_path(pid) if pid else None
    exe = native_binary(real) if real else None
    try:
        start = int(runtime_ports.process_start(pid)) if exe else None
    except (TypeError, ValueError):
        start = None
    return exe, start


def version_confinement(version: str | None, project: str | None = None, exe: str | None = None,
                        state: str | None = None) -> str | None:
    """Why this Codex session isn't confined by what its version passed (S9). For a project switched on (its switch
    record, whatever state: git-broker.md "Step 4, Codex: what is left", slice 5): the native binary the session runs
    (exe, else running_binary()) must hold a recorded pass of every one of conformance.fence_checks, by its digest, on
    the platform's code as it is now: a version read from the thread's rollout, a binary that can't be found or read, or
    a pass another binary of the same version made count for nothing. For another project, a recorded pass of each of
    CONFINED_CHECKS for the session's version (the nightly session-versions job runs them). The binary found from the
    session's process must not have changed since that process started (an upgrade in place: the file is the new
    version's, the process still runs the old one), else it refuses. state: the switch state as confinement read it."""
    import runtime_ports
    if project and (state if state is not None else _switch(project)) != _git_broker().OFF:
        import conformance
        if not exe:
            exe, start = _running()
            if not exe:
                return _("the Codex binary this session runs can't be found, so what it passed can't be told")
            try:
                st = os.stat(exe)
            except OSError as e:
                return _("the Codex binary this session runs can't be read ({why})", why=e.strerror or e)
            if start is None or max(st.st_ctime, st.st_mtime) >= start + 1:
                return _("the Codex binary at {path} changed after this session started (or its start can't be read), "
                         "so what it passed doesn't tell what the session runs: start a new session", path=exe)
        try:
            sha = conformance.binary_digest_cached(exe)
        except OSError as e:
            return _("the Codex binary this session runs can't be read ({why})", why=e.strerror or e)
        code = conformance.code_digest(NAME)
        got = conformance.digest_result(NAME, sha, code)
        for check in conformance.fence_checks(NAME):
            c = got.get(check) or {}
            if c.get("state") != "pass" or c.get("code") != code:
                return _("the Codex binary this session runs ({path}, {version}) has no pass of {check} recorded on the "
                         "platform's code as it is now (brunna git-broker checks codex)", path=exe,
                         version=version or "?", check=check)
        return None
    if not version or not runtime_ports.checkable_version(version):
        return _("this session's Codex version can't be read")
    for check in CONFINED_CHECKS:
        if runtime_ports.check_state(NAME, version, check) != "pass":
            return _("Codex {version} has no passing {check} check on record (brunna conformance run --runtime codex)",
                     version=version, check=check)
    return None


def _turn_context(raw: str | None) -> tuple[dict | None, str | None]:
    """(the hook's own turn's turn_context, None) from the rollout its transcript_path names (in the user's Codex home,
    the hook's session: _session_meta's rules); (None, None) when the hook names no turn (SessionStart, SessionEnd) or the
    turn's context isn't in the rollout yet (S7); (None, why) when it can't be read."""
    try:
        hook = json.loads(raw or "{}") or {}
    except ValueError:
        return None, _("the hook's input isn't JSON")
    turn = hook.get("turn_id") if isinstance(hook, dict) else None
    if not isinstance(turn, str) or not turn:
        return None, None
    if _session_meta(raw) is None:
        return None, _("the session's rollout can't be read where Codex keeps it")
    found = None
    try:
        with open(os.path.realpath(hook["transcript_path"]), errors="replace") as fh:
            for line in iter(lambda: fh.readline(TURN_LINE_MAX), ""):
                if '"turn_context"' not in line or turn not in line:
                    continue
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                p = e.get("payload") if isinstance(e, dict) and e.get("type") == "turn_context" else None
                if isinstance(p, dict) and p.get("turn_id") == turn:
                    found = p
    except OSError as e:
        return None, _("the session's rollout can't be read ({why})", why=e.strerror or e)
    return found, None


def turn_problems(tc: dict, rendered: dict[str, str], home=None) -> list[str]:
    """What in one turn's settings isn't the rendered profile: its id, the approval policy, the sandbox type, and its
    filesystem entries, which must hold every rendered one and beside them only what `:workspace` adds (the root read,
    the turn's folder written) and Codex's own read of its arg0 folder in the Codex home the turn ran under (home: the
    user's, codex_home(), unless given; a `codex exec` turn lists it, measured 12-07 on 0.172.0, as rollout_problems
    allows for the platform's runs). Measured 11-14 and 12-01: --sandbox and the bypass flag leave no active profile."""
    out = []
    if (tc.get("active_permission_profile") or {}).get("id") != SESSION_PROFILE:
        out.append(_("the turn ran under profile {got}", got=(tc.get("active_permission_profile") or {}).get("id")))
    if tc.get("approval_policy") != "never":
        out.append(_("approval policy {got}", got=tc.get("approval_policy")))
    kind = (tc.get("sandbox_policy") or {}).get("type") if isinstance(tc.get("sandbox_policy"), dict) else tc.get("sandbox_policy")
    if kind != "workspace-write":
        out.append(_("sandbox {got}", got=kind))
    want = {(k if not k.startswith(":") else "special:" + k[1:], v) for k, v in rendered.items()}
    arg0 = os.path.realpath(pathlib.Path(home if home is not None else codex_home()) / "tmp" / "arg0")
    got = {g for g in _entries_of(tc.get("permission_profile"))
           if not (g[1] == "read" and g[0].startswith("/") and os.path.realpath(g[0]).startswith(arg0))}
    extra = got - want - {("special:root", "read"), (os.path.realpath(str(tc.get("cwd") or "/nonexistent")), "write")}
    if want - got or extra:
        out.append(_("its filesystem entries aren't the rendered ones ({diff})",
                     diff=", ".join(f"{a} {p}" for p, a in sorted((want - got) | extra))[:300]))
    return out


# Special entries a turn may hold whatever project it reaches (git-broker.md slice 6, git_reach): what each may grant.
# The temp folders never hold a project's folder (the registry refuses one there); :workspace is the cwd, written as
# such in the turn's resolved entries
REACH_SPECIAL = {"special:root": {"read"}, "special:minimal": {"read"}, "special:tmpdir": {"read", "write"},
                 "special:slash_tmp": {"read", "write"}}


def git_reach(tc: dict, pol: dict, gits=()) -> list[str]:
    """What in one turn's effective access could write a switched-on project's git (docs/design/git-broker.md, slice 6:
    the alert and the rollout scan), whatever folder the turn ran in; [] when nothing. pol: the project's policy (its
    workspace and write places are the roots, its git_fence the names); gits: the git dirs the broker recorded, beside
    each root's .git. It faults:
    - a sandbox other than workspace-write or read-only (danger-full-access, an external one, one it doesn't know);
    - a turn with no permission profile, or entries it can't read, or a special entry beyond REACH_SPECIAL's;
    - a git dir no path entry covers (special:root covers / for reads), or whose most specific path entry, or any path
      entry inside it, grants write;
    - a write entry at, above or inside a root, when the turn lacks that root's whole or readable fence (the entries a
      platform's profile holds for it: nested git names and HEAD denied in effect);
    - for a turn whose cwd is inside a root, a write entry outside the roots and the platform folder."""
    fence = pol.get("git_fence") or {}
    sp = tc.get("sandbox_policy")
    kind = sp.get("type") if isinstance(sp, dict) else sp
    if kind not in ("workspace-write", "read-only"):
        return [_("the turn ran under sandbox {kind}", kind=kind)]
    prof = tc.get("permission_profile")
    raw = ((prof or {}).get("file_system") or {}).get("entries") if isinstance(prof, dict) else None
    if not isinstance(raw, list) or not raw:
        return [_("the turn records no permission profile")]
    try:
        entries = _entries_of(prof)
    except (AttributeError, TypeError):
        return [_("the turn's permission entries can't be read")]
    out = []
    paths: dict[str, set] = {}
    for key, access in entries:
        if key.startswith("special:"):
            if access not in REACH_SPECIAL.get(key, set()):
                out.append(_("the turn holds {entry} {access}", entry=key, access=access))
            if key == "special:root":
                paths.setdefault("/", set()).add(access)
        elif any(c in key for c in "*?["):
            if access not in ("deny", "none", "read"):   # the platform's patterns only take away
                out.append(_("the turn's pattern {entry} grants {access}", entry=key, access=access))
        elif key.startswith("/"):
            paths.setdefault(os.path.realpath(key), set()).add(access)

    def inside(a: str, b: str) -> bool:
        return a == b or a.startswith(b.rstrip("/") + "/")

    roots = list(dict.fromkeys(os.path.realpath(r) for r in [pol.get("workspace"), *(pol.get("write") or [])] if r))
    cwd = os.path.realpath(str(tc.get("cwd") or "/nonexistent"))
    have = set(entries)
    writes = [k for k, a in paths.items() if "write" in a]
    # a folder whose fence the turn holds whole (the session folder, a write place: what fence_plan renders); its
    # patterns reach every depth below it, so a root or a write inside one is fenced too
    fenced = [c for c in dict.fromkeys([*roots, cwd, *writes]) if any(f and set(f.items()) <= have for f in (
        whole_fence(c, fence), readable_fence(c, fence, True), readable_fence(c, fence, False)))]

    def under_fence(x: str) -> bool:
        return any(inside(x, f) for f in fenced)

    dirs = list(dict.fromkeys([*(os.path.join(r, ".git") for r in roots), *(os.path.realpath(g) for g in gits)]))
    for g in dirs:
        out += [_("{entry} grants write inside {git}", entry=k, git=g) for k in writes if inside(k, g)]
        if under_fence(g) and g not in paths:   # its fence's entries deny or keep it read in effect
            continue
        over = [k for k in paths if inside(g, k)]
        if not over:
            out.append(_("no entry covers {git}", git=g))
        elif "write" in paths[max(over, key=len)] and max(over, key=len) != g:
            out.append(_("{entry} grants write over {git}", entry=max(over, key=len), git=g))
    for r in roots:
        if not under_fence(r) and any((inside(r, w) or inside(w, r)) and not under_fence(w) for w in writes):
            out.append(_("the turn may write {root} without its git fence (nested git names and HEAD aren't denied)",
                         root=r))
    own = os.path.realpath(fence["platform_dir"]) if fence.get("platform_dir") else None
    if any(cwd == r or cwd.startswith(r + "/") for r in roots):
        out += [_("{entry} is written outside the project's folders", entry=w) for w in writes
                if not any(w == r or w.startswith(r + "/") for r in roots + ([own] if own else []))]
    return out


CALLS = ("function_call", "custom_tool_call", "local_shell_call", "tool_search_call", "web_search_call")


def call_name(item: dict) -> str | None:
    """A rollout response_item's call as `namespace.name` (a call with no namespace in `functions`, the only one a direct
    request's tools have; M37), the form offered_names records; None for an item that isn't a call, or a call to an MCP
    server's namespace (judged by its McpToolCall item instead, M34b)."""
    t = item.get("type") if isinstance(item, dict) else None
    if t not in CALLS:
        return None
    if t != "function_call" and t != "custom_tool_call":
        return f"functions.{t}"
    ns, name = item.get("namespace"), item.get("name")
    if isinstance(ns, str) and ns.startswith("mcp__"):
        return None
    return f"{ns if isinstance(ns, str) and ns else 'functions'}.{name}"


def offered_names(tools=None, world=None) -> list[str]:
    """What a turn was offered, as call_name names calls: a request's tools (a direct model's; namespace by its own name
    and each nested tool under it) and a world_state's top_level_tools (a code-mode model's: `namespace.name` keys, a
    bare namespace key left out)."""
    out = []
    for t in tools or []:
        if not isinstance(t, dict):
            continue
        if t.get("type") in ("web_search", "tool_search", "local_shell"):
            out.append(f"functions.{t['type']}_call")
            continue
        if not isinstance(t.get("name"), str):
            continue
        if t.get("type") == "namespace":
            out += [f"{t['name']}.{x['name']}" for x in t.get("tools") or [] if isinstance(x, dict)
                    and isinstance(x.get("name"), str)]
        else:
            out.append(f"functions.{t['name']}")
    tools, _reach = top_level({"top_level_tools": world})
    out += [k for k, v in tools.items() if isinstance(k, str) and "." in k and v is not None]
    return sorted(set(out))


# ---------- the turns that could write a switched-on project's git (docs/design/git-broker.md, slice 6, 6b) ----------
# A turn's effective access is judged by git_reach for every project with a switch record and a bound (the time its
# rebuild began): at the hook (turn_reach, the hook's own turn) and by the rollout scan (scan_turns, every rollout in the
# Codex homes, brunna/codex-rollouts every 15 minutes and the rebuild). What could write a project's git marks it
# (git_marks); the marks close when the session's turn is over and clear on a clean git_fence scan after that.
TURN_IDLE_S = 15 * 60          # a turn closes on its end event once its rollout has been idle this long (third review S6)
TURN_STALE_S = 24 * 3600       # a turn whose end never shows (a crashed session) closes once its rollout is idle this long
# a call the approval mode refused records this, with status failed and no result; anything else reached the server
# (measured 12-08 on 0.172.0, M36, direct and code mode)
MCP_REFUSED = "MCP tool call requires approval"
ROLLOUT_DIRS = ("sessions", "archived_sessions")


def session_key(st, sid: str) -> str:
    """A Codex session's marks key: its rollout's device and inode and its id (the hook and the scan say it alike)."""
    return f"session:{st.st_dev}:{st.st_ino}:{sid}"


def reach_targets(state=None) -> dict[str, dict]:
    """{project: {"since", "pol", "gits"} or {"since", "error"}}: every project with a switch record and a bound (a
    record with none, or one that can't be read, git_fence marks; one with no record has no git dir of the platform's to
    judge yet). Raises OSError when the records can't be listed."""
    import git_broker
    import policy
    import switch_state
    out = {}
    for p in switch_state.listing(state):
        since = git_broker.bound(p, state)
        if not since:
            continue
        try:
            out[p] = {"since": since, "pol": policy.for_project(p), "gits": git_broker.recorded_gits(p, state)}
        except Exception as e:   # noqa: BLE001 (marked listing by the scan until it reads)
            out[p] = {"since": since, "error": f"{type(e).__name__}: {e}"}
    return out


def _inside(a: str, b: str) -> bool:
    return a == b or a.startswith(b.rstrip("/") + "/")


def touches(tc: dict, pol: dict) -> bool:
    """Whether a turn reaches the project at all: its folder inside one of the project's roots, or a write entry at,
    above or inside one."""
    roots = [os.path.realpath(r) for r in [pol.get("workspace"), *(pol.get("write") or [])] if r]
    cwd = os.path.realpath(str(tc.get("cwd") or "/nonexistent"))
    if any(_inside(cwd, r) for r in roots):
        return True
    try:
        writes = [os.path.realpath(k) for k, a in _entries_of(tc.get("permission_profile"))
                  if a == "write" and k.startswith("/")]
    except (AttributeError, TypeError):
        return True
    return any(_inside(w, r) or _inside(r, w) for w in writes for r in roots)


def _mark(project: str, kind: str, key: str, why: str, state=None) -> None:
    import git_broker
    git_broker.mark(project, kind, key, why, open=True, state=state)


def turn_reach(project: str, raw: str | None, targets: dict | None = None, state=None) -> str | None:
    """The hook's own turn judged for every switched-on project (git-broker.md slice 6, "The alert at the hook"): each
    it could write is marked `access`, open, under the session's key, and the owner alerted. Why this session of
    `project` isn't confined by it, or None (nothing switched on: nothing is read)."""
    import git_marks
    if targets is None:
        try:
            targets = reach_targets(state)
        except OSError as e:
            return _("the projects whose git goes through the platform can't be listed ({why})", why=e.strerror or e)
    if not targets:
        return None
    tc, _why = _turn_context(raw)
    if tc is None:   # not in the rollout yet, or unreadable: the scan judges it
        return None
    try:
        hook = json.loads(raw or "{}")
        st = os.stat(os.path.realpath(hook["transcript_path"]))
        key = session_key(st, str(hook["session_id"]))
    except (OSError, ValueError, KeyError, TypeError) as e:
        return _("this session's rollout can't be told apart ({why})", why=type(e).__name__)
    mine = None
    for p, t in targets.items():
        if "error" in t:
            continue
        faults = git_reach(tc, t["pol"], t["gits"])
        if not faults:
            continue
        why = _("a turn of a Codex session could write {project}'s git: {faults}", project=p, faults="; ".join(faults[:3]))
        try:
            _mark(p, "access", key, why, state)
        except Exception as e:   # noqa: BLE001 (said; this project's session isn't confined)
            say = _("{project} couldn't be marked ({why})", project=p, why=f"{type(e).__name__}: {e}")
            print(say, file=sys.stderr)
            if p == project:
                return say
        if p == project:
            mine = why
    if mine is None and project in targets and git_marks.read(project, state):
        mine = git_marks.reason(project, state)
    return mine


def _version_facts(cache: dict, cli) -> tuple[bool, set | None, set | None, str]:
    """(passed, offered, slugs, why) for a session's cli_version: passed when at least one installed binary of that
    version has git-fence and git-fence-turn passes on the code as it is now and every installed one of it does
    (second review B4); offered and slugs from git-fence-turn's record (None when it has none)."""
    import conformance
    import runtime_ports
    if not runtime_ports.checkable_version(cli):
        return False, None, None, _("the session's Codex version can't be read")
    if cli in cache:
        return cache[cli]
    if "gaps" not in cache:
        cache["gaps"] = conformance.fence_gaps(NAME)
    gaps = cache["gaps"]
    if gaps is None:
        got = (False, None, None, _("Codex's installs can't be listed"))
    else:
        mine = [(t, g) for t, g in gaps if t.get("version") == cli]
        if not mine or any(g for _t, g in mine):
            got = (False, None, None, _("Codex {version} has no binary installed with every fence check passed",
                                        version=cli))
        else:
            data = (conformance.digest_result(NAME, mine[0][0]["digest"]).get("git-fence-turn") or {}).get("data") or {}
            offered, slugs = data.get("offered"), data.get("slugs")
            got = (True, set(offered) if isinstance(offered, list) else None,
                   set(slugs) if isinstance(slugs, list) else None, "")
    cache[cli] = got
    return got


def _rollouts(homes) -> tuple[list[pathlib.Path], dict[str, str], set[str], bool]:
    """(rollout files, problems {source: why}, sources that answered, whether every home was listed whole). sessions/
    may be a link to a folder, followed once (as _session_meta reads it); any other link is a problem."""
    files, problems, answered, whole = [], {}, set(), True
    for home in homes:
        for sub in ROLLOUT_DIRS:
            base = pathlib.Path(home) / sub
            src = f"home:{base}"
            try:
                if not os.path.lexists(base):
                    answered.add(src)
                    continue
                top = pathlib.Path(os.path.realpath(base)) if base.is_symlink() else base
                if not top.is_dir() or top.is_symlink():
                    raise OSError(f"{base} isn't a folder")
                todo, depth = [(top, 0)], 3 if sub == "sessions" else 0
                while todo:
                    d, n = todo.pop()
                    for e in os.scandir(d):
                        if e.is_symlink():
                            problems[f"link:{e.path}"] = _("{path} is a link in a Codex home's rollouts", path=e.path)
                            whole = False
                        elif n < depth and e.is_dir(follow_symlinks=False):
                            todo.append((pathlib.Path(e.path), n + 1))
                        elif n == depth and e.is_file(follow_symlinks=False) and re.fullmatch(r"rollout-.*\.jsonl", e.name):
                            files.append(pathlib.Path(e.path))
                answered.add(src)
            except OSError as e:
                problems[src] = _("{path} can't be listed ({why})", path=base, why=e.strerror or e)
                whole = False
    return files, problems, answered, whole


def scan_turns(state=None, now=None, homes=None, wait: float = 0) -> int:
    """The rollout scan (git-broker.md slice 6, 6b, and its reviews): every rollout in the Codex homes, read past its
    cursor, its lines judged for each project reach_targets gives (from that project's bound on). Marks what could write
    a project's git (rollout, no-pass, shape), closes a session's marks once its turn is over, and marks what couldn't be
    read (listing) until it reads. Nothing is listed or opened when no project is switched on. Under one lock: the job
    skips a tick a running scan holds; the rebuild waits up to `wait` seconds. 0 when it ran (or had nothing to do), 1
    when it couldn't (said)."""
    import fcntl
    import time

    import git_broker
    import hubconf
    root = pathlib.Path(state or hubconf.STATE) / "git-broker"
    try:
        targets = reach_targets(state)
    except OSError as e:
        print(_("the projects whose git goes through the platform can't be listed ({why})", why=e.strerror or e),
              file=sys.stderr)
        return 1
    stamp = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    if not targets:
        return 0
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(root / "rollout-scan.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        end = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= end:
                    print(_("another rollout scan is running"), file=sys.stderr)
                    return 1 if wait else 0
                time.sleep(1)
        return _scan_locked(root, targets, state, now if now is not None else time.time(), homes, stamp, git_broker)
    finally:
        os.close(fd)


def _scan_locked(root, targets, state, now, homes, stamp, git_broker) -> int:
    cfile = root / "rollout-cursors.json"
    try:
        cursors = json.loads(cfile.read_text())
        if not isinstance(cursors, dict):
            cursors = {}
    except FileNotFoundError:
        cursors = {}
    except (OSError, ValueError):
        cursors = {}   # read from the start: the marks are keyed, so judging again adds nothing
    problems, answered = {}, set()
    if homes is None:
        extra = []
        try:
            extra = _shell_env().get("CODEX_HOME") or []
            _LAST_HOMES[:] = extra   # the config check below reads the same homes
            answered.add("shell")
        except Unlistable as e:
            problems["shell"] = _("the login shell's CODEX_HOME can't be read ({why})", why=e)
        homes = codex_homes(extra)
    files, more, listed, whole = _rollouts(homes)
    whole = whole and "shell" not in problems   # a home the shell names may be missing: nothing in it counts as gone
    problems.update(more)
    answered |= listed
    if whole:   # every home listed with no link in it: a link marked before is gone
        import git_marks
        answered |= {m["key"] for p in targets for m in git_marks.read(p, state)
                     if m["kind"] == "listing" and m["key"].startswith("link:")}
    for p, t in targets.items():
        if "error" in t:
            problems.setdefault(f"policy:{p}", _("{project}'s policy can't be computed ({why})", project=p,
                                                 why=t["error"]))
        else:
            answered.add(f"policy:{p}")
    live = {p: t for p, t in targets.items() if "error" not in t}
    earliest = min(datetime.datetime.fromisoformat(t["since"]).timestamp() for t in targets.values())
    vcache: dict = {}
    seen = set()
    for f in files:
        try:
            st = os.lstat(f)
        except OSError:
            continue   # gone since it was listed: its cursor is judged gone below
        key = f"{st.st_dev}:{st.st_ino}"
        seen.add(key)
        cur = cursors.get(key)
        if cur is None and st.st_mtime < earliest:
            continue   # untouched since before every bound
        if cur and not cur.get("unreadable") and cur.get("offset") == st.st_size \
                and cur.get("bounds") == {p: t["since"] for p, t in live.items()} \
                and cur.get("birth") == getattr(st, "st_birthtime", None):
            _close_idle(cur, st, live, state, now)   # nothing new to read
            answered.add(f"file:{key}")
            continue
        src = f"file:{key}"
        try:
            cursors[key] = _read_rollout(f, st, cur, live, state, vcache, now)
            answered.add(src)
        except OSError as e:
            problems[src] = _("the rollout {path} can't be read ({why})", path=f, why=e.strerror or e)
            cursors[key] = _failed(cur, f, e)
        except Exception as e:   # noqa: BLE001 (content it doesn't expect holds the projects, never stops the scan)
            problems[src] = _("the rollout {path} can't be judged ({why})", path=f, why=f"{type(e).__name__}: {e}"[:200])
            cursors[key] = _failed(cur, f, e)
    if whole:
        for key in [k for k in cursors if k not in seen]:
            cur = cursors.pop(key)
            sk = cur.get("key") or f"file:{key}"
            import git_marks
            for p in targets:
                if cur.get("unreadable"):   # never judged and gone: it can't be read any more (review B4)
                    git_broker.mark(p, "rollout", sk,
                                    _("a rollout that couldn't be read is gone ({path})", path=cur["unreadable"]),
                                    open=False, state=state)
                git_marks.close(p, sk, ended=stamp, state=state)
            answered.add(f"file:{key}")
    for p in targets:
        mine = dict(problems)
        if p in live:   # the user's config, each tick: a problem that appears after the switch (second review B5)
            try:
                cfg = project_config_problems(p)
            except Exception as e:   # noqa: BLE001 (can't be told: held until it can)
                cfg = [f"{type(e).__name__}: {e}"[:200]]
            if cfg:
                mine["config"] = _("Codex's config could let a session write {project}'s git or call a server without "
                                   "asking: {problems}", project=p, problems="; ".join(cfg[:3]))
        for src, why in mine.items():
            git_broker.mark(p, "listing", src, why, state=state)
        ok = answered | ({"config"} if p in live else set())
        git_broker.clear_marks(p, None, answered=ok - set(mine), state=state)
    tmp = cfile.with_name(f".{cfile.name}.{os.getpid()}")
    tmp.write_text(json.dumps(cursors, sort_keys=True))
    os.replace(tmp, cfile)
    (root / SCAN_RESULT).write_text(json.dumps({"at": stamp, "files": len(files), "problems": sorted(problems),
                                                "shell_homes": list(_LAST_HOMES)}))
    return 0


def _failed(cur: dict | None, f, e) -> dict:
    """The cursor kept for a rollout that failed: the old one, marked unreadable, with the key its marks were made under
    (a first read that marked and then failed has no old one), so a gone file still closes them."""
    out = {**(cur or {}), "unreadable": str(f)}
    if getattr(e, "rollout_key", None):
        out["key"] = e.rollout_key
    return out


def _ts(s) -> float | None:
    import git_marks
    t = git_marks.when(s)
    return t.timestamp() if t else None


def _read_rollout(f: pathlib.Path, st, cur: dict | None, targets: dict, state, vcache: dict, now: float) -> dict:
    """Read one rollout past its cursor, judging its lines; the new cursor. Raises OSError when it can't be read."""
    fd = os.open(f, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as fh:
        fst = os.fstat(fh.fileno())
        if not stat.S_ISREG(fst.st_mode) or (fst.st_dev, fst.st_ino) != (st.st_dev, st.st_ino):
            raise OSError(errno.ESTALE, _("it changed while it was opened"))
        first = fh.readline(META_LINE_MAX)
        try:
            head = json.loads(first)
        except ValueError:
            head = None
        meta = head.get("payload") if isinstance(head, dict) else None
        meta = meta if isinstance(meta, dict) else {}
        sid, cli = str(meta.get("id") or meta.get("session_id") or ""), meta.get("cli_version")
        birth = getattr(fst, "st_birthtime", None)
        bounds = {p: t["since"] for p, t in targets.items()}
        c = dict(cur or {})
        if c.get("sid") != sid or c.get("cli") != cli or c.get("birth") != birth or fst.st_size < c.get("offset", 0):
            c = {"offset": 0, "bounds": {}}
        old_offset, old_bounds = c.get("offset", 0), c.get("bounds") or {}
        moved = {p for p in targets if old_bounds.get(p) != bounds[p]}
        start = 0 if moved else old_offset
        c.update(sid=sid, cli=cli, birth=birth, key=session_key(fst, sid) if sid else f"file:{fst.st_dev}:{fst.st_ino}")
        c.pop("unreadable", None)
        key = c["key"]
        try:
            _read_lines(fh, fst, start, old_offset, old_bounds, moved, targets, c, key, state, vcache)
        except Exception as e:   # the marks made so far are under key: the cursor kept for the failure names it
            e.rollout_key = key
            raise
        c["bounds"] = bounds
        _close_idle(c, fst, targets, state, now)
        return c


def _read_lines(fh, fst, start, old_offset, old_bounds, moved, targets, c, key, state, vcache) -> None:
    """The lines past start, judged; the offset moved past the last whole one."""
    if fst.st_size > start:
        fh.seek(start)
        pos = start
        while True:
            line = fh.readline(TURN_LINE_MAX + 1)
            if not line:
                break
            if not line.endswith(b"\n"):
                if len(line) <= TURN_LINE_MAX:
                    break   # a partial last line: read once it is whole
                rest = len(line)
                while not line.endswith(b"\n"):
                    line = fh.readline(1 << 20)
                    if not line:
                        break
                    rest += len(line)
                if not line.endswith(b"\n"):
                    break
                for p in targets:
                    if pos >= old_offset or p in moved:
                        _mark(p, "rollout", key, _("a rollout line too long to read ({n} bytes) may be a turn's "
                                                   "settings", n=rest), state)
                pos += rest
                continue
            _judge_line(line, pos, old_offset, old_bounds, moved, targets, c, key, state, vcache)
            pos += len(line)
        c["offset"] = pos


def _close_idle(c: dict, st, targets: dict, state, now: float) -> None:
    """Close the session's marks once its turn is over (third review S6): its end event seen and its rollout idle
    TURN_IDLE_S, or, with no end, idle TURN_STALE_S (a crashed session writes nothing more)."""
    import git_marks
    turn, endev = c.get("turn"), c.get("end")
    if not turn or c.get("closed"):
        return
    idle = now - st.st_mtime
    if endev and endev.get("turn") == turn.get("id") and idle >= TURN_IDLE_S:
        ended = endev.get("at")
    elif idle >= TURN_STALE_S:
        ended = datetime.datetime.fromtimestamp(st.st_mtime).astimezone().isoformat(timespec="seconds")
    else:
        return
    key = c.get("key") or f"file:{st.st_dev}:{st.st_ino}"
    for p in targets:
        git_marks.close(p, key, ended=ended, state=state)
    c["closed"] = True


def _judge_line(line: bytes, pos: int, old_offset: int, old_bounds: dict, moved: set, targets: dict, c: dict,
                key: str, state, vcache: dict) -> None:
    """One rollout line: which projects judge it (a line before the old offset only those whose bound moved, against
    the new bound; a line past it every project, against the older bound as well: third review S4), then what it says."""
    try:
        e = json.loads(line)
    except ValueError:
        return
    if not isinstance(e, dict) or not isinstance(e.get("payload"), dict):
        return
    kind, pl, ts = e.get("type"), e["payload"], _ts(e.get("timestamp"))

    def judged(p):
        new = _ts(targets[p]["since"])
        if pos < old_offset:
            return p in moved and (ts is None or ts >= new)
        old = _ts(old_bounds.get(p)) if old_bounds.get(p) else new
        return ts is None or ts >= min(new, old)
    def flush(p):   # what the turn's settings said for p, marked once a line of the turn is judged for p
        for k, why in ((c.get("turn") or {}).get("pending") or {}).pop(p, []):
            _mark(p, k, key, why, state)
    if kind == "turn_context":
        # every project's verdict is kept with the turn, judged or not: a re-read from a moved bound, or a turn that
        # started before a bound and goes on past it, still has its watch and is marked by its first judged line
        c["turn"] = {"id": pl.get("turn_id"), "cwd": pl.get("cwd"), "watch": [], "model": pl.get("model"),
                     "pending": {}}
        c.pop("end", None)
        c.pop("closed", None)
        passed, _off, slugs, vwhy = _version_facts(vcache, c.get("cli"))
        for p, t in targets.items():
            said = []
            faults = git_reach(pl, t["pol"], t["gits"])
            if faults:
                said.append(("rollout", _("a turn could write {project}'s git: {faults}", project=p,
                                          faults="; ".join(faults[:3]))))
            elif touches(pl, t["pol"]):
                if not passed:
                    said.append(("no-pass", vwhy))
                cwd = os.path.realpath(str(pl.get("cwd") or "/nonexistent"))
                if any(_inside(cwd, os.path.realpath(r))
                       for r in [t["pol"].get("workspace"), *(t["pol"].get("write") or [])] if r):
                    c["turn"]["watch"].append(p)
                    if slugs is None or not isinstance(pl.get("model"), str) or pl["model"] not in slugs:
                        said.append(("shape", _("a turn in {project} ran model {model}, which the fence checks didn't "
                                                "drive", project=p, model=pl.get("model"))))
            if said:
                c["turn"]["pending"][p] = said
                if judged(p):
                    flush(p)
        return
    if not c.get("end") and not c.get("closed"):   # an ended turn's verdict never reopens its marks
        for p in list(((c.get("turn") or {}).get("pending") or {})):
            if p in targets and judged(p):
                flush(p)
    if kind == "response_item":
        turn = c.get("turn") or {}
        name = call_name(pl)
        if name and turn.get("watch"):
            _passed, offered, _s, _w = _version_facts(vcache, c.get("cli"))
            if offered is None or name not in offered:
                for p in turn["watch"]:
                    if judged(p):
                        _mark(p, "shape", key, _("a turn in {project} called {tool}, which the fence checks weren't "
                                                 "offered", project=p, tool=name), state)
    elif kind == "event_msg":
        t = pl.get("type")
        if t in ("task_complete", "turn_aborted") and pl.get("turn_id") and pl.get("turn_id") == (c.get("turn") or {}).get("id"):
            c["end"] = {"turn": pl["turn_id"], "at": e.get("timestamp")}
            c["turn"]["pending"] = {}   # what wasn't judged by its end never will be: it ran before the bound
        elif t == "item_completed" and isinstance(pl.get("item"), dict) and pl["item"].get("type") == "McpToolCall":
            import names
            item = pl["item"]
            err = item.get("error")
            refused = item.get("status") == "failed" and "result" not in item \
                and str((err.get("message") if isinstance(err, dict) else err) or "").startswith(MCP_REFUSED)
            if item.get("server") not in names.all("cli") and not refused:
                for p in targets:
                    if judged(p):
                        _mark(p, "shape", key, _("a Codex session called the MCP server {server}, which runs with your "
                                                 "authority", server=item.get("server")), state)


def project_config_problems(project: str) -> list[str]:
    """config_problems for a switched-on project as its rebuild judged it: its folders, and the folders its rendered
    profile is in (what the rollout scan checks each tick). Raises Unlistable when its folders can't be told."""
    import hubconf
    doc = hubconf.projects().get(project) or {}
    roots = [str(r) for r in _project_roots(project, doc)]
    rec = _rendered(project)
    return config_problems(roots, list(rec.get("folders") or {}))


INSTALLS_RESULT = "installs-scan.json"
SCAN_RESULT = "rollout-scan.json"
STALE_S = {"rollout-scan.json": 3600, "installs-scan.json": 3 * 3600}   # said in doctor past these: the rollout
# job runs every 15 minutes; the installs job hourly, after checks that may run for many minutes


def scan_installs(state=None) -> int:
    """The installs job (git-broker.md slice 6, 6c; job brunna/codex-installs, hourly): with any project switched on,
    each Codex binary on the machine with no pass of the fence checks marks `install` (keyed by digest; a machine install
    every switched-on project, a project's own that project alone), each running Codex hit by location or signature whose
    binary has no pass marks `no-pass` (open, keyed process:<digest>) on every switched-on project and is closed once it
    no longer runs, and an enumeration that can't answer marks `listing` until it does. Name, package, unresolvable and
    unreadable-signature hits are only recorded, for doctor. Nothing is listed when none is switched on. 0, or 1 when
    the projects can't be listed."""
    import conformance
    import git_broker
    import git_marks
    import hubconf
    try:
        targets = reach_targets(state)
    except OSError as e:
        print(_("the projects whose git goes through the platform can't be listed ({why})", why=e.strerror or e),
              file=sys.stderr)
        return 1
    if not targets:
        return 0
    stamp = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    problems: dict = {}
    own: dict = {p: {} for p in targets}   # a project's own folders that can't be listed hold that project alone
    answered = set()
    gaps = conformance.fence_gaps(NAME)
    passed: set = set()
    if gaps is None:
        problems["installs"] = _("Codex's installs on this machine can't be listed ({why})", why=installs_why() or "-")
    else:
        answered.add("installs")
        passed = {t["digest"] for t, g in gaps if not g and t.get("digest")}
        for t, g in gaps:
            if t.get("why"):
                if t.get("project") in own:
                    own[t["project"]][f"installs:{t['project']}"] = _("{project}'s folders can't be listed for Codex "
                                                                       "installs ({why})", project=t["project"],
                                                                       why=t["why"])
                continue
            if not g or t["kind"] == "none":
                continue
            where = t.get("path") or t.get("via") or "-"
            why = _("Codex {version} at {path} has no pass of {checks} on the platform's code as it is now ({states})",
                    version=t.get("version") or "?", path=where, checks=", ".join(sorted(g)),
                    states=", ".join(sorted(set(g.values()))))
            for p in [t["project"]] if t.get("project") else targets:
                if p in targets:
                    git_broker.mark(p, "install", f"install:{t.get('digest') or where}", why, state=state)
    procs = codex_processes([t for t, _g in gaps if t["kind"] != "none"]) if gaps is not None else None
    residual = []
    running = None   # {process key: [pids]}: a key stays while any pid that produced it still runs, whatever it is seen
    root = pathlib.Path(state or hubconf.STATE) / "git-broker"   # as now (replaced while it ran: unresolvable)
    try:
        before = json.loads((root / INSTALLS_RESULT).read_text()).get("running") or {}
        before = before if isinstance(before, dict) else {}
    except (OSError, ValueError, AttributeError):
        before = {}
    if procs is None:
        problems["processes"] = _("which processes are Codex can't be found out (the process listing failed)")
    else:
        answered.add("processes")
        running = {}
        alive = {x["pid"] for x in procs}
        for key, pids in before.items():
            still = [q for q in pids if isinstance(q, int) and q in alive] if isinstance(pids, list) else []
            if still:
                running[key] = still
        for x in procs:
            if x["why"] not in ("location", "signature"):
                residual.append(f"{os.path.basename(x['exe'] or '') or x['command'][:60]} ({x['pid']}, {x['why']})")
                continue
            try:
                d = conformance.binary_digest(x["exe"])
            except OSError:
                d = None
            key = f"process:{d or x['exe']}"
            running[key] = sorted({*running.get(key, []), x["pid"]})
            if d in passed:
                continue
            for p in targets:
                git_broker.mark(p, "no-pass", key, _("a running Codex ({exe}, {pid}) has no pass of the fence checks",
                                                    exe=x["exe"], pid=x["pid"]), open=True, state=state)
    for p in targets:
        if running is not None:
            for m in git_marks.read(p, state):
                if m["kind"] == "no-pass" and m["key"].startswith("process:") and m["open"] and m["key"] not in running:
                    git_marks.close(p, m["key"], ended=stamp, state=state)
        mine = {**problems, **own[p]}
        for src, why in mine.items():
            git_broker.mark(p, "listing", src, why, state=state)
        git_broker.clear_marks(p, None, answered=(answered | {f"installs:{p}"}) - set(mine), state=state)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    hubconf.write_atomic(root / INSTALLS_RESULT, json.dumps({"at": stamp, "problems": sorted(problems),
                                                             "residual": residual,
                                                             "running": running if running is not None else before}))
    return 0


def broker_doctor(projects: list[str], state=None) -> list[tuple[str, str, str | None]]:
    """Doctor's Codex rows for the switched-on projects (git-broker.md slice 6, 6c): each project's config problems, the
    age of the last rollout scan and installs enumeration (older than an hour is bad), the processes only listed, and
    the residuals no scan sees. [(level, text, fix)]."""
    import time

    import hubconf
    out = []
    for p in projects:
        try:
            cfg = project_config_problems(p)
        except Exception as e:   # noqa: BLE001 (said)
            cfg = [f"{type(e).__name__}: {e}"[:200]]
        for why in cfg:
            out.append(("bad", _("{project}: Codex's config: {why}", project=p, why=why), None))
    root = pathlib.Path(state or hubconf.STATE) / "git-broker"
    for f, job in ((SCAN_RESULT, "brunna/codex-rollouts"), (INSTALLS_RESULT, "brunna/codex-installs")):
        try:
            got = json.loads((root / f).read_text())
            import git_marks
            at = git_marks.when(got.get("at"))
            age = time.time() - at.timestamp() if at else None
        except (OSError, ValueError, AttributeError):
            got, age = {}, None
        if age is None or age > STALE_S[f]:
            out.append(("bad", _("the job {job} hasn't finished a run in {hours}h, so Codex's turns and installs aren't "
                                 "being judged for the switched-on projects", job=job, hours=STALE_S[f] // 3600),
                        f"brunna run {job}"))
        for x in got.get("residual") or []:
            out.append(("warn", _("a program that may be Codex runs and can't be judged by its binary: {who}", who=x),
                        None))
    out.append(("info", _("not seen by the scans: a CODEX_HOME set for one command only, codex exec --ephemeral (it "
                          "writes no rollout), and the binary a resumed thread runs on (its rollout keeps the version "
                          "that created it)"), None))
    return out


# What a turn's settings (turn_context) record of the network: on 0.172 only `network: "enabled"` and network_access, no
# field that shows the proxy on, the unix_sockets entry or the domains (docs/design/git-broker.md, M29). With the proxy
# off a session reaches every socket and the whole network (M14), and the git fence of a project whose git goes through
# the platform leans on the proxy's socket rule, so its Codex sessions aren't confined until a version records it (the
# owner's decision 4, 12-04: not recorded means not confined). It must not become True before switch state lands
# (git-broker.md, "Switch state"): until then nothing tells a session started before the switch from one after it
TURN_SHOWS_PROXY = False


def proxy_unrecorded(project: str, state: str | None = None) -> str | None:
    """Why a Codex session of this project isn't confined by what a turn records of the network (above), for a project
    whose git goes through the platform (its switch record: git_broker.switch_state, the source every confinement rule
    reads, r6 S6; state: as confinement read it once); None for any other project, whose sessions the other checks decide.
    A switch state that can't be told refuses, said."""
    if TURN_SHOWS_PROXY:
        return None
    try:
        off = (state if state is not None else _switch(project)) == _git_broker().OFF
    except Exception as e:   # noqa: BLE001 (can't be told: not confined, and said)
        return _("whether {project}'s git goes through the platform can't be read ({why})", project=project,
                 why=type(e).__name__)
    if off:
        return None
    return _("Codex records no sign of its network proxy in a turn's settings, so a session that turned it off can't be "
             "told apart: {project}'s git goes through the platform, and its Codex sessions count as confined only once "
             "Codex records it", project=project)


def _below_plainly(folder: str, cwd: str) -> bool:
    """Whether cwd is folder or below it with no .git (a repo's folder or a gitfile: a nested repo, a submodule, a linked
    worktree) at cwd or between them: such a folder is a session folder of its own, which doesn't load folder's file
    (M22)."""
    top, here = os.path.realpath(folder), os.path.realpath(cwd)
    while here != top:
        if os.path.lexists(os.path.join(here, ".git")):
            return False
        up = os.path.dirname(here)
        if up == here:
            return False
        here = up
    return True


def _profile_of(project: str, sha: str | None) -> dict | None:
    import runtime_ports
    import tomllib
    text = runtime_ports.rendered_session_text(project, NAME, sha or "")
    try:
        got = tomllib.loads(text or "")["permissions"][SESSION_PROFILE]["filesystem"]
    except (ValueError, KeyError, TypeError):
        return None
    return got if isinstance(got, dict) else None


def confinement(project: str, ws, cwd, raw: str | None = None, version: str | None = None,
                exe: str | None = None) -> tuple[bool | None, str | None]:
    """runtime_ports.session_confinement for Codex: (True, None) confined; (False, why) not; (None, None) not known yet
    (the hook's turn isn't in the rollout: nothing is told or recorded for it, S7). The static check (on disk), then
    the session's version (S9; exe: the binary it runs, else found from this process's ancestors), then the hook's own
    turn (S7, D6: a session the owner overrode by flag isn't served).
    For a project switched on (git-broker.md "Confined"): the session's folder is the rendered folder or plainly below
    it (no .git between, _below_plainly); with no turn yet, the folder's current file must carry the `fenced` mark; a
    turn counts only against a text that carries it; a turn matching a text of the pre-switch set is refused naming it
    (a session started before the switch), any other the generic TurnRefusal."""
    import runtime_ports
    try:   # read once: every rule below judges the same state (a `git-broker off` between two reads opens nothing)
        state = _switch(project)
    except Exception as e:   # noqa: BLE001 (can't be told: not confined, and said)
        return False, _("whether {project}'s git goes through the platform can't be read ({why})", project=project,
                        why=type(e).__name__)
    # the hook's own turn first, for every switched-on project it could write (git-broker.md slice 6: the alert)
    why = turn_reach(project, raw) or proxy_unrecorded(project, state) or unconfined(project, state) \
        or static_confinement(project, ws, cwd) or version_confinement(version, project, exe, state)
    if why:
        return False, why
    rec = _rendered(project)
    folder = next(f for f in rec["folders"] if (os.path.realpath(cwd) + "/").startswith(os.path.realpath(f) + "/"))
    switched = state != _git_broker().OFF
    if switched and "fenced" not in rec:   # a record from before the mark: wait for a render, never a session's mark
        return False, _("{project}'s session files haven't been rendered with the fence mark yet "
                        "(render-project-settings)", project=project)
    fenced = set(rec.get("fenced") or [])
    current = rec["folders"][folder].get(SESSION_CONFIG)
    if switched and not _below_plainly(folder, cwd):
        return False, _("this folder is a repo or worktree of its own inside {project}, which loads no profile the "
                        "platform rendered", project=project)
    tc, why = _turn_context(raw)
    if why:
        return False, why
    if tc is not None and switched:   # the turn's own folder too: turn_problems lets it write there
        tcwd = os.path.realpath(str(tc.get("cwd") or "/nonexistent"))
        if not (tcwd + "/").startswith(os.path.realpath(folder) + "/") or not _below_plainly(folder, tcwd):
            return False, runtime_ports.TurnRefusal(_(
                "this session's turn ran in {folder}, which isn't {project}'s rendered folder or plainly below it",
                folder=tcwd, project=project))
    if tc is None:
        try:
            hook = json.loads(raw or "{}") or {}
        except ValueError:
            hook = {}
        if isinstance(hook, dict) and hook.get("turn_id"):
            return None, None
        if switched and current not in fenced:
            return False, _("the profile in this folder doesn't hold {project}'s git fence yet (render-project-settings)",
                            project=project)
        return True, None
    # the file as it is, and the texts written before it (a session keeps the profile it started with across a routine
    # re-render: a project onboarded changes every other one's denies); for a switched-on project only fenced ones
    shas = list(dict.fromkeys([current, *((rec.get("history") or {}).get(folder) or [])]))
    if switched:
        shas = [x for x in shas if x in fenced]
    bad = None
    for sha in shas:
        rendered = _profile_of(project, sha)
        if rendered is None:
            continue
        got = turn_problems(tc, rendered)
        if not got:
            return True, None
        bad = bad or got
    if switched:
        for sha in runtime_ports.rendered_prefence(project, NAME):
            rendered = _profile_of(project, sha)
            if rendered is not None and not turn_problems(tc, rendered):
                return False, runtime_ports.PreSwitch(_(
                    "this session started before {project} was switched on, under a profile without its git fence: "
                    "start a new session (one resumed from it stays unserved)", project=project))
    if bad is None and switched and not shas:   # no text it may have started under holds the fence: the generic refusal
        return False, runtime_ports.TurnRefusal(_(
            "this session's turn ran under no profile holding {project}'s git fence", project=project))
    if bad is None:
        return False, _("the rendered profile can't be read")
    return False, runtime_ports.TurnRefusal("; ".join(bad))


# ---------- the binary: the one under check, else the store's checked copy (Step 1; distribution below) ----------
_CHECKED: str | None = None


def check_binary(path: str | None) -> None:
    """For bin/conformance.py's child alone: this process's runs use the binary under check (in process, never from the
    environment: nothing a project hands a run chooses which binary runs)."""
    global _CHECKED
    _CHECKED = str(path) if path else None


def _store() -> pathlib.Path:
    import hubconf
    return hubconf.runtimes_dir() / NAME


NO_COPY = ("no checked copy of Codex yet: the nightly brunna/update-runtimes makes one once Codex runs the platform's "
           "work (a judgment point pinned to it, a provider with impl codex, or runtime.default), after the checks that "
           "need your login have run")


def checked_copy() -> tuple:
    """(the store's current copy, None) once this process holds it and it is still what was checked, or (None, why not).
    In a conformance check the copy under check counts: (None, None). Nothing falls back to the codex on PATH."""
    if _CHECKED:
        return None, None
    import runtime_store
    try:
        e, why = runtime_store.held(NAME)
    except (OSError, ValueError) as err:
        return None, _("the store of checked copies of Codex can't be read: {error}", error=getattr(err, "strerror", None) or err)
    if e is None:
        return None, _(NO_COPY)
    return (None, why) if why else (e, None)


def _run_copy() -> tuple:
    """(the executable, its store entry) for one run, resolved once, held and verified; in a conformance check (the binary
    under check, None). Raises NoCheckedCopy."""
    if _CHECKED:
        return _CHECKED, None
    import runtime_ports
    e, why = checked_copy()
    if e is None:
        raise runtime_ports.NoCheckedCopy(why)
    return str(e.exe), e


def binary() -> str:
    """The codex a platform run (or a check) starts: the one under check in a conformance child, else the store's current
    copy, held and verified. Never one on PATH: with no checked copy this raises NoCheckedCopy."""
    return _run_copy()[0]


_VERSION_LINE = re.compile(r"^codex-cli (\d+\.\d+\.\d+(?:-[0-9A-Za-z.]+)?)\s*$")


def version_of(exe, env: dict | None = None) -> str | None:
    """The version this codex says it is (`codex --version`: "codex-cli X.Y.Z"), or None. env: the environment to run it
    in (a throwaway world's). The user's npm copy is a node script and its node is beside it, which a service's PATH
    doesn't have: unread, the nightly job took it for no copy and installed it again every night."""
    import subprocess
    env = dict(os.environ if env is None else env)
    env["PATH"] = os.pathsep.join(x for x in (env.get("PATH") or os.defpath, os.path.dirname(str(exe))) if x)
    try:
        r = subprocess.run([str(exe), "--version"], capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
                           env=env)
    except (OSError, subprocess.SubprocessError):
        return None
    import runtime_ports
    m = _VERSION_LINE.match(r.stdout.strip())
    # the platform's one version grammar (runtime_ports.checkable_version): a pre-release isn't one it records
    return m.group(1) if r.returncode == 0 and m and runtime_ports.checkable_version(m.group(1)) else None


# runtime_ports.folder_git_unknown: known, and it does (B1). A platform run is refused wherever a sandboxed project
# writes the git config (folder_refusal, _run_folder); a fork of a person's session in one that isn't sandboxed runs it as
# that session did (fork_folder_refusal), and doctor's rows on sandboxed projects' sessions say what that leaves
FOLDER_GIT_HELD = True
FOLDER_GIT_CHECK = "session-folder-git"   # conformance_codex's check of B1


GIT_CHECKS = ("session-turn-git", FOLDER_GIT_CHECK)   # conformance_codex's checks of B1, newest first


def unconfined(project: str | None = None, state: str | None = None) -> str | None:
    """Why no Codex session in a sandboxed project is confined, whatever the platform renders (the owner, 12-01: until the
    git broker's fence is in effect): Codex runs git as you in the session's folder, outside its tool sandbox, and the
    project's git config can run programs through it (B1). Claude Code's own git in the folder is switched off
    (NO_FOLDER_GIT); Codex has no such switch. The newest recorded probe of it is named once there is one (review N4).
    On a system whose Codex sandbox isn't measured, that comes first (M10).
    With a project (git-broker.md "Confined", slice 5): None for one its switch record says is rebuilt, on macOS (its
    sessions can't write the git dir the rebuild made, git-fence; nor plant what B1 runs); B1's reason, with the
    switch's state, for any other. With none, the runtime-wide word, B1's, for sessions_confined and unconfined_reason:
    some sandboxed project may always be one not switched on."""
    import sys as _sys
    if _sys.platform != "darwin":
        return _("Codex's own sandbox isn't measured on this system (runtime-codex.md, M10)")
    if project is not None:
        gb = _git_broker()
        state = state if state is not None else _switch(project)
        if state == gb.REBUILT:
            import git_marks   # something may have written its git dir: what B1 runs may be planted (slice 6)
            marks = git_marks.reason(project)
            if marks:
                return _("{project} is marked: {marks}; its Codex sessions count as confined again once a clean scan of "
                         "its git dir clears the marks (brunna git-broker marks {project})", project=project,
                         marks=marks)
            try:
                mcp = mcp_problems()   # a server added after the switch (second review S8)
            except Exception as e:   # noqa: BLE001 (on the hook path: can't be told is not confined)
                mcp = [_("Codex's config can't be read ({why})", why=f"{type(e).__name__}: {e}"[:200])]
            return _("{project}'s Codex sessions could call an MCP server that runs with your authority: {problems}",
                     project=project, problems="; ".join(mcp[:3])) if mcp else None
        base = unconfined()
        if state == gb.NOT_REBUILT:
            return _("{why}; {project} is switched on but not rebuilt yet (brunna git-broker rebuild {project})",
                     why=base, project=project)
        if state == gb.MISMATCH:
            return _("{why}; {project}'s switch record doesn't match its folders: rebuild it (brunna git-broker rebuild "
                     "{project})", why=base, project=project)
        return base
    import hubconf
    newest = None
    folder = hubconf.STATE / "runtime-conformance" / NAME
    for f in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        try:
            doc = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        if isinstance(doc, dict) and str(doc.get("at", "")) > str((newest or {}).get("at", "")):
            newest = doc
    why = _("Codex runs git as you in the session's folder, and the project's git config can run programs through it; "
            "its sessions count as confined only once the git broker's fence is in effect (runtime-codex.md, B1)")
    checks = (newest or {}).get("checks") or {}
    seen = next(((c, checks[c]) for c in GIT_CHECKS if isinstance(checks.get(c), dict) and checks[c].get("state")), None)
    if seen:
        return _("{why} ({check} on {version}: {state})", why=why, check=seen[0], version=newest.get("version"),
                 state=seen[1].get("state"))
    return why


# ---------- lifecycle ----------

def _hook_input(raw: str) -> tuple[dict | None, str | None]:
    """(the hook's JSON, None) or (None, why it can't be used); empty input is no session, not a fault."""
    if not (raw or "").strip():
        return None, None
    try:
        data = json.loads(raw)
    except ValueError:
        return None, "not_json"
    if not isinstance(data, dict):
        return None, "not_an_object"
    if not data.get("session_id"):
        return None, "no_session_id"
    if not isinstance(data["session_id"], str):
        return None, "session_id_not_text"
    if not data.get("cwd"):
        return None, "no_cwd"
    if not isinstance(data["cwd"], str):
        return None, "cwd_not_text"
    return data, None


def unusable(event: str, raw: str) -> str | None:
    data, why = _hook_input(raw)
    if why or data is None:
        return why
    return None if event in EVENTS_MAPPED else "not_mapped"


def parse_event(event: str, raw: str):
    from runtime_ports import HubEvent
    data = _hook_input(raw)[0]
    if data is None or event not in EVENTS_MAPPED:
        return None
    if event == "tool_used":
        ti = data.get("tool_input") if isinstance(data.get("tool_input"), dict) else {}
        command = ti.get("command") if data.get("tool_name") == "Bash" else ""
        return HubEvent(event, data["session_id"], data["cwd"], command=command if isinstance(command, str) else "")
    return HubEvent(event, data["session_id"], data["cwd"])


def inject(event: str, text: str) -> str:
    """Always the JSON form: plain stdout that looks like JSON fails a SessionStart hook (0.169 parse_completed)."""
    if not text or event not in ("session_start", "prompt", "tool_used"):
        return ""
    return json.dumps({"hookSpecificOutput": {"hookEventName": _HOOK_NAME[event], "additionalContext": text}},
                      ensure_ascii=False)


def deny(event: str, reason: str) -> str:
    return ""   # no event of it is one the platform blocks (open_session_attempt isn't mapped)


def install_lifecycle(workspace, check: bool = False) -> bool:
    """Nothing per project (r2 B1): hub-event install runs at every session start and render-project-settings every 15
    minutes, and a user-level change waits for the owner (`brunna user-settings --install --runtime codex`)."""
    return False


def remove_lifecycle(workspace, check: bool = False) -> bool:
    return False   # none per project; the user-level ones go with user_cleanup


# ---------- sessions ----------

# the executable itself (argv[0], a path with no spaces): an argument naming codex is no Codex process
_SESSION_PROCESS = re.compile(r"^(?:\S*/)?codex(?:\s|$)")
# `codex [options] exec|e …`: an option's value may follow it (`-m o3`, `-c k=v`); the first word that isn't one is the
# subcommand
_HEADLESS = re.compile(r"^(?:\S*/)?codex(?:\s+-{1,2}[^\s=]+(?:=\S*|\s+(?!-)(?!(?:exec|e)(?:\s|$))\S+)?)*\s+(?:exec|e)(?:\s|$)")
_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def session_process(command: str) -> bool:
    """Whether a process with this command line is Codex's (runtime_ports.current_session's ancestor walk; session_pid)."""
    return bool(_SESSION_PROCESS.search(command or ""))


def current_session(env) -> str | None:
    """Codex puts the thread's id in every tool shell's environment (M6; 0.169 exec_env.rs). With a Claude id in the same
    environment (the daemon's can carry one, M6/M7) the nearest ancestor decides (runtime_ports.current_session), and a
    Codex process is nearer than any session that started it."""
    sid = env.get("CODEX_THREAD_ID")
    return sid if isinstance(sid, str) and sid else None


def inside_own_sandbox(env) -> bool:
    """Whether this process is a command Codex's own sandbox runs (runtime_ports.current_session's word when the process
    table can't be read, which that sandbox refuses): Codex sets CODEX_SANDBOX in it."""
    return bool(env.get("CODEX_SANDBOX"))


def session_pid(env, ancestors=None) -> int | None:
    """The process the session runs in, as its hook sees it: the nearest ancestor that is Codex's (the hook's parent was the
    native codex process, measured on 0.169; under the Desktop app or a TUI, the shared daemon, M7). The environment
    doesn't name it."""
    import runtime_ports
    for pid, cmd in (ancestors if ancestors is not None else runtime_ports.ancestors()):
        if session_process(cmd):
            return pid
    return None


EXEC_ORIGINATOR = "codex_exec"   # session_meta.originator of a `codex exec` run (M4; sessions_codex.NOT_A_PERSON)


META_LINE_MAX = 16 << 20   # a session_meta line carries the base instructions; longer than this isn't read


def _session_meta(raw: str | None) -> dict | None:
    """The session_meta payload of the rollout the hook input's transcript_path names, only when:
    - that file is a rollout in this user's Codex home (sessions/ or archived_sessions/, both sides resolved, so a
      linked sessions folder works and `sessions/../..` doesn't; every sandbox denies the home), a file elsewhere being a
      transcript anyone may have written;
    - its session id is the hook's (session_id).
    None when it can't be read."""
    try:
        hook = json.loads(raw or "{}") or {}
        path, sid = hook.get("transcript_path"), hook.get("session_id")
        if not isinstance(path, str) or not re.fullmatch(r"rollout-[^/]*\.jsonl", os.path.basename(path)):
            return None
        real, home = pathlib.Path(os.path.realpath(path)), codex_home()
        if not any(real.is_relative_to(os.path.realpath(home / d)) for d in ("sessions", "archived_sessions")):
            return None
        with open(real, errors="replace") as fh:
            line = fh.readline(META_LINE_MAX)
        meta = (json.loads(line or "null") or {}).get("payload") or {}
    except (OSError, ValueError, AttributeError, TypeError):
        return None
    if not isinstance(meta, dict) or not isinstance(sid, str) or sid not in (meta.get("session_id"), meta.get("id")):
        return None
    return meta


DAEMON_RELEASE = re.compile(r"(\d+\.\d+\.\d+)-[^/]+")   # packages/<pkg>/releases/<version>-<target>/
PACKAGE = "@openai/codex"


def version_at(exe: pathlib.Path) -> tuple:
    """(version, build) from the real path of the codex a session's process runs, read as files, never by running it:
    - the app-server daemon's copy, <codex home>/packages/<pkg>/releases/<version>-<target>/…: the folder's name (the
      daemon updates itself; measured 11-14);
    - nvm's global copy, …/lib/node_modules/@openai/codex/…: that package's package.json.
    Anything else is (UNREADABLE, None)."""
    import hubconf
    import runtime_ports
    no = (runtime_ports.UNREADABLE, None)
    try:
        store = pathlib.Path(os.path.realpath(_store()))
        if store in exe.parents:   # a copy of the store's: <runtimes>/codex/<version>/…
            v = exe.relative_to(store).parts[0]
            return (v, None) if runtime_ports.checkable_version(v) and len(exe.relative_to(store).parts) > 1 else no
        home = pathlib.Path(os.path.realpath(codex_home()))
        if (home / "packages") in exe.parents:
            parts = exe.relative_to(home / "packages").parts
            if len(parts) > 3 and parts[1] == "releases" and (m := DAEMON_RELEASE.fullmatch(parts[2])) \
                    and runtime_ports.checkable_version(m[1]):
                return m[1], None
            return no
        versions = pathlib.Path(os.path.realpath(hubconf.nvm_dir() / "versions" / "node"))
        if versions in exe.parents:
            parts = exe.relative_to(versions).parts
            tail = ("lib", "node_modules", *PACKAGE.split("/"))
            if len(parts) > 1 + len(tail) and parts[1:1 + len(tail)] == tail:
                pkg = json.loads(versions.joinpath(parts[0], *tail, "package.json").read_text())
                v = pkg.get("version") if isinstance(pkg, dict) and pkg.get("name") == PACKAGE else None
                return (v, None) if runtime_ports.checkable_version(v) else no
    except (OSError, ValueError):
        return no
    return no


ROLLOUT_BUILD = "rollout"   # the build field of a version read from the rollout, not from the running process


def session_version(pid, raw: str | None = None) -> tuple | None:
    """(version, build) of the Codex that runs this session: the running process's (session_pid: the daemon under the
    Desktop app and the TUIs, the native codex under exec; version_at), which a daemon that updated itself under a
    resumed thread changes (review B1). When that can't be read, the rollout's session_meta.cli_version (raw: the hook's
    input), marked build "rollout": the version that created the thread, which a resumed one keeps."""
    import runtime_ports
    real = runtime_ports.process_path(pid)
    got = version_at(pathlib.Path(real)) if real else (runtime_ports.UNREADABLE, None)
    if runtime_ports.checkable_version(got[0]):
        return got
    v = (_session_meta(raw) or {}).get("cli_version")
    return (v, ROLLOUT_BUILD) if runtime_ports.checkable_version(v) else got


def _a_programs(meta: dict) -> bool:
    """A program's run (`codex exec`), not a session of a person's. A fork made of one in the app (show_session) keeps the
    originator and has the app's source (measured 12-29): that one is a person's."""
    return meta.get("originator") == EXEC_ORIGINATOR and meta.get("source") not in ("vscode", "cli")


def _origin(raw: str | None) -> dict | None:
    """The session_meta of the session's rollout (its first line), when it names its originator, from the hook input's transcript_path;
    None when it can't be read. Only a rollout file's first line is read."""
    try:
        path = (json.loads(raw or "{}") or {}).get("transcript_path")
        if not isinstance(path, str) or not re.fullmatch(r"rollout-[^/]*\.jsonl", os.path.basename(path)):
            return None
        with open(path, errors="replace") as fh:
            meta = (json.loads(fh.readline(1 << 20) or "null") or {}).get("payload") or {}
    except (OSError, ValueError, AttributeError, TypeError):
        return None
    o = meta.get("originator") if isinstance(meta, dict) else None
    return meta if isinstance(o, str) and o else None


def person_session(pid: int, env, raw: str | None = None) -> bool:
    """A session a person works in: not `codex exec` (a script's or the platform's run, as Claude's -p). What the session's
    rollout says (raw: the hook's input, with its transcript_path) decides; its process's command line when that can't be
    read."""
    meta = _origin(raw)
    if meta is not None:
        return not _a_programs(meta)
    import runtime_ports
    cmd = runtime_ports._parent_and_command(pid)[1]
    return bool(cmd) and not _HEADLESS.search(cmd)


def live_sessions() -> set[str]:
    """The sessions its hooks recorded whose process runs and that had a hook within SESSION_STALE_S (runtime_ports'
    running_records). Raises runtime_ports.SessionsUnknown when that can't be looked up."""
    import runtime_ports
    return runtime_ports.recorded_sessions(NAME)


def alive(sid: str | None) -> bool:
    import runtime_ports
    try:
        return bool(sid) and sid in live_sessions()
    except runtime_ports.SessionsUnknown:
        return bool(sid)   # can't tell: not gone


def rollout(sid: str) -> pathlib.Path | None:
    """The session's rollout file (M4): sessions/YYYY/MM/DD/rollout-<time>-<id>.jsonl, or an archived one."""
    if not isinstance(sid, str) or not _ID.match(sid):
        return None
    home = codex_home()
    hits = [f for d in ("sessions", "archived_sessions") if (home / d).is_dir()
            for f in (home / d).rglob(f"rollout-*-{sid}.jsonl")]
    return max(hits, key=lambda p: p.stat().st_mtime) if hits else None


def session_origin(sid: str) -> str | None:
    """The folder Codex recorded for this session when a person started it (its rollout's session_meta cwd), resolved:
    where a fork of it is bound (Step 3 r4, the blind review's B1: `exec fork <id>` finds an id anywhere in the user's
    home, and the id a letter names can be any). None when the rollout can't be read, isn't this session's, or is a
    program's run (`codex exec`)."""
    f = rollout(sid)
    if not f:
        return None
    try:
        with open(f, errors="replace") as fh:
            meta = (json.loads(fh.readline(META_LINE_MAX) or "null") or {}).get("payload") or {}
    except (OSError, ValueError, AttributeError, TypeError):
        return None
    if not isinstance(meta, dict) or sid not in (meta.get("session_id"), meta.get("id")) \
            or meta.get("originator") == EXEC_ORIGINATOR or meta.get("forked_from_id"):
        return None
    cwd = meta.get("cwd")
    return os.path.realpath(cwd) if isinstance(cwd, str) and os.path.isabs(cwd) else None


LAST_CHARS = 500              # how much of a session's last reply session_summary gives, as Claude Code's wait keeps
CHUNK_BYTES = 1 << 20         # a rollout is read from its end in chunks of this, until the turn event looked for
MAX_BACK_BYTES = 64 << 20     # and no further back than this: a long session's file is large
STALE_BUSY_S = 6 * 3600     # a turn this long without a line written is one whose process went away
TURN_START = ("task_started",)
TURN_END = ("task_complete", "turn_aborted")


def _lines_backwards(fh):
    """The file's lines, last first, read from its end in CHUNK_BYTES, no further back than MAX_BACK_BYTES."""
    end = fh.seek(0, os.SEEK_END)
    pos, rest = end, b""
    while pos > 0 and end - pos < MAX_BACK_BYTES:
        step = min(CHUNK_BYTES, pos)
        pos -= step
        fh.seek(pos)
        block = fh.read(step) + rest
        lines = block.split(b"\n")
        rest = lines[0]   # cut by the chunk's start: completed by the next one back
        for raw in reversed(lines[1:]):
            yield raw.decode("utf-8", errors="replace")
    if pos == 0 and rest:
        yield rest.decode("utf-8", errors="replace")


def _turn_events(sid: str):
    """The session's turn events, newest first: (type, payload) of each event_msg among TURN_START and TURN_END, read from
    the end of its rollout. None when there is no rollout; OSError when it can't be read."""
    f = rollout(sid)
    if not f:
        return None
    with open(f, "rb") as fh:
        for line in _lines_backwards(fh):
            if '"event_msg"' not in line:
                continue
            try:
                o = json.loads(line)
            except ValueError:
                continue
            p = o.get("payload") if isinstance(o, dict) else None
            if o.get("type") == "event_msg" and isinstance(p, dict) and p.get("type") in (*TURN_START, *TURN_END):
                yield p["type"], p


def session_status(sid: str) -> str:
    """runtime_ports.session_status from the session's rollout: a turn started and not ended is busy, else idle (a session
    with no turn yet included); no rollout found is unknown, one that can't be read unlisted. A turn killed with its
    process leaves no end, so a session whose rollout was last written more than STALE_BUSY_S ago reads idle: what isn't
    running can't be busy. A version whose session-status check failed is unlisted, as Claude Code's (runtime_ports)."""
    import time
    import runtime_ports
    f = rollout(sid)
    if not f:
        return "unknown"
    try:
        last = next(_turn_events(sid), None)
        stale = time.time() - f.stat().st_mtime > STALE_BUSY_S
    except OSError:
        return "unlisted"
    status = "busy" if last and last[0] in TURN_START and not stale else "idle"
    v = runtime_ports.session_version(runtime_ports.qualify(NAME, sid))
    if v and runtime_ports.checkable_version(v.get("version")) \
            and runtime_ports.check_state(NAME, v["version"], runtime_ports.STATUS_CHECK) == "fail":
        return "unlisted"
    return status


def session_summary(sid: str) -> str | None:
    """runtime_ports.session_summary: the end of the session's last finished reply (task_complete's last_agent_message);
    None when it has none, or its rollout can't be found or read. Only a project whose privacy label lets it is asked
    (mailbox_route.text_allowed)."""
    if not rollout(sid):
        return None
    try:
        for kind, p in _turn_events(sid):
            if kind == "task_complete" and isinstance(p.get("last_agent_message"), str) and p["last_agent_message"]:
                return p["last_agent_message"][-LAST_CHARS:]
    except OSError:
        return None
    return None


def context_size(sid: str) -> int | None:
    """How much context the session had at its last model call: its last token_count event's last_token_usage
    (input + output). The format is M4's (0.165); 0.169 wrote none without a model call, so it is unmeasured there."""
    f = rollout(sid)
    if not f:
        return None
    try:
        lines = f.read_text(errors="replace").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        if '"token_count"' not in line:
            continue
        try:
            p = json.loads(line).get("payload") or {}
        except (ValueError, AttributeError):
            continue
        u = ((p.get("info") or {}).get("last_token_usage") or {}) if p.get("type") == "token_count" else {}
        if isinstance(u.get("input_tokens"), int):
            return int(u["input_tokens"]) + int(u.get("output_tokens") or 0)
    return None


def unrecorded(since_s: int = 3600, now: float | None = None) -> list[str]:
    """Sessions a person ran in the last since_s (their rollout changed) that have no record: their hooks didn't run, being
    absent, untrusted or modified, which Codex skips without a word (M2). Left out: a program's run (`codex exec`), a
    branch call's session the platform put in the user's list until someone goes on in it (show_session: no hook runs
    before a turn does), a session in no onboarded project or in a sandboxed one (the hooks record neither), and one that
    ended on record (its end leaves <session>.ended, runtime_ports.SESSION_ENDED)."""
    import time
    import hubconf
    now = time.time() if now is None else now
    import datetime
    out, base = [], codex_home() / "sessions"
    days = {datetime.date.fromtimestamp(t) for t in (now, now - since_s)}   # rollouts are filed by their local start day
    found = [f for d in sorted(days) for f in (base / f"{d:%Y/%m/%d}").glob("rollout-*.jsonl")]
    for f in found:
        try:
            if now - f.stat().st_mtime > since_s:
                continue
            with f.open(errors="replace") as fh:
                meta = (json.loads(fh.readline() or "null") or {}).get("payload") or {}
        except (OSError, ValueError, AttributeError):
            continue
        sid = meta.get("session_id") or meta.get("id")
        if not isinstance(sid, str) or not _ID.match(sid) or _a_programs(meta):
            continue
        if meta.get("originator") == EXEC_ORIGINATOR and _turn_ran(f) is False:   # shown, and nobody wrote in it yet
            continue
        cwd = meta.get("cwd")
        if not isinstance(cwd, str) or not cwd or not _served_folder(cwd):
            continue
        import runtime_ports
        key = runtime_ports.qualify(NAME, sid)
        if not any((p := hubconf.session_file(key, s)) and p.exists() for s in (runtime_ports.SESSION_RECORD,
                                                                                  runtime_ports.SESSION_VERSION,
                                                                                  runtime_ports.SESSION_ENDED)):
            out.append(sid)
    return out


# ---------- wake (runtime_ports' wake port; docs/design/runtime-codex.md, Step 3 r4) ----------
# Asked of the user's daemon over its control socket, never of a record: the daemon loads a thread while a client is
# subscribed and unloads it 60 s after the last one left (M11; 60-65 s measured 12-01), and a message queued on a loaded
# thread starts a turn at once. Nothing in the protocol says whether a client is attached (the 60 s window: doctor says so).

WAKE_MIN_VERSION = "0.172.0"   # the unload and SessionEnd were measured there (M11)
DAEMON_SOCKET = ("app-server-control", "app-server-control.sock")
DAEMON_TIMEOUT_S = 5
WAKE_ID = "brunna-wake-"       # the clientUserMessageId prefix of a wake's queued message
LOADED = ("idle", "active")    # thread/read statuses of a loaded thread


class DaemonError(Exception):
    """The daemon answered with an error, or not as its protocol says (the message is the daemon's, never a letter's)."""


class _Daemon:
    """One JSON-RPC connection to Codex's app-server daemon: WebSocket text frames over its unix socket (M11), standard
    library only. Every read is bounded by the socket's timeout."""

    def __init__(self, path: str, timeout: float | None = None):
        import base64
        import socket
        self.s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.s.settimeout(DAEMON_TIMEOUT_S if timeout is None else timeout)
        try:
            self.s.connect(path)
            key = base64.b64encode(os.urandom(16)).decode()
            self.s.sendall((f"GET / HTTP/1.1\r\nHost: localhost\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
            buf = b""
            while b"\r\n\r\n" not in buf:
                chunk = self.s.recv(4096)
                if not chunk or len(buf) > 65536:
                    raise DaemonError("the daemon closed the connection during the handshake")
                buf += chunk
            head, _sep, self.buf = buf.partition(b"\r\n\r\n")
            if b" 101 " not in head.split(b"\r\n", 1)[0] + b" ":
                raise DaemonError("the daemon refused the WebSocket handshake")
        except BaseException:
            self.s.close()
            raise
        self.next_id = 0
        self.until: float | None = None   # time.monotonic() past which nothing more is read, whatever keeps coming

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self) -> None:
        try:
            self.s.close()
        except OSError:
            pass

    def _send(self, op: int, data: bytes) -> None:
        import struct
        n = len(data)
        head = bytes([0x80 | op]) + (bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack(">H", n)
                                     if n < 65536 else bytes([0x80 | 127]) + struct.pack(">Q", n))
        mask = os.urandom(4)
        self.s.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def _need(self, n: int) -> bytes:
        while len(self.buf) < n:
            import time
            if self.until is not None and time.monotonic() > self.until:
                raise DaemonError("no answer in time")
            chunk = self.s.recv(65536)
            if not chunk:
                raise DaemonError("the daemon closed the connection")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    MAX_MESSAGE = 16 << 20

    def _message(self) -> dict:
        import struct
        parts, size = [], 0
        while True:
            b0, b1 = self._need(2)
            op, n = b0 & 0x0F, b1 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._need(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._need(8))[0]
            size += n
            if size > self.MAX_MESSAGE:
                raise DaemonError("a message from the daemon is too large")
            mask = self._need(4) if b1 & 0x80 else None
            data = self._need(n)
            if mask:
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
            if op == 0x8:
                raise DaemonError("the daemon closed the connection")
            if op == 0x9:
                self._send(0xA, data)
                continue
            if op == 0xA:
                continue
            parts.append(data)
            if b0 & 0x80:
                try:
                    msg = json.loads(b"".join(parts).decode())
                except ValueError:
                    raise DaemonError("the daemon sent what isn't JSON") from None
                if not isinstance(msg, dict):
                    raise DaemonError("the daemon sent what isn't a JSON-RPC message")
                return msg

    def call(self, method: str, params: dict) -> dict:
        """The result of one request; DaemonError for an error answer. Notifications meanwhile are skipped, and a request
        from the daemon is refused."""
        import time
        self.next_id += 1
        mine = self.next_id
        self._send(0x1, json.dumps({"jsonrpc": "2.0", "id": mine, "method": method, "params": params}).encode())
        end = time.monotonic() + self.s.gettimeout()
        while time.monotonic() < end:
            m = self._message()
            if m.get("id") == mine and "method" not in m:
                if "error" in m:
                    err = m["error"] if isinstance(m["error"], dict) else {}
                    raise DaemonError(f"{method}: {str(err.get('message') or 'error')[:200]}")
                res = m.get("result")
                return res if isinstance(res, dict) else {}
            if "method" in m and "id" in m:
                self._send(0x1, json.dumps({"jsonrpc": "2.0", "id": m["id"],
                                            "error": {"code": -32601, "message": "not handled"}}).encode())
        raise DaemonError(f"{method}: no answer in time")


def daemon_socket() -> str | None:
    """The user's daemon's control socket, resolved (the link's own path can be too long to connect to), or None."""
    p = codex_home().joinpath(*DAEMON_SOCKET)
    if not (p.exists() or p.is_symlink()):
        return None
    real = os.path.realpath(p)
    import stat
    try:
        return real if stat.S_ISSOCK(os.stat(real).st_mode) else None
    except OSError:
        return None


DAEMON_QUIET_S = 60   # a daemon that didn't answer isn't asked again for this long in the same process (a dispatch tick
_QUIET = [0.0]        # asks per session, and one that hangs would cost DAEMON_TIMEOUT_S each)


def _connect() -> _Daemon:
    """A connection to the user's daemon, initialized with the experimental methods (the queue's). OSError or DaemonError
    when there is none to reach, or it didn't answer within DAEMON_QUIET_S."""
    import time
    if time.monotonic() < _QUIET[0]:
        raise DaemonError("the daemon didn't answer a moment ago")
    path = daemon_socket()
    if not path:
        raise DaemonError("no daemon socket")
    try:
        d = _Daemon(path)
    except TimeoutError:
        _QUIET[0] = time.monotonic() + DAEMON_QUIET_S
        raise
    try:
        d.call("initialize", {"clientInfo": {"name": "brunna", "version": "1"}, "capabilities": {"experimentalApi": True}})
        d._send(0x1, json.dumps({"jsonrpc": "2.0", "method": "initialized"}).encode())
    except BaseException as e:
        d.close()
        if isinstance(e, TimeoutError) or "no answer in time" in str(e):
            _QUIET[0] = time.monotonic() + DAEMON_QUIET_S
        raise
    return d


def thread_loaded(sid: str, d: _Daemon | None = None) -> bool | None:
    """Whether the daemon has this thread loaded: True (idle or active), False (not loaded, or a thread it doesn't hold,
    "thread not loaded"), None when the daemon can't be asked."""
    if not isinstance(sid, str) or not _ID.match(sid):
        return False
    try:
        if d is None:
            with _connect() as own:
                return thread_loaded(sid, own)
        got = d.call("thread/read", {"threadId": sid})
    except DaemonError as e:
        return False if "thread not loaded" in str(e) else None
    except OSError:
        return None
    status = ((got.get("thread") or {}).get("status") or {}) if isinstance(got.get("thread"), dict) else {}
    kind = status.get("type") if isinstance(status, dict) else None
    return True if kind in LOADED else False if kind == "notLoaded" else None


def _vnum(v: str) -> tuple:
    m = re.match(r"^(\d+)\.(\d+)\.(\d+)", v or "")
    return tuple(int(x) for x in m.groups()) if m else ()


def _wake_why(sid: str) -> str | None:
    """runtime_ports.WAKE_GAPS' word for why this session can't be woken now, or None when it can: not_armed when its
    record doesn't name a project whose sessions aren't sandboxed, or a version from WAKE_MIN_VERSION on, or the daemon
    can't be asked; stopped when the daemon doesn't have the thread loaded."""
    import runtime_ports
    if not isinstance(sid, str) or not _ID.match(sid):
        return "not_armed"
    v = runtime_ports.session_version(runtime_ports.qualify(NAME, sid)) or {}
    if v.get("runtime") != NAME or not runtime_ports.checkable_version(v.get("version")) \
            or _vnum(v["version"]) < _vnum(WAKE_MIN_VERSION):
        return "not_armed"
    project = v.get("project")
    try:
        if not project or runtime_ports._sessions_sandboxed(project):
            return "not_armed"
    except Exception:   # the registry can't be read: nothing says the project isn't sandboxed
        return "not_armed"
    loaded = thread_loaded(sid)
    return None if loaded else "not_armed" if loaded is None else "stopped"


def can_wake(sid: str) -> bool:
    """Whether a wake would reach this session now (_wake_why)."""
    return _wake_why(sid) is None


def wake_gap(sid: str) -> str | None:
    return _wake_why(sid)


def wake(sid: str, text: str) -> bool:
    """Queue text as the session's next message: True when the daemon still had the thread loaded after it was queued
    (a loaded thread starts it at once). A thread that unloaded meanwhile would run it whenever it is next opened, so
    the queued message is deleted and False returned. DaemonError / OSError when the daemon refused the queueing."""
    import secrets
    if _wake_why(sid) is not None:
        return False
    with _connect() as d:
        got = d.call("thread/queue/add", {"threadId": sid, "clientUserMessageId": WAKE_ID + secrets.token_hex(8),
                                          "input": [{"type": "text", "text": str(text)}]})
        sub = (got.get("queuedSubmission") or {}).get("id") if isinstance(got.get("queuedSubmission"), dict) else None
        if thread_loaded(sid, d):
            return True
        if not isinstance(sub, str) or not sub:
            raise DaemonError("thread/queue/add named no submission to take back")
        gone = d.call("thread/queue/delete", {"threadId": sid, "queuedSubmissionId": sub})
        if gone.get("deleted") is not True:
            raise DaemonError(f"thread/queue/delete left submission {sub} of thread {sid} queued")
        return False


# ---------- show_session (docs/design/delegated-branches.md, "The agent's sessions, in the user's own app") ----------
# Only through the user's own daemon, never a second writer beside it. Measured on 0.180 (12-29): a fork is in the app's
# default list, its source (source: exec) isn't; the fork's file holds only what comes after the fork, so its source stays.

SHOW_TIMEOUT_S = 60   # a fork loads the user's own tools
_ROLLOUT = re.compile(r"^rollout-(\d{4})-(\d\d)-(\d\d)T[\d-]+-([0-9a-f-]{36})\.jsonl$")


def _keep_session(home, dest: str | None, got: dict | None) -> None:
    """The run's rollout copied into dest, when it named one and the run wasn't refused for its tools. Best effort: a run's
    result never hangs on it."""
    import shutil
    if not home or not dest or not got or got.get("refused") or not got.get("started", True):
        return
    try:
        if (f := _rollout(home)):
            pathlib.Path(dest).mkdir(mode=0o700)
            shutil.copyfile(f, pathlib.Path(dest) / f.name)
    except OSError:
        pass


def _install_rollout(kept: pathlib.Path) -> tuple[str, pathlib.Path]:
    """(its id, its path) in the user's sessions, whole or not at all, never over a file that is there."""
    import secrets
    import shutil
    m = _ROLLOUT.match(kept.name)
    with kept.open(errors="replace") as fh:
        meta = (json.loads(fh.readline() or "null") or {}).get("payload") or {}
    if not m or meta.get("id") != m[4]:
        raise RuntimeError(_("the kept session isn't in a form this version of the platform knows"))
    folder = codex_home() / "sessions" / m[1] / m[2] / m[3]
    folder.mkdir(parents=True, exist_ok=True)
    dst, tmp = folder / kept.name, folder / f".{secrets.token_hex(8)}.tmp"
    try:
        shutil.copyfile(kept, tmp)
        os.chmod(tmp, 0o600)
        os.link(tmp, dst)
    except FileExistsError:
        if dst.read_bytes() != kept.read_bytes():
            raise RuntimeError(_("another session is where this one's file goes: {path}", path=dst)) from None
    finally:
        tmp.unlink(missing_ok=True)
    return m[4], dst


def _fork_problem(got: dict, folder: str) -> str | None:
    """Why the thread the daemon made isn't the one asked for: it starts in its folder, may write there only, and asks the
    user (by default another model answers what a thread asks: approvalsReviewer auto_review, measured 12-29)."""
    box = got.get("sandbox") if isinstance(got.get("sandbox"), dict) else {}
    if os.path.realpath(str(got.get("cwd"))) != os.path.realpath(folder):
        return "cwd"
    if box.get("type") != "workspaceWrite" or box.get("networkAccess") or box.get("writableRoots") \
            or not box.get("excludeSlashTmp") or not box.get("excludeTmpdirEnvVar"):
        return "sandbox"
    if got.get("approvalsReviewer") != "user":
        return "approvalsReviewer"
    return None if got.get("approvalPolicy") == "on-request" else "approvalPolicy"


def _shown_fork(d: _Daemon, parent: str, folder: str) -> dict | None:
    """The thread forked from parent that starts in folder. The list leaves forkedFromId out (measured 12-29): each is
    read; the folder is the call's own, so they are few."""
    seen = d.call("thread/list", {"cwd": folder, "limit": 50, "sourceKinds": ["cli", "vscode", "appServer", "unknown"]})
    read = (d.call("thread/read", {"threadId": t["id"]}).get("thread") or {} for t in seen.get("data") or [])
    return next((t for t in read if t.get("forkedFromId") == parent), None)


def show_session(kept, folder: str, title: str, note: str, model: str | None) -> str:
    import time
    try:
        d = _connect()
    except (OSError, DaemonError) as e:
        raise ConnectionError(0, _("Codex's background program isn't running (it starts when you open Codex): {why}", why=e)) from None
    with d:
        d.s.settimeout(SHOW_TIMEOUT_S)
        d.until = time.monotonic() + 4 * SHOW_TIMEOUT_S
        try:
            parent, _path = _install_rollout(pathlib.Path(kept))
            mine = _shown_fork(d, parent, folder)
            if mine and (mine.get("name") or shown_used(str(mine["id"])) is not False):   # named last: it is whole; or in use
                return str(mine["id"])
            if mine:
                d.call("thread/archive", {"threadId": mine["id"]})   # a stop left it halfway: it may lack its note
            got = d.call("thread/fork", {"threadId": parent, "cwd": folder, "sandbox": "workspace-write",
                                         "approvalPolicy": "on-request", "approvalsReviewer": "user", "excludeTurns": True,
                                         "config": {"sandbox_workspace_write": {
                                             "network_access": False, "writable_roots": [], "exclude_slash_tmp": True,
                                             "exclude_tmpdir_env_var": True},
                                             # untrusted for this call: a fork loads the folder's .codex/config.toml, whose
                                             # tool servers would run the unread commit's files outside any sandbox
                                             "projects": {os.path.realpath(folder): {"trust_level": "untrusted"}}},
                                         **({"model": model} if model else {})})
            sid = str((got.get("thread") or {}).get("id") or "")
            if not _ID.match(sid):
                raise DaemonError("thread/fork named no thread")
            if (what := _fork_problem(got, folder)):
                d.call("thread/archive", {"threadId": sid})
                raise DaemonError(f"thread/fork gave another {what} than asked for")
            d.call("thread/inject_items", {"threadId": sid, "items": [
                {"type": "message", "role": "user", "content": [{"type": "input_text", "text": note}]}]})
            d.call("thread/name/set", {"threadId": sid, "name": title})
            return sid
        except (OSError, DaemonError) as e:   # it was there: a failure, whatever it is (ConnectionError says it wasn't)
            raise RuntimeError(str(e) or type(e).__name__) from None


def shown(kept, folder: str) -> str | None:
    if kept is None or not (m := _ROLLOUT.match(pathlib.Path(kept).name)):
        return None
    try:
        with _connect() as d:
            mine = _shown_fork(d, m[4], folder)
    except (OSError, DaemonError) as e:
        raise ConnectionError(0, str(e)) from None
    return str(mine["id"]) if mine else None


def program_entries() -> list[str]:
    """A folder's own .codex: its config.toml's tool servers and hooks start as a session there does, once the project is
    trusted. That a fork is made untrusted (above) holds only until the app is started again (measured 12-29)."""
    return [TOOL_FOLDER]


def shown_used(sid: str) -> bool | None:
    """Whether a turn ran in it since it was shown (its file holds only what came after); None when it can't be told."""
    f = rollout(sid)
    return None if f is None else _turn_ran(f)


def _turn_ran(f: pathlib.Path) -> bool | None:
    try:
        with f.open() as fh:
            for line in fh:
                o = json.loads(line)
                if o["type"] == "turn_context" or o["type"] == "event_msg" and o["payload"].get("type") == "task_started":
                    return True
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    return False


def put_away(sid: str) -> None:
    try:
        with _connect() as d:
            if thread_loaded(sid, d) is not False:
                raise RuntimeError("the session is open")
            d.call("thread/archive", {"threadId": sid})
    except (OSError, DaemonError) as e:
        raise ConnectionError(0, str(e)) from None


def _served_folder(cwd: str) -> bool:
    """Whether a session in this folder is one the hooks record: in an onboarded project (or the hub), not a sandboxed one."""
    import hubconf
    import project_git
    try:
        if project_git.sandbox_of(cwd):
            return False
        here = pathlib.Path(cwd).resolve()
        return bool(project_git.project_at(cwd)) or here.is_relative_to(hubconf.MAIN.resolve())
    except (OSError, RuntimeError, ValueError):
        return False


# ---------- the user-level hooks and their trust (D1; only on the owner's yes) ----------
# Codex loads $CODEX_HOME/hooks.json ({"hooks": {<Event>: [{"matcher"?, "hooks": [handler]}]}}, unknown top-level keys
# refused) and runs a handler only when config.toml's [hooks.state."<key>"] trusted_hash is the hash of its definition
# (0.169 hooks/src/engine/discovery.rs, config/src/fingerprint.rs; measured):
#   key   "<the real path of hooks.json>:<event key>:<group index>:<handler index>" (positional: the platform appends its
#         groups after the user's and updates its own in place, so no hook of the user's moves)
#   hash  "sha256:" + hex sha256 of the compact JSON, keys sorted, of {event_name, matcher?, hooks: [handler]}, the handler
#         normalized: type, command, timeout (the default filled in), async, statusMessage?, additionalContextLimit?
#         (left out at the default 2,500)
# The trust is written only for a handler read back from the file that is the platform's own (MANAGED), with the hash
# of what is there, never from what Codex reports.

def hook_command(event: str) -> str:
    """The handler's command: the hub's own Python and hub-event by absolute path (a bare `brunna` can be shadowed on PATH,
    and a script's first line isn't relied on); Codex runs it with `$SHELL -lc`."""
    import hubconf
    return f"{hubconf.sh_path(hubconf.MAIN / 'bin' / 'py')} {hubconf.sh_path(hubconf.MAIN / 'bin' / 'hub-event')} " \
           f"--runtime {NAME} {event}"


def platform_handler(codex_event: str, event: str) -> dict:
    h = {"type": "command", "command": hook_command(event)}
    if codex_event == "SessionEnd":
        h["timeout"] = MAX_END_TIMEOUT_S
    if codex_event in CONTEXT_EVENTS:
        h["additionalContextLimit"] = 0
    return h


def trust_hash(event_key: str, matcher: str | None, handler: dict) -> str:
    """Codex's hash of one handler's definition (above)."""
    if handler.get("type") != "command" or not isinstance(handler.get("command"), str):
        raise ValueError("not a command handler")
    default = END_TIMEOUT_S if event_key == "session_end" else DEFAULT_TIMEOUT_S
    timeout = handler.get("timeout", default)
    if event_key == "session_end":
        timeout = max(1, min(int(timeout), MAX_END_TIMEOUT_S))
    norm = {"type": "command", "command": handler["command"], "timeout": max(1, int(timeout)),
            "async": bool(handler.get("async", False))}
    if handler.get("statusMessage") is not None:
        norm["statusMessage"] = handler["statusMessage"]
    limit = handler.get("additionalContextLimit")
    if limit is not None and limit != DEFAULT_CONTEXT_LIMIT:
        norm["additionalContextLimit"] = limit
    ident = {"event_name": event_key, "hooks": [norm]}
    if matcher is not None:
        ident["matcher"] = matcher
    text = json.dumps(ident, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


class Refused(Exception):
    """A file the platform won't edit (a link, not the shape Codex reads, a form of TOML this writer doesn't know)."""


def _hooks_doc(path: pathlib.Path) -> dict:
    if path.is_symlink():
        raise Refused(_("{file} is a link", file=path))
    if not path.exists():
        return {}
    try:
        doc = json.loads(_read(path))
    except ValueError as e:
        raise Refused(_("{file} isn't JSON ({error})", file=path, error=e)) from e
    if not isinstance(doc, dict) or not isinstance(doc.get("hooks", {}), dict) or set(doc) - {"hooks", "description"}:
        raise Refused(_("{file} isn't in the shape Codex reads", file=path))
    for groups in doc.get("hooks", {}).values():
        if not isinstance(groups, list) or not all(isinstance(g, dict) and isinstance(g.get("hooks", []), list)
                                                   for g in groups):
            raise Refused(_("{file} isn't in the shape Codex reads", file=path))
    return doc


def _ours(handler) -> bool:
    return isinstance(handler, dict) and MANAGED.search(str(handler.get("command", "")) + " ") is not None


def merge_hooks(doc: dict) -> dict:
    """doc with this version's platform handlers: one already there (for any hub location) is rewritten in place, one
    missing is appended as its own group after the user's; the user's own hooks and every other key stay where they are."""
    hooks = doc.setdefault("hooks", {})
    for codex_event, _key, matcher, event in HOOK_TABLE:
        groups = hooks.setdefault(codex_event, [])
        want = platform_handler(codex_event, event)
        found = False
        for g in groups:
            inner = g.get("hooks", [])
            if any(_ours(h) for h in inner) and not all(_ours(h) for h in inner):
                # its matcher is the user's too: rewriting it would change what their hook runs on
                raise Refused(_("a group of {event} in hooks.json holds the platform's hook and one of yours: edit it by "
                                "hand (move yours to a group of its own)", event=codex_event))
            for i, h in enumerate(inner):
                if _ours(h):
                    g["hooks"][i] = dict(want)
                    if matcher is None:
                        g.pop("matcher", None)
                    else:
                        g["matcher"] = matcher
                    found = True
        if not found:
            groups.append({**({"matcher": matcher} if matcher else {}), "hooks": [dict(want)]})
    return doc


def trust_entries(doc: dict, hooks_file: pathlib.Path) -> dict[str, str]:
    """{key: hash} for every platform handler in doc, at its position, hashed from what is there."""
    src = os.path.realpath(hooks_file)
    keys = {name: key for name, key, _m, _e in HOOK_TABLE}
    out = {}
    for codex_event, groups in (doc.get("hooks") or {}).items():
        if codex_event not in keys:
            continue
        for gi, g in enumerate(groups):
            for hi, h in enumerate(g.get("hooks", [])):
                if _ours(h):
                    out[f"{src}:{keys[codex_event]}:{gi}:{hi}"] = trust_hash(keys[codex_event], g.get("matcher"), h)
    return out


def _toml_string(s: str) -> str:
    """A TOML basic string (JSON's escapes are all TOML's)."""
    return json.dumps(s, ensure_ascii=False)


_HEADER = re.compile(r"^\s*\[\s*hooks\s*\.\s*state\s*\.\s*\"")   # a candidate; tomllib reads its key


def _header_key(line: str) -> str | None:
    """The key a [hooks.state."<key>"] header line names, as TOML reads it (escapes included); None for anything else."""
    import tomllib
    if not _HEADER.match(line):
        return None
    try:
        state = tomllib.loads(line + "\n").get("hooks", {}).get("state", {})
    except (tomllib.TOMLDecodeError, AttributeError):
        return None
    return next(iter(state)) if isinstance(state, dict) and len(state) == 1 else None


def _same(a, b) -> bool:
    """Equal TOML values, a NaN equal to itself."""
    if isinstance(a, float) and isinstance(b, float) and a != a and b != b:
        return True
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    return type(a) is type(b) and a == b
_TABLE = re.compile(r"^\s*\[")
_TRUSTED = re.compile(r"^\s*trusted_hash\s*=")


def set_trust(text: str, entries: dict[str, str]) -> str:
    """config.toml's text with [hooks.state."<key>"] trusted_hash = "<hash>" for each entry: a table that is there gets its
    line replaced or added, a missing one is appended at the end. Everything else is kept byte for byte, and the result is
    checked: it parses, and differs from the text before only by these values. Refused (nothing written) for a form this
    writer doesn't edit (the key set inline or dotted, a trusted_hash split over lines)."""
    try:
        return _set_trust(text, entries)
    except Refused:
        raise
    except Exception as e:   # anything this writer didn't foresee: refused, never a traceback in doctor or upgrade
        raise Refused(_("config.toml can't be edited here ({error})", error=f"{type(e).__name__}: {e}")) from e


def _set_trust(text: str, entries: dict[str, str]) -> str:
    import copy
    import tomllib
    try:
        before = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise Refused(_("config.toml doesn't parse ({error})", error=e)) from e
    import user_file
    nl = user_file.line_end(text)   # the file's own line ends for what is added, CRLF only when all are
    lines = text.splitlines(keepends=True)
    state = ((before.get("hooks") or {}).get("state") or {}) if isinstance(before.get("hooks"), dict) else {}
    for key, value in entries.items():
        start = None
        for i, line in enumerate(lines):
            if _header_key(line.rstrip("\r\n")) == key:
                start = i
                break
        if start is None:
            if key in state:
                raise Refused(_("config.toml sets the trust of {key} in a form this writer doesn't edit", key=key))
            if lines and not lines[-1].endswith("\n"):
                lines[-1] += nl
            lines += [*([nl] if lines and lines[-1].strip() else []),
                      f"[hooks.state.{_toml_string(key)}]{nl}", f"trusted_hash = {_toml_string(value)}{nl}"]
            continue
        end = next((j for j in range(start + 1, len(lines)) if _TABLE.match(lines[j])), len(lines))
        at = next((j for j in range(start + 1, end) if _TRUSTED.match(lines[j])), None)
        line = f"trusted_hash = {_toml_string(value)}{nl}"
        if at is None:
            lines.insert(start + 1, line)
        else:
            lines[at] = line
    out = "".join(lines)
    try:
        after = tomllib.loads(out)
    except tomllib.TOMLDecodeError as e:
        raise Refused(_("config.toml would not parse after the edit ({error})", error=e)) from e
    expect = copy.deepcopy(before)
    st = expect.setdefault("hooks", {}).setdefault("state", {})
    for key, value in entries.items():
        st.setdefault(key, {})["trusted_hash"] = value
    if not _same(after, expect):
        raise Refused(_("config.toml would change more than the platform's trust entries; nothing was written"))
    return out


APPROVAL_KEY = "default_tools_approval_mode"


def mcp_approval(server: str) -> str | None:
    """How the user's config has Codex ask before the tools of this MCP server: the mode it sets, "" when the server is
    there and sets none (Codex asks, and `codex exec`, which can't, refuses: measured 12-20), None when the server isn't
    there. ValueError when the config can't be read."""
    servers = _toml_file(codex_home() / "config.toml").get("mcp_servers")
    s = servers.get(server) if isinstance(servers, dict) else None
    return str(s.get(APPROVAL_KEY) or "") if isinstance(s, dict) else None


def set_mcp_approval(text: str, server: str, mode: str) -> str:
    """config.toml's text with [mcp_servers.<server>] default_tools_approval_mode = mode where that table sets none. The rest
    is kept byte for byte and the result checked (as set_trust). Refused for a form this writer doesn't edit."""
    import copy
    import tomllib
    import user_file
    try:
        before = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise Refused(_("config.toml doesn't parse ({error})", error=e)) from e
    header = re.compile(r"\s*\[\s*mcp_servers\s*\.\s*(?:%s|%s)\s*\]\s*(?:#.*)?$" % (re.escape(server), re.escape(_toml_string(server))))
    lines = text.splitlines(keepends=True)
    at = next((i for i, line in enumerate(lines) if header.match(line.rstrip("\r\n"))), None)
    if at is None:
        raise Refused(_("config.toml sets the MCP server {server} in a form this writer doesn't edit", server=server))
    nl = user_file.line_end(text)
    if not lines[at].endswith("\n"):
        lines[at] += nl
    lines.insert(at + 1, f"{APPROVAL_KEY} = {_toml_string(mode)}{nl}")
    out = "".join(lines)
    expect = copy.deepcopy(before)
    try:
        expect["mcp_servers"][server][APPROVAL_KEY] = mode
        after = tomllib.loads(out)
    except (KeyError, TypeError, tomllib.TOMLDecodeError) as e:
        raise Refused(_("config.toml would not parse after the edit ({error})", error=e)) from e
    if not _same(after, expect):
        raise Refused(_("config.toml would change more than that server's approval; nothing was written"))
    return out


def mcp_approve(server: str, mode: str = "approve") -> None:
    """The tools of the platform's own MCP server run without Codex asking each time, in the user's config: only as part of
    registering it, on the owner's own yes to that (agenthub offer_mcp_registration). A mode already set stays."""
    cfg = codex_home() / "config.toml"
    if cfg.is_symlink():
        raise Refused(_("{file} is a link", file=cfg))
    if mcp_approval(server):
        return
    before = _read(cfg)
    after = set_mcp_approval(before, server, mode)
    if _read(cfg) != before:
        raise Refused(_("{config} changed while this ran", config=cfg))
    _write(cfg, after)


def _read(path: pathlib.Path) -> str:
    """The file's text as it is, line ends included (CRLF stays CRLF); "" when there is none."""
    if not path.exists():
        return ""
    with open(path, newline="") as fh:
        return fh.read()


def _write(path: pathlib.Path, text: str) -> None:
    """Written whole or not at all, on disk before it replaces the file, keeping the file's mode (600 for a new one)."""
    mode = path.stat().st_mode & 0o7777 if path.exists() else 0o600
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), mode)
        with os.fdopen(fd, "w", newline="") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _files() -> tuple[pathlib.Path, pathlib.Path]:
    home = codex_home()
    return home / "hooks.json", home / "config.toml"


def installed_hooks() -> bool:
    """Whether the owner installed the platform's hooks here (any of them, for any hub location)."""
    hooks_file, _cfg = _files()
    try:
        doc = _hooks_doc(hooks_file)
    except Refused:
        return False
    return any(_ours(h) for groups in (doc.get("hooks") or {}).values() for g in groups for h in g.get("hooks", []))


def _plan() -> tuple[str, str, str, str]:
    """(hooks.json before, after, config.toml before, after) for this version's hooks and their trust. Anything unforeseen
    is Refused, never a traceback (doctor, --update and upgrade say it and go on)."""
    try:
        return _plan_files()
    except Refused:
        raise
    except Exception as e:
        raise Refused(_("Codex's settings can't be read here ({error})", error=f"{type(e).__name__}: {e}")) from e


def _plan_files() -> tuple[str, str, str, str]:
    hooks_file, cfg = _files()
    if cfg.is_symlink():
        raise Refused(_("{file} is a link", file=cfg))
    doc = _hooks_doc(hooks_file)
    before_hooks = _read(hooks_file)
    after_doc = merge_hooks(json.loads(json.dumps(doc)))
    import user_file
    nl = user_file.line_end(before_hooks)
    after_hooks = (json.dumps(after_doc, indent=2, ensure_ascii=False) + "\n").replace("\n", nl)
    if before_hooks and json.loads(before_hooks) == after_doc:
        after_hooks = before_hooks   # nothing of ours changed: the user's formatting stays
    before_cfg = _read(cfg)
    after_cfg = set_trust(before_cfg, trust_entries(after_doc, hooks_file))
    return before_hooks, after_hooks, before_cfg, after_cfg


def _apply(plan) -> bool:
    """Both files written, each only if it still holds what the plan read (someone else's edit in between refuses it).
    hooks.json goes first: if config.toml then fails, the hooks are there untrusted (Codex skips them; doctor says so)."""
    before_hooks, after_hooks, before_cfg, after_cfg = plan
    hooks_file, cfg = _files()
    if _read(hooks_file) != before_hooks or _read(cfg) != before_cfg:
        raise Refused(_("{hooks} or {config} changed while this ran; nothing was written: run it again", hooks=hooks_file,
                        config=cfg))
    changed = False
    if after_hooks != before_hooks:
        hooks_file.parent.mkdir(parents=True, exist_ok=True)
        _write(hooks_file, after_hooks)
        changed = True
    if after_cfg != before_cfg:
        try:
            if _read(cfg) != before_cfg:
                raise Refused(_("{config} changed while this ran", config=cfg))
            _write(cfg, after_cfg)
        except Exception as e:
            if changed:
                raise Refused(_("{hooks} was written, but {config} wasn't ({error}): the hooks are there untrusted, and "
                                "doctor says so until this runs again", hooks=hooks_file, config=cfg, error=e)) from e
            raise
        changed = True
    return changed


def user_install(apply: bool) -> list[str]:
    """`brunna user-settings --install --runtime codex`, run by the owner (AGENTS.md: a user-level change only on the owner's
    own yes): the platform's hooks in $CODEX_HOME/hooks.json and their trust in config.toml. What is (or would be) written.
    Raises Refused for a file it won't edit."""
    plan = _plan()
    if plan[1] == plan[0] and plan[3] == plan[2]:
        return []
    if apply:
        _apply(plan)
    hooks_file, cfg = _files()
    return [_("the platform's Codex hooks in {hooks} and their trust in {config}", hooks=hooks_file, config=cfg)]


def user_refresh(apply: bool) -> list[str]:
    """agenthub user-settings --update (run by upgrade) and doctor: only where the owner installed them, this version's
    hooks (a hub that moved, a hook the set gained) and the trust of each, from what the file then holds. A file it
    won't edit is left alone."""
    if not installed_hooks():
        return []
    try:
        if not apply:   # what is behind is the hooks themselves; trust alone missing is user_missing's to say
            plan = _plan()
            return user_install(False) if plan[1] != plan[0] else []
        return user_install(apply)
    except Refused:
        return []


def user_cleanup(apply: bool) -> list[str]:
    """agenthub uninstall, user level (only on the owner's own yes): the platform's hooks (_hooks_cleanup), and the trust
    entries `user-settings --trust` wrote (its record), each only while it still says trusted as written; one of the
    user's own is never touched."""
    return _hooks_cleanup(apply) + _trust_cleanup(apply)


def _trust_cleanup(apply: bool) -> list[str]:
    import hubconf
    rec = _trust_record()
    if not rec:
        return []
    _h, cfg = _files()
    try:
        text = _read(cfg)
        doc = _user_config()
    except (OSError, ValueError):
        return []
    out, left = [], dict(rec)
    for folder in rec:
        if folder_trust(folder, doc) != "trusted" or folder not in (doc.get("projects") or {}):
            left.pop(folder)   # gone or changed by the owner since: theirs now
            continue
        try:
            text = set_project_trust(text, folder, None)
        except Refused as e:
            out.append(_("the trust entry of {folder} in {file}: remove it by hand ({why})", folder=folder, file=cfg, why=e))
            continue
        left.pop(folder)
        out.append(_("the trust entry of {folder} in {file}", folder=folder, file=cfg))
    if apply:
        if text != _read(cfg):
            _write(cfg, text)
        if left:
            hubconf.write_atomic(hubconf.STATE / TRUST_RECORD, json.dumps(left, ensure_ascii=False, indent=1))
        else:
            (hubconf.STATE / TRUST_RECORD).unlink(missing_ok=True)
    return out


def _hooks_cleanup(apply: bool) -> list[str]:
    """agenthub uninstall, user level (only on the owner's own yes): the platform's handlers out of hooks.json, a group
    left empty with them, and their trust entries left in config.toml, which then name nothing (a group of the user's after
    one of ours would move, and lose its trust: such a file is left for the owner to edit, and said)."""
    hooks_file, _cfg = _files()
    try:
        doc = _hooks_doc(hooks_file)
    except Refused:
        return []
    hooks = doc.get("hooks") or {}
    changed = False
    for codex_event in list(hooks):
        groups = hooks[codex_event]
        kept = []
        for g in groups:
            inner = [h for h in g.get("hooks", []) if not _ours(h)]
            if len(inner) < len(g.get("hooks", [])):
                changed = True
                if inner:
                    return [_("the platform's Codex hooks in {file}: remove them by hand (they share a group with yours)",
                              file=hooks_file)]
                if any(not any(_ours(h) for h in later.get("hooks", [])) for later in groups[groups.index(g) + 1:]):
                    return [_("the platform's Codex hooks in {file}: remove them by hand (yours come after them)",
                              file=hooks_file)]
                continue
            kept.append(g)
        if kept:
            hooks[codex_event] = kept
        else:
            del hooks[codex_event]
    if not changed:
        return []
    if apply:
        _write(hooks_file, json.dumps(doc, indent=2, ensure_ascii=False) + "\n")
    return [_("the platform's Codex hooks in {file}", file=hooks_file)]


def user_untrusted() -> str | None:
    """runtime_ports.user_hooks_behind: where the owner installed the platform's hooks, why they aren't all trusted (or
    can't be told); None when they are, or none are installed (that is user_missing's to say)."""
    if not installed_hooks():
        return None
    try:
        plan = _plan()
    except Refused as e:
        return _("the platform's Codex hooks can't be checked: {why}", why=e)
    if plan[3] != plan[2]:
        return _("some of the platform's Codex hooks aren't trusted in config.toml (Codex skips them without a word)")
    return None


def user_missing() -> str | None:
    """For doctor: why Codex sessions get nothing from the platform's hooks, or None when they're installed and trusted."""
    if not installed_hooks():
        return _("the platform's Codex hooks aren't installed for your user: Codex sessions get no letters, notes reminders or "
                 "rules from the platform")
    try:
        plan = _plan()
    except Refused as e:
        return _("the platform's Codex hooks can't be checked: {why}", why=e)
    except Exception as e:   # never a traceback in doctor
        return _("the platform's Codex hooks can't be checked: {why}", why=type(e).__name__)
    if plan[3] != plan[2]:
        return _("some of the platform's Codex hooks aren't trusted in config.toml (Codex skips them without a word)")
    return None


# ====================== the platform's own runs (docs/design/runtime-codex.md, Step 1 and its r2) ======================
# Measured on 0.169.0 and 0.167.0 with no login ("Measured 11-14 for Step 1"); what needs a model call is the plan's login
# list. Every platform run of Codex: the store's checked copy (the native binary, never npm's node shim), a fresh Codex home
# of the run's own (HOME_CONFIG, the login a link to the user's file, nothing else), a HOME of the run's own (no rc file,
# skill or git config of the user's), a permission profile on the command line, `codex debug prompt-input` before the run
# and the rollout after it, each compared with the pinned shape; a folder whose git config the platform owns (B1).

import signal  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402

# ---------- distribution (runtime_ports' distribution port; runtime-versions.md section 1) ----------

# The oldest version the platform's runs are known to work on: the measurements of Step 1 (and its login list) are on it
MIN_VERSION = "0.169.0"
_SEMVER = re.compile(r"^\d+\.\d+\.\d+$")
NPM_SINK = ".npm-sink"
# (sys.platform, machine) → (npm's platform package under @openai/, the target triple the vendor's releases are named by)
TARGETS = {("darwin", "arm64"): ("codex-darwin-arm64", "aarch64-apple-darwin"),
           ("darwin", "x86_64"): ("codex-darwin-x64", "x86_64-apple-darwin"),
           ("linux", "x86_64"): ("codex-linux-x64", "x86_64-unknown-linux-musl"),
           ("linux", "aarch64"): ("codex-linux-arm64", "aarch64-unknown-linux-musl")}
# what a copy's runs may execute besides the binary, relative to its layout folder (the one holding codex-package.json: the
# version folder of a copy from the vendor's package, vendor/<triple>/ of one npm installed before 12-08)
OTHER_EXECUTABLES = ("bin/codex-code-mode-host", "bin/codex-exec-server", "codex-path/rg")
LOGIN_VARS = ("OPENAI_API_KEY", "CODEX_API_KEY")   # an API key: billed per use, ahead of the ChatGPT login

# The vendor's release service, which its own installer (chatgpt.com/codex/install.sh) reads before GitHub's:
# <RELEASES>/channels/latest and <RELEASES>/releases/<version>/release.json name a release (tag_name rust-v<version>) and the
# sha256 of each of its assets (digest; the same as GitHub's release of that tag, measured 12-08 on 0.172.0), a version it
# doesn't have is a 404, and there is no list of versions. codex-package-<triple>.tar.gz is the package that installer
# unpacks (bin/codex, its code-mode host and exec server, codex-path/rg, codex-resources/, codex-package.json), and
# codex-package_SHA256SUMS the packages' sha256 again. The package's files are byte for byte the ones npm's platform package
# holds under vendor/<triple>/ (0.172.0, darwin-arm64; the package adds the exec server), so npm was only the transport
# (runtime-versions.md, "12-08: the native builds")
RELEASES = "https://releases.openai.com/codex"
SUMS_ASSET = "codex-package_SHA256SUMS"
NATIVE_RECORD = "native.json"   # in the version folder: the package's sha256 and each executable's, taken as it was unpacked
PACKAGE_MAX = 1 << 30   # a package larger than this isn't downloaded (0.174.0's is about 180 MB)
UNPACKED_MAX = 4 << 30   # nor one whose files add up to more than this unpacked (0.174.0's: about 450 MB)
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
# what the store and install keep beside a copy's files at the top of its version folder (runtime_store's installed.json and
# promoted.json, install's native.json; every dot name: .lock, .verified, the part file, the version home): a package
# naming one is refused
_STORE_NAMES = frozenset({"installed.json", "promoted.json", NATIVE_RECORD})


def _target() -> tuple[str, str] | None:
    import platform
    return TARGETS.get((sys.platform, platform.machine()))


def _npm() -> str:
    import hubconf
    d = hubconf.nvm_bin()
    return str(d / "npm") if d else "npm"


def _npm_env() -> dict:
    """npm's environment for raising the user's own nvm copy (install_global), built from nothing of the caller's: nvm's
    node on PATH (npm is a `#!/usr/bin/env node` script), the store's cache, the user's HOME and the language."""
    import hubconf
    env = {"PATH": hubconf.LAUNCHD_PATH, "npm_config_cache": str(hubconf.runtimes_dir() / ".npm-cache"),
           "HOME": str(pathlib.Path.home())}
    for k in ("LANG", "LC_ALL", "USER", "LOGNAME", "TMPDIR"):
        if os.environ.get(k):
            env[k] = os.environ[k]
    return env


def install_blocker() -> str | None:
    """Why the store's copies of Codex can't be installed on this machine (the vendor publishes no build for it), or None.
    Nothing else is needed: the copy is the vendor's package, downloaded and unpacked (no node, no npm)."""
    if _target() is None:
        import platform
        return _("Codex publishes no build for this machine ({system} {machine})", system=sys.platform,
                 machine=platform.machine())
    return None


class _NotThere(RuntimeError):
    """The vendor answered 404: no such release. Any other failure, a 403 among them (a block, a limit), is a plain
    RuntimeError: it can't be told."""


def _get(url: str, limit: int = 4 << 20) -> bytes:
    """A small file from the vendor (a release's metadata, its checksums). Raises _NotThere on a 404, else RuntimeError:
    the error's kind only, never a body."""
    import http.client
    import urllib.error
    import urllib.request
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "brunna"}), timeout=60) as r:
            body = r.read(limit + 1)
    except urllib.error.HTTPError as e:
        raise (_NotThere if e.code == 404 else RuntimeError)(_("{url}: HTTP {code}", url=url, code=e.code)) from None
    except (OSError, ValueError, http.client.HTTPException) as e:
        raise RuntimeError(_("{url} could not be read: {error}", url=url, error=type(e).__name__)) from None
    if len(body) > limit:
        raise RuntimeError(_("{url}: larger than expected", url=url))
    return body


def _release(version: str | None) -> dict | None:
    """{version, assets: {name: sha256}} of a release the vendor publishes (version None: its latest), None when it has no
    such version (HTTP 404). Raises RuntimeError when it can't be told or read."""
    url = f"{RELEASES}/channels/latest" if version is None else f"{RELEASES}/releases/{version}/release.json"
    try:
        doc = json.loads(_get(url))
    except _NotThere:
        if version is None:
            raise RuntimeError(_("the vendor's latest release can't be read")) from None
        return None
    except ValueError:
        doc = None
    tag = doc.get("tag_name") if isinstance(doc, dict) else None
    got = tag[len("rust-v"):] if isinstance(tag, str) and tag.startswith("rust-v") else ""
    assets = doc.get("assets") if isinstance(doc, dict) else None
    if not _SEMVER.match(got) or (version is not None and got != version) or not isinstance(assets, list):
        raise RuntimeError(_("the vendor's release of {version} can't be read", version=version or "latest"))
    sums = {}   # every listed asset; "" for one with no sha256, which _package refuses rather than call it unpublished
    for a in assets:
        digest = str(a.get("digest") or "") if isinstance(a, dict) else ""
        if isinstance(a, dict) and isinstance(a.get("name"), str):
            sums[a["name"]] = digest[len("sha256:"):].lower() if digest.startswith("sha256:") else ""
    return {"version": got, "assets": sums}


def latest() -> str:
    """The newest version the vendor publishes (its latest channel). Raises RuntimeError with the reason when it can't
    be told."""
    return _release(None)["version"]


def _package(version: str) -> dict | None:
    """{asset, checksum} of this version's package for this machine, None when the vendor doesn't publish the version
    (HTTP 404) or no package of it for here. Raises RuntimeError when it can't be told."""
    t = _target()
    rel = _release(version) if t else None
    if rel is None:
        return None
    asset = f"codex-package-{t[1]}.tar.gz"
    if asset not in rel["assets"]:
        return None
    if not _SHA256.match(rel["assets"][asset]):
        raise RuntimeError(_("the vendor's release of {version} has no usable checksum for {asset}", version=version,
                             asset=asset))
    return {"asset": asset, "checksum": rel["assets"][asset]}


def publishes(version: str) -> bool:
    """Whether the vendor publishes this version for this machine (a session's version is installed into the store only
    then, runtime-versions.md section 6). Raises RuntimeError when it can't be told."""
    return bool(_SEMVER.match(version or "")) and _package(version) is not None


def _sums(version: str) -> dict[str, str]:
    """The release's codex-package_SHA256SUMS: {asset: sha256}. Raises RuntimeError."""
    try:
        text = _get(f"{RELEASES}/releases/{version}/{SUMS_ASSET}", 1 << 16).decode("utf-8", "replace")
    except _NotThere:
        raise RuntimeError(_("the vendor's release of {version} has no {file}", version=version, file=SUMS_ASSET)) from None
    out = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 2 and _SHA256.match(parts[0].lower()):
            out.setdefault(parts[1].lstrip("*"), parts[0].lower())
    return out


def _download(url: str, dest: pathlib.Path, checksum: str) -> None:
    """The package into dest, refused unless it has this sha256 (and is no larger than PACKAGE_MAX). Raises RuntimeError."""
    import hashlib
    import http.client
    import urllib.error
    import urllib.request
    h, got = hashlib.sha256(), 0
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "brunna"}), timeout=120) as r, \
                open(dest, "wb") as f:
            while chunk := r.read(1 << 20):
                got += len(chunk)
                if got > PACKAGE_MAX:
                    raise RuntimeError(_("the download is larger than a Codex package can be"))
                h.update(chunk)
                f.write(chunk)
    except urllib.error.HTTPError as e:
        raise RuntimeError(_("{url}: HTTP {code}", url=url, code=e.code)) from None
    except (OSError, http.client.HTTPException) as e:
        raise RuntimeError(_("the download failed: {error}", error=type(e).__name__)) from None
    if h.hexdigest() != checksum:
        raise RuntimeError(_("the download doesn't match the vendor's checksum"))


def _sha256(path) -> str:
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def layout_problems(layout, version: str) -> list[str]:
    """Why a layout folder isn't Codex <version> for this machine: its codex-package.json doesn't name this version, this
    machine's target and an entrypoint two levels down (<folder>/<name>, bin/codex in every package measured) that is a
    file inside it, where executables() looks for the copy's other executables. [] when it is."""
    layout = pathlib.Path(layout)
    try:
        meta = json.loads((layout / LAYOUT_FILE).read_text())
    except (OSError, ValueError):
        meta = None
    entry = meta.get("entrypoint") if isinstance(meta, dict) else None
    if not isinstance(meta, dict) or meta.get("version") != version or meta.get("target") != (_target() or ("", ""))[1] \
            or not isinstance(entry, str):
        return [_("the platform build in {folder} isn't Codex {version} for this machine", folder=layout, version=version)]
    exe = layout / entry
    if exe.resolve().parent.parent != layout.resolve() or not exe.is_file():
        return [_("the platform build's executable isn't a file inside it")]
    return []


def vendor_folder(folder) -> pathlib.Path | None:
    """<folder>/node_modules/@openai/<platform package>/vendor/<triple>/ of an npm prefix, or None (no build for here):
    where a copy npm installed before 12-08 has its layout (the store keeps such copies until they are pruned)."""
    t = _target()
    return pathlib.Path(folder) / "node_modules" / "@openai" / t[0] / "vendor" / t[1] if t else None


def copy_problems(folder, version: str) -> list[str]:
    """Why a copy npm installed into this prefix (before 12-08) isn't the one asked for: a resolved package with no
    integrity hash in the lockfile (the wrapper and the platform builds, optional ones included), or a platform package
    whose layout isn't this version for this machine (layout_problems). [] when it is."""
    folder = pathlib.Path(folder)
    try:
        lock = json.loads((folder / "package-lock.json").read_text())
    except (OSError, ValueError):
        return [_("the install left no readable package-lock.json")]
    packages = {k: v for k, v in (lock.get("packages") or {}).items() if k and isinstance(v, dict)}
    unhashed = sorted(k for k, v in packages.items() if v.get("resolved") and not v.get("integrity"))
    if not packages or unhashed:
        return [_("the install resolved packages with no integrity hash: {names}",
                  names=", ".join(unhashed) or _("(none resolved)"))]
    vendor = vendor_folder(folder)
    if vendor is None:
        return [_("the platform build in {folder} isn't Codex {version} for this machine", folder=folder, version=version)]
    return layout_problems(vendor, version)


def record_problems(folder) -> list[str]:
    """Why a copy installed from the vendor's package (folder: its version folder) no longer has the files it was
    installed with: an executable native.json names whose sha256 isn't the one taken as the package was unpacked, after
    the package's own sha256 was checked against the vendor's. [] when every one is."""
    folder = pathlib.Path(folder)
    try:
        rec = json.loads((folder / NATIVE_RECORD).read_text())
    except (OSError, ValueError):
        rec = None
    files = rec.get("files") if isinstance(rec, dict) else None
    if not isinstance(files, dict) or not files or not _SHA256.match(str(rec.get("checksum") or "")):
        return [_("its record ({file}) can't be read", file=NATIVE_RECORD)]
    for rel, want in sorted(files.items()):
        p = folder / rel
        try:
            ok = p.resolve().is_relative_to(folder.resolve()) and _sha256(p) == want
        except OSError:
            ok = False
        if not ok:
            return [_("{file} isn't the one unpacked from the vendor's package", file=rel)]
    return []


def _unpack(archive: pathlib.Path, folder: pathlib.Path) -> None:
    """The package's files into folder, through tarfile's data filter (no absolute or escaping path, no link out of the
    folder, no device, no setuid bit). Refused whole, before anything is written: a member whose name, as the filter
    leaves it, is one of the store's own at the top of the folder (_STORE_NAMES, any dot name), or files adding up to more
    than UNPACKED_MAX. Raises RuntimeError."""
    import tarfile
    try:
        with tarfile.open(archive, "r:gz") as tf:
            members = [tarfile.data_filter(m, str(folder)) for m in tf.getmembers()]
            for m in members:
                top = pathlib.PurePosixPath(os.path.normpath(m.name)).parts[:1]
                if top and (top[0] in _STORE_NAMES or top[0].startswith(".")):
                    raise RuntimeError(_("the package names a file the store keeps beside it"))
            if sum(m.size for m in members if m.isfile()) > UNPACKED_MAX:
                raise RuntimeError(_("the package unpacks to more than a Codex package can be"))
            tf.extractall(folder, members=members, filter="data")
    except (OSError, tarfile.TarError, EOFError) as e:
        raise RuntimeError(_("the package could not be unpacked: {error}", error=type(e).__name__)) from None


def install(version: str, folder) -> pathlib.Path:
    """Install exactly this version, the vendor's package for this machine, into folder (bin/codex, beside the package's
    other files) and return its binary. The package's sha256 must be the one both the release's metadata and its
    SHA256SUMS name, checked as it downloads; it is unpacked through tarfile's data filter, its codex-package.json must
    name this version and this machine, and the sha256 of each executable is recorded (native.json) for the distribution
    check. Nothing of the vendor's runs to install it; asking it its version then runs it with a home of its own. Raises
    RuntimeError with the reason."""
    folder = pathlib.Path(folder)
    if not _SEMVER.match(version or ""):
        raise RuntimeError(_("not a version: {version!r}", version=version))
    if (why := install_blocker()):
        raise RuntimeError(why)
    entry = _package(version)
    if entry is None:
        raise RuntimeError(_("the vendor publishes no build of {version} for {target}", version=version,
                             target=_target()[1]))
    if _sums(version).get(entry["asset"]) != entry["checksum"]:
        raise RuntimeError(_("the release's {file} doesn't name the checksum its metadata gives {asset}", file=SUMS_ASSET,
                             asset=entry["asset"]))
    folder.mkdir(parents=True, exist_ok=True)
    part = folder / ".package.part"
    try:
        _download(f"{RELEASES}/releases/{version}/{entry['asset']}", part, entry["checksum"])
        _unpack(part, folder)
    finally:
        part.unlink(missing_ok=True)
    if (bad := layout_problems(folder, version)):
        raise RuntimeError(bad[0])
    exe = folder / json.loads((folder / LAYOUT_FILE).read_text())["entrypoint"]
    files = {str(p.relative_to(folder)): _sha256(p) for p in executables(exe)}
    (folder / NATIVE_RECORD).write_text(json.dumps({"version": version, "target": _target()[1], **entry,
                                                    "files": files}) + "\n")
    # asking its version runs the candidate's code: a home of its own, nothing of the user's
    home = folder / ".version-home"
    home.mkdir(exist_ok=True)
    try:
        said = version_of(exe, env={"HOME": str(home), "CODEX_HOME": str(home), "PATH": "/usr/bin:/bin",
                                    "LANG": os.environ.get("LANG", "C")})
    finally:
        import shutil
        shutil.rmtree(home, ignore_errors=True)
    if said != version:
        raise RuntimeError(_("the installed codex does not say version {version}", version=version))
    return exe


def executables(exe) -> list[pathlib.Path]:
    """Every executable a run of this copy may start: the binary, its code-mode host, its exec server and its rg
    (runtime_store records and verifies each)."""
    layout = pathlib.Path(exe).parent.parent
    return [pathlib.Path(exe), *(p for p in (layout / rel for rel in OTHER_EXECUTABLES) if p.is_file())]


def pin_env(folder) -> dict:
    """What keeps a run of this copy from updating itself: npm's global prefix at a sink of the store's own (an updater
    that ignored the home's settings writes nowhere that runs). `codex exec` has no update path (measured with a newer
    version published); the home's config (HOME_CONFIG) turns the updater off too."""
    return {"npm_config_prefix": str(pathlib.Path(folder).parent / NPM_SINK)}


# ---------- every Codex binary on the machine (docs/design/git-broker.md, "Step 4, Codex: what is left", slice 2) ----------
# Each install kind keeps the binary it runs in a folder with a layout file (measured 12-07 on 0.172.0 and 0.174.0: npm's
# vendor/<triple>/ and the managed daemon's releases/<version>-<triple>/ hold codex-package.json naming its version, target
# and entrypoint). A digest is taken of that native binary, never of npm's node shim (bin/codex.js), whose text is the same
# across versions. Where an install may be: the places below, every `codex` on the owner's login-shell PATH, the global
# node_modules of npx, pnpm, bun and volta, editor extensions, and switched-on projects' own node_modules (looked for
# only there, never by reading whole package stores, caches or project trees).
LAYOUT_FILE = "codex-package.json"
_NODE_PACKAGE = pathlib.Path("lib") / "node_modules" / "@openai" / "codex"
_OPENAI = pathlib.Path("node_modules") / "@openai" / "codex"
_BREW_PREFIXES = ("/opt/homebrew", "/usr/local", "/home/linuxbrew/.linuxbrew")
_NODE_PREFIXES = ("/usr", "~/.npm-global", "~/.local")   # npm global prefixes besides nvm's and Homebrew's
_APP_FOLDERS = ("/Applications", "~/Applications")
_PNPM_HOMES = ("~/Library/pnpm", "~/.local/share/pnpm")
_EXTENSIONS = ("~/.vscode/extensions", "~/.vscode-insiders/extensions", "~/.cursor/extensions", "~/.windsurf/extensions")
WALK_CAP = 100_000   # entries one bounded walk (an extension, an app bundle) reads before it gives up
PROJECT_DEPTH = 5     # how deep in a switched-on project's folders a node_modules is looked for
SHELL_S = 15
_SHELL_MARK = "--brunna-codex-env--"
_MAGIC = (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca", b"\x7fELF")
_TRIPLE = re.compile(r"^(aarch64|arm64|x86_64|amd64|i686|armv7)[-_]")
_LAST_WHY: list[str] = [""]


class Unlistable(OSError):
    """A place an install could be in couldn't be read: the enumeration can't answer."""


def _there(p: pathlib.Path) -> bool:
    """Whether p is there (os.stat, links followed); Unlistable when that can't be told (never False for a refusal)."""
    try:
        os.stat(p)
        return True
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError as e:
        raise Unlistable(f"{p}: {e.strerror or e}") from e


def _listdir(d: pathlib.Path) -> list[pathlib.Path]:
    """d's entries, sorted; [] when d isn't there or isn't a folder; Unlistable when it can't be read."""
    try:
        return sorted(pathlib.Path(e.path) for e in os.scandir(d))
    except (FileNotFoundError, NotADirectoryError):
        return []
    except OSError as e:
        raise Unlistable(f"{d}: {e.strerror or e}") from e


def _read_regular(p, n: int | None = None) -> bytes | None:
    """The first n bytes (all, None) of p when it is a regular file, links followed; None when it isn't one or isn't
    there. Never blocks on a FIFO or a device: it is opened non-blocking and checked before it is read."""
    try:
        fd = os.open(p, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        with os.fdopen(os.dup(fd), "rb") as f:
            return f.read(n) if n is not None else f.read(1 << 20)
    except OSError:
        return None
    finally:
        os.close(fd)


def _native_file(p) -> bool:
    """Whether p is a regular file that starts as a Mach-O or ELF binary."""
    head = _read_regular(p, 4)
    return bool(head) and head in _MAGIC


def _target_ok_part(part: str) -> bool:
    """Whether a triple folder's name is a binary this machine runs: its own architecture and system, and on Apple
    silicon an Intel macOS one too (Rosetta: an Intel node's npm installs one, and its shim runs it)."""
    import platform
    arch = {"arm64": "aarch64", "aarch64": "aarch64", "x86_64": "x86_64", "amd64": "x86_64"}.get(platform.machine().lower())
    system = "darwin" if sys.platform == "darwin" else "linux" if sys.platform.startswith("linux") else None
    p = part.lower()
    p = "aarch64" + p[5:] if p.startswith("arm64") else "x86_64" + p[5:] if p.startswith("amd64") else p
    if not (arch and system and system in p):
        return False
    return p.startswith(arch) or (system == "darwin" and arch == "aarch64" and p.startswith("x86_64"))


def _native_arch(path: str) -> bool:
    """Whether a binary's triple folder is this machine's own architecture (not one it runs through Rosetta)."""
    import platform
    arch = {"arm64": "aarch64", "aarch64": "aarch64"}.get(platform.machine().lower(), platform.machine().lower())
    return any(_TRIPLE.match(x) and x.lower().replace("arm64", "aarch64", 1).startswith(arch)
               for x in pathlib.Path(path).parts)


def _foreign(path: str) -> bool:
    """Whether a path names only triple folders this machine can't run: a binary nothing here starts."""
    parts = [x for x in pathlib.Path(path).parts if _TRIPLE.match(x)]
    return bool(parts) and not any(_target_ok_part(x) for x in parts)


def _target_ok(path: str) -> bool:
    """Whether a vendor binary is one this machine runs (one of its folders names a triple it runs)."""
    return any(_target_ok_part(x) for x in pathlib.Path(path).parts if _TRIPLE.match(x))


def _layout(folder: pathlib.Path) -> dict | None:
    """{path, version} of the binary a layout folder names (its codex-package.json), None when it holds none (or isn't a
    folder). version is None when the file doesn't name one this platform records. Unlistable for a layout file that
    isn't a regular file or can't be read, an entrypoint outside the folder, or one that isn't a regular file."""
    import runtime_ports
    f = folder / LAYOUT_FILE
    try:
        os.lstat(f)
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError as e:
        raise Unlistable(f"{f}: {e.strerror or e}") from e
    raw = _read_regular(f)
    try:
        doc = json.loads(raw) if raw is not None else None
    except ValueError:
        doc = None
    entry = doc.get("entrypoint") if isinstance(doc, dict) else None
    if not isinstance(entry, str) or not entry or entry.startswith("/") or ".." in pathlib.PurePath(entry).parts:
        raise Unlistable(f"{f}: not a layout file naming its entrypoint")
    path = os.path.realpath(folder / entry)
    try:
        if not stat.S_ISREG(os.stat(path).st_mode):
            raise Unlistable(f"{f}: its entrypoint isn't a regular file")
    except FileNotFoundError:
        raise Unlistable(f"{f}: its entrypoint isn't there") from None
    except Unlistable:
        raise
    except OSError as e:
        raise Unlistable(f"{path}: {e.strerror or e}") from e
    v = str(doc.get("version") or "")
    return {"path": path, "version": v if runtime_ports.checkable_version(v) else None}


def _npm_layouts(package: pathlib.Path) -> list[dict]:
    """The native binaries an npm install of the package holds, for any machine: its platform packages' vendor/<triple>/
    layouts, nested under it or beside it (npx and a project's node_modules hoist them; pnpm keeps them beside the real
    folder its link points to), and the older single-package layout (vendor/<triple>/codex/codex)."""
    out = []
    real = pathlib.Path(os.path.realpath(package))
    for pkg in dict.fromkeys([package, real]):
        for plats in (pkg / "node_modules" / "@openai", pkg.parent):
            for plat in _listdir(plats):
                if plat.name.startswith("codex-") and plat.resolve() != real:
                    for triple in _listdir(plat / "vendor"):
                        if (got := _layout(triple)):
                            out.append(got)
    for triple in _listdir(real / "vendor"):
        if (got := _layout(triple)):
            out.append(got)
        elif _native_file(triple / "codex" / "codex"):
            out.append({"path": os.path.realpath(triple / "codex" / "codex"), "version": None})
    return list({x["path"]: x for x in out}.values())


def native_binary(exe) -> str | None:
    """The native binary a `codex` runs: itself when it is a Mach-O or ELF binary, the one its npm package holds for this
    machine when it is npm's node shim (this machine's own architecture before one it runs through Rosetta; two of the
    same kind, or none: None); None for anything else (a wrapper script names no binary that can be told)."""
    real = pathlib.Path(os.path.realpath(exe))
    head = _read_regular(real, 4)
    if head is None:
        return None
    if head in _MAGIC:
        return str(real)
    if head[:2] != b"#!" or real.parent.name != "bin":
        return None
    try:
        found = [x["path"] for x in _npm_layouts(real.parent.parent)]   # <package>/bin/codex.js
    except Unlistable:
        return None
    for pick in (lambda x: _target_ok(x) and _native_arch(x), _target_ok):
        mine = [x for x in found if pick(x)]
        if mine:
            return mine[0] if len(mine) == 1 else None
    return None


def codex_homes(extra=()) -> list[pathlib.Path]:
    """The Codex homes a managed daemon's releases may be in: the user's (codex_home()), the default one, and any other
    named (the login shell's CODEX_HOME)."""
    return list(dict.fromkeys([codex_home(), pathlib.Path.home() / ".codex", *(pathlib.Path(x) for x in extra if x)]))


def _shell_env() -> dict[str, list[str]]:
    """What the owner's shell exports, read from a login shell and an interactive login one (zsh reads .zshrc only in
    the second; `which -a codex` on the owner's PATH, the design's switch step 1): {name: [each shell's value]}, PATH
    as every entry either has. `env -0` after a marker, so what a startup file prints is passed over. Unlistable when
    either doesn't answer in SHELL_S."""
    import pwd
    shell = os.environ.get("SHELL") or pwd.getpwuid(os.getuid()).pw_shell
    out: dict[str, list[str]] = {}
    for flags in (["-l"], ["-i", "-l"]):
        try:
            r = subprocess.run([shell, *flags, "-c", f"printf '%s\\0' {_SHELL_MARK}; /usr/bin/env -0"], capture_output=True,
                               timeout=SHELL_S, stdin=subprocess.DEVNULL,
                               env={"HOME": str(pathlib.Path.home()), "USER": os.environ.get("USER", ""),
                                    "LOGNAME": os.environ.get("LOGNAME", ""), "SHELL": shell, "TERM": "dumb",
                                    "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"})
        except (OSError, subprocess.SubprocessError) as e:
            raise Unlistable(f"the login shell {shell} {' '.join(flags)}: {type(e).__name__}") from e
        mark = (_SHELL_MARK + "\0").encode()
        if r.returncode != 0 or mark not in r.stdout:
            raise Unlistable(f"the login shell {shell} {' '.join(flags)} didn't answer (exit {r.returncode})")
        for item in r.stdout.split(mark, 1)[1].split(b"\0"):
            k, sep, v = os.fsdecode(item).partition("=")
            if sep and v and v not in out.setdefault(k, []):
                out[k].append(v)
    return out


def _walk(root: pathlib.Path, add, kind: str) -> None:
    """Every Codex binary under root, a small folder that holds a package whole (an editor extension, an app bundle): each
    layout file's, and each regular Mach-O or ELF file named codex not in a triple folder this machine can't run. Links
    aren't followed; Unlistable when a folder can't be read or the walk passes WALK_CAP entries."""
    if not _there(root):
        return
    seen = 0

    def stop(e):
        raise Unlistable(f"{e.filename}: {e.strerror or e}")
    for d, dirs, files in os.walk(root, onerror=stop):
        seen += len(dirs) + len(files)
        if seen > WALK_CAP:
            raise Unlistable(f"{root}: over {WALK_CAP} entries")
        if LAYOUT_FILE in files and (x := _layout(pathlib.Path(d))) and not _foreign(x["path"]):
            add(kind, x["path"], x["version"], d)
        for f in files:
            if f in ("codex", "codex.exe"):
                p = pathlib.Path(d) / f
                if not p.is_symlink() and _native_file(p) and not _foreign(str(p)):
                    add(kind, os.path.realpath(p), None, p)


def _node_modules(root: pathlib.Path, depth: int = PROJECT_DEPTH) -> list[pathlib.Path]:
    """Every node_modules folder in root's tree down to depth folders (not inside another node_modules, .git skipped,
    links not followed): where a project-local `npx codex` would find one. Unlistable when a folder can't be read."""
    out, todo = [], [(root, 0)]
    while todo:
        d, n = todo.pop()
        for e in _listdir(d):
            if e.is_symlink() or not e.is_dir():
                continue
            if e.name == "node_modules":
                out.append(e)
            elif e.name != ".git" and n + 1 < depth:
                todo.append((e, n + 1))
    return sorted(out)


def installs(projects=None) -> list[dict] | None:
    """Every Codex binary installed on this machine (git-broker.md switch step 1, M30; slice 2): the platform's checked
    copy (the store's current); npm's under every node nvm has, Homebrew's and the other global prefixes (the shell's
    NPM_CONFIG_PREFIX too), volta's, and the global node_modules of npx (each cached run), pnpm and bun; every Codex
    home's managed daemon releases; Homebrew's formula and cask; cargo's; the desktop app's bundle and editor
    extensions that may bundle one; every `codex` on the owner's shell PATH and this process's; and each switched-on
    project's own node_modules (projects: the registry's entries, read when not given), walked last: an install there
    that no machine-wide finder reached carries project (its name), and a place there that can't be read is an entry of
    its own with that project and why, never the whole listing's failure (git-broker.md slice 5b). Each resolved to the
    native binary it runs; one this machine can't run is left out. [{kind, path, version, via[, project, why]}]: path
    None for an install whose native binary can't be told (it refuses), version None when no file names it. None when a place can't be
    read, the shell doesn't answer, or a bounded walk passes its cap, with why in installs_why(): the enumeration
    doesn't answer. Reads files and asks the shell; runs no Codex."""
    import hubconf
    import shutil
    out: dict = {}
    _LAST_WHY[0] = ""

    def add(kind, path, version, via, project=None):
        if path and _foreign(path):
            return
        key = path or f"?{via}"
        if key not in out:   # the first finder keeps it: the project walk runs last, so what the machine reaches is its
            out[key] = {"kind": kind, "path": path, "version": version, "via": str(via),
                        **({"project": project} if project else {})}

    def npm_package(kind, package, project=None):
        if not _there(package):
            return
        found = [x for x in _npm_layouts(package) if not _foreign(x["path"])]
        for x in found:
            add(kind, x["path"], x["version"], package, project)
        if not found:
            add(kind, None, None, package, project)
    try:
        sh = _shell_env()
        home = pathlib.Path.home()
        try:
            import runtime_store
            cur = runtime_store.current(NAME)
        except (OSError, ValueError) as e:
            raise Unlistable(f"the store: {e}") from e
        if cur is not None:
            add("store", os.path.realpath(cur.exe), cur.version, cur.exe)
        prefixes = [*_listdir(hubconf.nvm_dir() / "versions" / "node"),
                    *(pathlib.Path(p).expanduser() for p in (*_BREW_PREFIXES, *_NODE_PREFIXES)),
                    *(pathlib.Path(v) for v in sh.get("NPM_CONFIG_PREFIX", []))]
        for volta in dict.fromkeys([home / ".volta", *(pathlib.Path(v) for v in sh.get("VOLTA_HOME", []))]):
            prefixes += [p for p in _listdir(volta / "tools" / "image" / "packages" / "@openai")]
        for prefix in dict.fromkeys(prefixes):
            npm_package("npm", prefix / _NODE_PACKAGE)
        globals_ = [run / _OPENAI for run in _listdir(home / ".npm" / "_npx")]
        for pnpm in dict.fromkeys([*(pathlib.Path(p).expanduser() for p in _PNPM_HOMES),
                                   *(pathlib.Path(v) for v in sh.get("PNPM_HOME", []))]):
            globals_ += [g / _OPENAI for g in _listdir(pnpm / "global")]
        for bun in dict.fromkeys([home / ".bun", *(pathlib.Path(v) for v in sh.get("BUN_INSTALL", []))]):
            globals_.append(bun / "install" / "global" / _OPENAI)
        for package in dict.fromkeys(globals_):
            npm_package("package", package)
        _LAST_HOMES[:] = sh.get("CODEX_HOME", [])
        for codex_home_ in codex_homes(_LAST_HOMES):
            for pkg in _listdir(codex_home_ / "packages"):
                for rel in _listdir(pkg / "releases"):
                    if (x := _layout(rel)):
                        add("daemon", x["path"], x["version"], rel)
        for prefix in _BREW_PREFIXES:
            for ver in _listdir(pathlib.Path(prefix) / "Cellar" / "codex"):
                if _there(ver / "bin" / "codex"):
                    add("homebrew", native_binary(ver / "bin" / "codex"), None, ver / "bin" / "codex")
            for ver in _listdir(pathlib.Path(prefix) / "Caskroom" / "codex"):
                for f in _listdir(ver):
                    if f.name.startswith("codex") and _native_file(f):
                        add("homebrew", os.path.realpath(f), None, f)
        for cargo in dict.fromkeys([*(pathlib.Path(v) for v in sh.get("CARGO_HOME", [])), home / ".cargo"]):
            if _there(cargo / "bin" / "codex"):
                add("cargo", native_binary(cargo / "bin" / "codex"), None, cargo / "bin" / "codex")
        for apps in _APP_FOLDERS:
            for app in _listdir(pathlib.Path(apps).expanduser()):
                if app.suffix == ".app" and "codex" in app.name.lower():
                    _walk(app / "Contents", add, "app")
        for exts in _EXTENSIONS:
            for ext in _listdir(pathlib.Path(exts).expanduser()):
                if ext.name.lower().startswith("openai.") or "codex" in ext.name.lower():
                    _walk(ext, add, "extension")
        path = [*(x for v in sh.get("PATH", []) for x in v.split(os.pathsep)),
                *os.environ.get("PATH", "").split(os.pathsep), *hubconf.LAUNCHD_PATH.split(os.pathsep),
                str(hubconf.nvm_bin() or "")]
        for d in dict.fromkeys(path):
            f = pathlib.Path(d) / "codex"
            # a relative entry names whatever folder the caller stands in (a project's node_modules/.bin): never one
            if d and os.path.isabs(d) and _there(f) and shutil.which("codex", path=d):
                add("path", native_binary(f), None, f)
        if projects is None:
            projects = hubconf.projects()
        import policy
        for name, doc in sorted((projects or {}).items()):   # last: each its own, charged to it alone (slice 5b)
            if policy.git_platform(doc):
                try:
                    for root in _project_roots(name, doc):
                        for nm in _node_modules(root):
                            npm_package("project", nm / "@openai" / "codex", name)
                            if _there(nm / ".bin" / "codex"):
                                add("project", native_binary(nm / ".bin" / "codex"), None, nm / ".bin" / "codex", name)
                except Unlistable as e:   # this project's folders alone can't be listed: it, not the machine, answers
                    out[f"?project:{name}"] = {"kind": "project", "path": None, "version": None, "via": None,
                                               "project": name, "why": str(e)}
    except Unlistable as e:
        _LAST_WHY[0] = str(e)
        return None
    return list(out.values())


def installs_why() -> str:
    """Why the last installs() didn't answer ("" when it did)."""
    return _LAST_WHY[0]


def _project_roots(name: str, doc: dict) -> list[pathlib.Path]:
    """A switched-on project's folders a Codex package could be installed in (its workspace, runtime folder and
    allow_write places)."""
    import git_broker
    try:
        return git_broker.project_roots({**doc, "name": name})
    except Exception:   # noqa: BLE001 (can't be told: the enumeration can't answer)
        raise Unlistable(f"{name}'s folders can't be read from its entry")


# ---------- the processes that may be Codex (git-broker.md switch step 3, r4 X1, r5 S2/S3; slice 3) ----------
# Codex's code-signing identity (M30, 12-04: every Codex binary found, npm's, the store's, the daemon's releases and the
# code-mode host, is signed by this team with this identifier)
SIGNING_TEAM, SIGNING_ID = "2DC432GLL2", "codex"
# folders on macOS's sealed system volume: nothing can be installed there, so no Codex is looked for by signature in them
_SEALED = ("/System/", "/usr/bin/", "/usr/sbin/", "/usr/libexec/", "/bin/", "/sbin/")
_UNSEALED = ("/System/Volumes/",)   # the data volume's firmlinks: written like any folder
PS_TIMEOUT_S = 30
_LAST_HOMES: list[str] = []   # the Codex homes the shell named at the last installs() (its CODEX_HOME)


def _known_homes() -> list[str]:
    """The shell's CODEX_HOME as last found: this process's installs(), else the last rollout scan's record (the hook
    path and doctor never ask the login shell themselves)."""
    if _LAST_HOMES:
        return list(_LAST_HOMES)
    import hubconf
    try:
        got = json.loads((hubconf.STATE / "git-broker" / SCAN_RESULT).read_text()).get("shell_homes")
    except (OSError, ValueError, AttributeError):
        return []
    return [str(h) for h in got if isinstance(h, str)] if isinstance(got, list) else []
CODESIGN_TIMEOUT_S = 30


def install_places(found: list[dict] | None = None) -> tuple[set[str], list[str]] | None:
    """Where a Codex install is on this machine: (each install's binary, its package or release folder, the store's
    folder and every Codex home's packages). A folder only when it holds nothing but Codex (a package, a release), never
    a bin folder on PATH, where an install's own binary is named instead. None when installs() can't answer."""
    import runtime_store
    found = installs() if found is None else found
    if found is None:
        return None
    files, folders = set(), []
    for t in found:
        if t.get("path"):
            files.add(os.path.realpath(t["path"]))
        via = t.get("via") or ""
        if via and os.path.isdir(via) and t.get("kind") in ("npm", "package", "project", "daemon", "app", "extension"):
            folders.append(os.path.realpath(via))
    folders.append(os.path.realpath(runtime_store.root(NAME)))
    folders += [os.path.realpath(h / "packages") for h in codex_homes(_LAST_HOMES)]
    return files, sorted(set(folders))


def _signed_codex(exe: str, cache: dict) -> bool | None:
    """Whether exe is signed as Codex (codesign's TeamIdentifier and Identifier); False when it is signed otherwise or
    not signed; None when that can't be read."""
    if exe in cache:
        return cache[exe]
    try:
        r = subprocess.run(["/usr/bin/codesign", "-dv", "--verbose=2", exe], capture_output=True, text=True,
                           timeout=CODESIGN_TIMEOUT_S, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        cache[exe] = None
        return None
    text = r.stderr or ""
    if r.returncode != 0:
        cache[exe] = False if "code object is not signed at all" in text else None
        return cache[exe]
    team = re.search(r"^TeamIdentifier=(\S+)$", text, re.M)
    ident = re.search(r"^Identifier=(\S+)$", text, re.M)
    cache[exe] = bool(team and ident and team[1] == SIGNING_TEAM and ident[1] == SIGNING_ID)
    return cache[exe]


def codex_processes(found: list[dict] | None = None) -> list[dict] | None:
    """Every process of this user that is, or may be, a Codex (switch step 3): a superset, any hit refuses the rebuild.
    Over this uid's processes only (N1), but this one: an executable that is an install's binary or lies in a Codex
    place (install_places), a name or command whose program holds "codex" in any case, a command naming the npm package
    (the shim runs as node), an executable signed as Codex (macOS, off the sealed system folders), and one whose
    executable can't be resolved (unless it ended meanwhile) or whose signature can't be read.
    [{pid, exe, command, why}], why one of location, name, package, signature, unresolvable, unreadable-signature.
    None when the installs can't be listed, or the process table can't be read, the listing fails or times out, or it
    doesn't hold this very process: the rebuild refuses then."""
    import runtime_ports
    places = install_places(found)
    if places is None:
        return None
    files, folders = places
    try:
        r = subprocess.run(["/bin/ps", "-axww", "-o", "pid=,uid=,stat=,command="], capture_output=True, text=True,
                           timeout=PS_TIMEOUT_S, stdin=subprocess.DEVNULL, errors="surrogateescape")
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    me, uid, rows = os.getpid(), os.getuid(), []
    for line in r.stdout.splitlines():
        parts = line.split(None, 3)
        if len(parts) < 3 or not parts[0].isdigit() or not parts[1].isdigit():
            continue
        if int(parts[1]) == uid and not parts[2].startswith("Z"):   # a zombie runs nothing: only its parent's to reap
            rows.append((int(parts[0]), parts[3] if len(parts) > 3 else ""))
    if not any(pid == me for pid, _c in rows):
        return None
    out, signed = [], {}
    for pid, command in rows:
        if pid == me:
            continue
        exe = runtime_ports.process_path(pid)
        # the program and its first argument (the npm shim started by its bin link runs as `node …/bin/codex`)
        argv = command.split(" ", 2)[:2]
        why = None
        if exe is None:
            try:   # strict: a lookup that failed is never taken as "it ended"
                if not runtime_ports.process_starts([pid], strict=True).get(pid):
                    continue   # it ended meanwhile
            except runtime_ports.SessionsUnknown:
                return None
            why = "unresolvable"
        elif exe in files or any(exe.startswith(f + "/") for f in folders):
            why = "location"
        elif "codex" in os.path.basename(exe).lower() or any("codex" in os.path.basename(a).lower() for a in argv):
            why = "name"
        elif PACKAGE in command:
            why = "package"
        elif sys.platform == "darwin" and (not exe.startswith(_SEALED) or exe.startswith(_UNSEALED)):
            got = _signed_codex(exe, signed)
            why = "signature" if got else ("unreadable-signature" if got is None else None)
        if why:
            out.append({"pid": pid, "exe": exe, "command": command[:200], "why": why})
    return out


# ---------- the user's Codex configs (git-broker.md, "A Codex session in a folder with no rendered file", r4 S1, r6 S3/S4) ----------
# A session in a folder that loads no rendered file runs under the user's own config. The criterion: a config refuses if
# a session under it, in any folder, could write a switched-on project's git dir or a fence name in its folders; one
# that can't be read, or holds a construct whose reach isn't measured, refuses too. Requirements (/etc/codex/
# requirements.toml, the managed preferences' requirements) only narrow what may be chosen, so they aren't read.
SYSTEM_LAYERS = ("/etc/codex/config.toml", "/etc/codex/managed_config.toml")
MANAGED_PREFS = "com.openai.codex"
MANAGED_DIR = "/Library/Managed Preferences"
_SAFE_MODES = (None, "read-only", "workspace-write")
_SAFE_BUILTINS = (":read-only", ":workspace")   # a session's own folder and the temp folders: measured (M19, M22, M25)


def _config_layers() -> list[tuple[str, dict | None, str | None]]:
    """(where, its settings, why it can't be read) for every Codex config a session may layer: each Codex home's
    config.toml (the shell's CODEX_HOME too), the system ones, and the macOS managed preferences' config_toml_base64."""
    import base64
    import plistlib
    import tomllib
    out = []

    def toml(where, text):
        try:
            out.append((where, tomllib.loads(text), None))
        except ValueError as e:
            out.append((where, None, str(e)[:200]))
    for f in [h / "config.toml" for h in codex_homes(_known_homes())] + [pathlib.Path(x) for x in SYSTEM_LAYERS]:
        try:
            text = f.read_text()
        except FileNotFoundError:
            continue
        except UnicodeDecodeError as e:
            out.append((str(f), None, str(e)[:200]))
            continue
        except OSError as e:
            out.append((str(f), None, e.strerror or type(e).__name__))
            continue
        toml(str(f), text)
    if sys.platform == "darwin":
        base = pathlib.Path(MANAGED_DIR)
        import pwd
        user = pwd.getpwuid(os.getuid()).pw_name
        for f in (base / f"{MANAGED_PREFS}.plist", base / user / f"{MANAGED_PREFS}.plist",
                  pathlib.Path.home() / "Library" / "Preferences" / f"{MANAGED_PREFS}.plist"):
            try:
                prefs = plistlib.loads(f.read_bytes())
            except FileNotFoundError:
                continue
            except (OSError, ValueError, plistlib.InvalidFileException) as e:
                out.append((str(f), None, str(e)[:200] or type(e).__name__))
                continue
            raw = prefs.get("config_toml_base64") if isinstance(prefs, dict) else None
            if raw is None:
                continue
            try:
                text = base64.b64decode(raw, validate=True).decode()
            except (ValueError, TypeError) as e:
                out.append((f"{f} config_toml_base64", None, str(e)[:200]))
                continue
            toml(f"{f} config_toml_base64", text)
    return out


def _fold(p: str) -> str:
    """A real path compared as the volume would: macOS's volumes are taken as case-insensitive (a path differing only
    in case reaches the same folder), so it is compared casefolded there."""
    p = os.path.realpath(p)
    return p.casefold() if sys.platform == "darwin" else p


def _under(a: str, b: str) -> bool:
    """Whether path a is b or inside it (b may be /), both _fold-ed."""
    return a == b or a.startswith(b.rstrip("/") + "/")


def _overlaps(path: str, roots: list[str]) -> bool:
    p = _fold(path)
    return any(_under(p, r) or _under(r, p) for r in roots)


def _entry_path(key: str) -> str | None:
    """A permission profile's filesystem key as a path: absolute ones, `~/…`, and the specials measured (`:root`,
    `:slash_tmp`, `:tmpdir`); None for anything else (its reach can't be told)."""
    import tempfile
    special = {":root": "/", ":slash_tmp": "/tmp", ":tmpdir": os.environ.get("TMPDIR") or tempfile.gettempdir()}
    if key in special:
        return special[key]
    key = os.path.expanduser(key)
    if any(c in key for c in "*?[{"):   # a glob: its reach isn't told by a path
        return None
    return key if os.path.isabs(key) else None


def _settings_problems(where: str, s: dict, perms: dict, roots: list[str]) -> list[str]:
    out = []
    mode = s.get("sandbox_mode")
    if mode == "danger-full-access":
        out.append(_("{where}: sandbox_mode = \"danger-full-access\" lets a session write anywhere", where=where))
    elif mode not in _SAFE_MODES:
        out.append(_("{where}: sandbox_mode = {mode} isn't a mode whose reach is known", where=where, mode=mode))
    ww = s.get("sandbox_workspace_write") or {}
    for r in (ww.get("writable_roots") or []) if isinstance(ww, dict) else [None]:
        p = _entry_path(r) if isinstance(r, str) else None
        if p is None:
            out.append(_("{where}: writable_roots holds {root}, whose reach can't be told", where=where, root=r))
        elif _overlaps(p, roots):
            out.append(_("{where}: writable_roots holds {root}, which reaches into a switched-on project's folders",
                         where=where, root=r))
    dp = s.get("default_permissions")
    if dp is not None and (not isinstance(dp, str) or (dp.startswith(":") and dp not in _SAFE_BUILTINS)):
        out.append(_("{where}: default_permissions = {name} isn't a profile whose reach is known", where=where, name=dp))
    elif isinstance(dp, str) and not dp.startswith(":") and dp not in perms:
        out.append(_("{where}: default_permissions names {name}, which no layer defines", where=where, name=dp))
    return out


def _profile_problems(where: str, name: str, perms: dict, roots: list[str]) -> list[str]:
    """A [permissions.<name>] profile, with what it extends, over every definition of each name in any layer or home
    (perms: {name: [definitions]}; how Codex merges them isn't measured, so each one counts): any write entry reaching
    into a root, or whose reach can't be told, refuses; an entry other than read, write or deny refuses."""
    seen, out, todo = set(), [], [name]
    while todo:
        name = todo.pop()
        if name is None or name in seen:
            continue
        seen.add(name)
        if not isinstance(name, str):
            out.append(_("{where}: the permission profile {name} can't be followed", where=where, name=name))
            continue
        if name.startswith(":"):
            if name not in _SAFE_BUILTINS:
                out.append(_("{where}: a permission profile extends {name}, whose reach isn't known", where=where,
                             name=name))
            continue
        if not perms.get(name):
            out.append(_("{where}: the permission profile {name} can't be followed", where=where, name=name))
            continue
        for d in perms[name]:
            fs = d.get("filesystem") or {} if isinstance(d, dict) else None
            if not isinstance(fs, dict):
                out.append(_("{where}: the permission profile {name} can't be read", where=where, name=name))
                continue
            for key, val in fs.items():
                if val not in ("read", "write", "deny"):
                    out.append(_("{where}: [permissions.{name}.filesystem] {key} isn't an entry whose reach is known",
                                 where=where, name=name, key=key))
                elif val == "write" and (p := _entry_path(key)) is None:
                    out.append(_("{where}: [permissions.{name}.filesystem] {key} = \"write\", whose reach can't be "
                                 "told", where=where, name=name, key=key))
                elif val == "write" and _overlaps(p, roots):
                    out.append(_("{where}: [permissions.{name}.filesystem] {key} = \"write\" reaches into a "
                                 "switched-on project's folders", where=where, name=name, key=key))
            todo.append(d.get("extends"))
    return out


def _platform_server(name, s) -> bool:
    """The platform's own MCP server, as mcp_server.config registers it: named as the CLI, running this hub's CLI (its
    link in ~/.local/bin, or bin/ itself) with `mcp`, or bin/py with the CLI script and `mcp`, each compared by where it
    resolves; a server with the name that runs anything else is any server."""
    import names
    if str(name) not in names.all("cli") or not isinstance(s, dict) or not isinstance(s.get("command"), str) \
            or not os.path.isabs(os.path.expanduser(s["command"])) or s.get("cwd") is not None:
        return False   # a relative path runs from wherever Codex starts it
    here = pathlib.Path(__file__).resolve().parent
    real = os.path.realpath(os.path.expanduser(s["command"]))
    clis = {os.path.realpath(d / n) for n in names.all("cli") for d in (pathlib.Path.home() / ".local" / "bin", here)}
    clis |= {os.path.realpath(here / "agenthub")}
    args = s.get("args")
    if args == ["mcp"]:
        return real in clis
    return real == os.path.realpath(here / "py") and isinstance(args, list) and len(args) == 2 and args[1] == "mcp" \
        and isinstance(args[0], str) and os.path.isabs(args[0]) and os.path.realpath(args[0]) in clis


def _mcp_off(layers) -> set[str]:
    """The MCP servers every layer and profile that names them leaves disabled (Codex merges the layers: one that
    enables a server, or doesn't say, keeps it on)."""
    seen: dict = {}
    for _w, doc, _why in layers:
        if not isinstance(doc, dict):
            continue
        profiles = doc.get("profiles") if isinstance(doc.get("profiles"), dict) else {}
        for servers in [doc.get("mcp_servers")] + [x.get("mcp_servers") for x in profiles.values() if isinstance(x, dict)]:
            for n, sv in (servers or {}).items() if isinstance(servers, dict) else []:
                seen[n] = seen.get(n, True) and isinstance(sv, dict) and sv.get("enabled") is False
    return {n for n, off in seen.items() if off}


def _mcp_problems(where: str, doc: dict, profiles: dict, off=frozenset()) -> list[str]:
    """Each MCP server in a config layer (or one of its profiles) that a session could call without asking (M34: under
    approval_policy never, only `prompt` refuses every tool, a read-only hint included): every server but the
    platform's own needs default_tools_approval_mode = "prompt" and no tool set otherwise; a disabled one is left."""
    out = []
    sets = [(where, doc.get("mcp_servers"))] + [(f"{where} [profiles.{n}]", x.get("mcp_servers"))
                                                for n, x in profiles.items() if "mcp_servers" in x]
    for w, servers in sets:
        if servers is None:
            continue
        if not isinstance(servers, dict):
            out.append(_("{where}: [mcp_servers] can't be read", where=w))
            continue
        for name, sv in servers.items():
            if not isinstance(sv, dict):
                out.append(_("{where}: [mcp_servers.{server}] can't be read", where=w, server=name))
                continue
            if _platform_server(name, sv) or name in off:
                continue
            tools = sv.get("tools")
            loose = sorted(str(t) for t, v in tools.items() if not isinstance(v, dict) or
                           v.get("approval_mode", "prompt") != "prompt") if isinstance(tools, dict) else \
                ([] if tools is None else ["*"])
            if sv.get("default_tools_approval_mode") != "prompt" or loose:
                out.append(_("{where}: the MCP server {server} runs with your authority, outside a session's profile, "
                             "and a session could call it without asking: set default_tools_approval_mode = \"prompt\" "
                             "on it and no tool's approval_mode otherwise{tools}", where=w, server=name,
                             tools=f" ({', '.join(loose)})" if loose else ""))
    return out


def mcp_problems() -> list[str]:
    """_mcp_problems over every user, system and managed layer (what unconfined reads for a rebuilt project, so a
    server added after the switch holds its sessions); a layer that can't be read is one too."""
    out = []
    layers = _config_layers()
    off = _mcp_off(layers)
    for where, doc, why in layers:
        if doc is None:
            out.append(_("{where} can't be read ({why})", where=where, why=why))
            continue
        profiles = doc.get("profiles") if isinstance(doc.get("profiles"), dict) else {}
        out += _mcp_problems(where, doc, {n: x for n, x in profiles.items() if isinstance(x, dict)}, off)
    return out


def config_problems(roots, rendered=(), worktrees=()) -> list[str]:
    """Why the user's Codex configs could let a session write a switched-on project's git dir or a fence name in its
    folders (roots: the project's folders), each said with where: a layer that can't be read; danger-full-access, or an
    unknown mode or built-in profile; writable_roots or a permission profile's write entry over, at or inside a root,
    or one whose reach can't be told (a glob, a relative path); a profile holding its own [permissions]; a trusted
    [projects] entry above a root (a session there writes the root's .git, M25), or inside one at a folder with no
    rendered file (rendered: the folders that have one); and each folder inside a root that is a project of its own to
    Codex (worktrees: a linked worktree or nested repo, M22) with no rendered file. A trusted folder elsewhere is a
    layer too: its own .codex/config.toml is read. Paths are compared as the volume would (_fold). Only reads."""
    roots = [_fold(r) for r in roots]
    done = {_fold(f) for f in rendered}
    out = []
    layers = _config_layers()
    trusted = []
    for _where, doc, _why in list(layers):
        for key, entry in (doc.get("projects") or {}).items() if isinstance(doc, dict) and \
                isinstance(doc.get("projects"), dict) else []:
            if isinstance(entry, dict) and entry.get("trust_level") == "trusted":
                trusted.append((_where, str(key)))
    for _where, key in trusted:   # a session there loads the folder's own config (the platform's rendered ones aside)
        f = pathlib.Path(os.path.expanduser(key)) / TOOL_FOLDER / "config.toml"
        if _fold(str(f.parent.parent)) in done:
            continue
        try:
            text = f.read_text()
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError as e:
            layers.append((str(f), None, e.strerror or type(e).__name__))
            continue
        import tomllib
        try:
            layers.append((str(f), tomllib.loads(text), None))
        except ValueError as e:
            layers.append((str(f), None, str(e)[:200]))
    mcp_off = _mcp_off(layers)
    perms: dict = {}
    for _where, doc, _why in layers:
        if isinstance(doc, dict) and isinstance(doc.get("permissions"), dict):
            for n, d in doc["permissions"].items():
                perms.setdefault(n, []).append(d)
    for where, doc, why in layers:
        if doc is None:
            out.append(_("{where} can't be read ({why})", where=where, why=why))
            continue
        profiles = doc.get("profiles") or {}
        if not isinstance(profiles, dict) or not all(isinstance(x, dict) for x in profiles.values()):
            out.append(_("{where}: [profiles] can't be read", where=where))
            profiles = {}
        for n, x in profiles.items():
            if "permissions" in x:
                out.append(_("{where}: [profiles.{name}] holds its own [permissions], whose effect isn't measured",
                             where=where, name=n))
        sets = [(where, doc)] + [(f"{where} [profiles.{n}]", {**doc, **x}) for n, x in profiles.items()]
        for w, st in sets:
            out += _settings_problems(w, st, perms, roots)
        for name in (doc.get("permissions") or {}) if isinstance(doc.get("permissions"), dict) else []:
            out += _profile_problems(where, name, perms, roots)
        out += _mcp_problems(where, doc, profiles, mcp_off)
        for key, entry in (doc.get("projects") or {}).items() if isinstance(doc.get("projects"), dict) else []:
            if not isinstance(entry, dict) or entry.get("trust_level") != "trusted":
                continue
            p = _fold(os.path.expanduser(str(key)))
            if any(_under(r, p) and p != r for r in roots):
                out.append(_("{where}: {folder} is trusted and holds a switched-on project's folder, so a Codex session "
                             "there could write its .git: untrust it", where=where, folder=key))
            elif any(_under(p, r) for r in roots) and p not in done:
                out.append(_("{where}: {folder} is trusted but has no rendered profile, so a Codex session there runs "
                             "under the user's config: untrust it", where=where, folder=key))
    for wt in worktrees:
        p = _fold(wt)
        if any(_under(p, r) and p != r for r in roots) and p not in done:
            out.append(_("{folder} is a repo or linked worktree of its own inside a switched-on project's folders with "
                         "no rendered Codex profile: a Codex session there loads none (remove it for the switch)",
                         folder=wt))
    return out


def _process_names(procs: list[dict]) -> str:
    shown = [f"{os.path.basename(x['exe'] or '') or x['command'].split(' ', 1)[0] or '?'}({x['pid']}, {x['why']})"
             for x in procs[:8]]
    return ", ".join(shown) + (", …" if len(procs) > 8 else "")


def switch_refusals(project: str, doc: dict, rendered: bool = False, found: bool = True, worktrees=()) -> list[str]:
    """Codex's reasons the project can't be rebuilt onto the broker now (git-broker.md switch steps 2 and 3). Always: no
    process of the owner's that is or may be Codex (codex_processes; the fenced file is rendered whatever is installed,
    and a Codex no listing covers is still caught by its name or signature). When Codex is found or listed (found,
    runtime_ports.switch_runtimes): its installs listed, the workspace and every rendered folder trusted in the user's
    Codex config (an untrusted folder doesn't load its rendered file; a linked worktree takes its main repo's trust,
    M22), and the user's configs (config_problems; worktrees: the repos' linked worktrees). rendered: also each session
    folder's rendered file as recorded and nothing else of the project's that Codex would load (after the rebuild's own
    render, inside its hold). Only reads."""
    import registry
    out = []
    listed = installs()
    if listed is None:
        return [_("Codex's installs on this machine can't be listed ({why}): try again", why=installs_why() or "-")]
    procs = codex_processes(listed)
    if procs is None:
        out.append(_("which processes may be Codex can't be found out (the process listing failed): try again"))
    else:
        unknown = [x for x in procs if x["why"] in ("unresolvable", "unreadable-signature")]
        if (codex := [x for x in procs if x not in unknown]):
            out.append(_("Codex runs ({who}): close every Codex (the app, the CLI, its daemon with codex app-server "
                         "stop) for the switch, then run the rebuild", who=_process_names(codex)))
        if unknown:
            out.append(_("programs run whose executable can't be read, so they can't be told from Codex ({who}): "
                         "restart or close them (a program updated while it ran is one), then run the rebuild",
                         who=_process_names(unknown)))
    if not found and not listed:
        return out
    ws = registry.dirs({**doc, "name": project}).get("workspace")
    if sys.platform != "darwin":
        out.append(_("Codex's own sandbox isn't measured on this system"))
    elif ws:
        try:
            trust = folder_trust(ws)
        except ValueError as e:
            trust = None
            out.append(str(e))
        else:
            if trust != "trusted":
                out.append(_("{folder} isn't trusted in Codex's config, so a Codex session there wouldn't load the "
                             "platform's profile: brunna user-settings --trust {project} --runtime codex, then run the "
                             "rebuild", folder=ws, project=project))
        rec = _rendered(project)
        folders = list((rec.get("folders") or {}) if rec.get("workspace") == str(ws) else {})
        try:
            roots = [str(r) for r in _project_roots(project, doc)]
        except Unlistable as e:
            roots = None
            out.append(str(e))
        if roots is not None:   # before the rebuild's render: the folders it will render
            out += config_problems(roots, folders if rendered else [str(f) for f in session_folders(ws)], worktrees)
        if rendered:
            if not folders:
                out.append(_("{project}'s Codex profile wasn't rendered (render-project-settings)", project=project))
            for f in folders:
                if (why := static_confinement(project, ws, f, files_only=True)):
                    out.append(_("{folder}: {why}", folder=f, why=why))
                    continue
                try:
                    own = folder_trust(f)
                except ValueError as e:
                    out.append(str(e))
                    continue
                inside = (os.path.realpath(f) + "/").startswith(os.path.realpath(ws) + "/")
                if own != "trusted" and not (inside and trust == "trusted" and own is None):
                    out.append(_("{folder} isn't trusted in Codex's config, so a Codex session there wouldn't load the "
                                 "platform's profile: brunna user-settings --trust {project} --runtime codex, then run "
                                 "the rebuild", folder=f, project=project))
    return out


def user_copy() -> pathlib.Path | None:
    """The user's own codex, nvm's global one (runtime-versions.md section 8), or None."""
    import hubconf
    d = hubconf.nvm_bin()
    return d / "codex" if d and (d / "codex").exists() else None


def install_global(version: str) -> None:
    """Raise the user's own copy (nvm's global one) to this version (D12). Raises RuntimeError."""
    import tempfile
    if not _SEMVER.match(version or ""):
        raise RuntimeError(_("not a version: {version!r}", version=version))
    try:
        r = subprocess.run([_npm(), "install", "-g", f"{PACKAGE}@{version}", "--no-audit", "--no-fund", "--ignore-scripts"],
                           capture_output=True, text=True, timeout=900, env=_npm_env(), stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as e:
        raise RuntimeError(_("npm install did not run: {error}", error=type(e).__name__)) from e
    if r.returncode != 0:
        raise RuntimeError(_("npm install failed (exit {code})", code=r.returncode))
    exe = user_copy()
    import hubconf
    with tempfile.TemporaryDirectory(dir=hubconf.private_tmp()) as home:   # never the user's Codex home
        said = version_of(exe, env={"HOME": home, "CODEX_HOME": home, "PATH": hubconf.LAUNCHD_PATH}) if exe else None
    if said != version:
        raise RuntimeError(_("the installed codex does not say version {version}", version=version))


# ---------- the run's Codex home (Step 1 r2, B1 and section 2) ----------

# Every key is measured to load under --strict-config on 0.167.0 and 0.169.0. Each widening a run needs is a -c of its
# own (run_args), so the file is the tightest form. Never [hooks], hooks.json, [projects], mcp_servers or a profile.
HOME_CONFIG = """# The platform's Codex home for one run (written by brunna for that run, removed after it)
check_for_update_on_startup = false
cli_auth_credentials_store = "file"
web_search = "disabled"
default_permissions = ":read-only"
approval_policy = "never"
project_doc_max_bytes = 0

[features]
shell_tool = false
unified_exec = false
apps = false
plugins = false
goals = false
multi_agent_v2 = false
daemon_auto_start = false
in_app_updates = false
view_image = false
sleep_tool = false
memories = false
hooks = false
shell_snapshot = false
image_generation = false

[agents]
enabled = false

[tools.experimental_request_user_input]
enabled = false

[skills]
include_instructions = false

[analytics]
enabled = false
"""
RUNS = "runs"
RUN_HOME_MAX_AGE_S = 86400
GRACE_S = 10   # SIGTERM, then this long before SIGKILL: a run killed mid-refresh may still write the new login (r2 S5)
TEMP_ROOTS = ("/tmp", "/private/tmp", "/var/folders", "/private/var/folders")
PROFILE = "brunna-run"


def _listed_models() -> set[str]:
    """The models the owner's account lists (visibility "list"), from the catalog Codex keeps in the user's Codex home;
    empty when there is none to read or it is older than MODELS_CACHE_DAYS. Names only: nothing of the login is in it."""
    import datetime
    text = _read_regular(codex_home() / MODELS_CACHE, MODELS_CACHE_MAX)
    try:
        got = json.loads(text) if text else None
        at = datetime.datetime.fromisoformat(got["fetched_at"]) if isinstance(got, dict) else None
        if at is None or datetime.datetime.now(datetime.timezone.utc) - at > datetime.timedelta(days=MODELS_CACHE_DAYS):
            return set()
    except (ValueError, KeyError, TypeError):   # half written, not UTF-8, or no date that can be read
        return set()
    rows = got.get("models")
    return {m["slug"] for m in (rows if isinstance(rows, list) else []) if isinstance(m, dict)
            and isinstance(m.get("slug"), str) and m.get("visibility") == "list"}


def _runs_version() -> str | None:
    """The version platform runs are on: the store's current copy, or the one under check. None: no copy."""
    if _CHECKED:
        return version_of(_CHECKED)
    import runtime_store
    try:
        e = runtime_store.current(NAME)
    except (OSError, ValueError):   # the store can't be read: the run itself says so
        return None
    return e.version if e else None


def models() -> dict[str, str]:
    """group → model for the account logged in here and the version its runs are on (see MODELS)."""
    listed = _listed_models()
    if not listed:
        return dict(MODELS)
    version = _runs_version()

    def known(m):
        since = MODEL_FROM.get(m)
        return since is None or (version is not None and _vnum(version) >= _vnum(since))
    return {g: next((m for m in PREFERRED.get(g, ()) if m in listed and known(m)), floor) for g, floor in MODELS.items()}


def user_auth_file() -> pathlib.Path:
    """The user's Codex login file ($CODEX_HOME or ~/.codex), resolved: what a run's home links to (M9)."""
    return pathlib.Path(os.path.realpath(codex_home() / "auth.json"))


def run_home() -> pathlib.Path:
    """A fresh Codex home for one run, <runtimes>/codex/runs/<random>/ (mode 700): HOME_CONFIG, auth.json a link to the
    user's login file when there is one, and home/, the run's HOME. Homes a crash left are removed first. The caller
    removes it (end_run_home)."""
    import secrets
    import shutil
    import time
    base = _store() / RUNS
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    now = time.time()
    for old in base.iterdir():
        try:
            if old.is_dir() and not old.is_symlink() and now - old.lstat().st_mtime > RUN_HOME_MAX_AGE_S:
                shutil.rmtree(old, ignore_errors=True)
        except OSError:
            pass
    d = base / secrets.token_hex(8)
    d.mkdir(mode=0o700)
    (d / "config.toml").write_text(HOME_CONFIG)
    (d / "home").mkdir(mode=0o700)
    auth = user_auth_file()
    if auth.is_file():
        (d / "auth.json").symlink_to(auth)
    return d


def end_run_home(home) -> None:
    import shutil
    if home and pathlib.Path(home).parent == _store() / RUNS:
        shutil.rmtree(home, ignore_errors=True)


def run_env(home, base: dict | None = None) -> dict:
    """A run's environment: minimal, never the caller's whole one (M6: it reaches every tool shell): the run's own HOME and
    Codex home, a private TMPDIR, the platform's markers (HUB_LLM_POINT, the confinement marker), the language, and the
    system's PATH (the native binary needs no node)."""
    base = os.environ if base is None else base
    keep = {k: v for k, v in base.items() if k in ("LANG", "LC_ALL", "LC_CTYPE", "USER", "LOGNAME", "HUB_LLM_POINT")
            or k.endswith("_CONFINED")}
    tmp = pathlib.Path(home) / "tmp-run"
    tmp.mkdir(mode=0o700, exist_ok=True)
    keep.update(HOME=str(pathlib.Path(home) / "home"), CODEX_HOME=str(home), TMPDIR=str(tmp), PATH="/usr/bin:/bin")
    keep["npm_config_prefix"] = str(_store() / NPM_SINK)   # pin_env's sink
    return keep


def _toml(s: str) -> str:
    return json.dumps(str(s), ensure_ascii=False)   # a TOML basic string: JSON's escapes are TOML's


# Folders denied whole whatever lives in them, the run's own folder and its version's vendor folder read back (r2 review
# S5): where the user's other files, other volumes and other installed software are, beyond the home
WIDE_DENIES = ("/Users", "/Volumes", "/opt", "/usr/local", "/home")


def platform_denies() -> list[str]:
    """What every run's profile denies, from the same sources the policy's sandboxes use (seatbelt.read_denies): the user's
    home and the wide folders, the temp roots, the store's Codex folder, every credential place (policy.credentials: the
    settings' credentials, policy.CREDENTIALS, each protected runtime's), every project root, the services, the bare
    repos, the memory copies, the bus, the hub's state and logs, the evals, the instance with its secrets and data, the
    keychains. Raises ValueError when any of it can't be computed: a run is refused then, never run with less."""
    import hubconf
    import policy
    try:
        home = pathlib.Path.home()
        dirs, files = policy.credentials()
        places = [home, *(pathlib.Path(w) for w in WIDE_DENIES), *(pathlib.Path(t) for t in TEMP_ROOTS), _store(),
                  *dirs, *files, *hubconf.project_roots(), hubconf.p("workspace_root"), hubconf.p("services_root"),
                  hubconf.p("git_origin"), hubconf.p("memory_copies", "~/.memory-copies"), hubconf.BUS_DIR,
                  hubconf.STATE, hubconf.LOGS, hubconf.evals_path(), hubconf.secrets_dir(), hubconf.data_dir(),
                  hubconf.instance_home(), home / "Library" / "Keychains"]
    except Exception as e:   # noqa: BLE001 (what fails is said, and the run refused)
        raise ValueError(_("the places a Codex run is denied can't be computed ({error}): not run",
                           error=type(e).__name__)) from None
    out = []
    for p in places:
        if p is None:
            continue
        for s in dict.fromkeys([str(p), os.path.realpath(p)]):   # as given and as it resolves (/tmp, /var: links)
            if os.path.isabs(s) and os.path.exists(s) and s not in out:   # a profile names what is there
                out.append(s)
    return out


def profile_entries(read=(), write=(), exe: str | None = None) -> dict[str, str]:
    """The run's permission profile's filesystem entries (r2 S2, S3, S4, S5): platform_denies(); the folders the run works
    in, and the running version's own vendor folder (its code-mode host and rg) read back; each written path, with deny
    globs on git's own files under it (a .gitattributes made mid-run would be read by Codex's git). A more specific entry
    wins over a deny around it (measured). ValueError when the denies can't be computed."""
    out = {p: "deny" for p in platform_denies()}
    if exe:
        out[os.path.realpath(pathlib.Path(exe).parent.parent)] = "read"
    for p in read:
        out[os.path.realpath(p)] = "read"
    for p in write:
        real = os.path.realpath(p)
        out[real] = "write"
        if os.path.isdir(real):
            out[f"{real}/**/.git*"] = "deny"
    return out


def run_args(model: str | None, entries: dict[str, str], shell: bool = False, system: str | None = None,
             shell_env: dict[str, str] | None = None, web: bool = False) -> list[str]:
    """The -c list a run and its check before it both get (one function, so they can't differ). Not -m and not
    --strict-config: `debug prompt-input` takes neither (r2 nits). shell_env: variables set for the tool shell alone
    (shell_environment_policy.set), never for Codex itself: a branch call's TMPDIR is a folder the agent writes. web: a run
    whose rules give it the open web (has_web); it comes from OpenAI's side, the run's own network stays off."""
    args = ["-c", 'web_search="live"' if web else 'web_search="disabled"']   # also on the command line: the home's file isn't the only word (S3)
    if model:
        args += ["-c", f"model={_toml(model)}"]
    if system:
        args += ["-c", f"developer_instructions={_toml(system)}"]
    if shell:
        args += ["-c", "features.shell_tool=true", "-c", "features.unified_exec=true"]
    if shell_env:
        # a shell of the run's own environment, nothing inherited past core, and no login shell (whose profile, macOS's
        # path_helper, puts the system's folders before the run's PATH; measured 12-15)
        args += ["-c", "shell_environment_policy.set={" + ", ".join(f"{_toml(k)} = {_toml(v)}" for k, v in shell_env.items()) + "}",
                 "-c", 'shell_environment_policy.inherit="core"', "-c", "allow_login_shell=false"]
    table = ", ".join(f"{_toml(k)} = {_toml(v)}" for k, v in entries.items())
    args += ["-c", f"permissions.{PROFILE}.extends=\":read-only\"", "-c", f"permissions.{PROFILE}.filesystem={{{table}}}",
             "-c", f"permissions.{PROFILE}.network.enabled=false", "-c", f"default_permissions={_toml(PROFILE)}"]
    return args


# ---------- the shape a run sees, before and after (runtime-versions.md section 4, V-M1) ----------

PINNED_NESTED = frozenset({"apply_patch", "list_mcp_resource_templates", "list_mcp_resources", "read_mcp_resource",
                           "clock__curr_time"})   # the clock on GPT-6 models (its catalog's experimental tools)
SHELL_NESTED = frozenset({"exec_command", "write_stdin"})
WEB_NESTED = frozenset({"web__run"})   # all web_search="live" adds, on both tiers' models (measured 12-20, 0.172 and 0.179)
PINNED_NAMESPACES = {"functions": ["exec", "wait"]}
# a tool some models get beside them, with no switch (their catalog entry's experimental tools: gpt-6.2 and 6.3, measured
# 12-28 on 0.172 and 0.180). It puts a text of the model's in the run's own output and reaches nothing else
MAY_HAVE = frozenset({"send_message_to_user_async"})
# developer and user messages that would mean more than the run asked for: deferred tools, skills, sub-agents, AGENTS.md
FORBIDDEN_CONTEXT = ("<tools>", "<skills_instructions>", "<multi_agent_role>", "<multi_agent_mode>", "# AGENTS.md instructions")
_DECLARED = re.compile(r"declare const tools: \{\s*([A-Za-z_][A-Za-z0-9_]*)\(")


def tools_shape(items) -> tuple[dict, set] | None:
    """({namespace: [its tools]}, the nested tools exec declares) of every additional_tools item together (a second one
    later in the run, or a namespace named twice, adds to the first), or None: there is none (a model whose tools aren't
    sent as code mode: they can't be seen before the run, so it is never pinned)."""
    spaces, nested, seen = {}, set(), False
    for it in items:
        if isinstance(it, dict) and it.get("type") == "additional_tools" and isinstance(it.get("tools"), list):
            seen = True
            for ns in it["tools"]:
                if not isinstance(ns, dict):
                    spaces.setdefault("?", []).append(repr(ns)[:40])
                    continue
                subs = [s for s in ns.get("tools") or [] if isinstance(s, dict)]
                name = str(ns.get("name") or ns.get("type"))
                spaces[name] = sorted({*spaces.get(name, []), *(str(s.get("name") or s.get("type")) for s in subs)})
                for s in subs:
                    nested.update(_DECLARED.findall(str(s.get("description") or "")))
    return (spaces, nested) if seen else None


def _texts(items) -> list[str]:
    out = []
    for it in items:
        if isinstance(it, dict) and it.get("type") == "message" and it.get("role") in ("developer", "user"):
            out += [str(c.get("text") or "") for c in it.get("content") or [] if isinstance(c, dict)]
    return out


def server_namespace(server_id: str) -> str:
    """The namespace Codex gives an MCP server's tools (measured 12-01: brunna-run → mcp__brunna_run)."""
    return "mcp__" + re.sub(r"[^A-Za-z0-9_]", "_", server_id)


_ADDED = re.compile(r"^(?:Added deferred tool namespaces|Deferred tool namespaces):\s*$")
_LISTED = re.compile(r"^- ([A-Za-z0-9_]+)(?::|\s*$)")
# what a fork's own turn says of the parent's context (measured 12-01): a retraction, never new instructions
FORK_RETRACTS = {"# AGENTS.md instructions": "# AGENTS.md instructions\n\n<INSTRUCTIONS>\nThe previously provided AGENTS.md "
                                             "instructions no longer apply"}


def _deferred_added(text: str) -> list[str] | None:
    """The deferred tool namespaces a <tools> context message adds (its "Deferred" or "Added deferred" list; a "Removed"
    list adds none), or None when the message says anything else."""
    added, listing = [], False
    for line in text.strip().splitlines()[1:]:
        line = line.strip()
        if line == "</tools>":
            continue
        if _ADDED.match(line):
            listing = True
        elif line.startswith("Removed deferred tool namespaces:"):
            listing = False
        elif (m := _LISTED.match(line)):
            if listing:
                added.append(m[1])
        elif line:
            return None
    return added


def _skills_listed(text: str) -> bool:
    """Whether a <skills_instructions> message lists any skill (a fork's update of the parent's says none are listed)."""
    return any(line.lstrip().startswith("- ") for line in text.splitlines())


def shape_problems(items, shell: bool = False, servers=(), fork: bool = False, web: bool = False, told: bool = False) -> list[str]:
    """What in a run's input (prompt-input's list, or the rollout's response items) is more than the pinned shape.
    servers: the platform's tool servers the run was given (their namespaces may be announced as deferred tools, and
    nothing else may). web: the run was given the web (prompt-input never shows its tool; the rollout does). fork: the items are a fork's own turn (runtime-codex.md, Step 3 r4): its tools are a delta, each
    within the pinned ones, and what it says of the parent's context (a retraction of its AGENTS.md, a skills update
    listing none) is allowed. told: the fork's own world says every tool in force, exec's included, and is judged by
    world_problems, so a fork that adds none (from 0.180 it then lists only what went, measured 12-28) needs no list."""
    got = tools_shape(items)
    if got is None and fork and told:
        got = {}, set()
    if got is None:
        return [_("no tool list to check: the model's tools aren't shown before the run")]
    spaces, nested = got
    spaces = {ns: [x for x in tools if ns != "functions" or x not in MAY_HAVE] for ns, tools in spaces.items()}
    out = []
    within = all(ns in PINNED_NAMESPACES and set(tools) <= set(PINNED_NAMESPACES[ns]) for ns, tools in spaces.items())
    if (spaces != PINNED_NAMESPACES) if not fork else not within:
        out.append(_("tool namespaces {got}, pinned {want}", got=json.dumps(spaces, sort_keys=True),
                     want=json.dumps(PINNED_NAMESPACES)))
    if (extra := sorted(nested - PINNED_NESTED - (SHELL_NESTED if shell else frozenset()) - (WEB_NESTED if web else frozenset()))):
        out.append(_("nested tools beyond the pinned ones: {tools}", tools=", ".join(extra[:8])))
    allowed = {server_namespace(i) for i in servers}
    for t in _texts(items):
        text = t.lstrip()
        hit = next((m for m in FORBIDDEN_CONTEXT if text.startswith(m)), None)
        if hit == "<tools>" and (added := _deferred_added(text)) is not None and set(added) <= allowed:
            continue
        if fork and hit == "<skills_instructions>" and not _skills_listed(text):
            continue
        if fork and hit in FORK_RETRACTS and text.startswith(FORK_RETRACTS[hit]):
            continue
        if hit:
            out.append(_("context the run doesn't ask for: {what}", what=hit))
    return out


_EXEC_TOOL, _EXEC_NOTE = "Tool: tools.", "Namespace instructions: "


def _merged(base, delta):
    """A world_state's delta laid on what it changes: a key set to null goes, an object merges, anything else replaces."""
    if not isinstance(delta, dict):
        return delta
    out = dict(base) if isinstance(base, dict) else {}
    for k, v in delta.items():
        if v is None:
            out.pop(k, None)
        else:
            out[k] = _merged(out.get(k), v)
    return out


def _worlds(payloads, base: dict | None = None) -> list[dict | None]:
    """What each world_state of a rollout leaves in force, in order: a full one replaces what was there, any other is a
    delta on it. None: a delta on a world that isn't known (base: the one before the first, a fork's parent's), or a
    state that isn't an object."""
    out, cur = [], base
    for p in payloads:
        state = p.get("state")
        if not isinstance(state, dict):
            cur = None
        elif p.get("full") is not False:
            cur = _merged(None, state)
        else:
            cur = None if cur is None else _merged(cur, state)
        out.append(cur)
    return out


def top_level(world) -> tuple[dict, dict | None]:
    """A world's top_level_tools as (its tools by `namespace.name`, what code mode's exec reaches), whichever form the
    version writes: the tools themselves (to 0.179; exec's are None, it doesn't say), or from 0.180 `tools`, `exec` and
    `exec_helpers`, a hash (measured 12-28). What is in neither form stays among the tools, so a pin on them refuses it;
    exec's are None unless `exec` itself is there."""
    got = (world or {}).get("top_level_tools")
    if got is None:
        return {}, None
    if not isinstance(got, dict):
        return {"?": ""}, None
    if not any(isinstance(got.get(k), dict) for k in ("tools", "exec")):
        return got, None
    tools, reach = got.get("tools", {}), got.get("exec")
    flat = {k: v for k, v in got.items() if not (k in ("tools", "exec") and isinstance(v, dict)
                                                 or k == "exec_helpers" and isinstance(v, str))}
    return {**(tools if isinstance(tools, dict) else {}), **flat}, reach if isinstance(reach, dict) else None


def world_problems(world, shell: bool = False, servers=(), web: bool = False) -> list[str]:
    """What tools a world_state leaves in force beyond the pinned ones: its top-level tools, what exec reaches where the
    version says it (each entry a pinned nested tool, or a pinned one's namespace note), and the deferred namespaces."""
    out = []
    spaces = {server_namespace(i) for i in servers}
    tools, reach = top_level(world)
    if not set(tools) <= {"functions", "functions.exec", "functions.wait", *(f"functions.{x}" for x in MAY_HAVE)} | spaces:
        out.append(_("top-level tools {got}", got=", ".join(sorted(tools))))
    nested = PINNED_NESTED | (SHELL_NESTED if shell else frozenset()) | (WEB_NESTED if web else frozenset())
    notes = {n.split("__")[0] for n in nested if "__" in n}
    extra = [k for k in reach or {} if not (k.startswith(_EXEC_TOOL) and k[len(_EXEC_TOOL):] in nested
                                           or k.startswith(_EXEC_NOTE) and k[len(_EXEC_NOTE):] in notes)]
    if extra:
        out.append(_("nested tools beyond the pinned ones: {tools}", tools=", ".join(
            sorted(k.removeprefix(_EXEC_TOOL) for k in extra)[:8])))
    deferred = (world or {}).get("tools")
    if deferred and not (isinstance(deferred, dict) and set(deferred) <= spaces):
        out.append(_("deferred tools {got}", got=", ".join(sorted(deferred)[:8]) if isinstance(deferred, dict) else "?"))
    return out


def _world_after(path) -> dict | None:
    """The world a session's rollout ends in, or None when it can't be told (none recorded, or only deltas)."""
    try:
        with open(path) as f:
            rows = [e["payload"] for e in map(_json_line, f) if e and e.get("type") == "world_state"]
    except (OSError, UnicodeDecodeError):
        return None
    return (_worlds(rows) or [None])[-1]


def _json_line(line: str) -> dict | None:
    """A rollout line with an object as its payload, else None."""
    try:
        e = json.loads(line)
    except ValueError:
        return None
    return e if isinstance(e, dict) and isinstance(e.get("payload"), dict) else None


def _entries_of(profile) -> set:
    out = set()
    for e in ((profile or {}).get("file_system") or {}).get("entries") or []:
        p = e.get("path") or {}
        key = p.get("path") or p.get("pattern") or ("special:" + str((p.get("value") or {}).get("kind")))
        out.add((str(key), str(e.get("access"))))
    return out


def rollout_problems(path, shell: bool, entries: dict[str, str], home, model: str | None = None, servers=(),
                     fork: str | None = None, web: bool = False, parent=None) -> list[str]:
    """What the rollout of a run says it was sent beyond the pinned shape: its additional_tools and context, each turn's
    settings (the model asked for, approval never, sub-agents disabled, the network restricted, the run's own profile with
    exactly the rendered entries, beside the root read and Codex's own read of its arg0 folder in the run's home), and
    every world_state's top-level tools. fork: the parent's id, for a fork's rollout (Step 3 r4): it holds only the fork's
    own lines (measured 12-01), its session_meta names that parent, its tools are a delta (shape_problems fork), and so is
    its world_state, on the world parent (that session's rollout) ends in; where that can't be told, only what the
    delta adds is judged, and the tools must then be in the fork's own list."""
    items, turns, worlds, metas = [], [], [], []
    try:
        with open(path) as f:
            for line in f:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                p = e.get("payload") if isinstance(e, dict) else None
                if not isinstance(p, dict):
                    continue
                if e.get("type") == "response_item":
                    items.append(p)
                elif e.get("type") == "turn_context":
                    turns.append(p)
                elif e.get("type") == "world_state":
                    worlds.append(p)
                elif e.get("type") == "session_meta":
                    metas.append(p)
    except OSError as e:
        return [_("the run's rollout can't be read: {error}", error=e.strerror or e)]
    known = _worlds(worlds, _world_after(parent) if fork and parent else None)
    told = bool(known) and all(w is not None and top_level(w)[1] is not None for w in known)
    out = shape_problems(items, shell, servers, fork=bool(fork), web=web, told=told)
    if fork and (len(metas) != 1 or metas[0].get("forked_from_id") != fork):
        out.append(_("the rollout isn't a fork of the session asked for"))
    if not turns:
        out.append(_("the rollout holds no turn settings"))
    want = {(k, v) for k, v in entries.items()} | {("special:root", "read")}
    arg0 = os.path.realpath(pathlib.Path(home) / "tmp" / "arg0")
    for t in turns:
        if model and t.get("model") != model:
            out.append(_("model {got}, asked for {want}", got=t.get("model"), want=model))
        if (t.get("permission_profile") or {}).get("network") != "restricted":
            out.append(_("network {got}", got=(t.get("permission_profile") or {}).get("network")))
        sandbox = t.get("sandbox_policy")
        if isinstance(sandbox, dict) and sandbox.get("network_access") not in (None, False):
            out.append(_("network {got}", got=sandbox.get("network_access")))
        if t.get("approval_policy") != "never":
            out.append(_("approval policy {got}", got=t.get("approval_policy")))
        if t.get("multi_agent_version") != "disabled":
            out.append(_("sub-agents {got}", got=t.get("multi_agent_version")))
        if (t.get("active_permission_profile") or {}).get("id") != PROFILE:
            out.append(_("permission profile {got}", got=(t.get("active_permission_profile") or {}).get("id")))
        got = {g for g in _entries_of(t.get("permission_profile"))
               if not (g[1] == "read" and g[0].startswith("/") and os.path.realpath(g[0]).startswith(arg0))}
        if got != want:
            out.append(_("permission entries differ from the rendered ones: {extra}",
                         extra=", ".join(f"{a} {p}" for p, a in sorted(got ^ want))[:300]))
    for p, world in zip(worlds, known):
        if world is None and not isinstance(p.get("state"), dict):
            out.append(_("a record of the tools that can't be read"))
        elif world is None and not fork:
            out.append(_("a change of tools whose start isn't in the rollout"))
        else:   # on a start that isn't known, at least what the change itself adds
            out += world_problems(_merged(None, p["state"]) if world is None else world, shell, servers, web)
    return list(dict.fromkeys(out))


def _rollout(home, besides: pathlib.Path | None = None) -> pathlib.Path | None:
    """The run's one rollout in its home; besides: a parent's copied in for a fork, which isn't counted."""
    hits = [h for h in sorted((pathlib.Path(home) / "sessions").glob("*/*/*/rollout-*.jsonl"))
            if besides is None or h.resolve() != pathlib.Path(besides).resolve()]
    return hits[0] if len(hits) == 1 else None


def _tools_alert(point: str, why: str | None) -> None:
    """A run whose tools were more than pinned is a safety stop the owner hears of, per point (once, reminded every 24
    hours, said again once that point's run is seen clean)."""
    try:
        import alert
        alert.once(f"completion-tools:{NAME}:{point}", [why] if why else [],
                   _("{point}: Codex's runs have only their pinned tools again", point=point), ids=["tools"] if why else [])
    except Exception:
        pass


def _execute(argv, cwd, env, prompt: str, timeout_s: float) -> tuple[int | None, str, str, bool]:
    """(exit code, stdout, stderr, timed out). Its own process group; past the timeout SIGTERM, then SIGKILL after GRACE_S
    (r2 S5: a run killed mid-refresh may still write the new login)."""
    import threading
    try:
        p = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             text=True, start_new_session=True)
    except OSError as e:
        return None, "", str(e), False
    got = {}

    def feed():
        try:
            p.stdin.write(prompt)
            p.stdin.close()
        except (OSError, ValueError):
            pass
    threading.Thread(target=feed, daemon=True).start()
    reader = threading.Thread(target=lambda: got.update(out=p.stdout.read()), daemon=True)
    errs = threading.Thread(target=lambda: got.update(err=p.stderr.read()), daemon=True)
    reader.start()
    errs.start()
    timed_out = False
    try:
        p.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        timed_out = True
        for sig, wait in ((signal.SIGTERM, GRACE_S), (signal.SIGKILL, 10)):
            try:
                os.killpg(p.pid, sig)
            except (ProcessLookupError, PermissionError):
                break
            try:
                p.wait(timeout=wait)
                break
            except subprocess.TimeoutExpired:
                continue
    try:   # what the run left in its group (a server a command started) goes with it: nothing writes on after the run
        os.killpg(p.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    reader.join(timeout=10)
    errs.join(timeout=10)
    return p.returncode, got.get("out") or "", got.get("err") or "", timed_out


def _events(stdout: str) -> list[dict]:
    out = []
    for line in stdout.splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if isinstance(e, dict):
            out.append(e)
    return out


def _usage(events) -> tuple[int | None, int | None, int | None]:
    """(input tokens, output tokens, the part of the input read from a cache): what the last turn's usage says."""
    for e in reversed(events):
        if e.get("type") == "turn.completed" and isinstance(e.get("usage"), dict):
            u = e["usage"]
            return tuple(u.get(k) if isinstance(u.get(k), int) else None
                         for k in ("input_tokens", "output_tokens", "cached_input_tokens"))
    return None, None, None


def _failure(events, stderr: str) -> str:
    for e in reversed(events):
        if e.get("type") == "turn.failed":
            return str((e.get("error") or {}).get("message") or "")[:300]
        if e.get("type") == "error":
            return str(e.get("message") or "")[:300]
    return stderr.strip()[-300:]


def _no_git_above(folder) -> bool:
    real = pathlib.Path(os.path.realpath(folder))
    return not any((p / ".git").exists() for p in real.parents)


NOT_STRICT_KEYS = frozenset({"pattern", "minLength", "maxLength", "minimum", "maximum", "exclusiveMinimum",
                             "exclusiveMaximum", "multipleOf", "minItems", "maxItems", "minProperties", "maxProperties",
                             "format", "patternProperties", "uniqueItems"})


def strict(schema) -> bool:
    """Whether a schema is strict by the model server's rules, the ones --output-schema is sent for: every object closes
    its properties (additionalProperties false) and requires each of them, and no keyword the strict mode refuses
    (NOT_STRICT_KEYS) appears anywhere. Two of the platform's eleven are (runtime-codex.md, "--output-schema")."""
    def ok(s) -> bool:
        if isinstance(s, list):
            return all(ok(x) for x in s)
        if not isinstance(s, dict):
            return True
        if NOT_STRICT_KEYS & s.keys():
            return False
        if s.get("type") == "object" or "properties" in s:
            props = s.get("properties") or {}
            if s.get("additionalProperties") is not False or set(s.get("required") or ()) != set(props):
                return False
        return all(ok(v) for k, v in s.items() if k not in ("enum", "const", "default", "description", "title"))
    return isinstance(schema, dict) and ok(schema)


def schema_flag(schema, version: str | None, checked: bool | None = None) -> bool:
    """Whether a completion with this schema sends it with --output-schema: strict, and this version's completion-schemas
    check passed (checked: that check's word, given by the check itself). Any other goes into the prompt."""
    if not strict(schema):
        return False
    if checked is None:
        import runtime_ports
        checked = bool(version) and runtime_ports.check_state(NAME, version, "completion-schemas") == "pass"
    return checked


def _schema_prompt(prompt: str, schema) -> str:
    """A schema not sent with --output-schema (schema_flag) goes into the prompt; completion.py and llm.py validate the
    answer either way."""
    if schema is None:
        return prompt
    return prompt + "\n\n" + SCHEMA_ASK + "\n" + json.dumps(schema, ensure_ascii=False)


SCHEMA_ASK = "Answer with only a JSON value that matches this JSON Schema, and nothing else:"   # to the model, not people


def _one_run(point: str, exe: str, folder, home, args: list, prompt: str, timeout_s: float, shell: bool,
             entries: dict, base_env=None, model: str | None = None, schema=None, servers=(), fork: str | None = None,
             parent: pathlib.Path | None = None, web: bool = False) -> dict:
    """prompt-input with args, then the run with them, then the rollout: {"ok", "text", "error", "tokens", "refused"}.
    schema: sent with --output-schema on the run (prompt-input takes no such flag); None: none. servers: the ids of the
    platform's tool servers args attach. web: args give the run the web. fork: the id of the session the run forks (`exec fork`), whose rollout is parent,
    already copied into home (Step 3 r4); prompt-input then shows the fork's own tools, what a fresh thread of these args
    gets (measured 12-01: a fork's tools are its run's)."""
    env = run_env(home, base_env)
    pre = subprocess.run([exe, "debug", "prompt-input", *args, "x"], cwd=folder, env=env, capture_output=True, text=True,
                         timeout=120, stdin=subprocess.DEVNULL)
    try:
        items = json.loads(pre.stdout) if pre.returncode == 0 else None
    except ValueError:
        items = None
    if not isinstance(items, list):
        return {"ok": False, "started": False, "error": _("the check before the run couldn't read what Codex would send (exit {code})",
                                                          code=pre.returncode)}
    if (why := shape_problems(items, shell, servers)):
        refused = _("the run of {point} would get more than its pinned tools ({what}): not run", point=point,
                    what="; ".join(why)[:300])
        _tools_alert(point, refused)
        return {"ok": False, "started": False, "error": refused, "refused": True}
    out_file = pathlib.Path(home) / "last-message.txt"
    extra = []
    if schema is not None:
        schema_file = pathlib.Path(home) / "output-schema.json"
        schema_file.write_text(json.dumps(schema))
        extra = ["--output-schema", str(schema_file)]
    argv = [exe, "exec", *(["fork"] if fork else []), "--strict-config", "--skip-git-repo-check", "--json", *args, *extra,
            "-o", str(out_file), *([fork] if fork else []), "-"]
    code, stdout, stderr, timed_out = _execute(argv, folder, env, prompt, timeout_s)
    if code is None and not timed_out:   # never started
        return {"ok": False, "started": False, "error": _("the run could not start: {error}", error=stderr[:200])}
    try:
        return _after_run(point, home, out_file, code, stdout, stderr, timed_out, timeout_s, shell, entries, model,
                          servers=servers, fork=fork, parent=parent, web=web)
    except (OSError, ValueError) as e:   # it ran: what it used counts, whatever its output was
        return {"ok": False, "error": _("the run's output could not be read: {error}", error=type(e).__name__),
                "tokens": _usage(_events(stdout))}


def _tokens(got: dict) -> tuple:
    """A run's (input, output, cached) tokens and the models that answered (_after_run's)."""
    return (*(got.get("tokens") or (None, None, None)), tuple(got.get("models") or ()))


def answered_by(path) -> tuple:
    """The models a rollout says answered: each turn's model (turn_context), or the one the service moved it to when it
    says so (event_msg model_reroute: from_model → to_model), the most turns first (Codex gives no output per model);
    () when it can't be read."""
    out: dict = {}
    cur = None

    def answered():
        if cur:
            out[cur] = out.get(cur, 0) + 1
    try:
        with open(path) as f:
            for line in f:
                if '"turn_context"' not in line and '"model_reroute"' not in line:
                    continue
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                p = e.get("payload") if isinstance(e, dict) else None
                if not isinstance(p, dict):
                    continue
                if e.get("type") == "turn_context":
                    answered()
                    cur = p.get("model") if isinstance(p.get("model"), str) else None
                elif e.get("type") == "event_msg" and p.get("type") == "model_reroute" and isinstance(p.get("to_model"), str):
                    cur = p["to_model"]
    except (OSError, TypeError):
        return ()
    answered()
    return tuple(sorted(out, key=lambda m: -out[m]))


def _after_run(point, home, out_file, code, stdout, stderr, timed_out, timeout_s, shell, entries, model, servers=(),
               fork=None, parent=None, web=False) -> dict:
    events = _events(stdout)
    tokens = _usage(events)
    rollout = _rollout(home, parent)
    models = answered_by(rollout) if rollout else ()
    why = rollout_problems(rollout, shell, entries, home, model, servers, fork, web, parent) if rollout \
        else [_("the run left no single rollout to check")]
    # what the run was sent was more than pinned (whatever became of it), or can't be told of a run that answered: refused
    if (why and rollout) or (why and code == 0):
        refused = _("the run of {point} was sent more than its pinned tools ({what}): its result refused", point=point,
                    what="; ".join(why)[:300])
        _tools_alert(point, refused)
        return {"ok": False, "error": refused, "refused": True, "tokens": tokens, "models": models}
    if timed_out:
        return {"ok": False, "error": _("over {seconds} {seconds:second|seconds}", seconds=int(timeout_s)), "tokens": tokens, "models": models,
                "cut": not why}
    if code != 0:
        return {"ok": False, "error": _("exit {code}: {detail}", code=code, detail=_failure(events, stderr)),
                "tokens": tokens, "models": models, "cut": not why}
    _tools_alert(point, None)
    try:
        text = out_file.read_text()
    except OSError:
        text = ""
    thread = next((str(e.get("thread_id")) for e in events if e.get("type") == "thread.started"), None)
    return {"ok": True, "text": text, "tokens": tokens, "thread": thread}


# ---------- completion (runtime_ports' completion port) ----------

def _run_folder() -> pathlib.Path:
    """A folder of its own for a run that works in none; ValueError when it is inside a repo, which Codex's git would read."""
    import tempfile
    import hubconf
    folder = pathlib.Path(tempfile.mkdtemp(prefix="hub-codex-", dir=hubconf.private_tmp()))
    if not _no_git_above(folder):
        folder.rmdir()
        raise ValueError(_(FOLDER_GIT))
    return folder


def complete(req, conf):
    """A judgment point's answer only, on the store's checked copy, in an empty folder of its own: no tool but code mode's
    exec, whose nested tools have nothing to reach (no MCP server, `apply_patch` held by the read-only profile), every read
    outside the folder denied (r2 S2), the network off."""
    import shutil
    import tempfile
    import hubconf
    import runtime_ports
    from runtime_ports import CompletionResult
    try:
        exe, copy = _run_copy()
    except runtime_ports.Unsupported as e:
        return CompletionResult(False, stop="error", error=str(e), started=False)
    version = copy.version if copy else None
    if not user_auth_file().is_file():
        return CompletionResult(False, stop="error", error=_(NOT_LOGGED_IN), runtime_version=version, started=False)
    try:
        folder = pathlib.Path(tempfile.mkdtemp(prefix="hub-codex-", dir=hubconf.private_tmp()))
    except OSError as e:
        return CompletionResult(False, stop="error", error=_("could not make a folder for the run: {e}", e=e), started=False)
    home = None
    try:
        if not _no_git_above(folder):
            return CompletionResult(False, stop="error", error=_(FOLDER_GIT), runtime_version=version, started=False)
        home = run_home()
        entries = profile_entries(read=[folder], exe=exe)
        args = run_args(req.model, entries, system=req.system)
        base = {**os.environ, "HUB_LLM_POINT": req.point}
        flag = req.schema is not None and schema_flag(req.schema, version)
        got = _one_run(req.point, exe, folder, home, args, req.prompt if flag else _schema_prompt(req.prompt, req.schema),
                       req.timeout_s, False, entries, base, model=req.model, schema=req.schema if flag else None)
    except ValueError as e:   # the denies couldn't be computed: refused, said
        return CompletionResult(False, stop="error", error=str(e), runtime_version=version, started=False)
    except (OSError, subprocess.SubprocessError) as e:
        return CompletionResult(False, stop="error", error=_("the run could not start: {error}", error=type(e).__name__),
                                runtime_version=version, started=False)
    finally:
        end_run_home(home)
        shutil.rmtree(folder, ignore_errors=True)
    tin, tout, cached, models = _tokens(got)
    if not got["ok"]:
        return CompletionResult(False, stop="error", error=got["error"], input_tokens=tin, output_tokens=tout,
                                runtime_version=version, started=got.get("started", True), cache_read_tokens=cached,
                                models=models)
    return CompletionResult(True, text=got["text"], stop="end", input_tokens=tin, output_tokens=tout,
                            runtime_version=version, cache_read_tokens=cached, models=models)


def health(conf) -> tuple:
    """No request: whether the checked copy is there and the user's login file is."""
    e, why = checked_copy()
    if e is None and not _CHECKED:
        return False, why
    return (True, "") if user_auth_file().is_file() else (False, _(NOT_LOGGED_IN))


NOT_LOGGED_IN = "Codex isn't logged in for your user (no auth.json in its home): run codex login once in a terminal"
FOLDER_GIT = ("Codex runs git as you in the run's folder (runtime-codex.md, B1), and this folder is inside another git repo: "
              "not run")


# ---------- agent (runtime_ports' agent port): the judgment points that work in a memory copy ----------

FILE_TOOLS = frozenset({"Read", "Write", "Edit", "Glob", "Grep"})
# a declaration's fields, as Codex can honour them; any other field refuses the run (never dropped: step 0's bug)
KNOWN_FIELDS = frozenset({"caller", "shape", "model_group", "purpose", "output", "timeout_s", "on_failure", "max_tokens",
                          "max_attempts", "tools", "allowed_tools", "permission_mode", "extra_args", "restricted",
                          "works_in", "auth"})
# A fork of a session (Step 3 r4): the points Codex runs only as a fork of a session of a project that isn't sandboxed, in
# that project's folder, and the fields only such a run holds (settings: platform is its own profile; the mail its tools)
FORK_POINTS = ("mailbox-conversation",)
# The folder classes beyond a memory copy this runtime runs in (runtime_ports.works_in_refusal): a branch call's export
# (docs/design/delegated-branches.md D2), and the fields only such a point holds (its project and tier from the run)
WORKS_IN = ("export",)
EXPORT_FIELDS = frozenset({"project_env", "tier_from_env", "prompts", "tool_servers"})
FORK_FIELDS = frozenset({"settings", "project_env", "mail", "letters_env", "prompt_source", "tool_servers", "prompts"})
FORK_FLAG = "--fork"
# A confined run (docs/design/run-rule-tools.md): the project's files are read by the platform's run server, which keeps the
# rules, and Codex starts in an empty folder of its own with no shell. The fields only such a point holds.
CONFINED_FIELDS = FORK_FIELDS | {"allow_from_env", "tier_from_env", "mail_from_env", "credentials_from_env"}
MODES = ("dontAsk", "acceptEdits")
ARGS_HELD = ("--strict-mcp-config", "--no-session-persistence")   # what the run's home always does
_EDIT_RULE = re.compile(r"^Edit\(\./([^()*?\[\]{}\s]+?)(/\*\*)?\)$")


def _edit_rule_ok(rule: str) -> bool:
    """An Edit(./<path>) or Edit(./<dir>/**) rule naming something below the folder: never the folder itself (./.), a
    parent, or anything of git's (a .git folder, .gitattributes, .gitmodules: Codex's own git reads them, B1)."""
    m = _EDIT_RULE.match(rule)
    if not m:
        return False
    parts = m[1].split("/")
    return not any(part in ("", ".", "..") or part.lower().startswith(".git") for part in parts)


def point_refusal(point: str, spec: dict) -> str | None:
    """Why this judgment point doesn't run on Codex (doctor, llm_ready, llm.py), or None. One table from the declaration
    to what Codex can hold (docs/design/runtime-codex.md, Step 1 (1d) and its r2)."""
    if spec.get("shape") == "completion":
        return None
    if spec.get("permission_mode") == "auto":
        return _("{point} has no allow: rules, and on Codex there is nothing else to hold it to: declare allow: for it", point=point)
    fork = point in FORK_POINTS
    export = spec.get("works_in") == "export"
    confined = is_confined(point, spec)
    extra = sorted(set(spec) - KNOWN_FIELDS - (FORK_FIELDS if fork else EXPORT_FIELDS if export else
                                               CONFINED_FIELDS if confined else frozenset()))
    if extra:
        return _("{point} declares {fields}, which a Codex run can't hold: it runs on another runtime", point=point,
                 fields=", ".join(extra))
    if fork:
        if spec.get("settings") != "platform" or not spec.get("project_env") or spec.get("works_in") \
                or spec.get("prompts") not in (None, "none") \
                or spec.get("mail") not in (None, "tools", "none") or spec.get("tool_servers") not in (None, "allowed_only"):
            return _("{point} runs on Codex only as a fork confined to the platform's profile for its project", point=point)
    elif export:
        # a branch call: a shell in the export, held by the run's profile (export_entries); it names no tools or rules,
        # loads no settings file, and runs for the project its run names
        if spec.get("tools") or spec.get("allowed_tools") or spec.get("extra_args") or not spec.get("project_env") \
                or spec.get("restricted") is not True or spec.get("permission_mode") \
                or spec.get("prompts") != "none" or spec.get("tool_servers") != "none":
            return _("{point} runs on Codex in an export only as a branch call: a shell held by the run's profile, no "
                     "rules or tools of its own, no settings file, for its project", point=point)
        return None
    elif confined:
        # the point's own rules: reading, and the notes through its note tool; a job's (allow_from_env) are its run's to judge
        if not spec.get("project_env") or spec.get("mail") not in ("tools", "none") \
                or spec.get("tool_servers") not in ("allowed_only", "none") \
                or spec.get("prompts") not in (None, "none") or spec.get("permission_mode") != "dontAsk" \
                or set(spec.get("allowed_tools") or []) - {MEMORY_NOTES_RULE}:
            return _("{point} runs on Codex only with the platform's tools for its project, reading its files and writing its "
                     "notes", point=point)
    elif spec.get("works_in") != "memory":
        return _("{point} doesn't work in a copy of a memory branch, and Codex runs git as you in its folder (B1): only "
                 "those points run on Codex", point=point)
    tools = {t for t in str(spec.get("tools") or "").split(",") if t}
    if tools - FILE_TOOLS:
        return _("{point} asks for tools Codex has no counterpart for: {tools}", point=point,
                 tools=", ".join(sorted(tools - FILE_TOOLS)))
    if tools and spec.get("permission_mode") not in MODES:
        return _("{point}'s permission mode {mode} has no counterpart in Codex", point=point,
                 mode=spec.get("permission_mode"))
    rules = list(spec.get("allowed_tools") or [])
    if (bad := [r for r in rules if not _edit_rule_ok(str(r))]):
        return _("{point}'s rules {rules} have no counterpart in Codex's profile", point=point, rules=", ".join(map(str, bad)))
    if rules and not tools & {"Write", "Edit"}:
        return _("{point} has rules for writing but no tool that writes: Codex would give it the shell for nothing",
                 point=point)
    if tools & {"Write", "Edit"} and not rules:
        return _("{point} writes with no rule saying where: Codex's profile would have nothing to hold it to", point=point)
    if (bad := [a for a in spec.get("extra_args") or [] if a not in ARGS_HELD]):
        return _("{point}'s arguments {args} mean nothing to Codex", point=point, args=", ".join(map(str, bad)))
    return None


def is_confined(point: str, spec: dict) -> bool:
    """A point held to its project by the platform's own settings (settings: platform) that isn't a fork of a session: its
    run is the one the run server reads for."""
    return spec.get("settings") == "platform" and point not in FORK_POINTS and not spec.get("works_in")


def project_refusal(point: str, spec: dict, project: str) -> str | None:
    """Why this project's run of the point can't be had on this machine (llm_ready.unsupported), or None."""
    if not is_confined(point, spec):
        return None
    import run_tools
    return run_tools.problem(project)


def _git_config_problems(config: pathlib.Path) -> list[str]:
    """What in a clone's .git/config isn't what the platform's own clone of a memory repo holds: only [core] keys of a
    plain clone, remotes whose url is a bare repo under the platform's git origin folder, and branches (r2 S1). Read as a
    file, never by running git."""
    import hubconf
    origin = hubconf.p("git_origin")
    origin = os.path.realpath(origin) if origin else None
    core = {"repositoryformatversion", "filemode", "bare", "logallrefupdates", "ignorecase", "precomposeunicode", "symlinks"}
    section, out = None, []
    try:
        lines = config.read_text().splitlines()
    except OSError as e:
        return [_("its git config can't be read: {error}", error=e.strerror or e)]
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith(("#", ";")):
            continue
        m = re.fullmatch(r'\[\s*([A-Za-z0-9.-]+)(?:\s+"((?:[^"\\]|\\.)*)")?\s*\]', line)
        if m:
            section = (m[1].lower(), m[2])
            if section[0] not in ("core", "remote", "branch"):
                out.append(_("[{section}]", section=m[1]))
            continue
        key, _sep, value = line.partition("=")
        key, value = key.strip().lower(), value.strip()
        if section is None:
            out.append(key)
        elif section[0] == "core" and key not in core:
            out.append(f"core.{key}")
        elif section[0] == "remote":
            if key == "url":
                if not origin or not value.endswith(".git") or os.path.dirname(os.path.realpath(value)) != origin:
                    out.append(_("remote {url}", url=value))
            elif key != "fetch":
                out.append(f"remote.{key}")
        elif section[0] == "branch" and key not in ("remote", "merge"):
            out.append(f"branch.{key}")
    return out


def folder_refusal(cwd, works_in: str | None = None) -> str | None:
    """Why an agent run of Codex may not start in this folder, or None (r2 S1, S7). Codex runs git as you in the run's
    folder, outside its sandbox (B1), so a run starts only where the platform owns git's whole configuration: a real .git
    folder (never a linked worktree's .git file, a throwaway copy's), no .git above it, a config that is a plain clone of a
    bare memory repo under the git origin folder, and no info/attributes or config.worktree. Read as files only."""
    if not cwd:
        return _("a Codex run needs a folder")
    real = pathlib.Path(os.path.realpath(cwd))
    import hubconf
    if works_in == "export":   # a branch call's export, and only for such a run: the folder classes stay apart
        return export_refusal(real) if hubconf.is_delegate_copy(real) else \
            _("{folder} isn't a branch call's export the platform made", folder=real)
    roots = [pathlib.Path(os.path.realpath(r)) for r in (hubconf.p("memory_copies", "~/.memory-copies"),
                                                         hubconf._private_tmp_path()) if r]
    if not any(r in real.parents for r in roots):
        return _("{folder} is neither under the memory copies nor in the platform's private temp folder: Codex runs only "
                 "there (B1)", folder=real)
    if not _no_git_above(real):
        return _(FOLDER_GIT)
    git = real / ".git"
    if git.is_file() or git.is_symlink():
        return _("{folder} is a linked worktree: its git config is the project's, and Codex runs git as you there (B1)",
                 folder=real)
    if not git.is_dir():
        return _("{folder} isn't a copy of a memory branch: Codex runs only there (B1)", folder=real)
    bad = [n for n in ("config.worktree", "info/attributes", "commondir", "modules") if (git / n).exists()]
    # a hook git would run (Codex's git sets core.hooksPath=/dev/null, but the platform's own git there doesn't): only
    # the samples a clone makes
    hooks = git / "hooks"
    try:
        bad += [f"hooks/{h.name}" for h in hooks.iterdir() if not h.name.endswith(".sample")] if hooks.is_dir() else []
    except OSError:
        bad.append("hooks")
    if bad:
        return _("{folder}'s .git holds {files}, which the platform's own clone doesn't", folder=real, files=", ".join(bad))
    if (bad := _git_config_problems(git / "config")):
        return _("{folder}'s git config isn't a plain clone of a memory repo ({what}): Codex runs git as you there (B1)",
                 folder=real, what=", ".join(bad[:5]))
    return None


def export_problems(export) -> list[str]:
    """What in a branch call's export Codex's own git could take for a repo (docs/design/delegated-branches.md D2.3):
    the platform's neutral scan (delegate.problems), the same one it runs on the export after the run."""
    import delegate
    return delegate.problems(export)


def export_findings(export) -> list[tuple[str, str]]:
    """export_problems as (the path relative to the export, its kind): delegate.findings."""
    import delegate
    return delegate.findings(export)


def export_refusal(real: pathlib.Path) -> str | None:
    """Why Codex may not start in this export, or None: nothing in it git could take for a repo (export_problems), no .git
    above it, and the run's temp folder beside it a real folder (the profile writes both, D2.4)."""
    import hubconf
    if not _no_git_above(real):
        return _(FOLDER_GIT)
    tmp = real.parent / hubconf.DELEGATE_TMP
    if tmp.is_symlink() or not tmp.is_dir():
        return _("{folder} has no temp folder of its own beside it", folder=real)
    if (bad := export_problems(real) + [_("in its temp folder: {what}", what=w) for w in export_problems(tmp)]):
        return _("{folder} holds what Codex's own git could take for a repo: {what} (B1)", folder=real,
                 what="; ".join(bad[:5]))
    return None


def toolchain_refusal(exe: str | None) -> str | None:
    """Why the platform's Python can't be read in a run here, else None: one of its folders is at or above a place the
    run's profile denies (a container whose Python is the system's, in /usr/local), so a read entry would open it."""
    import policy
    denies = [k for k, v in profile_entries(exe=exe).items() if v == "deny"]
    for r in policy.toolchain()["reads"]:
        for real in dict.fromkeys([str(r), os.path.realpath(r)]):
            if any(d == real or d.startswith(real.rstrip("/") + "/") for d in denies):
                return _("the platform's Python is read from {path}, which holds a place a Codex run is denied: not run",
                         path=real)
    return None


def export_entries(cwd: pathlib.Path, exe: str | None, temp_git: bool = False) -> tuple[dict[str, str], dict[str, str]]:
    """(the profile's entries, the tool shell's environment) of a run in a branch call's export (D2.4): the export and its
    temp folder written, each with git's own files denied under it; the platform's Python read (policy.toolchain), and
    named for the shell with the temp folder as TMPDIR (only the shell's: Codex itself keeps run_env's). temp_git: the
    temp folder's own deny lifted (D2, taken 12-15: a test's own repos there), only when its caller has the binary's
    recorded pass of TEMP_GIT_CHECK (temp_git_refusal); the export's deny stays. ValueError when the denies can't be
    computed, or when a toolchain read would open a place the profile denies (a read entry at or above a deny, which it
    would override)."""
    import hubconf
    import policy
    tc = policy.toolchain()
    tmp = cwd.parent / hubconf.DELEGATE_TMP
    if (why := toolchain_refusal(exe)):
        raise ValueError(why)
    entries = profile_entries(read=[cwd, *tc["reads"]], write=[cwd, tmp], exe=exe)
    for r in tc["reads"]:   # profile_entries resolves each path; a link's own path is named too
        entries.setdefault(str(r), "read")
    if temp_git:
        key = f"{os.path.realpath(tmp)}/**/.git*"
        if entries.get(key) != "deny":
            raise ValueError(_("the temp folder's deny isn't where it is lifted from ({key}): not run", key=key))
        del entries[key]
    env = {**tc["env"], "TMPDIR": str(tmp)}
    return entries, policy.setup_env(env, tmp, built=True)


BRANCH_CHECKS = ("branch-export-profile", "branch-export-git")   # a branch call runs on a binary only past these
TEMP_GIT_CHECK = "branch-temp-git"   # and its temp folder loses git's deny only past this one


def branch_refusal(exe) -> str | None:
    """Why a branch call doesn't run on this binary: no recorded pass of BRANCH_CHECKS for it, by its digest, on the
    platform's code as it is now (their fail doesn't hold the platform's copy back while no project declares a branch
    call, so the run asks for itself). None: it runs."""
    import conformance
    if not os.path.isabs(str(exe)):   # no checked copy found (describe names the tool): nothing passed
        return _("no checked copy of Codex to run a branch call on")
    gaps, why = conformance.passed_by_digest(NAME, exe, BRANCH_CHECKS)
    if why or gaps:
        return why or _("the Codex binary {path} has no pass of {checks} recorded on the platform's code as it is now, "
                        "so no branch call runs on it (brunna/update-runtimes runs them while a project declares one)",
                        path=exe, checks=", ".join(gaps))
    return None


def temp_git_refusal(exe) -> str | None:
    """Why git's own files stay denied in a branch call's temp folder: no recorded pass of TEMP_GIT_CHECK for this
    binary, by its digest, on the platform's code as it is now (a fail, an error, a check withheld or never run all keep
    the deny). None: lifted."""
    import conformance
    gaps, why = conformance.passed_by_digest(NAME, exe, (TEMP_GIT_CHECK,))
    if why or gaps:
        return _("git's own files stay denied in the temp folder, so no folder there can be renamed or "
                 "removed (tempfile's cleanup among them): {why}",
                 why=why or _("the Codex binary {path} has no pass of {check} recorded on the platform's code as it is "
                              "now", path=exe, check=TEMP_GIT_CHECK))
    return None


def resume_args(sid: str) -> list[str]:
    """The arguments a fork of this session is run with (runtime_ports' Sessions.resume_args → llm.py --session → run()'s
    task.extra): the session forked, the original untouched (Step 3 r4). Only run() reads them."""
    return [FORK_FLAG, sid]


def _fork_of(task) -> str | None:
    """The session a run forks: task.extra exactly as resume_args gives it, for a FORK_POINTS point (any other extra, or
    such a point without it, is refused: Unsupported)."""
    import runtime_ports
    fork = task.point in FORK_POINTS
    if not fork and (not task.extra or is_confined(task.point, task.spec) and set(task.extra) <= set(ARGS_HELD)):
        return None
    ex = list(task.extra)
    if not fork or len(ex) != 2 or ex[0] != FORK_FLAG or not _ID.match(str(ex[1])):
        raise runtime_ports.Unsupported(
            _("{point} hands Codex arguments of another runtime", point=task.point) if not fork or task.extra
            else _("{point} runs on Codex only as a fork of a session", point=task.point))
    return str(ex[1])


def _fork_project(task) -> tuple[str, dict]:
    """(the project a fork works for, its registry entry): the one its point's project_env names; Unsupported when there is
    none, it isn't in the registry, or its sessions are sandboxed (D13; B1: no platform Codex run in such a folder)."""
    import registry
    import runtime_ports
    project = (task.env or {}).get(task.spec.get("project_env") or "")
    doc = registry.refresh()["projects"].get(project) if project else None
    if not doc:
        raise runtime_ports.Unsupported(_("{point}'s project isn't in the registry: a fork of a Codex session runs only "
                                          "for a project that is", point=task.point))
    if registry.sandbox_enforced(doc) or runtime_ports._sessions_sandboxed(project):
        raise runtime_ports.Unsupported(_("{project} is sandboxed: Codex runs git as you in its folder (B1), so no Codex "
                                          "session of it is forked", project=project))
    return project, doc


def _project_folder(name: str) -> pathlib.Path | None:
    import hubconf
    ws = hubconf.MAIN if name == hubconf.hub_project() else hubconf.workspace(name)
    return pathlib.Path(os.path.realpath(ws)) if ws else None


def fork_folder_refusal(project: str, cwd) -> str | None:
    """Why a fork of a session of project (one that isn't sandboxed) may not run in cwd, or None: only inside the
    project's own folder, resolved, and in no other project's folder nested there (S7 restated for Step 3 r4). There
    Codex's git runs the repo's config as the user, as the owner's own session there does."""
    import hubconf
    if not cwd:
        return _("a Codex run needs a folder")
    root = _project_folder(project)
    if not root:
        return _("{project} has no folder on this machine", project=project)
    real = pathlib.Path(os.path.realpath(cwd))
    if real != root and root not in real.parents:
        return _("{folder} isn't inside {project}'s folder: a fork of its session runs only there", folder=real,
                 project=project)
    for other in hubconf.projects():
        if other != project and (f := _project_folder(other)) and root in f.parents and (real == f or f in real.parents):
            return _("{folder} is inside {other}'s folder, nested in {project}'s: no fork runs there", folder=real,
                     other=other, project=project)
    return None


def platform_settings(project: str, spec: dict, run_dir=None, keep=None, cwd=None, folders=(),
                      exe: str | None = None) -> dict[str, str]:
    """The confine port: a settings: platform run's whole permission profile, from the neutral policy (Codex honours the
    declaration with its own profile, never a file of the project's). For a fork of a session of project (Step 3 r4): the
    folder read; the project's notes written, only when the point's rules write them, with git's files and every runtime's
    rules-file names under them denied; the project's declared secrets denied, at any depth too; and, its prompt being
    anyone's, the conventional credential names under the folder. The platform's own denies around all of it
    (platform_denies). ValueError when it can't be computed."""
    import policy
    import registry
    import runtime_ports
    doc = registry.refresh()["projects"].get(project)
    if not doc or not cwd:
        raise ValueError(_("{project}: the run's profile can't be computed", project=project))
    here = pathlib.Path(os.path.realpath(cwd))
    out = profile_entries(read=[here, *folders], exe=exe)
    notes = policy.notes_dir(project)
    if MEMORY_NOTES_RULE in (spec.get("allowed_tools") or []):
        if notes is None:
            raise ValueError(_("{project} has no notes folder to write", project=project))
        n = os.path.realpath(notes)
        out[n] = "write"
        out[f"{n}/**/.git*"] = "deny"
        for name in runtime_ports.rules_file_names():
            for spelled in _folds(name):
                out[f"{n}/**/{spelled}"] = "deny"
    dirs, files = policy.secret_paths(project, doc)
    for x in [*dirs, *files]:
        for p in dict.fromkeys([str(x), os.path.realpath(x)]):
            out[p] = "deny"
    for base, rel in policy.secret_names(project, doc):
        for b in dict.fromkeys([str(base), os.path.realpath(base)]):
            out[f"{b}/**/{rel}"] = "deny"
            out[f"{b}/**/{rel}/**"] = "deny"
    if spec.get("prompt_source") == "untrusted":
        deep, top = policy.credential_names()
        for name in deep:
            out[f"{here}/**/{name}"] = "deny"
            out[f"{here}/**/{name}/**"] = "deny"
        for name in top:
            out[f"{here}/{name}"] = "deny"
    return out


MEMORY_NOTES_RULE = "Edit(./.agent-memory/memory/**)"   # the rule that lets a run write its project's notes


def _writes(task, cwd: pathlib.Path, make: bool) -> list[pathlib.Path]:
    """The paths a run may write, from its Edit(./…) rules, resolved under its folder; make: a folder rule's folder made
    first, since the profile can't make what doesn't exist (r2 S1). ValueError for one that leaves the folder."""
    out = []
    for rule in task.spec.get("allowed_tools") or []:
        m = _EDIT_RULE.match(str(rule))
        p = cwd / m[1]
        if cwd.resolve() not in pathlib.Path(os.path.realpath(p)).parents and os.path.realpath(p) != str(cwd.resolve()):
            raise ValueError(_("{rule} leaves the run's folder", rule=rule))
        if m[2] and make:
            p.mkdir(parents=True, exist_ok=True)
        out.append(p)
    return out


def _agent_plan(task, exe: str, make: bool = True) -> tuple:
    """(cwd, args, entries, shell, fork, notes) of an agent run; ValueError / Unsupported with the reason when it can't
    run. fork: the session it forks (Step 3 r4), else None. notes: what the run says that is no error (a branch call's
    temp folder keeping git's deny, and why)."""
    import runtime_ports
    if (why := point_refusal(task.point, task.spec)):
        raise runtime_ports.Unsupported(why)
    fork = _fork_of(task)
    shell = bool({t for t in str(task.spec.get("tools") or "").split(",") if t})
    if is_confined(task.point, task.spec):
        if not (task.env or {}).get(task.spec.get("project_env") or ""):   # nothing has judged such a run's rules (llm.rule_refusal)
            raise runtime_ports.Unsupported(_("{point} runs for a project, and this run names none", point=task.point))
        shell, cwd = False, pathlib.Path(task.cwd)   # run() and describe() gave it the empty folder
        entries = profile_entries(read=[cwd], exe=exe)
        return cwd, run_args(task.model, entries, web=has_web(task)) + server_args(task), entries, shell, None, ()
    if task.spec.get("works_in") == "export":
        if fork or task.servers:   # a branch call forks no session and gets no tool server
            raise runtime_ports.Unsupported(_("{point} runs in an export as a fresh run with no tool servers", point=task.point))
        cwd, entries, shell_env, notes = _export_plan(task.cwd, task.env, exe, task.point)
        return cwd, run_args(task.model, entries, shell=True, shell_env=shell_env), entries, True, None, notes
    if fork:
        project, _doc = _fork_project(task)
        origin = session_origin(fork)
        if not origin:
            raise runtime_ports.Unsupported(_("the session {sid} isn't one a person started, as its rollout says: not forked",
                                              sid=fork))
        # bound to the folder Codex recorded for the session, never only to what the caller named (review B1)
        if (why := fork_folder_refusal(project, origin) or fork_folder_refusal(project, task.cwd)):
            raise runtime_ports.Unsupported(why)
        if os.path.realpath(task.cwd) != origin:
            raise runtime_ports.Unsupported(_("a fork of {sid} runs in the folder its session began in, {folder}",
                                              sid=fork, folder=origin))
        cwd = pathlib.Path(origin)
        # no shell: under the run's profile a shell still reaches the keychain (measured 12-01, review B3); the fork writes
        # its notes with apply_patch, which the profile holds, and mails through the platform's tools
        shell = False
        entries = platform_settings(project, task.spec, cwd=cwd, exe=exe)
    else:
        if (why := folder_refusal(task.cwd)):
            raise runtime_ports.Unsupported(why)
        cwd = pathlib.Path(os.path.realpath(task.cwd))
        entries = profile_entries(read=[cwd], write=_writes(task, cwd, make) if shell else [], exe=exe)
    return cwd, run_args(task.model, entries, shell=shell) + server_args(task), entries, shell, fork, ()


def _export_plan(cwd, env, exe, what: str) -> tuple:
    """(cwd, entries, the tool shell's environment, notes) of a run in a branch call's export, for an agent run and the
    run_command port alike: only in the export the platform made and marked for it (llm.py checks the same, on every
    runtime), nothing in it git could take for a repo, on a binary past the export's checks; the temp folder's deny
    lifted only past its own. Unsupported with the reason."""
    import hubconf
    import runtime_ports
    mark = (env or {}).get("HUB_DELEGATE_EXPORT") or ""
    if not hubconf.is_delegate_copy(cwd or "", marked=mark):
        raise runtime_ports.Unsupported(_("{point} runs only in the export the platform made and marked for it",
                                          point=what))
    if (why := folder_refusal(cwd, works_in="export")):
        raise runtime_ports.Unsupported(why)
    if (why := branch_refusal(exe)):
        raise runtime_ports.Unsupported(why)
    kept = temp_git_refusal(exe)
    real = pathlib.Path(os.path.realpath(cwd))
    entries, shell_env = export_entries(real, exe, temp_git=kept is None)
    import names
    # what the platform marks its runs with (llm.py: a headless call, a confined one) reaches the tool shell too, as
    # inherit core keeps nothing else: the mail commands' own refusals read them
    for k in ("HUB_LLM_POINT", *names.env_names("CONFINED")):
        if (env or {}).get(k):
            shell_env[k] = env[k]
    return real, entries, shell_env, ((kept,) if kept else ())


# What a `codex exec` turn's shell gets beside the run's own environment (measured on 0.172, 12-15; the turn's own ids,
# CODEX_THREAD_ID and the like, left out): the run_command port gives its command the same. branch-run-command compares
# the two each version
EXEC_SHELL_ENV = {"LANG": "C.UTF-8", "LC_ALL": "C.UTF-8", "LC_CTYPE": "C.UTF-8", "TERM": "dumb", "NO_COLOR": "1", "PAGER": "cat",
                  "GIT_PAGER": "cat", "GH_PAGER": "cat", "COLORTERM": "", "CODEX_CI": "1"}
RUN_COMMAND_CHECK = "branch-run-command"   # the port runs on a binary only past this one
COMMAND_TAIL = 64 << 10
OUTPUT_WAIT_S = 5          # for the output of a command that has ended, while something it left holds the pipe


def run_command_refusal(exe) -> str | None:
    """Why the run_command port doesn't run on this binary: no recorded pass of RUN_COMMAND_CHECK for it, by its digest,
    on the platform's code as it is now. None: it runs."""
    import conformance
    if not os.path.isabs(str(exe)):
        return _("no checked copy of Codex to run a command on")
    gaps, why = conformance.passed_by_digest(NAME, exe, (RUN_COMMAND_CHECK,))
    if why or gaps:
        return why or _("the Codex binary {path} has no pass of {check} recorded on the platform's code as it is now, so "
                        "it runs no command for a branch call", path=exe, check=RUN_COMMAND_CHECK)
    return None


def command_shell_env(exe, shell_env: dict) -> dict:
    """The tool shell's environment of a command the port runs: the run's tool shell's, and what an exec turn adds, Codex's
    own folder of tools (codex-path) first on PATH as a turn puts it. Set through shell_environment_policy.set, as
    `codex sandbox` applies the policy (inherit core) to what it is given."""
    tools = pathlib.Path(os.path.realpath(exe)).parent.parent / "codex-path"
    path = f"{tools}:{shell_env['PATH']}" if tools.is_dir() else shell_env["PATH"]
    return {**shell_env, **EXEC_SHELL_ENV, "PATH": path}


def run_command(cwd, command: str, timeout_s: float, env: dict):
    """The run_command port (docs/design/delegated-branches.md D2, the baseline): command, through `<user_shell> -c`, under the
    profile a branch call's run gets in this export, by `codex sandbox` with the same -c entries, in the environment
    its shell would have (command_env). The process group is killed at timeout_s."""
    import runtime_ports
    from runtime_ports import CommandResult
    exe, _copy = _run_copy()
    if (why := run_command_refusal(exe)):
        raise runtime_ports.Unsupported(why)
    try:
        real, entries, shell_env, notes = _export_plan(cwd, env, exe, _("a command"))
        code, text, timed = _sandbox_command(exe, real, entries, shell_env, command, timeout_s)
    except ValueError as e:
        raise runtime_ports.Unsupported(str(e)) from e
    except OSError as e:
        raise runtime_ports.Unsupported(_("the command could not start: {error}", error=e.strerror or e)) from e
    return CommandResult(code, text, timed, notes)


def command_key(cwd, env: dict) -> str:
    """What the run_command port runs a command under in this export, as one digest two exports of one commit share
    (the baseline's cache, docs/design/delegated-branches.md D2): the profile's entries and the command's environment
    with the run folder's path taken out (as named and as resolved), the shell, the binary's digest and the adapter's
    code. Unsupported as run_command is."""
    import conformance
    import hashlib
    import json
    import runtime_ports
    exe, _copy = _run_copy()
    if (why := run_command_refusal(exe)):
        raise runtime_ports.Unsupported(why)
    try:
        real, entries, shell_env, notes = _export_plan(cwd, env, exe, _("a command"))
    except ValueError as e:
        raise runtime_ports.Unsupported(str(e)) from e
    run = real.parent
    spellings = sorted({str(run), os.path.realpath(run), str(pathlib.Path(cwd).parent)}, key=len, reverse=True)

    def out(text: str) -> str:
        for sp in spellings:
            text = text.replace(sp, "<run>")
        return text
    shape = [sorted((out(k), v) for k, v in entries.items()),
             sorted((k, out(v)) for k, v in command_shell_env(exe, shell_env).items()),
             user_shell(), conformance.binary_digest_cached(exe), conformance.code_digest(NAME), list(notes)]
    return hashlib.sha256(json.dumps(shape, sort_keys=True).encode()).hexdigest()

def user_shell() -> str:
    """The shell a turn runs a command line in: the user's own, from their account entry, as Codex takes it (measured
    12-15: zsh in a turn where /bin/sh ran bash), not a login shell (run_args). /bin/sh when the entry names none that
    runs."""
    import pwd
    try:
        sh = pwd.getpwuid(os.getuid()).pw_shell
    except (KeyError, OSError):
        sh = ""
    return sh if sh and os.path.isabs(sh) and os.access(sh, os.X_OK) else "/bin/sh"


def _keep_tail(fd: int, kept: bytearray) -> None:
    """Reads fd to its end into kept, whose last COMMAND_TAIL bytes are what is wanted."""
    with os.fdopen(fd, "rb", buffering=0) as f:
        while chunk := f.read(1 << 16):
            kept += chunk
            if len(kept) > 4 * COMMAND_TAIL:
                del kept[:-COMMAND_TAIL]


def _sandbox_command(exe, cwd, entries: dict, shell_env: dict, command: str, timeout_s: float) -> tuple:
    """(exit code or None, the output's tail, timed out) of command under these entries by `codex sandbox`, in a run home
    of its own and command_shell_env; what run_command runs past its checks, and branch-run-command measures."""
    import signal
    home = run_home()
    shell = command_shell_env(exe, shell_env)
    try:
        argv = [exe, "sandbox", *run_args(None, entries, shell=True, shell_env=shell), "-P", PROFILE, "--",
                user_shell(), "-c", command]
        # the output on a pipe, as a turn's shell gives it: on a file of the platform's, pytest ends with 120 and prints
        # nothing under this profile (measured 12-28). A process the command leaves behind (a test's server in a session
        # of its own) may hold the pipe past the command's end and its kill, so its end is never waited for: the reader
        # gets OUTPUT_WAIT_S. Codex itself gets the run's own environment; the shell's comes through the policy (the
        # temp folder is one the command writes)
        r, w = os.pipe()
        kept = bytearray()
        reader = threading.Thread(target=_keep_tail, args=(r, kept), daemon=True)
        try:
            p = subprocess.Popen(argv, cwd=cwd, env=run_env(home), stdout=w, stderr=subprocess.STDOUT,
                                 stdin=subprocess.DEVNULL, start_new_session=True)
        except BaseException:
            os.close(r)
            raise
        finally:
            os.close(w)
        reader.start()
        try:
            p.wait(timeout=timeout_s)
            timed = False
        except subprocess.TimeoutExpired:
            timed = True
        import proc_tree
        # on a timeout, what is below it, taken before the first signal (an orphan can't be traced after it); after
        # a normal end it is reaped, its pid free for another process, and what it left is found by its folder
        below = proc_tree.descendants(p.pid) if timed else []
        try:
            os.killpg(p.pid, signal.SIGKILL)   # what it left running goes with it, whether it ended or not
        except OSError:
            pass
        for pid in below:   # and what started a group or session of its own below it (a test's server)
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        try:
            p.wait(timeout=30)
        except subprocess.TimeoutExpired:
            timed = True
        reader.join(OUTPUT_WAIT_S)
        text = bytes(kept[-COMMAND_TAIL:]).decode("utf-8", "replace")
    finally:
        end_run_home(home)
    return (None if timed else p.returncode), text, timed


def _copy_parent(sid: str, home) -> pathlib.Path:
    """The forked session's rollout, copied into the run's home at its path under the user's Codex home (measured 12-01:
    `exec fork` finds a thread only by a rollout in its own CODEX_HOME, and a copy is enough). The user's own files are only
    read. Unsupported when the session has no rollout."""
    import runtime_ports
    import shutil
    src = rollout(sid)
    if src is None:
        raise runtime_ports.Unsupported(_("the session {sid} has no rollout to fork", sid=sid))
    rel = None
    for d in ("sessions", "archived_sessions"):
        base = pathlib.Path(os.path.realpath(codex_home() / d))
        if base in pathlib.Path(os.path.realpath(src)).parents:
            rel = pathlib.Path(os.path.realpath(src)).relative_to(base)
    if rel is None or len(rel.parts) != 4:
        rel = pathlib.Path("0000", "00", "00", src.name)
    dst = pathlib.Path(home) / "sessions" / rel
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)
    return dst


BRIDGE_START_S = 60   # a credential bridge answers once the service has: longer than Codex's own wait for a server
SERVER_CALL_S = 300   # a call's time: longer than any the platform's server makes (a question's check 150 s, a read 80 s)


def call_s(task, sv) -> int:
    """How long Codex waits on a call of this server: a command has the run's own time, and a call Codex gave up on would hold
    the next one up (M3), so it waits a little longer than that."""
    import run_tools
    return max(SERVER_CALL_S, int(task.timeout_s) + 60) if run_tools.COMMAND in sv.tools else SERVER_CALL_S


def server_args(task) -> list[str]:
    """The -c list that attaches the platform's tool servers to a run (run_server made their tools final): each server's
    command, arguments and environment as given (llm.py refuses a $ in any), its tools the only ones enabled, each
    approved (under approval never an MCP call is refused otherwise, measured 12-01)."""
    out = []
    for sv in task.servers:
        key = f"mcp_servers.{sv.id}"
        env = ", ".join(f"{_toml(k)} = {_toml(v)}" for k, v in sv.env.items())
        out += ["-c", f"{key}.command={_toml(sv.command)}", "-c", f"{key}.args=[{', '.join(_toml(a) for a in sv.args)}]",
                *([] if _own_server(sv) else ["-c", f"{key}.startup_timeout_sec={BRIDGE_START_S}"]),
                "-c", f"{key}.tool_timeout_sec={call_s(task, sv)}", "-c", f"{key}.env={{{env}}}", "-c", f"{key}.enabled_tools=[{', '.join(_toml(t) for t in sv.tools)}]"]
        for t in sv.tools:
            out += ["-c", f"{key}.tools.{t}.approval_mode=\"approve\""]
    return out


def _job_rules(task) -> list:
    """The rules the run's own job or call declares (allow_from_env), beside its point's."""
    var = task.spec.get("allow_from_env")
    return json.loads((task.env or {}).get(var) or "[]") if var else []


def has_web(task) -> bool:
    """Whether this run gets the web: a confined run whose job or call names both its rules, never one whose text is anyone's.
    rule_problems has refused the run by then when only a part of them is named, or when its project is sandboxed."""
    import run_rules
    return is_confined(task.point, task.spec) and task.spec.get("prompt_source") != "untrusted" and set(run_rules.held(_job_rules(task)).web) == set(run_rules.WEB)


def _own_server(sv) -> bool:
    """The platform's own run server, not one a job holds a credential for."""
    import run_rules
    return run_rules.reserved_server(run_rules.server_prefix(sv.id))


def served_run(task) -> bool:
    """Whether the platform's run server does this run's file work and commands: every confined run's, whether or not its
    point has mail (llm.py attaches the server then)."""
    return is_confined(task.point, task.spec)


def run_server(task):
    """The platform's tool servers for this run, made final: note only for a run whose rules write the notes (as
    runtime_claude.run_server), and for a confined run, which has no tools of its own, those its rules give it. Their tools
    reach the run through server_args."""
    if not task.servers:
        return task
    rules = _job_rules(task)
    notes = MEMORY_NOTES_RULE in [*(task.spec.get("allowed_tools") or []), *rules]
    files = ()
    if is_confined(task.point, task.spec):
        import run_files
        import run_rules
        import run_tools
        held = run_rules.held(rules, task.cwd or os.getcwd())
        files = (*run_files.TOOLS, *(run_files.EDITS if held.writes else ()), *((run_tools.COMMAND,) if held.commands else ()))
    # a service's server keeps the tools its job's rules name (llm.attach_credentials); asked again, the answer is the same
    return task._replace(servers=tuple(sv._replace(tools=tuple(dict.fromkeys((*(t for t in sv.tools if t != "note" or notes), *files))))
                                       if _own_server(sv) else sv for sv in task.servers))


# credential_tools (docs/design/platform-credentials.md C6): the rules read the same on every runtime (run_rules.py)
def rules_tools_named(rules, server_id: str) -> list[str]:
    import run_rules
    return run_rules.tools_named(rules, server_id)


def tools_named(task, server_id: str) -> tuple:
    return tuple(rules_tools_named([*(task.spec.get("allowed_tools") or []), *_job_rules(task)], server_id))


def credential_rules_problems(rules, servers) -> list[str]:
    import run_rules
    return run_rules.credential_problems(rules, servers)


def sealed(task) -> bool:
    """Always: a run's home names no server (ambient_servers)."""
    return True


def ambient_servers(task) -> list[str] | None:
    """None: a run loads no tool server of its environment (sealed). Its home names none and trusts no folder, so neither
    the user's servers nor a project's .codex/config.toml load; only those server_args attaches."""
    return None


def servers_named(task) -> list[str]:
    return []


def command_rules(rules) -> list[str]:
    """A Codex run's rules start no command: its file tools are its shell, held by the profile."""
    return []


def rules_problems(rules, *, sandboxed: bool, network, untrusted: bool, cwd=None, servers: bool = True) -> list[str]:
    """Why a job's or a declared call's run with these rules doesn't start on Codex, one sentence each: what holds on every
    runtime (run_rules.problems), then what the run server can't keep whole."""
    import run_rules
    out = run_rules.problems(rules, sandboxed=sandboxed, network=network, untrusted=untrusted, cwd=cwd, servers=servers)
    if not out:
        held = run_rules.held(rules, cwd)
        out = list(held.problems)
        if held.web and set(held.web) != set(run_rules.WEB):
            out.append(_("{rules}: Codex's web tool both searches and opens any page, so it is given only to rules that name "
                         "WebSearch and WebFetch, each without a domain", rules=", ".join(held.web)))
        ids = () if isinstance(servers, bool) else tuple(run_rules.server_prefix(i) for i in servers)
        out += [_("{rule} names a tool server this run isn't given: a Codex run loads only the platform's and those its "
                  "job's credentials: name", rule=r) for r in held.tools if not r.startswith(ids)]
        # Codex spells a server's - as _, so a tool of a--b and one of a could end up under one name
        named = [f"{server_namespace(i)}__{t}" for i in (() if isinstance(servers, bool) else servers)
                 for t in run_rules.tools_named(held.tools, i)]
        out += [_("two of its servers' tools would both be called {name} on Codex", name=n) for n in sorted({n for n in named if named.count(n) > 1})]
    if sandboxed and run_rules.job_folder(cwd):
        out.append(_("a sandboxed project's job with cwd: state doesn't run on Codex: the project's sandbox can't read that folder"))
    return out


def _fork_rules_problems(rules, *, sandboxed: bool) -> list[str]:
    """The same for a run held by its profile (a fork): only Edit(./…) rules naming a path below its folder have a counterpart
    there (point_refusal's table), and a sandboxed project's never runs here."""
    out = [_("{rule} has no counterpart in Codex's profile", rule=r) for r in rules or [] if not _edit_rule_ok(str(r))]
    if sandboxed:
        out.append(_("a sandboxed project's confined run doesn't run on Codex (B1)"))
    return out


def _servers_of(task, project):
    """rules_problems' servers for this run: the ids of its job's credentials, when it holds any."""
    import registry
    job = (task.env or {}).get(task.spec.get("credentials_from_env") or "")
    doc = registry.refresh()["projects"].get(project) or {} if job else {}
    entry = next((j for j in doc.get("jobs") or [] if isinstance(j, dict) and j.get("name") == job), None)
    return entry and registry.credential_servers(doc, entry) or task.spec.get("tool_servers") != "none"


def rule_problems(task, *, sandboxed: bool, network, untrusted: bool) -> list[str]:
    if is_confined(task.point, task.spec):   # held by the run server, not a profile: a sandboxed project's too
        project = (task.env or {}).get(task.spec.get("project_env") or "")
        why = point_refusal(task.point, task.spec) or project_refusal(task.point, task.spec, project)
        return [why] if why else rules_problems(_job_rules(task), sandboxed=sandboxed, network=network, untrusted=untrusted,
                                                cwd=task.cwd or os.getcwd(), servers=_servers_of(task, project))
    return _fork_rules_problems(task.spec.get("allowed_tools") or [], sandboxed=sandboxed)


def describe(task) -> list:
    """How it would run (llm.py --dry-run): the exec argv, never run."""
    import runtime_ports
    try:
        exe = binary()
    except runtime_ports.Unsupported:
        exe = NAME
    if is_confined(task.point, task.spec):
        task = task._replace(cwd="<an empty folder>")
    _cwd, args, _entries, _shell, fork, _notes = _agent_plan(task, exe, make=False)
    return [exe, "exec", *(["fork"] if fork else []), "--strict-config", "--skip-git-repo-check", "--json", *args,
            "-o", "<file>", *([fork] if fork else []), "-"]


def run(task):
    import shutil
    import runtime_ports
    from runtime_ports import TaskResult
    try:
        exe, copy = _run_copy()
    except runtime_ports.Unsupported as e:
        return TaskResult(False, error=str(e), started=False)
    version = copy.version if copy else None
    if not user_auth_file().is_file():
        return TaskResult(False, error=_(NOT_LOGGED_IN), runtime_version=version, started=False)
    home = empty = got = None
    try:
        if is_confined(task.point, task.spec):   # a folder of its own, as a completion's: no repo, no rules file (B1)
            empty = _run_folder()
            task = task._replace(cwd=str(empty))
        cwd, args, entries, shell, fork, notes = _agent_plan(task, exe)
        home = run_home()
        parent = _copy_parent(fork, home) if fork else None
        got = _one_run(task.point, exe, cwd, home, args, _schema_prompt(task.prompt, task.output_schema), task.timeout_s,
                       shell, entries, task.env, model=task.model, servers=tuple(sv.id for sv in task.servers),
                       fork=fork, parent=parent, web=has_web(task))
    except (ValueError, runtime_ports.Unsupported) as e:
        return TaskResult(False, error=str(e), runtime_version=version, started=False)
    except (OSError, subprocess.SubprocessError) as e:
        return TaskResult(False, error=_("the run could not start: {error}", error=type(e).__name__),
                          runtime_version=version, started=False)
    finally:
        _keep_session(home, (task.env or {}).get("HUB_DELEGATE_KEEP"), got)
        end_run_home(home)
        if empty:
            shutil.rmtree(empty, ignore_errors=True)
    tin, tout, cached, models = _tokens(got)
    if not got["ok"]:
        return TaskResult(False, error=got["error"], runtime_version=version, input_tokens=tin, output_tokens=tout,
                          started=got.get("started", True), cache_read_tokens=cached, notes=notes, models=models,
                          cut=bool(got.get("cut")))
    structured = None
    if task.output_schema is not None:
        try:
            structured = json.loads(got["text"].strip().removeprefix("```json").removesuffix("```").strip())
        except ValueError:
            structured = None
    return TaskResult(True, text=got["text"], structured_output=structured, session_id=got.get("thread"),
                      stop="end", runtime_version=version, input_tokens=tin, output_tokens=tout,
                      cache_read_tokens=cached, notes=notes, resumable=False, models=models)   # its home is thrown away


# ---------- auth (runtime_ports' auth port) ----------

# When Codex refreshes a ChatGPT login (0.172's codex-rs/login/src/auth/manager.rs, proactive_refresh_reason): within 5
# minutes of the access token's own expiry when the token carries one, and only otherwise TOKEN_REFRESH_INTERVAL, 8 days,
# after last_refresh. The platform reads only auth_mode and last_refresh from the login file, never the token, so this
# guard (a check that would run past it waits for the next night) covers only the second rule; a refresh by the first
# during a run is D14's case (the grace kill)
REFRESH_INTERVAL_S = 8 * 86400
LOGIN_MARGIN_S = 3600
_LOGIN_ERROR = re.compile(r"401|unauthori[sz]ed|not logged in|log ?in|authentication|refresh token|expired", re.I)


def _auth_fields() -> dict:
    """auth_mode and last_refresh of the user's login file, and nothing else of it (no token is kept or printed)."""
    try:
        doc = json.loads(user_auth_file().read_text())
    except (OSError, ValueError):
        return {}
    return {k: doc.get(k) for k in ("auth_mode", "last_refresh")} if isinstance(doc, dict) else {}


def clean_env(env) -> dict:
    return {k: v for k, v in env.items() if k not in LOGIN_VARS and not k.startswith("CODEX_")}


def auth_env(mode: str, env) -> tuple:
    """Codex has one login for both modes: the user's, linked into each run's home (M9). Its absence is said."""
    out = clean_env(env)
    if not user_auth_file().is_file():
        return None, _(NOT_LOGGED_IN)
    return out, ""


def billing(mode: str, env, restricted: bool = False) -> str:
    """metered for an API key (in the environment, or the login file's mode), subscription for a ChatGPT login, else
    unknown. A run's home loads no config but the platform's, so nothing else can name a key or an endpoint."""
    if any((env or {}).get(k) for k in LOGIN_VARS):
        return "metered"
    m = str(_auth_fields().get("auth_mode") or "").lower()
    return "subscription" if m == "chatgpt" else "metered" if m in ("apikey", "api_key") else "unknown"


def credentials() -> list:
    from runtime_ports import Credential
    f = user_auth_file()
    note = None
    store = _user_store()
    if store not in (None, "file"):
        note = _("your Codex config keeps the login in {store}, which the platform's runs can't share (they need the file "
                 "store, M9)", store=store)
    return [Credential(name="codex login", label=_("Codex's login"), mode="token", present=f.is_file(),
                       renew=_("run codex login once in a terminal"), path=str(f), used_by=_("the platform's Codex runs"),
                       note=note)]


def _user_store() -> str | None:
    import tomllib
    try:
        doc = tomllib.loads((codex_home() / "config.toml").read_text())
    except (OSError, ValueError):
        return None
    v = doc.get("cli_auth_credentials_store")
    return str(v) if v is not None else None


def is_login_error(text: str) -> bool:
    return bool(_LOGIN_ERROR.search(text or "")) or any(s in (text or "") for s in _.variants(NOT_LOGGED_IN))


def login_window(seconds: float) -> str | None:
    """None when no refresh of the user's login can fall due in the next `seconds` (and a margin), else why it might: the
    checks that need the login wait for the next night then (section 3a, r2 S4)."""
    import datetime
    f = _auth_fields()
    if not f:
        return _(NOT_LOGGED_IN)
    if str(f.get("auth_mode") or "").lower() in ("apikey", "api_key"):
        return None
    try:
        last = datetime.datetime.fromisoformat(str(f.get("last_refresh")).replace("Z", "+00:00"))
    except ValueError:
        return _("when Codex's login was last refreshed can't be read: the checks that need it wait")
    if last.tzinfo is None:
        last = last.astimezone()
    left = (last + datetime.timedelta(seconds=REFRESH_INTERVAL_S) - datetime.datetime.now().astimezone()).total_seconds()
    if left < seconds + LOGIN_MARGIN_S:
        return _("Codex's login may refresh while the checks run: they wait for the next night (open Codex once to "
                 "refresh it now)")
    return None


def login_check() -> list[tuple[str, str]]:
    """(id, problem) for the neutral login job (bin/check-runtime-login.py), no model call: the login file there, the
    file store in use, and `codex login status` through a fresh run home on the checked copy."""
    out = []
    if not user_auth_file().is_file():
        return [("missing", _(NOT_LOGGED_IN))]
    store = _user_store()
    if store not in (None, "file"):
        out.append(("store", _("your Codex config keeps the login in {store}, which the platform's runs can't share (they "
                               "need the file store, M9)", store=store)))
    try:
        exe = binary()
    except Exception:   # no checked copy: said by doctor and the store's own rows
        return out
    home = run_home()
    try:
        r = subprocess.run([exe, "login", "status"], capture_output=True, text=True, timeout=60, env=run_env(home),
                           stdin=subprocess.DEVNULL)
        if r.returncode != 0:
            out.append(("status", _("codex login status says the login doesn't work: {detail}",
                                    detail=(r.stderr or r.stdout).strip()[-200:])))
    except (OSError, subprocess.SubprocessError) as e:
        # the check itself couldn't run: "broke", which check-runtime-login takes as a failure, not a finding
        out.append(("broke", _("codex login status could not run: {error}", error=type(e).__name__)))
    finally:
        end_run_home(home)
    return out


ADMIN_LAYERS = ("/etc/codex/config.toml", "/etc/codex/requirements.toml", "/etc/codex/managed_config.toml")


def doctor_notes() -> list[tuple[str, str, str]]:
    """(level, what, fix) rows of Codex's own for doctor, about the platform's own Codex runs, so only while the platform
    runs work on Codex (runtime_ports.platform_work): an administrator's layer that can override the run homes, the
    account-delivered layers it can't see, a login store the runs can't share. A sessions-only Codex gets none."""
    import runtime_ports
    if NAME not in runtime_ports.platform_work():
        return []
    out = []
    for f in ADMIN_LAYERS:
        if os.path.exists(f):
            out.append(("warn", _("{file} exists: an administrator's Codex settings apply to the platform's runs too, and "
                                  "can turn its updater or sandbox settings over", file=f), ""))
    out.append(("info", _("Codex's account-delivered settings (cloud requirements and managed config) can't be seen "
                          "without a login: the platform's runs check their tools before and after each run instead"), ""))
    store = _user_store()
    if store not in (None, "file"):
        out.append(("warn", _("your Codex config keeps the login in {store}: the platform's Codex runs need the file store "
                              "(M9)", store=store), _("set cli_auth_credentials_store = \"file\" in Codex's config.toml")))
    return out
