"""Stopping what a run started: its process group and every process below it, wherever its group, and what still works in
its folder. Used by the test runner's tiers (bin/test-runner.py) and a branch call's graded tests (bin/delegate_tests.py)."""
import os
import pathlib
import signal
import subprocess
import time

import hubconf

GRACE = 10


def descendants(pid: int) -> list[int]:
    """Every process below pid (by parent), whatever its group: a tier's servers may start their own group or session
    (Playwright's webServer does), and killing the tier's group alone left two running for days (the-crucible,
    11-25)."""
    try:
        out = subprocess.run(["ps", "-axo", "pid=,ppid="], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    kids: dict[int, list[int]] = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            kids.setdefault(int(parts[1]), []).append(int(parts[0]))
    found, todo = [], [pid]
    while todo:
        for c in kids.get(todo.pop(), []):
            if c not in found:
                found.append(c)
                todo.append(c)
    return found


def working_in(tree: pathlib.Path) -> list[int]:
    """Processes of this user whose working folder is inside the run's tree: a server a tier started detached and whose
    parent already exited is no one's child any more, but it still works in the exported tree."""
    # hubconf asks lsof where there is one, else /proc (a Linux machine often has no lsof)
    root = str(tree.resolve())
    # None (the listing failed): none found to kill; the tree's removal says whatever still holds it
    return [pid for pid, _name, cwd in hubconf.process_cwds() or []
            if pid and pid != os.getpid() and (cwd == root or cwd.startswith(root + "/"))]


def sweep(tree: pathlib.Path, below: bool = False) -> None:
    """KILL what still works in the tree after its tier is done (the tree is about to be removed). below: what those
    processes started too, wherever it works."""
    kill(working_in(tree), below)


def naming(folder: str) -> list[int]:
    """The platform's own programs (bin/*.py) run with this folder, or a file in it, as an argument: never a shell or an
    editor somebody opened there."""
    try:
        out = subprocess.run(["ps", "-axww", "-o", "pid=,command="], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    rows = (line.split(None, 1) for line in out.splitlines())
    return [int(r[0]) for r in rows if len(r) == 2 and folder in r[1]
            and any(f"{hubconf.ROOT}/bin/{f}" in r[1] for f in ("delegate_chain.py", "llm.py"))]


def kill(pids: list[int], below: bool = True) -> None:
    if below:
        pids = list(dict.fromkeys([*pids, *(c for p in pids for c in descendants(p) if c != os.getpid())]))
    for pid in pids:
        try:
            os.kill(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


def stop(p: subprocess.Popen, grace: float = GRACE) -> None:
    """The whole process group and every process below the command, wherever its group: TERM, a grace period, KILL
    (children that outlived the command included). The tree is taken before the first signal: a child whose parent
    dies is handed to init and can't be traced to the run afterwards."""
    tree = descendants(p.pid)
    groups = {p.pid}
    for pid in tree:
        try:
            groups.add(os.getpgid(pid))
        except (ProcessLookupError, PermissionError):
            pass
    groups.discard(os.getpgrp())   # never the runner's own group

    def alive() -> bool:
        for g in groups:
            try:
                os.killpg(g, 0)
                return True
            except (ProcessLookupError, PermissionError):
                pass
        for pid in tree:
            try:
                os.kill(pid, 0)
                return True
            except (ProcessLookupError, PermissionError):
                pass
        return False

    for sig, wait in ((signal.SIGTERM, grace), (signal.SIGKILL, 0)):
        for g in groups:
            try:
                os.killpg(g, sig)
            except (ProcessLookupError, PermissionError):
                pass
        for pid in tree:
            try:
                os.kill(pid, sig)
            except (ProcessLookupError, PermissionError):
                pass
        end = time.monotonic() + wait
        while time.monotonic() < end and alive():
            time.sleep(0.2)
        if not alive():
            return
