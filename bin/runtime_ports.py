"""The runtime's interfaces (ports): the platform depends only on what is defined here; Claude Code is just one
implementation. Design: docs/design/runtime-abstraction.md.

One implementation = one module (`runtime_<name>.py`) providing the functions each interface below requires; the
Strategy chooses "which module". `load()` **checks mechanically** that the module provides every function and refuses
to load it if any is missing; the contract tests (tests/test_runtime_contracts.py) find every implementation from
RUNTIMES automatically, so a third implementation can't be added without going through the contract tests.

The current interfaces (the other layers get added one at a time, following the design doc's steps):
  (layer 5, reading conversation records, is no runtime's: the owner's sessions are read from whatever agent made
  them, bin/sessions.py with its sessions_<tool>.py sources)
  agent (layer 1, a single run):
    run(task: Task) -> TaskResult                       run a judgment point once (prompt, working directory, model,
                                                        output schema, timeout)
    describe(task: Task) -> list[str]                   how it would run (for llm.py --dry-run; the content is the
                                                        runtime's own)
    The failure policy (on_failure, job.failed, schema validation, cost accounting) stays in llm.py, not in the
    runtime (design principle 10).
    Task.spec is the judgment point's declaration (contracts/llm-points.yaml); it still has Claude-specific fields
    (allowed_tools, permission_mode…), to be replaced once layer 2's neutral policy (another session) is settled;
    until then only the runtime itself reads those fields, llm.py doesn't.
  lifecycle (layer 3, events): the platform's own event names (EVENTS); each runtime wires its native hooks to
  `bin/hub-event <event>`
    parse_event(event, raw) -> HubEvent | None          native hook input → a neutral event (None if no real session
                                                        is running)
    unusable(event, raw) -> str | None                   optional: why an input gave no event: None for no session at
                                                         all (empty input), else a neutral reason hub-event logs
                                                         (docs/design/runtime-versions.md section 6)
    inject(event, text) -> str                           text to put into the agent's context → the native output
                                                         format ("" if this event can't take it)
    deny(event, reason) -> str                           block this action → the native output format
    install_lifecycle(workspace, check=False) -> bool    install the hooks in this project (the platform's replaced
                                                         with new ones, the user's own kept); whether that changed
                                                         anything. check=True only says whether it would, writing
                                                         nothing (an applier's plan)
    remove_lifecycle(workspace, check=False) -> bool     optional: the platform's hooks out of this project, the
                                                         user's own kept (brunna uninstall); whether that changed
                                                         anything. Without it, uninstall says the hooks stay
  instructions (layer 4, rules file): which file the runtime reads that the rules and memory notes go into (the
  content is the platform's, templates/)
    instructions_file(workspace) -> Path                 the file the platform-managed block is written into
                                                         (untracked)
    local_ignores() -> list[str]                         this runtime's local-only files (relative to the project
                                                         folder), to add to .git/info/exclude
                                                         (.agent-memory is the platform's own, not listed here)
  RULES_FILE_NAMES (a module constant, any runtime)      the names its agent takes as rules from a folder it works in
                                                         or reads (rules_file_names(): every registered runtime's, so a
                                                         memory branch holds none, bin/memory_paths.py)
  credential_paths() (optional)                          {"dirs": [...], "files": [...]}: where its login is kept, read
                                                         each time (its home can be configured); credential_paths()
                                                         here: every installed runtime's, unreadable in every sandbox
                                                         (policy.py credentials)
  sandbox_git_env() (optional)                           what its own sandbox sets for git in every command its
                                                         sessions run, as exact values: {"ssh_commands": [str],
                                                         "ssh_command_patterns": [regex, matched whole: a value that
                                                         carries a per-run port], "proxy_urls": [regex],
                                                         "proxy_auth": [str], "safe_directory": bool};
                                                         sandbox_git_env() here: every
                                                         protected runtime's, which git_allow.sandbox_set drops and
                                                         nothing else (docs/design/git-broker.md, step 4)
  tool_servers: which of the environment's tool servers a run would load (a judgment point declaring
  `tool_servers: allowed_only` denies every one its allow list doesn't name; policy.tool_server_denials)
    ambient_servers(task) -> list[str] | None            the servers this run would load from its environment (the
                                                         user's, the project's, plugins', the account's connectors), in
                                                         the runtime's own server ids, found for that run (its folder,
                                                         its login); None = it loads none of them (only what the
                                                         platform gives it). Can't tell → ValueError: the run doesn't
                                                         happen
    servers_named(task) -> list[str]                     the servers the run's allow list names a tool of (same ids)
    The servers to deny go back in Task.deny_servers; the runtime denies each one whole.
  run_server: the platform's own tool server attached to a run (docs/design/confined-mail-tools.md M2): a confined run
  sends its mail through it, never a shell
    run_server(task) -> task                             task.servers made final for this runtime (a tool the run's own
                                                         rules give no use for taken out); the runtime then starts each
                                                         server for the run, allows only its tools, and adds no other rule.
                                                         A runtime without it runs no point that would get the mail tools
  credential_tools: a credentials job's rules (docs/design/platform-credentials.md C6)
    tools_named(task, server_id) -> tuple[str]           the tools of that server the run's own rules name, as the
                                                         server calls them (the platform's bridge lets only those through)
    rules_tools_named(rules, server_id) -> list[str]     the same for a job's allow: list
    credential_rules_problems(rules, servers) -> list[str]   why a job holding credentials for these servers may not
                                                         have these rules (code, a path outside its folder, a server
                                                         it holds none for, a server with no tool named); [] = it may
    sealed(task) -> bool                                 whether the run loads only the servers the platform gives it
  rule_check: what a confined run's own rules may be (docs/design/project-agent-calls.md A2): checked when every
  settings: platform run starts, never a registry validation error; a runtime without it runs none of them
    rule_problems(task, *, sandboxed, network, untrusted) -> list[str]   why this run's own rules (the point's, the
                                                         caller's, the job's; never what the platform adds) don't start,
                                                         one sentence each for people; [] = it may start
    rules_problems(rules, *, sandboxed, network, untrusted, cwd=None, servers=True) -> list[str]   the same for a
                                                         job's or a declared agent's allow: list (servers: the ids its
                                                         credentials: give it, or True; False: the
                                                         run loads no tool servers, so a rule naming one is refused)
                                                         alone (registry.py check and the status page list them)
    command_rules(rules) -> list[str]                    those of a job's rules that start a command, whose program
                                                         runs with the run's sandbox, not its tool rules
                                                         (registry.py check --secrets-report)
  control: the files in a project folder the runtime loads settings, hooks and tools from. A sandboxed project's own
  processes must never write them (its sessions would run what it put there, outside its sandbox); the platform
  writes the settings itself
    control_paths() -> list[(name, tree)]                names matched at any depth under the project folder; tree:
                                                         the whole subtree, else only that folder entry itself (so it
                                                         can't be moved away or replaced)
    session_folders(workspace) -> list[Path]             where sessions of this project start (the folder, its
                                                         worktrees): each gets the platform's settings
    foreign_controls(workspace, owned=None[, reach, folders, bare, rendered]) -> list[str] what in the folder would make its sessions run something the
                                                         platform didn't put there (committed hooks, tool servers);
                                                         owned(rel) → True for an entry the platform installed and that
                                                         is still exactly as installed (skills_sync.owned): not foreign
    SKILL_DIRS (optional) = (rel, …)                     the folders, relative to a session folder, it loads a project's
                                                         skills from (`brunna skills sync` installs there;
                                                         docs/design/skills-sync.md); none: no skills installed for it
    skill_notes(files) -> list[str] (optional)           what to show the owner first about a skill's files
    SKILL_REFUSED (optional) = (name, …)                 names that make a skill folder something it loads as code (a
                                                         plugin's manifest): refused at any depth inside a skill
                                                         ({rel: bytes}) before installing it (e.g. hooks it declares)
    control_root() -> (folder, writable names) (optional) the tool's own folder in the project and the entries in it
                                                         that stay writable (its worktrees): a sandboxed project's
                                                         services and jobs create or change nothing else in it (one
                                                         rule, docs/design/runtime-versions.md section 7)
    control_folders() -> [name]  (optional)        protected names (control_paths) that are folders: where none is
                                                   there, Linux makes an empty one before binding it read-only
                                                   (landlock_mounts; a name that isn't there can't be bound)
  sessions (part of layer 1):
    alive(sid) -> bool, live_sessions() -> set[str] (raises SessionsUnknown when the lookup fails: never an empty set for
    "couldn't look"), context_size(sid) -> int | None (how many tokens resuming would
    load)
    current_session(env) -> str | None                   which session the current process belongs to (for hubbus
                                                         send to record the sender)
  wake (optional; docs/design/mailbox-runtimes.md B1): nudge a live session when a letter arrives for it
    wake(sid, text) -> bool                              ask that session to start a turn with this short notice (never
                                                         the letter itself: that stays on the bus and the session's hook
                                                         delivers it); True = handed over, False = it could not be. A
                                                         runtime without it is Unsupported: letters wait for the next
                                                         hook as before
    can_wake(sid) -> bool                                whether a wake would be handed over now, without asking for one
  session_status (optional; docs/design/mailbox-session-first.md): what a session is doing, for routing a letter
    session_status(sid) -> str                           one of SESSION_STATUSES. Cheap, and it fails safe: a session it
                                                         can't find is "unknown", which counts as idle; a look that
                                                         failed (an error, a listing a new version changed) is
                                                         "unlisted": a letter is routed to it but it isn't woken
                                                         (docs/design/runtime-versions.md section 5)
    session_statuses(sids, deadline=None) -> {sid: str}  optional: the same for many sessions in one look, for a runtime
                                                         whose look returns them all anyway (a tick asks it once);
                                                         deadline: the time.monotonic() its look ends by (the tick's
                                                         budget), past it unlisted
  session_summary (optional; same design, "The last reply"): how a session's last reply ended
    session_summary(sid) -> str | None                   what wait kept (below); None: nothing is kept
    Outside the port, a runtime may also provide wake_address(env) -> dict | None: what a session's hook environment
    says about reaching that session, which the platform keeps in secrets_dir()/sessions/<sid>.json (mode 600; in no
    sandbox, the bus, .state or the backup) for wake to use; wait(raw, env, keep_last=False) -> (exit code, stderr, how):
    a hook that waits for a wake (`hub-event wait`; its files go in the same folder, hubconf.session_file), keep_last
    saying whether this session's project lets it keep the end of the last reply (its privacy label);
    wake_gap(sid) -> str | None: why can_wake is false, one of WAKE_GAPS (the status page says it); unsupported(port) ->
    str | None: why it lacks a port (doctor shows it in the feature table instead of only the port's name);
    note(port) -> str | None: what to know about a port it has (doctor shows it after "available"); and
    inside_own_sandbox(env) -> bool: whether this process runs in that tool's own sandbox, which may refuse reading the
    process table (current_session's word then);
    session_pid(env) -> int | None: the session's own process, from a hook's environment, which the platform records
    beside the session's id (record_session below; its live_sessions adds recorded_sessions(<its name>)), so a session
    whose id is on no command line (a fork) still counts as live; with person_session(pid, env) -> bool: whether that
    session is one a person works in (a headless run gets no record)
  What a runtime's hooks do besides the ports, declared as module constants (docs/design/runtime-codex.md, Step 2), each
  absent meaning what Claude Code does:
    EVENTS_MAPPED            the EVENTS its hooks deliver (absent: all)
    TELLS_ON                 the events where a letter a hook shows is measured to reach the model (absent: every one with
                             mail); at the others its hooks record presence and tell nothing (hubbus.mail_text show="none")
    LETTERS_AS_NOTICE        its injected context outranks the user (a system or developer role): a hook shows letters as a
                             notice of ids and the `brunna inbox` pointer, never a letter's text
    RULES_AT_START           it has no rules file: the platform's rules go into its session-start context
                             (rules_note(doc) -> str adds its own lines; doc: the project's registry entry, {} outside one)
    PLATFORM_RUNS_FIRE_HOOKS a platform run can't skip the user's hooks: hub-event does nothing under HUB_LLM_POINT
    SESSION_STALE_S          one process runs many of its sessions (a daemon): the records are keyed by session, never drop
                             each other, and stop counting after this long without a hook (record_session stale_s)
    END_BUDGET_S             the tool kills a session-end hook after this long: slow handlers there are detached
    USER_LEVEL_HOOKS         its hooks are the user's, installed only by the owner (`brunna user-settings --install
                             --runtime <name>`, its user_install(apply)); install_lifecycle is a per-project no-op
  auth (layer 6, login): the platform says only "which kind of login" (mode: token = a long-lived credential for
  unattended use, subscription = the interactive login, for jobs that need connectors; the names follow the auth field
  of contracts/llm-points.yaml); where the credentials are and what the environment variables are called is the
  runtime's business
    auth_env(mode, env) -> (env | None, reason)          the environment variables to give the agent for this kind of
                                                         login (starting from env, with this runtime's own credential
                                                         variables cleared first); credentials missing →
                                                         (None, a reason for a person to read)
    clean_env(env) -> dict                               remove this runtime's credential variables (before handing
                                                         over to someone else, or to use the default login)
    credentials() -> list[Credential]                   which logins this machine has, whether present, when they
                                                        expire (values never read or printed)
    check_login(mode) -> str | None                      optional: whether a login works, asked without a run (None: it
                                                         does); NotImplementedError: this one takes a run
    is_login_error(text) -> bool                         whether this error message is a login problem (a person has
                                                         to deal with it) or something else (timeout, quota…)
    session_cost(sid) -> float | None                    optional: what a session's record says it had cost, where a run
                                                         that resumes one reports the whole conversation's total
                                                         (bin/usage_log.py); None: can't be told
    billing(mode, env, restricted) -> subscription | metered | unknown
                                                         how a run with this login and these environment variables
                                                         (auth_env's) is paid for; restricted: the run loads no
                                                         settings file but the platform's. llm.py's gate for a model
                                                         strength a project chose (docs/design/project-agent-calls.md
                                                         A5): unknown is refused, metered needs the owner's
                                                         metered_models and counts toward the daily budget
  completion (a judgment point's "answer only"; docs/design/llm-providers.md): the model has no tools and touches no
  files
    complete(req: CompletionRequest, conf: dict) -> CompletionResult   conf = this provider's settings in {settings}
                                                        llm.providers (the key is read by completion.py and put in
                                                        conf["_key"]; implementations don't look for credentials)
    health(conf) -> (ok, reason)                         the smallest check (preferably one that spends no tokens, e.g.
                                                         listing models)
    Besides runtimes (Claude Code run with its tools off), providers that only do completion also implement this
    interface (PROVIDERS).
    JSON parsing, validation, retries, truncation, backoff and accounting are in completion.py, not in the
    implementations.
  stream (translating a long-running session's output; docs/design/lease-contract-neutral.md):
    action(tool, input) -> (kind, collab, target, summary)   tool → KINDS/COLLABS; target is for judging, summary for
                                                             people
    parse_stream(line) -> list[StreamEvent]             one line of the runtime's native output → neutral conversation
                                                        events
    classify_exit(code, stderr_tail) -> StreamEvent      the process ended: not logged in (agent_login) or crashed
                                                         (process_crashed)
    resumable(sid) -> bool                               whether this conversation can still be resumed (its record
                                                         still exists)
    resume_command(sid) -> (command, hint)               the command to resume it in a terminal and a sentence for
                                                         people
    relocate(sid, old_cwd, new_cwd) -> bool              the project folder moved (rename, upgrade): make this
                                                         conversation resumable in the new folder too
  run_command (a branch call's baseline, docs/design/delegated-branches.md D2): one command under the profile a branch
  call's run gets in that export, with the environment its shell would have; never a model:
    run_command(cwd, command, timeout_s, env) -> CommandResult   env carries the export's mark (HUB_DELEGATE_EXPORT);
                                                        Unsupported when the folder, the binary or its checks don't allow it
    command_key(cwd, env) -> str                        a digest of what run_command runs under there (the profile with
                                                        the run folder's own path taken out, the binary, the adapter), the
                                                        same for two exports of one commit: the baseline's cache key
    folder_refusal(cwd) -> str | None (optional)         why a long-running session doesn't start in this folder: it
                                                         would load code the folder holds that runs as the user (Claude
                                                         Code: a plugin in a skills folder); the lease runner asks before
                                                         opening a lease, and the runtime's own runs refuse it too

More than one runtime the user opens sessions with ({settings} runtime.installed; docs/design/mailbox-runtimes.md A1):
installed(), qualify(name, id) / runtime_of(sid) between a runtime's own session ids and the platform's (bare for
runtime.bare_ids, <runtime>:<id> otherwise), Sessions (the sessions port over every installed runtime, each call routed
by the session's runtime), current_session (the nearest ancestor process a runtime claims, when several answer).

Standard library only; the system python3 (3.9) can import it too (hubbus uses that one).
"""
from __future__ import annotations

