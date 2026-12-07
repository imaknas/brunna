"""The write path of `brunna git-broker rebuild` and `restore` (docs/design/git-broker.md, "Step 2 build list", slice c).
bin/git_rebuild.py is the command and its read-only preconditions; this module is loaded only after they found nothing
(and never by --check). rebuild_repo is what the tests call in process on a throwaway project.

The order (S2): the project's services stopped and the scheduler's lock held (no job of any project starts meanwhile),
the folders checked again with nothing excepted, each repo the fence names rebuilt (the workspace's, the runtime
folder's: open point 11) and recorded, the services started again whatever happened, each from its unit rendered anew
from the published index (one whose unit still isn't its sandboxed one stays stopped, is alerted and fails the rebuild);
then `git_fence.py --report`.

Per repo (as the slice lists it, with the readings below):
  1. The old repo's objects go out on stdout, under the project's own profile with the exec guard (P2's rules), into
     hubconf.private_tmp(): `pack-objects --revs --all --reflog --indexed-objects`, plus each worktree's HEAD. A pack,
     not a bundle: a bundle carries only what refs reach, and the staged blobs in no commit, the older stash entries
     (in refs/stash's reflog) and a detached worktree's HEAD must survive. Its refs and stash list are read the same
     way. An alternates file (looked up through descriptors, before and after) stops the rebuild; it is never followed.
  2. A fresh repo in <state>/git-broker/<project>/build-<time>/w/.git through Broker.init_at (the init profile); P1
     takes the pack in with `index-pack --strict` (fsck), the pack readable for that call only (r1 S3), and writes the
     refs: refs/heads/, refs/tags/, refs/remotes/ and refs/notes/ (others, refs/replace/ among them, are dropped and
     said), HEAD as it was. Every branch's tree is read under P1 in the copy: a tracked path whose last component folds
     to HEAD stops the rebuild unless accepted (r2 B2).
  3. The config: the old one read without following a link, a regular file (a FIFO doesn't block), within a cap; its
     keys the config op would take go into the new one with init's (the rest dropped and said).
  4. The index: the old one's bytes read by /bin/cat under the project's own profile (a link there reaches only what
     the project reads), its entries with their skip-worktree and intent-to-add bits parsed here, then written under
     P1 by `update-index --index-info`, `--skip-worktree` and `add -N`, its stat information refreshed.
  5. Each stash entry, oldest first, by `stash store` under P1.
  6. info/exclude and the platform folder's files (both spellings) copied as the config is read: no link followed,
     regular files only, a size cap; anything else is said and left. The platform folder's git-broker/ (P2's working
     copies) isn't carried.
  7. Each recorded linked worktree (r1 S2): its admin dir's HEAD (as it was), commondir and gitdir written through the
     new dir's descriptor, its index by P1 (with its skip-worktree bits: mitigation 3's left-out files), its gitfile
     through no-follow descriptors from the project's folder; then both read back through the same descriptors, and
     each must name the other exactly. No `worktree repair` (open point 8). A worktree left detached (--accept-detached)
     gets nothing: its gitfile points at an admin dir the new repo doesn't have.
  8. The swap: one renameatx_np(RENAME_SWAP) between the new dir and the workspace's .git, on no-follow descriptors of
     both parents, after checking the .git there is still the folder the facts were read from and on the same volume,
     so .git is never missing. The old dir, now at the build path, moves to <state>/git-broker/<project>/before-<time>/.
  9. The record (repos.json, as make_repo records), and the rebuild in rebuilds.json (each repo's kept dir).
 10. The workspace's repo: the outbox letters and who/ requests step 6 carried into the new git dir moved into the
     project's platform folder, <ws>/.brunna/, under dispatch's lock (carry_letters; git-broker.md step 6e).
Reflogs aren't carried (refs/stash's entries are, as entries). Anything that fails before the swap removes the build
folder and leaves the old repo as it was.

The switch record (docs/design/git-broker.md, "Switch state: the rebuild's record is the authority", r5): before the
first swap, under the registry's lock, the precondition is checked again (the registry file's own enforce on, no other
entry overlapping the project's folders, a record standing with the same folders), the record written as rebuilding
with the folders' real paths and identities, and the index published (the project is fenced from here); a publish that
didn't happen takes the record back and stops. After every repo is swapped in, the services started again from units
rendered fenced (hold) and the project's session settings rendered (render-project-settings), the same checks are made
again under the lock, with the folders compared to the rebuilding record's, and the record written rebuilt with the
.git identity the rebuild made, then published; a publish that didn't happen fails the command (the record stays: the
project stays fenced).

restore: refused while a switch record stands (`brunna git-broker off` first), while the registry still has the switch
on, or while anything runs in its folders; each kept dir of that rebuild swapped back the same way (the rebuilt one
kept beside it as rebuilt-<time>), its records dropped, then the scan.

off: the record's one remover (Switch.off): from the main checkout, after an interactive yes; under the lock the index
published as if the record were absent, and only once it is the record unlinked; then render-services and
render-project-settings for the project. A publish that fails leaves the record (still fenced) and exits non-zero.
Idempotent: with no record it still publishes and renders.

  rebuild_repo(broker, project, root, accepted, detached, at=None, between=None) → dict
  restore(project, at, …) → list[str]                  the repos put back
  command(plan, accepted) / restore_command(project, at) / off_command(project) → exit code
  Switch(state)                                        the record's writes and their publishes (a seam for the tests)
"""
from __future__ import annotations

import contextlib
import datetime
import json
import os
import pathlib
import re
import shutil
import stat
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import git_broker as gb  # noqa: E402
import git_rebuild as gr  # noqa: E402
import hubconf  # noqa: E402
import i18n  # noqa: E402
import names  # noqa: E402

_ = i18n.domain(__file__)

RENAME_SWAP = 0x2                  # <sys/stdio.h>: renameatx_np's flag
LOCKF = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
FILE_CAP = 64 << 20                # a file of the platform folder, info/exclude
CARRIED = ("refs/heads/", "refs/tags/", "refs/remotes/", "refs/notes/")
KEEP_OUT = ("git-broker",)
COPY_DEPTH = 64                    # the platform folder's nesting the copy follows         # the platform folder's entries not carried (P2's working copies)


class Refused(Exception):
    """The rebuild stopped before the swap: nothing of the project's changed. Its text lists why."""


class LeftStopped(Exception):
    """The rebuild went through, and services of the project were left stopped (hold): their units aren't the
    sandboxed ones. The command says what was rebuilt, runs the scan and fails."""


def stamp() -> str:
    return datetime.datetime.now().strftime("%Y%m%d-%H%M%S")


def swap(fd1: int, name1: str, fd2: int, name2: str) -> None:
    """renameatx_np(RENAME_SWAP): both entries exchanged in one step (macOS; resolved when called)."""
    import ctypes
    import ctypes.util
    libc = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
    f = libc.renameatx_np
    f.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    if f(fd1, os.fsencode(name1), fd2, os.fsencode(name2), RENAME_SWAP) != 0:
        e = ctypes.get_errno()
        raise OSError(e, os.strerror(e))


def write_new(dfd: int, name: str, data: bytes, mode: int = 0o644) -> None:
    f = os.open(name, LOCKF, mode, dir_fd=dfd)
    try:
        gb.write_fd(f, data)
    finally:
        os.close(f)


