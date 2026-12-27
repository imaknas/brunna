#!/bin/sh -c exec${IFS}"${0%/*}/py"${IFS}"$0"${IFS}"$@"
"""`brunna runs`: when this project's scheduled jobs last ran, how each run ended, and what it printed.

    job_runs.py                      every job this folder's project declares, with its last run
    job_runs.py <job> [--back N]     that job's last runs, and the output of the newest (N runs before it)

A job that says nothing when all is well can't be told from one that never ran; the scheduler's log says it, but for every
project at once and outside a sandbox's reach. So the scheduler records each run here (begin, end), and a project reads
its own jobs' only, found from the folder the command runs in:

  the record    .state/job-runs/<project>__<job>.json: the newest KEEP runs, oldest first, each {id, by: schedule|hand,
                started, ended, exit, ok, pid, proc, limit, log, from, to}; from and to are the run's part of the job's log of
                the day, which its runs share. Written under a lock of its own; what fails here is said in the scheduler's
                log and never stops a job.
  no end        the run is under way while its process lives and its time limit isn't past, else it is "lost": the
                machine went off, or it was killed
  agent jobs    a clock agent job's command only starts the run in the background (bin/run-agent-job.sh), so its exit
                says "started" and no more: the newest one's state and report are read from .state/agent-jobs/<name>/.
                With cwd: state that folder is the job's own to write, a sandboxed project's too, so nothing in it is
                trusted: no path it names is opened, only a report by its plain name in that folder, never through a link
  sandboxed     neither .state nor .logs is in its sandbox: hubbus dispatch writes view() into the project's own folder
                every minute when it changed (write_views; <platform folder>/jobs.json, beside its mailbox view), and
                the command reads that. It holds only that project's own jobs.

Only runs since this record exists are in it. Runs of the platform's modules are nobody's project's: `schedulectl logs`.
"""
from __future__ import annotations

import argparse
import contextlib
import datetime
import fcntl
import json
import os
import pathlib
import re
import secrets
import sys
import time

BIN = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(BIN))
import hubconf  # noqa: E402
import i18n  # noqa: E402
import names  # noqa: E402
import nofollow  # noqa: E402
import policy  # noqa: E402
import tick_record  # noqa: E402

_ = i18n.domain(__file__)

KEEP = 20                 # runs kept per job
OUTPUTS = 3               # the newest runs whose output is shown
OUTPUT_CAP = 16 << 10     # of a run's output, its end
VIEW_CAP = 32 << 20
HAND_LIMIT_MIN = 24 * 60  # a run started by hand has no time limit, and no process known here
AGENT_LIMIT_H = 6         # an agent run without an end after this long died (the platform's runs are stopped long before)
REPORT = re.compile(r"20[0-9-]{1,30}\.md")   # a report's name (bin/run-agent-job.sh)
STATUS_CAP, REPORT_CAP, ERROR_CAP = 64 << 10, 4 << 20, 2000
GRACE_MIN = 5             # past its limit a run is stopped (SIGTERM, then SIGKILL)
CLOCK = ("at", "every", "between", "days", "days_of_month", "months", "until", "trigger")


# ---------- the record (the scheduler writes it) ----------

def folder(state: pathlib.Path | None = None) -> pathlib.Path:
    return (state or hubconf.STATE) / "job-runs"


def _file(base: pathlib.Path, name: str) -> pathlib.Path:
    return base / f"{name.replace('/', '__')}.json"


@contextlib.contextmanager
def _locked(base: pathlib.Path):
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(base / ".lock", "w") as f:
        for _try in range(50):   # a write is milliseconds; never hold a tick for one that hangs
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                time.sleep(0.1)
        else:
            raise TimeoutError("job-runs is locked")
        yield


def load(base: pathlib.Path, name: str) -> list[dict]:
    try:
        d = json.loads(_file(base, name).read_text())
    except (OSError, ValueError):
        return []
    runs = d.get("runs") if isinstance(d, dict) else None
    return [r for r in runs if isinstance(r, dict) and isinstance(r.get("started"), str)] if isinstance(runs, list) else []


