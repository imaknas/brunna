"""What `brunna service import` may copy, and the copy itself (docs/design/service-ecosystem.md, step 10).

The owner names a folder that holds what a service kept when it ran on its own. Its root is opened once (open_root) and
everything after is tied to that open folder's identity, never to its name: a folder swapped for another in between
(say a link to the instance's secrets put where the named one was) is refused.

  problem(fd, real) why the open folder can't be imported from, or None: compared by identity ((st_dev, st_ino) of it
                    and of each folder above it), so a name in another case (macOS), a link on the way or a `..` changes
                    nothing. It may not be, or hold, the user's home, and it and these may not overlap either way: the
                    hub, the instance, the platform's state, the services root, the memory repos and copies, the bus,
                    the runtime store, every registered project's workspace and runtime, every declared data path, the
                    credential folders and files the policy lists, the Keychains.
  scan(fd, cap)     Plan: what would be copied, entry by entry (relative path → identity), files and bytes (st_blocks
                    counted too), what is skipped and why (the first few paths of each, and a count), the top entries,
                    the largest subfolders; refused past IMPORT_ENTRIES (every entry counts, kept or not),
                    IMPORT_DEPTH, the bytes allowed or IMPORT_SCAN_S.
  copy(plan, dest)  only what the scan kept, each entry still the one shown (by identity), through descriptors on the
                    source's side; each file read up to the size it had when shown, its real bytes counted against the
                    cap, written whole; copies mode 600 (folders 700), O_EXCL|O_NOFOLLOW.

Skipped, never followed or copied: links, devices, FIFOs, sockets, files with more than one hard link, other file
systems, the git fence's names in any case (.git, HEAD), names that look like credentials (a courtesy: the shown list is
what to check), names that collide once folded (each of them), names the disk can't hold. A subfolder that is one of the
protected folders stops the import. Standard library only.
"""
from __future__ import annotations

import dataclasses
import fnmatch
import os
import pathlib
import stat
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import hubconf  # noqa: E402
import i18n  # noqa: E402

_ = i18n.domain(__file__)

IMPORT_ENTRIES = 100_000   # files, folders and skipped entries alike
IMPORT_DEPTH = 64
IMPORT_SCAN_S = 600        # the scan or the copy takes no longer than this
IMPORT_S = 1800            # the service's import
SHOW = 20                  # skipped paths kept per reason (the rest counted)
FENCE = (".git", "head")   # folded


class Refused(Exception):
    pass


def _fold(name: str) -> str:
    import installed_services
    return installed_services.fold(name)


def _id(st) -> tuple[int, int]:
    return st.st_dev, st.st_ino


def chain(path) -> list[tuple[int, int]] | None:
    """The identities of path (resolved) and of each folder above it, up to /; None when one can't be told."""
    p = pathlib.Path(os.path.realpath(os.path.expanduser(str(path))))
    out = []
    for d in (p, *p.parents):
        try:
            out.append(_id(os.stat(d)))
        except OSError:
            return None
    return out


def protected() -> list[pathlib.Path]:
    """Every folder or file a folder to import from may neither be inside nor hold (missing ones are left out)."""
    import installed_services
    import policy
    import registry
    out = [hubconf.ROOT, *policy.instance_dirs(), hubconf.STATE, installed_services.root(), hubconf.p("git_origin"),
           hubconf.p("memory_copies", "~/.memory-copies"), hubconf.BUS_DIR, hubconf.runtimes_dir(),
           pathlib.Path.home() / "Library" / "Keychains"]
    for name, doc in hubconf.projects().items():
        d = registry.dirs({**(doc or {}), "name": name})
        out += [x for x in (d.get("workspace"), d.get("runtime")) if x]
        for e in (doc or {}).get("data") or []:
            if isinstance(e, dict) and isinstance(e.get("path"), str):
                out.append(hubconf.path(e["path"]))
    dirs, files = policy.credentials()
    out += [*dirs, *files]
    return [p for p in (pathlib.Path(x) for x in out if x) if os.path.lexists(p)]


