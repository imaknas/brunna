"""The git broker's library (docs/design/git-broker.md; "Step 2 build list", slice a): for a project whose git goes through
the platform (the registry's enforce.git: platform), the one way a sandboxed process of it writes its git dirs. The
service is bin/git-broker.py (started only by tests in step 2: no service is declared, open point 12); the caller is
the platform's `git` (bin/git_wrapper.py) or `brunna git`.

The channel (slice a): two Unix sockets per project in <state>/git-broker/<project>/, `session` and `service` (r3
S-d); a socket path over SOCKET_MAX bytes (macOS's limit) is bound and reached by its name from its folder
(unix_bind, unix_connect), and the sandbox's rule still matches its full path (measured). Per connection, frames of
<kind: 1 byte><length: 4 bytes, big endian><payload>:
  N  broker → caller   {"nonce", "dir"}: the caller proves the project by creating <dir>/<nonce> (dir is the project's
                       <workspace>/.hub-run/git/), then sends
  P  caller → broker   (empty) the file is there; the broker opens the workspace, .hub-run and git through no-follow
                       directory descriptors (never blocking: a FIFO or a link there is refused), checks for a regular
                       file, removes it, and only then reads
  R  caller → broker   {"argv", "cwd", "env"}: the env is what git_allow.relevant_env keeps
  I  caller → broker   stdin, in chunks; an empty one is the end
  O / E                stdout / stderr, as git writes them
  X  broker → caller   {"code"}: the last frame
An answer where nothing runs is E then X with code 2.

Whom it serves (each refusal runs nothing; the reasons are the caller's message):
  - a project switched on (policy.git_platform), on its own sockets; "git through the platform isn't on for this
    project" otherwise;
  - not a project whose nonce folder another sandboxed project's write roots hold, nor one sharing a root with another
    (r2 S6, r3 S-h, r1 S6: that project could prove it);
  - a request whose working folder and every -C resolve inside the project's own folders (the deepest root claims a
    folder, as test-runner.claimant decides); a cwd outside them (a Codex app worktree) is told to use a worktree inside
    the project (r3 question 4, decided);
  - in a repo whose common dir the project owns: recorded in <state>/git-broker/<project>/repos.json (real path, device
    and inode of its .git), as make_repo records it; the workspace's own repo without a record (or with another device
    or inode) is "switched on, not rebuilt" (open point 7); a linked worktree only when its pointers agree
    (gitdirs.confirmed).
What it runs in slice a (op from git_allow): whole under P1, the git-dir writer (seatbelt.git_writer_profile: the
request's git dir writable minus the names git runs or reads elsewhere, the project's own read rules, no network, the
exec guard), with the worktree read-only to it: add, rm --cached, commit, hash-object -w, apply --cached, notes
add|append -m, gc; the config op (config set/unset, remote add/set-url/remove: the value rules of
git_fence.check_key narrowed by r2 S3, only the registry's own URL, config.lock taken first, the edit made on a copy
in the private temp folder, installed by a rename). One exception to the URL rule (git-broker.md, "Step 3, the
pre-commit framework's own repos", the owner's scratch-https, 12-04): in a scratch repo of the project's (any recorded
repo but its workspace's), `remote add` takes an https URL whose host passes the project's network list, the same rule
as a fetch from a URL (git_network.host_allowed); fetch only, since a push URL is refused everywhere. `submodule update`
(the framework's clone calls it) is answered as done, with nothing run, where the index holds no gitlink and no
.gitmodules and the worktree has no .gitmodules; anywhere else it is refused. The composed operations (slice b) are
bin/git_compose.py's; the network reads (slice d: fetch, pull, clone <URL>, ls-remote) are bin/git_network.py's, run through the same path.
Every other forwarded subcommand answers "not built yet".
B2's check here (r1 S8): no tracked path whose last component folds to HEAD, in the index a commit is written from
(read through the git dir's descriptor before git commits) and in the index apply --cached would leave (P1 applies to
a copy in the git dir under the broker's index.lock; the copy is read and checked, and only then renamed into place).
Every git it runs: built from scratch (no variable of the broker's or the request's but the allowlisted ones), with
GIT_CONFIG_GLOBAL its own file (in the shared platform state, which P1 reads as the project does: policy read),
GIT_CONFIG_NOSYSTEM, no replace objects, no prompt, `:` as the editors, abbreviations off, and -c core.hooksPath=<an
empty platform folder> -c core.fsmonitor=false -c transfer.fsckObjects=true on its command line (N1, N3).
Limits (each from brunna.json git_broker.*):
  - a timeout per call (timeout_s; long_timeout_s for gc) stops the process group: SIGTERM, so git removes its lock
    files, then SIGKILL after STOP_GRACE_S; a message on stdin (-F -) is read whole, capped, before git starts (git
    commit would hold index.lock while it waits for it);
  - before its proof, a connection has handshake_s for the whole handshake (not per read); at most
    unproved_per_socket such connections per socket and unproved_total in all, the rest turned away with the reason;
  - at most concurrency calls per project at once, queue more waiting, the next refused with the reason;
  - out of descriptors, accept backs off; the service raises its open-file limit (raise_nofile);
  - <state>/git-broker/log.jsonl (project, socket, subcommand, the path taken, exit code, duration, the names of the
    variables the caller's sandbox set that were dropped (git_allow.sandbox_set), never an argument's or a variable's
    value), moved to log.jsonl.1 past LOG_MAX.
Every sandboxed project's service profile denies the broker's folder but, for a switched-on one, its own service socket
(step 6a); the bounds above stand where a sandbox doesn't deny it (a Codex session with its network on).
The service (step 6b): one serving broker per platform state (an exclusive lock, LOCK_NAME, in its folder); every
RESCAN_S it reads the projects again and binds or unbinds each project's sockets as the published index says (sync),
binding again a socket whose file is gone or replaced. A connection closed before it sends anything (not_ready's probe)
isn't logged: nothing ran, and `rebuild --check`, which probes, writes nothing.
Every index the broker checks also refuses a gitlink (no submodules, the owner's decision); overlap() also refuses a
project whose recorded repo another sandboxed project's folders hold, or whose workspace is in the shared temp area.
macOS only: on an adapter without git-dirs-fenced (Linux's Landlock) it refuses to start, and answers nothing.

  Broker(state, shared, projects, policy_for, tmp)   .start() locks and binds; .serve(stop) accepts and follows the
                                                      registry until stop is set
  make_repo(project, path) → Path                     (Broker method) a repo made for the project, recorded (and the
                                                      records of scratch repos gone since dropped)
  switch_state(project, doc, state) → str             OFF, NOT_REBUILT, MISMATCH or REBUILT: the one accessor for "is
                                                      this project rebuilt?" (git-broker.md, "Switch state", r5); the
                                                      switch record (bin/switch_state.py) decides, never repos.json
  rebuilt_at(project, state) → str | None             when it was rebuilt, while switch_state says REBUILT (doctor)
"""
from __future__ import annotations

import contextlib
import datetime
import errno
import json
import os
import pathlib
import re
import secrets
import selectors
import signal
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import gitdirs  # noqa: E402
import git_allow  # noqa: E402
import git_hooks  # noqa: E402
import hubconf  # noqa: E402
import i18n  # noqa: E402
import names  # noqa: E402
import switch_state as switch_record  # noqa: E402

_ = i18n.domain(__file__)

SOCKET_MAX = 103            # macOS: sun_path is 104 bytes, the last one its NUL
FRAME_MAX = 8 << 20
NOT_RUN = 2
TIMED_OUT = 124
CONFIG_CAP = 1 << 20
INDEX_CAP = 256 << 20
MESSAGE_CAP = 1 << 20      # a message given on stdin (-F -), read whole before git starts
MESSAGE_FILE = "COMMIT_EDITMSG"
SELF_CHECK_REF = "refs/heads/kept-by-the-self-check"   # the ref guard's list where no project is concerned
STDIN_CAP = 64 << 20       # what a composed call reads from stdin (a patch, update-index lines), read whole first
LOG_MAX = 4 << 20          # log.jsonl beyond this moves to log.jsonl.1 (one kept)
RESCAN_S = 2.0             # how often the service reads the projects again, and looks at its bound sockets (step 6b)
RETRY_S = 60.0             # how often a service that couldn't start tries again (step 6c)
LOCK_NAME = "broker.lock"  # in the broker's folder: one serving broker per platform state (step 6b)
STOP_GRACE_S = 2           # at a timeout: SIGTERM to the group, then this long before SIGKILL
HANDSHAKE_FRAME_MAX = 1 << 20
SANDBOX_EXEC = "/usr/bin/sandbox-exec"
DIRF = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
PRESETS = (("branch.autoSetupMerge", "false"),)   # what git would otherwise write itself on a checkout (the design)
IGNORABLE = {0x200C, 0x200D, 0x200E, 0x200F, *range(0x202A, 0x202F), *range(0x206A, 0x2070), 0xFEFF}
BUILT = {"add", "rm-cached", "commit", "hash-object", "apply-cached", "notes-add", "gc", "config-set", "config-unset",
         "remote-add", "remote-set-url", "remote-remove", "submodule-update"}
REMOVE_DEPTH = 256         # scratch-remove: how deep a removed repo's folders may go (a hook's installed environment)


class Answer(Exception):
    """Nothing runs: the caller is told why (exit code, text)."""

    def __init__(self, text: str, code: int = NOT_RUN):
        super().__init__(text)
        self.code = code


def setting(key: str, default: int) -> int:
    return int(hubconf.get(f"git_broker.{key}", default))


def now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


# ---------- frames ----------

def send(sock: socket.socket, kind: bytes, data: bytes = b"") -> None:
    sock.sendall(kind + struct.pack(">I", len(data)) + data)


def _exact(sock: socket.socket, n: int, deadline: float | None = None) -> bytes | None:
    buf = bytearray()
    while len(buf) < n:
        if deadline is not None:
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError("the handshake's time is up")
            sock.settimeout(left)
        chunk = sock.recv(n - len(buf))
        if not chunk:
            return None
        buf += chunk
    return bytes(buf)


_CWD = threading.Lock()


