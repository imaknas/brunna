#!/bin/sh -c exec${IFS}"${0%/*}/py"${IFS}"$0"${IFS}"$@"
"""Linux: what a sandboxed project's sessions load settings, hooks and tools from, made read-only for its own services,
jobs and capability runs (the landlock adapter's runtime-folders-locked; docs/design/capabilities.md, "12-04: the
protected files on Linux"). Landlock only grants whole trees, so a file inside the writable workspace can't be carved
out of it; instead the process enters a user and mount namespace of its own, where those paths are re-bound read-only,
before Landlock and seccomp are applied (landlock.restrict). Only those paths: the rest of the workspace stays writable.
Standard library only (ctypes); the new mount API (open_tree, mount_setattr, move_mount: Linux 5.12, below the 6.7 the
port rules need), so every bind goes through a descriptor opened without following a link.

What is bound, from the neutral policy (policy.protect_roots, protect, protect_folders; the same names Seatbelt denies):
  the workspace itself                         pinned (bound onto itself: it can't be moved aside and made again where
                                               the folder above it is writable); everything below is bound inside it
  each runtime's own folder in the workspace   read-only whole, made first when missing (an empty folder, which git
                                               doesn't see), its writable entries (the checkouts' folder) made when
                                               missing: read-only with the rest for a project's services and scheduled
                                               jobs (they run for long and make no checkout); re-opened read-write for
                                               a capability run and the platform's own work as the project (spec open)
  in each checkout there, when re-opened        its own runtime folders and protected names, read-only, where present;
                                               the checkout itself pinned whenever anything in it is bound (it can't be
                                               moved aside and replaced by one of the process's own)
  each other protected name at the workspace   read-only (a file, or a folder named whole); a folder named only as the
                                               entry itself is pinned (bound onto itself: it can't be moved, removed or
                                               replaced), where present; a protected folder (protect_folders) is made
                                               empty first where missing
  the same wherever else the namespace shows the workspace (another mount of its file system whose root holds it: a
  bind of a parent, a btrfs top level mounted elsewhere), since Landlock's rule on the workspace's folder holds there too
Refused (OSError, nothing run): a link at any of those names or on the way to one (it would be followed to its target,
and the name itself left free), a runtime folder that is a file, a protected file with another hard link (it would
be written through that one), a mount showing only part of the workspace elsewhere, any step of the namespace or a bind
that fails. planted() says the first three from outside, by name, for render-services to alert on; the platform changes
none of them (a link there may be the owner's own).
Nested: in one of the platform's own sandboxes no namespace can be made (its seccomp filter refuses one), so a run
nested there (brunna test, the commit gate's hook, the platform's git as the project, from a service or job) takes the
binds it inherits when held() sees them on the mounts (unforgeable from inside: no mount can be made there), and is
refused otherwise. Inside another tool's sandbox (a coding agent's bubblewrap) the probe says "nested": it has to run
outside that sandbox.
Not covered (a bind holds what was there when the process started): a protected file that isn't there yet outside the
runtime and protected folders (a file at the top of the workspace, or anywhere deeper), a protected name deeper than the
top of the workspace and its checkouts, and one replaced from outside while the process runs (renamed over, removed and
made again, checked out by git): the bind keeps the old one and the new one is writable inside. A running service is
restarted for that: snapshot() is recorded as it starts and compared by render-services (isolation.locks_stale), up to
15 minutes later; a job or capability run keeps it until it ends. macOS denies all of these by name
(runtime-files-locked); here the platform's renderer also reports what it didn't write (render-project-settings).
Links inside a bound folder are left as they are, their targets as writable as before (as on macOS).

The process maps only its own uid and gid (caps drop at exec as usual), and its ambient and bounding capabilities are
cleared before the exec, so nothing it runs holds a capability in the namespace. That is what keeps the new mount API
off the binds (mount_setattr, open_tree, move_mount: EPERM without CAP_SYS_ADMIN; Landlock doesn't handle them);
Landlock refuses mount, umount and pivot_root besides (landlock.py, "mounts"), and the seccomp filter a new user
namespace, where the capabilities would come back. The working folder is entered again once the binds are made (a
working folder inside a bound one would still reach the old, writable view).

Whether this machine can do it is tried, never guessed from the distribution (probe(): the whole sequence in a child
process, on a fresh tmpfs over /tmp inside its own namespace, so it writes nothing to any disk; a yes kept for the
process, a no tried again after RETRY_S). Ubuntu 23.10 and later refuse it to unprivileged processes
(kernel.apparmor_restrict_unprivileged_userns=1): an AppArmor profile for the platform's Python allows it, which the
owner installs once with sudo (apparmor_command(); the platform never runs sudo). Without it, a sandboxed project's
services, jobs and capability runs are refused (isolation.unmet), never run with these paths writable.

  spec(pol, open_entries) → {workspace, roots, names, make, open} | None
                                                   what a plan carries (None: nothing to bind)
  check_spec(d) → spec                             a spec read back from a plan file (ValueError when it isn't one)
  prepare(spec), enter(spec)                       its folders made; this process into its namespace, binds made
  inherited(), held(spec), in_child_userns()       a nested run's binds
  planted(spec) → [why]                            what keeps them from being made, named
  snapshot(spec) → {name: identity}                what a service's binds hold (render-services compares it)
  probe() → None | (kind, why)                     kind: "apparmor" (the profile is what's missing), "nested" (inside
                                                   another sandbox's user namespace) or "other"
  problem() → None | text                          the probe's reason with what to do
  profile_text(python), apparmor_command(), PROFILE_PATH

  landlock_mounts.py --probe                       the child probe() runs (prints ok, or the failed step)
  landlock_mounts.py --apparmor-profile            the profile for the platform's Python, on stdout
"""
from __future__ import annotations

