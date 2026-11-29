"""How old a service's releases are (docs/design/service-ecosystem.md, step 8, "a new release waits three days").

A release is taken automatically only once the update job has seen its tag name the same commit for WAIT_DAYS: each
(tag, commit) pair's first sighting is kept in <state>/services/sightings.json, {identity: {tag: {commit, first}}}
(the tag's own date is the author's to write); a tag that moves starts again. The job records the installed services'
and every catalog listing's, so `add <name>` has ages too. Where there is no sighting, GitHub's release date (written
by GitHub, not the author) stands in for a GitHub repository. Also the repository's GitHub id, for the catalog's
check. Standard library only (and the platform's modules).
"""
from __future__ import annotations

import datetime
import json
import pathlib
import sys
import urllib.error
import urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import hubconf  # noqa: E402

WAIT_DAYS = 3
API = "https://api.github.com"


def _file() -> pathlib.Path:
    return hubconf.STATE / "services" / "sightings.json"


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _read() -> dict:
    try:
        d = json.loads(_file().read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def sight(url: str, rel: dict[str, str]) -> dict[str, dict]:
    """Record this look at a repository's release tags {tag: commit}; its sightings after it ({tag: {commit, first}}).
    A tag naming another commit than last seen starts again; a tag gone is forgotten."""
    import service_withdrawn
    ident = service_withdrawn.identity(url)
    allx = _read()
    had = allx.get(ident) if isinstance(allx.get(ident), dict) else {}
    now = _now().isoformat(timespec="seconds")
    mine = {}
    for tag, commit in rel.items():
        old = had.get(tag) if isinstance(had.get(tag), dict) else None
        mine[tag] = old if old and old.get("commit") == commit and isinstance(old.get("first"), str) else \
            {"commit": commit, "first": now}
    allx[ident] = mine
    f = _file()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(allx, sort_keys=True))
    tmp.replace(f)
    return mine


def seen_since(url: str, tag: str, commit: str) -> datetime.datetime | None:
    """When this tag was first seen naming this commit, or None."""
    import service_withdrawn
    s = (_read().get(service_withdrawn.identity(url)) or {}).get(tag) or {}
    if s.get("commit") != commit:
        return None
    try:
        return datetime.datetime.fromisoformat(s["first"])
    except (KeyError, TypeError, ValueError):
        return None


def old_enough(url: str, tag: str, commit: str, days: int = WAIT_DAYS) -> bool:
    first = seen_since(url, tag, commit)
    return first is not None and _now() - first >= datetime.timedelta(days=days)


def _github(url: str) -> tuple[str, str] | None:
    import service_withdrawn
    ident = service_withdrawn.identity(url)
    if not ident.startswith("github.com/"):
        return None
    parts = ident.split("/")
    return (parts[1], parts[2]) if len(parts) == 3 else None


def _api(path: str, timeout: float = 15) -> tuple[int, dict | None]:
    """(HTTP status, the JSON) of a GitHub API GET without a token; (0, None) when it can't be reached."""
    req = urllib.request.Request(API + path, headers={"Accept": "application/vnd.github+json",
                                                      "User-Agent": "brunna-service-check"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:   # noqa: S310 (a fixed https address)
            return r.status, json.loads(r.read(1 << 20) or b"null")
    except urllib.error.HTTPError as e:
        return e.code, None
    except (urllib.error.URLError, OSError, ValueError):
        return 0, None


def published(url: str, tag: str) -> datetime.datetime | None:
    """When GitHub says the release of this tag was published (GitHub writes it, not the author); None off GitHub, for
    a tag with no release, or when GitHub can't be asked."""
    gh = _github(url)
    if not gh:
        return None
    status, doc = _api(f"/repos/{gh[0]}/{gh[1]}/releases/tags/{urllib.request.quote(tag, safe='')}")
    if status != 200 or not isinstance(doc, dict) or not isinstance(doc.get("published_at"), str):
        return None
    try:
        return datetime.datetime.fromisoformat(doc["published_at"].replace("Z", "+00:00"))
    except ValueError:
        return None


def github_id(url: str) -> tuple[int | None, str | None]:
    """(the repository's GitHub id, None) or (None, why it can't be told: off GitHub, rate-limited, unreachable)."""
    gh = _github(url)
    if not gh:
        return None, "not a GitHub repository"
    status, doc = _api(f"/repos/{gh[0]}/{gh[1]}")
    if status == 200 and isinstance(doc, dict) and isinstance(doc.get("id"), int):
        return doc["id"], None
    if status == 404:
        return None, "gone"
    return None, ("rate-limited" if status in (403, 429) else f"no answer ({status or 'unreachable'})")
