"""Withdrawn services (docs/design/service-ecosystem.md, step 8; contract contracts/service-withdrawn.v1): services
taken off the catalog, and whether an installed one may still run.

  catalog/withdrawn.yaml     in the platform's checkout: {v: 1, withdrawn: [{name, url, reason, why, since, commits?}]}
  <state>/services/withdrawn.json   the last good copy of that file at the newest release of the platform's own remote
                                    (fetch(), run by the daily update job): {v, tag, at, withdrawn}
The withdrawals in force are both, the stronger reason winning for one repository: the fetched copy can add, and drop
what an earlier fetch added, never one the checkout carries. Read tolerantly, since installs of older releases read
newer files: unknown keys ignored, an entry that can't be made out skipped (and said), an unknown reason is `unsafe`,
at most MAX bytes. A repository is compared by its identity (identity()), never by a service's name; an entry's
`commits` match an installed copy at one of them whatever URL it came from.

  unmaintained   keeps running as it is; no longer follows tags
  unsafe         doesn't run (sandboxed-run refuses it, brunna mcp stops serving it, setup and updates don't run),
                 unless the owner kept that commit (`brunna service keep`: the entry's `keep`)
Standard library + PyYAML.
"""
from __future__ import annotations

import datetime
import json
import pathlib
import re
import sys
import urllib.parse

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import hubconf  # noqa: E402
import i18n  # noqa: E402

_ = i18n.domain(__file__)

FILE = hubconf.ROOT / "catalog" / "withdrawn.yaml"
MAX = 1 << 20
REASONS = ("unmaintained", "unsafe")   # weakest first
COMMIT = re.compile(r"[0-9a-f]{40}\Z")
SCP = re.compile(r"(?:[^@/:]+@)?([^/:]+):(.+)\Z")


def fetched_file() -> pathlib.Path:
    return hubconf.STATE / "services" / "withdrawn.json"


# ---------- a repository's identity ----------

def identity(url: str) -> str:
    """host/owner/repo of a repository address, whatever its transport: https://, ssh://, git@host:, userinfo, the
    default port, a trailing / or .git and www. dropped, the host lower-cased, on github.com the whole path case-folded.
    A local path (tests) is itself, resolved."""
    if not isinstance(url, str):
        return ""
    u = url.strip()
    if u.startswith("/") or u.startswith("file://"):
        return str(pathlib.Path(u.removeprefix("file://")).expanduser().resolve(strict=False)).rstrip("/")
    if "://" in u:
        p = urllib.parse.urlsplit(u)
        host, path = (p.hostname or ""), p.path
    else:
        m = SCP.match(u)
        if not m:
            return u.lower()
        host, path = m.group(1), m.group(2)
    host = host.lower().rstrip(".").removeprefix("www.")
    if host == "ssh.github.com":   # GitHub's ssh over port 443
        host = "github.com"
    path = urllib.parse.unquote(path).strip("/")
    if host == "github.com":
        path = path.casefold()   # before .git comes off: B.GIT is b.git
    path = path.removesuffix(".git").rstrip("/")
    return f"{host}/{path}"


# ---------- reading ----------

def parse(text: str) -> tuple[list[dict], list[str]]:
    """(the withdrawals it could make out, what it skipped and why). Tolerant: see the header. Raises ValueError when
    the whole file can't be read (not YAML, an alias, over MAX, v not 1)."""
    import yaml
    if len(text.encode()) > MAX:
        raise ValueError(_("over {n} bytes", n=MAX))

    class NoAliases(yaml.SafeLoader):
        def compose_node(self, parent, index):
            if self.check_event(yaml.AliasEvent):
                raise yaml.YAMLError("aliases aren't read here")
            return super().compose_node(parent, index)
    try:
        doc = yaml.load(text, Loader=NoAliases)   # noqa: S506 (a SafeLoader)
    except yaml.YAMLError as e:
        raise ValueError(str(e)[:200]) from None
    if not isinstance(doc, dict) or doc.get("v") != 1 or isinstance(doc.get("v"), bool):
        raise ValueError(_("v must be 1"))
    out, skipped = [], []
    for i, w in enumerate(doc.get("withdrawn") or []):
        if not (isinstance(w, dict) and isinstance(w.get("name"), str) and isinstance(w.get("url"), str) and w["url"]):
            skipped.append(_("withdrawn[{i}] has no name and url", i=i))
            continue
        reason = w.get("reason") if w.get("reason") in REASONS else "unsafe"   # unknown: the stronger
        commits = [c for c in (w.get("commits") or []) if isinstance(c, str) and COMMIT.match(c)] \
            if isinstance(w.get("commits"), list) else []
        out.append({"name": w["name"], "url": w["url"], "identity": identity(w["url"]), "reason": reason,
                    "why": str(w.get("why") or "")[:500], "since": str(w.get("since") or ""), "commits": commits})
    return out, skipped