import ctypes
import errno
import os
import pathlib
import stat
import struct
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import hubconf  # noqa: E402

CLONE_NEWUSER, CLONE_NEWNS = 0x10000000, 0x00020000
MS_REC, MS_PRIVATE = 0x4000, 0x40000
# the new mount API (the same numbers on every architecture: added after the unified table)
SYS_OPEN_TREE, SYS_MOVE_MOUNT, SYS_MOUNT_SETATTR = 428, 429, 442
OPEN_TREE_CLONE, AT_EMPTY_PATH, AT_RECURSIVE = 1, 0x1000, 0x8000
MOVE_MOUNT_F_EMPTY_PATH, MOVE_MOUNT_T_EMPTY_PATH = 0x4, 0x40
MOUNT_ATTR_RDONLY = 0x1
PR_CAPBSET_DROP, PR_CAP_AMBIENT, PR_CAP_AMBIENT_CLEAR_ALL = 24, 47, 4
ST_RDONLY = 1
O_PATH = getattr(os, "O_PATH", 0)   # Linux; elsewhere (tests of the pure parts) a plain open

SYSCTL = pathlib.Path("/proc/sys/kernel/apparmor_restrict_unprivileged_userns")
APPARMOR_DIR = pathlib.Path("/etc/apparmor.d")
PROBE_S = 20


def profile_name() -> str:
    import names
    return f"{names.current('product')}-userns"


PROFILE_PATH = APPARMOR_DIR / profile_name()

_libc = None


def libc():
    global _libc
    if _libc is None:
        _libc = ctypes.CDLL(None, use_errno=True)
        _libc.syscall.restype = ctypes.c_long
    return _libc


def _fail(what: str):
    e = ctypes.get_errno()
    raise OSError(e, f"{what}: {os.strerror(e)}")


# ---------- the spec: what a plan carries ----------

def spec(pol: dict, open_entries: bool = False) -> dict | None:
    """The neutral names to bind for this policy's workspace: {workspace, roots: [{name, writable}], names: [{name,
    tree}], make: [name], open: bool}; None when there is no workspace or nothing is protected. Names under a runtime's
    own folder are left out (the folder is bound whole). make: the protected names that are folders (policy
    protect_folders), made empty at the top of the workspace where missing. open: the runtime folders' writable entries
    (the checkouts' folder) re-opened read-write inside them (a capability run, and the platform's own work as the
    project, which makes and removes checkouts); otherwise read-only with the rest (a project's services and
    scheduled jobs, which run for long and make no checkout)."""
    ws = pol.get("workspace")
    roots = [{"name": r["name"], "writable": list(r.get("writable") or [])} for r in pol.get("protect_roots") or []]
    tops = {r["name"] for r in roots}
    names = [{"name": c["name"], "tree": bool(c["tree"])} for c in pol.get("protect") or []
             if pathlib.PurePosixPath(c["name"]).parts[0] not in tops]
    listed = {n["name"] for n in names}
    make = [f for f in pol.get("protect_folders") or [] if f in listed and "/" not in f]
    if not ws or not (roots or names):
        return None
    return {"workspace": os.path.realpath(ws), "roots": roots, "names": names, "make": make, "open": bool(open_entries)}


def _plain(name) -> bool:
    """A relative name of plain components (no ., .., empty or absolute part)."""
    parts = str(name).split("/")
    return isinstance(name, str) and bool(name) and all(p not in ("", ".", "..") for p in parts)


def check_spec(d) -> dict:
    """A spec as a plan file has it, checked (ValueError when it isn't one)."""
    if not isinstance(d, dict) or not isinstance(d.get("workspace"), str) or not d["workspace"].startswith("/"):
        raise ValueError("the plan's locks have no absolute workspace")
    roots, names = d.get("roots"), d.get("names")
    if not isinstance(roots, list) or not all(
            isinstance(r, dict) and _plain(r.get("name")) and "/" not in r["name"]
            and isinstance(r.get("writable"), list) and all(_plain(w) and "/" not in w for w in r["writable"])
            for r in roots):
        raise ValueError("the plan's locked folders are not a list of names")
    if not isinstance(names, list) or not all(
            isinstance(n, dict) and _plain(n.get("name")) and isinstance(n.get("tree"), bool) for n in names):
        raise ValueError("the plan's locked names are not a list of names")
    make, opened = d.get("make"), d.get("open")
    if not isinstance(make, list) or not all(_plain(m) and "/" not in m for m in make) or not isinstance(opened, bool):
        raise ValueError("the plan's locks don't say which folders to make and whether checkouts are writable")
    return {"workspace": d["workspace"], "roots": roots, "names": names, "make": make, "open": opened}


# ---------- walking without following a link ----------