def _save(base: pathlib.Path, name: str, runs: list[dict]) -> None:
    tick_record.save(_file(base, name), json.dumps({"v": 1, "runs": runs[-KEEP:]}, ensure_ascii=False, indent=1))


def _now() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


def _size(log: str) -> int:
    try:
        return os.stat(log).st_size
    except OSError:
        return 0


def begin(state: pathlib.Path, name: str, log: pathlib.Path, limit: float | None = None, by: str = "schedule",
          proc: str | None = None) -> str:
    """A run starts: its id. Called where its output is about to go into log, by the process that waits for it (by
    hand: by the one that starts it). proc: what tells that process from a later one with its number
    (scheduler.process_mark)."""
    rid = secrets.token_hex(6)
    base = folder(state)
    with _locked(base):
        _save(base, name, [*load(base, name), {
            "id": rid, "by": by, "started": _now(), "pid": os.getpid() if by == "schedule" else None,
            "proc": proc, "limit": limit, "log": str(log), "from": _size(str(log))}])
    return rid


def end(state: pathlib.Path, name: str, rid: str, code: int, ok: bool) -> None:
    base = folder(state)
    with _locked(base):
        runs = load(base, name)
        run = next((r for r in runs if r.get("id") == rid and "ended" not in r), None)
        if run is not None:
            run.update(ended=_now(), exit=code, ok=ok, to=_size(run.get("log") or ""))
            _save(base, name, runs)


def drop(state: pathlib.Path, name: str, rid: str | None) -> None:
    """A run that was recorded and could not be started."""
    base = folder(state)
    with _locked(base):
        _save(base, name, [r for r in load(base, name) if r.get("id") != rid])


def replaced(state: pathlib.Path, name: str, rid: str) -> None:
    """A run by hand started where only one can be (its unit's name is the job's): an earlier one without an end is
    gone."""
    base = folder(state)
    with _locked(base):
        runs = load(base, name)
        for r in runs:
            if r.get("by") == "hand" and r.get("id") != rid and "ended" not in r:
                r["lost"] = True
        _save(base, name, runs)


# ---------- what a project is shown ----------

def _alive(run: dict, now: datetime.datetime) -> bool:
    if run.get("lost"):
        return False
    try:
        limit = float(run.get("limit") or HAND_LIMIT_MIN)
        if now - datetime.datetime.fromisoformat(run["started"]) > datetime.timedelta(minutes=limit + GRACE_MIN):
            return False
        if run.get("pid") is None:
            return True
        import scheduler
        return scheduler.pid_alive(int(run["pid"])) and scheduler.still_ours(run)
    except (OSError, TypeError, ValueError):
        return False


def _tail(path: str, start: int, stop: int | None) -> dict:
    """{text, cut}: the end of a file's part, at most OUTPUT_CAP; {gone: true} when the file is no longer there (whole)."""
    try:
        with open(path, "rb") as f:
            size = os.fstat(f.fileno()).st_size
            stop = size if stop is None else stop
            if stop > size:
                return {"gone": True}
            at = max(start, stop - OUTPUT_CAP)
            f.seek(at)
            return {"text": f.read(max(0, stop - at)).decode(errors="replace"), "cut": at > start}
    except OSError:
        return {"gone": True}


