"""Where an instance still finds something by an old name (docs/design/rename-migrate.md, "The inventory"): read for
brunna migrate-names' plan, its --verify, and doctor's one look at an instance with no migrated stamp.

  layout() -> plan            what would move, computed from the instance as it is now: each folder that moves (old
                              path, new path or None when it keeps its name), the settings file, the repos
  scan(plan, after) -> [hit]  every place that holds an old path or name, each with a class:
                                moved      a folder or file still under its old name (it is renamed)
                                rewritten  a platform setting, or a file the platform renders or owns
                                rebuilt    a cache or a render, made again by the re-render
                                owner's    the owner's own files and the user-level files: written only on a terminal yes
                                foreign    a unit the platform didn't write: never touched, listed for the owner
                                history    kept for good (bus events, git history, digests, notes, records)
                                unknown    nowhere to put it: refuses, with its path
                              after: the folders are looked for at their new places (--verify); the old names are
                              searched for all the same, without following any link
  blocking(hits, after) -> [hit]
                              what refuses: unknown always; after the move, every hit that isn't history
  stamp() / write_stamp(release, how, kept)
                              the migrated stamp (hubconf.migrated_stamp()): later releases check it instead of running
                              the inventory again

A secret's content is never read: a secret that holds a path can't be found, and the plan says so with the secrets'
names. A user-level file's hits are named by file and line, never with the line's text (it may hold a token).
"""
from __future__ import annotations

import datetime
import errno
import json
import os
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import hubconf  # noqa: E402
import i18n  # noqa: E402
import names  # noqa: E402

_ = i18n.domain(__file__)

CLASSES = ("moved", "rewritten", "rebuilt", "owner's", "foreign", "history", "unknown")
BLOCKS_AFTER = ("moved", "rewritten", "rebuilt", "owner's", "foreign", "unknown")


def hit(cls: str, where, what: str) -> dict:
    return {"cls": cls, "where": str(where), "what": what}


# ---------- the plan ----------

def _renamed(p: pathlib.Path | None, old: str, new: str) -> str | None:
    """p's new path when its last part is exactly the old default name, in the same parent; any other name is the
    owner's choice and is kept."""
    return str(p.with_name(new)) if p is not None and p.name == old else None


def _origin_url(checkout: pathlib.Path) -> str:
    """remote.origin.url read from the checkout's .git/config (no git run: doctor's quick look runs no command)."""
    try:
        text = (checkout / ".git" / "config").read_text()
    except OSError:
        return ""
    section = None
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("["):
            section = s
        elif section and re.fullmatch(r'\[remote\s+"origin"\]', section) and re.match(r"url\s*=", s):
            return s.split("=", 1)[1].strip().strip('"')
    return ""


def _origin(checkout: pathlib.Path) -> dict:
    """The checkout's origin when it is a bare repo on this machine named after the old product name."""
    url = _origin_url(checkout)
    path = url[len("file://"):] if url.startswith("file://") else url
    if not path or ":" in path.split("/")[0] or not (path.startswith(("/", "~"))):
        return {"url": url, "old": None, "new": None}
    p = pathlib.Path(os.path.expanduser(path))
    new = _renamed(p, f"{names.old('product')}.git", f"{names.new('product')}.git")
    return {"url": url, "old": str(p), "new": new, "url_new": url.replace(str(p), new) if new and str(p) in url else new}


def share_venv(spelling: str) -> pathlib.Path:
    return pathlib.Path.home() / ".local" / "share" / spelling / "python"


