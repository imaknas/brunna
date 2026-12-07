"""The platform's folders and refs inside one repo, moved from one spelling of its name to the other
(docs/design/rename-migrate.md, step 3.1): `<git dir>/<name>`, each linked worktree's `<git dir>/worktrees/<n>/<name>`,
`refs/<name>/*` (loose and packed, with their reflogs), the workspace-level `<top>/.<name>/` of the main checkout and
of each linked worktree, and its line in `<git dir>/info/exclude`.

Standard library only, and no git is run: project-git-job.py runs it as the project (`migrate-names` op), and the
migrator runs it directly for the platform's own repos and for a project whose git dir is the platform's to write
(enforce.git: platform). Every step is a rename on the same file system or a file written whole beside and renamed over,
never through a link: a link where one of these folders should be is refused, never followed.

  plan(common, top, src, dst, parts, only, stale) -> {"steps": [...], "kept": [...], "refused": why | None}
  move(common, top, src, dst, parts, only, stale) -> {"moved", "deleted", "kept", "refs", "exclude", "record"}
                       raises Refused; parts: "git" (the git dir's), "workspace" (the folders at the tops), or both;
                       only: the record of an earlier move, from the other spelling: exactly that undone, nothing that
                       was there before it; stale: a fenced project's old workspace folder beside its live one, kept

A folder in the old spelling that holds only caches (rebuilt on their own) beside the new one is deleted, and a new one
that holds only caches gives way to the old one; a ref in both spellings with the same value loses the old one. Anything
else present in both refuses, with both paths.
"""
from __future__ import annotations

import os
import pathlib
import shutil
import stat

# what a per-repo platform folder holds that rebuilds itself (rename-brunna.md: "one holding only cache is a stray")
GIT_CACHES = {"cache", "test-output", "tmp"}
WORKSPACE_CACHES = {"test", "tmp"}


class Refused(Exception):
    pass


def _lexists(p) -> bool:
    return os.path.lexists(p)


def _only(folder: pathlib.Path, caches: set[str]) -> bool:
    try:
        with os.scandir(folder) as it:
            return all(e.name in caches for e in it)
    except OSError:
        return False


def _check_dir(p: pathlib.Path) -> None:
    st = os.lstat(p)
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        raise Refused(f"{p} is not a folder (a link, or a file): left as it is")


def worktree_tops(common: pathlib.Path) -> list[tuple[pathlib.Path, pathlib.Path]]:
    """(admin dir, top folder) of each linked worktree, read from its gitdir file (no git run)."""
    out = []
    wts = common / "worktrees"
    if not wts.is_dir() or wts.is_symlink():
        return out
    for admin in sorted(wts.iterdir()):
        try:
            if admin.is_symlink() or not admin.is_dir():
                continue
            gitdir = (admin / "gitdir").read_text().strip()
        except OSError:
            continue
        out.append((admin, pathlib.Path(gitdir).parent))
    return out


def _folder_step(src: pathlib.Path, dst: pathlib.Path, caches: set[str],
                 stale: bool = False) -> tuple[str, pathlib.Path, pathlib.Path] | None:
    """("rename" | "delete" | "replace" | "keep", src, dst) for one folder, None when there is nothing in the old
    spelling: the old one renamed; deleted when it holds only caches beside the new one; or put in place of a new one
    that holds only caches (what a renderer of the new spelling made since the switch, a fenced project's tmp). Both
    holding more: stale says the new one is the live one (a fenced project's workspace folder, which the platform
    writes only in the new spelling since the switch), so the old one is left ("keep"), else Refused."""
    if not _lexists(src):
        return None
    _check_dir(src)
    if not _lexists(dst):
        return ("rename", src, dst)
    _check_dir(dst)
    if _only(src, caches):
        return ("delete", src, dst)
    if stale:   # the new one is the live one, even holding only caches: never replaced by the old
        return ("keep", src, dst)
    if _only(dst, caches):
        return ("replace", src, dst)
    raise Refused(f"both {src} and {dst} are there, and {src.name} holds more than caches: put them together by hand")


