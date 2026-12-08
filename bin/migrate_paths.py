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
# a journal in one of these is no migration open (rolled back with what was left said: the instance runs on the old names)
CLOSED = ("finished", "rolled-back", "rolled-back-except", "planned")
VENV_PY = "bin/python3"   # a venv's interpreter, relative to the venv (bin/py looks for the same)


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
    return doc is not None and doc.get("status") not in CLOSED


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
    """path's new content, never half written: a file beside it made new under a name nobody can know (never one
    found there: the pid alone is shared by a process and the one it execs), synced, renamed over it."""
    import secrets
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(8)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o644)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


# ---------- before hubconf: the way to the instance and the checkout, and which code runs ----------

def done(journal: dict) -> list[str]:
    return list(journal.get("done") or [])


def pairs(journal: dict, steps=("instance", "checkout", "origin", "bus", "evals", "venv")) -> list[tuple[str, str]]:
    """(old, new) of each folder the journal has moved or begun to move, longest old path first."""
    plan, out = journal.get("plan") or {}, []
    begun = set(done(journal)) | ({journal["doing"]} if journal.get("doing") else set())
    for key in steps:
        e = plan.get(key) or {}
        if key in begun and e.get("old") and e.get("new") and not e.get("inside"):
            out.append((e["old"], e["new"]))
    return sorted(out, key=lambda p: -len(p[0]))


def rewrite(text: str, pairs_: list[tuple[str, str]]) -> str:
    """Each old path in text (absolute or in its ~/ form, not followed by more of a name) as its new one, in the same
    form."""
    import re
    home = str(pathlib.Path.home())
    for old, new in pairs_:
        forms = [(old, new)]
        if old.startswith(home + "/") and new.startswith(home + "/"):
            forms.append(("~" + old[len(home):], "~" + new[len(home):]))
        for o, n in forms:
            text = re.sub(re.escape(o) + r"(?![\w.-])", lambda _m, n=n: n, text)
    return text


def moved_env(environ: dict, pairs_: list[tuple[str, str]]) -> dict:
    """A copy of environ whose values name the new paths (the exec into the moved checkout)."""
    return {k: rewrite(v, pairs_) if "/" in v else v for k, v in environ.items()}


def _link(old: str, new: str) -> bool:
    """The link at old to new, when the folder is at new and nothing is at old. True when made."""
    if os.path.isdir(new) and not os.path.lexists(old):
        os.symlink(new, old)
        return True
    return False


def repair(journal: dict) -> list[str]:
    """What a crash inside the instance or checkout step left missing, made again: the link at the old path, and the
    pointer naming the instance's new place. Run before hubconf is imported. Returns what it did."""
    plan, out = journal.get("plan") or {}, []
    if journal.get("rollback") == "paths-undone":
        return out
    begun = set(done(journal)) | ({journal["doing"]} if journal.get("doing") else set())
    for key in ("checkout", "instance"):
        e = plan.get(key) or {}
        if key in begun and e.get("old") and e.get("new") and _link(e["old"], e["new"]):
            out.append(f"{e['old']} -> {e['new']}")
    co, inst = plan.get("checkout") or {}, plan.get("instance") or {}
    if "instance" in begun and inst.get("new") and os.path.isdir(inst["new"]):
        here = co["new"] if "checkout" in begun and co.get("new") and os.path.isdir(co["new"]) else co.get("old")
        pointer = pathlib.Path(here or "") / ".hub-home"
        try:
            text = pointer.read_text()
        except OSError:
            text = None
        if text is not None and (new := rewrite(text, [(inst["old"], inst["new"])])) != text:
            write_atomic(pointer, new)
            out.append(str(pointer))
    return out


def _venv_python(folder: str | None) -> str | None:
    py = os.path.join(folder, VENV_PY) if folder else None
    return py if py and os.path.exists(py) else None


def _running_on(folder: str | None) -> bool:
    import sys
    return bool(folder) and os.path.realpath(sys.prefix) == os.path.realpath(folder)


def boot(argv: list[str], entry: str) -> None:
    """bin/agenthub's first act for `migrate-names`, before it imports hubconf (whose paths are read at import): repair
    the way to the instance and the checkout from the journal, then make sure the right code runs: --rollback (and
    --resume before the venv step is done) on the old venv, --resume after it on the new checkout and venv. May exec;
    returns when this process is the right one."""
    import sys
    try:
        journal = read_journal()
    except (OSError, ValueError):
        return   # said by the command itself
    if not journal or journal.get("status") in CLOSED:
        return
    for line in repair(journal):
        print(f"migrate-names: {line}", file=sys.stderr)
    plan = journal.get("plan") or {}
    venv = plan.get("venv") or {}
    co = plan.get("checkout") or {}
    flag = names.env_names("MIGRATE_EXEC")[1]
    if os.environ.get(flag):
        return
    tests = {n for x in ("MIGRATE_STOP_AT", "MIGRATE_CRASH_AT", "MIGRATE_CRASH_LOG") for n in names.env_names(x)}
    env = names.env_strip(os.environ) | {k: v for k, v in os.environ.items() if k in tests}
    env[flag] = "1"
    target, py = None, None
    moved_checkout = "checkout" in done(journal) and co.get("new")
    if "--rollback" in argv or ("--resume" in argv and "venv" not in done(journal)):
        py = _venv_python(venv.get("old"))
        if journal.get("rollback") == "paths-undone":
            target = co.get("old")
        elif py and not _running_on(venv.get("old")):
            target = os.path.dirname(os.path.dirname(os.path.realpath(entry)))
        if py:
            env[names.env_names("PYTHON")[1]] = py
    elif "--resume" in argv and "venv" in done(journal) and venv.get("new") and not _running_on(venv.get("new")):
        target = co["new"] if moved_checkout else co.get("old")
    if not target:
        return
    os.chdir(pathlib.Path.home())
    os.execve(os.path.join(target, "bin", "brunna"), [os.path.join(target, "bin", "brunna"), "migrate-names", *argv],
              env)
