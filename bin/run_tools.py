"""The file tools and commands of a confined run whose agent has none of its own (docs/design/run-rule-tools.md): the run
server (bin/mcp_server.py --run) offers them, and here, as the user and before the model acts, it is decided what such a run
never reads or writes; each call is then done by bin/run_files.py as the project, a command by bin/run_exec.py.

  problem(project) → None | why            why this machine can't give the project's runs these tools (a sandboxed project
                                           where its sandbox can't be had): asked before a letter's one triage is spent, and
                                           again when the run starts
  Files(project, folder, untrusted, writes)  what one run reads and writes: ValueError where it can't be told, or the folder isn't the
                                           project's; .call(name, args) → (ok, text)
  Commands(project, folder, rules, env, limit)   what one run starts: .call(words, check) → (ok, text), through run_exec.py
  listed(files, commands)                  their descriptions, as an MCP client lists them, with the run's own rules
"""
from __future__ import annotations

import json
import os
import pathlib
import selectors
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import hubconf  # noqa: E402
import i18n  # noqa: E402
import run_files  # noqa: E402

_ = i18n.domain(__file__)

CALL_S = 30      # what a call may take, held by the helper itself
START_S = 20     # and what starting it (its sandbox) may take beside it

TOOLS = [
    {"name": "read_file", "description": (
        "Read a text file of the project. Long files come in parts: the answer says which lines it holds, and offset reads on."),
     "inputSchema": {"type": "object", "required": ["path"], "properties": {
         "path": {"type": "string", "description": "the file, relative to the project's folder"},
         "offset": {"type": "integer", "description": "the first line to read (1 is the file's first)"},
         "limit": {"type": "integer", "description": "how many lines"}}}},
    {"name": "find_files", "description": (
        "List the project's files whose path matches a pattern: * and ? within a name, ** across folders, {a,b} for either; a "
        "pattern with no / is a name at any depth. Installed packages, caches and other checkouts inside the folder are left "
        "out unless path names one. Credentials, git's own files and links are never listed, so a file that isn't listed may "
        "still be there."),
     "inputSchema": {"type": "object", "required": ["pattern"], "properties": {
         "pattern": {"type": "string", "description": "for example docs/**/*.md, or *.py"},
         "path": {"type": "string", "description": "only under this folder (the pattern is then relative to it)"}}}},
    {"name": "search_files", "description": (
        "Search the lines of the project's text files for a regular expression (Python's). Answers path:line:text. What "
        "find_files leaves out is left out here too."),
     "inputSchema": {"type": "object", "required": ["pattern"], "properties": {
         "pattern": {"type": "string", "description": "the regular expression, matched within a line; (?i) ignores case"},
         "path": {"type": "string", "description": "only in this file or under this folder"},
         "files": {"type": "string", "description": "only in files matching this pattern, as find_files takes it"}}}},
]


EDIT_TOOLS = [
    {"name": "edit_file", "description": (
        "Replace text in a file of the project. old_text must be in it exactly once, as read_file shows it, unless all is true."),
     "inputSchema": {"type": "object", "required": ["path", "old_text", "new_text"], "properties": {
         "path": {"type": "string", "description": "the file, relative to the project's folder"},
         "old_text": {"type": "string"}, "new_text": {"type": "string"},
         "all": {"type": "boolean", "description": "replace every place it is in"}}}},
    {"name": "write_file", "description": (
        "Write a text file of the project whole: a new one, or in place of what is there. Missing folders are made."),
     "inputSchema": {"type": "object", "required": ["path", "content"], "properties": {
         "path": {"type": "string", "description": "the file, relative to the project's folder"},
         "content": {"type": "string"}}}},
]
COMMAND_TOOL = {"name": "run_command", "description": (
    "Run a command in the project's folder and get its output. It is a list of words, not a line: there is no shell, so no "
    "pipes, redirections, variables or wildcards."),
    "inputSchema": {"type": "object", "required": ["command"], "properties": {
        "command": {"type": "array", "items": {"type": "string"}, "description": "for example [\"git\", \"log\", \"-5\"]"}}}}
COMMAND = COMMAND_TOOL["name"]


def listed(files, commands) -> list[dict]:
    """The tools a run is offered, each saying what this run's rules let it do."""
    out = list(TOOLS) if files is not None else []
    if files is not None and files.writes:
        out += [{**t, "description": t["description"] + " Only files matching: " + ", ".join(files.writes)} for t in EDIT_TOOLS]
    if commands is not None:
        out.append({**COMMAND_TOOL, "description": COMMAND_TOOL["description"] + " Only: " + "; ".join(commands.shown)})
    return out