def _folders(common: pathlib.Path, top: pathlib.Path | None, parts) -> list[tuple[str, pathlib.Path, set[str]]]:
    """(key, folder that holds the platform's folder, its caches) for each place one may be. The key names the place
    whatever the spelling and wherever the repo is (a record of what moved stays good after the repo itself moves):
    git:<path in the git dir>, top, or wt:<the linked worktree's admin name>."""
    out = []
    if "git" in parts:
        out.append(("git:.", common, GIT_CACHES))
        out += [(f"git:{a.relative_to(common)}", a, GIT_CACHES) for a, _t in worktree_tops(common)]
    if "workspace" in parts:
        if top:
            out.append(("top", top, WORKSPACE_CACHES))
        out += [(f"wt:{a.name}", t, WORKSPACE_CACHES) for a, t in worktree_tops(common)]
    return out


def _name(base: pathlib.Path, key: str, spelling: str) -> pathlib.Path:
    return base / (spelling if key.startswith("git:") else f".{spelling}")


def _loose_refs(common: pathlib.Path, src: str) -> list[pathlib.Path]:
    base = common / "refs" / src
    if not _lexists(base):
        return []
    _check_dir(base)
    out = []
    for root, dirs, files in os.walk(base):
        for d in dirs:
            if os.path.islink(os.path.join(root, d)):
                raise Refused(f"{os.path.join(root, d)} is a link: left as it is")
        for f in files:
            p = pathlib.Path(root) / f
            if p.is_symlink():
                raise Refused(f"{p} is a link: left as it is")
            out.append(p)
    return sorted(out)


def _packed(common: pathlib.Path) -> tuple[str, list[list[str]]]:
    """(header line or "", [[sha, name, peeled line or ""]])."""
    f = common / "packed-refs"
    if not _lexists(f):
        return "", []
    if f.is_symlink():
        raise Refused(f"{f} is a link: left as it is")
    header, recs = "", []
    for line in f.read_text().splitlines():
        if line.startswith("#"):
            header = line
        elif line.startswith("^") and recs:
            recs[-1][2] = line
        elif " " in line:
            sha, name = line.split(" ", 1)
            recs.append([sha, name, ""])
    return header, recs


def _ref_moves(common: pathlib.Path, src: str, dst: str, only: dict | None = None):
    """(loose moves [(from, to, drop)], the header, the packed records after, the packed names moved [(rel, drop)]).
    only: {rel: "moved" | "dropped"} (a record of an earlier move, undone): just those refs. Raises Refused."""
    if _lexists(common / "reftable"):
        raise Refused(f"{common} keeps its refs in a reftable, which this doesn't edit without git")
    header, recs = _packed(common)
    packed = {name: sha for sha, name, _p in recs}
    loose = []
    for p in _loose_refs(common, src):
        rel = str(p.relative_to(common / "refs" / src))
        if only is not None and only.get(rel) != "moved":
            continue
        to = common / "refs" / dst / rel
        sha = p.read_text().strip()
        there = to.read_text().strip() if to.is_file() and not to.is_symlink() else packed.get(f"refs/{dst}/{rel}")
        if there is not None and there != sha:
            raise Refused(f"refs/{src}/{rel} and refs/{dst}/{rel} are both there and differ: left as they are")
        loose.append((p, to, there is not None))
    moved, out = [], []
    for sha, name, peel in recs:
        if name.startswith(f"refs/{src}/") and (only is None or only.get(name[len(f"refs/{src}/"):]) == "moved"):
            rel = name[len(f"refs/{src}/"):]
            new = f"refs/{dst}/" + rel
            there = packed.get(new)
            to = common / new
            if to.is_file() and not to.is_symlink():
                there = to.read_text().strip()
            if there is not None:
                if there != sha:
                    raise Refused(f"{name} and {new} are both there and differ: left as they are")
                moved.append((rel, True))
                continue   # the same ref already in the new spelling
            moved.append((rel, False))
            name = new
        out.append([sha, name, peel])
    return loose, header, sorted(out, key=lambda r: r[1]), moved


def _exclude_change(common: pathlib.Path, src: str, dst: str) -> tuple[pathlib.Path, str] | None:
    f = common / "info" / "exclude"
    if not f.is_file() or f.is_symlink():
        return None
    lines = f.read_text().splitlines(keepends=True)
    forms = {f".{src}", f"/.{src}", f".{src}/", f"/.{src}/"}
    out = [ln.replace(f".{src}", f".{dst}", 1) if ln.strip() in forms else ln for ln in lines]
    return (f, "".join(out)) if out != lines else None


