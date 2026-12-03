"""The session-host port (docs/design/session-hosts.md): what the platform may ask of an app that runs the agents'
terminals and shows them (panes, a sidebar, its own notices), beside runtime_ports, which is the coding agent's.

A host is a route to a session the platform already recorded through its runtime's hooks, never a source of sessions
or ids: what it says about a pane (what runs there, its state, a session id) is a claim, named claimed_* here, that can
pick candidates and never authorise anything.

Adapters: bin/session_host_<name>.py, the only place a host's commands, JSON fields, state words and error codes
appear (tests/test_session_host_boundary.py). A module there is an adapter when its NAME is that <name> (a helper module
beside them, with no NAME, is not one), so adding a host edits no file here. One is in use when the settings'
session_hosts names it; none named is a state ("no session host"), said by doctor, never an error.

Each adapter has:
  NAME                        its name in session_hosts: the module's suffix, lowercase ASCII (NAME_RE)
  available() -> str | None   None when it can be reached now; else why not, in fixed words (not installed, no server)
  version() -> str            the installed version (raises HostUnknown when it can't be told)
  and the functions of the capabilities it has (CAPABILITIES; every one is optional): a capability is inferred from
  the functions it implements, as a runtime's ports are, and one only partly implemented is a bug (MissingFunctions).
  HostUnknown's text is the adapter's own fixed words (it is shown to the owner): never a pane's text or the host's output.
  TEST_ONLY = True marks an adapter for tests (the fake): never offered, and refused in use unless a test allows it.

Every call to a host goes through call(): bounded (CALL_TIMEOUT_S, or less of the caller's deadline), caught per host,
an adapter's error said by its kind (rule 7: a host that fails or can't be reached means "no host route" for that call,
never an exception into the caller). A version is used only once its checks passed (bin/conformance.py host <name>, the
adapter's bin/conformance_session_host_<name>.py) with at least one check run to a pass: reads_off() says why not
otherwise, and every capability is off meanwhile. reads_off is kept for READS_OFF_TTL_S, so one tick asks a host once.
"""
from __future__ import annotations

import importlib
import json
import pathlib
import re
import sys
import threading
import time
from typing import NamedTuple

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import i18n  # noqa: E402
from runtime_ports import MissingFunctions, SESSION_STATUSES, Unsupported, checkable_version  # noqa: E402,F401

_ = i18n.domain(__file__)

PREFIX = "session_host_"
NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")
CALL_TIMEOUT_S = 5     # what one host call may take; the existing session lookups take 5 to 10 s
READS_OFF_TTL_S = 60   # how long one answer of reads_off holds (a status page tick asks it once per host)
ALLOW_TEST_ONLY = False   # tests set it to use the fake

# capability -> the functions it is made of
#   panes     panes(machine=None) -> [HostPane]; raises HostUnknown when the look fails (never [] for "couldn't look")
#   wake      can_wake(pane_id) -> bool, wake(pane_id, text) -> bool (not built: step 5 of the design is dropped)
#   watch     events(since) -> iterator of HostEvent, bounded by the adapter
#   annotate  annotate(pane_ids, key, value): display only, a short value (a count) by the place in the host's sidebar
#             that holds these panes (one project's), under the name key; value None takes it away. It must not outlive
#             the platform: the adapter gives it a lifetime of ANNOTATE_TTL_S where the host has one
#   notify    notify(title, body) -> str | None: the host's own notice; None when shown, else why not in fixed words
#             (the owner turned the host's notices off, say)
#   An adapter may also have notes() -> [str]: what the owner can do in the host's own settings for these to show
#             (fixed words), which doctor shows
#   report    report(target, text): display-only text on a pane, through the host's metadata route
#   join      pane_shell(pane_id) -> int | None: the pid of the shell the host started for the pane, whose terminal the
#             platform then reads from the operating system (join(), below); None when the pane has none now.
#             server_process(args) -> bool: whether a process's command line is the host's own server, the only parent
#             a pane's shell may have (so a shell pid the host names is one of its own panes', not any terminal's)
CAPABILITIES = {
    "panes": ("panes",),
    "wake": ("can_wake", "wake"),
    "watch": ("events",),
    "annotate": ("annotate",),
    "notify": ("notify",),
    "report": ("report",),
    "join": ("pane_shell", "server_process"),
}
REQUIRED = ("available", "version")