def _agent(state: pathlib.Path, name: str, started: str, now: datetime.datetime) -> dict | None:
    """The background run of an agent job, when it is the one started then: its state, end, error and report; {state:
    stopped} when the job had stopped itself, so nothing was started. The folder may be the job's own to write."""
    jobs = state / "agent-jobs"
    try:
        d = json.loads(nofollow.read(jobs, f"{name}/status.json", STATUS_CAP, single=True) or b"{}")
        at = datetime.datetime.fromisoformat(d["started_at"]).astimezone()
        if at < datetime.datetime.fromisoformat(started).astimezone():
            raise ValueError("an earlier run's")
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        try:   # none of its own: skipped, or not written yet
            return {"state": "stopped"} if nofollow.lstat(jobs, f"{name}/STOP") else None
        except OSError:
            return None
    out = {k: str(d[k])[:ERROR_CAP] for k in ("state", "finished_at", "error") if d.get(k)}
    if out.get("state") == "running" and now.astimezone() - at > datetime.timedelta(hours=AGENT_LIMIT_H):
        out["state"] = "lost"
    report = pathlib.PurePath(str(d.get("report") or "")).name
    if REPORT.fullmatch(report):
        try:
            raw = nofollow.read(jobs, f"{name}/{report}", REPORT_CAP, single=True)
        except OSError:
            raw = None
        out["output"] = {"gone": True} if raw is None else \
            {"text": raw[-OUTPUT_CAP:].decode(errors="replace"), "cut": len(raw) > OUTPUT_CAP}
    return out


def view(project: str, state: pathlib.Path | None = None) -> dict:
    """This project's jobs, each with its runs, newest first."""
    import registry
    state = state or hubconf.STATE
    base, now, out = folder(state), datetime.datetime.now(), []
    # a former name another project has now is that project's, and so are its records
    was = [*(o for o in hubconf.former_names(project) if o not in hubconf.projects()), project]
    for job in (hubconf.projects().get(project) or {}).get("jobs") or []:
        runs = sorted((r for p in was for r in load(base, f"{p}/{job['name']}")), key=lambda r: r["started"])[-KEEP:]
        detached = job.get("kind") == "agent" and "trigger" not in job   # run-agent-job.sh leaves the run behind
        shown = []
        after = {}   # log → where the next run's part of it begins: a lost run's part ends there
        for i, r in enumerate(reversed(runs)):
            ended = isinstance(r.get("ended"), str)
            s = {"started": r["started"], "by": r.get("by")}
            if ended:
                s.update(ended=r["ended"], exit=r.get("exit"))
            s["result"] = (("started" if detached else "ok") if r.get("ok") else "failed") if ended else \
                "running" if _alive(r, now) else "lost"
            if i < OUTPUTS:
                s["output"] = _tail(str(r.get("log")), int(r.get("from") or 0),
                                    r.get("to") if ended else after.get(r.get("log")) if s["result"] == "lost" else None)
            after[r.get("log")] = int(r.get("from") or 0)
            if i == 0 and job.get("kind") == "agent" and \
                    (a := _agent(state, registry.agent_state_name(project, job), r["started"], now)):
                s["agent"] = a
            shown.append(s)
        out.append({"name": job["name"], "when": {k: job[k] for k in CLOCK if k in job}, "runs": shown})
    return {"v": 1, "project": project, "jobs": out}


def view_rel(ws, project: str) -> str:
    ws = pathlib.Path(ws)
    return (policy.platform_dir(ws, hubconf.projects().get(project)).relative_to(ws) / "jobs.json").as_posix()


def write_view(project: str, ws: pathlib.Path) -> None:
    """A sandboxed project's view into its folder, only when it changed; replaced, never written through a link."""
    data = json.dumps(view(project), ensure_ascii=False, sort_keys=True).encode()
    rel = view_rel(ws, project)
    try:
        if nofollow.read(ws, rel, VIEW_CAP) == data:
            return
    except OSError:
        pass
    nofollow.replace(ws, rel, data, mode=0o600)


def current(project: str) -> dict | None:
    """The project's view, from where it may read it; None when the platform hasn't written it yet."""
    if not policy.mail_outbox(hubconf.projects().get(project)):
        return view(project)
    ws = hubconf.workspace(project)
    raw = nofollow.read(ws, view_rel(ws, project), VIEW_CAP) if ws else None
    return json.loads(raw) if raw else None


# ---------- as text ----------

def _clean(text: str) -> str:
    """A program's output without its terminal control characters."""
    return "".join(c for c in text if c in "\n\t" or c.isprintable())


def _when(job: dict) -> str:
    """The schedule in the entry's own words, so it reads as the project declared it."""
    return ", ".join(f"{k}: {v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)}" for k, v in job["when"].items())


