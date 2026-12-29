#!/bin/sh -c exec${IFS}"${0%/*}/py"${IFS}"$0"${IFS}"$@"
"""A project's permission policy, computed from the project registry, in runtime-neutral terms only (paths, domains,
capability names).

Translating it into each runtime's settings is other modules' job (design: docs/design/capabilities.md):
  runtime_claude.settings(policy) / lease_settings(policy)   Claude Code's settings
  seatbelt.profile(policy, cap)                               the macOS Seatbelt profile for platform-run commands
                                                              (cap-runner)
  seatbelt.service_profile / landlock.plan                    a sandboxed project's own services and command jobs
                                                              (through isolation.py: macOS / Linux)
No runtime syntax or paths allowed here (checked by tests/test_runtime_boundary.py).

policy(name, doc, index) → {
  workspace:          the project folder (Path or None)
  write:              what may be written beyond the platform defaults (its own runtime, the registry's
                      allow_write; strings starting with ~). Not the shared tool caches: one project could change a
                      package another installs next. The bus directory only when the project's mail doesn't go through
                      its outbox (mail_outbox; docs/design/bus-sender.md): a sandboxed project's letters do, so the
                      bus is in no sandbox
  env:                environment for its sessions, services and jobs: the tool caches (uv, pip, npm, corepack) in its
                      own repo's git dir (<workspace>/.git/brunna/cache/<tool>), which only it can write (cache_env;
                      a switched-on project's in its platform folder), and for a switched-on project PRE_COMMIT_HOME
                      (pre_commit_env)
  protect:            what its sessions load settings, hooks and tools from ([{name, tree}] matched at any depth under
                      the workspace; the runtime's control port): written by nothing of the project's, only by the
                      platform. Empty (and doctor says so) when the runtime can't name them
  protect_folders:    the protected names that are folders (the control port's control_folders): made empty where
                      missing before Linux binds them read-only (landlock_mounts)
  protect_roots:      each runtime's own folder in the project with the entries in it that stay writable
                      ([{name, writable}], the control port's control_root): its services and jobs create or change
                      nothing else there (the macOS profile; sessions keep protect plus each entry present)
  other_projects:     other projects' workspace/runtime, and every memory repo that isn't its own: other projects'
                      bare repos and memory copies, the mirrors, anything else under git_origin / memory_copies (no
                      reading or writing; Path)
  deny_write:         folders nothing of the project's writes (Path): the platform's places (hub, bare repos, memory
                      copies, the instance dir, the bus for an outbox project), what runs as the user outside any
                      sandbox (the platform's Python and uv, the CLI's folder, nvm, git's user config, the service
                      manager's folder), what a coding agent loads for every session of the user's (each protected
                      runtime's user_control_paths, runtime_ports.user_controls); deny_write_files: single files of the
                      same kind (the shell's startup files, ~/.gitconfig, uv). Seatbelt and Landlock deny every write
                      outside the project's own folders
                      already: this is for the runtime's file tools
  deny_read:          the raw notes in the memory copies (glob), the platform's secrets (Path; during the move both the
                      old and new locations are blocked), the bus directory (a project whose mail goes through its
                      outbox reads its own letters from the view the platform writes into its folder)
  credentials:        user-level credential directories (Path); credential_files: credential files (Path): {settings}'s
                      credentials, CREDENTIALS below, and what each installed runtime declares (runtime_ports)
  platform_state:     the hub's run state and the owner's data (Path; empty for the hub itself): .state whole, .logs,
                      the data dir, the evals dir; never one that is or holds the hub root (the old layout's data dir)
  read:               the platform state sandboxed code reads, outside .state (hubconf.shared(): the registry index the
                      platform CLI reads (brunna send, complete, cap-run), the worker slots brunna test locks, the renames
                      a send to an old name follows; Path)
  network:            domains that may be reached (platform defaults + the registry's network)
  local_bind:         may listen on 127.0.0.1 (to test its own server before declaring it a service; 10-31 owner
                      confirmed in the brunna session)
  platform_commands:  the only channel across the boundary (mailbox CLI, merge gate; Path: the old form, removed once
                      the rules files use platform_cli)
  platform_cli:       the same channels as brunna subcommands on PATH (strings, e.g. "brunna send")
  capabilities:       the registry's enforce.capabilities
  git_fence:          None, or for a project whose git goes through the platform (enforce.git: platform, with
                      enforce.sandbox; docs/design/git-broker.md, "The fence") what every sandbox of it denies, wherever
                      it may write (git_fence below): {names, files, platform_dir, uv_root, markers}
  git_broker:         None, or for the same projects where they reach the platform's git broker (git_broker below):
                      {root, dir, session, service, nonce_dir, wrapper_dir}
  session_write:      what only its sessions may write (Path; empty for an unsandboxed project): its push request folder
                      (<push_dir>/<project>, docs/design/platform-push.md). Rendered only into session settings
                      (render-project-settings through the runtime's session_settings), never by settings(),
                      platform_settings, leases, seatbelt or landlock; other projects' request folders are in
                      other_projects
}
"""
from __future__ import annotations

import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import hubconf  # noqa: E402
import i18n  # noqa: E402
import names  # noqa: E402
# registry needs PyYAML: imported only when computing the path policy; approvals() uses only the standard library
# (so lease-relay can import this without yaml)

_ = i18n.domain(__file__)

HOME = pathlib.Path.home()
# each tool's cache (and uv's Python installs and tools) per repo, under its git dir: not shared, never untracked files
CACHE_ENV = {"UV_CACHE_DIR": "uv", "UV_PYTHON_INSTALL_DIR": "uv-python", "UV_TOOL_DIR": "uv-tools",
             "PIP_CACHE_DIR": "pip", "npm_config_cache": "npm", "COREPACK_HOME": "corepack"}
# uv 0.14 checks certificates with the system's verifier, a service every macOS sandbox here denies: each download then
# fails (OSStatus -26276, measured 12-29). Its own list of authorities works inside one, as uv's before 0.14 did
SANDBOX_ENV = {"UV_SYSTEM_CERTS": "false"}
# credential locations every sandbox is denied whatever {settings} says (docs/design/capabilities.md, 11-08 A1 point 2);
# a coding agent's own login is declared by its adapter, for every protected runtime whether or not it is installed
# (runtime_ports.credential_paths, protected_runtimes): an agent's home that holds every project's conversations is
# denied whole that way. A home a shell variable moves elsewhere reaches the policy only where the process computing it
# has the variable, and the scheduler's environment doesn't: {settings} credentials.dirs then names it, which doctor
# says (credential_override)
CREDENTIALS = {"dirs": ["~/.ssh", "~/.config/gh", "~/.aws", "~/.config/gcloud", "~/.kube"],
               "files": ["~/.docker/config.json", "~/.netrc", "~/.npmrc", "~/.git-credentials"]}
# what the user's shell and git run outside any sandbox (11-08 A1 point 3)
SHELL_FILES = ["~/.zshenv", "~/.zshrc", "~/.zprofile", "~/.zlogin", "~/.zlogout", "~/.bashrc", "~/.bash_profile",
               "~/.bash_login", "~/.bash_logout", "~/.profile"]
GIT_USER_DIRS, GIT_USER_FILES = ["~/.config/git"], ["~/.gitconfig"]
SERVICE_DIRS = ["~/Library/LaunchAgents", "~/.config/systemd/user"]
CLI_DIR = "~/.local/bin"   # install-cli's default folder (bin/agenthub)
DOMAINS = ["github.com", "api.github.com", "codeload.github.com", "objects.githubusercontent.com",
           "raw.githubusercontent.com", "pypi.org", "files.pythonhosted.org", "registry.npmjs.org"]


