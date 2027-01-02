"""Which services there are on this machine, and who may call each (docs/design/service-ecosystem.md, step 3).

  installed   every installed service (bin/installed_services.py): runs in its own sandbox
  project     a registered project of the owner's whose entry provides {contract: service, v: <major>} and whose
              working tree holds a valid brunna-service.yaml: runs in its workspace, with the owner's rights when the
              project is unsandboxed, in the project's own sandbox when it is (step 3b). One whose provides says
              copies: true runs from its prepared copy instead (service_copies.py), once there is one

A consumer may call a service when its entry consumes {contract: service, from: <service>, v: <major>} at the service's
current interface major and it is among the service's callers (not set: every registered project, never another
service). A sandboxed consumer (step 3b) only when its session's runtime confines its sessions and the service's
callers names it: never by the default, since every service holds some of the owner's authority. Standard library + PyYAML.
"""
from __future__ import annotations

import dataclasses
import pathlib
import re
import shlex
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import hubconf  # noqa: E402
import i18n  # noqa: E402
import installed_services as svc  # noqa: E402

_ = i18n.domain(__file__)

CONTRACT = "service"
TOOL_NAME = re.compile(r"[A-Za-z0-9_-]+\Z")
# a client takes tool names of at most 64 characters, and adds its own prefix naming the server to each (a few
# characters plus the server's name): a served name is kept to what leaves room for that
CLIENT_MAX = 64
CLIENT_PREFIX = 7   # beside the server's name


@dataclasses.dataclass
class Service:
    name: str
    kind: str                  # installed | project
    interface: int
    what: str
    mcp: list[str]             # the MCP server's words
    cwd: pathlib.Path
    callers: list[str] | None  # None: every registered project
    sandboxed: bool = True     # runs in a sandbox (installed, or a sandboxed project's)
    cli: str = ""              # its CLI's command, parsed only when the CLI is run (a bad one hides nothing else)
    blocked: str | None = None   # why it doesn't run: withdrawn as unsafe (service_withdrawn.blocks); never served
    drain: bool = False          # its MCP server takes notifications/brunna/drain (manifest v3, step 11), as this
                                 # version's own manifest says
    folder: pathlib.Path | None = None   # a project's: its live folder (cwd is a prepared copy's when copy is set)
    copy: str | None = None      # the prepared copy it runs from (service_copies)

    def cli_words(self) -> list[str]:
        return shlex.split(self.cli)


def drain_of(m) -> bool:
    """Whether a checked manifest declares drain (v3 on): read from the version's own manifest, never the entry."""
    return isinstance(m, dict) and isinstance(m.get("v"), int) and m["v"] >= 3 and m.get("drain") is True


def _installed_drain(code: pathlib.Path) -> bool:
    import service_manifest
    try:
        m, errs = service_manifest.check(code)
    except Exception:   # noqa: BLE001 (a manifest that can't be read declares nothing)
        return False
    return not errs and drain_of(m)


def declared(doc: dict) -> dict | None:
    """The provides item of a registry entry that offers a service."""
    return next((p for p in doc.get("provides") or [] if isinstance(p, dict) and p.get("contract") == CONTRACT), None)


def of_folder(name: str, doc: dict, folder: pathlib.Path, ws: pathlib.Path, copy: str | None = None) -> Service | None:
    """The project's service as the manifest in folder says it (its live folder, or the prepared copy of a commit)."""
    import service_manifest
    m, errs = service_manifest.check(folder)
    if errs or not isinstance(m, dict) or m.get("name") != name:
        return None
    try:
        words = shlex.split(m["mcp"]["run"])
    except ValueError:
        return None
    return Service(name, "project", m["interface"], m["what"], words, folder, doc.get("callers"), _sandboxed(doc),
                   m["cli"]["run"], drain=drain_of(m), folder=ws, copy=copy)


