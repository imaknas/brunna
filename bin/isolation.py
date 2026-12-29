"""Running a sandboxed project's own services and command jobs isolated, whatever the OS: the neutral front that
bin/sandboxed-run, render-services and the scheduler's job list use. It picks the adapter for this machine; each
adapter turns the neutral policy (policy.py) into its OS's mechanism:
  macOS   seatbelt.py   Seatbelt profile (seatbelt.service_profile), sandbox-exec
  Linux   landlock.py   Landlock rules + a seccomp filter on the sandboxed-run process before it execs, after it has
                        entered a user and mount namespace of its own where what its sessions load settings and hooks
                        from is bound read-only (landlock_mounts.py)
Elsewhere, or when the adapter can't work on this machine (no sandbox-exec, a kernel without Landlock ABI 4), there is
no fallback: can_sandbox() says why, render-services doesn't render the service, sandboxed-run exits 78 (fail closed;
never unsandboxed). What each adapter enforces and can't: docs/design/capabilities.md.

The backend interface (what a module needs to be an adapter here):
  can_sandbox() → None | why not              whether it can work on this machine
  guarantees() → set[str]                     which of GUARANTEES it enforces on this machine
  exec_service(pol, dirs, port, argv, entry)  replace this process with argv under the policy (raises OSError when it
                                              can't; nothing was run). entry (Entry, a service's own environment and
                                              log; None = none) is applied inside: no process outside the sandbox has
                                              it, and no path of it is looked at or opened outside
  confined_now(marked) → bool                 optional: whether this process runs inside this adapter's kind of
                                              sandbox (marked: started through sandboxed-run); missing or unsure = no
  guarantee_problem(g) → None | why           optional: why a guarantee it can give isn't given on this machine, and
                                              what to do (unmet says it)
An adapter that doesn't guarantee every one of REQUIRED, or names a guarantee not in GUARANTEES, is refused like one
that can't work here. tests/test_sandboxed_services.py runs the same probe through every adapter on its own OS and
checks each guarantee it declares (Conformance): a new backend is added by passing that, not by review alone.

  sandboxed(doc) → bool                       whether this project's services and command jobs go through it
  wrap(project, cwd, argv, port) → argv       the command through bin/sandboxed-run, the platform's Python isolated (-I)
  wrap_service(project, cwd, svc, words) → argv
                                              a declared service through it: its entry is read by sandboxed-run
  wrapped_project(argv) → name | None         the project a command runs this hub's sandboxed-run for
  normal_service(svc), service_digest(svc), service_problem(svc)
                                              one service entry in its normal form, what of it the unit stands for, and
                                              why it can't be used (render-services and sandboxed-run read it alike)
  as_project(project, cwd, argv) → argv       argv as the project: wrapped when it is sandboxed, as is otherwise (the
                                              platform's git in project repos goes only through this: project_git.py,
                                              with a timeout and an output cap)
  confined_now(marked) → bool                 whether this process runs in a sandbox that holds: the adapter's check
                                              and the platform's state and secrets unreadable (reads_blocked)
  run_as_project(project, doc, argv, guard)   for a platform command that runs a sandboxed project's own commands
                                              (brunna test): None when it may go on here (confined, or the project
                                              isn't sandboxed), else (argv, env) to run instead, or SandboxRefused
  adapter() → (name, module) | None           this machine's adapter
  can_sandbox() → None | why not              the adapter's own reason, or a missing/unknown guarantee
  guarantees() → list[str]                    what this machine's adapter guarantees (empty when it can't sandbox)
  exec_service(pol, dirs, port, argv, entry)  through the adapter, after can_sandbox() and unmet(pol) (a policy asking
                                              for a guarantee the adapter lacks, NEEDS: refused, never run without it)

The capability runner's jobs (bin/cap-runner.py; docs/design/capabilities.md, "12-04: the runner on Linux"):
  capability(cap, project) → definition       capabilities/<name>.yaml, the neutral one (fields below CAP_FIELDS)
  cap_refusal(cap, pol) → None | why          can't sandbox here, the adapter can't give it, or unmet(pol)
  cap_render(pol, cap, project) → (suffix, text)
                                              what the adapter applies to one job; the runner writes it in its state.
                                              An adapter that runs jobs has cap_render(pol, cap, spec), cap_argv(path,
                                              argv) and job_tmpdir()
  cap_argv(path, argv) → argv                 sandbox-exec -f <profile> …, bin/landlock-exec <plan> -- …
  job_tmpdir() → str                          the temp folder a job is given: one its adapter lets it write
"""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import re
import shlex
import sys
import unicodedata
from typing import NamedTuple

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import hubconf  # noqa: E402

ADAPTERS = {"darwin": "seatbelt", "linux": "landlock"}