import datetime
import importlib
import os
import sys
import threading
from typing import NamedTuple

import i18n

_ = i18n.domain(__file__)

# Registration table: name → module. Several runtimes can be registered at once; each session uses its own (design
# principle 9).
RUNTIMES = {"claude": "runtime_claude", "fake": "runtime_fake", "none": "runtime_none", "command": "runtime_command",
            "acp": "runtime_acp", "codex": "runtime_codex", "antigravity": "runtime_antigravity"}
DEFAULT = "claude"   # the default when hub.json has no runtime.default
# Whose a hook is when it doesn't say (`hub-event <event>` with no --runtime): every hook written before hooks named their
# runtime is Claude Code's, so it is that one, never runtime.default's, which may be another agent by now
# (docs/design/runtime-codex.md, step 0)
UNNAMED_HOOKS = DEFAULT
# those implementing only the completion interface (LLM APIs): hub.json llm.providers' impl names these, or the name of
# any runtime with a completion interface
PROVIDERS = {"anthropic": "provider_anthropic", "openai": "provider_openai", "ollama": "provider_ollama"}

# The judgment points the platform runs only in its own throwaway worktree (bin/propose_apply.py marks the run with
# HUB_THROWAWAY_COPY). A runtime that can only be trusted there declares THROWAWAY_ONLY = True (runtime_acp: the agent
# decides when to ask, so nothing else holds it to a point's limits); config check refuses to pin it on other points,
# and doctor lists what it would refuse.
THROWAWAY_POINTS = ("mailbox-propose",)
# Judgment points whose callers pass the default runtime's own arguments (resuming a session): they cannot be pinned
# to another runtime (hub.json llm.points.<point>.runtime), which would drop those arguments.
RUNTIME_ARG_POINTS = ("mailbox-conversation", "lease-handover")
RESUME_POINT = "mailbox-conversation"   # what a background fork of a session runs (Sessions.can_resume, llm.py --session)


# What a runtime needs for its sessions in a sandboxed project to be served (hub-event, render-project-settings): the platform
# protects the files its sessions load settings and hooks from, and can confine its runs. A runtime without both gets
# nothing from the platform's hooks there (fail closed), and doctor says, per sandboxed project, whose sessions are confined
CONFINED_SESSION_PORTS = ("control", "confine")


def tells_later(sid) -> bool:
    """Whether this session's hooks show letters after its start: its runtime's TELLS_ON names an event besides
    session_start, or it declares none (an MCP id, or one of no runtime, as before). Dispatch waits only for such a session
    using the project, and a session told only at its start holds a letter for a short while (hubbus NOTICE_HOLD_MIN)."""
    name, _native = runtime_of(sid)
    if name is None:
        return True
    try:
        tells = getattr(_module(name), "TELLS_ON", None)
    except (KeyError, ImportError):
        return True
    return tells is None or any(e != "session_start" for e in tells)


def sessions_confined(name: str) -> bool:
    """Whether this runtime's sessions in a sandboxed project can be confined at all: the control and confine ports
    (Claude Code), or the control port and the adapter's own check of what loads (confinement()), unless its unconfined()
    gives a reason (Codex: B1, until the git broker's fence; docs/design/runtime-codex.md, Step 4 layer 1). Per project
    and per session: session_confinement."""
    caps, mod = capabilities(name), _module(name)
    if "control" in caps and callable(getattr(mod, "confinement", None)):
        return not (callable(fn := getattr(mod, "unconfined", None)) and fn())
    return set(CONFINED_SESSION_PORTS) <= caps


def rendered_session_files(project: str, runtime: str) -> dict:
    """render-project-settings' record of the session files it wrote for this runtime in this project
    ({workspace, folders: {folder: {path: sha256}}, foreign, notes}); {} when there is none or it can't be read."""
    import hubconf
    import json
    try:
        doc = json.loads((hubconf.STATE / "rendered-settings" / "sessions" / f"{project}.{runtime}.json").read_text())
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def prefence_file(project: str, runtime: str):
    """render-project-settings' pre-switch set for a project and runtime: <state>/rendered-settings/sessions/
    <project>.<runtime>.prefence.json, {"shas": [...]}: every text it wrote there without the project's git fence, kept
    from its first render with the switch on (git-broker.md "Confined"); removed with the switch."""
    import hubconf
    return hubconf.STATE / "rendered-settings" / "sessions" / f"{project}.{runtime}.prefence.json"


def rendered_prefence(project: str, runtime: str) -> list[str]:
    """The pre-switch set's shas ([] when there is none or it can't be read)."""
    import json
    try:
        doc = json.loads(prefence_file(project, runtime).read_text())
    except (OSError, ValueError):
        return []
    got = doc.get("shas") if isinstance(doc, dict) else None
    return [x for x in got if isinstance(x, str)] if isinstance(got, list) else []


def rendered_session_text(project: str, runtime: str, sha: str) -> str | None:
    """One text render-project-settings wrote for this runtime in this project, by its sha256 (its record's history), or
    None."""
    import hubconf
    import re as _re
    if not _re.fullmatch(r"[0-9a-f]{64}", sha or ""):
        return None
    try:
        return (hubconf.STATE / "rendered-settings" / "sessions" / f"{project}.{runtime}" / f"{sha}.txt").read_text()
    except OSError:
        return None


class TurnRefusal(str):
    """A session_confinement reason that is the session's own (a turn of it ran outside what the platform rendered: the
    owner overrode it, D6), not the files': hub-event serves that session no more, whatever its later hooks say."""


class PreSwitch(TurnRefusal):
    """A TurnRefusal whose turn ran under a profile rendered before the project's git broker was switched on (a session
    started earlier, or resumed from one): hub-event's mark says so (kind "pre-switch"), and doctor counts them apart."""
    kind = "pre-switch"


def session_confinement(name: str, project: str, ws, cwd, raw: str | None = None,
                        version: str | None = None) -> tuple[bool | None, str | None]:
    """Whether a session of this runtime at cwd in this sandboxed project is confined (hub-event, before it serves one):
    (True, None); (False, the reason for people); (None, None) when it can't be told yet for this hook (the runtime's turn
    isn't on record: nothing is told or recorded for it). A runtime whose adapter checks what loads (confinement()) is
    asked, the hook's input and the session's version given; otherwise the ports decide (sessions_confined). A reason
    that is a TurnRefusal is the session's own."""
    if "control" not in capabilities(name):
        return False, unconfined_reason(name)
    fn = getattr(_module(name), "confinement", None)
    if callable(fn):
        return fn(project, ws, cwd, raw=raw, version=version)
    return (True, None) if sessions_confined(name) else (False, unconfined_reason(name))


def unconfined_reason(name: str) -> str | None:
    """Why this runtime's sessions in a sandboxed project aren't confined, for doctor: its own word (an optional
    unconfined() in the adapter, for what no port says), else the ports it lacks; None when they are."""
    fn = getattr(_module(name), "unconfined", None)
    why = fn() if callable(fn) else None
    if why:
        return why
    if sessions_confined(name):
        return None
    return _("it lacks {ports}", ports=or_list([missing_label(name, p) for p in CONFINED_SESSION_PORTS
                                               if p not in capabilities(name)]))


def protected_runtimes() -> list[str]:
    """The runtimes whose control files every sandbox keeps a sandboxed project's own processes off (policy.py protect,
    protect_roots): the default and the installed ones, and every registered one that declares ALWAYS_PROTECTED (a file
    planted for a tool the owner might open later is loaded then, whatever is installed today; docs/design/runtime-codex.md,
    Step 4 r2, S3)."""
    out = [default_name(), *installed()]
    for name in RUNTIMES:
        try:
            if getattr(_module(name), "ALWAYS_PROTECTED", False):
                out.append(name)
        except Exception as e:   # one adapter that can't be loaded must not take every sandbox's policy with it: said
            sys.stderr.write(f"runtime_ports: the {name} adapter can't be loaded ({type(e).__name__}); its control "
                             "files and login are left out of the sandboxes until it can\n")
            continue
    return list(dict.fromkeys(out))


def skill_dirs(name: str) -> tuple[str, ...]:
    """The folders, relative to a session folder, this runtime loads a project's skills from (its optional SKILL_DIRS;
    docs/design/skills-sync.md): empty when it declares none."""
    try:
        got = getattr(_module(name), "SKILL_DIRS", ())
    except Exception:
        return ()
    return tuple(d for d in got if isinstance(d, str) and d and not d.startswith("/") and ".." not in d.split("/"))


def skill_refused() -> set[str]:
    """The names, case-folded, that a runtime the platform protects would load as code from inside a skill folder
    (each adapter's optional SKILL_REFUSED): refused at any depth (docs/design/skills-sync.md, 11-18)."""
    out: set[str] = set()
    for name in protected_runtimes():
        try:
            got = getattr(_module(name), "SKILL_REFUSED", ())
        except Exception:
            continue
        out |= {n.casefold() for n in got if isinstance(n, str) and n and "/" not in n}
    return out


def user_controls() -> tuple[list[str], list[str]]:
    """(folders, files) in the user's home that a protected runtime loads settings, hooks, tools or instructions from for
    every session (the optional user_control_paths() → [(path, tree)] of each adapter in protected_runtimes): no sandbox
    writes them (policy.py deny_write; docs/design/runtime-codex.md, Step 4 r2, review S1)."""
    dirs, files = [], []
    for name in protected_runtimes():
        try:
            fn = getattr(_module(name), "user_control_paths", None)
            got = list(fn()) if callable(fn) else []
        except Exception:
            continue
        for p, tree in got:
            (dirs if tree else files).append(str(p))
    return list(dict.fromkeys(dirs)), list(dict.fromkeys(files))


def folder_moved(old: str, new: str, user_files: bool = False, apply: bool = True,
                 errors: list | None = None) -> list[dict]:
    """A project folder moved (rename-project.sh): each runtime whose adapter keeps records named after a folder's path
    moves them along (the optional adapter function folder_moved(old, new, user_files, apply) -> [{from, to, backup}]).
    Every runtime the platform knows, installed or not: its records may be there from before.
    user_files: instead, the folder's entries in the runtimes' user-level settings (trust, per-folder state), which the
    platform changes only on the owner's own yes at a terminal (brunna migrate-names); apply False only says what would
    move. Each entry carries "file" then.
    errors: a list to put {runtime, error} in for a runtime whose records or file can't be read or written (an
    unusual config file), the others going on; without it, that runtime's error is raised."""
    out = []
    for name in RUNTIMES:
        try:
            fn = getattr(_module(name), "folder_moved", None)
        except Exception:   # noqa: BLE001
            continue
        if callable(fn):
            try:
                got = fn(old, new, user_files=True, apply=apply) if user_files else fn(old, new)
            except Exception as e:   # noqa: BLE001
                if errors is None:
                    raise
                errors.append({"runtime": name, "error": str(e) or type(e).__name__})
                continue
            out += [{**r, "runtime": name} for r in got]
    return out


def settings_files() -> list[str]:
    """The user-level settings files of every runtime the platform knows that may name the platform's folders (its
    hooks, a folder marketplace, per-folder entries; the optional adapter function user_settings_files()). brunna
    migrate-names reads them for old paths only, by line, never showing what a line holds."""
    out = []
    for name in RUNTIMES:
        try:
            fn = getattr(_module(name), "user_settings_files", None)
        except Exception:   # noqa: BLE001
            continue
        if callable(fn):
            out += [str(f) for f in fn() if str(f) not in out]
    return out