def projects_plan() -> list[dict]:
    """Every registered project's repo: name, workspace, git common dir, whether it is sandboxed, whether its git dir is
    the platform's to write (enforce.git: platform)."""
    import gitdirs
    import isolation
    import registry
    out = []
    for name, doc in sorted(hubconf.projects().items()):
        if not isinstance(doc, dict) or doc.get("type") in ("platform", "module"):
            continue
        ws = registry.dirs(doc).get("workspace")
        if not ws or not pathlib.Path(ws).is_dir():
            continue
        found = gitdirs.dirs(ws)
        if not found or found.top != pathlib.Path(ws).resolve():
            continue
        enforce = doc.get("enforce") or {}
        out.append({"name": name, "workspace": str(ws), "common": str(found.common),
                    "sandboxed": bool(isolation.sandboxed({**doc, "name": name})),
                    "fenced": enforce.get("git") == "platform"})
    return out


def platform_repos(checkout: pathlib.Path) -> list[dict]:
    """The repos the platform owns, whose per-repo folders it moves itself: its checkout, the config repo, the memory
    bare repos and memory copies."""
    out = [{"name": "checkout", "common": str(checkout / ".git"), "top": str(checkout)}]
    cfg = hubconf.config_dir()
    if (cfg / ".git").is_dir() and cfg.resolve() != checkout:
        out.append({"name": "config", "common": str(cfg / ".git"), "top": str(cfg)})
    for key, bare in (("git_origin", True), ("memory_copies", False)):
        base = hubconf.p(key)
        if not base or not base.is_dir():
            continue
        for d in sorted(base.iterdir()):
            if d.is_symlink() or not d.is_dir():
                continue
            if bare and (d / "HEAD").is_file():
                out.append({"name": d.name, "common": str(d), "top": None})
            elif not bare and (d / ".git").is_dir():
                out.append({"name": d.name, "common": str(d / ".git"), "top": str(d)})
    return out


def layout() -> dict:
    """The plan, from the instance as it is now (hubconf's paths, read at import). A move the owner declined (the
    checkout, the origin; the migrated stamp's "kept") isn't planned again."""
    po, pn = names.old("product"), names.new("product")
    checkout = hubconf.MAIN.resolve()
    inst = hubconf.instance_home()
    settings = hubconf.config_path()
    bus, evals = hubconf.p("bus_dir"), hubconf.evals_path()
    venv_old, venv_new = share_venv(names.old("share_dir")), share_venv(names.new("share_dir"))
    plan = {
        "checkout": {"old": str(checkout), "new": _renamed(checkout, po, pn)},
        "origin": _origin(checkout),
        "instance": {"old": str(inst) if inst else None, "new": _renamed(inst, f".{po}", f".{pn}")},
        "settings": {"old": str(settings), "new": str(settings.with_name(names.new("config_file")))
                     if settings.name == names.old("config_file") else None},
        "bus": {"old": str(bus) if bus else None, "new": _renamed(bus, f"{po}-bus", f"{pn}-bus"),
                "raw": hubconf.get("bus_dir")},
        "evals": {"old": str(evals) if evals else None, "new": _renamed(evals, f"{po}-evals", f"{pn}-evals"),
                  "raw": hubconf.get("evals_dir")},
        "venv": {"old": str(venv_old), "new": str(venv_new)}
        if venv_old.is_dir() and not os.path.lexists(venv_new) else {"old": str(venv_old), "new": None},
        "projects": projects_plan(),
        "platform_repos": platform_repos(checkout),
        "state": str(hubconf.STATE),
        "config": str(hubconf.config_dir()),
        "secrets": str(hubconf.secrets_dir()),
    }
    for key in (stamp() or {}).get("kept") or []:
        if key in ("checkout", "origin") and plan[key].get("old") in (stamp() or {}).get("kept_paths", {}).get(key, []):
            plan[key]["new"] = None
    # a folder inside another that moves goes with it: its own entry is only the setting that names it
    for key in ("bus", "evals"):
        old = plan[key]["old"]
        for outer in ("instance", "checkout"):
            o = plan[outer]
            if old and o["old"] and o["new"] and (old + "/").startswith(o["old"] + "/") and not plan[key]["new"]:
                plan[key]["inside"] = outer
    return plan


