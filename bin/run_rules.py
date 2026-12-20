"""The rules of a confined run (a registry job's or a declared agent call's allow: list), read the same on every runtime
(docs/design/run-rule-tools.md). An agent that keeps permission rules itself gets them as they are, once problems() has
nothing to say; for one that doesn't, the platform's run server keeps them, and held() is what it keeps.

  problems(rules, *, sandboxed, network, untrusted, cwd, servers) → [why]   what no such run may have, on any runtime
  held(rules, cwd) → Held(writes, commands, problems, web, tools)           what the run server does for a run: file patterns
                                                                            relative to its folder, commands, and the rules it
                                                                            can't keep whole (never skipped, never read wider);
                                                                            web and tools are the rules it has no part in (the
                                                                            web's, other servers'), for the adapter to judge
  admits(commands, words) → bool                                            whether a command is one the rules name
  tools_named(rules, server_id) → [tool]                                    the tools of a service's server they name
  credential_problems(rules, servers) → [why]                               what a job holding platform credentials may not have
"""
from __future__ import annotations

import itertools
import os
import pathlib
import re
import shlex
import sys
from typing import NamedTuple

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import hubconf  # noqa: E402
import i18n  # noqa: E402
import policy  # noqa: E402

_ = i18n.domain(__file__)
WRITES = ("Edit", "Write", "MultiEdit", "NotebookEdit")
READS = ("Read", "Glob", "Grep")
# a file rule's tools, and all a sandboxed project's confined run may name: its shell can't be kept from the user's
# Keychain, so it has none
FILE_TOOLS = (*READS, *WRITES)
WEB = ("WebSearch", "WebFetch")
OWN_TOOLS = ("ToolSearch", "TodoWrite")   # an agent's own bookkeeping: they reach nothing, so nothing is to be held
GLOB = re.compile(r"[*?\[{]")
FORBIDDEN_PARTS = (".git", policy.HUB_RUN)   # no confined run writes into one, compared case-insensitively (the volume may be)
# what a shell would do something with: a command here is a list of words and never reaches one
SHELL = re.compile(r"[;|&<>$`()\\\n\r\0!#~]")


def job_folder(cwd) -> pathlib.Path | None:
    """The run's working directory when it is an unattended job's own state folder (<state>/agent-jobs/<job>, registry
    `cwd: state`; never the platform's .settings), whatever its rules allow."""
    if not cwd:
        return None
    base = pathlib.Path(cwd).resolve()
    if base.parent != (hubconf.STATE / "agent-jobs").resolve() or base.name.startswith("."):
        return None
    return base


PARTS = re.compile(r"([A-Za-z][A-Za-z0-9_-]*)(?:\((.*)\))?", re.S)


def outside_path(path: str, cwd) -> bool:
    """A rule's path that isn't relative to the run's folder: ~/…, //… or /… (the settings file's folder), or one with
    ..; except an absolute one whose fixed part is the run's own job folder or inside it (registry `cwd: state`: what
    own_state_dir already reads)."""
    if ".." in path.split("/"):
        return True
    if not path.startswith(("~", "/")):
        return False
    base = job_folder(cwd)
    if base is None or not path.startswith(("~/", "//")):
        return True
    root = pathlib.Path.home() if path.startswith("~/") else pathlib.Path("/")
    parts = path[2:].split("/")
    target = root.joinpath(*itertools.takewhile(lambda p: not GLOB.search(p), parts)).resolve()
    return not (target == base or base in target.parents)


def _cli_words() -> set[str]:
    """The platform's commands by name, as a Bash rule could run them (lowercase)."""
    import names
    return {*(c.lower() for c in names.all("cli")), "hubbus"}


def names_cli(arg: str) -> bool:
    """A Bash rule's argument that runs the platform's CLI (brunna, agenthub, bin/hub, hubbus), whatever the subcommand."""
    for word in re.split(r"[\s;&|()]+", arg.lower()):
        word = word.strip("'\"`")
        base = word.rsplit("/", 1)[-1]
        if base in _cli_words() or word.endswith("bin/hub") or word == "hub":
            return True
    return False


def server_prefix(server_id: str = "") -> str:
    """How a rule spells a server's tools, up to the tool's own name; with no id, what every such rule starts with."""
    return "mcp__" + (f"{server_id}__" if server_id else "")


def reserved_server(tool: str) -> bool:
    import names
    parts = tool.split("__")
    return parts[0] == "mcp" and len(parts) > 1 and parts[1].lower() in {f"{c}-run" for c in names.all("cli")}


