#!/bin/sh -c exec${IFS}"${0%/*}/py"${IFS}"$0"${IFS}"$@"
"""`brunna git-broker`: the rebuild of a switched-on project's repos into ones the platform's git broker owns, and its
restore (docs/design/git-broker.md, "Step 2 build list", slice c; the owner's decisions 7 and 9). Owner-run, never a
session command.

  brunna git-broker rebuild <project> [--check] [--accept <path>]… [--accept-detached <path>]…
  brunna git-broker restore <project> --at <time>
  brunna git-broker off <project>
  brunna git-broker checks [<runtime>]…    the fence checks switching on needs a pass of (checks_command; step 6d)
  brunna git-broker marks [<project>]      a switched-on project's marks (bin/git_marks.py, slice 6): read only
  brunna git-broker turns                  the agents' recorded turns judged for every switched-on project (turns_command;
                                           the job brunna/codex-rollouts), marking what could write one's git
  brunna git-broker installs               the agents' installs and running processes judged for every switched-on
                                           project (installs_command; the job brunna/codex-installs)

The owner's two steps (open point 7): enforce.git: platform set by hand in the registry, then `rebuild`. In between the
broker answers "switched on, not rebuilt" and git writes fail loudly. The rebuild writes the project's switch record
(bin/switch_state.py; docs/design/git-broker.md, "Switch state: the rebuild's record is the authority", r5): rebuilding
before the first swap, rebuilt last, each under the registry's lock and followed by a publish. While the record stands
the project is switched on whatever its registry entry says; `off` is the one way to switch it off: under the lock the
index is published as if the record were absent, then the record is unlinked, then its services and session settings
are rendered again (an interactive yes; from the main checkout only). `restore` refuses while a record stands.

This module only reads. preconditions() opens what it looks at read-only (no-follow descriptors, regular files only,
size caps), runs no git and no sandbox (so `--check` runs to the end under a profile that denies every write), and
returns the refusals. The write path is bin/git_rebuild_write.py, loaded only after preconditions() found nothing, and
never by `--check`. No option, environment variable or setting skips preconditions(): the options are exactly the
three above.

The rebuild refuses unless all of these hold:
  - the registry file itself has the switch on (S7: its own enforce, never the record's overlay; a record alone
    doesn't make a project eligible), and the project isn't exempt;
  - no other entry overlaps its folders, by identity (r4 B-1), and a record standing has its paths (a record whose
    .git alone differs is rebuilt over, a leftover rebuilding record overwritten; an unreadable one refuses);
  - the adapter fences git dirs (git_broker.unsupported: refused on Linux's Landlock);
  - the project is otherwise ready (git_broker.not_ready: what doctor's row for it says besides "not rebuilt"; in step
    2 its sessions aren't fenced, so this refuses for every project);
  - no process runs in its folders (hubconf.cwd_users) but its own services, which the command stops itself (and the
    command checks again, with none excepted, once they are stopped);
  - in each repo the fence names (the workspace's and the runtime folder's .git): a real folder, not shallow, no
    alternates file, no rebase, merge, cherry-pick, revert, sequence or bisect in progress (in it or in any worktree's
    admin dir), a config and an index that can be read (a regular file, within a size cap), no split or sparse index,
    no submodule entry, and no index entry whose last component folds to HEAD unless accepted;
  - every linked worktree is one the platform knows: the project's .agent-memory, one in a coding agent's worktree
    folder of the project (worktrees._agent_folders), or a path in its registry entry. Any other is listed, and goes
    on only with --accept-detached <path>: its gitfile is left pointing nowhere, for the owner to re-attach (decision 9);
  - every entry whose name folds to HEAD, other than a folder, outside a .git, in every folder the project may write
    (its workspace, runtime folder and allow_write), is listed, and goes on only once gone or accepted with
    --accept <path> (r2 B2);
  - the platform's state is on the same volume as each repo (the swap is one rename).
Every --accept and --accept-detached must name a path the check lists. The tracked HEAD paths on the branches are
checked by the rebuild itself, in the platform's copy before the swap (reading trees needs git, which this module
doesn't run).

  preconditions(project, accepted, detached) → Plan   what the rebuild would do, and why it can't (Plan.refusals)
  repo_facts(project, doc, root, …) → Repo             one repo, read through descriptors
  main(argv)
"""
from __future__ import annotations

import dataclasses
import errno
import os
import pathlib
import re
import stat
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import hubconf  # noqa: E402
import i18n  # noqa: E402

_ = i18n.domain(__file__)

CONFIG_CAP = 1 << 20
INDEX_CAP = 256 << 20
POINTER_CAP = 4096
WALK_CAP = 1_000_000
STOPS = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "BISECT_LOG", "BISECT_START", "REBASE_HEAD")
STOP_DIRS = ("rebase-merge", "rebase-apply", "sequencer")
DIRF = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
FILEF = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
OPTIONS = ("--check", "--accept", "--accept-detached")
SKIP_WORKTREE, INTENT_TO_ADD, EXTENDED = 0x4000, 0x2000, 0x4000


class Unreadable(Exception):
    """A file the rebuild must read can't be read safely (a link, not a regular file, over its cap)."""


@dataclasses.dataclass
class Entry:
    """One index entry: what update-index --index-info takes, and its two flags."""
    path: bytes
    mode: int
    oid: str
    stage: int
    skip: bool
    ita: bool


@dataclasses.dataclass
class Worktree:
    admin: str               # its admin dir's name under worktrees/
    path: pathlib.Path       # the worktree's folder (real path, as its admin dir names it)
    head: bytes              # its admin dir's HEAD, as written
    known: bool              # one the platform knows
    gone: bool = False       # its folder isn't there any more: the rebuild drops its admin dir


