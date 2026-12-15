#!/bin/sh -c exec${IFS}"${0%/*}/py"${IFS}"$0"${IFS}"$@"
"""A branch call's export and its result, neutral (docs/design/delegated-branches.md D2, D3): no runtime's syntax here;
the runtime adapters import the scan from this module, so the check before a run and the one after it are the same code.

  base(project, repo, ref)                     the commit a call starts from: the project's job resolves <ref>, only a
                                               commit on one of its branches other than the memory branch (D2.1)
  make(project, repo, commit) → Export         the commit's tree written as the project into a run folder of its own in
                                               the private temp area (hubconf.delegate_copy), with its temp folder beside
                                               it and the manifest of what was written (D2.2); refused (Refused) when
                                               the job refuses it or findings() names anything (D2.3)
  findings(folder) → [(path, kind)]            what git could take for a repo in a folder, read as files only: a .git at
                                               any level, a bare repo's layout, a link out of it; also what can't be read
                                               and a walk past WALK_LIMIT. problems() says them for people
  read_back(x, paths, ignored) → Result        what the run changed, read with care and sorted by D3's rules: taken,
                                               removed, refused (with why), ignored (dropped); refused whole when
                                               findings() names anything after the run. Call it only once nothing of the
                                               run is still running
  commit(project, repo, x, result, …)          one commit of what was taken on the base, at refs/heads/agent/<call>/<run>,
                                               made as the project from the bytes read_back read (never read again)
  title(summary, conventional) → str           the commit's title: the summary's first line when it is fit, else neutral
"""
from __future__ import annotations

import fnmatch
import hashlib
import os
import pathlib
import shutil
import stat
import sys
import tempfile
from typing import NamedTuple

BIN = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(BIN))
import hubconf  # noqa: E402
import i18n  # noqa: E402
import memory_paths  # noqa: E402
import project_git  # noqa: E402

_ = i18n.domain(__file__)

WALK_LIMIT = 200_000      # entries in an export: past it, refused rather than half looked at
FILE_LIMIT = 8 << 20      # bytes of one file read back
TOTAL_LIMIT = 64 << 20    # bytes of all the files taken
TITLE_MAX = 72
SHOWN = 100               # ignored paths listed in a result, the rest counted


class Refused(Exception):
    """The export or its result can't be used, with the reason, for people."""


class Export(NamedTuple):
    path: pathlib.Path        # the export
    tmp: pathlib.Path         # its run's temp folder, beside it
    commit: str               # the base commit
    manifest: dict            # {path: signature} of what was written
    tree: dict                # {path: signature} of the base commit's files
    differs: tuple            # the paths written with other bytes than the blob (export-subst, line endings)


class Entry(NamedTuple):
    sig: str                  # f:<blob id>:<x|->, l:<blob id of its target>, or "other"
    data: bytes | None        # a regular file's bytes, as read once
    why: str | None           # why it can't be taken whatever its path (a link, a hard link, too big…)


class Result(NamedTuple):
    taken: dict               # {path: (mode, bytes)}
    removed: list             # [path]
    refused: list             # [{path, why}]
    ignored: list             # [path] dropped by the base's ignore rules
    instructions_changed: list


# ---------- the scan, before and after a run ----------

def findings(folder) -> list[tuple[str, str]]:
    """(the path relative to folder, its kind: git, link, layout, unread, or limit with path "")."""
    top = pathlib.Path(os.path.realpath(folder))
    out, seen = [], 0
    unread = []
    for root, dirs, files in os.walk(top, onerror=lambda e: unread.append(e.filename)):
        here = pathlib.Path(root)
        seen += len(dirs) + len(files)
        if seen > WALK_LIMIT:
            return out + [("", "limit")]
        for name in [*dirs, *files]:
            p = here / name
            rel = p.relative_to(top)
            if name.lower() == ".git":
                out.append((str(rel), "git"))
            if p.is_symlink():
                target = pathlib.Path(os.path.realpath(p))
                if target != top and top not in target.parents:
                    out.append((str(rel), "link"))
        # what git takes for a git dir: HEAD with objects/ and refs/, or with a commondir file naming them elsewhere;
        # names folded, as a case-insensitive file system finds them
        low_f, low_d = {f.lower() for f in files}, {d.lower() for d in dirs}
        if "head" in low_f and ({"objects", "refs"} <= low_d or "commondir" in low_f):
            out.append((str(here.relative_to(top)) if here != top else ".", "layout"))
        dirs[:] = [d for d in dirs if not (here / d).is_symlink()]
    out += [(str(pathlib.Path(u).relative_to(top)) if pathlib.Path(u).is_relative_to(top) else str(u), "unread")
            for u in unread]
    return out