def _line(run: dict) -> str:
    result, code, agent = run["result"], run.get("exit"), run.get("agent") or {}
    if result == "started" or agent.get("state") == "stopped":
        said = {"running": _("its agent is running"), "ok": _("ok"), "failed": _("FAILED"),
                "lost": _("no end recorded: killed, or the machine went off"),
                "stopped": _("not started: the job has stopped itself")}.get(
            agent.get("state"), _("its agent was started"))
    else:
        said = {"ok": _("ok") if not code else _("ok: problems found and sent (exit {code})", code=code),
                "failed": _("FAILED (exit {code})", code=code), "running": _("running"),
                "lost": _("no end recorded: killed, or the machine went off")}[result]
    times = run["started"].replace("T", " ")
    if (ended := agent.get("finished_at") or run.get("ended")) and not (result == "started" and not agent.get("finished_at")):
        times += f" → {ended[:19].replace('T', ' ')}"
    return f"{times}  {said}" + (_("  (started by hand)") if run.get("by") == "hand" else "")


def report(project: str, job: str | None = None, back: int = 0) -> tuple[bool, str]:
    try:
        seen = current(project)
    except (OSError, ValueError) as e:
        return False, _("runs: cannot read the record of {project}'s jobs ({error}); the platform writes it again within a "
                        "minute", project=project, error=e)
    if seen is None:
        return False, _("runs: the platform hasn't written the record of {project}'s jobs yet; try again in a minute",
                        project=project)
    jobs = {j["name"]: j for j in seen["jobs"]}
    none = _("no run recorded (runs are recorded from the day brunna got this command)")
    if job is None:
        if not jobs:
            return True, _("{project} declares no jobs", project=project)
        rows = [f"{n}  ({_when(j)})\n  {_line(j['runs'][0]) if j['runs'] else none}" for n, j in jobs.items()]
        return True, "\n".join([*rows, _("One job's runs and what it printed: brunna runs <job>")])
    j = jobs.get(job.removeprefix(f"{project}/"))
    if j is None:
        return False, _("runs: {project} declares no job {job}; it has: {jobs}", project=project, job=job[:80],
                        jobs=", ".join(jobs) or _("(none)"))
    out = [f"{j['name']}  ({_when(j)})", *(f"  {_line(r)}" for r in j["runs"])]
    if not j["runs"]:
        return True, "\n".join([out[0], f"  {none}"])
    if not 0 <= back < min(OUTPUTS, len(j["runs"])):
        return False, _("runs: the output is kept for the newest {n} {n:run|runs}: --back 0 to {last}",
                        n=min(OUTPUTS, len(j["runs"])), last=min(OUTPUTS, len(j["runs"])) - 1)
    run = j["runs"][back]
    agent = run.get("agent") or {}
    if agent.get("error"):
        out += ["", _("Its error: {error}", error=_clean(agent["error"]))]
    printed = agent.get("output") or run["output"]
    out += ["", _("What the run of {at} printed:", at=run["started"].replace("T", " "))]
    if printed.get("gone"):
        out.append(_("(its log is no longer kept)"))
    else:
        if printed.get("cut"):
            out.append(_("(only its last {kib} KiB)", kib=OUTPUT_CAP >> 10))
        out.append(_clean(printed["text"]).rstrip() or _("(nothing)"))
    return True, "\n".join(out)


def main() -> int:
    cli = names.current("cli")
    ap = argparse.ArgumentParser(prog=f"{cli} runs", description=_(
        "When this project's scheduled jobs last ran, how each run ended, and what it printed."))
    ap.add_argument("job", nargs="?", help=_("one job: its last runs, and the newest one's output"))
    ap.add_argument("--back", type=int, default=0, metavar="N", help=_("the output of the run N before the newest"))
    a = ap.parse_args()
    import todo
    project = todo.project()
    if not project:
        print(_("runs: not in a project folder: it shows the jobs of the project you are in"), file=sys.stderr)
        return 1
    ok, text = report(project, a.job, a.back)
    print(text, file=sys.stdout if ok else sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
