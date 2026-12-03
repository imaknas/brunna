#!/bin/sh -c exec${IFS}"${0%/*}/py"${IFS}"$0"${IFS}"$@"
"""Who to ask: from a question to the projects that likely know (docs/design/who-to-ask.md, "The build (r2)").

A session with a question that crosses projects learns which projects (or, last, the owner) likely know, from cards
the projects wrote themselves, never from anything they hold:

  card      one line (LINE_MAX) and up to TOPICS topics (TOPIC_MAX each), single line, no control or format character;
            declared by the project's own agent (`brunna who --card … --topics …`, or `--decline`: findable by nobody,
            never asked again). An exclude project (privacy.reflection) can't have one. Kept in who_dir()/cards.json.
  asking    `brunna who "<question>"`: a request file in the project's own folder, <workspace>/.git/<platform>/who/
            <id>.json; the folder names the asker (a guarantee for a sandboxed project, which alone writes there; a claim
            for an unsandboxed one, as its bus sender is). hubbus dispatch takes requests in every minute (take_in, its
            own step), deletes each, and for a question starts the call's process, which writes <id>.answer.json there
            itself: a few seconds after the take-in. The client waits WAIT_S, then says how to pick it up (--wait).
  matching  the who-to-ask point (completion, one attempt) sees the question and the eligible cards under labels
            (c1…), never ids or names it could echo; it answers labels and topic numbers only, and the platform prints
            the stored words. At most SHOW projects, then the owner line when nothing matched, the model says the
            question is the owner's to decide, or the asker is the only project. Fewer than two eligible cards: no call.
  privacy   an include asker's question goes wherever the point runs; a stats_only or exclude asker's only to the default
            runtime with no pin for the point, or to a local provider (impl ollama). Nothing of a question reaches the
            bus, a log or a usage row (llm.answer); what is pending holds no text (who_dir()/calls.json).

Refusals are written to the asker's answer file in fixed words. Never echoing the request.

    who.py --call          the call's process (stdin: what start() wrote)
    who.py --cards-job     the nightly brunna/who-cards job: ask projects with no card, re-ask stale ones, prune
"""
from __future__ import annotations

import datetime
import json
import os
import pathlib
import re
import secrets
import signal
import subprocess
import sys
import time
import unicodedata

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import hubconf  # noqa: E402
import i18n  # noqa: E402

_ = i18n.domain(__file__)

POINT = "who-to-ask"
REQ_ID = re.compile(r"^w\d{8}-[0-9a-f]{12}$")
REQ_CAP = 8 << 10        # one request file
RUN = 20                 # request files taken from one project's folder per tick
DAILY = 20               # questions per project per day
WAIT_S = 90              # the client's wait for its answer (under the agents' 120 s command timeout)
CALL_TIMEOUT_S = 75      # the call's process ends itself by then, answer or not
DEAD_S = CALL_TIMEOUT_S + 30   # a call with no answer this long after its start died: "none" is written for it
ANSWER_KEEP_S = 86400    # an answer nobody read goes a day after it was written
LINE_MAX, TOPICS, TOPIC_MAX = 120, 8, 40
QUESTION_MAX = 2000
SHOW = 3
REASK_DAYS = 30          # a project with no card is asked again after this long
STALE_DAYS = 90          # a card older than this is asked to be checked
CARD_LETTER = "who-card-"   # the id prefix of the platform's own request for a card (who_card in a triage run)


# ---------- storage (the platform's; no sandbox reads or writes it) ----------

def _dir(make: bool = False) -> pathlib.Path:
    d = hubconf.who_dir()
    if make:
        d.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        d.mkdir(mode=0o700, exist_ok=True)
    return d