def mkdir_at(dfd: int, name: str) -> int:
    try:
        os.mkdir(name, 0o755, dir_fd=dfd)
    except FileExistsError:
        pass
    return os.open(name, gr.DIRF, dir_fd=dfd)


class Rebuild:
    """One repo's rebuild. Every git runs under a profile: "own" (the project's service profile: /bin/cat only),
    "project" (its profile plus the exec guard, P2's rules: reads of the old repo) or "p1" (the git-dir writer on the
    new repo)."""

    def __init__(self, broker, project: str, root, accepted=(), detached=(), at: str | None = None, between=None,
                 say=None):
        self.b = broker
        self.b.ready()
        self.project = project
        self.projects = broker.projects()
        self.doc = {**self.projects[project], "name": project}
        self.pol = broker.policy_for(project, self.doc, self.projects)
        self.root = pathlib.Path(os.path.realpath(root))
        self.old = self.root / ".git"
        self.accepted = {os.path.realpath(os.path.expanduser(a)) for a in accepted}
        self.detached = {os.path.realpath(os.path.expanduser(a)) for a in detached}
        self.at = at or stamp()
        self.between = between or (lambda wt: None)
        self.notes: list[str] = []
        self.say = say or self.notes.append
        self.dir = gb.repos_file(broker.state, project).parent
        self.build = self.dir / f"build-{self.at}"
        self.new = self.build / "w" / ".git"
        self.timeout = gb.setting("long_timeout_s", 1800)
        import registry
        d = registry.dirs(self.doc)
        self.dirs = [pathlib.Path(p) for p in (d.get("workspace"), d.get("runtime")) if p]
        ws = d.get("workspace")
        self.workspace = bool(ws) and self.root == pathlib.Path(os.path.realpath(ws))
        self.kept_name = f"before-{self.at}-{'workspace' if self.workspace else 'runtime'}"
        self.swapped = False

    # ---------- running git ----------

    def profile(self, kind: str, readable=()) -> str:
        import seatbelt
        if kind == "p1":
            return seatbelt.git_writer_profile(self.pol, [self.new], [*self.b.readable_of(self.doc, self.pol),
                                                                      *readable], self.b.git_paths)
        if kind == "project":
            return seatbelt.materialiser_profile(self.pol, self.dirs, self.b.git_paths)
        return seatbelt.service_profile(self.pol, self.dirs)

    def git(self, kind: str, args, *, git_dir=None, work=None, index=None, stdin=None, stdout=None, readable=(),
            env=None, check: bool = True) -> gb.subprocess.CompletedProcess:
        """git (or /bin/cat for "own") under its profile, the environment from scratch (Broker.env)."""
        extra = {"GIT_LITERAL_PATHSPECS": "1", **(env or {})}
        if kind != "own":
            extra["GIT_DIR"] = str(git_dir or (self.new if kind == "p1" else self.old))
            extra["GIT_WORK_TREE"] = str(work or self.root)
        if index is not None:
            extra["GIT_INDEX_FILE"] = str(index)
        argv = [gb.SANDBOX_EXEC, "-p", self.profile(kind, tuple(str(r) for r in readable)),
                *([self.b.git, *self.b.hardened()] if kind != "own" else []), *args]
        feed = stdin if isinstance(stdin, (bytes, type(None))) else None
        r = subprocess.run(argv, cwd=str(self.root), env=self.b.env({}, extra), input=feed,
                           stdin=None if feed is not None else (stdin if stdin is not None else subprocess.DEVNULL),
                           stdout=stdout or subprocess.PIPE, stderr=subprocess.PIPE, timeout=self.timeout,
                           start_new_session=True)
        if check and r.returncode != 0:
            err = (r.stderr or b"").decode("utf-8", errors="replace").strip()[-400:]
            raise Refused(_("git {what} failed in the rebuild of {path}: {why}", what=args[0], path=self.old,
                            why=err or f"exit {r.returncode}"))
        return r

    # ---------- the old repo ----------

    def facts(self) -> gr.Repo:
        rep = gr.repo_facts(self.project, self.doc, self.root, self.workspace, self.accepted, self.detached)
        if rep.refusals:
            raise Refused("\n".join(rep.refusals))
        fd = gr.open_dir(self.root, [".git"])
        try:
            config = gr.read_file(fd, "config", gr.CONFIG_CAP) or b""
        finally:
            os.close(fd)
        if re.search(rb"(?im)^\s*refstorage\s*=", config):
            raise Refused(_("{path} keeps its refs in a reftable: not rebuilt", path=self.old))
        self.config = config
        return rep

    def no_alternates(self) -> None:
        fd = gr.open_dir(self.root, [".git"])
        try:
            if (alt := gr.alternates(fd)):
                raise Refused(_("{path} has an alternates file (objects/info/{name}): the rebuild stops and never "
                                "follows it", path=self.old, name=alt[0]))
        finally:
            os.close(fd)

    def old_refs(self) -> tuple[list[tuple[str, str, str]], bytes]:
        """([(oid, ref, symref target)]), HEAD as written), read as the project."""
        r = self.git("project", ["for-each-ref", "--format=%(objectname)%00%(refname)%00%(symref)%00"])
        parts = r.stdout.split(b"\0")
        refs = []
        for i in range(0, len(parts) - 2, 3):
            oid, ref, sym = (os.fsdecode(x.strip(b"\n")) for x in parts[i:i + 3])
            refs.append((oid, ref, sym))
        fd = gr.open_dir(self.root, [".git"])
        try:
            head = gr.read_file(fd, "HEAD", gr.POINTER_CAP) or b""
        finally:
            os.close(fd)
        if not gr.head_of(head):
            raise Refused(_("{path}/HEAD isn't as git writes it", path=self.old))
        return refs, head

    def old_stash(self, refs) -> list[tuple[str, str]]:
        """refs/stash's entries, newest first: (commit, message)."""
        if not any(ref == "refs/stash" for _o, ref, _s in refs):
            return []
        r = self.git("project", ["log", "-g", "-z", "--format=%H%x01%gs", "refs/stash"])
        out = []
        for rec in r.stdout.split(b"\0"):
            if rec.strip():
                oid, _sep, msg = rec.strip(b"\n").partition(b"\x01")
                out.append((oid.decode(), msg.decode("utf-8", errors="replace")))
        return out

    def pack(self, extra: list[str], dest: pathlib.Path) -> None:
        with open(dest, "wb") as fh:
            self.git("project", ["pack-objects", "--stdout", "-q", "--revs", "--all", "--reflog", "--indexed-objects"],
                     stdin="".join(f"{o}\n" for o in extra).encode(), stdout=fh)

    def old_index(self, *parts: str) -> list[gr.Entry] | None:
        """An index of the old repo (the main one, or worktrees/<n>/index), its bytes read by /bin/cat as the project."""
        path = self.old.joinpath(*parts, "index")
        if not os.path.lexists(path):
            return None
        r = self.git("own", ["/bin/cat", "--", str(path)], check=False)
        if r.returncode != 0:
            raise Refused(_("{path} can't be read as {project}", path=path, project=self.project))
        if len(r.stdout) > gr.INDEX_CAP:
            raise Refused(_("{path} is over {cap} bytes", path=path, cap=gr.INDEX_CAP))
        try:
            return gr.index_entries(r.stdout, 32 if self.sha256 else 20)
        except ValueError as e:
            raise Refused(_("{path} can't be rebuilt ({why})", path=path, why=e)) from None

    # ---------- the new repo ----------

    def config_pairs(self) -> list[tuple[str, str]]:
        """The old config's keys the config op would take (git_fence.check_key narrowed by r2 S3, only the registry's
        URL for a remote, the remotes whose URL stays); core.* left to init."""
        import git_fence
        work = self.b.work()
        try:
            (work / "config").write_bytes(self.config)
            pairs = git_fence.config_pairs(work / "config", work)
        except git_fence.Unreadable as e:
            raise Refused(_("the old config can't be read ({why})", why=e)) from None
        finally:
            shutil.rmtree(work, ignore_errors=True)
        ctx = {"doc": self.doc, "project": self.project}
        remotes = {gb.remote_of(k) for k, v in pairs if v is not None and k.lower().endswith(".url")
                   and gb.remote_of(k) and self.b.config_value_ok(ctx, k, v, {gb.remote_of(k)}) is None} - {None}
        keep, dropped = [], []
        for k, v in pairs:
            if v is None or k.lower().startswith("core.") or k.lower().startswith("extensions."):
                continue
            r = gb.remote_of(k)
            if (r is not None and r not in remotes) or self.b.config_value_ok(ctx, k, v, remotes) is not None:
                dropped.append(k)
                continue
            keep.append((k, v))
        if dropped:
            self.say(_("{path}: config keys not carried (the config op wouldn't take them): {keys}", path=self.old,
                       keys=", ".join(sorted(set(dropped)))))
        return keep

    def make(self) -> None:
        self.build.mkdir(parents=True)
        (self.build / "w").mkdir()
        self.b.init_at(self.doc, self.pol, self.build / "w", "sha256" if self.sha256 else None, self.config_pairs())

    def take_pack(self, pack: pathlib.Path) -> None:
        with open(pack, "rb") as fh:
            self.git("p1", ["index-pack", "--stdin", "--strict"], stdin=fh, stdout=subprocess.DEVNULL)

    def write_refs(self, refs, head: bytes) -> None:
        lines, dropped, syms = [], [], []
        for oid, ref, sym in refs:
            if ref == "refs/stash":
                continue
            if not ref.startswith(CARRIED) or ".." in ref:
                dropped.append(ref)
            elif sym:
                if sym.startswith("refs/remotes/") and ref.startswith("refs/remotes/"):
                    syms.append((ref, sym))
                else:
                    dropped.append(ref)
            else:
                lines.append(f"update {ref} {oid}\n")
        if lines:
            self.git("p1", ["update-ref", "--stdin"], stdin="".join(lines).encode())
        for ref, sym in syms:
            self.git("p1", ["symbolic-ref", ref, sym])
        h = head.decode().strip()
        if h.startswith("ref: "):
            self.git("p1", ["symbolic-ref", "HEAD", h[5:]])
        else:
            self.git("p1", ["update-ref", "--no-deref", "HEAD", h])
        if dropped:
            self.say(_("{path}: refs not carried: {refs}", path=self.old, refs=", ".join(sorted(dropped))))

    def tracked_heads(self, refs) -> None:
        """Every branch's tree, read under P1 in the copy (r2 B2): no tracked path whose last component folds to HEAD,
        unless accepted."""
        found = []
        for oid in sorted({o for o, ref, sym in refs if ref.startswith("refs/heads/") and not sym}):
            r = self.git("p1", ["ls-tree", "-r", "-z", "--name-only", "--full-tree", oid])
            for p in r.stdout.split(b"\0"):
                if p and gb.folds_to_head(p) and str(self.root / os.fsdecode(p)) not in self.accepted:
                    found.append(os.fsdecode(p))
        if found:
            raise Refused(_("{path}: a branch tracks {entries}, whose name folds to HEAD (a git-dir shape): remove it "
                            "from the branches, or accept each with --accept <path>", path=self.old,
                            entries=", ".join(sorted(set(found)))))

    def write_index(self, entries: list[gr.Entry] | None, git_dir: pathlib.Path, work: pathlib.Path) -> None:
        if entries is None:
            return
        for e in entries:
            if e.mode & 0o170000 == 0o160000 or (gb.folds_to_head(e.path) and str(work / os.fsdecode(e.path))
                                                  not in self.accepted):
                raise Refused(_("{path}: the index holds {entry}, which the platform doesn't serve", path=git_dir,
                                entry=os.fsdecode(e.path)))
        index = git_dir / "index"
        info = b"".join(b"%o %s %d\t%s\0" % (e.mode, e.oid.encode(), e.stage, e.path) for e in entries if not e.ita)
        kw = {"git_dir": git_dir, "work": work, "index": index}
        self.git("p1", ["update-index", "-z", "--index-info"], stdin=info, **kw)
        skip = [e.path for e in entries if e.skip and not e.ita]
        if skip:
            self.git("p1", ["update-index", "-z", "--skip-worktree", "--stdin"], stdin=b"\0".join(skip) + b"\0", **kw)
        ita = [e.path for e in entries if e.ita]
        here = [p for p in ita if os.path.lexists(work / os.fsdecode(p))]
        if here:
            self.git("p1", ["add", "-N", "--pathspec-from-file=-", "--pathspec-file-nul"],
                     stdin=b"\0".join(here) + b"\0", **kw)
        if len(here) != len(ita):
            self.say(_("{path}: intent-to-add entries whose file is gone weren't carried: {paths}", path=git_dir,
                       paths=", ".join(os.fsdecode(p) for p in ita if p not in here)))
        self.git("p1", ["update-index", "-q", "--refresh"], check=False, **kw)

    def store_stash(self, stash) -> None:
        for oid, msg in reversed(stash):
            self.git("p1", ["stash", "store", "-q", "-m", msg, oid])

    def copy_files(self, nfd: int) -> None:
        """info/exclude, and the platform folder's files (both spellings): no link followed, regular files only, a
        size cap; anything else said and left."""
        ofd = gr.open_dir(self.root, [".git"])
        try:
            try:
                ifd = os.open("info", gr.DIRF, dir_fd=ofd)
            except FileNotFoundError:
                ifd = None
            except OSError:
                self.say(_("{path}/info isn't a folder: not carried", path=self.old))
                ifd = None
            if ifd is not None:
                try:
                    data = gr.read_file(ifd, "exclude", FILE_CAP, one_name=True)
                except gr.Unreadable as e:
                    self.say(_("{path}/info/exclude not carried: {why}", path=self.old, why=e))
                    data = None
                finally:
                    os.close(ifd)
            # the project's own platform folder in each worktree (its locks, its test runs; docs/design/git-broker.md
            # step 5, slice 5c), excluded from the start: no sandbox of it writes info/exclude after this
            data = data if ifd is not None else None
            lines = (data or b"").split(b"\n")
            add = [f"/.{n}/".encode() for n in names.all("product") if f"/.{n}/".encode() not in lines]
            data = (data or b"") + (b"" if not data or data.endswith(b"\n") else b"\n") \
                + b"".join(x + b"\n" for x in add)
            nifd = mkdir_at(nfd, "info")
            try:
                write_new(nifd, "exclude", data)
            finally:
                os.close(nifd)
            for name in names.all("repo_dir"):
                try:
                    sfd = os.open(name, gr.DIRF, dir_fd=ofd)
                except FileNotFoundError:
                    continue
                except OSError:
                    self.say(_("{path}/{name} isn't a folder: not carried", path=self.old, name=name))
                    continue
                dfd = mkdir_at(nfd, name)
                try:
                    self.copy_tree(sfd, dfd, self.old / name, top=True)
                finally:
                    os.close(dfd)
                    os.close(sfd)
        finally:
            os.close(ofd)

    def carry_letters(self) -> None:
        """After the workspace's swap (docs/design/git-broker.md step 6e): the letters of the old platform folder's
        outbox and its who/ requests (not answers), as copy_files carried them into the new git dir, moved into the
        project's platform folder (<ws>/.brunna/), where its sessions and dispatch now look; the kept dir keeps its own.
        Both sides through no-follow descriptors (a link the project planted refuses the file, which stays where it was
        and is said); a name already there is left and said. Under dispatch's lock, so it never reads one letter in both
        places."""
        import fcntl
        import nofollow
        new_git, to = self.root / ".git", f".{names.current('product')}"
        wanted = {"outbox": lambda n: True, "who": lambda n: n.endswith(".json") and not n.endswith(".answer.json")}
        try:
            hubconf.BUS_DIR.mkdir(parents=True, exist_ok=True)
            lock = open(hubconf.BUS_DIR / "dispatch.lock", "a")
        except OSError as e:   # the rebuild is done: said, the letters left where dispatch still reads them
            self.say(_("the old outbox's letters weren't moved ({why}): dispatch still takes them where they are",
                       why=e))
            return
        with lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            for name in names.all("repo_dir"):
                for sub, keep in wanted.items():
                    rel = f"{name}/{sub}"
                    try:
                        found = nofollow.entries(new_git, rel) or []
                    except OSError as e:
                        self.say(_("{path} not looked in for letters: {why}", path=new_git / rel, why=e))
                        continue
                    for n in sorted(found):
                        if n.startswith(".") or not keep(n):
                            continue
                        src, dst = f"{rel}/{n}", f"{to}/{sub}/{n}"
                        try:
                            if nofollow.lstat(self.root, dst) is not None:
                                self.say(_("{path} not moved: {dest} is there already", path=new_git / src,
                                           dest=self.root / dst))
                                continue
                            data = nofollow.read(new_git, src, FILE_CAP, single=True)
                            if data is None:
                                continue
                            nofollow.replace(self.root, dst, data)
                            nofollow.remove(new_git, src)
                        except OSError as e:
                            self.say(_("{path} not moved to {dest}: {why}", path=new_git / src, dest=self.root / dst,
                                       why=e))

    def copy_tree(self, sfd: int, dfd: int, where: pathlib.Path, top: bool = False, depth: int = 0) -> None:
        if depth > COPY_DEPTH:
            self.say(_("{path} not carried: folders nested over {n} deep", path=where, n=COPY_DEPTH))
            return
        for e in sorted(os.scandir(sfd), key=lambda x: x.name):
            if top and e.name in KEEP_OUT:
                continue
            st = os.stat(e.name, dir_fd=sfd, follow_symlinks=False)
            if stat.S_ISDIR(st.st_mode):
                try:
                    cfd = os.open(e.name, gr.DIRF, dir_fd=sfd)
                except OSError:
                    self.say(_("{path} not carried (it changed while it was read)", path=where / e.name))
                    continue
                nfd = mkdir_at(dfd, e.name)
                try:
                    self.copy_tree(cfd, nfd, where / e.name, depth=depth + 1)
                finally:
                    os.close(nfd)
                    os.close(cfd)
            elif stat.S_ISREG(st.st_mode) and st.st_nlink > 1:
                self.say(_("{path} not carried: it has more than one name (a hard link)", path=where / e.name))
            elif stat.S_ISREG(st.st_mode):
                try:
                    data = gr.read_file(sfd, e.name, FILE_CAP, one_name=True)
                except gr.Unreadable as err:
                    self.say(_("{path} not carried: {why}", path=where / e.name, why=err))
                    continue
                if data is not None:
                    write_new(dfd, e.name, data, st.st_mode & 0o755)
            else:
                self.say(_("{path} not carried: it isn't a regular file or a folder", path=where / e.name))

    def worktree(self, wt: gr.Worktree, nfd: int) -> None:
        """A recorded linked worktree in the new repo (r1 S2): admin files through the new dir's descriptor, its index
        by P1, its gitfile through no-follow descriptors from the project's folder; both read back."""
        entries = self.old_index("worktrees", wt.admin)
        wtfd = mkdir_at(nfd, "worktrees")
        try:
            os.mkdir(wt.admin, 0o755, dir_fd=wtfd)
            afd = os.open(wt.admin, gr.DIRF, dir_fd=wtfd)
        finally:
            os.close(wtfd)
        try:
            write_new(afd, "HEAD", wt.head if wt.head.endswith(b"\n") else wt.head + b"\n")
            write_new(afd, "commondir", b"../..\n")
            write_new(afd, "gitdir", os.fsencode(f"{wt.path}/.git\n"))
        finally:
            os.close(afd)
        self.write_index(entries, self.new / "worktrees" / wt.admin, wt.path)
        gitfile = os.fsencode(f"gitdir: {self.old}/worktrees/{wt.admin}\n")
        base = max((r for r in gb.project_roots(self.doc) if gb.within(wt.path, r)), key=lambda r: len(r.parts))
        wfd = gb.open_below(base, wt.path.relative_to(base).parts)
        try:
            if not gb.real_of(wfd) == wt.path:
                raise Refused(_("the worktree {wt} isn't where its admin dir says", wt=wt.path))
            st = os.stat(".git", dir_fd=wfd, follow_symlinks=False)
            if not stat.S_ISREG(st.st_mode):
                raise Refused(_("{wt}/.git isn't a gitfile", wt=wt.path))
            tmp = f".git.rebuild-{self.at}"
            gb.unlink_at(wfd, tmp)
            write_new(wfd, tmp, gitfile)
            os.replace(tmp, ".git", src_dir_fd=wfd, dst_dir_fd=wfd)
            self.between(wt)
            back = gb.read_at(wfd, ".git", gr.POINTER_CAP)
        finally:
            os.close(wfd)
        afd = gr.open_dir(self.new, ["worktrees", wt.admin])
        try:
            named = gr.read_file(afd, "gitdir", gr.POINTER_CAP)
        finally:
            os.close(afd)
        if back != gitfile or named != os.fsencode(f"{wt.path}/.git\n"):
            raise Refused(_("the worktree {wt}: its gitfile and its admin dir's gitdir don't name each other after "
                            "they were written (changed meanwhile); nothing was swapped", wt=wt.path))

    # ---------- the swap ----------

    def swap_in(self, rep: gr.Repo) -> pathlib.Path:
        """The new dir and the repo's .git exchanged in one rename; the old one moved to before-<time>-<which> (one
        name per repo of the project: the workspace's and the runtime folder's never meet). Once swapped, the build
        folder holds the old repo: it is never removed until the old one is where it is kept (self.swapped)."""
        cfd = os.open(self.root, gr.DIRF)
        bfd = gr.open_dir(self.build, ["w"])
        pfd = os.open(self.dir, gr.DIRF)
        before = self.kept_name
        try:
            st = os.stat(".git", dir_fd=cfd, follow_symlinks=False)
            if not stat.S_ISDIR(st.st_mode) or (st.st_dev, st.st_ino) != (rep.dev, rep.ino):
                raise Refused(_("{path} was replaced while it was rebuilt; nothing was swapped", path=self.old))
            if not gr.same_volume(self.dir, self.old):
                raise Refused(_("{path} isn't on the same volume as the platform's state: the swap can't be one "
                                "rename", path=self.old))
            if gr.exists_at(pfd, before):
                raise Refused(_("{path} is already there; nothing was swapped", path=self.dir / before))
            swap(bfd, ".git", cfd, ".git")
            self.swapped = True
            os.rename(".git", before, src_dir_fd=bfd, dst_dir_fd=pfd)
            self.swapped = False   # the old one is kept: the build folder holds nothing of the project's any more
        finally:
            for f in (cfd, bfd, pfd):
                os.close(f)
        shutil.rmtree(self.build, ignore_errors=True)
        return self.dir / before

    def run(self) -> dict:
        rep = self.facts()
        self.sha256 = rep.sha256
        self.no_alternates()
        refs, head = self.old_refs()
        stash = self.old_stash(refs)
        worktrees = [w for w in rep.worktrees if w.known and not w.gone]
        extra = [o for o, _m in stash] + [w.head.decode().strip() for w in worktrees
                                          if not w.head.startswith(b"ref: ")]
        main_index = self.old_index()
        work = self.b.work()
        try:
            self.make()
            pack = work / "old.pack"
            self.pack(extra, pack)
            self.no_alternates()
            self.take_pack(pack)
            self.write_refs(refs, head)
            self.tracked_heads(refs)
            self.write_index(main_index, self.new, self.root)
            self.store_stash(stash)
            nfd = gr.open_dir(self.new)
            try:
                self.copy_files(nfd)
                for wt in worktrees:
                    self.worktree(wt, nfd)
            finally:
                os.close(nfd)
            kept = self.swap_in(rep)
        except BaseException:
            if not self.swapped:
                shutil.rmtree(self.build, ignore_errors=True)
            else:   # swapped, the old repo not yet kept: it is in the build folder, which stays (never removed)
                raise Refused(_("{path} was swapped, but the old one couldn't be moved to where it is kept: it is in "
                                "{build}; nothing was removed", path=self.old, build=self.build / "w" / ".git"))
            raise
        finally:
            shutil.rmtree(work, ignore_errors=True)
        try:   # after the swap: the record of where the old one is kept comes first
            note_rebuild(self.b.state, self.project, self.at, [{"git": str(self.old), "before": str(kept)}])
            fd = gr.open_dir(self.root, [".git"])
            try:
                st = os.fstat(fd)
            finally:
                os.close(fd)
            self.b.record(self.project, self.old, st, workspace=self.workspace)
        except (OSError, ValueError) as e:
            raise Refused(_("{path} was rebuilt, but it couldn't be recorded ({why}); the old one is kept in {kept}",
                            path=self.old, why=e, kept=kept)) from None
        if self.workspace:
            self.carry_letters()
        for w in rep.worktrees:
            if w.gone:
                self.say(_("the worktree {wt} is gone: its admin dir wasn't carried", wt=w.path))
            elif not w.known:
                self.say(_("the worktree {wt} is left detached: its files stay, git there says it isn't a repository; "
                           "move its work out, then remove the folder (a new worktree of the same name would be "
                           "found by its old gitfile)", wt=w.path))
        return {"git": str(self.old), "before": str(kept)}