def tilde(p: pathlib.Path | str) -> str:
    s, h = str(p), str(HOME)
    return "~" + s[len(h):] if s == h or s.startswith(h + "/") else s


def project_paths(index: dict) -> dict[str, list[pathlib.Path]]:
    import registry
    out = {}
    for name, doc in index["projects"].items():
        if name == hubconf.hub_project():
            continue
        d = registry.dirs(doc)
        out[name] = [p for p in (d["workspace"], d["runtime"]) if p] + uv_roots(name, doc)
    return out


def uv_roots(name: str, doc: dict | None) -> list[pathlib.Path]:
    """A project's own uv cache, for one whose git goes through the platform (hubconf.uv_cache_root; git-broker.md
    step 4, the owner's "allow-uv-root"): written by its sandboxes, another project's folder to every other."""
    return [hubconf.uv_cache_root(name)] if git_platform(doc) else []


def secret_dirs() -> list[pathlib.Path]:
    """The folders holding the platform's credentials, all blocked: the current one (hubconf.secrets_dir()), plus the
    old pre-move location if it still exists and isn't the same one: the move only copies, and the old one is deleted
    only once confirmed fine (the 2026-10-26 instance-directory move), so meanwhile both hold real credentials."""
    cur = hubconf.secrets_dir()
    old = hubconf.legacy_secrets_dir()
    return [cur] + ([old] if old.exists() and old.resolve() != cur.resolve() else [])


def secret_paths(project: str, doc: dict) -> tuple[list[pathlib.Path], list[pathlib.Path]]:
    """(folders, files): the credentials a project's registry entry declares (secrets:), which none of its confined runs
    reads or writes (docs/design/project-agent-calls.md C). A relative path is taken under both its workspace and its
    runtime folder (a run works in either); ~/ and absolute ones as given; the platform's own (the hub, modules) through
    hubconf.path, as check-secrets reads them. A .env named with env_key is one file, kept whole. Not in policy(): a
    project's sessions and services read their own credentials."""
    import registry
    d = registry.dirs(doc)
    platform = project == hubconf.hub_project() or doc.get("type") == "module"
    bases = _uniq([d.get("workspace"), d.get("runtime")])
    folders, files = [], []
    for sec in doc.get("secrets") or []:
        raw = str((sec or {}).get("path") or "") if isinstance(sec, dict) else ""
        if not raw or not _secret_text(raw):   # the registry refuses such a path; never written into a rule
            continue
        places = [hubconf.path(raw)] if platform or raw.startswith(("~", "/")) else [b / raw for b in bases]
        for p in places:
            if p:
                (folders if p.is_dir() else files).append(p)
    return _uniq(folders), _uniq(files)


def secret_names(project: str, doc: dict) -> list[tuple[pathlib.Path, str]]:
    """(root, relative path): each relative secrets: path with the workspace and runtime folder it is under, to be denied
    at any depth below them too (a copy in a worktree, which a run started there reads): secret_paths names only the
    declared place."""
    import registry
    if project == hubconf.hub_project() or doc.get("type") == "module":
        return []
    d = registry.dirs(doc)
    out = []
    for sec in doc.get("secrets") or []:
        raw = str(sec.get("path") or "") if isinstance(sec, dict) else ""
        if raw and not raw.startswith(("~", "/")) and _secret_text(raw):
            out += [(b, raw.strip("/")) for b in _uniq([d.get("workspace"), d.get("runtime")])]
    return out


# Files that hold credentials by convention, whether or not anybody declared them: what no run whose prompt others can
# write reads (credential_names). Few and certain, since a deny can't be narrowed: names a project's source or notes would
# have (token, credential, password) aren't here, though check-secrets reminds the owner of those too. A name at any depth,
# and what is in a folder of that name; a path with a slash likewise. TOP: under the project's own folder only, since
# a source folder deeper down is called that. For runs with no shell: in a sandbox git itself couldn't read .git/config,
# nor a program its certificates (*.pem).
CREDENTIAL_NAMES = (".env*", "*.env", "*.pem", "*.key", "*.p12", "*.pfx", "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*", ".netrc",
                    ".npmrc", ".pypirc", ".git-credentials", ".secrets", ".git/config", ".git/config.worktree", ".git/credentials",
                    ".git/modules/**/config", ".git/worktrees/**/config.worktree")
CREDENTIAL_TOP = ("secrets", "data/secrets")


HUB_RUN = ".hub-run"   # the platform's request folder in a project's workspace and runtime folder (cap-runner.py)


def credential_names() -> tuple[tuple[str, ...], tuple[str, ...]]:
    """(at any depth, at the top of a folder the run works in): the neutral list; a runtime writes it in its own rules."""
    return CREDENTIAL_NAMES, CREDENTIAL_TOP


def _secret_text(raw: str) -> bool:
    """A secret's path holds nothing a deny rule would read as syntax (registry.SECRET_PATH, also checked there)."""
    import registry
    return bool(registry.SECRET_PATH.fullmatch(raw))


def memory_bare(name: str, doc: dict) -> pathlib.Path:
    return hubconf.path((doc.get("paths") or {}).get("memory_bare")) \
        or hubconf.p("git_origin", "~/git-origin") / f"{name}-memory.git"


def others_memory(name: str, doc: dict, index: dict) -> list[pathlib.Path]:
    """Every memory repo that isn't this project's: other projects' bare repos and copies (registered, whether they
    exist yet or not), plus whatever else is under git_origin (mirrors, the hub's bare repo, old ones) and
    memory_copies right now."""
    copies = hubconf.p("memory_copies", "~/.memory-copies")
    own = {memory_bare(name, doc), copies / name}
    out = [p for n, d in index["projects"].items() if n != name for p in (memory_bare(n, d), copies / n)]
    for root in (hubconf.p("git_origin", "~/git-origin"), copies):
        out += sorted(root.iterdir()) if root and root.is_dir() else []
    seen, res = set(), []
    for p in out:
        if p not in own and p not in seen:
            seen.add(p)
            res.append(p)
    return res


def protect() -> list[dict]:
    """The control files of every runtime that can name them and is protected (runtime_ports.protected_runtimes: the
    installed ones, docs/design/mailbox-runtimes.md A1, and those protected whatever is installed): the default runtime's
    first, as before; a runtime without the control port adds nothing (its hooks are never installed in a sandboxed
    project)."""
    import runtime_ports
    out = []
    for name in runtime_ports.protected_runtimes():
        try:
            rt = runtime_ports.load(name, ports=("control",))
        except runtime_ports.Unsupported:
            continue
        out += [x for x in ({"name": n, "tree": bool(t)} for n, t in rt.control_paths()) if x not in out]
    return out


def protect_roots() -> list[dict]:
    """Each protected runtime's own folder in a project (as protect), with the entries in it that stay writable
    ([{name, writable}]; the control port's optional control_root): nothing of the project's services or jobs creates or changes anything
    else under it (docs/design/runtime-versions.md section 7, V-M9)."""
    import runtime_ports
    out = []
    for name in runtime_ports.protected_runtimes():
        try:
            rt = runtime_ports.load(name, ports=("control",))
        except runtime_ports.Unsupported:
            continue
        fn = getattr(rt, "control_root", None)
        got = fn() if callable(fn) else None
        if got and (x := {"name": got[0], "writable": list(got[1])}) not in out:
            out.append(x)
    return out


def protect_folders() -> list[str]:
    """Each protected runtime's protected names that are folders (the control port's optional control_folders): where
    none is there, Linux makes an empty one before binding it read-only."""
    import runtime_ports
    out = []
    for name in runtime_ports.protected_runtimes():
        try:
            rt = runtime_ports.load(name, ports=("control",))
        except runtime_ports.Unsupported:
            continue
        fn = getattr(rt, "control_folders", None)
        out += [f for f in (fn() if callable(fn) else []) if f not in out]
    return out