class HostUnknown(Exception):
    """The host couldn't be read (it says nothing about any pane): "unlisted", never an empty list. Its text is fixed
    words of the adapter's."""


class BrokenAdapter(Exception):
    """An adapter's module fails to load (a syntax error, a missing import, an error at import): a bug, said by kind."""


class HostPane(NamedTuple):
    pane_id: str                     # the host's id for the pane now (it may change when the pane moves: never kept)
    machine: str | None = None       # None: this computer; else the host's name for another one (display only, rule 6)
    cwd: str | None = None           # the folder the operating system says the pane's foreground process is in
    pid_hint: int | None = None      # a process the host names for the pane (its shell): only a place to start looking
    claimed_kind: str | None = None  # what the host says runs there (an agent's name), or None for a shell
    claimed_state: str = "unknown"   # the host's state for it, mapped to SESSION_STATUSES by the adapter
    claimed_session: str | None = None   # a session id something in the pane reported to the host: a claim only


class HostEvent(NamedTuple):
    kind: str             # "pane" (created, exited, changed state) or "worktree" (made or removed)
    pane_id: str | None = None
    path: str | None = None


# ---------- finding adapters ----------

def module(name: str):
    """The adapter's module: KeyError when there is none by that name, BrokenAdapter when it fails to load."""
    if not isinstance(name, str) or not NAME_RE.match(name) or name == "ports":
        raise KeyError(_("no session host adapter: {name}", name=name))
    mod_name = PREFIX + name
    try:
        mod = importlib.import_module(mod_name)
    except ModuleNotFoundError as e:
        if e.name == mod_name:
            raise KeyError(_("no session host adapter: {name}", name=name)) from None
        raise BrokenAdapter(_("session host {name} fails to load: {error}", name=name, error=type(e).__name__)) from None
    except Exception as e:
        raise BrokenAdapter(_("session host {name} fails to load: {error}", name=name, error=type(e).__name__)) from None
    if getattr(mod, "NAME", None) != name:   # a helper module beside the adapters is not one
        raise KeyError(_("no session host adapter: {name}", name=name))
    return mod


def adapters(listed_only: bool = True) -> list[str]:
    """The adapters this checkout has, by name (TEST_ONLY ones only when listed_only is False). One that fails to load
    is left out (doctor says so when it is named in session_hosts)."""
    out = []
    for f in sorted(pathlib.Path(__file__).resolve().parent.glob(PREFIX + "*.py")):
        name = f.stem[len(PREFIX):]
        try:
            mod = module(name)
        except (KeyError, BrokenAdapter):
            continue
        if listed_only and getattr(mod, "TEST_ONLY", False):
            continue
        out.append(name)
    return out


def configured() -> list[str]:
    """The hosts the settings' session_hosts names, in order, each once."""
    try:
        import hubconf
        got = hubconf.get("session_hosts") or []
    except Exception:
        return []
    return list(dict.fromkeys(n for n in got if isinstance(n, str))) if isinstance(got, list) else []


def capabilities(name: str) -> set[str]:
    mod = module(name)
    return {c for c, fns in CAPABILITIES.items() if all(callable(getattr(mod, fn, None)) for fn in fns)}


def load(name: str, capabilities_needed=()):
    """The adapter, checked: its required functions and every capability it has in full (MissingFunctions otherwise, a
    bug); a capability asked for that it lacks is Unsupported, with the reason in words. KeyError, BrokenAdapter: as
    module()."""
    mod = module(name)
    missing = [fn for fn in REQUIRED if not callable(getattr(mod, fn, None))]
    for cap, fns in CAPABILITIES.items():
        have = [fn for fn in fns if callable(getattr(mod, fn, None))]
        if have and len(have) < len(fns):
            missing += [f"{cap}.{fn}" for fn in fns if fn not in have]
    if missing:
        raise MissingFunctions(_("session host {name} is missing: {missing}", name=name, missing=", ".join(missing)))
    lacking = [c for c in capabilities_needed if c not in capabilities(name)]
    if lacking:
        import runtime_ports
        labels = capability_labels()
        raise Unsupported(_("session host {name} has no {missing}", name=name,
                            missing=runtime_ports.or_list(labels.get(c, c) for c in lacking)))
    return mod