def said(rel: str, kind: str) -> str:
    return {"git": lambda: _("{path} (a .git)", path=rel),
            "link": lambda: _("{path} (a link out of the export)", path=rel),
            "layout": lambda: _("{path} (a bare repo's layout)", path=rel),
            "unread": lambda: _("{path} (can't be read)", path=rel),
            "limit": lambda: _("more than {n} entries", n=WALK_LIMIT)}[kind]()


def problems(folder) -> list[str]:
    """findings() for people; [] when there is none."""
    return [said(rel, kind) for rel, kind in findings(folder)]


# ---------- the export ----------

def base(project: str, repo, ref: str) -> dict:
    """{commit, tree} of ref in the project's repo (D2.1), or Refused."""
    try:
        got = project_git.data(project, repo, "resolve-base", repo, ref, memory_paths.BRANCH)
    except project_git.Unavailable as e:
        raise Refused(_("{ref} is not a commit on one of {project}'s branches: {why}", ref=ref, project=project,
                        why=e)) from None
    if not isinstance(got, dict) or not isinstance(got.get("commit"), str):
        raise Refused(_("{project}: resolve-base answered something else", project=project))
    return got


def scratch() -> pathlib.Path:
    """An empty folder of the platform's own for one op (never the system's temp), removed by the caller."""
    return pathlib.Path(tempfile.mkdtemp(prefix="hub-delegate-op-", dir=hubconf.private_tmp()))


def make(project: str, repo, commit: str) -> Export:
    """The export of commit (D2.2, D2.3); Refused, with nothing left behind, when it can't be used."""
    path = hubconf.delegate_copy(project)
    path.mkdir(mode=0o700)
    tmp = path.parent / hubconf.DELEGATE_TMP
    tmp.mkdir(mode=0o700)
    try:
        try:
            got = project_git.data(project, repo, "export", repo, commit, path, timeout=project_git.BUNDLE_TIMEOUT_S,
                                   cap=64 << 20)
        except project_git.Unavailable as e:
            raise Refused(_("{project}: the export of {commit} was refused: {why}", project=project, commit=commit[:12],
                            why=e)) from None
        if not all(isinstance(got.get(k), t) for k, t in (("manifest", dict), ("tree", dict), ("differs", list))):
            raise Refused(_("{project}: export answered something else", project=project))
        if (bad := problems(path)):
            raise Refused(_("{project}: the export of {commit} holds what git could take for a repo: {what}",
                            project=project, commit=commit[:12], what="; ".join(bad[:5])))
        return Export(path, tmp, commit, got["manifest"], got["tree"], tuple(got["differs"]))
    except BaseException:
        remove(path)
        raise


def remove(export) -> None:
    """The export's whole run folder (the export, its temp folder), when it is one delegate_copy made."""
    run = pathlib.Path(export).parent
    if hubconf.is_delegate_copy(export):
        shutil.rmtree(run, ignore_errors=True)


# ---------- reading the result back ----------

def _algo(tree: dict) -> str:
    oid = next(iter(tree.values()), "f:" + "0" * 40).split(":")[1]
    return "sha256" if len(oid) == 64 else "sha1"


def _blob(algo: str, data: bytes) -> str:
    h = hashlib.new(algo)
    h.update(b"blob %d\0" % len(data) + data)
    return h.hexdigest()


