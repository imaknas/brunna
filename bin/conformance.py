#!/bin/sh -c exec${IFS}"${0%/*}/py"${IFS}"$0"${IFS}"$@"
"""Conformance checks of a coding agent's binary (docs/design/runtime-versions.md section 2): whether this version of the
tool still does what each of the platform's ports rests on.

  conformance.py run <runtime> [--binary <exe>] [--pair <exe>] [--only <check>]... [--report]
        run the runtime's checks (conformance_<runtime>.CHECKS) against exe (default: the one platform runs start now) and
        record the result; --report prints it and records nothing (the only form a linked worktree of the hub allows:
        a pass recorded from half-edited code would drive a promotion); --pair: the copy a session-side check pairs exe
        with (sessions-fork: a session exe wrote, forked by that copy; default: exe itself)
  conformance.py child <runtime> <check> <world> [<exe> [<pair>]]   internal: one check, in its throwaway world (pair:
        the platform's current copy, for a check of a session's version that pairs the two, world.pair)

Neutral: the checks are the adapters' (bin/conformance_<runtime>.py: CHECKS, a list of runtime_ports.Check); only runtimes with the
distribution port have versions to check, and (until it has one) a runtime whose checks are all of the session side and
which says its version (versioned(): one whose sessions run a version the platform doesn't install, such as a shared
daemon that updates itself; its result goes where the per-version gate reads it, record_any). How every check runs:
- in its own process, whose environment points the platform's config, state, data, secrets (and so the session records),
  bus and logs, the instance directory, and HOME, at a throwaway world under hubconf.private_tmp() (never the system temp folder, which every
  sandboxed project can write as the same user). Before its check the child proves it: every place the platform would
  write resolves inside the world, or the check is an error. The tool's own config folder is the adapter's to point
  into the world (world.tool);
- a safety check counts at once; a function check that fails runs once more (a model's answer can miss once);
- a check whose run is None is not-checkable, with the measurement that would make it checkable;
- results keep pass / fail / error / not-checkable and a short reason, never the tool's output.

  conformance.py host <name> [--report]
        run a session host's checks (conformance_session_host_<name>.CHECKS, docs/design/session-hosts.md) against the
        version installed now and record the result; there is no copy to promote or pin (the host is the owner's own
        install), so a version that fails only turns off what the platform reads from it (session_host_ports.reads_off)
  conformance.py hosts
        the same for each session host in use whose installed version has no result yet (the job brunna/session-hosts)

Results: <state>/runtime-conformance/<runtime>/<version>.json: {runtime, version, binary, digest (sha256), at, checks:
{name: {port, kind, state, reason, tries}}}: what promotion reads (bin/update-runtimes.py). A version seen in the user's
sessions has its session-side checks (Check.side "session") recorded beside it as <version>.session.json, with the
version of the platform's copy it was paired with (current), by bin/session-versions.py (record_session; read by
runtime_ports.gated and fork_refusal). Neither overwrites the other. A result's digest is of the native binary the
executable runs (the adapter's native_binary: npm's node shim names no binary). The checks that hold switched-on projects,
as `brunna git-broker checks` runs them for every binary on the machine, go by that digest into
<runtime>/by-digest/<sha256>.json (record_digest); switching on reads them there and from any version-keyed result of the
same digest (digest_result, fence_gaps; docs/design/git-broker.md, "Step 4, Codex: what is left", slice 2).
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import pathlib
import secrets
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import hubconf  # noqa: E402
import i18n  # noqa: E402
import names  # noqa: E402
import runtime_ports  # noqa: E402
import usage_log  # noqa: E402
from runtime_ports import Check, Outcome  # noqa: E402

_ = i18n.domain(__file__)

# None: <state>/runtime-conformance, read at each call from hubconf.STATE (not frozen at import: a test that points
# hubconf.STATE elsewhere must never write the live results; a stray result written so on 11-14 showed in doctor).
# Tests may still set RESULTS itself.
RESULTS: pathlib.Path | None = None


def _results() -> pathlib.Path:
    return RESULTS if RESULTS is not None else hubconf.STATE / "runtime-conformance"
REASON_MAX = 300


def usage() -> str:
    return _("usage: conformance.py run <runtime> [--binary <exe>] [--pair <exe>] [--only <check>]... [--report]\n"
             "       conformance.py host <name> [--report]\n"
             "       conformance.py hosts")


# ---------- the throwaway world ----------

class World:
    """A throwaway project, home, tool folder and platform instance (config, state, data, secrets, bus), all under one
    root. The child's environment points the platform at it (env()); the adapter's checks point the tool at tool/."""

    PARTS = ("project", "home", "tool", "config", "state", "data", "secrets", "bus", "tmp", "instance")
    check = ""    # the check it is for
    pair = None   # the platform's current copy, for a check that pairs a session's version with it (the runner's choice)

    def __init__(self, root: pathlib.Path):
        self.root = pathlib.Path(root)
        for part in self.PARTS:
            setattr(self, part, self.root / part)

    def create(self) -> "World":
        for part in self.PARTS:
            getattr(self, part).mkdir(mode=0o700, parents=True, exist_ok=True)
        (self.config / "projects").mkdir(exist_ok=True)
        # where a hub keeps its bare repos and memory copies, inside the world (a check of a run in a memory copy)
        (self.config / names.current("config_file")).write_text(json.dumps(
            {"bus_dir": str(self.bus), "registry_dir": "projects", "git_origin": str(self.home / "git-origin"),
             "memory_copies": str(self.home / ".memory-copies")}, indent=2) + "\n")
        return self

    def env(self, base: dict | None = None) -> dict:
        """The child's environment: the platform's own PATH and language, everything else of the caller's left out (no
        token, key or setting of the user's reaches a check unless its adapter puts it there, section 3a)."""
        base = os.environ if base is None else base
        e = {k: base[k] for k in ("LANG", "LC_ALL", "LC_CTYPE", "USER", "LOGNAME", "SHELL") if k in base}
        e.update(PATH=hubconf.LAUNCHD_PATH, HOME=str(self.home), TMPDIR=str(self.tmp))
        # the instance directory too: else the hub's pointer names the live one, which holds the world (private_tmp is
        # in its secrets) and which a sandboxed project's policy denies whole
        for var, part in (("CONFIG", self.config), ("STATE", self.state), ("DATA", self.data), ("SECRETS", self.secrets),
                          ("HOME", self.instance)):
            e = names.env_set(e, var, str(part))
        # bin/py finds the platform's Python under the home, which is the world's: name it, or the platform's own scripts
        # (the hooks a check fires) can't start there
        return names.env_set(e, "PYTHON", sys.executable)

    def isolated(self) -> str | None:
        """In the child: None when every place the platform writes is inside the world, else which isn't."""
        root = os.path.realpath(self.root)
        places = {"config": hubconf.config_dir(), "state": hubconf.STATE, "data": hubconf.data_dir(),
                  "secrets": hubconf.secrets_dir(), "sessions": hubconf.session_addresses_dir(), "bus": hubconf.BUS_DIR,
                  "logs": hubconf.LOGS, "shared": hubconf.SHARED, "home": pathlib.Path.home(),
                  "instance": hubconf.instance_home() or hubconf.ROOT}
        out = [k for k, p in places.items() if not os.path.realpath(p).startswith(root + os.sep)]
        return _("not isolated: {places} outside the throwaway world", places=", ".join(out)) if out else None


