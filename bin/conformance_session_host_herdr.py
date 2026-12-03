"""herdr's checks (bin/conformance.py host herdr; docs/design/session-hosts.md step 2): whether the installed herdr
still gives what session_host_herdr reads. They read a running herdr session; none running, they can't run (the
command says so and records nothing).

- version-floor (safety): the version measured or newer; an older one may lack the folder the operating system reports
  (foreground_cwd), and then the adapter would have only the folder a program in the pane printed.
- snapshot-shape (safety): every running session's snapshot still names its panes with an id, the operating system's
  folder and a state herdr's adapter knows, an id that starts with its workspace's (annotate reads the workspace from
  it), and herdr's own version in it is the one it says; with no pane anywhere
  there is nothing to check, which is an error (checked again later), never a pass.

Whether a sandboxed project's session can reach herdr's socket is the runtime's check (conformance_claude's sockets
check holds that its sandbox denies local sockets) plus doctor's row when the owner's settings open them.
"""
from __future__ import annotations

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import i18n  # noqa: E402
import session_host_herdr as herdr  # noqa: E402
from runtime_ports import Check, Outcome  # noqa: E402
from session_host_ports import HostUnknown  # noqa: E402

_ = i18n.domain(__file__)


def _floor() -> Outcome:
    try:
        v = herdr.version()
    except HostUnknown as e:
        return Outcome("error", str(e))
    got = tuple(int(x) for x in v.split("."))
    return Outcome("pass") if got >= herdr.MIN_VERSION else Outcome(
        "fail", _("older than {version}", version=".".join(map(str, herdr.MIN_VERSION))))


def _shape() -> Outcome:
    try:
        names = herdr.running_sessions()
        if not names:
            return Outcome("error", _("no herdr session is running"))
        snaps = [herdr.snapshot(n) for n in names[:herdr.MAX_SESSIONS]]
        said = herdr.version()
    except HostUnknown as e:
        return Outcome("error", str(e))
    if any(s.get("version") != said for s in snaps):
        return Outcome("fail", _("the snapshot's version is not the one herdr says"))
    panes = [p for s in snaps for p in s["panes"]]
    if not panes:
        return Outcome("error", _("no pane is open to check"))
    for p in panes:
        if not isinstance(p, dict) or not isinstance(p.get("pane_id"), str):
            return Outcome("fail", _("a pane has no id"))
        if "foreground_cwd" not in p:
            return Outcome("fail", _("a pane has no foreground_cwd"))
        if p.get("agent_status") not in herdr.STATES:
            return Outcome("fail", _("a pane's state is not one the adapter knows"))
        # annotate finds a pane's workspace (its place in the sidebar) in the pane's own id
        if not (isinstance(p.get("workspace_id"), str) and herdr.WORKSPACE.fullmatch(p["workspace_id"])
                and p["pane_id"].startswith(p["workspace_id"] + ":")):
            return Outcome("fail", _("a pane's id doesn't start with its workspace's"))
    return Outcome("pass")


CHECKS = [
    Check("version-floor", "panes", "safety", _floor, timeout_s=15),
    Check("snapshot-shape", "panes", "safety", _shape, timeout_s=30),
]
