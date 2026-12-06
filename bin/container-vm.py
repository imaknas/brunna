#!/bin/sh -c exec${IFS}"${0%/*}/py"${IFS}"$0"${IFS}"$@"
"""The Docker VM on a Mac (Colima), started when something needs it and stopped when nothing has used it for a while
(the container-vm module), so it doesn't hold its memory between test runs.

    container-vm.py ensure      docker answers, or Colima is started so it does (bin/linux-test calls it); exit 1 when
                                there is neither a running docker nor a Colima to start
    container-vm.py idle-stop   the module's job: Colima running with no container in it is marked idle; idle on a later
                                pass at least IDLE after the mark, it is stopped (a container seen clears the mark)

Where docker runs natively (Linux) or under another VM (Docker Desktop) there is no Colima: ensure only checks that
docker answers and idle-stop does nothing, and both say so. Starting Colima at login (its own autostart) is the
owner's to turn off; this does not touch it.
"""
from __future__ import annotations

import datetime
import json
import pathlib
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import hubconf  # noqa: E402
import i18n  # noqa: E402

_ = i18n.domain(__file__)
IDLE = datetime.timedelta(minutes=30)
STATE_FILE = "container-vm.json"


def _run(cmd: list[str], timeout: int = 60) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None


def answers(docker: str) -> bool:
    r = _run([docker, "info"], timeout=30)
    return bool(r and r.returncode == 0)


def colima_running(colima: str) -> bool | None:
    """True / False, or None when there is no Colima."""
    r = _run([colima, "status"], timeout=30)
    if r is None:
        return None
    return r.returncode == 0


def ensure(docker: str, colima: str) -> int:
    if answers(docker):
        return 0
    running = colima_running(colima)
    if running is None:
        print(_("docker isn't answering and there is no Colima to start; start docker first"), file=sys.stderr)
        return 1
    print(_("starting Colima for docker…"), file=sys.stderr)
    r = _run([colima, "start"], timeout=600)
    if not (r and r.returncode == 0 and answers(docker)):
        print(_("Colima didn't start: {error}", error=(r.stderr.strip()[-300:] if r else "-")), file=sys.stderr)
        return 1
    return 0


def idle_stop(docker: str, colima: str, state: pathlib.Path, now: datetime.datetime) -> int:
    running = colima_running(colima)
    if not running:
        state.unlink(missing_ok=True)
        print(_("no Colima running; nothing to stop"))
        return 0
    r = _run([docker, "ps", "-q"])
    if r is None or r.returncode != 0:
        print(_("docker isn't answering; Colima left as it is"))
        return 0
    if r.stdout.strip():
        state.unlink(missing_ok=True)
        print(_("containers running; Colima stays"))
        return 0
    try:
        since = datetime.datetime.fromisoformat(json.loads(state.read_text())["idle_since"])
    except (OSError, ValueError, KeyError, TypeError):
        state.parent.mkdir(parents=True, exist_ok=True)
        state.write_text(json.dumps({"idle_since": now.isoformat()}))
        print(_("Colima idle; it stops if still idle in {minutes} minutes", minutes=int(IDLE.total_seconds() // 60)))
        return 0
    if now - since < IDLE:
        print(_("Colima idle since {since}", since=since.strftime("%H:%M")))
        return 0
    s = _run([colima, "stop"], timeout=300)
    if not (s and s.returncode == 0):
        print(_("colima stop failed: {error}", error=(s.stderr.strip()[-300:] if s else "-")), file=sys.stderr)
        return 1
    state.unlink(missing_ok=True)
    print(_("stopped Colima, idle since {since}", since=since.strftime("%H:%M")))
    return 0


def main(argv: list[str]) -> int:
    docker, colima = hubconf.tool("docker"), hubconf.tool("colima")
    if argv[:1] == ["ensure"]:
        return ensure(docker, colima)
    if argv[:1] == ["idle-stop"]:
        return idle_stop(docker, colima, hubconf.STATE / STATE_FILE, datetime.datetime.now().astimezone())
    print(_("usage: container-vm.py ensure|idle-stop"), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
