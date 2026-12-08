"""The runtime adapter (Claude Code): the only place the platform learns about Claude Code's sessions and settings
format.

Switching tools, or Claude Code changing how an open session is woken, changes only this file; hubbus and the projects'
agents don't need to change. Design: docs/design/mailbox-routing.md (sessions),
docs/design/capabilities.md (settings). Standard library only; the system python3 (3.9) can import it too, which is why
this doesn't import registry/policy and only takes the dict policy.policy() computed.

  live_sessions()        session ids still alive: those on Claude Code processes' command lines (--resume=<id> or
                         --session-id=<id>; verified 10-24 to be the same as the hook's session_id and
                         CLAUDE_CODE_SESSION_ID), plus those the hooks recorded with their process
                         (runtime_ports.recorded_sessions): a session started as a fork (`--resume=<old>
                         --fork-session`, Desktop's branch, /branch) runs under a new id on no command line
  session_pid(env)       the session's own process, from a hook's environment (CLAUDE_PID: Desktop's CLI or the
                         terminal's claude, never looked for by name), for those records
  context_tokens(sid)    how much context resuming this session would load (the usage of the last reply in the
                         transcript; for a compacted one, the size after compaction). None if not found
  resume_args(sid)       the claude arguments for resuming in the background: --resume <sid> --fork-session (tested
                         10-24: the fork carries the full context, gets a new id, and the original transcript is left
                         completely untouched: an open session isn't affected)
  wake(sid, text)        wake an idle open session for a letter: a request for the session's waiter, an asyncRewake
                         Stop hook (`hub-event --runtime claude wait` → wait()) that exits 2 with the notice; True only
                         while a waiter heartbeats. Details in the "waking a live session" section below
                         (docs/design/mailbox-runtimes.md B1)
  can_wake(sid)          whether wake would be handed over now: the waiter's heartbeat is fresh; wake_gap(sid) why not
  session_status(sid)    busy, idle, waiting or unknown, from `claude agents --json` (it lists Desktop's sessions too, and
                         only the listing: without --json the command is the agent view, which can start things);
                         session_statuses(sids) the same for many from one listing
  session_summary(sid)   how its last reply ended (<session>.last): what wait() kept, for a project whose label lets it

Settings (neutral policy → Claude Code's settings; the policy's fields are in policy.py):
  settings(pol)          → (sandbox, deny, allow): the platform-managed part of the project's
                         .claude/settings.local.json
                         (render-project-settings.py writes the file, records it, detects drift)
  session_settings(pol)  → the same for its sessions only, plus policy session_write (the push request folder);
                         runtime_ports' session_write port
  lease_settings(pol)   → the content of a lease's `--settings`: the same deny + user-level credentials + blocking
                         `security`
  settings_path(ws), sandbox_rendered(ws)   where the settings file is, whether the OS sandbox really has been written
  control_paths(), session_folders(ws), foreign_controls(ws), platform_hooks()
                                            the files sessions load settings, hooks and tools from (runtime_ports'
                                            control interface)
                                            into it

Tool servers (runtime_ports' tool_servers interface; docs/design/evaluators.md step 0):
  ambient_servers(task)  the MCP servers a run without --strict-mcp-config would load: `claude mcp list` for that run
                         (the only place the account's claude.ai connectors show up) plus the config files; None for a
                         sealed run; anything it can't read → ValueError, so the run doesn't happen
  servers_named(task)    the servers its allow rules name; Task.deny_servers becomes --disallowedTools mcp__<id>
"""
from __future__ import annotations

import contextlib
import json
import os
import pathlib
import re
import shlex
import stat
import subprocess
import sys
from typing import NamedTuple

import i18n

_ = i18n.domain(__file__)
NOT_FOUND = "claude not found"   # also what is_login_error looks for (with its translation)
PROJECTS = pathlib.Path.home() / ".claude" / "projects"
# a judgment point's model_group → model (runtime_ports.models)
MODELS = {"fast": "haiku", "standard": "sonnet", "strong": "opus"}
# how long its client waits on an MCP tool call (docs/design/service-ecosystem.md M2, read in 2.1.332): a stdio call
# with no response and no progress for 30 minutes is aborted. Read only to bound brunna mcp's TASK_AFTER_S (step 13b)
MCP_CALL_TIMEOUT_S = 1800
_ID = re.compile(r"--(?:resume|session-id)[= ]([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})")


def live_sessions() -> set[str]:
    """Raises runtime_ports.SessionsUnknown when the process table can't be read: that says nothing about any session."""
    import runtime_ports
    try:
        r = subprocess.run(["ps", "-axo", "command"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError) as e:
        raise runtime_ports.SessionsUnknown(repr(e)) from e
    if r.returncode != 0:
        raise runtime_ports.SessionsUnknown(r.stderr.strip()[:200] or str(r.returncode))
    return set(_ID.findall(r.stdout)) | runtime_ports.recorded_sessions(NAME)


def session_pid(env) -> int | None:
    """The session's process, as its hooks see it (CLAUDE_PID): None when not set or not a pid."""
    try:
        pid = int(env.get("CLAUDE_PID") or 0)
    except ValueError:
        return None
    return pid if pid > 1 else None


def alive(sid: str | None) -> bool:
    import runtime_ports
    try:
        return bool(sid) and sid in live_sessions()
    except runtime_ports.SessionsUnknown:
        return bool(sid)   # can't tell: not gone


def transcript(sid: str) -> pathlib.Path | None:
    hits = list(PROJECTS.glob(f"*/{sid}.jsonl")) if sid and re.fullmatch(r"[0-9a-f-]{36}", sid) else []
    return max(hits, key=lambda p: p.stat().st_mtime) if hits else None


def context_tokens(sid: str) -> int | None:
    t = transcript(sid)
    if not t:
        return None
    try:
        lines = t.read_text(errors="replace").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        if '"usage"' not in line:
            continue
        try:
            e = json.loads(line)
        except ValueError:
            continue
        u = (e.get("message") or {}).get("usage") if e.get("type") == "assistant" else None
        if u:
            return int(u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0)
                       + u.get("cache_creation_input_tokens", 0))
    return None


def resume_args(sid: str) -> list[str]:
    return ["--resume", sid, "--fork-session"]


# ---------- settings ----------

def _tilde(p) -> str:
    s, h = str(p), str(pathlib.Path.home())
    return "~" + s[len(h):] if s == h or s.startswith(h + "/") else s


def _cli_rules(commands) -> list[str]:
    """The platform's session commands ("agenthub send") → Claude rules: one without arguments and one with."""
    return [r for c in commands for r in (f"Bash({c})", f"Bash({c} *)")]


def _rule_path(p) -> str:
    """A path in a permission rule: ~/… under the home folder, //… (absolute) elsewhere (a single / is the settings
    file's project folder)."""
    s = _tilde(p)
    return s if s.startswith("~") else "/" + s


def _spellings(p) -> list[str]:
    """The path as configured and, when it differs, what it resolves to (the part before a glob's first *): a rule
    naming only a link would leave its target readable (seatbelt.spellings does the same for the platform's profiles)."""
    s = str(p)
    head, star, _tail = s.partition("*")
    cut = head[:head.rfind("/")] if star else s
    r = os.path.realpath(cut) + s[len(cut):] if cut else s
    return [s] if r == s else [s, r]


def _spelled(paths) -> list[str]:
    return list(dict.fromkeys(x for p in paths for x in _spellings(p)))


def _config_dir_var(env) -> str | None:
    """$CLAUDE_CONFIG_DIR in env, unless it is the platform's own config dir (platform_config_dir): that one is set
    only in the environment of the platform's runs, and the user's folder is still ~/.claude for them (what becomes
    every sandboxed project's denies is read from here, runtime-versions.md DV3)."""
    v = env.get("CLAUDE_CONFIG_DIR")
    if not v:
        return None
    try:
        mine = os.path.realpath(platform_config_dir())
    except Exception:   # no store can be named (no hub settings): it can't be the platform's
        return v
    return None if os.path.realpath(os.path.expanduser(v)) == mine else v


def _home() -> pathlib.Path:
    """Claude Code's user-level folder: $CLAUDE_CONFIG_DIR (never the platform's own), else ~/.claude."""
    return pathlib.Path(_config_dir_var(os.environ) or pathlib.Path.home() / ".claude").expanduser()


SLUG_MAX = 200   # Claude Code's own: a longer slug is cut and a hash of the path added (not reproduced here)


def _slug(path: str) -> str | None:
    """The record name Claude Code gives a folder: every character but a letter or digit made `-` (its own rule, read from
    its code 12-03). None for one over SLUG_MAX: its real name carries a hash this doesn't make."""
    import re
    s = re.sub(r"[^a-zA-Z0-9]", "-", path)
    return s if len(s) <= SLUG_MAX else None


def folder_moved(old: str, new: str, user_files: bool = False, apply: bool = True) -> list[dict]:
    """A project folder moved from old to new (rename-project.sh): Claude Code names a folder's records (its sessions'
    transcripts, its auto memory) after the folder's path, and the Desktop app keeps a session's folder as it was when
    the session started. So each record of old (and of the worktrees under its .claude/worktrees) moves to new's name and
    its old name is left as a link: one copy, whichever path a session opens (12-02: copied records forked). A record of
    new that is already there gets what it lacks, and the old one is kept beside as <name>.before-rename; a link at new's
    name left by an earlier rename back the other way is taken out first (it would make a loop). Returns
    [{"from", "to", "backup"}] for each record handled, and {"skipped": why} for a path whose record name it can't make.
    user_files: instead, the folder's entries in the user's ~/.claude.json (its trust, its worktree state), a user-level
    file: only on the owner's own yes (brunna migrate-names asks for it; AGENTS.md), never by an unattended rename.
    apply False says what would move and writes nothing."""
    if user_files:
        return _config_folder_moved(old, new, apply)
    import shutil
    so, sn = _slug(old), _slug(new)
    if so is None or sn is None:
        return [{"skipped": f"a path over {SLUG_MAX} characters as a record name: Claude Code's records of it stay where "
                            f"they are"}]
    done = []
    for home in dict.fromkeys([_home(), pathlib.Path.home() / ".claude-personal"]):
        root = home / "projects"
        if not root.is_dir():
            continue
        for rec in [root / so, *sorted(root.glob(f"{so}--claude-worktrees-*"))]:
            if not rec.is_dir() or rec.is_symlink():
                continue
            dest = root / (sn + rec.name[len(so):])
            if dest.is_symlink() and dest.resolve() == rec.resolve():
                dest.unlink()   # the link a rename the other way left: the record goes back to its name
            backup = None
            if not dest.exists():
                rec.rename(dest)
            else:
                dest = dest.resolve()
                for item in sorted(rec.rglob("*")):
                    target = dest / item.relative_to(rec)
                    if item.is_dir() and not item.is_symlink():
                        target.mkdir(exist_ok=True)
                    elif not target.exists() and not target.is_symlink():
                        shutil.copy2(item, target, follow_symlinks=False)
                backup = rec.with_name(rec.name + ".before-rename")
                rec.rename(backup)
            rec.symlink_to(dest.name if dest.parent == root else dest)
            done.append({"from": str(rec), "to": str(dest), "backup": str(backup) if backup else None})
    return done


def _config_folder_moved(old: str, new: str, apply: bool) -> list[dict]:
    """The per-folder entries of ~/.claude.json ("projects": {<path>: …}) for old and the folders under it, renamed to
    new's path; the rest of the file kept. An entry already there under the new path is left, both, and said. Returns
    [{"file", "from", "to", "backup": None}] (keys only: an entry's values may hold a server's token)."""
    f = _user_config_file()
    try:
        text = f.read_text()
    except FileNotFoundError:
        return []
    doc = json.loads(text)
    projects = doc.get("projects") if isinstance(doc, dict) else None
    if not isinstance(projects, dict):
        return []
    done, moved = [], {}
    for key in list(projects):
        if key != old and not key.startswith(old.rstrip("/") + "/"):
            continue
        to = new + key[len(old):]
        if to in projects:
            done.append({"skipped": _("{file}: {folder} is there under both paths; the entry for {new} is kept, the "
                                      "other left as it is", file=f, folder=key, new=to)})
            continue
        moved[key] = to
        done.append({"file": str(f), "from": key, "to": to, "backup": None})
    if apply and moved:
        if f.is_symlink() or f.read_text() != text:
            raise ValueError(_("{file} changed while this ran (or is a link); nothing was written", file=f))
        doc["projects"] = {moved.get(k, k): v for k, v in projects.items()}
        import hubconf
        hubconf.write_atomic(f, json.dumps(doc, indent=2, ensure_ascii=False) + "\n", mode=f.stat().st_mode & 0o7777)
    return done


def user_settings_files() -> list[pathlib.Path]:
    """runtime_ports.settings_files: its user settings (the worktree hooks, extraKnownMarketplaces), ~/.claude.json
    (per-folder entries) and the plugin system's known marketplaces (a mod installed from a folder)."""
    return [_home() / "settings.json", _user_config_file(), _home() / "plugins" / "known_marketplaces.json"]


def agent_home() -> list[str]:
    """Its home for the user (every project's conversations, its settings, ~/.claude.json beside it), denied whole to
    another agent's sessions in a sandboxed project (runtime_ports.agent_homes; docs/design/runtime-codex.md r2 S10).
    Never in its own credential_paths: its own sessions need it."""
    return list(dict.fromkeys([str(pathlib.Path.home() / ".claude"), str(_home()), str(_user_config_file())]))


def _user_config_file() -> pathlib.Path:
    """~/.claude.json, or the one in $CLAUDE_CONFIG_DIR (as configured_servers reads it; never the platform's own)."""
    return (_home() if _config_dir_var(os.environ) else pathlib.Path.home()) / ".claude.json"


def credential_paths() -> dict:
    """Its login (runtime_ports credential_paths), under its home as configured now: the credential file, not the folder
    it is in, whose other entries its sessions use (transcripts, plans, skills; docs/design/capabilities.md 11-08, A2 for
    the finer rules there). And the headless token the platform's runs log in with (_token_file), which is not under
    $CLAUDE_CONFIG_DIR. And the platform's own config dir in the store (platform_config_dir), whole: the platform's
    completions run there, and what they keep is the platform's, not a project's to read (runtime-codex.md, Step 1,
    review B1: its Codex counterpart was readable from a sandbox)."""
    try:
        dirs = [str(platform_config_dir())]
    except Exception:   # noqa: BLE001 (no store to name)
        dirs = []
    return {"dirs": dirs, "files": list(dict.fromkeys([str(_home() / ".credentials.json"), str(_token_file())]))}


def credential_override(env) -> tuple[str, list[str], list[str]] | None:
    """(variable, dirs, files) when env moves Claude Code's home away from ~/.claude: the platform's jobs (the scheduler's
    environment has no such variable) deny ~/.claude's credential file, not this one, unless {settings} credentials.files
    names it (doctor says so)."""
    v = _config_dir_var(env)
    if not v:
        return None
    home = os.path.realpath(os.path.expanduser(v))
    if home == os.path.realpath(pathlib.Path.home() / ".claude"):
        return None
    return "CLAUDE_CONFIG_DIR", [], [str(pathlib.Path(home) / ".credentials.json")]


# What it loads settings, hooks and tools from for every session of the user, anywhere: never written by a sandboxed
# project's file tools (its Bash has no allowWrite there), or the user's next session would run it outside any sandbox.
# (name under its home, tree); and the user config file. Reading them stays allowed (skills' files, plans).
USER_CONTROL = (("settings.json", False), ("settings.local.json", False), ("CLAUDE.md", False), ("hooks", True),
                ("commands", True), ("agents", True), ("plugins", True), ("output-styles", True), ("rules", True),
                ("skills", True),
                # Desktop's executables, run at every start of the app (runtime-versions.md step 4)
                ("remote/ccd-cli", True))
# The Keychain isn't a file, so the OS sandbox can't block it (tested 10-25: Bash inside the sandbox could look up
# Claude's login credentials). These rules are only reinforcement: another way of writing it (sh -c, python) gets around
# them (doctor's sandbox row says so)
SECURITY_DENY = ("Bash(security:*)", "Bash(security *)", "Bash(/usr/bin/security *)")


def user_control() -> list[tuple[pathlib.Path, bool]]:
    return [(_home() / n, t) for n, t in USER_CONTROL] + [(_user_config_file(), False)]


def user_control_paths() -> list[tuple[pathlib.Path, bool]]:
    """runtime_ports.user_controls: the same, for every sandbox (another agent's sessions included)."""
    return user_control()


def _not_home(paths) -> list:
    """Credential folders, less any that is or holds its own home: its sessions' Bash and file tools use the home (the
    settings' ~/.claude stays denied whole to the platform's own sandboxes; finer rules inside it are A2)."""
    home = pathlib.Path(os.path.realpath(_home()))
    real = {p: pathlib.Path(os.path.realpath(p)) for p in paths}
    return [p for p in paths if real[p] != home and real[p] not in home.parents]


def _edit(p, tree: bool) -> list[str]:
    """Edit denied on a file, or on a folder and everything in it (also as the entry itself: it can't be replaced)."""
    return [r for s in _spellings(p) for r in ([f"Edit({_rule_path(s)})"] + ([f"Edit({_rule_path(s)}/**)"] if tree else []))]


def settings(pol: dict) -> tuple[dict, list[str], list[str]]:
    deny = []
    for p in pol["other_projects"]:
        deny += [f"Read(/{p}/**)", f"Edit(/{p}/**)"]  # //abs: an absolute path
    secret = _spelled(pol["deny_read"])
    deny += [f"Read({_rule_path(p)}/**)" for p in secret]
    # the files its sessions load settings and hooks from, at any depth (worktrees included): never written by the
    # session's file tools, nor by its Bash (the sandbox takes these rules in, V-M9); in every spelling the volume opens
    # as them, and where else the session may write (_protect_rules)
    ws = pol.get("workspace")
    deny += _protect_rules(pol)
    deny += _fence_rules(pol)
    # and every other entry present in its tool folder, the workspace's and each worktree's (V-M9: the folder can't be
    # one rule for sessions), for the file tools and Bash both
    present = present_controls(ws).paths if ws else []
    deny += [r for p in present for r in _entry_edit(p)]
    others = _other_controls(pol)
    # docs/design/capabilities.md 11-08, A1: what its services are denied, its sessions are too (points 5 and 6)
    state = _spelled(pol.get("platform_state") or [])
    cred_dirs = _spelled(_not_home(pol.get("credentials") or []))
    cred_files = _spelled(pol.get("credential_files") or [])
    deny += [r for p in secret for r in _edit(p, True)]
    deny += [r for p in [*state, *cred_dirs] for r in (f"Read({_rule_path(p)})", f"Read({_rule_path(p)}/**)", *_edit(p, True))]
    deny += [r for p in cred_files for r in (f"Read({_rule_path(p)})", *_edit(p, False))]
    deny += [r for p in pol.get("deny_write_files") or [] for r in _edit(p, False)]
    deny += [r for p in pol["deny_write"] for r in _edit(p, True)]
    deny += [r for p, tree in user_control() for r in _edit(p, tree)]
    deny += SECURITY_DENY
    deny = list(dict.fromkeys(deny))
    allow = [f"Bash({_tilde(c)} *)" for c in pol["platform_commands"]] + _cli_rules(pol.get("platform_cli") or [])
    sandbox = {
        "enabled": True,
        "failIfUnavailable": True,
        "allowUnsandboxedCommands": False,
        "filesystem": {
            "allowWrite": list(pol["write"]),
            **({"denyWrite": list(dict.fromkeys([_tilde(x) for p in present for x in _entry_spellings(p)]
                                                + [_tilde(x) for x in _spelled(others)]))}
               if present or others else {}),
            # not the workspace root: git dies when a folder above its -C can't be stat'ed, and these settings have no
            # stat-only allow (other_projects names each project instead)
            "denyRead": list(dict.fromkeys([_tilde(p) for p in pol["other_projects"]] + [_tilde(p) for p in secret]
                                           + [_tilde(p) for p in [*cred_dirs, *cred_files, *state]])),
        },
        "network": {"allowedDomains": list(pol["network"]), "allowLocalBinding": bool(pol.get("local_bind"))},
    }
    return sandbox, deny, allow


def session_settings(pol: dict) -> tuple[dict, list[str], list[str]]:
    """settings() for the project's sessions (render-project-settings, the only caller): plus what only its sessions may
    write (policy session_write: its push request folder, docs/design/platform-push.md), as an allowWrite and as a place
    where no control tree may be built (_protect_rules). Never in settings() itself: platform_settings, leases and the
    services' profiles are made from the same policy and must not carry it (r2 S-h, S-i). And, its sessions' only too:
    the switches a settings file the project commits could turn on next to these (the local file's value wins:
    docs/design/capabilities.md, "A project's own settings files"). A switched-on project's sessions reach the git
    broker's session socket (allowUnixSockets), as only they get the wrapper that uses it (session_env)."""
    import policy
    extra = [_tilde(p) for p in pol.get("session_write") or []]
    sandbox, deny, allow = settings({**pol, "write": [*pol["write"], *[w for w in extra if w not in pol["write"]]]})
    mine = user_settings()
    theirs = mine.get("sandbox") if isinstance(mine.get("sandbox"), dict) else {}
    net = theirs.get("network") if isinstance(theirs.get("network"), dict) else {}
    sandbox["autoAllowBashIfSandboxed"] = theirs.get("autoAllowBashIfSandboxed") is True   # the owner's own, else off, as by default
    sandbox["network"]["allowAllUnixSockets"] = net.get("allowAllUnixSockets") is True
    # a project whose git goes through the platform: its git wrapper reaches the broker's session socket, and only that
    # one of the broker's (the sandbox refuses every Unix socket it doesn't list), as named and as it resolves: the
    # sandbox matches the path it connects to (policy.session_git; docs/design/git-broker.md step 4)
    if (git := policy.session_git(pol)):
        sandbox["network"]["allowUnixSockets"] = list(git["spellings"])
    # a deny here holds whatever any file allows reading (a denyRead entry doesn't: an allowRead inside it wins). Linux
    # gets what exists: what a mount is made of, and what the tool does with one that isn't there isn't measured
    sandbox["credentials"] = {"files": [{"path": p, "mode": "deny"} for p in _unread(pol)
                                        if sys.platform == "darwin" or os.path.lexists(p)]}
    return sandbox, deny, allow


def _unread(pol: dict) -> list[str]:
    """The places settings() denies reading, as absolute paths: each in every spelling, none with a glob in it."""
    places = [*pol["other_projects"], *pol["deny_read"], *_not_home(pol.get("credentials") or []),
              *(pol.get("credential_files") or []), *(pol.get("platform_state") or [])]
    return [p for p in _spelled([os.path.expanduser(str(x)) for x in places]) if not _GLOB.search(p)]


def local_sockets_open() -> bool:
    """Whether a sandboxed project's sessions may connect to any local socket: the user's own setting carries into them
    (session_settings). Then they can reach an app's control socket (a session host's: docs/design/session-hosts.md
    rule 4), which the sandbox otherwise denies (conformance_claude's sockets check holds that)."""
    sb = user_settings().get("sandbox")
    net = sb.get("network") if isinstance(sb, dict) else None
    return isinstance(net, dict) and net.get("allowAllUnixSockets") is True


def user_settings() -> dict:
    """The user's own settings (read only, what they chose for every session): {} when there are none to read."""
    try:
        got = json.loads((_home() / "settings.json").read_text())
    except (OSError, ValueError, RecursionError):
        return {}
    return got if isinstance(got, dict) else {}


# Where its sandbox may let a session's Bash write outside the project's folders: the temp area, as given and as it
# resolves
TEMP_ROOTS = ("/tmp", "/private/tmp", "/var/folders", "/private/var/folders")


def temp_roots() -> list[str]:
    """TEMP_ROOTS, and the temp folder of the process rendering the settings (the user's, for the platform's applier; a
    throwaway world's, for a conformance check), as given and resolved."""
    import tempfile
    t = tempfile.gettempdir()
    return list(dict.fromkeys([*TEMP_ROOTS, t.rstrip("/"), os.path.realpath(t)]))


def _protect_rules(pol: dict) -> list[str]:
    """Edit denies on every control name the policy protects (each a whole tree), at any depth:
    - under the workspace (its worktrees included);
    - under each other place the session may write (its runtime folder, the registry's allow_write, the temp area): a
      tree holding one, built there and moved in, would plant it nested in the project (docs/design/runtime-codex.md,
      Step 4 r2, review A-B2);
    - in every spelling the volume opens as the name (_folds: `.agentſ` is `.agents` to the volume, but not to the rules;
      review A-C1)."""
    ws = pol.get("workspace")
    if not ws:
        return []
    roots = list(dict.fromkeys([str(ws), *(os.path.expanduser(str(w)) for w in pol.get("write") or []),
                                *temp_roots()]))
    return list(dict.fromkeys(r for c in pol.get("protect") or [] if c["tree"] for name in _folds(c["name"])
                              for root in roots
                              for r in (f"Edit(/{root}/**/{name})", f"Edit(/{root}/**/{name}/**)")))


def _fence_rules(pol: dict) -> list[str]:
    """The git fence (policy.git_fence; docs/design/git-broker.md, step 4) for a project whose git goes through the
    platform: Edit denies, which the sandbox takes in too (V-M9), at any depth under each place the session may write
    (the workspace, its runtime folder, the registry's allow_write, its push request folder, the temp area):
    - every git-dir name as a whole tree, the entry and everything below it;
    - every file name git takes as one (HEAD), the entry only (a folder named head or Head is refused too: said);
    - in every spelling the volume opens as them: each ASCII case and _folds' (_case_folds, kept out of the shared
      _folds, which other renderings use).
    No exception anywhere: its platform folder is <top>/.brunna/, outside every .git (policy.platform_dir), and its uv
    runs through the platform's runner (session_env), which writes the uv root it never writes itself. None for a
    project that isn't switched on: its rules are as before."""
    fence = pol.get("git_fence")
    ws = pol.get("workspace")
    if not fence or not ws:
        return []
    roots = list(dict.fromkeys([str(ws), *(os.path.expanduser(str(w)) for w in pol.get("write") or []),
                                *temp_roots()]))
    # its uv root, which only the runner writes, denied whole: the file tools are held only by denies (a person's
    # approval, bypassPermissions), so without one they could plant a git dir there for the runner to move. The rule
    # names the path and what it resolves to (_edit); other spellings the volume opens as it (a long s, upper case) are
    # covered by the tool's own resolution of the path, measured by the git-fence canary (12-04, 2.1.335: a .git/config
    # in the root spelled Cacheſ or in upper case was refused, and written with the rules left out)
    out = list(_edit(fence["uv_root"], True)) if fence.get("uv_root") else []
    for root in roots:
        for name in fence.get("names") or []:
            for f in _case_folds(name):
                out += [f"Edit(/{root}/**/{f})", f"Edit(/{root}/**/{f}/**)"]
        for name in fence.get("files") or []:
            out += [f"Edit(/{root}/**/{f})" for f in _case_folds(name)]
    return list(dict.fromkeys(out))


def _case_folds(name: str) -> list[str]:
    """name in every spelling an APFS volume opens as it: each ASCII letter in both cases (.git has 8, HEAD 16; APFS
    folds no other character to these letters, the design review's scan of U+0020–U+2FFFF), each through _folds. Only
    for the git fence: the shared _folds stays as other renderings measured it."""
    out = [""]
    for ch in name:
        out = [x + c for x in out for c in dict.fromkeys((ch.lower(), ch.upper()) if ch.isascii() and ch.isalpha() else (ch,))]
    return list(dict.fromkeys(f for x in out for f in _folds(x)))