def _at(folder: str, act) -> None:
    """act() with the working folder at folder, put back after (a Unix socket's path is limited to SOCKET_MAX bytes,
    so a longer one is reached by its name from its folder; the sandbox's rule still matches the full path, measured)."""
    with _CWD:
        try:
            back = os.open(".", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        except OSError:
            back = None
        here = os.getcwd() if back is None else None
        os.chdir(folder)
        try:
            act()
        finally:
            if back is not None:
                os.fchdir(back)
                os.close(back)
            else:
                os.chdir(here)


def unix_bind(path) -> socket.socket:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    p = str(path)
    try:
        if len(os.fsencode(p)) <= SOCKET_MAX:
            s.bind(p)
        else:
            _at(os.path.dirname(p), lambda: s.bind(os.path.basename(p)))
    except BaseException:
        s.close()
        raise
    return s


def unix_connect(s: socket.socket, path) -> None:
    p = str(path)
    if len(os.fsencode(p)) <= SOCKET_MAX:
        s.connect(p)
    else:
        _at(os.path.dirname(p), lambda: s.connect(os.path.basename(p)))


def recv(sock: socket.socket, deadline: float | None = None, cap: int = FRAME_MAX) -> tuple[bytes, bytes] | None:
    """One frame; with a deadline, the whole frame must arrive by it (a caller dripping bytes gains no time)."""
    head = _exact(sock, 5, deadline)
    if head is None:
        return None
    n = struct.unpack(">I", head[1:])[0]
    if n > cap:
        raise ValueError("frame too large")
    data = _exact(sock, n, deadline) if n else b""
    return (head[:1], data) if data is not None else None


# ---------- paths ----------

def folds_to_head(path: bytes) -> bool:
    """A tracked path whose last component the volume would read as HEAD (case, and the characters git's own path check
    ignores, r2 B2)."""
    last = path.rstrip(b"/").rsplit(b"/", 1)[-1].decode("utf-8", errors="replace")
    name = "".join(ch for ch in last if ord(ch) not in IGNORABLE).casefold().rstrip(". ")
    return name == "head"


def real_of(fd: int) -> pathlib.Path:
    """The real path of an open folder (macOS F_GETPATH)."""
    import fcntl
    got = fcntl.fcntl(fd, fcntl.F_GETPATH, bytes(1024))
    return pathlib.Path(got.split(b"\0", 1)[0].decode())


def open_below(base, parts, create: bool = False) -> int:
    """A folder below base, each step opened without following a link and without blocking (a FIFO there is refused
    at once); base itself is opened normally (its parent isn't the project's to change). create: missing folders are
    made, one at a time."""
    fd = os.open(base, os.O_RDONLY | os.O_DIRECTORY | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        for p in parts:
            try:
                nfd = os.open(p, DIRF, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise
                os.mkdir(p, 0o755, dir_fd=fd)
                nfd = os.open(p, DIRF, dir_fd=fd)
            os.close(fd)
            fd = nfd
    except BaseException:
        os.close(fd)
        raise
    return fd


def read_at(dfd: int, name: str, cap: int) -> bytes | None:
    """A regular file in an open folder, not following a link, not blocking; None when it is missing."""
    try:
        f = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=dfd)
    except FileNotFoundError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(f).st_mode):
            raise OSError(errno.EINVAL, f"{name} is not a regular file")
        chunks, n = [], 0
        while chunk := os.read(f, 1 << 16):
            n += len(chunk)
            if n > cap:
                raise OSError(errno.EFBIG, f"{name} is over {cap} bytes")
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(f)


def write_fd(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        view = view[os.write(fd, view):]
    os.fsync(fd)


def unlink_at(dfd: int, name: str) -> None:
    try:
        os.unlink(name, dir_fd=dfd)
    except FileNotFoundError:
        pass


def project_roots(doc: dict) -> list[pathlib.Path]:
    """A project's own folders, resolved: workspace, runtime folder, allow_write (test-runner.roots)."""
    import registry
    d = registry.dirs(doc)
    extra = [hubconf.path(w) for w in doc.get("allow_write") or []]
    return [pathlib.Path(os.path.realpath(p)) for p in (d.get("workspace"), d.get("runtime"), *extra) if p]


def within(path: pathlib.Path, root: pathlib.Path) -> bool:
    return path == root or root in path.parents


def git_programs() -> tuple[str, list[str]]:
    """(the git binary the broker runs, what the exec guard lets run: that binary, the git on PATH it was found through,
    and git's exec-path folder), resolved now (the broker resolves them when it starts)."""
    import shutil
    wrapper = os.path.realpath(hubconf.ROOT / "bin" / "git-wrapper")
    path = os.pathsep.join(p for p in os.environ.get("PATH", "/usr/bin:/bin").split(os.pathsep)
                           if p and os.path.realpath(p) != wrapper)
    found = shutil.which("git", path=path or "/usr/bin:/bin") or "/usr/bin/git"
    r = subprocess.run([found, "--exec-path"], capture_output=True, text=True, timeout=20,
                       env={"PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull},
                       stdin=subprocess.DEVNULL)
    exec_path = os.path.realpath(r.stdout.strip()) if r.returncode == 0 and r.stdout.strip() else None
    real = os.path.realpath(found)
    beside = os.path.realpath(os.path.join(exec_path, "..", "..", "bin", "git")) if exec_path else None
    binary = beside if beside and os.access(beside, os.X_OK) else real
    progs = list(dict.fromkeys([binary, real, *([exec_path + "/"] if exec_path else [])]))
    return binary, progs


def unsupported() -> str | None:
    """Why the broker can't run on this machine (an adapter without git-dirs-fenced: Landlock), else None."""
    import isolation
    return isolation.can_sandbox() or isolation.unmet({"git_fence": {"names": [".git"]}})


# Whether the broker is finished for a switched-on project: its sessions fenced (step 4), hooks through the forwarder
# (step 3), the platform's own git flows on the broker (step 5), the service declared (step 6), and Codex's half with
# its marks (slices 1-6 of "Step 4, Codex: what is left"). While False, doctor's row for a switched-on project is bad
# and the rebuild refuses (open point 7). True since 12-08: switching a project on is the owner's
# (enforce.git: platform, then `brunna git-broker checks` and `brunna git-broker rebuild <project>`).
FINISHED = True


def not_ready(project: str, doc: dict) -> list[str]:
    """Why a switched-on project isn't ready for its rebuild: what doctor's row for it says besides "not rebuilt"
    (bin/agenthub doctor_git_platform holds the same conditions). Only reads (the owner's global git config)."""
    import isolation
    out = []
    if project in (hubconf.get("service_sandbox_exempt", []) or []):
        out.append(_("{project} is in service_sandbox_exempt: its services and jobs run with no sandbox",
                     project=project) if switch_record.read(project) is None else
                   _("{project} is in service_sandbox_exempt, which doesn't apply while its switch record stands: take "
                     "it out of service_sandbox_exempt first", project=project))
    if "git-dirs-fenced" not in isolation.guarantees():
        out.append(_("{project}'s services and jobs aren't fenced here ({why})", project=project,
                     why=isolation.can_sandbox() or isolation.unmet({"git_fence": True})))
    if (owner_setting("safe.bareRepository") or "").lower() != "explicit":
        out.append(_("safe.bareRepository isn't explicit in your git config (git config --global safe.bareRepository "
                     "explicit): no project's git fence holds without it"))
    out += driver_gaps(project, doc)
    out += fence_check_gaps(project)
    out += session_render_gaps(project, doc)
    out += broker_gaps(project)
    if not FINISHED:
        out.append(_("the platform's git broker isn't finished: {project}'s sessions aren't fenced yet (step 4), and "
                     "the platform's own git work for it doesn't go through the broker (steps 3 and 5)",
                     project=project))
    return out


def session_render_gaps(project: str, doc: dict) -> list[str]:
    """Why a runtime that renders its own session files (runtime_ports' session_files port, installed here) can't render
    this project's fenced ones (runtime_ports.Unsupported: Codex's sandbox on a system it isn't measured on, a runner
    that can't run uv): render-project-settings then writes none and leaves an older, unfenced file where it is, so
    the project isn't switched on. Only reads."""
    import policy
    import registry
    import runtime_ports
    out = []
    try:
        index = registry.refresh()
        pol = policy.policy(project, {**doc, "name": project}, index)
        ws = registry.dirs({**doc, "name": project})["workspace"]
    except Exception as e:   # noqa: BLE001 (can't be told: refused, said)
        return [_("{project}'s session files can't be checked ({why})", project=project, why=type(e).__name__)]
    for name in runtime_ports.installed():
        if "session_files" not in runtime_ports.capabilities(name) or not ws:
            continue
        rt = runtime_ports.load(name, ports=("session_files", "control"))
        for folder in rt.session_folders(ws):
            try:
                rt.session_files(pol, folder)
            except runtime_ports.Unsupported as e:
                out.append(_("{runtime} can't render {project}'s fenced session files here ({why}): an older, unfenced "
                             "one would stay in place", runtime=name, project=project, why=e))
                break
            except (ValueError, OSError):
                continue
    return out


def fence_check_gaps(project: str | None = None) -> list[str]:
    """Why a switched-on project's sessions can't be counted fenced (docs/design/git-broker.md step 6d, and "Step 4,
    Codex: what is left" slice 2): for each runtime its sessions may use with
    checks that hold only switched-on projects (runtime_ports.HOLDS_GIT_PLATFORM: the session git fence; the runtimes of
    runtime_ports.switch_runtimes, so a Codex found on the machine counts whatever runtime.installed says), a recorded
    pass of each, made on the platform's code as it is now, for every binary its sessions may run, by that binary's
    digest (conformance.fence_targets: every install on the machine for an adapter that lists them, else the copy its
    sessions are counted by). No binary, a binary not found, installs that can't be listed, no result, an error or
    not-checkable refuses as a fail does: the owner runs them first with `brunna git-broker checks`. project: the
    machine's installs and that project's own (a project's own install holds that project alone, slice 5b); None:
    every one. A project's own install is never run as the owner: one whose digest no machine copy passed is to be
    removed, or Codex installed machine-wide. Only reads."""
    import conformance
    import runtime_ports
    out = []
    for rt in runtime_ports.switch_runtimes():
        got = conformance.fence_gaps(rt, project)
        if got is None:
            why = getattr(runtime_ports._module(rt), "installs_why", lambda: "")() or "-"
            out.append(_("the installs of {runtime} on this machine can't be listed ({why}): its sessions in a project "
                         "switched on can't be checked to be fenced", runtime=rt, why=why))
            continue
        for t, gaps in got:
            if not gaps:
                continue
            if t.get("project") and t.get("why"):
                out.append(_("{project}'s folders can't be listed for {runtime} installs ({why}): its sessions can't be "
                             "checked to be fenced", project=t["project"], runtime=rt, why=t["why"]))
            elif t.get("project"):
                out.append(_("{project}'s own {runtime} install ({path}) has no pass recorded for its binary, and the "
                             "platform never runs a project's binary as you: remove it from the project, or install "
                             "the same version machine-wide and run `brunna git-broker checks {runtime}`",
                             project=t["project"], runtime=rt, path=t.get("path") or t.get("why") or t.get("via") or "-"))
            elif t["kind"] == "none":
                out.append(_("no copy of {runtime} can be found to check: its sessions in a project switched on can't "
                             "be checked to be fenced", runtime=rt))
            elif not t.get("digest"):
                out.append(_("{runtime} at {path}: the binary it runs can't be found or read, so it can't be checked",
                             runtime=rt, path=t.get("via") or "-"))
            else:
                out.append(_("{runtime} {version} at {path} has no pass recorded for {checks}: run `brunna git-broker "
                             "checks {runtime}` first", runtime=rt, version=t.get("version") or "?", path=t["path"],
                             checks=", ".join(f"{n} ({s})" for n, s in sorted(gaps.items()))))
    return out


def broker_gaps(project: str, state: pathlib.Path | None = None, timeout: float = 3.0) -> list[str]:
    """Whether the broker's service answers for the project (step 6d): each of its two sockets accepts a connection whose
    first frame is the broker's N (or its refusal, said); the probe then closes, and the broker logs nothing for it."""
    import policy
    d = policy.git_broker_dir(project, state)
    out = []
    for kind in ("service", "session"):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            s.settimeout(timeout)
            unix_connect(s, d / kind)
            got = recv(s, time.monotonic() + timeout, HANDSHAKE_FRAME_MAX)
        except (OSError, ValueError):
            got = None
        finally:
            s.close()
        if got and got[0] == b"N":
            continue
        if got and got[0] == b"E":
            out.append(_("the platform's git broker refuses {project}'s {kind} socket: {why}", project=project,
                         kind=kind, why=got[1].decode(errors="replace").strip()))
            continue
        hint = ""
        published = hubconf.projects().get(project)
        if not policy.git_platform(published if isinstance(published, dict) else None):
            hint = " " + _("(the published registry doesn't have the switch on yet: run `brunna config apply`)")
        out.append(_("the platform's git broker isn't running, or hasn't bound {project}'s sockets yet", project=project)
                   + hint)
        break
    return out


def driver_gaps(project: str, doc: dict, timeout: float | None = None) -> list[str]:
    """Why the broker's git would stage or merge this project's files differently from the owner's (git-broker.md step
    3 slice 4): its attributes select a filter or merge driver that git, in its repo, has defined. The owner's git runs
    it; the broker's runs none (its config holds no driver, and the program of one in the repo's own config is refused
    by its exec guard). Asked of git itself, as the project (project_git: its config with includes in every scope, and
    check-attr over every attributes source), never by the platform's git in the project's repo. Named in
    enforce.git_drivers or not, a driver isn't served yet: running one waits for a project that needs it, measured with
    its tool installed. A snapshot: checked when switching on and by doctor."""
    import project_git
    try:
        got = project_git.data(project, registry_ws(doc), "drivers", **({"timeout": timeout} if timeout else {}))
    except project_git.Unavailable as e:
        return [_("{project}'s git drivers couldn't be read to compare with what the platform's git runs ({why})",
                  project=project, why=e)]
    got = got if isinstance(got, dict) else {}
    named = set(((doc.get("enforce") or {}).get("git_drivers")) or [])
    out = []
    for kind in ("filter", "merge"):
        defined = set(project_git.strs((got.get("defined") or {}).get(kind)))
        for name in sorted(set(project_git.strs((got.get("selected") or {}).get(kind))) & defined):
            out.append(_("{project}'s attributes select the {kind} driver {name}, which your git defines and the "
                         "platform's git doesn't run{named}: an agent's staging or merge of those files would differ "
                         "from yours", project=project, kind=kind, name=name,
                         named=_(" (named in enforce.git_drivers, but running a named driver isn't built yet)")
                         if name in named else ""))
    if got.get("partial"):
        out.append(_("{project} has more files than the platform checks for git drivers; the rest weren't checked",
                     project=project))
    return out


def owner_setting(key: str) -> str | None:
    """A value of the owner's global git config (read, never written)."""
    r = subprocess.run(["git", "config", "--global", "--get", key], capture_output=True, text=True, timeout=20,
                       stdin=subprocess.DEVNULL, cwd="/",   # never a project's repo found from the caller's folder
                       env={**{k: v for k, v in os.environ.items() if k in ("HOME", "PATH", "XDG_CONFIG_HOME",
                                                                            "GIT_CONFIG_GLOBAL")},
                            "GIT_CEILING_DIRECTORIES": "/"})
    return r.stdout.strip() if r.returncode == 0 else None


def default_policy(name: str, doc: dict, projects: dict) -> dict:
    import policy
    return policy.policy(name, doc, {"projects": projects})


def repos_file(state: pathlib.Path, project: str) -> pathlib.Path:
    import policy
    return policy.git_broker_dir(project, pathlib.Path(state)) / "repos.json"


OFF, NOT_REBUILT, MISMATCH, REBUILT = "off", "on, not rebuilt", "recorded, mismatch", "rebuilt"


def switch_state(project: str, doc: dict | None = None, state: pathlib.Path | None = None) -> str:
    """Whether the project is rebuilt, from its switch record (docs/design/git-broker.md, "Switch state", r5):
    OFF          no record, and the registry doesn't have it on
    NOT_REBUILT  no record and the registry has it on (doc, else the published entry), or the record says rebuilding
    MISMATCH     a record that can't be read, or whose folders or .git identity aren't the workspace's now: still
                 fenced, never served; doctor says to rebuild
    REBUILT      the record says rebuilt and its folders and .git identity match"""
    rec = switch_record.read(project, state)
    if rec is None:
        import policy
        if doc is None:
            doc = hubconf.projects().get(project)
        return NOT_REBUILT if policy.git_platform(doc) else OFF
    if not switch_record.valid(rec):
        return MISMATCH
    if rec["state"] == "rebuilding":
        return NOT_REBUILT
    ids = rec.get("ids") or {}
    if not ids.get("workspace") or ids["workspace"] != switch_record.identity(rec["workspace"]):
        return MISMATCH
    # a runtime folder not made yet at the rebuild has no stored identity: its path alone is pinned (the overlap rules
    # compare it by name), and one made since is the same folder
    if rec.get("runtime") and ids.get("runtime") is not None \
            and ids["runtime"] != switch_record.identity(rec["runtime"]):
        return MISMATCH
    if not rec.get("git") or rec["git"] != switch_record.git_identity(rec["workspace"]):
        return MISMATCH
    return REBUILT


def marked(project: str, what: str, state: pathlib.Path | None = None) -> str | None:
    """Why `what` (land: the one owner-side operation that reads the project's git dir as the owner; slice 6) refuses
    now: the project's marks (git_marks), which stand until a clean scan of its git dir; None when there are none."""
    import git_marks
    marks = git_marks.reason(project, state)
    if not marks:
        return None
    return _("{what} refused: {project} is marked ({marks}), so something may have written its git dir; don't run git "
             "in it until the scan every 15 minutes (brunna/git-fence) finds it clean (brunna git-broker marks "
             "{project})", what=what, project=project, marks=marks)


def alert_marks(project: str, state: pathlib.Path | None = None) -> bool:
    """Tell the owner what marks the project now (alert.once, keyed per project, each mark's kind and key its id: a mark
    set again by the next tick isn't news), and that they are gone once they are. Routed to the owner: it is the owner
    who must not run git in that workspace (N3), and no agent can clear it."""
    import alert
    import git_marks
    marks = git_marks.read(project, state)
    lines = [_("{project} is marked ({kind}, {at}): {why}. Don't run git in its workspace, and don't land, push or "
               "restore it, until the scan every 15 minutes finds its git dir clean (brunna git-broker marks {project})",
               project=project, kind=m["kind"], at=m["at"] or "?", why=m["why"]) for m in marks]
    return alert.once(f"git-broker-mark:{project}", lines,
                      _("{project}'s marks are cleared: a clean scan of its git dir", project=project),
                      ids=[f"{m['kind']}:{m['key']}" for m in marks])


def bound(project: str, state: pathlib.Path | None = None) -> str | None:
    """When what the marks judge starts for this project (git-broker.md slice 6): the time its rebuild began, from its
    switch record (rebuilding or rebuilt); None when it is OFF, has no record yet (no git dir of the platform's exists),
    or the record has no such time or can't be read (a caller marks that it can't tell)."""
    import switch_state
    rec = switch_state.read(project, state)
    if not switch_state.valid(rec):
        return None
    since = rec.get("since")
    return since if isinstance(since, str) and since else None


def last_scan(project: str) -> dict | None:
    """git_fence's last scan of the project: {"at": when it started, "ids": its findings as id#fingerprint}; None when
    there is none or it can't be read."""
    import git_fence
    try:
        rep = json.loads(git_fence.result_path().read_text())
        return {"at": rep["at"], "ids": git_fence.finding_keys(rep["projects"][project])}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def mark(project: str, kind: str, key: str, why: str, open: bool = False,
         state: pathlib.Path | None = None) -> bool:
    """Mark the project (git_marks.add) with the finding ids of git_fence's last scan of it as `known` (a clean scan
    for the mark is one with nothing outside them), and alert the owner when it is new or opened again."""
    import git_marks
    known = (last_scan(project) or {}).get("ids") or []
    before = {(m["kind"], m["key"], m["open"]) for m in git_marks.read(project, state)}
    new = git_marks.add(project, kind, key, why, open=open, known=known, state=state)
    if new or (kind, key, open) not in before:
        alert_marks(project, state)
    return new


def clear_marks(project: str, scan: dict | None, answered=(), state: pathlib.Path | None = None) -> list[dict]:
    """git_marks.clear with the project's gaps asked as git_marks needs them (an install mark), the clearing logged and
    the alert brought up to date."""
    import git_marks
    gone = git_marks.clear(project, scan, answered, gaps=lambda: bool(fence_check_gaps(project)), state=state)
    for m in gone:
        print(_("{project}: mark cleared ({kind}, {at}: {why})", project=project, kind=m["kind"], at=m["at"],
                why=m["why"]))
    if gone or git_marks.read(project, state):
        alert_marks(project, state)
    return gone


def rebuilt_at(project: str, state: pathlib.Path | None = None) -> str | None:
    """When the project was rebuilt, while switch_state says REBUILT; else None."""
    if switch_state(project, {}, state) != REBUILT:
        return None
    return (switch_record.read(project, state) or {}).get("at")


def recorded_gits(project: str, state: pathlib.Path | None = None) -> list[str]:
    """The paths of the .git dirs the broker recorded for the project (repos.json): what the marks' turn judging adds
    to each root's .git (git-broker.md slice 6, git_reach). [] when there is no record or it can't be read."""
    try:
        recs = json.loads(repos_file(pathlib.Path(state or hubconf.STATE), project).read_text()).get("repos") or []
    except (OSError, ValueError, AttributeError):
        return []
    return [r["git"] for r in recs if isinstance(r, dict) and isinstance(r.get("git"), str) and r["git"]] \
        if isinstance(recs, list) else []


def covered_git_dirs(broker_dir) -> set[tuple[int, int]]:
    """(device, inode) of each .git the broker recorded for a project (its folder: policy.git_broker's dir) that is still
    the one recorded (present): the repos it made or rebuilt, which a session's profile may keep readable (runtime
    renderings, docs/design/git-broker.md "Step 4, Codex"). Empty when there is no record or it can't be read: then no
    .git of the project counts as the broker's."""
    if not broker_dir:
        return set()
    try:
        recs = json.loads((pathlib.Path(broker_dir) / "repos.json").read_text()).get("repos") or []
    except (OSError, ValueError, AttributeError):
        return set()
    out = set()
    for r in recs if isinstance(recs, list) else []:
        if isinstance(r, dict) and isinstance(r.get("dev"), int) and isinstance(r.get("ino"), int) and present(r):
            try:
                st = os.lstat(r.get("git") or "")
            except OSError:
                continue
            if stat.S_ISDIR(st.st_mode) and (st.st_dev, st.st_ino) == (r["dev"], r["ino"]):
                out.add((st.st_dev, st.st_ino))
    return out


class Broker:
    def __init__(self, state=None, shared=None, projects=None, policy_for=None, tmp=None):
        self.state = pathlib.Path(state or hubconf.STATE)
        self.root = self.state / "git-broker"
        self.etc = pathlib.Path(shared or hubconf.shared()) / "git-broker"
        self.projects = projects or hubconf.projects
        self.policy_for = policy_for or default_policy
        self.tmp = tmp or hubconf.private_tmp
        self.lock = threading.Lock()
        self.slots: dict[str, threading.BoundedSemaphore] = {}
        self.listeners: dict[socket.socket, tuple[str, str]] = {}
        self.git = None
        self.git_paths: list[str] = []
        self.threads: list[threading.Thread] = []
        self.unproved: dict[tuple[str, str], int] = {}   # connections still proving, per socket
        self.waiting: dict[str, int] = {}                  # calls waiting for a project's slot
        self.backoffs = 0                                  # accepts that ran out of descriptors
        self.wt_locks: dict[str, threading.Lock] = {}      # one worktree-writing operation at a time per worktree
        self.https_ca = None                               # a CA file the fetch profile's git trusts (tests only)
        self.hook_paths: list[str] = []                    # the served hooks (git_hooks.build), on the exec guard
        self.committing: set[str] = set()                  # worktree git dirs a commit with hooks runs in
        self.writers: dict[str, int] = {}                  # other calls running, per worktree git dir
        self.windows: dict[str, dict] = {}                 # a commit's pre-commit window, per worktree git dir
        self.exclude_locks: dict[str, threading.Lock] = {}   # exclude-add, one at a time per repo
        self.land_locks: dict[str, threading.Lock] = {}      # land's move, one at a time per repo
        self.removing: set[str] = set()                    # worktree git dirs scratch-remove is removing
        self.running: dict[str, int] = {}                  # every call running, per worktree git dir (commits too)
        self.window_done = threading.Condition(self.lock)
        self.bound: dict[str, dict[str, tuple[socket.socket, tuple[int, int]]]] = {}   # project → kind → (socket, id)
        self.lock_fd: int | None = None                    # the serving broker's lock (hold_lock)
        self.selector = None                               # serve's, while it runs: bind and unbind keep it current
        self.synced = False                                # a published index has been read once (sync)
        self.failing: dict[str | None, str] = {}           # what a rescan last failed with, per project: logged on change

    # ---------- start ----------

    def start(self) -> None:
        if (why := unsupported()):
            raise Answer(_("git through the platform isn't supported on this system ({why}); nothing was run", why=why))
        self.hold_lock()
        self.git, self.git_paths = git_programs()
        self.prepare()
        self.self_check()
        self.sync(first=True)

    def hold_lock(self) -> None:
        """One serving broker per platform state (step 6b): a second one would take the first one's sockets."""
        import fcntl
        self.root.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.root / LOCK_NAME, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            try:
                holder = os.pread(fd, 32, 0).decode(errors="replace").strip() or "?"
            finally:
                os.close(fd)
            raise Answer(_("another git broker is serving this platform (process {pid}); this one waits",
                           pid=holder)) from None
        os.ftruncate(fd, 0)
        os.pwrite(fd, f"{os.getpid()}\n".encode(), 0)
        self.lock_fd = fd

    def sync(self, first: bool = False) -> None:
        """The sockets bound as the published index says now (step 6b): each project switched on has its two, bound
        again where one is gone or another file stands in its place; a project no longer on has none. A roster
        fallback (the index unreadable) changes nothing once an index was read; at the first start its docs are bound
        as switched on (harmless: _serve refuses a roster doc). At the first start, the sockets of projects not on are
        removed (left by a broker that stopped while they were switched off)."""
        try:
            docs = self.projects()
        except Exception as e:   # noqa: BLE001 (logged once; the bound set stays)
            self._failed(None, "rescan", type(e).__name__)
            return
        self._failed(None, "rescan", None)
        roster = any(isinstance(d, dict) and d.get("_roster") for d in docs.values())
        if roster and self.synced:
            return
        self.synced = self.synced or not roster
        want = {n for n, d in docs.items() if self._switched_on(n, d)}
        for name in sorted(set(self.bound) - want):
            self.unbind(name)
        for name in sorted(want):
            if name in self.bound and all(self._still(name, k, i) for k, (_s, i) in self.bound[name].items()):
                continue
            self.unbind(name)
            try:
                self.bind(name)
                self._failed(name, "bind", None)
            except OSError as e:   # retried at the next rescan; never fatal to the other projects
                self.unbind(name)
                self._failed(name, "bind", f"{type(e).__name__}: {e.strerror or e}")
        if first:
            for d in (self.root.iterdir() if self.root.is_dir() else ()):
                if d.name in want or not d.is_dir() or d.is_symlink():
                    continue
                for kind in ("session", "service"):
                    with contextlib.suppress(OSError):
                        if stat.S_ISSOCK(os.lstat(d / kind).st_mode):
                            os.unlink(d / kind)

    def _failed(self, project: str | None, path: str, why: str | None) -> None:
        """A rescan's failure logged when it starts or changes, not every RESCAN_S (the log is the calls' record)."""
        if self.failing.get(project) == why:
            return
        if why is None:
            self.failing.pop(project, None)
            return
        self.failing[project] = why
        self.log({"project": project, "socket": None, "sub": None, "path": path, "exit": NOT_RUN, "error": why})

    def _still(self, project: str, kind: str, ident: tuple[int, int]) -> bool:
        try:
            st = os.lstat(self.root / project / kind)
        except OSError:
            return False
        return stat.S_ISSOCK(st.st_mode) and (st.st_dev, st.st_ino) == ident

    def unbind(self, project: str) -> None:
        """A project's sockets closed and their files removed (only while they are still the ones it bound)."""
        for kind, (s, ident) in (self.bound.pop(project, None) or {}).items():
            if self.selector is not None:
                with contextlib.suppress(KeyError, ValueError):
                    self.selector.unregister(s)
            self.listeners.pop(s, None)
            p = self.root / project / kind
            with contextlib.suppress(OSError):
                st = os.lstat(p)
                if (st.st_dev, st.st_ino) == ident:
                    os.unlink(p)
            s.close()

    def self_check(self) -> None:
        """The platform's hooks must be seen to run (M2: a hook the exec guard refuses is skipped silently, which would
        look like a gate that passed): one commit in a scratch repo in the private temp folder, under the exec guard as
        P1 has it, must reach the broker through the forwarder, and its verdict must decide the commit."""
        import seatbelt
        import shutil
        private_tmp = self.tmp
        work = pathlib.Path(tempfile.mkdtemp(prefix="hooks-check-", dir=private_tmp()))
        try:
            env = self.env({}, {"GIT_AUTHOR_NAME": "brunna", "GIT_AUTHOR_EMAIL": "brunna@localhost",
                                "GIT_COMMITTER_NAME": "brunna", "GIT_COMMITTER_EMAIL": "brunna@localhost"})
            subprocess.run([self.git, "init", "-q", "--template=", str(work / "r")], env=env, check=True,
                           capture_output=True, timeout=60, stdin=subprocess.DEVNULL)
            prof = "\n".join(["(version 1)", "(allow default)", *seatbelt.exec_guard(self.git_paths)])
            argv = [SANDBOX_EXEC, "-p", prof, self.git, *self.hardened(hooks=True), "commit", "-q", "--allow-empty",
                    "-m", "check"]
            asked = []
            for verdict in (1, 0):
                req_r, req_w = os.pipe()
                ver_r, ver_w = os.pipe()
                try:
                    os.write(ver_w, bytes([verdict] * len(git_hooks.SERVED)))   # one per hook it runs
                    proc = subprocess.Popen(argv, cwd=str(work / "r"), env={**env, git_hooks.FDS_VAR: f"{req_w},{ver_r}"},
                                            pass_fds=(req_w, ver_r), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                            stderr=subprocess.DEVNULL)
                    os.close(req_w)
                    os.close(ver_r)
                    req_w = ver_r = -1
                    try:
                        code = proc.wait(timeout=60)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
                        raise
                    data = b""
                    while (chunk := os.read(req_r, 1 << 16)):
                        data += chunk
                finally:
                    for fd in (req_r, req_w, ver_r, ver_w):
                        if fd >= 0:
                            os.close(fd)
                names_ = []
                while len(data) >= 4:
                    n = int.from_bytes(data[:4], "big")
                    try:
                        names_.append(git_hooks.parse(data[4:4 + n])[0])
                    except ValueError:
                        names_.append(None)
                    data = data[4 + n:]
                asked.append((names_, code))
            if asked != [(["pre-commit"], 1), (list(git_hooks.SERVED), 0)]:
                raise Answer(_("git through the platform can't start: its hooks don't run here (the check commit's "
                               "hook and result: {seen})", seen=asked))
            # the ref guard (slice 5d): a protected ref refused under the exec guard, and its land line let through
            repo = str(work / "r")
            head = subprocess.run([self.git, "rev-parse", "HEAD"], cwd=repo, env=env, capture_output=True, text=True,
                                  timeout=60).stdout.strip()
            base = [SANDBOX_EXEC, "-p", prof, self.git]
            refused = subprocess.run([*base, *self.hardened(), "-c", f"core.hooksPath={self.etc / 'guard'}", "-c",
                                      f"refguard.protected={SELF_CHECK_REF}", "update-ref", SELF_CHECK_REF, head],
                                     cwd=repo, env=env, capture_output=True, timeout=60, stdin=subprocess.DEVNULL)
            landed = subprocess.run([*base, *self.hardened(), "-c", f"core.hooksPath={self.etc / 'guard'}", "-c",
                                     f"refguard.protected={SELF_CHECK_REF}", "-c",
                                     f"refguard.land={'0' * len(head)} {head} {SELF_CHECK_REF}", "update-ref",
                                     SELF_CHECK_REF, head], cwd=repo, env=env, capture_output=True, timeout=60,
                                    stdin=subprocess.DEVNULL)
            if refused.returncode == 0 or landed.returncode != 0:
                raise Answer(_("git through the platform can't start: its ref guard doesn't hold here (refused "
                               "{refused}, landed {landed})", refused=refused.returncode, landed=landed.returncode))
        except (OSError, subprocess.SubprocessError) as e:
            raise Answer(_("git through the platform can't start: its hooks couldn't be checked ({why})", why=e)) from None
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def ready(self) -> None:
        """The git programs and the broker's own config, for work done outside serve (make_repo, the rebuild)."""
        if self.git is None:
            self.git, self.git_paths = git_programs()
            self.prepare()

    def _switched_on(self, name: str, doc: dict | None) -> bool:
        import policy
        return bool(doc) and policy.git_platform(doc)

    def prepare(self) -> None:
        """Its own global config (the owner's name and email read from the owner's git, never written there), an empty
        hooks folder and an empty HOME, in the shared platform state, which P1 reads as the project does."""
        for d in (self.etc, self.etc / "hooks", self.etc / "home"):
            d.mkdir(parents=True, exist_ok=True)
        self.root.mkdir(parents=True, exist_ok=True)
        try:
            self.hook_paths = git_hooks.build(self.etc, self.tmp)
        except git_hooks.Unavailable as e:
            raise Answer(_("git through the platform can't start: {why}", why=e)) from None
        git_hooks.no_hooks(self.etc)
        self.git_paths = list(dict.fromkeys([*self.git_paths, *self.hook_paths]))
        owner = {}
        for key in ("user.name", "user.email", "init.defaultBranch"):
            r = subprocess.run([self.git, "config", "--global", "--get", key], capture_output=True, text=True,
                               timeout=20, stdin=subprocess.DEVNULL,
                               env={k: v for k, v in os.environ.items() if k in ("HOME", "PATH", "XDG_CONFIG_HOME",
                                                                                "GIT_CONFIG_GLOBAL")} | {"GIT_CEILING_DIRECTORIES": "/"})
            if r.returncode == 0 and r.stdout.strip() and "\n" not in r.stdout.strip():
                owner[key] = r.stdout.strip()
        pairs = [*((k, owner[k]) for k in ("user.name", "user.email") if k in owner),
                 ("init.defaultBranch", owner.get("init.defaultBranch") or "main"),
                 ("safe.bareRepository", "explicit"), ("protocol.ext.allow", "never"), ("protocol.file.allow", "user"),
                 ("core.pager", "cat"), ("submodule.recurse", "false"), ("commit.gpgSign", "false"),
                 ("tag.gpgSign", "false"), ("gc.auto", "0")]
        new = self.etc / ".gitconfig.new"
        new.unlink(missing_ok=True)
        new.touch(mode=0o644)
        for k, v in pairs:
            self._git_config_file(new, [k, v])
        os.replace(new, self.etc / "gitconfig")
        self.default_branch = dict(pairs)["init.defaultBranch"]

    def _git_config_file(self, f: pathlib.Path, args: list[str]) -> subprocess.CompletedProcess:
        work = f.parent
        return subprocess.run([self.git, "config", "--file", str(f), *args], capture_output=True, text=True, timeout=20,
                              cwd=work, stdin=subprocess.DEVNULL, start_new_session=True,
                              env={"PATH": "/usr/bin:/bin", "HOME": str(work), "GIT_CONFIG_NOSYSTEM": "1",
                                   "GIT_CONFIG_GLOBAL": os.devnull, "LC_ALL": "C"})

    def bind(self, project: str) -> None:
        d = self.root / project
        d.mkdir(parents=True, exist_ok=True)
        os.chmod(d, 0o700)
        for kind in ("session", "service"):
            p = d / kind
            if len(os.fsencode(kind)) > SOCKET_MAX:
                raise OSError(errno.ENAMETOOLONG, f"the broker's socket name is over {SOCKET_MAX} bytes: {p}")
            try:   # its own folder (0700, in the platform's state): whatever isn't a folder there is replaced
                if not stat.S_ISDIR(os.lstat(p).st_mode):
                    p.unlink()
            except FileNotFoundError:
                pass
            s = unix_bind(p)
            try:
                s.listen(16)
                st = os.lstat(p)
            except BaseException:
                s.close()
                raise
            self.listeners[s] = (project, kind)
            self.bound.setdefault(project, {})[kind] = (s, (st.st_dev, st.st_ino))
            if self.selector is not None:
                self.selector.register(s, selectors.EVENT_READ)

    def serve(self, stop: threading.Event, watch=None) -> None:
        """Accept until stop is set. watch (code_watch.Watch, the service's): once the platform's code has moved on,
        return at the first rescan with no call running, for the service manager to start the new code
        (docs/design/service-code.md D3)."""
        sel = selectors.DefaultSelector()
        for s in self.listeners:
            sel.register(s, selectors.EVENT_READ)
        self.selector = sel
        rescan = time.monotonic() + RESCAN_S
        try:
            while not stop.is_set():
                if time.monotonic() >= rescan:   # the registry followed, in this thread (step 6b)
                    self.sync()
                    rescan = time.monotonic() + RESCAN_S
                    if watch is not None and watch.stale():
                        if not any(t.is_alive() for t in self.threads):
                            return
                        watch.draining(_("calls running"))
                for key, _ev in sel.select(timeout=0.2):
                    if key.fileobj not in self.listeners:
                        continue
                    try:
                        conn = self._accept(key.fileobj)
                    except OSError as e:
                        if e.errno in (errno.EMFILE, errno.ENFILE, errno.ENOBUFS, errno.ENOMEM):
                            self.backoffs += 1
                            stop.wait(0.1)   # out of descriptors: let the calls under way end first
                        continue
                    project, kind = self.listeners[key.fileobj]
                    if not self._admit((project, kind)):
                        self._turn_away(conn, project, kind)
                        continue
                    t = threading.Thread(target=self.handle, args=(conn, project, kind), daemon=True)
                    t.start()
                    self.threads = [x for x in self.threads if x.is_alive()] + [t]
        finally:
            self.selector = None
            sel.close()

    def _accept(self, listener: socket.socket) -> socket.socket:
        return listener.accept()[0]

    def _admit(self, key: tuple[str, str]) -> bool:
        """A connection that hasn't proved its project yet is held only within these bounds (the slice's review, S2):
        per socket, and in all; it proves itself or is dropped within handshake_s."""
        with self.lock:
            if self.unproved.get(key, 0) >= setting("unproved_per_socket", 16) \
                    or sum(self.unproved.values()) >= setting("unproved_total", 64):
                return False
            self.unproved[key] = self.unproved.get(key, 0) + 1
            return True

    def _release(self, key: tuple[str, str]) -> None:
        with self.lock:
            self.unproved[key] = max(0, self.unproved.get(key, 0) - 1)

    def _turn_away(self, conn: socket.socket, project: str, kind: str) -> None:
        try:
            conn.setblocking(False)
            text = _("the platform's git broker is busy (too many connections are still proving their project); "
                     "nothing was run") + "\n"
            send(conn, b"E", text.encode())
            send(conn, b"X", json.dumps({"code": NOT_RUN}).encode())
        except OSError:
            pass
        finally:
            conn.close()
        self.log({"project": project, "socket": kind, "sub": None, "path": "busy", "exit": NOT_RUN, "ms": 0})

    def close(self) -> None:
        for s in self.listeners:
            s.close()
        self.listeners.clear()
        self.bound.clear()
        if self.lock_fd is not None:
            os.close(self.lock_fd)
            self.lock_fd = None

    # ---------- one connection ----------

    def handle(self, conn: socket.socket, project: str, kind: str) -> None:
        t0 = time.monotonic()
        rec = {"project": project, "socket": kind, "sub": None, "path": "answer", "exit": NOT_RUN}
        held = [True]

        def release():
            if held[0]:
                held[0] = False
                self._release((project, kind))
        try:
            deadline = t0 + setting("handshake_s", 10)
            try:
                code, path, sub = self._serve(conn, project, kind, deadline, release, rec)
                rec.update(exit=code, path=path, sub=sub)
            except Answer as a:
                rec["exit"] = a.code
                rec["sub"] = getattr(a, "sub", None)
                try:
                    send(conn, b"E", (str(a) + "\n").encode())
                    send(conn, b"X", json.dumps({"code": a.code}).encode())
                except OSError:
                    pass
        except (OSError, ValueError) as e:
            rec.update(path="broken", error=type(e).__name__)
        finally:
            release()
            rec["ms"] = int((time.monotonic() - t0) * 1000)
            if rec.get("path") != "probe":   # nothing ran; and rebuild --check, which probes, writes nothing
                self.log(rec)
            try:
                conn.close()
            except OSError:
                pass

    def log(self, rec: dict) -> None:
        with self.lock:
            self.root.mkdir(parents=True, exist_ok=True)
            log = self.root / "log.jsonl"
            try:
                if log.stat().st_size > LOG_MAX:   # bounded: the newest part kept, one older part beside it
                    os.replace(log, self.root / "log.jsonl.1")
            except FileNotFoundError:
                pass
            with log.open("a") as f:
                f.write(json.dumps({"at": now(), **rec}, ensure_ascii=False) + "\n")

    def _serve(self, conn, project: str, kind: str, deadline: float, release,
               rec: dict | None = None) -> tuple[int, str, str | None]:
        import policy
        projects = self.projects()
        doc = projects.get(project)
        if not self._switched_on(project, doc):
            raise Answer(_("git through the platform isn't on for {project}; nothing was run", project=project))
        try:   # an entry read line by line (the index can't be read): no profile is built from it
            policy.refuse_roster(project, doc)
        except policy.RosterOnly as e:
            raise Answer(str(e)) from None
        doc = {**doc, "name": project}
        gb = policy.git_broker(doc, project, self.state)
        if not gb or not gb.get("nonce_dir"):
            raise Answer(_("{project} has no workspace; nothing was run", project=project))
        if (why := self.overlap(project, doc, projects)):
            raise Answer(why)
        nonce = secrets.token_hex(16)
        send(conn, b"N", json.dumps({"nonce": nonce, "dir": gb["nonce_dir"]}).encode())
        got = recv(conn, deadline, HANDSHAKE_FRAME_MAX)
        if got is None:   # closed at once: a readiness probe (not_ready), or a caller gone
            return NOT_RUN, "probe", None
        if got[0] != b"P":
            raise Answer(_("no proof of the project came first; nothing was run"))
        ws = pathlib.Path(registry_ws(doc))
        if not self.proved(ws, nonce):
            raise Answer(_("the proof wasn't found in {project}'s folder; nothing was run", project=project))
        got = recv(conn, deadline, HANDSHAKE_FRAME_MAX)
        if not got or got[0] != b"R":
            raise Answer(_("no request came; nothing was run"))
        release()
        req = json.loads(got[1])
        if isinstance(req, dict) and "op" in req:   # one of the broker's own operations (bin/broker_op.py)
            return self.platform_op(conn, project, doc, projects, req), "op", str(req.get("op"))
        argv, cwd, env = req.get("argv"), req.get("cwd"), req.get("env") or {}
        if not (isinstance(argv, list) and all(isinstance(a, str) for a in argv) and isinstance(cwd, str)
                and isinstance(env, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in env.items())):
            raise Answer(_("the request isn't well formed; nothing was run"))
        call = git_allow.classify(argv, env, cwd)
        if call.dropped and rec is not None:   # what the caller's sandbox set, never passed on: named, never its value
            rec["dropped"] = list(call.dropped)
        if call.kind == git_allow.REFUSED:
            raise _sub(Answer(git_allow.message(call)), call.sub)
        if call.kind == git_allow.IN_PLACE:
            raise _sub(Answer(_("git {sub} runs in place, inside your own sandbox, not through the platform; nothing was "
                                "run", sub=call.sub or "")), call.sub)
        composed = call.kind in (git_allow.COMPOSED, git_allow.NETWORK) or call.op in git_allow.BY_NAME
        if (composed and call.op is None) or (not composed and call.op not in BUILT):
            raise _sub(Answer(_("git {sub} through the platform isn't built yet (a later step of the git broker); "
                                "nothing was run", sub=call.sub)), call.sub)
        if composed and (call.op in ("init", "clone", "clone-net") or (
                call.op == "ls-remote" and call.pos and git_network_url(call.pos[0]))):
            ctx = self.place(project, doc, projects, cwd, call)
        else:
            ctx = self.context(project, doc, projects, cwd, call)
        if ctx.get("git_dir") is not None and call.op != "commit":   # the ref guard's memory mark (slice 5d)
            ctx = {**ctx, "memory": self.memory_worktree(ctx)}
        if call.index_file is not None:
            if (why := window_refusal(call)):
                raise _sub(Answer(why), call.sub)
            ctx = {**ctx, "index_name": os.path.basename(call.index_file)}
        elif ctx.get("git_dir") is not None and self.in_commit(ctx["git_dir"]):
            raise _sub(Answer(_("a commit is under way in this worktree (its hooks are running): nothing else changes "
                                "its index or HEAD until it ends; nothing was run")), call.sub)
        conn.settimeout(None)
        stdin = self.composed_stdin(conn, call) if composed else self.message_stdin(conn, call)
        with self.queued(project), self.writing(ctx, call):
            if composed:
                import git_compose
                return self.finish(conn, git_compose.run(self, conn, ctx, call, stdin)), "composed", call.sub
            if call.kind == git_allow.CONFIG:
                return self.config_op(conn, ctx, call), "config", call.sub
            if call.kind == git_allow.SUBMODULE:
                return self.submodule_update(conn, ctx), "submodule", call.sub
            return self.p1_op(conn, ctx, call, stdin), "p1", call.sub

    def platform_op(self, conn, project: str, doc: dict, projects: dict, req: dict) -> int:
        """An operation of the broker's own that isn't a git command (git-broker.md step 5, slice 5c): what the
        platform's flows wrote into a git dir themselves before, which no sandbox of a switched-on project may.
          exclude-add  {pattern}: the pattern as one line of the repo's info/exclude (shared by its worktrees), when it
                       isn't there; one line, no control characters, at most 1024 bytes. Written through the common
                       dir's descriptor (as recorded): info/ walked without following a link, read only as a regular
                       file, the new content (the old bytes as they were, and the line) renamed over it from a lock
                       made exclusively under a lock of the broker's per repo
          scratch-remove {path}: a hook repo of the pre-commit framework's (a recorded scratch repo directly in the
                       project's PRE_COMMIT_HOME, the workspace resolved and no link below it; no linked worktree, no
                       other repo or worktree inside it, no call running in it) removed whole, the record of exactly it
                       dropped: what the pre-commit framework's own removal (a failed clone,
                       gc, clean) can't do under the fence (git-broker.md, "Step 3, the pre-commit framework's own
                       repos")"""
        op, cwd = req.get("op"), req.get("cwd")
        if op not in ("exclude-add", "memory-fetch", "land", "scratch-remove") or not isinstance(cwd, str):
            raise Answer(_("the platform's git broker has no operation {op}; nothing was run", op=op))
        if op == "memory-fetch":
            return self.memory_fetch(conn, project, doc, projects, cwd, req.get("track"))
        if op == "land":
            return self.land(conn, project, doc, projects, cwd, req.get("commit"))
        if op == "scratch-remove":
            return self.scratch_remove(conn, project, projects, cwd, req.get("path"))
        pattern = req.get("pattern")
        raw = pattern.encode("utf-8", errors="strict") if isinstance(pattern, str) else b""
        if not raw or len(raw) > 1024 or any(ch < 32 or ch == 0x7f for ch in raw) \
                or any(ch in pattern for ch in "\x85\u2028\u2029"):
            raise Answer(_("an exclude pattern is one line of at most 1024 bytes; nothing was run"))
        ctx = self.context(project, doc, projects, cwd, git_allow.Call(git_allow.CONFIG, sub="exclude-add"))
        with self.lock:   # one exclude-add per repo at a time, here: a lock file found then is one a stopped call left
            mine = self.exclude_locks.setdefault(os.path.realpath(ctx["common"]), threading.Lock())
        with self.queued(project), mine, self.counting(repo_keys(ctx), "exclude-add"):
            fd = self.common_fd(ctx)
            try:
                try:
                    os.mkdir("info", 0o755, dir_fd=fd)
                except FileExistsError:
                    pass
                info = os.open("info", DIRF, dir_fd=fd)
                try:
                    unlink_at(info, "exclude.lock")   # left by a broker stopped mid-write: no other call holds it
                    lk = os.open("exclude.lock", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                                 0o644, dir_fd=info)
                    done = False
                    try:
                        have = read_at(info, "exclude", CONFIG_CAP) or b""   # read under the lock: nothing lost
                        if raw in have.split(b"\n"):
                            return self.finish(conn, 0)
                        write_fd(lk, have + (b"" if not have or have.endswith(b"\n") else b"\n") + raw + b"\n")
                        os.close(lk)
                        lk = -1
                        os.replace("exclude.lock", "exclude", src_dir_fd=info, dst_dir_fd=info)
                        done = True
                    finally:
                        if lk >= 0:
                            os.close(lk)
                        if not done:
                            unlink_at(info, "exclude.lock")
                finally:
                    os.close(info)
            except OSError as e:
                raise Answer(_("info/exclude couldn't be written ({why}); nothing was changed", why=e.strerror or e)) \
                    from None
            finally:
                os.close(fd)
        return self.finish(conn, 0)

    def memory_worktree(self, ctx: dict) -> bool:
        """The project's memory checkout: the linked worktree at <workspace>/.agent-memory of its own repo, on the memory
        branch (git-broker.md step 5, slice 5a). Its commits are the platform's notes: no project hooks, and only what a
        memory branch may hold (memory_paths)."""
        import memory_paths
        ws = registry_ws(ctx["doc"])
        if not ws or not ctx.get("top") or not self.own_repo(ctx):
            return False
        if os.path.realpath(ctx["top"]) != os.path.realpath(pathlib.Path(ws) / ".agent-memory"):
            return False
        ref, _oid = self.head_of(ctx)
        return ref == f"refs/heads/{memory_paths.BRANCH}"

    def memory_fetch(self, conn, project: str, doc: dict, projects: dict, cwd, track) -> int:
        """memory-fetch {track}: the platform's own memory bare repo's branch (from the registry, never from the request)
        fetched into this repo's tracking ref, under P1 with that bare readable for this call (git-broker.md step 5,
        slice 5a): what the memory sync and memory-pull fetched themselves, from a path no sandbox of the project reads."""
        import memory_paths
        ctx = self.context(project, doc, projects, cwd, git_allow.Call(git_allow.CONFIG, sub="memory-fetch"))
        if not self.memory_worktree(ctx):
            raise Answer(_("memory-fetch runs only in the project's memory checkout; nothing was run"))
        if not isinstance(track, str) or not (track == names.repo_ref("memory-remote") or re.fullmatch(
                r"refs/remotes/[A-Za-z0-9._-]+/" + re.escape(memory_paths.BRANCH), track)):
            raise Answer(_("memory-fetch writes only the memory branch's tracking ref; nothing was run"))
        import policy
        bare = policy.memory_bare(project, doc)
        if not (bare / "HEAD").is_file():
            raise Answer(_("{project}'s memory repo isn't there ({path}); nothing was run", project=project, path=bare))
        import shutil
        private_tmp = self.tmp
        work = pathlib.Path(tempfile.mkdtemp(prefix="memory-fetch-", dir=private_tmp()))
        try:
            # the bare repo is the platform's own: bundled by its own git (a local fetch would run upload-pack through a
            # shell, which P1's exec guard refuses), and P1 fetches that one file, readable for this call
            bundle = work / "memory.bundle"
            try:
                r = subprocess.run(["git", "--git-dir", str(bare), "bundle", "create", "-q", str(bundle),
                                    f"refs/heads/{memory_paths.BRANCH}"], capture_output=True, text=True, timeout=120,
                                   stdin=subprocess.DEVNULL, cwd="/",
                                   env={**self.env({}), "GIT_CEILING_DIRECTORIES": "/"})
            except subprocess.TimeoutExpired:
                raise Answer(_("{project}'s memory repo couldn't be read ({why}); nothing was run", project=project,
                               why="timed out")) from None
            if r.returncode != 0:
                raise Answer(_("{project}'s memory repo couldn't be read ({why}); nothing was run", project=project,
                               why=r.stderr.strip()[-200:]))
            rctx = {**ctx, "readable": [*ctx["readable"], bundle]}
            env = self.env({}, {"GIT_DIR": str(ctx["git_dir"]), "GIT_WORK_TREE": str(ctx["top"])})
            with self.queued(project), self.counting(repo_keys(ctx), "memory-fetch"):
                code, _o = self.run(conn, self.p1_argv(rctx, ["fetch", "-q", "--no-tags", str(bundle),
                                                             f"+refs/heads/{memory_paths.BRANCH}:{track}"]),
                                    ctx["cwd"], env, setting("timeout_s", 600), stdin_from_conn=False)
        finally:
            shutil.rmtree(work, ignore_errors=True)
        return self.finish(conn, code)

    def land(self, conn, project: str, doc: dict, projects: dict, cwd, commit) -> int:
        """land {commit}: the one way a switched-on project's default branch moves (git-broker.md slice 5d; owner point
        D). The broker decides, never the request: a fast-forward of the default branch to this commit, none of whose
        commits is in the memory branch's history and whose tree isn't a memory tree, whose titles pass under
        commits: conventional, and whose merge tiers pass on its own tree (the main checkout's runner with --rev, wrapped
        as the project, its output to the caller). Then the branch moves by a composed merge --ff-only in the worktree
        that has it checked out (files and ref together), or by update-ref where none does, with the ref guard's land
        mark naming exactly that update (its compare-and-swap)."""
        import commit_title
        import memory_paths
        if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", commit):
            raise Answer(_("land takes the commit's full id; nothing was run"))
        if (why := marked(project, "land", self.state)):
            raise Answer(why + _("; nothing was run"))
        call = git_allow.Call(git_allow.CONFIG, sub="land")
        ctx = self.context(project, doc, projects, cwd, call)
        if not self.own_repo(ctx):
            raise Answer(_("land is for the project's own repo; nothing was run"))
        branch = (doc.get("paths") or {}).get("branch") or self.default_branch
        ref = f"refs/heads/{branch}"
        env = self.env({}, {"GIT_DIR": str(ctx["git_dir"])})

        def read(*args) -> str | None:
            r = subprocess.run(self.p1_argv(ctx, list(args)), cwd=str(ctx["cwd"]), env=env, capture_output=True,
                               text=True, timeout=120, stdin=subprocess.DEVNULL)
            return r.stdout if r.returncode == 0 else None
        if (read("rev-parse", "-q", "--verify", f"{commit}^{{commit}}") or "").strip() != commit:
            raise Answer(_("{commit} isn't a commit of this repo; nothing was run", commit=commit[:12]))
        old = (read("rev-parse", "-q", "--verify", ref) or "").strip()
        if not old:
            raise Answer(_("{ref} isn't there; nothing was run", ref=ref))
        if old == commit:
            send(conn, b"E", (_("{ref} is already at {commit}", ref=ref, commit=commit[:12]) + "\n").encode())
            return self.finish(conn, 0)
        if read("merge-base", "--is-ancestor", old, commit) is None:
            raise Answer(_("{commit} isn't a fast-forward of {ref}; nothing was landed", commit=commit[:12], ref=ref))
        listed = read("rev-list", "--max-count=10001", f"{old}..{commit}")
        has_mem = read("rev-parse", "-q", "--verify", f"refs/heads/{memory_paths.BRANCH}")
        mem = read("rev-list", "--max-count=200001", f"refs/heads/{memory_paths.BRANCH}") if has_mem else ""
        if listed is None or mem is None or len(listed.split()) > 10000 or len(mem.split()) > 200000:
            raise Answer(_("{commit}'s history couldn't be checked against the memory branch whole; nothing was landed",
                           commit=commit[:12]))   # fails closed: a read that failed, or a cap reached
        if set(listed.split()) & set(mem.split()):
            raise Answer(_("{commit} carries commits of the memory branch; nothing was landed", commit=commit[:12]))
        if not self.memory_problems(ctx, commit):
            raise Answer(_("{commit}'s tree is a memory branch's; nothing was landed", commit=commit[:12]))
        if doc.get("commits") == "conventional":
            log = read("log", "--format=%H%x00%s", f"{old}..{commit}") or ""
            bad = [f"{sha[:12]} {subject}: {why}" for sha, _sep, subject in (l.partition("\0") for l in log.splitlines())
                   if (why := commit_title.problem(subject, final=True))]
            if bad:
                raise Answer(_("these commit titles are not Conventional Commits; nothing was landed:\n{titles}",
                               titles="\n".join(bad)))
        if doc.get("tests"):   # the merge tiers on the commit's own tree, recorded only in the platform's store
            gate = git_hooks.Gate(self, conn, ctx, call)
            if gate.child(gate.land_argv(commit), ctx["top"], None, git_hooks.GATE_TIMEOUT) != git_hooks.PASS:
                raise Answer(_("the merge tiers didn't pass on {commit}; nothing was landed", commit=commit[:12]), 1)
        with self.lock:   # one land per repo at a time, from here to the move (5d's code review, 1)
            mine = self.land_locks.setdefault(os.path.realpath(ctx["common"]), threading.Lock())
        with mine:
            return self._land_move(conn, project, doc, projects, ctx, read, env, ref, old, commit)

    def _land_move(self, conn, project, doc, projects, ctx, read, env, ref, old, commit) -> int:
        """land's move, under its repo's land lock: the default branch read again (it may have moved while the tiers
        ran: refused, never landed past what was checked), then moved with the guard's land mark."""
        import git_compose
        if (read("rev-parse", "-q", "--verify", ref) or "").strip() != old:
            raise Answer(_("{ref} moved while {commit} was checked; nothing was landed, run it again", ref=ref,
                           commit=commit[:12]))
        line = f"{old} {commit} {ref}"
        where = None
        for block in (read("worktree", "list", "--porcelain") or "").split("\n\n"):
            fields = dict(l.split(" ", 1) for l in block.splitlines() if " " in l)
            if fields.get("branch") == ref and fields.get("worktree"):
                where = fields["worktree"]
        with self.queued(project):
            if where is not None:
                merge = git_allow.classify(["merge", "--ff-only", commit], {})
                if merge.kind != git_allow.COMPOSED or merge.op is None:
                    raise Answer(_("land's merge isn't served ({why}); nothing was landed", why=merge.reason or merge.kind))
                wctx = {**self.context(project, doc, projects, where, merge), "land": line}
                with self.writing(wctx, merge):   # a commit holding that worktree refuses this, and the other way round
                    code = git_compose.run(self, conn, wctx, merge, None)
            else:
                code, _o = self.run(conn, self.p1_argv({**ctx, "land": line}, ["update-ref", "-m", "land", ref, commit,
                                                                                old]),
                                    ctx["cwd"], env, setting("timeout_s", 600), stdin_from_conn=False)
        if code == 0:
            send(conn, b"E", (_("{ref} landed at {commit}", ref=ref, commit=commit[:12]) + "\n").encode())
        return self.finish(conn, code)

    def message_stdin(self, conn, call) -> bytes | None:
        """A message given on stdin (-F -) is read whole before git starts (the slice's review, S1: git commit takes
        index.lock and then waits on its stdin, so a caller holding stdin open held the lock to the timeout), capped;
        None when the call takes no message from stdin (its stdin is then streamed)."""
        if not any(o in ("-F", "--file") and v == "-" for o, v in call.opts):
            return None
        timeout = setting("timeout_s", 600)
        deadline = time.monotonic() + timeout
        data = bytearray()
        try:
            while (got := recv(conn, deadline)) and got[0] == b"I" and got[1]:
                data += got[1]
                if len(data) > MESSAGE_CAP:
                    raise Answer(_("the message on stdin is over {n} bytes; nothing was run", n=MESSAGE_CAP))
        except TimeoutError:
            raise Answer(_("git: stopped after {s} seconds (the platform's limit for one call)", s=int(timeout)),
                         TIMED_OUT) from None
        finally:
            conn.settimeout(None)
        return bytes(data)

    def composed_stdin(self, conn, call) -> bytes | None:
        """What a composed call reads from stdin, read whole (capped) before anything runs: a patch for apply and am, the
        lines of update-index --stdin / --index-info and update-ref --stdin, a message given as -F -; None for a call
        that reads none (its stdin frames are left unread)."""
        names_ = {o for o, _v in call.opts}
        wants = (call.op == "apply" and (not call.pos or "-" in call.pos)) or (call.op == "am" and not call.pos) \
            or (call.op == "update-index" and names_ & {"--stdin", "--index-info"}) \
            or (call.op == "update-ref" and "--stdin" in names_) \
            or any(o in ("-F", "--file") and v == "-" for o, v in call.opts)
        if not wants:
            return None
        timeout = setting("timeout_s", 600)
        deadline = time.monotonic() + timeout
        data = bytearray()
        try:
            while (got := recv(conn, deadline)) and got[0] == b"I" and got[1]:
                data += got[1]
                if len(data) > STDIN_CAP:
                    raise Answer(_("the input on stdin is over {n} bytes; nothing was run", n=STDIN_CAP))
        except TimeoutError:
            raise Answer(_("git: stopped after {s} seconds (the platform's limit for one call)", s=int(timeout)),
                         TIMED_OUT) from None
        finally:
            conn.settimeout(None)
        return bytes(data)

    def in_commit(self, git_dir) -> bool:
        with self.lock:
            return os.path.realpath(git_dir) in self.committing

    def open_window(self, git_dir, names_: set[str]) -> None:
        """The commit's pre-commit window (git-broker.md step 3 slice 3): while the project's own pre-commit runs, a
        call naming one of these index files of this worktree (its in-flight index; a pathspec commit's index.lock too,
        lint-staged's second add) is served, of the window's forms only."""
        with self.lock:
            self.windows[os.path.realpath(git_dir)] = {"names": set(names_), "open": True, "count": 0}

    def window_admits(self, git_dir, name: str) -> bool:
        """Whether a window call may still write: its window is open. Asked by Compose as it takes the lock, under the
        broker's lock: a call that outlived its window (a drain that ran out) never installs into a lock git rolled
        back (the code review, 5)."""
        w = self.windows.get(os.path.realpath(git_dir))
        return bool(w and w["open"] and name in w["names"])

    def close_window(self, git_dir, timeout: float) -> bool:
        """Closed at once (no call is admitted after), then drained: True when every call of the window has ended
        within timeout. A call still running after it would write the in-flight index under the platform's checks, or
        after git rolled it back (a stale lock): the commit is refused."""
        key = os.path.realpath(git_dir)
        deadline = time.monotonic() + timeout
        with self.lock:
            w = self.windows.get(key)
            if w is None:
                return True
            w["open"] = False
            while w["count"] and (left := deadline - time.monotonic()) > 0:
                self.window_done.wait(left)
            drained = not w["count"]
            if drained:
                del self.windows[key]
            return drained

    @contextlib.contextmanager
    def writing(self, ctx: dict, call):
        """Every call with a git dir counted in running while it runs (commits included), by its git dir and its
        repo's common dir, and refused while scratch-remove removes that repo; then _writing. (init and clone, which
        make their repo, are counted by Compose.made_repo once the repo's place is known.)"""
        with self.counting(repo_keys(ctx), call.sub), self._writing(ctx, call):
            yield

    @contextlib.contextmanager
    def counting(self, keys, sub=None):
        """keys (real paths of git dirs) counted in running while the block runs; refused when scratch-remove is
        removing one of them."""
        keys = sorted(set(keys))
        with self.lock:
            if any(k in self.removing for k in keys):
                raise _sub(Answer(_("this repo is being removed; nothing was run")), sub)
            for k in keys:
                self.running[k] = self.running.get(k, 0) + 1
        try:
            yield
        finally:
            with self.lock:
                for k in keys:
                    self.running[k] -= 1
                    if not self.running[k]:
                        del self.running[k]

    @contextlib.contextmanager
    def _writing(self, ctx: dict, call):
        """Every call but a commit, as it starts running (after its stdin and its slot, which can both be long): refused
        if a commit with hooks now holds its worktree, else counted, so a commit doesn't start while it runs. The
        check and the count are one step under the lock, as holding's are (slice 2's code review, 1: a call accepted
        before the commit began and still waiting for its stdin or its slot ran in the middle of it)."""
        key = os.path.realpath(ctx["git_dir"]) if ctx.get("git_dir") is not None and call.op != "commit" else None
        if call.index_file is not None:
            with self.window_call(ctx, call):
                yield
            return
        if key is None:
            yield
            return
        with self.lock:
            if key in self.committing:
                raise _sub(Answer(_("a commit is under way in this worktree (its hooks are running): nothing else "
                                    "changes its index or HEAD until it ends; nothing was run")), call.sub)
            self.writers[key] = self.writers.get(key, 0) + 1
        try:
            yield
        finally:
            with self.lock:
                self.writers[key] -= 1
                if not self.writers[key]:
                    del self.writers[key]

    @contextlib.contextmanager
    def window_call(self, ctx: dict, call):
        """A call naming an in-flight index: served only inside that worktree's open window, counted while it runs (the
        window's close waits for it)."""
        key = os.path.realpath(ctx["git_dir"]) if ctx.get("git_dir") is not None else None
        name = os.path.basename(call.index_file)
        with self.lock:
            w = self.windows.get(key) if key else None
            if not (w and w["open"] and name in w["names"]
                    and os.path.realpath(os.path.dirname(call.index_file)) == key):
                raise _sub(Answer(_("only a commit's own pre-commit hook writes its in-flight index, while that hook "
                                    "runs ({path}); nothing was run", path=call.index_file)), call.sub)
            w["count"] += 1
        try:
            yield
        finally:
            with self.lock:
                w["count"] -= 1
                self.window_done.notify_all()

    @contextlib.contextmanager
    def holding(self, git_dir):
        """While a commit with hooks runs, no other request writes its worktree's git dir (git-broker.md step 3 slice 2:
        a hook's forwarded add reached a plain commit's index, its symbolic-ref sent the commit past the strict gate,
        a post-commit switch moved HEAD before the put-back); another worktree's isn't held. A commit doesn't start
        while another call runs in that worktree."""
        key = os.path.realpath(git_dir)
        with self.lock:
            if key in self.committing:
                raise Answer(_("a commit is under way in this worktree (its hooks are running): nothing else changes "
                               "its index or HEAD until it ends; nothing was run"))
            if self.writers.get(key):
                raise Answer(_("another git call is changing this worktree; the commit wasn't started, try it again "
                               "when that one ends"))
            self.committing.add(key)
        try:
            yield
        finally:
            with self.lock:
                self.committing.discard(key)

    def write_message(self, ctx: dict, data: bytes) -> None:
        """A message a project's hook changed, written into COMMIT_EDITMSG: never created, no link followed, not
        blocking (a FIFO), and only a regular file with one link that is ours (a hard link would carry the write to
        another file); truncated only once that is known."""
        fd = self.git_dir_fd(ctx)
        try:
            f = os.open(MESSAGE_FILE, os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=fd)
            try:
                st = os.fstat(f)
                if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_uid != os.getuid():
                    raise OSError(errno.EPERM, f"{MESSAGE_FILE} is not a plain file of the git dir's")
                os.ftruncate(f, 0)
                write_fd(f, data)
            finally:
                os.close(f)
        finally:
            os.close(fd)

    @contextlib.contextmanager
    def worktree_lock(self, git_dir):
        """Worktree-writing operations run one at a time per worktree (r3 S-e)."""
        with self.lock:
            lk = self.wt_locks.setdefault(str(git_dir), threading.Lock())
        with lk:
            yield

    def place(self, project: str, doc: dict, projects: dict, cwd: str, call) -> dict:
        """Where init and clone run: the working folder inside the project's own folders (no repo needed yet)."""
        here = pathlib.Path(cwd)
        if not here.is_absolute():
            raise Answer(_("the working folder isn't an absolute path; nothing was run"))
        for c in call.cdirs:
            here = here / c
        real = pathlib.Path(os.path.realpath(here))
        if self.claimant(real, projects) != project:
            raise Answer(_("{path} isn't inside {project}'s own folders, where its git is served: use a worktree inside "
                           "the project; nothing was run", path=real, project=project))
        pol = self.policy_for(project, doc, projects)
        import registry
        d = registry.dirs(doc)
        readable = [p for p in (d.get("workspace"), d.get("runtime")) if p] + [pathlib.Path(r) for r in pol.get("read") or []]
        return {"project": project, "doc": doc, "pol": pol, "cwd": real, "top": None, "git_dir": None, "common": None,
                "readable": readable, "record": None}

    @contextlib.contextmanager
    def queued(self, project: str):
        """A slot of the project's (git_broker.concurrency), waiting for one behind at most git_broker.queue others."""
        sem = self.slot(project)
        if not sem.acquire(blocking=False):
            with self.lock:
                if self.waiting.get(project, 0) >= setting("queue", 16):
                    raise Answer(_("{n} calls of {project}'s already wait for their turn; nothing was run",
                                   n=self.waiting[project], project=project))
                self.waiting[project] = self.waiting.get(project, 0) + 1
            try:
                sem.acquire()
            finally:
                with self.lock:
                    self.waiting[project] -= 1
        try:
            yield
        finally:
            sem.release()

    def proved(self, ws: pathlib.Path, nonce: str) -> bool:
        if not re.fullmatch(r"[0-9a-f]{32}", nonce):
            return False
        try:
            fd = open_below(ws, [".hub-run", "git"])
        except OSError:
            return False
        try:
            st = os.stat(nonce, dir_fd=fd, follow_symlinks=False)
            if not stat.S_ISREG(st.st_mode):
                return False
            os.unlink(nonce, dir_fd=fd)
            return True
        except OSError:
            return False
        finally:
            os.close(fd)

    def overlap(self, project: str, doc: dict, projects: dict) -> str | None:
        """Why the project isn't served: another sandboxed project's write roots hold its nonce folder, or the two share
        a root (that project could prove it)."""
        import isolation
        mine = project_roots(doc)
        ws = registry_ws(doc)
        if isolation.in_system_tmp(ws):
            return _("{project} isn't served: its workspace is in the temp area every sandboxed project writes; "
                     "nothing was run", project=project)
        nonce = pathlib.Path(os.path.realpath(ws)) / ".hub-run" / "git"
        repos = [pathlib.Path(r["git"]) for r in self.records(project)]
        for other, odoc in sorted(projects.items()):
            if other == project or (odoc.get("enforce") or {}).get("sandbox") is not True:
                continue
            theirs = project_roots({**odoc, "name": other})
            if any(within(nonce, r) for r in theirs) or set(mine) & set(theirs):
                return _("{project} isn't served: {other}'s folders hold or share its own, so {other} could act as it; "
                         "nothing was run", project=project, other=other)
            if (held := next((g for g in repos if any(within(g, r) for r in theirs)), None)):
                return _("{project} isn't served: its repo {path} is inside {other}'s folders, which {other} writes; "
                         "nothing was run", project=project, path=held, other=other)
        return None

    def records(self, project: str) -> list[dict]:
        try:
            return json.loads(repos_file(self.state, project).read_text()).get("repos") or []
        except (OSError, ValueError):
            return []

    def claimant(self, path: pathlib.Path, projects: dict) -> str | None:
        best = None
        for name, d in projects.items():
            if (d.get("enforce") or {}).get("sandbox") is not True:
                continue
            for r in project_roots({**d, "name": name}):
                if within(path, r) and (best is None or len(r.parts) > len(best[1].parts)):
                    best = (name, r)
        return best[0] if best else None

    def context(self, project: str, doc: dict, projects: dict, cwd: str, call) -> dict:
        here = pathlib.Path(cwd)
        if not here.is_absolute():
            raise Answer(_("the working folder isn't an absolute path; nothing was run"))
        for c in call.cdirs:
            here = here / c
        try:
            real = pathlib.Path(os.path.realpath(here))
        except OSError:
            raise Answer(_("the working folder can't be resolved; nothing was run")) from None
        if self.claimant(real, projects) != project:
            raise Answer(_("{path} isn't inside {project}'s own folders, where its git is served: use a worktree inside "
                           "the project; nothing was run", path=real, project=project))
        found = gitdirs.dirs(real)
        if not found:
            raise Answer(_("fatal: not a git repository: {path}", path=real), 128)
        common = pathlib.Path(os.path.realpath(found.common))
        if found.git_dir != found.common and not gitdirs.confirmed(found):
            raise Answer(_("this worktree's pointers don't agree with its repo; nothing was run"))
        ws_git = pathlib.Path(os.path.realpath(registry_ws(doc))) / ".git"
        if (st := switch_state(project, doc, self.state)) != REBUILT:   # the record decides, never repos.json (r5)
            if st == MISMATCH:
                raise Answer(_("{project}'s switch record doesn't match its workspace now (moved, or its repo replaced): "
                               "it stays fenced and isn't served until the owner rebuilds it; nothing was run",
                               project=project))
            raise Answer(_("{project}'s git goes through the platform (enforce.git), but its repo isn't rebuilt yet: "
                           "the owner runs the rebuild; git can't write here until then; nothing was run",
                           project=project))
        rec = self.recorded(project, common)
        if rec is None:
            if common == ws_git:
                raise Answer(_("{project}'s git goes through the platform (enforce.git), but its repo isn't rebuilt yet: "
                               "the owner runs the rebuild; git can't write here until then; nothing was run",
                               project=project))
            raise Answer(_("this repo ({path}) isn't one the platform made for {project}; nothing was run", path=common,
                           project=project))
        pol = self.policy_for(project, doc, projects)
        import registry
        d = registry.dirs(doc)
        readable = [p for p in (d.get("workspace"), d.get("runtime")) if p] + [pathlib.Path(r) for r in pol.get("read") or []]
        return {"project": project, "doc": doc, "pol": pol, "cwd": real, "top": found.top, "git_dir": found.git_dir,
                "common": common, "readable": readable, "record": rec}

    def recorded(self, project: str, common: pathlib.Path) -> dict | None:
        try:
            recs = json.loads(repos_file(self.state, project).read_text()).get("repos") or []
        except (OSError, ValueError):
            return None
        for r in recs:
            if r.get("git") == str(common):
                try:
                    st = os.lstat(common)
                except OSError:
                    return None
                ok = stat.S_ISDIR(st.st_mode) and (st.st_dev, st.st_ino) == (r.get("dev"), r.get("ino"))
                return r if ok else None
        return None

    def slot(self, project: str) -> threading.BoundedSemaphore:
        with self.lock:
            if project not in self.slots:
                self.slots[project] = threading.BoundedSemaphore(max(1, setting("concurrency", 8)))
            return self.slots[project]

    # ---------- running git ----------

    def env(self, call_env: dict, extra: dict | None = None) -> dict[str, str]:
        """From scratch (r1 S4): a fixed PATH, HOME and LANG; the request's allowlisted variables; the broker's own."""
        return {"PATH": "/usr/bin:/bin", "LANG": "C", **call_env, "HOME": str(self.etc / "home"),
                "GIT_CONFIG_GLOBAL": str(self.etc / "gitconfig"), "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_NO_REPLACE_OBJECTS": "1", "GIT_TERMINAL_PROMPT": "0", "GIT_EDITOR": ":",
                "GIT_SEQUENCE_EDITOR": ":", **git_allow.ENV_FORCED, **(extra or {})}

    def hardened(self, hooks: bool = False, ctx: dict | None = None, land: str | None = None) -> list[str]:
        """The hooks folder and the settings every git of the broker's runs with. hooks: the platform's (git_hooks), for a
        commit in the project's own repo; any other git there (ctx names the project's own repo) gets the ref guard
        alone (git-broker.md, slice 5d); everything else an empty folder. With the guard: its copy checked first (it
        fails closed, never skipped), and its settings as -c pairs after the request's own: the protected refs, the
        memory checkout's mark (ctx["memory"]), land's one line. Ref packing off: its one transaction lists every ref."""
        guarded = hooks or (ctx is not None and ctx.get("git_dir") is not None and self.own_repo(ctx))
        land = land or (ctx or {}).get("land")
        folder = self.etc / ("hooks" if hooks else "guard" if guarded else "no-hooks")
        out = ["-c", f"core.hooksPath={folder}", "-c", "core.fsmonitor=false", "-c", "maintenance.auto=false",
               "-c", "transfer.fsckObjects=true", "-c", "gc.packRefs=false"]
        if guarded:
            guard = folder / git_hooks.GUARD_HOOK
            if not (guard.is_file() and not guard.is_symlink() and os.access(guard, os.X_OK)):
                raise Answer(_("the platform's ref guard isn't in place ({path}); nothing was run", path=guard))
            prot = sorted(self.guarded_refs(ctx)) if ctx is not None else [SELF_CHECK_REF]
            out += ["-c", "refguard.protected=" + ",".join(prot)]
            if ctx is not None and ctx.get("memory"):
                out += ["-c", "refguard.memory=1"]
            if land:
                out += ["-c", f"refguard.land={land}"]
        return out

    def guarded_refs(self, ctx: dict) -> set[str]:
        """What the ref guard keeps to land and the memory checkout: the default branch's refs, and the memory branch."""
        import memory_paths
        return {r.lower() for r in self.protected(ctx)} | {f"refs/heads/{memory_paths.BRANCH}"}

    def p1_argv(self, ctx: dict, args: list[str], gopts=(), hooks: bool = False) -> list[str]:
        import seatbelt
        prof = seatbelt.git_writer_profile(ctx["pol"], [ctx["common"]], ctx["readable"], self.git_paths)
        return [SANDBOX_EXEC, "-p", prof, self.git, *gopts, *self.hardened(hooks, ctx), *args]

    def run(self, conn, argv: list[str], cwd, env: dict, timeout: float, stdin_from_conn: bool = True,
            capture: bool = False, stdin_data: bytes | None = None, gate=None) -> tuple[int, bytes]:
        """Run argv, stdin from the caller's I frames, from stdin_data, or nothing; stdout and stderr streamed back (or
        stdout captured). At the timeout the process group is stopped (_stop: git removes its lock files) (exit 124).
        gate (git_hooks.Gate): git gets the hook pipes (git_hooks.FDS_VAR); each request is answered by the gate, the
        timeout paused meanwhile. The loop ends with git's own output, never at the request pipe's end: a detached
        child of git's could hold that open."""
        piped = stdin_from_conn or stdin_data is not None
        fds = ()
        if gate is not None:
            req_r, req_w = os.pipe()
            try:
                ver_r, ver_w = os.pipe()
            except OSError:
                os.close(req_r)
                os.close(req_w)
                raise
            env = {**env, git_hooks.FDS_VAR: f"{req_w},{ver_r}"}
            fds = (req_w, ver_r)
        try:
            proc = subprocess.Popen(argv, cwd=str(cwd), env=env, stdin=subprocess.PIPE if piped else subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True, pass_fds=fds)
        except BaseException:
            if gate is not None:
                for fd in (req_r, req_w, ver_r, ver_w):
                    os.close(fd)
            raise
        for fd in fds:
            os.close(fd)
        if stdin_data is not None:
            threading.Thread(target=_feed, args=(proc, stdin_data), daemon=True).start()
        elif stdin_from_conn:
            threading.Thread(target=self._pump_stdin, args=(conn, proc), daemon=True).start()
        sel = selectors.DefaultSelector()
        sel.register(proc.stdout, selectors.EVENT_READ, b"O")
        sel.register(proc.stderr, selectors.EVENT_READ, b"E")
        if gate is not None:
            sel.register(req_r, selectors.EVENT_READ, b"H")
        streams = 2
        pending = bytearray()
        out = bytearray()
        deadline = time.monotonic() + timeout
        killed = False
        try:
            while streams:
                left = deadline - time.monotonic()
                if left <= 0:
                    killed = True
                    _stop(proc)
                    break
                for key, _ev in sel.select(timeout=min(left, 0.5)):
                    fd = key.fileobj if isinstance(key.fileobj, int) else key.fileobj.fileno()
                    chunk = os.read(fd, 1 << 16)
                    if not chunk:
                        sel.unregister(key.fileobj)
                        streams -= key.data != b"H"
                        continue
                    if key.data == b"H":
                        pending += chunk
                        deadline += self._answer_hooks(gate, pending, ver_w)
                    elif capture and key.data == b"O":
                        out += chunk
                    else:
                        send(conn, key.data, chunk)
        except BaseException:
            _stop(proc)   # the caller went away, or a check failed unexpectedly: git never outlives its call
            proc.wait()
            raise
        finally:
            sel.close()
            for f in (proc.stdout, proc.stderr):
                f.close()
            if gate is not None:
                os.close(req_r)
                os.close(ver_w)
        code = proc.wait()
        if killed:
            send(conn, b"E", (_("git: stopped after {s} seconds (the platform's limit for one call)", s=int(timeout))
                              + "\n").encode())
            return TIMED_OUT, bytes(out)
        return (128 - code if code < 0 else code), bytes(out)

    def _answer_hooks(self, gate, pending: bytearray, ver_w: int) -> float:
        """Every whole request in pending answered with its verdict byte; returns the seconds spent (the call's
        timeout doesn't count them). A request over the forwarder's cap is refused and the pipe left unread."""
        spent = 0.0
        while len(pending) >= 4:
            n = int.from_bytes(pending[:4], "big")
            if gate.broken:
                del pending[:]   # after a request over the limit, nothing more is read as a request
                break
            if n > git_hooks.REQUEST_MAX:
                verdict = gate.refuse(_("git: a hook's request is over its limit; the commit is refused"))
                gate.broken = True
                del pending[:]
            elif len(pending) < 4 + n:
                break
            else:
                payload = bytes(pending[4:4 + n])
                del pending[:4 + n]
                t = time.monotonic()
                try:
                    verdict = gate.answer(payload)
                finally:
                    spent += time.monotonic() - t
            try:
                os.write(ver_w, bytes([verdict & 0xFF]))
            except OSError:
                pass
        return spent

    def _pump_stdin(self, conn, proc) -> None:
        try:
            while True:
                got = recv(conn)
                if not got or got[0] != b"I" or not got[1]:
                    break
                proc.stdin.write(got[1])
                proc.stdin.flush()
        except (OSError, ValueError):
            pass
        finally:
            try:
                proc.stdin.close()
            except OSError:
                pass

    def finish(self, conn, code: int) -> int:
        send(conn, b"X", json.dumps({"code": code}).encode())
        return code

    # ---------- the operations ----------

    def p1_op(self, conn, ctx: dict, call, stdin: bytes | None = None) -> int:
        timeout = setting("long_timeout_s", 1800) if call.op == "gc" else setting("timeout_s", 600)
        pinned = {"GIT_INDEX_FILE": str(pathlib.Path(ctx["git_dir"]) / ctx["index_name"])} if ctx.get("index_name") else {}
        env = self.env(call.env, {"GIT_DIR": str(ctx["git_dir"]), "GIT_WORK_TREE": str(ctx["top"]), **pinned})
        if call.op == "commit":
            self.check_index(ctx)
            return self.finish(conn, self.commit(conn, ctx, call, env, timeout, stdin))
        if call.op == "apply-cached":
            return self.finish(conn, self.apply_cached(conn, ctx, call, env, timeout))
        code, _o = self.run(conn, self.p1_argv(ctx, [call.sub, *call.args], call.gopts), ctx["cwd"], env, timeout,
                            stdin_data=stdin)
        return self.finish(conn, code)

    def own_repo(self, ctx: dict) -> bool:
        """The project's own repo (its workspace's, as recorded) or a linked worktree of it: the repos the platform's
        hooks serve. Scratch repos get none (a test's commit in a temp repo is never gated)."""
        ws = registry_ws(ctx["doc"])
        return bool(ws) and os.path.realpath(ctx["common"]) == os.path.realpath(pathlib.Path(ws) / ".git")

    def commit(self, conn, ctx: dict, call, env: dict, timeout: float, stdin: bytes | None) -> int:
        """git commit under P1, with the platform's hooks answered (git_hooks.Gate) in the project's own repo. After
        it, whatever made the commit: a new commit whose tree holds a path that folds to HEAD or a gitlink (B2, for the
        forms whose index isn't the one checked before, commit -a or a pathspec, with --no-verify), or one made in the
        project's own repo without its hooks asked (a forwarder that didn't run, M2), has its branch (or a detached HEAD)
        put back by compare-and-swap, when it is this call's commit (its parent is HEAD from before)."""
        verify = True
        for o, _v in call.opts:
            if o in ("-n", "--no-verify"):
                verify = False
            elif o == "--verify":
                verify = True
        own = self.own_repo(ctx)
        # the worktree held for the whole commit, the memory checkout's included, and whether it is that checkout told
        # inside the hold: nothing moves its HEAD between the look and the commit (5a's code review, 1)
        with self.holding(ctx["git_dir"]) if own else contextlib.nullcontext():
            memory = own and self.memory_worktree(ctx)   # the platform's notes: no project hooks, only notes
            ctx = {**ctx, "memory": memory}   # its writes (the commit, a put-back) carry the ref guard's memory mark
            hooks = own and not memory
            gate = git_hooks.Gate(self, conn, ctx, call) if hooks else None
            ref, before = self.head_of(ctx)
            code, _o = self.run(conn, self.p1_argv(ctx, [call.sub, *call.args], call.gopts, hooks=hooks), ctx["cwd"],
                                env, timeout, stdin_data=stdin, gate=gate)
            made = gate.made if gate is not None else None
        if made is not None:
            # the commit git made, as HEAD was when post-commit ran: what a post-commit hook did from another worktree
            # (the branch moved on past it) doesn't hide it (slice 2's code review, 3)
            ref_after, after = made
            if code != 0 or after is None or after == before or ref_after != ref:
                return code
        else:
            ref_after, after = self.head_of(ctx)
            if code != 0 or after is None or after == before or ref_after != ref or self.parent(ctx, after) != before:
                return code   # nothing new, or not this call's commit (another call moved the branch meanwhile)
        why = None
        wanted = ["pre-commit", *(["commit-msg"] if ctx["doc"].get("commits") == "conventional" else [])]
        if memory and (bad := self.memory_problems(ctx, after)):
            why = _("a memory branch holds only plain notes ({what})", what=bad[0])
        elif hooks and verify and any(h not in gate.seen for h in wanted):
            why = _("the platform's hooks didn't run for this commit")
        else:
            heads, links = self.tree_entries(ctx, after)
            if heads:
                why = _("a tracked path named HEAD can't be committed through the platform ({path})", path=heads[0])
            elif links:
                why = _("a submodule entry can't be committed through the platform ({path})", path=links[0])
        if why is None:
            return code
        target = ref or "HEAD"   # a detached HEAD is put back itself
        deref = [] if ref else ["--no-deref"]
        args = ["update-ref", *deref, "-m", "commit refused by the platform", target, before, after] if before else \
            ["update-ref", "-d", target, after]   # a first commit: its branch goes, as before it
        r = subprocess.run(self.p1_argv(ctx, args), cwd=str(ctx["cwd"]), env=env, capture_output=True, timeout=60,
                           stdin=subprocess.DEVNULL)
        put = r.returncode == 0
        send(conn, b"E", ((_("git: {why}; the commit {oid} was taken back, {ref} is where it was", why=why,
                              oid=after[:12], ref=target) if put else
                           _("git: {why}; the commit {oid} couldn't be taken back ({ref} moved meanwhile)", why=why,
                             oid=after[:12], ref=target)) + "\n").encode())
        return 1

    def memory_problems(self, ctx: dict, commit: str) -> list[str]:
        """What a memory branch may not hold in a commit's whole tree (memory_paths' rule), read under P1."""
        import memory_paths
        env = self.env({}, {"GIT_DIR": str(ctx["git_dir"])})
        r = subprocess.run(self.p1_argv(ctx, ["ls-tree", "-r", "-z", commit]), cwd=str(ctx["cwd"]), env=env,
                           capture_output=True, timeout=60, stdin=subprocess.DEVNULL)
        if r.returncode != 0:
            return ["its tree can't be read"]
        entries = set()
        for rec in r.stdout.decode(errors="surrogateescape").split("\0"):
            if rec:
                meta, path = rec.split("\t", 1)
                mode, _kind, obj = meta.split()
                entries.add((mode, obj, path))
        return memory_paths._problems(entries)

    def parent(self, ctx: dict, commit: str) -> str | None:
        """A commit's first parent (None for a root commit), read under P1."""
        env = self.env({}, {"GIT_DIR": str(ctx["git_dir"])})
        r = subprocess.run(self.p1_argv(ctx, ["rev-parse", "-q", "--verify", f"{commit}^1^{{commit}}"]),
                           cwd=str(ctx["cwd"]), env=env, capture_output=True, text=True, timeout=60,
                           stdin=subprocess.DEVNULL)
        return r.stdout.strip() if r.returncode == 0 else None

    def head_of(self, ctx: dict) -> tuple[str | None, str | None]:
        """(the branch HEAD names, HEAD's commit), read under P1: the branch None when HEAD is detached, the commit None
        when it is unborn."""
        env = self.env({}, {"GIT_DIR": str(ctx["git_dir"])})
        r = subprocess.run(self.p1_argv(ctx, ["symbolic-ref", "-q", "HEAD"]), cwd=str(ctx["cwd"]), env=env,
                           capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
        ref = r.stdout.strip() if r.returncode == 0 else None
        r = subprocess.run(self.p1_argv(ctx, ["rev-parse", "-q", "--verify", "HEAD^{commit}"]), cwd=str(ctx["cwd"]),
                           env=env, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
        return ref, (r.stdout.strip() if r.returncode == 0 else None)

    def tree_entries(self, ctx: dict, commit: str) -> tuple[list[str], list[str]]:
        """(paths that fold to HEAD, gitlinks) in a commit's whole tree."""
        env = self.env({}, {"GIT_DIR": str(ctx["git_dir"])})
        r = subprocess.run(self.p1_argv(ctx, ["ls-tree", "-r", "-t", "-z", "--full-tree", commit]), cwd=str(ctx["cwd"]),
                           env=env, capture_output=True, timeout=120, stdin=subprocess.DEVNULL)
        heads, links = [], []
        for rec in r.stdout.split(b"\0"):
            if b"\t" not in rec:
                continue
            meta, path = rec.split(b"\t", 1)
            if folds_to_head(path.rsplit(b"/", 1)[-1]):
                heads.append(path.decode("utf-8", errors="replace"))
            if meta.startswith(b"160000"):
                links.append(path.decode("utf-8", errors="replace"))
        if r.returncode != 0:
            heads.append("?")   # an unreadable tree isn't passed
        return heads, links

    def common_fd(self, ctx: dict) -> int:
        """The repo's common dir, its device and inode as recorded: a folder above it swapped for a link (a scratch
        repo lives where the project writes) leads to another inode, which is refused (slice b's review, 1)."""
        fd = os.open(ctx["common"], DIRF)
        st = os.fstat(fd)
        if (st.st_dev, st.st_ino) != ((ctx.get("record") or {}).get("dev"), (ctx.get("record") or {}).get("ino")):
            os.close(fd)
            raise Answer(_("this repo's git dir was replaced since the platform recorded it; nothing was run"))
        return fd

    def git_dir_fd(self, ctx: dict) -> int:
        """The request's git dir: the common dir as recorded (common_fd), and a linked worktree's admin dir walked
        from it without following a link."""
        fd = self.common_fd(ctx)
        common = pathlib.Path(os.path.realpath(ctx["common"]))
        gd = pathlib.Path(os.path.realpath(ctx["git_dir"]))
        if gd == common:
            return fd
        try:
            parts = gd.relative_to(common).parts
        except ValueError:
            os.close(fd)
            raise Answer(_("this worktree's git dir isn't inside its repo's; nothing was run")) from None
        try:
            for part in parts:
                nfd = os.open(part, DIRF, dir_fd=fd)
                os.close(fd)
                fd = nfd
        except BaseException:
            os.close(fd)
            raise
        return fd

    def hash_len(self, ctx: dict) -> int:
        fd = os.open(ctx["common"], DIRF)
        try:
            data = read_at(fd, "config", CONFIG_CAP) or b""
        finally:
            os.close(fd)
        return 32 if re.search(rb"(?im)^\s*objectformat\s*=\s*sha256\s*$", data) else 20

    def bad_entries(self, data: bytes | None, ctx: dict) -> tuple[list[str], list[str]]:
        """(paths that fold to HEAD, gitlinks) in an index: B2's check (r2 B2), and no submodule entry (the owner's
        decision: none is served; the slice's review, N1)."""
        import git_fence
        if not data:
            return [], []
        try:
            entries, _odd, link = git_fence.read_index(data, self.hash_len(ctx))
        except ValueError:
            raise Answer(_("the index can't be read to check it; nothing was run")) from None
        if link:
            raise Answer(_("a split index can't be checked; nothing was run"))
        heads = [p.decode("utf-8", errors="replace") for p, _m in entries if folds_to_head(p)]
        links = [p.decode("utf-8", errors="replace") for p, m in entries if m & 0o170000 == 0o160000]
        return heads, links

    def check_index(self, ctx: dict) -> None:
        """B2 for commit (r1 S8): the tree a commit is written from holds no path that folds to HEAD."""
        fd = self.git_dir_fd(ctx)
        try:
            data = read_at(fd, "index", INDEX_CAP)
        finally:
            os.close(fd)
        heads, links = self.bad_entries(data, ctx)
        if heads:
            raise Answer(_("a tracked path named HEAD can't be committed through the platform ({path}): a file of that "
                           "name is a git-dir shape; nothing was run", path=heads[0]))
        if links:
            raise Answer(_("a submodule entry can't be committed through the platform ({path}): submodules aren't "
                           "served (the owner's decision); nothing was run", path=links[0]))

    def apply_cached(self, conn, ctx: dict, call, env: dict, timeout: float) -> int:
        """apply --cached on a copy of the index in the git dir, under the broker's index.lock (r3 S-e); the copy is
        checked (B2) and only then becomes the index."""
        fd = self.git_dir_fd(ctx)
        lock = copy = None
        try:
            try:
                lock = os.open("index.lock", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o644,
                               dir_fd=fd)
            except FileExistsError:
                raise Answer(_("fatal: Unable to create '{path}': File exists (another git process seems to be running "
                               "in this repository)", path=ctx["git_dir"] / "index.lock"), 128) from None
            copy = f"index.broker-{secrets.token_hex(6)}"
            current = read_at(fd, "index", INDEX_CAP)
            if current is not None:
                c = os.open(copy, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o644, dir_fd=fd)
                try:
                    write_fd(c, current)
                finally:
                    os.close(c)
            env = {**env, "GIT_INDEX_FILE": str(ctx["git_dir"] / copy)}
            code, _o = self.run(conn, self.p1_argv(ctx, [call.sub, *call.args], call.gopts), ctx["cwd"], env, timeout)
            if code != 0:
                return code
            data = read_at(fd, copy, INDEX_CAP)
            if data is None:
                return code
            heads, links = self.bad_entries(data, ctx)
            if heads or links:
                text = _("a tracked path named HEAD can't enter the index through the platform ({path}): a file of that "
                         "name is a git-dir shape; the index is unchanged", path=heads[0]) if heads else \
                    _("a submodule entry can't enter the index through the platform ({path}): submodules aren't served "
                      "(the owner's decision); the index is unchanged", path=links[0])
                send(conn, b"E", (text + "\n").encode())
                return NOT_RUN
            write_fd(lock, data)
            os.close(lock)
            lock = None
            os.replace("index.lock", "index", src_dir_fd=fd, dst_dir_fd=fd)
            return 0
        finally:
            if lock is not None:
                os.close(lock)
                unlink_at(fd, "index.lock")
            if copy:
                unlink_at(fd, copy)
                unlink_at(fd, copy + ".lock")
            os.close(fd)

    # ---------- the config op ----------

    def config_op(self, conn, ctx: dict, call) -> int:
        """config set/unset and remote add/set-url/remove: the allowlist and value rules (git_fence.check_key, narrowed by
        r2 S3), only the registry's own URL for a remote (B4); config.lock first, the edit on a copy, a rename."""
        fd = os.open(ctx["common"], DIRF)
        lock = None
        try:
            st = os.fstat(fd)
            if (st.st_dev, st.st_ino) != (ctx["record"].get("dev"), ctx["record"].get("ino")):
                raise Answer(_("this repo's git dir was replaced since the platform recorded it; nothing was run"))
            lock = self.config_lock(fd)   # before anything is read (r1 nit)
            remotes = {remote_of(k) for k, _v in self._pairs_of(fd)} - {None}
            edits, refs_gone = self.config_edits(ctx, call, remotes)
            for args in edits:
                if args[0].startswith("--"):   # --unset, --remove-section: they add nothing
                    continue
                key, value = args
                if (why := self.config_value_ok(ctx, key, value, remotes | ({remote_of(key)} - {None}), call.op)):
                    raise Answer(git_allow.message(git_allow.Call(git_allow.REFUSED, reason=why)))
            held, lock = lock, None   # edit_config closes it, and removes it unless it became the config
            code, err = self.edit_config(fd, edits, held)
        finally:
            if lock is not None:
                os.close(lock)
                unlink_at(fd, "config.lock")
            os.close(fd)
        if err:
            send(conn, b"E", err.encode())
        if code == 0 and refs_gone:
            code = self.drop_tracking_refs(conn, ctx, refs_gone)
        return self.finish(conn, code)

    def work(self) -> pathlib.Path:
        """A folder of the broker's own in the private temp folder (never the system's, which projects write)."""
        import tempfile
        private_tmp = self.tmp
        return pathlib.Path(tempfile.mkdtemp(prefix="git-broker-", dir=private_tmp()))

    def _pairs_of(self, fd: int) -> list[tuple[str, str | None]]:
        import git_fence
        import shutil
        data = read_at(fd, "config", CONFIG_CAP)
        if data is None:
            return []
        work = self.work()
        try:
            (work / "config").write_bytes(data)
            return git_fence.config_pairs(work / "config", work)
        except git_fence.Unreadable as e:
            raise Answer(_("the repo's config can't be read ({why}); nothing was run", why=e)) from None
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def config_edits(self, ctx: dict, call, remotes: set[str]) -> tuple[list[list[str]], str | None]:
        """The `git config --file` edits for this op, and the remote whose tracking refs go."""
        op, pos = call.op, call.pos
        if op == "config-set":
            return [[pos[0], pos[1]]], None
        if op == "config-unset":
            key = pos[0]
            low = key.lower()
            if low.startswith(("extensions.", "core.repositoryformatversion")):
                raise Answer(git_allow.message(git_allow.Call(git_allow.REFUSED, reason=_(
                    "{key} says how the repo is stored", key=key))))
            return [["--unset", key]], None
        name = pos[1]
        if op == "remote-add":
            if name in remotes:
                raise Answer(_("error: remote {name} already exists.", name=name), 3)
            return [[f"remote.{name}.url", pos[2]], [f"remote.{name}.fetch", f"+refs/heads/*:refs/remotes/{name}/*"]], None
        if name not in remotes:
            raise Answer(_("error: No such remote: '{name}'", name=name), 2)
        if op == "remote-set-url":
            return [[f"remote.{name}.url", pos[2]]], None
        return [["--remove-section", f"remote.{name}"]], name

    def config_value_ok(self, ctx: dict, key: str, value: str, remotes: set[str], op: str | None = None) -> str | None:
        import git_fence
        low = key.lower()
        section, _s, rest = low.partition(".")
        sub, _d, name = rest.rpartition(".")
        if section == "submodule":
            return _("submodules aren't served (the owner's decision)")
        if section == "remote" and name in ("pushurl", "push"):
            return _("{key}: pushes go only where the platform computes it", key=key)
        own = ()
        if section == "remote" and name == "url":
            origin = ((ctx["doc"].get("paths") or {}).get("origin") or "").strip()
            if origin and value.strip() == origin:
                own = (origin,)   # a local registry remote (a platform-owned path, as url_ok allows the memory repos)
            elif op == "remote-add" and (ctx.get("record") or {}).get("workspace") is False:
                if (why := self.scratch_url(ctx, value)):
                    return why
            else:
                return _("{key}: only the URL the registry declares for {project}", key=key, project=ctx["project"])
        if section == "branch" and name == "merge" and value.lower() in {r.lower() for r in self.protected(ctx)}:
            return _("{key}: {ref} is the default branch's", key=key, ref=value)
        why = git_fence.check_key(key, value, remotes, own)
        if why == "key":
            return _("{key} isn't one of the settings a project changes", key=key)
        if why == "value":
            return _("{key}: that value isn't allowed", key=key)
        return None

    def scratch_url(self, ctx: dict, value: str) -> str | None:
        """Why a scratch repo's `remote add` URL isn't taken (None: it is): https only, no credentials or spaces, and a
        host in the project's network list, as a fetch from that URL is checked (git_network.route)."""
        import git_network
        m = git_network.HTTPS.fullmatch(value)
        if not m:
            low = value.lower()
            if low.startswith("https://"):
                return _("{url}: an https URL with credentials or spaces in it isn't taken", url=value)
            if low.startswith("http://"):
                return _("{url}: plain http isn't taken: https only", url=value)
            return _("{url}: a scratch repo's remote is an https URL without credentials (the registry's own URL is "
                     "the only other)", url=value)
        if not value.startswith("https://"):
            return _("{url}: write the scheme as https:// (git looks for a helper by the scheme as written)", url=value)
        host = m.group(1).lower().rstrip(".")
        if not git_network.host_allowed(host, ctx["pol"].get("network") or []):
            return _("{host} isn't in {project}'s network list (the registry's network, which the owner sets)",
                     host=host, project=ctx["project"])
        return None

    def protected(self, ctx: dict) -> set[str]:
        """The default branch's refs: an upstream naming one is refused (r2 S3), and only land moves one (the ref guard,
        slice 5d). The registry's branch when it names one; else the broker's default, main and master."""
        if (b := (ctx["doc"].get("paths") or {}).get("branch")):
            return {f"refs/heads/{b}"}
        return {f"refs/heads/{b}" for b in {getattr(self, "default_branch", "main"), "main", "master"}}

    def config_lock(self, fd: int) -> int:
        """config.lock, created exclusively and not following a link: the owner's concurrent git waits or fails."""
        try:
            return os.open("config.lock", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o644,
                           dir_fd=fd)
        except FileExistsError:
            raise Answer(_("error: could not lock config file: config.lock exists (another git is changing it); nothing "
                           "was run"), 255) from None

    def edit_config(self, fd: int, edits: list[list[str]], lock: int) -> tuple[int, str]:
        """With config.lock held: the config read without following a link, edited as a copy in the private temp folder
        by `git config --file`, written into the lock, renamed over config. Never in place. The lock is this call's
        to close and, unless it became the config, remove."""
        done = False
        import shutil
        work = None
        try:
            work = self.work()
            data = read_at(fd, "config", CONFIG_CAP) or b""
            (work / "config").write_bytes(data)
            err = ""
            for args in edits:
                r = self._git_config_file(work / "config", args)
                if r.returncode != 0:
                    return r.returncode, r.stderr.replace(str(work / "config"), "config")
                err += r.stderr
            write_fd(lock, (work / "config").read_bytes())
            os.close(lock)
            lock = None
            os.replace("config.lock", "config", src_dir_fd=fd, dst_dir_fd=fd)
            done = True
            return 0, err
        finally:
            if work is not None:
                shutil.rmtree(work, ignore_errors=True)
            if lock is not None:
                os.close(lock)
            if not done:
                unlink_at(fd, "config.lock")

    def drop_tracking_refs(self, conn, ctx: dict, remote: str) -> int:
        env = self.env({}, {"GIT_DIR": str(ctx["git_dir"]), "GIT_WORK_TREE": str(ctx["top"])})
        code, out = self.run(conn, self.p1_argv(ctx, ["for-each-ref", "--format=%(refname)", f"refs/remotes/{remote}/"]),
                             ctx["cwd"], env, setting("timeout_s", 600), stdin_from_conn=False, capture=True)
        if code != 0:
            return code
        refs = [r for r in out.decode(errors="replace").splitlines() if r.startswith(f"refs/remotes/{remote}/")]
        if not refs:
            return 0
        lines = "".join(f"delete {r}\n" for r in refs).encode()
        proc = subprocess.run(self.p1_argv(ctx, ["update-ref", "--stdin"]), cwd=str(ctx["cwd"]), env=env, input=lines,
                              capture_output=True, timeout=setting("timeout_s", 600), start_new_session=True)
        if proc.stderr:
            send(conn, b"E", proc.stderr)
        return proc.returncode

    def submodule_update(self, conn, ctx: dict) -> int:
        """`submodule update` answered as done with nothing run, where there is no submodule: no gitlink and no
        .gitmodules in the worktree's index (read through the git dir's descriptor), and no .gitmodules entry of any
        kind in the worktree (read without following a link). Otherwise refused: submodules aren't served."""
        fd = self.git_dir_fd(ctx)
        try:
            data = read_at(fd, "index", INDEX_CAP)
        finally:
            os.close(fd)
        _heads, links = self.bad_entries(data, ctx)
        import git_fence
        entries = git_fence.read_index(data, self.hash_len(ctx))[0] if data else []
        found = links[0] if links else next((p.decode("utf-8", errors="replace") for p, _m in entries
                                             if p.lower() == b".gitmodules"), None)
        if found is None and ctx.get("top") is not None:
            try:
                tfd = self.top_fd(ctx)
            except OSError as e:   # a link on the way to the worktree, or a folder gone: not a place to answer for
                raise Answer(git_allow.message(git_allow.Call(git_allow.REFUSED, reason=_(
                    "the worktree can't be read without following a link ({why})", why=e.strerror or e)))) from None
            try:
                os.stat(".gitmodules", dir_fd=tfd, follow_symlinks=False)
                found = ".gitmodules"
            except FileNotFoundError:
                pass
            finally:
                os.close(tfd)
        if found is not None:
            raise Answer(git_allow.message(git_allow.Call(git_allow.REFUSED, reason=_(
                "submodules aren't served (the owner's decision): this repo has one ({path})", path=found))))
        return self.finish(conn, 0)

    def top_fd(self, ctx: dict) -> int:
        """The worktree's top folder, walked from the deepest of the project's roots without following a link."""
        top = pathlib.Path(os.path.realpath(ctx["top"]))
        root = max((r for r in project_roots(ctx["doc"]) if within(top, r)), key=lambda r: len(r.parts), default=None)
        if root is None:
            raise Answer(_("{path} isn't inside {project}'s own folders; nothing was run", path=top,
                           project=ctx["project"]))
        return open_below(root, top.relative_to(root).parts)

    def scratch_remove(self, conn, project: str, projects: dict, cwd: str, path) -> int:
        """scratch-remove {path}: a hook repo of the pre-commit framework's removed whole (see platform_op): a recorded
        scratch repo directly in <workspace>/.brunna/pre-commit/, the workspace resolved and nothing below it (a link
        there, made by the project, would point the removal at its own clone elsewhere), walked without following a
        link. Any other repo is refused: a session's own clone keeps history only it has."""
        if not isinstance(path, str) or not path or "\0" in path:
            raise Answer(_("scratch-remove takes the repo's folder; nothing was removed"))
        here = pathlib.Path(cwd)
        if not here.is_absolute():
            raise Answer(_("the working folder isn't an absolute path; nothing was run"))
        import policy
        doc = {**projects[project], "name": project}
        ws = registry_ws(doc)
        if not ws or not policy.git_platform(doc):
            raise Answer(_("only a hook repo of the pre-commit framework's ({home}/<repo>) is removed this way; "
                           "nothing was removed", home="PRE_COMMIT_HOME"))
        ws_real = pathlib.Path(os.path.realpath(ws))
        home = policy.platform_dir(ws_real, doc) / "pre-commit"
        want = pathlib.Path(os.path.abspath(here / path))
        try:
            parent_real = pathlib.Path(os.path.realpath(want.parent))
        except OSError:
            parent_real = None
        if parent_real != home or want.name in ("", ".", "..") or "/" in want.name:
            raise Answer(_("only a hook repo of the pre-commit framework's ({home}/<repo>) is removed this way; "
                           "nothing was removed", home=home))
        real = home / want.name
        git = real / ".git"
        rec = next((r for r in self.records(project) if r.get("git") == str(git)), None)
        if rec is None or rec.get("workspace") is not False:
            raise Answer(_("{path} isn't a scratch repo the platform made for {project} (its workspace's repo is never "
                           "removed); nothing was removed", path=real, project=project))
        key = os.path.realpath(git)
        with self.queued(project):
            with self.lock:
                if self.running.get(key) or key in self.removing:
                    raise Answer(_("a git call is running in {path}; nothing was removed", path=real))
                self.removing.add(key)
            try:
                st = self._remove(project, ws_real, real, rec)
                self.drop_record(project, git, st)
            except OSError as e:
                raise Answer(_("{path} couldn't be removed whole ({why}); its record was kept", path=real,
                               why=e.strerror or e)) from None
            finally:
                with self.lock:
                    self.removing.discard(key)
        return self.finish(conn, 0)

    def _remove(self, project: str, ws: pathlib.Path, real: pathlib.Path, rec: dict) -> os.stat_result:
        """The repo's folder, walked from the workspace without following a link; its .git checked against the record;
        nothing else of git's inside it (another .git at any depth, any case: a nested repo or a linked worktree, nor
        a recorded repo or a worktree's gitdir pointing there); then everything in it removed and the folder itself.
        Returns its .git's stat, to drop the record it matches."""
        parent = open_below(ws, real.relative_to(ws).parts[:-1])
        try:
            wfd = os.open(real.name, DIRF, dir_fd=parent)
            try:
                gfd = os.open(".git", DIRF, dir_fd=wfd)
                try:
                    st = os.fstat(gfd)
                    if (st.st_dev, st.st_ino) != (rec.get("dev"), rec.get("ino")):
                        raise Answer(_("{path}'s git dir was replaced since the platform recorded it; nothing was "
                                       "removed", path=real))
                    try:
                        lfd = os.open("worktrees", DIRF, dir_fd=gfd)
                    except FileNotFoundError:
                        linked = []
                    else:
                        try:
                            linked = os.listdir(lfd)
                        finally:
                            os.close(lfd)
                    if linked:
                        raise Answer(_("{path} has linked worktrees: remove them first (git worktree remove); nothing "
                                       "was removed", path=real))
                finally:
                    os.close(gfd)
                inside = nested_git(wfd)
                if inside is None:
                    inside = self.held_inside(project, real)
                if inside is not None:
                    raise Answer(_("{path} holds another repo or worktree ({inside}): it isn't removed with it; nothing "
                                   "was removed", path=real, inside=inside))
                remove_below(wfd)
            finally:
                os.close(wfd)
            os.rmdir(real.name, dir_fd=parent)
        finally:
            os.close(parent)
        return st

    def held_inside(self, project: str, real: pathlib.Path) -> str | None:
        """A recorded repo of the project's, or a linked worktree of one (its admin dir's gitdir), that lies inside
        real (other than real's own .git): the path, else None."""
        own = str(real / ".git")
        for r in self.records(project):
            g = pathlib.Path(r.get("git") or "")
            if str(g) != own and within(g, real):
                return str(g)
            try:
                gfd = os.open(g, DIRF)
            except OSError:
                continue
            try:
                try:
                    wfd = os.open("worktrees", DIRF, dir_fd=gfd)
                except OSError:
                    continue
                try:
                    for name in os.listdir(wfd):
                        try:
                            afd = os.open(name, DIRF, dir_fd=wfd)
                        except OSError:
                            continue
                        try:
                            data = read_at(afd, "gitdir", 4096) or b""
                        except OSError:
                            return str(g / "worktrees" / name)   # can't be read: held, to be safe
                        finally:
                            os.close(afd)
                        p = os.fsdecode(data.strip())
                        if p and within(pathlib.Path(os.path.realpath(p)), real):
                            return p
                finally:
                    os.close(wfd)
            finally:
                os.close(gfd)
        return None

    def drop_record(self, project: str, git: pathlib.Path, st: os.stat_result) -> None:
        """The record of exactly this repo (its path, device and inode) dropped."""
        f = repos_file(self.state, project)
        with self.lock:
            try:
                recs = json.loads(f.read_text()).get("repos") or []
            except (OSError, ValueError):
                return
            keep = [r for r in recs if (r.get("git"), r.get("dev"), r.get("ino")) != (str(git), st.st_dev, st.st_ino)]
            hubconf.write_atomic(f, json.dumps({"repos": keep}, indent=1) + "\n")

    # ---------- making a repo ----------

    def make_repo(self, project: str, path, check=None) -> pathlib.Path:
        """A repo for the project at path (inside its own folders), made by the platform (r3 S-a): the folder made
        through no-follow descriptors and its real path taken from the descriptor; `git init --template=` under the
        init profile, whose only writable folder is <real path>/.git; then the config replaced whole (the keys init
        wrote that the allowlist holds, plus the presets), the platform folder made, and the repo recorded (real path,
        device and inode of its .git)."""
        if (why := unsupported()):
            raise Answer(_("git through the platform isn't supported on this system ({why}); nothing was run", why=why))
        self.ready()
        projects = self.projects()
        import policy
        try:   # an entry read line by line (the index can't be read): no profile is built from it
            policy.refuse_roster(project, projects.get(project))
        except policy.RosterOnly as e:
            raise Answer(str(e)) from None
        doc = {**projects[project], "name": project}
        want = pathlib.Path(os.path.abspath(path))
        roots = project_roots(doc)
        base = next((r for r in sorted(roots, key=lambda r: -len(r.parts))
                     if within(pathlib.Path(os.path.realpath(want.parent)) / want.name, r)), None)
        if base is None:
            raise Answer(_("{path} isn't inside {project}'s own folders; nothing was run", path=want, project=project))
        rel = (pathlib.Path(os.path.realpath(want.parent)) / want.name).relative_to(base)
        fd = open_below(base, rel.parts, create=True)
        try:
            real = real_of(fd)
            if check is not None:   # the caller's rules again, on the folder the no-follow walk reached
                check(real)
            try:
                os.stat(".git", dir_fd=fd, follow_symlinks=False)
                raise Answer(_("{path} already holds a .git; nothing was run", path=real))
            except FileNotFoundError:
                pass
        finally:
            os.close(fd)
        pol = self.policy_for(project, doc, projects)
        st = self.init_at(doc, pol, real)
        ws = registry_ws(doc)
        self.record(project, real / ".git", st, workspace=bool(ws) and real == pathlib.Path(os.path.realpath(ws)))
        return real

    def readable_of(self, doc: dict, pol: dict) -> list[pathlib.Path]:
        """What P1 and the init profile may read: the project's workspace, its runtime folder and its policy read."""
        import registry
        d = registry.dirs(doc)
        return [pathlib.Path(p) for p in (d.get("workspace"), d.get("runtime")) if p] + \
            [pathlib.Path(r) for r in pol.get("read") or []]

    def init_at(self, doc: dict, pol: dict, real: pathlib.Path, object_format: str | None = None,
                more=()) -> os.stat_result:
        """`git init --template=` at real (a folder the caller made and checked) under the init profile, whose only
        writable folder is <real>/.git; then the config replaced whole (the keys init wrote that the allowlist holds,
        then more, then the presets not given), and the platform folder made. Returns the new .git's stat (make_repo
        records it; the rebuild records it after its swap). Records nothing."""
        import git_fence
        import seatbelt
        prof = seatbelt.git_init_profile(pol, real / ".git", [*self.readable_of(doc, pol), real], self.git_paths)
        fmt = [f"--object-format={object_format}"] if object_format else []
        r = subprocess.run([SANDBOX_EXEC, "-p", prof, self.git, *self.hardened(), "init", "-q", "--template=", *fmt,
                            "-b", self.default_branch, str(real)], cwd=str(real), env=self.env({}),
                           capture_output=True, text=True, timeout=setting("timeout_s", 600), stdin=subprocess.DEVNULL,
                           start_new_session=True)
        if r.returncode != 0:
            raise Answer(_("git init failed: {why}", why=r.stderr.strip()[-300:]), r.returncode)
        gfd = open_below(real, [".git"])
        try:
            pairs = self._pairs_of(gfd)
            keep = [(k, v) for k, v in pairs if v is not None and git_fence.check_key(k, v, set()) is None]
            have = {k.lower() for k, _v in keep}
            keep += [(k, v) for k, v in more if k.lower() not in have or k.lower().split(".")[0] != "core"]
            have |= {k.lower() for k, _v in more}
            keep += [(k, v) for k, v in PRESETS if k.lower() not in have]
            self.replace_config(gfd, keep)
            try:
                os.mkdir(names.current("repo_dir"), 0o755, dir_fd=gfd)
            except FileExistsError:
                pass
            return os.fstat(gfd)
        finally:
            os.close(gfd)

    def replace_config(self, fd: int, pairs) -> None:
        import shutil
        lock = self.config_lock(fd)
        work = None
        try:
            work = self.work()
            (work / "config").write_bytes(b"")
            for k, v in pairs:
                r = self._git_config_file(work / "config", ["--add", k, v])
                if r.returncode != 0:
                    raise Answer(_("the config couldn't be written: {why}", why=r.stderr.strip()[-200:]))
            write_fd(lock, (work / "config").read_bytes())
            os.close(lock)
            lock = None
            os.replace("config.lock", "config", src_dir_fd=fd, dst_dir_fd=fd)
        finally:
            if lock is not None:
                os.close(lock)
                unlink_at(fd, "config.lock")
            if work is not None:
                shutil.rmtree(work, ignore_errors=True)

    def record(self, project: str, git: pathlib.Path, st: os.stat_result, workspace: bool) -> None:
        f = repos_file(self.state, project)
        with self.lock:
            f.parent.mkdir(parents=True, exist_ok=True)
            try:
                recs = json.loads(f.read_text()).get("repos") or []
            except (OSError, ValueError):
                recs = []
            recs = [r for r in recs if r.get("git") != str(git) and (r.get("workspace") is not False or present(r))]
            recs.append({"git": str(git), "dev": st.st_dev, "ino": st.st_ino, "workspace": workspace, "at": now()})
            hubconf.write_atomic(f, json.dumps({"repos": recs}, indent=1) + "\n")


def repo_keys(ctx: dict) -> list[str]:
    """What a call is counted under in Broker.running: its git dir and its repo's common dir (real paths)."""
    return [os.path.realpath(ctx[k]) for k in ("git_dir", "common") if ctx.get(k) is not None]


def present(rec: dict) -> bool:
    """A recorded repo's .git is still the one recorded (its device and inode); a scratch repo's record that isn't is
    dropped when the next repo is recorded (the repos file doesn't grow by one record per hook repo cloned)."""
    try:
        st = os.lstat(rec.get("git") or "")
    except (FileNotFoundError, NotADirectoryError):
        return False
    except (OSError, ValueError):
        return True   # can't be told (a permission, a bad value): the record stays
    return stat.S_ISDIR(st.st_mode) and (st.st_dev, st.st_ino) == (rec.get("dev"), rec.get("ino"))


def usable(dfd: int) -> None:
    """An open folder made readable, writable and searchable by its owner when it isn't (git and tools make some
    read-only); through its descriptor, never a path."""
    mode = os.fstat(dfd).st_mode
    want = stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR
    if mode & want != want:
        os.fchmod(dfd, (mode & 0o7777) | want)


def nested_git(dfd: int, depth: int = 0, top: bool = True) -> str | None:
    """The first entry below an open folder named .git (any case), other than the folder's own top .git (whose
    inside isn't walked), as a relative path; None when there is none. Links are never followed."""
    if depth > REMOVE_DEPTH:
        raise OSError(errno.ELOOP, "too deep")
    usable(dfd)
    for name in sorted(os.listdir(dfd)):
        if name.casefold() == ".git":
            if top and name == ".git":
                continue
            return name
        st = os.stat(name, dir_fd=dfd, follow_symlinks=False)
        if stat.S_ISDIR(st.st_mode):
            sub = os.open(name, DIRF, dir_fd=dfd)
            try:
                if (found := nested_git(sub, depth + 1, top=False)) is not None:
                    return f"{name}/{found}"
            finally:
                os.close(sub)
    return None


def remove_below(dfd: int, depth: int = 0) -> None:
    """Everything in an open folder removed, without following a link; a folder git or a tool made read-only made
    writable first. Raises OSError for what can't be removed (never silent)."""
    if depth > REMOVE_DEPTH:
        raise OSError(errno.ELOOP, "too deep")
    usable(dfd)
    for name in os.listdir(dfd):
        st = os.stat(name, dir_fd=dfd, follow_symlinks=False)
        if stat.S_ISDIR(st.st_mode):
            sub = os.open(name, DIRF, dir_fd=dfd)
            try:
                remove_below(sub, depth + 1)
            finally:
                os.close(sub)
            os.rmdir(name, dir_fd=dfd)
        else:
            os.unlink(name, dir_fd=dfd)


WINDOW_OPS = {"add", "rm-cached", "write-tree", "stash create", "stash store", "stash drop", "stash apply",
              "checkout-paths", "apply", "reset"}


def window_refusal(call) -> str | None:
    """Why a call naming an in-flight index isn't of the window's forms (git-broker.md step 3 slice 3: what lint-staged
    and pre-commit write, M6), else None. Nothing that moves HEAD or a branch; checkout of paths from the index only;
    apply to the worktree only."""
    op = call.op
    names_ = {o for o, _v in call.opts}
    ok = op in WINDOW_OPS
    if op == "checkout-paths":
        # from the index only, and never --force: lint-staged hides a partially staged file's unstaged part with
        # checkout --force only after saving it as a patch inside the git dir, which isn't served (the owner's question,
        # m12032257-b881); when that save fails it still checks out, and the unstaged part was lost (measured, lint-staged
        # 16). Refused, its run fails with nothing changed. pre-commit's checkout -- . has no --force.
        before = call.args[:call.args.index("--")] if "--" in call.args else call.args
        ok = "--" in call.args and not [a for a in before if not a.startswith("-")] \
            and not {"-f", "--force"} & names_   # parsed: -fq is -f (the code review, 1)
    elif op == "apply":
        ok = not names_ & {"--index", "--cached", "-3", "--3way", "--intent-to-add", "-N"}
    elif op == "reset":   # a hook tool's revert: the in-flight index and the worktree back to HEAD, HEAD unmoved
        ok = [a for a in call.args if a not in ("-q", "--quiet")] == ["--hard", "HEAD"]
    elif op == "stash apply":   # its revert's second half: the backup stash, with its index
        ok = "--index" in names_
    if ok:
        return None
    return _("git {sub} isn't one of the writes a commit's pre-commit hook may make to its in-flight index (staging, "
             "the stash's create, store, drop and apply --index, checking paths out of the index, applying to the "
             "worktree, reset --hard HEAD); nothing was run", sub=call.sub)


def git_network_url(arg: str) -> bool:
    import git_network
    return git_network.looks_like_url(arg)


def _sub(a: Answer, sub) -> Answer:
    a.sub = sub
    return a


def _stop(proc, grace: float | None = None) -> None:
    """The process group: SIGTERM first, so git removes its lock files (an index.lock left behind blocks the owner's git
    and the project's, which can't remove it under the fence); SIGKILL after the grace for whatever is left."""
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        return
    try:
        proc.wait(timeout=STOP_GRACE_S if grace is None else grace)
    except subprocess.TimeoutExpired:
        pass
    try:   # whatever of the group is left
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def _feed(proc, data: bytes) -> None:
    try:
        proc.stdin.write(data)
    except (OSError, ValueError):
        pass
    finally:
        try:
            proc.stdin.close()
        except OSError:
            pass


def serving_text() -> str:
    """What the service says once it serves after a start that couldn't (bin/git-broker.py)."""
    return _("the platform's git broker is serving")


def raise_nofile(target: int = 8192) -> int:
    """The service's open-file limit raised toward target (launchd's default soft limit is 256): each call holds a
    connection, pipes and descriptors. Returns the soft limit now."""
    import resource
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    want = target if hard == resource.RLIM_INFINITY else min(target, hard)
    if soft != resource.RLIM_INFINITY and soft < want:
        try:
            resource.setrlimit(resource.RLIMIT_NOFILE, (want, hard))
        except (ValueError, OSError):
            pass
    return resource.getrlimit(resource.RLIMIT_NOFILE)[0]


def remote_of(key: str) -> str | None:
    """The remote a config key names (remote.<name>.<key>, the name may hold dots), else None."""
    section, _d, rest = key.partition(".")
    name, _d, _k = rest.rpartition(".")
    return name if section.lower() == "remote" and name else None


def registry_ws(doc: dict):
    import registry
    return registry.dirs(doc)["workspace"]