def registered(project: str) -> tuple[dict, dict]:
    import registry
    index = registry.refresh()
    doc = index["projects"].get(project)
    if not doc:
        raise ValueError(_("{project} is not in the registry", project=project))
    return {**doc, "name": project}, index


def problem(project: str) -> str | None:
    import isolation
    import policy
    import registry
    try:
        doc, index = registered(project)
        if not registry.sandbox_enforced(doc):
            return None
        why = isolation.can_sandbox() or isolation.unmet(policy.policy(project, doc, index))
    except Exception as e:   # can't be told: it may be sandboxed, so no
        why = str(e)
    return _("{project} is sandboxed, and its files can't be read in its sandbox here: {why}", project=project, why=why) if why else None


class Files:
    """writes: what the run's rules let it write (run_rules.held), none for a run that only reads."""

    def __init__(self, project: str, folder, untrusted: bool, writes=()):
        import policy
        import registry
        import run_rules
        doc, index = registered(project)
        if (why := problem(project)):
            raise ValueError(why)
        self.project, self.folder = project, os.path.realpath(folder)
        here = pathlib.Path(self.folder)
        # an unattended job's own state folder (registry cwd: state), of a job of this project's
        own = run_rules.job_folder(here)
        if own and own.name not in {registry.agent_state_name(project, j) for j in doc.get("jobs") or [] if isinstance(j, dict)}:
            own = None
        if not here.is_dir() or not own and not any(here == r or r in here.parents for r in policy.run_roots(project)):
            raise ValueError(_("{folder} is not a folder of {project}", folder=folder, project=project))
        # the registry's own word, never the services' exemption (service_sandbox_exempt), as for every agent run
        self.sandboxed = registry.sandbox_enforced(doc)
        if own and self.sandboxed:
            raise ValueError(_("{project} is sandboxed, and its sandbox can't read the job's state folder {folder}", project=project,
                               folder=folder))
        self.refused = refused(project, doc, index, here, untrusted, own)
        self.writes = list(writes)
        self.write = {"patterns": self.writes, "notes_only": untrusted, **unwritten(project, doc, index, here, untrusted, own)}

    def argv(self) -> list[str]:
        import isolation
        py, script = hubconf.launch(hubconf.ROOT / "bin" / "run_files.py")
        own = [py, "-I", "-B", script]   # -I: nothing of the project's folder is imported, whatever folder it starts in
        return isolation.wrap(self.project, self.folder, own, job=True) if self.sandboxed else own

    def call(self, name: str, args: dict, check=None) -> tuple[bool, str]:
        """check: called while waiting; what it raises ends the helper too."""
        import project_git
        req = {"op": name, "args": args, "folder": self.folder, "refused": self.refused, "write": self.write, "limit_s": CALL_S}
        try:
            # None: the command is already the project's own (argv); run() only bounds it
            r = project_git.run(None, self.folder, self.argv(), input=json.dumps(req), timeout=CALL_S + START_S, check=check)
        except OSError as e:
            return False, _("the files can't be read: {error}", error=e.strerror or e)
        if r.returncode in (project_git.TIMED_OUT, -14, 142):   # 14: the helper's own alarm, also as its sandbox reports it
            return False, _("that took longer than {seconds} s and was stopped: name a narrower path or a simpler pattern", seconds=CALL_S)
        try:
            got = json.loads(r.stdout) if r.returncode == 0 else None
        except ValueError:
            got = None
        if not isinstance(got, dict):
            return False, _("the files can't be read: {error}", error=(r.stderr or "").strip()[-300:] or f"exit {r.returncode}")
        return (False, refusal(got)) if "why" in got else (True, answer(name, got))


