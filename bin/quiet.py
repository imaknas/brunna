#!/bin/sh -c exec${IFS}"${0%/*}/py"${IFS}"$0"${IFS}"$@"
"""Quiet times: hours a project has the machine to itself, which the platform's own heavy work waits out (docs/design/quiet-times.md).

  brunna quiet                              what runs and what comes
  brunna quiet add --from <time|now> (--to <time> | --for <1h30m>) --why "…" [--project <name>]
  brunna quiet end <id>                     ends it now, or takes it back

A time is "2026-01-31 21:45" or "21:45" (the next one), in this machine's time zone. add and end are for the project whose
folder this is; from a folder that is no project's (the owner's), end takes any and add --project isn't held to STRETCH_H.

As a library:
  hold(project, seconds)         → the quiet time that work of project, begun now and taking so long, has to wait for, or None
  wait(project, seconds, what)   → waits it out, saying so on stderr; whether it waited
  usual(records)                 → how long the project's merges take, from its run log (tiers.RunLog)
  apply(project, op, now)        → one add or end, checked; what an outbox's operation goes through too (hubbus)

The file (hubconf.shared()/quiet.json: {v, times: [{id, project, start, end, why, ended?}]}, seconds since 1970) is read from every
sandbox and written only outside them, whole, under a lock.
"""
from __future__ import annotations

import argparse
import contextlib
import datetime
import fcntl
import json
import math
import os
import pathlib
import re
import secrets
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import hubconf  # noqa: E402
import i18n  # noqa: E402

_ = i18n.domain(__file__)

STRETCH_H = 6        # quiet times closer than BREAK_H to each other are one stretch, at most this long
BREAK_H = 2
AHEAD_DAYS = 30
KEEP_S = 7 * 86400   # an ended one stays this long, so an operation taken twice changes nothing
MAX = 200            # kept at once
WHY_MAX = 200
POLL_S = 15
USUAL_S, USUAL_MIN_S, USUAL_MAX_S = 15 * 60, 60, 45 * 60
BRANCH_S = 30 * 60   # a branch call's look ahead
JOB_S = 15 * 60      # a heavy job's
ID = re.compile(r"q[0-9]{8}-[0-9a-f]{8}")


class Refused(ValueError):
    pass


def _same(kept: str, project: str | None) -> bool:
    """Whether a kept one is this project's, under a name it had before a rename too."""
    return project is not None and (kept == project or kept in hubconf.former_names(project))


def path() -> pathlib.Path:
    return hubconf.shared() / "quiet.json"


def _time(x) -> bool:
    """A moment every use of it can take: a number, up to the year 2100."""
    return isinstance(x, (int, float)) and not isinstance(x, bool) and 0 <= x < 4102444800


def _ok(t) -> bool:
    return (isinstance(t, dict) and all(isinstance(t.get(k), str) for k in ("id", "project", "why")) and _time(t.get("start"))
            and _time(t.get("end")) and (t.get("ended") is None or _time(t["ended"])))


def _load() -> list[dict]:
    try:
        return [t for t in json.loads(path().read_text())["times"] if _ok(t)]
    except FileNotFoundError:
        return []


def times() -> list[dict]:
    """Every one kept, ended or not; none, and said, when the file can't be read: nobody waits for what can't be told."""
    try:
        return _load()
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as e:
        print(_("quiet: the list of quiet times can't be read, so nothing waits for one ({error})", error=e), file=sys.stderr)
        return []


def coming(now: float | None = None) -> list[dict]:
    """Those that run or come, the first first."""
    now = time.time() if now is None else now
    return sorted((t for t in times() if t["end"] > now and not t.get("ended")), key=lambda t: t["start"])


def hold(project: str | None, seconds: float = 0, now: float | None = None) -> dict | None:
    now = time.time() if now is None else now
    return next((t for t in coming(now) if t["start"] < now + max(seconds, 1) and not _same(t["project"], project)), None)


def usual(records: list[dict]) -> float:
    """The longest of the last five merges that ran tests: what their tiers took, hits (0 s) left out."""
    runs: dict[str, float] = {}
    for r in records:
        try:
            if r.get("moment") == "merge" and r.get("result") in ("pass", "fail"):
                runs[str(r["run"])] = runs.pop(str(r["run"]), 0.0) + float(r["secs"])
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
    last = [s for s in runs.values() if math.isfinite(s)][-5:]
    return min(max(max(last), USUAL_MIN_S), USUAL_MAX_S) if last else USUAL_S


