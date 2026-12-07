"""The marks on a project whose git goes through the platform (docs/design/git-broker.md, "Slice 6", 6a): something
may have written the project's git dir, so while a mark stands none of its Codex sessions counts as confined and the
broker's land refuses. <state>/git-broker/<project>/marks.json, platform state no sandboxed project can write:

  {"v": 2, "marks": [{"kind", "key", "at", "why", "open", "ended", "known"}]}

kind is one of KINDS; key names the cause (a Codex session by its rollout's device and inode and its id, a binary's
digest, a source, a finding's id), so one cause marked again is one mark and keeps its first `at`. open: the cause may
still be acting (a session's turn under way, a process running); ended: when it stopped; known: the finding ids of the
last git_fence scan of the project before the mark. Writes are atomic under a flock beside the file. A file that can't
be read, or isn't such a record, reads as one mark of kind "unreadable": marked, and only a file that reads again
clears it (fail closed).

What clears a mark (clear()), given a git_fence scan of the project ({"at", "ids"}):
  - a clean scan for a mark: one that started after the mark's `ended` (else its `at`) and has no finding outside the
    mark's `known` (a standing harmless finding doesn't hold a mark forever; a new one does);
  - access, rollout, shape, no-pass: not open, then a clean scan;
  - install: a clean scan and the project's gaps gone;
  - finding: a scan that no longer has that finding (its key);
  - listing: the source its key names answering again (`answered`).
Times are compared as aware datetimes: a naive one is local.

Standard library only.

  add(project, kind, key, why, open=False, known=(), state=None) → bool   True when the mark is new
  close(project, key, ended=None, state=None) → int                        the marks of that cause no longer open
  read(project, state=None) → [mark]
  clear(project, scan=None, answered=(), gaps=None, state=None) → [mark]  the marks taken off
  drop(project, which, state=None) → [mark]                                taken off whatever their condition (OFF)
  reason(project, state=None) → str | None
"""
from __future__ import annotations

import contextlib
import datetime
import errno
import fcntl
import json
import os
import pathlib
import stat

FILE = "marks.json"
CAP = 4 << 20
ABSENT = (errno.ENOENT, errno.ENOTDIR)
KINDS = ("access", "rollout", "shape", "no-pass", "install", "finding", "listing")
TURN_KINDS = ("access", "rollout", "shape", "no-pass")
UNREADABLE = "unreadable"


def _state(state) -> pathlib.Path:
    if state is not None:
        return pathlib.Path(state)
    import hubconf
    return hubconf.STATE


def path(project: str, state=None) -> pathlib.Path:
    return _state(state) / "git-broker" / project / FILE


def now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def when(s) -> datetime.datetime | None:
    """An ISO time as an aware datetime (a naive one is local; a trailing Z is UTC); None when it isn't one."""
    if not isinstance(s, str) or not s:
        return None
    try:
        t = datetime.datetime.fromisoformat(s[:-1] + "+00:00" if s.endswith("Z") else s)
    except ValueError:
        return None
    return t if t.tzinfo else t.astimezone()


def _valid(m) -> bool:
    return isinstance(m, dict) and m.get("kind") in KINDS and all(isinstance(m.get(k), str) for k in ("key", "at", "why")) \
        and when(m["at"]) is not None and isinstance(m.get("open"), bool) \
        and (m.get("ended") is None or when(m["ended"]) is not None) \
        and isinstance(m.get("known"), list) and all(isinstance(x, str) for x in m["known"])


