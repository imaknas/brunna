#!/bin/sh -c exec${IFS}"${0%/*}/py"${IFS}"$0"${IFS}"$@"
"""A project's own service, run from a prepared copy (docs/design/own-service-copies.md).

A project whose provides item for its service says `copies: true` has its service run from a copy of its main branch's
commit, in which the manifest's setup has passed and the MCP server has started once; until the next version's copy is
as far, the one before keeps serving. Everything else keeps running from the project's live folder.

  <services_root>/.copies/<name>/     (no sandboxed project reads the services root)
    <commit>/          the code, read-only, and what its setup made (<commit>-2 and so on: made again with --again)
    ready/<copy>       written last: only a copy named here is finished
    inuse/<copy>       held (shared) by every server and CLI run in it; a held copy is never removed
    current.json       {commit, copy, previous, at}: the copy served, and the one before
    failed.json        {commit, why, at, tries, told, waits?}: the main branch's commit whose copy couldn't be made
    build.lock, build.log

  service_copies.py --all                    the platform job brunna/service-copies
  service_copies.py prepare <name> [--again]  one service (brunna service prepare; merge-branch starts it): --again makes
                                             a new copy now, of a failed commit or of the one served (what
                                             it uses outside its folder, an interpreter for one, may be gone)
"""
from __future__ import annotations

import contextlib
import datetime
import fcntl
import json
import os
import pathlib
import shutil
import signal
import stat
import subprocess
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import hubconf  # noqa: E402
import i18n  # noqa: E402
import installed_services as svc  # noqa: E402

_ = i18n.domain(__file__)

SETUP_S = 1800            # every setup command together
FIRST_START_S = 60.0      # a new environment's first start, nothing of it in the disk's cache yet
FREE_MIN = 10 << 30       # under this, no copy is made
TRIES, SOON_S, LATER_S = 3, 3600, 86400   # a failed commit: tried again hourly up to TRIES, then daily
LOG_TAIL = 1500


class Failed(Exception):
    """This commit's copy can't be made: recorded, and the project told."""


class Waiting(Failed):
    """Its interface isn't the one the registry provides: tried again when the registry's is another."""


class NotNow(Exception):
    """Nothing of the commit's: no copy is made now, and it isn't counted against it; the platform's job fails."""


def root() -> pathlib.Path:
    return svc.root() / ".copies"


def base(name: str) -> pathlib.Path:
    return root() / name


def wanted(doc) -> bool:
    """Whether a registry entry says its service runs from prepared copies (never a sandboxed project's)."""
    import service_index
    if not isinstance(doc, dict) or (doc.get("enforce") or {}).get("sandbox") is True:
        return False
    return (service_index.declared(doc) or {}).get("copies") is True


def _json(path: pathlib.Path) -> dict:
    try:
        d = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def _write(path: pathlib.Path, d: dict) -> None:
    """In one step: a reader sees the old file or the new one. The preparer's lock makes this its only writer."""
    tmp = path.with_name(f".{path.name}.new")
    tmp.write_text(json.dumps(d, ensure_ascii=False))
    os.replace(tmp, path)


def _finished(name: str, copy) -> bool:
    return isinstance(copy, str) and bool(svc.COPY.match(copy)) and (base(name) / "ready" / copy).is_file() \
        and (base(name) / copy).is_dir()


def _number(copy: str) -> int:
    return int(copy[41:] or 1)


def _ready(name: str, commit: str) -> str | None:
    """The newest finished copy of this commit."""
    got = [d.name for d in base(name).iterdir() if d.name[:40] == commit and _finished(name, d.name)]
    return max(got, key=_number, default=None)


def current(name: str, doc: dict) -> tuple[str, pathlib.Path] | None:
    """(copy, folder) of the copy the service runs from, or None: it runs from its live folder."""
    if not wanted(doc):
        return None
    copy = _json(base(name) / "current.json").get("copy")
    return (copy, base(name) / copy) if _finished(name, copy) else None


def version_of(copy: str) -> str:
    return f"copy-{copy}"


def hold(name: str, copy: str) -> int | None:
    return svc.hold(name, copy, base(name))


def status(name: str) -> str | None:
    """One line on a version that isn't served because its copy couldn't be made."""
    f = _json(base(name) / "failed.json")
    if not f.get("commit"):
        return None
    return _("version {commit} isn't served since {at}: {why} (tried {n} {n:time|times}; log: {log})",
             commit=str(f["commit"])[:12], at=str(f.get("at"))[:16], why=f.get("why"), n=int(f.get("tries") or 1),
             log=base(name) / "build.log")