def is_control(path: str, controls) -> bool:
    """A path (relative to a checkout) at or under one of these control names, at any depth."""
    p = "/" + path
    return any(p.endswith("/" + c) or f"/{c}/" in p + "/" for c in controls)


def protected_changes(paths) -> list[str]:
    """Of these paths (relative to a checkout), those a sandboxed project's own processes change none of, so a merge or
    rebase that would change one stops halfway from inside its sandbox. Said before anything moves (merge-branch):
    - in a runtime's own folder (protect_roots) outside the entries it names writable (its services by the macOS rule,
      its sessions by the denies on each entry present);
    - at or under a whole control name (protect, a tree entry) at any depth, nested ones included
      (every sandbox denies those wherever they are; docs/design/runtime-codex.md, Step 4 r2, review S2)."""
    roots = [{"name": r["name"].casefold(), "writable": r["writable"]} for r in protect_roots()]
    trees = [c["name"].casefold() for c in protect() if c["tree"]]
    out = []
    for path in paths:
        p = path.casefold()   # a volume that opens any case as the name checks it out as the platform's file
        parts = pathlib.PurePosixPath(p).parts
        if any(len(parts) > 1 and parts[0] == r["name"] and parts[1] not in r["writable"] for r in roots) \
                or is_control(p, trees):
            out.append(path)
    return out


def cache_env(ws: pathlib.Path | None, doc: dict | None = None) -> dict[str, str]:
    """The tool caches of a project's sandboxes, in its platform folder (platform_dir: the workspace's; worktrees share
    it). doc: the project's registry entry (with its name), which says where that folder is; for a project whose git
    goes through the platform uv's is its own root outside it (uv_roots: uv's cache writes a .git marker)."""
    if not ws:
        return {}
    env = {k: str(platform_dir(ws, doc) / "cache" / v) for k, v in CACHE_ENV.items()}
    if git_platform(doc) and (doc or {}).get("name"):
        env["UV_CACHE_DIR"] = str(hubconf.uv_cache_root(doc["name"]))
    return env


def pre_commit_env(ws, doc: dict | None) -> dict[str, str]:
    """PRE_COMMIT_HOME for a project whose git goes through the platform: <workspace>/.brunna/pre-commit/, outside every
    .git, so the framework's hook repos are scratch repos the broker makes and serves (docs/design/git-broker.md, "Step
    3, the pre-commit framework's own repos"). The platform folder's current spelling always, as platform_dir says
    (never chosen by what exists, which the project could make first). Only in policy()'s env: cache_env, which the
    test runner and the runner's capabilities read too, stays as it is."""
    if not ws or not git_platform(doc):
        return {}
    return {"PRE_COMMIT_HOME": str(platform_dir(ws, doc) / "pre-commit")}


def platform_dir(top, doc: dict | None, git_dir=None) -> pathlib.Path:
    """The platform's own folder for the repo or worktree checked out at top: a sandboxed project's outbox and mail view,
    who's requests, its tool caches, the test runner's store, logs and output, merge-branch's dry run.
    - For a project whose git goes through the platform (git_platform): <top>/.brunna/, the current spelling always,
      never chosen by what exists (the folder is the project's to write: it could make the other spelling, or a link,
      first), so none of its sandboxes writes a git dir (docs/design/git-broker.md, step 4; step 5's op lock);
    - for every other project, as before: <git_dir>/<platform>/ (.git/brunna/ or .git/agent-hub/), git_dir being
      <top>/.git when not given.
    doc: the project's registry entry (project_at finds it by a folder)."""
    if git_platform(doc):
        return pathlib.Path(top) / f".{names.current('product')}"
    return names.repo_dir(pathlib.Path(git_dir) if git_dir is not None else pathlib.Path(top) / ".git")


def project_at(folder) -> dict | None:
    """The registry entry of the project whose workspace holds folder (the nearest; its worktrees under it included), by
    path only, never git; None outside every project. Its name is in it. On a tie the project with a switch record wins
    (docs/design/git-broker.md, "Switch state", r5): an entry overlapping a recorded folder is published with no
    paths, and two recorded ones overlapping are both fenced."""
    real = pathlib.Path(folder).resolve()
    best = None
    for name, doc in hubconf.projects().items():
        ws = hubconf.path((doc.get("paths") or {}).get("workspace"))
        ws = ws.resolve() if ws else None
        rank = (len(ws.parts), isinstance(doc.get("switch"), dict)) if ws else None
        if ws and real.is_relative_to(ws) and (best is None or rank > best[1]):
            best = ({**doc, "name": name}, rank)
    return best[0] if best else None


# ---------- the git fence (docs/design/git-broker.md, "The fence"; r2 B2) ----------
# For a project whose git goes through the platform, no sandbox of it writes a git dir, at any depth, anywhere it may
# write: what git dirs are found by can't be made either. Names, matched as the volume resolves them (a folded spelling
# is the same entry), anywhere, not only in its folders: a tree built where it may write (the temp area) and moved in is
# checked only at the rename's two ends, so it must be refused where it was built.
GIT_FENCE_NAMES = (".git",)      # the entry and everything below it
GIT_FENCE_FILES = ("HEAD",)      # any entry but a folder (r2 B2: a folder named HEAD is ordinary)
# the one exception, in the project's own uv root, for services, jobs and the uv capability's runs (the fence doc
# measured it): the folders on the way stay pinned so the bucket holding it can't be moved out. Sessions never write the
# root (the owner's "uv-via-runner", 12-04)
GIT_FENCE_MARKERS = (("UV_CACHE_DIR", "sdists-v*/.git"),)


def git_platform(doc: dict | None) -> bool:
    """The project's git goes through the platform (the registry's enforce.git: platform; an owner-only field). Only
    with enforce.sandbox: without a sandbox there is nothing to render it into."""
    enf = (doc or {}).get("enforce") or {}
    return enf.get("sandbox") is True and enf.get("git") == "platform"


def git_fence(doc: dict, roots) -> dict | None:
    """What every sandbox of a project whose git goes through the platform denies (None when it doesn't):
    names      every entry of these names, and everything below it, wherever it is
    files      every entry of these names that isn't a folder, wherever it is
    platform_dir  <workspace>/.brunna/ (platform_dir): its outbox, tool caches, the test runner's store; an ordinary
               folder of the workspace. Nothing below a .git is writable (step 4 moved the platform's folder out of it)
    uv_root    the project's uv root (uv_roots): written by its services, jobs and the uv capability's runs, never by its
               sessions; pinned as an entry (not made, removed, renamed or replaced from inside) and refused as a link
    markers    [{base, root, glob}]: the exact exception in that root: uv's .git marker. Each a single file (glob's * =
               one name's part); base: the folder the renderer resolves (the root), every folder from there down to the
               file's own folder pinned as an entry (not removed, renamed or made a link)
    The paths are as configured; a renderer resolves them as it matches them."""
    if not git_platform(doc):
        return None
    ws = next((pathlib.Path(r) for r in roots if r), None)
    own = platform_dir(ws, doc) if ws else None
    uv = uv_roots(doc.get("name") or "", doc) if doc.get("name") else []
    markers = [{"base": str(u), "root": str(u), "glob": glob} for u in uv for _var, glob in GIT_FENCE_MARKERS]
    return {"names": list(GIT_FENCE_NAMES), "files": list(GIT_FENCE_FILES), "platform_dir": str(own) if own else None,
            "uv_root": str(uv[0]) if uv else None, "markers": markers}