def rebuild_repo(broker, project: str, root, accepted=(), detached=(), at: str | None = None, between=None,
                 say=None) -> dict:
    """One repo rebuilt (the slice's steps 1 to 9): {"git", "before"}. Refused before the swap leaves it as it was."""
    return Rebuild(broker, project, root, accepted, detached, at, between, say).run()


# ---------- the record of rebuilds ----------

def rebuilds_file(state, project: str) -> pathlib.Path:
    return gb.repos_file(state, project).parent / "rebuilds.json"


def note_rebuild(state, project: str, at: str, repos: list[dict]) -> None:
    f = rebuilds_file(state, project)
    try:
        doc = json.loads(f.read_text())
    except (OSError, ValueError):
        doc = {"rebuilds": []}
    entry = next((r for r in doc["rebuilds"] if r.get("at") == at and not r.get("restored")), None)
    if entry is None:
        doc["rebuilds"].append({"at": at, "repos": list(repos), "restored": None})
    else:
        entry["repos"] += [r for r in repos if r not in entry["repos"]]
    hubconf.write_atomic(f, json.dumps(doc, indent=1) + "\n")


def drop_records(state, project: str, gits: set[str]) -> None:
    f = gb.repos_file(state, project)
    try:
        recs = json.loads(f.read_text()).get("repos") or []
    except (OSError, ValueError):
        return
    hubconf.write_atomic(f, json.dumps({"repos": [r for r in recs if r.get("git") not in gits]}, indent=1) + "\n")


