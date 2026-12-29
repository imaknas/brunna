"""Stopping what a run started: its process group and every process below it, wherever its group, and what still works in
its folder. Used by the test runner's tiers (bin/test-runner.py) and a branch call's graded tests (bin/delegate_tests.py)."""
import os
import pathlib
import shutil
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


def holding(path) -> list[int]:
    """The processes, this one left out, that have this file open; none where there is no lsof."""
    try:
        out = subprocess.run([shutil.which("lsof") or shutil.which("lsof", path="/usr/sbin:/sbin") or "lsof", "-t", "--", str(path)], capture_output=True,
                             text=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return [int(x) for x in out.split() if x.isdigit() and int(x) != os.getpid()]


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


class Seen:
    """Every process below pid ever seen while it ran, by asking now and then: one that detached (a session and a parent of its
    own) is still killed at the end. Not a proof: one that detaches between two looks is missed, and is left to sweep()."""
    EVERY_S = 1.0

    def __init__(self, pid: int):
        self.pid, self.at, self.pids = pid, 0.0, {}

    @staticmethod
    def _started(pids) -> dict[int, str]:
        if not pids:
            return {}
        try:
            out = subprocess.run(["ps", "-o", "pid=,lstart=", "-p", ",".join(map(str, pids))], capture_output=True, text=True,
                                 timeout=10).stdout
        except (OSError, subprocess.SubprocessError):
            return {}
        rows = (line.split(None, 1) for line in out.splitlines())
        return {int(r[0]): r[1].strip() for r in rows if len(r) == 2}

    def look(self, now: bool = False) -> None:
        if now or time.monotonic() >= self.at + self.EVERY_S:
            self.pids.update(self._started([p for p in descendants(self.pid) if p not in self.pids]))
            self.at = time.monotonic()

    def kill(self) -> None:
        """Those still running, told from a later process of the same number by when they started."""
        kill([p for p, at in self._started(list(self.pids)).items() if at == self.pids[p]])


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