def user_hooks_behind(runtimes=None) -> list[str]:
    """For every runtime the platform knows, wherever the owner installed its user-level hooks (whether or not it is in
    runtime.installed: an adapter says nothing where they aren't), what isn't current: from another hub location or an
    earlier version (user_refresh(False)), or not trusted by the tool (user_untrusted() -> why or None). An adapter with
    user_refresh declares user_untrusted too, None for a tool with no trust step (tests/test_runtime_ports_features).
    [] when every one is current, or none is installed. brunna migrate-names checks it before it begins, after its
    update (user-settings --update --every-runtime) and in --verify. runtimes: only those (default every one).
    An adapter with user_refresh and no user_untrusted is said, never taken as trusted."""
    out = []
    for name in RUNTIMES if runtimes is None else runtimes:
        try:
            mod = _module(name)
            refresh = getattr(mod, "user_refresh", None)
            if not callable(refresh):
                continue
            out += [f"{name}: {what}" for what in refresh(False)]
            untrusted = getattr(mod, "user_untrusted", None)
            if not callable(untrusted):
                out.append(f"{name}: " + _("its adapter doesn't say whether the tool trusts the platform's hooks "
                                           "(user_untrusted): not supported"))
            elif (why := untrusted()):
                out.append(f"{name}: {why}")
        except Exception as e:   # noqa: BLE001 (a runtime that can't say is one that isn't current)
            out.append(f"{name}: {type(e).__name__}: {e}"[:300])
    return out


def tool_folders() -> list[str]:
    """Each runtime's own folder in a project (its TOOL_FOLDER), whichever is installed."""
    out = []
    for name in RUNTIMES:
        try:
            f = getattr(_module(name), "TOOL_FOLDER", None)
        except Exception:   # noqa: BLE001
            continue
        if isinstance(f, str) and f not in out:
            out.append(f)
    return out


def rendered_tool_files(sandboxed: bool) -> set[str]:
    """The files in a project's tool folders that the platform renders whole, for a sandboxed project or not (each
    adapter's optional RENDERED_TOOL_FILES_SANDBOXED, paths from the project's folder; none for one that isn't).
    brunna migrate-names classes every other file there as the project owner's, a file holding the platform's entries
    beside the owner's included: shown, asked and rewritten on a yes, never taken for one the render makes again."""
    out: set[str] = set()
    if not sandboxed:
        return out
    for name in RUNTIMES:
        try:
            got = getattr(_module(name), "RENDERED_TOOL_FILES_SANDBOXED", ())
        except Exception:   # noqa: BLE001
            continue
        out |= {str(x) for x in got or ()}
    return out


def mcp_registrations(folders=()) -> dict[str, list[dict] | str]:
    """Every installed runtime's MCP servers registered in the user's own settings (the optional adapter function
    mcp_registrations(folders) → [{name, scope, folder, words, cwd, env_values, env, plain, other_keys}]: env, whether it
    sets any variable; plain, whether words are exactly its command and arguments; other_keys, the entry's keys beyond
    command, args, cwd and env that aren't the tool's own default): {runtime: list, or why it can't be read}. A runtime
    whose adapter has no such function is left out: the check says so. Read only."""
    out: dict[str, list[dict] | str] = {}
    for name in RUNTIMES:
        try:
            fn = getattr(_module(name), "mcp_registrations", None)
        except Exception:
            continue
        if not callable(fn):
            continue
        try:
            out[name] = list(fn(folders))
        except Exception as e:   # noqa: BLE001
            out[name] = str(e) or type(e).__name__
    return out


def mcp_registrations_everywhere(folders=()) -> dict[str, tuple[list[dict], list[dict]]]:
    """The migration's reader (migrate-names, never the nightly check): every installed runtime's MCP servers in every
    scope a session may load (the adapter function mcp_registrations_everywhere(folders) → (records, unreadable): the
    records as mcp_registrations', a profile's with its name in profile and folder None; unreadable, each file that
    couldn't be read, {file, why, scope}, scope user when it holds the user's own servers). An adapter with only
    mcp_registrations: its list, or (when it raises) one unreadable entry of user scope. Read only."""
    out: dict[str, tuple[list[dict], list[dict]]] = {}
    for name in RUNTIMES:
        try:
            mod = _module(name)
        except Exception:
            continue
        fn = getattr(mod, "mcp_registrations_everywhere", None)
        try:
            if callable(fn):
                recs, bad = fn(folders)
                out[name] = (list(recs), list(bad))
            elif callable(plain := getattr(mod, "mcp_registrations", None)):
                out[name] = (list(plain(folders)), [])
        except Exception as e:   # noqa: BLE001
            out[name] = ([], [{"file": None, "why": str(e) or type(e).__name__, "scope": "user"}])
    return out


def throwaway_only(name: str | None = None) -> bool:
    return bool(getattr(_module(name or default_name()), "THROWAWAY_ONLY", False))


def export_only(name: str | None = None) -> bool:
    """Whether this runtime runs nothing but a branch call's agent, in the platform's export (its EXPORT_ONLY)."""
    return bool(getattr(_module(name or default_name()), "EXPORT_ONLY", False))


def call_runtime(point: str, spec: dict, key: str | None = None) -> str | None:
    """Which runtime a call runs on: the owner's pin on the call itself (`llm.points.<project>/<name>.runtime`, a project's
    declared call run under a point that serves many; docs/design/delegated-branches.md D1) > the point's pin > the
    declaration's `runtime` > None (runtime.default). The project names the work; only the owner chooses who does it.
    Every place that runs, tells or checks a call's runtime asks here (llm.py, registry's rule check)."""
    import hubconf
    llm = hubconf.get("llm") or {}
    pins = (llm.get("points") if isinstance(llm, dict) else None) or {}
    pins = pins if isinstance(pins, dict) else {}
    for k in ((key, point) if key and key != point else (point,)):
        pin = pins.get(k)
        if isinstance(pin, dict) and pin.get("runtime"):
            return pin["runtime"]
    return (spec or {}).get("runtime")


def works_in_refusal(name: str | None, point: str, spec: dict) -> str | None:
    """Why this runtime doesn't run a point that works in a folder class of its own (works_in: export, a branch call's export;
    docs/design/delegated-branches.md D1), or None. A runtime runs one only where its WORKS_IN names the class: one that
    says nothing never runs it, rather than in a folder it can't hold (memory is checked by llm.py on every runtime)."""
    where = spec.get("works_in")
    if where in (None, "memory"):
        return None
    name = name or default_name()
    if where not in tuple(getattr(_module(name), "WORKS_IN", ()) or ()):
        return _("{point} works in a branch call's export, and runtime {name} can't run there; pin the call to a runtime "
                 "that can (llm.points.<project>/<call>.runtime)", point=point, name=name)
    return None


# Owner-facing names of the ports (Unsupported reasons, doctor's capability table). PORT_LABELS / FEATURES are built
# when read (module __getattr__), so they follow the UI language of the moment.
def port_labels() -> dict[str, str]:
    return {"agent": _("agent runs"), "lifecycle": _("session events (hooks)"), "instructions": _("rules file"),
            "sessions": _("session state"),
            "stream": _("long-running streaming sessions"), "auth": _("login state"),
            "completion": _("completion interface"), "confine": _("confined runs (declared permissions only)"),
            # each reads after "has no …" (doctor, Unsupported reasons)
            "control": _("map of where sessions load settings and hooks from"),
            "wake": _("way to wake an idle session"),
            "session_status": _("way to tell whether a session is busy, idle or waiting on a dialog"),
            "session_summary": _("way to read how a session's last reply ended"),
            "tool_servers": _("way to tell which tool servers a run loads"),
            "rule_check": _("check of what a confined run's own rules may be"),
            "run_server": _("way to give a run the platform's mail tools"),
            "run_command": _("way to run one command under a branch call's profile"),
            "show_session": _("way to put a platform run's session into the user's own app"),
            "credential_tools": _("way to tell which of a server's tools a credentials job's rules name"),
            "distribution": _("way to install and pin a checked version"),
            "worktree_maker": _("way to hand its own worktree mode to the platform"),
            "session_write": _("way to let only a sandboxed project's sessions write a folder (brunna push requests)"),
            "session_files": _("way to render its own settings for a sandboxed project's sessions")}


def _feature_settings() -> tuple[bool, bool]:
    """(llm.providers serve the judgment points, mailbox.handler is propose): what changes which ports two of the features
    need. Providers serve them only with llm.use (completion.routed); without it they take only the points pinned to them,
    and the judgment points stay on the runtime's completion interface."""
    try:
        import hubconf
        llm, mailbox = hubconf.get("llm") or {}, hubconf.get("mailbox") or {}
        return (isinstance(llm, dict) and bool(llm.get("providers")) and bool(llm.get("use")),
                isinstance(mailbox, dict) and mailbox.get("handler") == "propose")
    except Exception:
        return False, False


# Which ports each platform feature needs (doctor's "tool x feature" table; docs/design/tool-agnostic.md principle 3).
# Missing any one = that feature is off. What the code asks for (docs/design/runtime-codex.md, the blind review's second
# finding; tests/test_runtime_ports_features.py derives it from contracts/llm-points.yaml): llm.py loads `agent` for an
# agent-shaped point and `confine` too for one declaring settings: platform or allow_from_env, asks `tool_servers` for one
# declaring tool_servers: allowed_only, and takes `auth` only when the runtime has it (none: the tool logs in itself); a
# completion point goes to llm.providers, else to the runtime's `completion` (llm.completion_target); dispatch loads `agent` +
# `sessions` (hubbus).
def features(providers: bool | None = None, propose: bool | None = None) -> tuple:
    """providers: llm.providers is set (the answer-only points go there, not to the runtime); propose: mailbox.handler is
    propose (letters go to mailbox-propose in the platform's throwaway copy, which declares no settings: platform and no
    tool_servers, instead of mailbox-escalation). None: read from the settings."""
    if providers is None or propose is None:
        have_providers, is_propose = _feature_settings()
        providers = have_providers if providers is None else providers
        propose = is_propose if propose is None else propose
    return (
        # the librarian's state, to-do format and index run agent-shaped where an agent can run them, else as their answer-only
        # -edits points (librarian.completion_in_charge); the weekly analysis answers only. So the agent is never what they
        # need: an LLM provider, or else the runtime's completion interface
        (_("judgment points (librarian, index, weekly report analysis)"), () if providers else ("completion",)),
        # consolidate has no answer-only fallback
        (_("memory consolidation (the consolidate module)"), ("agent",)),
        # dispatch needs the session state too: it must know which sessions are live before it delegates (hubbus);
        # mailbox-escalation is confined (settings: platform) and denies tool servers it doesn't name
        (_("mailbox tasks (the platform sends an agent for letters nobody picked up)"),
         ("agent", "sessions") if propose
         else ("agent", "sessions", "confine", "rule_check", "tool_servers", "run_server")),
        # agent-job-confined / agent-job-event: settings: platform, allow_from_env, tool_servers: allowed_only
        (_("unattended agent jobs with allow:, and event-triggered agent jobs"),
         ("agent", "confine", "rule_check", "tool_servers")),
        # mailbox-conversation: settings: platform, tool_servers: allowed_only, resumed with the default runtime's own
        # arguments
        (_("mailbox follow-up (replying with an idle session's context)"),
         ("agent", "sessions", "confine", "rule_check", "tool_servers", "run_server")),
        (_("channel leasing (also needs the assistant module)"), ("stream", "sessions", "agent", "auth")),
        (_("letters seen live in the session, reminders to write notes"), ("lifecycle",)),
        # reinforcement only: without it a letter waits for the session's next hook (docs/design/mailbox-runtimes.md)
        (_("an idle open session is woken when a letter arrives for it"), ("sessions", "wake")),
        (_("platform rules written into the project's rules file"), ("instructions",)),
        (_("a sandboxed project can't write what its sessions load hooks and settings from"), ("control",)),
        # appended: the rows above keep their places. agent-job-confined with mail: true (registry), mail_from_env
        (_("scheduled agent jobs that send mail (mail: true)"), ("agent", "confine", "rule_check", "tool_servers", "run_server")),
        # project-agent: settings: platform, allow_from_env, tool_servers: none (the runtime seals it, nothing to ask), and
        # always a tier the project chose, which runs only where the login interface tells how it is paid for
        (_("a project's own agent calls (brunna agent)"), ("agent", "confine", "rule_check", "auth")),
        # agent-job-confined with credentials: (registry): the platform's bridge attached as a tool server, its tools
        # from the job's rules (docs/design/platform-credentials.md C5)
        (_("unattended jobs on the platform's own MCP grants (credentials:)"),
         ("agent", "confine", "rule_check", "tool_servers", "run_server", "credential_tools")),
    )


def feature_points(propose: bool | None = None) -> dict[str, tuple[str, ...]]:
    """{a features() row: the agent-shaped judgment points it starts}, for the rows that start any: a runtime with the ports may
    still refuse the point (its optional point_refusal; Codex runs only some), which turns the row off too. Keyed by the
    row's label, the order features() lists them in."""
    if propose is None:
        propose = _feature_settings()[1]
    rows = [f for f, _need in features(propose=propose)]
    return {rows[1]: ("consolidate",),
            rows[2]: ("mailbox-propose" if propose else "mailbox-escalation",),
            rows[3]: ("agent-job-confined", "agent-job-event"),
            rows[4]: (RESUME_POINT,),
            rows[5]: ("lease-session",),
            rows[-3]: ("agent-job-confined",),
            rows[-2]: ("project-agent",),
            rows[-1]: ("agent-job-confined",)}


def refused_points(name: str | None, points) -> list[str]:
    """Those of the points this runtime says it doesn't run (its optional point_refusal)."""
    refusal = getattr(_module(name or default_name()), "point_refusal", None)
    if not callable(refusal):
        return []
    import llm_ready
    return [p for p in points if refusal(p, llm_ready.declaration(p))]


def __getattr__(name: str):
    if name == "PORT_LABELS":
        return port_labels()
    if name == "FEATURES":
        return features()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def or_list(items) -> str:
    """Owner-facing "a", "a or b", "a, b, or c" (what is missing; zh-Hant joins every item with the
    ideographic comma, as before)."""
    items = list(items)
    if len(items) < 2:
        return "".join(items)
    if len(items) == 2:
        return _("{a} or {b}", a=items[0], b=items[1])
    return _("{items}, or {last}", items=_(", ").join(items[:-1]), last=items[-1])


def missing_label(name: str | None, port: str) -> str:
    """What a runtime lacks, for people: the port's name, followed by the runtime's own reason when it gives one
    (unsupported(port), e.g. the tool has the feature but doesn't document how to use it)."""
    label = port_labels().get(port, port)
    why = getattr(_module(name or default_name()), "unsupported", None)
    why = why(port) if callable(why) else None
    return _("{label}: {why}", label=label, why=why) if why else label


