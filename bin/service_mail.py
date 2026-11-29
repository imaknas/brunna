"""Installed services asking the owner (docs/design/service-ecosystem.md, step 4): a program's own Principal Handoff
records in, checked and published unchanged; the records of its items back, in a view.

A service may ask only with `granted.principal` and where the mailbox carries records (`mailbox.records`). Its boxes,
apart from every project's (never in hubbus projects(): a service is no address projects write to):
  <services_root>/<name>/state/.brunna/outbox/   it writes {"v": 1, "op": "record", "record": {...}}, one per file
  <services_root>/<name>/state/.brunna/inbox.json  the platform writes: its records, its key prefix, the version, the
                                                   principal sides that follow the Program binding, the last refusals
The sender is the service whose state folder the file was taken from, never anything in the file. A record is
published unchanged only when: valid (ph_records) at the deployment's send_version; its project the service's name;
`by` project:<service> with origin requester (agent for a claim); its key begins with the service's prefix; its type
raised, amended, withdrawn, related, note or claimed, in Acts or Decisions; a Decisions raised or amended has 2 to 6
options and a default that is one of their ids; under the caps; and a raised only while some principal side follows
the binding (binding §2). Everything else is refused, and the refusal is kept in the view (20 at most).
Called by hubbus dispatch (take, write_views). Standard library + PyYAML.
"""
from __future__ import annotations

import datetime
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import hubconf  # noqa: E402
import i18n  # noqa: E402

_ = i18n.domain(__file__)

OUTBOX = ".brunna/outbox"
VIEW = ".brunna/inbox.json"
FILE_CAP = 256 << 10
RUN_CAP = 50
OPEN_CAP = 5          # open questions, and open tasks, per service
DAY_CAP = 20          # raised records a day per service
REFUSED_KEEP = 20
TYPES = {"raised", "amended", "withdrawn", "related", "note", "claimed"}


def prefix(name: str) -> str:
    return f"svc-{name}-"


def program_sides() -> list[str]:
    """The principal sides that follow the Program binding (§2): the owner-confirmed list in the settings, plus the
    built-in owner side when it is the one in use (it writes an option's label as the answer, §9)."""
    sides = [s for s in hubconf.get("principal_handoff.program_sides", []) or [] if isinstance(s, str)]
    if hubconf.owner_side() == "builtin":
        sides.append(hubconf.party("principal_side"))
    return sorted(set(sides))


def records_on() -> bool:
    return bool((hubconf.get("mailbox") or {}).get("records", False))


def boxes() -> dict[str, pathlib.Path]:
    """{service: its state folder}, for every installed service that may ask."""
    import installed_services as svc
    if not records_on():
        return {}
    import service_withdrawn
    out = {}
    for name, e in svc.entries().items():
        # withdrawn as unsafe: its outbox isn't taken (its open items are withdrawn by the update job, step 8)
        if (e.get("granted") or {}).get("principal") is True and not service_withdrawn.blocks(e):
            out[name] = svc.folders(name)["state"]
    return out


# ---------- checking a record ----------