def problems(doc) -> list[str]:
    """Strict check of the checkout's own file (the catalog's check, never at run time)."""
    errs = []
    if not isinstance(doc, dict) or doc.get("v") != 1 or not isinstance(doc.get("withdrawn", []), list):
        return [_("withdrawn.yaml must be {{v: 1, withdrawn: [...]}}")]
    for i, w in enumerate(doc.get("withdrawn") or []):
        if not isinstance(w, dict) or not {"name", "url", "reason", "why", "since"} <= set(w) or \
                set(w) - {"name", "url", "reason", "why", "since", "commits"}:
            errs.append(_("withdrawn[{i}] must have name, url, reason, why, since (and commits)", i=i))
            continue
        if w["reason"] not in REASONS:
            errs.append(_("withdrawn[{i}]: reason must be unmaintained or unsafe", i=i))
        if not (isinstance(w["url"], str) and w["url"].startswith("https://")):
            errs.append(_("withdrawn[{i}]: url must be https://", i=i))
        if "commits" in w and not (isinstance(w["commits"], list) and all(
                isinstance(c, str) and COMMIT.match(c) for c in w["commits"])):
            errs.append(_("withdrawn[{i}]: commits must be 40 hex characters each", i=i))
    return errs


class Unreadable(Exception):
    """The withdrawals can't be told: nothing is updated or added (doctor says so)."""


def local() -> list[dict]:
    try:
        return parse(FILE.read_text())[0]
    except FileNotFoundError:
        return []
    except (OSError, ValueError, UnicodeDecodeError) as e:
        raise Unreadable(_("{file} can't be read: {why}", file="catalog/withdrawn.yaml", why=e)) from None


def fetched() -> list[dict]:
    """The last good copy fetched from the remote's newest release ([] when none was ever fetched)."""
    try:
        doc = json.loads(fetched_file().read_text())
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as e:
        raise Unreadable(_("the fetched withdrawals can't be read: {why}", why=e)) from None
    ws = doc.get("withdrawn") if isinstance(doc, dict) else None
    if not isinstance(ws, list):
        raise Unreadable(_("the fetched withdrawals can't be read: {why}", why="no list"))
    out = []
    for w in ws:   # as parse() made them, but a copy edited by hand is read as carefully
        if not (isinstance(w, dict) and isinstance(w.get("identity"), str) and isinstance(w.get("name"), str)):
            continue
        out.append({"name": w["name"], "url": str(w.get("url") or ""), "identity": w["identity"],
                    "reason": w.get("reason") if w.get("reason") in REASONS else "unsafe",
                    "why": str(w.get("why") or ""), "since": str(w.get("since") or ""),
                    "commits": [c for c in (w.get("commits") if isinstance(w.get("commits"), list) else [])
                                if isinstance(c, str) and COMMIT.match(c)]})
    return out


def in_force() -> list[dict]:
    """The checkout's withdrawals and the fetched ones, one per repository (the stronger reason winning, the commits
    of both). Raises Unreadable."""
    by: dict[str, dict] = {}
    for w in [*local(), *fetched()]:
        had = by.get(w["identity"])
        if had is None:
            by[w["identity"]] = dict(w, commits=list(w.get("commits") or []))
            continue
        if REASONS.index(w["reason"]) > REASONS.index(had["reason"]):
            had.update(reason=w["reason"], why=w["why"], since=w["since"])
        had["commits"] = sorted({*had["commits"], *(w.get("commits") or [])})
    return list(by.values())


