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
                                               made as the project from the bytes read_back read (never read again);
                                               advance: a fix round's, on the commit it fixed, moving the branch on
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


on_make = None            # called with each export's path before anything is written there (the chain's: a killed run is
                          # cleaned up by it)


on_commit = None          # called with (commit, export, result) once a commit is made and before the branch is at it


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

DEPTH_LIMIT = 200         # folders deep: past it, refused rather than half looked at


def _leaves(rel: str, target: str) -> bool:
    """Whether a link at rel (relative to the folder) pointing at target leaves the folder, judged from the text alone
    (never followed: a link to a mount could stall the walk; a chain is judged link by link, each one in the walk)."""
    if os.path.isabs(target):
        return True
    # a ".." after a name: that name may be a link itself (l2 -> l1/../x with l1 -> ..), so normpath's collapse would
    # judge a place the link doesn't reach; counted as leaving
    parts = [p for p in target.split("/") if p not in ("", ".")]
    if ".." in parts[next((i for i, p in enumerate(parts) if p != ".."), len(parts)):]:
        return True
    joined = os.path.normpath(os.path.join(os.path.dirname(rel), target))
    return joined == ".." or joined.startswith("../")


def _stays(target: str, tops: set) -> bool:
    """Whether an absolute target is in one of tops (the folder as given and resolved), from the text alone, with no .. in it."""
    return ".." not in target.split("/") and any(target == t or target.startswith(t + "/") for t in tops)


def findings(folder, absolute: bool = False) -> list[tuple[str, str]]:
    """(the path relative to folder, its kind: git, link, layout, unread, or limit with path ""). absolute: a link that names a place
    in this same folder by its whole path stays in it (a run's temp folder, which nothing moves: pytest's tmp_path leaves some)."""
    top = os.path.realpath(folder)
    tops = {top, os.path.abspath(folder)} if absolute else set()
    out, seen = [], 0
    stack = [("", 0)]
    while stack:
        rel_dir, depth = stack.pop()
        if depth > DEPTH_LIMIT:
            return out + [("", "limit")]
        here = os.path.join(top, rel_dir) if rel_dir else top
        try:
            entries = list(os.scandir(here))
        except OSError:
            out.append((rel_dir or ".", "unread"))
            continue
        seen += len(entries)
        if seen > WALK_LIMIT:
            return out + [("", "limit")]
        names = set()
        for e in entries:
            rel = os.path.join(rel_dir, e.name) if rel_dir else e.name
            names.add(e.name.lower())
            if e.name.lower() == ".git":
                out.append((rel, "git"))
            try:
                if e.is_symlink():
                    to = os.readlink(e.path)
                    if _leaves(rel, to) and not _stays(to, tops):
                        out.append((rel, "link"))
                elif e.is_dir(follow_symlinks=False):
                    stack.append((rel, depth + 1))
            except OSError:
                out.append((rel, "unread"))
        # what git takes for a git dir: HEAD with objects and refs (files or folders: git asks only that it can enter
        # them), or with a commondir file naming them elsewhere; names folded, as a case-insensitive file system finds them
        if "head" in names and ({"objects", "refs"} <= names or "commondir" in names):
            out.append((rel_dir or ".", "layout"))
    return out


def said(rel: str, kind: str) -> str:
    return {"git": lambda: _("{path} (a .git)", path=rel),
            "link": lambda: _("{path} (a link out of the export)", path=rel),
            "layout": lambda: _("{path} (a bare repo's layout)", path=rel),
            "unread": lambda: _("{path} (can't be read)", path=rel),
            "limit": lambda: _("more than {n} entries", n=WALK_LIMIT)}[kind]()