def _other_controls(pol: dict) -> list[pathlib.Path]:
    """Other agents' control folders (the policy's protect entries that aren't Claude's own, a whole folder at the top of
    the project) under each session folder, in every spelling the volume folds to them, whether they exist or not: a
    second layer under their Edit denies, which the sandbox takes in too and which hold at any depth
    (docs/design/runtime-codex.md, Step 4 r2, S1)."""
    ws = pol.get("workspace")
    if not ws:
        return []
    own = {n for n, _t in CONTROL}
    names = [f for c in pol.get("protect") or [] if c.get("tree") and c["name"] not in own and "/" not in c["name"]
             and RULE_NAME.fullmatch(c["name"]) for f in _folds(c["name"])]
    return [pathlib.Path(f) / n for f in session_folders(ws) for n in names]


def session_env(pol: dict) -> dict[str, str]:
    """The settings file's env for a sandboxed project's sessions: its own tool caches (policy.py env), and no git of the CLI's own
    in the folder. A session a person opens has the tool's own protection; this is reinforcement. A project whose git goes
    through the platform finds the platform's git and uv first on PATH (_platform_env): its git writes go to the broker
    on its session socket, and its uv runs through the runner (the uv capability), since uv's cache holds a .git marker
    and the session writes no .git anywhere (the owner's "uv-via-runner", docs/design/git-broker.md step 4)."""
    return {**(pol.get("env") or {}), **_platform_env(pol), **NO_FOLDER_GIT, **neutral_env()}


def _platform_env(pol: dict) -> dict[str, str]:
    """A switched-on project's sessions' PATH (policy.session_path: the platform's git, then its uv, each where
    this machine serves it), and the broker's session socket its git wrapper forwards writes to (GIT_SOCKET, as
    sandboxed-run names it for services). The settings file's PATH replaces the session's whole: the tool doesn't expand
    $PATH in it (measured 12-04 on 2.1.335: `env: command not found`). Nothing for any other project."""
    import names
    import policy
    out = {}
    if (path := policy.session_path(pol)):
        out["PATH"] = path
    if (git := policy.session_git(pol)):
        names.env_set(out, "GIT_SOCKET", git["socket"])
    return out


def uv_path(pol: dict | None = None) -> str:
    """The folder holding only the platform's `uv` (policy.uv_wrapper), first on a switched-on project's
    sessions' PATH after its git. Raises runtime_ports.Unsupported when this machine's runner can't run the uv
    capability for the project (isolation.cap_refusal: on Linux, every job of a project whose git goes through the
    platform): the settings report says so."""
    import policy
    return policy.uv_wrapper(pol)


# What Claude Code's own sandbox sets for git in every Bash command its sessions run (measured 12-04 on 2.1.335, over
# several sessions): GIT_CONFIG_PARAMETERS='http.proxyAuthMethod=basic' 'credential.http://127.0.0.1:<port>.helper='
# (its HTTP proxy, the port changing per session); when the session folder is a repo, also GIT_CONFIG_COUNT=2 with
# safe.directory = that folder and that folder followed by /*; and one fixed GIT_SSH_COMMAND, ssh through its proxy,
# whose command is in SRT_SSH_PROXY_COMMAND. The platform's git drops exactly these (runtime_ports.sandbox_git_env,
# git_allow.sandbox_set): the broker never runs git in the caller's environment
SANDBOX_SSH_COMMAND = ("ssh -o ControlMaster=no -o ControlPath=none -o ProxyCommand=\"/bin/sh -c 'eval "
                       "\\\"\\${SRT_SSH_PROXY_COMMAND:?unset, but GIT_SSH_COMMAND needs it}\\\"' sh '%h' %p\"")


def sandbox_git_env() -> dict:
    """runtime_ports' sandbox_git_env: what this tool's sandbox sets for git, as exact values (above)."""
    return {"ssh_commands": [SANDBOX_SSH_COMMAND], "proxy_urls": [r"http://(?:127\.0\.0\.1|localhost):[0-9]{1,5}"],
            "proxy_auth": ["basic"], "safe_directory": True}


# What a settings file's env could set that makes the shells of the session or of its hooks run something else, or tells
# the platform's programs where they are: the user's own value (their settings), or what this platform runs under, else
# empty, which each of them takes as not set (measured 11-25 on 2.1.331: the local file's value wins). PYTHONPATH and the
# like aren't here: people set them
NEUTRAL_ENV = ("CLAUDE_CODE_SHELL_PREFIX", "BASH_ENV", "ENV")
NEUTRAL_ENV_LINUX = ("LD_PRELOAD", "LD_AUDIT")


def neutral_names() -> list[str]:
    import hubconf
    import names
    return [*NEUTRAL_ENV, *(NEUTRAL_ENV_LINUX if sys.platform.startswith("linux") else ()), "HUB_AS_PROJECT",
            *(n for x in hubconf.POINTERS for n in names.env_names(x))]


def neutral_env() -> dict[str, str]:
    import hubconf
    mine = user_settings().get("env")
    mine = {k: v for k, v in mine.items() if isinstance(v, str)} if isinstance(mine, dict) else {}
    return {n: mine.get(n, "") if not n.startswith(("AGENT", "BRUNNA", "HUB_")) else "" for n in neutral_names()} | hubconf.own_pointers()


def lease_settings(pol: dict) -> dict:
    """settings()' deny, plus every credential folder whole, its own home included (a lease's tools only read; the real
    gate is that every work-mode command asks the owner)."""
    deny = settings(pol)[1]
    deny += [f"Read({_rule_path(p)})" for p in pol["credential_files"]] + [f"Read({_rule_path(p)}/**)" for p in pol["credentials"]]
    deny += SECURITY_DENY
    # a lease runs in the workspace and loads its local settings (their sandbox and hooks it needs), which also carry
    # the session rendering's allow rules for every session command and its push folder (review S2 and its re-reviews):
    # none of those may run unasked in a lease. An allow can't be taken out of a file the lease loads, so its own
    # --settings ask for each (Claude Code's order is deny, then ask, then allow: the owner is asked through the
    # permission relay, as lease-work asks for every command), and the push folder is denied outright (the Edit denies
    # reach its Bash through the sandbox)
    deny += [r for p in pol.get("session_write") or [] for r in _edit(p, True)]
    ask = [f"Bash({_tilde(c)} *)" for c in pol.get("platform_commands") or []] + _cli_rules(pol.get("platform_cli") or [])
    return {"permissions": {"deny": list(dict.fromkeys(deny)), "ask": list(dict.fromkeys(ask))}}


def platform_settings(project: str, spec: dict, run_dir, keep: pathlib.Path | None = None, cwd=None,
                      folders=()) -> pathlib.Path:
    """A judgment point with settings: platform: the only settings file the run loads (with --restricted, Claude Code
    reads none of the user's, project's or local files): the project's sandbox when it's enforced and the deny list,
    both from the policy, never from what is rendered in the workspace. keep: an unattended
    job's own state folder that its allow rules write (own_state_dir), left out of the deny list; cwd: the run's working
    directory, which when it is the job's folder (job_folder) stays readable even with no rule writing it; folders: every
    folder the run works in (its own, the project's, those its rules add), none of whose git directories it writes
    (docs/design/confined-mail-tools.md M7). Written in the run's own folder (Task.run_dir), which llm.py removes."""
    import policy
    import registry
    if not run_dir:
        raise ValueError(f"the confined run of {project} has no run folder (llm.py makes one): its settings are never "
                         "written anywhere shared")
    index = registry.refresh()
    doc = index["projects"][project]
    pol = policy.policy(project, doc, index)
    folder = keep or job_folder(cwd)   # read: the job's own folder, whether or not its rules write it
    hidden = policy.run_state_denied(project, folder)
    # the project's own declared credentials (project-agent-calls.md C): its sessions and services read them, its
    # confined runs never (folders whole; files one by one, below)
    own_dirs, own_files = policy.secret_paths(project, doc)
    # the hub's platform state for another project's run, less the job's own folder and the notes it writes (the hub's
    # own runs: hidden above)
    pol = {**pol, "deny_read": [*pol["deny_read"], *hidden, *own_dirs, *own_files],
           "platform_state": policy.platform_state(project, [folder, policy.notes_dir(project)])}
    sandbox = settings(pol)[0]
    # a runtime's deny can't be narrowed by an allow: the job's own folder and the project's notes come off the list here,
    # and only the run's allow rules decide whether it writes them
    carved = pol["deny_write"]
    for place in (keep, policy.notes_dir(project)):
        if place:
            carved = policy.write_except(carved, place)
    pol = {**pol, "deny_write": carved}
    # each carved entry is denied as itself too (settings: a file beside the path, not only a folder's contents)
    deny = lease_settings(pol)["permissions"]["deny"]
    deny += [r for x in hidden if not x.is_dir() for r in (f"Read({_rule_path(x)})",) if r not in deny]
    deny += [r for x in _spelled(own_files) for r in (f"Read({_rule_path(x)})",) if r not in deny]
    # and at any depth below the project's folders: a copy in a worktree is the same credential
    deny += [r for base, rel in policy.secret_names(project, doc) for b in _spelled([base])
             for tail in ("", "/**") for t in ("Read", "Edit") for r in (f"{t}({_rule_path(b)}/**/{rel}{tail})",)
             if r not in deny]
    deny += [r for r in run_write_denied(project, [*(cwd and [cwd] or []), *folders]) if r not in deny]
    if spec.get("prompt_source") == "untrusted":
        deny += [r for r in instructions_denied(project, [*(cwd and [cwd] or []), *folders]) if r not in deny]
        deny += [r for r in credentials_denied([*project_roots(project), *(cwd and [cwd] or []), *folders]) if r not in deny]
    # no allow list: the run's own rules are its whole boundary, and its mail is the platform's tools, never a command
    out = {"permissions": {"deny": deny}}
    # the registry's enforce.sandbox, as render-project-settings decides it (not the services-only exemption)
    if (doc.get("enforce") or {}).get("sandbox") is True:
        # autoAllowBashIfSandboxed defaults to true: a sandboxed Bash command would be approved before allow: is
        # consulted, so allow: would stop being the boundary exactly in the sandboxed projects
        out["sandbox"] = {**sandbox, "autoAllowBashIfSandboxed": False}
    p = pathlib.Path(run_dir) / "settings.json"
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(json.dumps(out, ensure_ascii=False))
    return p


def credentials_denied(folders) -> list[str]:
    """What a run whose prompt others can write neither reads nor edits under any of these folders: the files that hold
    credentials by convention (policy.credential_names), declared or not. Each folder as configured and where it resolves.
    Read, Grep and Glob are all held, however the name is capitalised and through a link (conformance `run-credentials`)."""
    import policy
    deep, top = policy.credential_names()
    places = list(dict.fromkeys(s for f in folders if f for s in _spellings(os.path.abspath(f))))
    return [f"{t}({_rule_path(f)}{at}{n}{tail})" for f in places for at, names_ in (("/**/", deep), ("/", top)) for n in names_
            for tail in ("", "/**") for t in ("Read", "Edit")]


def _folds(name: str) -> list[str]:
    """name and every spelling a case-insensitive volume opens as it: on APFS the long s (U+017F) folds to s, and a run
    that writes `ſTATE.md` while no STATE.md exists makes a file the volume serves as STATE.md (probe 11-10). No other
    character folds to a letter these names use."""
    out = [""]
    for ch in name:
        out = [x + c for x in out for c in ((ch, "\u017f") if ch in "sS" else (ch,))]
    return out


def instructions_denied(project: str, folders) -> list[str]:
    """What a run whose prompt anyone can write may not write (docs/design/confined-mail-tools.md M6): what the owner's
    sessions or the platform read as instructions. Every runtime's rules-file names at any depth and .claude/rules under
    each folder it works in; and .agent-memory but its notes: the registrar sends STATE.md's owner to-do lines every
    night. A deny can't be narrowed by an allow, so .agent-memory is written as a list: its top files and .git by name,
    whether they exist or not (a missing STATE.md must not be made), and anything else in it now. Each name in every
    spelling the volume folds to it (_folds)."""
    import memory_paths
    import policy
    import runtime_ports
    places = list(dict.fromkeys(pathlib.Path(os.path.realpath(f)) for f in [*project_roots(project), *folders] if f))
    rules = []
    for f in places:
        base = _rule_path(f)
        for name in runtime_ports.rules_file_names():
            rules += [f"{t}({base}{mid}{n})" for n in _folds(name) for mid in ("/", "/**/") for t in ("Edit", "Write")]
        rules += [f"{t}({base}{mid}.claude/{n}{tail})" for n in _folds("rules") for mid in ("/", "/**/")
                  for tail in ("", "/**") for t in ("Edit", "Write")]
    notes = policy.notes_dir(project)
    # resolved: in a worktree .agent-memory is a link to the main checkout's, and beside() keeps only paths under the
    # resolved folder, so a link spelling would deny the notes folder itself
    mems = {pathlib.Path(os.path.realpath(pathlib.Path(f) / ".agent-memory")) for f in places}
    if notes:
        mems.add(notes.parent)
    for mem in sorted(mems):
        named = [mem / f for n in memory_paths.TOP for f in _folds(n)] + [mem / ".git"]
        present = policy.beside(mem, [mem / memory_paths.TREE, *named]) if mem.is_dir() else []
        for p in [*named, *present]:
            rules += [f"{t}({_rule_path(p)}{tail})" for tail in ("", "/**") for t in ("Edit", "Write")]
    return list(dict.fromkeys(rules))


HUB_RUN = ".hub-run"   # the platform's request folder in a project's workspace and runtime folder (cap-runner.py)


def _git_rules(folder) -> list[str]:
    """Edit and Write denied on every git directory or pointer file at any depth under folder, whether it exists yet or
    not (a run can't make a new one either)."""
    f = _rule_path(folder)
    return [f"{t}({f}{tail})" for tail in ("/.git", "/.git/**", "/**/.git", "/**/.git/**") for t in ("Edit", "Write")]


def run_write_denied(project: str, folders) -> list[str]:
    """What no confined run writes, wherever its rules reach (docs/design/confined-mail-tools.md M7, project-agent-calls.md
    A2): a git directory under any folder it works in (its own, the project's, the ones its rules add), the project's git
    common directory (from the pointer files, never by running git in the project's repo), and the platform's request
    folder in the project's workspace and runtime folder. The runtime matches these as the volume does (case, too)."""
    import gitdirs
    import registry
    places = list(dict.fromkeys(pathlib.Path(os.path.realpath(f)) for f in [*project_roots(project), *folders] if f))
    rules = [r for f in places for r in _git_rules(f)]
    for f in places:
        found = gitdirs.dirs(f)
        if found:
            common = _rule_path(found.common)
            rules += [f"{t}({common}{tail})" for tail in ("", "/**") for t in ("Edit", "Write")]
    doc = registry.refresh()["projects"].get(project) or {}
    d = registry.dirs(doc) if doc else {}
    for base in (d.get("workspace"), d.get("runtime")):
        if base:
            hub_run = _rule_path(pathlib.Path(os.path.realpath(base)) / HUB_RUN)
            rules += [f"{t}({hub_run}{tail})" for tail in ("", "/**") for t in ("Edit", "Write")]
    return list(dict.fromkeys(rules))


def settings_path(ws: pathlib.Path) -> pathlib.Path:
    return pathlib.Path(ws) / ".claude" / "settings.local.json"


def sandbox_rendered(ws) -> tuple[bool, str]:
    """The registry's enforce.sandbox is only an intention; the settings file written is the fact."""
    import nofollow   # the project's folder: no link followed, no FIFO waited on
    try:
        st = json.loads(nofollow.read(ws, settings_path(ws).relative_to(ws)) or b"")
    except (OSError, ValueError, TypeError):
        return False, _("the sandbox is not in this project's settings yet (settings.local.json cannot be read)")
    if not (st.get("sandbox") or {}).get("enabled"):
        return False, _("the sandbox is not in this project's settings yet (sandbox.enabled is not true)")
    return True, ""


# ---------- sessions (runtime_ports' sessions interface) ----------

def context_size(sid: str) -> int | None:
    return context_tokens(sid)


def current_session(env) -> str | None:
    """The processes Claude Code runs inside a session (Bash, hooks) all carry this environment variable."""
    return env.get("CLAUDE_CODE_SESSION_ID") or None


# the claude executable; the npm package; the desktop app's session process (~/.claude/remote/ccd-cli/<version>, measured
# 11-29); the native install's version (~/.local/share/claude/versions/<version>). Anchored: other things live under
# ~/.claude/ (plugin servers, hooks) and must not be taken for a session
_SESSION_PROCESS = re.compile(r"(?:^|/)claude(?:\s|$)|/claude-code/|@anthropic-ai/claude-code"
                              r"|/\.claude/remote/ccd-cli/[^/\s]+(?:\s|$)|/\.local/share/claude/versions/[^/\s]+(?:\s|$)")


def session_process(command: str) -> bool:
    """Whether a process with this command line is a Claude Code session (runtime_ports.current_session asks, walking
    up from the current process, only when more than one runtime is installed): a claude executable (the store's native
    build, the native install's, Desktop's), or the npm package's entry point."""
    return bool(_SESSION_PROCESS.search(command or ""))


# ---------- waking a live session (runtime_ports' wake; docs/design/mailbox-runtimes.md B1) ----------
# Through an asyncRewake hook (code.claude.com/docs/en/hooks, "Run hooks in the background"): a hook run in the
# background that exits 2 wakes Claude even when the session is idle, its stderr shown to Claude as a system reminder
# (it reads "Stop hook blocking error from command …: <stderr>", so the text says what it is). Its timeout is enforced.
# Live spike 11-02 (Desktop, CLI 2.1.309): the wake comes about 1 s after the exit; a timeout of 86400 holds (a waiter
# armed for 12 minutes still woke); a waiter on SessionStart holds the session's first reply until it ends, so it is
# armed only on Stop; a request matched again after it was taken woke the session ~10 times for one letter.
# The timeout is 14 days since step 3 of docs/design/mailbox-session-first.md. The docs state no maximum and the CLI's limit
# is unverified (14 days in milliseconds does fit a 32-bit timer, the usual way a large timeout fires at once); a hook
# installed earlier keeps the timeout it was installed with, and is killed at it, the waiter's record left to go stale.
#
# So: every Stop (the end of every turn) arms one waiter, `hub-event --runtime claude wait` (wait() below), which
#   - records itself in <sessions>/<session>.waiter (hubconf.session_file; the secrets directory, in no sandbox), the
#     newest winning: an older one that finds another's token there, or no file (SessionEnd, prune), exits 0;
#   - heartbeats that file every poll (its mtime), which is how wake() tells a live waiter from a dead one;
#   - takes each <session>.wake-<nonce> request by renaming it to a dot name no lookup matches (rename is atomic: of
#     two waiters only one gets it), then unlinks it, prints the notices to stderr and exits 2: each request wakes once;
#   - exits 0 when the session's process (CLAUDE_PID, the session's own CLI: Desktop's is not nvm's) is gone, and
#     before its own timeout.
# wake(sid, text) writes a request (tmp + rename) only while that session's waiter heartbeats; otherwise False, and
# dispatch's usual routing goes on. A session is wakeable once its first turn has ended, until it is idle for longer
# than the hook timeout. Agent-view background sessions can stop after about an hour unpinned (the docs), which no timeout
# reaches. Not armed: platform runs (HUB_LLM_POINT, HUBBUS_LEASE: checked by hub-event), -p runs (the
# session process's own arguments; the docs say -p kills background hooks at teardown, but on 2.1.316 (11-02) `claude
# -p` waited for the waiter to exit, so a waiter there hangs the run), SDK runs (CLAUDE_CODE_ENTRYPOINT, a second signal:
# a -p run inside another session inherits that session's), and a session whose process can't be read (fail safe).
# The inbox socket (cross-session-messaging) is not used: its message format is still undocumented (checked 11-01).

WAIT_TIMEOUT_S = 14 * 86400  # the Stop hook's timeout (enforced for asyncRewake); the waiter leaves before it
WAIT_MARGIN_S = 60
WAIT_POLL_S = 2.0
WAITER_FRESH_S = 10          # a waiter whose heartbeat is older is taken as gone
REQUEST_TTL_S = 600          # a request no waiter took within this is dropped unshown (its letter is routed by then)
HEADLESS_ENTRYPOINTS = {"sdk-cli", "sdk-ts", "sdk-py"}   # -p (the CLI turns "cli" into sdk-cli), Agent SDK programs
LAST_CHARS = 500             # how much of a session's last reply wait() keeps
AGENTS_TIMEOUT_S = 5         # the agents listing: about 0.1 s when measured (again 11-13); past this it is unlisted