def _read(fd: int, name: str, st: os.stat_result, algo: str) -> Entry:
    """One entry of a folder opened as fd, by name, never followed: a regular file read once, a link's target."""
    if stat.S_ISLNK(st.st_mode):
        target = os.readlink(name, dir_fd=fd)
        return Entry(f"l:{_blob(algo, os.fsencode(target))}", None, _("a link"))
    if not stat.S_ISREG(st.st_mode):
        return Entry("other", None, _("not a regular file"))
    if st.st_nlink > 1:
        return Entry("other", None, _("a file with more than one link"))
    if st.st_size > FILE_LIMIT:
        return Entry("other", None, _("over {n} bytes", n=FILE_LIMIT))
    f = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    try:
        now = os.fstat(f)
        if (now.st_ino, now.st_dev) != (st.st_ino, st.st_dev) or not stat.S_ISREG(now.st_mode) or now.st_nlink > 1:
            return Entry("other", None, _("changed while it was read"))
        chunks, n = [], 0
        while (chunk := os.read(f, 1 << 20)):
            n += len(chunk)
            if n > FILE_LIMIT:
                return Entry("other", None, _("over {n} bytes", n=FILE_LIMIT))
            chunks.append(chunk)
    finally:
        os.close(f)
    data = b"".join(chunks)
    return Entry(f"f:{_blob(algo, data)}:{'x' if now.st_mode & 0o100 else '-'}", data, None)


