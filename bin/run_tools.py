"""The file tools of a confined run whose agent has none of its own (docs/design/run-rule-tools.md): the run server
(bin/mcp_server.py --run) offers them, and here, as the user and before the model acts, it is decided what such a run never
reads; each call is then done by bin/run_files.py as the project.

  problem(project) → None | why            why this machine can't give the project's runs these tools (a sandboxed project
                                           where its sandbox can't be had): asked before a letter's one triage is spent, and
                                           again when the run starts
  Files(project, folder, untrusted, keep)  what one run reads: ValueError where it can't be told, or the folder isn't the
                                           project's; .call(name, args) → (ok, text)
  TOOLS                                    their descriptions, as an MCP client lists them
"""
from __future__ import annotations

import json
import os
import pathlib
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
    def __init__(self, project: str, folder, untrusted: bool, keep=None):
        import policy
        import registry
        doc, index = registered(project)
        if (why := problem(project)):
            raise ValueError(why)
        self.project, self.folder = project, os.path.realpath(folder)
        here = pathlib.Path(self.folder)
        if not here.is_dir() or not any(here == r or r in here.parents for r in policy.run_roots(project)):
            raise ValueError(_("{folder} is not a folder of {project}", folder=folder, project=project))
        # the registry's own word, never the services' exemption (service_sandbox_exempt), as for every agent run
        self.sandboxed = registry.sandbox_enforced(doc)
        self.refused = refused(project, doc, index, here, untrusted, keep)

    def argv(self) -> list[str]:
        import isolation
        py, script = hubconf.launch(hubconf.ROOT / "bin" / "run_files.py")
        own = [py, "-I", "-B", script]   # -I: nothing of the project's folder is imported, whatever folder it starts in
        return isolation.wrap(self.project, self.folder, own, job=True) if self.sandboxed else own

    def call(self, name: str, args: dict, check=None) -> tuple[bool, str]:
        """check: called while waiting; what it raises ends the helper too."""
        import project_git
        req = {"op": name, "args": args, "folder": self.folder, "refused": self.refused, "limit_s": CALL_S}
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