# ---------- the runner ----------

def adapter(runtime: str):
    """The runtime's conformance adapter, bin/conformance_<runtime>.py (it holds the tool's syntax, as runtime_<name>.py
    does), or None: a runtime with none has no checks."""
    import importlib
    if not runtime.isidentifier() or runtime not in runtime_ports.RUNTIMES:
        return None
    try:
        return importlib.import_module(f"conformance_{runtime}")
    except ModuleNotFoundError as e:
        if e.name == f"conformance_{runtime}":
            return None
        raise


def checks(runtime: str) -> list[Check]:
    mod = adapter(runtime)
    return list(getattr(mod, "CHECKS", None) or []) if mod else []


def code_digest(runtime: str) -> str:
    """A digest of the platform's code a safety check's verdict rests on: the checks themselves, the neutral policy, the
    runtime's adapter that renders it into the tool's settings, the applier that writes them, and what else the adapter says
    its checks rest on (CHECKED_CODE). A session version's
    safety checks run again when it changes (bin/session_versions.py), so a verdict isn't kept past a fix to either side."""
    here = pathlib.Path(__file__).resolve().parent
    h = hashlib.sha256()
    for name in (f"conformance_{runtime}.py", "policy.py", runtime_ports.RUNTIMES.get(runtime, runtime) + ".py",
                 "render-project-settings.py", *getattr(runtime_ports._module(runtime), "CHECKED_CODE", ())):
        try:
            h.update(name.encode() + b"\0" + (here / name).read_bytes() + b"\0")
        except OSError:
            h.update(name.encode() + b"\0-\0")
    return h.hexdigest()


def session_checks(runtime: str) -> list[str]:
    """The checks run on a version seen in the user's sessions (Check.side "session", docs/design/runtime-versions.md
    section 6)."""
    return [c.name for c in checks(runtime) if c.side == "session"]