@dataclasses.dataclass
class Repo:
    root: pathlib.Path       # the folder whose .git it is (real path)
    workspace: bool          # the workspace's repo (else the runtime folder's)
    dev: int = 0
    ino: int = 0
    sha256: bool = False
    worktrees: list = dataclasses.field(default_factory=list)
    refusals: list = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class Plan:
    project: str
    doc: dict
    repos: list
    refusals: list
    heads: list              # HEAD entries outside a .git (accepted ones included)
    detached: list           # worktrees left detached (--accept-detached)


# ---------- reading, without following a link and without blocking ----------

def open_dir(base, parts=()) -> int:
    """A folder below base, each step opened no-follow, non-blocking; base itself opened no-follow too."""
    fd = os.open(base, DIRF)
    try:
        for p in parts:
            nfd = os.open(p, DIRF, dir_fd=fd)
            os.close(fd)
            fd = nfd
    except BaseException:
        os.close(fd)
        raise
    return fd


def read_file(dfd: int, name: str, cap: int, one_name: bool = False) -> bytes | None:
    """A regular file in an open folder; None when it is missing. Unreadable for a link, a FIFO or another kind, or
    a file over cap (never blocking on a FIFO)."""
    try:
        f = os.open(name, FILEF, dir_fd=dfd)
    except FileNotFoundError:
        return None
    except OSError as e:
        if e.errno in (errno.ELOOP, errno.EMLINK):
            raise Unreadable(_("{name} is a link", name=name)) from None
        raise Unreadable(_("{name} can't be opened ({why})", name=name, why=e.strerror)) from None
    try:
        st = os.fstat(f)
        if not stat.S_ISREG(st.st_mode):
            raise Unreadable(_("{name} isn't a regular file", name=name))
        if one_name and st.st_nlink > 1:
            raise Unreadable(_("{name} has more than one name (a hard link)", name=name))
        if st.st_size > cap:
            raise Unreadable(_("{name} is over {cap} bytes", name=name, cap=cap))
        chunks, n = [], 0
        while chunk := os.read(f, 1 << 16):
            n += len(chunk)
            if n > cap:
                raise Unreadable(_("{name} is over {cap} bytes", name=name, cap=cap))
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(f)


def exists_at(dfd: int, name: str) -> bool:
    try:
        os.stat(name, dir_fd=dfd, follow_symlinks=False)
        return True
    except FileNotFoundError:
        return False


def folds_to_head(name: bytes) -> bool:
    import git_broker
    return git_broker.folds_to_head(name)


# ---------- the index ----------

def _varint(data: bytes, off: int) -> tuple[int, int]:
    c = data[off]
    off += 1
    val = c & 0x7F
    while c & 0x80:
        val += 1
        c = data[off]
        off += 1
        val = (val << 7) + (c & 0x7F)
    return val, off


def index_entries(data: bytes, hash_len: int = 20) -> list[Entry]:
    """The entries of an index (versions 2 to 4), with their skip-worktree and intent-to-add flags. ValueError for an
    index git couldn't read either, a split index (its shared part is another file) and a sparse one (folder entries)."""
    import hashlib
    import struct
    if len(data) < 12 + hash_len or data[:4] != b"DIRC":
        raise ValueError("not an index")
    version, count = struct.unpack(">II", data[4:12])
    if version not in (2, 3, 4):
        raise ValueError(f"version {version}")
    end = len(data) - hash_len
    digest = data[end:]
    if digest != b"\0" * hash_len and (hashlib.sha1 if hash_len == 20 else hashlib.sha256)(data[:end]).digest() != digest:
        raise ValueError("checksum")
    out, off, prev = [], 12, b""
    try:
        for _i in range(count):
            start = off
            (mode,) = struct.unpack(">I", data[start + 24:start + 28])
            oid = data[start + 40:start + 40 + hash_len].hex()
            off += 40 + hash_len
            (flags,) = struct.unpack(">H", data[off:off + 2])
            off += 2
            ext = 0
            if flags & EXTENDED:
                (ext,) = struct.unpack(">H", data[off:off + 2])
                off += 2
            length = flags & 0xFFF
            if version == 4:
                strip, off = _varint(data, off)
                if strip > len(prev):
                    raise ValueError("prefix")
                stop = data.index(b"\0", off, end)
                name = prev[:len(prev) - strip] + data[off:stop]
                off = stop + 1
            else:
                stop = data.index(b"\0", off, end) if length == 0xFFF else off + length
                name = data[off:stop]
                off = start + (((off - start) + len(name) + 8) & ~7)
            if off > end:
                raise ValueError("truncated")
            if stat.S_ISDIR(mode):
                raise ValueError("sparse")
            out.append(Entry(name, mode, oid, (flags >> 12) & 3, bool(ext & SKIP_WORKTREE), bool(ext & INTENT_TO_ADD)))
            prev = name
        while off < end:
            sig, (size,) = data[off:off + 4], struct.unpack(">I", data[off + 4:off + 8])
            if sig == b"link":
                raise ValueError("split")
            if sig == b"sdir":
                raise ValueError("sparse")
            off += 8 + size
    except (struct.error, IndexError) as e:
        raise ValueError("truncated") from e
    return out


# ---------- the facts ----------

def roots_of(doc: dict) -> list[pathlib.Path]:
    import git_broker
    return git_broker.project_roots(doc)