def _steps(common, top, src: str, dst: str, parts, only: dict | None, stale: bool) -> dict:
    """What a move does, read only: folder steps [(key, what, src, dst)], the refs (_ref_moves), the dropped refs to
    write again (an undo), the reflogs, the exclude file's change. Raises Refused (or OSError)."""
    fold = []
    for key, base, caches in _folders(common, top, parts):
        if only is not None and key not in only.get("folders", ()):
            continue
        if (s := _folder_step(_name(base, key, src), _name(base, key, dst), caches,
                              stale and not key.startswith("git:"))):
            fold.append((key, *s))
    out = {"folders": fold, "loose": [], "header": "", "recs": None, "packed": [], "rewrite": [], "logs": False,
           "exclude": None}
    if "git" in parts:
        refs = None if only is None else only.get("refs", {})
        loose, header, recs, packed = _ref_moves(common, src, dst, refs)
        out.update(loose=loose, header=header, recs=recs if packed else None, packed=packed)
        if refs:
            # a ref the move dropped (the same in both spellings): written again in this one, from the other's value
            have = {name: sha for sha, name, _p in _packed(common)[1]}
            for rel, how in refs.items():
                if how != "dropped":
                    continue
                theirs = common / "refs" / src / rel
                sha = theirs.read_text().strip() if theirs.is_file() and not theirs.is_symlink() \
                    else have.get(f"refs/{src}/{rel}")
                mine = common / "refs" / dst / rel
                if sha and not _lexists(mine) and f"refs/{dst}/{rel}" not in have:
                    out["rewrite"].append((mine, sha))
        out["logs"] = _lexists(common / "logs" / "refs" / src)
        if only is None:
            out["exclude"] = _exclude_change(common, src, dst)
        elif (ex := only.get("exclude")):
            f = common / "info" / "exclude"
            try:
                now = f.read_text() if f.is_file() and not f.is_symlink() else None
            except OSError:
                now = None
            if now is not None and now == ex.get("after"):   # as the move left it: put back whole, else left
                out["exclude"] = (f, ex.get("before", now))
    return out


def plan(common, top, src: str, dst: str, parts=("git", "workspace"), only: dict | None = None,
         stale: bool = False) -> dict:
    """What move() would do, writing nothing: {"steps": [what, …], "kept": [folder, …], "refused": why or None,
    "record": what move() would record}.
    only: a record move() returned, from the other spelling: what it moved, and nothing else, back. stale: a fenced
    project's workspace folder in both spellings, the old one left (kept) instead of refused."""
    common, top = pathlib.Path(common), pathlib.Path(top) if top else None
    try:
        st = _steps(common, top, src, dst, parts, only, stale)
    except (Refused, OSError) as e:
        return {"steps": [], "kept": [], "refused": str(e), "record": None}
    steps = [f"{what} {a}" for _k, what, a, _b in st["folders"] if what != "keep"]
    steps += [f"ref {p.relative_to(common)}" for p, _to, _drop in st["loose"]]
    if st["packed"]:
        steps.append(f"packed-refs refs/{src}/*")
    steps += [f"ref {m.relative_to(common)}" for m, _sha in st["rewrite"]]
    if st["logs"] and (only is None or any(v == "moved" for v in only.get("refs", {}).values())):
        steps.append(f"reflogs logs/refs/{src}")
    if st["exclude"]:
        steps.append(f"exclude {common / 'info' / 'exclude'}")
    record = {"folders": [k for k, what, _a, _b in st["folders"] if what in ("rename", "replace")],
              "refs": {**{str(p.relative_to(common / "refs" / src)): "dropped" if drop else "moved"
                          for p, _to, drop in st["loose"]},
                       **{rel: "dropped" if drop else "moved" for rel, drop in st["packed"]}},
              "exclude": {"before": st["exclude"][0].read_text(), "after": st["exclude"][1]}
              if st["exclude"] and only is None else None}
    return {"steps": steps, "kept": [str(a) for _k, what, a, _b in st["folders"] if what == "keep"], "refused": None,
            "record": record}