# ---------- what the owner reads ----------

def capability_labels() -> dict[str, str]:
    """Each reads after "has no …"."""
    return {"panes": _("way to list its panes"), "wake": _("way to type into a pane"),
            "join": _("way to tell which process a pane's terminal belongs to"),
            "watch": _("stream of pane and worktree events"), "annotate": _("display text in its sidebar"),
            "notify": _("notice of its own"), "report": _("display text on a pane")}


def features() -> tuple:
    """(feature, the capabilities it needs): doctor's table for a host. Each says "not built yet" until the step of the
    design that builds it adds its capability to BUILT."""
    return (
        (_("panes counted per project on the status page and in brunna surface"), ("panes",)),
        (_("agent panes matched to a session the platform recorded (counts on the status page and in doctor)"),
         ("panes", "join")),
        (_("each project's open letters shown in the host's sidebar"), ("annotate",)),
        (_("what needs the owner shown as the host's own notice"), ("notify",)),
        (_("a platform run's state shown on its pane"), ("report",)),
        (_("a sandboxed project's worktree made in the host noticed at once"), ("watch",)),
    )


BUILT: set[str] = {"panes", "join", "annotate", "notify"}
ANNOTATE_TTL_S = 45 * 60   # three status page ticks: a count the platform stopped writing goes away by itself
MAIL_KEY = "brunna_mail"   # the name the open-letter count is shown under   # the capabilities a platform feature uses so far (each step of the design adds its own)


def feature_table(name: str) -> list[tuple[str, str, str]]:
    """(feature, state, what's missing): state is "ok" (the host has it and the platform uses it), "unbuilt" (the host
    has it; the platform doesn't use it yet) or "off" (the host lacks it)."""
    import runtime_ports
    have, labels, out = capabilities(name), capability_labels(), []
    for feat, need in features():
        miss = [labels.get(c, c) for c in need if c not in have]
        state = "off" if miss else ("ok" if set(need) <= BUILT else "unbuilt")
        out.append((feat, state, runtime_ports.or_list(miss)))
    return out


# ---------- a version's checks (written by bin/conformance.py host <name>) ----------

def results_file(name: str, version: str) -> pathlib.Path | None:
    """<state>/session-host-conformance/<host>/<version>.json; None for a name or version that isn't one."""
    if not isinstance(name, str) or not NAME_RE.match(name) or not checkable_version(version):
        return None
    import hubconf
    return hubconf.STATE / "session-host-conformance" / name / f"{version}.json"


def result(name: str, version: str) -> dict | None:
    """The recorded result of this host's version, or None (never checked, or unreadable)."""
    f = results_file(name, version)
    try:
        doc = json.loads(f.read_text()) if f else None
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) and isinstance(doc.get("checks"), dict) else None


def result_verdict(doc: dict) -> str:
    """pass only when no check failed or erred and at least one ran to a pass (a result of not-checkable checks only
    says nothing); else fail, error or unchecked."""
    states = [c.get("state") for c in doc.get("checks", {}).values() if isinstance(c, dict)]
    for s in ("fail", "error"):
        if s in states:
            return s
    return "pass" if "pass" in states else "unchecked"


# ---------- whether a host may be used now, and calling it ----------

def _bounded(fn, timeout: float):
    """fn() within timeout seconds: (value, None), or (None, exception) (TimeoutError past it). A call still running
    past it is left to the adapter's own timeouts, on a daemon thread."""
    box = {}

    def run():
        try:
            box["v"] = fn()
        except BaseException as e:
            box["e"] = e
    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(max(0.0, timeout))
    if t.is_alive():
        return None, TimeoutError()
    return box.get("v"), box.get("e")


