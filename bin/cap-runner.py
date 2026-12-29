#!/bin/sh -c exec${IFS}"${0%/*}/py"${IFS}"$0"${IFS}"$@"
"""Platform-run commands: a project puts a request in its own folder; this service (not inside any sandbox) checks it
and only then runs it under the platform's own rules, through this machine's adapter (isolation.py: a Seatbelt profile
on macOS, a Landlock plan on Linux; docs/design/capabilities.md, "12-04: the runner on Linux").

Design: docs/design/capabilities.md. Service `local.brunna.cap-runner` (in brunna's registry services,
KeepAlive; render-services alerts when it isn't running). The client is bin/hub-run.

Why run it for them: a second sandbox can't be nested inside the runtime's sandbox, and the runtime's own sandbox
blocks the GPU (Metal).
Why requests go in the project folder: the sandbox only lets each project write its own folder, so **the folder a
request is found in is the project it belongs to**: there's no "which project I am" in the request to forge; the
folder used to run it comes from the registry.

<workspace>/.hub-run/
  requests/<id>.json   put there by the client (written as .<id>.tmp, then renamed):
                       {"v": 1, "id", "cap", "argv": [...], "cwd", "timeout_s"}
  jobs/<id>/           created here: request.json (moved over from requests/), state.json, stdout, stderr
state.json: {state: queued|running|done|rejected|lost, reason?, exit?, timed_out?, stopped?, at}
  queued: ahead, own, others, held say what it waits for (Runner.waits); stopped: its project stopped it
  exit follows the shell convention: killed by a signal = 128 + signal; timed out = 124 (timed_out: true)

Serves projects whose registry entry has enforce.sandbox: true and declares enforce.capabilities (idea sandboxes
get gpu by default, and keep it after being upgraded into a real project), and, for model calls, projects that declare
models: (sandboxed or not; their workspace and runtime folders are both scanned, so a service or job can call too).
A model call ({"v": 1, "id", "kind": "complete", "point", "prompt", "schema"?}, from `brunna complete`): the point
must be in models:; it runs `llm.py project <project> <point>` outside any sandbox (the platform's credentials), which
checks the provider (metered only with the owner's metered_models) before sending. stdout = llm.py's JSON.
An agent call ({"v": 1, "id", "kind": "agent", "name", "prompt", "schema"?}, from `brunna agent`; projects that declare
agents:, docs/design/project-agent-calls.md A): the name must be in agents:; it runs `llm.py agent <project> <name>
--cwd <the folder the request was found in>`, which takes the rules, tier and timeout from the registry. Its own pool
(cap_runner.agent_concurrency, default 1; the rest share cap_runner.concurrency, default 2), one job per project per pool,
the project served least recently first; one agent call per project at a time (another is refused); daily minutes in
.state/cap-runner/agent-minutes.json (cap_runner.agent_minutes_per_project, default 90, lowered by the registry's
agents_per_day; cap_runner.agent_minutes_per_day, default 480, across projects): a call reserves its declared timeout
when taken, replaced by the minutes it ran when it ends, however it ends; one that wouldn't fit is refused with the
numbers. The deadline is the declared timeout plus a minute; a call queued longer than its timeout is refused.
A stop ({"v": 1, "id", "kind": "stop", "job": <id>}, from `brunna agent --stop`): only a job of the project whose folder
it is found in, queued or running (docs/design/delegated-branches.md, W1).
A branch call (the same request, for an agents: entry with output: branch, with "base": the commit it starts from;
docs/design/delegated-branches.md D6): its whole chain is one job, bin/delegate_chain.py, kept in
.state/cap-runner/<project>/<id>.branch. Its own pool (cap_runner.branch_concurrency, default 2; agents.branch_per_project,
default 2 per project) and minutes of its own, .state/cap-runner/branch-minutes.json (cap_runner.branch_minutes_per_day,
default 480; agents.branch_minutes_per_project, default 240): a call reserves its agent runs' timeouts (the first and
each fix round's) and is settled with what they took; its tests and review aren't counted. The whole chain has
cap_runner.branch_max_s (default 4 hours). A restart doesn't lose one: queued or cut, it goes on from its first
unfinished step. While this service waits to restart (new code, or a unit change render-services holds back), no new
chain starts. A finished call's branch and record go after 14 days (delegate_chain.prune).
Checks (failing one → rejected + reason):
  .hub-run/, requests/ and jobs/ must not be symlinks (everything goes through O_NOFOLLOW directory fds, so results
  can't be redirected into another project); the request is a regular file, ≤ 64 KB, within 10 minutes; id is a
  plain file name; cap is one this project declares; argv is a list of strings;
  cwd, resolved to its real path, is inside the project folder; timeout_s ≤ {settings} cap_runner.max_timeout_s.
A question for the owner ({"v": 1, "id", "kind": "question-check", "fields": {text, context, options, default, see,
replaces}, "session"?}, from a sandboxed project's `brunna send`; docs/design/owner-questions.md, Where it runs): any
sandboxed project, whatever it declares. Answered here on a thread of its own, one at a time per project, taking no job
slot: the prompt is built here from the fields and the project's open questions on the bus (bin/question_check.py),
never from the project's folder, and stdout is the platform's verdict as JSON. The day's checks are counted here.
The rules are computed fresh every time (isolation.cap_render: seatbelt.profile, landlock.cap_plan, from the
capability's neutral definition capabilities/<name>.yaml) and put in .state/cap-runner/<project>/<id>.sb or
<id>.plan.json: a place the session can't write. A capability the adapter can't give (gpu, pdf on Linux), a policy
needing a guarantee it lacks (the git fence on Linux), or a machine that can't sandbox: rejected with the reason when
asked for, never run unsandboxed.
argv is exec'd directly (`sandbox-exec -f <profile> <argv>`, `bin/landlock-exec <plan> -- <argv>`), no shell string in
between; the environment gets only PATH, HOME, TMPDIR, LANG (TMPDIR: a capability job's is one its adapter lets it write;
the platform's own runs get .state/cap-runner/<project>/<id>.tmp, which no sandbox reaches, removed when they end).
On a timeout the whole process group is killed; at most cap_runner.concurrency at a time, 1 per project (the rest
queue).
Each job logs one line in .state/cap-runner/log.jsonl; jobs/ and profiles finished more than 7 days ago are cleaned up.
Jobs still marked running when the service restarts: their process group is killed, and they're marked lost (outcome
unknown).
When the checkout's commit has moved on (code_watch; docs/design/service-code.md D3) and no job is running or queued:
it exits by itself, so launchd or systemd starts it on the new code. The platform modules it imports lazily are imported
at start (PRELOAD), so while it drains it is one version.

Usage: cap-runner.py            long-running (launchd)
       cap-runner.py --once     scan once, run the queued jobs, then exit (tests/debugging)
"""
from __future__ import annotations

import contextlib
import datetime
import json
import os
import pathlib
import re
import shutil
import signal
import stat
import subprocess
import sys
import threading
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import code_watch  # noqa: E402
import hubconf  # noqa: E402
import i18n  # noqa: E402
import names  # noqa: E402

_ = i18n.domain(__file__)

DIR = hubconf.STATE / "cap-runner"
LOG = DIR / "log.jsonl"
ACTIVE = DIR / "active.json"   # {pid, jobs}: running + queued, while this runs (render-services waits on it)
MINUTES = DIR / "agent-minutes.json"   # agent calls' minutes today: platform state, never the project's folder
BRANCH_MINUTES = DIR / "branch-minutes.json"   # branch calls' own
RESTART_WAITS = hubconf.STATE / "render-services-waiting.json"   # render-services' record of units it holds back until idle
RESTART_WAIT_MARGIN_S = 3 * 3600   # past the longest agent call, more than render-services waits: a record nobody keeps
SHOW_EVERY_S = 30          # between looks for a branch call whose session is to be shown
BRANCH_STOP_S = 60   # past a chain's limit, for it to stop its runs and print what it had finished
AGENT_GRACE_S = 60   # past the declared timeout, the runner's deadline (llm.py stops the run at the timeout itself)
STOPPABLE = (None, "agent", "branch")   # request kinds a project may stop (None: a cap-run); the rest are over in minutes
ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
MAX_REQ = 512 * 1024      # a model call's prompt can be long; a cap request is still argv only
STALE_S = 600
# platform modules this file imports inside functions: imported at start (code_watch.preload; docs/design/service-code.md
# D4)
PRELOAD = ("pdf_renderer", "policy", "proc_tree", "project_git", "question_check", "quiet", "registry", "seatbelt", "service_index",
           "installed_services", "service_manifest", "isolation", "landlock", "delegate_chain", "delegate_fix",
           "delegate_show", "llm")
