"""herdr as a session host (docs/design/session-hosts.md, step 2): its panes, read only. The only file that knows
herdr's commands, JSON fields, state words and socket (tests/test_session_host_boundary.py).

What is read, and from where (measured on 0.9.5, docs/design/session-hosts.md "Step 0 results"):
- the running herdr sessions: `herdr session list --json` (a daemon's environment names none: each running session is
  read by name, `--session <name>`; none running is "no herdr server running", a state);
- each session's panes, in one read: `herdr --session <name> api snapshot` (panes with their agent, agent status and
  reported session identity, and herdr's own version and protocol);
- a pane's folder is only `foreground_cwd`, the operating system's answer; `cwd` is whatever a program in the pane
  printed (an escape sequence moves it) and is never read;
- `agent`, `agent_status` and `agent_session` are claims: a hook or a program in the pane can set them. They become
  HostPane.claimed_*, never more.
Nothing here types into a pane or changes herdr's state. Every command has CALL_TIMEOUT_S; any failure is HostUnknown
with fixed words (never herdr's output). Remote machines (`--machine`) are not read (rule 6).
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import shutil
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import i18n  # noqa: E402
from session_host_ports import CALL_TIMEOUT_S, HostPane, HostUnknown  # noqa: E402

_ = i18n.domain(__file__)

NAME = "herdr"
MIN_VERSION = (0, 9, 5)   # the version measured (foreground_cwd, api snapshot, agent_session)
MAX_SESSIONS = 8          # sessions read per look; more are said, not read (each is one command)
CALL_BUDGET_S = 15        # what one look may take in all (session_host_ports.call): every command stays inside it
# herdr's agent_status -> the platform's words (runtime_ports.SESSION_STATUSES): idle and done differ only by whether
# the server has seen the pane
STATES = {"working": "busy", "blocked": "waiting", "idle": "idle", "done": "idle", "unknown": "unknown"}
_VERSION = re.compile(r"^herdr (\d+\.\d+\.\d+)\s*$")


def _exe() -> str | None:
    import hubconf
    return shutil.which("herdr", path=os.pathsep.join([hubconf.LAUNCHD_PATH, os.environ.get("PATH", "")]))


def _env() -> dict:
    """herdr's commands with no herdr variables of the caller's (a pane's own would pick that pane's session)."""
    return {k: v for k, v in os.environ.items() if not k.startswith("HERDR_")}


def _run(args: list[str], session: str | None = None, deadline: float | None = None) -> str:
    import time
    timeout = CALL_TIMEOUT_S if deadline is None else min(CALL_TIMEOUT_S, deadline - time.monotonic())
    if timeout <= 0:
        raise HostUnknown(_("herdr didn't answer in time"))
    exe = _exe()
    if not exe:
        raise HostUnknown(_("herdr is not installed"))
    argv = [exe, *(["--session", session] if session else []), *args]
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL,
                           env=_env())
    except subprocess.TimeoutExpired:
        raise HostUnknown(_("herdr didn't answer in time")) from None
    except OSError:
        raise HostUnknown(_("herdr couldn't be started")) from None
    if r.returncode != 0:
        raise HostUnknown(_("herdr refused the read"))
    return r.stdout


def _json(text: str) -> dict:
    try:
        d = json.loads(text)
    except ValueError:
        raise HostUnknown(_("herdr answered something that isn't JSON")) from None
    if not isinstance(d, dict):
        raise HostUnknown(_("herdr's answer has an unexpected shape"))
    return d


def running_sessions(deadline: float | None = None) -> list[str]:
    d = _json(_run(["session", "list", "--json"], deadline=deadline))
    rows = d.get("sessions")
    if not isinstance(rows, list):
        raise HostUnknown(_("herdr's answer has an unexpected shape"))
    return [s["name"] for s in rows if isinstance(s, dict) and s.get("running") is True and isinstance(s.get("name"), str)
            and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", s["name"])]   # never read as an option


def available() -> str | None:
    if not _exe():
        return _("herdr is not installed")
    try:
        return None if running_sessions() else _("no herdr server is running")
    except HostUnknown as e:
        return str(e)


def version() -> str:
    m = _VERSION.match(_run(["--version"]).strip())
    if not m:
        raise HostUnknown(_("herdr doesn't say its version"))
    return m.group(1)


def snapshot(session: str, deadline: float | None = None) -> dict:
    """One session's snapshot (its `result.snapshot`)."""
    d = _json(_run(["api", "snapshot"], session=session, deadline=deadline))
    snap = (d.get("result") or {}).get("snapshot") if isinstance(d.get("result"), dict) else None
    if not isinstance(snap, dict) or not isinstance(snap.get("panes"), list):
        raise HostUnknown(_("herdr's answer has an unexpected shape"))
    return snap