def moving(plan: dict) -> list[tuple[str, str, str]]:
    """(key, old path, new path) of each folder that moves."""
    return [(k, plan[k]["old"], plan[k]["new"]) for k in ("checkout", "instance", "bus", "evals", "origin", "venv")
            if plan.get(k, {}).get("old") and plan[k].get("new")]


def here(plan: dict, key: str, after: bool) -> pathlib.Path | None:
    """Where a folder is: its new place after the move (when it moves), else its old one."""
    e = plan.get(key) or {}
    p = e.get("new") if after and e.get("new") else e.get("old")
    return pathlib.Path(p) if p else None


def relocate(plan: dict, path, after: bool) -> pathlib.Path:
    """A path under a folder that moves, at that folder's new place after the move."""
    p = str(path)
    if after:
        for _k, old, new in moving(plan):
            if p == old or p.startswith(old + "/"):
                return pathlib.Path(new + p[len(old):])
    return pathlib.Path(p)


# ---------- searching ----------

def needles(plan: dict, after: bool = False) -> list[tuple[str, re.Pattern]]:
    """(old path, a pattern for it as a path: absolute, through its real path, and in its ~/ form), for each folder
    that moves and the old venv. Not followed by more of a name: ~/<old> matches ~/<old>/x, not ~/<old>-bus.
    after: not the origin's while the link at its old path stands (until --finish): the sandbox policy denies every
    entry under git_origin by name, the link included, and that deny is wanted."""
    home = str(pathlib.Path.home())
    out = []
    for k, old, _new in moving(plan):
        if after and k == "origin" and os.path.islink(old):
            continue
        forms = {old, os.path.realpath(old) if not os.path.islink(old) else old}
        forms |= {"~" + f[len(home):] for f in list(forms) if f.startswith(home + "/")}
        rx = re.compile("(?:" + "|".join(re.escape(f) for f in sorted(forms, key=len, reverse=True)) + r")(?![\w.-])")
        out.append((old, rx))
    return out


class Unread(str):
    """Why a file that is there couldn't be read (said as a hit: a file passed over isn't a clean one)."""


class Undecoded(bytes):
    """A file's bytes that aren't UTF-8 text (a .DS_Store, a UTF-16 file): not one the platform writes, and passed over
    unless it names an old path in a text encoding (names_in_bytes), which the migration could neither change nor check
    (the contract, 5)."""


def names_in_bytes(data: bytes, ndl) -> bool:
    """data names one of the old paths (absolute or in its ~/ form) as UTF-8 or UTF-16 text."""
    home = str(pathlib.Path.home())
    for old, _rx in ndl:
        forms = {old} | ({"~" + old[len(home):]} if old.startswith(home + "/") else set())
        if any(f.encode(enc) in data for f in forms for enc in ("utf-8", "utf-16-le", "utf-16-be")):
            return True
    return False


def hidden_name(text: str, ndl) -> bool:
    """UTF-8 text with a NUL in it that names an old path only as UTF-16 (a UTF-16 file with no byte-order mark, its
    letters all ASCII): not text the migration could change or check either."""
    return "\0" in text and names_in_bytes(text.encode("utf-8"), ndl)


def _read_text(p: pathlib.Path) -> str | None:
    """The file's text; None when it isn't there, isn't a regular file, isn't UTF-8 text or can't be read (_read_or_why
    says which). A link is read through to the file it names, without changing anything."""
    got = _read_or_why(p)
    return got if isinstance(got, str) and not isinstance(got, Unread) else None


def _read_or_why(p: pathlib.Path) -> str | Unread | Undecoded | None:
    """The file's text (strict UTF-8; a NUL in it is text too); None when it isn't there or isn't a file; Undecoded (its
    bytes) when it isn't UTF-8 text; Unread when it is a file that couldn't be read (a link to nothing readable, no
    permission)."""
    try:
        if not os.path.lexists(p):
            return None
        if p.is_symlink() and not p.exists():
            return Unread(_("not read: a link to {target}, which isn't there", target=os.readlink(p)))
        if not p.is_file():
            return None
        data = p.read_bytes()
    except OSError as e:
        return Unread(_("not read: {error}", error=e.strerror or e))
    try:
        return data.decode("utf-8")   # strictly: a byte the migration couldn't write back as it was is never read past
    except UnicodeDecodeError:
        return Undecoded(data)