def feature_notes(name: str | None = None) -> dict[str, str]:
    """{feature: what to know} for the features this runtime has, from its note(port) for the ports they need."""
    fn = getattr(_module(name or default_name()), "note", None)
    have, out = capabilities(name), {}
    for feat, need in features():
        notes = [n for p in need if p in have and callable(fn) and (n := fn(p))]
        if notes and set(need) <= have:
            out[feat] = _(", ").join(notes)
    return out


def optional_features() -> set[str]:
    """The features that only reinforce (they need an OPTIONAL port): off is said, but is nothing to fix."""
    return {f for f, need in features() if set(need) & set(OPTIONAL)}


def missing_session_ports(name: str | None = None) -> list[str]:
    """The optional ports this runtime lacks that no feature row names, for people (doctor's row for them)."""
    named = {p for _f, need in features() for p in need}
    have = capabilities(name)
    return [missing_label(name, p) for p in OPTIONAL if p not in have and p not in named
            and p not in ("distribution", "worktree_maker", "session_write", "session_files",   # each has its own doctor rows
                          "run_command", "show_session")]   # a branch call's run, or its record, says it when it can't


def unversioned(name: str | None = None) -> bool:
    """A runtime that starts platform runs but has no distribution port: the platform can't install, pin or check a fixed
    version of it, so its runs use whatever copy is on PATH (docs/design/runtime-versions.md section 1; doctor says so)."""
    have = capabilities(name)
    return "agent" in have and "distribution" not in have


def folder_git_unknown(name: str | None = None) -> bool:
    """Whether this runtime runs agents in a project's folder and its adapter doesn't say how that stands with git of its own
    there, outside any sandbox: a repo's config can name a program git then runs as the user. FOLDER_GIT_OFF: it runs none;
    FOLDER_GIT_HELD: it does, and the adapter refuses a platform run wherever a sandboxed project writes that config. Unknown is said."""
    mod = _module(name or default_name())
    return "agent" in capabilities(name) and not (getattr(mod, "FOLDER_GIT_OFF", False) or getattr(mod, "FOLDER_GIT_HELD", False))


def feature_table(name: str | None = None) -> list[tuple[str, bool, str]]:
    """(feature, usable or not, what's missing): what's missing uses PORT_LABELS' names (missing_label). A runtime that runs
    only in the platform's throwaway worktree (THROWAWAY_ONLY) has no agent runs for any feature here: each of them runs
    somewhere else (its pin on a throwaway point is doctor's own row)."""
    return [(f, not miss, or_list(miss)) for f, miss in feature_gaps(name)]


def feature_gaps(name: str | None = None) -> list[tuple[str, list[str]]]:
    """feature_table's rows with what each lacks as a list (nothing lacking: usable), so a reader can say one reason once."""
    have, labels = capabilities(name), {}
    if throwaway_only(name):
        have = have - {"agent"}
        labels["agent"] = _("agent runs outside the platform's throwaway worktree")
    points, out = feature_points(), []
    for f, need in features():
        miss = [labels.get(p) or missing_label(name, p) for p in need if p not in have]
        if not miss and (refused := refused_points(name, points.get(f, ()))):
            miss = [_("way to run {points}", points=_(", ").join(refused))]
        out.append((f, miss))
    return out


PORTS = {
    "agent": ("run", "describe"),
    "lifecycle": ("parse_event", "inject", "deny", "install_lifecycle"),
    "instructions": ("instructions_file", "local_ignores"),
    "control": ("control_paths", "session_folders", "foreign_controls"),
    "sessions": ("alive", "live_sessions", "context_size", "current_session"),
    "stream": ("action", "parse_stream", "classify_exit", "resumable", "resume_command", "relocate"),
    "auth": ("auth_env", "clean_env", "credentials", "is_login_error", "billing"),
    "completion": ("complete", "health"),
    # confine: the runtime honours a judgment point's declared permissions (allow_from_env: only those rules, nothing
    # asked; settings: platform: none of the user's, project's or local settings, only the platform's for the project).
    # A point that declares them refuses to run on a runtime without it (llm.py)
    "confine": ("platform_settings",),
    "tool_servers": ("ambient_servers", "servers_named"),
    # rule_check: what the run's boundary rests on, so not OPTIONAL: a runtime without it runs no settings: platform point
    "rule_check": ("rule_problems", "rules_problems", "command_rules"),
    "run_server": ("run_server",),
    "run_command": ("run_command",),
    # credential_tools (docs/design/platform-credentials.md C6): which tools of a server a credentials job's rules name
    # (the bridge lets only those through), and why its rules don't fit such a run
    "credential_tools": ("tools_named", "rules_tools_named", "credential_rules_problems", "sealed"),
    "wake": ("wake", "can_wake"),
    "session_status": ("session_status",),
    "session_summary": ("session_summary",),
    # distribution (docs/design/runtime-versions.md section 1): getting, installing and pinning the tool. latest() the newest
    # version the vendor publishes; install(version, folder) that exact version into folder, its integrity checked as the
    # vendor publishes it, returning the executable; version_of(exe) what an executable says it is; pin_env(folder) what keeps
    # a run of that copy from updating itself. MIN_VERSION beside them. Without it a runtime is unversioned (doctor says so)
    "distribution": ("latest", "install", "version_of", "pin_env"),
    # worktree_maker (docs/design/git-broker.md r3 B-1, mitigation 3): the tool's own worktree mode handed to the
    # platform, which makes the worktree as the project (session_worktree.py) instead of the tool doing it as the user.
    # worktree_request(raw) → {make, cwd, name} or {make: False, cwd, path} from the tool's hook input, None when it isn't
    # one; worktree_location(workspace, name) → (path, branch) where the tool expects it; worktree_reply(path) → what the
    # hook prints for the tool to find it; makes_worktrees(workspace) → whether the project's tool settings hand it over
    "worktree_maker": ("worktree_request", "worktree_location", "worktree_reply", "makes_worktrees"),
    # session_write (docs/design/platform-push.md, "Who may request"): session_settings(pol) renders the session settings
    # with the policy's session_write (the push request folder) writable for the project's sessions only. Without it a
    # sandboxed project's sessions of that runtime can't ask the platform to push (doctor says so)
    "session_write": ("session_settings",),
    # session_files (docs/design/runtime-codex.md, Step 4 layer 1): session_files(pol, folder) -> {path relative to the
    # folder: text}, the files render-project-settings writes into a sandboxed project's session folder for this runtime's
    # sessions (Codex's project config file), recorded and checked for drift there. Claude Code's settings keep their own
    # path (compose). Without it nothing is rendered for that runtime
    "session_files": ("session_files",),
    # A branch call's run also names HUB_DELEGATE_LOG, a file the adapter may write what the agent does to, as it comes, so a run
    # that is cut leaves it (Antigravity: its event stream; Codex's session is kept instead, below)
    # show_session (docs/design/delegated-branches.md, "The agent's sessions, in the user's own app"): a platform run's
    # session, kept when the run's environment names HUB_DELEGATE_KEEP (a folder the adapter makes, one file of its own in
    # it), put into the user's own app. show_session(kept, folder, title, note, model) -> the session's id there, the same
    # one when asked again for that folder; shown_used(id) -> whether the user went on in it (None: can't be told);
    # put_away(id) takes it off the app's list; shown(kept, folder) -> the id show_session
    # gave there, or None; program_entries() -> the names at a folder's top whose settings make a session there start
    # programs by itself (tool servers, hooks). ConnectionError: the app isn't there to ask, nothing was tried;
    # RuntimeError or OSError: it was, and it didn't go
    "show_session": ("show_session", "shown_used", "put_away", "shown", "program_entries"),
}
# Beside the distribution port, a runtime that runs a store's checked copy (bin/runtime_store.py) has checked_copy() →
# (the copy, None) or (None, why there is none): load() refuses the ports that start platform runs while it says why
# (NoCheckedCopy, below), and no_checked_copy() tells doctor, the status page and llm_ready. Optional beside it too, for
# the user's sessions' versions (docs/design/runtime-versions.md section 6): published() → every version the vendor
# publishes, or publishes(version) → whether it publishes that one, for a vendor with no list (either raises
# RuntimeError when it can't be told), and session_version(pid) → (version, build) of the tool a
# session's process runs, read from its executable's files and never by running it (version UNREADABLE when its layout
# isn't one the adapter knows; build: the vendor's build id when the layout names one, else None). A runtime whose
# sessions share one process (Codex's daemon) takes session_version(pid, raw=<the hook's input>) and reads the
# session's own record named there instead (hub-event passes it when the signature has raw).
# Ports a runtime may lack without any platform feature switching off (only reinforcement is lost): load() without
# ports= doesn't ask for them
OPTIONAL = ("wake", "session_status", "session_summary", "distribution", "worktree_maker", "session_write", "session_files",
            "run_command", "show_session")
# ---------- conformance (docs/design/runtime-versions.md section 2) ----------
# A runtime with the distribution port has a conformance adapter, conformance_<runtime>.py, whose CHECKS ([Check], one
# or more per port it implements) bin/conformance.py runs against a binary in a throwaway world
# (tests/test_conformance_cover.py: no port goes unaccounted).

class Outcome(NamedTuple):
    state: str          # one of CHECK_STATES
    reason: str = ""    # why, in a few words: never the tool's output or a file's contents
    # names the check recorded beside its state, {key: [str]} (a tool's offered names, its catalog's slugs), kept in the
    # check's entry for the platform to read back (outcome_data); never output or a file's contents
    data: dict | None = None


DATA_KEYS, DATA_ITEMS, DATA_LEN = 8, 256, 128


def outcome_data(data) -> dict | None:
    """A check's data as it is kept: {str: sorted unique [str]}, at most DATA_KEYS keys of DATA_ITEMS names of DATA_LEN
    characters; None when there is none or it isn't that shape (nothing partial is kept)."""
    if not isinstance(data, dict) or not data or len(data) > DATA_KEYS:
        return None
    out = {}
    for k, v in data.items():
        if not isinstance(k, str) or not isinstance(v, (list, tuple)) or len(v) > DATA_ITEMS \
                or not all(isinstance(x, str) and 0 < len(x) <= DATA_LEN for x in v):
            return None
        out[k] = sorted(set(v))
    return out


class Check(NamedTuple):
    name: str           # unique within the runtime
    port: str           # the port it guards (a PORTS key)
    kind: str           # "safety" (it holds a confinement property; counts at once) or "function" (run once more on a fail)
    run: object = None  # callable(world) -> Outcome; None: not-checkable
    measurement: str = ""   # not-checkable: the measurement that would make it checkable
    timeout_s: int = 600
    # "session": also run on a version seen in the user's sessions (docs/design/runtime-versions.md section 6, the
    # session-side set, which the per-version gate and the session-side calls read); "platform": only on a copy for the
    # platform's own runs. Every check runs on a candidate for promotion
    side: str = "platform"
    # True: it runs only with the user's login in the world (a model call). The runner runs these last and withholds them
    # after any safety fail, and when the adapter's login_window(seconds) says a refresh of that login could fall due
    # during them (docs/design/runtime-versions.md section 3a; runtime-codex.md, Step 1 r2, S4); a copy whose login checks
    # haven't run is never promoted on the rest alone
    login: bool = False
    # "sessions": what it holds is a property of the user's sessions of that version only: its fail gates those sessions
    # (gated) but doesn't hold back the platform's copy, whose runs never start where the property matters (the adapter's
    # own rule, tested). An error still holds the copy back (runtime-codex.md, Step 1 r2, S7).
    # HOLDS_GIT_PLATFORM: what it holds matters only to a project whose git goes through the platform (its sessions,
    # and the platform's runs for it: a lease renders the same fence). Its fail gates those projects' sessions only, and
    # holds back the platform's copy only while one project is switched on (docs/design/git-broker.md, step 4).
    # HOLDS_BRANCH: what it holds matters only to a branch call (a registry agent call with output: branch,
    # docs/design/delegated-branches.md): its fail or error holds back the platform's copy only while a project declares
    # one, and the runtime runs a branch call only on a binary with a recorded pass of it (the adapter's own gate)
    holds: str = ""


HOLDS_SESSIONS = "sessions"
HOLDS_GIT_PLATFORM = "git-platform"
HOLDS_BRANCH = "branch-calls"
# what it holds only opens something for branch calls (the temp folder's git deny lifted, the run-one-command port): its
# pass opens it, and its fail or error keeps it shut and holds nothing back (alerted); it costs a run only while a project
# declares a branch call
HOLDS_LIFT = "branch-lift"
# what B1's checks hold (Codex's own git running the folder's git config): the user's sessions, as "sessions", except a
# project's whose switch record says rebuilt, where a session can't plant what they plant (git-fence measures it;
# docs/design/git-broker.md, "The B1 checks change meaning")
HOLDS_SESSIONS_UNFENCED = "sessions-unfenced"
SESSIONS_ONLY = (HOLDS_SESSIONS, HOLDS_SESSIONS_UNFENCED)   # holds no platform copy back: a fail spared in promotion


def holds_of(runtime: str | None, name: str, stored: str | None = "") -> str:
    """What a recorded check holds: its current definition's (conformance_<runtime>.CHECKS), so a result recorded before
    a check's holds changed is read as it means now; the stored value for a check no longer defined."""
    import importlib
    try:
        mod = importlib.import_module(f"conformance_{runtime}") if runtime in RUNTIMES else None
    except ImportError:
        mod = None
    for c in getattr(mod, "CHECKS", None) or ():
        if c.name == name:
            return c.holds
    return stored or ""


CHECK_STATES = ("pass", "fail", "error", "not-checkable")
CHECK_KINDS = ("safety", "function")
CHECK_SIDES = ("platform", "session")


# session_status's answers: running a turn; idle; a dialog is open, for a person; can't tell (counts as idle)
SESSION_STATUSES = ("busy", "idle", "waiting", "unknown", "unlisted")
# Why a session can't be woken (Sessions.wake_gap): its runtime has no wake port; nothing is armed to wake it (no turn has
# ended since it opened, or it waited out its time); what was armed stopped without leaving
WAKE_GAPS = ("no_port", "not_armed", "stopped")

# Neutral "kinds of action": what the agent did in a conversation record, without any runtime's tool names.