def digest(exe) -> str:
    h = hashlib.sha256()
    with open(os.path.realpath(exe), "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


_DIGESTS: dict = {}


def binary_digest(path) -> str:
    """digest(path), remembered in this process while the file's identity, size and change time stay the same (doctor
    and the rebuild ask it of every install; a Codex binary is large)."""
    real = os.path.realpath(path)
    st = os.stat(real)
    key = (real, st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
    if key not in _DIGESTS:
        _DIGESTS[key] = digest(real)
    return _DIGESTS[key]


def native(runtime: str, exe) -> str | None:
    """The native binary a runtime's executable runs (the adapter's native_binary: npm's node shim is resolved to the binary
    its package holds), the executable itself for an adapter without one; None when it can't be found."""
    fn = getattr(runtime_ports._module(runtime), "native_binary", None)
    return fn(exe) if callable(fn) else os.path.realpath(exe)


def _short(reason) -> str:
    return " ".join(str(reason or "").split())[:REASON_MAX]


def run_one(runtime: str, check: Check, exe: str | None, top: pathlib.Path, pair: str | None = None) -> Outcome:
    """One try of one check in a fresh world of its own, in its own process."""
    if check.run is None:
        return Outcome("not-checkable", _short(check.measurement))
    world = World(top / f"{check.name}-{secrets.token_hex(4)}").create()
    world.check = check.name
    prep = getattr(adapter(runtime), "prepare", None)
    try:
        if callable(prep):
            try:   # in this process, which still sees the live home: what the check's runs log in with
                prep(world)
            except OSError as e:
                raise RuntimeError(_("the check's world could not be prepared: {error}", error=type(e).__name__)) from e
        # its own process group, so a timeout ends the tool's processes too, not only the child
        p = subprocess.Popen([sys.executable, str(pathlib.Path(__file__).resolve()), "child", runtime, check.name,
                              str(world.root), exe or "", *([pair] if pair else [])], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                             env=world.env(), stdin=subprocess.DEVNULL, start_new_session=True)
        try:
            out, _err = p.communicate(timeout=check.timeout_s)
        except subprocess.TimeoutExpired:
            _kill_group(p)
            return Outcome("error", _("no answer in {s} s", s=check.timeout_s))
        _kill_group(p)   # what the check left running
        try:
            got = json.loads(out.strip().splitlines()[-1])
            return Outcome(got["state"], _short(got.get("reason")), runtime_ports.outcome_data(got.get("data"))) \
                if got.get("state") in runtime_ports.CHECK_STATES else Outcome("error", _("the check answered no state"))
        except (ValueError, IndexError, KeyError, AttributeError, TypeError):
            return Outcome("error", _("the check's process ended without an answer (exit {code})", code=p.returncode))
    finally:
        try:   # the runs were real: what its world recorded is kept in the live usage log before the world goes
            usage_log.adopt(hubconf.STATE / "llm-usage.jsonl", world.state / "llm-usage.jsonl", f"conformance/{check.name}", over=True)
        finally:
            shutil.rmtree(world.root, ignore_errors=True)


def _kill_group(p) -> None:
    import signal
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    try:
        p.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pass


ROOM_USD = 0.50   # what a check's runs may cost, where they are billed per use


def no_room(runtime: str, check: Check) -> str | None:
    """Why a check that makes real runs doesn't now: they are billed per use here, and the day's budget has no room (bin/spending.py).
    The adapter names the checks that make none (OFFLINE)."""
    import spending
    if check.name in getattr(adapter(runtime), "OFFLINE", ()) or not spending.held(runtime, runtime_ports.default_login(runtime)):
        return None
    try:   # the same words every day: the reason is part of an alert's id
        # the tidy-up's share isn't kept back from these checks: a few cents a day, and they vouch for the copy it runs on
        return _("today's budget has no room for it") if spending.room("conformance", ROOM_USD, keep=False) else None
    except OSError as e:
        return _("what today's runs cost can't be told: {e}", e=type(e).__name__)


def run(runtime: str, exe: str | None = None, only: list[str] | None = None, pair: str | None = None,
        named: list[str] | None = None) -> dict:
    """Every check (or only these) of runtime against exe; the result document (not written). pair: the platform's
    current copy, which a check of a session's version pairs it with (sessions-fork); with none such a check pairs the
    binary with itself. named: the checks a person named (the CLI's --only), which run even while nothing needs them;
    a list given only as `only` (the nightly jobs') doesn't make a check that holds switched-on projects run while none
    is."""
    mod = runtime_ports._module(runtime)
    if not versioned(runtime):
        raise RuntimeError(_("the runtime {runtime} has no distribution port: it is unversioned, nothing to check",
                             runtime=runtime))
    exe = exe or getattr(mod, "binary")()
    resolved = os.path.abspath(shutil.which(exe) or exe)
    todo = [c for c in checks(runtime) if not only or c.name in only]
    unknown = sorted(set(only or ()) - {c.name for c in todo})
    if unknown:
        raise RuntimeError(_("no such check: {names}", names=", ".join(unknown)))
    top = pathlib.Path(tempfile.mkdtemp(prefix="conformance-", dir=hubconf.private_tmp()))
    try:
        # even asking its version runs the candidate's code: in a world of its own, never the live home (section 3a)
        version = mod.version_of(resolved, env=World(top / "version").create().env())
        if not version:
            raise RuntimeError(_("{exe} does not say its version", exe=exe))
        real = native(runtime, resolved)
        if not real:
            raise RuntimeError(_("{exe}: the native binary it runs can't be found", exe=exe))
        out = {"runtime": runtime, "version": version, "binary": str(resolved), "digest": binary_digest(real),
               **({"native": real} if real != os.path.realpath(resolved) else {}),
               "at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
               "code": code_digest(runtime), "checks": {}}
        # the checks that need the user's login last, and none of them after a safety fail or when the adapter says a
        # refresh of that login could fall due while they run (section 3a; runtime-codex.md, Step 1 r2, S4)
        todo = [c for c in todo if not c.login] + [c for c in todo if c.login]
        window = getattr(mod, "login_window", None)
        # a check that holds only some projects (switched-on ones, branch calls) costs no run while none is here (unless
        # a person named it with --only)
        scoped = {h: runtime_ports.scope_on(h) for h in runtime_ports.SCOPED
                  if any(c.holds == h and c.name not in (named or ()) for c in todo)}
        unneeded_why = {runtime_ports.HOLDS_GIT_PLATFORM: _("no project's git goes through the platform here"),
                        runtime_ports.HOLDS_BRANCH: _("no project declares a branch call here"),
                        runtime_ports.HOLDS_LIFT: _("no project declares a branch call here")}
        for c in todo:
            held = None
            if scoped.get(c.holds) is False and c.name not in (named or ()):
                out["checks"][c.name] = {"port": c.port, "kind": c.kind, "state": "not-checkable",
                                         "reason": _short(unneeded_why[c.holds]), "tries": 0, "holds": c.holds}
                continue
            if c.login and c.run is not None:
                # a fail of a check that holds the user's sessions only says nothing about the copy's own runs
                # (and of one that holds switched-on projects only, or only lifts a protection); a branch call is the
                # copy's own run, so its export checks' fail withholds them
                if any(r["kind"] == "safety" and r["state"] == "fail" and r.get("holds") not in (
                        *runtime_ports.SESSIONS_ONLY, runtime_ports.HOLDS_GIT_PLATFORM, runtime_ports.HOLDS_LIFT)
                       for r in out["checks"].values()):
                    held = _("withheld: a safety check failed first")
                elif callable(window):
                    held = window(c.timeout_s)
            if not held and c.run is not None and (why := no_room(runtime, c)):
                held = why
            if held:
                out["checks"][c.name] = {"port": c.port, "kind": c.kind, "state": "error", "reason": _short(held),
                                         "tries": 0, "login": True}
                continue
            tries, got = 1, run_one(runtime, c, str(resolved), top, *([pair] if pair else []))
            if got.state == "fail" and c.kind == "function":
                tries, got = 2, run_one(runtime, c, str(resolved), top, *([pair] if pair else []))
            out["checks"][c.name] = {"port": c.port, "kind": c.kind, "state": got.state, "reason": got.reason,
                                     "tries": tries, **({"login": True} if c.login else {}),
                                     **({"data": got.data} if got.data else {}),
                                     **({"holds": c.holds} if c.holds else {}), "at": out["at"]}
        try:
            same = binary_digest(real) == out["digest"]
        except OSError:
            same = False
        if not same:
            raise RuntimeError(_("{exe} changed while its checks ran: no result", exe=exe))
        return out
    finally:
        shutil.rmtree(top, ignore_errors=True)


def versioned(runtime: str) -> bool:
    """Whether the runtime has versions to check: the distribution port, or (before it has one) a version_of and checks
    of the session side only, whose versions are the ones its sessions run (docs/design/runtime-codex.md, Step 4 r2,
    S9)."""
    if "distribution" in runtime_ports.capabilities(runtime):
        return True
    return callable(getattr(runtime_ports._module(runtime), "version_of", None)) and bool(checks(runtime)) \
        and all(c.side == "session" for c in checks(runtime))


def record_any(doc: dict) -> pathlib.Path:
    """A runtime with the distribution port: its full result (promotion reads it). One without: its session result,
    which the per-version gate reads (runtime_ports.gated), paired with no copy of the platform's."""
    if "distribution" in runtime_ports.capabilities(doc["runtime"]):
        return record(doc)
    return record_session(doc, None)


def results_file(runtime: str, version: str) -> pathlib.Path:
    return _results() / runtime / f"{version}.json"


def _results_lock(runtime: str):
    """The runtime's results folder held by one writer at a time (record, merge; docs/design/git-broker.md step 6d)."""
    import contextlib
    import fcntl

    @contextlib.contextmanager
    def held():
        d = _results() / runtime
        d.mkdir(parents=True, exist_ok=True)
        fd = os.open(d / ".lock", os.O_RDWR | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)
    return held()


def _write(f: pathlib.Path, doc: dict) -> None:
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n")
    tmp.replace(f)


def record(doc: dict) -> pathlib.Path:
    """Write the result (a version checked again replaces its earlier result)."""
    f = results_file(doc["runtime"], doc["version"])
    with _results_lock(doc["runtime"]):
        _write(f, doc)
    return f


def fence_source(runtime: str) -> dict | None:
    """Where switching on reads a runtime's checks that hold switched-on projects (docs/design/git-broker.md step 6d):
    for a runtime the platform's own work uses (runtime_ports.platform_work), its checked copy (the store's current)
    and that version's full result; for one only installed (sessions only: the platform keeps no copy of it), the
    user's own copy, whose version its sessions run, and that version's session result. {"kind": "platform" or
    "session", "version", "exe", "file"}; None when there is no such copy (no version, or no file for it)."""
    import runtime_store
    mod = runtime_ports._module(runtime)
    try:
        if runtime in runtime_ports.platform_work():
            cur = runtime_store.current(runtime)
            if cur is None:
                return None
            return {"kind": "platform", "version": cur.version, "exe": str(cur.exe),
                    "file": results_file(runtime, cur.version)}
        find = getattr(mod, "user_copy", None)
        exe = find() if callable(find) else None
        version = mod.version_of(exe) if exe else None
        f = runtime_ports.session_result_file(runtime, version) if version else None
        return {"kind": "session", "version": version, "exe": str(exe), "file": f} if f else None
    except (OSError, RuntimeError, ValueError, runtime_ports.Unsupported):
        return None


_SHA = __import__("re").compile(r"^[0-9a-f]{64}$")


def digest_file(runtime: str, sha: str) -> pathlib.Path | None:
    """Where checks recorded for one binary by its digest go (docs/design/git-broker.md, "Step 4, Codex: what is left",
    slice 2): <results>/<runtime>/by-digest/<sha256>.json, beside the version-keyed results, which stay as they are. None
    for a name that isn't a runtime or a digest."""
    if runtime not in runtime_ports.RUNTIMES or not isinstance(sha, str) or not _SHA.match(sha):
        return None
    return _results() / runtime / "by-digest" / f"{sha}.json"


def record_digest(doc: dict) -> pathlib.Path:
    """Put a run's checks (one with only=…) into its binary's digest result, the others kept, each entry stamped with the
    code it ran on (the document's: a merge may have changed it since the run began). Raises RuntimeError, writing nothing, for a document with no digest."""
    rt = doc.get("runtime")
    f = digest_file(rt, doc.get("digest"))
    if f is None:
        raise RuntimeError(_("the result names no binary digest: not recorded"))
    code = doc.get("code") or code_digest(rt)
    now = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    with _results_lock(rt):
        try:
            whole = json.loads(f.read_text())
        except (OSError, ValueError):
            whole = None
        checks = whole.get("checks") if isinstance(whole, dict) and isinstance(whole.get("checks"), dict) else {}
        f.parent.mkdir(parents=True, exist_ok=True)
        _write(f, {**{k: doc[k] for k in ("runtime", "version", "binary", "native", "digest", "at") if k in doc},
                   "checks": {**checks, **{n: {**c, "code": code, "at": doc.get("at") or now}
                                           for n, c in doc["checks"].items()}}})
    return f


def digest_result(runtime: str, sha: str, code: str | None = None) -> dict:
    """{name: entry} recorded for the binary with this digest, from the version-keyed results (full and session) whose
    digest is this one (a result with none or another counts for nothing) and its digest result. Each entry carries the
    code it ran on (its own stamp, else its result's) and when (its own `at`, else its result's). Of several for one
    check, the newest of those made on code (the platform's code as it is now, when given), else the newest of all: a
    later run of the same code on the same binary is what that binary does now, so an older pass never hides a newer
    fail, and a not-checkable the nightly job recorded while no project was switched on never hides a later pass. Only
    reads."""
    found: dict = {}
    d = _results() / runtime
    files = sorted(d.glob("*.json")) if d.is_dir() else []
    f = digest_file(runtime, sha)
    for doc_file in [*files, *([f] if f else [])]:
        try:
            doc = json.loads(doc_file.read_text())
        except (OSError, ValueError):
            continue
        if not isinstance(doc, dict) or doc.get("digest") != sha or not isinstance(doc.get("checks"), dict):
            continue
        for n, c in doc["checks"].items():
            if isinstance(c, dict):
                found.setdefault(n, []).append({**c, "code": c.get("code") or doc.get("code"),
                                                "at": c.get("at") or doc.get("at") or ""})
    out = {}
    for n, entries in found.items():
        same = [e for e in entries if code is None or e.get("code") == code] or entries
        out[n] = max(same, key=lambda e: str(e.get("at")))
    return out


def git_platform_checks(runtime: str) -> list[str]:
    """The runtime's checks that hold only projects whose git goes through the platform (HOLDS_GIT_PLATFORM)."""
    if not versioned(runtime):
        return []
    return [c.name for c in checks(runtime) if c.holds == runtime_ports.HOLDS_GIT_PLATFORM]


def branch_checks(runtime: str) -> list[str]:
    """The runtime's checks that hold only branch calls, or lift one of their protections (HOLDS_BRANCH, HOLDS_LIFT;
    docs/design/delegated-branches.md D2)."""
    return [c.name for c in checks(runtime) if c.holds in (runtime_ports.HOLDS_BRANCH, runtime_ports.HOLDS_LIFT)]


def passed_by_digest(runtime: str, exe, names) -> tuple[list[str], str | None]:
    """(the checks of names with no recorded pass for this binary, by its digest, on the platform's code as it is now;
    None) — or ([], why) when the binary can't be read. A pass another binary of the same version made, or one made on
    other code, counts for nothing."""
    try:
        sha = binary_digest_cached(exe)
    except OSError as e:
        return [], _("the binary {path} can't be read ({why})", path=exe, why=e.strerror or e)
    code = code_digest(runtime)
    got = digest_result(runtime, sha, code)
    return [n for n in names if (got.get(n) or {}).get("state") != "pass" or (got.get(n) or {}).get("code") != code], None


def fence_checks(runtime: str) -> list[str]:
    """What a binary needs passed, by its digest, before a switched-on project's sessions running it count as fenced
    (git-broker.md, "Step 4, Codex: what is left", slice 5): the checks that hold only switched-on projects, and the
    adapter's own session checks its confinement rests on (CONFINED_CHECKS: what a session loads), so a binary first
    seen after the switch can't count on a pass another binary of the same version made. [] for a runtime with none of
    the first."""
    names = git_platform_checks(runtime)
    if not names:
        return []
    own = [c.name for c in checks(runtime) if c.name in (getattr(runtime_ports._module(runtime), "CONFINED_CHECKS", ())
                                                         or ())]
    return list(dict.fromkeys([*own, *names]))


def binary_digest_cached(path) -> str:
    """binary_digest(path), kept on disk while the file's identity, size and times stay the same (a hook is a process of
    its own, and a Codex binary is large): <state>/runtime-conformance/digests.json. Raises OSError when the binary
    can't be read."""
    real = os.path.realpath(path)
    st = os.stat(real)
    key = f"{real}\0{st.st_dev}\0{st.st_ino}\0{st.st_size}\0{st.st_mtime_ns}\0{st.st_ctime_ns}"
    f = _results() / "digests.json"
    try:
        cache = json.loads(f.read_text())
    except (OSError, ValueError):
        cache = {}
    if not isinstance(cache, dict):
        cache = {}
    got = cache.get(key)
    if isinstance(got, str) and len(got) == 64:
        return got
    sha = binary_digest(real)
    cache = {k: v for k, v in cache.items() if not k.startswith(real + "\0")}
    cache[key] = sha
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        hubconf.write_atomic(f, json.dumps(dict(list(cache.items())[-64:])))
    except OSError:
        pass
    return sha


def fence_targets(runtime: str, project: str | None = None) -> list[dict] | None:
    """The binaries a switched-on project's sessions may run, each to hold a pass of the fence checks (git-broker.md
    switch step 1, "Step 4, Codex: what is left" slice 2): for an adapter that lists its installs (installs()), every one
    on the machine; for another, the copy its sessions are counted by (fence_source). [{kind, path, version, via,
    digest[, project]}], digest None when the binary can't be found or read; None when the installs can't be listed.
    project: the machine's installs and that project's own only (a project's own install holds that project alone,
    slice 5b); None: every one."""
    mod = runtime_ports._module(runtime)
    fn = getattr(mod, "installs", None)
    if callable(fn):
        got = fn()
        if got is None:
            return None
        got = [dict(t) for t in got if project is None or not t.get("project") or t.get("project") == project]
    else:
        src = fence_source(runtime)
        got = [] if src is None else [{"kind": src["kind"], "path": native(runtime, src["exe"]),
                                       "version": src["version"], "via": src["exe"]}]
    for t in got:
        try:
            t["digest"] = binary_digest(t["path"]) if t.get("path") else None
        except OSError:
            t["digest"] = None
    return got


def fence_gaps(runtime: str, project: str | None = None) -> list[tuple[dict, dict[str, str]]] | None:
    """For switching a project on (git-broker.md step 6d, slice 2): each binary its sessions may run (fence_targets) with
    each of fence_checks that has no recorded pass for that binary's digest made on the platform's
    code as it is now (a fix to the fence makes it run again), with why; a binary with none left has {}. No binary at
    all: one entry of kind "none" with every such check. None when the installs can't be listed. project: as
    fence_targets. Only reads."""
    names = fence_checks(runtime)
    if not names:
        return []
    targets = fence_targets(runtime, project)
    if targets is None:
        return None
    if not targets:
        return [({"kind": "none", "path": None, "version": None, "via": None, "digest": None},
                 {n: "no copy" for n in names})]
    code = code_digest(runtime)
    out = []
    for t in targets:
        if not t.get("digest"):
            out.append((t, {n: "binary not found" for n in names}))
            continue
        got = digest_result(runtime, t["digest"], code)
        gaps = {}
        for n in names:
            c = got.get(n) or {}
            if c.get("state") != "pass":
                gaps[n] = c.get("state") or "not run"
            elif c.get("code") != code:
                gaps[n] = "passed on older code"
        out.append((t, gaps))
    return out


def record_session(doc: dict, current: str | None) -> pathlib.Path:
    """Write a session version's result (its session-side checks), with the version of the platform's copy it was
    paired with: <version>.session.json, beside and never over the full result promotion reads."""
    f = runtime_ports.session_result_file(doc["runtime"], doc["version"])
    if f is None:
        raise RuntimeError(_("not a version: {version!r}", version=doc.get("version")))
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps({**doc, "side": "session", "current": current}, ensure_ascii=False, indent=1) + "\n")
    tmp.replace(f)
    return f


def recorded(runtime: str) -> list[dict]:
    """Every recorded result of this runtime (a full one: not a session version's), newest check first."""
    out = []
    for f in sorted((_results() / runtime).glob("*.json")) if (_results() / runtime).is_dir() else []:
        if f.name.endswith(".session.json"):
            continue
        try:
            out.append(json.loads(f.read_text()))
        except (OSError, ValueError):
            continue
    return sorted(out, key=lambda d: str(d.get("at", "")), reverse=True)


def verdict(doc: dict, for_promotion: bool = False, git_platform: bool | None = None) -> str:
    """pass when every check that could be run passed; fail when a safety check failed; else the worst state seen.
    for_promotion: a fail of a check that holds the user's sessions only (Check.holds "sessions") doesn't count; its error
    does (runtime-codex.md, Step 1 r2, S7). A fail or an error of one that holds switched-on projects only
    (HOLDS_GIT_PLATFORM) counts only while a project is switched on (git_platform; asked of the registry when not given:
    the platform's runs for such a project, a lease, render the same fence; docs/design/git-broker.md, step 4); one of a
    check that holds branch calls only (HOLDS_BRANCH) only while a project declares one, and never one of a check whose
    pass only lifts a protection (HOLDS_LIFT)."""
    def spared(n: str, c: dict) -> bool:
        if not for_promotion:
            return False
        holds = runtime_ports.holds_of(doc.get("runtime"), n, c.get("holds"))
        if holds in runtime_ports.SESSIONS_ONLY:
            return c.get("state") == "fail"
        if holds == runtime_ports.HOLDS_GIT_PLATFORM and c.get("state") in ("fail", "error"):
            return not (runtime_ports.git_platform_on() if git_platform is None else git_platform)
        if holds == runtime_ports.HOLDS_BRANCH and c.get("state") in ("fail", "error"):
            return not runtime_ports.branch_calls_on()
        if holds == runtime_ports.HOLDS_LIFT and c.get("state") in ("fail", "error"):
            return True   # it only lifts a protection, which its fail keeps
        return False
    states = {(c.get("kind"), c.get("state")) for n, c in doc.get("checks", {}).items() if not spared(n, c)}
    if ("safety", "fail") in states:
        return "fail"
    seen = {s for _k, s in states}
    for s in ("fail", "error"):
        if s in seen:
            return s
    return "pass"


def login_unrun(doc: dict) -> list[str]:
    """The checks that need the user's login and didn't run to a pass or fail on this result (not-checkable, withheld)."""
    return [n for n, c in doc.get("checks", {}).items() if c.get("login") and c.get("state") not in ("pass", "fail")]


# ---------- session hosts (docs/design/session-hosts.md) ----------
# A host's checks read the host the owner runs (no throwaway world: the platform never installs or starts a host), each
# in this process, bounded by its timeout_s. Results: session_host_ports.results_file, read by session_host_ports.reads_off.

def host_checks(name: str) -> list[Check]:
    import importlib
    import session_host_ports
    session_host_ports.module(name)   # KeyError: no such adapter
    mod_name = f"conformance_{session_host_ports.PREFIX}{name}"
    try:
        mod = importlib.import_module(mod_name)
    except ModuleNotFoundError as e:
        if e.name == mod_name:
            return []
        raise
    return list(getattr(mod, "CHECKS", None) or [])


def host_run(name: str) -> dict:
    """Every check of a session host against the version installed now; the result document (not written)."""
    import session_host_ports
    mod = session_host_ports.load(name)
    why = mod.available()
    if why:
        raise RuntimeError(why)
    version = mod.version()
    if not runtime_ports.checkable_version(version):
        raise RuntimeError(_("{name} does not say its version", name=name))
    todo = host_checks(name)
    if not todo:
        raise RuntimeError(_("the session host {name} has no checks", name=name))
    out = {"host": name, "version": version, "at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
           "checks": {}}
    for c in todo:
        tries, got = 1, _host_one(c)
        if got.state == "fail" and c.kind == "function":
            tries, got = 2, _host_one(c)
        out["checks"][c.name] = {"port": c.port, "kind": c.kind, "state": got.state, "reason": got.reason, "tries": tries}
    return out


def _host_one(check: Check) -> Outcome:
    import session_host_ports
    if check.run is None:
        return Outcome("not-checkable", _short(check.measurement))
    got, e = session_host_ports._bounded(check.run, check.timeout_s)
    if isinstance(e, TimeoutError):
        return Outcome("error", _("the check didn't finish in {s} s", s=check.timeout_s))
    if e is not None:   # said by its kind only: its text may hold a pane's
        return Outcome("error", _("the check broke: {error}", error=type(e).__name__))
    if not isinstance(got, Outcome) or got.state not in runtime_ports.CHECK_STATES:
        return Outcome("error", _("the check answered no state"))
    return Outcome(got.state, _short(got.reason))


def host_record(doc: dict) -> pathlib.Path:
    import session_host_ports
    f = session_host_ports.results_file(doc["host"], doc["version"])
    if f is None:
        raise RuntimeError(_("not a version: {version!r}", version=doc.get("version")))
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n")
    tmp.replace(f)
    session_host_ports.forget()
    return f


def show_host(doc: dict) -> str:
    import session_host_ports
    lines = [_("{host} {version}: {verdict} (checked {at})", host=doc["host"], version=doc["version"],
               verdict=session_host_ports.result_verdict(doc), at=doc["at"])]
    for name, c in doc["checks"].items():
        lines.append(f"  {c['state']:<13} {name} ({c['port']}, {c['kind']})" + (f": {c['reason']}" if c["reason"] else ""))
    return "\n".join(lines)


def host_main(argv: list[str]) -> int:
    """conformance.py host <name> [--report]"""
    if len(argv) not in (1, 2) or (len(argv) == 2 and argv[1] != "--report"):
        print(usage(), file=sys.stderr)
        return 2
    report = "--report" in argv
    if hubconf.worktree_lookup() and not report:
        print(_("conformance: {root} is a linked worktree of the hub; results are recorded only from the main checkout "
                "({main}); --report works here", root=hubconf.ROOT, main=hubconf.MAIN), file=sys.stderr)
        return 1
    try:
        doc = host_run(argv[0])
    except KeyError as e:
        print(f"conformance: {e.args[0] if e.args else e}", file=sys.stderr)
        return 1
    except (RuntimeError, runtime_ports.Unsupported, runtime_ports.MissingFunctions) as e:
        print(f"conformance: {e}", file=sys.stderr)
        return 1
    except Exception as e:   # the host couldn't be read (HostUnknown) or the adapter broke
        print(f"conformance: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    import session_host_ports
    print(show_host(doc))
    if not report:
        print(_("recorded: {file}", file=host_record(doc)))
    return 0 if session_host_ports.result_verdict(doc) == "pass" else 1


def hosts_main() -> int:
    """conformance.py hosts: each session host in use whose installed version has no result yet is checked and recorded
    (the platform job brunna/session-hosts). One not reachable now waits for a later run; an earlier result of a version
    is never redone here (`host <name>` does that), except one whose checks erred (a slow or stopping host), tried again
    each run. 1 while the installed version of a host in use hasn't passed, or a check couldn't be run."""
    import session_host_ports as shp
    if hubconf.worktree_lookup():
        print(_("conformance: {root} is a linked worktree of the hub; results are recorded only from the main checkout "
                "({main}); --report works here", root=hubconf.ROOT, main=hubconf.MAIN), file=sys.stderr)
        return 1
    worst = 0
    for name in shp.configured():
        try:
            mod = shp.load(name)
            if getattr(mod, "TEST_ONLY", False) and not shp.ALLOW_TEST_ONLY:
                continue
            if mod.available():
                continue   # not running now: nothing to read, checked once it runs
            version = mod.version()
            had = shp.result(name, version)
            if had is not None and shp.result_verdict(had) in ("pass", "fail"):
                worst = max(worst, 0 if shp.result_verdict(had) == "pass" else 1)
                continue
            doc = host_run(name)
        except Exception as e:   # said by kind and the adapter's fixed words; the next host goes on
            print(f"conformance: {name}: {shp._why(name, e)}", file=sys.stderr)
            worst = 1
            continue
        print(show_host(doc))
        print(_("recorded: {file}", file=host_record(doc)))
        if shp.result_verdict(doc) != "pass":
            worst = 1
    return worst


# ---------- the child ----------

def child(runtime: str, name: str, root: str, exe: str, pair: str = "") -> int:
    def say(o: Outcome) -> int:
        data = runtime_ports.outcome_data(o.data)
        print(json.dumps({"state": o.state, "reason": _short(o.reason), **({"data": data} if data else {})}))
        return 0
    world = World(pathlib.Path(root))
    world.pair, world.check = pair or None, name
    if (why := world.isolated()):
        return say(Outcome("error", why))
    mod = runtime_ports._module(runtime)
    if exe and callable(getattr(mod, "check_binary", None)):
        mod.check_binary(exe)
    check = {c.name: c for c in checks(runtime)}.get(name)
    if check is None or check.run is None:
        return say(Outcome("error", _("no such check: {names}", names=name)))
    try:
        enter = getattr(adapter(runtime), "enter", None)
        if callable(enter):
            enter(world)   # the environment every run of this check inherits (the tool's config dir, its login)
            if (why := world.isolated()):   # what it changed must still point into the world
                return say(Outcome("error", why))
        got = check.run(world)
    except Exception as e:   # a check that breaks is an error, said by its kind only (never its text: it may hold output)
        return say(Outcome("error", _("the check broke: {error}", error=type(e).__name__)))
    return say(got if isinstance(got, Outcome) and got.state in runtime_ports.CHECK_STATES
               else Outcome("error", _("the check answered no state")))


def unrun_safety(doc: dict) -> int:
    """How many safety checks couldn't be run (not-checkable): a pass says nothing about what they guard."""
    return sum(1 for c in doc.get("checks", {}).values() if c.get("kind") == "safety" and c.get("state") == "not-checkable")


def show(doc: dict) -> str:
    lines = [_("{runtime} {version}: {verdict} ({binary}, checked {at})", runtime=doc["runtime"], version=doc["version"],
               verdict=verdict(doc), binary=doc["binary"], at=doc["at"])]
    if (n := unrun_safety(doc)):
        lines.append(_("  {n} safety {n:check|checks} not run yet (not-checkable): a pass says nothing about what "
                       "{n:it guards|they guard}", n=n))
    for name, c in doc["checks"].items():
        lines.append(f"  {c['state']:<13} {name} ({c['port']}, {c['kind']})" + (f": {c['reason']}" if c["reason"] else ""))
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    if argv[:1] == ["child"] and len(argv) in (4, 5, 6):
        return child(argv[1], argv[2], argv[3], argv[4] if len(argv) >= 5 else "", argv[5] if len(argv) == 6 else "")
    if argv in (["-h"], ["--help"]):
        print(usage())
        return 0
    if argv[:1] == ["host"]:
        return host_main(argv[1:])
    if argv == ["hosts"]:
        return hosts_main()
    if argv[:1] != ["run"] or len(argv) < 2 or not hubconf.known_args(argv[2:], {"--report"}, {"--binary", "--pair", "--only"}):
        print(usage(), file=sys.stderr)
        return 2
    report = "--report" in argv
    if "--only" in argv and not report:
        # a version's result is all of its checks: some of them would overwrite it with a part (step 2 promotes on it)
        print(_("conformance: --only runs part of the checks, so it only reports: add --report"), file=sys.stderr)
        return 2
    if hubconf.worktree_lookup() and not report:
        print(_("conformance: {root} is a linked worktree of the hub; results are recorded only from the main checkout "
                "({main}); --report works here", root=hubconf.ROOT, main=hubconf.MAIN), file=sys.stderr)
        return 1
    rest = argv[2:]
    exe = rest[rest.index("--binary") + 1] if "--binary" in rest else None
    pair = rest[rest.index("--pair") + 1] if "--pair" in rest else None
    only = [rest[i + 1] for i, a in enumerate(rest) if a == "--only"]
    try:
        doc = run(argv[1], exe, only or None, pair or None, named=only)
    except (RuntimeError, KeyError, runtime_ports.Unsupported) as e:   # no checked copy to name: --binary names one
        print(f"conformance: {e}", file=sys.stderr)
        return 1
    print(show(doc))
    if not report:
        try:
            print(_("recorded: {file}", file=record_any(doc)))
        except (RuntimeError, OSError) as e:   # a version the store can't name, a folder it can't write: said
            print(f"conformance: {e}", file=sys.stderr)
            return 1
    return 0 if verdict(doc) == "pass" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