def read_owned(p: pathlib.Path) -> str:
    """A file the migration reads to change or turn back (an owner's, a tool's, a user-level or rules file, the
    platform's own settings): its bytes as strict UTF-8, line endings as they are, so that write_owned of the same text
    gives the same bytes. OSError or UnicodeDecodeError when it can't be."""
    return pathlib.Path(p).read_bytes().decode("utf-8")


def write_owned(p: pathlib.Path, text: str | bytes, mode: int | None = None) -> None:
    """text as the file's bytes, nothing translated (read_owned's inverse), written whole (hubconf.write_atomic). A link
    is refused, never replaced by a copy of what it names (the preflight refuses links; one made since is met here)."""
    p = pathlib.Path(p)
    if p.is_symlink():
        raise OSError(errno.ELOOP, _("a link: not written"), str(p))
    hubconf.write_atomic(p, text.encode("utf-8") if isinstance(text, str) else text, mode=mode)


def find(text: str, ndl) -> list[int]:
    """Line numbers holding any of the old paths."""
    return [i for i, line in enumerate(text.splitlines(), 1) if any(rx.search(line) for _o, rx in ndl)]


def _file_hits(p: pathlib.Path, cls: str, ndl, show: bool = True) -> list[dict]:
    text = _read_or_why(p)
    if text is None:
        return []
    if isinstance(text, Undecoded):
        return [{**hit(cls, p, _("not read: not UTF-8 text, and it names an old path")), "unread": True}] \
            if names_in_bytes(text, ndl) else []
    if isinstance(text, Unread):
        return [{**hit(cls, p, str(text)), "unread": True}]
    lines = find(text, ndl)
    if not lines and hidden_name(text, ndl):
        return [{**hit(cls, p, _("not read: not UTF-8 text, and it names an old path")), "unread": True}]
    if not lines:
        return []
    what = _("line {lines}", lines=", ".join(map(str, lines[:8])) + (" …" if len(lines) > 8 else ""))
    return [hit(cls, p, what)]


def _env_hits(p: pathlib.Path, cls: str) -> list[dict]:
    """The old spellings of the platform's variables in an owner's file (run: lines, services.tsv, shell lines)."""
    text = _read_text(p)
    if text is None:
        return []
    prefixes = sorted({names.env_old(x)[:-len(x)] for x in ("ROOT", "PROJECT")})
    rx = re.compile(r"\b(?:" + "|".join(map(re.escape, prefixes)) + r")[A-Z][A-Z_]*")
    lines = [i for i, line in enumerate(text.splitlines(), 1) if rx.search(line)]
    return [hit(cls, p, _("an old spelling of the platform's variables, line {lines}",
                          lines=", ".join(map(str, lines[:8]))))] if lines else []


def _link_hits(folder: pathlib.Path, ndl, cls: str = "rewritten", depth: int = 1) -> list[dict]:
    """Links in folder (to depth levels) whose target names an old path; read with readlink, never followed."""
    out = []
    if not folder.is_dir() or folder.is_symlink():
        return out
    try:
        entries = sorted(folder.iterdir())
    except OSError:
        return out
    for e in entries:
        if e.is_symlink():
            target = os.readlink(e)
            if any(rx.search(target) for _o, rx in ndl):
                out.append(hit(cls, e, _("a link to {target}", target=target)))
        elif depth > 1 and e.is_dir():
            out += _link_hits(e, ndl, cls, depth - 1)
    return out


def _worktree_tool_links(top: pathlib.Path, ndl) -> list[dict]:
    """A linked worktree's links in the coding agents' folders naming an old path (worktree-memory.sh's link to the
    main checkout's settings file): re-pointed by the render (migrate_names.link_folders), so never left dangling."""
    import runtime_ports
    return [h for t in runtime_ports.tool_folders() for h in _link_hits(top / t, ndl)]