# every guarantee an adapter may declare; the names are the rows of capabilities.md's "What each OS enforces" table
GUARANTEES = {
    "own-writes-only": "writes only to its own folders, tool caches and the temp area (not the bus)",
    "service-egress-proxied": "an installed service reaches only its granted hosts, through the platform's proxy",
    "isolated-reads": "other projects, platform state and credentials can't be read",
    "declared-port-only": "only the port the service declares can be bound",
    "localhost-inbound-only": "connections are accepted only through localhost",
    "keychain-blocked": "the Keychain and launchd can't be reached",
    "unix-sockets-blocked": "unix-domain sockets can't be created (no D-Bus, no systemd user manager)",
    "signals-blocked": "the owner's other processes can't be signalled",
    "runtime-files-locked": "what its sessions load settings, hooks and tools from can't be written (policy protect)",
    "runtime-folders-locked": "each runtime's own folder in the project (policy protect_roots: whole, checkouts included, "
                              "for its services and scheduled jobs; its checkouts' folder writable for its capability "
                              "runs and the platform's work as it, with each checkout holding a protected name pinned "
                              "and bound the same) and every protected name (policy protect) there when it starts, the "
                              "protected folders made first, can't be written. Not covered: a protected file made later "
                              "where nothing was, deeper in the project, or replaced from outside while it runs (a "
                              "running service is restarted at render-services' next pass, up to 15 minutes; a job or "
                              "run keeps it until it ends): runtime-files-locked's. On Linux no user namespace can be "
                              "made inside, so tools that sandbox themselves with one (Chromium, puppeteer, Electron, "
                              "podman, bubblewrap) run there only with their own sandbox off",
    "git-dirs-fenced": "for a project whose git goes through the platform (policy git_fence), no git dir can be written "
                       "or made anywhere: no .git, no HEAD that isn't a folder (docs/design/git-broker.md)",
    "no-mounts": "nothing can be mounted, attached as a disk or unmounted: no file system it built or reached appears "
                 "over a folder, where its write rules don't reach (docs/design/capabilities.md, \"11-15: no mounts\")",
}
# what a policy asks for that only some adapters can give: a policy carrying it is refused where the adapter lacks it
# (protect, protect_roots: on Linux the read-only binds, refused where a user namespace can't be made; capabilities.md,
# "12-04: the protected files on Linux")
NEEDS = {"git_fence": "git-dirs-fenced", "protect_roots": "runtime-folders-locked", "protect": "runtime-folders-locked"}
# what a sandboxed service or job must never get past, whatever the backend
# (no-mounts: a mount puts files over a folder past own-writes-only, so that guarantee means nothing without it)
REQUIRED = ("own-writes-only", "isolated-reads", "declared-port-only", "no-mounts")


def in_system_tmp(path) -> bool:
    """Whether this is in a temp area some sandbox writes (any adapter's, whichever this machine has): the same uid, so every sandboxed
    project's own processes can write it."""
    import landlock
    import seatbelt
    real = pathlib.Path(os.path.realpath(path))
    return any(real.is_relative_to(os.path.realpath(t)) for t in [*seatbelt.TMP, *landlock.TMP])


def adapter():
    name = next((m for p, m in ADAPTERS.items() if sys.platform.startswith(p)), None)
    if not name:
        return None
    import importlib
    return name, importlib.import_module(name)


def can_sandbox() -> str | None:
    a = adapter()
    if not a:
        return f"there is no sandbox adapter for this system ({sys.platform})"
    if (why := a[1].can_sandbox()):
        return why
    has = set(a[1].guarantees())
    if (unknown := sorted(has - GUARANTEES.keys())):
        return f"the {a[0]} adapter declares unknown guarantees: {', '.join(unknown)}"
    if (missing := [g for g in REQUIRED if g not in has]):
        return f"the {a[0]} adapter doesn't guarantee {', '.join(missing)}"
    return None


def guarantees() -> list[str]:
    """What this machine's adapter guarantees, in GUARANTEES order; empty when it can't sandbox here."""
    if can_sandbox():
        return []
    has = set(adapter()[1].guarantees())
    return [g for g in GUARANTEES if g in has]


def sandboxed(doc: dict) -> bool:
    """The project's own services and command jobs run isolated (bin/sandboxed-run). hub.json's
    service_sandbox_exempt holds projects back temporarily (owner's decision, until they're fixed). A project published
    with a switch record (the doc's switch field, registry.switch_overlay) is sandboxed whatever the exemption says
    (docs/design/git-broker.md, "Switch state"): decided from the doc, never by reading the record here, so a sandboxed
    reader's denied read is never taken for a record."""
    if isinstance(doc.get("switch"), dict):
        return True
    enf = doc.get("enforce")
    return isinstance(enf, dict) and enf.get("sandbox") is True \
        and doc.get("name") not in (hubconf.get("service_sandbox_exempt", []) or [])


def _run(options: list[str], argv: list[str]) -> list[str]:
    """The platform's Python, isolated (-I: no PYTHON* variable, user site or current folder; -B: no bytecode written),
    running sandboxed-run. Whatever the caller's environment, only the platform's code runs before the sandbox."""
    py, script = hubconf.launch(hubconf.ROOT / "bin" / "sandboxed-run")
    return [py, "-I", "-B", script, *options, "--", *argv]


def wrap(project: str, cwd, argv: list[str], port: int | None = None, job: bool = False) -> list[str]:
    """argv → the same command through bin/sandboxed-run. job: one of the project's own scheduled jobs (its checkouts'
    folder read-only, as for its services; the platform's own work as the project may make and remove checkouts)."""
    return _run(["--project", project, "--cwd", str(cwd), *(["--port", str(int(port))] if port else []),
                 *(["--job"] if job else [])], argv)