def _why(name: str, e: BaseException) -> str:
    if isinstance(e, TimeoutError):
        return _("{name} didn't answer in time", name=name)
    if isinstance(e, HostUnknown):
        return _("{name} can't be read: {why}", name=name, why=e)
    if isinstance(e, KeyError):
        return str(e.args[0]) if e.args else str(e)
    if isinstance(e, (MissingFunctions, BrokenAdapter, Unsupported)):
        return str(e)
    return _("{name} broke: {error}", name=name, error=type(e).__name__)   # its text may hold a pane's


_reads_off_cache: dict = {}


def _timeout(deadline: float | None, budget: float = CALL_TIMEOUT_S) -> float:
    return budget if deadline is None else min(budget, deadline - time.monotonic())


def reads_off(name: str, deadline: float | None = None) -> str | None:
    """Why this host's capabilities are off now (a test adapter, can't be reached, its installed version hasn't passed
    its checks), or None: it may be used. Never raises. Kept READS_OFF_TTL_S."""
    now = time.monotonic()
    hit = _reads_off_cache.get(name)
    if hit and now - hit[0] < READS_OFF_TTL_S:
        return hit[1]
    why = _reads_off(name, deadline)
    _reads_off_cache[name] = (time.monotonic(), why)
    return why


def forget() -> None:
    """Drop what reads_off kept (tests; a check just recorded)."""
    _reads_off_cache.clear()


def _reads_off(name: str, deadline: float | None) -> str | None:
    try:
        mod = load(name)
    except Exception as e:
        return _why(name, e)
    if getattr(mod, "TEST_ONLY", False) and not ALLOW_TEST_ONLY:
        return _("{name} is an adapter for tests, not for use", name=name)

    def look():
        why = mod.available()
        return (why, None) if why else (None, mod.version())
    got, e = _bounded(look, _timeout(deadline))
    if e is not None:
        return _why(name, e)
    why, version = got
    if why:
        return str(why)
    doc = result(name, version)
    if doc is None:
        return _("{name} {version} hasn't been checked yet (bin/conformance.py host {name})", name=name,
                 version=version if checkable_version(version) else "?")
    verdict = result_verdict(doc)
    if verdict != "pass":
        return _("{name} {version} failed its checks ({verdict}): what the platform reads from it is off",
                 name=name, version=version, verdict=verdict)
    return None


def call(name: str, capability: str, fn: str, *args, deadline: float | None = None, **kwargs):
    """One call to a host's capability, bounded and caught per host (rule 7): (result, None), or (None, why) when the
    host is off, lacks the capability, takes too long or fails. fn must be one of the capability's functions. Never
    raises. deadline: time.monotonic() the caller's budget ends at."""
    if fn not in CAPABILITIES.get(capability, ()):
        return None, _("{fn} is not part of {capability}", fn=fn, capability=capability)
    why = reads_off(name, deadline)
    if why:
        return None, why
    try:
        mod = load(name, (capability,))
    except Exception as e:
        return None, _why(name, e)
    # an adapter whose one call makes several of the host's own (one per session) declares its whole budget,
    # CALL_BUDGET_S, and keeps its commands inside it, so none is left running past it
    budget = getattr(mod, "CALL_BUDGET_S", CALL_TIMEOUT_S)
    got, e = _bounded(lambda: getattr(mod, fn)(*args, **kwargs), _timeout(deadline, budget + 1))
    return (None, _why(name, e)) if e is not None else (got, None)


def checked_state(state: str) -> str:
    """A claimed state as the platform's word: one of SESSION_STATUSES, anything else unknown."""
    return state if state in SESSION_STATUSES else "unknown"


# ---------- what is shown: counts only (rule 8) ----------

