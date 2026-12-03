"""The session-host port (docs/design/session-hosts.md): what the platform may ask of an app that runs the agents'
terminals and shows them (panes, a sidebar, its own notices), beside runtime_ports, which is the coding agent's.

A host is a route to a session the platform already recorded through its runtime's hooks, never a source of sessions
or ids: what it says about a pane (what runs there, its state, a session id) is a claim, named claimed_* here, that can
pick candidates and never authorise anything.

Adapters: bin/session_host_<name>.py, the only place a host's commands, JSON fields, state words and error codes
appear (tests/test_session_host_boundary.py). An adapter is found by its module name, so adding a host edits no file
here. One is in use when {settings} session_hosts names it; none named is a state ("no session host"), said by doctor,
never an error.

Each adapter has:
  NAME                        its name in session_hosts (the module's suffix)
  available() -> str | None   None when it can be reached now; else why not (not installed, no server running)
  version() -> str            the installed version (raises HostUnknown when it can't be told)
  and the functions of the capabilities it has (CAPABILITIES; every one is optional): a capability is inferred from
  the functions it implements, as a runtime's ports are, and one only partly implemented is a bug (MissingFunctions).
  TEST_ONLY = True keeps an adapter (the fake) out of what doctor offers the owner.

Every call to a host is bounded (CALL_TIMEOUT_S, the adapter's own subprocess timeouts) and goes through call(), which
catches per host: a host that fails or can't be reached means "no host route" for that call, never an exception into
the caller (rule 7). A version is used only once its checks passed (bin/conformance.py host <name>, the adapter's
bin/conformance_session_host_<name>.py): reads_off() says why not otherwise, and every capability is off meanwhile.
"""
from __future__ import annotations

import importlib
import pathlib
import sys
from typing import NamedTuple

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import i18n  # noqa: E402
from runtime_ports import MissingFunctions, SESSION_STATUSES, Unsupported  # noqa: E402,F401

_ = i18n.domain(__file__)

PREFIX = "session_host_"
CALL_TIMEOUT_S = 5   # what one host call may take; the existing session lookups take 5 to 10 s

# capability -> the functions it is made of
#   panes     panes(machine=None) -> [HostPane]; raises HostUnknown when the look fails (never [] for "couldn't look")
#   wake      can_wake(pane_id) -> bool, wake(pane_id, text) -> bool (not built: step 5 of the design is dropped)
#   watch     events(since) -> iterator of HostEvent, bounded by the adapter
#   annotate  annotate(target, key, text): display only, on a project's place in the host's sidebar
#   notify    notify(title, body): the host's own notice
#   report    report(target, text): display-only text on a pane, through the host's metadata route
CAPABILITIES = {
    "panes": ("panes",),
    "wake": ("can_wake", "wake"),
    "watch": ("events",),
    "annotate": ("annotate",),
    "notify": ("notify",),
    "report": ("report",),
}
REQUIRED = ("available", "version")


class HostUnknown(Exception):
    """The host couldn't be read (it says nothing about any pane): "unlisted", never an empty list."""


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

def _module_name(name: str) -> str | None:
    return PREFIX + name if isinstance(name, str) and name.isidentifier() and not name.startswith("_") else None


def module(name: str):
    """The adapter's module; KeyError when there is none by that name."""
    mod_name = _module_name(name)
    if mod_name is None or mod_name in ("session_host_ports",):
        raise KeyError(_("no session host adapter: {name}", name=name))
    try:
        return importlib.import_module(mod_name)
    except ModuleNotFoundError as e:
        if e.name == mod_name:
            raise KeyError(_("no session host adapter: {name}", name=name)) from None
        raise


def adapters(listed_only: bool = True) -> list[str]:
    """The adapters this checkout has, by name (the fake only when listed_only is False)."""
    out = []
    for f in sorted(pathlib.Path(__file__).resolve().parent.glob(PREFIX + "*.py")):
        name = f.stem[len(PREFIX):]
        if name == "ports" or not name.isidentifier():
            continue
        if listed_only and getattr(module(name), "TEST_ONLY", False):
            continue
        out.append(name)
    return out


def configured() -> list[str]:
    """The hosts {settings} session_hosts names, in order, each once."""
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
    bug); a capability asked for that it lacks is Unsupported, with the reason in words."""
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
            "watch": _("stream of pane and worktree events"), "annotate": _("display text in its sidebar"),
            "notify": _("notice of its own"), "report": _("display text on a pane")}


def features() -> tuple:
    """(feature, the capabilities it needs): doctor's table for a host. Step 1 of the design builds none of them yet;
    each says off until the step that builds it (BUILT)."""
    return (
        (_("panes counted per project on the status page and in brunna surface"), ("panes",)),
        (_("each project's open letters shown in the host's sidebar"), ("annotate",)),
        (_("what needs the owner shown as the host's own notice"), ("notify",)),
        (_("a platform run's state shown on its pane"), ("report",)),
        (_("a sandboxed project's worktree made in the host noticed at once"), ("watch",)),
    )


BUILT: set[str] = set()   # the capabilities a platform feature uses so far (each step of the design adds its own)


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


# ---------- whether a host may be used now ----------

def reads_off(name: str) -> str | None:
    """Why this host's capabilities are off now (it can't be reached, or its installed version hasn't passed its checks),
    or None: it may be used. Never raises: an adapter that breaks here is off, with its error's kind."""
    try:
        mod = load(name)
        why = mod.available()
        if why:
            return why
        version = mod.version()
    except KeyError as e:
        return str(e.args[0]) if e.args else str(e)
    except HostUnknown as e:
        return _("{name} can't be read: {why}", name=name, why=e)
    except MissingFunctions as e:
        return str(e)
    except Exception as e:   # the adapter's own bug: said by kind (its text may hold a pane's)
        return _("{name} broke: {error}", name=name, error=type(e).__name__)
    import conformance
    doc = conformance.host_result(name, version)
    if doc is None:
        return _("{name} {version} hasn't been checked yet (bin/conformance.py host {name})", name=name, version=version)
    verdict = conformance.verdict(doc)
    if verdict != "pass":
        return _("{name} {version} failed its checks ({verdict}): what the platform reads from it is off",
                 name=name, version=version, verdict=verdict)
    return None


def call(name: str, capability: str, fn: str, *args, **kwargs):
    """One call to a host, caught per host (rule 7): (result, None), or (None, why) when the host is off, lacks the
    capability or fails. Never raises."""
    why = reads_off(name)
    if why:
        return None, why
    try:
        mod = load(name, (capability,))
        return getattr(mod, fn)(*args, **kwargs), None
    except Unsupported as e:
        return None, str(e)
    except HostUnknown as e:
        return None, _("{name} can't be read: {why}", name=name, why=e)
    except Exception as e:
        return None, _("{name} broke: {error}", name=name, error=type(e).__name__)


def checked_state(state: str) -> str:
    """A claimed state as the platform's word: one of SESSION_STATUSES, anything else unknown."""
    return state if state in SESSION_STATUSES else "unknown"