# capabilities a project has by what it is, not by enforce.capabilities: a switched-on project's uv runs through the
# runner (docs/design/git-broker.md step 4, the owner's "uv-via-runner"), since no session of it may write the uv root
UV_CAPABILITY = "uv"


def implied_capabilities(doc: dict | None) -> list[str]:
    return [UV_CAPABILITY] if git_platform(doc) else []


def runner_capability(name: str, doc: dict | None, cap: str) -> dict | None:
    """What an implied capability's runs get (neutral; each isolation adapter renders it, or says Unsupported):
    program   the program argv[0] names by its bare name; the runner execs this path. It is a program that runs others
              (uv run, build backends): what it runs is bounded by the rest, never by this
    write     folders it writes beyond the project folder and its temp (each the platform's, never a link; pinned)
    env       variables its runs get, beside the runner's own (uv's cache env, as the session's: policy.cache_env)
    network   {"proxy": key}: outbound only through the platform's allowlisting proxy (bin/service-proxy.py, the socket
              keyed so), whose allowlist is the project's session domains (DOMAINS and its registry network); none
              while the proxy has no socket for it
    None for anything else."""
    if cap != UV_CAPABILITY or cap not in implied_capabilities(doc) or (doc or {}).get("_roster"):
        return None   # an entry read line by line (hubconf.roster_projects): none is given from it
    import registry
    root = hubconf.uv_cache_root(name)
    ws = registry.dirs({**(doc or {}), "name": name})["workspace"]
    env = {k: v for k, v in cache_env(ws, {**(doc or {}), "name": name}).items() if k.startswith("UV_")} | SANDBOX_ENV
    return {"program": str(uv_program()), "write": [str(root)], "env": env,
            "network": {"proxy": runner_proxy_key(name, cap)}}


def runner_proxy(pol: dict, cap: str) -> dict:
    """{port, token} of the proxy socket for this capability's runs (runner_capability network), or {} when the proxy
    has none for it: then no network at all."""
    import installed_services
    key = (((pol.get("runner_caps") or {}).get(cap) or {}).get("network") or {}).get("proxy")
    return (installed_services.proxy_endpoint(key, "run") or {}) if key else {}


def runner_proxy_key(name: str, cap: str) -> str:
    """The service proxy's socket for a project's capability runs: <cap>.<project>, a name no installed service can
    have (theirs have no dot)."""
    return f"{cap}.{name}"


def runner_allowlists() -> dict[str, list[str]]:
    """{proxy key: allowed domains} for every implied capability that reaches the network: what the project's sessions
    may reach (DOMAINS and its registry network), so its runs reach no more."""
    out = {}
    for name, doc in sorted((hubconf.projects() or {}).items()):
        for cap in implied_capabilities({**doc, "name": name}):
            out[runner_proxy_key(name, cap)] = sorted({*DOMAINS, *(doc.get("network") or [])})
    return out


def uv_program() -> pathlib.Path:
    """The uv the runner runs: on PATH, else in the owner's ~/.local/bin (setup-python's place), found from the account,
    never a process's HOME (a throwaway world's has none)."""
    import pwd
    import shutil
    found = shutil.which("uv", path=f"{os.environ.get('PATH', '')}:{hubconf.LAUNCHD_PATH}")
    return pathlib.Path(found) if found else pathlib.Path(pwd.getpwuid(os.getuid()).pw_dir) / ".local" / "bin" / "uv"


def git_broker_dir(name: str, state: pathlib.Path | None = None) -> pathlib.Path:
    """<state>/git-broker/<project>: the broker's folder for a project (its sockets, its records, brunna push's owned
    bare repo); hubconf.STATE by default, taken at call time."""
    return pathlib.Path(state or hubconf.STATE) / "git-broker" / name


def git_broker(doc: dict | None, name: str, state: pathlib.Path | None = None) -> dict | None:
    """Where a project whose git goes through the platform reaches the git broker (docs/design/git-broker.md, "Step 2
    build list", slice a); None when it doesn't (git_platform). state: the platform state the broker runs in
    (hubconf.STATE by default):
    root        the broker's folder, every project's sockets in it (no sandbox of a project reaches any but its own
                service socket)
    dir         this project's folder in it
    session     the socket its sessions use (step 4 renders it into each runtime)
    service     the socket its services and command jobs use (r3 S-d: the broker refuses pushes there)
    nonce_dir   <workspace>/.hub-run/git/: where a caller proves the project, one file per connection
    wrapper_dir the folder holding only the platform's `git`, first on PATH for its services and jobs"""
    if not git_platform(doc):
        return None
    import registry
    d = git_broker_dir(name, state)
    ws = registry.dirs({**(doc or {}), "name": name})["workspace"]
    return {"root": str(d.parent), "dir": str(d), "session": str(d / "session"),
            "service": str(d / "service"), "nonce_dir": str(pathlib.Path(ws) / ".hub-run" / "git") if ws else None,
            "wrapper_dir": str(hubconf.ROOT / "bin" / "git-wrapper")}


def session_git(pol: dict) -> dict | None:
    """For a project whose git goes through the platform (policy git_fence), where its sessions reach the git broker
    (docs/design/git-broker.md, step 4): {"wrapper_dir": the folder holding only the platform's `git`, "socket": the
    broker's session socket, "spellings": that socket as named and as it resolves}. None for any other project, and
    where the broker can't run on this machine (git_broker.unsupported: Linux's Landlock): those sessions keep the real
    git, which the fence refuses at every write. Any runtime's sessions; each adapter renders it in its own syntax."""
    gb = pol.get("git_broker")
    if not pol.get("git_fence") or not gb:
        return None
    import git_broker
    if git_broker.unsupported():
        return None
    sock = str(gb["session"])
    return {"wrapper_dir": str(gb["wrapper_dir"]), "socket": sock,
            "spellings": list(dict.fromkeys([sock, os.path.realpath(sock)]))}


def uv_wrapper(pol: dict | None = None) -> str:
    """The folder holding only the platform's `uv`, which runs uv through the capability runner (the owner's
    "uv-via-runner", docs/design/git-broker.md step 4). Raises Unsupported when this machine's runner can't run the uv
    capability for the project (isolation.cap_refusal: on Linux, every job of a project whose git goes through the
    platform)."""
    import isolation
    import runtime_ports
    if pol is not None and (why := isolation.cap_refusal("uv", pol)):
        raise runtime_ports.Unsupported(f"uv through the platform's runner isn't available here: {why}")
    return str(hubconf.ROOT / "bin" / "uv-wrapper")


def session_shell() -> pathlib.Path:
    """The folder holding the shells' startup files a switched-on project's sessions may be pointed at (a runtime whose
    tool shells run the user's startup files, which put a real git or uv first again: Codex's, docs/design/git-broker.md
    "Step 4, Codex", the owner's decision 2): each sources the user's own, then puts the folders named git-wrapper and
    uv-wrapper already on PATH first. In the hub, which no sandbox writes."""
    return hubconf.ROOT / "bin" / "session-shell"


def session_path(pol: dict) -> str | None:
    """A switched-on project's sessions' PATH, whole: the platform's `git` (session_git) first, then its `uv`
    (uv_wrapper), then the platform's PATH. Each wrapper only where this machine serves it, whatever the other does.
    Whole, never put before the session's own PATH: a tool may not expand $PATH in a value it sets (its adapter says
    which do), and a shell startup file that puts a real git or uv first again fails closed (the fence refuses their
    writes). None for any other project, and where neither wrapper is served (its PATH is then the
    tool's own, as before)."""
    import runtime_ports
    if not pol.get("git_fence"):
        return None
    parts = []
    if (git := session_git(pol)):
        parts.append(git["wrapper_dir"])
    try:
        parts.append(uv_wrapper(pol))
    except runtime_ports.Unsupported:   # the settings report says why (render-project-settings)
        pass
    return ":".join([*parts, hubconf.LAUNCHD_PATH, "/usr/sbin", "/sbin"]) if parts else None


