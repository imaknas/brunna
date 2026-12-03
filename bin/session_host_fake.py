"""A session host for tests (docs/design/session-hosts.md, step 1): what session_host_ports asks of an adapter, held in
memory. Tests set its state (PANES, UNAVAILABLE, BROKEN) and read what was shown (SHOWN). Never offered to the owner."""
from __future__ import annotations

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from session_host_ports import HostUnknown  # noqa: E402

NAME = "fake"
TEST_ONLY = True
VERSION = "1.0.0"

PANES: list = []          # the HostPanes panes() returns
UNAVAILABLE: str | None = None   # why it can't be reached, or None
BROKEN = False            # panes() raises HostUnknown
SHOWN: list = []          # (capability, args) of every display call
SHELLS: dict = {}         # pane_id -> the pid pane_shell() gives


def reset() -> None:
    global UNAVAILABLE, BROKEN
    PANES.clear()
    SHOWN.clear()
    SHELLS.clear()
    UNAVAILABLE, BROKEN = None, False


def available() -> str | None:
    return UNAVAILABLE


def version() -> str:
    return VERSION


def panes(machine=None) -> list:
    if BROKEN:
        raise HostUnknown("the fake host is broken")
    return [p for p in PANES if p.machine == machine]


def pane_shell(pane_id) -> int | None:
    return SHELLS.get(pane_id)


def server_process(args) -> bool:
    return args == "fake-server"


def annotate(target, key, text) -> None:
    SHOWN.append(("annotate", (target, key, text)))


def notify(title, body) -> None:
    SHOWN.append(("notify", (title, body)))


def report(target, text) -> None:
    SHOWN.append(("report", (target, text)))