# ---------- holding the project still ----------

@contextlib.contextmanager
def hold(project: str, doc: dict, stop=None, start=None, lock=None):
    """The project's services stopped and the scheduler's lock held (no job starts) for the rebuild; the services
    started again whatever happened, each from the unit rendered anew from the published index (start_services). A
    service whose unit isn't its sandboxed one stays stopped: then, when the rebuild itself went through, this raises
    LeftStopped after the lock is let go (the rebuild's command fails; its own error, if it had one, is the one said).
    stop/start/lock: seams for the test (start(stopped) -> the labels left stopped)."""
    stop = stop or stop_services
    start = start or (lambda stopped: start_services(stopped, project, doc))
    lock = lock or scheduler_lock
    left: list | None = None
    with lock():
        stopped: list = []   # filled as each is stopped, so one that fails midway still starts the others again
        try:
            stop(project, doc, stopped)
            yield
        finally:
            left = start(stopped)
    if left:
        raise LeftStopped(_("{project}'s services {labels} were left stopped: their units aren't the sandboxed ones",
                            project=project, labels=", ".join(left)))


@contextlib.contextmanager
def scheduler_lock():
    import memlock
    path = hubconf.STATE / "scheduler.lock"
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o644)
    try:
        if not memlock.flock(fd, 300):
            raise Refused(_("the scheduler's lock wasn't free within 5 minutes (a long tick): try again"))
        yield
    finally:
        os.close(fd)


