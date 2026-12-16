"""A project's data outside its folder (registry `data:`, docs/design/project-data.md): which paths a project may
declare, what the backup takes of them, and restic's exclude rules in Python (one matcher for backup.covers() and the
daily check, so all three agree with what restic does).

Two layers of path rules (blind review, 11-26):
  text_problems(): the validator's, from the entry's text and the project's own document only (a registry file must
    validate the same on every machine, and a refused file freezes the project's whole entry);
  entries(): where the disk is read (the backup, bin/check-data.py): each path resolved, the same place rules on the
    resolved path, and no overlap with another project's entry or the owner's backup.include. An entry that fails is
    skipped (its problem said), the rest go on.
Standard library only.
"""
from __future__ import annotations

import dataclasses
import fnmatch
import os
import stat
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import hubconf  # noqa: E402
import i18n  # noqa: E402

_ = i18n.domain(__file__)

FIELDS = {"path", "what", "backup", "why", "exclude"}
# no glob, bracket, brace or control character: <path>/<pattern> becomes a restic exclude pattern
PLAIN = re.compile(r"[^\x00-\x1f\x7f()\[\]{}*?]+")
# the owner's tool, credential and personal folders under home: never a project's data, nor around one
# A hidden folder at the top of home is a tool's (an agent's settings, ~/.ssh…): only these hold projects' data
HIDDEN_OK = (".cache", ".local/share")
DENY_HOME = (".ssh", ".gnupg", "Library", ".config", ".aws", ".docker", ".kube", ".netrc",
             ".local/state", ".nvm", ".password-store", "Documents", "Desktop", "Downloads")
EXTERNAL = pathlib.Path("/Volumes")


def _home() -> pathlib.Path:
    return pathlib.Path(os.path.expanduser("~"))


def home_spelling(p: pathlib.Path) -> pathlib.Path:
    """A resolved path written under home as home is written: where home itself is reached through a link (macOS's
    /var is /private/var), what resolves under the link's target is under home all the same, and is compared with the
    platform's and the projects' folders, which are written that way too."""
    home = _home()
    real_home = pathlib.Path(os.path.realpath(home))
    if real_home != home and (p == real_home or real_home in p.parents):
        return home / p.relative_to(real_home)
    return p


def expand(raw) -> pathlib.Path | None:
    """`~/…` or absolute, with no `..` step: the path, normalised; None for anything else."""
    if not isinstance(raw, str) or not raw.startswith(("~/", "/")) or not PLAIN.fullmatch(raw):
        return None
    p = pathlib.Path(os.path.expanduser(raw))
    if ".." in p.parts:
        return None
    return pathlib.Path(os.path.normpath(p))


def _within(p: pathlib.Path, root: pathlib.Path) -> bool:
    return p == root or root in p.parents


def _own_folders(name: str, doc: dict) -> list[pathlib.Path]:
    ws = (doc.get("paths") or {}).get("workspace")
    out = [hubconf.path(ws)] if ws else []
    out.append(hubconf.runtime_dir(name, doc))   # as registry.dirs derives it (a recorded project's is its record's)
    return [pathlib.Path(os.path.normpath(p)) for p in out if p]


def _platform_roots() -> list[pathlib.Path]:
    out = [hubconf.ROOT, hubconf.instance_home(), hubconf.config_dir(), hubconf.data_dir(), hubconf.secrets_dir(),
           hubconf.bus_db().parent, hubconf.p("memory_copies"), hubconf.p("git_origin"), hubconf.STATE]
    try:
        import runtime_ports
        out += [pathlib.Path(os.path.expanduser(d)) for d in runtime_ports.user_controls()[0]]
    except Exception:   # noqa: BLE001 (no adapter to ask: the fixed list still holds)
        pass
    return [pathlib.Path(os.path.normpath(p)) for p in out if p]


