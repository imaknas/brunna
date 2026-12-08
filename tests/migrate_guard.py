"""A guard for the migrate-names tests that call the migration in-process (tests/test_migrate_names_units.py): while
it is on, a write, rename, removal or link in this tree (outside .state and __pycache__), or a git, commit-hub-files.sh
or sync-local-setup.sh run aimed at it, raises and is recorded, so a test that reaches the real checkout fails instead
of rewriting it. An audit hook (sys.addaudithook): installed once per process, active only between on() and off().

    import migrate_guard
    migrate_guard.on(); ...; migrate_guard.off()   # off() returns what was refused
"""
from __future__ import annotations

import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
_state = {"on": False, "installed": False, "hits": []}

WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
PATH_EVENTS = {"os.remove": (0,), "os.rmdir": (0,), "os.mkdir": (0,), "os.rename": (0, 1), "os.symlink": (1,),
               "os.link": (1,), "os.truncate": (0,), "os.chmod": (0,), "os.utime": (0,), "shutil.rmtree": (0,),
               "shutil.copyfile": (1,), "shutil.copymode": (1,), "shutil.copystat": (1,), "shutil.move": (1,)}
# where each event's dir_fd is: a relative path with one is relative to that folder, not the working directory (what
# shutil.rmtree's walk removes; its own event, with the whole path, is checked)
DIR_FD = {"os.remove": (1,), "os.rmdir": (1,), "os.mkdir": (2,), "os.rename": (2, 3), "os.symlink": (2,),
          "os.link": (2, 3), "os.chmod": (2,), "os.utime": (3,), "shutil.rmtree": (1,)}
SCRIPTS = ("commit-hub-files.sh", "sync-local-setup.sh")
# git's commands that only read (the version's describe, a status): not refused
GIT_READS = {"describe", "rev-parse", "status", "log", "show", "ls-files", "cat-file", "for-each-ref", "diff",
             "rev-list", "show-ref", "merge-base", "version"}


class TreeWrite(AssertionError):
    """A migrate test reached this tree."""


def _inside(p) -> bool:
    if isinstance(p, int) or p is None:
        return False
    try:
        p = os.fsdecode(p)
    except TypeError:
        return False
    full = pathlib.Path(os.path.abspath(p))
    if not full.is_relative_to(ROOT):
        return False
    parts = full.relative_to(ROOT).parts
    return not (parts[:1] == (".state",) or "__pycache__" in parts)


def _refuse(what: str) -> None:
    _state["hits"].append(what)
    raise TreeWrite(f"a migrate test reached the worktree: {what}")


def _popen(args, cwd) -> None:
    argv = [args] if isinstance(args, (str, bytes)) else list(args or [])
    if not argv:
        return
    words = [os.fsdecode(a) for a in argv if isinstance(a, (str, bytes, os.PathLike))]
    where = os.fsdecode(cwd) if cwd is not None else os.getcwd()
    base = os.path.basename(words[0]) if words else ""
    sub, i = None, 1
    while base == "git" and i < len(words):
        if words[i] in ("-C", "-c", "--git-dir", "--work-tree"):
            i += 2
        elif words[i].startswith("-"):
            i += 1
        else:
            sub = words[i]
            break
    if base == "git" and sub in GIT_READS:
        return
    if base == "git":
        # its repo: -C, else the folder it runs in, else a path it is given (git init <dir>), else this process's
        targets = [words[i + 1] for i, w in enumerate(words[:-1]) if w == "-C"] or \
            ([where] if cwd is not None else [w for w in words[1:] if os.path.isabs(w)] or [where])
        if any(_inside(t) for t in targets):
            _refuse(f"git {' '.join(words[1:4])} in {targets}")
    elif any(os.path.basename(w) in SCRIPTS for w in words):
        if _inside(where) or any(_inside(w) for w in words if os.path.basename(w) not in SCRIPTS and w.startswith("/")):
            _refuse(f"{' '.join(words[:3])} in {where}")


def _hook(event: str, args) -> None:
    if not _state["on"]:
        return
    if event == "open":
        path, mode, flags = (list(args) + [None, None, None])[:3]
        writing = (isinstance(mode, str) and any(c in mode for c in "wax+")) or \
            (isinstance(flags, int) and flags & WRITE_FLAGS)
        if writing and _inside(path):
            _refuse(f"open {path} ({mode or flags})")
    elif event in PATH_EVENTS:
        fd = any(j < len(args) and isinstance(args[j], int) and args[j] >= 0 for j in DIR_FD.get(event, ()))
        for i in PATH_EVENTS[event]:
            if i >= len(args) or args[i] is None:
                continue
            if fd and not os.path.isabs(os.fsdecode(args[i])):
                continue
            if _inside(args[i]):
                _refuse(f"{event} {args[i]}")
    elif event == "subprocess.Popen":
        _executable, popen_args, cwd, _env = (list(args) + [None] * 4)[:4]
        _popen(popen_args, cwd)


def on() -> None:
    if not _state["installed"]:
        sys.addaudithook(_hook)
        _state["installed"] = True
    _state["hits"] = []
    _state["on"] = True


def off() -> list[str]:
    _state["on"] = False
    return list(_state["hits"])