def _rules_hits(folder: pathlib.Path, ndl) -> list[dict]:
    """Each rules file in folder, whole: the platform's block is rebuilt, the owner's lines are the owner's."""
    import runtime_ports
    out = []
    for name in runtime_ports.rules_file_names():
        f = folder / name
        text = _read_or_why(f)
        if text is None:
            continue
        if isinstance(text, Undecoded) or (isinstance(text, str) and not find(text, ndl) and hidden_name(text, ndl)):
            if names_in_bytes(text if isinstance(text, bytes) else text.encode("utf-8"), ndl):
                out.append({**hit("owner's", f, _("not read: not UTF-8 text, and it names an old path")), "unread": True})
            continue
        if isinstance(text, Unread):
            out.append({**hit("owner's", f, str(text)), "unread": True})
            continue
        inside, mine, theirs = False, [], []
        begins = {names.block(s)[0] for s in names.all("marker")}
        ends = {names.block(s)[1] for s in names.all("marker")}
        for i, line in enumerate(text.splitlines(), 1):
            if line.strip() in begins:
                inside = True
            hits = any(rx.search(line) for _o, rx in ndl)
            if hits:
                (mine if inside else theirs).append(i)
            if line.strip() in ends:
                inside = False
        if mine:
            out.append(hit("rebuilt", f, _("the platform's block, line {lines}", lines=", ".join(map(str, mine[:8])))))
        if theirs:
            out.append(hit("owner's", f, _("your lines outside the platform's block, line {lines}",
                                           lines=", ".join(map(str, theirs[:8])))))
    return out


def unit_folder() -> pathlib.Path:
    import systemd_units
    return pathlib.Path.home() / "Library" / "LaunchAgents" if sys.platform == "darwin" else systemd_units.UNIT_DIR


def platform_label(label: str, recorded: set[str]) -> bool:
    return label in recorded or any(label.startswith((u + "-", u + ".")) for u in names.all("unit"))


def recorded_units(state: pathlib.Path) -> set[str]:
    try:
        rec = json.loads((state / "service-units.json").read_text())
    except (OSError, ValueError):
        return set()
    return set(rec) if isinstance(rec, dict) else set()


def unit_files(state: pathlib.Path) -> list[tuple[str, pathlib.Path]]:
    """(label, file) of every unit file in the unit folder."""
    d = unit_folder()
    if not d.is_dir():
        return []
    out = []
    for f in sorted(d.iterdir()):
        if f.suffix in (".plist", ".service", ".timer") and not f.is_symlink():
            out.append((f.name[: -len(f.suffix)], f))
    return out


def _hooks_hits(p: dict, ndl) -> list[dict]:
    """The git hooks the platform rendered in a project's repo (its commit gate), read as the project."""
    import project_git
    try:
        got = project_git.data(p["name"], p["workspace"], "hooks", p["workspace"], "pre-commit", "commit-msg",
                               "pre-push", "post-merge")
    except project_git.Unavailable as e:
        # not read is never clean: named, for the owner to look at
        return [{**hit("owner's", pathlib.Path(p["common"]) / "hooks", _("not read: {error}", error=str(e)[:200])),
                 "unread": True}]
    out = []
    for name, text in ((got or {}).get("hooks") or {}).items():
        if isinstance(text, str) and find(text, ndl):
            out.append(hit("rebuilt", pathlib.Path(p["common"]) / "hooks" / name, _("a hook the platform renders")))
    return out