def clock(at: float) -> str:
    d, today = datetime.datetime.fromtimestamp(at), datetime.date.today()
    return d.strftime("%H:%M") if d.date() == today else d.strftime("%Y-%m-%d %H:%M")


def said(t: dict) -> str:
    return _("{project} has the machine to itself {start} to {end}: {why} ({id})", project=t["project"], start=clock(t["start"]),
             end=clock(t["end"]), why=t["why"], id=t["id"])


def wait(project: str | None, seconds: float, what: str) -> bool:
    """Waits until nothing holds it. Said once per quiet time, on stderr, at once."""
    told, waited = None, False
    while (t := hold(project, seconds)):
        if t["id"] != told:
            told = t["id"]
            print(f"{what}: " + said(t) + "\n" + _(
                "Nothing has been changed yet. This waits until then and goes on by itself: leave it running in the background, "
                "or stop it and run it later. What can't wait is asked of {project}, which can end it early "
                "(brunna quiet end {id}).", project=t["project"], id=t["id"]), file=sys.stderr, flush=True)
        waited = True
        time.sleep(min(POLL_S, max(0.2, t["end"] - time.time())))
    return waited


# ---------- registering ----------

@contextlib.contextmanager
def _locked():
    path().parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path().with_name("quiet.lock"), os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _stretch(new: dict, others: list[dict]) -> float:
    """How long the stretch new would be part of is."""
    start, end = new["start"], new["end"]
    for _i in others:
        for t in others:
            if t["start"] < end + BREAK_H * 3600 and t["end"] > start - BREAK_H * 3600:
                start, end = min(start, t["start"]), max(end, t["end"])
    return end - start


def _until(t: dict) -> float:
    return min(t["end"], t.get("ended") or t["end"])


def apply(project: str | None, op: dict, now: float | None = None, owner: bool = False) -> dict:
    """op: {do: add, id, start, end, why} or {do: end, id}. The quiet time as it stands afterwards. Refused says why nothing changed.
    owner: whoever asks is the owner: any project's, and no limit on how long."""
    now = time.time() if now is None else now
    if not isinstance(op.get("id"), str) or not ID.fullmatch(op["id"]):
        raise Refused(_("quiet: an id looks like q01312145-0a1b2c3d (brunna quiet lists them)"))
    with _locked():
        try:
            all_ = _load()
        except (ValueError, KeyError, TypeError, RecursionError):   # what can't be read holds nothing: begun anew
            all_ = []
        keep = _recent(all_, now)
        old = next((t for t in keep if t["id"] == op["id"]), None)
        if op.get("do") == "end":
            if old is None or not (owner or _same(old["project"], project)):
                raise Refused(_("quiet: this project has no quiet time {id}", id=op["id"]))
            if not old.get("ended") and old["end"] > now:
                old["ended"] = now
            t = old
        elif op.get("do") == "add":
            if old is not None and _same(old["project"], project):
                return old
            t = _checked(project, op, keep, now, owner)
            keep.append(t)
        else:
            raise Refused(_("quiet: only add and end"))
        hubconf.write_atomic(path(), json.dumps({"v": 1, "times": keep}, ensure_ascii=False, indent=1) + "\n", mode=0o644)
        return t


def _recent(all_: list[dict], now: float) -> list[dict]:
    return [t for t in all_ if t["end"] > now - KEEP_S]


def _checked(project: str | None, op: dict, kept: list[dict], now: float, owner: bool) -> dict:
    t = {"id": op["id"], "project": project, "start": op.get("start"), "end": op.get("end"), "why": op.get("why")}
    if not _ok(t):
        raise Refused(_("quiet: a quiet time needs a project, a start, an end and a why"))
    t["why"] = " ".join("".join(c if c.isprintable() else " " for c in t["why"]).split())[:WHY_MAX]
    if not t["why"]:
        raise Refused(_("quiet: say why (--why): whoever waits is told"))
    if t["end"] <= max(t["start"], now):
        raise Refused(_("quiet: it would be over already, or end before it starts"))
    if t["start"] > now + AHEAD_DAYS * 86400:
        raise Refused(_("quiet: at most {n} days ahead", n=AHEAD_DAYS))
    if len(kept) >= MAX or any(k["id"] == t["id"] for k in kept):
        raise Refused(_("quiet: too many are kept already"))
    t["start"] = max(t["start"], now - 60)
    past = [{**k, "end": _until(k)} for k in kept if _until(k) > k["start"]]
    for k in past:
        if k["end"] > now and not k.get("ended") and k["start"] < t["end"] and k["end"] > t["start"]:
            raise Refused(_("quiet: it overlaps another: {other}", other=said(k)))
    if not owner and _stretch(t, past) > STRETCH_H * 3600 + 60:
        raise Refused(_("quiet: after at most {h} hours the machine is everyone's for {b}: with the quiet times less than {b} hours before "
                        "or after it, this one makes more. Make it shorter, move it, or ask the owner", h=STRETCH_H, b=BREAK_H))
    return t


