#!/bin/sh -c exec${IFS}"${0%/*}/py"${IFS}"$0"${IFS}"$@"
"""The built-in minimal owner side: the principal side of Principal Handoff 0.3 (docs/design/tool-agnostic.md,
"the owner side can be swapped").

For people without a personal assistant: {settings} `owner_side: builtin` (the default when there is no assistant.api).
It and the assistant are two implementations of the same interface: the registrar (requester side) still writes
the owner's to-dos as `raised` records and applies the `settled` ones it gets back, without knowing who's on the
other side.

  owner.py list [--project P]                 open to-dos (Acts) and questions
  owner.py question <id>                      one question whole: its text, context, options, default, where its detail
                                              is, who asked and when (also `brunna question <id>`); any owner side
  owner.py done | drop | already-done <key> [--note "…"]
                                              close a to-do: write `settled` (authority principal = the owner said so),
                                              the registrar deletes that line by key tonight
  owner.py answer <question id> "answer"      answer a question a project asked (goes back to the asking project; the
                                              librarian / that session applies it)
  owner.py notify                             send a notification when there are new to-dos or questions (the channels
                                              in {settings} alerts); used by a scheduled job

Only the owner runs closing and answering (this is not a command for project sessions: the permission rules only let
the mailbox commands through, not this one). When the owner side is the assistant this script can only list: closing
is done on the assistant's side, otherwise two principal sides would fight (spec R2: settlement belongs only to the
principal side).
"""
from __future__ import annotations

import argparse
import datetime
import importlib.machinery
import importlib.util
import json
import pathlib
import re
import sys

BIN = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(BIN))
import hubconf  # noqa: E402
import i18n  # noqa: E402
import ph_wire  # noqa: E402

_ = i18n.domain(__file__)

OUTCOMES = {"done": "done", "drop": "dropped", "already-done": "already_done"}
SEEN = hubconf.STATE / "owner-notified.json"


def _hubbus():
    loader = importlib.machinery.SourceFileLoader("hubbus_owner", str(BIN / "hubbus"))
    spec = importlib.util.spec_from_loader("hubbus_owner", loader)
    m = importlib.util.module_from_spec(spec)
    loader.exec_module(m)
    return m