def tool_files(plan: dict) -> list[tuple[pathlib.Path, bool]]:
    """(file, rendered) for every file at the top of a coding agent's folder in each project and its worktrees: rendered
    when the platform renders it whole for that project (runtime_ports.rendered_tool_files), else the project owner's.
    A worktree's link to the main checkout's file of the same name (worktree-memory.sh's) isn't one of its own: the
    file it names is listed, and handled, from the main checkout (the migration never writes the link)."""
    import repo_names
    import runtime_ports
    out = []
    for p in plan["projects"]:
        rendered = runtime_ports.rendered_tool_files(bool(p.get("sandboxed")))
        ws = pathlib.Path(p["workspace"])
        tops = [ws, *(t for _a, t in repo_names.worktree_tops(pathlib.Path(p["common"])) if t.is_dir())]
        for top in tops:
            for t in runtime_ports.tool_folders():
                folder = top / t
                if folder.is_symlink():
                    out.append((folder, False))   # a link to a folder: never written through, refused by name
                    continue
                if not folder.is_dir():
                    continue
                for f in sorted(folder.iterdir()):
                    if top != ws and f.is_symlink() and _main_tool_file(ws, t, f.name) \
                            and os.path.realpath(f) == os.path.realpath(ws / t / f.name):
                        continue
                    if f.is_file() or f.is_symlink():
                        out.append((f, f"{t}/{f.name}" in rendered))
    return out


def _main_tool_file(ws: pathlib.Path, t: str, name: str) -> bool:
    """ws/t/name is a file tool_files lists from the main checkout: its folder a real one (no link), itself a file."""
    folder, f = ws / t, ws / t / name
    return folder.is_dir() and not folder.is_symlink() and f.is_file() and not f.is_symlink()


