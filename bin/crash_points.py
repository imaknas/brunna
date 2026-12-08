"""A test's crash at a point, for migrate-names' fault harness (tests/test_migrate_names_faults.py).

MIGRATE_CRASH_AT=<n> and MIGRATE_CRASH_LOG=<file>, honoured only under a HOME that isn't the account's. Each armed call
is a point: it is written to the log (one line, shared by the run, its execs and the children that arm it too), and at
the n-th, before it happens, the process ends at once (as a kill would: no handler, no save). A child that reached the
n-th ends its parent as soon as the call that ran it returns, so a point inside a child is a crash of the whole run. A
point inside another (a save's write, a write's rename) isn't one of its own. n=0 only counts.
"""
from __future__ import annotations

import os
import sys

import hubconf
import names

STOPPED = 75   # migrate_names.STOPPED
_depth = [0]


def _settings() -> tuple[int, str] | None:
    at, log = names.env("MIGRATE_CRASH_AT"), names.env("MIGRATE_CRASH_LOG")
    if not (at and log) or hubconf.home_is_the_accounts():
        return None
    return int(at), log


def _count(log: str) -> int:
    try:
        with open(log) as fh:
            return sum(1 for _line in fh)
    except OSError:
        return 0


def arm(targets) -> None:
    """targets: (owner, name, kind), owner a module or a module's globals(); each call of it made a point."""
    if (s := _settings()) is None:
        return
    at, log = s

    def end() -> None:
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(STOPPED)

    def point(kind, fn):
        def crash_point(*a, **k):
            if _depth[0]:
                return fn(*a, **k)
            what = a[0] if a and isinstance(a[0], (str, os.PathLike)) else \
                " ".join(map(str, a[0][:3])) if a and isinstance(a[0], (list, tuple)) else ""
            with open(log, "a") as fh:
                fh.write(f"{kind} {what}\n")
            if at and _count(log) == at:
                end()
            _depth[0] += 1
            try:
                return fn(*a, **k)
            finally:
                _depth[0] -= 1
                if at and _count(log) >= at:   # a child of this call reached it
                    end()
        crash_point.armed = True
        return crash_point
    for owner, name, kind in targets:
        g = isinstance(owner, dict)
        fn = owner[name] if g else getattr(owner, name)
        if getattr(fn, "armed", False):
            continue
        if g:
            owner[name] = point(kind, fn)
        else:
            setattr(owner, name, point(kind, fn))


def arm_files() -> None:
    """The file operations every armed process shares: writes, renames, removals, links."""
    import shutil

    import migrate_paths as mp
    arm([(hubconf, "write_atomic", "write"), (mp, "write_atomic", "write"), (os, "rename", "rename"),
         (os, "replace", "replace"), (os, "unlink", "unlink"), (os, "symlink", "symlink"),
         (shutil, "rmtree", "rmtree")])