def repo_roots(doc: dict) -> list[tuple[pathlib.Path, bool]]:
    """The folders whose .git the fence names (open point 11): the workspace, and the runtime folder when it has one."""
    import registry
    d = registry.dirs(doc)
    out = []
    for key in ("workspace", "runtime"):
        p = d.get(key)
        if p and os.path.lexists(os.path.join(p, ".git")):
            out.append((pathlib.Path(os.path.realpath(p)), key == "workspace"))
    return out


def agent_folders(ws: pathlib.Path) -> list[pathlib.Path]:
    """The coding agents' own worktree folders in this project (worktrees._agent_folders)."""
    try:
        import worktrees
        return worktrees._agent_folders(ws)
    except Exception:   # a runtime that can't be loaded: none of its folders are known
        return []


def known_places(doc: dict) -> tuple[set[pathlib.Path], list[pathlib.Path]]:
    """(paths a worktree may have, folders a worktree may be in) that the platform records: the project's
    .agent-memory and its registry paths; the coding agents' worktree folders."""
    import registry
    d = registry.dirs(doc)
    ws = d.get("workspace")
    exact = {pathlib.Path(os.path.realpath(hubconf.path(v))) for v in (doc.get("paths") or {}).values()
             if isinstance(v, str) and v.startswith(("/", "~"))}
    folders = []
    if ws:
        exact.add(pathlib.Path(os.path.realpath(ws)) / ".agent-memory")
        folders = [pathlib.Path(os.path.realpath(f)) for f in agent_folders(pathlib.Path(ws))]
    return exact, folders


def alternates(fd: int) -> list[str]:
    """The alternates files in a git dir (objects/info/alternates, http-alternates), looked up without following a
    link; a link on the way is reported as one."""
    try:
        ofd = os.open("objects", DIRF, dir_fd=fd)
    except FileNotFoundError:
        return []
    except OSError:
        return ["objects"]
    try:
        try:
            ifd = os.open("info", DIRF, dir_fd=ofd)
        except FileNotFoundError:
            return []
        except OSError:
            return ["info"]
        try:
            return [n for n in ("alternates", "http-alternates") if exists_at(ifd, n)]
        finally:
            os.close(ifd)
    finally:
        os.close(ofd)


def stops_in(dfd: int) -> list[str]:
    return [n for n in (*STOPS, *STOP_DIRS) if exists_at(dfd, n)]


def head_of(text: bytes) -> bool:
    """A HEAD as git writes it: a symbolic ref under refs/, or a commit id."""
    return bool(re.fullmatch(rb"ref: refs/[!-~]+\n?|[0-9a-f]{40}\n?|[0-9a-f]{64}\n?", text)) and b".." not in text


def admin_path(common: pathlib.Path, admin: str, data: bytes) -> pathlib.Path | None:
    """The worktree a gitdir file names (absolute, or relative to its admin dir as worktree.useRelativePaths writes)."""
    m = re.fullmatch(rb"([^\n]+)\n?", data or b"")
    if not m:
        return None
    p = pathlib.Path(os.fsdecode(m.group(1)))
    if not p.is_absolute():
        p = pathlib.Path(os.path.normpath(common / "worktrees" / admin / p))
    return p.parent if p.name == ".git" else None


def repo_facts(project: str, doc: dict, root: pathlib.Path, workspace: bool, accepted=(), detached=()) -> Repo:
    """One repo, read through descriptors; its refusals in Repo.refusals."""
    rep = Repo(root=root, workspace=workspace)
    say = rep.refusals.append
    try:
        fd = open_dir(root, [".git"])
    except OSError as e:
        say(_("{path}/.git isn't a folder the rebuild can open without following a link ({why})", path=root,
              why=e.strerror))
        return rep
    try:
        st = os.fstat(fd)
        rep.dev, rep.ino = st.st_dev, st.st_ino
        common = root / ".git"
        if exists_at(fd, "shallow"):
            say(_("{path} is shallow: a shallow repo isn't rebuilt (fetch its whole history first)", path=common))
        for alt in alternates(fd):
            say(_("{path} has an alternates file (objects/info/{name}): the rebuild stops and never follows it",
                  path=common, name=alt))
        if (stops := stops_in(fd)):
            say(_("{path}: an operation is in progress ({what}): finish or abort it first", path=common,
                  what=", ".join(stops)))
        try:
            config = read_file(fd, "config", CONFIG_CAP) or b""
            rep.sha256 = bool(re.search(rb"(?im)^\s*objectformat\s*=\s*sha256\s*$", config))
            if re.search(rb"(?im)^\s*refstorage\s*=", config):
                say(_("{path} keeps its refs in a reftable: not rebuilt", path=common))
        except Unreadable as e:
            say(_("{path}: its config can't be read: {why}", path=common, why=e))
        index_refusals(fd, common, rep, accepted, say)
        worktree_facts(project, doc, fd, common, rep, accepted, detached, say)
    finally:
        os.close(fd)
    return rep


def index_refusals(fd: int, where, rep: Repo, accepted, say, name: str = "index") -> list[Entry] | None:
    try:
        data = read_file(fd, name, INDEX_CAP)
    except Unreadable as e:
        say(_("{path}: its index can't be read: {why}", path=where, why=e))
        return None
    if data is None:
        return []
    try:
        entries = index_entries(data, 32 if rep.sha256 else 20)
    except ValueError as e:
        why = {"split": _("a split index"), "sparse": _("a sparse index")}.get(str(e), str(e))
        say(_("{path}: its index can't be rebuilt ({why})", path=where, why=why))
        return None
    for e in entries:
        p = os.fsdecode(e.path)
        if e.mode & 0o170000 == 0o160000:
            say(_("{path}: the index holds a submodule entry ({entry}): submodules aren't served (the owner's decision)",
                  path=where, entry=p))
        elif folds_to_head(e.path) and str(rep.root / p) not in accepted:
            say(_("{path}: the index tracks {entry}, whose name folds to HEAD (a git-dir shape): remove it, or accept it "
                  "with --accept {full}", path=where, entry=p, full=rep.root / p))
    return entries