def _step(dirfd: int, name: str, path: str, make: bool = False) -> int | None:
    """An O_PATH descriptor of the entry name in dirfd, never following a link (a link is refused: OSError ELOOP); None
    when missing (made first, as a folder, when make)."""
    flags = O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        fd = os.open(name, flags, dir_fd=dirfd)
    except OSError as e:   # (without O_PATH, where it isn't Linux's, a link refuses the open itself)
        if e.errno == errno.ELOOP:
            raise OSError(errno.ELOOP, f"{path} is a link: a protected name is never followed to what it points to; "
                                       "put the real file or folder back") from None
        if e.errno != errno.ENOENT:
            raise
        fd = None
    if fd is None:
        if not make:
            return None
        os.mkdir(name, dir_fd=dirfd)
        fd = os.open(name, flags, dir_fd=dirfd)
    if stat.S_ISLNK(os.fstat(fd).st_mode):
        os.close(fd)
        raise OSError(errno.ELOOP, f"{path} is a link: a protected name is never followed to what it points to; put "
                                   "the real file or folder back")
    return fd


def _walk(dirfd: int, rel: str, base: str, make: bool = False) -> int | None:
    """rel under dirfd one component at a time (_step); None when a component is missing."""
    fd, here = os.dup(dirfd), base
    try:
        for part in rel.split("/"):
            here = f"{here}/{part}"
            if not stat.S_ISDIR(os.fstat(fd).st_mode):
                return None
            nfd = _step(fd, part, here, make)
            os.close(fd)
            fd = None
            if nfd is None:
                return None
            fd = nfd
        out, fd = fd, None
        return out
    finally:
        if fd is not None:
            os.close(fd)


def _hard_links(fd: int, path: str, skip: set[str] = frozenset()) -> None:
    """A file with another hard link under a folder to be bound read-only is refused: it would be written through the
    other one. skip: entries of the top folder not looked into (its writable ones)."""
    st = os.fstat(fd)
    if stat.S_ISREG(st.st_mode):
        if st.st_nlink > 1:
            raise OSError(errno.EMLINK, f"{path} (a file its sessions load) has {st.st_nlink} names on the disk (hard "
                                        "links): a write through another name would change it past its read-only bind, "
                                        "so its services, jobs and capability runs are refused; remove the other names "
                                        f"(find them with: find <the file system> -samefile {path})")
        return
    if not stat.S_ISDIR(st.st_mode):
        return
    rfd = os.open(".", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC, dir_fd=fd)
    try:
        entries = os.listdir(rfd)
    finally:
        os.close(rfd)
    for e in sorted(entries):
        if e in skip:
            continue
        try:
            cfd = os.open(e, O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fd)
        except FileNotFoundError:
            continue
        try:
            _hard_links(cfd, f"{path}/{e}")
        finally:
            os.close(cfd)


# ---------- the namespace and the binds ----------

def _unshare() -> None:
    """A user and mount namespace of this process's own, mapping only its own uid and gid; mounts private."""
    uid, gid = os.getuid(), os.getgid()
    if libc().unshare(CLONE_NEWUSER | CLONE_NEWNS):
        _fail("unshare")
    for name, text in (("setgroups", "deny\n"), ("uid_map", f"{uid} {uid} 1\n"), ("gid_map", f"{gid} {gid} 1\n")):
        fd = os.open(f"/proc/self/{name}", os.O_WRONLY | os.O_CLOEXEC)
        try:
            os.write(fd, text.encode())
        except OSError as e:
            raise OSError(e.errno, f"{name}: {e.strerror}") from None
        finally:
            os.close(fd)
    if libc().mount(None, b"/", None, MS_REC | MS_PRIVATE, None):
        _fail("mount private")


def _clone(fd: int) -> int:
    t = libc().syscall(SYS_OPEN_TREE, ctypes.c_int(fd), b"",
                       ctypes.c_uint(OPEN_TREE_CLONE | os.O_CLOEXEC | AT_EMPTY_PATH | AT_RECURSIVE))
    if t < 0:
        _fail("open_tree")
    return int(t)


def _set_ro(tree: int, ro: bool) -> None:
    attr = struct.pack("=QQQQ", MOUNT_ATTR_RDONLY if ro else 0, 0 if ro else MOUNT_ATTR_RDONLY, 0, 0)
    buf = ctypes.create_string_buffer(attr, len(attr))
    if libc().syscall(SYS_MOUNT_SETATTR, ctypes.c_int(tree), b"", ctypes.c_uint(AT_EMPTY_PATH | AT_RECURSIVE), buf,
                      ctypes.c_size_t(len(attr))):
        _fail("mount_setattr")


def _attach(tree: int, target: int) -> None:
    if libc().syscall(SYS_MOVE_MOUNT, ctypes.c_int(tree), b"", ctypes.c_int(target), b"",
                      ctypes.c_uint(MOVE_MOUNT_F_EMPTY_PATH | MOVE_MOUNT_T_EMPTY_PATH)):
        _fail("move_mount")


def _bind(fd: int, ro: bool | None) -> int:
    """fd's tree bound onto itself: read-only (ro True), read-write (False), as it is (None, a pin). Returns the new
    mount's descriptor (its root, now attached)."""
    t = _clone(fd)
    try:
        if ro is not None:
            _set_ro(t, ro)
        _attach(t, fd)
    except BaseException:
        os.close(t)
        raise
    return t


