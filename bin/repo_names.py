"""The platform's folders and refs inside one repo, moved from one spelling of its name to the other
(docs/design/rename-migrate.md, step 3.1): `<git dir>/<name>`, each linked worktree's `<git dir>/worktrees/<n>/<name>`,
`refs/<name>/*` (loose and packed, with their reflogs), the workspace-level `<top>/.<name>/` of the main checkout and
of each linked worktree, and its line in `<git dir>/info/exclude`.

Standard library only, and no git is run: project-git-job.py runs it as the project (`migrate-names` op), and the
migrator runs it directly for the platform's own repos and for a project whose git dir is the platform's to write
(enforce.git: platform). Every step is a rename on the same file system or a file written whole beside and renamed over,
never through a link: a link where one of these folders should be is refused, never followed.

  plan(common, top, src, dst) -> {"steps": [...], "refused": why | None}
  move(common, top, src, dst, parts) -> {"moved": [...], "deleted": [...], "refs": n, "exclude": bool}
                       raises Refused; parts: "git" (the git dir's), "workspace" (the folders at the tops), or both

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


def _folder_step(src: pathlib.Path, dst: pathlib.Path, caches: set[str]) -> tuple[str, pathlib.Path, pathlib.Path] | None:
    """("rename" | "delete" | "replace", src, dst) for one folder, None when there is nothing in the old spelling: the
    old one renamed; deleted when it holds only caches beside the new one; or put in place of a new one that holds only
    caches (what a renderer of the new spelling made since the switch, a fenced project's tmp). Raises Refused."""
    if not _lexists(src):
        return None
    _check_dir(src)
    if not _lexists(dst):
        return ("rename", src, dst)
    _check_dir(dst)
    if _only(src, caches):
        return ("delete", src, dst)
    if _only(dst, caches):
        return ("replace", src, dst)
    raise Refused(f"both {src} and {dst} are there, and {src.name} holds more than caches: put them together by hand")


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


def _ref_moves(common: pathlib.Path, src: str, dst: str):
    """(loose moves [(from, to, drop)], the packed records after, whether packed-refs changes). Raises Refused."""
    if _lexists(common / "reftable"):
        raise Refused(f"{common} keeps its refs in a reftable, which this doesn't edit without git")
    header, recs = _packed(common)
    packed = {name: sha for sha, name, _p in recs}
    loose = []
    for p in _loose_refs(common, src):
        rel = p.relative_to(common / "refs" / src)
        to = common / "refs" / dst / rel
        sha = p.read_text().strip()
        there = to.read_text().strip() if to.is_file() and not to.is_symlink() else packed.get(f"refs/{dst}/{rel}")
        if there is not None and there != sha:
            raise Refused(f"refs/{src}/{rel} and refs/{dst}/{rel} are both there and differ: left as they are")
        loose.append((p, to, there is not None))
    changed, out = False, []
    for sha, name, peel in recs:
        if name.startswith(f"refs/{src}/"):
            new = f"refs/{dst}/" + name[len(f"refs/{src}/"):]
            there = packed.get(new)
            to = common / new
            if to.is_file() and not to.is_symlink():
                there = to.read_text().strip()
            changed = True
            if there is not None:
                if there != sha:
                    raise Refused(f"{name} and {new} are both there and differ: left as they are")
                continue   # the same ref already in the new spelling
            name = new
        out.append([sha, name, peel])
    return loose, header, sorted(out, key=lambda r: r[1]), changed


def _exclude_change(common: pathlib.Path, src: str, dst: str) -> tuple[pathlib.Path, str] | None:
    f = common / "info" / "exclude"
    if not f.is_file() or f.is_symlink():
        return None
    lines = f.read_text().splitlines(keepends=True)
    forms = {f".{src}", f"/.{src}", f".{src}/", f"/.{src}/"}
    out = [ln.replace(f".{src}", f".{dst}", 1) if ln.strip() in forms else ln for ln in lines]
    return (f, "".join(out)) if out != lines else None


def plan(common, top, src: str, dst: str, parts=("git", "workspace")) -> dict:
    """What move() would do, writing nothing: {"steps": [what, …], "refused": why or None}."""
    common, top = pathlib.Path(common), pathlib.Path(top) if top else None
    steps: list[str] = []
    try:
        if "git" in parts:
            for d in [common, *(a for a, _t in worktree_tops(common))]:
                if (s := _folder_step(d / src, d / dst, GIT_CACHES)):
                    steps.append(f"{s[0]} {s[1]}")
            loose, _h, _recs, changed = _ref_moves(common, src, dst)
            steps += [f"ref {p.relative_to(common)}" for p, _to, _drop in loose]
            if changed:
                steps.append(f"packed-refs refs/{src}/*")
            if _lexists(common / "logs" / "refs" / src):
                steps.append(f"reflogs logs/refs/{src}")
            if _exclude_change(common, src, dst):
                steps.append(f"exclude {common / 'info' / 'exclude'}")
        if "workspace" in parts:
            for t in [*([top] if top else []), *(t for _a, t in worktree_tops(common))]:
                if (s := _folder_step(t / f".{src}", t / f".{dst}", WORKSPACE_CACHES)):
                    steps.append(f"{s[0]} {s[1]}")
    except (Refused, OSError) as e:
        return {"steps": steps, "refused": str(e)}
    return {"steps": steps, "refused": None}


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


def move(common, top, src: str, dst: str, parts=("git", "workspace")) -> dict:
    """The moves, in the order plan() lists them. Raises Refused before writing anything when plan() would."""
    common, top = pathlib.Path(common), pathlib.Path(top) if top else None
    if (p := plan(common, top, src, dst, parts))["refused"]:
        raise Refused(p["refused"])
    out = {"moved": [], "deleted": [], "refs": 0, "exclude": False}
    if "git" in parts:
        for d in [common, *(a for a, _t in worktree_tops(common))]:
            _do_folder(_folder_step(d / src, d / dst, GIT_CACHES), out)
        loose, header, recs, changed = _ref_moves(common, src, dst)
        for p, to, drop in loose:
            if drop:
                p.unlink()
            else:
                to.parent.mkdir(parents=True, exist_ok=True)
                os.rename(p, to)
            out["refs"] += 1
        if changed:
            body = "".join(f"{sha} {name}\n" + (f"{peel}\n" if peel else "") for sha, name, peel in recs)
            _write_whole(common / "packed-refs", (header + "\n" if header else "") + body)
            out["refs"] += 1
        _prune_empty(common / "refs" / src)
        logs = common / "logs" / "refs" / src
        if _lexists(logs) and not logs.is_symlink():
            for root, _dirs, files in os.walk(logs):
                for f in files:
                    p = pathlib.Path(root) / f
                    to = common / "logs" / "refs" / dst / p.relative_to(logs)
                    if not _lexists(to):
                        to.parent.mkdir(parents=True, exist_ok=True)
                        os.rename(p, to)
            shutil.rmtree(logs, ignore_errors=True)
        if (ex := _exclude_change(common, src, dst)):
            _write_whole(*ex)
            out["exclude"] = True
    if "workspace" in parts:
        for t in [*([top] if top else []), *(t for _a, t in worktree_tops(common))]:
            _do_folder(_folder_step(t / f".{src}", t / f".{dst}", WORKSPACE_CACHES), out)
    return out