def worktree_facts(project, doc, fd, common, rep: Repo, accepted, detached, say) -> None:
    try:
        wfd = os.open("worktrees", DIRF, dir_fd=fd)
    except FileNotFoundError:
        return
    except OSError as e:
        say(_("{path}/worktrees can't be opened without following a link ({why})", path=common, why=e.strerror))
        return
    exact, folders = known_places({**doc, "name": project})
    roots = roots_of({**doc, "name": project})
    try:
        for admin in sorted(os.listdir(wfd)):
            where = common / "worktrees" / admin
            if not re.fullmatch(r"[^\x00-\x1f\x7f/]+", admin):
                say(_("{path}: an admin dir's name holds a control character", path=common / "worktrees"))
                continue
            try:
                afd = os.open(admin, DIRF, dir_fd=wfd)
            except OSError:
                say(_("{path} isn't a folder the rebuild can open without following a link", path=where))
                continue
            try:
                try:
                    gd = read_file(afd, "gitdir", POINTER_CAP)
                    head = read_file(afd, "HEAD", POINTER_CAP) or b""
                except Unreadable as e:
                    say(_("{path}: {why}", path=where, why=e))
                    continue
                path = admin_path(common, admin, gd or b"")
                if path is None or not head_of(head):
                    say(_("{path}: its gitdir or HEAD isn't as git writes them", path=where))
                    continue
                if (stops := stops_in(afd)):
                    say(_("{path}: an operation is in progress in the worktree {wt} ({what}): finish or abort it first",
                          path=where, wt=path, what=", ".join(stops)))
                real = pathlib.Path(os.path.realpath(path))
                gone = not os.path.lexists(path)
                known = (real in exact or any(real.parent == f for f in folders)) and \
                    any(real == r or r in real.parents for r in roots)
                wt = Worktree(admin, real, head, known, gone)
                if not gone and not known and str(real) not in detached:
                    say(_("the worktree {wt} isn't one the platform knows (not .agent-memory, a coding agent's worktree "
                          "folder or a registry path): remove it, or leave it detached with --accept-detached {wt} "
                          "(its gitfile then points nowhere; re-attach it later with git worktree add at the same path)",
                          wt=real))
                if not gone and known:
                    index_refusals(afd, where, rep, accepted, say)
                rep.worktrees.append(wt)
            finally:
                os.close(afd)
    finally:
        os.close(wfd)


def head_entries(roots, cap: int = WALK_CAP, gits: bool = False) -> tuple[list[pathlib.Path], bool]:
    """Every entry whose name folds to HEAD, other than a folder, outside a .git, below these folders; no link
    followed (a link is listed when its own name folds to HEAD, never entered). (found, whether the walk hit its cap).
    gits: instead, every folder below them (not a root itself) holding an entry named .git in any case, a gitfile or a
    folder: a repo or linked worktree of its own there."""
    found, seen, todo, done = [], 0, [], set()
    # a root inside another root is a folder below it like any other (an allow_write repo inside the workspace)
    tops = {pathlib.Path(r) for r in roots
            if not any(pathlib.Path(r) != pathlib.Path(o) and pathlib.Path(o) in pathlib.Path(r).parents for o in roots)}
    for r in roots:
        try:
            todo.append((os.open(r, DIRF), pathlib.Path(r)))
        except OSError:
            continue
    while todo:
        fd, at = todo.pop()
        try:
            st = os.fstat(fd)
            if (st.st_dev, st.st_ino) in done:
                continue
            done.add((st.st_dev, st.st_ino))
            try:
                listing = list(os.scandir(fd))
            except OSError:
                if not gits:
                    raise
                for f, _a in todo:
                    os.close(f)
                return found, True
            for e in listing:
                seen += 1
                if seen > cap:
                    for f, _a in todo:
                        os.close(f)
                    return found, True
                name = e.name
                if name.casefold() == ".git":
                    if gits and at not in tops:
                        found.append(at)
                    continue
                try:
                    is_dir = e.is_dir(follow_symlinks=False)
                except OSError:
                    is_dir = False
                if not gits and folds_to_head(os.fsencode(name)) and not is_dir:
                    found.append(at / name)
                if is_dir:
                    try:
                        todo.append((os.open(name, DIRF, dir_fd=fd), at / name))
                    except OSError:
                        if gits:   # a folder it can't look into may hold one: not an answer
                            for f, _a in todo:
                                os.close(f)
                            return found, True
        finally:
            os.close(fd)
    return sorted(set(found)), False


def same_volume(a, b) -> bool:
    """The swap is one rename: the platform's state and the repo must be on one volume (a seam for the test)."""
    return os.stat(a).st_dev == os.stat(b).st_dev


def service_pids(project: str, doc: dict) -> set[int]:
    """The pids the service manager runs the project's services as (the command stops these itself)."""
    import registry
    if hubconf.service_manager() != "launchd":
        return set()
    out = set()
    for svc in doc.get("services") or []:
        try:
            label = registry.service_label(project, doc, svc)
        except (KeyError, TypeError):
            continue
        r = subprocess.run(["/bin/launchctl", "print", f"gui/{os.getuid()}/{label}"], capture_output=True, text=True,
                           timeout=20)
        for line in r.stdout.splitlines() if r.returncode == 0 else []:
            if line.strip().startswith("pid = "):
                try:
                    out.add(int(line.split("=", 1)[1]))
                except ValueError:
                    pass
    return out