def pane_counts(deadline: float | None = None) -> list[dict]:
    """Per host in use: {host, state: "ok" | "off", why, projects: {project: {panes, agents}}, elsewhere: {panes, agents}}.
    A pane's project is the registry's workspace holding the folder the operating system gives for it (gitdirs.holder,
    rule 5: never a pointer file the folder holds); agents are the panes the host says run an agent (a claim, counted as
    one). Nothing about a pane but these counts leaves here: a sandboxed project can read what glance carries."""
    import gitdirs
    import hubconf
    out = []
    roots = {}
    try:
        names = list(hubconf.projects() or {})
    except Exception:
        names = []
    for n in names:   # one malformed entry leaves only itself out
        try:
            if ws := hubconf.workspace(n):
                roots[n] = str(ws)
        except Exception:
            continue
    for name in configured():
        got, why = call(name, "panes", "panes", deadline=deadline)
        if why is not None or not isinstance(got, list):
            out.append({"host": name, "state": "off", "why": why or _("{name} broke: {error}", name=name, error="?"),
                        "projects": {}, "elsewhere": {"panes": 0, "agents": 0}})
            continue
        got = [p for p in got if isinstance(p, HostPane)]
        joined, join_why = _joins(name, got, deadline)
        projects, elsewhere = {}, _slot(joined is not None)
        for p in got:
            try:
                proj = gitdirs.holder(p.cwd, roots) if p.cwd else None
            except Exception:
                proj = None
            slot = projects.setdefault(proj, _slot(joined is not None)) if proj else elsewhere
            slot["panes"] += 1
            slot["agents"] += 1 if p.claimed_kind or p.claimed_session else 0
            if joined is not None and (state := joined.get(p.pane_id, "none")) != "none":
                slot[state] += 1
        row = {"host": name, "state": "ok", "why": None, "projects": dict(sorted(projects.items())), "elsewhere": elsewhere}
        if join_why:
            row["join_why"] = join_why
        out.append(row)
    return out


def _slot(with_join: bool) -> dict:
    return {"panes": 0, "agents": 0, **({s: 0 for s in JOIN_STATES if s != "none"} if with_join else {})}


def _joins(name: str, panes: list, deadline: float | None) -> tuple[dict | None, str | None]:
    """{pane_id: join state} for this host's panes, or (None, why) when it can't be told: the host has no join (no why),
    or the platform's own session records can't be read now."""
    import runtime_ports
    try:
        if "join" not in capabilities(name):
            return None, None
    except Exception as e:
        return None, _why(name, e)
    try:
        sessions = runtime_ports.open_sessions()
    except Exception:   # SessionsUnknown, or the records' own error: not the host's
        return None, _("the platform's session records can't be read now")
    try:
        got = join(name, panes, sessions, deadline)
    except OutOfTime:
        return None, _("matching panes to sessions didn't finish in time")
    except Exception as e:   # the join's own bug: said by kind, never into doctor or the page
        return None, _("matching panes to sessions broke: {error}", error=type(e).__name__)
    return {p.pane_id: state for p, state, _sid in got}, None


# ---------- the join: a pane to a session the platform recorded (design, "The join"; step 3) ----------
# Either route only names candidates: the session a host says a pane runs (claimed_session, a claim anything in the pane
# can make), or the recorded sessions whose process sits on the pane's terminal. Each candidate is then checked from the
# operating system's process table, from the session's own recorded process (its start time already checked by
# runtime_ports.open_sessions): its controlling terminal is the one the pane's shell holds, it is in that terminal's
# foreground process group, and it is not stopped. Only a pane with exactly one session that passes is joined. Nothing
# acts on a join yet: it is shown as counts (rule 8).

JOIN_STATES = ("joined", "ambiguous", "unverified", "none")
NO_TTY = ("??", "?", "-", "")   # macOS, Linux, and an empty column: no controlling terminal


class OutOfTime(Exception):
    """The caller's deadline passed before every agent pane was asked: no partial counts."""


class Proc(NamedTuple):
    tty: str       # the controlling terminal's name (NO_TTY: none)
    pgid: int
    tpgid: int     # the foreground process group of that terminal
    stopped: bool  # stopped by a signal (T) or a debugger (t)
    ppid: int = 0