def problems(name: str, rec, open_counts: dict[str, int], raised_today: int) -> list[str]:
    import hubconf as hc
    import ph_records
    import ph_wire
    if not isinstance(rec, dict):
        return [_("not a record")]
    errs = []
    if rec.get("ph") != ph_wire.send_version():
        errs.append(_("ph must be {v}, the version this platform sends", v=ph_wire.send_version()))
    fam = ph_wire.family(rec.get("ext"))
    if fam not in ("acts", "decisions"):
        errs.append(_("only Acts and Decisions records"))
    if rec.get("project") != name:
        errs.append(_("project must be {name}", name=name))
    t = rec.get("type")
    if t not in TYPES:
        errs.append(_("type {type} isn't one a program sends", type=t))
    origin = rec.get("origin")
    if origin not in (("agent",) if t == "claimed" else ("requester",)):
        errs.append(_("origin must be {o}", o="agent" if t == "claimed" else "requester"))
    if rec.get("by") != hc.party("requester", name):
        errs.append(_("by must be {party}", party=hc.party("requester", name)))
    if not str(rec.get("key") or "").startswith(prefix(name)):
        errs.append(_("its key must begin with {prefix}", prefix=prefix(name)))
    if fam == "decisions" and t in ("raised", "amended"):
        terms = rec.get("terms") if isinstance(rec.get("terms"), dict) else {}
        opts = terms.get("options") if isinstance(terms.get("options"), list) else []
        ids = [o.get("id") for o in opts if isinstance(o, dict)]
        if not 2 <= len(ids) <= 6 or not all(isinstance(i, str) and i for i in ids):
            errs.append(_("a question needs 2 to 6 options, each with an id"))
        elif terms.get("default") not in ids:
            errs.append(_("a question needs a default that is one of its options' ids"))
    if errs:
        return errs
    _schema, bad = ph_records.validate(rec, ph_records.config())
    if bad:
        return [_("not a valid record: {why}", why="; ".join(bad[:3]))]
    if t == "raised":
        if not program_sides():
            return [_("no principal side here follows the Program binding yet: nothing is raised")]
        if open_counts.get(fam, 0) >= OPEN_CAP:
            return [_("{n} open already: close one first", n=OPEN_CAP)]
        if raised_today >= DAY_CAP:
            return [_("{n} raised today already", n=DAY_CAP)]
    return []


def _counts(c, hb, name: str) -> tuple[dict[str, int], int]:
    """(open items per family, raised today) from the bus."""
    import ph_wire
    today = datetime.date.today().isoformat()
    keys: dict[tuple, str] = {}
    raised_today = 0
    for r in hb.records(c, name):
        rec = r["record"]
        fam, key, t = ph_wire.family(rec.get("ext")), rec.get("key"), rec.get("type")
        if t == "raised":
            keys[(fam, key)] = "open"
            if str(r.get("ts") or "").startswith(today):
                raised_today += 1
        elif t in ("withdrawn", "settled") and (fam, key) in keys:
            keys[(fam, key)] = "closed"
        elif t == "reopened" and (fam, key) in keys:
            keys[(fam, key)] = "open"
    counts: dict[str, int] = {}
    for (fam, _k), state in keys.items():
        if state == "open":
            counts[fam] = counts.get(fam, 0) + 1
    return counts, raised_today


def _refused(name: str, file: str, why: list[str]) -> None:
    path = hubconf.STATE / "services" / f"{name}.refused.json"
    try:
        kept = json.loads(path.read_text())
    except (OSError, ValueError):
        kept = []
    kept = [*kept, {"at": datetime.datetime.now().isoformat(timespec="seconds"), "file": file[:80],
                    "why": [w[:300] for w in why[:5]]}][-REFUSED_KEEP:]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(kept, ensure_ascii=False))


def refusals(name: str) -> list:
    try:
        return json.loads((hubconf.STATE / "services" / f"{name}.refused.json").read_text())
    except (OSError, ValueError):
        return []


# ---------- in and out ----------

def take(c, hb) -> None:
    """Every service's outbox → the bus, as that service. A file is deleted once read, whatever came of it."""
    for name, state in sorted(boxes().items()):
        try:   # one service's outbox never stops another's
            _take_one(c, hb, name, state)
        except Exception:   # noqa: BLE001
            if c.in_transaction:
                c.execute("ROLLBACK")


def _regular(state: pathlib.Path, rel: str) -> bool:
    import stat
    import nofollow
    try:
        st = nofollow.lstat(state, rel)
    except OSError:
        return False
    return st is not None and stat.S_ISREG(st.st_mode)


def _drop(state: pathlib.Path, rel: str) -> None:
    import nofollow
    try:
        if nofollow.is_dir(state, rel):
            nofollow.remove_dir(state, rel)   # an empty one goes; one holding something stays, and is skipped
        else:
            nofollow.remove(state, rel)
    except OSError:
        pass