def _under(p: pathlib.Path) -> tuple[str, ...]:
    """The parts of p below home, or below its disk under /Volumes; () when it is under neither."""
    home = _home()
    if home in p.parents:
        return p.relative_to(home).parts
    if EXTERNAL in p.parents and len(p.relative_to(EXTERNAL).parts) > 1:
        return p.relative_to(EXTERNAL).parts[1:]
    return ()


def named_folder(name: str, p: pathlib.Path) -> pathlib.Path | None:
    """The topmost folder of p named after the project (case ignored), below home or its disk; None when there is
    none. What place_problem's "a folder named after the project" means, and what a rename moves."""
    under = _under(p)
    for i, x in enumerate(under):
        if x.lower() == name.lower():
            return pathlib.Path(*p.parts[:len(p.parts) - len(under) + i + 1])
    return None


def rename_moves(old: str, new: str, doc: dict) -> tuple[list[tuple[str, str]], list[str]]:
    """What rename-project.sh moves of the project's data outside its folders (bin/rename-project.sh): for each data
    path that is the project's only by a folder named <old> (named_folder), that folder → the same place named <new>,
    spelled as the entry spells it; several paths in one folder move it once. Read from the entry as it is before the
    rename. Its folders (workspace, runtime folder, <services_root>/<old>) move by their own steps and are left out.
    Returns (moves, problems): a folder that holds one of the project's own folders can't move this way."""
    own = _own_folders(old, doc)
    if root := hubconf.p("services_root"):
        own.append(pathlib.Path(os.path.normpath(root / old)))
    moves: dict[pathlib.Path, tuple[str, str]] = {}   # by the folder itself: one spelled two ways moves once
    problems: list[str] = []
    for e in doc.get("data") or []:
        raw = e.get("path") if isinstance(e, dict) else None
        p = expand(raw)
        if p is None or any(_within(p, o) for o in own) or (folder := named_folder(old, p)) is None:
            continue
        spell = (lambda q: "~/" + str(q.relative_to(_home()))) if raw.startswith("~/") else str
        src, dst = spell(folder), spell(folder.parent / new)
        if folder in moves:
            continue
        if any(_within(o, folder) for o in own):
            problems.append(_("{folder} holds the project's own folder: move it by hand and fix data: before the "
                              "rename", folder=src))
            continue
        moves[folder] = (src, dst)
    return list(moves.values()), problems


def renamed_path(raw: str, moves: list[tuple[str, str]]) -> str:
    """A path (~/… or absolute) as it reads once those folders moved; unchanged when it is in none of them."""
    p = expand(raw)
    if p is None:
        return raw
    for src, dst in moves:
        s = pathlib.Path(os.path.normpath(os.path.expanduser(src)))
        if _within(p, s):
            rest = p.relative_to(s)
            return dst if rest == pathlib.Path(".") else f"{dst}/{rest}"
    return raw


def place_problem(name: str, doc: dict, p: pathlib.Path) -> str | None:
    """Why this path may not be this project's data, or None. The same rules for the text and the resolved path."""
    home = _home()
    if not ((home in p.parents) or (EXTERNAL in p.parents and len(p.relative_to(EXTERNAL).parts) > 1)):
        return _("it must be under the home folder (not the home folder itself) or on an external disk under /Volumes")
    under = _under(p)
    if home in p.parents and under[0].startswith(".") and not any(_within(p, home / x) and p != home / x
                                                                  for x in HIDDEN_OK):
        return _("a hidden folder at the top of home is a tool's: use ~/.cache/{project} or ~/.local/share/{project}, "
                 "or a plain folder", project=name)
    own = _own_folders(name, doc)
    if any(p == o for o in own):
        return _("it is the project's whole folder: declare a folder inside it (the backup never takes whole workspaces)")
    if not (any(o in p.parents for o in own) or named_folder(name, p) is not None):
        return _("it must be inside the project's own folder, or have a folder named {project} in it", project=name)
    for root in _platform_roots():
        if _within(p, root) or _within(root, p):
            return _("it is inside, or holds, a folder of the platform's ({root})", root=root)
    for key in ("services_root", "workspace_root"):
        root = hubconf.p(key, "~/workspace" if key == "workspace_root" else None)
        root = pathlib.Path(os.path.normpath(root)) if root else None
        # under the services or workspace root only inside its own runtime or workspace (not another project's)
        if root and (_within(root, p) or (root in p.parents and not any(o in p.parents for o in own))):
            return _("it is inside, or holds, the folder every project's {kind} is in ({root})",
                     kind=_("services") if key == "services_root" else _("workspace"), root=root)
    for rel in DENY_HOME:
        d = home / rel
        if _within(p, d) or _within(d, p):
            return _("it is inside, or holds, a folder of the owner's that no project's data is in ({folder})",
                     folder="~/" + rel)
    return None