def of(entry: dict, ws: list[dict] | None = None) -> dict | None:
    """The withdrawal that names this installed service (its repository, or its commit), or None. Raises
    Unreadable."""
    ws = in_force() if ws is None else ws
    ident, commit = identity(entry.get("url") or ""), entry.get("commit")
    best = None
    for w in ws:
        if w["identity"] == ident or commit in (w.get("commits") or []):
            if best is None or REASONS.index(w["reason"]) > REASONS.index(best["reason"]):
                best = w
    return best


def blocks(entry: dict, ws: list[dict] | None = None) -> str | None:
    """Why this installed service may not run, or None: withdrawn as unsafe and not kept at this commit. When the
    withdrawals can't be read it still runs (the copy installed was allowed; only updates and adds stop)."""
    try:
        w = of(entry, ws)
    except Unreadable:
        return None
    if w is None or w["reason"] != "unsafe" or entry.get("keep") == entry.get("commit"):
        return None
    return _("{name} was withdrawn as unsafe ({why}): it doesn't run; brunna service remove {name}, or brunna "
             "service keep {name} to run this commit anyway", name=entry.get("name"), why=w["why"] or w["since"])


def refused_url(url: str, commit: str | None = None) -> str | None:
    """Why add (or an update to `commit`) is refused: the repository, or that commit, withdrawn as unsafe. Raises
    Unreadable."""
    ident = identity(url)
    for w in in_force():
        if w["reason"] == "unsafe" and (w["identity"] == ident or (commit is not None and commit in (w.get("commits") or []))):
            return _("it was withdrawn as unsafe ({why})", why=w["why"] or w["since"])
    return None


# ---------- fetching the remote's newest release ----------

def fetch_record() -> pathlib.Path:
    return hubconf.STATE / "services" / "withdrawn-fetch.json"


def fetch() -> str | None:
    """fetch_once(), its outcome kept ({at, error}) for doctor."""
    why = fetch_once()
    try:
        f = fetch_record()
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"at": datetime.datetime.now().isoformat(timespec="seconds"), "error": why}))
    except OSError:
        pass
    return why


def fetch_once() -> str | None:
    """Read catalog/withdrawn.yaml at the newest release of the platform's own remote (the one brunna upgrade
    follows), shallow, in a throwaway repository, and keep it as the last good copy. None: done (or nothing to do here,
    a development checkout); else why not, and the last good copy stays."""
    import shutil
    import tempfile
    import names
    import upgrade
    override = names.env("SERVICE_WITHDRAWN_REMOTE")   # tests: another repository to read, or - for none
    if override == "-":
        return None
    if override:
        remote = override
    else:
        if not upgrade.checks_on():
            return _("updates.check is off: withdrawals arrive only with upgrades")
        if not upgrade.is_checkout() or upgrade.local_mode()[0] == "dev":
            return None   # a development checkout reads its own file only
        remote = upgrade.remote_name()
        if not remote:
            return _("the checkout has no remote")
    tag, error = upgrade.ls_remote_newest(remote)
    if error or not tag:
        return _("the remote's releases can't be listed: {why}", why=upgrade.reason(error) if error else "none")
    tmp = None
    try:
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="withdrawn-", dir=hubconf.private_tmp()))
        repo = tmp / "repo.git"
        env = upgrade.quiet_env()
        if upgrade.git("init", "--quiet", "--bare", "--template=", str(repo), env=env).returncode != 0 or \
                upgrade.git("config", "--file", str(repo / "config"), "include.path",
                            str(hubconf.ROOT / ".git" / "config")).returncode != 0:
            return _("a throwaway repository can't be made")
        ref = f"refs/tags/{tag}"
        error, _o = upgrade.bounded_git(upgrade.FETCH_TIMEOUT, "--git-dir", str(repo), "-c", "core.hooksPath=/dev/null",
                                        "-c", "gc.auto=0", "-c", "maintenance.auto=false", "-c", "fetch.unpackLimit=1",
                                        "fetch", "--quiet", "--depth=1", "--no-tags", "--no-filter",
                                        "--no-recurse-submodules", "--refmap=", remote, f"+{ref}:{ref}")
        if error:
            return _("{tag} can't be fetched: {why}", tag=tag, why=upgrade.reason(error))
        spec = f"{ref}:catalog/withdrawn.yaml"
        size = upgrade.git("--git-dir", str(repo), "cat-file", "-s", spec, env=env)
        if size.returncode != 0:
            text = "v: 1\nwithdrawn: []\n"   # a release from before withdrawals: none
        elif not size.stdout.strip().isdigit() or int(size.stdout) > MAX:
            return _("{tag}'s withdrawals are over {n} bytes", tag=tag, n=MAX)
        else:
            blob = upgrade.git("--git-dir", str(repo), "cat-file", "blob", spec, env=env)
            if blob.returncode != 0:
                return _("{tag}'s withdrawals can't be read", tag=tag)
            text = blob.stdout
        try:
            ws, _skipped = parse(text)
        except ValueError as e:
            return _("{tag}'s withdrawals can't be read ({why}): brunna may need an upgrade to read them", tag=tag,
                     why=e)
        out = fetched_file()
        out.parent.mkdir(parents=True, exist_ok=True)
        part = out.with_suffix(".tmp")
        part.write_text(json.dumps({"v": 1, "tag": tag, "at": datetime.datetime.now().isoformat(timespec="seconds"),
                                    "withdrawn": ws}, ensure_ascii=False))
        part.replace(out)
        return None
    except OSError as e:
        return str(e)
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)