def processes(pids) -> dict:
    """{pid: Proc} from the operating system for these pids (one ps); a pid that isn't running is left out. Raises
    OSError when ps can't be run."""
    import subprocess
    pids = sorted({int(p) for p in pids if isinstance(p, int) and not isinstance(p, bool) and p > 0})
    if not pids:
        return {}
    r = subprocess.run(["ps", "-o", "pid=,tty=,pgid=,tpgid=,stat=,ppid=", "-p", ",".join(map(str, pids))],
                       capture_output=True, text=True, timeout=CALL_TIMEOUT_S, stdin=subprocess.DEVNULL)
    out = {}
    for line in r.stdout.splitlines():
        f = line.split()
        if len(f) != 6 or not all(x.lstrip("-").isdigit() for x in (f[0], f[2], f[3], f[5])):
            continue
        out[int(f[0])] = Proc(f[1], int(f[2]), int(f[3]), "T" in f[4] or "t" in f[4], int(f[5]))
    return out


def commands(pids) -> dict:
    """{pid: its command line} from the operating system (one ps); a pid not running is left out."""
    import subprocess
    pids = sorted({int(p) for p in pids if isinstance(p, int) and not isinstance(p, bool) and p > 0})
    if not pids:
        return {}
    r = subprocess.run(["ps", "-o", "pid=,args=", "-p", ",".join(map(str, pids))], capture_output=True, text=True,
                       timeout=CALL_TIMEOUT_S, stdin=subprocess.DEVNULL)
    out = {}
    for line in r.stdout.splitlines():
        pid, _sp, args = line.strip().partition(" ")
        if pid.isdigit():
            out[int(pid)] = args.strip()
    return out


def _on_terminal(p: Proc | None, tty: str) -> bool:
    return p is not None and p.tty == tty and tty not in NO_TTY and p.pgid == p.tpgid and not p.stopped


def join(name: str, panes: list, sessions: dict, deadline: float | None = None) -> list[tuple]:
    """[(pane, state, session)] for each pane: state one of JOIN_STATES, session the one joined (else None). panes: this
    host's local HostPanes; sessions: runtime_ports.open_sessions() ({platform id: record}). A pane with no agent claimed
    and no candidate is "none"; one with candidates none of which passes is "unverified"; more than one, "ambiguous". A
    pane's shell counts only when its parent is the host's own server (server_process), and a session or a terminal two
    panes share makes both ambiguous. Raises OutOfTime when the deadline passes before every agent pane was asked."""
    import runtime_ports
    shells = {}
    for p in panes:
        if p.machine is None and (p.claimed_kind or p.claimed_session):
            if deadline is not None and time.monotonic() >= deadline:
                raise OutOfTime()
            got, _why_not = call(name, "join", "pane_shell", p.pane_id, deadline=deadline)
            shells[p.pane_id] = got if isinstance(got, int) and not isinstance(got, bool) else None
    sessions = {s: r for s, r in sessions.items() if isinstance(r, dict) and isinstance(r.get("pid"), int)}
    pids = {r["pid"] for r in sessions.values()} | {s for s in shells.values() if s}
    try:
        procs = processes(pids)
        starts = runtime_ports.process_starts([r["pid"] for r in sessions.values()], strict=True)
        parents = commands({procs[s].ppid for s in shells.values() if s and s in procs})
        mod = load(name, ("join",))
        servers = {pid for pid, args in parents.items() if mod.server_process(args)}
    except Exception:
        procs = None
    if procs is not None:
        # a session whose pid now runs another process (reused since its record was read) is no candidate
        sessions = {s: r for s, r in sessions.items() if starts.get(r["pid"]) == r.get("start")}
    out = []
    for p in panes:
        if p.pane_id not in shells:
            out.append((p, "none", None, None))
            continue
        shell = shells[p.pane_id]
        sp = procs.get(shell) if procs is not None and shell else None
        tty = sp.tty if sp is not None and sp.ppid in servers and sp.tty not in NO_TTY else None
        cands = set()
        if p.claimed_session:
            for rt in runtime_ports.RUNTIMES:
                sid = runtime_ports.qualify(rt, p.claimed_session)
                if sid in sessions:
                    cands.add(sid)
        if tty and procs is not None:
            cands |= {s for s, r in sessions.items() if procs.get(r["pid"]) and procs[r["pid"]].tty == tty}
        ok = [s for s in sorted(cands) if tty and procs is not None and _on_terminal(procs.get(sessions[s]["pid"]), tty)]
        state = "joined" if len(ok) == 1 else "ambiguous" if len(ok) > 1 else "unverified"
        out.append((p, state, ok[0] if len(ok) == 1 else None, tty))
    # one session or one terminal for two panes: neither can be told from the other
    seen_sid, seen_tty = {}, {}
    for _p, state, sid, tty in out:
        if state == "joined":
            seen_sid[sid] = seen_sid.get(sid, 0) + 1
            seen_tty[tty] = seen_tty.get(tty, 0) + 1
    return [(p, "ambiguous", None) if state == "joined" and (seen_sid[sid] > 1 or seen_tty[tty] > 1) else (p, state, sid)
            for p, state, sid, tty in out]