def wrap_service(project: str, cwd, svc: dict, words: list[str]) -> list[str]:
    """A sandboxed project's declared service: words as the entry has them, and what sandboxed-run needs to read the
    rest of the entry itself (its name, and the digest of what the unit stands for). Raises ValueError where the
    entry can't be used."""
    svc = normal_service(svc)
    if (why := service_problem(svc)):
        raise ValueError(why)
    port = (svc.get("expose") or {}).get("local_port")
    return _run(["--project", project, "--service", svc["name"], "--cwd", str(cwd),
                 *(["--port", str(int(port))] if port else []), "--digest", service_digest(svc)], words)


def keep_fds(argv: list[str], fds) -> list[str]:
    """argv (one wrap made) told to hand these descriptors on to the command: every other one above 2 is closed before
    the exec (a descriptor the platform passes on purpose, as brunna test's relay pipes, is named; any other inherited
    one could reach what the rules don't)."""
    if "--" not in argv:   # not one wrap made: nothing closes them
        return list(argv)
    i = argv.index("--")
    return [*argv[:i], *(x for fd in fds for x in ("--keep-fd", str(int(fd)))), *argv[i:]]


def wrapped_project(argv: list[str]) -> str | None:
    """The project argv runs this hub's sandboxed-run for, when argv is one this platform writes: its options exactly as
    wrap_service has them now, or as a service's unit had them before (no -I -B, no service). None for anything else,
    whatever it runs."""
    isolated = argv[1:3] == ["-I", "-B"]
    rest = argv[3:] if isolated else argv[1:]
    ours = {str(root / "bin" / "sandboxed-run") for root in (hubconf.ROOT, hubconf.MAIN)}
    if not rest or rest[0] not in ours or not os.path.isabs(argv[0]) or not os.path.basename(argv[0]).startswith("python"):
        return None
    rest, got = rest[1:], {}
    for flag in ("--project", "--service", "--cwd", "--port", "--digest"):
        if rest[:1] == [flag] and len(rest) > 1:
            got[flag], rest = rest[1], rest[2:]
    shape = {"--project", "--cwd", *(("--service", "--digest") if isolated else ())}
    return got["--project"] if rest[:1] == ["--"] and len(rest) > 1 and set(got) - {"--port"} == shape else None


# ---------- a declared service's entry ----------

ENV_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def has_control(text: str, allow: str = "") -> bool:
    """A character no unit, command or message carries: a control character (C0, DEL, C1), a line or paragraph separator,
    a noncharacter, a surrogate; what reads a unit (XML, systemd, this platform) doesn't agree on them."""
    return any(c not in allow and (unicodedata.category(c) in ("Cc", "Zl", "Zp", "Cs")
                                   or 0xFDD0 <= ord(c) <= 0xFDEF or ord(c) & 0xFFFE == 0xFFFE) for c in text)


def _whole(v):
    """v as the whole number int() makes of it; v itself when it makes none (validation then says so)."""
    try:
        return int(v) if isinstance(v, (int, float, str)) else v
    except (ValueError, OverflowError):
        return v


def normal_service(svc: dict) -> dict:
    """A service entry in one form, whether YAML or the JSON index gave it: an environment value that is a number, a
    date, true/false or null is the text it has always been written as, a number written as text is the number, a field
    left empty isn't there. What fits no form is left as it is, for validation to refuse."""
    out = {k: v for k, v in svc.items()
           if v or k not in ("label", "interval_s", "throttle_s", "env", "cwd", "log", "expose")}
    run = out.get("run")
    if isinstance(run, str) and any(c in run for c in "\n\t"):   # a folded or block YAML scalar: the words are the same
        try:
            words = shlex.split(run)
            run = shlex.join(words) if not any(has_control(w) for w in words) else run
        except ValueError:
            pass
        out["run"] = run
    env = out.get("env")
    if isinstance(env, dict):
        out["env"] = {(k if isinstance(k, str) else str(k)): v if isinstance(v, (str, dict, list)) else str(v)
                      for k, v in env.items()}
    if isinstance(out.get("name"), int) and not isinstance(out["name"], bool):
        out["name"] = str(out["name"])
    for k in ("interval_s", "throttle_s"):
        if k in out:
            out[k] = _whole(out[k])
    if isinstance(out.get("expose"), dict):
        out["expose"] = {k: _whole(v) if k in ("local_port", "tailnet_https") else v
                         for k, v in out["expose"].items() if v is not None and v != ""}
    if "keepalive" in out and not isinstance(out["keepalive"], (dict, list)):
        out["keepalive"] = bool(out["keepalive"])
    return out


