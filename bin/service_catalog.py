"""The services catalog (`catalog/services.yaml` in the platform's checkout; docs/design/service-ecosystem.md, step 6):
services anyone with brunna can add by name. Read from this checkout, never fetched. Standard library + PyYAML.

  v: 1
  services: [{name, url, what, github_id}]
name: a service's name (installed_services.NAME), unique whatever its case; url: https only; github_id: the repository's
numeric id on GitHub (a repository registered later under the old name has another), or null off GitHub. No version
and no interface: a listed service follows its own release tags (step 8). Withdrawn services are another file and
contract (bin/service_withdrawn.py); a name or repository withdrawn is never listed again.
"""
from __future__ import annotations

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import hubconf  # noqa: E402
import i18n  # noqa: E402
import installed_services as svc  # noqa: E402
import service_withdrawn  # noqa: E402

_ = i18n.domain(__file__)

FILE = hubconf.ROOT / "catalog" / "services.yaml"
FIELDS = {"name", "url", "what", "github_id"}


def problems(doc) -> list[str]:
    if not isinstance(doc, dict) or doc.get("v") != 1 or not isinstance(doc.get("services"), list):
        return [_("the catalog must be {{v: 1, services: [...]}}")]
    errs, seen = [], set()
    for i, s in enumerate(doc["services"]):
        if not isinstance(s, dict) or set(s) != FIELDS:
            errs.append(_("services[{i}] must have exactly name, url, what, github_id", i=i))
            continue
        if not isinstance(s["name"], str) or not svc.NAME.match(s["name"]):
            errs.append(_("services[{i}]: name isn't a service's name", i=i))
        elif svc.fold(s["name"]) in seen:
            errs.append(_("services[{i}]: {name} is listed twice", i=i, name=s["name"]))
        else:
            seen.add(svc.fold(s["name"]))
        if not (isinstance(s["url"], str) and s["url"].startswith("https://") and " " not in s["url"]):
            errs.append(_("services[{i}]: url must be https://", i=i))
        if not (isinstance(s["what"], str) and s["what"].strip()):
            errs.append(_("services[{i}]: what is needed", i=i))
        gid = s["github_id"]
        if gid is not None and (not isinstance(gid, int) or isinstance(gid, bool) or gid < 1):
            errs.append(_("services[{i}]: github_id must be a whole number, or null off GitHub", i=i))
        elif gid is None and isinstance(s["url"], str) and service_withdrawn.identity(s["url"]).startswith("github.com/"):
            errs.append(_("services[{i}]: a GitHub repository needs its github_id", i=i))
    return errs


def withdrawn_clashes(doc, ws: list[dict]) -> list[str]:
    """Listings whose name or repository is withdrawn (never listed again)."""
    names = {svc.fold(w["name"]) for w in ws}
    idents = {w["identity"] for w in ws}
    return [_("{name} is withdrawn: its name and repository aren't listed again", name=s.get("name"))
            for s in (doc.get("services") or []) if isinstance(s, dict) and
            (svc.fold(str(s.get("name"))) in names or service_withdrawn.identity(str(s.get("url"))) in idents)]


def valid() -> bool:
    """Whether the listings file reads and validates (an unreadable one updates nothing)."""
    import yaml
    try:
        doc = yaml.safe_load(FILE.read_text())
        return not problems(doc) and not withdrawn_clashes(doc, service_withdrawn.in_force())
    except (OSError, yaml.YAMLError, service_withdrawn.Unreadable):
        return False


def load() -> list[dict]:
    """The catalog's services, or none when it can't be read or isn't valid."""
    import yaml
    try:
        doc = yaml.safe_load(FILE.read_text())
    except (OSError, yaml.YAMLError):
        return []
    return [] if problems(doc) else list(doc["services"])


def lookup(name: str) -> dict | None:
    return next((s for s in load() if svc.fold(s["name"]) == svc.fold(name)), None)
