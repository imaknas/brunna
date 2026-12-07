"""Where `brunna migrate-names` keeps what outlives every folder it moves (docs/design/rename-migrate.md): the journal
and the maintenance mark, in the user's state folder, never in the checkout or the instance.

Standard library only: `bin/agenthub` reads the journal before it imports hubconf (whose paths are fixed at import, and
an interrupted run may have left the way to the instance half made), and the scheduler watchdog, which runs on the
system python3 and imports nothing of the platform, carries an inline copy of these paths that
tests/test_migrate_paths.py compares with this module.

  user_state_dir()       ~/.local/state/brunna (the new spelling: a folder the migration makes, never moves)
  journal_path()         <that>/migrate-names.json: each step's state, and the old value of everything it rewrote
  mark_path()            <that>/maintenance.json: {"until": <epoch>, "journal": <path>}, written for the stop;
                         while it holds, the watchdog says nothing of a stopped scheduler
  read_journal()         the journal, or None when there is none (or it can't be read: then the error is raised)
  migration_open()       a migration has begun and isn't finished (backup's retention waits for --finish)
  mark_state(now)        "held", "expired" or None
"""
from __future__ import annotations

import json
import os
import pathlib
import time

import names

JOURNAL = "migrate-names.json"
MARK = "maintenance.json"
MARK_HOURS = 1


def user_state_dir() -> pathlib.Path:
    return pathlib.Path.home() / ".local" / "state" / names.new("product")


def journal_path() -> pathlib.Path:
    return user_state_dir() / JOURNAL


def mark_path() -> pathlib.Path:
    return user_state_dir() / MARK


def read_journal() -> dict | None:
    """The journal; None when there is none. One that is there and can't be read raises ValueError: an interrupted run
    is never taken for no run."""
    p = journal_path()
    try:
        text = p.read_text()
    except FileNotFoundError:
        return None
    doc = json.loads(text)
    if not isinstance(doc, dict):
        raise ValueError(f"{p}: not a JSON object")
    return doc


def migration_open() -> bool:
    """A migration has begun and isn't finished (a journal that can't be read counts as one)."""
    try:
        doc = read_journal()
    except (OSError, ValueError):
        return True
    return doc is not None and doc.get("status") not in ("finished", "rolled-back", "planned")


def mark_state(now: float | None = None) -> str | None:
    try:
        doc = json.loads(mark_path().read_text())
        until = float(doc["until"])
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError):
        return "expired"   # a mark nobody can read holds nothing back: it is told
    return "held" if (time.time() if now is None else now) < until else "expired"


def write_atomic(path: pathlib.Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with open(tmp, "w") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
