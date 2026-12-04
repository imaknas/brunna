#!/bin/sh -c exec${IFS}"${0%/*}/py"${IFS}"$0"${IFS}"$@"
"""Linux: what a sandboxed project's sessions load settings, hooks and tools from, made read-only for its own services,
jobs and capability runs (the landlock adapter's runtime-folders-locked; docs/design/capabilities.md, "12-04: the
protected files on Linux"). Landlock only grants whole trees, so a file inside the writable workspace can't be carved
out of it; instead the process enters a user and mount namespace of its own, where those paths are re-bound read-only,
before Landlock and seccomp are applied (landlock.restrict). Only those paths: the rest of the workspace stays writable.
Standard library only (ctypes); the new mount API (open_tree, mount_setattr, move_mount: Linux 5.12, below the 6.7 the
port rules need), so every bind goes through a descriptor opened without following a link.

What is bound, from the neutral policy (policy.protect_roots, protect, protect_folders; the same names Seatbelt denies):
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
that fails.
Not covered (a bind holds what was there when the process started): a protected file that isn't there yet outside the
runtime and protected folders (a file at the top of the workspace, or anywhere deeper), a protected name deeper than the
top of the workspace and its checkouts, and one replaced from outside while the process runs (renamed over, removed and
made again, checked out by git): the bind keeps the old one and the new one is writable inside. A running service is
restarted for that: snapshot() is recorded as it starts and compared by render-services (isolation.locks_stale), up to
15 minutes later; a job or capability run keeps it until it ends. macOS denies all of these by name
(runtime-files-locked); here the platform's renderer also reports what it didn't write (render-project-settings).
Links inside a bound folder are left as they are, their targets as writable as before (as on macOS).

The process maps only its own uid and gid (caps drop at exec as usual), and its ambient and bounding capabilities are
cleared before the exec, so nothing it runs holds a capability in the namespace; Landlock then refuses every mount,
unmount and remount from inside (landlock.py, "mounts"). The working folder is entered again once the binds are made
(a working folder inside a bound one would still reach the old, writable view).

Whether this machine can do it is tried, never guessed from the distribution (probe(): the whole sequence, on a
throwaway folder, in a child process, once per process). Ubuntu 23.10 and later refuse it to unprivileged processes
(kernel.apparmor_restrict_unprivileged_userns=1): an AppArmor profile for the platform's Python allows it, which the
owner installs once with sudo (apparmor_command(); the platform never runs sudo). Without it, a sandboxed project's
services, jobs and capability runs are refused (isolation.unmet), never run with these paths writable.

  spec(pol) → {workspace, roots, names} | None     what a plan carries (None: nothing to bind)
  check_spec(d) → spec                             a spec read back from a plan file (ValueError when it isn't one)
  enter(spec)                                      this process into its namespace with the binds made (OSError)
  probe() → None | (kind, why)                     kind: "apparmor" (the profile is what's missing) or "other"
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
    flags = os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        fd = os.open(name, flags, dir_fd=dirfd)
    except FileNotFoundError:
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
            cfd = os.open(e, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fd)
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


def _checkouts(ws: int, roots: list[dict]) -> list[tuple[str, int]]:
    """(relative path, O_PATH fd) of each folder in a runtime folder's writable entries: the checkouts its sessions
    work in. A link there is not one (left as it is)."""
    out = []
    for r in roots:
        for w in r["writable"]:
            rel = f"{r['name']}/{w}"
            fd = _walk(ws, rel, ".")
            if fd is None:
                continue
            try:
                if not stat.S_ISDIR(os.fstat(fd).st_mode):
                    continue
                rfd = os.open(".", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC, dir_fd=fd)
                try:
                    entries = sorted(os.listdir(rfd))
                finally:
                    os.close(rfd)
                for e in entries:
                    try:
                        cfd = os.open(e, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fd)
                    except FileNotFoundError:
                        continue
                    if stat.S_ISDIR(os.fstat(cfd).st_mode):
                        out.append((f"{rel}/{e}", cfd))
                    else:
                        os.close(cfd)
            finally:
                os.close(fd)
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
    fd = os.open(path, os.O_PATH | os.O_CLOEXEC)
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


def enter(sp: dict) -> list[str]:
    """This process into its own user and mount namespace, with sp's paths bound (the module header). Returns what was
    bound read-only (relative to the workspace), each checked read-only afterwards. Raises OSError at the first thing
    that fails: the caller runs nothing."""
    ws_path = sp["workspace"]
    try:
        ws = os.open(ws_path, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
    except FileNotFoundError:
        return []   # no workspace on this machine: nothing its sessions load is there, and it can't make one
    opened: list[int] = [ws]
    locked: list[str] = []
    try:
        # made before anything else, as the user: the runtime folders and their writable entries, so they are there
        # to bind (an empty folder: git doesn't see it); never through a link
        for r in sp["roots"]:
            fd = _step(ws, r["name"], r["name"], make=True)
            opened.append(fd)
            if not stat.S_ISDIR(os.fstat(fd).st_mode):
                raise OSError(errno.ENOTDIR, f"{r['name']} in {ws_path} is not a folder")
            for w in r["writable"]:
                opened.append(_step(fd, w, f"{r['name']}/{w}", make=True))
        for m in sp.get("make") or []:   # the protected folders, so there is something to bind (empty)
            opened.append(_step(ws, m, m, make=True))
        want = os.fstat(ws)
        _unshare()
        checks = []
        # the workspace, and every other place its file system shows it (found before any bind of ours): a write there
        # reaches the same files, and Landlock's rule on the workspace's folder holds there too
        for route in [ws_path, *_routes(ws_path)]:
            # opened again: a descriptor from before reaches the old namespace's mounts, which can't be cloned from here
            try:
                rfd = os.open(route, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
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
            mine: list[str] = []
            _lock_place(rfd, "", sp, opened, mine)
            # the checkouts only now, walked from the workspace through the binds just made (one opened before would
            # bind under the read-only folder's old view, where nothing sees it); with the checkouts' folder read-only
            # (not sp["open"]) they are read-only whole already
            for rel, fd in _checkouts(rfd, sp["roots"]) if sp.get("open") else []:
                opened.append(fd)
                held = []
                for x in [*sp["roots"], *sp["names"]]:
                    if (h := _walk(fd, x["name"], rel)) is not None:
                        held.append(h)
                opened += held
                if held:   # pinned first, whenever anything in it is bound: one moved away could be replaced by a
                    fd = _bind(fd, ro=None)   # folder of its own under that name, with its own protected files
                    opened.append(fd)
                _lock_place(fd, rel, sp, opened, mine)
            checks.append((rfd, route, mine))
            if route == ws_path:
                locked = mine
        # nothing it runs keeps a capability here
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


def snapshot(sp: dict | None) -> dict[str, str | None]:
    """What a service's binds hold, by identity ("<dev>:<inode>", None where nothing is there), taken before it starts
    and again by render-services: a bind holds the file or folder it was made on, so one replaced from outside since
    (renamed over, removed and made again, checked out by git), or a protected name made since where nothing was, is
    writable in the running service's namespace until it restarts (render-services restarts it on a difference). The
    top of the workspace only: a service's checkouts' folder is read-only whole (not sp["open"])."""
    if not sp:
        return {}
    out: dict[str, str | None] = {}
    for rel in [*(r["name"] for r in sp["roots"]), *(n["name"] for n in sp["names"])]:
        path = os.path.join(sp["workspace"], rel)
        try:
            st = os.lstat(path)
        except OSError:
            out[rel] = None
            continue
        # the inode number alone isn't enough: one removed and made again often gets the same number back; its birth
        # time is new (statx; st_birthtime where the OS has it), and stays as it is while the file is written in place
        born = getattr(st, "st_birthtime", None)
        born = _birth_ns(path) if born is None else int(born * 1e9)
        out[rel] = f"{st.st_dev}:{st.st_ino}:{born if born is not None else st.st_ctime_ns}"
    return out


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