def note(port: str) -> str | None:
    """What to know about a port this runtime has, for doctor's feature table."""
    if port == "wake":
        return _("a session can be woken once its first turn has ended, while it has been idle under {days} days; a "
                 "background session from the agent view can stop after about an hour unless pinned, and then can't be",
                 days=WAIT_TIMEOUT_S // 86400)
    return None


def _session_key(sid: str) -> str:
    import runtime_ports
    return runtime_ports.qualify(NAME, sid)


def _fresh(path, now: float) -> bool:
    try:
        return now - path.stat().st_mtime <= WAITER_FRESH_S
    except OSError:
        return False


def wake(sid: str, text: str, now=None) -> bool:
    """Leave a wake request for this session's waiter: True when a live one will take it."""
    import secrets
    import hubconf
    key = _session_key(sid)
    if not can_wake(sid, now):
        return False
    nonce = secrets.token_hex(8)
    dest = hubconf.session_file(key, f"wake-{nonce}")
    tmp = dest.with_name(f".{dest.name}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(text)
    os.replace(tmp, dest)
    return True


def can_wake(sid: str, now=None) -> bool:
    """Whether this session's waiter heartbeats: a wake would be handed over."""
    import time
    import hubconf
    waiter = hubconf.session_file(_session_key(sid), "waiter")
    return bool(waiter) and _fresh(waiter, time.time() if now is None else now)


def wake_gap(sid: str, now=None) -> str | None:
    """Why can_wake is false (runtime_ports.WAKE_GAPS): no waiter's record, or one whose heartbeat stopped: killed with no
    chance to leave, by a timeout installed earlier or the CLI itself."""
    import hubconf
    if can_wake(sid, now):
        return None
    waiter = hubconf.session_file(_session_key(sid), "waiter")
    return "stopped" if waiter and waiter.exists() else "not_armed"


def session_status(sid: str) -> str:
    """From the CLI's listing of active sessions. Only with --json: bare, the command is the agent view. A session the
    listing doesn't name, or names with a status it doesn't know, is unknown; a listing that failed is unlisted
    (runtime_ports.SESSION_STATUSES)."""
    return session_statuses([sid])[sid]


def session_statuses(sids, deadline: float | None = None) -> dict:
    """session_status for many sessions from one listing: the listing has them all, and each call starts a process. A
    listing that errors, times out or isn't a JSON list (a version that changed it) makes every session unlisted, not
    unknown: unknown counts as idle and would wake sessions that may be busy (runtime-versions.md section 5). One listing,
    by the platform's checked copy, within the caller's deadline (time.monotonic(); none left: unlisted). A session whose
    own version failed the session-status check (the checked copy's listing doesn't read it right) is unlisted whatever
    the listing says; a version not checked yet keeps the listing's word."""
    import time
    from types import SimpleNamespace
    import runtime_ports
    timeout = AGENTS_TIMEOUT_S if deadline is None else min(AGENTS_TIMEOUT_S, deadline - time.monotonic())
    try:
        if timeout <= 0:
            raise subprocess.TimeoutExpired("agents", 0)
        # the user's sessions, listed from the user's folder (the shared one, whatever row a run would get); it needs no
        # login, so it never reads the Keychain either
        exe, e = _run_copy()
        r = subprocess.run([exe, "agents", "--json"], capture_output=True, text=True, timeout=timeout,
                           stdin=subprocess.DEVNULL, env=_env(SimpleNamespace(env=None), own=False, entry=e, stub=True))
        rows = json.loads(r.stdout) if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError, ValueError, runtime_ports.Unsupported):
        rows = None   # no checked copy to list them with is a listing that failed too: routed, never woken
    if not isinstance(rows, list):
        return {s: "unlisted" for s in sids}
    out = {s: "unknown" for s in sids}
    for row in rows:
        if isinstance(row, dict) and row.get("sessionId") in out:
            status = row.get("status")
            out[row["sessionId"]] = status if status in ("busy", "idle", "waiting") else "unknown"
    for s in out:
        v = runtime_ports.session_version(_session_key(s))
        if v and runtime_ports.checkable_version(v.get("version")) \
                and runtime_ports.check_state(NAME, v["version"], runtime_ports.STATUS_CHECK) == "fail":
            out[s] = "unlisted"
    return out


# Desktop's own copy of the CLI, one file per build: <claude home>/remote/ccd-cli/<version>-<build> (V-M4)
DESKTOP_CLI = re.compile(r"^(\d+\.\d+\.\d+)-([0-9a-f]+)$")
_SEMVER = re.compile(r"^\d+\.\d+\.\d+$")


def session_version(pid) -> tuple:
    """(version, build) of the Claude Code a session's process runs (runtime-versions.md V-M4), from its executable's
    real path (runtime_ports.process_path), never by running it; (UNREADABLE, None) when it can't be told."""
    import runtime_ports
    real = runtime_ports.process_path(pid)
    return version_at(pathlib.Path(real)) if real else (runtime_ports.UNREADABLE, None)


def version_at(exe: pathlib.Path) -> tuple:
    """(version, build) from an executable's real path, read as files:
    - Desktop's copy, the file <claude home>/remote/ccd-cli/<version>-<build>: both from its name;
    - a copy in the platform's store, <runtimes>/claude/<version>/…: that folder's name;
    - the native installer's copy, ~/.local/share/claude/versions/<version>: that name;
    - nvm's global copy, the executable under nvm's prefix in …/lib/node_modules/@anthropic-ai/claude-code/: that
      package's package.json.
    Anything else is (UNREADABLE, None): a layout the adapter doesn't know, or a claude in a project's own node_modules,
    whose files the project writes."""
    import hubconf
    import runtime_ports
    no = (runtime_ports.UNREADABLE, None)

    def real(p) -> pathlib.Path | None:
        try:
            return pathlib.Path(os.path.realpath(p))
        except (OSError, ValueError):
            return None
    homes = {real(pathlib.Path.home() / ".claude"), real(_home())}
    if exe.parent.name == "ccd-cli" and exe.parent.parent.name == "remote" and real(exe.parent.parent.parent) in homes \
            and (m := DESKTOP_CLI.match(exe.name)):
        return m[1], m[2]
    native = real(pathlib.Path.home() / ".local" / "share" / "claude" / "versions")   # the native installer's copies
    if native and native in exe.parents:
        top = exe.relative_to(native).parts[0]
        return (top, None) if _SEMVER.match(top) else no
    try:
        store = real(_store())
    except Exception:
        store = None
    if store and store in exe.parents:
        top = exe.relative_to(store).parts[0]
        return (top, None) if _SEMVER.match(top) else no
    versions = real(hubconf.nvm_dir() / "versions" / "node")
    if versions and versions in exe.parents:
        parts = exe.relative_to(versions).parts
        tail = ("lib", "node_modules", *PACKAGE.split("/"))
        if len(parts) > 1 + len(tail) and parts[1:1 + len(tail)] == tail:
            try:
                pkg = json.loads(versions.joinpath(parts[0], *tail, "package.json").read_text())
            except (OSError, ValueError):
                return no
            v = pkg.get("version") if isinstance(pkg, dict) and pkg.get("name") == PACKAGE else None
            return (v, None) if isinstance(v, str) and _SEMVER.match(v) else no
    return no


def _keep_last(key: str, text) -> None:
    """<session>.last: the end of the session's last reply, mode 600, in the sessions folder (in no sandbox, the bus, the logs
    or the backup). Nothing to keep (no such field, or its project's label doesn't let it) removes what an earlier turn
    left: it would read as this turn's, or outlive the label. Never in the way of the wait."""
    import hubconf
    import runtime_ports
    f = hubconf.session_file(key, runtime_ports.SESSION_SUMMARY)
    if not f:
        return
    try:
        if not isinstance(text, str) or not text:
            f.unlink(missing_ok=True)
            return
        f.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = f.with_name(f".{f.name}.{os.getpid()}.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", errors="backslashreplace") as fh:   # a lone surrogate from a JSON escape
            fh.write(text[-LAST_CHARS:])
        os.replace(tmp, f)
    except OSError:
        pass


def session_summary(sid: str) -> str | None:
    """How the session's last reply ended; None: nothing is kept for it."""
    import hubconf
    import runtime_ports
    f = hubconf.session_file(_session_key(sid), runtime_ports.SESSION_SUMMARY)
    try:
        return f.read_text(encoding="utf-8", errors="replace") if f else None
    except OSError:
        return None


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        pass   # someone else's process: it exists
    return True


def _take(key: str, now: float) -> list[str]:
    """Every wake request for this session, each taken once: renamed to a dot name first (a rename is atomic; a
    request another waiter took is gone), then read and unlinked. One past REQUEST_TTL_S is taken and dropped."""
    import hubconf
    d, prefix, out = hubconf.session_addresses_dir(), f"{key}.wake-", []
    try:
        with os.scandir(d) as it:
            names = sorted(e.name for e in it if e.name.startswith(prefix))
    except OSError:
        return []
    for name in names:
        taken = d / f".{name}.taken"
        try:
            os.rename(d / name, taken)
        except OSError:
            continue
        try:
            stale = now - taken.stat().st_mtime > REQUEST_TTL_S
            text = taken.read_text(errors="replace").strip()
        except OSError:
            stale, text = True, ""
        taken.unlink(missing_ok=True)
        if text and not stale:
            out.append(text)
    return out


def _argv(pid: int) -> list[str] | None:
    """The session process's arguments (None: not readable). Linux: /proc's exact list; elsewhere ps's text, split on
    spaces (an argument with a space in it comes out in pieces: enough to spot a flag)."""
    import subprocess
    try:
        if os.path.exists(f"/proc/{pid}/cmdline"):
            with open(f"/proc/{pid}/cmdline", "rb") as fh:
                return [a.decode(errors="replace") for a in fh.read().split(b"\0") if a] or None
        r = subprocess.run(["ps", "-o", "args=", "-p", str(pid)], capture_output=True, text=True, timeout=10)
        return (r.stdout.split() or None) if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def _printing(argv: list[str]) -> bool:
    """Whether the session runs with -p / --print: such a run waits for an asyncRewake Stop hook to exit before it
    exits itself (seen 11-02 on 2.1.316, not what the docs say), so a waiter there would hold it for its whole timeout."""
    return any(a in ("-p", "--print") or a.startswith("--print=") for a in argv[1:])


def person_session(pid: int, env) -> bool:
    """Whether the session in process pid is one a person works in, by the waiter's rules: not an SDK or -p run (the
    entrypoint, then the process's own arguments, since a -p run inside a session inherits its entrypoint), and not one
    whose arguments can't be read. Only such a session gets a record (runtime_ports.record_session): dispatch holds a
    project's letters back for a live one."""
    if env.get("CLAUDE_CODE_ENTRYPOINT") in HEADLESS_ENTRYPOINTS:
        return False
    argv = _argv(pid)
    return argv is not None and not _printing(argv)


def wait(raw: str, env, *, keep_last: bool = False, clock=None, sleep=None, poll: float = WAIT_POLL_S,
         argv_of=None) -> tuple[int, str, str]:
    """The Stop hook's waiter (see above): (exit code, stderr, how it ended). Exit 2 with the notices wakes the
    session; 0 ends quietly. It arms only when the session's process is known (CLAUDE_PID) and isn't a -p run: a
    print-mode claude (-p) started inside another session inherits that session's CLAUDE_CODE_ENTRYPOINT (claude-desktop, cli),
    so the entrypoint alone doesn't tell. keep_last: this session's project lets it keep the end of its last reply; a run it
    doesn't arm for keeps nothing either. argv_of: how to read a process's arguments (tests)."""
    import secrets
    import time
    import hubconf
    clock, sleep = clock or time.time, sleep or time.sleep
    try:
        data = json.loads(raw or "{}") or {}
        sid = data.get("session_id")
    except (ValueError, AttributeError):
        data, sid = {}, None
    if not sid or not isinstance(sid, str):
        return 0, "", "no-session"
    if env.get("CLAUDE_CODE_ENTRYPOINT") in HEADLESS_ENTRYPOINTS:
        return 0, "", "headless"
    key = _session_key(sid)
    waiter = hubconf.session_file(key, "waiter")
    if not waiter:
        return 0, "", "no-session"
    pid = session_pid(env)
    argv = (argv_of or _argv)(pid) if pid else None
    if argv is None:
        return 0, "", "no-session-process"   # can't tell it isn't -p: a missed wake, never a hung run
    if _printing(argv):
        return 0, "", "headless"
    _keep_last(key, data.get("last_assistant_message") if keep_last else None)
    token = f"{os.getpid()}-{secrets.token_hex(8)}"
    waiter.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = waiter.with_name(f".{waiter.name}.{token}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(token)
    os.replace(tmp, waiter)   # newest wins

    def leave(code, text, why):
        try:
            if waiter.read_text() == token:
                waiter.unlink()
        except OSError:
            pass
        return code, text, why

    deadline = clock() + WAIT_TIMEOUT_S - WAIT_MARGIN_S
    while True:
        try:
            if waiter.read_text() != token:
                return 0, "", "superseded"
        except OSError:
            return 0, "", "ended"
        if not _alive(pid):
            return leave(0, "", "session-gone")
        texts = _take(key, time.time())   # request ages are file times
        if texts:
            return leave(2, "\n".join(texts), "woke")
        if clock() >= deadline:
            return leave(0, "", "deadline")
        try:
            os.utime(waiter)   # the heartbeat wake() looks at
        except OSError:
            return 0, "", "ended"
        sleep(poll)


def unsupported(port: str) -> str | None:
    """Why a port is missing here, for doctor's feature table (none is, today)."""
    return None


# ---------- where Claude Code stores a session ----------
# Reading sessions for statistics is not a runtime's job: bin/sessions_claude.py reads these files whatever the
# platform's runtime is. Here only what the runtime needs to resume or move its own sessions.

import datetime  # noqa: E402


def slug_for_path(path: str) -> str:
    """The folder name Claude Code stores transcripts under: / and . in the path replaced by -."""
    return path.replace("/", "-").replace(".", "-")


# ---------- a single run (runtime_ports' agent interface) ----------
# Claude Code's `claude -p` flags are assembled only here. The permission_mode / allowed_tools / tools / prompts /
# extra_args / allow_from_env / extra_allow_env in the judgment point declaration (Task.spec) are Claude-specific and
# read here for now, until layer 2's neutral policy is settled.

import itertools  # noqa: E402

from runtime_ports import TaskResult  # noqa: E402


# At its start `claude -p` runs `git status` in its folder for the prompt, outside any sandbox: the CLI turns fsmonitor, hooks and
# signatures off, not a repo's clean filter, and a sandboxed project writes its own repo's config. This variable stops that git
# (real runs, 2.1.319: docs/design/mailbox-session-first.md, step 3's record). It is a tool's feature and an update could drop
# it: conformance_claude's confine-folder-git check probes each new version (brunna/update-runtimes) and alerts.
NO_FOLDER_GIT = {"CLAUDE_CODE_DISABLE_GIT_INSTRUCTIONS": "1"}
FOLDER_GIT_OFF = True   # runtime_ports.folder_git_unknown


NO_CALLER_S = ("--setting-sources", "--managed-settings")


def _settings_taken(point: str, extra: list) -> tuple[list, str | None]:
    """(a caller's arguments without its --settings, that --settings); an argument that changes which settings a run loads
    is refused."""
    out, theirs, i = [], [], 0
    while i < len(extra):
        a = str(extra[i])
        name, _eq, value = a.partition("=")
        if name in NO_CALLER_S:
            raise ValueError(f"judgment point {point}: a caller doesn't choose which settings a run loads: {name}")
        if name == "--settings":
            if not _eq:
                i += 1
                value = str(extra[i]) if i < len(extra) else ""
            theirs.append(value)
        else:
            out.append(extra[i])
        i += 1
    if len(theirs) > 1:
        raise ValueError(f"judgment point {point}: more than one --settings")
    return out, theirs[0] if theirs else None


RESUMING = ("--resume", "--fork-session", "--continue")   # a run's args that take up a session stored somewhere


def run_kind(task, own: bool | None = None) -> str:
    """Which row of the run environment table a run is (runtime-versions.md step 2, item 5), by what the run is:
      own           the token is in its environment and it neither resumes nor forks a session, and its declaration's
                    shape isn't agent (or the caller says so: every completion): the platform's config dir
      shared        any other token run (agent-shaped points, resumed by id by the owner; mailbox forks; leases):
                    the user's ~/.claude
      subscription  no token (the login-check point, connectors jobs): the user's ~/.claude and its Keychain login
    Every token run gets the refusing `security` first on PATH; a subscription run can't (it reads the Keychain)."""
    env = os.environ if task.env is None else task.env
    if not env.get(TOKEN_VAR) and not on_key(env):
        return "subscription"
    if own is None:
        spec = getattr(task, "spec", None) or {}
        args = [str(a) for a in (*(spec.get("extra_args") or ()), *(getattr(task, "extra", None) or ()))]
        resumes = any(a == r or a.startswith(r + "=") for a in args for r in RESUMING)
        own = bool(spec.get("shape")) and spec.get("shape") != "agent" and not resumes
    return "own" if own else "shared"


def _env(task, own: bool | None = None, entry=None, stub: bool | None = None) -> dict:
    """claude's environment variables. No git of its own in the folder (above). The checked copy it runs is the one on
    PATH, first (nothing a run starts finds the user's claude by name), its updater pinned off (pin_env), the config dir
    and the refusing `security` by run_kind. nvm's default-version bin after it: claude itself is called by its full
    path, but plugin hooks (e.g. vercel's SessionEnd `node …`) find node through PATH; under the scheduler PATH has no
    nvm and Homebrew's node is gone too (2026-10-24), so the librarian printed node: command not found every time.
    (A --restricted run loads no plugin, measured 11-18 and checked per version by conformance_claude's
    platform-run-plugins; the points without it, the librarian's index point and the leases among them, still load the
    user's.)
    In a conformance check (check_binary) the check's world already set the config dir, the stub and the pin
    (conformance_claude.enter): only the binary's folder goes first. entry: the copy the run resolved (_run_copy), else
    resolved here; stub: the refusing `security` whatever the row (a call that needs no login). Raises NoCheckedCopy with no checked copy, and ValueError when a token run's refusing `security` or
    the platform's config dir can't be there."""
    import runtime_ports
    env = {**(os.environ if task.env is None else task.env), **NO_FOLDER_GIT}
    head = []
    if _CHECKED:
        head.append(str(pathlib.Path(_CHECKED).parent))
    else:
        e, why = (entry, None) if entry is not None else checked_copy()
        if e is None:
            raise runtime_ports.NoCheckedCopy(why)
        kind = run_kind(task, own)
        env.update(pin_env(e.folder))
        if kind == "own":
            env["CLAUDE_CONFIG_DIR"] = str(_platform_dir(platform_config_dir()))
        elif env.get("CLAUDE_CONFIG_DIR") and _config_dir_var(env) is None:
            del env["CLAUDE_CONFIG_DIR"]   # the platform's dir never carries over into a run on the user's folder
        if stub or (stub is None and kind != "subscription"):
            head.append(str(_stub_dir()))
        head.append(str(e.exe.parent))
    try:
        import hubconf
        nvm = hubconf.nvm_bin()
    except Exception:
        nvm = None
    rest = [p for p in env.get("PATH", "").split(":") if p and p not in head]
    if nvm and str(nvm) not in rest:
        rest.insert(0, str(nvm))
    env["PATH"] = ":".join([*head, *rest])
    return env


def _rules(task) -> tuple:
    """(permission mode, allow rules, permission prompts) the run gets: the declaration's, the caller's additions, and
    a registry job's allow list (which makes it unattended)."""
    spec = task.spec
    mode, allowed, prompts = spec.get("permission_mode"), list(spec.get("allowed_tools") or []), spec.get("prompts")
    env = os.environ if task.env is None else task.env
    if spec.get("extra_allow_env") and env.get(spec["extra_allow_env"]):
        allowed += json.loads(env[spec["extra_allow_env"]])  # adds rules only, doesn't change the permission mode
    if spec.get("allow_from_env") and env.get(spec["allow_from_env"]):
        # the allow list a registry job declares: unattended = dontAsk, anything not listed is refused without a prompt
        allowed += json.loads(env[spec["allow_from_env"]])
        mode, prompts = "dontAsk", "none"
    return mode, allowed, prompts


_GLOB = re.compile(r"[*?\[{]")
# a permission rule: a tool name, optionally with its argument in parentheses, on one line (nothing that starts with "-")
RULE = re.compile(r"[A-Za-z][A-Za-z0-9_-]*(\([^\n\r\0]*\))?")   # - : a tool server's id keeps it (mcp_id)


WRITE_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")


def job_folder(cwd) -> pathlib.Path | None:
    """The run's working directory when it is an unattended job's own state folder (<state>/agent-jobs/<job>, registry
    `cwd: state`; never the platform's .settings), whatever its rules allow."""
    import hubconf
    if not cwd:
        return None
    base = pathlib.Path(cwd).resolve()
    if base.parent != (hubconf.STATE / "agent-jobs").resolve() or base.name.startswith("."):
        return None
    return base


def own_state_dir(allowed, cwd) -> pathlib.Path | None:
    """The run's working directory when it is an unattended job's own state folder (<state>/agent-jobs/<job>, never the
    platform's .settings) and one of its allow rules writes into it: the folder platform_settings leaves writable."""
    base = job_folder(cwd)
    if base is None:
        return None
    home = pathlib.Path.home()
    for r in allowed:
        m = re.fullmatch(r"(\w+)\((.+)\)", r)
        if not m or m.group(1) not in WRITE_TOOLS:
            continue
        path = m.group(2)
        root = (home if path.startswith("~/") else pathlib.Path("/") if path.startswith("//")
                else base if not path.startswith("/") else None)
        if root is None:   # /x is relative to the settings file: not a state folder rule
            continue
        parts = path.lstrip("~").lstrip("/").removeprefix("./").split("/")
        fixed = list(itertools.takewhile(lambda p: not _GLOB.search(p), parts))
        target = root.joinpath(*fixed).resolve()
        if target == base or base in target.parents:
            return base
    return None


def project_roots(project: str) -> list[pathlib.Path]:
    """Where a confined run of a project may follow a link to: the policy's (neutral), named here so the tests that patch
    it apply; imported when called, as this module's other platform imports are."""
    import policy
    return policy.run_roots(project)


FORBIDDEN_PARTS = (".git", HUB_RUN)   # no confined run writes into one, compared case-insensitively (the volume may be)


def _forbidden_part(p) -> bool:
    return any(part.lower() in FORBIDDEN_PARTS for part in pathlib.PurePath(p).parts)


def _inside(p: pathlib.Path, places) -> bool:
    return any(p == x or x in p.parents for x in places)


def _linked_rules(allowed, cwd, roots=None) -> tuple[list[str], list[str]]:
    """--restricted confines the file tools to the working directories, and it checks a path where it resolves: a
    worktree's .agent-memory is a link to the main checkout's (worktree-memory.sh), so a `./.agent-memory/…` rule
    matches nothing there (live probe 11-02, 2.1.316). For each `./` rule whose fixed part resolves outside the
    folder: that directory as an extra working directory, and the same rule on the resolved path → (dirs, rules).
    roots (a confined run: project_roots): a rule whose link leads outside every one of them raises ValueError, and the
    run doesn't happen. A project writes its own folder, links included: a `data -> ~` it planted would otherwise turn
    `Edit(./data/.zshenv)` into an edit of the user's shell, by the file tools, which run outside any OS sandbox."""
    base = pathlib.Path(cwd or os.getcwd()).resolve()
    dirs, rules = [], []
    for r in allowed:
        m = re.fullmatch(r"(\w+)\(\./(.+)\)", r)
        if not m:
            continue
        parts = m.group(2).split("/")
        fixed = list(itertools.takewhile(lambda p: not _GLOB.search(p), parts))
        real = base.joinpath(*fixed).resolve() if fixed else base
        if roots is not None:
            # every step of the path, not only where it ends: the first one becomes a working directory (--add-dir), and
            # `data -> ~` with `./data/workspace/<project>/**` ends inside the project while opening the whole home
            for i in range(1, len(fixed) + 1):
                step = base.joinpath(*fixed[:i]).resolve()
                if not _inside(step, [base, *roots]):
                    raise ValueError(f"the rule {r} follows a link out of the project's folders, to {step}; a confined "
                                     "run never follows one there")
                # a link the project planted inside its own folder (`out -> .git/brunna/outbox`) turns a plain rule into
                # a write there (M7)
                if _forbidden_part(step.relative_to(base) if base in step.parents else step):
                    raise ValueError(f"the rule {r} leads into {step}; a confined run never writes a .git or "
                                     f"{HUB_RUN} folder")
        if real == base or base in real.parents:
            continue
        top = base.joinpath(fixed[0]).resolve()
        if str(top) not in dirs:
            dirs.append(str(top))
        rules.append(f"{m.group(1)}(/{real}/{'/'.join(parts[len(fixed):])})" if len(fixed) < len(parts)
                     else f"{m.group(1)}(/{real})")
    return dirs, rules


# ---------- what a confined run's own rules may be (runtime_ports' rule_check; project-agent-calls.md A2) ----------
FILE_TOOLS = ("Read", "Glob", "Grep", *WRITE_TOOLS)
# all a sandboxed project's confined run may name: its shell can't be kept from the user's Keychain, so it has none
SANDBOXED_TOOLS = ("Read", "Glob", "Grep", *WRITE_TOOLS)
_PARTS = re.compile(r"([A-Za-z][A-Za-z0-9_-]*)(?:\((.*)\))?", re.S)


def _outside_path(path: str, cwd) -> bool:
    """A rule's path that isn't relative to the run's folder: ~/…, //… or /… (the settings file's folder), or one with
    ..; except an absolute one whose fixed part is the run's own job folder or inside it (registry `cwd: state`: what
    own_state_dir already reads)."""
    if ".." in path.split("/"):
        return True
    if not path.startswith(("~", "/")):
        return False
    base = job_folder(cwd)
    if base is None or not path.startswith(("~/", "//")):
        return True
    root = pathlib.Path.home() if path.startswith("~/") else pathlib.Path("/")
    parts = path[2:].split("/")
    target = root.joinpath(*itertools.takewhile(lambda p: not _GLOB.search(p), parts)).resolve()
    return not (target == base or base in target.parents)


def _cli_words() -> set[str]:
    """The platform's commands by name, as a Bash rule could run them (lowercase)."""
    import names
    return {*(c.lower() for c in names.all("cli")), "hubbus"}


def _names_cli(arg: str) -> bool:
    """A Bash rule's argument that runs the platform's CLI (brunna, agenthub, bin/hub, hubbus), whatever the subcommand."""
    for word in re.split(r"[\s;&|()]+", arg.lower()):
        word = word.strip("'\"`")
        base = word.rsplit("/", 1)[-1]
        if base in _cli_words() or word.endswith("bin/hub") or word == "hub":
            return True
    return False


def _reserved_server(tool: str) -> bool:
    import names
    parts = tool.split("__")
    return parts[0] == "mcp" and len(parts) > 1 and parts[1].lower() in {f"{c}-run" for c in names.all("cli")}


def command_rules(rules) -> list[str]:
    """The rules that start a command (Bash): what they run is held by the sandbox, not by the file-tool rules."""
    return [str(r) for r in rules or [] if str(r) == "Bash" or str(r).startswith("Bash(")]


def rules_problems(rules, *, sandboxed: bool, network, untrusted: bool, cwd=None, servers: bool = True) -> list[str]:
    """Why a confined run with these rules (the point's and the job's own, never what the platform adds) doesn't start,
    one sentence each; [] = it may. untrusted: its prompt is text anyone who can write the bus wrote, so it is held to the
    same list as a sandboxed project's run (docs/design/confined-mail-tools.md M6): a shell or the open web, with Read
    always on, would let that text read the project's files and carry them out. servers: False for a run that loads no
    tool servers (a project's declared agent, docs/design/project-agent-calls.md A2): a rule naming one is refused."""
    out = []
    for r in rules:
        m = _PARTS.fullmatch(r)
        if not m:
            out.append(_("{rule} is not a permission rule", rule=r))
            continue
        tool, arg = m.group(1), m.group(2)
        if tool in FILE_TOOLS and arg is not None:
            if _outside_path(arg, cwd):
                out.append(_("{rule} names a path that isn't relative to the run's folder (write ./… or a name in it)",
                             rule=r))
            fixed = itertools.takewhile(lambda p: not _GLOB.search(p), arg.split("/"))
            if any(p.lower() in FORBIDDEN_PARTS for p in fixed):
                out.append(_("{rule} enters a .git or {folder} folder, which no confined run writes", rule=r,
                             folder=HUB_RUN))
        # reinforcement, not the boundary (a broader rule or a path gets past a name): a confined run reaches the
        # platform only through its tools; a script the job runs may call the CLI itself
        if tool == "Bash" and arg is not None and _names_cli(arg):
            out.append(_("{rule} runs the platform's command line, which a confined run reaches only through the "
                         "platform's tools", rule=r))
        if _reserved_server(tool):
            out.append(_("{rule} names the platform's own tool server, which only the platform gives a run", rule=r))
        elif not servers and tool.split("__")[0] == "mcp":
            out.append(_("{rule} names a tool server, and this run loads none", rule=r))
        if sandboxed or untrusted:
            if tool == "WebFetch":
                domain = arg[len("domain:"):] if arg and arg.startswith("domain:") else None
                if domain is None or domain not in (network or []):
                    out.append(_("{rule}: a sandboxed project's confined run fetches only from the domains in its own "
                                 "network: list", rule=r) if sandboxed else
                               _("{rule}: a run whose prompt anyone can write fetches only from the domains in its "
                                 "project's network: list", rule=r))
            elif tool not in SANDBOXED_TOOLS:
                out.append(_("{rule}: a sandboxed project's confined run may name only reading and editing files, and "
                             "WebFetch to its own domains", rule=r) if sandboxed else
                           _("{rule}: a run whose prompt anyone can write (an event job, a mail handler) may name only "
                             "reading and editing files, and WebFetch to its project's own domains", rule=r))
    return out


def run_server(task):
    """The platform's tool servers for this run, made final: note only for a run whose own rules write the notes (the
    neutral question "do these rules write the notes?" is answered here, MEMORY_RULE). It adds no rule; _flags allows
    exactly each server's tools."""
    if not task.servers:
        return task
    notes = MEMORY_RULE in _rules(task)[1]
    return task._replace(servers=tuple(s._replace(tools=tuple(t for t in s.tools if t != "note" or notes))
                                       for s in task.servers))


def _server_config(task) -> pathlib.Path:
    """The run's --mcp-config file, in its own folder: each server's command, arguments and env as given (none of them
    holds a $: llm.py checks, since Claude Code expands ${…} there)."""
    if not task.run_dir:
        raise ValueError(f"judgment point {task.point}: a run with the platform's tools needs its run folder")
    p = pathlib.Path(task.run_dir) / "mcp.json"
    body = {"mcpServers": {s.id: {"command": s.command, "args": list(s.args), "env": dict(s.env)} for s in task.servers}}
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(json.dumps(body, ensure_ascii=False))
    return p


def rule_problems(task, *, sandboxed: bool, network, untrusted: bool) -> list[str]:
    """rules_problems over the run's own rules: the point's and the caller's and the job's (_rules), in its folder."""
    return rules_problems(_rules(task)[1], sandboxed=sandboxed, network=network, untrusted=untrusted, cwd=task.cwd,
                          servers=task.spec.get("tool_servers") != "none")


# ---------- platform credentials (runtime_ports' credential_tools port; docs/design/platform-credentials.md C6) ----------
# A credentials job's rules: each tool of a server it holds a credential for, named one by one; nothing that runs code, and
# no file tool without a path in its folders (such a run could read the credential, or the run's file, directly).
CREDENTIAL_SAFE_TOOLS = ("ToolSearch", "PushNotification", "TodoWrite", "WebSearch")


def rules_tools_named(rules, server_id: str) -> list[str]:
    """The tools of server_id the rules name, as the server calls them: `mcp__<id>__<tool>` with the prefix taken off (a
    tool's own name may hold __, so the rule is never split on it). A rule naming the whole server names none."""
    prefix = f"mcp__{mcp_id(server_id)}__"
    return list(dict.fromkeys(r[len(prefix):] for r in rules or [] if isinstance(r, str) and r.startswith(prefix)
                              and len(r) > len(prefix) and "(" not in r))


def tools_named(task, server_id: str) -> tuple:
    """rules_tools_named over the run's own rules (the point's, the caller's, the job's)."""
    return tuple(rules_tools_named(_rules(task)[1], server_id))


def sealed(task) -> bool:
    """Whether the run loads only the servers the platform gives it (--strict-mcp-config)."""
    return _sealed(task)


def credential_rules_problems(rules, servers) -> list[str]:
    """Why a job holding platform credentials for these servers (their ids) may not have these rules, one sentence each;
    [] = it may."""
    out, servers = [], set(servers or ())
    named = {sid: rules_tools_named(rules, sid) for sid in servers}
    for r in rules or []:
        m = _PARTS.fullmatch(r) if isinstance(r, str) else None
        if not m:
            out.append(_("{rule} is not a permission rule", rule=r))
            continue
        tool, arg = m.group(1), m.group(2)
        if tool.startswith("mcp__"):
            sid = next((s for s in servers if tool == f"mcp__{mcp_id(s)}" or tool.startswith(f"mcp__{mcp_id(s)}__")), None)
            if sid is None:
                out.append(_("{rule} names a tool server the job holds no credential for (its run loads only those)",
                             rule=r))
            elif tool == f"mcp__{mcp_id(sid)}":
                out.append(_("{rule} names a whole server: a credentials job names each tool it calls", rule=r))
            continue
        if tool in FILE_TOOLS:
            if arg is None:
                out.append(_("{rule} reaches every file: a credentials job names a path in its folder", rule=r))
            elif _outside_path(arg, None):
                out.append(_("{rule} names a path outside its folder, which a credentials job may not", rule=r))
            continue
        if tool == "WebFetch" and arg is not None and arg.startswith("domain:"):
            continue
        if tool not in CREDENTIAL_SAFE_TOOLS:
            out.append(_("{rule} runs code or reaches past the job's folder, which a credentials job may not (it could "
                         "read the credential)", rule=r))
    for sid, tools in sorted(named.items()):
        if not tools:
            out.append(_("it holds a credential for {server} and names none of its tools", server=sid))
    return out


MEMORY_RULE = "Edit(./.agent-memory/memory/**)"


def _notes_rules(allowed, project, cwd) -> list[str]:
    """A run whose rules write notes writes them where the project's are, by absolute path, wherever it runs: a fork of a
    hub session may run in a linked worktree with no link to them. Adds the rule to allowed; → the working directories it
    needs (--restricted confines the file tools to them), its .agent-memory so it can read the project's state too."""
    import policy
    notes = policy.notes_dir(project) if MEMORY_RULE in allowed else None
    if not notes:
        return []
    if _forbidden_part(notes):
        raise ValueError(f"the notes of {project} resolve to {notes}; a confined run never writes a .git or {HUB_RUN} "
                         "folder")
    rule = f"Edit(/{notes}/**)"
    if rule not in allowed:
        allowed.append(rule)
    base = pathlib.Path(cwd or os.getcwd()).resolve()
    return [] if base in notes.parents else [str(notes.parent)]


def _flags(task, exe: str | None = None) -> list:
    spec = task.spec
    # the prompt goes on stdin (run()), never as an argument: a prompt is often a project's text, and one starting with
    # "--" would be read as an option (docs/design/project-agent-calls.md A4)
    cmd = [exe or _described_exe(), "-p"]   # the scheduler's PATH has no nvm: PATH first, then the platform's (nvm default)
    if task.model:
        cmd += ["--model", task.model]
    mode, allowed, prompts = _rules(task)
    env = os.environ if task.env is None else task.env
    if mode:
        cmd += ["--permission-mode", mode]
    if prompts:
        cmd += ["--permission-prompts", prompts]
    if spec.get("settings") == "platform":
        # --restricted: no user/project/local settings files (only --settings applies), and the tools that run code
        # are off unless --tools names them; the tools named are the ones the rules use, plus reading
        project = env.get(spec.get("project_env") or "")
        if not project:
            raise ValueError(f"judgment point {task.point}: settings: platform needs the project in "
                             f"${spec.get('project_env')}")
        # built-in tools only (MCP tools aren't named in --tools): the point's own list when it declares one (a mailbox
        # handler), else reading and the tools the rules use (an allow: job): Bash only when a rule names it, the mail
        # being the platform's tools (docs/design/confined-mail-tools.md)
        if "tools" in spec:
            tools = {t for t in spec["tools"].split(",") if t}
        else:
            tools = {"Read", "Glob", "Grep"} | {r.split("(", 1)[0] for r in allowed if not r.startswith("mcp__")}
            # an Edit rule governs every file-writing tool: a new file (or a whole one rewritten) needs Write
            if "Edit" in tools:
                tools.add("Write")
        keep = own_state_dir(allowed, task.cwd)
        roots = project_roots(project)
        # the folder it runs in, where it resolves: a folder of the project's (a worktree, a session's folder) can be a
        # link the project made, and every ./ rule is relative to it
        here = pathlib.Path(task.cwd or os.getcwd()).resolve()
        if not (_inside(here, roots) or job_folder(task.cwd)):
            raise ValueError(f"judgment point {task.point}: its folder {task.cwd} resolves to {here}, outside the "
                             "project's folders; a confined run never starts there")
        dirs, extra = _linked_rules(allowed, task.cwd, roots)
        allowed += extra
        dirs += [d for d in _notes_rules(allowed, project, task.cwd) if d not in dirs]
        # written once every folder it works in is known: nothing under a .git of any of them is written (M7)
        cmd += ["--restricted", "--settings",
                str(platform_settings(project, spec, task.run_dir, keep, task.cwd, folders=[here, *dirs])),
                "--tools", ",".join(sorted(tools))]
        for d in dirs:
            cmd += ["--add-dir", d]
    elif "tools" in spec:
        cmd += ["--tools", spec["tools"]]
    if task.servers:
        # the platform's own servers, by --mcp-config; only their tools allowed, added after every check of the run's
        # own rules (rule_problems and servers_named see the point's and the job's rules only)
        cmd += ["--mcp-config", str(_server_config(task))]
        allowed += [f"mcp__{mcp_id(s.id)}__{t}" for s in task.servers for t in s.tools]
    if spec.get("restricted") and spec.get("settings") != "platform":
        cmd += ["--restricted"]   # no settings file of the folder it runs in: its hooks would run as the user
    if allowed:
        # a registry job's rules are the project's own text (manifest.update): one that isn't a rule must never reach
        # the command line, where `--allowedTools` takes every following word that isn't an option
        if (bad := [r for r in allowed if not RULE.fullmatch(r)]):
            raise ValueError(f"judgment point {task.point}: not a permission rule: {', '.join(map(repr, bad[:3]))}")
        cmd += ["--allowedTools", *allowed]
    off = []
    if spec.get("restricted") and spec.get("settings") != "platform" and spec.get("prompt_source") == "untrusted":
        # it loads no settings file that could say so (mailbox-propose: what its throwaway copy holds)
        off += credentials_denied([task.cwd or os.getcwd()])
    if task.deny_servers:
        # a whole server: `mcp__<id>` with no tool matches every tool it has (deny wins over any allow), and a tool
        # denied this way isn't even offered to the model (live probe 11-01). The built-in resource tools reach any
        # connected server's resources by name, past those rules: off too
        off += [*(f"mcp__{s}" for s in task.deny_servers), *MCP_RESOURCE_TOOLS]
    if off:
        cmd += ["--disallowedTools", *off]
    extra = list(spec.get("extra_args") or []) + list(task.extra or [])
    extra, theirs = _settings_taken(task.point, extra)
    if RESTRICTED_FLAG not in cmd:   # it loads the folder's settings files
        cmd += ["--settings", held_settings(env, theirs)]
    elif theirs is not None:   # the last --settings replaces the first whole (measured 11-25): the platform's denies with it
        raise ValueError(f"judgment point {task.point}: a restricted run takes no settings of a caller's")
    if task.max_cost_usd is not None:
        cmd += ["--max-budget-usd", f"{task.max_cost_usd:.6f}"]
    if spec.get("tool_servers") == "none" and SEAL not in extra:
        extra.append(SEAL)   # loads none of the environment's servers (the point's tool_servers: none)
    return cmd + extra


# ---------- the environment's MCP servers (runtime_ports' tool_servers interface) ----------
# A run without --strict-mcp-config loads every MCP server configured where it runs: the user's (~/.claude.json
# mcpServers), the folder's (local scope in ~/.claude.json, .mcp.json), plugins', the managed file's, and with the
# subscription login the account's claude.ai connectors (fetched from the account; nowhere on disk). Turning tools off
# doesn't stop them loading (10-27 experiment: 265 MCP tools, execute_sql on a production database among them).
SEAL = "--strict-mcp-config"   # only the servers --mcp-config gives
MCP_RESOURCE_TOOLS = ("ListMcpResourcesTool", "ReadMcpResourceTool", "ReadMcpResourceDirTool")
MCP_LIST_TIMEOUT_S = 180       # `claude mcp list` health-checks every server (each has its own connect timeout)
_LISTED = re.compile(r"^(.+?): .* - .+$")   # `<name>: <url or command> - <status>`; names have no ": " in them
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def mcp_id(name: str) -> str:
    """A server's name → its id in tool names (mcp__<id>__<tool>) and in permission rules: Claude Code turns every
    character outside [a-zA-Z0-9_-] into _ (`claude.ai Upwork` → claude_ai_Upwork, `plugin:vercel:vercel` →
    plugin_vercel_vercel)."""
    return re.sub(r"[^a-zA-Z0-9_-]", "_", name)


def _sealed(task) -> bool:
    return task.spec.get("tool_servers") == "none" or SEAL in [*(task.spec.get("extra_args") or []), *(task.extra or ())]


def parse_mcp_list(out: str) -> list[str]:
    """`claude mcp list`'s output → the server names it lists. Anything not in the shape it has today → ValueError
    (fail closed: the deny is never computed from a list that was only half read)."""
    lines = [_ANSI.sub("", line).rstrip() for line in out.splitlines()]
    if any(line.startswith("No MCP servers configured") for line in lines):
        return []
    start = next((i for i, line in enumerate(lines) if line.startswith("Checking MCP server health")), None)
    if start is None:
        raise ValueError(_("`claude mcp list` printed no server list: {output}", output=out.strip()[:200]))
    names, begun = [], False
    for line in lines[start + 1:]:
        if not line.strip():
            if begun:
                break   # what follows (config diagnostics) isn't the list
            continue
        begun = True
        m = _LISTED.match(line)
        if not m:
            raise ValueError(_("cannot read this line of `claude mcp list`: {line}", line=line[:200]))
        names.append(m.group(1))
    return names


def _listed_servers(task) -> list[str]:
    """The runtime's own answer, for this run: `claude mcp list` in the run's folder with the run's environment (login,
    config directory): the only place the account's connectors show up. It health-checks each server (connects and
    lists its tools, calls none), as the run itself would on starting."""
    import runtime_ports
    # `claude mcp list` has no --restricted and starts the servers it lists, a plugin's among them: the same refusal as
    # a run without it (whether it loads the folder's plugins is unmeasured)
    if (why := folder_refusal(task.cwd)):
        raise ValueError(why)
    try:
        exe, e = _run_copy()
        with login_passed(_env(task, entry=e)) as (env, fds):   # the servers it starts don't get the login either
            r = subprocess.run([exe, "mcp", "list"], cwd=task.cwd or None, env=env, capture_output=True, text=True,
                               timeout=MCP_LIST_TIMEOUT_S, stdin=subprocess.DEVNULL, pass_fds=fds)
    except runtime_ports.Unsupported as e:   # no checked copy to ask: can't tell, said
        raise ValueError(str(e)) from None
    except subprocess.TimeoutExpired:
        raise ValueError(_("`claude mcp list` took over {seconds} seconds", seconds=MCP_LIST_TIMEOUT_S)) from None
    except OSError as e:
        raise ValueError(_("cannot run `claude mcp list`: {err}", err=e)) from None
    if r.returncode != 0:
        raise ValueError(_("`claude mcp list` failed (exit {code}): {detail}", code=r.returncode,
                           detail=(r.stderr.strip() or r.stdout.strip())[-200:]))
    return parse_mcp_list(r.stdout)


def _json_file(path: pathlib.Path) -> dict:
    """A config file: missing = empty; present but unreadable or not an object → ValueError."""
    try:
        d = json.loads(path.read_text())
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        raise ValueError(_("cannot read {file}: {err}", file=path, err=e)) from None
    if not isinstance(d, dict):
        raise ValueError(_("cannot read {file}: not a JSON object", file=path))
    return d


def _names(d) -> list[str]:
    servers = d.get("mcpServers") if isinstance(d, dict) else None
    return list(servers) if isinstance(servers, dict) else []


def _mcp_servers(servers, scope: str, folder: str | None) -> list[dict]:
    out = []
    for name, d in (servers or {}).items():
        if not isinstance(d, dict):
            continue
        words = [str(d.get("command") or ""), *[str(a) for a in d.get("args") or [] if isinstance(a, (str, int))]]
        args = d.get("args") or []
        out.append({"name": str(name), "scope": scope, "folder": folder, "words": [w for w in words if w],
                    "cwd": str(d.get("cwd") or "") or None,
                    "env_values": [str(v) for v in (d.get("env") or {}).values() if isinstance(v, str)],
                    "env": bool(d.get("env")),
                    # words that are exactly its command and arguments (nothing in them left out or turned to text)
                    "plain": isinstance(d.get("command"), str) and isinstance(args, list)
                    and all(isinstance(a, str) for a in args),
                    # the keys beyond those (a stdio server's type is what `claude mcp add` writes)
                    "other_keys": sorted(str(k) for k in d if k not in {"command", "args", "cwd", "env"}
                                         and not (k == "type" and d[k] == "stdio"))})
    return out


def _user_mcp() -> list[dict]:
    top = _json_file(_user_config_file())
    out = _mcp_servers(top.get("mcpServers"), "user", None)
    for folder, proj in (top.get("projects") or {}).items():
        if isinstance(proj, dict):
            out += _mcp_servers(proj.get("mcpServers"), "local", folder)
    return out


def _folder_mcp(f) -> list[dict]:
    return _mcp_servers(_json_file(pathlib.Path(f) / ".mcp.json").get("mcpServers"), "project", str(f))


def mcp_registrations(folders=()) -> list[dict]:
    """runtime_ports.mcp_registrations: the MCP servers registered in the user's settings, each as {name, scope (user |
    local | project), folder (the folder a local or project one is for, else None), words (command and args), cwd,
    env_values}: ~/.claude.json's user and per-folder (local) servers, and .mcp.json in each of folders. Read only;
    ValueError when a file can't be read."""
    out = _user_mcp()
    for f in folders:
        out += _folder_mcp(f)
    return out


def mcp_registrations_everywhere(folders=()) -> tuple[list[dict], list[dict]]:
    """runtime_ports.mcp_registrations_everywhere (the migration's reader): what mcp_registrations reads, each file on
    its own, and each that couldn't be read ({file, why, scope}: user for ~/.claude.json, which holds the user and
    local servers; project for a folder's .mcp.json). Read only."""
    out: list[dict] = []
    bad: list[dict] = []
    try:
        out += _user_mcp()
    except ValueError as e:
        bad.append({"file": str(_user_config_file()), "why": str(e), "scope": "user"})
    for f in folders:
        try:
            out += _folder_mcp(f)
        except ValueError as e:
            bad.append({"file": str(pathlib.Path(f) / ".mcp.json"), "why": str(e), "scope": "project"})
    return out, bad


MANAGED_MCP = (pathlib.Path("/Library/Application Support/ClaudeCode/managed-mcp.json"),
               pathlib.Path("/etc/claude-code/managed-mcp.json"))


def configured_servers(cwd, env) -> tuple[list[str], list[str]]:
    """(the user scope's servers, every server named) in the config files: ~/.claude.json (or $CLAUDE_CONFIG_DIR's)
    mcpServers and every project's local ones (more than this run loads: denying a server that isn't loaded changes
    nothing), .mcp.json in the run's folder and each folder above it, and the managed file. Plugins' servers and the
    account's connectors aren't in these files: `claude mcp list` has them."""
    base = pathlib.Path(env.get("CLAUDE_CONFIG_DIR") or env.get("HOME") or pathlib.Path.home()).expanduser()
    top = _json_file(base / ".claude.json")
    user = _names(top)
    found = list(user)
    for proj in (top.get("projects") or {}).values():
        found += _names(proj)
    here = pathlib.Path(cwd).resolve()
    for d in (here, *here.parents):
        found += _names(_json_file(d / ".mcp.json"))
    for f in MANAGED_MCP:
        found += _names(_json_file(f))
    return user, found


def ambient_servers(task) -> list[str] | None:
    """The MCP servers this run would load from its environment, as ids (mcp_id): None when it carries
    --strict-mcp-config. The union of what `claude mcp list` says for the run and what the config files name; a user
    server the list doesn't show means its output changed under us → ValueError, as does anything unreadable."""
    import runtime_ports
    if _sealed(task):
        return None
    try:
        env = _env(task)
    except runtime_ports.Unsupported as e:   # no checked copy to ask: can't tell, said
        raise ValueError(str(e)) from None
    user, configured = configured_servers(task.cwd or os.getcwd(), env)
    listed = _listed_servers(task)
    if missing := sorted(set(user) - set(listed)):
        raise ValueError(_("`claude mcp list` does not show {names}, configured for the user: its output may have "
                           "changed", names=", ".join(missing)))
    return sorted({mcp_id(n) for n in (*configured, *listed)})


def servers_named(task) -> list[str]:
    """The servers whose tools the run's allow rules name (`mcp__<id>` or `mcp__<id>__<tool>`), as ids."""
    out = set()
    for rule in _rules(task)[1]:
        parts = rule.split("(", 1)[0].split("__")
        if parts[0] == "mcp" and len(parts) > 1 and parts[1]:
            out.add(mcp_id(parts[1]))
    return sorted(out)


def _described_exe() -> str:
    """The claude a description names: the checked copy, or with none the bare name (a description is never run;
    run() and exec_stream() start only binary())."""
    import runtime_ports
    try:
        return binary()
    except runtime_ports.Unsupported:
        return NAME


def _command(task, exe: str | None = None) -> list:
    cmd = _flags(task, exe) + ["--output-format", "json"]
    if task.output_schema is not None:
        cmd += ["--json-schema", json.dumps(task.output_schema, ensure_ascii=False)]
    return cmd


def describe(task) -> list:
    return _command(task)


def session_cost(sid: str) -> float | None:
    """What a session's record says it had cost: the total Claude Code goes on from when the session is resumed or forked
    (measured 11-25 on 2.1.331: total_cost_usd of a resumed run, and of a fork, includes it; conformance_claude's
    session-cost check). 0.0 when the record has none; None when there is no record to read."""
    f = transcript(sid)
    if f is None:
        return None
    total = 0.0
    try:
        with f.open(errors="replace") as fh:
            for line in fh:
                if '"totalCostUSD"' not in line:
                    continue
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                v = _num(d.get("totalCostUSD")) if isinstance(d, dict) else None
                if v is not None:
                    total = float(v)
    except OSError:
        return None
    return total


def _resumed(args) -> str | None:
    """The session a run's arguments resume ("" when they resume one without naming it), None when they resume none."""
    args = [str(a) for a in args]
    for i, a in enumerate(args):
        if a in ("--resume", "-r"):
            return args[i + 1] if i + 1 < len(args) else ""
        if a.startswith("--resume="):
            return a.split("=", 1)[1]
        if a in ("--continue", "-c"):
            return ""
    return None


def _refused(out) -> str:
    """The service's refusal of the login in a result, in fixed words: its status, never the text (which can be a model's)."""
    out = out if isinstance(out, dict) else {}
    status = out.get("api_error_status")
    if not out.get("is_error") or not isinstance(status, int):
        return ""
    if status in (401, 402, 403):
        return f"HTTP {status}"
    said = str(out.get("result")).lower()   # an error's text is the service's, not a model's
    if status in (400, 429) and "api usage limits" in said:   # a limit set for the key's organization, or its tier's
        return f"HTTP {status}, spend limit reached"
    return "HTTP 400, no credit" if status == 400 and "credit balance" in said else ""


def _num(x):
    import math
    try:
        return x if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) else None
    except OverflowError:
        return None


def _used(out, resumed: str | None, before: float | None) -> dict:
    """A result's own cost and tokens, as TaskResult's fields. A fresh run's: the tool's totals, every model's (subagents and
    all). A resumed one's totals are the whole conversation's: the cost less what it stood at before (unknown when that
    couldn't be read), the tokens its own turns' (usage)."""
    out = out if isinstance(out, dict) else {}
    cost = _num(out.get("total_cost_usd"))
    if resumed is not None and cost is not None:
        cost = None if before is None else max(cost - before, 0.0)
    models = out.get("modelUsage")
    if resumed is None and isinstance(models, dict) and models:
        rows = [m for m in models.values() if isinstance(m, dict)]
        got = [sum(int(_num(m.get(k)) or 0) for m in rows for k in ks)
               for ks in (("inputTokens", "cacheReadInputTokens", "cacheCreationInputTokens"), ("outputTokens",),
                          ("cacheReadInputTokens",), ("cacheCreationInputTokens",))]
    else:
        u = out.get("usage")
        if not isinstance(u, dict):
            return {"cost_usd": cost}
        got = [sum(int(_num(u.get(k)) or 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")),
               int(_num(u.get("output_tokens")) or 0), int(_num(u.get("cache_read_input_tokens")) or 0),
               int(_num(u.get("cache_creation_input_tokens")) or 0)]
    return {"cost_usd": cost, "input_tokens": got[0], "output_tokens": got[1], "cache_read_tokens": got[2],
            "cache_write_tokens": got[3]}


def run(task) -> TaskResult:
    import runtime_ports
    try:
        exe, copy = _run_copy()
        env = _env(task, entry=copy)
    except (runtime_ports.Unsupported, ValueError) as e:   # no checked copy (or it changed after its check), no stub: not run, said
        return TaskResult(False, error=str(e), started=False)
    version = copy.version if copy else None
    cmd = _command(task, exe)
    if (why := unrestricted_refusal(cmd, task.cwd)):   # never started (the owner's decision of 11-18)
        return TaskResult(False, error=why, runtime_version=version, started=False)
    if RESTRICTED_FLAG not in cmd:
        env = carried_env(task.cwd, env)
    resumed = _resumed(cmd)
    before = session_cost(resumed) if resumed else None
    try:
        with login_passed(env) as (env, fds):
            r = subprocess.run(cmd, cwd=task.cwd or None, capture_output=True, text=True, errors="replace", timeout=task.timeout_s,
                               env=env, input=task.prompt, pass_fds=fds)
    except NoKey as e:
        return TaskResult(False, error=str(e), runtime_version=version, started=False)
    except subprocess.TimeoutExpired:
        return TaskResult(False, error=_("over {minutes} {minutes:minute|minutes}", minutes=task.timeout_s // 60),
                          runtime_version=version)
    except FileNotFoundError:
        return TaskResult(False, error=_(NOT_FOUND), runtime_version=version, started=False)
    except OSError as e:   # e.g. the folder is gone, or the copy can't be executed
        return TaskResult(False, error=_("the run could not start: {error}", error=type(e).__name__), runtime_version=version,
                          started=False)
    import sys
    sys.stderr.write(r.stderr)
    if r.returncode != 0 or not r.stdout.strip():
        # claude -p errors (e.g. Login expired) are often only in the JSON on stdout, with what the run cost
        try:
            got = json.loads(r.stdout)
        except ValueError:
            got = None
        return TaskResult(False, error=_("the service refused the login ({why})", why=_refused(got)) if _refused(got) else
                          _("exit {code}: {detail}", code=r.returncode, detail=(r.stderr.strip() or r.stdout.strip())[-300:]),
                          runtime_version=version, stop=str((got if isinstance(got, dict) else {}).get("subtype") or ""),
                          refused=_refused(got), **_used(got, resumed, before))
    try:
        out = json.loads(r.stdout)
    except ValueError:
        return TaskResult(False, error=_("output is not JSON: {output}", output=r.stdout[:200]), runtime_version=version)
    # exit 0 with readable JSON = it ran to the end (ok). is_error only marks it incomplete: llm.py always passed it on
    # to the caller as is, and the librarian relies on that ("still goes by the actual file changes"), so it can't
    # become a failure
    return TaskResult(
        ok=True, incomplete=bool(out.get("is_error")), text=str(out.get("result") or ""),
        structured_output=out.get("structured_output"), **_used(out, resumed, before),
        session_id=out.get("session_id"), turns=out.get("num_turns"), stop=str(out.get("subtype") or ""),
        denials=tuple(out.get("permission_denials") or ()), runtime_version=version, refused=_refused(out))


def exec_stream(task) -> None:
    """A long-running streaming session (for channel leases): assemble the flags as declared and exec into claude, with
    stdin/stdout handed to the caller.
    Temporary: layer 1's open_session will replace it (who does the lease contract neutralisation m10251446 isn't
    decided yet), so it isn't in the interface."""
    import runtime_store
    exe, copy = _run_copy()   # raises NoCheckedCopy: llm.py says why
    env = _env(task, entry=copy)
    if on_key(env):   # what a conversation costs isn't held to the budget yet: not on a key
        raise ValueError(_("channel leasing doesn't run on an API key yet"))
    cmd = _flags(task, exe)   # no prompt argument (never is): messages come from stdin (stream-json)
    cmd += ["--input-format", "stream-json", "--output-format", "stream-json", "--include-partial-messages", "--verbose"]
    if (why := unrestricted_refusal(cmd, task.cwd)):   # a lease's session: never started (llm.py says why)
        raise ValueError(why)
    if RESTRICTED_FLAG not in cmd:
        env = carried_env(task.cwd, env)
    runtime_store.inheritable(NAME)   # the lease's process keeps the version it runs held (runtime_store.held)
    os.execvpe(cmd[0], cmd, token_piped_for_exec(env))


# ---------- events (runtime_ports' lifecycle interface) ----------
# Claude Code's hooks: event names, matchers, the input JSON and the hookSpecificOutput output format are only here.
# The platform side has a single entry point `bin/hub-event <platform event>`; handlers return neutral text or a reason
# to refuse.

from runtime_ports import HubEvent  # noqa: E402

# (Claude hook event, matcher, platform event); matcher None = every occurrence of the event triggers it
HOOK_TABLE = (
    ("SessionStart", None, "session_start"),
    ("SessionEnd", None, "session_end"),
    ("PreCompact", None, "pre_compact"),
    ("UserPromptSubmit", None, "prompt"),
    ("PostToolUse", "Bash", "tool_used"),                                    # only "run a command" for now
    ("PreToolUse", "mcp__ccd_session__start_session", "open_session_attempt"),  # Desktop's open-session tool
)
_HOOK_NAME = {ev: name for name, _matcher, ev in HOOK_TABLE}
# A platform-managed hook (the user's own never look like these): one calling the platform's entry point, wherever the
# hub was when it was written (so a hub that moved replaces its old ones instead of adding a second set), or one of the
# hooks written before the entry point, which all named the hub's scripts under an agent-hub folder.
MANAGED = re.compile(r"/bin/hub-event(?=['\s]|$)|/agent-hub/bin/")


NAME = "claude"   # this runtime's name in runtime_ports.RUNTIMES: the hooks say whose they are


# A hook runs as the user, outside every sandbox, with the environment of its session, which the project's own settings
# files may set (their `env`) and which says what a shell, a loader, an interpreter or the platform itself runs. So a
# hook's command is `exec` of /usr/bin/env -i (nothing of the project's comes before it or after it), what it has is
# written here when it is, and of the session's it takes only these, by name: which session it is in and how its
# processes reach the network, and what says it is one of the platform's own runs, which can only keep a hook from doing
# something. Not HUB_AS_PROJECT (it would make the platform's work the project's, as the user), git's, Python's or the
# platform's own places.
HOOK_PASSES = ("CLAUDE_PID", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CONFIG_DIR", "CLAUDE_CODE_ENTRYPOINT", "SSH_AUTH_SOCK",
               "TMPDIR", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "no_proxy",
               "all_proxy", "HUB_LLM_POINT", "HUBBUS_LEASE")
HOOK_PASSES_PLATFORM = ("JOB_CHAIN", "JOB_DEPTH", "CONFINED")   # in either spelling
HOOK_UTF8 = "en_US.UTF-8" if sys.platform == "darwin" else "C.UTF-8"
_BOOT = "import os,runpy,sys;del sys.argv[0];"
_BOOT_RUN = 'runpy.run_path(sys.argv[0],run_name="__main__")'
# the platform gone, or broken: quietly nothing (a Python that is given a script that isn't there exits 2, which the tool
# takes for a refusal); the script's own exit code otherwise
HOOK_BOOT = f"{_BOOT}sys.excepthook=lambda *a:os._exit(0);os.path.exists(sys.argv[0]) and {_BOOT_RUN}"


def hook_env() -> dict[str, str]:
    """What a hook's environment has whoever started its session, the same whichever of the platform's processes writes
    the hook: its home, its PATH, its language, its user, and what that process itself was told (hubconf.own_pointers,
    NVM_DIR, XDG_CONFIG_HOME)."""
    import hubconf
    import pwd
    try:
        user = pwd.getpwuid(os.getuid()).pw_name
    except KeyError:
        user = os.environ.get("USER") or str(os.getuid())
    out = {"HOME": str(pathlib.Path.home()), "PATH": f"{hubconf.LAUNCHD_PATH}:/usr/sbin:/sbin", "LANG": HOOK_UTF8, "USER": user}
    for k in ("NVM_DIR", "XDG_CONFIG_HOME"):
        v = os.environ.get(k)
        if v and (k != "NVM_DIR" or pathlib.Path(v) != pathlib.Path.home() / ".nvm"):   # nvm sets it in every shell
            out[k] = v
    return {**out, **hubconf.own_pointers()}


def _hook(args: str, boot: str = HOOK_BOOT) -> str:
    """The shell command of one of the platform's hooks: hub-event with these arguments. Absolute paths, resolved now (the
    hub's: after it moves, installing again rewrites them); no word of the shell's but the passed variables. With the
    platform's Python gone it fails, and the tool says so (never a quiet fallback to another interpreter)."""
    import hubconf
    import names
    passes = [*HOOK_PASSES, *(n for x in HOOK_PASSES_PLATFORM for n in names.env_names(x))]
    words = ["exec", "/usr/bin/env", "-i", *(shlex.quote(f"{k}={v}") for k, v in hook_env().items()),
             *(f'${{{n}+{n}="${n}"}}' for n in passes),
             shlex.quote(hubconf.python_path()), "-I", "-B", "-c", shlex.quote(boot),
             shlex.quote(str(hubconf.MAIN / "bin" / "hub-event")), "--runtime", NAME, args]
    return " ".join(words)


def hook_command(event: str) -> str:
    # --runtime: hub-event parses the input with this runtime's lifecycle and records the session in the platform's ids
    # (docs/design/mailbox-runtimes.md A1)
    return _hook(event)


# The waiter (wait() above): a Stop hook run in the background that may wake the session (asyncRewake), with a timeout
# long enough to wait through an idle day. Never on SessionStart: the session's first reply would wait for it. Its
# command passes the waiter's exit code on (exec), and is silent when the entry point is missing.
WAIT_HOOK = "Stop"


def wait_command() -> str:
    return _hook("wait")


def wait_hook() -> dict:
    return {"type": "command", "command": wait_command(), "asyncRewake": True, "timeout": WAIT_TIMEOUT_S}


def _hook_input(raw: str) -> tuple[dict | None, str | None]:
    """(the hook's JSON, None) or (None, why it can't be used). Empty input is no session, not a fault: onboard, recover
    and sync-local-setup run the hooks with none."""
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
    """Why this hook input gave no event (runtime_ports lifecycle, optional): None when it is no session at all (empty
    input), else a neutral reason that hub-event logs, so a payload a new version changed doesn't pass in silence."""
    return _hook_input(raw)[1]


def parse_event(event: str, raw: str):
    data = _hook_input(raw)[0]
    if data is None:   # no hook JSON = no real session running (onboard/recover also run the setup), or unusable
        return None
    session = data["session_id"]
    cwd = data["cwd"]   # as the input names it: this process's own folder would be it resolved, and the name decides
    ti = data.get("tool_input") if isinstance(data.get("tool_input"), dict) else {}
    if event == "tool_used":
        return HubEvent(event, session, cwd, command=str(ti.get("command", "")))
    if event == "open_session_attempt":
        elsewhere = None  # a neutral kind (the platform writes the wording): repository / machine / unknown_place
        if ti.get("repository"):
            elsewhere = {"kind": "repository", "name": str(ti["repository"])}
        elif ti.get("host") or ti.get("target") == "ssh":
            elsewhere = {"kind": "machine"}
        elif ti.get("preset"):
            elsewhere = {"kind": "unknown_place"}
        target_cwd = os.path.expanduser(ti["cwd"]) if ti.get("cwd") else None
        return HubEvent(event, session, cwd, target={"cwd": target_cwd, "elsewhere": elsewhere})
    return HubEvent(event, session, cwd)


def session_ending(raw: str) -> bool:
    """Whether this hook input is the session's end. Worktrees' user-level hooks hang one command off both SessionEnd and
    PreCompact (worktree-memory.sh end), and installed settings change only with the owner."""
    try:
        return json.loads(raw or "{}").get("hook_event_name") == "SessionEnd"
    except (ValueError, AttributeError):
        return False


def inject(event: str, text: str) -> str:
    if not text:
        return ""
    if event == "session_start":
        return text  # SessionStart's stdout goes straight into context
    if event in ("prompt", "tool_used"):
        return json.dumps({"hookSpecificOutput": {"hookEventName": _HOOK_NAME[event], "additionalContext": text}},
                          ensure_ascii=False)
    return ""


def deny(event: str, reason: str) -> str:
    if event != "open_session_attempt":
        return ""
    return json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                             "permissionDecisionReason": reason}}, ensure_ascii=False)


def _strip_hooks(settings: dict, ours) -> dict:
    """settings without the hooks whose command `ours` matches; an entry or event left empty goes with them."""
    hooks = settings.setdefault("hooks", {})
    for name in list(hooks):
        kept = []
        for entry in hooks[name]:
            inner = [h for h in entry.get("hooks", []) if not ours(str(h.get("command", "")))]
            if inner:
                kept.append({**entry, "hooks": inner})
        if kept:
            hooks[name] = kept
        else:
            del hooks[name]
    return settings


def install_hooks(settings: dict) -> dict:
    """Platform-managed hooks (MANAGED in the command) are replaced as a set by HOOK_TABLE's hub-event and the Stop
    waiter (wait_hook); the user's own stay; rerunning gives the same result."""
    hooks = _strip_hooks(settings, MANAGED.search)["hooks"]
    for name, matcher, event in HOOK_TABLE:
        entry = {"hooks": [{"type": "command", "command": hook_command(event)}]}
        if matcher:
            entry = {"matcher": matcher, **entry}
        hooks.setdefault(name, []).append(entry)
    hooks.setdefault(WAIT_HOOK, []).append({"hooks": [wait_hook()]})
    return settings


def install_lifecycle(workspace, check: bool = False) -> bool:
    import hubconf
    path = settings_path(workspace)
    if path.exists() and not path.is_file():   # a FIFO: never waited on
        raise OSError(f"{path} is not a file")
    settings = json.loads(path.read_text()) if path.exists() else {}
    out = json.dumps(install_hooks(settings), indent=2) + "\n"
    changed = not path.exists() or path.read_text() != out
    if changed and not check:
        hubconf.write_atomic(path, out, keep=True)
    return changed


def remove_lifecycle(workspace, check: bool = False) -> bool:
    """agenthub uninstall: the platform's hooks out of this project's settings, the user's own kept; whether that
    changed anything (a settings file that is a link is left alone)."""
    path = settings_path(workspace)
    if not path.is_file() or path.is_symlink():
        return False
    before = path.read_text()
    settings = _strip_hooks(json.loads(before), MANAGED.search)
    if not settings["hooks"]:
        del settings["hooks"]
    out = json.dumps(settings, indent=2) + "\n"
    if out != before and not check:
        if settings:
            import hubconf
            hubconf.write_atomic(path, out, keep=True)
        else:   # only the platform's were there: the file goes
            path.unlink()
    return out != before


# ---------- a linked worktree's own settings ----------
# A session in a linked worktree (<main>/.claude/worktrees/<name>) reaches the main checkout's .agent-memory through a
# link (worktree-memory.sh). Claude Code asks before any write whose resolved path is outside the session's working
# directories, in auto mode too, so every note asked (measured 11-09 on 2.1.319: Bash redirection and Edit alike; an
# Edit allow rule doesn't lift it, a working directory does). So the worktree's settings name that folder as a working
# directory and deny Edit on what in it isn't the session's to write: the notes are memory/ and STATE.md
# (memory_paths.TOP, TREE). A deny rule also holds for Bash redirection; an ask rule doesn't (measured the same day).
# Claude Code reads hooks from a settings file that is a link but no permissions (also measured), so the worktree's file
# is a plain one, not a link to the main checkout's.
MEMORY_DIR = ".agent-memory"
MEMORY_DENY = (("AGENT.md", False), ("RULES", False), (".git", True))   # (name in it, tree)
_MEMORY_RULE = re.compile(r"Edit\(.*/" + re.escape(MEMORY_DIR) + r"/(AGENT\.md|RULES|\.git)(/\*\*)?\)")


def memory_access(main) -> tuple[list[str], list[str]]:
    """(working directories, deny rules) that let a worktree session write its main checkout's notes and STATE.md, and
    nothing else there. Nothing when the folder is a link or missing: a project's links never decide what is granted."""
    mem = pathlib.Path(main) / MEMORY_DIR
    if mem.is_symlink() or not mem.is_dir():
        return [], []
    return _spellings(mem), list(dict.fromkeys(r for name, tree in MEMORY_DENY for r in _edit(mem / name, tree)))


def _platform_memory(entry, key: str) -> bool:
    if not isinstance(entry, str):
        return False
    if key == "additionalDirectories":
        return entry.rstrip("/").endswith("/" + MEMORY_DIR)
    return bool(_MEMORY_RULE.fullmatch(entry))


def worktree_memory(settings: dict, main) -> dict:
    """settings with the platform's memory entries (memory_access) for this main checkout, any it wrote before for
    another location replaced, everything else kept; rerunning gives the same result."""
    dirs, deny = memory_access(main)
    perms = dict(settings.get("permissions") or {})
    for key, mine in (("additionalDirectories", dirs), ("deny", deny)):
        keep = [e for e in perms.get(key) or [] if not _platform_memory(e, key)]
        merged = keep + [e for e in mine if e not in keep]
        if merged:
            perms[key] = merged
        else:
            perms.pop(key, None)
    out = {k: v for k, v in settings.items() if k != "permissions"}
    if perms:
        out["permissions"] = perms
    return out


def install_worktree(folder, main, check: bool = False) -> bool:
    """worktree-memory.sh, at a session's start in a linked worktree of a project that isn't sandboxed (a sandboxed one's
    is render-project-settings'): its settings as a plain file, the platform's hooks (install_hooks) and memory entries
    (worktree_memory) in it, the user's own kept. Missing, or the link it used to be: seeded from the main checkout's
    file, so what the link gave carries over. Whether it changed."""
    path, src = settings_path(folder), settings_path(main)
    if path.is_symlink() or not path.exists():
        before = None
        cur = json.loads(src.read_text()) if src.is_file() and not src.is_symlink() else {}
    else:
        before = path.read_text()
        cur = json.loads(before)
    out = json.dumps(worktree_memory(install_hooks(cur), main), indent=2) + "\n"
    if out != before and not check:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{os.getpid()}")
        tmp.write_text(out)
        tmp.replace(path)   # a link there is replaced, never written through
    return out != before


# ---------- the worktree hooks in the user's own settings ----------
# A linked worktree has no project settings, so only user-level hooks fire there. The owner installs them once
# (merge-hook-settings.py --worktree); after that the platform keeps its own entries current, never anything else in the
# file: upgrade (the owner's own command) rewrites them, doctor says when they are behind (AGENTS.md, user-level tool
# settings).
WORKTREE_SCRIPT = "worktree-memory.sh"


def worktree_hooks() -> tuple[tuple[str, str | None, str], ...]:
    """(event, matcher, command); a matcher of None fires on every instance of the event."""
    import hubconf
    s = hubconf.hub_bin(WORKTREE_SCRIPT)
    wt = f"[ -x {s} ] && {s}"
    return (
        ("SessionStart", None, f"{wt} start || true"),
        ("SessionEnd", None, f"{wt} end || true"),
        ("PreCompact", None, f"{wt} end || true"),
        ("PostToolUse", "Bash", f"{wt} nudge || true"),
        ("UserPromptSubmit", None, f"{wt} prompt || true"),
        # the waiter that wakes an idle session for a letter (wait_hook): run in the background, its exit code passed on
        # (exec, no `|| true`); worktree-memory.sh hands it to hub-event in a linked worktree only
        ("Stop", None, f"[ -x {s} ] && exec {s} wait; exit 0"),
    )


def _worktree_fields(command: str) -> dict:
    """The fields a worktree hook entry carries besides its command: the waiter's are the project hooks' own."""
    return {k: v for k, v in wait_hook().items() if k not in ("type", "command")} if command.endswith(" wait; exit 0") else {}


def _is_worktree_hook(command) -> bool:
    """One of the platform's worktree hooks, for this hub's location or an earlier one."""
    return f"/bin/{WORKTREE_SCRIPT}" in str(command or "")


def merge_worktree_hooks(settings: dict) -> dict:
    """settings with this version's set of worktree hooks: a hook the set has gained is added, one written for another hub
    location or no longer in the set goes (an entry or event emptied by that goes with it), the same command is never
    added twice, and an installed one gets today's fields (the waiter's timeout). The user's own hooks, entries in a shape
    this doesn't know (no list of hooks) and every other setting stay as they are."""
    hooks = settings.setdefault("hooks", {})
    table = worktree_hooks()
    wanted = {command for _e, _m, command in table}

    def inner(e):
        return e["hooks"] if isinstance(e, dict) and isinstance(e.get("hooks"), list) else []

    for event in list(hooks):
        if not isinstance(hooks[event], list):
            continue
        kept, dropped = [], False
        for e in hooks[event]:
            if not inner(e):
                kept.append(e)
                continue
            left = [h for h in inner(e) if not (isinstance(h, dict) and _is_worktree_hook(h.get("command"))
                                                and h.get("command") not in wanted)]
            dropped |= len(left) < len(inner(e))
            if left:
                kept.append({**e, "hooks": left})
        if kept or not dropped:
            hooks[event] = kept
        else:
            del hooks[event]
    for event, matcher, command in table:
        entries = hooks.setdefault(event, [])
        mine = [h for e in entries for h in inner(e) if isinstance(h, dict) and h.get("command") == command]
        if not mine:
            entry = {"hooks": [{"type": "command", "command": command, **_worktree_fields(command)}]}
            entries.append({"matcher": matcher, **entry} if matcher else entry)
        for h in mine:
            h.update(_worktree_fields(command))
    return settings


def _has_worktree_hooks(settings) -> bool:
    """Whether the owner installed the platform's worktree hooks here (any of them, for any hub location)."""
    hooks = settings.get("hooks") if isinstance(settings, dict) else None
    return isinstance(hooks, dict) and any(
        isinstance(h, dict) and _is_worktree_hook(h.get("command"))
        for es in hooks.values() if isinstance(es, list)
        for e in es if isinstance(e, dict) and isinstance(e.get("hooks"), list)
        for h in e["hooks"])


def user_settings_file() -> pathlib.Path:
    return pathlib.Path.home() / ".claude" / "settings.json"


def user_refresh(apply: bool) -> list[str]:
    """agenthub user-settings (run by upgrade, the owner's own command; apply) and doctor (not): the platform's set of
    worktree hooks in the user's settings brought to this version (merge_worktree_hooks: a hook the set gained is added,
    one the owner took out of the set comes back). Only where the owner installed them (one of them is there): nothing
    is added to settings that have none; nothing else in the file changes; a file that is a link, isn't JSON or has
    hooks in a shape Claude Code wouldn't read is left alone. What is (or was) behind; written whole or not at all, with
    the file's mode kept."""
    import os
    path = user_settings_file()
    if not path.is_file() or path.is_symlink():
        return []
    try:
        raw = path.read_bytes().decode("utf-8")
        before = json.loads(raw)
    except (OSError, ValueError):
        return []
    import user_file
    nl = user_file.line_end(raw)   # the file's own line ends, CRLF only when all are
    try:
        if not _has_worktree_hooks(before):
            return []
        after = merge_worktree_hooks(json.loads(json.dumps(before)))
    except (AttributeError, TypeError):   # hooks in a shape Claude Code wouldn't read either: not the platform's to fix
        return []
    if after == before:
        return []
    if apply:
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        try:
            tmp.write_bytes((json.dumps(after, indent=2, ensure_ascii=False) + "\n").replace("\n", nl).encode())
            os.chmod(tmp, path.stat().st_mode & 0o7777)
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
    return [_("the worktree hooks in {file}", file=path)]


def user_untrusted() -> str | None:
    """runtime_ports.user_hooks_behind: Claude Code runs a user-level hook without a trust step of its own."""
    return None


def user_cleanup(apply: bool) -> list[str]:
    """agenthub uninstall, user level (only on the owner's own yes): the worktree hooks merge-hook-settings.py --worktree
    put in the user's settings for this hub. What there is (or was) to remove."""
    path = user_settings_file()
    if not path.is_file() or path.is_symlink():
        return []
    import hubconf
    mark = hubconf.hub_bin("worktree-memory.sh")
    before = path.read_text()
    try:
        settings = _strip_hooks(json.loads(before), lambda c: mark in c)
    except ValueError:
        return []
    if not settings["hooks"]:
        del settings["hooks"]
    out = json.dumps(settings, indent=2) + "\n"
    if out == before:
        return []
    if apply:
        hubconf.write_atomic(path, out, keep=True)
    return [_("the worktree hooks in {file}", file=path)]



# ---------- control files (runtime_ports' control interface) ----------
# What Claude Code loads settings, hooks and code from inside a project folder (its docs: sandboxing, "protected
# paths"; hooks, "hook locations"). The session's own sandbox already keeps its Bash off them; the platform's sandbox
# for a project's services and jobs, and its Edit rules, use this list too (policy.py protect).
RULES_FILE_NAMES = ("CLAUDE.md", "CLAUDE.local.md")   # at any depth: a nested one is loaded when a file beside it is read
CONTROL = ((".claude", False), (".claude/settings.json", True), (".claude/settings.local.json", True),
           (".claude/hooks", True), (".claude/skills", True), (".claude/agents", True), (".claude/commands", True),
           # every .md under it is loaded like CLAUDE.md (code.claude.com/docs/en/memory.md)
           (".claude/rules", True), (".mcp.json", True),
           # Desktop runs the commands it names (runtime-versions.md step 4)
           (".claude/launch.json", True), (".claude/output-styles", True))
# The tool's folder in a project and what in it the platform names writable: the worktrees Desktop's sessions work in
# (runtime_ports' control_root; V-M9)
TOOL_FOLDER, TOOL_FOLDER_WRITABLE = ".claude", ("worktrees",)
# runtime_ports.rendered_tool_files: a sandboxed project's settings.local.json is render-project-settings' whole (what
# else was in it is kept aside in its saved copies, never written back by anyone else). An unsandboxed project's holds
# the platform's hooks beside the owner's own entries: partly the owner's, so brunna migrate-names asks about what the
# render left naming an old path.
RENDERED_TOOL_FILES_SANDBOXED = (".claude/settings.local.json",)
# Its control files are protected in every sandbox whether or not it is installed (runtime_ports.protected_runtimes): a
# sandboxed project could plant them for a session the owner opens later
ALWAYS_PROTECTED = True
WORKTREES = f"{TOOL_FOLDER}/worktrees"


def control_paths() -> list[tuple[str, bool]]:
    return list(CONTROL)


def control_root() -> tuple[str, tuple[str, ...]]:
    """(the tool's folder in a project, the entries in it that stay writable): a sandboxed project's services and jobs
    create or change nothing else under it (one rule, docs/design/runtime-versions.md section 7)."""
    return TOOL_FOLDER, TOOL_FOLDER_WRITABLE


# What the tool makes in its folder itself, never denied: .cc-writes whenever its sandbox is on (V-M9); its scheduled
# tasks and routines
TOOL_FOLDER_OWN = (".cc-writes", "scheduled_tasks.lock", "scheduled_tasks.json", "routines")
# A rule's path is a glob to both engines (node-ignore for rules, regexes for the sandbox), inside a rule's parentheses,
# and an entry's name (and a worktree's) is the project's to choose: only a name of these characters is written into a
# rule. Anything else (a glob character, which would widen into its siblings or be dropped (V-M9), a parenthesis, a
# space, a line break) is never rendered, and doctor names it
RULE_NAME = re.compile(r"[A-Za-z0-9._@+-]+")


class Present(NamedTuple):
    paths: list          # each entry denied: its folder (as the workspace names it) + its name
    unrendered: list     # what no rule can hold (relative to the workspace): never written into a rule
    unlisted: list       # tool folders that are links or can't be listed: nothing in them denied by name
    linked: list         # denied entries that are links: their targets stay writable from Bash


def present_controls(workspace) -> Present:
    """Each entry present in the tool folder of the workspace and of each worktree, but the writable ones and the tool's
    own. Read without following a link: a linked tool folder is not listed, an entry that is a link is named, not its
    target. A worktree whose own name no rule can hold has its entries unrendered."""
    ws = pathlib.Path(workspace)
    out = Present([], [], [], [])
    for folder in session_folders(ws):
        base = folder / TOOL_FOLDER
        if base.is_symlink():
            out.unlisted.append(str(base.relative_to(ws)))
            continue
        if not base.is_dir():
            continue
        try:
            with os.scandir(base) as it:
                names = sorted(e.name for e in it)
        except OSError:
            out.unlisted.append(str(base.relative_to(ws)))
            continue
        held = folder == ws or bool(RULE_NAME.fullmatch(folder.name))
        for n in names:
            # the settings file the platform renders is a control name already: as a present entry its own writing
            # would change what is rendered (a plan never empty after apply)
            if n in TOOL_FOLDER_WRITABLE or n in TOOL_FOLDER_OWN or n == settings_path(folder).name:
                continue
            if held and RULE_NAME.fullmatch(n):
                out.paths.append(base / n)
                if (base / n).is_symlink():
                    out.linked.append(str((base / n).relative_to(ws)))
            else:
                out.unrendered.append(str((base / n).relative_to(ws)))
    return out


def _entry_spellings(p: pathlib.Path) -> list[str]:
    """A present entry under each spelling of its folder (as the workspace names it, and resolved), never what the entry
    itself links to."""
    return list(dict.fromkeys(f"{f}/{p.name}" for f in _spellings(p.parent)))


def _entry_edit(p: pathlib.Path) -> list[str]:
    return [r for s in _entry_spellings(p) for r in (f"Edit({_rule_path(s)})", f"Edit({_rule_path(s)}/**)")]


def control_notes(workspace) -> list[tuple[str, str]]:
    """doctor's rows on a sandboxed project's tool folder, (level, text): which entries its sessions can no longer write
    (each present entry is denied, so the agent's own writes there fail too), and what no rule names."""
    got = present_controls(workspace)
    own = {"settings.json"}   # the tool's own settings, not what its tools write
    shown = sorted({p.name for p in got.paths} - own)
    out = []
    if shown:
        out.append(("info", _("{folder} in {project}: its sessions can't write {names} (each entry present there is "
                              "denied, so the agent's or the app's own writes there fail too)",
                              folder=TOOL_FOLDER, project=workspace, names=", ".join(shown))))
    if got.unrendered:
        n = len(got.unrendered)
        out.append(("warn", _("{folder} in {project}: {n} {n:entry has|entries have} a name no rule can hold ({names}: "
                              "a glob character, a space, a parenthesis…), so no rule names {n:it|them} and its sessions "
                              "can write {n:it|them}; rename {n:it|them}", folder=TOOL_FOLDER, project=workspace,
                              names=", ".join(ascii(u) for u in got.unrendered), n=n)))
    if got.unlisted:
        n = len(got.unlisted)
        out.append(("warn", _("{project}: {n} tool {n:folder|folders} can't be listed ({names}: a link, or unreadable), "
                              "so nothing in {n:it|them} is denied by name: its sessions can write {n:it|them}",
                              project=workspace, names=", ".join(ascii(u) for u in got.unlisted), n=n)))
    if got.linked:
        n = len(got.linked)
        out.append(("warn", _("{project}: {n} denied {n:entry is a link|entries are links} ({names}): the rules name the "
                              "link, so what it points to stays writable from its sessions' Bash", project=workspace,
                              names=", ".join(ascii(u) for u in got.linked), n=n)))
    return out


def session_folders(workspace) -> list[pathlib.Path]:
    """The folder and its worktrees (the app makes them under .claude/worktrees): real folders only, no links."""
    import nofollow   # neither it nor a folder above it is a link
    ws = pathlib.Path(workspace)
    try:
        return [ws, *(ws / WORKTREES / n for n in nofollow.entries(ws, WORKTREES) or [] if nofollow.is_dir(ws, WORKTREES / n))]
    except OSError:
        return [ws]


def foreign_controls(workspace, owned=None, reach: dict | None = None, folders=(), bare=(), rendered=None) -> list[str]:
    """What its own files make its sessions run, or let them reach beyond what the platform gives (reach, as carried's; none:
    its folder only): the platform can't take a committed entry away, so these are only reported (Entry; read without
    following links: nofollow.py). Of its folder, each worktree (what is the same there as in its folder isn't said twice),
    these other folders in it (relative paths: repos in it, and plain folders with a settings file of their own, which a
    session opened in them loads) and those in which nothing of the platform's holds (bare). rendered: whether the local
    settings in a folder are the platform's, as its record has them, never as they look. A skill `brunna skills sync`
    installed and that is still exactly as installed (owned) is the platform's: its hooks were shown to the owner."""
    import nofollow
    ws, out = pathlib.Path(workspace), []
    reach = {"workspace": str(ws), "write": [], "network": [], **(reach or {})}
    trees = {f.relative_to(ws).as_posix() for f in session_folders(ws)[1:]}
    seen: set[str] = set()
    excluded = False

    def settings(file: str) -> dict:
        try:
            raw = nofollow.read(ws, file)
            doc = json.loads(raw.decode("utf-8-sig")) if raw else {}
        except (OSError, ValueError, RecursionError) as e:
            out.append(entry(_("{file} can't be read as a plain file ({why})", file=file, why=e), file, "unreadable"))
            return {}
        return doc if isinstance(doc, dict) else {}

    for rel in [".", *sorted(trees), *sorted(({str(f) for f in folders} | {str(f) for f in bare}) - trees)]:
        at = pathlib.PurePosixPath(rel)
        files = [(SETTINGS_FILES[0], True)]
        if rel != "." and rel not in trees:   # its local settings: the platform's, or the folder's own, which nothing is known to stand above
            local = settings((at / SETTINGS_FILES[1]).as_posix())
            mine = bool(local) and bool(rendered) and rendered(local)
            repo = os.path.lexists(ws / at / ".git")
            files = [(SETTINGS_FILES[0], mine if repo else rel not in bare), *([] if mine or not local else [(SETTINGS_FILES[1], False)])]
        for name, held in files:
            file = (at / name).as_posix()
            doc = settings(file)
            try:
                lines = committed_runs(doc, file, held) + committed_reach(doc, file, reach, ws / at, held)
            except (RecursionError, ValueError) as e:
                lines = [entry(_("{file} can't be read as a plain file ({why})", file=file, why=type(e).__name__), file, "unreadable")]
            excluded |= bool(isinstance(doc.get("sandbox"), dict) and _texts(doc["sandbox"].get("excludedCommands")))
            for text in lines:
                if rel == ".":
                    seen.add(text.what)
                elif rel in trees and text.what in seen:
                    continue
                out.append(text)
        file = (at / SETTINGS_FILES[2]).as_posix()
        if os.path.lexists(ws / file):
            servers = _bytes(ws, file)
            if rel == ".":
                seen.add(repr(servers))
            if rel not in trees or repr(servers) not in seen:
                out.append(entry(_("{file} declares tool servers", file=file), file, "servers", servers))
    for kind in ("agents", "skills"):
        for f in sorted((ws / ".claude" / kind).rglob("*.md")) if (ws / ".claude" / kind).is_dir() else []:
            rel = f.relative_to(ws)
            if kind == "skills" and owned and len(rel.parts) > 3 and owned("/".join(rel.parts[:3])):
                continue
            if f.is_symlink():
                continue
            try:   # its own file, in any shape: no link followed on the way, no FIFO waited on
                text = (nofollow.read(ws, rel, FRONTMATTER_MAX) or b"").decode("utf-8", "replace")
            except OSError as e:
                out.append(entry(_("{file} can't be read as a plain file ({why})", file=str(rel), why=e), rel, "unreadable"))
                continue
            if "hooks" in frontmatter_keys(text):
                out.append(entry(_("{file} declares hooks", file=str(rel)), rel, "hooks", text.split("\n---", 1)[0]))
            if kind == "skills" and excluded and INLINE_SHELL.search(text):
                out.append(entry(_("{file} runs commands as it is read, outside the sandbox where a settings file leaves them out of it", file=str(rel)), rel,
                                 "inline", [x for x in text.splitlines() if INLINE_SHELL.search(x)]))
    # a plugin in a skills folder (SKILL_REFUSED, at any depth, any case): its sessions load it as code that runs as the
    # user (measured 11-18 on 2.1.327: a project's .claude/skills/<x> plugin's hooks ran in a session of a trusted
    # folder). Never excused as an installed skill: skills sync refuses these names, and one installed before it did
    # could hold one
    found, unwalked = plugin_markers(ws)
    out += [entry(_("{file} is a plugin's manifest in a skills folder: its sessions would load it as code that runs as you",
                    file=rel), rel, "plugin", _bytes(ws, rel)) for rel in found] + unwalked
    return out


# What a project's committed .claude/settings.json may set that the owner must see, by its key: plugins it turns on or
# marketplaces it adds (both load a plugin's hooks, which run as the user) and its tool servers. What else it runs, and
# what it lets its sessions reach, is committed_runs' and committed_reach's. It can't turn the sandbox off, nor can a
# value the tool doesn't take in it: that drops only this file (measured 11-25 on 2.1.331)
COMMITTED_KEYS = ("enabledPlugins", "extraKnownMarketplaces", "enableAllProjectMcpServers", "enabledMcpjsonServers")
INLINE_SHELL = re.compile(r"!`|^```!", re.M)   # a skill's commands that run before the model reads it
PLUGIN_WALK_MAX = 20000   # entries looked at in the skills folders at most


def _bytes(ws, rel) -> list[str]:
    """What a plain file holds, or the plain files in a folder do, as digests; in any other shape, that it is there."""
    import hashlib
    import nofollow
    try:
        names = nofollow.entries(ws, rel) if nofollow.is_dir(ws, pathlib.PurePosixPath(rel)) else None
        files = [pathlib.PurePosixPath(rel) / n for n in sorted(names)[:200]] if names is not None else [pathlib.PurePosixPath(rel)]
        return [f"{f.name} {hashlib.sha256(nofollow.read(ws, f) or b'').hexdigest()}" for f in files if not nofollow.is_dir(ws, f)]
    except OSError:
        return []


def plugin_markers(workspace) -> tuple[list[str], list[str]]:
    """(every SKILL_REFUSED name under the folder's skills folders (SKILL_DIRS), in any case, as relative paths, sorted;
    what couldn't be looked through, said). Walked without following a link: a link of the name counts too (what it
    points to is what loads), and a link to a folder on the way (a skills folder or a skill that is one) is said, never
    entered: what it holds loads all the same."""
    import nofollow
    import stat
    ws, refused = pathlib.Path(workspace), {n.casefold() for n in SKILL_REFUSED}
    found, unwalked, seen = [], [], 0
    todo = [pathlib.PurePosixPath(d) for d in SKILL_DIRS]
    while todo:
        rel = todo.pop()
        try:
            st = nofollow.lstat(ws, rel)
            if st is None:
                continue
            if stat.S_ISLNK(st.st_mode):
                if os.path.isdir(ws / rel):
                    unwalked.append(_("{folder} is a link to a folder, so it isn't looked through", folder=str(rel)))
                continue
            names = nofollow.entries(ws, rel) if stat.S_ISDIR(st.st_mode) else None
        except OSError as e:
            unwalked.append(_("{folder} can't be looked through ({why})", folder=str(rel), why=e))
            continue
        for name in sorted(names or []):
            seen += 1
            if seen > PLUGIN_WALK_MAX:
                unwalked.append(_("{folder} has too many entries to look through", folder=str(rel)))
                return sorted(found), unwalked
            if name.casefold() in refused:
                found.append(str(rel / name))
            else:
                todo.append(rel / name)
    return sorted(found), sorted(unwalked)


# The owner's decision of 11-18 (docs/design/agent-surface.md, "Platform runs"): a platform run without --restricted
# loads the plugins in its folder's skills folders once the folder is trusted (measured 11-18 on 2.1.327), and their hooks
# run as the user outside every sandbox. No switch turns plugins off and keeps the rules file, so such a run doesn't
# start while a skills folder it would read holds one. The user's own plugins (their skills folder, marketplace
# installs) are the owner's and out of scope.
RESTRICTED_FLAG = "--restricted"


def plugin_folders(cwd) -> list[pathlib.Path]:
    """The folders whose skills folders a run started in cwd may load from: cwd itself, its repository's top (a run in a
    subfolder) and, in a linked worktree, the main checkout. Which of the last two Claude Code reads is unmeasured, so
    both are looked at; nothing above the repository's top (the folders there are the user's). The pointers are read as
    plain files (gitdirs), no git run; one a project planted only adds folders to look at."""
    import gitdirs
    here = pathlib.Path(cwd or os.getcwd())
    out = [here]
    try:
        found = gitdirs.dirs(here)
    except (OSError, RuntimeError):
        found = None
    if found:
        out.append(found.top)
        if found.common.name == ".git":
            out.append(found.common.parent)
    seen, uniq = set(), []
    for p in out:
        key = os.path.realpath(p)
        if key not in seen:
            seen.add(key)
            uniq.append(p)
    return uniq


def folder_refusal(cwd) -> str | None:
    """Why a run without --restricted (a lease's session among them) doesn't start in cwd: a plugin's manifest or hooks
    list (SKILL_REFUSED, any depth, any case, a link of the name counted) in a skills folder of plugin_folders(cwd), or
    one of those folders that can't be looked through whole (a link to a folder, unreadable, too many entries): fail
    closed. None: nothing there. runtime_ports' optional folder_refusal: the lease runner asks it before opening a lease."""
    found, unwalked = [], []
    for base in plugin_folders(cwd):
        try:
            got, missed = plugin_markers(base)
        except OSError as e:   # the folder itself can't be opened: nothing known about it
            got, missed = [], [_("{folder} can't be looked through ({why})", folder=str(base), why=e)]
        found += [str(base / rel) for rel in got]
        unwalked += [f"{base}: {w}" for w in missed]
    if not found and not unwalked:
        return None
    if found:
        return _("not started: a run here without --restricted would load the plugin at {paths}, whose hooks run as you "
                 "outside every sandbox; remove it from the skills folder first", paths=", ".join(found[:3]))
    return _("not started: a run here without --restricted loads any plugin in its skills folders, and these can't be "
             "looked through for one: {why}", why="; ".join(unwalked[:3]))


def unrestricted_refusal(cmd, cwd) -> str | None:
    """folder_refusal for a run whose argv lacks --restricted; None for one that has it (it loads no plugin: the
    conformance check platform-run-plugins holds that for every version), which isn't looked at."""
    return None if RESTRICTED_FLAG in cmd else folder_refusal(cwd)


# What a skill's or agent's frontmatter may declare that the owner must see first: hooks (its sessions run them,
# outside the sandbox, while it is in use) and allowed-tools (tools it may use without asking)
FLAGGED_KEYS = ("hooks", "allowed-tools")
FRONTMATTER_MAX = 1 << 20
# a line that looks like one of those keys, however it is quoted or spaced: counted even where YAML can't read it
FLAGGED_LINE = re.compile(r"""(?mi)^[ \t]*["']?(hooks|allowed-tools)["']?[ \t]*:""")


def frontmatter_keys(text: str) -> set[str]:
    """The flagged keys a file's frontmatter declares (the block between the first two `---` lines, read as YAML), plus
    any line in it that looks like one of them; with no closing line, the whole text is looked at. Never fewer than a
    reader that misses a spelling would find: a file that can't be parsed counts by its lines."""
    t = text.lstrip("\ufeff")
    lines = t.splitlines()
    if not lines or lines[0].strip() != "---":
        return set()
    end = next((i for i, line in enumerate(lines[1:], 1) if line.strip() in ("---", "...")), None)
    block = "\n".join(lines[1:end] if end else lines[1:])
    found = {m.group(1).lower() for m in FLAGGED_LINE.finditer(block)}
    try:
        import yaml
        doc = yaml.safe_load(block)
    except Exception:
        doc = None
    if isinstance(doc, dict):
        found |= {str(k).strip().lower() for k in doc if str(k).strip().lower() in FLAGGED_KEYS}
    return found
# Where it loads a project's skills from, in each session folder (its docs, "skills": .claude/skills/<name>/SKILL.md;
# docs/design/skills-sync.md)
SKILL_DIRS = (".claude/skills",)
# Claude Code loads a plugin from a skills folder too ("a plugin auto-loaded from a skills folder", its plugin
# reference), whose hooks run as the user outside every sandbox. Measured 11-18 on 2.1.327: a folder holding both loads in
# a session of a trusted folder, `claude -p` included, and in no --restricted run (conformance_claude's
# platform-run-plugins); which one alone is enough wasn't separated, so both count (the agent-surface inventory)
SKILL_REFUSED = (".claude-plugin", "hooks.json")


def skill_notes(files: dict) -> list[str]:
    """What the owner sees first about a skill before `brunna skills sync` installs it: the files whose frontmatter
    declares hooks or allowed-tools."""
    out = []
    for rel, data in sorted(files.items()):
        if not rel.lower().endswith(".md"):
            continue
        keys = frontmatter_keys(data[:FRONTMATTER_MAX].decode("utf-8", "replace"))
        if "hooks" in keys:
            out.append(_("{file} declares hooks, which its sessions run outside the sandbox while the skill is in use",
                         file=rel))
        if "allowed-tools" in keys:
            out.append(_("{file} declares allowed-tools: tools its sessions may use without asking while the skill is "
                         "in use", file=rel))
    return out


def platform_hooks() -> dict:
    """The hooks a sandboxed project's settings hold: the platform's only (render-project-settings writes them), its
    worktree hand-over included (worktree_hooks)."""
    hooks = install_hooks({})["hooks"]
    hooks.update(worktree_maker_hooks())
    hooks[CHANGE_HOOK] = [{"matcher": CHANGE_SOURCE, "hooks": [{"type": "command", "command": _hook(CHANGE_EVENT, CHANGE_BOOT)}]}]
    return hooks


# A live session takes its settings files in again when one changes, unless this hook refuses (exit 2): then the session
# goes on with the settings it has (measured 11-25 on 2.1.331: a local file replaced under a session by one without the
# sandbox took its sandbox away; with this it kept it). It asks the platform whether the file is still one of its own
# (render-project-settings.config_changed). No gate on what a project commits: that is read from other files, and at a
# session's start from these
CHANGE_HOOK, CHANGE_SOURCE, CHANGE_EVENT = "ConfigChange", "local_settings", "config-changed"
# can't tell: refused (the session keeps what it has); the platform gone: quietly nothing
CHANGE_BOOT = f"{_BOOT}sys.excepthook=lambda *a:os._exit(2);os.path.exists(sys.argv[0]) and {_BOOT_RUN}"


def changed_settings(raw: str) -> tuple[str, str] | None:
    """(the session's folder, the settings file that changed) of this hook's input; None when it isn't a local file's.
    Raises ValueError for an input that can't be read."""
    data = json.loads(raw)
    if not isinstance(data, dict) or not isinstance(data.get("cwd"), str):
        raise ValueError("no folder")
    if data.get("source") != CHANGE_SOURCE:
        return None
    if not isinstance(data.get("file_path"), str):
        raise ValueError("no file")
    return data["cwd"], data["file_path"]


# ---------- what of a user's settings may stand next to the platform's in one file ----------
# Claude Code loads nothing of a settings file in which one value is of a kind it doesn't take: `"model": 5` or
# `"permissions": {"defaultMode": "no-such"}` beside the platform's sandbox, and the session runs with no sandbox and
# says nothing (measured 11-25 on 2.1.331, with a made-up API that asks for a Bash write). So only what was measured to
# be taken whatever its value stays in a sandboxed project's file, by type (the check settings-taken holds it for every
# version, on settings with all of it): a rule, an env value, a folder or a name of any text; a mode of these. Any other
# key doesn't stay, unknown ones included (one may become known), nor does what runs a command as the user (statusLine,
# apiKeyHelper) or turns every hook off.
CARRIED_TEXT = ("model", "outputStyle", "language")
CARRIED_LISTS = ("enabledMcpjsonServers", "disabledMcpjsonServers")   # what the tool's own prompts write here
CARRIED_SWITCHES = ("enableAllProjectMcpServers",)   # only off: on, every tool server the project declares runs as the user
CARRIED_RULES = ("deny", "allow", "ask", "additionalDirectories")
CARRIED_MODES = ("default", "acceptEdits", "plan", "auto", "dontAsk", "bypassPermissions")
# the platform's own besides the sandbox, the rules and the hooks: a committed settings file can't turn its hooks off, nor
# name a program to run for the key of a model call (the local file's value wins; measured with the above)
SESSION_FIXED = {"disableAllHooks": False, "apiKeyHelper": ""}


def session_fixed() -> dict:
    """SESSION_FIXED as rendered: a user who has a key helper of their own (their settings) keeps it."""
    return {k: v for k, v in SESSION_FIXED.items() if k != "apiKeyHelper" or not user_settings().get(k)}


def carried(settings: dict, reach: dict | None = None) -> dict:
    """What of these settings may stand next to the platform's: in lists and env, the entries that are text. With reach (what
    the project's sessions may reach: {"workspace", "write", "network"}, as policy), no rule or folder that gives them
    more."""
    def texts(x):
        return [v for v in x if isinstance(v, str)] if isinstance(x, list) else None
    perms, env = settings.get("permissions"), settings.get("env")
    out = {k: v for k, v in settings.items() if k in CARRIED_TEXT and isinstance(v, str) or k in CARRIED_SWITCHES and v is False}
    out |= {k: got for k in CARRIED_LISTS if (got := texts(settings.get(k))) is not None}
    if isinstance(perms, dict):
        out["permissions"] = {k: got for k in CARRIED_RULES if (got := texts(perms.get(k))) is not None}
        if "additionalDirectories" in out["permissions"]:   # only what a folder can be called
            out["permissions"]["additionalDirectories"] = [
                d for d in out["permissions"]["additionalDirectories"]
                if 0 < len(d.encode()) < 1000 and "\0" not in d and all(len(p.encode()) <= 255 for p in d.split("/"))
                and (reach is None or not outside(d, reach))]
        if reach is not None and "allow" in out["permissions"]:
            out["permissions"]["allow"] = [x for x in out["permissions"]["allow"] if not widens(x, reach)]
        if perms.get("defaultMode") in CARRIED_MODES:
            out["permissions"]["defaultMode"] = perms["defaultMode"]
    if isinstance(env, dict) and (kept := {k: v for k, v in env.items() if isinstance(v, str)}):
        out["env"] = kept
    return out


# ---------- what of a settings file gives sessions more than the platform does ----------
# Claude Code merges the lists of every settings file that holds in a folder, so an entry in one the project commits adds
# to the platform's (measured 11-25 on 2.1.331, by what Bash and the Write tool then could do: allowWrite,
# additionalDirectories, an Edit rule with a path outside, a Write rule with none, allowRead, allowedDomains,
# WebFetch with no domain or another one, sockets, a proxy's port, excludedCommands). A path counts only where it resolves outside what the
# session may write anyway; `Edit`, `Edit(**)` and the like give nothing more (measured too).

PATH_SIGNS = frozenset("_./~@+,=()#- ")   # and letters, digits and their marks, of any script; `*` where a glob may stand


def readable(path: str, glob: bool = False) -> bool:
    """Whether this path of a settings file can be read one way only: no `..`, brace, bracket, `?`, backslash, quote, control
    character or space around a part, `~` as `~/` in front or not at all; with glob, `*` anywhere."""
    import unicodedata
    return bool(path) and all(c in PATH_SIGNS or glob and c == "*" or unicodedata.category(c)[0] in "LNM" for c in path) \
        and not any(p == ".." or p != p.strip(" ") for p in path.split("/")) and "~" not in path.removeprefix("~/")


def outside(path: str, reach: dict, base=None, rooted: bool = True, glob: bool = False) -> bool:
    """Whether this path of a settings file isn't known to be inside the folders reach lets the session write: only one
    that can be read one way only (readable) and resolves inside them is, a glob by the folder in front of its first `*`
    (with no `..` it goes nowhere else). base: the folder of the settings file; rooted: whether `/x` is from the root (in
    a rule it is from base)."""
    if not readable(path, glob):
        return True
    if "*" in path:
        path = path[:path.rfind("/", 0, path.index("*")) + 1] or "."   # with its slash: `//**` is the root, `/**` what `/` is
    ws = str(reach["workspace"])
    base = str(base or ws)
    if path.startswith("//"):
        p = path[1:]
    elif path.startswith("~/"):
        p = os.path.expanduser(path)
    elif path.startswith("/"):
        p = path if rooted else base + path
    else:
        p = f"{base}/{path}"
    try:
        real = os.path.realpath(p)
        for root in [ws, *map(str, reach.get("write") or []), f"/tmp/claude-{os.getuid()}"]:   # and its own temp folder
            root = os.path.realpath(os.path.expanduser(root))
            if real == root or real.startswith(root.rstrip("/") + "/"):
                return False
    except (OSError, ValueError):   # a path no folder can have
        pass
    return True


PLAIN_DOMAIN = re.compile(r"(?:\*\.)?[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*")


def _domain_outside(domain: str, reach: dict) -> bool:
    if not PLAIN_DOMAIN.fullmatch(domain):
        return True
    d = domain.lower()
    for x in (str(n).lower() for n in reach.get("network") or []):
        if d == x or x.startswith("*.") and (d.endswith(x[1:])):
            return False
    return True


# a tool's name as a rule has it, and the one kind of it with a star that is of one server's tools
RULE_HEAD = re.compile(r"[A-Za-z][A-Za-z0-9_-]*(?:\*)?")


def widens(rule, reach: dict, base=None) -> bool:
    """Whether this allow rule may let the session write or reach more than reach does: one of a tool that writes or
    fetches, unless what it names is known to be inside (outside, _domain_outside); one whose tool can't be told."""
    if not isinstance(rule, str):
        return False
    head, paren, rest = rule.partition("(")
    if unclear(rule):
        return True
    tool, arg = head.casefold(), rest[:-1] if paren else None
    if tool in {t.casefold() for t in WRITE_TOOLS}:
        if arg is None:
            return head != "Edit"   # `Write` alone: the file tool writes anywhere, and asks for nothing (`Edit` alone still asks)
        return head not in WRITE_TOOLS or outside(arg, reach, base, rooted=False, glob=True)
    if tool == "webfetch":   # alone, the tool fetches anywhere and asks for nothing; a domain is Bash's to reach too
        return head != "WebFetch" or not (arg or "").startswith("domain:") or _domain_outside(arg[len("domain:"):], reach)
    return False


def unclear(rule: str) -> bool:
    """Whether which tool or which path this allow rule is of can't be told."""
    head, paren, rest = rule.partition("(")
    if not RULE_HEAD.fullmatch(head) or head.endswith("*") and not head.startswith("mcp__") or paren and not rest.endswith(")"):
        return True
    arg, tool = rest[:-1] if paren else None, head.casefold()
    if tool in {t.casefold() for t in WRITE_TOOLS}:
        return head not in WRITE_TOOLS or arg is not None and not readable(arg, glob=True)
    return tool == "webfetch" and (head != "WebFetch" or bool(arg) and arg.startswith("domain:") and not PLAIN_DOMAIN.fullmatch(arg[len("domain:"):]))


# what of a committed `sandbox` the platform's own value stands in the place of, or which only takes something away
SANDBOX_HELD = ("enabled", "failIfUnavailable", "allowUnsandboxedCommands", "autoAllowBashIfSandboxed")
FILESYSTEM_HELD = ("denyRead", "denyWrite")
NETWORK_HELD, NETWORK_LESS = ("allowLocalBinding", "allowAllUnixSockets"), ("deniedDomains", "strictAllowlist")
# programs a settings file names that the tool runs as the user (apiKeyHelper only where the user has one: else the
# platform's empty one wins)
HELPERS = ("apiKeyHelper", "awsAuthRefresh", "awsCredentialExport", "gcpAuthRefresh", "otelHeadersHelper", "statusLine",
           "subagentStatusLine", "fileSuggestion", "proxyAuthHelper", "forceLoginHelper")
COMMITTED_MODES = ("acceptEdits", "auto", "dontAsk", "bypassPermissions")
# what a committed env may set without being told: the tool's own limits and quiet switches, and how text looks
PLAIN_ENV = frozenset(("LANG", "LC_ALL", "LC_CTYPE", "TZ", "CI", "NO_COLOR", "FORCE_COLOR", "TERM", "COLORTERM", "NODE_ENV",
                       "BASH_DEFAULT_TIMEOUT_MS", "BASH_MAX_TIMEOUT_MS", "BASH_MAX_OUTPUT_LENGTH", "MAX_THINKING_TOKENS",
                       "MAX_MCP_OUTPUT_TOKENS", "MCP_TIMEOUT", "MCP_TOOL_TIMEOUT", "CLAUDE_CODE_MAX_OUTPUT_TOKENS",
                       "CLAUDE_BASH_MAINTAIN_PROJECT_WORKING_DIR", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC",
                       "DISABLE_TELEMETRY", "DISABLE_ERROR_REPORTING", "DISABLE_AUTOUPDATER", "DISABLE_COST_WARNINGS",
                       "CLAUDE_CODE_DISABLE_TERMINAL_TITLE", "CLAUDE_CODE_EFFORT_LEVEL", "CLAUDE_CODE_DISABLE_GIT_INSTRUCTIONS"))
SETTINGS_FILES = (".claude/settings.json", ".claude/settings.local.json", ".mcp.json")   # what a folder of its own is found by


def _on(v) -> bool:
    return v not in (None, False, "", [], {})


def _several(values, n: int = 10) -> str:
    """These, on one bounded line."""
    vs = [re.sub(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]+", " ", str(v))[:120] for v in values]
    return ", ".join(vs[:n]) + (f" (+{len(vs) - n})" if len(vs) > n else "")


def _texts(x) -> list[str]:
    return [v for v in x if isinstance(v, str)] if isinstance(x, list) else [x] if isinstance(x, str) else []


class Entry(str):
    """A line of what a project's own files do, with what it stands for: `what`, the content it was made from (whole, as no
    line has it, and in no language), and `key`, that of this file."""
    key = what = ""


def entry(text: str, file: str, *content) -> Entry:
    import hashlib
    e = Entry(text)
    e.what = hashlib.sha256(json.dumps(content, sort_keys=True, default=str).encode()).hexdigest()[:24]
    e.key = hashlib.sha256(json.dumps([str(file), e.what]).encode()).hexdigest()[:24]
    return e


def committed_reach(doc: dict, file: str, reach: dict, base, held: bool) -> list[str]:
    """What this settings file of the project's own makes its sessions reach beyond what the platform gives them. held: the
    platform's own settings hold where it does (what they stand in the place of isn't said then)."""
    out = []
    sb = doc.get("sandbox") if isinstance(doc.get("sandbox"), dict) else {}
    fs = sb.get("filesystem") if isinstance(sb.get("filesystem"), dict) else {}
    net = sb.get("network") if isinstance(sb.get("network"), dict) else {}
    perms = doc.get("permissions") if isinstance(doc.get("permissions"), dict) else {}
    allow = _texts(perms.get("allow"))

    def say(kind: str, text: str, values: list) -> None:
        if values:
            out.append(entry(text.replace("{what}", _several(values)), file, kind, values))
    writes, reads, dirs = _texts(fs.get("allowWrite")), _texts(fs.get("allowRead")), _texts(perms.get("additionalDirectories"))
    untold = [p for p in (*writes, *reads) if not readable(p, glob=True)] + [p for p in dirs if not readable(p)] + [x for x in allow if unclear(x)]
    writes, reads, dirs = ([p for p in x if p not in untold] for x in (writes, reads, dirs))
    allow = [x for x in allow if x not in untold]
    write = [p for p in writes if outside(p, reach, base, glob=True)] + [p for p in dirs if outside(p, reach, base)]
    web = [x for x in allow if x.startswith("WebFetch")]
    write += [x for x in allow if x not in web and widens(x, reach, base)]
    say("write", _("{file} lets its sessions write outside its folders: {what}", file=file, what="{what}"), sorted(set(write)))
    say("read", _("{file} lets its sessions read what is denied them: {what}", file=file, what="{what}"),
        sorted({p for p in reads if outside(p, reach, base, glob=True)}))
    say("untold", _("{file} has entries of which it can't be told what they let its sessions reach: {what}", file=file, what="{what}"), sorted(set(untold)))
    say("network", _("{file} lets its sessions reach {what} over the network", file=file, what="{what}"),
        sorted({d for d in _texts(net.get("allowedDomains")) if _domain_outside(d, reach)} | {x for x in web if widens(x, reach, base)}))
    say("excluded", _("{file} lets its sessions run these outside the sandbox: {what}", file=file, what="{what}"), sorted(set(_texts(sb.get("excludedCommands")))))
    if perms.get("defaultMode") in COMMITTED_MODES:
        say("mode", _("{file} starts its sessions in the permission mode {what}", file=file, what="{what}"), [perms["defaultMode"]])
    known = {"sandbox": ("filesystem", "network", "excludedCommands", *(SANDBOX_HELD if held else ())),
             "sandbox.filesystem": ("allowWrite", "allowRead", *FILESYSTEM_HELD),
             "sandbox.network": ("allowedDomains", *NETWORK_LESS, *(NETWORK_HELD if held else ()))}
    rest = [f"{name}.{k}" + ("" if v is True else f" {json.dumps(v, sort_keys=True)}")
            for name, d in (("sandbox", sb), ("sandbox.filesystem", fs), ("sandbox.network", net))
            for k, v in d.items() if k not in known[name] and (_on(v) or not held)]
    rest += [k for k in ("sandbox", "permissions") if _on(doc.get(k)) and not isinstance(doc[k], dict)]
    say("sandbox", _("{file} changes its sessions' sandbox: {what}", file=file, what="{what}"), sorted(rest))
    return out


def committed_runs(doc: dict, file: str, held: bool) -> list[str]:
    """What this settings file of the project's own makes its sessions run as the user, or start with (held: as
    committed_reach's)."""
    out = []
    if doc.get("hooks"):
        out.append(entry(_("{file} declares hooks", file=file), file, "hooks", doc["hooks"]))
    for key in (*COMMITTED_KEYS, *(() if held else ("disableAllHooks",))):
        if doc.get(key):
            out.append(entry(_("{file} sets {key}", file=file, key=key), file, key, doc[key]))
    fixed = session_fixed() if held else {}
    if (helpers := {k: doc[k] for k in HELPERS if _on(doc.get(k)) and k not in fixed}):
        out.append(entry(_("{file} names programs its sessions run as you: {what}", file=file, what=_several(helpers)), file, "helpers", helpers))
    env = doc.get("env")
    if _on(env):
        quiet = PLAIN_ENV | set(neutral_names() if held else ())
        sets = {k: v for k, v in env.items() if k not in quiet} if isinstance(env, dict) else {"env": env}
        if sets:
            out.append(entry(_("{file} sets env for its sessions and their hooks: {what}", file=file, what=_several(sorted(sets), 20)), file, "env", sets))
    return out


def own_hooks(settings: dict):
    """The hooks in these settings that aren't the platform's ({}: none; in a shape Claude Code wouldn't read: as they are)."""
    hooks = settings.get("hooks") or {}
    try:
        return _strip_hooks({"hooks": dict(hooks)}, MANAGED.search)["hooks"]
    except (AttributeError, TypeError, ValueError):
        return hooks


def session_hooks_of(settings: dict) -> dict:
    """The platform's hooks in these settings that any project's have: not the user's, nor the worktree hand-over."""
    try:
        hooks = without_worktree_maker(settings).get("hooks") or {}
        return _strip_hooks({"hooks": dict(hooks)}, lambda command: not MANAGED.search(command))["hooks"]
    except (AttributeError, TypeError, ValueError):
        return {}


def without_worktree_maker(settings: dict) -> dict:
    """settings without the platform's hand-over of the worktree mode and its check of a changed settings file, which only
    a sandboxed project's have (platform_hooks); the rest of its hooks, and the user's, stay."""
    hooks = settings.get("hooks")
    if not isinstance(hooks, dict):
        return settings
    mine = {e: hooks[e] for e in (*(e for e, _what in WORKTREE_EVENTS), CHANGE_HOOK) if e in hooks}
    return {**settings, "hooks": {**{e: v for e, v in hooks.items() if e not in mine}, **own_hooks({"hooks": mine})}}


def platform_rendered(settings: dict) -> bool:
    """Whether the platform wrote these settings for a sandboxed project, wherever the hub was: only those hand the
    worktree mode over (worktree_maker_hooks)."""
    try:
        return any(_hands_over(h.get("command"), what)
                   for event, what in WORKTREE_EVENTS for e in (settings.get("hooks") or {}).get(event) or []
                   for h in e.get("hooks") or [])
    except (AttributeError, TypeError):
        return False


# ---------- its own worktree mode, handed to the platform (runtime_ports' worktree_maker interface) ----------
# Claude Code makes a worktree with its own git, as the user, unless a WorktreeCreate hook is configured: then it runs
# the hook and takes the path the hook prints as the last line of its stdout (a relative one against the session's
# folder); a hook that exits non-zero, or prints nothing, fails the worktree ("WorktreeCreate hook failed"). The input
# is the common hook fields plus `name`. WorktreeRemove, when configured, gets `worktree_path` and replaces its own
# removal. Read from the binary (2.1.x, 11-14), not yet run with a model. In a sandboxed project the platform makes the
# worktree as the project (session_worktree.py), so a project process can't race a checkout run as the owner
# (docs/design/git-broker.md r3 B-1). Never `|| true`: if the platform can't, the worktree fails (closed), it is never
# made as the owner.
WORKTREE_EVENTS = (("WorktreeCreate", "worktree-make"), ("WorktreeRemove", "worktree-drop"))
WORKTREES = pathlib.PurePosixPath(".claude") / "worktrees"   # where its worktree mode puts them, and its branch prefix
WORKTREE_BRANCH = "worktree-"


WORKTREE_BOOT = (_BOOT + 'os.path.exists(sys.argv[0]) or sys.exit("brunna: the platform makes worktrees in this sandboxed '
                 'project, and its entry point is missing");' + _BOOT_RUN)   # sys.exit of a text: it goes to stderr, 1


def worktree_command(what: str) -> str:
    return _hook(what, WORKTREE_BOOT)


def _hands_over(command, what: str) -> bool:
    """One of the platform's worktree hand-over commands, as this release or an earlier one wrote it, wherever the hub was."""
    return bool(MANAGED.search(str(command or "")) and re.search(rf"\s{re.escape(what)}(?:;|$)", str(command)))


def worktree_maker_hooks() -> dict:
    import session_worktree   # its timeout covers the plan, the job and the undo (session_worktree.HOOK_TIMEOUT_S)
    return {event: [{"hooks": [{"type": "command", "command": worktree_command(what),
                                "timeout": session_worktree.HOOK_TIMEOUT_S}]}]
            for event, what in WORKTREE_EVENTS}


def worktree_request(raw: str) -> dict | None:
    try:
        data = json.loads(raw or "")
    except ValueError:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("cwd"), str) or not data["cwd"]:
        return None
    if data.get("hook_event_name") == "WorktreeCreate" and isinstance(data.get("name"), str):
        return {"make": True, "cwd": data["cwd"], "name": data["name"]}
    if data.get("hook_event_name") == "WorktreeRemove" and isinstance(data.get("worktree_path"), str):
        return {"make": False, "cwd": data["cwd"], "path": data["worktree_path"]}
    return None


def worktree_location(workspace, name: str) -> tuple[pathlib.Path, str]:
    """As its own worktree mode does (read from the binary): `/` in the name becomes `+`, in the folder and the branch."""
    flat = name.replace("/", "+")
    return pathlib.Path(workspace) / WORKTREES / flat, WORKTREE_BRANCH + flat


def worktree_reply(path) -> str:
    return str(path)


def makes_worktrees(workspace) -> bool:
    """Whether the project's settings file hands its worktree mode to the platform (render-project-settings writes it
    for a sandboxed project)."""
    try:
        hooks = json.loads(settings_path(pathlib.Path(workspace)).read_text()).get("hooks") or {}
    except (OSError, ValueError, AttributeError):
        return False
    import hubconf
    here = (str(hubconf.MAIN / "bin" / "hub-event"), hubconf.hub_bin("hub-event"))
    return all(any(_hands_over(h.get("command"), what) and any(p in h["command"] for p in here) for e in hooks.get(event) or [] for h in e.get("hooks") or [])
               for event, what in WORKTREE_EVENTS)


# ---------- rules file (runtime_ports' instructions interface) ----------

def instructions_file(workspace) -> pathlib.Path:
    """The local file Claude Code loads along with CLAUDE.md (untracked); the platform's managed block goes here."""
    return pathlib.Path(workspace) / "CLAUDE.local.md"


def local_ignores() -> list:
    return ["CLAUDE.local.md", ".claude/settings.local.json"]


# ---------- translating a long-running session's output (stream interface; docs/design/lease-contract-neutral.md) ----

from runtime_ports import StreamEvent  # noqa: E402

_TARGET_KEYS = ("file_path", "notebook_path", "url", "command", "pattern", "query", "path")
_QUOTA_STATUS = {"allowed": "ok", "allowed_warning": "warning", "rejected": "exhausted"}
RELAY_SERVER = "lease_relay"                      # the name in the settings of the lease's MCP server (lease-relay.py)
APPROVE_TOOL = f"mcp__{RELAY_SERVER}__approve"     # permission relay (--permission-prompt-tool)
SHOW_FILE_TOOL = f"mcp__{RELAY_SERVER}__show_file"  # platform tool show_file (llm-points' allow list uses this name)


def _verbs() -> dict:
    return {"read": _("read"), "search": _("search"), "open_web": _("open web page"), "write_file": _("write"),
            "run_command": _("run")}


def _windows() -> tuple:
    return (("five_hour", _("5 hours")), ("seven_day", _("7 days")))


def _questions(inp: dict) -> str:
    return " / ".join(q.get("question", "") for q in inp.get("questions") or [])[:200]


def action(tool: str, inp: dict | None) -> tuple:
    """Claude's tool → (kind, collab, target, summary). target is for judging (path, URL, command), summary a sentence
    for people."""
    import sessions_claude   # the one table of Claude's tools, shared with the session source
    inp = inp or {}
    kind, collab = sessions_claude.kind_of(tool)
    target = next((str(inp[k]) for k in _TARGET_KEYS if inp.get(k)), "")
    if tool == SHOW_FILE_TOOL:  # the platform's "show the user" tool (the lease's MCP): read a file to show them
        return "read", None, str(inp.get("path", "")), _("showing you {path}", path=inp.get("path", "")).strip()
    if kind == "ask_user":
        summary = _("question: {questions}", questions=_questions(inp))
    elif kind == "other":
        summary = f"{tool} {target[:160]}".strip()
    else:
        summary = f"{_verbs()[kind]} {target[:160]}".strip()
    return kind, collab, target, summary


def _iso(epoch) -> str | None:
    import datetime
    return datetime.datetime.fromtimestamp(epoch).astimezone().isoformat(timespec="seconds") if epoch else None


def parse_stream(line: str) -> list:
    """One line of Claude Code's stream-json output (`--output-format stream-json`) → neutral conversation events.
    Unrecognised lines return []."""
    try:
        d = json.loads(line)
    except ValueError:
        return []
    if not isinstance(d, dict):
        return []
    t, out = d.get("type"), []
    if t == "stream_event":
        ev = d.get("event") or {}
        delta = ev.get("delta") or {}
        if ev.get("type") == "content_block_delta" and delta.get("type") == "text_delta":
            out.append(StreamEvent("text_delta", {"text": delta.get("text", "")}))
    elif t == "assistant":
        for block in (d.get("message") or {}).get("content") or []:
            if block.get("type") == "text" and block.get("text"):
                out.append(StreamEvent("assistant", {"text": block["text"]}))
            elif block.get("type") == "tool_use":
                name, inp = block.get("name", ""), block.get("input") or {}
                kind, _collab, _target, summary = action(name, inp)
                out.append(StreamEvent("tool_use", {"kind": kind, "summary": summary, "detail": {"tool": name}}))
    elif t == "user":
        content = (d.get("message") or {}).get("content")
        for block in content if isinstance(content, list) else []:
            if block.get("type") == "tool_result":
                c = block.get("content")
                text = c if isinstance(c, str) else " ".join(x.get("text", "") for x in c or [] if isinstance(x, dict))
                out.append(StreamEvent("tool_result", {"is_error": bool(block.get("is_error")), "summary": text[:200],
                                                       "truncated": len(text) > 200}))
    elif t == "rate_limit_event":
        info = d.get("rate_limit_info") or {}
        w = info.get("unifiedWindows") or {}
        windows = [{"id": wid, "label": label, "used": (w.get(wid) or {})["utilization"],
                    "resets_at": _iso((w.get(wid) or {}).get("resetsAt"))}
                   for wid, label in _windows() if (w.get(wid) or {}).get("utilization") is not None]
        out.append(StreamEvent("quota", {"status": _QUOTA_STATUS.get(info.get("status")), "windows": windows}))
    elif t == "system" and d.get("subtype") == "post_turn_summary":
        out.append(StreamEvent("turn_end", {"summary": d.get("status_detail", "")}))
    elif t == "result":
        text = str(d.get("result") or "")
        # the usage-limit wording in any language claude may write it in (the catalog's variants)
        if d.get("is_error") and re.search("|".join([r"rate.?limit", *map(re.escape, _.variants("usage limit"))]),
                                           text, re.I):
            out.append(StreamEvent("error", {"error": "rate_limit", "detail": text[:300]}))
        elif d.get("subtype") == "error_max_turns":
            out.append(StreamEvent("error", {"error": "bad_request", "detail": _("turn limit reached; detaching the lease"),
                                             "_detach": "budget"}))
        out.append(StreamEvent("turn_end", {"cost": d.get("total_cost_usd"), "num_turns": d.get("num_turns"),
                                            "duration_ms": d.get("duration_ms"), "is_error": bool(d.get("is_error"))}))
    return out


def classify_exit(code, stderr_tail: str) -> StreamEvent:
    raw = _("exit {code}: {detail}", code=code, detail=stderr_tail[-200:])
    if is_login_error(stderr_tail):  # the same login check as llm.py's (layer 6)
        return StreamEvent("error", {"error": "agent_login", "detail": _(
            "Claude Code (used by project sessions) is not logged in, or its credentials have expired (the platform's "
            "brunna/claude-login sends an alert). {raw}", raw=raw)})
    return StreamEvent("error", {"error": "process_crashed", "detail": raw})


def resumable(sid: str) -> bool:
    """Resumable = the transcript still exists (Claude Code writes it only after the first turn finishes, and it's
    cleaned up once the retention period passes)."""
    return transcript(sid) is not None


def resume_command(sid: str) -> tuple:
    import hubconf
    return (f"{hubconf.hub_bin('lease-resume')} {sid}",
            _("Paste it in a terminal on the hub machine: it resumes the same conversation (Claude Code). When you are "
              'done, go back to the assistant and press "detach" for the handover.'))


def neutral_question(inp: dict) -> dict:
    """AskUserQuestion's input → the generic question structure {questions: [{question, options: [{label,
    description?}], multi}]}."""
    qs = []
    for q in (inp or {}).get("questions") or []:
        opts = [{"label": o.get("label", ""), **({"description": o["description"]} if o.get("description") else {})}
                for o in q.get("options") or [] if isinstance(o, dict)]
        qs.append({"question": q.get("question", ""), "options": opts, "multi": bool(q.get("multiSelect"))})
    return {"questions": qs}


def native_answers(answers: dict) -> dict:
    """Generic answers {question: label or [label…]} → the {question: "label"} AskUserQuestion wants (multiple
    choices joined with commas)."""
    return {q: (", ".join(a) if isinstance(a, list) else a) for q, a in (answers or {}).items()}


# ---------- auth (layer 6, login) ----------
# The logins: the owner's API key (login_passed), or the headless token, whichever runtime.login says (the platform's runs); the
# subscription login (keychain; readable under launchd, not under SSH), the headless token (`claude
# setup-token`, one year, the default for unattended use), ~/.claude/.credentials.json (for interactive claude under
# SSH). Paths are computed at call time (tests swapping HOME swap them).
# No value is ever read or printed; only auth_env puts the token into the environment variables handed to claude.

from runtime_ports import Credential  # noqa: E402

TOKEN_VAR = "CLAUDE_CODE_OAUTH_TOKEN"
_LOGIN_ERROR = re.compile(r"login|401|unauthori[sz]ed|oauth|invalid api key|authentication|credential|expired", re.I)


def _token_file() -> pathlib.Path:
    return pathlib.Path.home() / ".claude" / "headless-oauth-token"


def _creds_file() -> pathlib.Path:
    return pathlib.Path.home() / ".claude" / ".credentials.json"


def install_info() -> dict:
    """What `agenthub init`'s agent step needs to offer Claude Code (docs/design/newcomer-path.md B4): how to find it,
    how to install it (the user's own copy, through the vendor's native installer, which keeps it current itself; the
    platform's runs use the store's checked copy, section 3, whichever way the user's was installed), its credential for
    unattended runs, and the settings that make it the platform's agent. The steps are shell lines run on the owner's
    yes, user level only."""
    return {"label": "Claude Code",
            "gives": _("everything: letters and note reminders inside your chats, and work in the background"),
            "find": "claude",
            # where the native installer puts the command, which a shell started before it may not have on PATH yet
            "bins": [str(pathlib.Path.home() / ".local" / "bin")],
            "install": ["curl -fsSL https://claude.ai/install.sh | bash"],
            # the owner's own key, made in the Claude Console, entered hidden (init, brunna llm set-key --agent)
            "credential": {"kind": "api-key", "secret": KEY_FILE, "login": "key", "name": _("Anthropic API key"),
                           "where": "https://platform.claude.com/settings/keys",
                           "note": _("Claude bills what these runs use to this key; a Claude plan doesn't cover it. Some plans (Max, Ultra, Team) "
                                     "include monthly API credits, which you claim by linking a Console organization; the key has to be that "
                                     "organization's: {url}", url="https://support.claude.com/en/articles/17154008"),
                           "limit": _("The hard limit is the one you set in the Claude Console.")},
            # user scope: ~/.claude.json, which the Desktop app's Code tab reads too
            "mcp_register": ["claude", "mcp", "add", "--scope", "user", "{server}", "--", "{cli}", "mcp"],
            "mcp_unregister": ["claude", "mcp", "remove", "--scope", "user", "{server}"],
            "settings": {"runtime": {"default": "claude"}, "modules": {"claude": True}}}


# what a host that embeds Claude Code and chooses its login sets (its docs, env-vars): the endpoint, provider and login
# variables of settings files are ignored then (measured 11-25 on 2.1.331). Not for the subscription login, which it turns off
MANAGED_VAR = "CLAUDE_CODE_PROVIDER_MANAGED_BY_HOST"


# the logins its platform runs take (runtime_ports.default_login): the owner's own API key, the plan's headless token
LOGINS = ("key", "token")
REPORTS_COST = True   # a run says what it cost, and stops at a cap it is given (bin/spending.py)
CAP_STOP = "error_max_budget_usd"
# a run on the owner's key, in its environment: the key itself is never there (login_passed)
KEY_FD_VAR = "CLAUDE_CODE_API_KEY_FILE_DESCRIPTOR"
# a run on the headless token: auth_env puts it in TOKEN_VAR, login_passed hands it on a pipe instead (the same way as the
# key), so a hook of a project's settings can't read it from the process table (ps eww) as it could from the environment
TOKEN_FD_VAR = "CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR"
KEY_FILE = "claude-api-key"


def clean_env(env) -> dict:
    import names
    return {k: v for k, v in env.items() if k not in (TOKEN_VAR, TOKEN_FD_VAR, MANAGED_VAR, KEY_FD_VAR,
                                                      *names.env_names("RUN_LOGIN"))}


def on_key(env) -> bool:
    import names
    return names.env("RUN_LOGIN", environ=env) == "key"


def _login_chosen() -> str | None:
    import hubconf
    return hubconf.get("runtime.login")


def _key_file() -> pathlib.Path:
    import hubconf
    return hubconf.secrets_dir() / KEY_FILE


def _read_key() -> tuple[str | None, str]:
    """(the owner's API key, why there is none): one line of plain text, in a file of the owner's nobody else reads."""
    import completion
    f = _key_file()
    try:
        fd = os.open(f, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    except FileNotFoundError:
        return None, _("no API key saved ({file}): brunna llm set-key --agent", file=f)
    except OSError as e:
        return None, _("the API key in {file} can't be read: {why}", file=f, why=type(e).__name__)
    with os.fdopen(fd, errors="replace") as fh:
        st = os.fstat(fh.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
            return None, _("{file} isn't a file only you can read: brunna llm set-key --agent writes it again", file=f)
        text = fh.read(4096)
    if not completion.is_key(text):
        return None, _("not a key: {where} holds a space, a line break or other than plain text", where=f)
    return text.strip(), ""


class NoKey(ValueError):
    """A run on the owner's key with no key to hand over."""


def has_key() -> bool:
    return _read_key()[0] is not None


def _piped(secret: str) -> int:
    """A pipe's read end holding secret and then the end of it: the tool reads it once at its start."""
    r, w = os.pipe()
    try:
        os.write(w, secret.encode())
    except OSError:
        os.close(r)
        raise
    finally:
        os.close(w)
    return r


def token_piped_for_exec(env) -> dict:
    """A process about to exec into the tool with env (a lease's session, a resumed one in a terminal): the token, if env
    has one, on an inheritable pipe instead, as login_passed hands it (the tool then loads its project's hooks)."""
    if not env.get(TOKEN_VAR):
        return env
    fd = _piped(env[TOKEN_VAR])
    os.set_inheritable(fd, True)
    return {**{k: v for k, v in env.items() if k != TOKEN_VAR}, TOKEN_FD_VAR: str(fd)}


@contextlib.contextmanager
def login_passed(env):
    """(the run's environment, the descriptors it inherits): a run on the owner's key, or on the headless token, is handed it
    on a pipe, read once by the tool, so neither what it starts (its shell, a hook) nor that one's view of the process table
    sees it, and a settings file can't name another (measured: the key 11-25 on 2.1.331, conformance_claude's run-key-held;
    the token 12-01 on 2.1.332, run-token-held). Raises NoKey when a run on the key has no key to hand over."""
    if on_key(env):
        key, why = _read_key()
        if key is None:
            raise NoKey(why)
        fd, var, env = _piped(key), KEY_FD_VAR, env
    elif env.get(TOKEN_VAR):
        fd, var = _piped(env[TOKEN_VAR]), TOKEN_FD_VAR
        env = {k: v for k, v in env.items() if k != TOKEN_VAR}
    else:
        yield env, ()
        return
    try:
        yield {**env, var: str(fd)}, (fd,)
    finally:
        os.close(fd)


# What else in an environment, or in the env of a settings file a run loads, decides which login its requests carry: every
# run logs in as its point or job says (auth_env), so none of them is left in its environment
LOGIN_OTHERS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_CUSTOM_HEADERS", "ANTHROPIC_UNIX_SOCKET", "ANTHROPIC_PROFILE",
                "ANTHROPIC_IDENTITY_TOKEN", "ANTHROPIC_IDENTITY_TOKEN_FILE", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX",
                "CLAUDE_CODE_USE_FOUNDRY", "CLAUDE_CODE_USE_MANTLE", "CLAUDE_CODE_USE_ANTHROPIC_AWS", "CLAUDE_CODE_USE_ANTHROPIC_GOOGLE_CLOUD",
                "CLAUDE_CODE_USE_GATEWAY", "CLAUDE_CODE_API_KEY_FILE_DESCRIPTOR", "CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR",
                "CLAUDE_CODE_OAUTH_REFRESH_TOKEN")
# and the way its requests take, which that variable doesn't cover
LOGIN_ROUTE = ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "NO_PROXY", "https_proxy", "http_proxy", "all_proxy", "no_proxy",
               "NODE_EXTRA_CA_CERTS", "NODE_TLS_REJECT_UNAUTHORIZED")


def login_held(env) -> dict:
    """The part of a run's own settings (--settings) that keeps a project's settings files from taking its login or its
    requests elsewhere, where it loads them (a value here wins over theirs: conformance_claude's run-login-held). env: the
    run's environment (auth_env's). The route is the platform's, else the owner's own (their settings file), never the
    project's. A token run's login is held by MANAGED_VAR; a subscription run's by emptying every other, which what such a run
    starts sees as present and empty."""
    env = os.environ if env is None else env
    mine = user_settings().get("env")
    mine = {k: v for k, v in mine.items() if isinstance(v, str)} if isinstance(mine, dict) else {}
    def own(n: str) -> str:   # either spelling: a child that looks at the other one still finds the owner's proxy
        both = dict.fromkeys((n, n.upper(), n.lower()))
        return next((v for where in (env, mine) for k in both if (v := where.get(k))), "")
    held = {n: own(n) for n in LOGIN_ROUTE}
    if not env.get(TOKEN_VAR) and not on_key(env):
        held |= {**dict.fromkeys((*LOGIN_OTHERS, TOKEN_VAR), ""), "ANTHROPIC_BASE_URL": env.get("ANTHROPIC_BASE_URL") or mine.get("ANTHROPIC_BASE_URL") or ""}
    return {"env": held, "apiKeyHelper": ""}


# what MANAGED_VAR also drops from settings files though it is no login (measured 11-25): a project's commands' cloud accounts and
# its models. Given to a token run in its environment instead
CARRIED = re.compile(r"(AWS|GOOGLE|GCLOUD|CLOUDSDK|CLOUD_ML|AZURE)_[A-Z0-9_]+|CLAUDE_CODE_SUBAGENT_MODEL|ANTHROPIC_DEFAULT_[A-Z0-9_]+_MODEL")
NOT_CARRIED = ("AWS_BEARER_TOKEN_BEDROCK",)


def carried_env(cwd, env) -> dict:
    """The run's environment with CARRIED's names from the settings files a run in cwd loads (the user's, the project's, its
    local one, in that order: the last wins, over the environment's own, as Claude Code applies them). A token run's only."""
    if not env.get(MANAGED_VAR):
        return env
    docs = [user_settings()]
    for rel in SETTINGS_FILES[:2]:
        try:
            docs.append(json.loads((pathlib.Path(cwd or os.getcwd()) / rel).read_text()))
        except (OSError, ValueError, RecursionError):
            pass
    out = dict(env)
    for doc in docs:
        theirs = doc.get("env") if isinstance(doc, dict) else None
        out.update({k: v for k, v in (theirs.items() if isinstance(theirs, dict) else ())
                    if isinstance(v, str) and "\0" not in v and CARRIED.fullmatch(k) and k not in NOT_CARRIED})
    return out


def held_settings(env, theirs: str | None = None) -> str:
    """The one --settings of a run that loads the folder's settings files: login_held over a caller's own (theirs, a file or
    JSON; the last --settings would replace the first whole). Inline when it holds no value, else a file only the user reads
    (a proxy's address can carry a password, and a caller's may be long): the same content is the same file. Raises
    ValueError."""
    import hashlib
    doc = {}
    if theirs is not None:
        try:
            doc = json.loads(theirs if theirs.lstrip().startswith("{") else pathlib.Path(theirs).read_text())
        except (OSError, ValueError) as e:
            raise ValueError(f"the settings given to a run can't be read: {type(e).__name__}") from None
        if not isinstance(doc, dict):
            raise ValueError("the settings given to a run aren't an object")
    held = login_held(env)
    doc = {**doc, "apiKeyHelper": held["apiKeyHelper"], "env": {**(doc.get("env") if isinstance(doc.get("env"), dict) else {}), **held["env"]}}
    text = json.dumps(doc, ensure_ascii=False)
    if theirs is None and not any(doc["env"].values()):
        return text
    import hubconf
    import secrets
    try:
        f = hubconf.private_tmp() / f"run-settings-{hashlib.sha256(text.encode()).hexdigest()[:32]}.json"
        tmp = f.with_name(f".{f.name}.{secrets.token_hex(4)}")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(text)
        os.replace(tmp, f)
    except OSError as e:
        raise ValueError(f"the run's settings could not be written: {type(e).__name__}") from None
    return str(f)


def auth_env(mode: str, env) -> tuple:
    out = {k: v for k, v in clean_env(env).items() if k not in LOGIN_OTHERS}
    if mode == "key":
        import names
        if _login_chosen() != "key":
            return None, _("the API key isn't the login chosen for the platform's runs (runtime.login)")
        _key, why = _read_key()
        if why:
            return None, why
        out.pop("ANTHROPIC_BASE_URL", None)   # the key goes to its own service
        out[MANAGED_VAR] = "1"
        return names.env_set(out, "RUN_LOGIN", "key"), ""
    if mode not in ("token", "subscription"):   # never another login than the one named
        return None, _("no login called {mode!r} (have: {have})", mode=mode, have=", ".join((*LOGINS, "subscription")))
    if mode != "token":  # subscription: no token; claude uses the keychain login itself
        return out, ""
    f = _token_file()
    if not f.is_file() and not _login_chosen():
        return None, _("no login chosen for the platform's runs: brunna llm set-key --agent")
    if not f.is_file():
        return None, _("{file} does not exist (the default is the headless token; to use the subscription login, "
                       "declare auth: subscription)", file=f)
    out[TOKEN_VAR], out[MANAGED_VAR] = f.read_text().strip(), "1"
    return out, ""


# what Claude Code bills per use with, ahead of any login: an API key, or a cloud provider's own billing
METERED_VARS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX",
                "CLAUDE_CODE_USE_FOUNDRY")