def users(doc: dict, but: set[int] = frozenset()) -> list[str] | None:
    """Processes whose working folder is in the project's folders ("name(pid)"), but these pids. None when that can't be
    found out (hubconf.process_cwds): never taken as nobody."""
    procs = hubconf.process_cwds()
    if procs is None:
        return None
    found = set()
    for r in roots_of(doc):
        found |= {u for u in hubconf.cwd_users(r, procs) if int(u.rsplit("(", 1)[1].rstrip(")")) not in but}
    return sorted(found)


def unit_refusals(project: str, doc: dict) -> list[str]:
    """Why a service of the project couldn't be started again sandboxed after the rebuild (git_rebuild_write.hold renders
    each one anew and leaves stopped one whose unit isn't its sandboxed one): asked before anything is changed."""
    if not doc.get("services") or hubconf.service_manager() != "launchd":
        return []   # only launchd's services are stopped and started again (git_rebuild_write.stop_services)
    import importlib.util
    import registry
    spec = importlib.util.spec_from_file_location("render_services", hubconf.ROOT / "bin" / "render-services.py")
    rs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rs)
    out = []
    if not registry.runs_sandboxed(doc, project):
        return [_("{project}'s services wouldn't run sandboxed (is it in service_sandbox_exempt?): its git can't go "
                  "through the platform", project=project)]
    for svc in doc.get("services") or []:
        try:
            _plist, problem = rs.render(project, doc, svc)
        except Exception as e:   # noqa: BLE001
            problem = f"{type(e).__name__}: {e}"[:300]
        if problem:
            name = svc.get("name") if isinstance(svc, dict) else svc
            out.append(_("{project}'s service {service} can't be rendered sandboxed ({why}), so it couldn't be started "
                         "again after the rebuild", project=project, service=name, why=problem))
    return out


def own_entry(project: str, doc: dict) -> dict | None:
    """The project's entry as its registry file has it, without the switch record's overlay (S7): the published doc
    when it carries no overlay, else the file's own validated entry (None when it is missing or invalid)."""
    if not isinstance(doc.get("switch"), dict):
        return doc
    import registry
    got = registry.yaml_entry(project)
    return {**got, "name": project} if got else None


def folders_of(project: str, doc: dict | None) -> list[tuple[str, str | None]]:
    """The project's workspace and runtime folder (real paths, identities now), as the switch record would pin them."""
    import registry
    import switch_state
    if not doc:
        return []
    d = registry.dirs({**doc, "name": project})
    return [(os.path.realpath(p), switch_state.identity(p)) for p in (d.get("workspace"), d.get("runtime")) if p]


def overlapping(project: str, doc: dict | None, projects: dict) -> list[str]:
    """Every other entry whose folders are, hold or sit inside this project's, by identity (r4 B-1); an entry the
    registry published disabled for overlapping this project's record counts too."""
    import registry
    import switch_state
    mine = folders_of(project, doc)
    out = []
    for other, odoc in sorted((projects or {}).items()):
        if other == project or not isinstance(odoc, dict) or registry.platform_doc(odoc, other):
            continue
        if project in ((odoc.get("disabled") or {}).get("overlaps") or []):
            out.append(other)
            continue
        try:
            theirs = registry.entry_folders(odoc, other)
        except Exception:   # noqa: BLE001 (folders that can't be told are taken for overlapping)
            out.append(other)
            continue
        if mine and any(switch_state.overlap(p, mine) for p in theirs):
            out.append(other)
    return out


def switch_refusals(project: str, own: dict | None, projects: dict, state) -> list[str]:
    """The switch record's part of the precondition: no other entry overlapping the project's folders, and a record
    standing that the rebuild may go over (r3: one whose paths match, or a leftover rebuilding)."""
    import registry
    import switch_state
    out = []
    if own is None:
        return [_("{project}'s registry file can't be read as a valid entry: fix it, then run the rebuild",
                  project=project)]
    for other in overlapping(project, own, projects):
        out.append(_("{other}'s folders (its workspace, runtime folder or allow_write) are, hold or sit inside "
                     "{project}'s: change {other}'s entry so they don't, then run the rebuild", other=other,
                     project=project))
    rec = switch_state.read(project, state)
    if rec is None:
        return out
    if not switch_state.valid(rec):
        out.append(_("{project}'s switch record can't be read: run brunna git-broker off {project}, then the rebuild",
                     project=project))
    elif rec["state"] == "rebuilt" and (differ := registry.paths_differ(project, own, rec)):
        out.append(_("{project}'s switch record has other folders than its registry entry ({what}): run brunna "
                     "git-broker off {project}, then the rebuild", project=project, what="; ".join(differ)))
    return out


def own_projects(plan, doc: dict) -> tuple[list[str], bool]:
    """The folders inside the project's that are a project of their own to a coding agent (a linked worktree of its
    repos, wherever its admin dir names it, and every folder below holding a .git: a nested repo, a submodule, a
    worktree). (folders, whether the walk hit its cap)."""
    nested, capped = head_entries(roots_of(doc), gits=True)
    wts = [str(w.path) for rep in plan.repos for w in rep.worktrees if not w.gone]
    return sorted(set(wts) | {str(n) for n in nested}), capped


