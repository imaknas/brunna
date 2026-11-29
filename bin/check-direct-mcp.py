#!/bin/sh -c exec${IFS}"${0%/*}/py"${IFS}"$0"${IFS}"$@"
"""Another project's MCP server registered directly in a coding agent's settings (the owner, 11-30): the project rules say
another project's tools come through the platform's services (`brunna rules services`), and a direct registration
skips who may call it and leaves the service unable to tell who called.

Nightly, read only: every runtime adapter's mcp_registrations (runtime_ports: the user's settings files, each tool's own
format in its adapter). A registration is a finding when a word of its command, its folder or one of its environment
values is a path inside a service's folder (a registered project that provides the service contract: its workspace and
runtime folder; an installed service's folder), and it isn't that project's own registration in its own folder. Found
in a project's folder (a local or project scope): a request letter to that project, once per registration. In the
user's own scope: a task for the owner, once. What was told is kept in <state>/direct-mcp.json, so a registration that
stays is not told again; one that goes is forgotten.

    check-direct-mcp.py [--dry-run]
"""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import hubconf  # noqa: E402
import i18n  # noqa: E402

_ = i18n.domain(__file__)
STATE = hubconf.STATE / "direct-mcp.json"


def _real(p) -> pathlib.Path | None:
    try:
        return pathlib.Path(os.path.realpath(os.path.expanduser(str(p))))
    except (OSError, ValueError):
        return None


def _inside(p: pathlib.Path, root: pathlib.Path) -> bool:
    return p == root or root in p.parents


def service_roots() -> dict[str, list[pathlib.Path]]:
    """{service: the folders its code and state live in}."""
    import installed_services
    import registry
    import service_index
    out: dict[str, list[pathlib.Path]] = {}
    projects = hubconf.projects()
    for name, s in service_index.services().items():
        roots = []
        if s.kind == "installed":
            roots.append(installed_services.root() / name)
        else:
            d = registry.dirs({**(projects.get(name) or {}), "name": name})
            roots += [x for x in (d.get("workspace"), d.get("runtime")) if x]
        out[name] = [r for r in (_real(x) for x in roots) if r]
    return out


def project_of_folder(folder: str | None) -> str | None:
    if not folder:
        return None
    f = _real(folder)
    if f is None:
        return None
    best = None
    for name in hubconf.projects():
        ws = hubconf.workspace(name)
        r = _real(ws) if ws else None
        if r and _inside(f, r) and (best is None or len(str(r)) > len(str(best[1]))):
            best = (name, r)
    return best[0] if best else None


def findings(regs: dict, roots: dict) -> list[dict]:
    """[{runtime, name, scope, folder, project (whose folder, or None), service}]"""
    out = []
    for runtime, items in regs.items():
        if not isinstance(items, list):
            continue
        for r in items:
            paths = [p for p in (_real(w) for w in [*r.get("words", []), r.get("cwd") or "", *r.get("env_values", [])]
                                 if isinstance(w, str) and ("/" in w or w.startswith("~"))) if p]
            hit = next((svc for svc, rs in roots.items() for p in paths for root in rs if _inside(p, root)), None)
            if not hit:
                continue
            owner = project_of_folder(r.get("folder"))
            if owner == hit:   # the service's own project, in its own folder: its own development
                continue
            out.append({"runtime": runtime, "name": r.get("name"), "scope": r.get("scope"), "folder": r.get("folder"),
                        "project": owner, "service": hit})
    return out


def key(f: dict) -> str:
    return hashlib.sha256(json.dumps([f["runtime"], f["name"], f["scope"], f["folder"], f["service"]]).encode()
                          ).hexdigest()[:16]


def tell(f: dict) -> bool:
    import alert
    cli = "brunna"
    if f["project"]:
        text = _("{project} has another project's MCP server registered directly in {runtime}'s settings: \"{name}\" "
                 "runs the service {service}'s code. The project rules say another project's tools come through the "
                 "platform's services ({cli} rules services): declare consumes {{contract: service, from: {service}}} in "
                 "your registry entry (and ask brunna to have {service}'s callers name you), check its tools appear in "
                 "{cli} mcp as {service}__<tool>, then remove the direct registration \"{name}\".",
                 project=f["project"], runtime=f["runtime"], name=f["name"], service=f["service"], cli=cli)
        return alert._hubbus("send", "--from", hubconf.hub_project(), "--to", f["project"], "--type", "request",
                             "--id", f"direct-mcp-{key(f)}", "--text", text)
    text = _("{runtime}'s settings for your user register the service {service}'s MCP server directly (\"{name}\"): "
             "every session of yours gets it, outside the platform's callers and without telling the service who "
             "called. Projects that need it should consume the service instead; then remove \"{name}\" from your "
             "settings (the platform never changes them).", runtime=f["runtime"], name=f["name"], service=f["service"])
    return alert._hubbus("send", "--from", hubconf.hub_project(), "--to", "owner", "--type", "task",
                         "--id", f"direct-mcp-{key(f)}", "--text", text)


def main(argv: list[str]) -> int:
    import runtime_ports
    dry = "--dry-run" in argv
    folders = [str(w) for w in (hubconf.workspace(n) for n in hubconf.projects()) if w]
    regs = runtime_ports.mcp_registrations(folders)
    for runtime, got in regs.items():
        if isinstance(got, str):
            print(f"⚠️ {runtime}: {got}")
    found = findings(regs, service_roots())
    try:
        told = json.loads(STATE.read_text())
    except (OSError, ValueError):
        told = {}
    now = {key(f): f for f in found}
    for k, f in sorted(now.items()):
        where = f["project"] or "your user"
        print(f"{f['runtime']}: {f['name']} ({f['scope']}, {where}) runs {f['service']}")
        if dry or k in told:
            continue
        if tell(f):
            told[k] = f
    if dry:
        return 0
    told = {k: v for k, v in told.items() if k in now}   # gone: forgotten, told again if it comes back
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(told, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