def push_request_dir(name: str) -> pathlib.Path:
    """<push_dir>/<project>: the project's session request folder (docs/design/platform-push.md, "Who may request"), made
    by the platform (render-project-settings, take-in); only its sessions write it (session_write)."""
    return hubconf.push_dir() / name


def session_write(name: str, doc: dict | None) -> list[pathlib.Path]:
    """What only a sandboxed project's sessions may write beyond write (policy session_write): its push request folder.
    Never in its services', jobs', cap-run's, leases' or platform runs' sandboxes: a runtime adapter renders it only into
    the session settings (render-project-settings), and a runtime that can't says so (runtime_ports session_write)."""
    return [push_request_dir(name)] if mail_outbox(doc) else []


def mail_outbox(doc: dict | None) -> bool:
    """Whether a project's letters go through its outbox instead of the bus (docs/design/bus-sender.md): its sessions
    are sandboxed (enforce.sandbox, as render-project-settings decides it; the services-only exemption doesn't change
    it), so the bus file is in none of its sandboxes and the platform takes its letters from its own folder."""
    return bool(doc) and (doc.get("enforce") or {}).get("sandbox") is True


def beside(base: pathlib.Path, keeps) -> list[pathlib.Path]:
    """What is in base apart from keeps (resolved paths), level by level down to each: a deny on base that leaves keeps
    alone, written without an allow inside a deny. Only entries that exist now are listed (named under base as given)."""
    import os
    base = pathlib.Path(base)
    real = pathlib.Path(os.path.realpath(base))
    keeps = [k for k in keeps if real in k.parents]
    try:
        entries = sorted(os.listdir(base))
    except OSError:
        return []
    out = []
    for e in entries:
        if any(k == real / e for k in keeps):
            continue
        inner = [k for k in keeps if real / e in k.parents]
        out += beside(base / e, inner) if inner else [base / e]
    return out


def write_except(deny_write: list, keep: pathlib.Path) -> list[pathlib.Path]:
    """deny_write with one directory left writable (an unattended job's own state folder, its run's working directory):
    a runtime's deny can't be narrowed by an allow, so a denied place that holds keep is replaced by what sits beside the
    path down to keep, level by level (11-02: the whole hub denied a job writing its own state file). Only entries that
    exist are listed; anything else under the hub stays outside the job's allow rules."""
    keep, out = pathlib.Path(keep).resolve(), []
    for d in map(pathlib.Path, deny_write):
        base = d.resolve()
        out += beside(base, [keep]) if base in keep.parents else [d]
    return out


def toolchain(python: str | None = None) -> dict:
    """What a confined run needs to run the platform's Python, as neutral reads and environment (a branch call's run,
    docs/design/delegated-branches.md D2; its test profile, D4): {"reads": [folders, read-only], "env": {the platform's
    Python variable (names PYTHON), PYTHONPATH, PATH}}. The interpreter is named by its real path, with the venv's packages on PYTHONPATH: a sandbox
    checks every path a link passes through, and the venv's link chain doesn't pass one that denies the home folder
    (measured 12-14). Each hop of that chain is read too. PATH is the interpreter's folder and the system's."""
    import sysconfig
    exe = pathlib.Path(python or sys.executable)
    prefix = pathlib.Path(sys.prefix if python is None else exe.parent.parent)
    reads, p = [prefix], exe
    for _hop in range(10):   # every hop of the link chain
        if not p.is_symlink():
            break
        p = p.parent / os.readlink(p)
        reads.append(p.parent.parent if p.parent.name == "bin" else p.parent)
    real = pathlib.Path(os.path.realpath(exe))
    reads.append(real.parent.parent)
    site = sysconfig.get_paths(vars={"base": str(prefix), "platbase": str(prefix)})["purelib"]
    env = names.env_set({"PYTHONPATH": site, "PATH": f"{real.parent}:/usr/bin:/bin"}, "PYTHON", str(real))
    return {"reads": [pathlib.Path(r) for r in dict.fromkeys(str(r) for r in reads)], "env": env}


SETUP_DIR, SETUP_VENV, SETUP_SHIM = "setup", "venv", "shim"   # in a run's temp folder: its copy of the project's packages, and what uv builds of it


def setup_env(env: dict, tmp, built: bool = False) -> dict:
    """env of a run (a branch call's agent, its baseline, its tests) that was lent the project's packages
    (bin/delegate_setup.py): its copy's uv first on PATH, every cache in the copy, offline, the lock file held to the
    project's own declaration (UV_LOCKED: a changed one fails instead of running the old packages), the environment
    built in the temp folder. Without a copy there, env as it is. PYTHONPATH goes: the platform's own packages are not
    the project's. built: for the agent's shell, whose profile uv itself can't run in (it asks for each folder above the
    interpreter, and that profile refuses them): the environment the platform built there already, and a uv that only runs
    commands in it (delegate_setup.ready)."""
    copy = pathlib.Path(tmp) / SETUP_DIR
    if copy.is_symlink() or not copy.is_dir():
        return env
    out = {k: v for k, v in env.items() if k != "PYTHONPATH"}
    if built:
        venv = pathlib.Path(tmp) / SETUP_VENV
        return {**out, "PATH": f"{copy / SETUP_SHIM}:{venv / 'bin'}:{env['PATH']}", "VIRTUAL_ENV": str(venv)}
    return {**out, "PATH": f"{copy / 'bin'}:{env['PATH']}", **{k: str(copy / v) for k, v in CACHE_ENV.items()},
            "UV_OFFLINE": "1", "UV_LOCKED": "1", "UV_PYTHON_PREFERENCE": "only-managed",
            "UV_PROJECT_ENVIRONMENT": str(pathlib.Path(tmp) / SETUP_VENV)}


def test_profile(export, tmp, harness=(), writes=(), index: dict | None = None, built: bool = False) -> dict:
    """The profile a branch call's tests run under (docs/design/delegated-branches.md D4), neutral: they run code no one
    has read yet. Writes only its temp folder beside the test export (never the shared temp areas) and the folders of the
    export a tier declares it writes (writes: paths inside it, which hold no file of the commit: the caller checks); the
    export itself read-only, so no test rewrites another's file or the harness before it runs; the harness files
    (paths inside the export) never written either; reads isolated as a sandboxed project's are, and every project's folders
    denied too, this project's included (its checkout, its runtime folder, its memory); the platform's Python and
    packages read-only (toolchain); loopback only: bind and connect on 127.0.0.1, nothing else, no name lookup.
    built: as setup_env's.
    {"write", "harness", "read", "other_projects", "credentials", "credential_files", "deny_read", "platform_state",
    "network": "loopback", "env"}; each adapter renders it (isolation.test_render), or refuses it saying why."""
    export, tmp = pathlib.Path(export), pathlib.Path(tmp)
    index = index if index is not None else {"projects": hubconf.projects()}
    cred_dirs, cred_files = credentials()
    tools = toolchain()
    everyone = [p for ps in project_paths(index).values() for p in ps]
    memory = [hubconf.p("git_origin", "~/git-origin"), hubconf.p("memory_copies", "~/.memory-copies")]
    # the venv's own interpreter, as the test runner gives a tier (bin/test-runner.py base_env): its tools (ruff) sit beside
    # it, and the processes tests start, which drop PYTHONPATH, still find its packages. This profile doesn't deny the
    # home folder as a whole, so its link chain resolves (toolchain's real path is for a run's profile, which does)
    # PATH as the test runner gives a tier (bin/test-runner.py base_env: uv's folder, the platform's PATH, the system's
    # admin tools), so a tier finds the same git and tools here; the tool caches in its temp folder, empty: the project's
    # own are in its folders, which this profile denies
    venv = pathlib.Path(sys.executable)
    import shutil
    uv = shutil.which("uv", path=f"{os.environ.get('PATH', '')}:{hubconf.LAUNCHD_PATH}")
    path = ":".join([str(venv.parent), *([str(pathlib.Path(uv).parent)] if uv else []), hubconf.LAUNCHD_PATH,
                     "/usr/sbin", "/sbin", tools["env"]["PATH"]])
    env = names.env_set({"PATH": path, "TMPDIR": str(tmp), "HOME": str(tmp / "home"),
                         **{k: str(tmp / "cache" / v) for k, v in CACHE_ENV.items()}}, "PYTHON", str(venv))
    env = setup_env(env, tmp, built)
    return {"write": [tmp, *(export / w for w in writes)], "harness": [export / h for h in harness],
            "read": [*tools["reads"], export],
            # project_paths leaves the hub's own entry out: the running platform's checkout is denied here too
            "other_projects": _uniq([*everyone, hubconf.ROOT, *[m for m in memory if m]]),
            "credentials": cred_dirs, "credential_files": cred_files, "deny_read": [*secret_dirs()],
            "platform_state": [hubconf.STATE, hubconf.config_dir(), hubconf.data_dir(), hubconf.BUS_DIR],
            "network": "loopback", "env": env}