def scan(plan: dict, after: bool = False, user: bool = True, hooks: bool = True, back=None) -> list[dict]:
    """Every hit (the module's header). Reads files only; runs git only in the platform's own repos, and a project's
    hooks through project_git, as the project (hooks False: not read, doctor's quick look).
    back: needles for the new paths, after a rollback (migrate-names' leftovers): the same files the platform renders
    and writes, looked at where they are again (the old places), for a new path; the forward run's own rules (the
    folders and refs still to move, the old command's wrapper, the owner's files, which the rollback's journal names)
    aren't applied, and only the platform's classes are returned, with the projects' tool files of any class."""
    import repo_names
    import runtime_ports
    if back is not None:
        after, user = False, False
    ndl = needles(plan, after) if back is None else back
    out: list[dict] = []
    po, pn = names.old("repo_dir"), names.new("repo_dir")

    # the folders themselves, and the settings file's name
    for key, old, new in moving(plan) if back is None else []:
        if not after and os.path.lexists(old) and not os.path.islink(old):
            out.append(hit("moved", old, _("moves to {new}", new=new)))
        if after and key != "venv" and os.path.lexists(old) and not os.path.islink(old):   # the old venv: until --finish
            out.append(hit("moved", old, _("still there; it should have moved to {new}", new=new)))
    s = plan["settings"]
    if s.get("new") and back is None:
        cur = relocate(plan, s["old"], after)
        if os.path.lexists(cur):
            out.append(hit("moved", cur, _("becomes {name}", name=names.new("config_file"))))

    # the settings file: its path values are the platform's
    cfg = relocate(plan, plan["config"], after)
    settings = cfg / names.new("config_file") if after and s.get("new") else relocate(plan, s["old"], after)
    out += _file_hits(settings, "rewritten", ndl)

    # the rest of config: the owner's (registry, services.tsv, schedule, notes); old variable spellings too
    if cfg.is_dir():
        for f in sorted(cfg.rglob("*")) if back is None else []:
            if ".git" in f.relative_to(cfg).parts or f == settings or f.name in names.all("config_file") or not f.is_file():
                continue
            out += _file_hits(f, "owner's", ndl)
            if f.suffix in (".yaml", ".yml", ".tsv", ".sh"):
                out += _env_hits(f, "owner's")
        git_cfg = cfg / ".git" / "config"
        out += _file_hits(git_cfg, "rewritten", ndl)

    # secrets: names only, never content
    # (said by the plan: secrets_note)

    # the checkout: its own config, worktrees' gitdir files, links, rules files, and what its state renders
    checkout = here(plan, "checkout", after)
    if checkout and checkout.is_dir():
        out += _file_hits(checkout / ".git" / "config", "rewritten", ndl)
        hp = checkout / ".hub-home"
        out += _file_hits(hp, "rewritten", ndl)
        for admin, top in repo_names.worktree_tops(checkout / ".git"):
            out += _file_hits(admin / "gitdir", "rewritten", ndl)
            if top.is_dir():
                out += _file_hits(top / ".git", "rewritten", ndl)
                out += _link_hits(top, ndl)
                out += _worktree_tool_links(top, ndl)
                out += _rules_hits(top, ndl)
        out += _link_hits(checkout, ndl)
        for sub in (".logs", ".state", ".state/status"):
            out += _link_hits(checkout / sub, ndl)
        out += _rules_hits(checkout, ndl)
        state = checkout / ".state"
        for rel in ("service-units.json", "rendered-services.json"):
            out += _file_hits(state / rel, "rebuilt", ndl)
        rs = state / "rendered-settings"
        if rs.is_dir():
            for f in sorted(rs.rglob("*")):
                rel = f.relative_to(rs).parts
                if "saved" in rel:
                    continue
                # the texts rendered for a runtime's sessions, by their sha: the record a session that started under
                # one of them is checked against, kept
                hist = len(rel) == 3 and rel[0] == "sessions" and f.suffix == ".txt"
                out += _file_hits(f, "history" if hist else "rebuilt", ndl)
        for f in sorted((checkout / ".shared" / "registry").glob("*.json")) if (checkout / ".shared").is_dir() else []:
            out += _file_hits(f, "rebuilt", ndl)

    # units: the platform's are rendered again; another's is the owner's to look at
    state = relocate(plan, plan["state"], after)
    rec = recorded_units(state)
    for label, f in unit_files(state):
        found = _file_hits(f, "rewritten" if platform_label(label, rec) else "foreign", ndl)
        out += found

    # wrappers
    for d in dict.fromkeys([pathlib.Path.home() / ".local" / "bin", hubconf.cli_folder()]):
        for name in names.all("cli"):
            w = d / name
            out += _file_hits(w, "rewritten", ndl)
            if back is not None:
                continue
            if name == names.old("cli") and os.path.lexists(w) and not after:
                out.append(hit("rewritten", w, _("the old command's wrapper: removed")))
            elif name == names.old("cli") and os.path.lexists(w) and after:
                out.append(hit("rewritten", w, _("the old command's wrapper is still there")))

    # projects: per-repo folders, tool settings, rules files, links at the top, rendered hooks
    for p in plan["projects"]:
        ws = pathlib.Path(p["workspace"])
        # a fenced project's live workspace folder is the new spelling's (policy.platform_dir): an old one beside it is
        # stale, the owner's to look at, never a refusal of the whole migration
        step = repo_names.plan(p["common"], ws, po, pn, stale=bool(p.get("fenced"))) if back is None else \
            {"refused": None, "steps": []}
        if step["refused"]:
            out.append(hit("unknown", ws, step["refused"]))
        elif step["steps"]:
            out.append(hit("moved", ws, _("{n} of the platform's folders or refs in the old spelling",
                                          n=len(step["steps"]))))
        for k in step.get("kept") or []:
            out.append(hit("foreign", k, _("the old spelling's folder beside the live one, unused since the project's "
                                           "switch: left; look at it and delete it")))
        tops = [ws, *(t for _a, t in repo_names.worktree_tops(pathlib.Path(p["common"])) if t.is_dir())]
        for top in tops:
            if top != ws:
                out += _rules_hits(top, ndl)
                out += _link_hits(top, ndl)
                out += _worktree_tool_links(top, ndl)
        out += _rules_hits(ws, ndl)
        out += _link_hits(ws, ndl)
        if hooks:
            out += _hooks_hits(p, ndl)
    # the coding agents' folders in the projects: what the platform renders is rebuilt; any other file there (a project's
    # own settings.json) is the owner's, shown and asked (migrate_names.owners_class)
    for f, rendered in tool_files(plan):
        out += [{**h, "tool": True} for h in _file_hits(f, "rebuilt" if rendered else "owner's", ndl)]
    for r in plan["platform_repos"] if back is None else []:
        common = relocate(plan, r["common"], after)
        top = relocate(plan, r["top"], after) if r.get("top") else None
        step = repo_names.plan(common, top, po, pn)
        if step["refused"]:
            out.append(hit("unknown", common, step["refused"]))
        elif step["steps"]:
            out.append(hit("moved", common, _("{n} of the platform's folders or refs in the old spelling",
                                              n=len(step["steps"]))))

    # the user-level files the platform knows (hooks, a folder marketplace, per-folder entries): the owner's, by line
    if user:
        for f in runtime_ports.settings_files():
            out += _file_hits(pathlib.Path(f), "owner's", ndl)
        # the migration's reader: a runtime whose settings can't be read is never taken for one with none registered
        for runtime, (got, bad) in runtime_ports.mcp_registrations_everywhere().items():
            for b in bad:
                # blocks (--verify never clean while it can't be read); the preflight says it once, by foreign_mcp
                out.append({**hit("unknown", b.get("file") or runtime,
                                  _("{tool}: its MCP registrations can't be read ({why})", tool=runtime,
                                    why=b["why"][:300])), "mcp": True})
            for r in got:
                if r.get("name") == names.old("cli"):
                    out.append(hit("owner's", runtime, _("the MCP server registered as {name}", name=r["name"])))
    if back is not None:
        # a file that couldn't be read is never clean, the owner's class or not: unknown, as forward it blocks
        out = [{**h, "cls": "unknown"} if h.get("unread") else h for h in out]
        # and the projects' files in the coding agents' folders whatever their class: the preflight refused while any
        # named a new path, so one that does now is left (a render back whose sync-local-setup failed, say)
        out = [h for h in out if h["cls"] in ("rewritten", "rebuilt", "unknown") or h.get("tool")]
    return out