def text_problems(name: str, doc: dict) -> list[str]:
    """The validator's checks of `data:` (text only)."""
    data = doc.get("data")
    if data is None:
        return []
    if not isinstance(data, list):
        return [_("data must be a list")]
    errs, seen = [], []
    for i, e in enumerate(data):
        where = f"data[{i}]"
        if not isinstance(e, dict):
            errs.append(_("{where} must be a mapping", where=where))
            continue
        errs += [_("{where}: unknown field {key}", where=where, key=k) for k in e if k not in FIELDS]
        if not (isinstance(e.get("what"), str) and e["what"].strip()):
            errs.append(_("{where}: what is required (one line: what this data is)", where=where))
        if "backup" in e and not isinstance(e["backup"], bool):
            errs.append(_("{where}: backup must be true/false", where=where))
        if e.get("backup") is False and not (isinstance(e.get("why"), str) and e["why"].strip()):
            errs.append(_("{where}: backup: false needs a why (why it can be made or downloaded again)", where=where))
        ex = e.get("exclude")
        if ex is not None and not (isinstance(ex, list) and all(isinstance(x, str) and x for x in ex)):
            errs.append(_("{where}: exclude must be a list of patterns", where=where))
        elif ex:
            for x in ex:
                if x.startswith("/") or ".." in x.split("/") or re.search(r"[\x00-\x1f\x7f]", x):
                    errs.append(_("{where}: exclude {pattern} must be relative to path, with no .. and no control "
                                  "character", where=where, pattern=x))
        p = expand(e.get("path"))
        if p is None:
            errs.append(_("{where}: path must be ~/… or absolute, with no .. and no glob, bracket, brace or control "
                          "character", where=where))
            continue
        why = place_problem(name, doc, p)
        if why:
            errs.append(_("{where}: path {path}: {why}", where=where, path=e["path"], why=why))
        for q in seen:
            if _within(p, q) or _within(q, p):
                errs.append(_("{where}: path {path} overlaps another entry of this project", where=where, path=e["path"]))
        seen.append(p)
    return errs


@dataclasses.dataclass
class Entry:
    project: str
    raw: str
    what: str
    backup: bool
    exclude: list[str]
    path: pathlib.Path | None        # resolved; None when the entry is skipped
    problem: str | None = None

    def patterns(self) -> list[str]:
        """The excludes as absolute restic patterns on the resolved path."""
        return [f"{self.path}/{x.rstrip('/')}" for x in self.exclude] if self.path else []