def command_profile(export, tmp, index: dict | None = None) -> dict:
    """The profile of a shell line the platform runs for a branch call's agent (bin/export_server.py): the test profile, but
    the whole export is written, except git's own files at any depth in it (no_git, as D2's), and there is no network at
    all, loopback included (unix sockets in its own folders, as the tests)."""
    export = pathlib.Path(export)
    return {**test_profile(export, tmp, writes=(".",), index=index, built=True), "network": "none", "no_git": [export]}


def agent_wall(exe, home, state, work, sock, port: int, relay) -> dict:
    """The profile around a coding agent whose tools are the platform's (docs/design/runtime-antigravity.md A3), neutral and
    deny-default: it reads the system, its binary, its home, its work folder and what the relay needs; writes state, the one folder
    of its home a run needs, and its temp folder, neither of which it can move or replace by a link (the next run would follow it);
    starts itself and the platform's Python; and connects to one loopback port (the allowlisting proxy) and one unix socket
    (the relay's). work: {"cwd", "tmp"}."""
    tools = toolchain()
    py = pathlib.Path(names.env("PYTHON", environ=tools["env"]))
    return {"exec": [exe, py], "read": [home, work["cwd"], work["tmp"], py.parent.parent], "read_files": [exe, relay],
            "write": [state, work["tmp"]], "port": int(port), "socket": sock}


def notes_dir(project: str) -> pathlib.Path | None:
    """Where a project's memory notes are, by absolute path: what a mailbox handler or a fork may write, wherever it runs
    (the hub's are in its main checkout, not committed: memory: false). None when it has none, or when the folder is a
    link: a project's links don't decide what the platform's runs may write."""
    ws = hubconf.MAIN if project == hubconf.hub_project() else hubconf.workspace(project)
    if not ws:
        return None
    mem = ws / ".agent-memory"
    if mem.is_symlink() or not mem.is_dir() or (mem / "memory").is_symlink():
        return None
    return mem.resolve() / "memory"


def run_roots(project: str) -> list[pathlib.Path]:
    """Where a confined run of this project may follow a link to: its workspace, its runtime folder and the folder its
    notes are in (the .agent-memory a worktree's link leads to; resolved; a folder the registry doesn't give is left
    out), and what the owner let it write beyond them (allow_write, owner-only). The hub's own runs: its main checkout
    too, whose worktrees its forks run in. Not hubconf.project_roots (where projects live)."""
    import registry
    doc = registry.refresh()["projects"].get(project) or {}
    d = registry.dirs(doc) if doc else {}
    notes = notes_dir(project)
    extra = [hubconf.path(p) for p in doc.get("allow_write") or []]
    if project == hubconf.hub_project():
        extra.append(hubconf.MAIN)
    return [p.resolve() for p in (d.get("workspace"), d.get("runtime"), notes.parent if notes else None, *extra) if p]


def run_state_denied(project: str, keep: pathlib.Path | None = None) -> list[pathlib.Path]:
    """What a confined run of the hub may not read: its working directory is the hub root, where other projects' runs left
    fork logs and reports, and it could quote them to a sandboxed sender. keep: the run's own job folder. Other projects'
    runs have no such place in their working directory."""
    if project != hubconf.hub_project():
        return []
    places = [hubconf.STATE, hubconf.LOGS]
    return write_except(places, keep) if keep else places


def readable() -> list[pathlib.Path]:
    """policy.read: the platform state sandboxed code reads (the platform CLI inside a session, service or job), kept out
    of .state so that .state can be denied whole (docs/design/capabilities.md 11-08, A1 point 1)."""
    return [hubconf.shared()]


def _uniq(paths) -> list[pathlib.Path]:
    return list(dict.fromkeys(p for p in paths if p))


def platform_state(project: str, keep=()) -> list[pathlib.Path]:
    """What no sandboxed project reads of the hub's (policy platform_state): .state, .logs, the data dir, the evals dir (its
    configured path: evals_dir() would make it), each whole. keep: a confined job's own folder (in .state/agent-jobs) and
    the notes it writes: a folder holding one is listed beside it instead (beside), only in that run's settings. One that
    is or holds the hub root is left out (the old layout's data dir is the hub root). The hub's own sessions and leases
    read its state; its confined runs hide .state and .logs already (run_state_denied)."""
    import os
    if project == hubconf.hub_project():
        return []
    # a throwaway state (an override, a test's) holds its shared part inside it: left out the same way
    keeps = [pathlib.Path(os.path.realpath(k)) for k in [*keep, *readable()] if k]
    hub = {pathlib.Path(os.path.realpath(r)) for r in (hubconf.ROOT, hubconf.MAIN)}
    out = []
    for d in (hubconf.STATE, hubconf.LOGS, hubconf.data_dir(), hubconf.evals_path()):
        r = pathlib.Path(os.path.realpath(d)) if d else None
        if not r or any(h == r or r in h.parents for h in hub):
            continue
        out += beside(d, keeps) if any(r in k.parents for k in keeps) else [d]
    return _uniq(out)


def credentials() -> tuple[list[pathlib.Path], list[pathlib.Path]]:
    """(dirs, files): {settings}'s credentials, CREDENTIALS, and the installed runtimes' own (runtime_ports)."""
    import runtime_ports
    rt_dirs, rt_files = runtime_ports.credential_paths()
    dirs = [*hubconf.get("credentials.dirs", []), *CREDENTIALS["dirs"], *rt_dirs]
    files = [*hubconf.get("credentials.files", []), *CREDENTIALS["files"], *rt_files]
    return _uniq(map(hubconf.path, dirs)), _uniq(map(hubconf.path, files))


def platform_python() -> list[pathlib.Path]:
    """The platform's Python, found the way bin/py finds it (names.env("PYTHON"), else ~/.local/share/<share_dir>/python),
    every spelling's share folder whole, and the interpreter its pyvenv.cfg names (whose lib is on every platform
    script's path; sys.base_prefix when the file can't be read)."""
    import names
    share = [HOME / ".local" / "share" / n for n in names.all("share_dir")]
    py = names.env("PYTHON")
    found = [s / "python" for s in share if (s / "python" / "pyvenv.cfg").exists()]
    venv = pathlib.Path(py).parent.parent if py else (found or [share[0] / "python"])[0]
    interp = pathlib.Path(sys.base_prefix)
    try:
        for line in (venv / "pyvenv.cfg").read_text().splitlines():
            k, _sep, v = line.partition("=")
            if k.strip() == "home" and v.strip():
                interp = pathlib.Path(v.strip()).parent
    except OSError:
        pass
    return _uniq([*share, venv, interp])