def service_digest(svc: dict) -> str:
    """What a sandboxed service's unit stands for without naming it: its command, environment and log. The unit carries
    it, so a change of any of them changes the unit; sandboxed-run compares it with the entry it reads."""
    svc = normal_service(svc)
    text = json.dumps([svc.get("run"), svc.get("env") or {}, svc.get("log")], sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def service_problem(svc: dict, allow: str = "\t\n") -> str | None:
    """Why this (normal) entry's command, environment or log can't be used. Checked where they are used, not only by the
    registry (which allows no tab or newline either): an entry accepted under older rules stays the last valid one."""
    run, env, log = svc.get("run"), svc.get("env") or {}, svc.get("log")
    if not isinstance(run, str) or not run.strip() or has_control(run, allow):
        return "run is not a command without control characters"
    if not isinstance(env, dict):
        return "env is not a mapping"
    for k, v in env.items():
        if not ENV_KEY.fullmatch(k):
            if allow:   # accepted before: left out (usable_env), not a reason to take the service down
                continue
            return f"env: {k!r} is not a variable name (letters, digits and _)"
        if not isinstance(v, str) or has_control(v, allow):
            return f"env: {k} is not text without control characters"
    if log is not None and (not isinstance(log, str) or has_control(log, allow)):
        return "log is not a path without control characters"
    return None


def usable_env(svc: dict) -> dict[str, str]:
    """A (normal) service's environment without the names no shell variable can have."""
    return {k: v for k, v in (svc.get("env") or {}).items() if ENV_KEY.fullmatch(k)}


class Entry(NamedTuple):
    """What of a service's entry is applied inside its sandbox. if_exists: (variable, path, value): value instead when
    path names something, seen from inside."""
    env: dict[str, str]
    if_exists: tuple[tuple[str, str, str], ...] = ()
    log: str | None = None


def as_project(project: str | None, cwd, argv: list[str]) -> list[str]:
    """argv with the project's authority: through bin/sandboxed-run when the project is sandboxed (which refuses, exit
    78, where this machine can't sandbox), unchanged otherwise (an unsandboxed project, an unregistered folder or the
    platform itself (None) has the user's authority already). A name the registry has and its index doesn't (a stale index) may be
    sandboxed: it goes through bin/sandboxed-run too, which refuses a project it doesn't know."""
    doc = hubconf.projects().get(project) if project else None
    if project and doc is None and project in hubconf.roster():
        return wrap(project, cwd, argv)
    return wrap(project, cwd, argv) if doc and sandboxed({**doc, "name": project}) else argv


def readable_platform_folder() -> pathlib.Path | None:
    """The platform's state folder or secrets folder when this process can open it (the first that opens), else None."""
    for p in (hubconf.STATE, hubconf.secrets_dir()):
        try:
            fd = os.open(p, os.O_RDONLY | os.O_DIRECTORY)
        except OSError:
            continue
        os.close(fd)
        return pathlib.Path(p)
    return None


def reads_blocked() -> bool:
    """The REQUIRED isolated-reads guarantee, probed from inside: the platform's state and its secrets folder can't be
    opened. True only when at least one of them exists and neither opens (one missing tells nothing)."""
    blocked = False
    for p in (hubconf.STATE, hubconf.secrets_dir()):
        try:
            fd = os.open(p, os.O_RDONLY | os.O_DIRECTORY)
        except PermissionError:
            blocked = True
            continue
        except OSError:
            continue
        os.close(fd)
        return False
    return blocked


def confinement_gap(marked: bool) -> str:
    """Why confined_now(marked) says no, for a refusal to say: the adapter can't see its sandbox, or the platform's
    state can be read from inside it. The second happens where the sandbox can't hide that folder, e.g. one inside the
    temp area every sandboxed project may write (Landlock grants that area whole: on Linux a platform state kept there is
    never hidden)."""
    a = adapter()
    fn = getattr(a[1], "confined_now", None) if a else None
    if not (fn and fn(marked)):
        return "it was started through sandboxed-run but its sandbox can't be seen from inside"
    if (p := readable_platform_folder()):
        return f"the platform's own folder {p} can be read from inside its sandbox, which can't hide it there"
    return "it was started through sandboxed-run but its sandbox can't be confirmed from inside"


def confined_now(marked: bool = False) -> bool:
    """Whether this process already runs inside a sandbox that holds a project's isolation, not merely inside some
    sandbox (a permissive profile, a desktop app's, a container): the adapter sees its own kind of sandbox, and the
    platform's state and secrets can't be read from here (reads_blocked). marked: this process was started through
    sandboxed-run (its mark is set); an adapter whose own check can't tell its sandbox from others' (Landlock) says yes
    only then."""
    a = adapter()
    fn = getattr(a[1], "confined_now", None) if a else None
    return bool(fn and fn(marked)) and reads_blocked()


# what a wrapped run keeps of its starter's environment (git's own for a hook, the platform's settings); nothing else of
# the starter's, so a token in the owner's shell never reaches a project's tier (r2 B3, review F2)
KEEP_ENV = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "HOME", "TERM", "GIT_INDEX_FILE", "GIT_DIR", "GIT_WORK_TREE",
            "GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM")


def kept_env(environ=None) -> dict[str, str]:
    import names
    environ = os.environ if environ is None else environ
    prefixes = tuple({names.env_names(x)[i][:-len(x)] for x in ("STATE", "TEST_CALLER") for i in (0, 1)})
    return {k: v for k, v in environ.items() if k in KEEP_ENV or k.startswith(prefixes)}


