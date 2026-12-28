#!/bin/sh -c exec${IFS}"${0%/*}/py"${IFS}"$0"${IFS}"$@"
"""A project's packages for its branch calls (docs/design/delegated-branches.md, "The project's packages in an export"):
fetched once by the project's own test_setup command, then lent offline to each run as a copy of its own.

  declared(project)              the command, from the registry (for the hub, main's tree), never from a call's base
  prepare(project, repo, say, commit) → Setup   run it on an export of main (or of commit, the one the call began with),
                                 or find what an earlier call prepared; the call keeps what it returns for its whole life
  hold(project, name) → fd       shared lock: a held folder is never pruned
  lay(project, setup, tmp)       the copy in a graded tier's temp folder, where the tier's own uv works offline
  ready(project, setup, x)       the copy for the agent's shell and its baseline, with the environment built in it
  drop(tmp)                      both gone again, before the run's result is read

  <user cache>/<product>/test-setup/<project>/
    <key>-<nonce>/   the tools' caches (policy.CACHE_ENV) and bin/ (uv); complete once it has this name
    .part-<nonce>/   being made; removed by the next build when its own was stopped
    inuse/<name>     held (shared) by every call using it
    build.lock, build.log

Nothing a run writes gets here: no run's profile reads the folder, and a copy is a clone, never a hard link.
"""
from __future__ import annotations

import contextlib
import ctypes
import errno
import fcntl
import hashlib
import inspect
import json
import os
import pathlib
import platform
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import time
from typing import NamedTuple

BIN = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(BIN))
import delegate  # noqa: E402
import hubconf  # noqa: E402
import i18n  # noqa: E402
import isolation  # noqa: E402
import names  # noqa: E402
import policy  # noqa: E402
import proc_tree  # noqa: E402

_ = i18n.domain(__file__)

FORMAT = 1
SETUP_S = 1800            # the command, and the wait for another call's build
FREE_MIN = 10 << 30       # under this, nothing is prepared
BUILD_S = 600             # the environment built offline for one run
KEEP = 2                  # the newest kept per project, and any a call holds
LOG_TAIL = 600
# the tracked files that say which packages a project has, wherever they are in it, beside any the command names: another
# content, another setup
INPUTS = re.compile(r"pyproject\.toml|uv\.lock|uv\.toml|\.python-versions?|setup\.(?:py|cfg)|requirements.*\.(?:txt|in)")


class Setup(NamedTuple):
    """What a call's runs are lent. name None: nothing could be prepared, why says (its runs go on without, and no
    outcome of theirs is kept for another call)."""
    name: str | None
    commit: str | None = None
    why: str | None = None
    command: str | None = None   # as it was when the call began, whatever the registry says since


class Failed(Exception):
    """The packages can't be prepared; why."""


def declared(project: str) -> str | None:
    import registry
    got = (registry.refresh()["projects"].get(project) or {}).get("test_setup")
    return got if isinstance(got, str) and got.strip() else None


def root(project: str) -> pathlib.Path:
    return hubconf.test_setup_base() / project


def _uv() -> pathlib.Path:
    found = shutil.which("uv", path=f"{os.environ.get('PATH', '')}:{hubconf.LAUNCHD_PATH}")
    if not found:
        raise Failed(_("uv isn't installed on this machine"))
    return pathlib.Path(found).resolve()


def _key(command: str, tree: dict, uv: pathlib.Path) -> str:
    try:
        named = {w.removeprefix("./") for w in shlex.split(command)}
    except ValueError:
        named = set()
    inputs = sorted((p, sig) for p, sig in tree.items() if p in named or INPUTS.fullmatch(p.rsplit("/", 1)[-1]))
    blob = [FORMAT, command, inputs, hashlib.sha256(uv.read_bytes()).hexdigest(), platform.system(),
            platform.machine(), platform.release()]
    return hashlib.sha256(json.dumps(blob).encode()).hexdigest()[:32]


def _names(project: str) -> list[str]:
    """The finished ones, newest first."""
    try:
        got = [p for p in root(project).iterdir() if p.is_dir() and not p.is_symlink()
               and not p.name.startswith(".") and p.name != "inuse"]
    except OSError:
        return []
    return [p.name for p in sorted(got, key=lambda p: p.stat().st_mtime, reverse=True)]


