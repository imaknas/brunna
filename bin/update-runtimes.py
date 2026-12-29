#!/bin/sh -c exec${IFS}"${0%/*}/py"${IFS}"$0"${IFS}"$@"
"""Keep each coding agent the platform uses on a checked copy (docs/design/runtime-versions.md section 3; replaces
update-claude.py). Nightly, platform job brunna/update-runtimes.

  update-runtimes.py [--first] [--runtime <name>]
  update-runtimes.py --branch --runtime <name>
    For each runtime the platform runs work on with a distribution port (runtime.default, llm.points pins, providers
    whose impl is a runtime: runtime_ports.platform_work; never runtime.installed alone, a runtime the user only opens
    sessions with, whose alerts here end):
    - no checked copy (`current`) in the store: the first install (the newest version, checked, promoted);
    - a newer version published: installed beside `current`, every conformance check run, promoted when the result's
      verdict for promotion is pass (a not-checkable check doesn't block it, an error holds it back, a fail of a check
      that holds the user's sessions only doesn't), every check that needs the user's login ran, and it is at least
      MIN_VERSION;
      otherwise held back: `current` stays, an alert per check and reason (the next version failing the same way doesn't
      alert again), once more after 7 days held back;
    - no new version: the daily checks on `current` (the server side moves without a new version, section 4);
    - while a project declares a branch call: the checks that hold branch calls only, run on `current` when its binary
      has no recorded pass of them on the platform's code as it is now, recorded by its digest (branch());
    - then the user's own copy (nvm's) raised to the promoted version when older, never lowered (section 8; DV2 (a));
    - versions other than current and previous that no run holds, 14 days old: removed.
    --first: only the first install, for a runtime with no checked copy (brunna upgrade runs this after its steps; a
    failure is for doctor to show, never a halted upgrade).
    --branch: only branch(), at once: what a branch call asks for when a merge changed the code those checks rest on
    (delegate_chain.checked).
  Exit 0 when every runtime in use has a checked copy, 1 otherwise. From a linked worktree of the hub it refuses: the
  store is the machine's.
"""
from __future__ import annotations

import datetime
import fcntl
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import alert  # noqa: E402
import conformance  # noqa: E402
import hubconf  # noqa: E402
import i18n  # noqa: E402
import runtime_ports  # noqa: E402
import runtime_store  # noqa: E402

_ = i18n.domain(__file__)
HELD = hubconf.STATE / "runtime-held.json"   # runtime → {version, since}
ESCALATE_DAYS = 7
DAILY = ("agent-result", "agent-models", "completion-no-tools", "completion-schemas", "home-flags")


def usage() -> str:
    return _("usage: update-runtimes.py [--first] [--runtime <name>] | --branch --runtime <name>")


def in_use() -> list[str]:
    """The runtimes the platform starts runs with (runtime.default, llm.points pins, providers whose impl is a runtime), that
    have a distribution port. A runtime only in runtime.installed is one the user opens sessions with: no copy of the
    platform's, no check with the user's login, the user's own copy left alone (runtime_ports.platform_work;
    docs/design/runtime-codex.md, Step 1 r2, D11)."""
    return sorted(n for n in runtime_ports.platform_work() if "distribution" in runtime_ports.capabilities(n))


def newer(a: str, b: str) -> bool:
    return tuple(map(int, a.split("."))) > tuple(map(int, b.split(".")))


def _held(runtime: str) -> dict:
    try:
        return json.loads(HELD.read_text()).get(runtime) or {}
    except (OSError, ValueError):
        return {}


def _set_held(runtime: str, value: dict | None) -> None:
    try:
        d = json.loads(HELD.read_text())
    except (OSError, ValueError):
        d = {}
    if value:
        d[runtime] = value
    else:
        d.pop(runtime, None)
    HELD.parent.mkdir(parents=True, exist_ok=True)
    HELD.write_text(json.dumps(d, indent=1) + "\n")


def _problems(doc: dict) -> tuple[list[str], list[str]]:
    """(the alert's lines, their stable ids: check and reason, never the version)."""
    lines, ids = [], []
    on = None
    for name, c in doc.get("checks", {}).items():
        holds = runtime_ports.holds_of(doc.get("runtime"), name, c.get("holds"))
        if holds in runtime_ports.SESSIONS_ONLY and c.get("state") == "fail":
            continue   # it holds the user's sessions only, never the copy (doctor's confined row names it)
        if holds == runtime_ports.HOLDS_GIT_PLATFORM and c.get("state") in ("fail", "error"):
            on = runtime_ports.git_platform_on() if on is None else on
            if not on:
                continue   # it holds switched-on projects only, and there is none (switching one on refuses it)
        if holds in (runtime_ports.HOLDS_BRANCH, runtime_ports.HOLDS_LIFT) and c.get("state") in ("fail", "error") \
                and not runtime_ports.branch_calls_on():
            continue   # it holds branch calls only, and none is declared (the runtime runs one only past a pass)
        if c.get("state") in ("fail", "error"):
            lines.append(_("{runtime} {version}: {check} {state}: {reason}", runtime=doc["runtime"],
                           version=doc["version"], check=name, state=c["state"], reason=c.get("reason") or "-"))
            ids.append(f"{name}:{c['state']}:{c.get('reason') or ''}")
    return lines, ids