def refused(project: str, doc: dict, index: dict, folder: pathlib.Path, untrusted: bool, keep=None) -> dict:
    """What the run never reads (run_files.Refused), from the same lists every runtime's own settings are made of (policy):
    the project's declared credentials, at any depth; the platform's, its state and other projects' folders, where one is
    inside this folder; git's folder, the platform's own in the project, and the runner's requests. Where the text is
    anyone's, the files that hold credentials by convention too."""
    import policy
    pol = policy.policy(project, doc, index)
    dirs, files = policy.secret_paths(project, doc)
    notes = policy.notes_dir(project)
    ours = [*dirs, *files, *pol["deny_read"], *pol["credentials"], *pol["credential_files"],
            *policy.run_state_denied(project, keep), *policy.platform_state(project, [keep, notes])]
    names = [".git", policy.HUB_RUN, *(rel for _root, rel in policy.secret_names(project, doc))]
    places = [p for p in (folder, pol["workspace"], *map(hubconf.path, pol["write"][:1])) if p]
    ours.append(policy.platform_dir(pol["workspace"] or folder, doc))
    if untrusted:
        deep, top = policy.credential_names()
        names += [n for n in deep if not n.startswith(".git/")]
        ours += [pathlib.Path(p) / t for p in places for t in top]
    paths = []
    for p in ours:
        for real in spelled(p):
            if run_files.under(folder, real):
                raise ValueError(_("{folder} is inside {path}, which no such run reads", folder=folder, path=real))
            paths.append(real)
    for p in pol["other_projects"]:   # one this folder is itself inside of is no reason: it is this project's all the same
        paths += [real for real in spelled(p) if not run_files.under(folder, real)]
    return {"paths": sorted({str(p) for p in paths if run_files.under(p, folder)}), "names": list(dict.fromkeys(names))}


def unwritten(project: str, doc: dict, index: dict, folder: pathlib.Path, untrusted: bool, keep=None) -> dict:
    """What the run never writes beside what it never reads: the folders each agent loads its settings and hooks from, what the
    policy denies the project's sessions, and where the text is anyone's, the files an agent reads its rules from."""
    import policy
    import runtime_ports
    carved = policy.policy(project, doc, index)["deny_write"]
    for at in (keep, policy.notes_dir(project)):
        if at:
            carved = policy.write_except(carved, at)
    # one that holds the folder itself holds everything in it
    paths = [real if run_files.under(real, folder) else folder for p in carved for real in spelled(p)
             if run_files.under(real, folder) or run_files.under(folder, real)]
    # HEAD: a folder that holds one is a git folder to git, whatever it is called, and its config starts commands
    names = [*(c["name"] for c in policy.protect()), *(r["name"] for r in policy.protect_roots()), *policy.GIT_FENCE_FILES]
    if keep:   # the job's own state folder: what the platform writes there beside it (run-agent-job.sh); STOP is the job's own
        names += ["status.json", "runner.log", ".footer", ".parsed", ".20[0-9][0-9]-*"]
    if untrusted:
        names += runtime_ports.rules_file_names()
    return {"paths": sorted({str(p) for p in paths}), "names": list(dict.fromkeys(names))}


class Commands:
    """The commands a run's rules name, started as the user in the project's folder: never for a sandboxed project or a run
    whose text is anyone's (run_rules.problems refuses those before, and here again)."""

    def __init__(self, project: str, folder, commands, untrusted: bool, env: dict, limit_s: int):
        import registry
        doc, _index = registered(project)
        if untrusted or registry.sandbox_enforced(doc):
            raise ValueError(_("a run of {project} may start no command", project=project))
        self.folder, self.commands, self.env, self.limit_s = os.path.realpath(folder), list(commands), env, limit_s
        self.shown = [(" ".join(c.words) + ("*" if c.glued else " …" if c.more else "")).strip() or "any" for c in self.commands]

    def call(self, args: dict, check=None) -> tuple[bool, str]:
        import run_rules
        import subprocess
        words = args.get("command")
        if not isinstance(words, list) or not words or not all(isinstance(w, str) and w and "\0" not in w for w in words):
            return False, _("command is a list of words, the program first")
        if not run_rules.admits(self.commands, words):
            return False, _("this run may not start {command}; it may start only: {allowed}", command=" ".join(words)[:200],
                            allowed="; ".join(self.shown))
        if run_rules.names_cli(words[0]):
            return False, _("the platform's command line is reached only through the platform's tools")
        py, script = hubconf.launch(hubconf.ROOT / "bin" / "run_exec.py")
        req = {"argv": words, "cwd": self.folder, "env": self.env, "limit_s": self.limit_s}
        # a session of its own: what ends this server's group leaves it the moment it needs to end the command's
        p = subprocess.Popen([py, "-I", "-B", script], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             env={"PATH": os.environ.get("PATH", os.defpath)}, cwd="/", start_new_session=True)
        out = b""
        try:
            p.stdin.write(json.dumps(req).encode() + b"\n")
            p.stdin.flush()
            with selectors.DefaultSelector() as sel:
                sel.register(p.stdout, selectors.EVENT_READ)
                while True:
                    if check is not None:
                        check()
                    if sel.select(0.2):
                        if not (chunk := os.read(p.stdout.fileno(), 1 << 16)):
                            break
                        out += chunk
        except BrokenPipeError:
            pass
        finally:
            try:
                p.stdin.close()   # the command's end, if it is still running
            except OSError:
                pass
            p.stdout.close()
            p.wait()
        try:
            got = json.loads(out)
        except ValueError:
            return False, _("the command's runner ended without an answer")
        if "error" in got:
            return False, _("{command} could not start: {error}", command=words[0], error=got["error"])
        if got["ended"] == "time":
            return False, got["text"] + "\n" + _("[stopped: over {seconds} s]", seconds=self.limit_s)
        if got["code"] != 0:
            return False, got["text"] + "\n" + _("[exit code {code}]", code=got["code"])
        return True, got["text"] or _("(no output)")