# ---------- what is shown inside the host (step 4): counts and fixed words only (rule 8) ----------

def _seen_file():
    import hubconf
    return hubconf.STATE / "session-hosts" / "notified.json"


def display(letters: dict, needs_ids: list, deadline: float | None = None) -> list[str]:
    """For each host in use: each project's open-letter count by its place in the host's sidebar (annotate), and the
    host's own notice when items needing the owner appeared since the last time (notify; counts only, never an item's
    text). The first time for a host only remembers what is there. Best effort (rule 8): what went wrong comes back as
    lines for a log, never raised. letters: {project: open letters}; needs_ids: the ids of what needs the owner now."""
    import json
    import gitdirs
    import hubconf
    problems = []
    try:
        seen = json.loads(_seen_file().read_text())
        seen = seen if isinstance(seen, dict) else {}
    except (OSError, ValueError):
        seen = {}
    changed = False
    roots = {}
    try:
        names = list(hubconf.projects() or {})
    except Exception:
        names = []
    for n in names:
        try:
            if ws := hubconf.workspace(n):
                roots[n] = str(ws)
        except Exception:
            continue
    for name in configured():
        try:
            have = capabilities(name)
        except Exception as e:
            problems.append(_why(name, e))
            continue
        if "annotate" in have and "panes" in have:
            got, why = call(name, "panes", "panes", deadline=deadline)
            if why:
                problems.append(why)
            else:
                by_project = {}
                for p in got or []:
                    if isinstance(p, HostPane) and p.machine is None and p.cwd:
                        try:
                            proj = gitdirs.holder(p.cwd, roots)
                        except Exception:
                            proj = None
                        if proj:
                            by_project.setdefault(proj, []).append(p.pane_id)
                for proj, ids in sorted(by_project.items()):
                    n = letters.get(proj) or 0
                    _r, why = call(name, "annotate", "annotate", ids, MAIL_KEY, str(n) if n else None, deadline=deadline)
                    if why:
                        problems.append(why)
        if "notify" in have:
            now_ids = sorted({str(i) for i in needs_ids})
            before = seen.get(name)
            new = [i for i in now_ids if before is not None and i not in set(before)]
            if new:
                why_not, why = call(name, "notify", "notify", "brunna",
                                    _("{n} new {n:thing needs|things need} you", n=len(new)), deadline=deadline)
                if why or why_not:
                    problems.append(why or str(why_not))
            if before != now_ids:
                seen[name], changed = now_ids, True
    if changed:
        try:
            f = _seen_file()
            f.parent.mkdir(parents=True, exist_ok=True)
            tmp = f.with_name(f".{f.name}.tmp")
            tmp.write_text(json.dumps(seen))
            tmp.replace(f)
        except OSError as e:
            problems.append(type(e).__name__)
    return problems


def notes(name: str) -> list[str]:
    """What the owner can set in the host itself for what the platform shows there to appear (the adapter's notes())."""
    try:
        fn = getattr(module(name), "notes", None)
        got = fn() if callable(fn) else []
    except Exception:
        return []
    return [str(x) for x in got if isinstance(x, str)] if isinstance(got, list) else []