def secrets_note(plan: dict) -> list[str]:
    """The secret files' names: their content is never read, so a path in one can't be found."""
    d = pathlib.Path(plan["secrets"])
    try:
        return sorted(str(f.relative_to(d)) for f in d.rglob("*") if f.is_file() and "tmp" not in f.relative_to(d).parts)
    except OSError:
        return []


def blocking(hits: list[dict], after: bool) -> list[dict]:
    return [h for h in hits if h["cls"] == "unknown" or after and h["cls"] in BLOCKS_AFTER]


# ---------- the migrated stamp ----------

def stamp() -> dict | None:
    try:
        doc = json.loads(hubconf.migrated_stamp().read_text())
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def write_stamp(release: str, how: str, kept: dict | None = None) -> None:
    """kept: {key: path} of a move the owner declined (the checkout, the origin), so that layout() doesn't plan it again
    at that path. A stamp written again keeps the ones it had."""
    was = stamp() or {}
    paths = {k: list(v) for k, v in (was.get("kept_paths") or {}).items() if isinstance(v, list)}
    for k, path in (kept or {}).items():
        paths.setdefault(k, [])
        if path not in paths[k]:
            paths[k].append(path)
    doc = {"release": release, "at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"), "by": how}
    if paths:
        doc["kept"] = sorted(paths)
        doc["kept_paths"] = paths
    hubconf.write_atomic(hubconf.migrated_stamp(), json.dumps(doc, indent=1) + "\n")


def clean_now() -> tuple[bool, list[dict]]:
    """Whether this instance finds nothing by an old name (doctor, on an instance with no stamp): nothing would move and
    no hit is anything but history."""
    plan = layout()
    hits = scan(plan, user=False, hooks=False)
    return (not moving(plan) and not plan["settings"].get("new")
            and not [h for h in hits if h["cls"] != "history"]), hits
