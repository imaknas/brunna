"""The services catalog (`catalog/services.yaml` in the platform's checkout; docs/design/service-ecosystem.md, step 6):
services anyone with brunna can add by name. Read from this checkout, never fetched. Standard library + PyYAML.

  v: 1
  services: [{name, url, what, interface}]
name: a service's name (installed_services.NAME), unique whatever its case; url: https only; interface: a whole number.
"""
from __future__ import annotations

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import hubconf  # noqa: E402
import i18n  # noqa: E402
import installed_services as svc  # noqa: E402

_ = i18n.domain(__file__)

FILE = hubconf.ROOT / "catalog" / "services.yaml"
FIELDS = {"name", "url", "what", "interface"}


def problems(doc) -> list[str]:
    if not isinstance(doc, dict) or doc.get("v") != 1 or not isinstance(doc.get("services"), list):
        return [_("the catalog must be {{v: 1, services: [...]}}")]
    errs, seen = [], set()
    for i, s in enumerate(doc["services"]):
        if not isinstance(s, dict) or set(s) != FIELDS:
            errs.append(_("services[{i}] must have exactly name, url, what, interface", i=i))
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
        if not isinstance(s["interface"], int) or isinstance(s["interface"], bool) or s["interface"] < 1:
            errs.append(_("services[{i}]: interface must be a whole number from 1", i=i))
    return errs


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