class SandboxRefused(Exception):
    """A sandboxed project's commands can't be run in its sandbox here; they are not run at all."""


def run_as_project(project: str, doc: dict, argv: list[str], guard: str) -> tuple[list[str], dict] | None:
    """A platform command whoever starts it (the owner's commit hook, the owner's terminal, a session) that runs a
    sandboxed project's own commands (its test tiers, its `cmd:` inputs, its lockfile installs) never runs them with the
    starter's authority (docs/design/git-config-fence.md, r2 B3). None: go on in this process (the project isn't
    sandboxed, or this process already runs in a sandbox that holds: confined_now). Otherwise (argv, env) to run
    instead: the same command through sandboxed-run, in a fixed environment (kept_env) carrying guard, the mark the
    inner run is known by. Raises SandboxRefused when this machine can't sandbox, or when a marked run still can't see
    its sandbox (never a loop, never unsandboxed). A run inside some other sandbox is wrapped too; on macOS that fails
    in sandboxed-run (a profile can't be applied inside another), which the caller reports as a refusal."""
    marked = bool(os.environ.get(guard))
    if not sandboxed({**doc, "name": project}) or confined_now(marked):
        return None
    if marked:
        raise SandboxRefused(confinement_gap(marked))
    if (why := can_sandbox()):
        raise SandboxRefused(why)
    return wrap(project, os.getcwd(), argv), {**kept_env(), guard: "1"}


def unmet(pol: dict) -> str | None:
    """Why this machine's adapter can't apply this policy whole (it asks for a guarantee the adapter doesn't give: the
    git fence on Linux, where Landlock can't deny a name inside a writable tree; the protected files on a Linux that
    can't make a user namespace), else None, with the adapter's reason and what to do where it has one. Such a policy
    is never applied without it: the command isn't run (fail closed)."""
    has = set(guarantees())
    missing = list(dict.fromkeys(g for k, g in NEEDS.items() if pol.get(k) and g not in has))
    if missing:
        a = adapter()
        name = (a or ("none",))[0]
        fn = getattr(a[1], "guarantee_problem", None) if a else None
        whys = [w for g in missing if fn and (w := fn(g))]
        return (f"its policy needs {', '.join(missing)}, which the {name} adapter can't give on this system"
                + "".join(f": {w}" for w in whys))
    return None


# ---------- what a running service's binds hold (Linux: landlock_mounts.snapshot) ----------
# A bind holds the file or folder it was made on: one replaced from outside since (renamed over, removed and made
# again, checked out by git), or a protected name made since where nothing was, is writable in a running service's
# namespace. sandboxed-run records what its binds hold when a service starts; render-services compares it every run and
# restarts a service whose record differs, is missing or is from an older LOCKS_V (one started before an upgrade).
LOCKS_V = 1


def lock_snapshot(pol: dict, prepare: bool = False) -> dict | None:
    """The adapter's snapshot of what a service's binds would hold (None: this adapter has none to compare; Seatbelt
    denies by name, so nothing goes stale). prepare: the folders the binds make, made first (as the service starts)."""
    a = adapter()
    fn = getattr(a[1], "lock_snapshot", None) if a else None
    return fn(pol, prepare) if fn else None


def lock_problems(pol: dict) -> list[str]:
    """What in the project's folder keeps its sandbox from being made (a link or another hard link at a file its
    sessions load), each by name: every service, job and run of it is refused until it is put right. Empty where the
    adapter has none to say."""
    a = adapter()
    fn = getattr(a[1], "lock_problems", None) if a else None
    return fn(pol) if fn else []


def lock_record(project: str, service: str) -> pathlib.Path:
    return hubconf.STATE / "service-locks" / project / f"{service}.json"


def record_locks(project: str, service: str, pol: dict) -> None:
    """Written by sandboxed-run as the service starts, before its binds are made (a file replaced in between differs
    from the record: a restart too many, never one too few). Raises OSError when it can't be written."""
    snap = lock_snapshot(pol, prepare=True)
    if snap is None:
        return
    path = lock_record(project, service)
    path.parent.mkdir(parents=True, exist_ok=True)
    hubconf.write_atomic(path, json.dumps({"v": LOCKS_V, "snapshot": snap}, sort_keys=True) + "\n")


def locks_stale(project: str, service: str, pol: dict) -> str | None:
    """Why a running service's binds no longer hold what its sessions load (it is restarted), or None."""
    snap = lock_snapshot(pol)
    if snap is None:
        return None
    try:
        rec = json.loads(lock_record(project, service).read_text())
    except (OSError, ValueError):
        return "it was started without a record of what its binds hold (before an upgrade, or the record is gone)"
    if not isinstance(rec, dict) or rec.get("v") != LOCKS_V:
        return "it was started by an older version of the platform"
    old = rec.get("snapshot") or {}
    moved = sorted(k for k in set(snap) | set(old) if snap.get(k) != old.get(k))
    return f"what its sessions load changed since it started: {', '.join(moved)}" if moved else None