KEEP_S = 7 * 86400
DIRFLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
TERMINAL = ("done", "rejected", "lost")


def conf(key: str, default: int) -> int:
    return int(hubconf.get(f"cap_runner.{key}", default))


def now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def log(**rec) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    with LOG.open("a") as f:
        f.write(json.dumps({"at": now(), **rec}, ensure_ascii=False) + "\n")


def eligible() -> dict[str, dict]:
    """project → {dirs: folders whose .hub-run/ is served (workspace, runtime), caps, models}. caps only for sandboxed
    projects that declare enforce.capabilities; models (registry models:) for any project, so a call made from its
    service's or job's runtime folder is served too."""
    import registry
    out = {}
    import policy
    for name, doc in hubconf.projects().items():
        enf = doc.get("enforce") or {}
        caps = list(enf.get("capabilities") or []) if enf.get("sandbox") is True else []
        caps += [c for c in policy.implied_capabilities({**doc, "name": name}) if c not in caps]
        models = doc.get("models") or {}
        agents = {k: v for k, v in (doc.get("agents") or {}).items() if isinstance(v, dict)}
        if not caps and not models and not agents and enf.get("sandbox") is not True:   # a sandbox's questions are checked here
            continue
        consumes = any(isinstance(c, dict) and c.get("contract") == "service" for c in doc.get("consumes") or [])
        d = registry.dirs(doc)
        dirs = []
        for p in (d.get("workspace"), d.get("runtime") if models or agents or consumes else None):
            if p and p.is_dir() and p.resolve() not in dirs:
                dirs.append(p.resolve())
        if dirs:
            out[name] = {"dirs": dirs, "caps": caps, "models": models, "agents": agents,
                         "agents_per_day": doc.get("agents_per_day")}
    return out


def each_job():
    """(project, job id, the jobs folder's fd, the job folder's fd), walked as one chain of directory fds from the
    workspace down (.hub-run, jobs, the job), each opened without following a link: a folder the project swaps for a link
    after a look is never followed, since nothing is resolved by path again. Both fds are the caller's only until it asks
    for the next job (they are closed then)."""
    for project, e in eligible().items():
        for ws in e["dirs"]:
            try:
                ws_fd = os.open(ws, DIRFLAGS)
            except OSError:
                continue
            try:
                yield from _jobs_under(project, ws_fd)
            finally:
                os.close(ws_fd)


def _jobs_under(project: str, ws_fd: int):
    try:
        hr_fd = subdir(ws_fd, ".hub-run")
    except OSError:
        return
    try:
        try:
            jobs_fd = subdir(hr_fd, "jobs")
        except OSError:
            return
        try:
            for name in sorted(os.listdir(jobs_fd)):
                try:
                    job_fd = subdir(jobs_fd, name)
                except OSError:   # a link, a file, gone: not a job folder
                    continue
                try:
                    yield project, name, jobs_fd, job_fd
                finally:
                    os.close(job_fd)
        finally:
            os.close(jobs_fd)
    finally:
        os.close(hr_fd)


def subdir(parent_fd: int, name: str, create: bool = False) -> int:
    """A directory fd under parent; OSError if it's a symlink or not a directory."""
    if create:
        try:
            os.mkdir(name, 0o755, dir_fd=parent_fd)
        except FileExistsError:
            pass
    return os.open(name, DIRFLAGS, dir_fd=parent_fd)


def write_state(job_fd: int, **data) -> None:
    """state.json, through a new file: the job folder is in the project's folder, so whatever sits at .state.tmp (a
    FIFO with no reader would hold the shared service on open) is removed and the file made fresh, exclusively."""
    body = json.dumps({**data, "at": now()}, ensure_ascii=False).encode()
    try:
        os.unlink(".state.tmp", dir_fd=job_fd)
    except FileNotFoundError:
        pass
    fd = os.open(".state.tmp", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=job_fd)
    try:
        os.write(fd, body)
    finally:
        os.close(fd)
    os.rename(".state.tmp", "state.json", src_dir_fd=job_fd, dst_dir_fd=job_fd)


def job_state(d: pathlib.Path, older_than: float | None = None):
    """A job's state.json, read as read_json does (the folder is the project's: no link followed at the folder or the
    file, no blocking open, a regular file only); None when it can't be read, or (older_than) when it is newer."""
    try:
        fd = os.open(d, DIRFLAGS)
    except OSError:
        return None
    try:
        return job_state_at(fd, older_than)
    finally:
        os.close(fd)


def job_state_at(fd: int, older_than: float | None = None):
    """job_state of a job folder already open (each_job's fd)."""
    try:
        if older_than is not None and os.stat("state.json", dir_fd=fd, follow_symlinks=False).st_mtime >= older_than:
            return None
        return read_json(fd, "state.json")
    except (OSError, ValueError):
        return None


def read_json(dir_fd: int, name: str):
    """A file in a folder the project writes: what was checked a moment ago may have been swapped since, so it is opened
    without blocking (a FIFO put there would otherwise hold the shared service), and only a regular file is read."""
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
    try:
        regular = stat.S_ISREG(os.fstat(fd).st_mode)
    except OSError:
        os.close(fd)
        raise
    if not regular:
        os.close(fd)
        raise ValueError(f"{name} is not a regular file")
    with os.fdopen(fd, "rb") as f:
        return json.loads(f.read(MAX_REQ + 1).decode())


def open_questions_of(project: str) -> list[tuple[str, str]]:
    """The project's open questions to the owner, from the bus (never from its folder): (id, text), oldest first."""
    r = subprocess.run([sys.executable, str(hubconf.ROOT / "bin" / "hubbus"), "open-questions", "--project", project,
                        "--json"], capture_output=True, text=True, timeout=30, cwd=hubconf.ROOT)
    try:
        got = json.loads(r.stdout) if r.returncode == 0 else []
    except ValueError:
        got = []
    return [(q["id"], q.get("text") or "") for q in got if isinstance(q, dict) and isinstance(q.get("id"), str)]


def check(req, stem: str, ws: pathlib.Path, caps: list[str], models: dict | None = None,
          agents: dict | None = None, project: str | None = None) -> tuple[str, dict]:
    """Return (reason for rejection, the tidied request); an empty reason = passed."""
    if not isinstance(req, dict) or req.get("v") != 1:
        return _("Malformed request (must be a JSON object with v: 1)"), {}
    if req.get("id") != stem:
        return _("id does not match the file name"), {}
    kind = req.get("kind")
    if kind == "complete":
        return check_complete(req, models or {})
    if kind == "agent":
        return check_agent(req, agents or {}, ws, project)
    if kind == "pdf":
        return check_pdf(req, ws, caps)
    if kind == "service":
        return check_service(req, project)
    if kind is not None:
        return _("Unknown request kind {kind!r}", kind=kind), {}
    cap = req.get("cap")
    if isinstance(cap, str) and (cap in hubconf.KIND_CAPABILITIES or hubconf.kind_only(cap)):
        return _("The capability {cap} admits only its own request (brunna {cap}), never a command", cap=cap), {}
    if cap not in caps:
        return _("This project has not declared the capability {cap!r} (its registry entry's enforce.capabilities: "
                 "{caps})", cap=cap,
                 caps=", ".join(caps)), {}
    if (why := cap_refusal(cap, project)):
        return _("The capability {cap} can't run on this machine: {why}", cap=cap, why=why), {}
    argv = req.get("argv")
    if not (isinstance(argv, list) and argv and all(isinstance(a, str) and "\0" not in a and len(a) <= 4096 for a in argv)):
        return _("argv must be a non-empty list of strings"), {}
    cwd = req.get("cwd", ".")
    if not isinstance(cwd, str) or os.path.isabs(cwd):
        return _("cwd must be a path relative to the project folder"), {}
    real = (ws / cwd).resolve()
    if real != ws and ws not in real.parents:
        return _("cwd {cwd} is not inside the project folder", cwd=cwd), {}
    if not real.is_dir():
        return _("cwd {cwd} is not a folder", cwd=cwd), {}
    t = req.get("timeout_s", conf("timeout_s", 600))
    if not isinstance(t, int) or isinstance(t, bool) or not 0 < t <= conf("max_timeout_s", 1800):
        return _("timeout_s must be an integer from 1 to {max}", max=conf("max_timeout_s", 1800)), {}
    import policy
    run = policy.runner_capability(project or "", hubconf.projects().get(project or ""), cap) if project else None
    if run:   # an implied capability runs its one program, named by its bare name (policy.runner_capability)
        if argv[0] != pathlib.Path(run["program"]).name:
            return _("The capability {cap} runs only {program}", cap=cap, program=pathlib.Path(run["program"]).name), {}
        argv = [run["program"], *argv[1:]]
    return "", {"cap": cap, "argv": argv, "cwd": real, "timeout_s": t}