def billing(mode: str, env, restricted: bool = False) -> str:
    """How a run is paid for (runtime_ports' auth interface). Only a run that loads no settings file but the platform's
    (restricted) with the headless token, which only a Claude plan issues (claude setup-token), can be told: metered when
    its environment names an API key or a cloud provider (Claude Code uses those ahead of the token), unknown when it
    reaches another endpoint (ANTHROPIC_BASE_URL), else subscription. Unknown too for the interactive login (mode
    subscription), which may be a pay-per-use Console login, and for a run that loads the user's or the project's saved
    settings, which can name a key, a helper or an endpoint of their own."""
    if mode == "key":
        return "metered"
    if mode != "token" or not restricted:
        return "unknown"
    seen = dict(env or {})
    if any(seen.get(k) for k in METERED_VARS):
        return "metered"
    return "unknown" if seen.get("ANTHROPIC_BASE_URL") else "subscription"


def credentials() -> list:
    import runtime_ports
    token, creds = _token_file(), _creds_file()
    if runtime_ports.default_login(NAME) == "key":
        key, _why = _read_key()
        mine = Credential(name=_("API key"), label=_("the Anthropic API key"), mode="key", present=key is not None,
                          renew=_("brunna llm set-key --agent (make one in the Claude Console)"), path=str(_key_file()))
    elif not token.exists() and not _login_chosen():
        mine = Credential(name=_("login"), label=_("no login chosen for the platform's runs"), mode=None, present=False,
                          renew=_("brunna llm set-key --agent"))
    else:
        mine = Credential(name="headless token", label="headless token", mode="token", present=token.exists(),
                          renew=_("rerun `claude setup-token` and write it to {path}", path=token), path=str(token),
                          since=datetime.datetime.fromtimestamp(token.stat().st_mtime) if token.exists() else None,
                          max_age=datetime.timedelta(days=335), lifetime=_("one year"))
    out = [Credential(name=_("subscription login (launchd)"), label=_("claude's subscription login"), mode="subscription",
                      present=True, renew=_("log in on the hub machine (`claude` → /login)")),
           mine]
    expires, note, present = None, None, creds.exists()
    if present:
        try:
            oauth = json.loads(creds.read_text()).get("claudeAiOauth") or {}
        except ValueError:
            oauth = {}
        exp = oauth.get("refreshTokenExpiresAt")
        if exp:
            expires = datetime.datetime.fromtimestamp(exp / 1000)
        elif oauth:
            note = _(".credentials.json: no refreshTokenExpiresAt, expiry check skipped")
    out.append(Credential(name=_(".credentials.json (for SSH)"), label="~/.claude/.credentials.json", mode=None,
                          present=present, renew=_("run claude once in a terminal on the hub machine so it refreshes, "
                                                   "or /login again"),
                          path=str(creds), expires=expires, warn_before=datetime.timedelta(days=7),
                          used_by=_("used by claude under SSH"), note=note, key="ssh-file"))
    return out