def projects_refused() -> str | None:
    """Why no sandboxed project's services, jobs or capability runs can run on this machine at all (it can't sandbox,
    or every project's policy needs a guarantee it can't give: the protected files' binds), else None."""
    return can_sandbox() or unmet({"protect": True, "protect_roots": True})


def exec_service(pol: dict, dirs: list, port: int | None, argv: list[str], entry: Entry | None = None):
    if (why := can_sandbox() or unmet(pol)):
        raise OSError(0, why)
    adapter()[1].exec_service(pol, dirs, port, argv, entry)


# ---------- the capability runner's jobs (bin/cap-runner.py; docs/design/capabilities.md, "12-04") ----------
# A capability's neutral definition is capabilities/<name>.yaml, beside the Seatbelt fragment capabilities/<name>.sb
# (which keeps only what is Seatbelt's own). Its fields, all optional:
#   adapters: [seatbelt, landlock]   the adapters that can give it; on any other it is refused (default: [seatbelt]
#                                    when only the .sb is there, none otherwise: fail closed)
#   why_not: <text>                  said when it is refused for the adapter
#   network: false                   true: the job may connect out (default: no network at all)
#   write: [<path>]                  folders the job may write besides the project folder and the temp area
#   read: [<path>]                   folders the job may read besides what a sandboxed project's service reads
# A path is absolute or starts with ~; {project} stands for the project's name (a per-project folder). It is never
# taken from the request, never in or above the platform's state, secrets, bus, code, config or data, the workspace or
# services root, or (with the project's policy) anything its policy denies: other projects, credentials, deny_read,
# platform state.
CAP_FIELDS = {"adapters", "why_not", "network", "write", "read"}


def _off_limits(pol: dict | None) -> tuple[list[pathlib.Path], list[str]]:
    """(folders, glob patterns) no capability folder may be in or above."""
    plain = [hubconf.STATE, hubconf.secrets_dir(), hubconf.BUS_DIR, hubconf.p("workspace_root"),
             hubconf.p("services_root"), hubconf.ROOT, hubconf.config_dir(), hubconf.data_dir()]
    globs = []
    if pol is not None:
        plain += [*pol.get("other_projects", []), *pol.get("credentials", []), *pol.get("credential_files", []),
                  *(pol.get("platform_state") or [])]
        for x in pol.get("deny_read", []):
            (globs if "*" in str(x) else plain).append(x)
    folders = sorted({pathlib.Path(os.path.realpath(x)) for x in plain if x})
    return folders, [os.path.realpath(str(g).split("*")[0]) + str(g)[len(str(g).split("*")[0]):] for g in globs]


def _reaches(real: pathlib.Path, folders: list[pathlib.Path], globs: list[str]) -> bool:
    import fnmatch
    if any(real == x or x in real.parents or real in x.parents for x in folders):
        return True
    for g in globs:
        prefix = pathlib.Path(g.split("*")[0])
        if real == prefix or real in prefix.parents or any(fnmatch.fnmatch(str(q), g) for q in [real, *real.parents]):
            return True
    return False


def capability(cap: str, project: str | None = None, pol: dict | None = None) -> dict:
    """The capability's neutral definition, resolved for project: {adapters, why_not, network, write: [Path],
    read: [Path]} (write and read only with a project; pol, the project's policy, adds its denies to what the folders
    may not reach). Raises ValueError for a malformed one."""
    folder = hubconf.ROOT / "capabilities"
    neutral = folder / f"{cap}.yaml"
    spec = {}
    if neutral.is_file():
        import yaml
        try:
            spec = yaml.safe_load(neutral.read_text()) or {}
        except yaml.YAMLError as e:
            raise ValueError(f"capabilities/{cap}.yaml can't be read: {e}") from None
        if not isinstance(spec, dict) or (odd := set(spec) - CAP_FIELDS):
            raise ValueError(f"capabilities/{cap}.yaml: unknown fields {sorted(odd) if isinstance(spec, dict) else spec}")
    adapters = spec.get("adapters", ["seatbelt"] if (folder / f"{cap}.sb").is_file() else [])
    if not (isinstance(adapters, list) and all(isinstance(a, str) for a in adapters)):
        raise ValueError(f"capabilities/{cap}.yaml: adapters is not a list of names")
    if not isinstance(spec.get("network", False), bool):
        raise ValueError(f"capabilities/{cap}.yaml: network is not true or false")
    out = {"adapters": adapters, "why_not": str(spec.get("why_not") or ""), "network": spec.get("network", False),
           "write": [], "read": []}
    if project is None:
        return out
    folders, globs = _off_limits(pol)
    for key in ("write", "read"):
        items = spec.get(key) or []
        if not (isinstance(items, list) and all(isinstance(x, str) for x in items)):
            raise ValueError(f"capabilities/{cap}.yaml: {key} is not a list of paths")
        for raw in items:
            p = pathlib.Path(os.path.expanduser(raw.replace("{project}", project)))
            if not p.is_absolute() or ".." in p.parts:
                raise ValueError(f"capabilities/{cap}.yaml: {raw} is not an absolute path")
            real = pathlib.Path(os.path.realpath(p))
            if _reaches(real, folders, globs):
                raise ValueError(f"capabilities/{cap}.yaml: {raw} is in or above a folder no capability may reach")
            out[key].append(p)
    # a capability a project has by what it is names its folders in the policy (policy.runner_capability: the uv
    # root, one fixed place per OS, which a line of the definition can't say), checked as the definition's are
    for raw in (((pol or {}).get("runner_caps") or {}).get(cap) or {}).get("write") or []:
        p = pathlib.Path(raw)
        if not p.is_absolute() or _reaches(pathlib.Path(os.path.realpath(p)), folders, globs):
            raise ValueError(f"{cap}: {raw} is in or above a folder no capability may reach")
        out["write"].append(p)
    return out