def _kind1(name: str, doc: dict) -> Service | None:
    if "__" in name:
        return None   # a name holding __ wouldn't split from its tools' names
    offer = declared(doc)
    if not offer:
        return None
    ws = hubconf.path((doc.get("paths") or {}).get("workspace"))
    if not ws or not ws.is_dir():
        return None
    import service_copies
    if (got := service_copies.current(name, doc)):
        # at the interface its own manifest says: the registry's is matched when a copy is prepared, so raising it
        # doesn't take the copy in use away before the next one is ready
        copy, folder = got
        return of_folder(name, doc, folder, ws, copy)   # never the live folder instead: its packages may be another
        # version's. One that isn't valid any more is reported by service_copies.prepare
    s = of_folder(name, doc, ws, ws)
    if s is None or str(offer.get("v")) != str(s.interface):
        return None   # what the registry says it provides must be what its manifest says it is
    return s


def _sandboxed(doc: dict) -> bool:
    """Its sessions are sandboxed (enforce.sandbox), whatever service_sandbox_exempt says of its services and jobs."""
    return (doc.get("enforce") or {}).get("sandbox") is True


def services(projects: dict | None = None) -> dict[str, Service]:
    projects = hubconf.projects() if projects is None else projects
    out: dict[str, Service] = {}
    import service_withdrawn
    try:
        ws = service_withdrawn.in_force()
    except service_withdrawn.Unreadable:
        ws = []   # what was installed was allowed: it runs (only updates and adds stop)
    for name, e in svc.entries().items():
        try:
            words = shlex.split(e["run"]["mcp"])
        except ValueError:
            continue
        code = svc.folders(name, e["commit"])["code"]
        out[name] = Service(name, "installed", e["interface"], e.get("what") or "", words, code, e.get("callers"), True,
                            e["run"]["cli"], service_withdrawn.blocks(e, ws), drain=_installed_drain(code))
    for name, doc in projects.items():
        if name in out or name == hubconf.hub_project():
            continue
        s = _kind1(name, doc)
        if s:
            out[name] = s
    return out


def consumed(consumer: str, projects: dict | None = None, runtime: str | None = None,
             confined: bool = False) -> tuple[list[Service], list[str]]:
    """(the services this project may call, why each one it consumes can't be). runtime: the session's runtime
    (runtime_ports.session_runtime), which a sandboxed consumer's must confine its sessions. confined: the call comes
    from inside the consumer's own sandbox (a CLI request, step 5), so the runtime question doesn't arise; the
    sandboxed rules (callers names it) still apply."""
    projects = hubconf.projects() if projects is None else projects
    doc = projects.get(consumer) or {}
    wanted = [c for c in doc.get("consumes") or [] if isinstance(c, dict) and c.get("contract") == CONTRACT]
    if not wanted:
        return [], []
    boxed = _sandboxed(doc)
    if boxed and not confined:
        import runtime_ports
        if runtime is None:
            return [], [_("{project} is sandboxed, and which coding agent runs this session can't be told: no services",
                          project=consumer)]
        if not runtime_ports.sessions_confined(runtime):
            return [], [_("{project} is sandboxed, and {runtime} doesn't confine its sessions: no services",
                          project=consumer, runtime=runtime)]
    have = services(projects)
    ok, why = [], []
    for c in wanted:
        s = have.get(str(c.get("from")))
        if not s:
            why.append(_("{service}: no such service here", service=c.get("from")))
        elif s.blocked:
            why.append(s.blocked)
        elif str(c.get("v")) != str(s.interface):
            why.append(_("{service}: consumed at interface {want}, but it is at {have}", service=s.name,
                         want=c.get("v"), have=s.interface))
        elif boxed and consumer not in (s.callers or []):
            why.append(_("{service}: a sandboxed project is served only when the service's callers names it "
                         "(brunna service callers, or its registry callers)", service=s.name))
        elif s.callers is not None and consumer not in s.callers:
            why.append(_("{service}: {project} is not among its callers", service=s.name, project=consumer))
        else:
            ok.append(s)
    return ok, why