def _find(project: str, key: str) -> str | None:
    return next((n for n in _names(project) if n.startswith(f"{key}-")), None)


def hold(project: str, name: str) -> int | None:
    """A shared lock on a finished folder (the descriptor, kept open while it is used), or None when it is gone."""
    d = root(project) / "inuse"
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(d / name, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:   # being pruned
        os.close(fd)
        return None
    if (root(project) / name).is_dir():
        return fd
    os.close(fd)
    return None


def _prune(project: str, keep: int = KEEP) -> None:
    """Under the build lock: all but the newest keep that no call holds, and what a stopped build left."""
    top = root(project)
    for p in top.glob(".part-*"):
        shutil.rmtree(p, ignore_errors=True)
    for name in _names(project)[keep:]:
        fd = os.open(top / "inuse" / name, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            continue
        else:   # renamed first: a removal that is stopped leaves no half of it under a finished name
            gone = top / f".part-{secrets.token_hex(4)}"
            with contextlib.suppress(OSError):
                os.rename(top / name, gone)
            shutil.rmtree(gone, ignore_errors=True)
            with contextlib.suppress(OSError):
                os.unlink(top / "inuse" / name)
        finally:
            os.close(fd)


@contextlib.contextmanager
def _building(project: str):
    """The project's one build at a time. The setup inherits the descriptor, so a chain killed outright leaves the lock
    held until its setup has ended too."""
    top = root(project)
    (top / "inuse").mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(top / "build.lock", os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        end = time.monotonic() + SETUP_S
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > end:
                    raise Failed(_("another call has been preparing them for over {minutes} minutes",
                                   minutes=SETUP_S // 60)) from None
                time.sleep(1)
        try:
            yield fd
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _env(part: pathlib.Path, uv: pathlib.Path, tmp: pathlib.Path) -> dict:
    """The setup's environment: the user's, as the merge gate's tests run (main's code, the same trust), its caches in
    the new folder, and its own virtual environment thrown away with the export."""
    keep = {k: v for k, v in os.environ.items() if k in ("HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "SHELL")}
    return {**keep, "PATH": f"{uv.parent}:{hubconf.LAUNCHD_PATH}:/usr/sbin:/sbin", "TMPDIR": str(tmp),
            **{k: str(part / v) for k, v in policy.CACHE_ENV.items()},
            "UV_PROJECT_ENVIRONMENT": str(tmp / policy.SETUP_VENV), "UV_PYTHON_PREFERENCE": "only-managed"}


def _relink(real, spent=()):
    # self-contained: also run as text inside a sandbox (ready). Absolute links inside real made relative, uv's empty .git
    # markers gone, and the folders spent (names under real) removed
    import os
    import shutil
    for name in spent:
        shutil.rmtree(os.path.join(real, name), ignore_errors=True)
    for d, dirs, files in os.walk(real):
        for n in [*dirs, *files]:
            p = os.path.join(d, n)
            if os.path.islink(p):
                to = os.readlink(p)
                if os.path.isabs(to):
                    full = os.path.join(os.path.realpath(os.path.dirname(to)), os.path.basename(to))
                    if full.startswith(real + os.sep):
                        os.unlink(p)
                        os.symlink(os.path.relpath(full, d), p)
            elif n == ".git" and os.path.isfile(p) and os.path.getsize(p) == 0:
                os.unlink(p)


def _portable(part: pathlib.Path) -> None:
    """The prepared folder (main's own command wrote it) made fit to be cloned anywhere, and to pass the scan an export's
    temp folder gets (delegate.findings). A link out of it, or a real repo, refuses it."""
    real = os.path.realpath(part)
    _relink(real)
    if (bad := delegate.problems(real)):
        raise Failed(_("what was fetched can't be lent: {what}", what="; ".join(bad[:5])))


def _build(project: str, command: str, key: str, x, uv: pathlib.Path, lock: int) -> str:
    top = root(project)
    _prune(project, KEEP - 1)   # the new one is the last of KEEP
    if shutil.disk_usage(top).free < FREE_MIN:
        raise Failed(_("under {gb} GB free on the disk", gb=FREE_MIN >> 30))
    nonce = secrets.token_hex(4)
    part = top / f".part-{nonce}"
    part.mkdir(mode=0o700)
    log = top / "build.log"
    try:
        with open(log, "wb") as out:
            out.write(f"$ {command}\n".encode())
            out.flush()
            p = subprocess.Popen(["/bin/sh", "-c", command], cwd=x.path, env=_env(part, uv, x.tmp),
                                 stdin=subprocess.DEVNULL, stdout=out, stderr=out, start_new_session=True,
                                 pass_fds=(lock,))
            try:
                rc = p.wait(timeout=SETUP_S)
            except subprocess.TimeoutExpired:
                rc = None
            finally:   # nothing of it still writes once the folder has its name
                proc_tree.stop(p, grace=2)
                p.wait()
                proc_tree.sweep(x.path.parent)
        if rc is None:
            raise Failed(_("it took over {minutes} minutes", minutes=SETUP_S // 60))
        if rc:
            tail = log.read_bytes()[-LOG_TAIL:].decode(errors="replace").strip()
            raise Failed(_("`{command}` failed ({rc}): {tail}", command=command, rc=rc, tail=tail))
        (part / "bin").mkdir(exist_ok=True)
        shutil.copy2(uv, part / "bin" / "uv")
        _portable(part)
        name = f"{key}-{nonce}"
        os.rename(part, top / name)
        os.utime(top / name)
        return name
    except BaseException:
        shutil.rmtree(part, ignore_errors=True)
        raise


def prepare(project: str, repo, say=lambda _t: None, commit: str | None = None,
            command: str | None = None) -> Setup | None:
    """What this call's runs are lent, or None when the project declares no test_setup. Never raises: what can't be
    prepared is a Setup that says why. commit, command: what an earlier start of the call took (its folder is gone)."""
    try:
        if not (command := command or declared(project)):
            return None
        import project_git
        if commit is None:
            try:
                commit = project_git.data(project, repo, "rev", str(repo), "--base", timeout=60)["commit"]
            except (project_git.Unavailable, KeyError, TypeError) as e:
                raise Failed(_("the main branch can't be read ({why})", why=e)) from None
        uv = _uv()
        x = delegate.make(project, repo, commit)
        try:
            key = _key(command, x.tree, uv)
            if (name := _find(project, key)) is None:
                with _building(project) as lock:
                    if (name := _find(project, key)) is None:   # else another call made it while this one waited
                        say(_("fetching the packages its tests need"))
                        name = _build(project, command, key, x, uv, lock)
            return Setup(name, commit, None, command)
        finally:
            delegate.remove(x.path)
    except Exception as e:   # the call goes on without them, and its result says so
        return Setup(None, commit, getattr(e, "strerror", None) or str(e), command)


def _clone(src: pathlib.Path, dst: pathlib.Path) -> None:
    """src copied to dst, sharing its blocks where the file system can (macOS: clonefile), else a plain copy; never hard
    links."""
    if sys.platform == "darwin":
        lib = ctypes.CDLL(None, use_errno=True)
        if lib.clonefile(os.fsencode(src), os.fsencode(dst), 0) == 0:
            return
        if (e := ctypes.get_errno()) not in (errno.ENOTSUP, errno.EXDEV):
            raise OSError(e, os.strerror(e))
        shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(src, dst, symlinks=True)


def lay(project: str, setup: Setup | None, tmp: pathlib.Path) -> None:
    """The run's own copy, before its environment is made (policy.setup_env sees it). OSError when it can't be."""
    if setup is not None and setup.name is not None:
        _clone(root(project) / setup.name, pathlib.Path(tmp) / policy.SETUP_DIR)


# uv as the agent's shell finds it: `uv run [options] command` runs the command in the environment that is there. Its
# choice of groups and extras is the setup's (all it installs), and nothing can be added. An option it doesn't know is
# refused, never skipped: its value would be taken for the command
SHIM = """#!/bin/sh
# made by the platform: runs a command in the environment built for this task (offline, nothing can be added)
if [ "$1" != run ]; then
  echo "uv $1: only 'uv run <command>' works here; the environment is built already and nothing can be added" >&2
  exit 2
fi
shift
while [ $# -gt 0 ]; do
  case "$1" in
    --) shift; break ;;
    -m|--module) shift; exec python -m "$@" ;;
    --group|--no-group|--only-group|--extra|--no-extra) shift; [ $# -gt 0 ] && shift ;;
    --group=*|--no-group=*|--only-group=*|--extra=*|--no-extra=*) shift ;;
    -q|--quiet|-v|--verbose|--frozen|--locked|--offline|--no-sync|--exact|--dev|--no-dev|--only-dev) shift ;;
    --all-extras|--all-groups|--no-default-groups|--no-progress) shift ;;
    -*) echo "uv run $1 isn't supported here; the environment is built already: run the command without it" >&2; exit 2 ;;
    *) break ;;
  esac
done
[ $# -gt 0 ] || { echo "uv run: no command" >&2; exit 2; }
case "$1" in *.py) exec python "$@" ;; esac
exec "$@"
"""


def ready(project: str, setup: Setup | None, x) -> None:
    """The run's copy with the project's environment built in it, for a shell uv itself can't run in (policy.setup_env,
    built): the project's test_setup command run once more, offline, on this export and under the profile its tests run
    in, since the export may hold code no one has read. That code can put anything in the temp folder, a link out of it
    too, so the platform writes and removes nothing there afterwards: what is left to do is done inside the same
    profile. OSError with the reason, and no copy left, when it can't be."""
    if setup is None or setup.name is None:
        return
    lay(project, setup, x.tmp)
    try:
        shim = x.tmp / policy.SETUP_DIR / policy.SETUP_SHIM   # before any code of the export has run
        shim.mkdir()
        (shim / "uv").write_text(SHIM)
        (shim / "uv").chmod(0o755)
        spec = policy.test_profile(x.path, x.tmp)
        suffix, text = isolation.test_render(spec)
        prof = x.path.parent / f"profile-setup{suffix}"
        prof.write_text(text)
        log = x.path.parent / "setup.log"
        env = isolation.test_env(spec)
        env.pop("UV_LOCKED", None)   # the command may say --frozen, which uv refuses beside it
        # then the caches go, their work done, and the links are made to pass the scan before a run
        tidy = (f"{inspect.getsource(_relink)}\n_relink({os.path.realpath(x.tmp)!r}, "
                f"[{policy.SETUP_DIR + '/' + policy.CACHE_ENV['UV_CACHE_DIR']!r}])\n")
        for argv in (["/bin/sh", "-c", setup.command or ""], [names.env("PYTHON", environ=env), "-I", "-c", tidy]):
            with open(log, "wb") as out:
                p = subprocess.Popen(isolation.test_argv(prof, argv), cwd=x.path, env=env, stdin=subprocess.DEVNULL,
                                     stdout=out, stderr=out, start_new_session=True)
                try:
                    rc = p.wait(timeout=BUILD_S)
                except subprocess.TimeoutExpired:
                    rc = None
                finally:
                    proc_tree.stop(p, grace=2)
                    p.wait()
                    proc_tree.sweep(x.path.parent)
            if rc != 0:
                raise OSError(0, _("their environment can't be built offline: {tail}",
                                   tail=log.read_bytes()[-LOG_TAIL:].decode(errors="replace").strip()))
        prof.unlink()
        log.unlink()
        if (bad := delegate.problems(x.tmp)):
            raise OSError(0, _("what was fetched can't be lent: {what}", what="; ".join(bad[:5])))
    except BaseException:
        drop(x.tmp)
        raise


def drop(tmp: pathlib.Path) -> None:
    """The copy and the environment built from it, gone once the run's processes are: what uv makes there again (its
    .git markers, absolute links) is no repo of the run's, and nothing in either is ever read. Links aren't followed."""
    for name in (policy.SETUP_DIR, policy.SETUP_VENV):
        p = pathlib.Path(tmp) / name
        if p.is_symlink() or p.is_file():
            p.unlink()
            continue
        shutil.rmtree(p, ignore_errors=True)
        if p.is_dir():   # a folder the run left unwritable: opened up as delegate.remove does
            for d, dirs, _files in os.walk(p):
                for n in dirs:
                    if not os.path.islink(os.path.join(d, n)):
                        with contextlib.suppress(OSError):
                            os.chmod(os.path.join(d, n), 0o700)
            shutil.rmtree(p, ignore_errors=True)


def tidy() -> None:
    """The prepared folders of projects that declare no test_setup any more (or are gone), but for one a call holds."""
    try:
        kept = [p.name for p in hubconf.test_setup_base().iterdir() if p.is_dir() and not p.is_symlink()]
    except OSError:
        return
    for project in kept:
        if declared(project) is None:
            _prune(project, 0)
            if not _names(project):
                shutil.rmtree(root(project), ignore_errors=True)