# ---------- the command ----------

def moment(text: str, after: float) -> float:
    """"now", "HH:MM" (the first one after `after`) or a date with a time, as seconds since 1970."""
    text = text.strip()
    if text == "now":
        return time.time()
    try:
        if re.fullmatch(r"\d{1,2}:\d{2}", text):
            h, m = map(int, text.split(":"))
            d = datetime.datetime.fromtimestamp(after).replace(hour=h, minute=m, second=0, microsecond=0)
            return (d if d.timestamp() > after else d + datetime.timedelta(days=1)).timestamp()
        d = datetime.datetime.fromisoformat(text)
        if re.search(r"\d:\d", text):
            return d.timestamp()
    except (ValueError, OverflowError, OSError):
        pass
    raise Refused(_("quiet: {text!r} is no time: now, 21:45 or \"2026-01-31 21:45\"", text=text[:60]))


def length(text: str) -> float:
    m = re.fullmatch(r"(?:(\d{1,3})h)?(?:(\d{1,4})m)?", text.strip())
    if not m or not any(m.groups()):
        raise Refused(_("quiet: {text!r} is no length: 90m, 2h or 1h30m", text=text[:60]))
    return int(m[1] or 0) * 3600 + int(m[2] or 0) * 60


def show() -> None:
    if not (rows := coming()):
        print(_("No quiet time runs or comes."))
    for t in rows:
        print(("▶ " if t["start"] <= time.time() else "  ") + said(t))


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="brunna quiet")
    sub = ap.add_subparsers(dest="do")
    add = sub.add_parser("add")
    add.add_argument("--from", dest="start", required=True)
    till = add.add_mutually_exclusive_group(required=True)
    till.add_argument("--to")
    till.add_argument("--for", dest="length")
    add.add_argument("--why", required=True)
    add.add_argument("--project")
    end = sub.add_parser("end")
    end.add_argument("id")
    a = ap.parse_args(argv)
    if not a.do:
        show()
        return 0
    import todo
    mail = todo.mailbox()
    here = mail.project_of(pathlib.Path(os.getcwd()))
    try:
        project, owner = here, here is None
        if a.do == "add":
            if a.project and a.project != here:
                if not owner:
                    raise Refused(_("quiet: this folder is {project}'s: a quiet time is registered in the folder of the project it is for",
                                    project=here))
                if a.project not in hubconf.projects():
                    raise Refused(_("quiet: no such project: {project}", project=a.project))
                project = a.project
            if not project:
                raise Refused(_("quiet: this folder is no project's: say whose it is (--project)"))
            now = time.time()
            start = moment(a.start, now)
            stop = start + length(a.length) if a.length else moment(a.to, start)
            op = {"do": "add", "id": time.strftime("q%m%d%H%M-") + secrets.token_hex(4), "start": start, "end": stop, "why": a.why}
        else:
            op = {"do": "end", "id": a.id}
        if here and mail.outboxed(here):
            if a.do == "add":   # what can be told from here is told now; the platform checks again
                _checked(here, op, _recent(times(), time.time()), time.time(), False)
            mail.outbox_put(here, {"op": "quiet", **op})
            print(_("{id}: with the platform, which takes it within a minute (brunna quiet shows it then; a refusal comes as a letter)",
                    id=op["id"]))
            return 0
        t = apply(project, op, owner=owner)
    except Refused as e:
        print(e, file=sys.stderr)
        return 1
    if a.do == "end":
        print(_("Ended: {id}. What waits for it goes on.", id=t["id"]))
        return 0
    print(said(t))
    print(_("Until then, and in it, the platform's merges, `brunna test`, heavy jobs and new branch calls of other projects wait. What already "
            "runs goes on, and tests a session starts by itself aren't held. Done early: brunna quiet end {id}", id=t["id"]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