def cli_dirs() -> list[pathlib.Path]:
    """The folder install-cli writes the wrapper to (by default CLI_DIR), whole: a new program there shadows the user's;
    and wherever the wrapper on PATH is."""
    out = [hubconf.path(CLI_DIR)]
    try:
        import upgrade
        w = upgrade.cli_wrapper()
    except Exception:   # noqa: BLE001 (no wrapper found is no reason to fail the policy)
        w = None
    return _uniq([*out, *([w.parent] if w else [])])


def uv_files() -> list[pathlib.Path]:
    """uv itself, as setup-python finds it (on PATH, else ~/.local/bin/uv)."""
    import shutil
    return [pathlib.Path(shutil.which("uv") or HOME / ".local" / "bin" / "uv")]


def instance_dirs() -> list[pathlib.Path]:
    """The instance dir (config, data, secrets), and each of the three that an override puts elsewhere."""
    home = hubconf.instance_home()
    parts = [hubconf.config_dir(), hubconf.data_dir(), hubconf.secrets_dir()]
    return _uniq([home, *[p for p in parts if not home or home not in p.parents]])


class RosterOnly(ValueError):
    """The entry is only what hubconf.roster_projects() read line by line from the registry file (marked _roster: the
    index couldn't be read). No sandbox or policy is built from it: its network, allow_write, services and the rest
    aren't in it, so the fence would be the wrong one."""


def refuse_roster(name: str, doc: dict | None) -> None:
    """Raises RosterOnly for an entry read line by line (hubconf.roster_projects)."""
    if (doc or {}).get("_roster"):
        raise RosterOnly(_("{project}: the registry index can't be read, so its sandbox isn't built from what its file "
                           "says line by line; nothing of it runs until the index is back (registry.py check)",
                           project=name))


def policy(name: str, doc: dict, index: dict) -> dict:
    refuse_roster(name, doc)
    import registry
    d = registry.dirs(doc)
    outbox = mail_outbox(doc)
    others = [p for n, ps in project_paths(index).items() if n != name for p in ps]
    # other sandboxed projects' push request folders, as their other folders (docs/design/platform-push.md, "Who may
    # request"); only a sandboxed project has one
    others += [push_request_dir(n) for n, d in sorted(index["projects"].items())
               if n != name and n != hubconf.hub_project() and mail_outbox(d)]
    copies = hubconf.p("memory_copies", "~/.memory-copies")
    cred_dirs, cred_files = credentials()
    import runtime_ports
    user_dirs, user_files = runtime_ports.user_controls()   # what each agent loads for every session of the user's
    return {
        "workspace": d["workspace"],
        "write": ([tilde(d["runtime"])] if d["runtime"] else []) + ([] if outbox else [tilde(hubconf.BUS_DIR)])
                 + list(doc.get("allow_write") or []),
        "env": {**SANDBOX_ENV, **cache_env(d["workspace"], {**doc, "name": name}), **pre_commit_env(d["workspace"], doc)},
        "protect": protect(),
        "protect_roots": protect_roots(),
        "protect_folders": protect_folders(),
        "other_projects": others + others_memory(name, doc, index),
        "deny_write": _uniq([hubconf.ROOT, hubconf.p("git_origin"), copies, *instance_dirs(),
                             *([hubconf.BUS_DIR] if outbox else []), *platform_python(),
                             *cli_dirs(), hubconf.nvm_dir(), *map(hubconf.path, GIT_USER_DIRS + SERVICE_DIRS),
                             *map(pathlib.Path, user_dirs)]),
        "deny_write_files": _uniq([*uv_files(), *map(hubconf.path, SHELL_FILES + GIT_USER_FILES),
                                   *map(pathlib.Path, user_files)]),
        "deny_read": [copies / "*" / "memory", *secret_dirs(), *([hubconf.BUS_DIR] if outbox else [])],
        "credentials": cred_dirs,
        "credential_files": cred_files,
        "platform_state": platform_state(name),
        # the registry index; the machine's worker slots (bin/test-runner.py: locked read-only, created by the platform);
        # the renames record (a letter to a renamed project's old name)
        "read": readable(),
        "network": DOMAINS + list(doc.get("network") or []),
        "local_bind": True,
        "platform_commands": [hubconf.ROOT / "bin" / "hubbus", hubconf.ROOT / "bin" / "merge-branch"],
        "platform_cli": platform_cli(),
        "capabilities": list((doc.get("enforce") or {}).get("capabilities") or []),
        "git_fence": git_fence({**doc, "name": name}, [d["workspace"], d["runtime"]]),
        "git_broker": git_broker(doc, name),
        # only a project that has one (docs/design/git-broker.md step 4: a switched-on project's uv)
        **({"runner_caps": {c: runner_capability(name, doc, c) for c in implied_capabilities(doc)}}
           if implied_capabilities(doc) else {}),
        "session_write": session_write(name, doc),
    }


# The platform commands a project's session uses (agenthub on PATH; the same list as bin/agenthub's
# SESSION_COMMANDS): permissions let only these subcommands through, not agenthub's admin commands (config apply,
# onboard…)
MAIL_SUBCOMMANDS = ("send", "inbox", "show", "ack", "done", "thread", "open-questions", "review")
# pass: a session's word, never a mailbox agent's (not in MAIL_SUBCOMMANDS; a confined run has no mail command at all)
# manifest: a session reads its own project's registry entry (hubbus cmd_manifest), read-only
# push: a session asks the platform to push (docs/design/platform-push.md); the command still runs in its sandbox
# rules: a procedure of the platform's rules, from its templates only (bin/rules.py, docs/design/rules-on-demand.md)
# todo: the project's own to-dos, closed through its memory note (bin/todo.py)
# runs: when the project's own scheduled jobs ran and what they printed (bin/job_runs.py)
# who: which projects likely know about a question, and this project's card (bin/who.py, docs/design/who-to-ask.md)
SESSION_SUBCOMMANDS = (*MAIL_SUBCOMMANDS, "pass", "manifest", "who", "rules", "todo", "runs", "quiet", "merge-branch", "test", "cap-run", "complete", "agent", "pdf", "push",
                       "service run")   # a service's CLI (docs/design/service-ecosystem.md, step 5); add/remove stay the owner's


def platform_cli() -> list[str]:
    """The platform's commands a sandboxed project's sessions run (a confined run has none: its mail is the platform's
    tools, docs/design/confined-mail-tools.md)."""
    # both names of the CLI (docs/design/rename-brunna.md): rules files written by either release name one of them
    return [f"{cli} {c}" for cli in names.all("cli") for c in SESSION_SUBCOMMANDS]


# ---------- the environment's tool servers in an unattended run (docs/design/evaluators.md step 0) ----------
# A judgment point declaring `tool_servers: allowed_only`: when its run loads the tool servers configured in its
# environment (a registry job's connectors: true needs the account's connectors, so it can't be held to the platform's
# own servers), every server it would load whose tools its allow list doesn't name is denied, all of its tools.
# What it would load is found by the runtime for that very run (the user's, the project's, plugins' and the account's
# servers), never kept by hand: a server added tomorrow is denied tomorrow. When the runtime can't tell, the run
# doesn't happen (llm.py).

def tool_server_denials(loaded, named) -> list[str]:
    """loaded: the servers this run would load from its environment; named: the servers its allow list names a tool
    of (both in the runtime's own server ids) → the servers to deny whole."""
    named = set(named)
    return sorted({s for s in loaded if s not in named})