def _write_whole(f: pathlib.Path, text: str) -> None:
    mode = os.lstat(f).st_mode & 0o7777 if _lexists(f) else 0o644
    tmp = f.with_name(f".{f.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), mode)
    with os.fdopen(fd, "w") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, f)


def _do_folder(step, out: dict) -> None:
    if step is None:
        return
    what, src, dst = step
    if what == "replace":
        shutil.rmtree(dst)
        out["deleted"].append(str(dst))
    if what in ("rename", "replace"):
        os.rename(src, dst)
        out["moved"].append(f"{src} -> {dst}")
    else:
        shutil.rmtree(src)
        out["deleted"].append(str(src))


def _prune_empty(base: pathlib.Path) -> None:
    if not base.is_dir() or base.is_symlink():
        return
    for root, _dirs, _files in sorted(os.walk(base, topdown=False), key=lambda x: -len(x[0])):
        try:
            os.rmdir(root)
        except OSError:
            pass


def move(common, top, src: str, dst: str, parts=("git", "workspace"), only: dict | None = None,
         stale: bool = False) -> dict:
    """The moves, in the order plan() lists them. Raises Refused before writing anything when plan() would. Returns
    {"moved", "deleted", "kept", "refs", "exclude", "record"}: the record names each folder (by its place's key) and
    each ref moved, and the exclude file before and after, so that only=record from the other spelling undoes exactly
    this move."""
    common, top = pathlib.Path(common), pathlib.Path(top) if top else None
    if (p := plan(common, top, src, dst, parts, only, stale))["refused"]:
        raise Refused(p["refused"])
    st = _steps(common, top, src, dst, parts, only, stale)
    out = {"moved": [], "deleted": [], "kept": [], "refs": 0, "exclude": False,
           "record": {"folders": [], "refs": {}, "exclude": None}}
    rec = out["record"]
    for key, what, a, b in st["folders"]:
        if what == "keep":
            out["kept"].append(str(a))
            continue
        _do_folder((what, a, b), out)
        if what in ("rename", "replace"):
            rec["folders"].append(key)
    moved_rels = []
    for p_, to, drop in st["loose"]:
        rel = str(p_.relative_to(common / "refs" / src))
        if drop:
            p_.unlink()
        else:
            to.parent.mkdir(parents=True, exist_ok=True)
            os.rename(p_, to)
            moved_rels.append(rel)
        rec["refs"][rel] = "dropped" if drop else "moved"
        out["refs"] += 1
    if st["recs"] is not None:
        body = "".join(f"{sha} {name}\n" + (f"{peel}\n" if peel else "") for sha, name, peel in st["recs"])
        _write_whole(common / "packed-refs", (st["header"] + "\n" if st["header"] else "") + body)
        for rel, drop in st["packed"]:
            rec["refs"].setdefault(rel, "dropped" if drop else "moved")
            if not drop:
                moved_rels.append(rel)
        out["refs"] += 1
    for mine, sha in st["rewrite"]:
        mine.parent.mkdir(parents=True, exist_ok=True)
        _write_whole(mine, sha + "\n")
        out["refs"] += 1
    if "git" in parts:
        _prune_empty(common / "refs" / src)
        logs = common / "logs" / "refs" / src
        if _lexists(logs) and not logs.is_symlink():
            wanted = None if only is None else {r for r, v in only.get("refs", {}).items() if v == "moved"}
            for root, _dirs, files in os.walk(logs):
                for f in files:
                    p_ = pathlib.Path(root) / f
                    rel = str(p_.relative_to(logs))
                    if wanted is not None and rel not in wanted:
                        continue
                    to = common / "logs" / "refs" / dst / rel
                    if not _lexists(to):
                        to.parent.mkdir(parents=True, exist_ok=True)
                        os.rename(p_, to)
            if wanted is None:
                shutil.rmtree(logs, ignore_errors=True)
            else:
                _prune_empty(logs)
        if st["exclude"]:
            f, text = st["exclude"]
            before = f.read_text()
            _write_whole(f, text)
            out["exclude"] = True
            rec["exclude"] = {"before": before, "after": text}
    return out