def doctor_lines() -> list[tuple[str, str, str]]:
    """(ok|info|warn|bad, what, how to fix) for brunna doctor: installed services withdrawn (and kept), and whether
    the withdrawals can be read and are fetched. Nothing when no service is installed."""
    import installed_services as svc
    import upgrade
    es = svc.entries()
    if not es:
        return []
    out = []
    try:
        ws = in_force()
    except Unreadable as e:
        return [("bad", _("services: {why}", why=e), _("nothing is updated or added until it reads"))]
    if not upgrade.checks_on():
        out.append(("info", _("services: withdrawals arrive only with upgrades (updates.check is off)"), ""))
    elif upgrade.is_checkout() and upgrade.local_mode()[0] != "dev":
        try:
            at = datetime.datetime.fromisoformat(json.loads(fetched_file().read_text())["at"])
            stale = datetime.datetime.now() - at > datetime.timedelta(days=3)
        except (OSError, ValueError, KeyError, TypeError):
            at, stale = None, True
        try:
            last = json.loads(fetch_record().read_text()).get("error")
        except (OSError, ValueError, AttributeError):
            last = None
        if stale and last:
            out.append(("warn", _("services: the withdrawals weren't fetched in three days: {why}", why=last),
                        _("brunna upgrade") if "upgrade" in str(last) else _("brunna run brunna/service-updates")))
        elif stale:
            out.append(("warn", _("services: the withdrawals weren't fetched in three days (last: {when})",
                                  when=at.isoformat(timespec="minutes") if at else _("never")),
                        _("brunna run brunna/service-updates")))
    for name, e in sorted(es.items()):
        w = of(e, ws)
        if not w:
            continue
        if w["reason"] == "unmaintained":
            out.append(("info", _("services: {name} was withdrawn as unmaintained ({why}): it runs, not updated",
                                  name=name, why=w["why"] or w["since"]), _("brunna service remove {name}", name=name)))
        elif e.get("keep") == e.get("commit"):
            out.append(("warn", _("services: {name} was withdrawn as unsafe ({why}); you keep running it",
                                  name=name, why=w["why"] or w["since"]), _("brunna service remove {name}", name=name)))
        else:
            out.append(("bad", _("services: {name} was withdrawn as unsafe ({why}): it no longer runs", name=name,
                                 why=w["why"] or w["since"]), _("brunna service remove {name}", name=name)))
    return out
