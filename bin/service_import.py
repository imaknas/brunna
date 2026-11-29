"""What `brunna service import` may copy, and the copy itself (docs/design/service-ecosystem.md, step 10).

The owner names a folder that holds what a service kept when it ran on its own. Before anything is copied:

  problem(folder)   why the folder can't be imported from, or None: compared by identity ((st_dev, st_ino) of it and of
                    each folder above it), never by its spelling, so a name in another case (macOS), a link on the way
                    or a `..` changes nothing. It may not be, or hold, the user's home, and it and these may not
                    overlap either way: the hub, the instance, the platform's state, the services root, the memory
                    repos and copies, the bus, the runtime store, every registered project's workspace and runtime,
                    every declared data path, the credential folders and files the policy lists, the Keychains.
  scan(folder)      Plan: what would be copied (files, bytes counted by st_blocks too), what is skipped and why, the
                    top entries and the largest subfolders; refused past IMPORT_FILES, IMPORT_DEPTH or the bytes allowed.
  copy(plan, dest)  the copy, folder by folder through descriptors (never a path the source could swap), each source
                    opened O_NOFOLLOW|O_NONBLOCK and checked by fstat, each copy O_EXCL|O_NOFOLLOW mode 600 (folders
                    700); the same skip rules and caps again while copying (the folder may have changed since the scan).

Skipped and counted, never followed or copied: links, devices, FIFOs, sockets, files with more than one hard link,
other file systems, the git fence's names in any case (.git, HEAD), names that look like credentials (a courtesy: the
shown list is what to check), names that collide once folded. A subfolder that is one of the protected folders (a bind
mount) stops the import. Standard library only.
"""
from __future__ import annotations

import dataclasses
import fnmatch
import os
import pathlib
import stat
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import hubconf  # noqa: E402
import i18n  # noqa: E402

_ = i18n.domain(__file__)

IMPORT_FILES = 100_000
IMPORT_DEPTH = 64
IMPORT_S = 1800
FENCE = (".git", "head")   # folded


class Refused(Exception):
    pass


def _fold(name: str) -> str:
    import installed_services
    return installed_services.fold(name)


def _id(st) -> tuple[int, int]:
    return st.st_dev, st.st_ino


def chain(path) -> list[tuple[int, int]]:
    """The identities of path (resolved) and of each folder above it, up to /."""
    p = pathlib.Path(os.path.realpath(os.path.expanduser(str(path))))
    out = []
    for d in (p, *p.parents):
        try:
            out.append(_id(os.stat(d)))
        except OSError:
            pass
    return out


def protected() -> list[pathlib.Path]:
    """Every folder or file a folder to import from may neither be inside nor hold (missing ones are left out)."""
    import installed_services
    import policy
    import registry
    out = [hubconf.ROOT, *policy.instance_dirs(), hubconf.STATE, installed_services.root(), hubconf.p("git_origin"),
           hubconf.p("memory_copies", "~/.memory-copies"), hubconf.BUS_DIR, hubconf.runtimes_dir(),
           pathlib.Path.home() / "Library" / "Keychains"]
    projects = hubconf.projects()
    for name, doc in projects.items():
        d = registry.dirs({**(doc or {}), "name": name})
        out += [x for x in (d.get("workspace"), d.get("runtime")) if x]
        for e in (doc or {}).get("data") or []:
            if isinstance(e, dict) and isinstance(e.get("path"), str):
                out.append(hubconf.path(e["path"]))
    dirs, files = policy.credentials()
    out += [*dirs, *files]
    return [p for p in (pathlib.Path(x) for x in out if x) if os.path.lexists(p)]


def problem(folder) -> str | None:
    try:
        st = os.stat(folder)
    except OSError as e:
        return _("{folder} can't be read ({err})", folder=folder, err=e.strerror)
    if not stat.S_ISDIR(st.st_mode):
        return _("{folder} is not a folder", folder=folder)
    me = _id(st)
    mine = set(chain(folder))
    if me in chain(pathlib.Path.home()):
        return _("{folder} is, or holds, your home folder: name the folder the service kept its data in", folder=folder)
    for p in protected():
        theirs = chain(p)
        if not theirs:
            continue
        if theirs[0] in mine or me in theirs:
            return _("{folder} overlaps {path}, which is never imported from (copy the service's data out to a folder "
                     "of its own first)", folder=folder, path=p)
    return None


def credential_like(rel: str) -> bool:
    import policy
    names, top = policy.credential_names()
    base = rel.rsplit("/", 1)[-1]
    if any(rel == t or rel.startswith(t + "/") for t in top):
        return True
    return any("/" not in pat and fnmatch.fnmatchcase(base.lower(), pat.lower()) for pat in names)


@dataclasses.dataclass
class Plan:
    root: pathlib.Path
    ident: tuple[int, int]
    files: int = 0
    bytes: int = 0
    skipped: dict = dataclasses.field(default_factory=dict)      # why → [relative paths]
    top: list = dataclasses.field(default_factory=list)          # [(name, bytes)]
    largest: list = dataclasses.field(default_factory=list)      # [(relative folder, bytes)]