def spelled(p) -> list[pathlib.Path]:
    """A path as configured (up to its first glob) and where it resolves."""
    s = str(p)
    if "*" in s:
        s = s[:s.index("*")].rpartition("/")[0] or "/"
    return list(dict.fromkeys([pathlib.Path(os.path.abspath(s)), pathlib.Path(os.path.realpath(s))]))


def refusal(got: dict) -> str:
    """The helper's code in words."""
    v = {k: x for k, x in got.items() if k != "why"}
    path = v.get("path") or "."
    said = {
        "refused": lambda: _("{path} is never read by a run of this kind (credentials, git's own files, the platform's or another "
                             "project's)", path=path),
        "outside": lambda: _("{path} is outside the project's folder: paths are relative to it, with no ..", path=path),
        "missing": lambda: _("there is no {path} (names are matched exactly, capitals too)", path=path),
        "folder": lambda: _("{path} is a folder: find_files lists what is in it", path=path),
        "not-folder": lambda: _("{path} is a link, and none is followed", path=path) if v.get("link") else _("{path} is not a folder", path=path),
        "link": lambda: _("{path} is a link, and none is followed", path=path),
        "not-file": lambda: _("{path} is not a regular file", path=path),
        "kept": lambda: _("{path} is never written by a run of this kind (what an agent or the platform reads as instructions or "
                          "settings)", path=path),
        "rule": lambda: _("{path} is not a file this run's rules let it write; they name: {rules}", path=path,
                          rules=", ".join(v.get("rules") or []) or "-"),
        "spelling": lambda: _("{path} is there as {name}: use that spelling", path=path, name=v.get("name")),
        "text": lambda: _("{key} must be text", key=v.get("key")),
        "nothing": lambda: _("old_text must be some text, and new_text something else"),
        "absent": lambda: _("old_text is not in {path}", path=path),
        "several": lambda: _("old_text is in {path} {n} times: give more of the text around it, or all: true", path=path, n=v.get("n")),
        "names": lambda: _("{path} has more than one name (a hard link), and none such is read", path=path),
        "too-large": lambda: _("{path} is too large to read ({size} bytes, at most {most})", path=path, size=v.get("size"), most=v.get("most")),
        "binary": lambda: _("{path} is not a text file", path=path),
        "regex": lambda: _("the pattern isn't a regular expression: {error}", error=v.get("error")),
        "pattern": lambda: _("the pattern can't be read"),
        "path": lambda: _("the path can't be read"),
        "number": lambda: _("{key} is a whole number from 1", key=v.get("key")),
    }.get(got["why"])
    return said() if said else _("{path} can't be read: {error}", path=path, error=v.get("error") or got["why"])


def answer(name: str, got: dict) -> str:
    """The helper's text, and what it left out."""
    if "wrote" in got:
        return _("{path} written (a new file)", path=got["wrote"]) if got["new"] else _("{path} written", path=got["wrote"])
    if "edited" in got:
        return _("{path}: {n} {n:place|places} changed", path=got["edited"], n=got["n"])
    text, cut = got["text"], got.get("cut")
    if cut == "lines":
        return text + "\n" + _("[lines {first} to {last} of {all}]", first=got["from"], last=got["to"], all=got["of"])
    if cut == "line":
        return text + "\n" + _("[only the start of line {line} of {all}: it is too long for one answer]", line=got["line"], all=got["of"])
    if cut == "found":
        return text + "\n" + _("[the first {n}; there are more: name a narrower path or pattern]", n=got["n"])
    if cut == "entries":
        return (text + "\n" if text else "") + _("[stopped early: too many files to look through; name a narrower path]")
    return text or (_("(an empty file)") if name == "read_file" else _("nothing found"))