def cap_refusal(cap: str, pol: dict | None = None) -> str | None:
    """Why this machine can't run a job of this capability (no sandbox here, the adapter can't give the capability, or
    the project's policy needs a guarantee the adapter lacks), else None. Never run unsandboxed instead."""
    if (why := can_sandbox()):
        return why
    name = adapter()[0]
    try:
        spec = capability(cap)
    except ValueError as e:
        return str(e)
    if name not in spec["adapters"]:
        return spec["why_not"] or f"the capability has no definition for the {name} adapter"
    return unmet(pol) if pol is not None else None


def project_writable(pol: dict) -> list[pathlib.Path]:
    """Every place the project's own processes can write (resolved): its workspace, policy.write (its runtime folder,
    allow_write, the bus where it still writes it), its sessions' extra folders, the temp areas of every adapter."""
    import landlock
    import seatbelt
    places = [pol["workspace"], *(hubconf.path(str(w)) for w in pol.get("write") or []),
              *(pol.get("session_write") or []), *seatbelt.TMP, *landlock.TMP]
    return sorted({pathlib.Path(os.path.realpath(x)) for x in places if x})


def _walk_folder(path: pathlib.Path, writable: list[pathlib.Path], make: bool) -> None:
    """Walk to path one entry at a time, never following a link that sits where the project can write (OSError, ELOOP:
    it could have put it there, and the folder's rule would grant its target); a link elsewhere (the owner's, the system's temp link on
    macOS) is followed. make: a missing folder is made there (mode 700), by its parent's descriptor."""
    import errno
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    here, fd = pathlib.Path("/"), os.open("/", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        for name in pathlib.Path(path).parts[1:]:
            try:
                nfd = os.open(name, flags, dir_fd=fd)
            except FileNotFoundError:
                if not make:
                    raise
                os.mkdir(name, 0o700, dir_fd=fd)
                nfd = os.open(name, flags, dir_fd=fd)
            except OSError as e:
                if e.errno not in (errno.ELOOP, errno.ENOTDIR) or not os.path.islink(here / name):
                    raise
                if any(here == w or w in here.parents for w in writable):
                    raise OSError(errno.ELOOP, f"{here / name} is a link where the project can write; a capability's "
                                               "folder is never reached through it") from None
                target = pathlib.Path(os.path.realpath(here / name))
                nfd = os.open(target, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
                os.close(fd)
                here, fd = target, nfd
                continue
            os.close(fd)
            here, fd = here / name, nfd
    finally:
        os.close(fd)


def cap_render(pol: dict, cap: str, project: str) -> tuple[str, str]:
    """(file suffix, text) of what the adapter applies to one job of the capability: a Seatbelt profile, a Landlock
    plan. First the workspace and the capability's writable folders are walked to (_walk_folder: no link where the
    project can write), the folders made on the way (a Landlock rule needs the folder to exist). Raises OSError when it
    can't be run here."""
    if (why := cap_refusal(cap, pol)):
        raise OSError(0, why)
    try:
        spec = capability(cap, project, pol)
    except ValueError as e:
        raise OSError(0, str(e))
    writable = project_writable(pol)
    _walk_folder(pathlib.Path(pol["workspace"]), writable, make=False)
    for w in spec["write"]:
        _walk_folder(w, writable, make=True)
    return adapter()[1].cap_render(pol, cap, spec)


def cap_argv(rendered: pathlib.Path, argv: list[str]) -> list[str]:
    """argv under what cap_render wrote (sandbox-exec -f, bin/landlock-exec)."""
    return adapter()[1].cap_argv(rendered, argv)


def test_refusal() -> str | None:
    """Why this machine can't run a branch call's tests under their own profile (docs/design/delegated-branches.md D4),
    else None: no adapter here, or one that can't render it (Linux: Landlock always writes the system temp folders, and
    its no-network mode refuses loopback too). The tests then come back "not tested" with this reason, never run
    otherwise."""
    if (why := can_sandbox()):
        return why
    name, mod = adapter()
    return None if hasattr(mod, "test_profile") else TEST_WHY_NOT.get(name, f"the {name} adapter can't render the "
                                                                             "test profile")


# why an adapter can't render the test profile yet
TEST_WHY_NOT = {"landlock": "Landlock always lets a process write the system temp folders (/tmp, /var/tmp, /dev/shm), "
                            "and Linux's no-network mode refuses loopback connections too, so a branch call's tests "
                            "can't be confined as they must be here"}


def test_render(spec: dict) -> tuple[str, str]:
    """(file suffix, text) of the test profile (policy.test_profile) as this machine's adapter applies it; the toolchain
    is checked first to be at or above no folder the profile denies. Raises OSError with the reason when it can't."""
    if (why := test_refusal()):
        raise OSError(0, why)
    folders, globs = _off_limits(None)
    folders = [*folders, *spec.get("other_projects", []), *spec.get("credentials", []), *spec.get("platform_state", [])]
    for r in spec.get("read") or []:
        real = pathlib.Path(os.path.realpath(r))
        if any(f and (real == pathlib.Path(os.path.realpath(f)) or pathlib.Path(os.path.realpath(f)).is_relative_to(real))
               for f in folders):
            raise OSError(0, f"the test profile would read {r}, at or above a folder no test may reach")
    for w in spec["write"]:
        if in_system_tmp(w):
            raise OSError(0, f"the test folder {w} is in the system's temp area, which every sandboxed project can write")
    pathlib.Path(spec["env"]["HOME"]).mkdir(mode=0o700, parents=True, exist_ok=True)   # the tests' HOME, in tmp
    return ".sb", adapter()[1].test_profile(spec)


def test_env(spec: dict) -> dict:
    """The environment the tests run with: the spec's, as this machine's adapter amends it (macOS: git past Apple's
    shim)."""
    a = adapter()
    fn = getattr(a[1], "test_env", None) if a else None
    return fn(dict(spec["env"])) if fn else dict(spec["env"])


def test_argv(rendered: pathlib.Path, argv: list[str]) -> list[str]:
    """argv under what test_render wrote."""
    return adapter()[1].cap_argv(rendered, argv)


def wall_refusal() -> str | None:
    """Why this machine can't put a wall around an agent whose tools are the platform's (policy.agent_wall), else None."""
    if (why := can_sandbox()):
        return why
    name, mod = adapter()
    return None if hasattr(mod, "agent_wall") else f"the {name} adapter can't render the wall around an agent"


def wall_render(spec: dict) -> tuple[str, str]:
    """(file suffix, text) of policy.agent_wall as this machine's adapter applies it; run with test_argv. Raises OSError with
    the reason when it can't."""
    if (why := wall_refusal()):
        raise OSError(0, why)
    return ".sb", adapter()[1].agent_wall(spec)


def job_tmpdir() -> str:
    """The temp folder for a job the runner starts: one inside the temp area this machine's adapter lets a job write
    (with no adapter no capability job runs; the platform's own calls get its private one)."""
    a = adapter()
    fn = getattr(a[1], "job_tmpdir", None) if a else None
    return fn() if fn else str(hubconf.private_tmp())


def exec_installed(pol: dict, argv: list[str]):
    """An installed service (policy.service_policy) under its own read model: the adapter's installed mode, in this
    process's environment, which the caller has built from nothing (docs/design/service-ecosystem.md, step 2a)."""
    if (why := can_sandbox()):
        raise OSError(0, why)
    impl = adapter()[1]
    if not hasattr(impl, "exec_installed"):
        raise OSError(0, "this sandbox adapter has no mode for installed services")
    impl.exec_installed(pol, argv)


def egress_proxied() -> bool:
    """An installed service's outbound goes only to its own proxy on this machine (service-egress-proxied): declared
    by the adapter outright (Seatbelt), or established by its own probe when first asked (Landlock's connect
    supervisor: docs/design/service-ecosystem.md, step 9). Only the installed services' paths ask."""
    if "service-egress-proxied" in guarantees():
        return True
    a = adapter()
    return bool(a and not can_sandbox() and hasattr(a[1], "egress_proxied") and a[1].egress_proxied())


def egress_problem() -> str:
    """Why an installed service gets no network on this machine (where service-egress-proxied isn't guaranteed)."""
    a = adapter()
    if not a:
        return f"there is no sandbox adapter for this system ({sys.platform})"
    why = can_sandbox() or (a[1].egress_problem() if hasattr(a[1], "egress_problem") else None)
    return why or f"the {a[0]} adapter can't confine a service's outbound network"


def platform_readable() -> bool:
    """A positive probe that this process is the owner's own, unconfined (docs/design/service-ecosystem.md, step 3):
    a file in the platform's state folder is actually read. The folder is located from where this code is, not from
    the environment (which a sandboxed process can point at a folder of its own); a sandbox that denies it fails the
    stat or the read, one that mounts an empty folder over it has no file to read. Only where that folder doesn't
    exist at all (a test's throwaway tree, never an install) is the configured one used. Defence in depth, not the
    boundary: what holds is that a process inside a sandbox can't read the services' folders, and whatever it starts
    stays in its sandbox."""
    here = pathlib.Path(__file__).resolve().parent.parent
    try:
        state = hubconf._main_checkout(here) / ".state"
        try:
            os.lstat(state)
        except FileNotFoundError:
            state = hubconf.STATE
        with os.scandir(state) as it:
            for i, e in enumerate(it):
                if i > 200:
                    break
                if e.is_file(follow_symlinks=False):
                    with open(e.path, "rb") as fh:
                        fh.read(1)
                    return True
    except OSError:
        return False
    return False