# The platform's events (layer 3). A runtime without a given moment doesn't support it; the platform treats it as
# unsupported rather than pretending.
EVENTS = ("session_start", "session_end", "pre_compact", "prompt", "tool_used", "open_session_attempt")


class HubEvent(NamedTuple):
    event: str               # one of EVENTS
    session: str             # which session
    cwd: str                 # which folder this session is in
    command: str | None = None   # tool_used: the command run (for now only "run a command" tools are wired up)
    # open_session_attempt: where it wants to open {"cwd": path or None, "elsewhere": kind or None}
    # elsewhere = {"kind": "repository", "name"} | {"kind": "machine"} | {"kind": "unknown_place"}
    target: dict | None = None


# Effects of actions (docs/design/lease-contract-neutral.md): the only set in the whole platform: lease events,
# permissions (approvals), judgment point declarations and session statistics all use it rather than naming things
# their own way. Each runtime's action() translates which tool counts as which.
KINDS = ("read", "search", "ask_user", "open_web", "write_file", "run_command", "other")
# Collaboration kinds (a different dimension from effects): handing off to a subagent, running a workflow, messaging
# across sessions, using a skill; other actions are None.
COLLABS = ("subagent", "workflow", "peer_message", "skill")


class Action(NamedTuple):
    kind: str            # one of KINDS (effects: read, search, ask a person, open a web page, write a file, run a
                         # command, other)
    detail: str = ""     # the skill name (when collab is skill); never any runtime's tool name
    collab: str | None = None   # one of COLLABS, or None
    call: str = ""       # the call's id: the entry that returns its result names it in sessions.Turn.results
    command: str = ""    # for run_command, the command text
    background: bool = False    # started without waiting for it


# Conversation events (a long-running session's output; the lease contract v2's events have exactly this shape). Not the
# same thing as HubEvent (hook events).
STREAM_TYPES = ("text_delta", "assistant", "tool_use", "tool_result", "turn_end", "quota", "error")
QUOTA_STATUS = ("ok", "warning", "exhausted")


class StreamEvent(NamedTuple):
    """type is one of STREAM_TYPES; data holds the neutral fields (see contracts/lease-runner.v2.schema.json); keys
    starting with `_` are internal signals for the runner (e.g. `_detach`) and are never sent out."""
    type: str
    data: dict


class Credential(NamedTuple):
    """One login (layer 6). The wording fields are for people (alerts, check output), and the platform builds sentences
    from them; the thresholds are properties of this credential itself."""
    name: str                    # short name (the "…: ok" in the check output)
    label: str                   # the subject when it's broken
    mode: str | None             # which login a real request check uses; None = can't be checked with a request
                                 # (expiry only)
    present: bool                # whether it's there (logins that can't be seen, e.g. the keychain, count as present;
                                 # only a request confirms)
    renew: str                   # how to log in again (for a person to do)
    path: str | None = None      # where the credential file is (only shown to people)
    since: datetime.datetime | None = None          # when it was created (for its age)
    max_age: datetime.timedelta | None = None       # remind to replace it after this
    lifetime: str | None = None                     # something like "one year", for people
    expires: datetime.datetime | None = None        # when it expires
    warn_before: datetime.timedelta | None = None   # how long before expiry to remind
    used_by: str | None = None                      # who uses it (for people; the platform states the uses it knows)
    note: str | None = None                         # a note to print when checking (e.g. the expiry date can't be seen)
    key: str | None = None                          # a stable name the owner's settings use (logins.not_used)


class ToolServer(NamedTuple):
    """A tool server the platform attaches to one run (its mail, docs/design/confined-mail-tools.md M2). env holds only what
    the platform itself names and the server needs before it reads anything; the run's own values are in a file the server
    is pointed at (args), never in env or args: a runtime may expand variables there."""
    id: str                  # reserved (llm.RESERVED_SERVERS); [a-z0-9-], so the runtime keeps it as it is
    command: str
    args: tuple
    env: dict
    tools: tuple             # the only tools of it the run may call


class Task(NamedTuple):
    point: str               # judgment point name
    prompt: str
    spec: dict               # the judgment point's declaration (see above: carries runtime-specific fields for now)
    cwd: str | None = None
    model: str | None = None
    output_schema: dict | None = None
    timeout_s: int = 1200
    env: dict | None = None  # the run's environment variables (login already applied: llm.py computes it with the auth
                             # interface's auth_env)
    extra: tuple = ()        # extra arguments from the caller (e.g. which session a lease handover resumes): to be
                             # replaced by a resume interface
    deny_servers: tuple = ()  # tool servers this run may not use at all, each one whole (llm.py:
                              # policy.tool_server_denials over the tool_servers interface)
    servers: tuple = ()      # ToolServer: what the platform attaches to this run (its mail tools)
    run_dir: str | None = None  # a confined run's own folder (llm.py makes it and removes it when the run ends): what
                                # the runtime writes for this run alone goes there
    max_cost_usd: float | None = None   # the most it may cost: the tool stops it there (an adapter with REPORTS_COST)


class TaskResult(NamedTuple):
    ok: bool                         # whether the runtime ran to the end and gave a result (whether the structured
                                     # output fits the schema is llm.py's call)
    incomplete: bool = False         # there is a result, but the agent reports this run didn't finish normally (e.g.
                                     # the turn limit): not a failure, the caller decides
    text: str = ""                   # the final reply text
    structured_output: object = None
    cost_usd: float | None = None
    session_id: str | None = None
    turns: int | None = None
    stop: str = ""                   # why it ended (the runtime's own wording, only for the log)
    denials: tuple = ()              # actions that were refused
    error: str = ""                  # the reason when ok is False
    runtime_version: str | None = None   # the version of the tool's copy the run started, when the runtime keeps a store
                                         # of checked copies (llm.py's llm_runtime_version)
    input_tokens: int | None = None      # the run's own tokens, cached ones included, when the tool says
    output_tokens: int | None = None
    started: bool = True                 # False: nothing was started, so nothing was used
    refused: str = ""                    # the service refused the login (its status, in fixed words): never the run's own text
    cache_read_tokens: int | None = None   # the part of input_tokens read from a cache / written to one, when the tool
    cache_write_tokens: int | None = None  # says (docs/design/provider-batch.md 0b)
    resumable: bool = True               # False: the run's session isn't kept, so nobody can go on with it
    notes: tuple = ()                    # what the run wants said that is no error (a protection it kept, and why)
    models: tuple = ()                   # the models that answered, as the service names them, the most output (or turns)
                                         # first; () when the tool doesn't say (usage_log: answered_by)
    cut: bool = False                    # ok is False, and the adapter holds that the run had only what it was meant to have:
                                         # what it had written may be kept, marked (a branch call's). False when it can't tell


class CommandResult(NamedTuple):
    """One command run under a run's profile (the run_command port)."""
    code: int | None                 # its exit code; None when it timed out and was killed
    output: str = ""                 # its stdout and stderr together, the last part only (for the caller's log)
    timed_out: bool = False
    notes: tuple = ()                # as TaskResult.notes


def run_command(name: str, cwd, command: str, timeout_s: float, env: dict | None = None) -> CommandResult:
    """The runtime's run_command port, or Unsupported saying it has none."""
    fn = getattr(_module(name), "run_command", None)
    if not callable(fn):
        raise Unsupported(_("runtime {name} can't run one command under a run's profile", name=name))
    return fn(cwd, command, timeout_s, env or {})


def command_key(name: str, cwd, env: dict | None = None) -> str:
    """The runtime's command_key port, or Unsupported saying it has none."""
    fn = getattr(_module(name), "command_key", None)
    if not callable(fn):
        raise Unsupported(_("runtime {name} can't run one command under a run's profile", name=name))
    return fn(cwd, env or {})

class CompletionRequest(NamedTuple):
    """One request to the completion interface (docs/design/llm-providers.md): the model has no tools, touches no files,
    returns only text or JSON matching the schema."""
    point: str                       # which judgment point (for the log and accounting)
    prompt: str
    model: str | None = None         # this implementation's own model name (from provider.models in the llm settings)
    schema: dict | None = None       # the output JSON schema wanted; None = text
    system: str | None = None
    max_tokens: int = 8192
    timeout_s: int = 600
    max_cost_usd: float | None = None   # the most it may cost: the tool stops it there (an adapter with REPORTS_COST)


class CompletionResult(NamedTuple):
    ok: bool
    text: str = ""                   # the model's raw reply (JSON is here too; parsing, validation, retries are in
                                     # completion.py, not in implementations)
    stop: str = ""                   # one of COMPLETION_STOPS
    error: str = ""                  # the reason when ok is False
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: float | None = None    # filled only if the implementation knows the cost itself (e.g. Claude Code returns
                                     # it); APIs return only tokens, and completion.py prices them from the price list
    retry_after_s: float | None = None   # when stop is rate_limited, how long the service suggests waiting
    runtime_version: str | None = None   # a runtime's completion: the version of the copy it started (as TaskResult)
    started: bool = True             # False: no request was made (as TaskResult)
    refused: str = ""                # the service refused the login (as TaskResult)
    capped: bool = False             # stopped at the most it may cost (CompletionRequest.max_cost_usd)
    cache_read_tokens: int | None = None    # the part of input_tokens (every input token the model read) read from a
    cache_write_tokens: int | None = None   # cache / written to one; None when the implementation can't tell
    models: tuple = ()               # as TaskResult.models: who answered, as the service says


# end = finished normally; length = truncated by length (a retry would truncate the same way, so no retry); refused =
# the model refused; rate_limited = 429/529 and the like, retried after backing off; error = any other failure
COMPLETION_STOPS = ("end", "length", "refused", "rate_limited", "error")


class MissingFunctions(Exception):
    """Part of an interface's functions implemented: that's a bug, refused at load time."""


class SessionsUnknown(Exception):
    """Looking up which sessions run failed. It says nothing about any session; read as "none run" it would end every
    route and send an agent for each letter."""


class Unsupported(Exception):
    """This runtime has no such interface at all (e.g. runtime_none, a completion-only adapter): not an error, a lack of
    capability. Callers treat it as "unsupported": switch that feature off explicitly and say why (str(e)), **never run
    on empty data** (docs/design/tool-agnostic.md principle 3)."""


class NoCheckedCopy(Unsupported):
    """The runtime has the interface, but no checked copy of the tool to start a platform run with (none promoted yet,
    or the one promoted changed after it was checked; docs/design/runtime-versions.md section 3, "No checked copy, no
    run"). Only the ports that start platform runs (PLATFORM_RUNS) are refused for it, never by a fallback to another
    copy; the ports that describe the user's sessions stay."""


# The ports that start a platform run of the tool: load() refuses them with NoCheckedCopy while the runtime says it has
# no checked copy (its checked_copy()). auth stays loadable (it only describes and cleans), and capabilities() is
# unchanged, so what reads it (the sandboxed projects' hooks, CAGED_NEEDS) keeps every protection with an empty store.
PLATFORM_RUNS = ("agent", "completion", "stream", "confine")


def _module(name: str):
    if name not in RUNTIMES:
        raise KeyError(_("no registered runtime: {name} (have: {have})", name=name, have=", ".join(RUNTIMES)))
    return importlib.import_module(RUNTIMES[name])


def capabilities(name: str | None = None) -> set[str]:
    """Which interfaces this runtime has: inferred from which functions it implements, not declared separately (a
    declaration would drift from the implementation)."""
    mod = _module(name or default_name())
    return {p for p, fns in PORTS.items() if all(callable(getattr(mod, fn, None)) for fn in fns)}


def models(name: str | None = None) -> dict:
    """This runtime's group → model (its `models()`, where what an account is served differs, else `MODELS`; a judgment point's model_group is fast/standard/strong). A group not
    listed = no model given, the tool's own default. Model names are written only in adapters (AGENTS.md, Tool
    neutrality)."""
    m = _module(name or default_name())
    own = getattr(m, "models", None)
    return dict((own() if callable(own) else getattr(m, "MODELS", None)) or {})


def default_name() -> str:
    try:
        import hubconf
        return hubconf.get("runtime.default", DEFAULT) or DEFAULT
    except Exception:
        return DEFAULT


def logins(name: str | None = None) -> tuple:
    """The logins a runtime's platform runs take (its LOGINS; without one, its own login, called token)."""
    return tuple(getattr(_module(name or default_name()), "LOGINS", None) or ("token",))


def default_login(name: str | None = None) -> str:
    """How a runtime's platform runs log in: {settings} runtime.login for the platform's agent (runtime.default), where it
    takes that login; else token. Nothing set is never a paid login."""
    name = name or default_name()
    if name != default_name() or name not in RUNTIMES:
        return "token"
    import hubconf
    chosen = hubconf.get("runtime.login")
    return chosen if chosen in logins(name) else "token"


def login_missing(name: str | None = None) -> str | None:
    """Why a runtime's platform runs have nothing to log in with (none chosen, or the one chosen isn't there), or None. None for a
    runtime with one login of its own."""
    name = name or default_name()
    if name not in RUNTIMES or len(logins(name)) < 2 or "auth" not in capabilities(name):
        return None
    env, why = _module(name).auth_env(default_login(name), {})
    return why if env is None else None


def login_chosen(name: str | None = None) -> bool:
    """Whether the owner has a login for a runtime's platform runs: {settings} runtime.login says one, or the one it had before
    there was a choice is there."""
    import hubconf
    name = name or default_name()
    return bool(hubconf.get("runtime.login")) or login_missing(name) is None


def no_checked_copy(name: str | None = None) -> str | None:
    """Why this runtime has no checked copy to start platform runs with (its optional checked_copy() → (copy, why)), or
    None: it has one, or it keeps no store of copies (unversioned). For doctor, the status page and llm_ready."""
    fn = getattr(_module(name or default_name()), "checked_copy", None)
    if not callable(fn):
        return None
    _copy, why = fn()
    return why or None


