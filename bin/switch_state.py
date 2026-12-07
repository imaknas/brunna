"""The switch record of a project whose git goes through the platform (docs/design/git-broker.md, "Switch state: the
rebuild's record is the authority", r5): <state>/git-broker/<project>/switch.json. While it exists the project is
switched on, whatever its registry entry says; only `brunna git-broker rebuild` writes it and only `brunna git-broker
off` removes it, both under the registry's refresh lock and followed by a publish in the same critical section
(registry.switch_lock, registry.publish_switch).

Its states:
  {"state": "rebuilding", "workspace", "runtime", "ids", "since"}            the rebuild under way: fenced, not rebuilt
  {"state": "rebuilt", "at", "workspace", "runtime", "ids", "git", "since"}   written last
since: when the rebuild began (ISO with its offset), kept by the rebuilt record; what the marks judge starts there
(git-broker.md, slice 6). A record from before it has none.
workspace and runtime are real paths (runtime may be null); ids holds each one's identity (identity() below), and git
the identity of the workspace's .git the rebuild made.

Absent means ENOENT or ENOTDIR only (S5): any other error reading it, or a file that isn't such a record, is
UNREADABLE, which counts as present (fenced) and carries no paths.

Folders are compared by identity, never by path string alone (r3). An identity is "<volume>:<inode>": the volume is
its UUID on macOS (getattrlist ATTR_VOL_UUID, asked on every call, about 25 µs: st_dev alone can change across
reboots, r4 S4, and the System and Data volumes share one, so it can't key a cache), and "dev<st_dev>" elsewhere (Linux: the device number, stable for a
fixed disk; the live stat and realpath comparisons cover the rest). A recorded folder is matched three ways: its
stored identity, a live stat of its recorded real path, and that path's realpath string. overlap() walks:
  - "is" and "inside": the entry folder and each of its ancestors, as written and as it resolves;
  - "contains": the recorded folder's ancestors, compared with the entry folder.
A missing entry folder (ENOENT, ENOTDIR) is compared from its nearest existing ancestor and contains nothing (r4 B-2);
any other error (EPERM, ELOOP, …) counts as overlapping.

Standard library only: hubconf's roster fallback reads the records too.

  path(project, state) → Path
  read(project, state) → dict | UNREADABLE | None
  listing(state) → {project: record | UNREADABLE}   raises OSError when <state>/git-broker can't be listed
  identity(path, follow=True) → str | None
  folders(rec) → [(real path, identity)]            the recorded folders (none for UNREADABLE)
  overlap(folder, recorded) → bool
  same(path, real path, identity) → bool
  record(state_, workspace, runtime, git, at) → dict   a record to write, its identities taken now
  write(project, rec, state) / remove(project, state)  only from the two commands, under the registry lock
"""
from __future__ import annotations

import errno
import json
import os
import pathlib
import stat
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import i18n  # noqa: E402

_ = i18n.domain(__file__)
FILE = "switch.json"
STATES = ("rebuilding", "rebuilt")
ABSENT = (errno.ENOENT, errno.ENOTDIR)
CAP = 1 << 16


class _Unreadable(dict):
    """A record that is there and can't be read: present, with no paths."""

    def __bool__(self) -> bool:
        return True

    def __repr__(self) -> str:
        return "UNREADABLE"


UNREADABLE = _Unreadable(state="unreadable")


def _state(state) -> pathlib.Path:
    if state is not None:
        return pathlib.Path(state)
    import hubconf
    return hubconf.STATE


def path(project: str, state=None) -> pathlib.Path:
    return _state(state) / "git-broker" / project / FILE


def valid(rec) -> bool:
    if not isinstance(rec, dict) or isinstance(rec, _Unreadable) or rec.get("state") not in STATES:
        return False
    ws, rt, ids = rec.get("workspace"), rec.get("runtime"), rec.get("ids")
    return isinstance(ws, str) and os.path.isabs(ws) and (rt is None or isinstance(rt, str) and os.path.isabs(rt)) \
        and isinstance(ids, dict)


def parse(data: bytes):
    try:
        rec = json.loads(data)
    except ValueError:
        return UNREADABLE
    return rec if valid(rec) else UNREADABLE