def check_login(mode: str) -> str | None:
    """Whether a login works, asked without a run where that can be (the key: its list of models, which costs nothing): None =
    it does, else the error. Raises NotImplementedError for a login that takes a run."""
    if mode != "key":
        raise NotImplementedError
    key, why = _read_key()
    return why if key is None else check_key(key)


def check_key(key: str) -> str | None:
    """Whether a key works, by its list of models: None = it does, else the error (never the key)."""
    import provider_anthropic
    ok, why = provider_anthropic.health({"_key": key})
    return None if ok else why


def is_login_error(text: str) -> bool:
    """claude's login errors (Login expired, /login, 401, OAuth…); claude itself not being found also needs a person,
    so it counts too."""
    text = text or ""
    # the not-found message comes from another process (llm.py's JSON), maybe in another language: the msgid or any
    # catalog's text
    return bool(_LOGIN_ERROR.search(text)) or any(s in text for s in _.variants(NOT_FOUND))


def relocate(sid: str, old_cwd: str, new_cwd: str) -> bool:
    """The folder moved (rename, upgrade): Claude Code stores transcripts by the folder's slug, and `--resume` looks
    only in the current folder's slot, so move <sid>.jsonl (and the subagents' <sid>/) to the new folder's slot.
    Already in the new place = True; found nowhere = False."""
    import shutil
    if not re.fullmatch(r"[0-9a-f-]{36}", sid or ""):
        return False
    old_dir, new_dir = PROJECTS / slug_for_path(str(old_cwd)), PROJECTS / slug_for_path(str(new_cwd))
    if (new_dir / f"{sid}.jsonl").exists():
        return True
    if not (old_dir / f"{sid}.jsonl").exists():
        return False
    new_dir.mkdir(parents=True, exist_ok=True)
    for name in (f"{sid}.jsonl", sid):
        if (old_dir / name).exists() and not (new_dir / name).exists():
            shutil.move(str(old_dir / name), str(new_dir / name))
    return True