def entries(projects: dict[str, dict] | None = None, include: list[pathlib.Path] | None = None) -> list[Entry]:
    """Every project's declared data, resolved, with the use-time rules applied. include: the owner's
    backup.include (resolved), which no project's entry may overlap (restic's excludes apply to the whole run)."""
    projects = hubconf.projects() if projects is None else projects
    include = [] if include is None else [pathlib.Path(os.path.realpath(x)) for x in include]
    out: list[Entry] = []
    for name, doc in sorted(projects.items()):
        for e in doc.get("data") or []:
            if not isinstance(e, dict):
                continue
            ent = Entry(name, str(e.get("path")), str(e.get("what") or ""), e.get("backup", True) is not False,
                        [x for x in e.get("exclude") or [] if isinstance(x, str)], None)
            p = expand(e.get("path"))
            if p is None:
                ent.problem = _("the path is not one a project may declare")
            else:
                real = pathlib.Path(os.path.realpath(p))
                spelled = home_spelling(real)   # the place rules compare it with folders written under home
                why = place_problem(name, doc, spelled)
                if why:
                    ent.problem = _("{path} leads to {real}: {why}", path=ent.raw, real=real, why=why) if spelled != p else why
                elif any(_within(spelled, f) or _within(f, spelled) for other, odoc in projects.items() if other != name
                         for f in _own_folders(other, odoc)):
                    ent.problem = _("it is inside, or holds, another project's folder")
                elif any(_within(real, x) or _within(x, real) for x in include):
                    ent.problem = _("it overlaps a folder the owner's backup settings list (backup.include): ask brunna "
                                    "to move that folder to this declaration")
                else:
                    ent.path = real
            out.append(ent)
    # Across projects only the one inside is refused: the outer one has its own project's name at or above it (the
    # place rules), so a project can't knock out another's entry by declaring a folder inside it (code review, 11-26)
    taken = [e for e in out if e.path]
    for e in taken:
        for o in taken:
            if o is not e and o.project != e.project and _within(e.path, o.path):
                e.problem = _("it is inside {project}'s declared data ({path})", project=o.project, path=o.raw)
    for e in out:
        if e.problem:
            e.path = None
    return out


# ---------- restic's exclude rules ----------

def _match_parts(pat: list[str], parts: list[str]) -> bool:
    """Whether the pattern's components match the start of parts (a match on a folder takes what is below it)."""
    if not pat:
        return True
    if pat[0] == "**":
        return any(_match_parts(pat[1:], parts[i:]) for i in range(len(parts) + 1))
    return bool(parts) and fnmatch.fnmatchcase(parts[0], pat[0]) and _match_parts(pat[1:], parts[1:])


def excluded(path: str | pathlib.Path, pattern: str) -> bool:
    """Whether restic's --exclude <pattern> leaves this absolute path out: components matched one by one (`*` stays
    within one, `**` spans any number), a match on a folder takes everything below it, and a pattern that doesn't
    start with / may match starting at any folder."""
    parts = [x for x in str(path).split("/") if x]
    pat = [x for x in pattern.rstrip("/").split("/") if x]
    if not pat:
        return False
    if pattern.startswith("/"):
        return _match_parts(pat, parts)
    return any(_match_parts(pat, parts[i:]) for i in range(len(parts)))


def size(root: pathlib.Path, patterns: list[str], cap: int | None = None, unreadable: list[str] | None = None) -> int:
    """Bytes of what the backup would take under root (excludes applied, symlinks not followed); stops past cap.
    unreadable, when given, collects what the backup couldn't read (a folder or file the owner can't read)."""
    total = 0
    try:
        top = os.lstat(root)
    except OSError:
        return 0
    if not stat.S_ISDIR(top.st_mode):   # an entry that is one file: os.walk would call it an error, never a file
        if stat.S_ISLNK(top.st_mode) or any(excluded(str(root), x) for x in patterns):
            return 0
        if unreadable is not None and not os.access(root, os.R_OK, follow_symlinks=False):
            unreadable.append(str(root))
        return top.st_size
    onerror = (lambda err: unreadable.append(str(err.filename))) if unreadable is not None else None
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False, onerror=onerror):
        dirnames[:] = [d for d in dirnames if not any(excluded(os.path.join(dirpath, d), x) for x in patterns)]
        for f in filenames:
            fp = os.path.join(dirpath, f)
            if any(excluded(fp, x) for x in patterns):
                continue
            try:
                st = os.lstat(fp)
            except OSError:
                continue
            total += st.st_size
            if unreadable is not None and not os.access(fp, os.R_OK, follow_symlinks=False):
                unreadable.append(fp)
            if cap is not None and total > cap:
                return total
    return total