def _registrar():
    spec = importlib.util.spec_from_file_location("registrar_owner", BIN / "registrar.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def projects() -> list[str]:
    """The registered projects and the platform, and the installed services that may ask (their tasks are listed and
    settled here like a project's: docs/design/service-ecosystem.md, step 4)."""
    return sorted({*hubconf.roster(), hubconf.hub_project(), *_services()})


def _services() -> list[str]:
    try:
        import service_mail
        return list(service_mail.boxes())
    except Exception:   # noqa: BLE001
        return []


def open_items(only: str | None = None) -> list[dict]:
    """[{kind: task, project, key, text, since} | {kind: question, project, id, text, since, options?, default?}]: since
    is when it was raised (the first need record's ts; the question's ts)."""
    reg = _registrar()
    out = []
    only = _hubbus().now_named(only) if only else None   # a name it had before a rename: the same project
    for p in projects():
        if only and p != only:
            continue
        led = reg.Ledger(p)
        for k in led.open():
            text = led.terms(k)[0]
            since = min((r.get("ts") or "" for r in led.need.get(k) or []), default="")
            out.append({"kind": "task", "project": p, "key": k, "text": text or "", "since": since})
    hb = _hubbus()
    c = hb.db()
    for q in hb.open_questions(c, only):
        out.append({"kind": "question", "project": q["project"], "id": q["id"], "text": q["text"], "since": q.get("ts") or "",
                    **{k: q[k] for k in ("options", "default") if k in q}})
    return out


CONTROL = re.compile(r"[\x00-\x09\x0b-\x1f\x7f-\x9f]")   # a project agent's text on the owner's terminal: no control characters


def show_question(qid: str) -> int:
    """A question to the owner, whole (docs/design/owner-questions.md, part 3, "Without the assistant"): what
    open-questions and the list cut to a line. Open or closed: what was asked doesn't change."""
    hb = _hubbus()
    c = hb.db()
    q = hb.question_asked(c, qid)
    if q is None:
        print(_("no question with id {id} (`brunna owner list` shows the open ones)", id=qid), file=sys.stderr)
        return 1
    if qid.startswith("lease-"):   # a lease handover's: the assistant keeps it (open_questions leaves these out)
        print(_("{id} came from a discussion with {assistant}, which keeps it; its text:", id=qid,
                assistant=hubconf.get("assistant.name") or _("the assistant")))
        print(CONTROL.sub("", q.get("text") or ""))
        return 0
    open_ = next((o for o in hb.open_questions(c, q["project"]) if o["id"] == qid), None)
    whole = {**q, **(open_ or {})}   # the open view carries what the question was sent with
    print(_("{project} asked {owner} on {when} ({id}, {state}):", project=whole["project"], owner=hubconf.owner_tag(),
            when=str(whole.get("ts") or "")[:16].replace("T", " "), id=qid,
            state=_("open") if open_ else _("closed")))
    print()
    print(CONTROL.sub("", whole.get("text") or ""))   # a person's context and files are in it (hubbus owner_text)
    if whole.get("options"):
        print(_("Options:"))
        for o in whole["options"]:
            if isinstance(o, dict):
                print(CONTROL.sub("", f"  {o.get('id')} = {o.get('label')}"))
    if whole.get("default"):
        print(CONTROL.sub("", _("Until answered, the project proceeds with: {default}", default=whole["default"])))
    if whole.get("project") in _services():   # a program's question (the Program binding, §9's SHOULDs)
        print(_("This is an installed service's own question: only the option you name (its id or its exact label) is "
                "acted on; an answer with anything else sends the question back to it."))
    print()
    print(_("To talk it through, open a discussion about it with {assistant} (a lease with this question), or a session "
            "in {project}'s folder.", assistant=hubconf.get("assistant.name") or _("the assistant"), project=whole["project"])
          if hubconf.owner_side() != "builtin" else
          _("To talk it through, open a session in {project}'s folder and ask about question {id}; to answer: brunna owner "
            "answer {id} \"…\"", project=whole["project"], id=qid))
    return 0


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def settle(key: str, outcome: str, note: str | None) -> int:
    reg = _registrar()
    for p in projects():
        led = reg.Ledger(p)
        if key not in led.known():
            continue
        if led.withdrawn(key):
            print(_("{key} was withdrawn by {project}; nothing to settle", key=key, project=p), file=sys.stderr)
            return 1
        rev = led.terms(key)[1]
        need = max((r for r in led.need.get(key, []) if r.get("terms") and r.get("terms_rev", 1) == (rev or 1)),
                   key=lambda r: (r.get("ts", ""), r.get("id", "")), default=None)
        heads = [r["id"] for r in led.settle.get(key, [])
                 if r["id"] == (reg.current(led.settle.get(key, [])) or {}).get("id")]
        n = len(led.settle.get(key, [])) + 1
        rec = {"ph": ph_wire.send_version(), "ext": ph_wire.ext("acts"), "id": f"s:{key}:{n}", "type": "settled",
               "origin": "principal",
               "by": hubconf.party("principal_side"), "key": key, "project": led.filed(key), "ts": _now(), "outcome": outcome,
               "terms_rev": rev or 1, "authority": {"kind": "principal", "decider": hubconf.party("principal")}}
        if need:   # core §4: what the settlement was made against (a v1 task has no need record to digest)
            rec["terms_digest"] = ph_wire.terms_digest(need, rec["ph"])
        if heads:
            rec["supersedes"] = heads
        if note:
            rec["note"] = note
        hb = _hubbus()
        errs = hb.record_errors(rec)
        if errs:
            print(_("record invalid: {errors}", errors="; ".join(errs)), file=sys.stderr)
            return 1
        c = hb.db()
        c.execute("BEGIN IMMEDIATE")
        eid, new = hb.publish_record(c, rec, hb.OWNER_ADDRESS, p)
        c.execute("COMMIT")
        print(_("{project}:{key} → {outcome} ({event}{again}); registrar updates STATE.md by key tonight",
                project=p, key=key, outcome=outcome, event=eid, again="" if new else _(", sent before")))
        return 0
    print(_("no to-do with key {key} (`brunna owner list` shows the open ones)", key=key), file=sys.stderr)
    return 1


def _answer(project: str, asked: dict, text: str) -> dict:
    """The answer as the Program binding asks of a principal side that follows it (§9), for a program's question (an
    installed service's): one of its options named, by id first, then by its exact label, gives answer.option and the
    label as the text, no note; anything else stays text, which the program asks again about."""
    if project not in _services():
        return {"text": text}
    opts = [o for o in ((asked.get("terms") or {}).get("options") or []) if isinstance(o, dict)]
    said = text.strip()
    for o in [*[o for o in opts if o.get("id") == said], *[o for o in opts if o.get("label") == said]]:
        return {"option": o.get("id"), "text": str(o.get("label") or "")}
    return {"text": text}


def answer(qid: str, text: str) -> int:
    """The owner's answer as Decisions settled (authority principal), the record the assistant would send: it goes to
    the session that asked, and tonight's librarian applies it if that session doesn't."""
    hb = _hubbus()
    c = hb.db()
    q = hb.question_asked(c, qid)
    if q is None:
        print(_("no question with id {id} (`brunna owner list` shows the open ones)", id=qid), file=sys.stderr)
        return 1
    proj = q["project"]
    before = [r["record"]["id"] for r in hb.records(c, proj, None, {"settled"}, direction="in")
              if r["record"].get("key") == qid and ph_wire.family(r["record"].get("ext")) == "decisions"]
    need = hb.need_state(c, proj, qid, "decisions")   # None: a v1 question letter, no need record
    version = ph_wire.send_version()
    # core §4: what it was settled against. A v1 letter's question has no need record: its terms are the letter's text,
    # as the raised it stands for (a 0.4 or 0.5 settlement without a digest is not a valid record)
    asked = need["record"] if need else {"ext": ph_wire.ext("decisions"), "project": q["filed"], "key": qid,
                                         "terms_rev": 1, "terms": {"text": q["text"]}}
    rec = {"ph": version, "ext": ph_wire.ext("decisions"), "id": f"s:{qid}:{len(before) + 1}", "type": "settled",
           "origin": "principal",
           "by": hubconf.party("principal_side"), "key": qid, "project": q["filed"], "ts": _now(), "outcome": "decided",
           "answer": _answer(proj, asked, text), "terms_rev": need["rev"] if need else 1,
           "authority": {"kind": "principal", "decider": hubconf.party("principal")},
           "terms_digest": ph_wire.terms_digest(asked, version)}
    if before:
        rec["supersedes"] = before[-1:]   # answered again: the new answer replaces the last one
    c.execute("BEGIN IMMEDIATE")
    eid, _new = hb.publish_record(c, rec, hb.OWNER_ADDRESS, proj, *hb.answer_routing(c, rec))
    c.execute("COMMIT")
    print(_("answer sent to {project} ({id}); the session that asked, or tonight's librarian, applies it",
            project=proj, id=eid))
    return 0


def notify() -> int:
    """Notify only about newly appeared to-dos and questions (remembers which were notified); nothing new, nothing sent.
    If it can't be sent, it's recorded in alert's failure record and the status page shows red."""
    import alert
    items = open_items()
    ids = {it.get("key") or it.get("id") for it in items}
    try:
        seen = set(json.loads(SEEN.read_text()))
    except (OSError, ValueError):
        seen = set()
    new = [it for it in items if (it.get("key") or it.get("id")) not in seen]
    if new and not alert.configured():
        # nothing to send on (not a failure): they stay new, so a channel set up later still gets them
        print(_("owner side: {open} open, {new} new; no alert channel is set ({settings} alerts), so they wait in "
                "`brunna owner list`", open=len(items), new=len(new)))
        return 0
    if new:
        lines = [_("{owner}, {new} new {new:item is|items are} waiting for you ({total} in all; `brunna owner list`):",
                   owner=hubconf.owner_tag(), new=len(new), total=len(items))]
        lines += [_("- {mark} {project}: {text}", mark="❓" if it["kind"] == "question" else "☐", project=it["project"],
                    text=it["text"][:120]) for it in new[:20]]
        if alert.send("\n".join(lines)):
            alert.clear_failure("owner-notify")
        else:
            alert.record_failure("owner-notify", _("the owner's to-do notification could not be sent "
                                                   "(no working channel in {settings} alerts?)"))
            print(_("the notification could not be sent"), file=sys.stderr)
            return 1
    SEEN.parent.mkdir(parents=True, exist_ok=True)
    SEEN.write_text(json.dumps(sorted(x for x in ids if x)))   # closed ones drop out; reopened ones are notified again
    print(_("owner side: {open} open, {new} new", open=len(items), new=len(new)))
    return 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="owner.py")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list").add_argument("--project")
    for name in OUTCOMES:
        s = sub.add_parser(name)
        s.add_argument("key")
        s.add_argument("--note")
    s = sub.add_parser("answer")
    s.add_argument("id")
    s.add_argument("text")
    sub.add_parser("question").add_argument("id")
    sub.add_parser("notify")
    a = ap.parse_args(argv)
    if a.cmd == "list":
        items = open_items(a.project)
        for it in items:
            ref = it.get("key") or it.get("id")
            first = (it["text"].splitlines() or [""])[0]
            print(f"{'❓' if it['kind'] == 'question' else '☐'} {it['project']:<24} {ref}  {first[:100]}"
                  f"{_hubbus().assumed(it)}")
        print(_("({n} open)", n=len(items)))
        if any(it["kind"] == "question" for it in items):
            print(_("A question whole, with its context and options: brunna question <id>"))
        return 0
    if a.cmd == "question":
        return show_question(a.id)
    if hubconf.owner_side() != "builtin":
        print(_("the owner side is {assistant} ({settings} owner_side: assistant): settle and answer there; "
                "here you can only list (two principal sides would conflict)",
                assistant=hubconf.get("assistant.name") or _("the assistant")), file=sys.stderr)
        return 2
    if a.cmd in OUTCOMES:
        return settle(a.key, OUTCOMES[a.cmd], a.note)
    if a.cmd == "answer":
        return answer(a.id, a.text)
    return notify()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