def load(name: str | None = None, ports=None, platform_runs: bool = True):
    """Get a runtime's module. A requested interface only partly implemented → MissingFunctions (a bug, not something
    that breaks only when called); entirely absent → Unsupported (lack of capability: the caller says why and switches
    the feature off). platform_runs: a port that starts platform runs (PLATFORM_RUNS) is asked for to start one, so with
    no checked copy of the tool it is refused (NoCheckedCopy, with the runtime's reason). False only for a caller that
    reads or parses through those ports and starts no run itself (a lease's reader, mailbox dispatch's routing)."""
    name = name or default_name()
    mod = _module(name)
    ports = tuple(p for p in PORTS if p not in OPTIONAL) if ports is None else ports
    absent = []
    for p in ports:
        have = [fn for fn in PORTS[p] if callable(getattr(mod, fn, None))]
        if not have:
            absent.append(p)
        elif len(have) < len(PORTS[p]):
            missing = [f"{p}.{fn}" for fn in PORTS[p] if fn not in have]
            raise MissingFunctions(_("runtime {name} ({module}) is missing: {missing}", name=name, module=RUNTIMES[name],
                                     missing=", ".join(missing)))
    if absent:
        labels = port_labels()
        raise Unsupported(_("runtime {name} has no {missing} ({settings} runtime.default; to use this feature, install a "
                            "coding agent that supports it)", name=name, missing=or_list(labels.get(p, p) for p in absent)))
    if platform_runs and set(ports) & set(PLATFORM_RUNS) and (why := no_checked_copy(name)):
        raise NoCheckedCopy(why)
    return mod


def load_completion(impl: str):
    """hub.json llm.providers' impl → the module implementing the completion interface (a provider, or a runtime with
    completion)."""
    if impl in PROVIDERS:
        mod = importlib.import_module(PROVIDERS[impl])
        missing = [fn for fn in PORTS["completion"] if not callable(getattr(mod, fn, None))]
        if missing:
            raise MissingFunctions(_("provider {impl} is missing: {missing}", impl=impl, missing=", ".join(missing)))
        return mod
    if impl in RUNTIMES:
        return load(impl, ports=("completion",))
    raise KeyError(_("no such completion implementation: {impl} (have: {have})", impl=impl,
                     have=", ".join([*PROVIDERS, *RUNTIMES])))


# ---------- more than one runtime the user opens sessions with (docs/design/mailbox-runtimes.md A1) ----------
# runtime.default is the agent the platform starts (headless dispatch, background resume, agent jobs, leases).
# runtime.installed lists every agent the user opens sessions with (default: [runtime.default]). A session id keeps the
# form its runtime gives it when that runtime is runtime.bare_ids (the platform's ids from before A1: every one written
# then is Claude Code's, so unset it means DEFAULT, whatever runtime.default says now); any other runtime's ids are
# written <runtime>:<id>, and mcp:<pid>:<start> are the MCP server's (A3). So nothing on the bus needs migrating, and
# changing runtime.default never reroutes an old id.

def rules_file_names() -> list[str]:
    """Every registered runtime's RULES_FILE_NAMES, whichever is installed: a memory branch is read by whichever runs tomorrow."""
    out = []
    for name in RUNTIMES:
        out += [n for n in getattr(_module(name), "RULES_FILE_NAMES", ()) if n not in out]
    return out


def credential_paths() -> tuple[list[str], list[str]]:
    """(dirs, files): where the protected runtimes (protected_runtimes: the default one, runtime.installed, and those
    protected whatever is installed) keep their login, from each one's credential_paths() ({"dirs": [...], "files":
    [...]}, absolute paths, asked now): unreadable in every sandbox (policy.py credentials). A runtime that declares none
    adds nothing."""
    dirs, files = [], []
    for name in protected_runtimes():   # an adapter that can't be loaded is left out there, and said
        fn = getattr(_module(name), "credential_paths", None)
        decl = (fn() if callable(fn) else None) or {}
        dirs += [str(d) for d in decl.get("dirs") or () if str(d) not in dirs]
        files += [str(f) for f in decl.get("files") or () if str(f) not in files]
    return dirs, files


def sandbox_git_env() -> list[dict]:
    """What the protected runtimes' own sandboxes set for git in every command their sessions run (each one's optional
    sandbox_git_env(): exact ssh commands, proxy URL patterns, proxy auth methods, whether the session folder comes as
    safe.directory), asked now. A runtime that declares none adds nothing: whatever its sandbox sets refuses a
    forwarded git call (git_allow.sandbox_set)."""
    out: list[dict] = []
    for name in protected_runtimes():
        fn = getattr(_module(name), "sandbox_git_env", None)
        if callable(fn) and (decl := fn()):
            out.append(decl)
    return out


def agent_homes(but: str) -> list[str]:
    """The homes of the protected runtimes other than but (each one's optional agent_home(): every project's
    conversations, its settings), denied whole to but's sessions in a sandboxed project (docs/design/runtime-codex.md,
    r2 S10). Kept apart from credential_paths: a runtime's own sessions need their own home."""
    out: list[str] = []
    for name in protected_runtimes():
        if name == but:
            continue
        fn = getattr(_module(name), "agent_home", None)
        out += [str(d) for d in (fn() if callable(fn) else None) or () if str(d) not in out]
    return out


def installed() -> list[str]:
    """hub.json runtime.installed: the registered runtimes the user opens sessions with, in order, no repeats."""
    try:
        import hubconf
        names = hubconf.get("runtime.installed") or None
    except Exception:
        names = None
    out = []
    for n in names if isinstance(names, list) else [default_name()]:
        if isinstance(n, str) and n in RUNTIMES and n not in out:
            out.append(n)
    return out or [default_name()]


def rendered_runtimes() -> list[str]:
    """The runtimes a switched-on project gets session files of (git-broker.md: a runtime's fenced session file is
    rendered for every switched-on project whatever the list says): the installed and default ones, and every one whose
    adapter lists its installs, found on the machine or not (one installed after the switch loads the fenced file)."""
    out = list(dict.fromkeys([*installed(), default_name()]))
    return out + [n for n in RUNTIMES if n not in out and callable(getattr(_module(n), "installs", None))]


def switch_runtimes() -> list[str]:
    """The runtimes a switched-on project's sessions may use (git-broker.md, "This half runs whenever any Codex is found
    or listed", r6 B1): runtime.installed and runtime.default, and any whose adapter lists its installs on the machine
    (installs()) and finds one, or can't list them (that can't be taken as none)."""
    out = list(dict.fromkeys([*installed(), default_name()]))
    for n in RUNTIMES:
        if n in out:
            continue
        fn = getattr(_module(n), "installs", None)
        if callable(fn) and fn() != []:
            out.append(n)
    return out


def platform_work() -> list[str]:
    """The runtimes the platform starts its own runs with: runtime.default, a judgment point's pin (llm.points.<point>.runtime)
    and a provider whose impl is a runtime. Not runtime.installed alone: a runtime only there is one the user opens sessions
    with, which gets no copy of the platform's, no check that uses the user's login and nothing installed for it while its
    sessions can't be confined (docs/design/runtime-codex.md, Step 1 r2, D11 and S6)."""
    try:
        import hubconf
        points, providers = hubconf.get("llm.points") or {}, hubconf.get("llm.providers") or {}
    except Exception:
        points, providers = {}, {}
    out = [default_name()]
    for point in points.values() if isinstance(points, dict) else ():
        if isinstance(point, dict) and isinstance(point.get("runtime"), str):
            out.append(point["runtime"])
    for prov in providers.values() if isinstance(providers, dict) else ():
        if isinstance(prov, dict) and isinstance(prov.get("impl"), str):
            out.append(prov["impl"])
    return [n for n in dict.fromkeys(out) if n in RUNTIMES]


def bare_runtime() -> str:
    """The runtime whose session ids are written without a prefix (hub.json runtime.bare_ids, else DEFAULT)."""
    try:
        import hubconf
        name = hubconf.get("runtime.bare_ids") or DEFAULT
    except Exception:
        name = DEFAULT
    return name if name in RUNTIMES else DEFAULT


def qualify(name: str | None, native: str | None) -> str | None:
    """A runtime's own session id → the platform's: as it is for the bare runtime, <runtime>:<id> otherwise."""
    if not native:
        return native
    name = name or default_name()
    return native if name == bare_runtime() else f"{name}:{native}"


def runtime_of(sid: str | None) -> tuple[str | None, str | None]:
    """The platform's session id → (runtime, that runtime's own id). An MCP server's id (mcp:…) and an empty one belong
    to no runtime: (None, sid)."""
    if not sid or sid.startswith("mcp:"):
        return None, sid
    head, sep, rest = sid.partition(":")
    if sep and head in RUNTIMES and head != bare_runtime():
        return head, rest
    return bare_runtime(), sid


class Sessions:
    """The sessions port over every installed runtime that has it, each call routed by runtime_of(sid): what dispatch
    asks (live_sessions is their union, in the platform's ids). wake goes to the session's runtime when it has the
    wake port. Resuming or forking a session in the background runs the mailbox-conversation point on the session's own
    runtime (llm.py --session), when that runtime has the agent port and runs the point (can_resume); the others are
    handled as delegations."""

    def __init__(self, names=None):
        self.mods, self._gated = {}, {}
        for n in names or installed():
            try:
                self.mods[n] = load(n, ports=("sessions",))
            except Unsupported:
                pass

    def _mod(self, sid):
        name, native = runtime_of(sid)
        return self.mods.get(name), native

    def live_sessions(self) -> set[str]:
        return {qualify(n, s) for n, m in self.mods.items() for s in m.live_sessions()}

    def judges(self, sid) -> bool:
        """Whether this session's runtime has the sessions port. If not, it can't be judged: absent from live_sessions
        says nothing about it (no port is the feature off, not the session gone)."""
        return self._mod(sid)[0] is not None

    def alive(self, sid) -> bool:
        m, native = self._mod(sid)
        return bool(m) and m.alive(native)

    def context_size(self, sid):
        m, native = self._mod(sid)
        return m.context_size(native) if m else None

    def gated(self, sid) -> list[str]:
        """The safety checks this session's version failed, its project's sessions sandboxed (gated above): every path
        that starts work in a session asks here (docs/design/runtime-versions.md section 6). Asked once per session per
        instance (a dispatch tick makes one)."""
        if sid not in self._gated:
            self._gated[sid] = gated(sid) if sid and not str(sid).startswith("mcp:") else []
        return self._gated[sid]

    def can_resume(self, sid) -> bool:
        """Whether a background copy of this session can be started: its own runtime (installed, with the agent port and
        resume_args) runs mailbox-conversation (its optional point_refusal admits it), the session isn't gated, and a fork
        of its version by the platform's copy isn't refused (fork_refusal; section 5). llm.py runs the point on that
        runtime (--session; docs/design/runtime-codex.md, Step 3 r4). Which project's session it is, and whether that
        project is sandboxed, is hubbus's question (forkable: the presence its hooks recorded)."""
        name, _native = runtime_of(sid)
        if name not in self.mods or "agent" not in capabilities(name) \
                or not callable(getattr(self.mods[name], "resume_args", None)):
            return False
        refusal = getattr(self.mods[name], "point_refusal", None)
        if callable(refusal):
            import yaml
            import hubconf
            try:
                spec = yaml.safe_load((hubconf.ROOT / "contracts" / "llm-points.yaml").read_text())["points"][RESUME_POINT]
            except (OSError, KeyError, TypeError, yaml.YAMLError):
                return False
            if refusal(RESUME_POINT, spec):
                return False
        return not self.gated(sid) and fork_refusal(sid) is None

    def resume_args(self, sid) -> list[str]:
        if not self.can_resume(sid):
            raise Unsupported(_("session {sid} can't be resumed in the background", sid=sid))
        m, native = self._mod(sid)
        return m.resume_args(native)

    def session_origin(self, sid) -> tuple[bool, str | None]:
        """Where the session's own runtime recorded it began, for a runtime whose resume finds an id anywhere (its optional
        session_origin; Codex): (True, the folder resolved) or (True, None) when that can't be read; (False, None) for a
        runtime that doesn't say, whose resume the tool itself binds to the session's folder. hubbus
        forks a session only in its project's folder (forkable; docs/design/runtime-codex.md, Step 3 r4)."""
        m, native = self._mod(sid)
        fn = getattr(m, "session_origin", None) if m else None
        return (True, fn(native)) if callable(fn) else (False, None)

    def wake(self, sid, text) -> bool:
        m, native = self._mod(sid)
        fn = getattr(m, "wake", None) if m else None
        if not callable(fn):
            raise Unsupported(missing_label(runtime_of(sid)[0], "wake") if m else sid)
        return fn(native, text)

    def tells_later(self, sid) -> bool:
        """tells_later(sid) below, for this instance's runtimes: a session of none of them shows letters as before."""
        m, _native = self._mod(sid)
        return True if m is None else tells_later(sid)

    def can_wake(self, sid) -> bool:
        """False for a runtime with no wake port: nothing could wake it."""
        m, native = self._mod(sid)
        fn = getattr(m, "can_wake", None) if m else None
        return bool(callable(fn) and fn(native))

    def wake_gap(self, sid) -> str | None:
        """Why this session can't be woken (WAKE_GAPS); None when it can."""
        if self.can_wake(sid):
            return None
        m, native = self._mod(sid)
        if not callable(getattr(m, "can_wake", None)):
            return "no_port"
        fn = getattr(m, "wake_gap", None)
        return fn(native) if callable(fn) else "not_armed"

    def session_status(self, sid) -> str:
        """The session's status; a runtime with no such port can't tell, and neither can an answer outside the list."""
        m, native = self._mod(sid)
        fn = getattr(m, "session_status", None) if m else None
        status = fn(native) if callable(fn) else "unknown"
        return status if status in SESSION_STATUSES else "unknown"

    def session_statuses(self, sids, deadline: float | None = None) -> dict:
        """session_status for the sessions whose runtime answers for many in one look (session_statuses), one look per
        runtime; the others are left out, for the caller to ask one at a time if it will. deadline: the time.monotonic()
        the looks end by (the caller's budget), passed to a runtime that takes one."""
        import inspect
        out, groups = {}, {}
        for sid in sids:
            m, native = self._mod(sid)
            if m is not None and callable(getattr(m, "session_statuses", None)):
                groups.setdefault(id(m), (m, {}))[1][native] = sid
        for m, names in groups.values():
            takes = deadline is not None and "deadline" in inspect.signature(m.session_statuses).parameters
            got = m.session_statuses(list(names), **({"deadline": deadline} if takes else {}))
            for native, sid in names.items():
                status = got.get(native) if isinstance(got, dict) else None
                out[sid] = status if status in SESSION_STATUSES else "unknown"
        return out

    def session_summary(self, sid) -> str | None:
        m, native = self._mod(sid)
        fn = getattr(m, "session_summary", None) if m else None
        return fn(native) if callable(fn) else None

    def open_sessions(self) -> dict:
        """{session: its process record} for the sessions on record whose process runs, of these runtimes (open_sessions
        below). Raises SessionsUnknown when that can't be looked up."""
        return {s: r for s, r in open_sessions().items() if r["runtime"] in self.mods}