def problems(rules, *, sandboxed: bool, network, untrusted: bool, cwd=None, servers: bool = True) -> list[str]:
    """Why a confined run with these rules (the point's and the job's own, never what the platform adds) doesn't start,
    one sentence each; [] = it may. untrusted: its prompt is text anyone who can write the bus wrote, so it is held to the
    same list as a sandboxed project's run (docs/design/confined-mail-tools.md M6): a shell or the open web, with Read
    always on, would let that text read the project's files and carry them out. servers: False for a run that loads no
    tool servers (a project's declared agent, docs/design/project-agent-calls.md A2): a rule naming one is refused."""
    out = []
    for r in rules:
        m = PARTS.fullmatch(r)
        if not m:
            out.append(_("{rule} is not a permission rule", rule=r))
            continue
        tool, arg = m.group(1), m.group(2)
        if tool in FILE_TOOLS and arg is not None:
            if outside_path(arg, cwd):
                out.append(_("{rule} names a path that isn't relative to the run's folder (write ./… or a name in it)",
                             rule=r))
            fixed = itertools.takewhile(lambda p: not GLOB.search(p), arg.split("/"))
            if any(p.lower() in FORBIDDEN_PARTS for p in fixed):
                out.append(_("{rule} enters a .git or {folder} folder, which no confined run writes", rule=r,
                             folder=policy.HUB_RUN))
        # reinforcement, not the boundary (a broader rule or a path gets past a name): a confined run reaches the
        # platform only through its tools; a script the job runs may call the CLI itself
        if tool == "Bash" and arg is not None and names_cli(arg):
            out.append(_("{rule} runs the platform's command line, which a confined run reaches only through the "
                         "platform's tools", rule=r))
        if reserved_server(tool):
            out.append(_("{rule} names the platform's own tool server, which only the platform gives a run", rule=r))
        elif not servers and tool.split("__")[0] == "mcp":
            out.append(_("{rule} names a tool server, and this run loads none", rule=r))
        if sandboxed or untrusted:
            if tool == "WebFetch":
                domain = arg[len("domain:"):] if arg and arg.startswith("domain:") else None
                if domain is None or domain not in (network or []):
                    out.append(_("{rule}: a sandboxed project's confined run fetches only from the domains in its own "
                                 "network: list", rule=r) if sandboxed else
                               _("{rule}: a run whose prompt anyone can write fetches only from the domains in its "
                                 "project's network: list", rule=r))
            elif tool not in FILE_TOOLS:
                out.append(_("{rule}: a sandboxed project's confined run may name only reading and editing files, and "
                             "WebFetch to its own domains", rule=r) if sandboxed else
                           _("{rule}: a run whose prompt anyone can write (an event job, a mail handler) may name only "
                             "reading and editing files, and WebFetch to its project's own domains", rule=r))
    return out


class Command(NamedTuple):
    """What one command rule names: its words, then nothing more, any further words, or any rest of the last word too."""
    words: tuple
    more: bool = False
    glued: bool = False


class Held(NamedTuple):
    writes: list      # file patterns relative to the run's folder (run_files.write_regex)
    commands: list    # Command
    problems: list
    web: tuple = ()     # the rules for the web, as written
    tools: tuple = ()   # the rules naming a tool of another server, as written


def command(arg: str | None) -> Command | None:
    """A command rule's argument; None when it can't be kept whole (a * anywhere but the end, anything of a shell's)."""
    if arg is None:
        return Command((), more=True)
    base, more, glued = arg, False, False
    if base.endswith((":*", " *")) or base == "*":
        base, more = base[:-2], True
    elif base.endswith("*"):
        base, more, glued = base[:-1], True, True
    if "*" in base or SHELL.search(base):
        return None
    try:
        words = tuple(shlex.split(base))
    except ValueError:
        return None
    # glued to a quoted word's end it would be read differently than it is written
    if not words and arg.strip() not in ("*", ":*") or glued and (not words or base[-1:] in "'\" "):
        return None
    return Command(words, more, glued)


def admits(commands, words) -> bool:
    words = tuple(words)
    for c in commands:
        n = len(c.words)
        if c.glued:
            last = words[n - 1] if len(words) >= n else ""
            ok = len(words) >= n and words[:n - 1] == c.words[:-1] and last.startswith(c.words[-1]) \
                and ".." not in last[len(c.words[-1]):].split("/")   # tools/* is what is in tools
        else:
            ok = words[:n] == c.words and (c.more or len(words) == n)
        if ok:
            return True
    return False