def promotable(doc: dict, mod) -> str | None:
    """None when this result may be promoted; else why not."""
    if conformance.verdict(doc, for_promotion=True) != "pass":
        return _("its checks didn't pass")
    if (waiting := conformance.login_unrun(doc)):
        # the checks that need the user's login haven't run on it: never promoted on the rest alone (runtime-codex.md,
        # Step 1 r2, S4)
        return _("the checks that need your login haven't run on it yet: {checks}", checks=", ".join(waiting))
    floor = getattr(mod, "MIN_VERSION", None)
    if floor and newer(floor, doc["version"]):
        return _("{version} is below the oldest version the platform runs on ({floor})", version=doc["version"], floor=floor)
    return None


def _quiet(runtime: str, *keys: str) -> None:
    """The alerts of a state that has passed are resolved (each is a no-op when it isn't open)."""
    for key in keys:
        alert.once(f"runtime-{key}-{runtime}", [], _("{runtime}: back to normal ({what})", runtime=runtime, what=key))


def first_or_new(runtime: str, mod, first: bool) -> tuple[bool, bool, str]:
    """(whether the runtime ends with a checked copy, whether a version was just promoted, what happened)."""
    cur = runtime_store.current(runtime)
    if first and cur:
        return True, False, _("{runtime}: checked copy {version} in place", runtime=runtime, version=cur.version)
    if cur is None and not runtime_ports.login_chosen(runtime):   # nothing to check it with: off until the owner chooses, not a failure
        _quiet(runtime, "latest", "install", "checks", "held")
        return True, False, _("{runtime}: {why}", runtime=runtime, why=runtime_ports.login_missing(runtime))
    try:
        latest = mod.latest()
    except RuntimeError as e:
        alert.once(f"runtime-latest-{runtime}", [_("{runtime}: the newest version can't be told, so none is checked: "
                                                   "{error}", runtime=runtime, error=e)],
                   _("{runtime}: back to normal ({what})", runtime=runtime, what="latest"), ids=["latest"])
        return cur is not None, False, _("{runtime}: the newest version can't be told: {error}", runtime=runtime, error=e)
    _quiet(runtime, "latest")
    held = _held(runtime)
    skip = runtime_store.rolled_back_from(runtime)
    if cur and (not newer(latest, cur.version) or (skip and not newer(latest, skip))):
        # nothing newer than what runs (or than the version rolled back from): whatever was held back has passed
        if held:
            _set_held(runtime, None)
        _quiet(runtime, "held", "install", "checks")
        return True, False, ""
    try:
        exe = runtime_store.install(runtime, latest, mod)
    except RuntimeError as e:
        alert.once(f"runtime-install-{runtime}", [_("{runtime} {version} could not be installed: {error}", runtime=runtime,
                                                    version=latest, error=e)],
                   _("{runtime}: installing works again", runtime=runtime), ids=["install"])
        return cur is not None, False, _("{runtime} {version}: not installed: {error}", runtime=runtime, version=latest, error=e)
    _quiet(runtime, "install")
    try:
        doc = conformance.run(runtime, str(exe))
    except RuntimeError as e:
        alert.once(f"runtime-checks-{runtime}", [_("{runtime} {version}: the checks could not run, so it isn't promoted: "
                                                   "{error}", runtime=runtime, version=latest, error=e)],
                   _("{runtime}: back to normal ({what})", runtime=runtime, what="checks"), ids=["checks"])
        return cur is not None, False, _("{runtime} {version}: the checks could not run: {error}", runtime=runtime,
                                         version=latest, error=e)
    _quiet(runtime, "checks")
    result = conformance.record(doc)
    why = promotable(doc, mod)
    if why is None:
        try:   # what is promoted is what was checked: the same digest, or nothing
            runtime_store.promote(runtime, latest, str(result), expect=doc.get("digest"))
        except RuntimeError as e:
            alert.once(f"runtime-checks-{runtime}", [str(e)], _("{runtime}: back to normal ({what})", runtime=runtime,
                                                                 what="checks"), ids=["promote"])
            return cur is not None, False, _("{runtime} {version}: not promoted: {error}", runtime=runtime,
                                             version=latest, error=e)
        _set_held(runtime, None)
        alert.once(f"runtime-held-{runtime}", [], _("{runtime} {version} passed its checks and runs the platform's work",
                                                    runtime=runtime, version=latest))
        return True, True, _("{runtime}: {old} → {new}, checked and promoted", runtime=runtime,
                             old=cur.version if cur else _("none"), new=latest)
    since = held.get("since") if held.get("version") else None
    since = since or datetime.date.today().isoformat()
    _set_held(runtime, {"version": latest, "since": since})
    lines, ids = _problems(doc)
    days = (datetime.date.today() - datetime.date.fromisoformat(since)).days
    if days >= ESCALATE_DAYS:
        lines.append(_("{runtime} has been held back at {version} since {since}", runtime=runtime,
                       version=cur.version if cur else _("none"), since=since))
        ids.append(f"held-since:{since}")
    alert.once(f"runtime-held-{runtime}", lines or [why], _("{runtime}: no version is held back now", runtime=runtime),
               ids=ids or [f"held:{why}"])
    return cur is not None, False, _("{runtime} {version}: held back ({why}); {current} stays", runtime=runtime, version=latest,
                                     why=why, current=cur.version if cur else _("no checked copy"))