def read(project: str, state=None):
    """The record; None when there is none (ENOENT, ENOTDIR); UNREADABLE for anything else."""
    try:
        fd = os.open(path(project, state), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError as e:
        return None if e.errno in ABSENT else UNREADABLE
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return UNREADABLE
        return parse(os.read(fd, CAP))
    except OSError:
        return UNREADABLE
    finally:
        os.close(fd)


def listing(state=None) -> dict:
    """Every project with a record. A missing git-broker folder (or a file in its place) means none: a fresh install;
    a folder that can't be listed raises OSError, and the caller keeps what it had (no record may read as none)."""
    root = _state(state) / "git-broker"
    try:
        names = os.listdir(root)
    except OSError as e:
        if e.errno in ABSENT:
            return {}
        raise
    out = {}
    for n in sorted(names):
        if n.startswith("."):
            continue
        rec = read(n, state)
        if rec is not None:
            out[n] = rec
    return out


def present(project: str, state=None) -> bool:
    return read(project, state) is not None


# ---------- identity ----------

def _volume_uuid(p: str, follow: bool) -> str | None:
    """The volume's UUID (macOS: getattrlist ATTR_VOL_UUID); None where it can't be had."""
    if sys.platform != "darwin":
        return None
    try:
        import ctypes
        import uuid

        class AttrList(ctypes.Structure):
            _fields_ = [("bitmapcount", ctypes.c_ushort), ("reserved", ctypes.c_uint16),
                        ("commonattr", ctypes.c_uint32), ("volattr", ctypes.c_uint32), ("dirattr", ctypes.c_uint32),
                        ("fileattr", ctypes.c_uint32), ("forkattr", ctypes.c_uint32)]
        libc = ctypes.CDLL(None, use_errno=True)
        al = AttrList(5, 0, 0, 0x80000000 | 0x00040000, 0, 0, 0)   # ATTR_VOL_INFO | ATTR_VOL_UUID
        buf = ctypes.create_string_buffer(64)
        if libc.getattrlist(os.fsencode(p), ctypes.byref(al), buf, 64, 0 if follow else 1):   # 1: FSOPT_NOFOLLOW
            return None
        if int.from_bytes(buf.raw[:4], sys.byteorder) < 20:   # the length returned: the UUID wasn't filled in
            return None
        return str(uuid.UUID(bytes=buf.raw[4:20]))
    except (ImportError, OSError, ValueError, AttributeError):
        return None


def _ident(st: os.stat_result, p: str, follow: bool = True) -> str:
    """Asked every time, never cached by st_dev: on macOS the System and Data volumes of one APFS group share st_dev
    and have different UUIDs (about 25 µs a call)."""
    vol = _volume_uuid(p, follow) or f"dev{st.st_dev}"
    return f"{vol}:{st.st_ino}"


def identity(p, follow: bool = True) -> str | None:
    """The file's identity; None when it can't be stat'ed (whatever the error)."""
    if not p:
        return None
    s = str(p)
    try:
        st = os.stat(s) if follow else os.lstat(s)
    except (OSError, ValueError):
        return None
    return _ident(st, s, follow)


def folders(rec) -> list[tuple[str, str | None]]:
    """The recorded folders: [(real path, stored identity)]; none for an unreadable record."""
    if not valid(rec):
        return []
    ids = rec.get("ids") or {}
    return [(rec[k], ids.get(k)) for k in ("workspace", "runtime") if rec.get(k)]


def _matches(pid: str | None, real: str | None, recorded, live: dict) -> bool:
    for rpath, rid in recorded:
        if rpath not in live:
            live[rpath] = (identity(rpath), os.path.realpath(rpath))
        lid, lreal = live[rpath]
        if pid is not None and pid in (rid, lid):
            return True
        if real is not None and real in (rpath, lreal):
            return True
    return False


def _ancestors(p: str):
    while True:
        yield p
        parent = os.path.dirname(p)
        if parent == p:
            return
        p = parent


def overlap(folder, recorded, stat_=None, contains: bool = True) -> bool:
    """Whether folder is, sits inside, or contains one of the recorded folders [(real path, identity)]. A missing
    folder is compared from its nearest existing ancestor and contains nothing; any other error counts as
    overlapping. stat_: a seam for the test. contains=False: only "is" and "inside" (a folder of projects may hold a
    recorded one; each project in it is asked on its own)."""
    if not recorded or not folder:
        return False
    st = stat_ or os.stat
    live: dict = {}
    raw = os.path.abspath(os.path.expanduser(str(folder)))
    try:
        real = os.path.realpath(raw)
    except (OSError, ValueError):
        return True
    own = None   # the folder's own identity, when it exists
    for walk in dict.fromkeys((raw, real)):
        for i, p in enumerate(_ancestors(walk)):
            try:
                s = st(p)
            except OSError as e:
                if e.errno not in ABSENT:
                    return True
                if _matches(None, os.path.realpath(p), recorded, live):   # a recorded folder not made yet, by name
                    return True
                continue
            pid = _ident(s, p)
            if i == 0:
                own = own or pid
            if _matches(pid, os.path.realpath(p), recorded, live):
                return True
    if own is None or not contains:
        return False
    for rpath, _rid in recorded:   # contains: a recorded folder's ancestors, as recorded and as they resolve now
        for base in dict.fromkeys((rpath, live.get(rpath, (None, os.path.realpath(rpath)))[1])):
            for p in list(_ancestors(base))[1:]:
                try:
                    s = st(p)
                except OSError as e:
                    if e.errno not in ABSENT:
                        return True
                    continue
                if _ident(s, p) == own or os.path.realpath(p) == real:
                    return True
    return False


def same(p, rpath: str, rid: str | None) -> bool:
    """Whether p is the recorded folder (by identity or by its real path)."""
    if not p:
        return False
    s = os.path.abspath(os.path.expanduser(str(p)))
    return _matches(identity(s), os.path.realpath(s), [(rpath, rid)], {})


# ---------- writing (the two commands only, under the registry lock) ----------

def record(state_: str, workspace, runtime=None, git: str | None = None, at: str | None = None,
           since: str | None = None) -> dict:
    ws = os.path.realpath(os.path.expanduser(str(workspace)))
    rt = os.path.realpath(os.path.expanduser(str(runtime))) if runtime else None
    rec = {"state": state_, "workspace": ws, "runtime": rt,
           "ids": {"workspace": identity(ws), **({"runtime": identity(rt)} if rt else {})}}
    if at:
        rec["at"] = at
    if since:   # when the rebuild began (ISO, with its offset): the bound of what the marks judge (git-broker.md slice 6)
        rec["since"] = since
    if git is not None:
        rec["git"] = git
    return rec


def git_identity(workspace) -> str | None:
    """The identity of the workspace's .git itself (lstat: a link there is its own file)."""
    return identity(os.path.join(os.path.realpath(str(workspace)), ".git"), follow=False)


def write(project: str, rec: dict, state=None) -> None:
    f = path(project, state)
    f.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = f.with_name(f".{FILE}.{os.getpid()}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        os.write(fd, (json.dumps(rec, indent=1, sort_keys=True) + "\n").encode())
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(tmp, f)


def remove(project: str, state=None) -> bool:
    """The record unlinked; False when there was none."""
    try:
        os.unlink(path(project, state))
        return True
    except OSError as e:
        if e.errno in ABSENT:
            return False
        raise


def new_project_refusal(name: str | None, folders_, state=None, contains: bool = True) -> str | None:
    """Why a new project (connecting a folder, onboarding, an idea sandbox) can't take this name or these folders: a
    name with a record, or a folder that is, holds or sits inside a recorded one, by identity (r3). Asked before
    anything is written."""
    try:
        recs = listing(state)
    except OSError as e:
        return _("the switch records can't be listed ({why})", why=e.strerror or e)
    if name and name in recs:
        return _("{name} has a switch record (run brunna git-broker off {name} first)", name=name)
    for other, rec in sorted(recs.items()):
        if not valid(rec):
            continue
        for f in folders_:
            if f and overlap(f, folders(rec), contains=contains):
                return _("{path} is, holds or sits inside {other}'s folders, which have a switch record", path=f,
                         other=other)
    return None


def main(argv: list[str]) -> int:
    """switch_state.py recorded <name>…: prints the names that have a record (present, readable or not), exit 0 when
    one does, 1 when none, 2 when the records can't be listed (a caller refuses on anything but 1).
    switch_state.py new <name> <folder>…: new_project_refusal, printed, exit 1; exit 0 when there is none."""
    if len(argv) >= 2 and argv[0] == "new":
        why = new_project_refusal(argv[1], argv[2:])
        if why:
            print(why)
            return 1
        return 0
    if len(argv) < 2 or argv[0] != "recorded":
        sys.stderr.write("usage: switch_state.py recorded <name>… | new <name> <folder>…\n")
        return 2
    try:
        recs = listing()
    except OSError as e:
        sys.stderr.write(f"{_state(None) / 'git-broker'}: {e.strerror or e}\n")
        return 2
    hit = [n for n in argv[1:] if n in recs]
    for n in hit:
        print(n)
    return 0 if hit else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