def _services_module():
    import importlib.util
    spec = importlib.util.spec_from_file_location("render_services", hubconf.ROOT / "bin" / "render-services.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def stop_services(project: str, doc: dict, stopped: list) -> None:
    """The project's loaded services unloaded (launchd), each added to stopped as it goes, to be started again."""
    import registry
    if hubconf.service_manager() != "launchd" or not doc.get("services"):
        return
    rs = _services_module()
    uid = os.getuid()
    for svc in doc.get("services") or []:
        label = registry.service_label(project, doc, svc)
        if rs.loaded_from(uid, label) is not None:
            stopped.append((rs, uid, label))
            rs._unload(uid, label)


def sandboxed_unit(rs, project: str, label: str) -> bool:
    """Whether every file installed under label is the project's sandboxed unit as render-services writes it now: its
    sandboxed-run skeleton (isolation.wrap_service, the platform's Python isolated), never a plain one."""
    files = rs.installed().get(label) or {}
    if not files or any(d is None for d in files.values()):
        return False
    for n, data in files.items():
        if n.endswith(".timer"):
            continue
        w = rs.as_written(label, n, data)
        if not w or rs.sandboxed_for(w) != project or rs.without_shell(w.argv)[1:3] != ["-I", "-B"]:
            return False
    return True


def _alert(text: str) -> None:
    import alert
    alert.send(text)


def start_services(stopped: list[tuple], project: str | None = None, doc: dict | None = None) -> list[str]:
    """Each stopped service rendered again from the published index (render-services for its label: the unit on disk
    may be one written plain while the project was switched off, and render-services loads what it writes), then
    loaded if it isn't yet. A sandboxed project's service whose unit still isn't its sandboxed one (render-services
    couldn't write it: it can't be rendered, its work in flight held it back, a file that isn't the platform's) is not
    started: it stays stopped, said and alerted, and its label is returned. One that doesn't load is said (never
    silent)."""
    if not stopped:
        return []
    import registry
    rs = stopped[0][0]
    labels = [label for _rs, _uid, label in stopped]
    problems: list[str] = []
    pub = {}
    try:
        index = registry.refresh()   # the published index: never one this process computed and didn't publish
        pub = (index.get("projects") or {}).get(project) or {} if project else {}
        want, problems, keep, _keepalive = rs._desired(index)
        for label in labels:
            rs.perform(rs._changes(want, keep, only=label, problems=problems), problems)
    except Exception as e:   # noqa: BLE001 (what is on disk is checked below whatever happened here)
        print(_("render-services: {why}", why=f"{type(e).__name__}: {e}"[:300]), file=sys.stderr)
    for why in problems:   # its own about these services (the run's others are said by its own runs)
        if any(label in why for label in labels):
            print(_("render-services: {why}", why=why), file=sys.stderr)
    # sandboxed if either the published entry or the one the rebuild was planned from says so (if that can't be told: so)
    try:
        fenced = bool(project) and (registry.runs_sandboxed({**(doc or {}), "name": project}, project)
                                    or bool(pub) and registry.runs_sandboxed({**pub, "name": project}, project))
    except Exception:   # noqa: BLE001
        fenced = True
    left = []
    for _rs, uid, label in stopped:
        try:   # this runs in hold's finally: nothing here may leave the other services unstarted or unsaid
            plain_unit = fenced and not sandboxed_unit(rs, project, label)
        except Exception as e:   # noqa: BLE001 (a unit that can't be read is not taken for the sandboxed one)
            print(_("render-services: {why}", why=f"{label}: {type(e).__name__}: {e}"[:300]), file=sys.stderr)
            plain_unit = True
        if plain_unit:
            left.append(label)
            text = _("{label} ({project}) was not started again after the rebuild: its unit isn't the sandboxed one "
                     "(one written while the project was switched off?), and render-services couldn't write that; it "
                     "stays stopped until `brunna config apply` writes and loads its sandboxed unit", label=label,
                     project=project)
            print(text, file=sys.stderr)
            try:
                _alert(text)
            except Exception as e:   # noqa: BLE001 (said above in any case)
                print(_("the alert couldn't be sent: {error}", error=e), file=sys.stderr)
            continue
        try:
            if rs.loaded_from(uid, label) is not None:   # render-services loaded it
                continue
            r = rs.bootstrap(uid, label, rs.AGENTS / f"{label}.plist")
            why = None if r.returncode == 0 else (r.stderr or "").strip()[:200] or f"exit {r.returncode}"
        except Exception as e:   # noqa: BLE001 (said, and the next one is still started)
            why = str(e) or type(e).__name__
        if why:
            print(_("{label} didn't start again after the rebuild ({why}): brunna config apply loads it", label=label,
                    why=why), file=sys.stderr)
    return left


# ---------- the switch record ----------

class Switch:
    """The switch record's writes, each under the registry's lock and followed by a publish in the same critical
    section (registry.switch_lock, registry.publish_switch). state: where the records are (the broker's)."""

    def __init__(self, state=None):
        self.state = pathlib.Path(state or hubconf.STATE)

    def _checked(self, project: str, pinned: dict | None) -> tuple[pathlib.Path, pathlib.Path | None]:
        """Under the lock: the registry file's own entry on, its folders the pinned record's (when given), no other
        entry overlapping them. Returns (workspace, runtime folder) as the entry derives them."""
        import policy
        import registry
        own = registry.yaml_entry(project)
        if not policy.git_platform(own):
            raise Refused(_("{project}'s registry entry doesn't have enforce.git: platform on (anymore); nothing was "
                            "recorded", project=project))
        own = {**own, "name": project}
        if pinned is not None and (differ := registry.paths_differ(project, own, pinned)):
            raise Refused(_("{project}'s registry entry changed its folders during the rebuild ({what}); nothing was "
                            "recorded", project=project, what="; ".join(differ)))
        index = registry._refresh(False, False, True)   # computed under the lock, not published
        if (others := gr.overlapping(project, own, index.get("projects") or {})):
            raise Refused(_("{others}'s folders overlap {project}'s; nothing was recorded", others=", ".join(others),
                            project=project))
        if project in (hubconf.get("service_sandbox_exempt", []) or []):
            raise Refused(_("{project} is in service_sandbox_exempt; nothing was recorded", project=project))
        d = registry.dirs(own)
        ws = d.get("workspace")
        if not ws:
            raise Refused(_("{project} has no workspace; nothing was recorded", project=project))
        return ws, d.get("runtime")

    def begin(self, project: str) -> dict:
        """The rebuilding record, before the first swap (r5 S-1: its folders and identities from the start)."""
        import registry
        import switch_state
        with registry.switch_lock():
            cur = switch_state.read(project, self.state)
            if cur is not None and not switch_state.valid(cur):   # the precondition, again under the lock
                raise Refused(_("{project}'s switch record can't be read: run brunna git-broker off {project}, then the "
                                "rebuild", project=project))
            ws, rt = self._checked(project, cur if cur is not None and cur["state"] == "rebuilt" else None)
            rec = switch_state.record("rebuilding", ws, rt,
                                      since=datetime.datetime.now().astimezone().isoformat(timespec="seconds"))
            switch_state.write(project, rec, self.state)
            try:
                published = registry.publish_switch() is not None
                why = None
            except Exception as e:   # noqa: BLE001 (whatever it was, nothing is swapped yet: the record goes back)
                published, why = False, f"{type(e).__name__}: {e}"[:300]
            if not published:
                if cur is None:
                    switch_state.remove(project, self.state)
                else:
                    switch_state.write(project, cur, self.state)
                raise Refused(_("{project}: the registry index wasn't published after its switch record was written; "
                                "the record was taken back and nothing was changed", project=project)
                              + (f" ({why})" if why else ""))
        return rec

    def finish(self, project: str, pinned: dict, at: str) -> dict:
        """The rebuilt record, last: the folders checked against the rebuilding record's, under the lock."""
        import registry
        import switch_state
        with registry.switch_lock():
            cur = switch_state.read(project, self.state)
            if cur != pinned:
                raise Refused(_("{project}'s switch record changed during the rebuild; nothing more was recorded "
                                "(it stays fenced)", project=project))
            ws, rt = self._checked(project, pinned)
            rec = switch_state.record("rebuilt", ws, rt, git=switch_state.git_identity(ws), at=at,
                                      since=pinned.get("since"))
            same_rt = pinned["ids"].get("runtime") is None or rec["ids"].get("runtime") == pinned["ids"]["runtime"]
            if (rec["workspace"], rec["runtime"], rec["ids"]["workspace"]) != \
                    (pinned["workspace"], pinned["runtime"], pinned["ids"]["workspace"]) or not same_rt:
                raise Refused(_("{project}'s folders aren't the ones pinned when the rebuild began; nothing more was "
                                "recorded (it stays fenced)", project=project))
            switch_state.write(project, rec, self.state)
            if registry.publish_switch() is None:
                raise Refused(_("{project}: its switch record says rebuilt, but the registry index wasn't published "
                                "after it: run brunna config apply (the project stays fenced meanwhile)",
                                project=project))
        return rec

    def render(self, project: str) -> None:
        """The project's session settings rendered from the index just published (fenced)."""
        r = subprocess.run([*hubconf.launch(hubconf.ROOT / "bin" / "render-project-settings.py"), "--only", project])
        if r.returncode != 0:
            raise Refused(_("{project}'s session settings couldn't be rendered (render-project-settings exited {code})",
                            project=project, code=r.returncode))

    def off(self, project: str) -> bool:
        """The record removed: the index published as if it were absent, then unlinked. False: there was none."""
        import registry
        import switch_state
        with registry.switch_lock():
            if registry.publish_switch(without={project}) is None:
                raise Refused(_("{project}: the registry index wasn't published, so its switch record stays and it "
                                "stays switched on", project=project))
            had = switch_state.remove(project, self.state)
        import runtime_ports
        for rt in runtime_ports.RUNTIMES:   # the pre-switch sets go with the switch (a later switch starts its own)
            runtime_ports.prefence_file(project, rt).unlink(missing_ok=True)
        return had


def unsorted_texts(project: str) -> str | None:
    """Why the rebuild can't be finished because a session text the renderer recorded for the project is neither marked
    `fenced` nor in the pre-switch set (git-broker.md "Confined"): a session under it would get the generic refusal and
    lose the reason. None when every one is sorted."""
    import runtime_ports
    for rt in runtime_ports.RUNTIMES:
        rec = runtime_ports.rendered_session_files(project, rt)
        if not rec:
            continue
        shas = {x for f in (rec.get("folders") or {}).values() if isinstance(f, dict) for x in f.values()}
        shas |= {x for h in (rec.get("history") or {}).values() if isinstance(h, list) for x in h}
        left = shas - set(rec.get("fenced") or []) - set(runtime_ports.rendered_prefence(project, rt))
        if left:
            return _("{project}: {n} of {runtime}'s session texts are neither marked fenced nor in the pre-switch set "
                     "(render-project-settings didn't sort them); the rebuild isn't finished, it stays fenced",
                     project=project, n=len(left), runtime=rt)
    return None


def scan(project: str) -> int:
    return subprocess.run([*hubconf.launch(hubconf.ROOT / "bin" / "git_fence.py"), "--report", "--project",
                           project]).returncode


# ---------- the commands ----------

def baseline(project: str, pinned: dict, state=None) -> None:
    """The git config fence's scan of the rebuilt repos, still under the hold (nothing of the project's running), kept
    as what the marks compare later scans with (git-broker.md slice 6, second review B3): the only scan that sets it.
    One that can't be taken is said; then every finding of a later scan marks the project, until scans find it gone."""
    import git_fence
    since = pinned.get("since")
    try:
        if not since:
            raise ValueError(_("the switch record has no start time"))
        res = git_fence.scan(only=project, temp=False)["projects"].get(project)
        if res is None:
            raise ValueError(_("the scan didn't reach it"))
        git_fence.write_baseline(project, since, res, state)
        if git_fence.partial(res):
            print(_("{project}: the git config fence's baseline scan didn't see everything; a later scan's findings "
                    "beyond it will mark the project", project=project), file=sys.stderr)
    except Exception as e:   # noqa: BLE001 (said; the marks fail closed without it)
        print(_("{project}: the git config fence's baseline couldn't be taken ({why}); every finding of the next scans "
                "will mark it", project=project, why=f"{type(e).__name__}: {e}"), file=sys.stderr)


def turns(project: str, state) -> None:
    """The recorded turns judged up to now (git_rebuild.turns_command, waiting for a running scan), so the project's
    bound only moves past what has been read (git-broker.md slice 6, second review S8). Raises Refused when it can't."""
    import git_rebuild
    if git_rebuild.turns_command(wait=TURNS_WAIT_S, state=state):
        raise Refused(_("the agents' recorded turns couldn't be judged up to now"))


TURNS_WAIT_S = 300   # how long the rebuild waits for a scan of the recorded turns already running


def command(plan, accepted, broker=None, hold_=None, scan_=None, switch=None, baseline_=None, turns_=None) -> int:
    """The rebuild of every repo of the plan (preconditions found nothing), in the slice's order, between the switch
    record's two writes; the recorded turns judged before each (turns_)."""
    import registry
    project, doc = plan.project, plan.doc
    broker = broker or gb.Broker()
    switch = switch or Switch(broker.state)
    turns_ = turns_ or turns
    at = stamp()
    done, failed, stopped, pinned = [], None, None, None
    try:
        turns_(project, broker.state)
        pinned = switch.begin(project)
    except (Refused, registry.SwitchRefused, OSError) as e:
        print(_("{project} wasn't rebuilt; nothing was changed: {why}", project=project, why=e), file=sys.stderr)
        return 1
    try:
        with (hold_ or hold)(project, doc):
            # the session settings rendered fenced first (the record says rebuilding: every root not yet the broker's
            # gets the whole deny), so a session opened from here on loads them; then nothing may still run under an
            # older text (switch steps 2 and 3)
            switch.render(project)
            # the repos and worktrees inside looked at again, with nothing of the project's running
            inner, capped = gr.own_projects(gr.Plan(project, doc, [gr.repo_facts(project, doc, r.root, r.workspace)
                                                                   for r in plan.repos], [], [], []), doc)
            if capped:
                raise Refused(_("{project}'s folders hold over {cap} entries: nothing was changed", project=project,
                                cap=gr.WALK_CAP))
            if (why := gr.runtime_refusals(project, doc, rendered=True, worktrees=inner)):
                raise Refused(_("{project}: {why}; nothing was changed", project=project, why="; ".join(why)))
            if (who := gr.users(doc)) is None:
                raise Refused(_("which programs run in {project}'s folders can't be found out (the process listing "
                                "failed): nothing was changed", project=project))
            if who:
                raise Refused(_("programs still run in {project}'s folders ({who}): nothing was changed",
                                project=project, who=", ".join(who)))
            heads, capped = gr.head_entries(gr.roots_of(doc))   # again, with nothing of the project's running
            new = [h for h in heads if str(h) not in {os.path.realpath(a) for a in accepted}]
            if new or capped:
                raise Refused(_("files named HEAD appeared in {project}'s folders since the check ({paths}): nothing "
                                "was changed", project=project, paths=", ".join(map(str, new)) or "…"))
            for rep in plan.repos:
                done.append(rebuild_repo(broker, project, rep.root, accepted, [str(p) for p in plan.detached], at,
                                         say=print))
            (baseline_ or baseline)(project, pinned, broker.state)
    except LeftStopped as e:   # every repo was rebuilt: said below, the scan run, and the command fails
        stopped = e
    except (Refused, gb.Answer, OSError, RuntimeError, RecursionError) as e:
        failed = e
    if failed is None and stopped is None:
        try:   # the rebuilt record last: after the units (hold) and the session settings are rendered fenced
            switch.render(project)
            if (why := unsorted_texts(project)):
                raise Refused(why)
            turns_(project, broker.state)
            switch.finish(project, pinned, at)
        except (Refused, registry.SwitchRefused, OSError) as e:
            failed = e
    if failed is not None:
        print(_("{project}: the rebuild stopped: {why}", project=project, why=failed), file=sys.stderr)
        print(_("{project} stays fenced, not rebuilt (its switch record says rebuilding): run the rebuild again, or "
                "brunna git-broker off {project}", project=project), file=sys.stderr)
        if done:
            print(_("{project}: rebuilt before it stopped: {repos} (undo with brunna git-broker restore {project} --at "
                    "{at}, after brunna git-broker off {project})", project=project,
                    repos=", ".join(d["git"] for d in done), at=at), file=sys.stderr)
        return 1
    for d in done:
        print(_("{git}: rebuilt; the old one is kept in {before}", git=d["git"], before=d["before"]))
    if stopped is None:
        print(_("{project}: rebuilt at {at} (undo: brunna git-broker off {project}, then brunna git-broker restore "
                "{project} --at {at})", project=project, at=at))
    (scan_ or scan)(project)
    if stopped is not None:
        print(_("{project}: {why}", project=project, why=stopped), file=sys.stderr)
        print(_("{project} stays fenced, not rebuilt (its switch record says rebuilding): run the rebuild again, or "
                "brunna git-broker off {project}", project=project), file=sys.stderr)
        return 1
    return 0


def restore(project: str, at: str, projects=None, state=None, scan_=None) -> list[str]:
    """The kept git dirs of the rebuild at <at> put back by the same swap; their records dropped; then the scan."""
    import policy
    projects = projects if projects is not None else hubconf.projects()
    state = pathlib.Path(state or hubconf.STATE)
    doc = projects.get(project)
    if not doc:
        raise Refused(_("{project} isn't a registered project", project=project))
    doc = {**doc, "name": project}
    import switch_state
    if switch_state.read(project, state) is not None:
        raise Refused(_("{project}'s switch record stands: run brunna git-broker off {project} first, then restore",
                        project=project))
    if policy.git_platform(doc):
        raise Refused(_("{project}'s switch is on (enforce.git: platform): switch it off in its registry entry first "
                        "(the owner's own edit), then restore", project=project))
    if (who := gr.users(doc)) is None:
        raise Refused(_("which programs run in {project}'s folders can't be found out (the process listing failed): "
                        "nothing was restored", project=project))
    if who:
        raise Refused(_("programs run in {project}'s folders ({who}): close its sessions and stop what runs there "
                        "first", project=project, who=", ".join(who)))
    f = rebuilds_file(state, project)
    try:
        log = json.loads(f.read_text())
    except (OSError, ValueError):
        log = {"rebuilds": []}
    entry = next((r for r in log.get("rebuilds") or [] if r.get("at") == at and not r.get("restored")), None)
    if entry is None:
        raise Refused(_("{project} has no rebuild at {at} to restore", project=project, at=at))
    pdir = gb.repos_file(state, project).parent
    put = []
    for r in entry["repos"]:
        git, kept = pathlib.Path(r["git"]), pathlib.Path(r["before"])
        if kept.parent != pdir or not re.fullmatch(r"before-[0-9-]+-(workspace|runtime)", kept.name):
            raise Refused(_("{path} isn't a kept git dir of the platform's", path=kept))
        pfd = os.open(pdir, gr.DIRF)
        cfd = os.open(git.parent, gr.DIRF)
        try:
            st = os.stat(kept.name, dir_fd=pfd, follow_symlinks=False)
            cur = os.stat(".git", dir_fd=cfd, follow_symlinks=False)
            if not (stat.S_ISDIR(st.st_mode) and stat.S_ISDIR(cur.st_mode)):
                raise Refused(_("{path} or {kept} isn't a folder; nothing was swapped", path=git, kept=kept))
            rebuilt = "rebuilt-" + kept.name.removeprefix("before-")
            if gr.exists_at(pfd, rebuilt):
                raise Refused(_("{path} is already there; nothing was swapped", path=pdir / rebuilt))
            swap(pfd, kept.name, cfd, ".git")
            os.rename(kept.name, rebuilt, src_dir_fd=pfd, dst_dir_fd=pfd)
        finally:
            os.close(pfd)
            os.close(cfd)
        put.append(str(git))
    drop_records(state, project, set(put))
    entry["restored"] = stamp()
    hubconf.write_atomic(f, json.dumps(log, indent=1) + "\n")
    (scan_ or scan)(project)
    return put


def restore_command(project: str, at: str) -> int:
    try:
        put = restore(project, at)
    except (Refused, OSError) as e:
        print(_("{project} wasn't restored: {why}", project=project, why=e), file=sys.stderr)
        return 1
    for g in put:
        print(_("{git}: put back as it was before the rebuild", git=g))
    return 0


def off_command(project: str, switch=None, ask=None, render=None) -> int:
    """`brunna git-broker off <project>`: the owner's way to switch a project off (an interactive yes)."""
    import registry
    switch = switch or Switch()
    ask = ask or input
    if ask is input and not sys.stdin.isatty():
        print(_("git-broker off asks the owner at a terminal; nothing was changed"), file=sys.stderr)
        return 1
    try:
        answer = ask(_("Switch {project} off? Its services, jobs and sessions follow its registry entry from now on, and "
                       "its git dir isn't trusted again: switching on is the full rebuild. [y/N] ", project=project))
    except EOFError:
        answer = ""
    if answer.strip().lower() not in ("y", "yes"):
        print(_("nothing was changed"))
        return 1
    try:
        had = switch.off(project)
    except (Refused, registry.SwitchRefused, OSError) as e:
        print(_("{project} wasn't switched off: {why}", project=project, why=e), file=sys.stderr)
        return 1
    print(_("{project}: switched off; the registry index follows its entry", project=project) if had else
          _("{project} had no switch record; the index was published and its renders run again", project=project))
    code = (render or render_off)(project)
    return code


def render_off(project: str) -> int:
    """After off (the lock released): render-services, then render-project-settings with each runtime's session files."""
    code = 0
    for script, args in (("render-services.py", []), ("render-project-settings.py", ["--only", project])):
        r = subprocess.run([*hubconf.launch(hubconf.ROOT / "bin" / script), *args])
        if r.returncode != 0:
            print(_("{script} exited {code}: run brunna config apply", script=script, code=r.returncode),
                  file=sys.stderr)
            code = 1
    return code