def _checkouts(ws: int, roots: list[dict], opened: list[int]) -> list[tuple[str, int]]:
    """(relative path, O_PATH fd) of each folder in a runtime folder's writable entries: the checkouts its sessions
    work in. A link there is not one (left as it is). Every descriptor goes into opened as it is made, so a failure
    half way leaks none."""
    out = []
    for r in roots:
        for w in r["writable"]:
            rel = f"{r['name']}/{w}"
            fd = _walk(ws, rel, ".")
            if fd is None:
                continue
            opened.append(fd)
            if not stat.S_ISDIR(os.fstat(fd).st_mode):
                continue
            rfd = os.open(".", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC, dir_fd=fd)
            try:
                entries = sorted(os.listdir(rfd))
            finally:
                os.close(rfd)
            for e in entries:
                try:
                    cfd = os.open(e, O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fd)
                except FileNotFoundError:
                    continue
                opened.append(cfd)
                if stat.S_ISDIR(os.fstat(cfd).st_mode):
                    out.append((f"{rel}/{e}", cfd))
    return out


def _unescape(s: str) -> str:
    import re
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), s)


def _mountinfo() -> list[dict]:
    """This namespace's mounts: {id, dev, root (the folder of its file system it shows), at (where)}."""
    out = []
    for line in pathlib.Path("/proc/self/mountinfo").read_text().splitlines():
        f = line.split(" ")
        out.append({"id": int(f[0]), "dev": f[2], "root": _unescape(f[3]), "at": _unescape(f[4])})
    return out


def _mount_id(path: str) -> int:
    fd = os.open(path, O_PATH | os.O_CLOEXEC)
    try:
        for line in pathlib.Path(f"/proc/self/fdinfo/{fd}").read_text().splitlines():
            if line.startswith("mnt_id:"):
                return int(line.split(":", 1)[1])
    finally:
        os.close(fd)
    raise OSError(errno.ENOENT, f"no mount id for {path}")


def _within(p: str, top: str) -> bool:
    return top == "/" or p == top or p.startswith(top.rstrip("/") + "/")


def _routes(ws_path: str) -> list[str]:
    """Every other place this namespace shows the workspace's folder: another mount of the same file system whose root
    holds it (a bind of a parent, a btrfs top level mounted elsewhere). A mount showing only part of the workspace is
    refused (OSError): what its sessions load could be written there, under another name."""
    infos = _mountinfo()
    mid = _mount_id(ws_path)
    me = next((m for m in infos if m["id"] == mid), None)
    if me is None:
        raise OSError(errno.ENOENT, f"the mount holding {ws_path} isn't in this namespace's list")
    inner = os.path.normpath(os.path.join(me["root"], os.path.relpath(ws_path, me["at"])))
    out = []
    for m in infos:
        if m["id"] == mid or m["dev"] != me["dev"]:
            continue
        if _within(inner, m["root"]):
            out.append(os.path.normpath(os.path.join(m["at"], os.path.relpath(inner, m["root"]))))
        elif _within(m["root"], inner):
            raise OSError(errno.EXDEV, f"part of the workspace ({m['root']}) is also mounted at {m['at']}, where what "
                                       "its sessions load couldn't be held read-only; unmount it there")
    return out


def _lock_place(place: int, rel: str, sp: dict, opened: list[int], locked: list[str]) -> None:
    """The binds in one place (the workspace, rel "", or a checkout in it): its runtime folders read-only with their
    writable entries back read-write inside, then its other protected names."""
    def at(name: str) -> str:
        return f"{rel}/{name}" if rel else name
    for r in sp["roots"]:
        fd = _walk(place, r["name"], rel or ".")
        if fd is None:
            continue   # a checkout's own runtime folder, not there
        opened.append(fd)
        if not stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError(errno.ENOTDIR, f"{at(r['name'])} is not a folder")
        _hard_links(fd, at(r["name"]), set(r["writable"]))
        # the writable entries cloned as they are now (read-write), before the folder is bound over them; only where
        # they stay writable (sp["open"]): otherwise they are read-only with the rest of the folder
        keep = []
        for w in r["writable"] if sp.get("open") else []:
            wfd = _walk(fd, w, at(r["name"]))
            if wfd is None:
                continue
            opened.append(wfd)
            if stat.S_ISDIR(os.fstat(wfd).st_mode):
                keep.append((w, _clone(wfd)))
                opened.append(keep[-1][1])
        mnt = _bind(fd, ro=True)
        opened.append(mnt)
        locked.append(at(r["name"]))
        for w, tree in keep:   # back read-write, inside the read-only folder
            target = _walk(mnt, w, at(r["name"]))
            if target is None:
                raise OSError(errno.ENOENT, f"{at(r['name'])}/{w} went away while it was bound")
            opened.append(target)
            _set_ro(tree, False)
            _attach(tree, target)
    for n in sp["names"]:
        fd = _walk(place, n["name"], rel or ".")
        if fd is None:
            continue   # not there: a bind can't hold a name that isn't (the module header)
        opened.append(fd)
        if stat.S_ISDIR(os.fstat(fd).st_mode) and not n["tree"]:
            opened.append(_bind(fd, ro=None))   # the entry itself: pinned
            continue
        _hard_links(fd, at(n["name"]))
        opened.append(_bind(fd, ro=True))
        locked.append(at(n["name"]))