def _parent_and_command(pid: int) -> tuple[int | None, str]:
    """A process's parent pid and command line (/proc on Linux, ps elsewhere); (None, "") when it can't be read."""
    import subprocess
    try:
        if os.path.exists("/proc/self/stat"):
            with open(f"/proc/{pid}/stat") as fh:
                ppid = int(fh.read().rsplit(")", 1)[1].split()[1])
            with open(f"/proc/{pid}/cmdline", "rb") as fh:
                return ppid, fh.read().replace(b"\0", b" ").decode(errors="replace").strip()
        r = subprocess.run(["ps", "-o", "ppid=,command=", "-p", str(pid)], capture_output=True, text=True, timeout=10)
        ppid, _sp, cmd = r.stdout.strip().partition(" ")
        return (int(ppid), cmd.strip()) if r.returncode == 0 and ppid.isdigit() else (None, "")
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None, ""


def ancestors(pid: int | None = None, limit: int = 64):
    """(pid, command line) of this process's parent, its parent, … up to pid 1 (included: in a container the init
    can be the parent)."""
    pid = os.getpid() if pid is None else pid
    for _i in range(limit):
        ppid, _cmd = _parent_and_command(pid)
        if not ppid:
            return
        yield ppid, _parent_and_command(ppid)[1]
        if ppid <= 1:
            return
        pid = ppid