def _take_one(c, hb, name: str, state: pathlib.Path) -> None:
    import nofollow
    import ph_wire
    try:
        entries = nofollow.entries(state, OUTBOX) or []
    except OSError:
        return
    files = []
    for n in sorted(x for x in entries if not x.startswith(".")):
        rel = f"{OUTBOX}/{n}"
        if _regular(state, rel):
            files.append(n)
        else:   # a folder, a link, a FIFO: never read, removed where it can be, never counted against the run
            _drop(state, rel)
    for fname in files[:RUN_CAP]:
        rel = f"{OUTBOX}/{fname}"
        try:
            raw = nofollow.read(state, rel, cap=FILE_CAP)
        except OSError as e:
            _refused(name, fname, [_("can't be read: {e}", e=e)])
            _drop(state, rel)
            continue
        _drop(state, rel)
        if raw is None:
            continue
        try:
            entry = ph_wire.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            _refused(name, fname, [_("not JSON")])
            continue
        if not isinstance(entry, dict) or entry.get("v") != 1 or entry.get("op") != "record" or \
                set(entry) - {"v", "op", "record"}:
            _refused(name, fname, [_("only {{\"v\": 1, \"op\": \"record\", \"record\": {{…}}}} is taken from a "
                                     "service's outbox")])
            continue
        rec = entry.get("record")
        counts, today = _counts(c, hb, name)
        why = problems(name, rec, counts, today)
        if why:
            _refused(name, fname, why)
            continue
        c.execute("BEGIN IMMEDIATE")
        try:
            hb.publish_record(c, rec, name, hb.OWNER_ADDRESS)
            c.execute("COMMIT")
        except Exception:
            c.execute("ROLLBACK")
            raise


def write_views(c, hb) -> None:
    """Each service's view: its records (both ways), its prefix, the version, the program sides, its refusals."""
    import nofollow
    import ph_wire
    for name, state in sorted(boxes().items()):
        view = {"v": 1, "service": name, "key_prefix": prefix(name), "ph": ph_wire.send_version(),
                "program_sides": program_sides(),
                "records": [{"direction": r["direction"], "ts": r.get("ts"), "record": r["record"]}
                            for r in hb.records(c, name)],
                "refused": refusals(name)}
        data = json.dumps(view, ensure_ascii=False, indent=1).encode()
        try:
            if nofollow.read(state, VIEW, cap=64 << 20) == data:
                continue
        except OSError:
            pass
        try:
            nofollow.replace(state, VIEW, data, mode=0o600)
        except OSError:
            continue


def withdraw_all(name: str) -> int:
    """On removal (or the grant taken back): withdraw the service's open items (reason not_needed, ids
    w:<key>:removed); the number withdrawn."""
    hb = _hubbus()
    import ph_wire
    c = hb.db()
    raised_of: dict[tuple, dict] = {}
    open_keys: set[tuple] = set()
    for r in hb.records(c, name):
        rec = r["record"]
        k = (ph_wire.family(rec.get("ext")), rec.get("key"))
        t = rec.get("type")
        if t == "raised":
            raised_of[k] = rec
            open_keys.add(k)
        elif t in ("withdrawn", "settled"):
            open_keys.discard(k)
        elif t == "reopened" and k in raised_of:
            open_keys.add(k)
    n = 0
    for fam, key in sorted(open_keys, key=str):
        rec = {"ph": ph_wire.send_version(), "ext": ph_wire.ext(fam), "project": name, "origin": "requester",
               "by": hubconf.party("requester", name), "id": f"w:{key}:removed", "type": "withdrawn", "key": key,
               "reason": "not_needed", "ts": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
        if hb.record_errors(rec):
            continue
        c.execute("BEGIN IMMEDIATE")
        hb.publish_record(c, rec, name, hb.OWNER_ADDRESS)
        c.execute("COMMIT")
        n += 1
    return n


def _hubbus():
    import importlib.machinery
    import importlib.util
    path = pathlib.Path(__file__).resolve().parent / "hubbus"
    loader = importlib.machinery.SourceFileLoader("hubbus_service_mail", str(path))
    spec = importlib.util.spec_from_loader("hubbus_service_mail", loader)
    m = importlib.util.module_from_spec(spec)
    loader.exec_module(m)
    return m