# ---------- completion (runtime_ports' completion interface; docs/design/llm-providers.md) ----------
# A judgment point's "answer only", run by Claude Code: all tools off, no MCP loaded, no session kept; the prompt goes
# in through stdin (argv has a length limit, and "put it all in if it fits" prompts exceed it); runs in an empty temp
# directory: running in a project copy would trigger the project's own hooks (the librarian hit that one).

from runtime_ports import CompletionResult  # noqa: E402


def _exe() -> str:
    return binary()


# ---------- distribution (docs/design/runtime-versions.md section 1): getting, installing and pinning Claude Code ----------

PACKAGE = "@anthropic-ai/claude-code"
# The oldest version the platform's runs are known to work on: the completion flags (--restricted, --strict-mcp-config,
# --no-session-persistence) and the measurements V-M1 to V-M11 were all taken on 2.1.319 (runtime-versions.md, 11-09).
# Step 2 never promotes a version below it.
MIN_VERSION = "2.1.319"
_VERSION = re.compile(r"\s*(\d+\.\d+\.\d+)")
_CHECKED: str | None = None   # the binary a conformance check runs; set in process only (check_binary), never from the environment


def check_binary(path: str | None) -> None:
    """For bin/conformance.py's child alone: make this process's runs use the binary under check. Not an environment
    variable or a flag of llm.py, so nothing a project hands a run can choose which binary runs (runtime-versions.md, the
    advisor's 11-13 rule)."""
    global _CHECKED
    _CHECKED = str(path) if path else None