def problems(folder, absolute: bool = False) -> list[str]:
    """findings() for people; [] when there is none."""
    return [said(rel, kind) for rel, kind in findings(folder, absolute)]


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
    tmp = path.parent / hubconf.DELEGATE_TMP
    try:
        if on_make is not None:
            on_make(path)
        path.mkdir(mode=0o700)
        tmp.mkdir(mode=0o700)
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
    """The export's whole run folder (the export, its temp folder), when it is one delegate_copy made; a folder the run
    left unreadable or unwritable is opened up first."""
    real = pathlib.Path(os.path.realpath(export))
    if not hubconf.is_delegate_copy(real):
        return

    import contextlib
    with contextlib.suppress(OSError):
        os.chmod(real.parent, 0o700)
    for d, dirs, _files in os.walk(real.parent):   # each folder opened up before it is entered (never through a link)
        for name in dirs:
            p = os.path.join(d, name)
            if not os.path.islink(p):
                with contextlib.suppress(OSError):
                    os.chmod(p, 0o700)
    shutil.rmtree(real.parent, ignore_errors=True)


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
    try:
        f = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    except OSError as e:   # unreadable, or swapped since its stat (a link, gone, a socket)
        return Entry("other", None, _("can't be read ({error})", error=e.strerror or e))
    try:
        now = os.fstat(f)
        if (now.st_ino, now.st_dev) != (st.st_ino, st.st_dev) or not stat.S_ISREG(now.st_mode) or now.st_nlink > 1:
            return Entry("other", None, _("changed while it was read"))
        chunks, n = [], 0
        while (chunk := _chunk(f)) is not None and chunk:
            n += len(chunk)
            if n > FILE_LIMIT:
                return Entry("other", None, _("over {n} bytes", n=FILE_LIMIT))
            chunks.append(chunk)
    finally:
        os.close(f)
    data = b"".join(chunks)
    return Entry(f"f:{_blob(algo, data)}:{'x' if now.st_mode & 0o100 else '-'}", data, None)


def _chunk(f: int) -> bytes | None:
    try:
        return os.read(f, 1 << 20)
    except OSError:
        return None