def runtime_refusals(project: str, doc: dict, rendered: bool = False, worktrees=()) -> list[str]:
    """Each runtime's own reasons the project can't be rebuilt now (an adapter's switch_refusals: for Codex, its
    processes, its installs and the trust), for every runtime that has them; found: whether a switched-on project's
    sessions may use it (runtime_ports.switch_runtimes). rendered: after the rebuild's render, the rendered files checked
    too. worktrees: the folders inside that are a project of their own (own_projects: a runtime may refuse one it renders
    nothing into)."""
    import runtime_ports
    out = []
    found = runtime_ports.switch_runtimes()
    for rt in runtime_ports.RUNTIMES:
        fn = getattr(runtime_ports._module(rt), "switch_refusals", None)
        if callable(fn):
            out += fn(project, doc, rendered=rendered, found=rt in found, worktrees=worktrees)
    return out


def preconditions(project: str, accepted=(), detached=(), projects=None, state=None, procs_but=None) -> Plan:
    """What the rebuild of project would do, and every reason it can't (Plan.refusals). Only reads."""
    import git_broker
    import policy
    projects = projects if projects is not None else hubconf.projects()
    state = pathlib.Path(state or hubconf.STATE)
    accepted = {os.path.realpath(os.path.expanduser(a)) for a in accepted}
    detached = {os.path.realpath(os.path.expanduser(a)) for a in detached}
    doc = projects.get(project)
    plan = Plan(project, {**(doc or {}), "name": project}, [], [], [], [])
    say = plan.refusals.append
    if not doc:
        say(_("{project} isn't a registered project", project=project))
        return plan
    doc = plan.doc
    if doc.get("_roster"):   # hubconf.roster_projects: the index can't be read, and nothing is built from the file's lines
        say(_("the registry index can't be read, so {project}'s entry isn't known whole: run registry.py check, then "
              "the rebuild", project=project))
        return plan
    own = own_entry(project, doc)
    if not policy.git_platform(own):
        say(_("{project}'s git doesn't go through the platform: set enforce.git: platform in its registry entry first "
              "(the owner's own edit), then run the rebuild", project=project))
    for why in switch_refusals(project, own, projects, state):
        say(why)
    if (why := git_broker.unsupported()):
        say(_("git through the platform isn't supported on this system ({why})", why=why))
    for why in git_broker.not_ready(project, doc):
        say(why)
    for why in unit_refusals(project, doc) if policy.git_platform(doc) else []:
        say(why)
    but = service_pids(project, doc) if procs_but is None else procs_but
    if (who := users(doc, but)) is None:
        say(_("which programs run in {project}'s folders can't be found out (the process listing failed): try again",
              project=project))
    elif who:
        say(_("programs run in {project}'s folders ({who}): close its sessions and stop what runs there first",
              project=project, who=", ".join(who)))
    roots = repo_roots(doc)
    if not roots:
        say(_("{project}'s workspace has no .git to rebuild", project=project))
    listed_wt = set()
    for root, ws in roots:
        rep = repo_facts(project, doc, root, ws, accepted, detached)
        plan.repos.append(rep)
        plan.refusals += rep.refusals
        listed_wt |= {str(w.path) for w in rep.worktrees if not w.known and not w.gone}
        plan.detached += [w.path for w in rep.worktrees if str(w.path) in detached]
        try:
            if not same_volume(policy.git_broker_dir(project, state).parent.parent, root / ".git"):
                say(_("{path} isn't on the same volume as the platform's state: the swap can't be one rename",
                      path=root / ".git"))
        except OSError as e:
            say(_("the platform's state can't be compared with {path} ({why})", path=root / ".git", why=e.strerror))
    inner, capped = own_projects(plan, doc)
    if capped:
        say(_("{project}'s folders hold over {cap} entries: the check for repos and worktrees inside them didn't "
              "finish", project=project, cap=WALK_CAP))
    for why in runtime_refusals(project, doc, worktrees=inner):
        say(why)
    heads, capped = head_entries(roots_of(doc))
    plan.heads = heads
    if capped:
        say(_("{project}'s folders hold over {cap} entries: the check for files named HEAD didn't finish",
              project=project, cap=WALK_CAP))
    for h in heads:
        if str(h) not in accepted:
            say(_("{path} is named HEAD (a git-dir shape the fence refuses): remove it, or accept it with --accept "
                  "{path}", path=h))
    # an --accept names a listed entry, or a tracked path (in a repo, its name folding to HEAD) the branches may hold,
    # which the rebuild checks in its copy
    tracked = {a for a in accepted if folds_to_head(os.fsencode(a)) and
               any(r.root in pathlib.Path(a).parents for r in plan.repos)}
    for a in sorted(accepted - {str(h) for h in heads} - tracked):
        say(_("--accept {path}: the check lists no such entry", path=a))
    for a in sorted(detached - listed_wt):
        say(_("--accept-detached {path}: the check lists no such worktree", path=a))
    return plan


# ---------- the command ----------

def usage() -> str:
    return _("usage: brunna git-broker rebuild <project> [--check] [--accept <path>]… [--accept-detached <path>]…\n"
             "       brunna git-broker restore <project> --at <time>\n"
             "       brunna git-broker off <project>\n"
             "       brunna git-broker checks [<runtime>]…\n"
             "       brunna git-broker marks [<project>]\n"
             "       brunna git-broker turns\n"
             "       brunna git-broker installs")