def process_starts(pids, strict: bool = False) -> dict:
    """When each of these processes started, in whole seconds since the epoch: {pid: "<seconds>"}, a process that
    doesn't exist (or can't be read) left out. With the pid it names one process: a pid reused later has another start
    time. One ps for all of them (macOS), or /proc (Linux). strict: a lookup that failed raises SessionsUnknown instead
    of reading as "none of them runs" (ps -p exits 1 with nothing to say when no such pid exists: that's an answer).
    ps refuses a whole lookup over one pid it won't take (macOS: "process id too large"), so a refusal is looked into:
    if ps can read this very process it is the pid's fault, each is asked alone, and a pid it refuses is gone. If it
    can't, the lookup failed."""
    import subprocess
    import time
    pids = sorted({p for p in pids if isinstance(p, int) and not isinstance(p, bool) and p > 0})
    if not pids:
        return {}
    out = {}
    try:
        if os.path.exists("/proc/self/stat"):
            with open("/proc/stat") as fh:
                btime = next(int(line.split()[1]) for line in fh if line.startswith("btime "))
            tick = os.sysconf("SC_CLK_TCK")
            for pid in pids:
                try:
                    with open(f"/proc/{pid}/stat") as fh:
                        # field 22: clock ticks after boot (the fields after "(comm)" start at field 3)
                        out[pid] = str(btime + int(fh.read().rsplit(")", 1)[1].split()[19]) // tick)
                except (OSError, ValueError, IndexError):
                    pass
            return out
        import calendar
        def ask(some):
            return subprocess.run(["ps", "-o", "pid=,lstart=", "-p", ",".join(map(str, some))], capture_output=True,
                                  text=True, timeout=10, env={**os.environ, "LC_ALL": "C", "TZ": "UTC"})

        r = ask(pids)
        lines = r.stdout.splitlines()
        if r.returncode != 0 and r.stderr.strip():
            if ask([os.getpid()]).returncode != 0:
                if strict:
                    raise SessionsUnknown(r.stderr.strip()[:200])
                return out
            lines = [line for pid in pids if (one := ask([pid])).returncode == 0 for line in one.stdout.splitlines()]
        for line in lines:
            pid, _sp, when = line.strip().partition(" ")
            try:
                out[int(pid)] = str(calendar.timegm(time.strptime(" ".join(when.split()), "%a %b %d %H:%M:%S %Y")))
            except ValueError:
                pass
    except (OSError, ValueError, StopIteration, subprocess.SubprocessError) as e:
        if strict:
            raise SessionsUnknown(repr(e)) from e
    return out


def process_start(pid: int) -> str | None:
    """When process pid started (process_starts); None: no such process, or it can't be read."""
    return process_starts([pid]).get(pid)


# ---------- the sessions the hooks saw running (docs/design/mailbox-runtimes.md B1, "forked sessions") ----------
# A session's hook knows both its real session id (the hook input) and its process (the runtime's session_pid(env)),
# which the process table alone doesn't pair up: a session started as a fork of another runs under a new id that is on
# no command line. So every hook in a project records <session>.live in hubconf.session_addresses_dir() (the secrets
# directory: written by the hook outside any sandbox, in every sandbox's deny_read, not backed up, removed at the
# session's end with its other files): {runtime, pid, start, cwd, project}. A record counts while that pid runs with that
# start time, so a reused pid never fakes it. One process runs one session at a time: writing a record drops the others
# naming the same process (a /clear, a fork whose first hook still carried the parent's id). Except for a runtime whose one
# process (a daemon) runs many sessions (its SESSION_STALE_S): its records carry stale_s, drop no other, take no project
# from another, are touched at every hook, and count only while the last hook is younger than stale_s (a window that
# closed fires no end, and the daemon runs on; docs/design/runtime-codex.md r2 B2).
# project is the project of the folder the process was first recorded in, and it stays with the process whichever session
# id or folder later hooks carry: a compaction after wandering into another folder doesn't move it. A record with none
# (written before this field) gets it at its next hook, from the record's own folder. Two processes under one id (a fork whose
# first hook carries its parent's id, a resume while the first still runs): the one on record keeps it until it exits, so a
# parent's project isn't lost to its fork. It says where a process began as far as its hooks showed, not what the session
# has read (docs/design/mailbox-session-first.md, step 3's record). It is the name at that time: a reader goes through the
# project's current name.

SESSION_RECORD = "live"
SESSION_SUMMARY = "last"   # <session>.last: a runtime's, read through its session_summary
SESSION_VERSION = "version"   # <session>.version: the tool's version its hooks read, kept past its end (record_session)
SESSION_ENDED = "ended"       # <session>.ended: it ended on record (mark_ended), kept past its end: what a runtime's check
#                               for sessions run without its hooks reads (runtime_codex.unrecorded)
UNREADABLE = "unreadable"     # a version the runtime's session_version couldn't read: pending, never gated
# What stays while the session's process runs, whatever its age: its last reply, and a waiter's record, whose stale heartbeat
# is the only word of why that session can't be woken (Sessions.wake_gap)
WITH_RECORD = (SESSION_SUMMARY, "waiter")


def _read_record(path) -> dict | None:
    import json
    try:
        rec = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    ok = isinstance(rec, dict) and isinstance(rec.get("pid"), int) and isinstance(rec.get("start"), str) \
        and isinstance(rec.get("runtime"), str)
    return rec if ok else None


def _write_record(f, rec: dict) -> None:
    import json
    f.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = f.with_name(f".{f.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump(rec, fh)
    os.replace(tmp, f)


def _project_named(rec) -> str | None:
    p = rec.get("project") if rec else None
    return p if isinstance(p, str) and p else None


def _folder_project(rec, project_of) -> str | None:
    """The project of the folder this record names. Before the field existed a start rewrote that folder, so it can already be
    one the session wandered into: the nearest thing there is, and nearer than the hook's."""
    folder = rec.get("cwd")
    return project_of(folder) if callable(project_of) and isinstance(folder, str) else None


def _version_fields(version, pid) -> dict:
    """{version, build?} from the runtime's session_version(pid) (version: a callable, or None for none), {} when there is
    no such reader. What it can't read is UNREADABLE, never left out: a record with no version is one written before it was
    read, which is read again at the next hook."""
    if not callable(version):
        return {}
    try:
        got = version(pid)
    except Exception:
        got = None
    v, build = got if isinstance(got, tuple) and len(got) == 2 else (None, None)
    v = v if isinstance(v, str) and v else UNREADABLE
    return {"version": v, **({"build": build} if isinstance(build, str) and build else {})}


def _write_version(session: str, rec: dict) -> None:
    """<session>.version: the version its process record names, kept past the session's end (hubconf.KEPT_SUFFIXES) for
    the per-version gate on a closed session (a fork or resume of it). Never written from a transcript, which a sandboxed
    session can write (docs/design/runtime-versions.md, r3)."""
    import hubconf
    f = hubconf.session_file(session, SESSION_VERSION)
    if f and rec.get("version"):
        _write_record(f, {k: rec[k] for k in ("runtime", "version", "build", "project") if rec.get(k)})


def record_session(session: str, runtime: str, pid, cwd: str, *, refresh: bool = True, wanted=None, project_of=None,
                   version=None, stale_s: int | None = None) -> bool:
    """Record that this session (a platform id) runs in process pid. refresh=False (the hooks after a session's start)
    leaves a record naming the same process as it is, so a tool call costs no process lookup, except that one with no
    project or no version gets them. A record naming another process that still runs stays. wanted(pid): asked only when it
    would write a new record (the runtime's person_session: a headless run gets none). project_of(folder): which project a
    folder is in; a process already on record keeps the one it has, or takes it from its record's folder, never this hook's.
    version(pid): the runtime's session_version, read on every write (start, a /clear's takeover, a backfill) and kept in
    <session>.version too. stale_s: the runtime's processes are shared (its SESSION_STALE_S, above): the record says so,
    and a hook of the same process touches it. Whether it wrote."""
    import hubconf
    f = hubconf.session_file(session, SESSION_RECORD)
    if not f or not isinstance(pid, int) or pid <= 1:
        return False
    old = _read_record(f)
    if old and old["runtime"] == runtime:
        if old["pid"] != pid:
            if process_starts([old["pid"]]).get(old["pid"]) == old["start"]:
                return False
        elif not refresh:
            if stale_s:
                try:
                    os.utime(f)
                except OSError:
                    pass
            project = None if _project_named(old) else _folder_project(old, project_of)
            fields = {} if old.get("version") else _version_fields(version, pid)
            if project or fields:
                rec = {**old, **({"project": project} if project else {}), **fields}
                _write_record(f, rec)
                _write_version(session, rec)
            return bool(project or fields)
    if wanted is not None and not wanted(pid):
        return False
    start = process_start(pid)
    if not start:
        return False
    if stale_s:   # a shared process: only this session's own record lends the project
        same = [(f, old)] if old and old["pid"] == pid and old["start"] == start else []
    else:
        same = [(other, rec) for other in f.parent.glob(f"*.{SESSION_RECORD}")
                if (rec := _read_record(other)) and rec["pid"] == pid and rec["start"] == start]
    # its own record's first: a /clear's new id takes the project of the record it replaces
    same.sort(key=lambda x: x[0] != f)
    project = next((_project_named(rec) for _other, rec in same if _project_named(rec)), None) \
        or (_folder_project(same[0][1], project_of) if same else None) \
        or (project_of(cwd) if callable(project_of) else None)
    rec = {"runtime": runtime, "pid": pid, "start": start, "cwd": cwd, **({"project": project} if project else {}),
           **_version_fields(version, pid), **({"stale_s": int(stale_s)} if stale_s else {})}
    _write_record(f, rec)
    _write_version(session, rec)
    for other, _rec in same:
        if other != f:
            other.unlink(missing_ok=True)
    return True


def mark_ended(session: str) -> bool:
    """At a session's end, before its files go: <session>.ended when it was on record (its process record is there), so a
    session that ended normally isn't taken for one its hooks never saw. Whether it wrote."""
    import hubconf
    f, rec = hubconf.session_file(session, SESSION_RECORD), None
    rec = _read_record(f) if f else None
    out = hubconf.session_file(session, SESSION_ENDED)
    if not rec or not out:
        return False
    _write_record(out, {"runtime": rec["runtime"], **({"project": rec["project"]} if _project_named(rec) else {})})
    return True


def touch_record(session: str, runtime: str) -> bool:
    """A hook after a shared-process session's start (its runtime's SESSION_STALE_S): its record, when there is one of this
    runtime with stale_s, only touched, so the hook looks up no process. Whether there was one."""
    import hubconf
    f = hubconf.session_file(session, SESSION_RECORD)
    rec = _read_record(f) if f else None
    if not rec or rec["runtime"] != runtime or not rec.get("stale_s"):
        return False
    try:
        os.utime(f)
    except OSError:
        return False
    return True


def process_path(pid) -> str | None:
    """The real path of the executable process pid runs (Linux: /proc/<pid>/exe; macOS: libproc's proc_pidpath), links
    resolved; None when it can't be read. Reads, never runs anything (docs/design/runtime-versions.md V-M4)."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return None
    try:
        if os.path.exists("/proc/self/exe"):
            return os.path.realpath(os.readlink(f"/proc/{pid}/exe"))
        import ctypes
        import ctypes.util
        lib = ctypes.CDLL(ctypes.util.find_library("proc") or "/usr/lib/libproc.dylib", use_errno=True)
        buf = ctypes.create_string_buffer(4096)
        n = lib.proc_pidpath(ctypes.c_int(pid), buf, ctypes.c_uint32(4096))
        return os.path.realpath(os.fsdecode(buf.value)) if n > 0 else None
    except (OSError, AttributeError, ValueError, TypeError):
        return None


# ---------- the user's sessions' versions (docs/design/runtime-versions.md sections 5 and 6) ----------
# A session's version is what its hooks read from its process (record_session, through the runtime's session_version):
# its process record while it runs, <session>.version once it has closed, never its transcript. Each version is checked
# when first seen (bin/session-versions.py, the session-side checks: Check.side "session"), its result kept in
# <state>/runtime-conformance/<runtime>/<version>.session.json. Two rules read it here, at one place each:
# - gated(session): a sandboxed project's session whose version failed a safety check: the platform starts no work in it
#   (no letter shown, no wake, no route, no fork or resume of it). Anything else (no result yet, unreadable, not
#   installable, not checkable, an error, an unsandboxed project) is as before: never gated.
# - fork_refusal(session): a fork or resume of it with the platform's current copy is refused when that pair failed
#   sessions-fork; a pair not checked yet is as before.

_VERSION = __import__("re").compile(r"^\d+\.\d+\.\d+$")
FORK_CHECK = "sessions-fork"
STATUS_CHECK = "session-status"


def _json_file(path) -> dict | None:
    import json
    try:
        got = json.loads(path.read_text()) if path else None
    except (OSError, ValueError):
        return None
    return got if isinstance(got, dict) else None


def session_version(session: str, rec: dict | None = None) -> dict | None:
    """{runtime, version, build?, project?} of this session: its process record's (rec, else the one on file), else what its
    hooks left in <session>.version; None when neither says (pending)."""
    import hubconf
    for got in (rec, _json_file(hubconf.session_file(session, SESSION_RECORD)),
                _json_file(hubconf.session_file(session, SESSION_VERSION))):
        if isinstance(got, dict) and isinstance(got.get("version"), str) and isinstance(got.get("runtime"), str):
            return {k: got[k] for k in ("runtime", "version", "build", "project") if isinstance(got.get(k), str)}
    return None


def checkable_version(version) -> bool:
    """A version string that names a version (not UNREADABLE, nothing a file name could abuse)."""
    return isinstance(version, str) and bool(_VERSION.match(version))


def session_result_file(runtime: str, version: str):
    """Where the session-side checks of this runtime's version are recorded (bin/session-versions.py); None for a name
    that isn't one."""
    import hubconf
    if runtime not in RUNTIMES or not checkable_version(version):
        return None
    return hubconf.STATE / "runtime-conformance" / runtime / f"{version}.session.json"


def session_result(runtime: str, version: str) -> dict | None:
    return _json_file(session_result_file(runtime, version))


def failed_checks(doc: dict | None, kind: str | None = None) -> list[str]:
    """The checks of a result that failed (of this kind only, when given): a fail, never an error or not-checkable."""
    return sorted(n for n, c in ((doc or {}).get("checks") or {}).items()
                  if isinstance(c, dict) and c.get("state") == "fail" and (kind is None or c.get("kind") == kind))


def check_state(runtime: str, version: str, check: str) -> str | None:
    """The state one session-side check of this version ended in; None when it hasn't been checked."""
    c = ((session_result(runtime, version) or {}).get("checks") or {}).get(check)
    return c.get("state") if isinstance(c, dict) else None


def _project_doc(project) -> dict | None:
    """This project's registry entry, by its name now or one it had."""
    import hubconf
    docs = hubconf.projects()
    doc = docs.get(project) if isinstance(project, str) else None
    if doc is None and isinstance(project, str):
        doc = next((d for n, d in docs.items() if project in hubconf.former_names(n)), None)
    return doc


def _sessions_sandboxed(project) -> bool:
    """Whether this project's sessions are sandboxed (policy.mail_outbox: enforce.sandbox), by its name now or one it had."""
    import policy
    return policy.mail_outbox(_project_doc(project))


def holding(result: dict | None, failed: list[str], doc: dict | None, project: str | None = None) -> list[str]:
    """Of a result's failed checks, those that hold this project's sessions: a check that holds HOLDS_GIT_PLATFORM only
    when the project's git goes through the platform (policy.git_platform; docs/design/git-broker.md, step 4); one that
    holds HOLDS_SESSIONS_UNFENCED only when the project's switch record doesn't say rebuilt (keyed on the record, r6 S6;
    no project named counts as not rebuilt). What a check holds is its current definition's (holds_of)."""
    import policy
    checks = (result or {}).get("checks") or {}
    rt = (result or {}).get("runtime")
    on = policy.git_platform(doc)
    rebuilt = None
    out = []
    for n in failed:
        holds = holds_of(rt, n, (checks.get(n) or {}).get("holds"))
        if holds == HOLDS_GIT_PLATFORM and not on:
            continue
        if holds == HOLDS_SESSIONS_UNFENCED and (checks.get(n) or {}).get("state") == "fail":
            if rebuilt is None:
                import git_broker
                rebuilt = bool(project) and git_broker.switch_state(project, doc) == git_broker.REBUILT
            if rebuilt:
                continue
        out.append(n)
    return out


def branch_calls_on() -> bool:
    """Whether any project declares a branch call (an agent call with output: branch; the registry; one that can't be
    read counts as yes)."""
    try:
        import hubconf
        return any(isinstance(d, dict) and d.get("output") == "branch"
                   for doc in hubconf.projects().values() for d in ((doc or {}).get("agents") or {}).values())
    except Exception:
        return True


def scope_on(holds: str) -> bool | None:
    """For a check that holds only some projects (HOLDS_GIT_PLATFORM, HOLDS_BRANCH): whether any such project is here
    now. None for one that holds every run."""
    if holds == HOLDS_GIT_PLATFORM:
        return git_platform_on()
    if holds in (HOLDS_BRANCH, HOLDS_LIFT):
        return branch_calls_on()
    return None


SCOPED = (HOLDS_GIT_PLATFORM, HOLDS_BRANCH, HOLDS_LIFT)


def git_platform_on() -> bool:
    """Whether any project's git goes through the platform (the registry; one that can't be read counts as yes)."""
    try:
        import hubconf
        import policy
        return any(policy.git_platform(d) for d in hubconf.projects().values())
    except Exception:
        return True


def gated(session: str, rec: dict | None = None) -> list[str]:
    """The safety checks this session's version failed, when its project's sessions are sandboxed: the platform starts no
    work in it. [] when not gated. A check that holds only switched-on projects' sessions (HOLDS_GIT_PLATFORM) counts
    only for such a project. A registry that can't be read then gates it (a recorded failure, and nothing to say the
    project isn't sandboxed)."""
    v = session_version(session, rec)
    if not v or not checkable_version(v.get("version")):
        return []
    result = session_result(v["runtime"], v["version"])
    failed = failed_checks(result, "safety")
    if not failed:
        return []
    try:
        return holding(result, failed, _project_doc(v.get("project")), v.get("project")) \
            if _sessions_sandboxed(v.get("project")) else []
    except Exception:
        return failed


def pair_state(runtime: str, version: str) -> tuple[str, str | None, str]:
    """How a session written by this version fares when the platform's current copy forks or resumes it (section 5):
    (state, current's version, the check's reason). state: "same" (the version is current's own), "pass" or "fail" (its
    sessions-fork check against that very copy), "pending" (no result, one against another copy, an error, no current)."""
    try:
        import runtime_store
        cur = runtime_store.current(runtime)
    except Exception:
        cur = None
    if cur is None:
        return "pending", None, ""
    if cur.version == version:
        return "same", cur.version, ""
    doc = session_result(runtime, version) or {}
    c = (doc.get("checks") or {}).get(FORK_CHECK) or {}
    state = c.get("state") if doc.get("current") == cur.version and c.get("state") in ("pass", "fail") else "pending"
    return state, cur.version, str(c.get("reason") or "")


def fork_refusal(session: str) -> str | None:
    """Why a fork or resume of this session with the platform's current copy is refused: its version's sessions-fork
    check, run against that very copy, failed. None when it passed, the session runs that copy's own version, or the pair
    isn't checked yet (as before, docs/design/runtime-versions.md section 5)."""
    v = session_version(session)
    if not v or not checkable_version(v.get("version")):
        return None
    state, current, reason = pair_state(v["runtime"], v["version"])
    if state != "fail":
        return None
    return _("this session's {runtime} version {version} can't be forked by the platform's copy {current}: {reason}",
             runtime=v["runtime"], version=v["version"], current=current or "-", reason=reason or FORK_CHECK)


def _fresh_record(path, rec, now: float) -> bool:
    """A shared process's record (stale_s) counts only while its session's last hook is younger than stale_s."""
    stale = rec.get("stale_s")
    if not isinstance(stale, int) or isinstance(stale, bool) or stale <= 0:
        return True
    try:
        return now - path.stat().st_mtime <= stale
    except OSError:
        return False


def running_records(paths, strict: bool = False) -> dict:
    """Of these session records, the ones whose process still runs with the start time recorded (and, for a shared
    process, whose session had a hook within its stale_s): {path: record}. One process lookup for all of them. strict: see
    process_starts."""
    import time
    now = time.time()
    recs = {p: r for p in paths if (r := _read_record(p)) and _fresh_record(p, r, now)}
    starts = process_starts([r["pid"] for r in recs.values()], strict=strict)
    return {p: r for p, r in recs.items() if starts.get(r["pid"]) == r["start"]}


def open_sessions() -> dict:
    """{session (a platform id): its record} for the sessions on record whose process still runs: what a person has open
    in a project (a headless run gets no record). Raises SessionsUnknown when that can't be looked up."""
    import hubconf
    try:
        files = list(hubconf.session_addresses_dir().glob(f"*.{SESSION_RECORD}"))
    except OSError:
        return {}
    out = {}
    for f, rec in running_records(files, strict=True).items():
        session = hubconf.session_of_file(f.name)
        if session and runtime_of(session)[0] == rec["runtime"]:
            out[session] = rec
    return out


def recorded_sessions(runtime: str) -> set[str]:
    """This runtime's sessions (its own ids) whose recorded process still runs. Raises SessionsUnknown when that can't
    be looked up."""
    return {runtime_of(s)[1] for s, rec in open_sessions().items() if rec["runtime"] == runtime}


def session_runtime(chain=None) -> str | None:
    """Which installed runtime's session this process runs under (docs/design/service-ecosystem.md, step 3b): the
    nearest ancestor that a runtime's session_process claims. None: none claims one, or the process was reparented to
    pid 1 (its session gone). For a process whose environment can't be relied on to name one (an MCP server). chain:
    (pid, command) pairs, nearest first (tests); the process's own ancestors otherwise."""
    got = session_ancestor(chain)
    return got[0] if got else None


def session_ancestor(chain=None) -> tuple[str, int] | None:
    """(runtime, pid) of the session process session_runtime goes by; None as there."""
    chain = list(ancestors()) if chain is None else list(chain)
    if not chain:
        return None
    # every runtime the platform knows claims its own (one not installed here too): a session of an uninstalled one
    # inside another's must read as unknown, never as the outer one's
    claims = []
    for name in RUNTIMES:
        try:
            fn = getattr(_module(name), "session_process", None)
        except (KeyError, ImportError):
            continue
        if callable(fn):
            claims.append((name, fn))
    have = set(installed())
    for pid, command in chain:
        for name, fn in claims:
            if fn(command or ""):
                return (name, pid) if name in have else None
        if pid <= 1:   # an unclaimed init: the session is gone (reparented), or there was none
            return None
    return None


class SessionAbove:
    """Which recorded session this process runs under, for telling others (a service is told which session called it):
    the id the hooks recorded for the nearest session process above this one, never one the environment names (a tool
    shell's can be set by the agent, and a session started inside another's inherits that one's). id() reads the records
    again each time, since a /clear gives the same process a new id while an MCP server under it runs on with its old
    environment (measured 12-26, Claude Code 2.1.354). None: no session above, a headless run (it has no record), a
    record not written yet, or a runtime whose one process runs many sessions (stale_s: the process doesn't say which)."""

    def __init__(self, chain=None):
        self.chain, self.process, self.lock = chain, None, threading.Lock()

    def _find(self) -> tuple | None:
        """(runtime, pid, start) of the session process above; () when there is none; None when a lookup failed (a busy
        machine's ps), which is asked again at the next call. An ancestor whose command line can't be read may be a
        session of its own, so nothing past it counts."""
        chain = list(ancestors()) if self.chain is None else list(self.chain)
        got = session_ancestor(chain)
        for pid, command in chain:
            if not command:
                return None
            if got and pid == got[1]:
                start = process_start(pid)
                return (*got, start) if start else None
        return () if chain and chain[-1][0] <= 1 else None

    def id(self) -> str | None:
        import hubconf
        with self.lock:
            if self.process is None:   # once found it stays: a process's ancestors do, until its session ends
                self.process = self._find()
        if not self.process:
            return None
        try:
            files = list(hubconf.session_addresses_dir().glob(f"*.{SESSION_RECORD}"))
        except OSError:
            return None
        found = set()
        for f in files:
            rec = _read_record(f)
            if rec and (rec["runtime"], rec["pid"], rec["start"]) == self.process and not rec.get("stale_s"):
                found.add(hubconf.session_of_file(f.name))
        # two for one process only while a /clear's new record replaces the old one: neither is named then
        return found.pop() if len(found) == 1 else None


def current_session(env=None) -> str | None:
    """Which session the current process belongs to, in the platform's ids. With one installed runtime: that runtime
    answers from the environment, as before A1. With several, each that has session state may find an id in the
    environment (a session started inside another runtime's session inherits that one's variables), so the nearest
    ancestor process that one of them claims as its session (its session_process(command)) decides; nobody claiming
    one = unknown rather than a guess. When the walk can't run at all (a tool's own sandbox refuses reading the process
    table), a runtime whose inside_own_sandbox(env) says this process runs in its sandbox decides, if it alone says so.
    No session interface (runtime_none) = unknown, not an error: mail is sent and presence recorded as usual, just
    without a sending session."""
    env = os.environ if env is None else env
    names = installed()
    if len(names) == 1:
        try:
            return qualify(names[0], load(names[0], ports=("sessions",)).current_session(env))
        except Unsupported:
            return None
    found = {}
    for n in names:
        try:
            sid = load(n, ports=("sessions",)).current_session(env)
        except Unsupported:
            continue
        if sid:
            found[n] = sid
    if len(found) <= 1:
        return next((qualify(n, s) for n, s in found.items()), None)
    walked = False
    for _pid, cmd in ancestors():
        walked = True
        for n, sid in found.items():
            claims = getattr(_module(n), "session_process", None)
            if callable(claims) and claims(cmd):
                return qualify(n, sid)
    if not walked:
        inside = [n for n in found if callable(f := getattr(_module(n), "inside_own_sandbox", None)) and f(env)]
        if len(inside) == 1:
            return qualify(inside[0], found[inside[0]])
    return None


if __name__ == "__main__":
    # rename-project.sh: `runtime_ports.py folder-moved <old> <new>` prints from<TAB>to<TAB>backup, one record a line
    if sys.argv[1:2] == ["folder-moved"] and len(sys.argv) == 4:
        for r in folder_moved(sys.argv[2], sys.argv[3]):
            print("\t".join([r["from"], r["to"], r["backup"] or ""]) if "skipped" not in r else f"skipped\t{r['skipped']}\t")
        sys.exit(0)
    sys.exit("runtime_ports.py folder-moved <old> <new>")