def write_pattern(arg: str | None, cwd) -> str | None:
    """A writing rule's path as a pattern relative to the run's folder, exactly as written (no any-depth reading of a bare
    name); None when it can't be."""
    if arg is None:
        return "**"
    if arg.startswith(("~/", "//")):   # a job's own folder by its full path (outside_path has judged it)
        full = str(pathlib.Path.home() / arg[2:]) if arg.startswith("~/") else arg[1:]
        fixed = list(itertools.takewhile(lambda p: not GLOB.search(p), full.split("/")))
        rest = full.split("/")[len(fixed):]
        rel = os.path.relpath(os.path.realpath("/".join(fixed) or "/"), os.path.realpath(cwd or "."))
        if rel.split("/")[0] == "..":
            return None
        arg = "/".join([*([] if rel == "." else [rel]), *rest])
    if arg.endswith("/"):
        arg += "**"
    parts = [p for p in arg.split("/") if p not in ("", ".")]
    if not parts or arg.startswith(("/", "~", "!")) or ".." in parts or any(c in arg for c in "[{\\") or any(ord(c) < 32 for c in arg) \
            or len(arg) > 500:   # run_files.glob_regex's limit
        return None
    return "/".join(parts)


def held(rules, cwd=None) -> Held:
    writes, commands, bad, web, tools = [], [], [], [], []
    for r in rules or []:
        m = PARTS.fullmatch(r) if isinstance(r, str) else None
        tool, arg = (m.group(1), m.group(2)) if m else (None, None)
        got = None
        if tool in READS or tool in OWN_TOOLS:
            continue   # reading is the whole folder, less what is always refused
        if tool in WEB or tool and tool.startswith(server_prefix()) and arg is None:
            (web if tool in WEB else tools).append(r)
            continue
        if tool in WRITES:
            got = write_pattern(arg, cwd)
            (writes if got else []).append(got)
        elif tool == "Bash":
            got = command(arg)
            (commands if got else []).append(got)
        if not got:
            bad.append(_("{rule} can't be kept by the platform's own tools, which this runtime's runs work with", rule=r))
    return Held(list(dict.fromkeys(writes)), list(dict.fromkeys(commands)), bad, tuple(dict.fromkeys(web)), tuple(dict.fromkeys(tools)))


# ---------- a job holding platform credentials (docs/design/platform-credentials.md C6) ----------
# Its rules: each tool of a server it holds a credential for, named one by one; nothing that runs code, and no file tool
# without a path in its folders (such a run could read the credential, or the run's file, directly).
CREDENTIAL_SAFE_TOOLS = ("ToolSearch", "PushNotification", "TodoWrite", "WebSearch")


def tools_named(rules, server_id: str) -> list[str]:
    """The tools of server_id the rules name, as the server calls them: server_prefix taken off (a tool's own name
    may hold __, so the rule is never split on it). A rule naming the whole server names none."""
    prefix = server_prefix(server_id)
    return list(dict.fromkeys(r[len(prefix):] for r in rules or [] if isinstance(r, str) and r.startswith(prefix)
                              and len(r) > len(prefix) and "(" not in r))


def credential_problems(rules, servers) -> list[str]:
    """Why a job holding platform credentials for these servers (their registry ids) may not have these rules, one sentence
    each; [] = it may."""
    out, servers = [], set(servers or ())
    for r in rules or []:
        m = PARTS.fullmatch(r) if isinstance(r, str) else None
        if not m:
            out.append(_("{rule} is not a permission rule", rule=r))
            continue
        tool, arg = m.group(1), m.group(2)
        if tool.startswith(server_prefix()):
            prefixes = tuple(server_prefix(s) for s in servers)
            if f"{tool}__" in prefixes:
                out.append(_("{rule} names a whole server: a credentials job names each tool it calls", rule=r))
            elif not tool.startswith(prefixes):
                out.append(_("{rule} names a tool server the job holds no credential for (its run loads only those)",
                             rule=r))
            continue
        if tool in FILE_TOOLS:
            if arg is None:
                out.append(_("{rule} reaches every file: a credentials job names a path in its folder", rule=r))
            elif outside_path(arg, None):
                out.append(_("{rule} names a path outside its folder, which a credentials job may not", rule=r))
            continue
        if tool == "WebFetch" and arg is not None and arg.startswith("domain:"):
            continue
        if tool not in CREDENTIAL_SAFE_TOOLS:
            out.append(_("{rule} runs code or reaches past the job's folder, which a credentials job may not (it could "
                         "read the credential)", rule=r))
    for sid in sorted(servers):
        if not tools_named(rules, sid):
            out.append(_("it holds a credential for {server} and names none of its tools", server=sid))
    return out