def checks_command(runtimes: list[str]) -> int:
    """`brunna git-broker checks [<runtime>]…` (docs/design/git-broker.md step 6d, and "Step 4, Codex: what is left"
    slice 2): for each runtime (by default every one sessions may use), the checks that hold switched-on projects and
    lack a recorded pass on the platform's code as it is now are run against each binary its sessions may run
    (conformance.fence_targets) and recorded by that binary's digest (conformance.record_digest); what passes already
    isn't run again, and a binary two installs share runs once. The owner runs it before the rebuild, which only reads:
    a check may run long and make billed model runs."""
    import conformance
    import runtime_ports
    names = runtimes or list(dict.fromkeys([*runtime_ports.installed(), runtime_ports.default_name()]))
    code = 0
    for rt in names:
        if rt not in runtime_ports.RUNTIMES:
            print(_("{runtime}: no such runtime", runtime=rt), file=sys.stderr)
            code = 2
            continue
        if not conformance.git_platform_checks(rt):
            print(_("{runtime}: no check holds a switched-on project's sessions", runtime=rt))
            continue
        got = conformance.fence_gaps(rt)
        if got is None:
            why = getattr(runtime_ports._module(rt), "installs_why", lambda: "")() or "-"
            print(_("{runtime}: its installs on this machine can't be listed ({why})", runtime=rt, why=why),
                  file=sys.stderr)
            code = 1
            continue
        done, theirs = set(), []
        inside = _inside_sandboxed()
        for t, gaps in got:
            where = t.get("path") or t.get("via") or "-"
            if t.get("why"):
                print(_("{runtime}: {project}'s folders can't be listed ({why})", runtime=rt, project=t.get("project"),
                        why=t["why"]), file=sys.stderr)
                code = 1
                continue
            if t["kind"] == "none":
                print(_("{runtime}: no copy of it can be found to check", runtime=rt), file=sys.stderr)
                code = 1
                continue
            if not t.get("digest"):
                print(_("{runtime} at {path}: the binary it runs can't be found or read", runtime=rt, path=where),
                      file=sys.stderr)
                code = 1
                continue
            if t["digest"] in done:
                continue
            version = t.get("version") or "?"
            owner = t.get("project") or inside(t["path"])
            if owner and gaps:   # never run as the owner: what the project planted would run as them (decided after
                theirs.append((t, version, where, owner))   # the loop: a machine copy of the same binary may pass)
                continue
            done.add(t["digest"])
            if not gaps:
                print(_("{runtime} {version} ({path}): every check that holds switched-on projects has passed",
                        runtime=rt, version=version, path=where))
                continue
            print(_("{runtime} {version} ({path}): running {checks} (this may take long, and makes model runs)",
                    runtime=rt, version=version, path=where, checks=", ".join(sorted(gaps))), flush=True)
            try:
                doc = conformance.run(rt, t["path"], only=sorted(gaps), named=sorted(gaps))
                if doc.get("digest") != t["digest"]:
                    raise RuntimeError(_("the binary changed while the checks ran: not recorded"))
                conformance.record_digest(doc)
            except (RuntimeError, OSError, runtime_ports.Unsupported) as e:
                print(f"git-broker: {rt}: {e}", file=sys.stderr)
                code = 1
                continue
            for n in sorted(gaps):
                c = doc["checks"].get(n) or {}
                print(f"  {c.get('state', '?'):<13} {n}" + (f": {c['reason']}" if c.get("reason") else ""))
                if c.get("state") != "pass":
                    code = 1
        for t, version, where, owner in theirs:
            if t["digest"] in done:   # a machine copy of the same binary ran (or had passed): nothing of theirs runs
                continue
            print(_("{runtime} {version} ({path}) is {project}'s own install: not run as you; remove it from the "
                    "project, or install the same version machine-wide and run this again", runtime=rt,
                    version=version, path=where, project=owner), file=sys.stderr)
            code = 1
    return code


def _inside_sandboxed():
    """A function telling which sandboxed project's folders a binary's path lies in (its name), else None: such a
    binary is the project's whatever listed it (a PATH entry may reach it), and is never run as the owner. A project
    whose folders can't be read answers for every path ("?"), so nothing runs."""
    import git_broker
    roots, unread = [], False
    for name, doc in hubconf.projects().items():
        if (doc.get("enforce") or {}).get("sandbox") is True:
            try:
                roots += [(name, r) for r in git_broker.project_roots({**doc, "name": name})]
            except Exception:   # noqa: BLE001 (can't be told: refused)
                unread = True

    def inside(path):
        real = pathlib.Path(os.path.realpath(path))
        for name, r in roots:
            if git_broker.within(real, r):
                return name
        return "?" if unread else None
    return inside


def parse(argv: list[str]) -> tuple[str, str, dict] | None:
    """(command, project, options) or None: only the options above, each value a path."""
    if len(argv) < 2 or argv[0] not in ("rebuild", "restore", "off") or argv[1].startswith("-"):
        return None
    if argv[0] == "off":
        return ("off", argv[1], {"check": False}) if len(argv) == 2 else None
    cmd, project, rest = argv[0], argv[1], argv[2:]
    opts: dict = {"check": False, "accept": [], "detached": [], "at": None}
    i = 0
    while i < len(rest):
        a = rest[i]
        if cmd == "rebuild" and a == "--check":
            opts["check"] = True
            i += 1
        elif cmd == "rebuild" and a in ("--accept", "--accept-detached") and i + 1 < len(rest) \
                and not rest[i + 1].startswith("-"):
            opts["accept" if a == "--accept" else "detached"].append(rest[i + 1])
            i += 2
        elif cmd == "restore" and a == "--at" and i + 1 < len(rest) and opts["at"] is None:
            opts["at"] = rest[i + 1]
            i += 2
        else:
            return None
    if cmd == "restore" and not opts["at"]:
        return None
    return cmd, project, opts