def _walk(top: pathlib.Path, algo: str) -> dict[str, Entry]:
    """{path: Entry} of every file, link and other non-folder under top, each folder entered by a descriptor opened
    without following a link (no path is resolved twice)."""
    out: dict[str, Entry] = {}
    seen = 0

    def walk(fd: int, prefix: str, depth: int) -> None:   # at most DEPTH_LIMIT descriptors open at once
        nonlocal seen
        if depth > DEPTH_LIMIT:
            raise Refused(_("the export is more than {n} folders deep", n=DEPTH_LIMIT))
        try:
            names = sorted(os.listdir(fd))
        except OSError as e:
            raise Refused(_("{path} in the export can't be read ({error})", path=prefix or ".",
                            error=e.strerror or e)) from None
        for name in names:
            seen += 1
            if seen > WALK_LIMIT:
                raise Refused(_("the export holds more than {n} entries", n=WALK_LIMIT))
            rel = f"{prefix}{name}"
            try:
                st = os.stat(name, dir_fd=fd, follow_symlinks=False)
            except OSError as e:
                out[rel] = Entry("other", None, _("can't be read ({error})", error=e.strerror or e))
                continue
            if stat.S_ISDIR(st.st_mode):
                try:
                    sub = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                except OSError as e:   # swapped since its stat, or unreadable: what it holds is unknown
                    raise Refused(_("{path} in the export can't be read ({error})", path=rel,
                                    error=e.strerror or e)) from None
                try:
                    walk(sub, rel + "/", depth + 1)
                finally:
                    os.close(sub)
            else:
                out[rel] = _read(fd, name, st, algo)
    try:
        fd = os.open(top, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as e:
        raise Refused(_("the export can't be read ({error})", error=e.strerror or e)) from None
    try:
        walk(fd, "", 0)
    finally:
        os.close(fd)
    return out


def allowed(rel: str, paths: list[str]) -> bool:
    """rel under one of the call's paths: (fnmatch's, as propose's allow: `*` crosses folders, so bin/** is all of bin)."""
    return any(fnmatch.fnmatch(rel, g) for g in paths)


def _memory_file(rel: str) -> bool:
    """A top-level memory branch file, in any case (a case-insensitive file system takes STATE.MD for STATE.md)."""
    first = rel.split("/", 1)[0].casefold()
    return first in {n.casefold() for n in memory_paths.TOP} or first == memory_paths.TREE.casefold()


def _odd_name(rel: str) -> bool:
    """A name no commit takes: a control character a tree path can't hold, or bytes that aren't UTF-8."""
    if any(c in rel for c in "\0\n\r"):
        return True
    try:
        rel.encode("utf-8")
    except UnicodeEncodeError:
        return True
    return False


def read_back(x: Export, paths: list[str], ignored) -> Result:
    """What the run changed in x (D3). ignored(paths) → the subset the base's .gitignore files ignore (the project's job,
    ignored_by). Refused whole (Refused) when findings() names anything in the export or its temp folder: a run that
    made a repo there is not read."""
    if (bad := problems(x.path) + [_("in its temp folder: {what}", what=w) for w in problems(x.tmp, absolute=True)]):
        raise Refused(_("the run left what git could take for a repo: {what}", what="; ".join(bad[:5])))
    import runtime_ports
    rules = {n.casefold() for n in runtime_ports.rules_file_names()}
    now = _walk(x.path, _algo(x.tree))
    refused, removed, candidates = [], [], {}
    for rel in sorted(set(now) | set(x.manifest)):
        cur, was = now.get(rel), x.manifest.get(rel)
        if cur is not None and cur.sig == was:
            continue   # as written
        parts = rel.split("/")
        why = (_("a name no commit can hold") if _odd_name(rel) else None) \
            or (cur.why if cur is not None else None) \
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
        if size + len(cur.data) > TOTAL_LIMIT:
            refused.append({"path": rel, "why": _("past {n} bytes taken in all", n=TOTAL_LIMIT)})
            continue
        size += len(cur.data)
        taken[rel] = ("100755" if cur.sig.endswith(":x") else "100644", cur.data)
    for rel in list(removed):
        if not allowed(rel, paths):
            removed.remove(rel)
            refused.append({"path": rel, "why": _("outside the call's paths")})
    changed = [*taken, *removed]
    return Result(taken, removed, sorted(refused, key=lambda r: r["path"]), sorted(dropped),
                  sorted(r for r in changed if r.rsplit("/", 1)[-1].casefold() in rules))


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
        if commit_title.problem(line, final=True, public=False) is not None:   # no fixup!, as merge-branch asks
            return neutral
    return line


def commit(project: str, repo, x: Export, result: Result, call: str, run_id: str, runtime: str,
           summary: str | None, conventional: bool, advance: bool = False, unfinished: bool = False) -> dict:
    """{commit, tree, branch, title}: one commit of result on x.commit at refs/heads/agent/<call>/<run_id> (D3); Refused
    when nothing was taken or the job refuses it. advance: a fix round's (D4), the branch exists and moves on from
    x.commit, and only from it. unfinished: what a run that was cut off had written, said in the title and the body."""
    import base64
    import json
    if not result.taken and not result.removed:
        raise Refused(_("the run changed nothing the call may change"))
    branch = f"agent/{call}/{run_id}"
    neutral = f"chore: changes from the branch call {call}" if conventional else f"Changes from the branch call {call}"
    if unfinished:
        neutral = f"chore: unfinished changes from the branch call {call}" if conventional else \
            f"Unfinished changes from the branch call {call}"
    head = neutral if unfinished else title(summary, conventional, neutral)
    body = (f"Made by brunna from the branch call {project}/{call} ({runtime}), run {run_id}"
            + (", a fix round" if advance else "") + f", on {x.commit}.\n"
            "The platform read the changes back from the run's export and made this commit"
            + ("; the agent wrote only this title." if head != neutral else "; no text of the agent's is in it.")
            + ("\nThe agent's run was cut off before it was done: this is what it had written, not tested and not reviewed."
               if unfinished else ""))
    req = {"files": {p: {"mode": m, "data": base64.b64encode(b).decode()} for p, (m, b) in result.taken.items()},
           "removed": result.removed, "message": f"{head}\n\n{body}", "name": f"{project}/{call} ({runtime})",
           "email": f"{call}@{project}.agents.invalid"}
    d = scratch()
    try:
        got = project_git.data(project, repo, "commit-files", repo, x.commit, d, input=json.dumps(req),
                               timeout=project_git.BUNDLE_TIMEOUT_S)
        if isinstance(got, dict) and isinstance(got.get("commit"), str):
            if on_commit is not None:
                on_commit(got["commit"], x, result)
            project_git.data(project, repo, "branch-set", repo, f"refs/heads/{branch}", got["commit"],
                             *([x.commit] if advance else []))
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


# ---------- a tier's report and grading by test (D4; docs/design/delegated-branches.md "Runnable tests") ----------

REPORT_LIMIT = 16 << 20   # bytes of one JUnit report
# a test id is the runner's own text (a parameter's value, a fixture's "setUpClass (m.C)"): anything printable on one
# line, within a length; a strict set of names is the preamble's to apply, not the grading's
TEST_ID_MAX = 300
BAD = ("fail", "error", "xpass")


def _open_inside(top: pathlib.Path, rel: str) -> int:
    """A file under top opened for reading, every component entered without following a link (D3's rules): a
    descriptor, or OSError."""
    parts = [p for p in pathlib.PurePosixPath(rel).parts]
    if not parts or any(p in ("..", ".", "/") for p in parts):
        raise OSError(0, f"{rel} is not a path inside the tree")
    fd = os.open(top, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for p in parts[:-1]:
            nfd = os.open(p, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = nfd
        f = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    finally:
        os.close(fd)
    st = os.fstat(f)
    if not stat.S_ISREG(st.st_mode) or st.st_nlink > 1 or st.st_size > REPORT_LIMIT:
        os.close(f)
        raise OSError(0, f"{rel} is not a regular file of at most {REPORT_LIMIT} bytes")
    return f


def report(top: pathlib.Path, rel: str) -> dict[str, str]:
    """A tier's JUnit XML report (tests[].report, rel inside the tree at top), read as D3 reads a result: {test id:
    pass | fail | error | skip}. The id is `<classname>::<name>` (a test runner's item and its test: the same test may
    run under two items). A report with a DTD, or a test id outside TEST_ID, is refused whole: Refused, with why."""
    try:
        f = _open_inside(top, rel)
    except OSError as e:
        raise Refused(_("the report {path} can't be read ({error})", path=rel, error=e.strerror or e)) from None
    with os.fdopen(f, "rb") as fh:
        return parse_report(fh.read(REPORT_LIMIT + 1), rel)


def parse_report(data: bytes, where: str) -> dict[str, str]:
    """A JUnit XML report's bytes (a file report() opened, or what a grader's pipe gave) as {test id: outcome}; where
    names it in a refusal. Refused as report() says."""
    import xml.etree.ElementTree as ET
    rel = where
    if len(data) > REPORT_LIMIT:
        raise Refused(_("the report {path} is too large or declares a DTD", path=rel))
    # a DTD refused by the parser itself, whatever the encoding (a byte search misses UTF-16)
    import xml.parsers.expat as expat

    def dtd(*_a):
        raise ValueError("dtd")
    scan = expat.ParserCreate()
    scan.StartDoctypeDeclHandler = scan.EntityDeclHandler = scan.ExternalEntityRefHandler = dtd
    try:
        scan.Parse(data, True)
    except ValueError:
        raise Refused(_("the report {path} is too large or declares a DTD", path=rel)) from None
    except expat.ExpatError as e:
        raise Refused(_("the report {path} isn't XML ({error})", path=rel, error=e)) from None
    try:
        root = ET.fromstring(data)
    except ET.ParseError as e:
        raise Refused(_("the report {path} isn't XML ({error})", path=rel, error=e)) from None
    out: dict[str, str] = {}
    for case in root.iter("testcase"):
        tid = f"{case.get('classname') or ''}::{case.get('name') or ''}"
        if len(tid) > TEST_ID_MAX or not tid.isprintable():
            raise Refused(_("the report {path} names a test outside the allowed characters", path=rel))
        tags = {c.tag for c in case}
        outcome = "error" if "error" in tags else "fail" if "failure" in tags else "skip" if "skipped" in tags \
            else "pass"
        if out.get(tid) not in BAD:   # the same id twice: a bad outcome stays
            out[tid] = outcome
    return out


class Graded(NamedTuple):
    regressed: list[str]   # bad in the result, not bad in the base (a new test that fails, a crash's own entry), or
                           # passed in the base and only skipped in the result (a skip or an expected failure hides it)
    vanished: list[str]    # passed in the base, not in the result's report at all
    still: list[str]       # bad in both: the base's own failures, which grade nothing


def grade(base: dict[str, str], result: dict[str, str]) -> Graded:
    """Grading by test: a test counts as passed only where the result's report says so. Pure, so the session and the
    chain read the same verdict."""
    bad = {t for t, o in result.items() if o in BAD}
    hidden = {t for t, o in result.items() if o == "skip" and base.get(t) == "pass"}
    return Graded(sorted({t for t in bad if base.get(t) not in BAD} | hidden),
                  sorted(t for t, o in base.items() if o == "pass" and t not in result),
                  sorted(t for t in bad if base.get(t) in BAD))