# ---------- removing ----------
def _remove(path: pathlib.Path) -> None:
    """A copy, whose folders were made read-only; links are removed, never followed."""
    if path.is_symlink() or not path.is_dir():
        with contextlib.suppress(FileNotFoundError):
            path.unlink()
        return
    os.chmod(path, 0o700)
    for d, dirs, _files in os.walk(path):   # top down: each folder is opened up before it is entered
        for x in dirs:
            p = os.path.join(d, x)
            if not os.path.islink(p):
                os.chmod(p, 0o700)
    shutil.rmtree(path)


def _drop(name: str, copy: str) -> None:
    """The marker first, so that a removal cut short leaves nothing that looks finished."""
    with contextlib.suppress(FileNotFoundError):
        (base(name) / "ready" / copy).unlink()
    _remove(base(name) / copy)


def _prune(name: str, keep: set) -> None:
    for d in list(base(name).iterdir()):
        if svc.COPY.match(d.name) and d.name not in keep and svc.unused(name, d.name, base(name)):
            _drop(name, d.name)


# ---------- preparing ----------
@contextlib.contextmanager
def _building(name: str):
    """The one preparer of this service: its lock's descriptor, or None when another holds it. The setup inherits the
    descriptor, so a preparer killed outright leaves the lock held until its setup has ended too."""
    for d in (base(name), base(name) / "ready"):
        d.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(base(name) / "build.lock", os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield None
        else:
            try:
                yield fd
            finally:   # by name: a process its setup left running may still hold a copy of the descriptor
                fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _kill(p: subprocess.Popen) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(p.pid, signal.SIGKILL)
    p.wait()


def _setup(commands: list[str], folder: pathlib.Path, env: dict, log, lock: int) -> None:
    end = time.monotonic() + SETUP_S
    for c in commands:
        log.write(f"$ {c}\n".encode())
        log.flush()
        p = subprocess.Popen(["/bin/sh", "-c", c], cwd=folder, env=env, stdin=subprocess.DEVNULL, stdout=log,
                             stderr=log, start_new_session=True, pass_fds=(lock,))
        try:
            rc = p.wait(timeout=max(1.0, end - time.monotonic()))
        except subprocess.TimeoutExpired:
            raise Failed(_("setup took longer than {m} minutes", m=SETUP_S // 60)) from None
        finally:
            _kill(p)   # whatever it left in the background too: nothing writes a finished copy
        if rc:
            raise Failed(_("setup failed ({cmd}, exit {code})", cmd=c, code=rc))


def _read_only(folder: pathlib.Path, files) -> None:
    """What was exported, and the folders it is in. Never what setup made (an installer may hard-link its cache there),
    nor through a link."""
    dirs = {folder}
    for rel in files:
        p = folder / rel
        try:
            st = os.lstat(p)
        except OSError:
            continue   # setup removed it
        up = [d for d in p.parents if d == folder or folder in d.parents]
        if any(d.is_symlink() for d in up if d != folder):
            continue
        dirs.update(up)
        if stat.S_ISREG(st.st_mode) and st.st_nlink == 1:
            os.chmod(p, stat.S_IMODE(st.st_mode) & ~0o222)
    for d in sorted(dirs, key=lambda d: len(d.parts), reverse=True):
        os.chmod(d, stat.S_IMODE(os.lstat(d).st_mode) & ~0o222)


def _start_once(s, log) -> None:
    """Its MCP server answers, as a session starts it: once with time to load a new environment, once within START_S."""
    import mcp_relay
    import service_index
    import service_tools
    for limit in (FIRST_START_S, service_tools.START_S):
        argv, cwd, env = service_index.launch(s, "owner", s.mcp)
        child = mcp_relay.Child(s.name, argv, cwd, env, base(s.name) / "start.log")
        try:
            child.start()
            child.handshake(limit)
        except Exception as e:   # noqa: BLE001 (whatever it is, this version doesn't serve)
            log.write(f"start: {e}\n".encode())
            with contextlib.suppress(OSError):
                log.write((base(s.name) / "start.log").read_bytes()[-LOG_TAIL:])
            raise Failed(_("its MCP server doesn't start ({why})", why=e)) from None
        finally:
            child.stop()


def _make(name: str, doc: dict, ws: pathlib.Path, commit: str, lock: int) -> str:
    """A finished copy of the commit, made beside any it has."""
    import project_git
    import service_index
    import service_manifest
    copy = commit
    while _finished(name, copy):
        copy = f"{commit}-{_number(copy) + 1}"
    folder = base(name) / copy
    if shutil.disk_usage(base(name)).free < FREE_MIN:
        raise NotNow(_("{service}: under {gb} GB free, its new version isn't prepared", service=name, gb=FREE_MIN >> 30))
    _drop(name, copy)   # left by a run that was stopped
    folder.mkdir(mode=0o700)
    with open(base(name) / "build.log", "wb") as log:
        try:
            try:
                got = project_git.data(name, ws, "export", str(ws), commit, str(folder), timeout=600)
            except project_git.Unavailable as e:
                raise Failed(_("its code can't be exported ({why})", why=e)) from None
            m, errs = service_manifest.check(folder)
            if errs or not isinstance(m, dict) or m.get("name") != name:
                raise Failed(_("its manifest isn't valid: {why}", why="; ".join(errs) or f"name: {(m or {}).get('name')}"))
            offer = service_index.declared(doc) or {}
            if str(offer.get("v")) != str(m["interface"]):
                raise Waiting(_("it is at interface {have} and the registry entry's provides says v: {want}; it is "
                                "prepared once they agree", have=m["interface"], want=offer.get("v")))
            env = {**service_index.platform_env(), svc.FOLDER_ENV: str(ws)}
            _setup(list(m.get("setup") or []), folder, env, log, lock)
            _read_only(folder, got["manifest"])
            s = service_index.of_folder(name, doc, folder, ws, copy)
            if s is None:
                raise Failed(_("its manifest isn't valid: {why}", why="mcp.run"))
            _start_once(s, log)
        except BaseException:
            _drop(name, copy)
            raise
    (base(name) / "ready" / copy).touch(mode=0o600)
    return copy


def _tell(name: str, commit: str, why: str) -> bool:
    """The project's letter, once per commit."""
    import alert
    try:
        tail = (base(name) / "build.log").read_bytes()[-LOG_TAIL:].decode(errors="replace").strip()
    except OSError:
        tail = ""
    return alert._hubbus(
        "send", "--from", hubconf.hub_project(), "--to", name, "--type", "request", "--id",
        f"service-copy-{name}-{commit[:12]}", "--text",
        _("Your service's version {commit} can't be prepared, so the version before keeps serving: {why}.\n\nThe platform "
          "tries it again by itself; after a fix, merge it (a new commit is prepared at once), or run `brunna service "
          "prepare {name} --again`. The whole log: {log}\n\nIts end:\n{tail}", commit=commit[:12], why=why, name=name,
          log=base(name) / "build.log", tail=tail))


def _due(failed: dict, commit: str, provides=None) -> bool:
    if failed.get("commit") != commit:
        return True
    if "waits" in failed:
        return failed["waits"] != str(provides)
    try:
        since = time.time() - datetime.datetime.fromisoformat(failed["at"]).timestamp()
    except (KeyError, TypeError, ValueError):
        return True
    return since < 0 or since >= (SOON_S if int(failed.get("tries") or 1) < TRIES else LATER_S)


def _record(name: str, commit: str, e: Failed, failed: dict, provides) -> None:
    """The main branch's commit isn't served, and why; its project told once."""
    same = failed.get("commit") == commit
    rec = {"commit": commit, "why": str(e), "at": datetime.datetime.now().isoformat(timespec="seconds"),
           "tries": int(failed.get("tries") or 1) + 1 if same else 1, "told": bool(same and failed.get("told"))}
    if isinstance(e, Waiting):
        rec["waits"] = str(provides)
    rec["told"] = rec["told"] or _tell(name, commit, str(e))
    _write(base(name) / "failed.json", rec)


def prepare(name: str, doc: dict, again: bool = False) -> str:
    """The main branch's commit prepared and made current, unless it is already; what was done, in a line. Raises
    Failed (recorded, the project told) or NotNow."""
    import project_git
    import service_index
    ws = hubconf.path((doc.get("paths") or {}).get("workspace"))
    provides = (service_index.declared(doc) or {}).get("v")
    if not ws or not ws.is_dir():
        raise NotNow(_("{service}: its folder isn't there", service=name))
    with _building(name) as lock:
        if lock is None:
            return _("{service}: being prepared already", service=name)
        while True:
            try:
                commit = project_git.data(name, ws, "rev", str(ws), "--base", timeout=60)["commit"]
            except (project_git.Unavailable, KeyError, TypeError) as e:
                raise NotNow(_("{service}: its main branch can't be read ({why})", service=name, why=e)) from None
            if not svc.COMMIT.match(str(commit)):
                raise NotNow(_("{service}: its main branch can't be read ({why})", service=name, why=f"commit {commit}"))
            now, failed = _json(base(name) / "current.json"), _json(base(name) / "failed.json")
            served = now.get("commit") == commit and _finished(name, now.get("copy"))
            if served and not again:
                if service_index.of_folder(name, doc, base(name) / now["copy"], ws) is None:
                    # a newer platform refuses its manifest: no session can start it, and its project must know
                    if not _due(failed, commit):
                        return _("{service}: {why}", service=name, why=status(name))
                    e = Failed(_("its manifest isn't valid: {why}", why="`brunna service check`"))
                    _record(name, commit, e, failed, provides)
                    raise e
                with contextlib.suppress(FileNotFoundError):
                    (base(name) / "failed.json").unlink()
                _prune(name, {now["copy"], now.get("previous")})
                return _("{service}: version {commit} is the one served", service=name, commit=commit[:12])
            copy = None if again else _ready(name, commit)
            if copy is None:
                if not again and not _due(failed, commit, provides):
                    return _("{service}: {why}", service=name, why=status(name))
                again = False
                try:
                    copy = _make(name, doc, ws, commit, lock)
                except Failed as e:
                    if not served:   # else the copy served goes on: whoever asked for another is told by this
                        _record(name, commit, e, failed, provides)
                    raise
            _write(base(name) / "current.json",
                   {"commit": commit, "copy": copy,
                    "previous": now.get("copy") if now.get("copy") != copy else now.get("previous"),
                    "at": datetime.datetime.now().isoformat(timespec="seconds")})
            # once more round: the main branch may have moved meanwhile, and whoever moved it found the lock held


def _registry() -> dict | None:
    """The registry as its index says, whole; None when it can't be read (never hubconf.projects()'s fallback, whose
    entries carry no provides: every copy would look unwanted)."""
    try:
        got = json.loads(hubconf.REGISTRY_INDEX.read_text())["projects"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return got if isinstance(got, dict) else None


def start(name: str, doc) -> None:
    """prepare in a process of its own, never waited for (merge-branch, after main moved). Not from inside a sandbox: its
    limits would fail the version; the platform's job takes it."""
    try:
        if not wanted(doc):
            return
        import isolation
        if isolation.confined_now():
            return
        import service_index
        subprocess.Popen([*hubconf.launch(hubconf.ROOT / "bin" / "service_copies.py"), "prepare", name],
                         cwd=pathlib.Path.home(), env=service_index.platform_env(), start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:   # noqa: BLE001 (the job takes it within 15 minutes: never in the way of a merge)
        pass


def run_all() -> int:
    projects = _registry()
    if projects is None:
        print(_("the registry's index can't be read: nothing done"), file=sys.stderr)
        return 1
    rc = 0
    for name, doc in sorted(projects.items()):
        if not wanted(doc):
            continue
        try:
            print(prepare(name, doc))
        except Failed as e:   # its project was told; no alert for the owner
            print(f"⚠️ {name}: {e}")
        except NotNow as e:
            print(f"⚠️ {e}")
            rc = 1
        except Exception as e:   # noqa: BLE001 (one service never stops the others)
            print(f"⚠️ {name}: {type(e).__name__}: {e}", file=sys.stderr)
            rc = 1
    for d in root().iterdir() if root().is_dir() else ():   # no longer run from copies, or no longer here
        if d.is_dir() and not d.is_symlink() and not wanted(projects.get(d.name)):
            with _building(d.name) as lock:
                if lock is None:
                    continue
                _prune(d.name, set())
                if not any(svc.COPY.match(x.name) for x in d.iterdir()):
                    _remove(d)
    return rc


def _on_term(signum, frame):
    raise SystemExit(128 + signum)   # the finally blocks end the setup and remove the unfinished copy


def main(argv: list[str]) -> int:
    signal.signal(signal.SIGTERM, _on_term)
    signal.signal(signal.SIGHUP, _on_term)
    if argv == ["--all"]:
        return run_all()
    again = "--again" in argv
    rest = [a for a in argv if a != "--again"]
    if len(rest) != 2 or rest[0] != "prepare":
        print(_("usage: service_copies.py --all | prepare <service> [--again]"), file=sys.stderr)
        return 2
    import isolation
    if isolation.confined_now():
        print(_("not from inside a sandbox: the platform prepares it within 15 minutes of its merge"), file=sys.stderr)
        return 1
    doc = (_registry() or {}).get(rest[1])
    if not wanted(doc):
        print(_("{service} isn't a project's service that runs from prepared copies (provides: copies: true)",
                service=rest[1]), file=sys.stderr)
        return 1
    try:
        print(prepare(rest[1], doc, again))
    except (Failed, NotNow) as e:
        print(f"✗ {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
