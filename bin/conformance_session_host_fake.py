"""The fake session host's checks (tests): one that reads its panes, as a real host's first check does."""
from __future__ import annotations

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import session_host_fake  # noqa: E402
from runtime_ports import Check, Outcome  # noqa: E402
from session_host_ports import HostUnknown  # noqa: E402


def _panes() -> Outcome:
    try:
        session_host_fake.panes()
    except HostUnknown:
        return Outcome("fail", "panes can't be read")
    return Outcome("pass")


CHECKS = [Check("panes-read", "panes", "function", lambda: _panes(), timeout_s=10)]