# A `security` that refuses every call ("item not found"): first on PATH of every token run of a checked copy, and of a
# conformance check's runs, so no run reaches the macOS Keychain's login items through it (runtime-versions.md
# section 3a, DV5 (c); conformance_claude's auth-keychain check holds that the tool still goes through it)
SECURITY_STUB = ("#!/bin/sh\n# a platform run of Claude Code may not read the Keychain (runtime-versions.md section 3a, "
                 "DV5 (c))\nexit 44\n")


def _store() -> pathlib.Path:
    import hubconf
    return hubconf.runtimes_dir() / NAME


def platform_config_dir() -> pathlib.Path:
    """The config dir of the platform's own runs that neither resume nor fork a session (run_kind "own"): in the store,
    which no sandbox writes and the store's prune leaves alone; set only in those runs' environment (DV3)."""
    return _store() / "config"


def _platform_dir(d: pathlib.Path) -> pathlib.Path:
    """d made (mode 700) when missing; ValueError when it can't be."""
    try:
        d.mkdir(mode=0o700, parents=True, exist_ok=True)
    except OSError as e:
        raise ValueError(_("the folder {folder} a platform run of Claude Code needs can't be made: {error}", folder=d,
                           error=e.strerror or e)) from None
    return d


def _stub_dir() -> pathlib.Path:
    """The folder holding the refusing `security` (SECURITY_STUB), written when missing or changed (to a fresh name,
    then renamed: runs start at once). ValueError when it can't be there: a token run doesn't start without it."""
    d = _store() / "stub"
    f = d / "security"
    try:
        if not (f.is_file() and os.access(f, os.X_OK) and f.read_text() == SECURITY_STUB):
            _platform_dir(d)
            tmp = d / f".security-{os.getpid()}-{os.urandom(4).hex()}"
            tmp.write_text(SECURITY_STUB)
            tmp.chmod(0o700)
            os.replace(tmp, f)
    except OSError as e:
        raise ValueError(_("the refusing `security` a token run needs first on its PATH can't be written ({error}); "
                           "not run", error=e.strerror or e)) from None
    return d