def daily(runtime: str) -> str:
    cur = runtime_store.current(runtime)
    if cur is None:
        return ""
    only = [c.name for c in conformance.checks(runtime) if c.name in DAILY]
    try:
        doc = conformance.run(runtime, str(cur.exe), only or None)
    except RuntimeError as e:
        return _("{runtime}: the daily checks could not run: {error}", runtime=runtime, error=e)
    lines, ids = _problems(doc)
    alert.once(f"runtime-daily-{runtime}", lines, _("{runtime} {version} passes its daily checks again", runtime=runtime,
                                                     version=cur.version), ids=ids)
    return _("{runtime} {version}: daily checks {verdict}", runtime=runtime, version=cur.version,
             verdict=conformance.verdict(doc))


def branch(runtime: str, failed_too: bool = True) -> str:
    """_branch, one process at a time: the nightly job and a branch call ask for the same checks."""
    with open(hubconf.STATE / f"branch-checks-{runtime}.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return _branch(runtime, failed_too)


def failed(runtime: str, exe) -> bool:
    """Whether a check without which no branch call runs has failed on this binary and this very code."""
    code = conformance.code_digest(runtime)
    got = conformance.digest_result(runtime, conformance.binary_digest_cached(exe), code)
    return any((e := got.get(c.name) or {}).get("state") == "fail" and e.get("code") == code
               for c in conformance.checks(runtime) if c.holds == runtime_ports.HOLDS_BRANCH)


def _branch(runtime: str, failed_too: bool) -> str:
    """While a project declares a branch call: the runtime's checks that hold branch calls only and lack a recorded pass
    for the checked copy's binary on the platform's code as it is now are run on it and recorded by its digest (the
    adapter runs a branch call, and opens what such a pass opens, only past one; docs/design/delegated-branches.md D2).
    A merge changing the code they rest on: the next branch call runs them again (--branch), or the next night.
    failed_too: a check that failed on this very code is tried again (the nightly job), not for every call that asks."""
    names = conformance.branch_checks(runtime)
    cur = runtime_store.current(runtime)
    if not names or cur is None or not runtime_ports.branch_calls_on():
        return ""
    key, ok = f"runtime-branch-{runtime}", _("{runtime} {version} passes its branch-call checks again", runtime=runtime,
                                             version=cur.version)
    gaps, why = conformance.passed_by_digest(runtime, cur.exe, names)
    if why:
        line = _("{runtime}: the branch-call checks can't be told: {error}", runtime=runtime, error=why)
        alert.once(key, [line], ok, ids=["unreadable"])
        return line
    if not gaps or not failed_too and failed(runtime, cur.exe):
        return ""
    try:
        doc = conformance.run(runtime, str(cur.exe), only=gaps, named=gaps)
        if doc.get("code", now := conformance.code_digest(runtime)) != now:   # which code each check ran on can't be told
            raise RuntimeError(_("the platform's code changed while they ran"))
        conformance.record_digest(doc)
    except Exception as e:   # said and alerted: no branch call runs until they pass, and the owner must hear why
        line = _("{runtime}: the branch-call checks could not run: {error}", runtime=runtime, error=e)
        alert.once(key, [line], ok, ids=[type(e).__name__])
        return line
    lines, ids = _problems({**doc, "checks": {n: c for n, c in doc["checks"].items() if n in gaps}})
    alert.once(key, lines, ok, ids=ids)
    return _("{runtime} {version}: branch-call checks {verdict}", runtime=runtime, version=cur.version,
             verdict=conformance.verdict(doc))


def raise_user_copy(runtime: str, mod) -> str:
    """Section 8: the user's own copy up to the promoted version, never down."""
    cur = runtime_store.current(runtime)
    find, put = getattr(mod, "user_copy", None), getattr(mod, "install_global", None)
    if cur is None or not callable(find) or not callable(put):
        return ""
    exe = find()
    if exe is None:   # no copy of the user's (no nvm, or none installed): not the platform's to make
        return ""
    have = mod.version_of(exe)
    if have and not newer(cur.version, have):
        return ""
    try:
        put(cur.version)
    except RuntimeError as e:
        alert.once(f"runtime-user-copy-{runtime}", [_("your own {runtime} could not be raised to {version}: {error}",
                                                      runtime=runtime, version=cur.version, error=e)],
                   _("your own {runtime} is up to date again", runtime=runtime), ids=[f"user-copy:{e}"])
        return _("{runtime}: your own copy not raised: {error}", runtime=runtime, error=e)
    alert.once(f"runtime-user-copy-{runtime}", [], _("your own {runtime} is up to date again", runtime=runtime))
    return _("{runtime}: your own copy {old} → {new}", runtime=runtime, old=have or _("none"), new=cur.version)


def main(argv: list[str]) -> int:
    if argv in (["-h"], ["--help"]):
        print(usage())
        return 0
    if not hubconf.known_args(argv, {"--first", "--branch"}, {"--runtime"}) or "--branch" in argv and ("--first" in argv or "--runtime" not in argv):
        print(usage(), file=sys.stderr)
        return 2
    if hubconf.worktree_lookup():
        print(_("update-runtimes: {root} is a linked worktree of the hub; the store is changed only from the main "
                "checkout ({main})", root=hubconf.ROOT, main=hubconf.MAIN), file=sys.stderr)
        return 1
    first = "--first" in argv
    only = argv[argv.index("--runtime") + 1] if "--runtime" in argv else None
    if "--branch" in argv:
        if only not in in_use():
            print(_("{runtime}: not a runtime the platform uses with a distribution port", runtime=only), file=sys.stderr)
            return 1
        print(branch(only, failed_too=False))
        return 0
    if not first:   # update-claude's alerts, retired with it (11-14): resolved once if one was left open
        for key in ("claude-version", "claude-restricted", "claude-git-filter"):
            alert.once(key, [], _("{what}: now checked by brunna/update-runtimes", what=key))
    ok, used = True, in_use()
    for runtime in runtime_ports.RUNTIMES:   # one the platform no longer runs work on: what it alerted ends (review 2, 3)
        if runtime not in used and "distribution" in runtime_ports.capabilities(runtime) and (not only or runtime == only):
            for what in ("held", "daily", "install", "checks", "latest", "job", "user-copy", "branch"):
                alert.once(f"runtime-{what}-{runtime}", [], _("{runtime}: back to normal ({what})", runtime=runtime,
                                                               what=what))
    if only and only not in used:
        print(_("{runtime}: not a runtime the platform uses with a distribution port", runtime=only), file=sys.stderr)
        return 1
    for runtime in used:
        if only and runtime != only:
            continue
        mod = runtime_ports._module(runtime)
        try:
            had, promoted, said = first_or_new(runtime, mod, first)
            ok = ok and had
            for line in (said, "" if first or promoted or not had else daily(runtime),
                         "" if first or not had else branch(runtime),
                         "" if first else raise_user_copy(runtime, mod)):
                if line:
                    print(line)
            if not first:
                gone = runtime_store.prune(runtime)
                if gone:
                    print(_("{runtime}: removed {versions}", runtime=runtime, versions=", ".join(gone)))
        except Exception as e:   # one runtime's breakage never stops the others; said, and alerted
            ok = False
            alert.once(f"runtime-job-{runtime}", [_("{runtime}: update-runtimes broke: {error}", runtime=runtime,
                                                    error=type(e).__name__)],
                       _("{runtime}: back to normal ({what})", runtime=runtime, what="job"), ids=[type(e).__name__])
            print(_("{runtime}: update-runtimes broke: {error}", runtime=runtime, error=repr(e)), file=sys.stderr)
        else:
            alert.once(f"runtime-job-{runtime}", [], _("{runtime}: back to normal ({what})", runtime=runtime, what="job"))
    if not first and runtime_ports.git_platform_on():   # a new version on the machine (its own, or one it raised the
        import git_rebuild                               # user's copy to): its fence checks now, not in an hour, for
        rts = [r for r in runtime_ports.switch_runtimes() if not only or r == only]   # every runtime sessions may use
        ok = (git_rebuild.checks_command(rts) == 0 if rts else True) and ok
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