def open_root(folder) -> tuple[int, os.stat_result, pathlib.Path]:
    """The folder opened (never through a link at its last part), its identity and its resolved path."""
    real = pathlib.Path(os.path.realpath(os.path.expanduser(str(folder))))
    fd = os.open(real, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    return fd, os.fstat(fd), real


def problem(fd: int, real: pathlib.Path) -> str | None:
    me = _id(os.fstat(fd))
    mine = chain(real)
    if not mine or mine[0] != me:
        return _("{folder} changed while it was checked", folder=real)
    home = chain(pathlib.Path.home())
    if home is None or me in home:
        return _("{folder} is, or holds, your home folder: name the folder the service kept its data in", folder=real)
    for p in protected():
        theirs = chain(p)
        if theirs is None:
            return _("{path} can't be told apart, so nothing is imported (is it readable?)", path=p)
        if theirs[0] in mine or me in theirs:
            return _("{folder} overlaps {path}, which is never imported from (copy the service's data out to a folder "
                     "of its own first)", folder=real, path=p)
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
    entries: int = 0
    keep: dict = dataclasses.field(default_factory=dict)        # relative path → identity (folders and files kept)
    sizes: dict = dataclasses.field(default_factory=dict)       # relative path → its size when shown (files)
    skipped: dict = dataclasses.field(default_factory=dict)     # why → [the first SHOW relative paths]
    counts: dict = dataclasses.field(default_factory=dict)      # why → how many
    top: list = dataclasses.field(default_factory=list)         # [(name, bytes)]
    largest: list = dataclasses.field(default_factory=list)     # [(relative folder, bytes)]


def _skip(plan: Plan, why: str, rel: str) -> None:
    plan.counts[why] = plan.counts.get(why, 0) + 1
    shown = plan.skipped.setdefault(why, [])
    if len(shown) < SHOW:
        shown.append(rel)


def _size(st) -> int:
    return max(st.st_size, getattr(st, "st_blocks", 0) * 512)


class _Walk:
    def __init__(self, plan: Plan, cap: int, guard: set, only: dict | None, on_dir, on_file):
        self.plan, self.cap, self.guard, self.only, self.on_dir, self.on_file = plan, cap, guard, only, on_dir, on_file
        self.end = time.monotonic() + IMPORT_SCAN_S

    def count(self) -> None:
        self.plan.entries += 1
        if self.plan.entries > IMPORT_ENTRIES:
            raise Refused(_("more than {n} files and folders", n=IMPORT_ENTRIES))
        if time.monotonic() > self.end:
            raise Refused(_("it took more than {m} minutes to go through", m=IMPORT_SCAN_S // 60))

    def walk(self, fd: int, dev: int, rel: str, depth: int) -> int:
        if depth > IMPORT_DEPTH:
            raise Refused(_("more than {n} folders deep", n=IMPORT_DEPTH))
        plan, total = self.plan, 0
        names = sorted(os.listdir(fd))
        folds: dict[str, list[str]] = {}
        for name in names:
            folds.setdefault(_fold(name), []).append(name)
        for name in names:
            self.count()
            r = f"{rel}/{name}" if rel else name
            try:
                name.encode("utf-8")
            except UnicodeEncodeError:
                _skip(plan, "name", r)
                continue
            folded = _fold(name)
            if len(folds[folded]) > 1:   # two names the disk takes for one: neither, each said
                _skip(plan, "collides", r)
                continue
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
            if self.only is not None and self.only.get(r) != _id(st):
                _skip(plan, "new or changed since shown", r)
                continue
            if stat.S_ISDIR(st.st_mode):
                if _id(st) in self.guard:
                    raise Refused(_("{path} inside it is a folder that is never imported from", path=r))
                try:
                    cfd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                except OSError:
                    _skip(plan, "unreadable", r)
                    continue
                try:
                    if _id(os.fstat(cfd)) != _id(st):
                        raise Refused(_("{path} changed while it was read", path=r))
                    plan.keep[r] = _id(st)
                    if self.on_dir:
                        self.on_dir(r)
                    sub = self.walk(cfd, dev, r, depth + 1)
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
            got = self.on_file(fd, name, r, st) if self.on_file else _size(st)
            if got is None:
                continue
            plan.files += 1
            plan.bytes += got
            plan.keep[r] = _id(st)
            plan.sizes[r] = st.st_size
            if plan.bytes > self.cap:
                raise Refused(_("more than {gb:.1f} GB", gb=self.cap / (1 << 30)))
            total += got
            if depth == 0:
                plan.top.append((name, got))
        return total


def _guard() -> set:
    return {c[0] for c in (chain(p) for p in protected()) if c}


def scan(fd: int, real: pathlib.Path, cap_bytes: int) -> Plan:
    st = os.fstat(fd)
    plan = Plan(real, _id(st))
    _Walk(plan, cap_bytes, _guard(), None, None, None).walk(fd, st.st_dev, "", 0)
    plan.top.sort(key=lambda x: -x[1])
    plan.largest = sorted(plan.largest, key=lambda x: -x[1])[:5]
    return plan


def _write_all(out: int, chunk: bytes) -> None:
    view = memoryview(chunk)
    while view:
        n = os.write(out, view)
        view = view[n:]


def copy(plan: Plan, dest: pathlib.Path, cap_bytes: int) -> Plan:
    """The copy into dest (made here, mode 700, must not exist): only what the scan kept, each entry still the one
    shown; the source opened again and required to be the folder that was scanned. The plan of what was copied."""
    os.mkdir(dest, 0o700)
    dfd = os.open(dest, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        sfd, st, _real = open_root(plan.root)
        try:
            if _id(st) != plan.ident:
                raise Refused(_("{folder} is not the folder that was shown", folder=plan.root))
            done = Plan(plan.root, plan.ident)

            # the copy's side by its path under dest: every folder there was made here, under import/, which no phase
            # of the service writes; the source's side only through descriptors
            def on_dir(rel):
                os.mkdir(rel, 0o700, dir_fd=dfd)

            def on_file(fd, name, rel, st_):
                src = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
                try:
                    s2 = os.fstat(src)
                    if not stat.S_ISREG(s2.st_mode) or s2.st_nlink > 1 or _id(s2) != _id(st_):
                        _skip(done, "new or changed since shown", rel)
                        return None
                    out = os.open(rel, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=dfd)
                    left, n = plan.sizes.get(rel, 0), 0   # no further than it was when shown: a file still growing is cut
                    try:
                        while left > 0 and (chunk := os.read(src, min(1 << 20, left))):
                            _write_all(out, chunk)
                            left -= len(chunk)
                            n += len(chunk)
                    finally:
                        os.close(out)
                    return n
                finally:
                    os.close(src)
            _Walk(done, cap_bytes, _guard(), plan.keep, on_dir, on_file).walk(sfd, st.st_dev, "", 0)
        finally:
            os.close(sfd)
    finally:
        os.close(dfd)
    return done