def _skip(plan: Plan, why: str, rel: str) -> None:
    plan.skipped.setdefault(why, []).append(rel)


def _size(st) -> int:
    return max(st.st_size, getattr(st, "st_blocks", 0) * 512)


def walk(fd: int, dev: int, rel: str, depth: int, plan: Plan, guard: set, on_file, on_dir) -> int:
    """Through the folder open at fd: each entry by name, never a path; on_dir(name, rel) before a folder's entries,
    on_file(fd, name, rel, st) for each file kept (None: only counting). Returns the bytes below. Refused past the caps
    or at a protected folder."""
    if depth > IMPORT_DEPTH:
        raise Refused(_("more than {n} folders deep", n=IMPORT_DEPTH))
    total, seen = 0, set()
    for name in sorted(os.listdir(fd)):
        r = f"{rel}/{name}" if rel else name
        folded = _fold(name)
        if folded in seen:
            _skip(plan, "collides", r)
            continue
        seen.add(folded)
        try:
            st = os.stat(name, dir_fd=fd, follow_symlinks=False)
        except OSError:
            _skip(plan, "unreadable", r)
            continue
        if folded in FENCE:
            _skip(plan, "git", r)
            continue
        if stat.S_ISLNK(st.st_mode):
            _skip(plan, "link", r)
            continue
        if st.st_dev != dev:
            _skip(plan, "other file system", r)
            continue
        if stat.S_ISDIR(st.st_mode):
            if _id(st) in guard:
                raise Refused(_("{path} inside it is a folder that is never imported from", path=r))
            try:
                cfd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            except OSError:
                _skip(plan, "unreadable", r)
                continue
            try:
                if _id(os.fstat(cfd)) != _id(st):
                    raise Refused(_("{path} changed while it was read", path=r))
                on_dir(name, r)
                sub = walk(cfd, dev, r, depth + 1, plan, guard, on_file, on_dir)
            finally:
                os.close(cfd)
            total += sub
            if depth == 0:
                plan.top.append((name, sub))
            plan.largest.append((r, sub))
            continue
        if not stat.S_ISREG(st.st_mode):
            _skip(plan, "special", r)
            continue
        if st.st_nlink > 1:
            _skip(plan, "hard link", r)
            continue
        if credential_like(r):
            _skip(plan, "credential", r)
            continue
        plan.files += 1
        plan.bytes += _size(st)
        if plan.files > IMPORT_FILES:
            raise Refused(_("more than {n} files", n=IMPORT_FILES))
        if plan.bytes > plan_cap[0]:
            raise Refused(_("more than {gb:.1f} GB", gb=plan_cap[0] / (1 << 30)))
        if on_file:
            on_file(fd, name, r, st)
        total += _size(st)
        if depth == 0:
            plan.top.append((name, _size(st)))
    return total


plan_cap = [1 << 62]   # set by scan/copy for the run


def _open_root(folder) -> tuple[int, os.stat_result]:
    fd = os.open(os.path.realpath(folder), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    return fd, os.fstat(fd)


def scan(folder, cap_bytes: int) -> Plan:
    plan_cap[0] = cap_bytes
    fd, st = _open_root(folder)
    try:
        plan = Plan(pathlib.Path(os.path.realpath(folder)), _id(st))
        guard = {chain(p)[0] for p in protected() if chain(p)}
        walk(fd, st.st_dev, "", 0, plan, guard, None, lambda n, r: None)
    finally:
        os.close(fd)
    plan.top.sort(key=lambda x: -x[1])
    plan.largest = sorted(plan.largest, key=lambda x: -x[1])[:5]
    return plan


def copy(plan: Plan, dest: pathlib.Path, cap_bytes: int) -> Plan:
    """The copy into dest (made here, mode 700, must not exist), the rules applied again; the plan of what was copied.
    The source is opened again and must be the folder that was scanned."""
    plan_cap[0] = cap_bytes
    os.mkdir(dest, 0o700)
    dfd = os.open(dest, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    sfd, st = _open_root(plan.root)
    try:
        if _id(st) != plan.ident:
            raise Refused(_("{folder} is not the folder that was shown", folder=plan.root))
        done = Plan(plan.root, plan.ident)
        guard = {chain(p)[0] for p in protected() if chain(p)}

        # the copy's side by its path under dest: every folder there was made here, under import/, which no phase of the
        # service writes; the source's side only through descriptors
        def on_dir(name, rel):
            os.mkdir(rel, 0o700, dir_fd=dfd)

        def on_file(fd, name, rel, st_):
            src = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
            try:
                s2 = os.fstat(src)
                if not stat.S_ISREG(s2.st_mode) or s2.st_nlink > 1 or _id(s2) != _id(st_):
                    _skip(done, "changed", rel)
                    return
                out = os.open(rel, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=dfd)
                try:
                    while (chunk := os.read(src, 1 << 20)):
                        os.write(out, chunk)
                finally:
                    os.close(out)
            finally:
                os.close(src)
        walk(sfd, st.st_dev, "", 0, done, guard, on_file, on_dir)
    finally:
        os.close(sfd)
        os.close(dfd)
    return done