def _load(name: str) -> dict:
    try:
        d = json.loads((_dir() / name).read_text())
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def _save(name: str, data: dict) -> None:
    _dir(make=True)
    f = _dir() / name
    tmp = f.with_name(f".{name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(data, ensure_ascii=False, sort_keys=True))
    os.replace(tmp, f)


def cards() -> dict:
    """{project: {line, topics, ts} | {declined: true, ts}}"""
    return _load("cards.json")


# ---------- a card's words ----------

def clean(text, limit: int) -> str | None:
    """The text as one line to print, or None: not a string, empty, too long, or holding a control or format character
    (a newline would forge another line; an escape would reach a terminal)."""
    if not isinstance(text, str):
        return None
    t = text.strip()
    if not t or len(t) > limit or any(unicodedata.category(ch).startswith("C") for ch in t):
        return None
    return t


def card_problem(line, topics) -> str | None:
    if clean(line, LINE_MAX) is None:
        return _("the line must be one line of at most {n} characters, with no control characters", n=LINE_MAX)
    if not isinstance(topics, list) or len(topics) > TOPICS or any(clean(x, TOPIC_MAX) is None or "," in x
                                                                    for x in topics):
        return _("at most {n} topics, each one line of at most {m} characters, with no comma", n=TOPICS, m=TOPIC_MAX)
    return None


# ---------- who may be found, and who may ask ----------

def excluded() -> set[str] | None:
    """Projects whose privacy.reflection is exclude (never findable, no card); None when the registry can't be read."""
    if not hubconf.REGISTRY_INDEX.exists():
        return None
    try:
        projs = json.loads(hubconf.REGISTRY_INDEX.read_text())["projects"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return {n for n, d in projs.items() if ((d or {}).get("privacy") or {}).get("reflection") == "exclude"}


def eligible(asker: str) -> list[tuple[str, dict]] | None:
    """The cards an asker may be shown, by project name order; None when the registry can't be read (none, no call)."""
    ex = excluded()
    if ex is None:
        return None
    known = set(hubconf.projects()) | {hubconf.hub_project()}
    out = []
    for p, c in sorted(cards().items()):
        if p == asker or p in ex or p not in known or not isinstance(c, dict) or c.get("declined"):
            continue
        if clean(c.get("line"), LINE_MAX) and isinstance(c.get("topics"), list):
            out.append((p, c))
    return out


def target():
    """(where the point runs, None) or (None, why it can't run)."""
    import completion
    import llm
    try:
        spec = llm.points()["points"][POINT]
        return llm.completion_target(POINT, spec), None
    except completion.Refused as e:
        return None, str(e)
    except Exception as e:   # a broken settings file or registry: off, with the type only
        return None, type(e).__name__


def asker_refusal(asker: str, tgt: dict) -> str | None:
    """Why this project's question can't go where the point runs (its privacy label), else None: a stats_only or
    exclude asker's goes only to a provider the settings mark local (location: local, which needs a private address:
    completion.py) or to the default runtime with no pin for the point."""
    import runtime_ports
    private = hubconf.reflection_private()
    if private is not None and asker not in private:
        return None
    pins = (hubconf.get("llm") or {}).get("points") or {}
    if (tgt.get("conf") or {}).get("location") == "local":
        return None
    if POINT not in pins and tgt.get("impl") == runtime_ports.default_name():
        return None
    return _("this project's privacy label keeps its words to the runtime its sessions use or a local model, and the "
             "who-to-ask point runs elsewhere")


# ---------- the folder in a project ----------

def folder_rel(ws) -> str:
    """A project's who/ folder, relative to its workspace: in its platform folder (policy.platform_dir, by the registry
    entry whose workspace this is: .brunna/ for a project whose git goes through the platform, else in its git dir)."""
    import policy
    ws = pathlib.Path(ws)
    return f"{policy.platform_dir(ws, policy.project_at(ws)).relative_to(ws).as_posix()}/who"


def new_id() -> str:
    return f"w{datetime.datetime.now():%m%d%H%M}-{secrets.token_hex(6)}"


def put_request(ws, data: dict) -> str:
    """The client's request, renamed into place whole; its id."""
    import nofollow
    rid = new_id()
    nofollow.replace(ws, f"{folder_rel(ws)}/{rid}.json", json.dumps({"v": 1, **data}, ensure_ascii=False).encode())
    return rid


def read_answer(ws, rid: str) -> dict | None:
    import nofollow
    if not REQ_ID.fullmatch(rid):
        return {"status": "refused", "why": "not a request id"}
    try:
        raw = nofollow.read(ws, f"{folder_rel(ws)}/{rid}.answer.json", 1 << 16, single=True)
    except OSError:
        return None
    if raw is None:
        return None
    try:
        d = json.loads(raw)
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


def write_answer(ws, rid: str, data: dict) -> None:
    import nofollow
    nofollow.replace(ws, f"{folder_rel(ws)}/{rid}.answer.json", json.dumps(data, ensure_ascii=False).encode())


# ---------- take-in (hubbus dispatch, every minute) ----------

def take_in(projects: dict) -> None:
    """Every project's who/ folder: requests taken and answered or started, dead calls answered "none", old answers
    removed. projects: {name: workspace}. What one project's folder does stops no other."""
    with _locked():
        _settle()
        for proj, ws in sorted(projects.items()):
            try:
                _take(proj, pathlib.Path(ws))
            except Exception as e:   # noqa: BLE001
                print(f"who: {proj}: {type(e).__name__}", file=sys.stderr)


def _locked():
    """The cards' writers (take-in, the nightly job) one at a time."""
    import contextlib
    import fcntl

    @contextlib.contextmanager
    def held():
        _dir(make=True)
        with open(_dir() / "lock", "w") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            yield
    return held()


def _take(proj: str, ws: pathlib.Path) -> None:
    import nofollow
    if not ws.is_dir():
        return
    rel = folder_rel(ws)
    try:
        files = nofollow.entries(ws, rel)
    except OSError:
        return
    if not files:
        return
    now = time.time()
    left = RUN
    for name in sorted(files):
        if name.startswith("."):
            continue
        path = f"{rel}/{name}"
        if name.endswith(".answer.json"):
            st = nofollow.lstat(ws, path)
            if st and now - st.st_mtime > ANSWER_KEEP_S:
                nofollow.remove(ws, path)
            continue
        rid = name.removesuffix(".json")
        if not name.endswith(".json") or not REQ_ID.fullmatch(rid) or left <= 0:
            continue
        left -= 1
        try:
            raw = nofollow.read(ws, path, REQ_CAP, single=True)
        except OSError:
            raw = None
        try:
            nofollow.remove(ws, path)
        except OSError:
            continue   # left for the next tick, never handled twice
        try:
            req = json.loads(raw) if raw else None
        except ValueError:
            req = None
        try:
            out = handle(proj, ws, rid, req if isinstance(req, dict) else {})
        except Exception:   # noqa: BLE001 — the request is gone: it gets an answer, never a wait forever
            out = {"status": "none", "owner": True}
        if out is not None:
            write_answer(ws, rid, out)


def handle(proj: str, ws, rid: str, req: dict) -> dict | None:
    """One request (a project named in it is never read: the folder decides). The answer to write now, or None when the
    call's process will write it."""
    if req.get("decline") is True or "card" in req:
        return declare(proj, req)
    q = req.get("question")
    if not isinstance(q, str) or not q.strip():
        return {"status": "refused", "why": _("the request is not a question or a card")}
    tgt, why = target()
    if not tgt:
        return {"status": "off", "why": why}
    if (refused := asker_refusal(proj, tgt)):
        return {"status": "refused", "why": refused}
    counts = _load("asked.json")
    day = datetime.date.today().isoformat()
    mine = counts.get(proj) if isinstance(counts.get(proj), dict) else {}
    n = mine.get(day, 0) if isinstance(mine.get(day), int) else 0
    if n >= DAILY:
        return {"status": "refused", "why": _("{n} questions a day, all used today", n=DAILY)}
    counts[proj] = {day: n + 1}
    _save("asked.json", counts)
    cands = eligible(proj)
    if cands is None:
        return {"status": "none", "owner": True}
    only = len([p for p in hubconf.projects() if p != proj]) == 0
    if len(cands) < 2:
        return {"status": "answer", "candidates": [_shown(p, c, None) for p, c in cands], "owner": True}
    start(proj, ws, rid, q[:QUESTION_MAX], [p for p, _c in cands], only)
    return None


def declare(proj: str, req: dict) -> dict:
    ex = excluded()
    if ex is None:
        return {"status": "refused", "why": _("the registry can't be read now; try again later")}
    if proj in ex:
        return {"status": "refused", "why": _("this project's privacy label is exclude: it is never findable, so it "
                                              "has no card")}
    allx = cards()
    if req.get("decline") is True:
        allx[proj] = {"declined": True, "ts": time.time()}
        _save("cards.json", allx)
        return {"status": "card", "declined": True}
    c = req.get("card") if isinstance(req.get("card"), dict) else {}
    line, topics = c.get("line"), c.get("topics") if c.get("topics") is not None else []
    if (why := card_problem(line, topics)):
        return {"status": "refused", "why": why}
    allx[proj] = {"line": clean(line, LINE_MAX), "topics": [clean(x, TOPIC_MAX) for x in topics], "ts": time.time()}
    _save("cards.json", allx)
    return {"status": "card", "line": allx[proj]["line"], "topics": allx[proj]["topics"]}


def _shown(project: str, card: dict, matched: list[int] | None) -> dict:
    """What the client prints for one project: its stored words, checked again, and the topics matched."""
    topics = [t for t in card.get("topics") or [] if clean(t, TOPIC_MAX)]
    picked = [topics[i] for i in matched or [] if isinstance(i, int) and 0 <= i < len(topics)]
    return {"project": project, "line": clean(card.get("line"), LINE_MAX) or "", "matched": picked,
            "since": datetime.date.fromtimestamp(card.get("ts", 0) or 0).isoformat()}


# ---------- the call ----------

def _calls() -> dict:
    return _load("calls.json")


def start(proj: str, ws, rid: str, question: str, cand_projects: list[str], only: bool) -> None:
    """The call's process, in the background: marked before it starts (a dispatch killed in between leaves a call that
    is answered "none" later, never a second one)."""
    calls = _calls()
    calls[rid] = {"project": proj, "ts": time.time()}
    _save("calls.json", calls)
    data = {"project": proj, "ws": str(ws), "id": rid, "question": question, "cands": cand_projects, "only": only}
    try:
        p = subprocess.Popen([sys.executable, str(pathlib.Path(__file__).resolve()), "--call"], stdin=subprocess.PIPE,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True, text=True)
        p.stdin.write(json.dumps(data, ensure_ascii=False))
        p.stdin.close()
    except (OSError, ValueError):
        write_answer(ws, rid, {"status": "none", "owner": True})


def _settle() -> None:
    """Calls with no answer DEAD_S after their start: "none" written for them; finished ones forgotten."""
    calls, now, keep = _calls(), time.time(), {}
    projects = None
    for rid, c in calls.items():
        if not isinstance(c, dict) or not REQ_ID.fullmatch(rid):
            continue
        if projects is None:
            projects = {p: hubconf.workspace(p) for p in hubconf.projects()} | {hubconf.hub_project(): hubconf.ROOT}
        ws = projects.get(c.get("project"))
        if ws is None:
            continue
        if read_answer(ws, rid) is not None:
            continue
        if now - float(c.get("ts") or 0) > DEAD_S:
            try:
                write_answer(ws, rid, {"status": "none", "owner": True})
            except OSError:
                pass
            continue
        keep[rid] = c
    if keep != calls:
        _save("calls.json", keep)


def label(i: int) -> str:
    return f"c{i + 1}"


def prompt(question: str, cand_cards: list[tuple[str, dict]]) -> str:
    """The point's prompt: the question and the cards as one JSON block, every < escaped, cards by label only."""
    import prompts
    data = {"question": question[:QUESTION_MAX],
            "cards": [{"card": label(i), "line": c.get("line"), "topics": c.get("topics") or []}
                      for i, (_p, c) in enumerate(cand_cards)]}
    block = json.dumps(data, ensure_ascii=False, indent=1).replace("<", "\\u003c")
    return prompts.render(POINT, data=block)


def call(data: dict) -> None:
    """The call's process: the cards as they are now (for the projects frozen at the start), ask, keep only real labels
    and topic numbers, write the answer into the asker's folder."""
    ws, rid = data.get("ws"), data.get("id")
    if not isinstance(ws, str) or not isinstance(rid, str) or not REQ_ID.fullmatch(rid):
        return
    allx = cards()
    cand_cards = [(p, allx[p]) for p in data.get("cands") or [] if isinstance(allx.get(p), dict)
                  and not allx[p].get("declined")]

    def out_of_time(_sig, _frame):
        try:
            write_answer(ws, rid, {"status": "none", "owner": True})
        finally:
            if os.getpgid(0) == os.getpid():
                os.killpg(os.getpid(), signal.SIGKILL)
            os.kill(os.getpid(), signal.SIGKILL)
    signal.signal(signal.SIGALRM, out_of_time)
    signal.alarm(CALL_TIMEOUT_S)
    import llm
    got = llm.answer(POINT, prompt(str(data.get("question") or ""), cand_cards))
    signal.alarm(0)
    write_answer(ws, rid, pick(got, cand_cards, bool(data.get("only"))))


def pick(got, cand_cards: list[tuple[str, dict]], only: bool) -> dict:
    """The model's labels → what is shown: at most SHOW real cards, each once; the owner line when nothing matched, the
    model says the question is the owner's, or the asker is the only project. Anything else the model wrote is dropped."""
    if not isinstance(got, dict):
        return {"status": "none", "owner": True}
    by_label = {label(i): pc for i, pc in enumerate(cand_cards)}
    shown, seen = [], set()
    for c in got.get("candidates") or []:
        if not isinstance(c, dict) or c.get("card") not in by_label or c["card"] in seen:
            continue
        seen.add(c["card"])
        p, card = by_label[c["card"]]
        topics = c.get("topics") if isinstance(c.get("topics"), list) else []
        shown.append(_shown(p, card, [t - 1 for t in topics if isinstance(t, int) and not isinstance(t, bool)]))
        if len(shown) == SHOW:
            break
    owner = not shown or got.get("owner_decision") is True or only
    return {"status": "answer", "candidates": shown, "owner": owner}


# ---------- the nightly job: asking projects for cards ----------

def card_letter(project: str, stale: bool) -> str:
    import i18n
    import prompts
    _ = i18n.domain(__file__)
    head = (_("Your project's card for `brunna who` is {days} days old: check it still says what {project} can be "
              "asked about, and declare it again (the same words are fine).", days=STALE_DAYS, project=project)
            if stale else
            _("Other projects' sessions sometimes have a question that crosses projects and don't know whom to ask. "
              "`brunna who` tells them which projects likely know, from one card each project writes about itself."))
    return head + " " + _(
        "Declare {project}'s card: one line of what it can be asked about (at most {line} characters) and up to {n} "
        "topics, topics not facts (\"thesis direction\", not what was decided): it is shown as written to any project "
        "that asks, so nothing private. In a session: brunna who --card \"<line>\" --topics a,b,c; in a mailbox run: "
        "the who_card tool. If {project} shouldn't be findable: brunna who --decline (or who_card with decline).",
        project=project, line=LINE_MAX, n=TOPICS) + "\n" + prompts.rules_hint("mailbox")


def cards_job(send=None) -> int:
    with _locked():
        return _cards_job(send)


def _cards_job(send=None) -> int:
    """Projects with no card and no decline (exclude never) asked every REASK_DAYS; cards older than STALE_DAYS asked to
    be checked; cards of projects gone pruned. send(project, letter_id, text) → bool (default: hubbus as the platform)."""
    import alert
    if send is None:
        def send(project, lid, text):
            return alert._hubbus("send", "--from", hubconf.hub_project(), "--to", project, "--type", "request",
                                 "--id", lid, "--text", text)
    ex = excluded()
    if ex is None:
        print("who-cards: the registry can't be read; nothing asked", file=sys.stderr)
        return 1
    known = set(hubconf.projects())
    allx = cards()
    asked = {p: t for p, t in _load("card-asks.json").items() if p in known}
    pruned = {p: c for p, c in allx.items() if p in known or p == hubconf.hub_project()}
    if pruned != allx:
        _save("cards.json", pruned)
        allx = pruned
    now = time.time()
    for p in sorted(known):
        doc = hubconf.projects().get(p) or {}
        if p in ex or doc.get("type") in ("module", "platform"):
            continue
        c = allx.get(p)
        stale = isinstance(c, dict) and not c.get("declined") and now - float(c.get("ts") or 0) > STALE_DAYS * 86400
        if isinstance(c, dict) and not stale:
            continue
        if now - float(asked.get(p) or 0) < REASK_DAYS * 86400:
            continue
        lid = f"{CARD_LETTER}{p}-{datetime.date.today():%Y%m%d}-{secrets.token_hex(4)}"   # not guessable: never taken first
        if send(p, lid, card_letter(p, stale)):
            asked[p] = now
            print(f"who-cards: asked {p}" + (" (stale)" if stale else ""))
    _save("card-asks.json", asked)
    return 0


def without_card() -> list[str]:
    """Projects that have neither a card nor a decline (the status page counts them); exclude projects aside."""
    ex = excluded() or set()
    allx = cards()
    return sorted(p for p, d in hubconf.projects().items()
                  if p not in ex and (d or {}).get("type") not in ("module", "platform") and p not in allx)


def main(argv: list[str]) -> int:
    if argv[:1] == ["--call"]:
        if os.getpgid(0) != os.getpid():
            try:
                os.setsid()
            except OSError:
                pass
        try:
            data = json.loads(sys.stdin.read())
        except ValueError:
            return 1
        call(data if isinstance(data, dict) else {})
        return 0
    if argv[:1] == ["--cards-job"]:
        return cards_job()
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