def show(plan: Plan) -> None:
    for r in plan.repos:
        print(_("{path}: {n} linked worktree(s) carried, {d} left detached", path=r.root / ".git",
                n=sum(1 for w in r.worktrees if w.known and not w.gone),
                d=sum(1 for w in r.worktrees if w.path in plan.detached)))
    for why in plan.refusals:
        print("  - " + why)


def turns_command(wait: float = 0, state=None) -> int:
    """Each runtime's recorded turns judged for every switched-on project (git-broker.md slice 6, 6b): the runtimes
    switch_runtimes names, each through its scan_turns (Codex's rollouts); one with none has nothing recorded to read.
    wait: how long to wait for a scan already running (the rebuild waits; the job skips the tick). 1 when one couldn't
    run."""
    import runtime_ports
    code = 0
    for rt in runtime_ports.switch_runtimes():
        fn = getattr(runtime_ports._module(rt), "scan_turns", None)
        if callable(fn) and fn(state=state, wait=wait):
            code = 1
    return code


def installs_command(state=None) -> int:
    """Each runtime's installs and running processes judged for every switched-on project (git-broker.md slice 6, 6c;
    the job brunna/codex-installs): first the fence checks a machine binary lacks are run (checks_command: no login, no
    model call), then each runtime's scan_installs marks what still has no pass. Nothing runs when none is switched
    on. 1 when a check or a scan couldn't run."""
    import runtime_ports
    if not runtime_ports.git_platform_on():
        return 0
    names = [rt for rt in runtime_ports.switch_runtimes()
             if callable(getattr(runtime_ports._module(rt), "scan_installs", None))]
    code = checks_command(names) if names else 0
    for rt in names:
        if runtime_ports._module(rt).scan_installs(state=state):
            code = 1
    return code


def marks_command(project: str | None) -> int:
    """Each project's marks, or the one's named: what marked it and when. 1 when any stands. It clears nothing: a clean
    scan of the git dir does (brunna/git-fence), and a source that answers again clears its listing mark."""
    import git_marks
    names = [project] if project else sorted(n for n in hubconf.projects() if git_marks.path(n).parent.is_dir())
    found = False
    for name in names:
        marks = git_marks.read(name)
        if not marks:
            if project:
                print(_("{project}: no marks", project=name))
            continue
        found = True
        print(_("{project} is marked: until a clean scan of its git dir, don't run git in it, and its Codex sessions "
                "aren't confined:", project=name))
        for m in marks:
            print(f"  {m['at'] or '?'}  {m['kind']}  {m['why']}  [{m['key']}]")
    if not found and not project:
        print(_("no project is marked"))
    return 1 if found else 0


def main(argv: list[str]) -> int:
    if argv in (["-h"], ["--help"]):
        print(usage())
        return 0
    if argv[:1] == ["marks"]:
        if len(argv) > 2 or any(a.startswith("-") for a in argv[1:]):
            print(usage(), file=sys.stderr)
            return 2
        return marks_command(argv[1] if len(argv) == 2 else None)
    if argv == ["turns"]:
        if hubconf.worktree_lookup():
            print(_("git-broker: {root} is a linked worktree of the hub; the turns are judged only from the main "
                    "checkout ({main})", root=hubconf.ROOT, main=hubconf.MAIN), file=sys.stderr)
            return 1
        return turns_command()
    if argv == ["installs"]:
        if hubconf.worktree_lookup():
            print(_("git-broker: {root} is a linked worktree of the hub; the installs are judged only from the main "
                    "checkout ({main})", root=hubconf.ROOT, main=hubconf.MAIN), file=sys.stderr)
            return 1
        return installs_command()
    if argv[:1] == ["checks"]:
        if any(a.startswith("-") for a in argv[1:]):
            print(usage(), file=sys.stderr)
            return 2
        if hubconf.worktree_lookup():   # recorded only from the main checkout, as conformance records
            print(_("git-broker: {root} is a linked worktree of the hub; checks are recorded only from the main "
                    "checkout ({main})", root=hubconf.ROOT, main=hubconf.MAIN), file=sys.stderr)
            return 1
        return checks_command(argv[1:])
    got = parse(argv)
    if got is None:
        print(usage(), file=sys.stderr)
        return 2
    cmd, project, opts = got
    if hubconf.worktree_lookup() and not opts["check"]:   # --check only reads
        print(_("git-broker: {root} is a linked worktree of the hub; the rebuild, the restore and off run only from the "
                "main checkout ({main}); --check works here", root=hubconf.ROOT, main=hubconf.MAIN), file=sys.stderr)
        return 1
    if cmd == "off":
        import git_rebuild_write
        return git_rebuild_write.off_command(project)
    if cmd == "restore":
        import git_marks   # said, never refused: the restore moves the marked git dir aside unread (slice 6)
        if (marks := git_marks.reason(project)):
            print(_("note: {project} is marked ({marks}); the restore moves its current git dir aside without reading "
                    "it, so don't run git in the kept rebuilt-… folder", project=project, marks=marks), file=sys.stderr)
        import git_rebuild_write
        return git_rebuild_write.restore_command(project, opts["at"])
    plan = preconditions(project, opts["accept"], opts["detached"])
    if opts["check"]:
        if plan.refusals:
            print(_("{project} can't be rebuilt now:", project=project))
        else:
            print(_("{project} can be rebuilt (the branches' trees are checked during the rebuild):", project=project))
        show(plan)
        return 1 if plan.refusals else 0
    if plan.refusals:
        print(_("{project} wasn't rebuilt; nothing was changed:", project=project), file=sys.stderr)
        for why in plan.refusals:
            print("  - " + why, file=sys.stderr)
        return 1
    import git_rebuild_write
    return git_rebuild_write.command(plan, opts["accept"])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