def for_project(name: str) -> dict:
    import registry
    index = registry.refresh()
    return policy(name, index["projects"][name], index)


# ---------- which actions need a person to approve (approvals; docs/design/lease-contract-neutral.md) ----------
# Rule values:
#   allow       let through directly      deny        reject directly (no asking)
#   ask         ask the owner (phone); "allow for this whole lease" is possible
#   ask_once    ask the owner, every time ("allow for this whole lease" only counts for this once)
#   inside      let through inside the project folder, reject outside (no asking; paths are resolved to real paths
#               first)
#   listed      open_web domains in web_allowed are let through, others ask; no_session_domains may not be "allowed
#               for this whole lease"
# The work mode decided by the owner on 10-25: writing files inside the folder isn't asked, commands are asked every
# time. unattended: an agent run the platform started with nobody to ask (docs/design/runtime-acp.md); it belongs in
# the throwaway worktree, so these rules are what the agent is told, not the guarantee ("inside" for a read or search
# that names no place means where it was started).
APPROVALS = {
    "discuss": {"read": "allow", "search": "allow", "ask_user": "ask", "open_web": "listed",
                "write_file": "deny", "run_command": "deny", "other": "deny"},
    "work": {"read": "allow", "search": "allow", "ask_user": "ask", "open_web": "listed",
             "write_file": "inside", "run_command": "ask_once", "other": "deny"},
    "unattended": {"read": "inside", "search": "inside", "ask_user": "deny", "open_web": "deny",
                   "write_file": "inside", "run_command": "deny", "other": "deny"},
}


def approvals(name: str, mode: str, doc: dict | None = None) -> dict:
    """{mode, rules: {kind: rule}, web_allowed: [domains], no_session_domains: [domains]}: each runtime hooks it into
    its own permission mechanism."""
    doc = doc if doc is not None else (hubconf.projects().get(name) or {})
    return {"mode": mode, "rules": dict(APPROVALS["work" if mode == "work" else "discuss"]),
            "web_allowed": list(doc.get("network") or []),
            "no_session_domains": list(hubconf.get("lease.no_session_domains", []))}


# ---------- installed services (docs/design/service-ecosystem.md, step 2a) ----------

# What a service's setup may reach through its proxy (step 7): the package registries and the downloads uv, pip and npm
# make (uv's Python comes from releases.astral.sh, falling back to GitHub)
SETUP_HOSTS = ["pypi.org", "files.pythonhosted.org", "registry.npmjs.org", "github.com", "api.github.com",
               "codeload.github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com",
               "raw.githubusercontent.com", "releases.astral.sh", "nodejs.org"]


def service_tools() -> dict[str, list[pathlib.Path]]:
    """The programs an installed service may run besides the system's: uv (one file) and the platform's node (its
    version folder). {files, dirs, path}: what is read, and the PATH that finds them."""
    import shutil
    search = os.pathsep.join([str(hubconf.path("~/.local/bin")), hubconf.LAUNCHD_PATH])
    files, dirs, path = [], [], []
    uv = shutil.which("uv", path=search)
    if uv:
        files.append(pathlib.Path(uv))
        path.append(pathlib.Path(uv).parent)
    nvm = hubconf.nvm_bin()
    if nvm:
        dirs.append(pathlib.Path(nvm).parent)
        path.append(pathlib.Path(nvm))
    return {"files": files, "dirs": dirs, "path": [*path, pathlib.Path("/usr/bin"), pathlib.Path("/bin")]}


def service_policy(entry: dict, phase: str, index: dict | None = None, import_dir: pathlib.Path | None = None) -> dict:
    """What an installed service runs under (phase run or setup): the policy dict the adapters' installed mode reads,
    plus write (its writable folders), read (readable, not writable) and env (its whole environment: nothing of the
    caller's). A stranger's code: an allow-list of reads (the adapters add the system's own folders), not a
    sandboxed project's read-most-of-the-disk.
      run    write state/ and cache/; read code/<commit>/ and the tools
      setup  write code/<commit>/ and cache/; read the tools; no state, no secrets
      import write state/ and cache/; read code/<commit>/, import_dir (the owner's copy, under import/, which no phase
             writes) and the tools; no network at all, no proxy, no secrets (docs/design/service-ecosystem.md, step 10)
    Its secrets are not here: the launcher adds them to env at run time (never into an argument)."""
    import installed_services as svc
    if phase not in ("run", "setup", "import"):
        raise ValueError(phase)
    if (phase == "import") != (import_dir is not None):
        raise ValueError("import_dir is for the import phase, and the import phase needs one")
    name = entry["name"]
    f = svc.folders(name, entry["commit"])
    index = index or {"projects": hubconf.projects()}
    base = policy(name, {"name": name, "enforce": {"sandbox": True}}, index)
    tools = service_tools()
    runs = phase in ("run", "import")   # its state, home and code: as a run has them
    write = [f["state"], f["cache"]] if runs else [f["code"], f["cache"]]
    read = [f["code"], *([import_dir] if import_dir else [])] if runs else []
    env = {"PATH": os.pathsep.join(str(p) for p in tools["path"]), "HOME": str(f["home"] if runs else f["cache"] / "home"),
           "TMPDIR": str(f["tmp"]), "LANG": os.environ.get("LANG") or "en_US.UTF-8",
           "XDG_CACHE_HOME": str(f["cache"]), "UV_PYTHON_PREFERENCE": "only-managed",
           # its code is read-only at run time: compiled Python goes to its cache, or every start compiles again
           "PYTHONPYCACHEPREFIX": str(f["cache"] / "pycache"),
           **{k: str(f["cache"] / v) for k, v in CACHE_ENV.items()}, **SANDBOX_ENV}
    if runs:
        env[svc.STATE_ENV] = str(f["state"])
        env[svc.CALLER_ENV] = "owner"   # from the owner's terminal; step 3 sets the consuming project
    import isolation
    # its way out (step 7), where the adapter confines a service to it (macOS; Linux where its connect supervisor's probe
    # passes, step 9); elsewhere it has no network at all
    # (an import never: it reads a local copy, and the owner's old data should not leave with it)
    proxy = svc.proxy_endpoint(name, phase) if phase != "import" and isolation.egress_proxied() else None
    if proxy:
        url = f"http://{name}:{proxy['token']}@127.0.0.1:{proxy['port']}"
        for k in ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY"):
            env[k] = env[k.lower()] = url
        env["NO_PROXY"] = env["no_proxy"] = ""
        env["NODE_USE_ENV_PROXY"] = "1"
    return {**base, "workspace": None, "write": [], "read": [], "env": env, "git_broker": None,
            # its own fence instead (the adapter's installed mode): no git dir or HEAD file anywhere but its cache,
            # where uv keeps a .git marker in its sdists bucket; what the owner's tools may open (code, state) never
            # holds one
            "git_fence": None,
            "installed": {"phase": phase, "write": write, "read": read, "tool_files": tools["files"],
                          "tool_dirs": tools["dirs"], "fence_names": list(GIT_FENCE_NAMES),
                          "fence_files": list(GIT_FENCE_FILES), "fence_free": [f["cache"]],
                          "roots": [f["base"], f["state"], f["home"], f["cache"], f["tmp"], f["cache"] / "home",
                                    f["code_root"], f["code"], *([f["import"], import_dir] if import_dir else [])],
                          "proxy_port": proxy["port"] if proxy else None},
            "network": [] if phase == "import" else list((entry.get("granted") or {}).get("network") or [])
            if phase == "run" else sorted({*SETUP_HOSTS, *((entry.get("granted") or {}).get("network") or [])}),
            "local_bind": False}