def _pane(session: str, p: dict) -> HostPane | None:
    pid = p.get("pane_id")
    if not isinstance(pid, str) or not pid:
        return None
    sess = p.get("agent_session") if isinstance(p.get("agent_session"), dict) else {}
    claimed = sess.get("value") if sess.get("kind") == "id" and isinstance(sess.get("value"), str) else None
    cwd = p.get("foreground_cwd")
    agent = p.get("agent")
    return HostPane(pane_id=f"{session}/{pid}", machine=None, cwd=cwd if isinstance(cwd, str) and cwd else None,
                    pid_hint=None, claimed_kind=agent if isinstance(agent, str) and agent else None,
                    claimed_state=STATES.get(p.get("agent_status"), "unknown"), claimed_session=claimed)


def pane_shell(pane_id: str) -> int | None:
    """The pid of the shell herdr started for this pane (`pane process-info`'s shell_pid): only where the platform starts
    reading the operating system's process table, never a proof by itself. The pane id is this adapter's own
    "<session>/<pane>" from panes(); one in another form is None."""
    session, sep, pane = pane_id.partition("/") if isinstance(pane_id, str) else ("", "", "")
    if not sep or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", session) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9:_-]{0,63}", pane):
        return None
    d = _json(_run(["pane", "process-info", "--pane", pane], session=session))
    info = (d.get("result") or {}).get("process_info") if isinstance(d.get("result"), dict) else None
    pid = info.get("shell_pid") if isinstance(info, dict) else None
    return pid if isinstance(pid, int) and not isinstance(pid, bool) and pid > 1 else None


_TOKEN = re.compile(r"[A-Za-z0-9_-]{1,32}")


WORKSPACE = re.compile(r"w[0-9]{1,6}")   # a workspace id, the part of a pane id before ":" (snapshot-shape checks it)
PLACE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}/w[0-9]{1,6}")   # "<session>/<workspace>", as annotate returns


def _place(pane_id) -> str | None:
    """"<session>/<workspace>" of one of panes()' pane ids, or None."""
    session, sep, pane = pane_id.partition("/") if isinstance(pane_id, str) else ("", "", "")
    workspace = pane.split(":", 1)[0]
    if sep and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", session) and WORKSPACE.fullmatch(workspace):
        return f"{session}/{workspace}"
    return None


def annotate(groups, key: str, previous, deadline: float | None = None) -> dict:
    """Each workspace holding a group's panes gets the sum of those groups' counts as its token `key`
    (`workspace report-metadata <workspace> --source brunna --token key=N --ttl-ms …`); one in previous that still holds a
    pane and is now at 0 is cleared (`--clear-token`); one that holds none (closed: herdr answers workspace_not_found) is
    left to its lifetime. Each workspace on its own: {"placed": ["<session>/<workspace>" holding the token now],
    "failed": n}. herdr draws a workspace's token in its sidebar only where the owner's own sidebar rows name it ($key:
    notes())."""
    import time
    from session_host_ports import ANNOTATE_TTL_S
    if not isinstance(key, str) or not _TOKEN.fullmatch(key):
        raise HostUnknown(_("herdr refused the read"))
    deadline = min(deadline, time.monotonic() + CALL_BUDGET_S) if deadline else time.monotonic() + CALL_BUDGET_S
    sums = {}
    for pane_ids, count in groups or []:
        n = count if isinstance(count, int) and not isinstance(count, bool) and count > 0 else 0
        for place in {pl for pid in pane_ids or [] if (pl := _place(pid))}:
            sums[place] = sums.get(place, 0) + n
    now = {pl for pl, n in sums.items() if n > 0}
    clear = {pl for pl in previous or [] if isinstance(pl, str) and pl in sums and pl not in now}
    placed, failed = set(), 0
    for place in sorted(now | clear):
        session, _sl, workspace = place.partition("/")
        args = ["workspace", "report-metadata", workspace, "--source", "brunna"]
        args += ["--token", f"{key}={sums[place]}", "--ttl-ms", str(ANNOTATE_TTL_S * 1000)] if place in now \
            else ["--clear-token", key]
        try:
            _run(args, session=session, deadline=deadline)
        except HostUnknown:
            failed += 1
            if place in clear:
                placed.add(place)   # still holds the old count: cleared next time
            continue
        if place in now:
            placed.add(place)
    return {"placed": sorted(placed), "failed": failed}