def platform_env() -> dict[str, str]:
    """What a service is started with: nothing of the caller's but where the platform is."""
    import os
    import names
    env = {"PATH": os.pathsep.join([str(hubconf.path("~/.local/bin")), hubconf.LAUNCHD_PATH]),
           "HOME": os.environ.get("HOME", str(pathlib.Path.home())), "LANG": os.environ.get("LANG") or "en_US.UTF-8"}
    for var in ("ROOT", "HOME", "CONFIG", "DATA", "SECRETS", "STATE", "SERVICE_ALLOW_LOCAL"):
        for spelling in names.env_names(var):
            if os.environ.get(spelling):
                env[spelling] = os.environ[spelling]
    return env


def launch(s: Service, caller: str, words: list[str], session: str | None = None) -> tuple[list[str], pathlib.Path, dict[str, str]]:
    """(argv, cwd, env) that run these words as the service, told the caller: an installed service through
    sandboxed-run --installed, a sandboxed project's through sandboxed-run --project, an unsandboxed project's in its
    workspace. The one launch for brunna mcp, brunna service run and cap-runner's service kind. session: the calling
    session, for a CLI run (one process per call); an MCP server outlives a session's id (a /clear), so each of its calls
    carries it instead (service_tools)."""
    import sys
    bin_ = pathlib.Path(__file__).resolve().parent
    if s.kind == "installed":
        return ([sys.executable, "-I", "-B", str(bin_ / "sandboxed-run"), "--installed", s.name, "--phase", "run",
                 "--caller", caller, *(["--caller-session", session] if session else []), "--cwd", str(s.cwd), "--", *words], s.cwd, platform_env())
    env = {**platform_env(), svc.CALLER_ENV: caller, svc.FOLDER_ENV: str(s.folder or s.cwd), **({svc.CALLER_SESSION_ENV: session} if session else {})}
    if (folder := svc.caller_folder(caller)):
        env[svc.CALLER_FOLDER_ENV] = folder
    if s.sandboxed:
        return ([sys.executable, "-I", "-B", str(bin_ / "sandboxed-run"), "--project", s.name, "--cwd", str(s.cwd),
                 "--", *words], s.cwd, env)
    return list(words), s.cwd, env


def record_call(consumer: str, service: str, tool: str, seconds: float, ok: bool, ended: str | None = None) -> None:
    """One line in <state>/services/calls.jsonl (one write, O_APPEND): at, consumer, service, tool, ms, ok, and for a
    call that became a task (step 13b) how it ended, written once at its end with its whole time: ended is completed
    (ok true, a tool error included), failed, cancelled or session (its session ended first; ok false). A service's own
    task carries it even when it ended within TASK_AFTER_S and was answered inline to a client without the extension; a
    call never made a task has no ended field. Readers ignore it when absent."""
    import datetime
    import json
    import os
    rec = {"at": datetime.datetime.now().isoformat(timespec="seconds"), "consumer": consumer,
           "service": service, "tool": tool, "ms": int(seconds * 1000), "ok": ok}
    if ended:
        rec["ended"] = ended
    line = json.dumps(rec, ensure_ascii=False) + "\n"
    try:
        d = hubconf.STATE / "services"
        d.mkdir(parents=True, exist_ok=True)
        fd = os.open(d / "calls.jsonl", os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            os.write(fd, line.encode()[:4000])
        finally:
            os.close(fd)
    except OSError:
        pass


def tool_name(service: str, tool: str, server: str) -> str | None:
    """The name a service's tool is served under, or None when it can't be (its name, or the name a client makes of
    it, with its prefix and the server's name, over CLIENT_MAX)."""
    if not isinstance(tool, str) or not TOOL_NAME.match(tool):
        return None
    name = f"{service}__{tool}"
    return name if CLIENT_PREFIX + len(server) + len(name) <= CLIENT_MAX else None