NO_COPY = "no checked copy of Claude Code yet: brunna runtimes install claude makes one (the nightly brunna/update-runtimes does too)"


def checked_copy() -> tuple:
    """(the store's current copy, None) once this process holds it and it is still what was checked, or (None, why not):
    none promoted yet, or it changed after its check. In a conformance check (check_binary) the copy under check counts:
    (None, None). The ports that start platform runs read it through runtime_ports.load (runtime-versions.md section 3,
    "No checked copy, no run"); nothing falls back to another copy."""
    if _CHECKED:
        return None, None
    import runtime_store
    try:
        e, why = runtime_store.held(NAME)
    except (OSError, ValueError) as err:
        return None, _("the store of checked copies of Claude Code can't be read: {error}", error=getattr(err, "strerror", None) or err)
    if e is None:
        return None, _(NO_COPY)
    return (None, why) if why else (e, None)


def _run_copy() -> tuple:
    """(the executable, its store entry) for one run, current resolved once, held and verified (checked_copy), so the
    binary, its environment and the version recorded are the same copy whatever a promotion does meanwhile. In a
    conformance check: (the binary under check, None). Raises NoCheckedCopy."""
    if _CHECKED:
        return _CHECKED, None
    import runtime_ports
    e, why = checked_copy()
    if e is None:
        raise runtime_ports.NoCheckedCopy(why)
    return str(e.exe), e


def binary() -> str:
    """The claude a platform run starts: the one under check in a conformance child, else the store's current copy,
    held and verified (checked_copy). Never one on PATH: with no checked copy this raises NoCheckedCopy."""
    return _run_copy()[0]


def resume_exec(sid: str, env=None, written_by: str | None = None) -> tuple[list, dict]:
    """A resume of a session in a terminal (bin/lease-resume): (argv, the environment) with the checked copy, its updater
    pinned off and the hold passed on to it (it is about to be exec'd; it updates itself otherwise, V-M5). On the
    user's folder (the session is stored there); the headless token, with the refusing `security` first, only when
    the copy isn't logged in there itself (under SSH it can't read the Keychain). written_by: the version that wrote the
    session (a lease's record): resumed only when it is the copy's own or that pair passed sessions-fork, else refused
    with the reason (runtime-versions.md section 5); none recorded (an older lease) is as before. Raises NoCheckedCopy,
    Unsupported for a pair not passed."""
    import runtime_ports
    import runtime_store
    from types import SimpleNamespace
    if not re.fullmatch(r"[0-9a-f-]{36}", sid or ""):
        raise ValueError(_("not a session id: {sid}", sid=sid))
    exe, e = _run_copy()
    if written_by and e is not None:
        state, current, reason = runtime_ports.pair_state(NAME, written_by)
        if state not in ("same", "pass"):
            raise runtime_ports.Unsupported(_(
                "this session was written by Claude Code {version}, and the platform's copy {current} {how}: not resumed "
                "(brunna runtimes shows the checks)", version=written_by, current=current or e.version,
                how=_("failed to resume one ({reason})", reason=reason or runtime_ports.FORK_CHECK) if state == "fail"
                else _("hasn't been checked resuming one yet")))
    base, held = clean_env(dict(os.environ if env is None else env)), []
    run_env = _env(SimpleNamespace(env=base), own=False, entry=e)
    try:
        r = subprocess.run([exe, "auth", "status"], capture_output=True, text=True, timeout=60, env=run_env,
                           stdin=subprocess.DEVNULL)
        logged_in = r.returncode == 0 and '"loggedIn": true' in r.stdout
    except (OSError, subprocess.SubprocessError):
        logged_in = False
    if not logged_in and runtime_ports.default_login(NAME) == "token":   # never a login that wasn't chosen
        with_token, _why = auth_env("token", base)
        if with_token is not None:
            run_env = carried_env(None, _env(SimpleNamespace(env=with_token), own=False, entry=e))
            held = ["--settings", held_settings(with_token)]
    runtime_store.inheritable(NAME)
    return [exe, "--resume", sid, *held], token_piped_for_exec(run_env)   # its caller execs into it in the project's folder


def install_blocker() -> str | None:
    """Why the store's copies of Claude Code can't be installed on this machine (the vendor publishes no build for it),
    or None. Nothing else is needed: the copy is the vendor's native executable, downloaded (no node, no npm)."""
    if _platform() is None:
        import platform
        return _("Claude Code publishes no build for this machine ({system} {machine})", system=sys.platform,
                 machine=platform.machine())
    return None


# The vendor's native builds (what its own installer downloads): <DOWNLOADS>/latest says the newest version,
# <DOWNLOADS>/<version>/manifest.json each platform's executable's sha256 and size, <DOWNLOADS>/<version>/<platform>/claude
# the executable. The same bytes as npm's platform package (measured 12-08 on 2.1.336, darwin-arm64), with no node to run
# them. The manifest is also PGP-signed (manifest.json.sig), which isn't checked yet: like npm's integrity hash, the
# checksum comes over HTTPS from the vendor (runtime-versions.md, "12-08: the native builds")
DOWNLOADS = "https://downloads.claude.ai/claude-code-releases"
NATIVE_EXE = pathlib.Path("bin") / "claude"   # where install() puts it inside the version folder (beside .lock, installed.json)
NATIVE_RECORD = "native.json"   # beside it: the manifest's sha256 and size it was checked against
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class _NotThere(RuntimeError):
    """The vendor answered 404: no such file (a version or a build it doesn't publish). Any other failure, a 403 among
    them (a block, a limit), is a plain RuntimeError: it can't be told."""


def _platform() -> str | None:
    """The vendor's name for this machine's build (darwin-arm64, linux-x64-musl…), as its installer works it out, or None."""
    import platform
    system = {"darwin": "darwin", "linux": "linux"}.get(sys.platform)
    arch = {"x86_64": "x64", "amd64": "x64", "arm64": "arm64", "aarch64": "arm64"}.get(platform.machine().lower())
    if system is None or arch is None:
        return None
    if system == "darwin" and arch == "x64":   # an x64 process under Rosetta on Apple silicon: the native build
        try:
            r = subprocess.run(["/usr/sbin/sysctl", "-n", "sysctl.proc_translated"], capture_output=True, text=True,
                               timeout=10, stdin=subprocess.DEVNULL)
            arch = "arm64" if r.stdout.strip() == "1" else arch
        except (OSError, subprocess.SubprocessError):
            pass
    if system == "linux" and _musl():
        return f"linux-{arch}-musl"
    return f"{system}-{arch}"


def _musl() -> bool:
    """A musl Linux, as the vendor's installer tells it: its loader, else ldd's own words about /bin/ls."""
    if pathlib.Path("/lib/libc.musl-x86_64.so.1").exists() or pathlib.Path("/lib/libc.musl-aarch64.so.1").exists():
        return True
    try:
        r = subprocess.run(["ldd", "/bin/ls"], capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return False
    return "musl" in (r.stdout + r.stderr)


def _get(url: str, limit: int = 1 << 20) -> bytes:
    """A small file from the vendor (a version, a manifest). Raises _NotThere on a 404, else RuntimeError: the error's
    kind only, never a body."""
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


def _npm_env() -> dict:
    """For raising the user's own nvm copy (install_global): npm is a `#!/usr/bin/env node` script, so PATH must find
    nvm's node. None of the caller's npm settings (a sandboxed session points npm's cache into its own repo)."""
    import hubconf
    env = {k: v for k, v in os.environ.items() if not k.lower().startswith("npm_config_")}
    env.update(PATH=hubconf.LAUNCHD_PATH, npm_config_cache=str(hubconf.runtimes_dir() / ".npm-cache"))
    return env


def user_copy() -> pathlib.Path | None:
    """The user's own claude, the one nvm's npm installs globally (section 8), or None."""
    import hubconf
    d = hubconf.nvm_bin()
    return d / "claude" if d and (d / "claude").exists() else None


def install_global(version: str) -> None:
    """Raise the user's own copy (nvm's global one) to this version; npm checks each tarball's integrity as it installs.
    Raises RuntimeError, also when the copy doesn't say the version afterwards."""
    if not re.fullmatch(r"\d+\.\d+\.\d+", version or ""):
        raise RuntimeError(_("not a version: {version!r}", version=version))
    try:
        env = {k: v for k, v in _npm_env().items() if k != TOKEN_VAR and k not in METERED_VARS
               and not k.startswith(("ANTHROPIC_", "CLAUDE_CODE_"))}
        r = subprocess.run([_npm(), "install", "-g", f"{PACKAGE}@{version}", "--no-audit", "--no-fund"],
                           capture_output=True, text=True, timeout=900, env=env, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as e:
        raise RuntimeError(_("npm install did not run: {error}", error=type(e).__name__)) from e
    if r.returncode != 0:
        raise RuntimeError(_("npm install failed (exit {code})", code=r.returncode))
    exe = user_copy()
    if exe is None or version_of(exe) != version:
        raise RuntimeError(_("the installed claude does not say version {version}", version=version))


def _npm() -> str:
    import hubconf
    d = hubconf.nvm_bin()
    return str(d / "npm") if d else "npm"


def latest() -> str:
    """The newest version the vendor publishes (its `latest`, npm's latest tag too). Raises RuntimeError with the reason
    when it can't be told."""
    got = _get(f"{DOWNLOADS}/latest", 64).decode("utf-8", "replace").strip()
    if not _SEMVER.match(got):
        raise RuntimeError(_("the vendor's latest version can't be read"))
    return got


def _manifest(version: str) -> dict | None:
    """This version's entry for this machine in the vendor's manifest ({checksum, size}), None when the vendor doesn't
    publish the version (HTTP 404) or no build of it for here. Raises RuntimeError when it can't be told."""
    plat = _platform()
    if plat is None:
        return None
    try:
        doc = json.loads(_get(f"{DOWNLOADS}/{version}/manifest.json"))
    except _NotThere:
        return None
    except ValueError:
        raise RuntimeError(_("the vendor's manifest of {version} can't be read", version=version)) from None
    platforms = doc.get("platforms") if isinstance(doc, dict) and doc.get("version") == version else None
    if not isinstance(platforms, dict):
        raise RuntimeError(_("the vendor's manifest of {version} can't be read", version=version))
    got = platforms.get(plat)
    if not isinstance(got, dict):
        return None
    if not _SHA256.match(str(got.get("checksum") or "")) or not isinstance(got.get("size"), int) or got["size"] <= 0 \
            or got.get("binary", "claude") != "claude":
        raise RuntimeError(_("the vendor's manifest of {version} has no usable checksum for {platform}", version=version,
                             platform=plat))
    return {"checksum": got["checksum"], "size": got["size"]}


def publishes(version: str) -> bool:
    """Whether the vendor publishes this version for this machine (a session's version is installed into the store only
    then, runtime-versions.md section 6). Raises RuntimeError when it can't be told."""
    return bool(_SEMVER.match(version or "")) and _manifest(version) is not None


def _download(url: str, dest: pathlib.Path, size: int, checksum: str) -> None:
    """The executable into dest, refused unless exactly size bytes with this sha256. Raises RuntimeError."""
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
                if got > size:
                    raise RuntimeError(_("the download is larger than the manifest says"))
                h.update(chunk)
                f.write(chunk)
    except urllib.error.HTTPError as e:
        raise RuntimeError(_("{url}: HTTP {code}", url=url, code=e.code)) from None
    except (OSError, http.client.HTTPException) as e:
        raise RuntimeError(_("the download failed: {error}", error=type(e).__name__)) from None
    if got != size or h.hexdigest() != checksum:
        raise RuntimeError(_("the download doesn't match the vendor's checksum"))


def install(version: str, folder) -> pathlib.Path:
    """Install exactly this version, the vendor's native executable for this machine, into folder (bin/claude) and return
    it. Its size and sha256 are checked against the vendor's manifest as it downloads, and recorded beside it
    (native.json) for the distribution check. Nothing of the vendor's runs to install it; asking it its version then
    runs it with a home of its own. Raises RuntimeError with the reason."""
    folder = pathlib.Path(folder)
    if not _SEMVER.match(version or ""):
        raise RuntimeError(_("not a version: {version!r}", version=version))
    if (why := install_blocker()):
        raise RuntimeError(why)
    entry = _manifest(version)
    if entry is None:
        raise RuntimeError(_("the vendor publishes no build of {version} for {platform}", version=version,
                             platform=_platform()))
    exe = folder / NATIVE_EXE
    exe.parent.mkdir(parents=True, exist_ok=True)
    part = exe.with_name(".claude.part")
    _download(f"{DOWNLOADS}/{version}/{_platform()}/claude", part, entry["size"], entry["checksum"])
    part.chmod(0o755)
    part.rename(exe)
    (folder / NATIVE_RECORD).write_text(json.dumps({"version": version, "platform": _platform(), **entry}) + "\n")
    # asking it its version runs the candidate's code: with a home of its own and the updater off, never the live home
    if version_of(exe, env={"HOME": str(folder), "DISABLE_AUTOUPDATER": "1", "LANG": os.environ.get("LANG", "C")}) != version:
        raise RuntimeError(_("the installed claude does not say version {version}", version=version))
    return exe


def version_of(exe, env: dict | None = None) -> str | None:
    """The version this claude says it is (`claude --version`), or None. env: the environment to run it in (a candidate
    is run only inside a throwaway world's, never the live home's); its PATH is kept first, the platform's after it."""
    import hubconf
    run_env = dict(os.environ if env is None else env)
    run_env["PATH"] = ":".join(p for p in (run_env.get("PATH"), hubconf.LAUNCHD_PATH) if p)
    try:
        r = subprocess.run([str(exe), "--version"], capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
                           env=run_env)
    except (OSError, subprocess.SubprocessError):
        return None
    m = _VERSION.match(r.stdout)
    return m.group(1) if r.returncode == 0 and m else None


# The conformance checks of a Claude Code binary are bin/conformance_claude.py's (runtime-versions.md section 2).


NPM_SINK = ".npm-sink"


def pin_env(folder) -> dict:
    """What keeps a run of this copy from updating itself (V-M5): the updater off, and npm's global prefix at a sink of
    the store's own beside the copies (<store>/claude/.npm-sink), so an updater that ignored the flag writes nowhere
    that runs. Never the copy's folder: every tool and hook a run starts inherits the prefix, so an unsandboxed run's
    `npm install -g` would write into the copy, of which verify checks only the executable."""
    return {"DISABLE_AUTOUPDATER": "1", "npm_config_prefix": str(pathlib.Path(folder).parent / NPM_SINK)}


def completion_command(req, exe: str | None = None) -> list:
    """The argv of a completion (complete() runs it; conformance_claude checks the same one has no tools)."""
    # --restricted: no settings file or rules file of any folder (real run: docs/design/mailbox-session-first.md, step 3's record).
    # stream-json: complete() reads the run's init event and every tool_use as they come (runtime-versions.md section 4)
    cmd = [exe or _exe(), "-p", "--restricted", "--tools", "", "--strict-mcp-config", "--no-session-persistence", "--output-format",
           "stream-json", "--verbose"]
    if req.model:
        cmd += ["--model", req.model]
    if req.system:
        cmd += ["--append-system-prompt", req.system]
    if req.schema is not None:
        cmd += ["--json-schema", json.dumps(req.schema, ensure_ascii=False)]
    if req.max_cost_usd is not None:
        cmd += ["--max-budget-usd", f"{req.max_cost_usd:.6f}"]
    return cmd


def completion_tools(schema) -> set:
    """The only tools a completion's run may list (V-M7): none, or with a schema only the one that returns it."""
    return {"StructuredOutput"} if schema is not None else set()


def _tools_alert(point: str, why: str | None) -> None:
    """A completion whose run had a tool beyond the pinned set is a safety stop the owner hears of, per point (once,
    reminded every 24 hours, said again once that point's run is seen clean); a broken alert doesn't change the
    outcome."""
    try:
        import alert
        alert.once(f"completion-tools:{NAME}:{point}", [why] if why else [],
                   _("{point}: Claude Code's completions run with no tools again", point=point),
                   ids=["tools"] if why else [])
    except Exception:
        pass


def _read_completion(proc, allowed: set, point: str) -> tuple:
    """Reads a completion's stream-json as it comes: (the result event or None, why the result is refused or None,
    whether an init event came). The init event lists the run's tools; any beyond the allowed set, or a list that can't
    be read, ends the run there. A tool_use of another name refuses the result. No init event before a result that
    isn't an error refuses it too: what it ran with can't be told."""
    init_seen, result, why = False, None, None
    for line in proc.stdout:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if not isinstance(e, dict):
            continue
        if e.get("type") == "system" and e.get("subtype") == "init":
            init_seen = True
            tools = e.get("tools")
            if not isinstance(tools, list):   # a list it can't read is no evidence of none
                why = _("the run of {point} gave an init event whose tools can't be read: ended, its result refused",
                        point=point)
                break
            extra = sorted({str(t) for t in tools} - allowed)
            if extra:
                why = _("the run of {point} listed tools a completion never has ({tools}): ended, its result refused",
                        point=point, tools=", ".join(extra[:8]))
                break
        elif e.get("type") == "assistant":
            used = [c.get("name") for c in ((e.get("message") or {}).get("content") or [])
                    if isinstance(c, dict) and c.get("type") == "tool_use"]
            if (bad := sorted({str(n) for n in used if n not in allowed})):
                why = _("the run of {point} used a tool a completion never has ({tools}): its result refused", point=point,
                        tools=", ".join(bad[:8]))
                break
        elif e.get("type") == "result":
            result = e
            if not init_seen and not e.get("is_error"):   # an error (a lost login) is the run's own failure, said as it is
                why = _("the run of {point} gave no init event before its result, so its tools can't be told: its result "
                        "refused", point=point)
            break
    return result, why, init_seen


def complete(req, conf) -> CompletionResult:
    import tempfile
    import threading
    import runtime_ports
    env, why = auth_env(conf.get("auth") or runtime_ports.default_login(NAME), os.environ)
    if env is None:
        return CompletionResult(False, stop="error", error=why, started=False)
    env["HUB_LLM_POINT"] = req.point   # the process started (hooks included) knows it's a platform headless call
    try:
        exe, copy = _run_copy()
        cmd = completion_command(req, exe)
        env = _env(type("T", (), {"env": env})(), own=True, entry=copy)
    except (runtime_ports.Unsupported, ValueError) as e:   # no checked copy, or no stub: not run, said
        return CompletionResult(False, stop="error", error=str(e), started=False)
    version = copy.version if copy else None
    import hubconf
    try:
        tmp = tempfile.TemporaryDirectory(prefix="hub-completion-", dir=hubconf.private_tmp(), ignore_cleanup_errors=True)
    except OSError as e:   # the secrets folder read-only, the disk full: no folder for it, not a crash
        return CompletionResult(False, stop="error", error=_("could not make a folder for the run: {e}", e=e), started=False)
    with tmp as cwd:
        try:
            with login_passed(env) as (env, fds):
                proc = subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                        text=True, env=env, pass_fds=fds)
        except NoKey as e:
            return CompletionResult(False, stop="error", error=str(e), runtime_version=version, started=False)
        except FileNotFoundError:
            return CompletionResult(False, stop="error", error=_(NOT_FOUND), runtime_version=version, started=False)
        errs: list = []

        def feed():
            try:
                proc.stdin.write(req.prompt)
                proc.stdin.close()
            except (OSError, ValueError):   # it ended before reading it all
                pass
        threading.Thread(target=feed, daemon=True).start()
        drain = threading.Thread(target=lambda: errs.append(proc.stderr.read()), daemon=True)
        drain.start()
        timer = threading.Timer(req.timeout_s, proc.kill)
        timer.start()
        out, refused, init_seen = None, None, False
        try:
            out, refused, init_seen = _read_completion(proc, completion_tools(req.schema), req.point)
            if refused:
                proc.kill()
            else:
                for _rest in proc.stdout:   # what follows the result, read to the end so the run ends on its own
                    pass
            code = proc.wait()
        except BaseException:
            proc.kill()   # never left running
            proc.wait()
            raise
        finally:
            timed_out = not timer.is_alive() and not refused and out is None
            timer.cancel()
            proc.stdout.close()
        drain.join(timeout=10)
        stderr = errs[0] if errs and isinstance(errs[0], str) else ""
    if refused:
        _tools_alert(req.point, refused)
        return CompletionResult(False, stop="error", error=refused, runtime_version=version)
    if out is None and timed_out:
        return CompletionResult(False, stop="error", error=_("over {seconds} {seconds:second|seconds}", seconds=req.timeout_s),
                                runtime_version=version)
    if out is not None and init_seen:   # a clean run seen whole: only that says a refusal is over
        _tools_alert(req.point, None)
    if out is None:
        return CompletionResult(False, stop="error", error=_("exit {code}: {detail}", code=code,
                                                                    detail=stderr.strip()[-300:]), runtime_version=version)
    usage = out.get("usage") or {}
    tokens_in = sum(usage.get(k) or 0 for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")) or None
    cached = {"cache_read_tokens": usage.get("cache_read_input_tokens") or 0,
              "cache_write_tokens": usage.get("cache_creation_input_tokens") or 0} if tokens_in else {}
    if code != 0 or out.get("is_error"):
        text = str(out.get("result") or stderr.strip())[-300:]
        return CompletionResult(False, stop="error", error=_("exit {code}: {detail}", code=code, detail=text), capped=out.get("subtype") == CAP_STOP,
                                refused=_refused(out),
                                input_tokens=tokens_in, output_tokens=usage.get("output_tokens"),
                                cost_usd=out.get("total_cost_usd"), runtime_version=version, **cached)
    so = out.get("structured_output")
    return CompletionResult(True, text=json.dumps(so, ensure_ascii=False) if so is not None else str(out.get("result") or ""),
                            stop="end", input_tokens=tokens_in, output_tokens=usage.get("output_tokens"),
                            cost_usd=out.get("total_cost_usd"), runtime_version=version, **cached)


def health(conf) -> tuple:
    """No request made (the hourly claude-login already makes real ones): whether the checked copy is there and whether
    the login to use is there."""
    import runtime_ports
    e, why = checked_copy()
    if e is None and not _CHECKED:
        return False, why
    env, why = auth_env(conf.get("auth") or runtime_ports.default_login(NAME), {})
    return (env is not None), why