def _walk(top: pathlib.Path, algo: str) -> dict[str, Entry]:
    """{path: Entry} of every file, link and other non-folder under top, each folder entered by a descriptor opened
    without following a link (no path is resolved twice)."""
    out: dict[str, Entry] = {}
    seen = 0

    def walk(fd: int, prefix: str) -> None:
        nonlocal seen
        for name in sorted(os.listdir(fd)):
            seen += 1
            if seen > WALK_LIMIT:
                raise Refused(_("the export holds more than {n} entries", n=WALK_LIMIT))
            rel = f"{prefix}{name}"
            st = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if stat.S_ISDIR(st.st_mode):
                sub = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                try:
                    walk(sub, rel + "/")
                finally:
                    os.close(sub)
            else:
                out[rel] = _read(fd, name, st, algo)
    fd = os.open(top, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        walk(fd, "")
    finally:
        os.close(fd)
    return out


def allowed(rel: str, paths: list[str]) -> bool:
    """rel under one of the call's paths: (fnmatch's, as propose's allow: `*` crosses folders, so bin/** is all of bin)."""
    return any(fnmatch.fnmatch(rel, g) for g in paths)


def _memory_file(rel: str) -> bool:
    return rel in memory_paths.TOP or rel == memory_paths.TREE or rel.startswith(memory_paths.TREE + "/")


def read_back(x: Export, paths: list[str], ignored) -> Result:
    """What the run changed in x (D3). ignored(paths) → the subset the base's .gitignore files ignore (the project's job,
    ignored_by). Refused whole (Refused) when findings() names anything in the export or its temp folder: a run that
    made a repo there is not read."""
    if (bad := problems(x.path) + [_("in its temp folder: {what}", what=w) for w in problems(x.tmp)]):
        raise Refused(_("the run left what git could take for a repo: {what}", what="; ".join(bad[:5])))
    import runtime_ports
    rules = set(runtime_ports.rules_file_names())
    now = _walk(x.path, _algo(x.tree))
    refused, removed, candidates = [], [], {}
    for rel in sorted(set(now) | set(x.manifest)):
        cur, was = now.get(rel), x.manifest.get(rel)
        if cur is not None and cur.sig == was:
            continue   # as written
        parts = rel.split("/")
        why = (cur.why if cur is not None else None) \
            or (_("a name starting with a dot") if any(p.startswith(".") for p in parts) else None) \
            or (_("one of the memory branch's files") if _memory_file(rel) else None) \
            or (_("the export wrote it with other bytes than the commit's, so a change would commit those")
                if rel in x.differs else None) \
            or (_("the base has it, left out of the export by its attributes")
                if rel in x.tree and rel not in x.manifest else None)
        if why:
            refused.append({"path": rel, "why": why})
        elif cur is None:
            removed.append(rel)
        else:
            candidates[rel] = cur
    new = [rel for rel in candidates if rel not in x.tree]
    dropped = set(ignored(new)) if new else set()
    taken, size = {}, 0
    for rel, cur in candidates.items():
        if rel in dropped:
            continue
        if not allowed(rel, paths):
            refused.append({"path": rel, "why": _("outside the call's paths")})
            continue
        size += len(cur.data)
        if size > TOTAL_LIMIT:
            refused.append({"path": rel, "why": _("past {n} bytes taken in all", n=TOTAL_LIMIT)})
            continue
        taken[rel] = ("100755" if cur.sig.endswith(":x") else "100644", cur.data)
    for rel in list(removed):
        if not allowed(rel, paths):
            removed.remove(rel)
            refused.append({"path": rel, "why": _("outside the call's paths")})
    changed = [*taken, *removed]
    return Result(taken, removed, sorted(refused, key=lambda r: r["path"]), sorted(dropped),
                  sorted(r for r in changed if r.rsplit("/", 1)[-1] in rules))


def ignored_by(project: str, repo, commit: str):
    """ignored() for read_back: the project's job matches with the base's own .gitignore files only."""
    def ask(paths: list[str]) -> list[str]:
        d = scratch()
        try:
            got = project_git.data(project, repo, "ignored-new", repo, commit, d,
                                   input="\0".join(paths).encode() + b"\0", timeout=project_git.BUNDLE_TIMEOUT_S)
        except project_git.Unavailable as e:
            raise Refused(_("{project}: the base's ignore rules couldn't be matched: {why}", project=project,
                            why=e)) from None
        finally:
            shutil.rmtree(d, ignore_errors=True)
        return project_git.strs(got)
    return ask


# ---------- the commit ----------

def title(summary: str | None, conventional: bool, neutral: str) -> str:
    """The summary's first line when every character is printable (no control character, no line or paragraph
    separator), it is at most TITLE_MAX characters and, for a project with conventional commits, a valid title; else
    neutral."""
    line = (summary or "").split("\n", 1)[0].strip(" \t")   # a CR left at its end makes it unfit too
    if not line or len(line) > TITLE_MAX or not line.isprintable():
        return neutral
    if conventional:
        import commit_title
        if commit_title.problem(line, public=False) is not None:
            return neutral
    return line


def commit(project: str, repo, x: Export, result: Result, call: str, run_id: str, runtime: str,
           summary: str | None, conventional: bool) -> dict:
    """{commit, tree, branch, title}: one commit of result on x.commit at refs/heads/agent/<call>/<run_id> (D3); Refused
    when nothing was taken or the job refuses it."""
    import base64
    import json
    if not result.taken and not result.removed:
        raise Refused(_("the run changed nothing the call may change"))
    branch = f"agent/{call}/{run_id}"
    neutral = f"chore: changes from the branch call {call}" if conventional else f"Changes from the branch call {call}"
    head = title(summary, conventional, neutral)
    body = (f"Made by brunna from the branch call {project}/{call} ({runtime}), run {run_id}, on {x.commit}.\n"
            "The platform read the changes back from the run's export and made this commit; the agent wrote only "
            "this title.")
    req = {"files": {p: {"mode": m, "data": base64.b64encode(b).decode()} for p, (m, b) in result.taken.items()},
           "removed": result.removed, "message": f"{head}\n\n{body}", "name": f"{project}/{call} ({runtime})",
           "email": f"{call}@{project}.agents.invalid"}
    d = scratch()
    try:
        got = project_git.data(project, repo, "commit-files", repo, x.commit, f"refs/heads/{branch}", d,
                               input=json.dumps(req), timeout=project_git.BUNDLE_TIMEOUT_S)
    except project_git.Unavailable as e:
        raise Refused(_("{project}: the commit of {branch} was refused: {why}", project=project, branch=branch,
                        why=e)) from None
    finally:
        shutil.rmtree(d, ignore_errors=True)
    if not isinstance(got, dict) or not isinstance(got.get("commit"), str):
        raise Refused(_("{project}: commit-files answered something else", project=project))
    return {**got, "branch": branch, "title": head}


def shown(paths: list[str]) -> dict:
    """A result's list as {paths: the first SHOWN, count}."""
    return {"paths": paths[:SHOWN], "count": len(paths)}