def report(pane_id: str, key: str, value: str | None, deadline: float | None = None) -> None:
    """The value as the token `key` on one pane (`pane report-metadata <pane> --source brunna --token key=value
    --ttl-ms …`; None clears it): display only, never the agent-state route. herdr draws a pane's token in its sidebar's
    agent rows only where the owner's own rows name it ($key: notes())."""
    from session_host_ports import ANNOTATE_TTL_S
    if not isinstance(key, str) or not _TOKEN.fullmatch(key) or (value is not None and not _TOKEN.fullmatch(str(value))):
        raise HostUnknown(_("herdr refused the read"))
    session, sep, pane = pane_id.partition("/") if isinstance(pane_id, str) else ("", "", "")
    if not sep or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", session) \
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9:_-]{0,63}", pane):
        raise HostUnknown(_("herdr refused the read"))
    import time
    args = ["pane", "report-metadata", pane, "--source", "brunna"]
    args += ["--clear-token", key] if value is None else ["--token", f"{key}={value}", "--ttl-ms", str(ANNOTATE_TTL_S * 1000)]
    own = time.monotonic() + CALL_BUDGET_S
    _run(args, session=session, deadline=min(deadline, own) if deadline else own)


def notify(title: str, body: str, deadline: float | None = None) -> str | None:
    """herdr's own notice (`notification show`, no sound) in each running session; None when one showed it, else why
    not: herdr shows none while its notices are off (ui.toast.delivery, the owner's setting)."""
    import time
    own = time.monotonic() + CALL_BUDGET_S
    deadline = min(deadline, own) if deadline else own
    shown, why = False, None
    for session in running_sessions(deadline):
        d = _json(_run(["notification", "show", str(title)[:60], "--body", str(body)[:200], "--sound", "none"],
                       session=session, deadline=deadline))
        res = d.get("result") if isinstance(d.get("result"), dict) else {}
        if res.get("shown") is True:
            shown = True
        elif res.get("reason") == "disabled":
            why = _("herdr's notices are off (ui.toast.delivery in herdr's settings)")
    return None if shown else (why or _("herdr didn't show the notice"))


def notes() -> list[str]:
    """What the owner can set in herdr for what the platform puts there to show (herdr's settings are the owner's)."""
    return [_("to see each project's open letters in herdr's sidebar, add \"$brunna_mail\" to [ui.sidebar.spaces] rows "
              "in herdr's settings"),
            _("to see herdr's own notice when something new needs you, set [ui.toast] delivery to \"herdr\" in herdr's "
              "settings"),
            _("to see on an agent's row when brunna is answering that session's mail in the background, add \"$brunna_run\" "
              "to [ui.sidebar.agents] rows in herdr's settings")]


def server_process(args: str) -> bool:
    """Whether a command line is a herdr server (`herdr [--session <name>] server`), the parent of every pane's shell."""
    words = args.split() if isinstance(args, str) else []
    return bool(words) and os.path.basename(words[0]) == "herdr" and words[-1] == "server"


def panes(machine=None) -> list[HostPane]:
    """Every pane of every running session on this computer. One that can't be read makes the whole look HostUnknown:
    a partial list would read as the whole."""
    import time
    if machine is not None:
        raise HostUnknown(_("panes on another machine are not read"))
    deadline = time.monotonic() + CALL_BUDGET_S
    names = running_sessions(deadline)
    if len(names) > MAX_SESSIONS:
        raise HostUnknown(_("more herdr sessions are running than are read in one look"))
    out = []
    for name in names:
        out += [hp for p in snapshot(name, deadline)["panes"] if isinstance(p, dict) and (hp := _pane(name, p))]
    return out