def _inside(ws: pathlib.Path, rel, suffixes: tuple[str, ...], what: str) -> tuple[str, pathlib.Path | None]:
    """('', the path resolved) for a relative path whose folder resolves inside ws and whose name ends in one of
    suffixes; else (why, None)."""
    if not isinstance(rel, str) or not rel or "\0" in rel or len(rel) > 4096 or os.path.isabs(rel):
        return _("{what} must be a path relative to the project folder", what=what), None
    path = ws / rel
    name = path.name
    if not name.lower().endswith(suffixes):
        return _("{what} must end in {suffixes}", what=what, suffixes=" or ".join(suffixes)), None
    folder = path.parent.resolve()
    if folder != ws and ws not in folder.parents:
        return _("{what} {rel} is not inside the project folder", what=what, rel=rel), None
    return "", folder / name


def check_pdf(req: dict, ws: pathlib.Path, caps: list[str]) -> tuple[str, dict]:
    """A page printed to PDF (brunna pdf; docs/design/capabilities.md, "pdf" and its r1): the project declares pdf, the
    input is a page inside its folder, the output a .pdf inside it; the runner builds the whole command."""
    import pdf_renderer
    if "pdf" not in caps or not hubconf.kind_only("pdf"):
        return _("This project has not declared the capability 'pdf' (its registry entry's enforce.capabilities: "
                 "{caps})", caps=", ".join(caps) or _("none")), {}
    why, html = _inside(ws, req.get("html"), (".html", ".htm"), "html")
    if why:
        return why, {}
    real = html.resolve()
    if real != ws and ws not in real.parents:
        return _("html {rel} is not inside the project folder", rel=req.get("html")), {}
    if not real.is_file() or not real.name.lower().endswith((".html", ".htm")):
        return _("html {rel} is not a file", rel=req.get("html")), {}
    why, out = _inside(ws, req.get("pdf"), (".pdf",), "pdf")
    if why:
        return why, {}
    if (why := pdf_renderer.refusal()):
        return why, {}
    return "", {"kind": "pdf", "html": real, "pdf": out, "timeout_s": pdf_renderer.TIMEOUT_S}


SERVICE_TIMEOUT_S = 900   # as long as a service's MCP call may take (bin/service_tools.py CALL_S)


def check_service(req: dict, project: str | None) -> tuple[str, dict]:
    """A service's CLI for a confined caller (brunna service run; docs/design/service-ecosystem.md, step 5): the
    service must be one this project is served, under the sandboxed rules (its callers names it); the args are plain
    strings, at most 64, 64 KB in all. Nothing else is taken from the request."""
    import service_index
    name, args = req.get("service"), req.get("args", [])
    if not isinstance(name, str) or not name:
        return _("service must be a service's name"), {}
    if not (isinstance(args, list) and len(args) <= 64 and all(isinstance(x, str) and "\0" not in x for x in args)
            and sum(len(x) for x in args) <= 64 << 10):
        return _("args must be at most 64 strings, 64 KB in all"), {}
    ok, why = service_index.consumed(project or "", confined=True)
    if name not in {s.name for s in ok}:
        mine = [w for w in why if w.startswith(f"{name}:")]
        return (mine[0] if mine else _("{project} isn't served the service {name}", project=project, name=name)), {}
    return "", {"kind": "service", "service": name, "args": list(args), "timeout_s": SERVICE_TIMEOUT_S}


def check_complete(req: dict, models: dict) -> tuple[str, dict]:
    """A model call (agenthub complete): the point must be in the registry's models:; the rest (which provider, metered
    or not) is llm.py project's to check, outside the project's reach."""
    point = req.get("point")
    if not isinstance(point, str) or point not in models:
        return _("This project has not declared the model call {point!r} (its registry entry's models: {have})",
                 point=point, have=", ".join(sorted(models)) or _("none")), {}
    if not isinstance(req.get("prompt"), str) or not req["prompt"].strip():
        return _("prompt must be a non-empty string"), {}
    if req.get("schema") is not None and not isinstance(req["schema"], dict):
        return _("schema must be a JSON object"), {}
    return "", {"kind": "complete", "point": point, "prompt": req["prompt"], "schema": req.get("schema"),
                "timeout_s": conf("timeout_s", 600)}