def _load(project: str, state) -> list[dict] | None:
    """The marks; None when the file can't be read or isn't a record (then: marked)."""
    try:
        fd = os.open(path(project, state), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError as e:
        return [] if e.errno in ABSENT else None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        data = b""
        while len(data) <= CAP and (chunk := os.read(fd, 1 << 20)):
            data += chunk
    except OSError:
        return None
    finally:
        os.close(fd)
    try:
        doc = json.loads(data) if len(data) <= CAP else None
    except ValueError:
        return None
    marks = doc.get("marks") if isinstance(doc, dict) and doc.get("v") == 2 else None
    return marks if isinstance(marks, list) and all(_valid(m) for m in marks) else None


def read(project: str, state=None) -> list[dict]:
    got = _load(project, state)
    if got is None:
        return [{"kind": UNREADABLE, "key": str(path(project, state)), "at": "", "why": "the marks file can't be read",
                 "open": True, "ended": None, "known": []}]
    return got


@contextlib.contextmanager
def _locked(project: str, state):
    d = path(project, state).parent
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(d / ".marks.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _write(project: str, marks: list[dict], state) -> None:
    f = path(project, state)
    tmp = f.with_name(f".{FILE}.{os.getpid()}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        os.write(fd, (json.dumps({"v": 2, "marks": marks}, indent=1, sort_keys=True) + "\n").encode())
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(tmp, f)
    dfd = os.open(f.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def add(project: str, kind: str, key: str, why: str, open: bool = False, known=(), state=None) -> bool:
    """Mark the project; True when this (kind, key) is new. Marked again while it stands, an open cause opens it again
    (a session's next turn that faulted: its end is waited for anew). An unreadable file is left as it is (it reads as
    marked already); False then."""
    if kind not in KINDS:
        raise ValueError(f"git_marks.add: kind {kind!r}")
    with _locked(project, state):
        marks = _load(project, state)
        if marks is None:
            return False
        for m in marks:
            if m["kind"] == kind and m["key"] == key:
                if open and not m["open"]:
                    m.update(open=True, ended=None)
                    _write(project, marks, state)
                elif not m["open"] and kind not in ("listing", "finding"):   # faulted again: a scan must follow this
                    m["ended"] = now()
                    _write(project, marks, state)
                return False
        _write(project, marks + [{"kind": kind, "key": str(key), "at": now(), "why": str(why), "open": bool(open),
                                  "ended": None, "known": sorted(set(known))}], state)
        return True


def close(project: str, key: str, ended: str | None = None, state=None) -> int:
    """The cause named by key has stopped (a session's turn over, a process gone) at `ended` (now when not given): its
    open marks, of any kind, are no longer open. How many changed."""
    with _locked(project, state):
        marks = _load(project, state)
        if not marks:
            return 0
        n = 0
        for m in marks:
            if m["key"] == key and m["open"]:
                m.update(open=False, ended=ended or now())
                n += 1
        if n:
            _write(project, marks, state)
        return n


def _clean_for(m: dict, scan) -> bool:
    if not scan:
        return False
    started = when(scan.get("at"))
    since = when(m.get("ended") or m["at"])
    return started is not None and since is not None and started > since \
        and set(scan.get("ids") or ()) <= set(m.get("known") or ())


def clear(project: str, scan: dict | None = None, answered=(), gaps=None, state=None) -> list[dict]:
    """Take off the marks whose condition now holds (above), and return them. scan: the latest git_fence scan of the
    project, {"at": when it started, "ids": its finding ids}, or None; answered: the keys of the sources that answered
    just now; gaps: whether the project still has Codex installs with no pass (asked only when needed; none given: it
    has)."""
    answered = set(answered)
    with _locked(project, state):
        marks = _load(project, state)
        if not marks:
            return []
        gone, keep, no_gaps = [], [], None
        for m in marks:
            k = m["kind"]
            if k == "listing":
                ok = m["key"] in answered
            elif k == "finding":
                started = when((scan or {}).get("at"))
                ok = started is not None and started > when(m["at"]) and m["key"] not in set(scan.get("ids") or ())
            elif k == "install":
                ok = _clean_for(m, scan)
                if ok:
                    if no_gaps is None:
                        no_gaps = gaps is not None and not gaps()
                    ok = no_gaps
            else:
                ok = not m["open"] and _clean_for(m, scan)
            (gone if ok else keep).append(m)
        if gone:
            _write(project, keep, state)
        return gone


def drop(project: str, which, state=None) -> list[dict]:
    """Take off the marks `which(mark)` names, whatever their condition: a project switched OFF drops the ones only the
    jobs that stop with it could clear (OFF_DROPS)."""
    with _locked(project, state):
        marks = _load(project, state)
        if not marks:
            return []
        gone = [m for m in marks if which(m)]
        if gone:
            _write(project, [m for m in marks if not which(m)], state)
        return gone


def off_drops(m: dict) -> bool:
    """What an OFF project drops: install and listing marks, and a running process's no-pass (keyed process:…)."""
    return m["kind"] in ("install", "listing") or (m["kind"] == "no-pass" and m["key"].startswith("process:"))


def reason(project: str, state=None) -> str | None:
    marks = read(project, state)
    if not marks:
        return None
    return "; ".join(f"{m['kind']} ({m['why']})" for m in marks[:4]) + ("; …" if len(marks) > 4 else "")