def prepare(sp: dict, ws: int | None = None) -> None:
    """As the user, before anything is bound: the runtime folders, their writable entries and the protected folders
    made where missing (empty folders, which git doesn't see), so they are there to bind; never through a link.
    sandboxed-run calls it before it records what a service's binds will hold (snapshot), so the record is taken of
    what is bound. Raises OSError (a link, a runtime folder that is a file)."""
    own = ws is None
    if own:
        ws = os.open(sp["workspace"], O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
    opened: list[int] = []
    try:
        for r in sp["roots"]:
            fd = _step(ws, r["name"], r["name"], make=True)
            opened.append(fd)
            if not stat.S_ISDIR(os.fstat(fd).st_mode):
                raise OSError(errno.ENOTDIR, f"{r['name']} in {sp['workspace']} is not a folder")
            for w in r["writable"]:
                opened.append(_step(fd, w, f"{r['name']}/{w}", make=True))
        for m in sp.get("make") or []:
            opened.append(_step(ws, m, m, make=True))
    finally:
        for fd in opened if not own else [*opened, ws]:
            os.close(fd)


def _status() -> dict[str, str]:
    try:
        text = pathlib.Path("/proc/self/status").read_text()
    except OSError:
        return {}
    return {k: v.strip() for k, v in (line.split(":", 1) for line in text.splitlines() if ":" in line)}


def inherited() -> bool:
    """This process runs in a user namespace of its own, under no_new_privs and a seccomp filter: the shape of one the
    platform's sandbox started (or of another tool's sandbox; held() then looks at the binds themselves). No new
    namespace can be made in the platform's (its filter refuses one), so a run nested there takes its binds as
    inherited or is refused."""
    st = _status()
    return in_child_userns() and st.get("NoNewPrivs") == "1" and st.get("Seccomp") == "2"


def in_child_userns() -> bool:
    """This process runs in a user namespace other than the machine's own (its uid map isn't the whole range): inside
    a sandbox of some kind, the platform's or another tool's (a coding agent's bubblewrap)."""
    if not sys.platform.startswith("linux"):
        return False
    try:
        return pathlib.Path("/proc/self/uid_map").read_text().split()[:3] != ["0", "0", "4294967295"]
    except OSError:
        return False


def _mnt(fd: int) -> int | None:
    try:
        for line in pathlib.Path(f"/proc/self/fdinfo/{fd}").read_text().splitlines():
            if line.startswith("mnt_id:"):
                return int(line.split(":", 1)[1])
    except (OSError, ValueError):
        pass
    return None


def _a_mount(fd: int, parent: int) -> bool:
    """fd is the root of a mount of its own (a bind made on it), not a plain entry of its parent's mount."""
    a, b = _mnt(fd), _mnt(parent)
    return a is not None and b is not None and a != b


def held(sp: dict) -> bool:
    """sp's binds are already in force in this process's namespace, as a run nested in one of the platform's sandboxes
    inherits them: the workspace pinned, each runtime folder and protected folder there read-only (and the checkouts'
    folder too unless sp opens it), each protected name present read-only or pinned, each a mount of its own. Looked
    at on the mounts themselves, so it can't be claimed: from inside a sandbox no mount can be made."""
    try:
        ws = os.open(sp["workspace"], O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
    except OSError:
        return False
    opened = [ws]
    try:
        up = os.open(os.path.dirname(sp["workspace"]) or "/", O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
        opened.append(up)
        if not _a_mount(ws, up):
            return False
        for r in sp["roots"]:
            fd = _walk(ws, r["name"], ".")
            if fd is None:
                return False
            opened.append(fd)
            if not (_a_mount(fd, ws) and os.fstatvfs(fd).f_flag & ST_RDONLY):
                return False
            for w in r["writable"] if not sp.get("open") else []:
                wfd = _walk(fd, w, r["name"])
                if wfd is not None:
                    opened.append(wfd)
                    if not os.fstatvfs(wfd).f_flag & ST_RDONLY:
                        return False
        for n in sp["names"]:
            fd = _walk(ws, n["name"], ".")
            if fd is None:
                if n["name"] in (sp.get("make") or []):
                    return False
                continue
            opened.append(fd)
            parent = _walk(ws, os.path.dirname(n["name"]), ".") if "/" in n["name"] else os.dup(ws)
            if parent is None:
                return False
            opened.append(parent)
            if not _a_mount(fd, parent):
                return False
            pin = stat.S_ISDIR(os.fstat(fd).st_mode) and not n["tree"]
            if not pin and not os.fstatvfs(fd).f_flag & ST_RDONLY:
                return False
        return True
    except OSError:
        return False
    finally:
        for fd in opened:
            try:
                os.close(fd)
            except OSError:
                pass


def enter(sp: dict) -> list[str]:
    """This process into its own user and mount namespace, with sp's paths bound (the module header). Returns what was
    bound read-only (relative to the workspace), each checked read-only afterwards. Raises OSError at the first thing
    that fails: the caller runs nothing. Nested in one of the platform's own sandboxes that holds them already
    (held), the binds are inherited and nothing is made: no namespace can be made there."""
    ws_path = sp["workspace"]
    try:
        ws = os.open(ws_path, O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
    except FileNotFoundError:
        return []   # no workspace on this machine: nothing its sessions load is there, and it can't make one
    nested = inherited()
    if nested and held(sp):
        os.close(ws)
        return []
    try:
        return _enter(sp, ws)
    except OSError as e:
        if not nested:
            raise
        raise OSError(e.errno, f"{e.strerror or e}; it runs inside a sandbox that doesn't hold what its project's "
                               "sessions load read-only (another tool's, such as a coding agent's own), and no "
                               "namespace can be made in it: run it outside that sandbox (from the owner's terminal, "
                               "or the agent's command run outside its sandbox)") from None


def _enter(sp: dict, ws: int) -> list[str]:
    ws_path = sp["workspace"]
    opened: list[int] = [ws]
    locked: list[str] = []
    try:
        prepare(sp, ws)
        want = os.fstat(ws)
        _unshare()
        checks = []
        # the workspace, and every other place its file system shows it (found before any bind of ours): a write there
        # reaches the same files, and Landlock's rule on the workspace's folder holds there too
        for route in [ws_path, *_routes(ws_path)]:
            # opened again: a descriptor from before reaches the old namespace's mounts, which can't be cloned from here
            try:
                rfd = os.open(route, O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
            except OSError:
                if route == ws_path:
                    raise
                continue   # another place it can't get to (a folder above it it can't enter): not a way to it
            opened.append(rfd)
            got = os.fstat(rfd)
            if (got.st_dev, got.st_ino) != (want.st_dev, want.st_ino):
                if route == ws_path:
                    raise OSError(errno.ESTALE, f"{ws_path} changed while it was being bound")
                continue   # covered by another mount there: not a way to it
            # the workspace itself pinned first (bound onto itself): where the folder above it is writable (an
            # allow_write above it, a workspace in the temp area) it could be moved aside and made again, holding
            # files of the process's own; everything below is bound inside the pin, and walked from it
            rfd = _bind(rfd, ro=None)
            opened.append(rfd)
            mine: list[str] = []
            _lock_place(rfd, "", sp, opened, mine)
            # the checkouts only now, walked from the workspace through the binds just made (one opened before would
            # bind under the read-only folder's old view, where nothing sees it); with the checkouts' folder read-only
            # (not sp["open"]) they are read-only whole already
            for rel, fd in _checkouts(rfd, sp["roots"], opened) if sp.get("open") else []:
                held_here = []
                for x in [*sp["roots"], *sp["names"]]:
                    if (h := _walk(fd, x["name"], rel)) is not None:
                        opened.append(h)
                        held_here.append(h)
                if held_here:   # pinned first, whenever anything in it is bound: one moved away could be replaced by
                    fd = _bind(fd, ro=None)   # a folder of its own under that name, with its own protected files
                    opened.append(fd)
                _lock_place(fd, rel, sp, opened, mine)
            checks.append((rfd, route, mine))
            if route == ws_path:
                locked = mine
        # nothing it runs keeps a capability here: without one, no mount call reaches the binds (mount_setattr,
        # open_tree, move_mount, umount: EPERM), and Landlock refuses mount, umount and pivot_root besides
        if libc().prctl(PR_CAP_AMBIENT, PR_CAP_AMBIENT_CLEAR_ALL, 0, 0, 0):
            _fail("clearing ambient capabilities")
        last = int(pathlib.Path("/proc/sys/kernel/cap_last_cap").read_text())
        for cap in range(last + 1):
            if libc().prctl(PR_CAPBSET_DROP, cap, 0, 0, 0):
                _fail(f"dropping capability {cap}")
        for rfd, route, mine in checks:   # each one read-only, seen through a fresh walk from where it is reached
            for rel in mine:
                fd = _walk(rfd, rel, route)
                if fd is None:
                    raise OSError(errno.ENOENT, f"{route}/{rel} can't be found after it was bound")
                try:
                    if not os.fstatvfs(fd).f_flag & ST_RDONLY:
                        raise OSError(errno.EPERM, f"{route}/{rel} is still writable after it was bound")
                finally:
                    os.close(fd)
        try:   # the working folder through the new mounts (one inside a bound folder would reach the old view)
            os.chdir(os.getcwd())
        except OSError as e:
            raise OSError(e.errno, f"the working folder can't be entered again ({e.strerror})") from None
        return locked
    finally:
        for fd in opened:
            try:
                os.close(fd)
            except OSError:
                pass


def planted(sp: dict | None) -> list[str]:
    """What keeps the binds from being made, seen from outside without a namespace: a link at a protected name or on
    the way to one, a protected file with other hard links, a runtime folder that is a file. Each one, by name and why,
    for render-services to alert on: every service, job, capability run and the platform's own work as the project
    (its nightly backup included) is refused until it is put right. Never changed by the platform: a link there may be
    the owner's own, and what it points to is the owner's to decide."""
    if not sp:
        return []
    try:
        ws = os.open(sp["workspace"], O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
    except OSError:
        return []
    out: list[str] = []

    def check(rel: str, fn) -> None:
        fd = None
        try:
            fd = _walk(ws, rel, ".")
            if fd is not None:
                fn(fd)
        except OSError as e:
            out.append(str(e.strerror or e))
        finally:
            if fd is not None:
                os.close(fd)

    def root(r):
        def fn(fd):
            if not stat.S_ISDIR(os.fstat(fd).st_mode):
                raise OSError(errno.ENOTDIR, f"{r['name']} is not a folder: a runtime folder of the project's sessions")
            _hard_links(fd, r["name"], set(r["writable"]))
            for w in r["writable"]:
                wfd = _walk(fd, w, r["name"])
                if wfd is not None:
                    os.close(wfd)
        return fn

    def name(n):
        def fn(fd):
            if not (stat.S_ISDIR(os.fstat(fd).st_mode) and not n["tree"]):
                _hard_links(fd, n["name"])
        return fn
    try:
        for r in sp["roots"]:
            check(r["name"], root(r))
        for n in sp["names"]:
            check(n["name"], name(n))
    finally:
        os.close(ws)
    return out


def snapshot(sp: dict | None) -> dict[str, str | None]:
    """What a service's binds hold, by identity (None where nothing is there), taken once its folders are made
    (prepare) and before it starts, and again by render-services: a bind holds the file or folder it was made on, so
    one replaced from outside since (renamed over, removed and made again, checked out by git), or a protected name made
    since where nothing was, is writable in the running service's namespace until it restarts (render-services
    restarts it on a difference). The top of the workspace only: a service's checkouts' folder is read-only whole (not
    sp["open"])."""
    if not sp:
        return {}
    out: dict[str, str | None] = {}
    for rel in [*(r["name"] for r in sp["roots"]), *(n["name"] for n in sp["names"])]:
        out[rel] = _ident(os.path.join(sp["workspace"], rel))
    return out


def _ident(path: str) -> str | None:
    """A file's or folder's identity: device, inode, the mount it is reached through, and its birth time where the file
    system keeps one (an inode number freed and given again is common). Never the change time: a folder's changes each
    time an entry in it is made or removed, which would restart a service for nothing. A file on a file system with no
    birth time: its content's hash instead (a file written in place restarts it, once)."""
    try:
        st = os.lstat(path)
    except OSError:
        return None
    mnt = None
    if sys.platform.startswith("linux"):
        try:
            fd = os.open(path, O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC)
            try:
                mnt = _mnt(fd)
            finally:
                os.close(fd)
        except OSError:
            pass
    born = getattr(st, "st_birthtime", None)
    born = _birth_ns(path) if born is None else int(born * 1e9)
    extra = "" if born is None else str(born)
    if born is None and stat.S_ISREG(st.st_mode):
        import hashlib
        try:
            with open(path, "rb") as fh:
                extra = "sha256:" + hashlib.sha256(fh.read()).hexdigest()
        except OSError:
            extra = "unreadable"
    return f"{st.st_dev}:{st.st_ino}:{mnt if mnt is not None else ''}:{extra}"


STATX = {"x86_64": 332, "aarch64": 291}
AT_SYMLINK_NOFOLLOW, STATX_BTIME = 0x100, 0x800


def _birth_ns(path: str) -> int | None:
    """statx's birth time of path (not following a link), None where the file system doesn't keep one (the caller then
    uses the change time: a restart too many, never one too few)."""
    import platform
    nr = STATX.get(platform.machine())
    if nr is None or not sys.platform.startswith("linux"):
        return None
    buf = ctypes.create_string_buffer(256)
    if libc().syscall(nr, ctypes.c_int(-100), os.fsencode(path), ctypes.c_int(AT_SYMLINK_NOFOLLOW),
                      ctypes.c_uint(STATX_BTIME), buf):   # AT_FDCWD
        return None
    mask, = struct.unpack_from("=I", buf, 0)
    if not mask & STATX_BTIME:
        return None
    sec, nsec = struct.unpack_from("=qI", buf, 80)
    return sec * 1_000_000_000 + nsec


# ---------- whether this machine can (tried, never guessed) ----------

def _child_probe() -> int:
    """The probe's child: a namespace of its own (as enter makes it), a fresh tmpfs over /tmp in it (so the try leaves
    nothing on any disk), then the whole sequence there: tmp/ws/locked/f must end up read-only, tmp/ws/locked/open
    writable, the capabilities dropped. Prints ok, or the step that failed."""
    try:
        _unshare()
        top = "/tmp" if os.path.isdir("/tmp") else "/mnt"
        if libc().mount(b"tmpfs", top.encode(), b"tmpfs", 0, b"mode=0700"):
            _fail("mount tmpfs")
        folder = os.path.join(top, "ws")
        os.makedirs(folder)
        os.chdir(folder)   # the one it started in may be under the tmpfs now
        enter({"workspace": folder, "roots": [{"name": "locked", "writable": ["open"]}], "names": [], "make": [],
               "open": True})
        try:
            with open(os.path.join(folder, "locked", "f"), "w"):
                pass
            print("fail: a file in the read-only folder could be written")
            return 1
        except OSError as e:
            if e.errno != errno.EROFS:
                print(f"fail: writing the read-only folder: {e.strerror}")
                return 1
        with open(os.path.join(folder, "locked", "open", "f"), "w"):
            pass
    except OSError as e:
        print(f"fail: {e.strerror or e}")
        return 1
    print("ok")
    return 0


def _restricted() -> bool:
    try:
        return SYSCTL.read_text().strip() == "1"
    except OSError:
        return False


RETRY_S = 300
_last: tuple[float, tuple[str, str] | None] | None = None


def probe() -> tuple[str, str] | None:
    """None when this machine lets the platform's Python make the namespace and bind read-only (tried in a child: the
    whole sequence); else (kind, why): kind "apparmor" when AppArmor's restriction on unprivileged user namespaces is
    on (the profile is what's missing), "other" for anything else (a container's seccomp profile, user namespaces off
    in the kernel or by sysctl). A yes is kept for the process; a no is tried again after RETRY_S, so a long-running
    process (the capability runner) sees a profile the owner installed since."""
    global _last
    import time
    now = time.monotonic()
    if _last is None or (_last[1] is not None and now - _last[0] >= RETRY_S):
        _last = (now, _probe_now())
    return _last[1]


def _cache_clear() -> None:
    global _last
    _last = None


probe.cache_clear = _cache_clear


def _probe_now() -> tuple[str, str] | None:
    if not sys.platform.startswith("linux"):
        return ("other", f"user and mount namespaces are Linux only ({sys.platform})")
    try:   # writes nothing: its folder is a tmpfs in the child's own namespace
        r = subprocess.run([sys.executable, "-I", "-B", __file__, "--probe"], capture_output=True, text=True,
                           timeout=PROBE_S)
        got = (r.stdout.strip().splitlines() or [""])[-1]
        if r.returncode == 0 and got == "ok":
            return None
        what = got.removeprefix("fail: ") or (r.stderr.strip().splitlines() or [f"exit {r.returncode}"])[-1]
    except (OSError, subprocess.TimeoutExpired) as e:
        what = str(e)
    # inside another sandbox's user namespace (a coding agent's bubblewrap: Ubuntu's unpriv_bwrap profile refuses its
    # children every capability, and the AppArmor restriction applies to it whatever profile the platform has): no
    # profile helps there; it has to run outside that sandbox
    if in_child_userns():
        return ("nested", f"it runs inside another sandbox's user namespace (a coding agent's own, such as bubblewrap), "
                          f"where no namespace of the platform's can be made ({what})")
    # AppArmor's restriction lets unshare itself succeed and refuses what comes after (the maps, the mounts); unshare
    # refused is something else (a seccomp profile, user namespaces off), whatever the sysctl says
    if _restricted() and not what.startswith("unshare"):
        state = (f"{PROFILE_PATH} is there but doesn't let {python()} make one: install it again"
                 if PROFILE_PATH.exists() else f"{PROFILE_PATH} isn't installed")
        return ("apparmor", f"AppArmor refuses unprivileged user namespaces (kernel.apparmor_restrict_unprivileged_"
                            f"userns=1) and {state} ({what})")
    return ("other", f"a user and mount namespace can't be made here ({what})")


def problem() -> str | None:
    """The probe's reason with what to do, for a refusal and for doctor; None when it works."""
    got = probe()
    if got is None:
        return None
    kind, why = got
    if kind == "apparmor":
        return f"{why}; install the platform's AppArmor profile once: {apparmor_command()}"
    if kind == "nested":
        return (f"{why}; run it outside that sandbox: from the owner's terminal, or as the agent's command run outside "
                "its sandbox")
    return (f"{why}; allow unprivileged user namespaces (kernel.unprivileged_userns_clone, user.max_user_namespaces, "
            "or the container's seccomp and AppArmor profiles)")


# ---------- the AppArmor profile (installed by the owner, once, with sudo) ----------

def python() -> str:
    """The interpreter AppArmor sees exec'd (links resolved): the platform's, which runs sandboxed-run and
    landlock-exec."""
    return os.path.realpath(sys.executable)


def profile_text(py: str | None = None) -> str:
    """The profile: the platform's Python stays unconfined, as every other program of the user's, and may make user
    namespaces (what Ubuntu's own profiles grant browsers and container tools). Whatever that interpreter runs gains
    that, and every venv made from the same CPython (a venv's python is a link to it); not a sandboxed process, whose
    seccomp filter refuses a new user namespace."""
    py = py or python()
    if any(c in py for c in '"\n\\'):
        raise ValueError(f"the interpreter's path can't be written into a profile: {py!r}")
    name = profile_name()
    return (f"# {name}: lets the platform's Python ({py}) make the user and mount namespace a sandboxed project's\n"
            "# services, jobs and capability runs start in, where what its sessions load settings and hooks from is\n"
            f"# bound read-only. Written by {pathlib.Path(__file__).name} --apparmor-profile; installed by the owner.\n"
            "abi <abi/4.0>,\n"
            "include <tunables/global>\n\n"
            f'profile {name} "{py}" flags=(unconfined) {{\n'
            "  userns,\n\n"
            f"  include if exists <local/{name}>\n"
            "}\n")


def apparmor_command() -> str:
    """The one command the owner runs (sudo), printed by init and doctor; the platform never runs it."""
    import shlex
    me = hubconf.sh_py(pathlib.Path(__file__).resolve())
    dest = shlex.quote(str(PROFILE_PATH))
    return f"{me} --apparmor-profile | sudo tee {dest} >/dev/null && sudo apparmor_parser -r {dest}"


if __name__ == "__main__":
    if sys.argv[1:] == ["--probe"]:
        sys.exit(_child_probe())
    if sys.argv[1:] == ["--apparmor-profile"]:
        sys.stdout.write(profile_text())
        sys.exit(0)
    print("usage: landlock_mounts.py --probe | --apparmor-profile", file=sys.stderr)
    sys.exit(2)