def check_branch(req: dict, name: str, decl: dict, project: str | None) -> tuple[str, dict]:
    """A branch call (delegated-branches.md D1, D2): the brief and the commit it starts from; everything else is the
    registry's and the owner's pin."""
    import delegate_chain
    import delegate_fix
    import registry
    if not isinstance(req.get("prompt"), str) or not req["prompt"].strip():
        return _("prompt must be a non-empty string"), {}
    if req.get("schema") is not None:
        return _("agents.{name} is a branch call: its result has a fixed shape, so it takes no schema", name=name), {}
    base = req.get("base", "HEAD")
    if not isinstance(base, str) or not base or len(base) > 250 or base.startswith("-") or not base.isprintable():
        return _("base must be a branch, a tag or a commit"), {}
    timeout = registry.agent_timeout_s(decl)
    if timeout > conf("agent_max_timeout_s", 3600):
        return _("agents.{name} declares a timeout of {minutes} minutes; the most is {max}", name=name,
                 minutes=timeout // 60, max=conf("agent_max_timeout_s", 3600) // 60), {}
    if (why := delegate_chain.refusal(project or "", name)):
        return why, {}
    return "", {"kind": "branch", "name": name, "prompt": req["prompt"], "base": base, "decl": decl,
                "reserve_s": timeout * (1 if decl.get("tests") is False else 1 + delegate_fix.rounds()), "timeout_s": conf("branch_max_s", 4 * 3600)}


def check_agent(req: dict, agents: dict, ws: pathlib.Path, project: str | None = None) -> tuple[str, dict]:
    """An agent call (brunna agent): the name must be in the registry's agents:; its rules, tier and timeout are the
    registry's (llm.py agent reads them again), the folder is the one the request was found in."""
    import registry
    name = req.get("name")
    if not isinstance(name, str) or name not in agents:
        return _("This project has not declared the agent call {name!r} (its registry entry's agents: {have})",
                 name=name, have=", ".join(sorted(agents)) or _("none")), {}
    if isinstance(agents[name], dict) and agents[name].get("output") == "branch":
        return check_branch(req, name, agents[name], project)
    if req.get("base") is not None:
        return _("agents.{name} works in the project's folder: only a branch call (output: branch) takes a base",
                 name=name), {}
    if not isinstance(req.get("prompt"), str) or not req["prompt"].strip():
        return _("prompt must be a non-empty string"), {}
    if req.get("schema") is not None and not isinstance(req["schema"], dict):
        return _("schema must be a JSON object"), {}
    timeout = registry.agent_timeout_s(agents[name])
    if timeout > conf("agent_max_timeout_s", 3600):
        return _("agents.{name} declares a timeout of {minutes} minutes; the most is {max}", name=name,
                 minutes=timeout // 60, max=conf("agent_max_timeout_s", 3600) // 60), {}
    return "", {"kind": "agent", "name": name, "prompt": req["prompt"], "schema": req.get("schema"), "cwd": ws,
                "timeout_s": timeout}


def _minutes(seconds: float) -> int:
    return max(0, -(-int(seconds) // 60))


class Minutes:
    """Agent calls' minutes today (A5): {"day", "jobs": {"<project>/<id>": {"project", "reserved", "used", "at"}}}, in
    platform state. A call reserves its declared timeout when taken; settle() puts the minutes it ran in its place."""

    def __init__(self, path: pathlib.Path | None = None, branch: bool = False):
        self.path = path or (BRANCH_MINUTES if branch else MINUTES)   # read when made (tests move it)
        self.branch = branch

    def limits(self) -> tuple[int, int]:
        """(a project's minutes a day, the platform's)"""
        if self.branch:
            return int(hubconf.get("agents.branch_minutes_per_project", 240)), conf("branch_minutes_per_day", 480)
        return conf("agent_minutes_per_project", 90), conf("agent_minutes_per_day", 480)

    def load(self) -> dict:
        today = datetime.date.today().isoformat()
        try:
            d = json.loads(self.path.read_text())
            if isinstance(d, dict) and d.get("day") == today and isinstance(d.get("jobs"), dict):
                return d
        except (OSError, ValueError):
            pass
        return {"day": today, "jobs": {}}

    def save(self, d: dict) -> None:
        hubconf.write_atomic(self.path, json.dumps(d, ensure_ascii=False))

    @staticmethod
    def spent(d: dict, project: str | None = None) -> int:
        return sum((j["used"] if j.get("used") is not None else j.get("reserved", 0))
                   for j in d["jobs"].values() if project is None or j.get("project") == project)

    def reserve(self, project: str, job_id: str, seconds: int, per_day: int | None) -> tuple[str, str]:
        """('', the reservation's key) when it fits (and is reserved), else (why not, with the numbers, ''). The key is
        the runner's own: the request's id is the project's to choose, and could otherwise replace an earlier entry."""
        d, want = self.load(), _minutes(seconds)
        cap, total = self.limits()
        mine = self.spent(d, project)
        if isinstance(per_day, int) and not isinstance(per_day, bool) and per_day > 0:
            cap = min(cap, per_day)   # the registry's agents_per_day lowers the share, never raises it
        if mine + want > cap:
            return _("{project} has {spent} of its {cap} agent minutes today, and this call reserves {want}",
                     project=project, spent=mine, cap=cap, want=want), ""
        everyone = self.spent(d)
        if everyone + want > total:
            return _("agent calls have {spent} of the platform's {cap} minutes today, and this call reserves {want}",
                     spent=everyone, cap=total, want=want), ""
        key = f"{project}/{job_id}/{time.time_ns()}"
        while key in d["jobs"]:
            key += "+"
        d["jobs"][key] = {"project": project, "reserved": want, "used": None, "at": time.time()}
        self.save(d)
        return "", key

    def settle(self, key: str, seconds: float) -> None:
        if not key:
            return
        d = self.load()
        j = d["jobs"].get(key)
        if j is not None and j.get("used") is None:   # a call taken on an earlier day counts there, not today
            # a branch call's runs are each held to their timeout, and one a restart cut counts again, past what was reserved
            j["used"] = _minutes(seconds) if self.branch else min(j.get("reserved", 0), _minutes(seconds))
            self.save(d)

    def settle_orphans(self, but: set | None = None) -> None:
        """At start: calls still reserved belong to a runner that is gone; each counts the minutes up to now, at most
        its reservation. but: keys of calls that go on."""
        d, changed = self.load(), False
        for k, j in d["jobs"].items():
            if j.get("used") is None and k not in (but or ()):
                j["used"] = min(j.get("reserved", 0), _minutes(time.time() - float(j.get("at") or time.time())))
                changed = True
        if changed:
            self.save(d)


def process_started(pid: int) -> float | None:
    """When process pid started (seconds since the epoch, to the second), or None when there is none."""
    try:
        r = subprocess.run(["ps", "-o", "lstart=", "-p", str(int(pid))], capture_output=True, text=True, timeout=10,
                           env={"LC_ALL": "C", "PATH": "/bin:/usr/bin"})
        text = " ".join(r.stdout.split())
        return time.mktime(time.strptime(text, "%a %b %d %H:%M:%S %Y")) if r.returncode == 0 and text else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def make_profile(project: str, cap: str, job_id: str) -> pathlib.Path:
    """What this machine's adapter applies to the job (isolation.cap_render: a Seatbelt profile <id>.sb, a Landlock plan
    <id>.plan.json), written in platform state, which no project writes."""
    import isolation
    import policy
    suffix, text = isolation.cap_render(policy.for_project(project), cap, project)
    p = DIR / project / f"{job_id}{suffix}"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    return p


def cap_refusal(cap: str, project: str | None) -> str | None:
    """Why a job of this capability can't run here (isolation.cap_refusal): refused when it is asked for, never run
    unsandboxed. The project's policy is read only where the adapter lacks a guarantee a policy may need (Linux: the
    git fence)."""
    import isolation
    try:
        pol = None
        if project and not set(isolation.NEEDS.values()) <= set(isolation.guarantees()):
            import policy
            pol = policy.for_project(project)
        return isolation.cap_refusal(cap, pol)
    except Exception as e:   # whatever can't be read is a refusal, never a request left unanswered
        return f"its rules can't be computed ({e!r})"[:500]


def exclude_hub_run(project: str, ws: pathlib.Path) -> None:
    """Keep .hub-run/ out of the project's git (written into .git/info/exclude, like attachments/), as the project:
    its .git is its own to write, a link planted there must not point this at another file (project_git.py)."""
    import project_git
    project_git.job(project, ws, "exclude", ws, ".hub-run/")


class Job:
    def __init__(self, project: str, job_id: str, job_fd: int, req: dict):
        self.project, self.id, self.fd, self.req = project, job_id, job_fd, req
        self.proc: subprocess.Popen | None = None
        self.deadline = 0.0
        self.timed_out = False
        self.stopping = False                      # its project asked for its end (stop_job)
        self.retold = False                        # a stopped chain that died without a word was started again to say it
        self.tree: list[tuple[int, float]] = []   # what ran below it when it was told to end (tell_to_end)
        self.waits: dict | None = None             # what its state says it waits for
        self.killed_at = 0.0
        self.started = 0.0
        self.queued = time.time()
        self.scratch: pathlib.Path | None = None   # a pdf job's platform-owned scratch folder
        self.tmp: pathlib.Path | None = None       # a platform run's own temp folder, removed when it ends
        self.chain: pathlib.Path | None = None     # a branch call's record (delegate_chain)

    @property
    def pool(self) -> str:
        kind = self.req.get("kind")
        return kind if kind in ("agent", "service", "branch") else "other"


class Runner:
    def __init__(self):
        self.queue: list[Job] = []
        self.running: list[Job] = []
        self.excluded: set[str] = set()
        self.noted: int | None = None
        self.last_prune = 0.0
        self.stops: list[tuple] = []   # stop requests taken in this look (scan)
        self.last_show, self.showing = 0.0, None   # the sweep that shows ended calls' sessions (delegate_show.py)
        self.minutes = Minutes()
        self.branch_minutes = Minutes(branch=True)
        self.leaving = False   # this service is about to restart on new code: no new chain (main sets it)
        self.served: dict[tuple[str, str], float] = {}   # (pool, project) → when its last job started
        self.quieted: dict[tuple[str, str], dict] = {}   # (project, job id) → the quiet time it waits for
        self.threads: list = []    # questions being checked (answer_question)
        self.qbusy: set = set()    # projects with a question being checked: one at a time each

    # ---------- taking requests ----------

    def scan(self) -> None:
        for project, e in eligible().items():
            for ws in e["dirs"]:
                try:
                    self.scan_project(project, ws, e["caps"], e["models"], e.get("agents"), e.get("agents_per_day"))
                except OSError as err:  # .hub-run is a symlink, wrong permissions and such: skip this folder, log it
                    log(project=project, event="scan_error", detail=str(err)[:300])
        stops, self.stops = self.stops, []
        for stop in stops:
            self.stop_job(*stop)

    def scan_project(self, project: str, ws: pathlib.Path, caps: list[str], models: dict | None = None,
                     agents: dict | None = None, per_day: int | None = None) -> None:
        ws_fd = os.open(ws, DIRFLAGS)
        try:
            try:
                hr_fd = subdir(ws_fd, ".hub-run")
            except FileNotFoundError:
                return
            try:
                try:
                    req_fd = subdir(hr_fd, "requests")
                except FileNotFoundError:
                    return
                try:
                    names = sorted(n for n in os.listdir(req_fd) if n.endswith(".json") and not n.startswith("."))
                    if names and str(ws) not in self.excluded:
                        exclude_hub_run(project, ws)
                        self.excluded.add(str(ws))
                    for n in names:
                        self.take(project, ws, caps, hr_fd, req_fd, n, models, agents, per_day)
                finally:
                    os.close(req_fd)
            finally:
                os.close(hr_fd)
        finally:
            os.close(ws_fd)

    def take(self, project: str, ws: pathlib.Path, caps: list[str], hr_fd: int, req_fd: int, name: str,
             models: dict | None = None, agents: dict | None = None, per_day: int | None = None) -> None:
        stem = name[:-5]
        st = os.stat(name, dir_fd=req_fd, follow_symlinks=False)
        if not ID.match(stem) or not stat.S_ISREG(st.st_mode) or st.st_size > MAX_REQ:
            os.unlink(name, dir_fd=req_fd)  # not a valid request file: nowhere to reply, so drop it and log it
            log(project=project, id=stem[:80], event="dropped", detail=_("Wrong file name, file type or size"))
            return
        jobs_fd = subdir(hr_fd, "jobs", create=True)
        try:
            try:
                os.mkdir(stem, 0o755, dir_fd=jobs_fd)
            except FileExistsError:
                os.unlink(name, dir_fd=req_fd)
                log(project=project, id=stem, event="dropped", detail=_("This id has already run"))
                return
            job_fd = subdir(jobs_fd, stem)
        finally:
            os.close(jobs_fd)
        os.rename(name, "request.json", src_dir_fd=req_fd, dst_dir_fd=job_fd)
        try:
            req = read_json(job_fd, "request.json")
            if isinstance(req, dict) and req.get("kind") == "question-check":
                self.question(project, stem, job_fd, req, st)   # owns job_fd from here
                return
            if isinstance(req, dict) and req.get("kind") == "stop":
                self.stops.append((project, stem, job_fd, req, st))   # after this look's jobs, one of which it may name
                return
            reason, clean = check(req, stem, ws, caps, models, agents, project=project)
        except (OSError, ValueError) as e:
            reason, clean = _("Cannot read the request: {err}", err=e), {}
        if not reason and time.time() - st.st_mtime > STALE_S:
            reason = _("Request too old (nobody took it within 10 minutes)")
        if not reason and clean.get("kind") == "agent":
            reason = self.admit_agent(project, stem, clean, per_day)
        if not reason and clean.get("kind") == "branch":
            reason = self.admit_branch(project, stem, clean)
        if reason:
            try:
                write_state(job_fd, state="rejected", reason=reason)
            finally:
                os.close(job_fd)
            log(project=project, id=stem, event="rejected", detail=reason)
            return
        try:
            write_state(job_fd, state="queued")
        except OSError:
            os.close(job_fd)
            (self.branch_minutes if clean.get("kind") == "branch" else self.minutes).settle(clean.get("ledger", ""), 0)
            if clean.get("chain"):   # never queued: nothing was spent
                shutil.rmtree(clean["chain"], ignore_errors=True)
            raise
        job = Job(project, stem, job_fd, clean)
        job.chain = clean.get("chain")
        self.queue.append(job)

    def stop_job(self, project: str, stem: str, job_fd: int, req: dict, st) -> None:
        """A project's wish to end a job of its own (W1): whose it is comes from the folder the request is in. A job that
        isn't its own and one that isn't there get the same answer. Closes job_fd."""
        import delegate_chain
        t, reason = time.time(), ""
        job = next((j for j in (*self.queue, *self.running) if j.project == project and j.id == req.get("job")
                    and j.req.get("kind") in STOPPABLE and (j.proc is None or j.proc.poll() is None)), None)
        if req.get("v") != 1 or req.get("id") != stem:
            reason = _("Malformed request (must be a JSON object with v: 1)")
        elif t - st.st_mtime > STALE_S:
            reason = _("Request too old (nobody took it within 10 minutes)")
        elif job is None:
            reason = _("This project has no queued or running job of that id (agent, branch or capability)")
        elif not job.stopping:
            try:
                if job.chain is not None:   # before its signal: the chain reads why there
                    delegate_chain.ask_stop(job.chain, delegate_chain.ASKED)
                job.stopping = True
                if job.timed_out:   # told to end already: the wish is kept, so a restart doesn't go on with it
                    pass
                elif job in self.running:
                    self.tell_to_end(job)
                elif not job.req.get("resumed"):   # one a restart cut may hold a commit: it is started to say so
                    self.queue.remove(job)
                    self.finish(job, 0, state="rejected", stopped=True, reason=_("Stopped by its own project before it started"))
                log(project=project, id=job.id, event="stop_asked", by=stem)
            except OSError as e:
                reason = _("The stop can't be kept in the platform's state: {err}", err=e)
        try:
            write_state(job_fd, **({"state": "rejected", "reason": reason} if reason else {"state": "done", "exit": 0}))
        except OSError as e:
            log(project=project, id=stem, event="state_error", detail=str(e)[:300])
        finally:
            os.close(job_fd)

    def question(self, project: str, stem: str, job_fd: int, req: dict, st) -> None:
        """A sandboxed project's question for the owner, checked on a thread of its own (no job slot). One in flight per
        project: another while it runs, or one past the project's checks for the day, is refused at once (a project could
        drop thousands of requests; none of them waits here holding a folder or a thread). Also refused: not a sandboxed
        project's (an unsandboxed one's send checks itself), malformed, too old. Owns job_fd: closed here, or by the
        thread it starts."""
        import question_check as qc
        started = False
        try:
            self.threads = [x for x in self.threads if x.is_alive()]
            doc = hubconf.projects().get(project) or {}
            fields = req.get("fields")
            if req.get("v") != 1 or req.get("id") != stem or not isinstance(fields, dict) \
                    or not all(isinstance(fields.get(k), (str, type(None))) for k in ("text", "context", "default")):
                reason = _("Malformed request (must be a JSON object with v: 1)")
            elif (doc.get("enforce") or {}).get("sandbox") is not True:
                reason = _("Only a sandboxed project's question is checked here")
            elif time.time() - st.st_mtime > STALE_S:
                reason = _("Request too old (nobody took it within 10 minutes)")
            elif project in self.qbusy:
                reason = _("One question at a time: this project's last one is still being checked")
            elif not qc.left(project):
                reason = _("This project has had its checks for today")
            else:
                reason = ""
            if reason:
                write_state(job_fd, state="rejected", reason=reason)
                log(project=project, id=stem, event="rejected", detail=reason)
                return
            write_state(job_fd, state="running")
            self.qbusy.add(project)
            t = threading.Thread(target=self.answer_question, args=(project, stem, job_fd, fields, req.get("session"),
                                                                     req.get("mark") is not False), daemon=True)
            self.threads.append(t)
            t.start()
            started = True
        except OSError as e:   # the job folder is the project's: whatever it planted there ends this request alone
            log(project=project, id=stem, event="question_check_error", detail=repr(e)[:300])
            if not started:
                self.qbusy.discard(project)
        finally:
            if not started:
                os.close(job_fd)

    def answer_question(self, project: str, stem: str, job_fd: int, fields: dict, session, mark: bool = True) -> None:
        import question_check as qc
        try:
            f = qc.fields(*(fields.get(k) for k in ("text", "context", "options", "default", "see", "replaces")))
            v = qc.check(project, f, open_questions_of(project), session if isinstance(session, str) else None, mark=mark)
            # the platform's verdict, and of the model's words at most one quote of the question's own (a task's
            # decision): nothing else it wrote goes into the project's folder
            out = {"sent": v.sent, "lines": v.lines, "repeats": v.repeats, "unchecked": v.unchecked,
                   "decisions": v.decisions[:1]}
            fd = os.open("stdout", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=job_fd)
            try:
                os.write(fd, json.dumps(out, ensure_ascii=False).encode())
            finally:
                os.close(fd)
            write_state(job_fd, state="done", exit=0)
            log(project=project, id=stem, event="question_checked", sent=v.sent, unchecked=v.unchecked)
        except Exception as e:   # noqa: BLE001  the asker then sends it unchecked
            try:
                write_state(job_fd, state="done", exit=1)
            except OSError:
                pass
            log(project=project, id=stem, event="question_check_error", detail=repr(e)[:300])
        finally:
            os.close(job_fd)
            self.qbusy.discard(project)

    def admit_agent(self, project: str, job_id: str, clean: dict, per_day: int | None) -> str:
        """One agent call per project at a time, and its minutes reserved (A5); '' when admitted."""
        if any(j.project == project and j.pool == "agent" for j in (*self.queue, *self.running)):
            return _("{project} already has an agent call queued or running; one at a time", project=project)
        why, clean["ledger"] = self.minutes.reserve(project, job_id, clean["timeout_s"], per_day)
        return why

    def admit_branch(self, project: str, job_id: str, clean: dict) -> str:
        """Its agent runs' minutes reserved and the call kept in platform state; '' when admitted. Several of a project
        may wait or run: each has exports and a branch of its own."""
        import delegate_chain
        why, key = self.branch_minutes.reserve(project, job_id, clean["reserve_s"], None)
        if why:
            return why
        try:
            clean["chain"] = delegate_chain.create(project, job_id, clean["name"], clean["prompt"], clean["base"],
                                                   clean["decl"], key)
        except (delegate_chain.Exists, OSError) as e:
            self.branch_minutes.settle(key, 0)
            return _("This id has already run") if isinstance(e, delegate_chain.Exists) else \
                _("the call can't be kept in the platform's state: {err}", err=e)
        clean["ledger"] = key
        return ""

    def holds_chains(self) -> bool:
        """Whether no new chain starts now: this service is leaving for new code, or render-services holds its unit's
        change back until it is idle (D6, Restarts). The waiting ones go on after the restart."""
        if self.leaving:
            return True
        limit = RESTART_WAIT_MARGIN_S + conf("agent_max_timeout_s", 3600)
        try:
            waits = json.loads(RESTART_WAITS.read_text())
            return any(str(label).endswith("cap-runner") and time.time() - float(at) < limit
                       for label, at in waits.items())
        except (OSError, ValueError, AttributeError, TypeError):
            return False

    # ---------- running ----------

    def start_ready(self) -> None:
        t = time.time()
        for job in [j for j in self.queue if j.pool == "agent" and t - j.queued > j.req["timeout_s"]]:
            self.queue.remove(job)   # waited longer than it may run: whoever asked has given up on it
            self.finish(job, 0, state="rejected", reason=_("Waited in the queue longer than its timeout"))
            log(project=job.project, id=job.id, event="rejected", detail="queued past its timeout")
        # a service's CLI has a pool of its own: a 15-minute call never holds up a project's cap-run, complete or pdf
        limits = {"agent": conf("agent_concurrency", 1), "other": conf("concurrency", 2),
                  "service": conf("service_concurrency", 2), "branch": conf("branch_concurrency", 2)}
        each = {"branch": int(hubconf.get("agents.branch_per_project", 2))}   # else one per project per pool
        busy = [(j.pool, j.project) for j in self.running]
        held = any(j.pool == "branch" for j in self.queue) and self.holds_chains()
        self.quieted = {(j.project, j.id): t for j in self.queue if j.pool == "branch" and not j.stopping and (t := self.quiet(j))}
        # within a pool, the project served least recently first; then the order they came in
        order = sorted(enumerate(self.queue), key=lambda e: (self.served.get((e[1].pool, e[1].project), 0.0), e[0]))
        for _i, job in order:
            if job.stopping and not self.leaving:   # it runs no step: only says what stands
                self.queue.remove(job)
                self.start(job)
                continue
            if sum(1 for j in self.running if j.pool == job.pool) >= limits[job.pool]:
                continue
            if busy.count((job.pool, job.project)) >= each.get(job.pool, 1) or (job.pool == "branch" and held) \
                    or (job.project, job.id) in self.quieted:
                continue
            self.queue.remove(job)
            busy.append((job.pool, job.project))
            self.served[(job.pool, job.project)] = t
            self.start(job)
        self.say_waits([job for _i, job in order if job in self.queue], held)

    @staticmethod
    def quiet(job: Job) -> dict | None:
        """The other project's quiet time a branch call that hasn't begun waits for (docs/design/quiet-times.md)."""
        import delegate_chain
        import quiet
        return None if job.chain is not None and delegate_chain.ran_s(job.chain) else quiet.hold(job.project, quiet.BRANCH_S)

    def say_waits(self, order: list[Job], held: bool) -> None:
        """Each queued job's state says what it waits for, written when that changes (W2): ahead (its project's jobs of the
        same pool that start before it), own (its project's that run), others (how many of other projects run or start
        before it: a number, never which), held (this service restarts first), quiet (another project's quiet time, in words)."""
        for i, job in enumerate(order):
            before = [j for j in order[:i] if j.pool == job.pool]
            running = [j for j in self.running if j.pool == job.pool]
            now_ = {"ahead": sum(j.project == job.project for j in before),
                    "own": [j.id for j in running if j.project == job.project],
                    "others": sum(j.project != job.project for j in (*before, *running)),
                    "held": job.pool == "branch" and held}
            if (t := self.quieted.get((job.project, job.id))):
                import quiet
                now_["quiet"] = quiet.said(t)
            if now_ != job.waits:
                job.waits = now_
                try:
                    write_state(job.fd, state="queued", **now_)
                except OSError as e:   # the project's folder: the job still runs in its turn
                    log(project=job.project, id=job.id, event="state_error", detail=str(e)[:300])

    def start(self, job: Job) -> None:
        r = job.req
        out = err = None
        try:
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
            if r.get("resumed"):   # a chain a restart cut: its files made afresh, never written through what is there
                for n in ("stdout", "stderr"):
                    with contextlib.suppress(FileNotFoundError):
                        os.unlink(n, dir_fd=job.fd)
                shutil.rmtree(DIR / job.project / f"{job.id}.tmp", ignore_errors=True)
            out = os.open("stdout", flags, 0o644, dir_fd=job.fd)
            err = os.open("stderr", flags, 0o644, dir_fd=job.fd)
            env = {"PATH": hubconf.LAUNCHD_PATH, "HOME": str(pathlib.Path.home()),
                   "LANG": os.environ.get("LANG", "en_US.UTF-8")}
            if r.get("kind") in ("complete", "agent", "service", "branch"):
                # the platform's own runs get a temp folder of their own in platform state, which no sandbox reaches
                # (as their .in.json), removed when they end; a capability job one its sandbox lets it write (below), a
                # print its scratch
                job.tmp = DIR / job.project / f"{job.id}.tmp"
                job.tmp.parent.mkdir(parents=True, exist_ok=True)
                job.tmp.mkdir(mode=0o700)
                env["TMPDIR"] = str(job.tmp)
            if r.get("kind") == "complete":
                # the platform's own model call, outside any sandbox (it needs the credentials): the prompt goes
                # through a file in platform state, never read back from the project's folder
                inp = DIR / job.project / f"{job.id}.in.json"
                inp.parent.mkdir(parents=True, exist_ok=True)
                inp.write_text(json.dumps({"prompt": r["prompt"], "schema": r["schema"]}, ensure_ascii=False))
                argv = [*hubconf.launch(hubconf.ROOT / "bin" / "llm.py"), "project", job.project, r["point"],
                        "--request", str(inp)]
                env.update({k: v for k, v in os.environ.items() if k.startswith(("AGENT_HUB_", names.ENV_NEW))})
                cwd = DIR
            elif r.get("kind") == "agent":
                # the project's declared agent, outside any sandbox (llm.py agent confines it): the prompt through a
                # file in platform state; the folder is the one the request was found in, never one it names
                inp = DIR / job.project / f"{job.id}.in.json"
                inp.parent.mkdir(parents=True, exist_ok=True)
                inp.write_text(json.dumps({"prompt": r["prompt"], "schema": r["schema"]}, ensure_ascii=False))
                argv = [*hubconf.launch(hubconf.ROOT / "bin" / "llm.py"), "agent", job.project, r["name"],
                        "--request", str(inp), "--cwd", str(r["cwd"])]
                env.update({k: v for k, v in os.environ.items() if k.startswith(("AGENT_HUB_", names.ENV_NEW))})
                cwd = DIR
            elif r.get("kind") == "branch":
                # the chain, outside any sandbox: it confines the agent's run and the tests itself (delegate_chain.py)
                argv = [*hubconf.launch(hubconf.ROOT / "bin" / "delegate_chain.py"), "run", str(job.chain)]
                env.update({k: v for k, v in os.environ.items() if k.startswith(("AGENT_HUB_", names.ENV_NEW))})
                cwd = job.chain   # its own folder, not the state everyone shares
                import delegate_chain
                if job.stopping:   # it only says what stands: killed if even that hangs (poll)
                    job.killed_at = time.time()
                else:
                    (job.chain / delegate_chain.STOP).unlink(missing_ok=True)
            elif r.get("kind") == "service":
                # the service's CLI as the service (brunna service run's own runner, which checks again, records the
                # call and caps what it writes), told this project is the caller
                argv = [*hubconf.launch(hubconf.ROOT / "bin" / "service-cmd.py"), "_runner", job.project, r["service"],
                        "--", *r["args"]]
                env.update({k: v for k, v in os.environ.items() if k.startswith(("AGENT_HUB_", names.ENV_NEW))})
                cwd = DIR
            elif r.get("kind") == "pdf":
                # the platform's renderer under the PDF profile; the job's scratch (HOME, TMPDIR, the browser's
                # profile) is platform state, which no project writes, removed when the job ends
                import pdf_renderer
                import policy
                import seatbelt
                got = pdf_renderer.current()
                if got is None:
                    raise RuntimeError(pdf_renderer.refusal() or "no PDF renderer")
                folder, exe = got
                pol = policy.for_project(job.project)
                home = pathlib.Path(pol["workspace"]).resolve()
                if r["html"] != home and home not in r["html"].parents:   # a request found in its runtime folder
                    raise RuntimeError(_("a page prints only from the project's workspace folder"))
                scratch = DIR / job.project / f"{job.id}.d"
                scratch.parent.mkdir(parents=True, exist_ok=True)
                scratch.mkdir(mode=0o700)
                job.scratch = scratch   # only once this job made it: end_pdf removes it
                profile = DIR / job.project / f"{job.id}.sb"
                profile.write_text(seatbelt.pdf_profile(pol, folder, job.scratch))
                argv = [seatbelt.SANDBOX_EXEC, "-f", str(profile),
                        *pdf_renderer.argv(exe, job.scratch, r["html"], r["pdf"])]
                env, cwd = pdf_renderer.env(job.scratch), job.scratch
            else:
                import isolation
                import policy
                profile = make_profile(job.project, r["cap"], job.id)
                argv, cwd = isolation.cap_argv(profile, r["argv"]), r["cwd"]
                env["TMPDIR"] = isolation.job_tmpdir()
                run = policy.runner_capability(job.project, hubconf.projects().get(job.project), r["cap"])
                env.update((run or {}).get("env") or {})
                if run and isinstance(run.get("network"), dict):   # its way out: the allowlisting proxy only
                    got = policy.runner_proxy({"runner_caps": {r["cap"]: run}}, r["cap"])
                    if got:
                        url = f"http://{run['network']['proxy']}:{got['token']}@127.0.0.1:{got['port']}"
                        for k in ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY"):
                            env[k] = env[k.lower()] = url
                        env["NO_PROXY"] = env["no_proxy"] = ""
            try:
                job.proc = subprocess.Popen(argv, cwd=cwd,
                                            env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                            start_new_session=True)
            finally:
                fds, out, err = (out, err), None, None
                for fd in fds:
                    os.close(fd)
        # every failure must be answered, or the client keeps waiting on "queued" (seen on 10-25: stuck when
        # modules were inconsistent)
        except Exception as e:
            for fd in (out, err):   # opened, and failed before the run took them
                if fd is not None:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
            log(project=job.project, id=job.id, event="start_failed", detail=str(e)[:300])
            self.finish(job, 0, state="rejected", reason=_("Failed to start: {err!r}", err=e)[:500])
            return
        job.started = time.time()
        if job.pool == "branch":   # its limit counts from its first start, whatever restarts it had
            import delegate_chain
            r["timeout_s"] = max(0, r["timeout_s"] - delegate_chain.ran_s(job.chain))
        job.deadline = job.started + r["timeout_s"] + (AGENT_GRACE_S if job.pool == "agent" else 0)
        try:
            if r.get("kind") in ("agent", "branch"):
                write_state(job.fd, state="running", pid=job.proc.pid, kind=r["kind"])
            elif r.get("kind") in ("complete", "pdf", "service"):
                write_state(job.fd, state="running", pid=job.proc.pid, kind=r["kind"])
            else:
                write_state(job.fd, state="running", pid=job.proc.pid, cap=r["cap"])
        except OSError as e:
            # the project's job folder can't be written (removed, a link planted): never a run nobody minds
            self.kill(job.proc.pid, signal.SIGKILL)
            log(project=job.project, id=job.id, event="state_error", detail=str(e)[:300])
            self.finish(job, 0)
            return
        if r.get("kind") in ("agent", "branch"):
            log(project=job.project, id=job.id, event="started", kind=r["kind"], name=r["name"], pid=job.proc.pid)
        elif r.get("kind") == "complete":
            log(project=job.project, id=job.id, event="started", kind="complete", point=r["point"], pid=job.proc.pid)
        elif r.get("kind") == "pdf":
            log(project=job.project, id=job.id, event="started", kind="pdf", pid=job.proc.pid)
        elif r.get("kind") == "service":
            log(project=job.project, id=job.id, event="started", kind="service", service=r["service"], pid=job.proc.pid)
        else:
            log(project=job.project, id=job.id, event="started", cap=r["cap"], argv=r["argv"][:20],
                cwd=str(r["cwd"]), pid=job.proc.pid)
        self.running.append(job)
        self.note_active()

    def finish(self, job: Job, seconds: float, **state) -> None:
        """A job's end, whatever happens to its folder: its state written when it can be (else logged), its folder
        closed, its agent minutes settled. The caller has taken it off the queue or running list."""
        if job.pool == "branch":   # before its state says it is over: a runner that dies in between does it again
            self.end_chain(job)
        if state:
            try:
                write_state(job.fd, **state)
            except OSError as e:
                log(project=job.project, id=job.id, event="state_error", detail=str(e)[:300])
        try:
            os.close(job.fd)
        except OSError:
            pass
        if job.pool == "agent":
            self.minutes.settle(job.req.get("ledger", ""), seconds)
        if job.req.get("kind") == "pdf":
            self.end_pdf(job)
        if job.tmp is not None:
            shutil.rmtree(job.tmp, ignore_errors=True)

    def end_chain(self, job: Job) -> None:
        """After a chain, however it ended: what a killed one left is stopped and removed, its minutes settled with what
        its agent runs took, its record closed."""
        import delegate_chain
        try:
            spent = delegate_chain.agent_seconds(job.chain)
            delegate_chain.clean(job.chain)
        except Exception as e:   # its record can't be read: what it reserved stands
            log(project=job.project, id=job.id, event="chain_error", detail=repr(e)[:300])
            return
        self.branch_minutes.settle(job.req.get("ledger", ""), spent)
        delegate_chain.end(job.chain, "ended without its result")   # after its minutes: ended says there is nothing left to do

    def end_pdf(self, job: Job) -> None:
        """After a print: its scratch removed (rmtree walks with fds, never following a link the renderer left), and
        any renderer process outside a running job's group killed (one that left its group)."""
        import pdf_renderer
        if job.scratch is not None:
            shutil.rmtree(job.scratch, ignore_errors=True)
        n = pdf_renderer.sweep({j.proc.pid for j in self.running if j.proc is not None and j is not job})
        if n:
            log(project=job.project, id=job.id, event="pdf_strays_killed", n=n)

    def poll(self) -> None:
        t = time.time()
        for job in list(self.running):
            rc = job.proc.poll()
            if rc is None:
                if t > job.deadline and not job.timed_out and not job.stopping:
                    job.timed_out = True
                    if job.pool == "branch":   # its limit, not a shutdown: it gives back what it has
                        import delegate_chain
                        with contextlib.suppress(OSError):
                            delegate_chain.ask_stop(job.chain, delegate_chain.LIMIT)
                    self.tell_to_end(job)
                elif (job.timed_out or job.stopping) and t - job.killed_at > (BRANCH_STOP_S if job.pool == "branch" else 5):
                    self.kill(job.proc.pid, signal.SIGKILL)
                continue
            # the main process ended; reap child processes left in the background too
            self.kill(job.proc.pid, signal.SIGKILL)
            self.kill_each(job.tree)
            code = 128 - rc if rc < 0 else rc
            if job.timed_out and (job.pool != "branch" or rc < 0):   # a chain that stopped itself says whether a commit stands
                code = 124
            self.running.remove(job)
            if job.stopping and self.retell(job, rc):
                continue
            self.finish(job, t - job.started, state="done", exit=code, timed_out=job.timed_out,
                        **({"stopped": True} if job.stopping else {}),
                        **({"kind": job.pool} if job.pool in ("agent", "branch") else {}))
            log(project=job.project, id=job.id, event="done", exit=code, timed_out=job.timed_out,
                seconds=round(t - job.started, 1))

    def tell_to_end(self, job: Job) -> None:
        """The first signal. An agent's run may have put its tool in a session of its own (Codex's is), which the group's
        signal doesn't reach and which lives on once its parent is gone: noted now, killed with the job. A chain stops
        its own."""
        import proc_tree
        job.killed_at = time.time()
        if job.pool != "branch":
            job.tree = [(pid, at) for pid in proc_tree.descendants(job.proc.pid) if (at := process_started(pid)) is not None]
        self.kill(job.proc.pid, signal.SIGTERM)

    @staticmethod
    def kill_each(tree: list) -> None:
        """Each only while it is still the process that was noted, with what it started since."""
        import proc_tree
        for pid, at in tree:
            if process_started(pid) == at:
                for p in (*proc_tree.descendants(pid), pid):
                    with contextlib.suppress(ProcessLookupError, PermissionError):
                        os.kill(p, signal.SIGKILL)

    def retell(self, job: Job, rc: int) -> bool:
        """A stopped chain killed before it could answer (it was only just starting, or about to hand over a result it had
        kept): once more, to say what stands."""
        if job.pool != "branch" or rc >= 0 or job.retold:
            return False
        job.retold, job.req["resumed"] = True, True
        self.queue.append(job)
        return True

    @staticmethod
    def kill(pgid: int, sig: int) -> None:
        try:
            os.killpg(pgid, sig)
        except (ProcessLookupError, PermissionError):
            pass

    # ---------- restart, cleanup ----------

    @staticmethod
    def each_job():
        return each_job()

    def recover(self) -> None:
        """The service restarted: jobs still marked queued/running from the last round have nobody minding them, and the
        agent minutes they reserved count only up to now."""
        try:
            self.minutes.settle_orphans()
        except OSError as e:
            log(event="minutes_error", detail=str(e)[:300])
        # the process groups the last runner started, from its own record in platform state (a pid in the project's
        # state.json is the project's to write: never killed on its word), each only if it is still the process
        # that was started then (a pid is reused after a reboot)
        try:
            procs = json.loads(ACTIVE.read_text()).get("procs") or []
        except (OSError, ValueError, AttributeError):
            procs = []
        for entry in procs:
            try:
                pgid, at = int(entry[0]), float(entry[1])
            except (TypeError, ValueError, IndexError):
                continue
            if (began := process_started(pgid)) is not None and abs(began - at) < 3:
                self.kill(pgid, signal.SIGKILL)
        # prints the last runner left: no job runs yet, so every renderer process and every scratch folder is a stray
        try:
            import pdf_renderer
            pdf_renderer.sweep()
        except Exception as e:   # the renderer's module is optional to the rest of the runner
            log(event="pdf_sweep_error", detail=repr(e)[:300])
        for d in DIR.glob("*/*.d"):
            if d.is_dir() and not d.is_symlink():
                shutil.rmtree(d, ignore_errors=True)
        for project, job_id, _jobs_fd, job_fd in self.each_job():
            st = job_state_at(job_fd)
            if not isinstance(st, dict) or st.get("state") not in ("queued", "running"):
                continue
            if self.resume_chain(project, job_id, job_fd):
                continue
            try:   # through the fd the state was read from: never the path again
                write_state(job_fd, state="lost", reason=_("The platform runner restarted and this job did not finish "
                                                           "(result unknown); run it again"))
            except OSError as e:   # the project's folder: whatever is there, go on
                log(project=project, id=job_id, event="recover_error", detail=str(e)[:300])
                continue
            log(project=project, id=job_id, event="lost")
        self.drop_chains()

    def resume_chain(self, project: str, job_id: str, job_fd: int) -> bool:
        """A branch call the last runner had queued or running goes on from its first unfinished step (D6, Restarts):
        queued again with its reservation. What it is comes from the platform's own record, never from the job folder."""
        import delegate_chain
        folder = delegate_chain.folder_of(project, job_id)
        s = delegate_chain.load(folder)
        if s is None or any(j.chain == folder for j in self.queue):   # another job folder of the same id: not twice
            return False
        # one that finished while no runner ran is started again only to hand its result over
        # (one its project stopped runs no step any more, so how often it was started doesn't matter)
        asked = delegate_chain.stop_asked(folder) == delegate_chain.ASKED
        if delegate_chain.result_kept(folder) is None and (s.get("ended") or (
                s.get("starts", 0) >= delegate_chain.MAX_STARTS and not asked)):
            return False
        try:   # now, not when it gets its turn: the cut agent's usage goes on otherwise
            delegate_chain.clean(folder)
            delegate_chain.cut(folder)
        except Exception as e:
            log(project=project, id=job_id, event="chain_error", detail=repr(e)[:300])
        try:
            fd = os.dup(job_fd)
        except OSError:
            return False
        try:
            write_state(fd, state="queued")
        except OSError as e:
            os.close(fd)
            log(project=project, id=job_id, event="recover_error", detail=str(e)[:300])
            return False
        job = Job(project, job_id, fd, {"kind": "branch", "name": s["call"], "ledger": s.get("ledger") or "",
                                        "resumed": True, "timeout_s": conf("branch_max_s", 4 * 3600)})
        job.chain, job.stopping = folder, asked
        self.queue.append(job)
        log(project=project, id=job_id, event="resumed", done=s.get("done"))
        return True

    def drop_chains(self) -> None:
        """The calls that don't go on (their job folder is gone, or they were cut too often): cleaned up and closed;
        then the minutes nobody holds any more."""
        import delegate_chain
        going = {j.chain for j in self.queue if j.chain}
        for folder in DIR.glob(f"*/*{delegate_chain.SUFFIX}"):
            s = delegate_chain.load(folder)
            if folder in going or s is None or s.get("ended"):
                continue
            try:
                self.branch_minutes.settle(s.get("ledger") or "", delegate_chain.agent_seconds(folder))
                delegate_chain.clean(folder)
                delegate_chain.end(folder, "lost")
            except Exception as e:
                log(event="chain_error", detail=repr(e)[:300])
        self.branch_minutes.settle_orphans(but={j.req.get("ledger") for j in self.queue if j.chain})

    def prune(self) -> None:
        cutoff = time.time() - KEEP_S
        for _project, job_id, jobs_fd, job_fd in self.each_job():
            st = job_state_at(job_fd, older_than=cutoff)
            if isinstance(st, dict) and st.get("state") in TERMINAL:
                # by name under the jobs folder's fd, which shutil walks with fds and O_NOFOLLOW (a job folder swapped
                # for a link is removed as the link, its target left alone)
                shutil.rmtree(job_id, dir_fd=jobs_fd, ignore_errors=True)
        for p in [*DIR.glob("*/*.sb"), *DIR.glob("*/*.plan.json"), *DIR.glob("*/*.in.json")]:
            if p.stat().st_mtime < cutoff:
                p.unlink(missing_ok=True)
        for p in DIR.glob("*/*.tmp"):   # a platform run's temp folder its end didn't remove (a restart)
            if p.is_dir() and not p.is_symlink() and p.stat().st_mtime < cutoff:
                shutil.rmtree(p, ignore_errors=True)
        import delegate_chain
        delegate_chain.prune()

    def note_active(self) -> None:
        """ACTIVE when the number of jobs in flight changed: a restart now would mark them lost (render-services
        changes this service's unit only while it is 0)."""
        # a branch call that only waits isn't lost by a restart: it doesn't hold one back
        n = len(self.running) + sum(1 for j in self.queue if j.pool != "branch") + sum(1 for t in getattr(self, "threads", []) if t.is_alive())
        procs = sorted([j.proc.pid, j.started] for j in self.running if j.proc is not None)
        if (n, procs) != self.noted:
            hubconf.write_atomic(ACTIVE, json.dumps({"pid": os.getpid(), "jobs": n, "procs": procs}))
            self.noted = (n, procs)

    def show(self) -> None:
        """The sessions of ended branch calls put into the user's own app, by a process of its own: this one waits for
        nothing of it, and a stop loses nothing (the next sweep goes on)."""
        import delegate_show
        if self.showing is not None and self.showing.poll() is None or time.time() - self.last_show < SHOW_EVERY_S:
            return
        self.last_show = time.time()
        if delegate_show.due():
            self.showing = subprocess.Popen([*hubconf.launch(hubconf.ROOT / "bin" / "delegate_show.py"), "sweep"],
                                            stdin=subprocess.DEVNULL, start_new_session=True)

    def tick(self) -> None:
        self.scan()
        self.start_ready()
        self.poll()
        self.note_active()
        self.show()
        if time.time() - self.last_prune > 600:
            self.last_prune = time.time()
            self.prune()


def main() -> int:
    settings = hubconf.settings_stamp()
    r = Runner()
    r.recover()
    if "--once" in sys.argv:
        r.tick()
        while r.running or r.queue:
            time.sleep(0.2)
            r.start_ready()
            r.poll()
        for t in r.threads:
            t.join()
        return 0
    log(event="service_start", pid=os.getpid())
    watch = code_watch.Watch("cap-runner", on_error=lambda e: log(event="code_check_error", detail=repr(e)[:300]))
    code_watch.preload(PRELOAD)
    while True:
        # the owner's change (a runtime or provider pinned for a call, a limit) counts from the next request, no restart
        settings = hubconf.reread(settings)
        try:
            r.tick()
        # one project's odd data must not bring down the whole service (launchd would restart it, but running jobs
        # would become lost)
        except Exception as e:
            log(event="tick_error", detail=repr(e)[:300])
        # the checkout moved on (docs/design/service-code.md D3): exit once nothing runs or waits, and the service
        # manager starts the new code. It keeps taking requests meanwhile: one left waiting 10 minutes is refused as too
        # old, and an agent call may run an hour
        r.leaving = watch.stale()   # False again when the checkout came back to this code
        if r.leaving:
            if not r.running and all(getattr(j, "pool", "") == "branch" for j in r.queue) and not any(t.is_alive() for t in getattr(r, "threads", [])):
                log(event="code_changed_restart")
                return 0
            watch.draining(_("jobs running or queued"))
        time.sleep(1)


if __name__ == "__main__":
    sys.exit(main())
