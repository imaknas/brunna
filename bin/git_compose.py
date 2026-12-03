"""The git broker's composed operations (docs/design/git-broker.md, "Step 2 build list", slice b): every git call of a
switched-on project that writes a worktree, or writes the git dir by name, is run here as plumbing split between two
processes, neither of which writes both (r2 B1):
  P1  the git-dir writer (seatbelt.git_writer_profile): the request's git dir minus the names git runs or reads
      elsewhere, the project's own read rules, no network, the exec guard; the worktree read-only to it
  P2  the materialiser (seatbelt.materialiser_profile): the project's own fenced service profile plus the exec guard;
      it writes the worktree (and its working copy of the index), never a git dir: a swapped link reaches none
and the broker itself, as the owner, writes only through the git dir's no-follow descriptor (index.lock, the git state
no plumbing writes) and the project's platform folder (P2's working copy), with content it generates or copies.

The protocol, for every operation that writes the worktree (Compose.transition; r2 B1, r3 S-c/S-e, r1 K1):
  1. the broker takes index.lock exclusively through the git dir's descriptor (the one the record checks) and holds it
     to the end; it copies the current index into it;
  2. P1 computes the next index into it (GIT_INDEX_FILE=index.lock: read-tree -m, read-tree --reset, or
     update-index --index-info; the conflict stages after);
  3. the broker writes P2's working copy of the index (the current one), and the rollback copy (the next one before
     its conflict stages), as fresh files into <workspace>/.git/<platform folder>/git-broker/<op id>/, the folders
     walked from the workspace without following links; no other project's sandbox writes there (the workspace is
     this project's alone, r1 S6), and the fence pins the platform folder;
  4. P2 materialises from that copy: read-tree -m -u, read-tree -u --reset, or (single paths) rm / update-index /
     checkout-index;
  5. P2 checks its own work, on the paths this operation changes (old → new, plus the conflict paths) and against the
     dirty set taken before: each is as the new index says in the worktree, each removed path is gone, and its copy's
     entries are P1's;
  6. only then does the broker check the next index (B2, no gitlink) and rename the lock over index; P1 moves the refs
     (update-ref --stdin, symbolic-ref) and refreshes the stat information; the working folder is removed.
  On any failure P2 puts back what it wrote (read-tree --reset -u <new> <old> on the rollback copy, or the single
  paths from the current index), the lock is dropped and no ref moves. One worktree-writing operation at a time per
  worktree (Broker.worktree_lock).
Before step 1, nothing moves and the caller is told why (exit 2) when the operation would write or remove a tracked
path no sandbox of the project may write (the runtimes' control files, policy protect/protect_roots, r1 S11), would
leave a folder named HEAD empty or rename one (step 1's swap rule; the owner's decision 6), or would write a tree
holding a path that folds to HEAD or a gitlink (B2).
The git state no plumbing writes (MERGE_HEAD, MERGE_MSG, MERGE_MODE, SQUASH_MSG, ORIG_HEAD, CHERRY_PICK_HEAD,
REVERT_HEAD, AUTO_MERGE's absence, rebase-merge/'s files, REBASE_HEAD, a linked worktree's admin files) is written and
removed by the broker through the git dir's descriptor, in git's own format, so the owner's git can continue or abort
it. After a stop the broker reads rebase-merge/git-rebase-todo and done: an exec line aborts the operation (N2).
Bundles (a path source, read under the project's own profile) go out on stdout into the private temp folder, and the
P1 that fetches one gets that one file readable for that call (r1 S3).

  run(broker, conn, ctx, call) → exit code      one composed or by-name call; the caller's stdout and stderr are
                                                frames on conn
"""
from __future__ import annotations

import contextlib
import dataclasses
import os
import pathlib
import re
import secrets
import stat
import subprocess
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import git_allow  # noqa: E402
import git_broker as gb  # noqa: E402
import git_network  # noqa: E402
import i18n  # noqa: E402
import names  # noqa: E402

_ = i18n.domain(__file__)

PATHSPEC_ENV = ("GIT_LITERAL_PATHSPECS", "GIT_GLOB_PATHSPECS", "GIT_NOGLOB_PATHSPECS", "GIT_ICASE_PATHSPECS")
STATE_FILES = ("MERGE_HEAD", "MERGE_MSG", "MERGE_MODE", "SQUASH_MSG", "AUTO_MERGE", "CHERRY_PICK_HEAD", "REVERT_HEAD",
               "MERGE_RR", "REBASE_HEAD")
REBASE_DIR = "rebase-merge"
STDIN_CAP = 64 << 20
LOCKF = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
ROLLBACK_GRACE_S = 60      # after a timeout while P2 wrote, this long to put back what it wrote


class Fail(Exception):
    """The operation stopped after it started: the caller is told why; what moved is said in the text."""

    def __init__(self, text: str, code: int = 1):
        super().__init__(text)
        self.code = code


@dataclasses.dataclass
class Result:
    code: int
    out: bytes
    err: bytes

    @property
    def text(self) -> str:
        return self.out.decode("utf-8", errors="replace")

    def lines(self) -> list[str]:
        return [os.fsdecode(x) for x in self.out.split(b"\0") if x]


@dataclasses.dataclass
class Locked:
    fd: int                      # the git dir, no-follow
    current: bytes | None        # the index before
    installed: bool = False


def run(broker, conn, ctx: dict, call, stdin: bytes | None = None) -> int:
    c = Ops(broker, conn, ctx, call, stdin)
    with c.held:
        return _run(c, broker, ctx, call)


def _run(c, broker, ctx: dict, call) -> int:
    try:
        return c.dispatch()
    except Fail as f:
        c.say(str(f))
        return f.code
    except (gb.Answer, OSError):
        raise
    except Exception as e:   # a bug here: said, never a dropped connection (the locks were let go on the way out)
        c.say(_("git {sub}: the platform's broker failed ({why}); see the broker's log", sub=call.sub,
                why=type(e).__name__))
        tb = e.__traceback__
        while tb.tb_next:
            tb = tb.tb_next
        broker.log({"project": ctx.get("project"), "sub": call.sub, "path": "composed", "error": type(e).__name__,
                    "line": tb.tb_lineno})   # never the exception's text: it may hold an argument's value
        return 1


def folds_head(name: str) -> bool:
    return gb.folds_to_head(os.fsencode(name))


def head_folders(paths) -> set[str]:
    """The folders (as paths) whose own name folds to HEAD, holding any of these paths."""
    out = set()
    for p in paths:
        parts = p.split("/")
        for i in range(1, len(parts)):
            if folds_head(parts[i - 1]):
                out.add("/".join(parts[:i]))
    return out


def control_paths(paths, pol: dict, top: pathlib.Path, ws: pathlib.Path) -> list[str]:
    """Of these paths (relative to the worktree at top), those no sandbox of the project may write (r1 S11): a name of
    policy protect at any depth (seatbelt.protect_denies: a tree's whole subtree, a file's entry itself), or under a
    runtime's own folder in the workspace (protect_roots) outside the entries it names writable, one level down in
    each of those entries' checkouts as well (seatbelt.root_denies). Compared as the volume folds names."""
    protect = {c["name"].casefold() for c in pol.get("protect") or []}
    roots = [(r["name"].casefold(), {w.casefold() for w in r.get("writable") or []})
             for r in pol.get("protect_roots") or []]
    out = []
    for p in paths:
        parts = [x.casefold() for x in p.split("/")]
        if any(x in protect for x in parts):
            out.append(p)
            continue
        try:
            rel = [x.casefold() for x in (top / p).relative_to(ws).parts]
        except ValueError:
            rel = parts
        for name, writable in roots:
            if len(rel) > 1 and rel[0] == name and rel[1] not in writable:
                out.append(p)
                break
            if len(rel) > 4 and rel[0] == name and rel[1] in writable and rel[3] == name and rel[4] not in writable:
                out.append(p)
                break
    return out


class Compose:
    def __init__(self, broker, conn, ctx: dict, call, stdin: bytes | None = None):
        self.b, self.conn, self.ctx, self.call = broker, conn, ctx, call
        self.stdin = stdin
        self.deadline = time.monotonic() + gb.setting("timeout_s", 600)
        self.git_dir = pathlib.Path(os.path.realpath(ctx["git_dir"])) if ctx.get("git_dir") else None
        self.common = pathlib.Path(ctx["common"]) if ctx.get("common") else None
        self.top = pathlib.Path(os.path.realpath(ctx["top"])) if ctx.get("top") else None
        self.ws = pathlib.Path(os.path.realpath(gb.registry_ws(ctx["doc"])))
        self.env_user = {k: v for k, v in call.env.items() if k not in PATHSPEC_ENV}
        # the index this call works on: the repo's, or (a commit's own pre-commit hook, git-broker.md step 3 slice 3)
        # the commit's in-flight index, which git holds the lock of; every read and write here is pinned to it
        self.idx = ctx.get("index_name") or "index"
        self.window = bool(ctx.get("index_name"))   # a call of a commit's pre-commit window
        self.lock_name = self.idx + ".lock"
        self.profiles: dict = {}
        self.sub = call.sub
        self.held = contextlib.ExitStack()   # what this call holds until it ends (made_repo's count)

    # ---------- talking ----------

    def say(self, text: str) -> None:
        gb.send(self.conn, b"E", (text.rstrip("\n") + "\n").encode())

    def echo(self, data: bytes) -> None:
        if data:
            gb.send(self.conn, b"O", data)

    def opt(self, *spellings) -> str | None:
        """The last value (or "" for a flag) given for any of these spellings, else None."""
        got = None
        for o, v in self.call.opts:
            if o in spellings:
                got = "" if v is None else v
        return got

    def has(self, *spellings) -> bool:
        return self.opt(*spellings) is not None

    # ---------- running git ----------

    def profile(self, kind: str, readable: tuple = ()) -> str:
        import registry
        import seatbelt
        key = (kind, readable)
        if key not in self.profiles:
            pol = self.ctx["pol"]
            if kind == "p1":
                self.profiles[key] = seatbelt.git_writer_profile(pol, [self.common], [*self.ctx["readable"],
                                                                                      *readable], self.b.git_paths)
            else:
                d = registry.dirs(self.ctx["doc"])
                dirs = [pathlib.Path(p) for p in (d.get("workspace"), d.get("runtime")) if p]
                self.profiles[key] = seatbelt.materialiser_profile(pol, dirs, self.b.git_paths, [self.work_root()]) \
                    if kind == "p2" else seatbelt.service_profile(pol, dirs)   # "own": the project's own profile, no exec guard
        return self.profiles[key]

    def timed_out(self) -> gb.Answer:
        return gb.Answer(_("git: stopped after {s} seconds (the platform's limit for one call)",
                           s=int(gb.setting("timeout_s", 600))), gb.TIMED_OUT)

    def git(self, kind: str, args: list, *, index=None, stdin: bytes | None = None, env: dict | None = None,
            cwd=None, readable: tuple = (), user: bool = False, git_dir=None, top=None, pin: bool = True,
            stdout_to=None, profile: str | None = None) -> Result:
        """git under P1 ("p1") or P2 ("p2"), its environment from scratch (Broker.env), pinned to this repo; user: the
        caller's pathspec variables apply (its own pathspecs), else paths are literal (the broker's own lists)."""
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise self.timed_out()
        extra = {"GIT_DIR": str(git_dir or self.git_dir), "GIT_WORK_TREE": str(top or self.top)} if pin else {}
        extra.update(env or {})
        if index is not None:
            extra["GIT_INDEX_FILE"] = str(index)
        elif pin and kind == "p1" and self.idx != "index" and self.git_dir is not None and git_dir is None:
            extra["GIT_INDEX_FILE"] = str(self.git_dir / self.idx)
        if not user:
            extra["GIT_LITERAL_PATHSPECS"] = "1"
        e = self.b.env(self.call.env if user else self.env_user, extra)
        argv = [gb.SANDBOX_EXEC, "-p", profile or self.profile(kind, tuple(str(r) for r in readable)),
                *([self.b.git, *self.b.hardened(ctx=self.ctx if kind == "p1" else None)] if kind != "own" else []), *args]
        proc = subprocess.Popen(argv, cwd=str(cwd or top or self.top), env=e,
                                stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                                stdout=stdout_to or subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
        try:
            out, err = proc.communicate(stdin, timeout=left)
        except subprocess.TimeoutExpired:
            gb._stop(proc)
            proc.communicate()
            raise self.timed_out() from None
        code = proc.returncode
        return Result(128 - code if code < 0 else code, out or b"", err or b"")

    def p1(self, *args, **kw) -> Result:
        return self.git("p1", list(args), **kw)

    def p2(self, *args, **kw) -> Result:
        return self.git("p2", list(args), **kw)

    def ok(self, r: Result, what: str = "") -> Result:
        if r.code != 0:
            err = r.err.decode("utf-8", errors="replace").strip()
            raise Fail(err or _("git {what} failed (exit {code})", what=what, code=r.code), r.code if r.code < 128
                       else 128)
        return r

    # ---------- reading the repo (under P1: it reads as the project) ----------

    def rev(self, name: str, kind: str = "commit") -> str | None:
        r = self.p1("rev-parse", "-q", "--verify", "--end-of-options", f"{name}^{{{kind}}}")
        return r.text.strip() if r.code == 0 and r.text.strip() else None

    def must(self, name: str, kind: str = "commit") -> str:
        got = self.rev(name, kind)
        if got is None:
            raise gb.Answer(_("fatal: {name} isn't a {kind} here; nothing was run", name=name, kind=kind), 128)
        return got

    def head(self) -> tuple[str | None, str | None]:
        """(the branch HEAD names, or None when detached; HEAD's commit, or None when unborn)."""
        r = self.p1("symbolic-ref", "-q", "HEAD")
        ref = r.text.strip() if r.code == 0 else None
        return ref, self.rev("HEAD")

    def empty_tree(self) -> str:
        return self.ok(self.p1("mktree", stdin=b""), "mktree").text.strip()

    def tree(self, commit: str | None) -> str:
        return self.must(commit, "tree") if commit else self.empty_tree()

    def ls_tree(self, tree: str) -> dict[str, tuple[str, str]]:
        r = self.ok(self.p1("ls-tree", "-r", "-z", "--full-tree", tree), "ls-tree")
        out = {}
        for rec in r.out.split(b"\0"):
            if rec:
                meta, path = rec.split(b"\t", 1)
                mode, _t, oid = meta.decode().split(" ")
                out[os.fsdecode(path)] = (mode, oid)
        return out

    def ls_index(self, index) -> dict[tuple[str, int], tuple[str, str]]:
        if index is not None and not os.path.exists(index):
            return {}
        r = self.ok(self.p1("ls-files", "-s", "-z", "--full-name", index=index, cwd=self.top), "ls-files")
        out = {}
        for rec in r.out.split(b"\0"):
            if rec:
                meta, path = rec.split(b"\t", 1)
                mode, oid, st = meta.decode().split(" ")
                out[(os.fsdecode(path), int(st))] = (mode, oid)
        return out

    def changed(self, a: str, b: str) -> list[str]:
        r = self.ok(self.p1("diff-tree", "-r", "-z", "--name-only", "--no-renames", a, b), "diff-tree")
        return r.lines()

    def match(self, pathspec: list[str], tree: str | None = None) -> set[str]:
        """The tracked paths (index, and the tree when given) the caller's pathspec names, as git reads it."""
        args = ["ls-files", "-z", "--full-name"] + ([f"--with-tree={tree}"] if tree else []) + ["--", *pathspec]
        return set(self.ok(self.p1(*args, user=True, cwd=self.ctx["cwd"]), "ls-files").lines())

    def short(self, oid: str) -> str:
        r = self.p1("log", "-1", "--format=%h %s", oid)
        return r.text.strip() if r.code == 0 else oid[:7]

    # ---------- the checks before anything moves ----------

    def precheck(self, before, after: dict, changed) -> None:
        """Control files (r1 S11), a folder named HEAD emptied or renamed (step 1's swap rule), B2 and gitlinks on the
        tree to be written."""
        changed = set(changed)
        bad = control_paths(sorted(changed), self.ctx["pol"], self.top, self.ws)
        if bad:
            raise gb.Answer(_("git {sub} would write {path}, which no sandbox of {project} may write (the runtimes' "
                              "control files); do this one outside the sandbox; nothing was run", sub=self.sub,
                              path=bad[0], project=self.ctx["project"]))
        gone = sorted(head_folders(before) - head_folders(after))
        if gone:
            raise gb.Answer(head_folder_text(gone[0]))
        self.check_entries(after if isinstance(after, dict) else {p: ("100644", "") for p in after})

    def check_entries(self, entries: dict) -> None:
        for p, (mode, _oid) in entries.items():
            if folds_head(p.rsplit("/", 1)[-1]):
                raise gb.Answer(_("a tracked path named HEAD can't be written through the platform ({path}): a file of "
                                  "that name is a git-dir shape; nothing was run", path=p))
            if mode == "160000":
                raise gb.Answer(_("a submodule entry can't be written through the platform ({path}): submodules "
                                  "aren't served (the owner's decision); nothing was run", path=p))

    def check_tree(self, tree: str) -> dict:
        entries = self.ls_tree(tree)
        self.check_entries(entries)
        return entries

    # ---------- the index lock and P2's working folder ----------

    @contextlib.contextmanager
    def locked(self):
        """index.lock, created exclusively through the git dir's descriptor (r3 S-e), holding the current index; removed
        unless it became the index."""
        fd = self.b.git_dir_fd(self.ctx)
        try:
            try:
                with self.b.lock:   # a window call takes the lock only while its window is open (checked together)
                    if self.window and not self.b.window_admits(self.git_dir, self.idx):
                        raise gb.Answer(_("the commit's pre-commit hook has ended: its in-flight index takes no more "
                                          "writes; nothing was run"))
                    lk = os.open(self.lock_name, LOCKF, 0o644, dir_fd=fd)
            except FileExistsError:
                raise gb.Answer(_("fatal: Unable to create '{path}': File exists (another git process seems to be "
                                  "running in this repository); nothing was run",
                                  path=self.git_dir / self.lock_name), 128) from None
            state = Locked(fd, None)
            try:
                state.current = gb.read_at(fd, self.idx, gb.INDEX_CAP)
                gb.write_fd(lk, state.current if state.current is not None else self.empty_index())
            finally:
                os.close(lk)
            try:
                yield state
            finally:
                if not state.installed:
                    gb.unlink_at(fd, self.lock_name)
                gb.unlink_at(fd, self.lock_name + ".lock")
        finally:
            os.close(fd)

    def empty_index(self) -> bytes:
        """An index with no entries (a repo that has none yet), as git writes one."""
        import hashlib
        import struct
        head = b"DIRC" + struct.pack(">II", 2, 0)
        h = hashlib.sha256 if self.b.hash_len(self.ctx) == 32 else hashlib.sha1
        return head + h(head).digest()

    def read_lock(self, lk: Locked) -> bytes:
        data = gb.read_at(lk.fd, self.lock_name, gb.INDEX_CAP)
        if data is None:
            raise Fail(_("the next index went missing; nothing moved"))
        return data

    def install(self, lk: Locked) -> None:
        """The next index checked (B2, no gitlink) and renamed over index (step 6)."""
        heads, links = self.b.bad_entries(self.read_lock(lk), self.ctx)
        if heads or links:
            raise Fail(_("the next index holds {path}, which the platform doesn't write; nothing moved",
                         path=(heads or links)[0]), gb.NOT_RUN)
        os.replace(self.lock_name, self.idx, src_dir_fd=lk.fd, dst_dir_fd=lk.fd)
        lk.installed = True

    def work_root(self) -> pathlib.Path:
        """Where P2's working folders are made (workdir): the one place below a .git its profile writes."""
        return self.ws / ".git" / names.current("repo_dir") / "git-broker"

    @contextlib.contextmanager
    def workdir(self):
        """P2's working folder, <workspace>/.git/<platform folder>/git-broker/<op id>/, walked from the workspace without
        following links (r1 K1); removed afterwards through its descriptor."""
        repo_dir = names.current("repo_dir")
        try:
            base = gb.open_below(self.ws, [".git", repo_dir])
        except OSError:
            raise gb.Answer(_("{project}'s workspace repo has no platform folder for the broker's working copy (the "
                              "repo isn't rebuilt); nothing was run", project=self.ctx["project"])) from None
        opid = secrets.token_hex(8)
        try:
            try:
                os.mkdir("git-broker", 0o755, dir_fd=base)
            except FileExistsError:
                pass
            bfd = os.open("git-broker", gb.DIRF, dir_fd=base)
            try:
                os.mkdir(opid, 0o700, dir_fd=bfd)
                wfd = os.open(opid, gb.DIRF, dir_fd=bfd)
            finally:
                os.close(bfd)
        except OSError as e:
            os.close(base)
            raise Fail(_("the broker's working folder couldn't be made ({why}); nothing moved", why=e.strerror or e),
                       gb.NOT_RUN) from None
        w = Work(wfd, self.ws / ".git" / repo_dir / "git-broker" / opid)
        try:
            yield w
        finally:
            _clear(wfd)
            os.close(wfd)
            try:
                bfd = os.open("git-broker", gb.DIRF, dir_fd=base)
                try:
                    os.rmdir(opid, dir_fd=bfd)
                finally:
                    os.close(bfd)
            except OSError:
                pass
            os.close(base)

    # ---------- the protocol ----------

    def transition(self, old: str, work: str, *, mode: str = "twoway", stages: list[tuple] = (),
                   force: dict | None = None, before: dict | None = None, after: dict | None = None) -> None:
        """The worktree and the index from the tree `old` to the tree `work` (the module's protocol, steps 1–6).
        mode twoway: read-tree -m (-u) old work, local changes carried as git checkout carries them; reset: read-tree
        --reset (-u) work, local changes dropped; paths: only the paths in force ({path: (mode, oid) or None}), set to
        that entry or removed. stages: (path, stage, mode, oid) for the paths whose next index entries aren't the
        worktree's: a conflict's stages (the worktree gets work's entry, the markers), or a stash's unstaged change
        (stage 0 with HEAD's entry; mode None: not in the next index at all)."""
        after = after if after is not None else self.check_tree(work)
        if mode == "paths":
            changed = set(force)
        else:
            changed = set(self.changed(old, work))
        conflicts = {s[0] for s in stages}
        if before is None:
            before = self.ls_tree(old)
        self.precheck(before, after, changed | conflicts)
        with self.b.worktree_lock(self.git_dir), self.locked() as lk, self.workdir() as wd:
            nxt = self.git_dir / self.lock_name
            # 2: P1 computes the next index into the lock
            if mode == "twoway":
                r = self.p1("read-tree", "-m", old, work, index=nxt)
            elif mode == "reset":
                r = self.p1("read-tree", "--reset", work, index=nxt)
            else:
                r = self.p1("update-index", "-z", "--index-info", index=nxt, stdin=index_info(force))
            self.ok(r, "read-tree")
            back = self.read_lock(lk)
            if stages:
                self.ok(self.p1("update-index", "-z", "--index-info", index=nxt, stdin=stage_info(stages)),
                        "update-index")
            # 3: P2's working copy, written by the broker
            cur = wd.put("index", lk.current) if lk.current is not None else wd.path("index")
            wd.put("back", back)
            # 4: P2 materialises
            try:
                if mode == "twoway":
                    r = self.p2("read-tree", "-m", "-u", old, work, index=cur)
                elif mode == "reset":
                    r = self.p2("read-tree", "-u", "--reset", work, index=cur)
                else:
                    r = self.force_paths(cur, force)
                # 5: P2 checks its own work
                why = (r.err.decode("utf-8", errors="replace").strip() or _("exit {code}", code=r.code)) if r.code \
                    else None
                if why is None:
                    gone = {p for p, v in (force or {}).items() if v is None} if mode == "paths" else \
                        {p for p in changed | (set(before) if mode == "reset" else set()) if p not in after}
                    why = self.check(cur, nxt, changed, conflicts, after, None if mode == "reset" else set(), gone)
            except gb.Answer:   # the call's time ran out while P2 wrote: what it wrote is put back, within a grace
                self.deadline = time.monotonic() + ROLLBACK_GRACE_S
                self.rollback(wd, old, work, mode, lk.current, force)
                raise
            if why:
                self.rollback(wd, old, work, mode, lk.current, force)
                raise Fail(_("git {sub}: the worktree couldn't be written as the operation says ({why}); what was "
                             "written was put back, and the index and the refs didn't move", sub=self.sub, why=why))
            # 6: the next index into place
            self.install(lk)
        self.p1("update-index", "-q", "--refresh")

    def force_paths(self, index, force: dict) -> Result:
        """P2: these paths set to these entries (written from the object store) or removed, in the worktree and in
        P2's own copy of the index."""
        gone = sorted(p for p, v in force.items() if v is None)
        keep = {p: v for p, v in force.items() if v is not None}
        if gone:
            r = self.p2("rm", "-q", "-f", "-r", "--ignore-unmatch", "--", *gone, index=index)
            if r.code:
                return r
        if keep:
            r = self.p2("update-index", "-z", "--index-info", index=index, stdin=index_info(keep))
            if r.code:
                return r
            r = self.p2("checkout-index", "-f", "-q", "-u", "-z", "--stdin", index=index,
                        stdin=b"".join(os.fsencode(p) + b"\0" for p in sorted(keep)))
            if r.code:
                return r
        return Result(0, b"", b"")

    def check(self, cur, nxt, changed: set, conflicts: set, after: dict, dirty: set, gone: set) -> str | None:
        """Step 5 (r2 S8, r3 S-c): every path this operation changes is in the worktree as P2's index says, every
        removed path is gone, and P2's index holds P1's entries (the conflict paths: the worktree's entry)."""
        self.p2("update-index", "-q", "--refresh", index=cur)
        modified = set(self.p2("diff-files", "--name-only", "-z", index=cur).lines())
        bad = sorted(modified if dirty is None else modified & (changed | conflicts | dirty))   # None: all (reset)
        if bad:
            return _("{path} isn't as the operation wrote it", path=bad[0])
        if gone:
            left = self.p2("ls-files", "-z", "-o", "--", *sorted(gone), index=cur).lines()
            if left:
                return _("{path} wasn't removed", path=left[0])
        w, j = self.ls_index(cur), self.ls_index(nxt)
        want = {k: v for k, v in j.items() if k[0] not in conflicts}
        want.update({(p, 0): after[p] for p in conflicts if p in after})
        if w != want:
            diff = sorted({k[0] for k in set(w) ^ set(want)} | {k[0] for k in w if k in want and w[k] != want[k]})
            return _("the worktree's index differs from the platform's at {path}", path=diff[0] if diff else "?")
        return None

    def rollback(self, wd, old: str, work: str, mode: str, current: bytes | None, force: dict | None) -> None:
        """P2 puts back what it wrote: read-tree --reset -u <work> <old> on the next index before its stages (the
        paths this operation changed go back to old, whatever P2 managed to write), or the single paths from the
        current index."""
        try:
            if mode in ("twoway", "reset"):
                self.p2("read-tree", "--reset", "-u", work, old, index=wd.path("back"))
            elif force:
                wd.put("orig", current or b"", replace=True)
                cur = self.ls_index(wd.path("orig")) if current else {}
                orig = {p: cur.get((p, 0)) for p in force}
                self.force_paths(wd.path("orig"), orig)
        except (gb.Answer, Fail, OSError):
            pass

    # ---------- refs, HEAD and the git state (P1, and the broker through the descriptor) ----------

    def update_refs(self, lines: list[str], msg: str) -> None:
        if lines:
            self.ok(self.p1("update-ref", "-m", msg, "--stdin", stdin="".join(lines).encode()), "update-ref")

    def set_head(self, ref: str | None, oid: str | None, msg: str) -> None:
        if ref:
            self.ok(self.p1("symbolic-ref", "-m", msg, "HEAD", ref), "symbolic-ref")
        elif oid:
            self.ok(self.p1("update-ref", "--no-deref", "-m", msg, "HEAD", oid), "update-ref")

    @contextlib.contextmanager
    def gitdir_fd(self):
        fd = self.b.git_dir_fd(self.ctx)
        try:
            yield fd
        finally:
            os.close(fd)

    def write_state(self, files: dict[str, bytes | None], folder: str | None = None) -> None:
        """Git's state files written (or removed: None) by the broker through the git dir's descriptor: each written
        as a fresh file beside its name, then renamed over it (r1 S2)."""
        with self.gitdir_fd() as fd:
            dfd = fd
            if folder:
                try:
                    os.mkdir(folder, 0o755, dir_fd=fd)
                except FileExistsError:
                    pass
                dfd = os.open(folder, gb.DIRF, dir_fd=fd)
            try:
                for name, data in files.items():
                    if data is None:
                        gb.unlink_at(dfd, name)
                        continue
                    tmp = f".{name}.broker-{secrets.token_hex(4)}"
                    f = os.open(tmp, LOCKF, 0o644, dir_fd=dfd)
                    try:
                        gb.write_fd(f, data)
                    finally:
                        os.close(f)
                    os.replace(tmp, name, src_dir_fd=dfd, dst_dir_fd=dfd)
            finally:
                if dfd != fd:
                    os.close(dfd)

    def read_state(self, name: str, folder: str | None = None) -> bytes | None:
        with self.gitdir_fd() as fd:
            if not folder:
                return gb.read_at(fd, name, gb.CONFIG_CAP)
            try:
                dfd = os.open(folder, gb.DIRF, dir_fd=fd)
            except FileNotFoundError:
                return None
            try:
                return gb.read_at(dfd, name, gb.CONFIG_CAP)
            finally:
                os.close(dfd)

    def drop_folder(self, folder: str) -> None:
        with self.gitdir_fd() as fd:
            try:
                dfd = os.open(folder, gb.DIRF, dir_fd=fd)
            except FileNotFoundError:
                return
            try:
                _clear(dfd)
            finally:
                os.close(dfd)
            try:
                os.rmdir(folder, dir_fd=fd)
            except OSError:
                pass

    def clear_state(self) -> None:
        """What git's reset and checkout remove: the merge and pick state (remove_branch_state)."""
        self.write_state({n: None for n in STATE_FILES})

    def config(self, edits: list[list[str]]) -> None:
        """Config edits through the config op's own rules (git_broker.config_value_ok) and machinery: config.lock, the
        edit on a copy, a rename. Checked before anything is taken."""
        fd = self.b.common_fd(self.ctx)
        try:
            lock = self.b.config_lock(fd)
            remotes = {gb.remote_of(k) for k, _v in self.b._pairs_of(fd)} - {None}
            for args in edits:
                if args[0].startswith("--"):
                    continue
                if (why := self.b.config_value_ok(self.ctx, args[0], args[1], remotes)):
                    os.close(lock)
                    gb.unlink_at(fd, "config.lock")
                    raise gb.Answer(git_allow.message(git_allow.Call(git_allow.REFUSED, reason=why)))
            code, err = self.b.edit_config(fd, edits, lock)
            if code:
                raise Fail(err or _("the config couldn't be changed"), code)
        finally:
            os.close(fd)

    def config_ok(self, edits: list[list[str]]) -> None:
        """The same checks as config(), nothing written (before an operation moves anything)."""
        fd = self.b.common_fd(self.ctx)
        try:
            remotes = {gb.remote_of(k) for k, _v in self.b._pairs_of(fd)} - {None}
        finally:
            os.close(fd)
        for args in edits:
            if not args[0].startswith("--") and (why := self.b.config_value_ok(self.ctx, args[0], args[1], remotes)):
                raise gb.Answer(git_allow.message(git_allow.Call(git_allow.REFUSED, reason=why)))

    # ---------- dispatch ----------

    def dispatch(self) -> int:
        op = self.call.op
        name = "op_" + op.replace("-", "_").replace(" ", "_")
        fn = getattr(self, name, None)
        if fn is None:
            raise gb.Answer(_("git {sub} through the platform isn't built yet (a later step of the git broker); "
                              "nothing was run", sub=self.sub))
        return fn() or 0


def head_folder_text(path: str) -> str:
    return _("a sandbox here can't remove or rename a folder named HEAD ({path}); do this one outside the sandbox, with "
             "no process of the project running; nothing was run", path=path)


class Work:
    """P2's working folder: files the broker writes as fresh files through its descriptor."""

    def __init__(self, fd: int, path: pathlib.Path):
        self.fd, self.dir = fd, path

    def path(self, name: str) -> pathlib.Path:
        return self.dir / name

    def put(self, name: str, data: bytes, replace: bool = False) -> pathlib.Path:
        if replace:
            gb.unlink_at(self.fd, name)
        f = os.open(name, LOCKF, 0o644, dir_fd=self.fd)
        try:
            gb.write_fd(f, data)
        finally:
            os.close(f)
        return self.path(name)

    def get(self, name: str) -> bytes | None:
        return gb.read_at(self.fd, name, gb.INDEX_CAP)


def _clear(dfd: int, depth: int = 0) -> None:
    """Everything in an open folder removed, without following a link (a folder's entries first, a few levels deep)."""
    for name in os.listdir(dfd):
        try:
            st = os.stat(name, dir_fd=dfd, follow_symlinks=False)
        except FileNotFoundError:
            continue
        if stat.S_ISDIR(st.st_mode) and depth < 8:
            try:
                sub = os.open(name, gb.DIRF, dir_fd=dfd)
            except OSError:
                continue
            try:
                _clear(sub, depth + 1)
            finally:
                os.close(sub)
            try:
                os.rmdir(name, dir_fd=dfd)
            except OSError:
                pass
        else:
            gb.unlink_at(dfd, name)


def index_info(entries: dict) -> bytes:
    """update-index -z --index-info input: each path set to (mode, oid) at stage 0, or removed (None)."""
    zero = "0" * 40
    out = []
    for p in sorted(entries):
        v = entries[p]
        out.append(f"0 {zero}\t{p}" if v is None else f"{v[0]} {v[1]}\t{p}")
    return b"".join(os.fsencode(x) + b"\0" for x in out)


def stage_info(stages) -> bytes:
    """The conflict paths: stage 0 removed, then each stage's entry (update-index --index-info's third form)."""
    zero = "0" * 40
    out, seen = [], set()
    for path, st, mode, oid in sorted(stages, key=lambda s: (s[0], s[1])):
        if path not in seen:
            out.append(f"0 {zero}\t{path}")
            seen.add(path)
        if mode is not None:
            out.append(f"{mode} {oid} {st}\t{path}")
    return b"".join(os.fsencode(x) + b"\0" for x in out)


# ---------- the operations ----------

def _pos_split(call, table_key: str) -> tuple[list[str], list[str]]:
    """(positionals before `--`, everything after it) of the call's own arguments."""
    args = call.args
    if call.op.startswith(("stash ", "worktree ")):
        args = git_allow._action(call.sub, args)[1]
    if "--" in args:
        k = args.index("--")
        table = git_allow.COMPOSED_TABLES.get(table_key, {})
        _o, before = git_allow.parse(args[:k], {**table, **{n: 0 for n in git_allow.COMPOSED_INTERACTIVE.get(
            table_key, ())}})
        return before, args[k + 1:]
    return list(call.pos), []


class Ops(git_network.Network, Compose):
    # ----- switch / checkout <branch> -----

    def op_switch(self) -> int:
        return self.switch(checkout=False)

    def op_checkout(self) -> int:
        return self.switch(checkout=True)

    def branch_ref(self, name: str) -> str:
        r = self.p1("check-ref-format", "--branch", name)
        if r.code or not r.text.strip() or r.text.strip().startswith("-"):
            raise gb.Answer(_("fatal: '{name}' is not a valid branch name; nothing was run", name=name), 128)
        return "refs/heads/" + r.text.strip()

    def resolve_prev(self, name: str) -> str:
        if name != "-":
            return name
        r = self.p1("rev-parse", "--symbolic-full-name", "@{-1}")
        got = r.text.strip()
        if r.code or not got:
            raise gb.Answer(_("fatal: there is no previous branch; nothing was run"), 128)
        return got.removeprefix("refs/heads/") if got.startswith("refs/heads/") else got

    def remote_guess(self, name: str) -> str | None:
        """The one remote-tracking branch of that name (git's --guess), else None."""
        r = self.p1("for-each-ref", "--format=%(refname)", f"refs/remotes/*/{name}")
        refs = [x for x in r.text.split() if x.count("/") >= 3]
        return refs[0] if len(refs) == 1 else None

    def switch(self, checkout: bool) -> int:
        create = self.opt("-c", "--create", "-b")
        recreate = self.opt("-C", "--force-create", "-B")
        new = create if create is not None else recreate
        detach = self.has("-d", "--detach")
        force = self.has("-f", "--force", "--discard-changes")
        track = self.has("-t", "--track") and not self.has("--no-track")
        pos = list(self.call.pos)
        if len(pos) > 1 and not checkout:
            raise gb.Answer(_("fatal: git switch takes one branch or start point; nothing was run"), 128)
        cur_ref, cur = self.head()
        target_ref = start_name = None
        creating = None
        if new is not None:
            target_ref = self.branch_ref(new)
            start_name = pos[0] if pos else "HEAD"
            exists = self.rev(target_ref) is not None
            if exists and create is not None:
                raise gb.Answer(_("fatal: a branch named '{name}' already exists; nothing was run", name=new), 128)
            if exists and cur_ref == target_ref:
                raise gb.Answer(_("fatal: cannot force update the branch '{name}' used by this worktree; nothing was "
                                  "run", name=new), 128)
            oid = self.must(start_name)
            creating = (target_ref, oid, self.rev(target_ref) if exists else None)
        else:
            if not pos:
                if detach:
                    pos = ["HEAD"]
                elif checkout:
                    pos = ["HEAD"]
                else:
                    raise gb.Answer(_("fatal: missing branch or commit argument; nothing was run"), 128)
            name = self.resolve_prev(pos[0])
            if name.startswith("refs/heads/"):
                name = name[len("refs/heads/"):]
            local = f"refs/heads/{name}"
            if not detach and name != "HEAD" and self.rev(local) is not None:
                target_ref, oid = local, self.must(local)
            elif not detach and name != "HEAD" and not self.has("--no-guess") and (rem := self.remote_guess(name)) \
                    and self.rev(name) is None:
                target_ref, oid, start_name = local, self.must(rem), rem
                creating = (local, oid, None)
            elif not checkout and not detach:
                if self.rev(name) is None:
                    raise gb.Answer(_("fatal: invalid reference: {name}; nothing was run", name=name), 128)
                raise gb.Answer(_("fatal: a branch is expected, got '{name}': use --detach to look at a commit; nothing "
                                  "was run", name=name), 128)
            else:
                oid = self.must(name)
        edits = []
        if creating and track:
            up = self.p1("rev-parse", "--symbolic-full-name", start_name or "HEAD").text.strip()
            m = re.fullmatch(r"refs/remotes/([^/]+)/(.+)", up)
            if m:
                short = target_ref[len("refs/heads/"):]
                edits = [[f"branch.{short}.remote", m.group(1)], [f"branch.{short}.merge", f"refs/heads/{m.group(2)}"]]
        self.config_ok(edits)
        old_tree, new_tree = self.tree(cur), self.tree(oid)
        if force or old_tree != new_tree:
            before = None
            if force:
                before = {**self.ls_tree(old_tree), **{p: v for (p, _s), v in self.ls_index(None).items()}}
            self.transition(old_tree, new_tree, mode="reset" if force else "twoway", before=before)
        frm = (cur_ref or "").removeprefix("refs/heads/") or (cur or "")[:7] or "HEAD"
        to = target_ref[len("refs/heads/"):] if target_ref else oid[:7]
        if creating:
            ref, oid_new, prev = creating
            self.update_refs([f"update {ref} {oid_new} {prev or '0' * 40}\n"],
                             f"branch: Created from {start_name or 'HEAD'}")
        self.set_head(target_ref, oid, f"checkout: moving from {frm} to {to}")
        if edits:
            self.config(edits)
        if force:
            self.clear_state()
        if target_ref:
            short = target_ref[len("refs/heads/"):]
            self.say(_("Switched to a new branch '{name}'", name=short) if creating else
                     _("Already on '{name}'", name=short) if target_ref == cur_ref else
                     _("Switched to branch '{name}'", name=short))
        else:
            self.say(_("HEAD is now at {what}", what=self.short(oid)))
        return 0

    # ----- reset -----

    def op_reset(self) -> int:
        before, paths = _pos_split(self.call, "reset")
        modes = [m for m in ("--soft", "--mixed", "--hard", "--merge", "--keep") if self.has(m)]
        if len(modes) > 1:
            raise gb.Answer(_("fatal: only one reset mode at a time; nothing was run"), 128)
        mode = modes[0] if modes else "--mixed"
        if self.window and (mode != "--hard" or paths or before not in ([], ["HEAD"])):
            raise gb.Answer(_("in a commit's pre-commit hook only reset --hard HEAD is served (a hook tool's revert); "
                              "nothing was run"))
        if mode in ("--soft", "--mixed") or paths or len(before) > 1:
            src = before[0] if before and (len(before) == 1 or paths) else "HEAD"
            if self.rev(src) is not None:   # B2 on what enters the index, or the branch (--soft) (slice b's review, 4)
                self.check_tree(self.tree(self.must(src)))
            return self.whole_p1()
        _ref, cur = self.head()
        target = self.must(before[0] if before else "HEAD")
        old_tree, new_tree = self.tree(cur), self.tree(target)
        if mode == "--hard":
            idx = {p: v for (p, _s), v in self.ls_index(None).items()}
            self.transition(old_tree, new_tree, mode="reset", before={**self.ls_tree(old_tree), **idx})
            if self.window:   # HEAD stays, and so does the commit's git state (a merge's MERGE_HEAD, say)
                return 0
        elif mode == "--keep":
            self.transition(old_tree, new_tree, mode="twoway")
        else:
            self.reset_merge(old_tree, new_tree)
        self.move_head(cur, target, f"reset: moving to {before[0] if before else 'HEAD'}")
        self.clear_state()
        if mode == "--hard":
            self.say(_("HEAD is now at {what}", what=self.short(target)))
        return 0

    def move_head(self, cur: str | None, target: str, msg: str) -> None:
        if cur and cur != target:
            self.write_state({"ORIG_HEAD": (cur + "\n").encode()})
        elif cur:
            self.write_state({"ORIG_HEAD": (cur + "\n").encode()})
        self.ok(self.p1("update-ref", "-m", msg, "HEAD", target), "update-ref")

    def reset_merge(self, old_tree: str, new_tree: str) -> None:
        """reset --merge (and merge --abort): the conflict paths, and every path whose index entry differs from HEAD's
        or whose HEAD entry differs from the target's, are set to the target's; local changes elsewhere stay; a changed
        path that also has unstaged changes stops it (git's own rule)."""
        head, tgt = self.ls_tree(old_tree), self.ls_tree(new_tree)
        idx = self.ls_index(None)
        stage0 = {p: v for (p, s), v in idx.items() if s == 0}
        unmerged = {p for (p, s) in idx if s}
        dirty = set(self.p1("diff-files", "--name-only", "-z").lines())
        paths = set(unmerged)
        for p in set(head) | set(tgt) | set(stage0):
            if p in unmerged:
                continue
            if stage0.get(p) != head.get(p) or head.get(p) != tgt.get(p):
                if p in dirty and stage0.get(p) is not None:
                    raise gb.Answer(_("error: Entry '{path}' not uptodate. Cannot merge; nothing was run", path=p), 128)
                paths.add(p)
        if paths:
            self.transition(old_tree, new_tree, mode="paths", force={p: tgt.get(p) for p in paths},
                            before={**head, **stage0, **{p: (None, None) for p in unmerged}}, after=tgt)

    def whole_p1(self, *, user_stdin: bool = False) -> int:
        """The call run whole under P1 (its worktree read-only to it)."""
        r = self.git("p1", [self.call.sub, *self.call.args], user=True, cwd=self.ctx["cwd"],
                     stdin=self.stdin if user_stdin else None)
        self.echo(r.out)
        if r.err:
            gb.send(self.conn, b"E", r.err)
        return r.code

    # ----- restore, checkout <rev> -- <paths> -----

    def op_restore(self) -> int:
        _b, after_dd = _pos_split(self.call, "restore")
        spec = list(self.call.pos)
        if not spec:
            raise gb.Answer(_("fatal: you must specify path(s) to restore; nothing was run"), 128)
        staged = self.has("-S", "--staged")
        worktree = self.has("-W", "--worktree") or not staged
        source = self.opt("-s", "--source")
        if staged and not worktree:
            self.check_tree(self.must(source or "HEAD", "tree"))   # B2 on what enters the index
            return self.whole_p1()
        if source is None and staged:
            source = "HEAD"
        return self.restore_paths(spec, source, index_too=staged, overlay=False)

    def op_checkout_paths(self) -> int:
        before, paths = _pos_split(self.call, "checkout")
        if self.has("-b", "-B", "--detach", "-t", "--track"):
            raise gb.Answer(_("fatal: checkout with paths takes no branch options; nothing was run"), 128)
        if paths or "--" in self.call.args:
            rev = before[0] if before else None
            spec = paths
        else:
            rev, spec = before[0], before[1:]
        if not spec:
            raise gb.Answer(_("fatal: you must specify path(s) to check out; nothing was run"), 128)
        return self.restore_paths(spec, rev, index_too=rev is not None, overlay=True)

    def restore_paths(self, spec: list[str], source: str | None, *, index_too: bool, overlay: bool) -> int:
        """The named paths from a commit (or the index) into the worktree, and into the index when index_too
        (checkout <rev> -- <paths>, restore -S -W): one transition of these paths; worktree only, P2 writes them from a
        copy of the index holding the source's entries (r3 S-f) and the index doesn't move."""
        idx = self.ls_index(None)
        stage0 = {p: v for (p, s), v in idx.items() if s == 0}
        if source is not None:
            tree = self.must(source, "tree")
            src = self.ls_tree(tree)
            hits = self.match(spec, tree)
        else:
            tree, src = None, stage0
            hits = self.match(spec)
        if not hits:
            raise gb.Answer(_("error: pathspec '{spec}' did not match any file(s) known to git; nothing was run",
                              spec=" ".join(spec)), 1)
        unmerged = {p for (p, s) in idx if s} & hits
        if unmerged and source is None:
            raise gb.Answer(_("error: path '{path}' is unmerged; nothing was run", path=sorted(unmerged)[0]), 1)
        force = {}
        for p in hits:
            if p in src:
                force[p] = src[p]
            elif not overlay and (p in stage0 or p in unmerged):
                force[p] = None
        if source is None and not index_too:
            # from the index: only what differs from it in the worktree is written (git's own checkout leaves the rest;
            # forcing every match would refuse a protected path that didn't change: pre-commit's checkout -- .)
            dirty = set(self.ok(self.p1("diff-files", "--name-only", "-z"), "diff-files").lines())
            # assume-unchanged entries diff-files doesn't report: git's checkout writes them (the code review, 4)
            dirty |= {e[2:] for e in self.ok(self.p1("ls-files", "-v", "-z"), "ls-files").lines() if e[:1].islower()}
            force = {p: v for p, v in force.items() if p in dirty}
        if not force:
            return 0
        if index_too:
            _ref, cur = self.head()
            old = self.tree(cur)
            self.transition(old, old, mode="paths", force=force, before={**stage0, **{p: (None, None) for p in
                                                                                     unmerged}},
                            after={**stage0, **{p: v for p, v in force.items() if v}})
            return 0
        self.worktree_only(force, stage0)
        return 0

    def worktree_only(self, force: dict, stage0: dict) -> None:
        """Paths written into the worktree only (the index stays): P2 on a copy of the index set to the source's
        entries; checked as the protocol checks; the index isn't touched, so nothing is put back but what P2 says."""
        after = {**stage0, **{p: v for p, v in force.items() if v}}
        for p in [p for p, v in force.items() if v is None]:
            after.pop(p, None)
        self.precheck(stage0, after, set(force))
        self.check_entries({p: v for p, v in force.items() if v})
        with self.b.worktree_lock(self.git_dir), self.gitdir_fd() as fd, self.workdir() as wd:
            current = gb.read_at(fd, self.idx, gb.INDEX_CAP) or b""
            cur = wd.put("index", current)
            r = self.force_paths(cur, force)
            why = (r.err.decode("utf-8", errors="replace").strip() or _("exit {code}", code=r.code)) if r.code else None
            if why is None:
                self.p2("update-index", "-q", "--refresh", index=cur)
                modified = set(self.p2("diff-files", "--name-only", "-z", index=cur).lines()) & set(force)
                gone = sorted(p for p, v in force.items() if v is None)
                left = self.p2("ls-files", "-z", "-o", "--", *gone, index=cur).lines() if gone else []
                why = (_("{path} isn't as the operation wrote it", path=sorted(modified)[0]) if modified else
                       _("{path} wasn't removed", path=left[0]) if left else None)
            if why:
                raise Fail(_("git {sub}: the worktree couldn't be written as the operation says ({why}); the index "
                             "didn't move", sub=self.sub, why=why))
        self.p1("update-index", "-q", "--refresh")

    # ----- shared by merge, rebase, cherry-pick and revert -----

    def xopts(self) -> list[str]:
        strategy = self.opt("-s", "--strategy")
        if strategy not in (None, "ort", "recursive"):
            raise gb.Answer(_("the {name} strategy isn't composed: the platform's merges are git's ort; nothing was run",
                              name=strategy))
        return [f"-X{v}" for o, v in self.call.opts if o in ("-X", "--strategy-option")]

    def merge_tree(self, ours: str, theirs: str, base: str | None = None, unrelated: bool = False):
        """(tree, clean, stages) of a three-way merge, written as objects by P1 (merge-tree --write-tree); the tree
        holds the conflict markers, stages are the conflict paths' entries."""
        args = ["merge-tree", "--write-tree", "-z", "--no-messages", *self.xopts()]
        if base:
            args.append(f"--merge-base={base}")
        if unrelated:
            args.append("--allow-unrelated-histories")
        r = self.p1(*args, ours, theirs)
        if r.code not in (0, 1):
            self.ok(r, "merge-tree")
        parts = r.out.split(b"\0")
        stages = []
        for rec in parts[1:]:
            if not rec:
                break
            meta, path = rec.split(b"\t", 1)
            mode, oid, st = meta.decode().split(" ")
            stages.append((os.fsdecode(path), int(st), mode, oid))
        return parts[0].decode().strip(), r.code == 0, stages

    def commit_tree(self, tree: str, parents: list[str], message: bytes, author: dict | None = None) -> str:
        self.check_tree(tree)
        args = ["commit-tree", tree, *(x for p in parents for x in ("-p", p))]
        return self.ok(self.p1(*args, stdin=message, env=author or {}), "commit-tree").text.strip()

    def author_of(self, commit: str) -> dict:
        r = self.ok(self.p1("show", "-s", "--format=%an%x00%ae%x00%ad", "--date=raw", commit), "show")
        name, email, date = r.out.rstrip(b"\n").decode("utf-8", errors="replace").split("\0")
        return {"GIT_AUTHOR_NAME": name, "GIT_AUTHOR_EMAIL": email, "GIT_AUTHOR_DATE": date}

    def message_of(self, commit: str) -> bytes:
        return self.ok(self.p1("show", "-s", "--format=%B", commit), "show").out.rstrip(b"\n") + b"\n"

    def parents_of(self, commit: str) -> list[str]:
        r = self.ok(self.p1("rev-list", "--parents", "-n", "1", commit), "rev-list")
        return r.text.split()[1:]

    def ancestor(self, a: str, b: str) -> bool:
        return self.p1("merge-base", "--is-ancestor", a, b).code == 0

    def require_clean_index(self, what: str) -> None:
        idx = self.ls_index(None)
        if any(s for (_p, s) in idx):
            raise gb.Answer(_("error: {what} isn't possible because you have unmerged files; nothing was run",
                              what=what), 128)
        if self.p1("diff-index", "--cached", "--quiet", "HEAD", "--").code != 0:
            raise gb.Answer(_("error: your index has staged changes: commit or stash them before {what}; nothing was "
                              "run", what=what), 128)

    def require_clean(self, what: str) -> None:
        self.require_clean_index(what)
        if self.p1("diff-files", "--quiet").code != 0:
            raise gb.Answer(_("error: cannot {what}: you have unstaged changes; commit or stash them; nothing was run",
                              what=what), 128)

    def conflict_text(self, stages) -> str:
        return "".join(_("CONFLICT: merge conflict in {path}", path=p) + "\n"
                       for p in sorted({s[0] for s in stages}))

    def commit_index(self, parents: list[str], message: bytes, author: dict | None = None) -> str:
        """The current index (checked: B2, no gitlink) as a commit on these parents."""
        self.b.check_index(self.ctx)
        tree = self.ok(self.p1("write-tree"), "write-tree").text.strip()
        return self.commit_tree(tree, parents, message, author)

    # ----- merge -----

    def op_merge(self) -> int:
        if self.has("--abort"):
            return self.merge_abort()
        if self.has("--continue"):
            return self.merge_continue()
        if self.has("--quit"):
            self.clear_state()
            return 0
        if self.read_state("MERGE_HEAD") is not None:
            raise gb.Answer(_("fatal: you have not concluded your merge (MERGE_HEAD exists): commit, or merge --abort; "
                              "nothing was run"), 128)
        if len(self.call.pos) != 1:
            raise gb.Answer(_("merge takes one commit (an octopus merge isn't composed); nothing was run"))
        msg_file = self.opt("-F", "--file")
        if msg_file not in (None, "-"):
            raise gb.Answer(_("merge -F <file>: give the message with -m, or on stdin with -F -; nothing was run"))
        name = self.call.pos[0]
        return self.merge_into(name, self.must(name))

    def merge_into(self, name: str, theirs: str, message: bytes | None = None) -> int:
        ref, cur = self.head()
        squash, no_commit = self.has("--squash"), self.has("--no-commit")
        if cur is None:
            raise gb.Answer(_("merge into an unborn branch isn't composed: use git reset --hard {name}; nothing was run",
                              name=name))
        self.require_clean_index("merging")
        if self.ancestor(theirs, cur):
            self.say(_("Already up to date."))
            return 0
        ff = self.ancestor(cur, theirs)
        if self.has("--ff-only") and not ff:
            raise gb.Answer(_("fatal: Not possible to fast-forward, aborting; nothing was run"), 128)
        old_tree = self.tree(cur)
        if ff and not self.has("--no-ff") and not squash and not no_commit:
            self.transition(old_tree, self.tree(theirs))
            self.move_head(cur, theirs, f"merge {name}: Fast-forward")
            self.say(_("Updating {a}..{b}\nFast-forward", a=cur[:7], b=theirs[:7]))
            return 0
        tree, clean, stages = self.merge_tree(cur, theirs, unrelated=self.has("--allow-unrelated-histories"))
        message = message or self.merge_message(name, ref)
        if not clean:
            self.transition(old_tree, tree, stages=stages)
            self.write_merge_state(theirs, message, stages, squash)
            self.say(self.conflict_text(stages) + _("Automatic merge failed; fix conflicts and then commit the result."))
            return 1
        if squash:
            self.transition(old_tree, tree)
            self.write_state({"SQUASH_MSG": self.squash_message(cur, theirs)})
            self.say(_("Squash commit -- not updating HEAD"))
            return 0
        if no_commit:
            self.transition(old_tree, tree)
            self.write_merge_state(theirs, message, [], False)
            self.say(_("Automatic merge went well; stopped before committing as requested"))
            return 0
        commit = self.commit_tree(tree, [cur, theirs], message)
        self.transition(old_tree, tree)
        self.move_head(cur, commit, f"merge {name}: Merge made by the 'ort' strategy.")
        self.say(_("Merge made by the 'ort' strategy."))
        return 0

    def merge_message(self, name: str, ref: str | None) -> bytes:
        given = self.opt("-m", "--message")
        if self.opt("-F", "--file") == "-":
            return self.stdin or b""
        if given is not None:
            return (given.rstrip("\n") + "\n").encode()
        if self.rev(f"refs/heads/{name}") is not None:
            what = f"branch '{name}'"
        elif self.p1("rev-parse", "-q", "--verify", f"refs/remotes/{name}").code == 0:
            what = f"remote-tracking branch '{name}'"
        else:
            what = f"commit '{name}'"
        into = (ref or "").removeprefix("refs/heads/")
        return (f"Merge {what}" + (f" into {into}" if into and into not in ("main", "master") else "") + "\n").encode()

    def squash_message(self, cur: str, theirs: str) -> bytes:
        r = self.p1("log", "--format=commit %H%nAuthor: %an <%ae>%nDate:   %ad%n%n%w(0,4,4)%B", f"{cur}..{theirs}")
        return b"Squashed commit of the following:\n\n" + r.out

    def write_merge_state(self, theirs: str, message: bytes, stages, squash: bool) -> None:
        paths = sorted({s[0] for s in stages})
        note = ("\n# Conflicts:\n" + "".join(f"#\t{p}\n" for p in paths)).encode() if paths else b""
        if squash:
            self.write_state({"SQUASH_MSG": message + note})
            return
        self.write_state({"MERGE_HEAD": (theirs + "\n").encode(), "MERGE_MSG": message + note,
                          "MERGE_MODE": b"no-ff" if self.has("--no-ff") else b""})

    def merge_abort(self) -> int:
        if self.read_state("MERGE_HEAD") is None:
            raise gb.Answer(_("fatal: there is no merge to abort (MERGE_HEAD missing); nothing was run"), 128)
        _ref, cur = self.head()
        tree = self.tree(cur)
        self.reset_merge(tree, tree)
        self.clear_state()
        return 0

    def merge_continue(self) -> int:
        theirs = (self.read_state("MERGE_HEAD") or b"").decode().split()
        if not theirs:
            raise gb.Answer(_("fatal: there is no merge in progress (MERGE_HEAD missing); nothing was run"), 128)
        if any(s for (_p, s) in self.ls_index(None)):
            raise gb.Answer(_("error: Committing is not possible because you have unmerged files; nothing was run"),
                            128)
        _ref, cur = self.head()
        msg = self.read_state("MERGE_MSG") or b"Merge\n"
        msg = b"".join(x + b"\n" for x in msg.split(b"\n") if not x.startswith(b"#")).rstrip(b"\n") + b"\n"
        commit = self.commit_index([cur, *theirs], msg)
        self.move_head(cur, commit, "commit (merge): " + msg.decode("utf-8", errors="replace").splitlines()[0])
        self.clear_state()
        return 0

    # ----- the sequencer: rebase, cherry-pick, revert -----

    def check_stop(self) -> None:
        """The check after a stop (N2): the todo and done lines a stopped rebase holds; an exec line aborts the
        operation by composition."""
        for name in ("git-rebase-todo", "done"):
            for line in (self.read_state(name, REBASE_DIR) or b"").decode("utf-8", errors="replace").splitlines():
                word = line.strip().split(" ", 1)[0] if line.strip() else ""
                if word and not word.startswith("#") and word not in ("pick", "p", "drop", "d", "noop"):
                    self.abort_rebase(quiet=True)
                    raise Fail(_("the stopped rebase's todo holds a '{word}' line, which the platform never runs: the "
                                 "rebase was aborted, and the branch is as it was before it", word=word), gb.NOT_RUN)

    def rebase_state(self) -> dict | None:
        head_name = self.read_state("head-name", REBASE_DIR)
        if head_name is None:
            return None
        get = lambda n: (self.read_state(n, REBASE_DIR) or b"").decode("utf-8", errors="replace")  # noqa: E731
        return {"head_name": head_name.decode().strip(), "onto": get("onto").strip(), "orig": get("orig-head").strip(),
                "todo": [x for x in get("git-rebase-todo").splitlines() if x.strip() and not x.startswith("#")],
                "done": [x for x in get("done").splitlines() if x.strip()],
                "stopped": get("stopped-sha").strip(), "message": get("message").encode()}

    def write_rebase_state(self, head_name: str, onto: str, orig: str, done: list[str], todo: list[str],
                           stopped: str, message: bytes, author: dict) -> None:
        """rebase-merge/ in git's own format (git 2.54's merge backend), no exec lines: the owner's git continues or
        aborts it as its own."""
        def q(v):
            return "'" + v.replace("'", "'\\''") + "'"
        script = "".join(f"{k}={q(v if k != 'GIT_AUTHOR_DATE' else '@' + v)}\n" for k, v in author.items())
        files = {"head-name": head_name + "\n", "onto": onto + "\n", "orig-head": orig + "\n",
                 "git-rebase-todo": "".join(x + "\n" for x in todo), "done": "".join(x + "\n" for x in done),
                 "msgnum": f"{len(done)}\n", "end": f"{len(done) + len(todo)}\n", "author-script": script,
                 "interactive": "", "stopped-sha": stopped + "\n", "drop_redundant_commits": "",
                 "no-reschedule-failed-exec": ""}
        self.write_state({k: v.encode() for k, v in files.items()} | {"message": message}, folder=REBASE_DIR)
        self.write_state({"REBASE_HEAD": (stopped + "\n").encode()})

    def abort_rebase(self, quiet: bool = False) -> int:
        st = self.rebase_state()
        if st is None:
            raise gb.Answer(_("fatal: no rebase in progress; nothing was run"), 128)
        _ref, cur = self.head()
        self.transition(self.tree(cur), self.tree(st["orig"]), mode="reset",
                        before={**self.ls_tree(self.tree(cur)),
                                **{p: v for (p, _s), v in self.ls_index(None).items()}})
        if st["head_name"].startswith("refs/heads/"):
            self.ok(self.p1("symbolic-ref", "-m", "rebase (abort): returning to " + st["head_name"], "HEAD",
                            st["head_name"]), "symbolic-ref")
        else:
            self.ok(self.p1("update-ref", "--no-deref", "-m", "rebase (abort)", "HEAD", st["orig"]), "update-ref")
        self.drop_folder(REBASE_DIR)
        self.write_state({"REBASE_HEAD": None})
        return 0

    def op_rebase(self) -> int:
        if self.has("--abort"):
            return self.abort_rebase()
        if self.has("--quit"):
            self.drop_folder(REBASE_DIR)
            self.write_state({"REBASE_HEAD": None})
            return 0
        if self.has("--continue") or self.has("--skip"):
            return self.rebase_resume(skip=self.has("--skip"))
        if self.rebase_state() is not None:
            raise gb.Answer(_("fatal: a rebase is already in progress: --continue, --skip or --abort it; nothing was "
                              "run"), 128)
        pos = list(self.call.pos)
        if len(pos) > 1:
            raise gb.Answer(_("rebase <upstream> <branch> isn't composed: switch to the branch first; nothing was run"))
        ref, cur = self.head()
        if cur is None:
            raise gb.Answer(_("fatal: no commit to rebase yet; nothing was run"), 128)
        return self.rebase_commit(self.must(pos[0]) if pos else self.must("@{upstream}"))

    def rebase_commit(self, upstream: str) -> int:
        ref, cur = self.head()
        onto_name = self.opt("--onto")
        onto = self.must(onto_name) if onto_name else upstream
        if self.has("--keep-base"):
            onto = self.ok(self.p1("merge-base", upstream, cur), "merge-base").text.split()[0]
        self.require_clean("rebase")
        r = self.ok(self.p1("rev-list", "--reverse", "--no-merges", "--right-only", "--cherry-pick",
                            f"{upstream}...{cur}"), "rev-list")
        commits = r.text.split()
        if onto_name is None and self.ancestor(upstream, cur) and not self.has("--keep-base") \
                and self.ok(self.p1("merge-base", upstream, cur)).text.split()[0] == upstream:
            self.say(_("Current branch {name} is up to date.", name=(ref or "HEAD").removeprefix("refs/heads/")))
            return 0
        head_name = ref or "detached HEAD"
        return self.sequence("rebase", commits, onto, cur, head_name, done=[])

    def todo_line(self, commit: str) -> str:
        subj = self.p1("show", "-s", "--format=%s", commit).text.strip()
        return f"pick {commit} # {subj}"

    def sequence(self, kind: str, commits: list[str], base: str, orig: str, head_name: str, done: list[str],
                 worktree_at: str | None = None, onto: str | None = None) -> int:
        """The commits picked one at a time onto base (merge-tree, then commit-tree); the worktree moves once at the end
        (or to the stop's tree at a conflict, with the state written for --continue): rebase's own sequence."""
        cur = base
        start_tree = self.tree(worktree_at or orig)
        for i, c in enumerate(commits):
            parents = self.parents_of(c)
            if len(parents) > 1:
                continue
            tree, clean, stages = self.merge_tree(cur, c, base=parents[0] if parents else self.empty_tree())
            line = self.todo_line(c)
            if not clean:
                msg = self.message_of(c)
                note = ("\n# Conflicts:\n" + "".join(f"#\t{p}\n" for p in sorted({s[0] for s in stages}))).encode()
                self.transition(start_tree, tree, stages=stages)
                self.ok(self.p1("update-ref", "--no-deref", "-m", f"rebase: stopped at {c[:7]}", "HEAD", cur),
                        "update-ref")
                self.write_rebase_state(head_name, onto or base, orig,
                                        done + [line], [self.todo_line(x) for x in commits[i + 1:]], c, msg + note,
                                        self.author_of(c))
                self.write_state({"ORIG_HEAD": (orig + "\n").encode()})
                self.check_stop()
                self.say(self.conflict_text(stages) + _("could not apply {what}", what=self.short(c)) + "\n"
                         + _("Resolve the conflicts, git add them, then git rebase --continue (or --skip, or "
                             "--abort)."))
                return 1
            done = done + [line]
            if tree == self.tree(cur):
                continue
            cur = self.commit_tree(tree, [cur], self.message_of(c), self.author_of(c))
        if self.tree(cur) != start_tree:
            self.transition(start_tree, self.tree(cur))
        self.finish_rebase(head_name, cur, orig)
        return 0

    def finish_rebase(self, head_name: str, cur: str, orig: str) -> None:
        if head_name.startswith("refs/heads/"):
            self.ok(self.p1("update-ref", "-m", f"rebase (finish): {head_name}", head_name, cur), "update-ref")
            self.ok(self.p1("symbolic-ref", "-m", f"rebase (finish): returning to {head_name}", "HEAD", head_name),
                    "symbolic-ref")
        else:
            self.ok(self.p1("update-ref", "--no-deref", "-m", "rebase (finish)", "HEAD", cur), "update-ref")
        self.write_state({"ORIG_HEAD": (orig + "\n").encode(), "REBASE_HEAD": None})
        self.drop_folder(REBASE_DIR)
        self.say(_("Successfully rebased and updated {name}.", name=head_name))

    def rebase_resume(self, skip: bool) -> int:
        st = self.rebase_state()
        if st is None:
            raise gb.Answer(_("fatal: no rebase in progress; nothing was run"), 128)
        self.check_stop()
        _ref, cur = self.head()
        if skip:
            tree = self.tree(cur)
            self.reset_merge(tree, tree)
        else:
            if any(s for (_p, s) in self.ls_index(None)):
                raise gb.Answer(_("error: you have unmerged files: resolve them and git add them first; nothing was "
                                  "run"), 128)
            if self.p1("diff-index", "--cached", "--quiet", "HEAD", "--").code != 0:
                msg = b"".join(x + b"\n" for x in st["message"].split(b"\n")
                               if not x.startswith(b"#")).rstrip(b"\n") + b"\n"
                author = self.author_of(st["stopped"]) if st["stopped"] else None
                new = self.commit_index([cur], msg, author)
                self.ok(self.p1("update-ref", "--no-deref", "-m", "rebase (continue)", "HEAD", new), "update-ref")
                cur = new
        commits = [x.split()[1] for x in st["todo"] if x.split()[0] in ("pick", "p") and len(x.split()) > 1]
        self.write_state({"REBASE_HEAD": None})
        return self.sequence_from(st, commits, cur)

    def sequence_from(self, st: dict, commits: list[str], cur: str) -> int:
        """Rebase's sequence again from cur, the worktree at cur's tree (after a resolved or skipped stop)."""
        self.drop_folder(REBASE_DIR)
        return self.sequence("rebase", commits, cur, st["orig"], st["head_name"], st["done"], worktree_at=cur,
                             onto=st["onto"])

    def op_cherry_pick(self) -> int:
        return self.pick(revert=False)

    def op_revert(self) -> int:
        return self.pick(revert=True)

    def pick(self, revert: bool) -> int:
        head_file = "REVERT_HEAD" if revert else "CHERRY_PICK_HEAD"
        what = "revert" if revert else "cherry-pick"
        if self.has("--abort"):
            return self.pick_abort(head_file)
        if self.has("--quit"):
            self.write_state({head_file: None, "MERGE_MSG": None})
            self.drop_folder("sequencer")
            return 0
        if self.has("--continue") or self.has("--skip"):
            return self.pick_resume(revert, skip=self.has("--skip"))
        if self.read_state(head_file) is not None or self.read_state("head", "sequencer") is not None:
            raise gb.Answer(_("error: a {what} is already in progress: --continue, --skip or --abort it; nothing was "
                              "run", what=what), 128)
        if not self.call.pos:
            raise gb.Answer(_("fatal: no commit given; nothing was run"), 128)
        commits = []
        for spec in self.call.pos:
            if ".." in spec:
                commits += self.ok(self.p1("rev-list", "--reverse", "--no-merges", spec), "rev-list").text.split()
            else:
                commits.append(self.must(spec))
        ref, cur = self.head()
        if cur is None:
            raise gb.Answer(_("fatal: no commit to {what} onto yet; nothing was run", what=what), 128)
        self.require_clean_index(what)
        for c in commits:
            if len(self.parents_of(c)) > 1:
                raise gb.Answer(_("error: {what} of a merge commit ({commit}) isn't composed; nothing was run",
                                  what=what, commit=c[:7]), 128)
        return self.pick_sequence(revert, commits, cur, cur)

    def pick_message(self, c: str, revert: bool) -> bytes:
        if revert:
            subj = self.p1("show", "-s", "--format=%s", c).text.strip()
            return f'Revert "{subj}"\n\nThis reverts commit {c}.\n'.encode()
        msg = self.message_of(c)
        if self.has("-x"):
            msg = msg.rstrip(b"\n") + f"\n\n(cherry picked from commit {c})\n".encode()
        return msg

    def pick_sequence(self, revert: bool, commits: list[str], cur: str, orig: str) -> int:
        what = "revert" if revert else "cherry-pick"
        start_tree = self.tree(cur)
        for i, c in enumerate(commits):
            parents = self.parents_of(c)
            parent = parents[0] if parents else self.empty_tree()
            base, theirs = (c, parent) if revert else (parent, c)
            tree, clean, stages = self.merge_tree(cur, theirs, base=base)
            msg = self.pick_message(c, revert)
            author = None if revert else self.author_of(c)
            if not clean:
                if self.tree(cur) != start_tree:
                    self.transition(start_tree, self.tree(cur))
                    self.ok(self.p1("update-ref", "-m", f"{what}: fast-forward", "HEAD", cur), "update-ref")
                note = ("\n# Conflicts:\n" + "".join(f"#\t{p}\n" for p in sorted({s[0] for s in stages}))).encode()
                self.transition(self.tree(cur), tree, stages=stages)
                self.write_state({"REVERT_HEAD" if revert else "CHERRY_PICK_HEAD": (c + "\n").encode(),
                                  "MERGE_MSG": msg + note})
                rest = commits[i:]
                if len(rest) > 1:
                    verb = "revert" if revert else "pick"
                    todo = "".join(f"{verb} {x[:7]} {self.p1('show', '-s', '--format=%s', x).text.strip()}\n"
                                   for x in rest)
                    opts = "[options]\n\trecord-origin = true\n" if self.has("-x") else ""
                    self.write_state({"head": (orig + "\n").encode(), "abort-safety": (cur + "\n").encode(),
                                      "todo": todo.encode(), **({"opts": opts.encode()} if opts else {})},
                                     folder="sequencer")
                self.say(self.conflict_text(stages) + _("error: could not {what} {commit}", what=what,
                                                        commit=self.short(c)) + "\n"
                         + _("Resolve the conflicts, git add them, then git {what} --continue (or --skip, or --abort).",
                             what=what))
                return 1
            if tree == self.tree(cur) and not self.has("--allow-empty"):
                raise Fail(_("The previous {what} is now empty ({commit}); the commits before it were applied",
                             what=what, commit=c[:7]), 1) if i else gb.Answer(
                    _("The {what} of {commit} is empty; nothing was run", what=what, commit=c[:7]), 1)
            cur = self.commit_tree(tree, [cur], msg, author)
        if self.tree(cur) != start_tree:
            self.transition(start_tree, self.tree(cur))
        self.ok(self.p1("update-ref", "-m", f"{what}: done", "HEAD", cur), "update-ref")
        self.drop_folder("sequencer")
        return 0

    def pick_resume(self, revert: bool, skip: bool) -> int:
        head_file = "REVERT_HEAD" if revert else "CHERRY_PICK_HEAD"
        stopped = (self.read_state(head_file) or b"").decode().strip()
        todo = (self.read_state("todo", "sequencer") or b"").decode().splitlines()
        orig = (self.read_state("head", "sequencer") or b"").decode().strip()
        if not stopped and not todo:
            raise gb.Answer(_("error: no {what} in progress; nothing was run",
                              what="revert" if revert else "cherry-pick"), 128)
        for line in todo:
            if line.split(" ", 1)[0] not in ("pick", "revert", "p"):
                raise Fail(_("the sequencer's todo holds a '{word}' line, which the platform never runs; nothing was "
                             "run", word=line.split(" ", 1)[0]), gb.NOT_RUN)
        _ref, cur = self.head()
        if skip:
            tree = self.tree(cur)
            self.reset_merge(tree, tree)
        elif stopped:
            if any(s for (_p, s) in self.ls_index(None)):
                raise gb.Answer(_("error: you have unmerged files: resolve them and git add them first; nothing was "
                                  "run"), 128)
            msg = self.read_state("MERGE_MSG") or b""
            msg = b"".join(x + b"\n" for x in msg.split(b"\n") if not x.startswith(b"#")).rstrip(b"\n") + b"\n"
            new = self.commit_index([cur], msg, None if revert else self.author_of(stopped))
            self.ok(self.p1("update-ref", "-m", "commit (cherry-pick)", "HEAD", new), "update-ref")
            cur = new
        self.write_state({head_file: None, "MERGE_MSG": None})
        rest = [self.must(line.split()[1]) for line in todo[1:]] if todo else []
        if not rest:
            self.drop_folder("sequencer")
            return 0
        return self.pick_sequence(revert, rest, cur, orig or cur)

    def pick_abort(self, head_file: str) -> int:
        orig = (self.read_state("head", "sequencer") or b"").decode().strip()
        if self.read_state(head_file) is None and not orig:
            raise gb.Answer(_("error: no cherry-pick or revert in progress; nothing was run"), 128)
        _ref, cur = self.head()
        target = orig or cur
        tree = self.tree(cur)
        if target == cur:
            self.reset_merge(tree, tree)
        else:
            self.transition(tree, self.tree(target), mode="reset",
                            before={**self.ls_tree(tree), **{p: v for (p, _s), v in self.ls_index(None).items()}})
            self.ok(self.p1("update-ref", "-m", "cherry-pick: abort", "HEAD", target), "update-ref")
        self.write_state({head_file: None, "MERGE_MSG": None})
        self.drop_folder("sequencer")
        return 0

    # ----- stash -----

    def op_stash_push(self) -> int:
        if self.call.pos:
            raise gb.Answer(_("stash push with paths isn't composed: stash everything, or commit what stays; nothing "
                              "was run"))
        ref, cur = self.head()
        if cur is None:
            raise gb.Answer(_("You do not have the initial commit yet; nothing was run"), 1)
        if any(s for (_p, s) in self.ls_index(None)):
            raise gb.Answer(_("error: stash isn't possible with unmerged files; nothing was run"), 1)
        msg = self.opt("-m", "--message")
        oid = self.ok(self.p1("stash", "create", *([msg] if msg else [])), "stash create").text.strip()
        if not oid:
            self.say(_("No local changes to save"))
            return 0
        subj = self.p1("show", "-s", "--format=%s", oid).text.strip()
        self.ok(self.p1("stash", "store", "-q", "-m", subj, oid), "stash store")
        tree = self.tree(cur)
        idx = {p: v for (p, _s), v in self.ls_index(None).items()}
        self.transition(tree, tree, mode="reset", before={**self.ls_tree(tree), **idx})
        self.say(_("Saved working directory and index state {what}", what=subj))
        return 0

    def stash_ref(self) -> str:
        if len(self.call.pos) > 1:
            raise gb.Answer(_("Too many revisions specified; nothing was run"), 1)
        name = self.call.pos[0] if self.call.pos else "stash@{0}"
        if re.fullmatch(r"\d+", name):
            name = f"stash@{{{name}}}"
        if not name.startswith(("stash@{", "refs/stash")):
            raise gb.Answer(_("'{name}' is not a stash reference; nothing was run", name=name), 1)
        return name

    def op_stash_apply(self, drop: bool = False) -> int:
        name = self.stash_ref()
        st = self.must(name)
        parents = self.parents_of(st)
        if len(parents) < 2:
            raise gb.Answer(_("'{name}' is not a stash-like commit; nothing was run", name=name), 1)
        if len(parents) > 2:
            raise gb.Answer(_("a stash with untracked files isn't composed; nothing was run"), 1)
        _ref, cur = self.head()
        self.require_clean_index("applying a stash")
        head_tree = self.tree(cur)
        head = self.ls_tree(head_tree)
        tree, clean, stages = self.merge_tree(cur, st, base=parents[0])
        merged = self.ls_tree(tree)
        conflicts = {s[0] for s in stages}
        if self.has("--index"):
            # the stash's index too: its staged change merged onto HEAD's, as git's --index does; any conflict stops
            # it before anything moves (lint-staged's revert, git-broker.md step 3 slice 3)
            itree, iclean, _istages = self.merge_tree(cur, parents[1], base=parents[0])
            if not (clean and iclean):
                raise gb.Answer(_("error: conflicts in index; try without --index; nothing was run"), 1)
            staged = self.ls_tree(itree)
            self.check_entries(staged)
            extra = [(p, 0, *staged[p]) if p in staged else (p, 0, None, None)
                     for p in sorted(set(merged) | set(staged)) if merged.get(p) != staged.get(p)]
            self.transition(head_tree, tree, stages=extra, after=self.check_entries(merged) or merged)
            if drop:
                self.ok(self.p1("stash", "drop", "-q", name), "stash drop")
                self.say(_("Dropped {name} ({oid})", name=name, oid=st))
            return 0
        # the next index: HEAD's, the new files added, the conflicts' stages; the worktree: the merged tree
        extra = list(stages)
        for p in set(merged) | set(head):
            if p in conflicts or merged.get(p) == head.get(p):
                continue
            if p in head:
                extra.append((p, 0, *head[p]))
            elif p not in merged:
                continue
        self.transition(head_tree, tree, stages=extra, after=self.check_entries(merged) or merged)
        if not clean:
            self.say(self.conflict_text(stages) + _("The stash entry is kept in case you need it again."))
            return 1
        if drop:
            self.ok(self.p1("stash", "drop", "-q", name), "stash drop")
            self.say(_("Dropped {name} ({oid})", name=name, oid=st))
        return 0

    def op_stash_pop(self) -> int:
        return self.op_stash_apply(drop=True)

    def op_stash_drop(self) -> int:
        self.stash_ref()
        return self.whole_p1()

    def op_stash_create(self) -> int:
        return self.whole_p1()

    def op_stash_store(self) -> int:
        if len(self.call.pos) != 1:
            raise gb.Answer(_("stash store takes one commit; nothing was run"), 1)
        return self.whole_p1()

    def op_stash_clear(self) -> int:
        return self.whole_p1()

    # ----- apply (the worktree only), am (2-way) -----

    def patch_paths(self, r: Result) -> list[str]:
        """The paths of an apply --numstat -z listing (a rename's both)."""
        out, parts, i = [], r.out.split(b"\0"), 0
        while i < len(parts):
            rec = parts[i]
            i += 1
            if not rec:
                continue
            fields = rec.split(b"\t")
            if len(fields) == 3 and fields[2]:
                out.append(os.fsdecode(fields[2]))
            elif len(fields) == 3:
                out += [os.fsdecode(parts[i]), os.fsdecode(parts[i + 1])]
                i += 2
        return out

    def op_apply(self) -> int:
        args = list(self.call.args)
        stdin = self.stdin if (not self.call.pos or "-" in self.call.pos) else None
        listing = [a for a in args if a not in ("--check", "--stat", "--summary", "--numstat", "--apply")]
        r = self.git("p2", ["apply", "--numstat", "-z", *listing], stdin=stdin, user=True, cwd=self.ctx["cwd"])
        if r.code:
            gb.send(self.conn, b"E", r.err)
            return r.code
        paths = [str((self.ctx["cwd"] / p).relative_to(self.top)) if (self.ctx["cwd"] / p).is_relative_to(self.top)
                 else p for p in self.patch_paths(r)]
        idx = {p for (p, _s) in self.ls_index(None)}
        self.precheck(idx, idx | set(paths), paths)
        self.check_entries({p: ("100644", "") for p in paths})
        with self.b.worktree_lock(self.git_dir):
            r = self.git("p2", ["apply", *args], stdin=stdin, user=True, cwd=self.ctx["cwd"])
        self.echo(r.out)
        if r.err:
            gb.send(self.conn, b"E", r.err)
        self.p1("update-index", "-q", "--refresh")
        return r.code

    def op_am(self) -> int:
        ref, cur = self.head()
        if cur is None:
            raise gb.Answer(_("am onto an unborn branch isn't composed; nothing was run"))
        self.require_clean_index("am")
        keep = ["-k"] if self.has("-k", "--keep") else []
        apply_opts = [x for o, v in self.call.opts if o in ("-p", "-C", "--directory", "--exclude", "--include",
                                                            "--whitespace") for x in (f"{o}={v}" if o.startswith("--")
                                                                                     else f"{o}{v}",)]
        with self.workdir() as wd:
            os.mkdir("mail", 0o700, dir_fd=wd.fd)
            files = [str(self.ctx["cwd"] / f) for f in self.call.pos]
            r = self.git("p2", ["mailsplit", "-o" + str(wd.path("mail")), *(files or ["-"])],
                         stdin=self.stdin if not files else None, cwd=self.ctx["cwd"])
            self.ok(r, "mailsplit")
            n = int(r.text.strip() or 0)
            if not n:
                raise gb.Answer(_("Patch is empty; nothing was run"), 128)
            mfd = os.open("mail", gb.DIRF, dir_fd=wd.fd)
            try:
                mails = [gb.read_at(mfd, f"{k:04}", gb.INDEX_CAP) for k in range(1, n + 1)]
            finally:
                os.close(mfd)
            commits, head = [], cur
            idx = self.git_dir / f"index.broker-am-{secrets.token_hex(4)}"
            try:
                self.ok(self.p1("read-tree", cur, index=idx), "read-tree")
                for k, mail in enumerate(mails, 1):
                    info = self.ok(self.git("p2", ["mailinfo", *keep, str(wd.path(f"msg{k}")), str(wd.path(f"patch{k}"))],
                                            stdin=mail or b""), "mailinfo").text
                    meta = dict(line.split(": ", 1) for line in info.splitlines() if ": " in line)
                    body = wd.get(f"msg{k}") or b""
                    msg = (meta.get("Subject", "").strip() + "\n\n").encode() + body
                    if self.has("-s", "--signoff"):
                        ident = self.p1("var", "GIT_COMMITTER_IDENT").text.rsplit(">", 1)[0] + ">"
                        msg = msg.rstrip(b"\n") + f"\n\nSigned-off-by: {ident}\n".encode()
                    r = self.p1("apply", "--cached", *apply_opts, str(wd.path(f"patch{k}")), index=idx,
                                readable=(str(wd.dir),))
                    if r.code:
                        raise Fail(_("Patch failed at {k} {subject}; nothing moved ({why})", k=f"{k:04}",
                                     subject=meta.get("Subject", "").strip(),
                                     why=r.err.decode("utf-8", errors="replace").strip()), 128)
                    tree = self.ok(self.p1("write-tree", index=idx), "write-tree").text.strip()
                    author = {"GIT_AUTHOR_NAME": meta.get("Author", "").strip(),
                              "GIT_AUTHOR_EMAIL": meta.get("Email", "").strip()}
                    if meta.get("Date") and not self.has("--ignore-date"):
                        author["GIT_AUTHOR_DATE"] = meta["Date"].strip()
                    head = self.commit_tree(tree, [head], msg, author)
                    commits.append(head)
            finally:
                with self.gitdir_fd() as fd:
                    gb.unlink_at(fd, idx.name)
                    gb.unlink_at(fd, idx.name + ".lock")
        self.transition(self.tree(cur), self.tree(head))
        self.move_head(cur, head, f"am: {len(commits)} patches")
        self.say(_("Applied {n} patches.", n=len(commits)))
        return 0

    # ----- rm and mv in the worktree -----

    def op_rm(self) -> int:
        return self.mirror("rm")

    def op_mv(self) -> int:
        if self.has("-n", "--dry-run"):
            return self.whole_p1()
        srcs = self.call.pos[:-1]
        for s in srcs:
            if any(folds_head(x) for x in pathlib.PurePosixPath(s).parts):
                raise gb.Answer(head_folder_text(s))
        return self.mirror("mv")

    def mirror(self, sub: str) -> int:
        """rm and mv (r3 open point 3): P2 runs git's own rm / mv on its copy of the index (a dirty file moves with its
        changes, and only git runs); P1 makes the same change to the next index with update-index --index-info; the
        check compares the two; the paths are checked first (control files, a folder named HEAD)."""
        dry = self.p1("-c", "core.quotepath=false", sub, "-n", *(["--cached"] if sub == "rm" else []),
                      *[a for a in self.call.args if a not in ("-q", "--quiet", "-f", "--force")], user=True,
                      cwd=self.ctx["cwd"])
        if dry.code:
            gb.send(self.conn, b"E", dry.err)
            return dry.code
        before = {p for (p, _s) in self.ls_index(None)}
        named = set()
        for line in dry.text.splitlines():
            m = re.match(r"(?:rm '(.*)'|Renaming (.*) to (.*))$", line.strip())
            if m:
                named |= {x for x in m.groups() if x}
        top_named = {str((self.ctx["cwd"] / p).relative_to(self.top)) if not (self.top / p).exists() and
                     (self.ctx["cwd"] / p).is_relative_to(self.top) else p for p in named}
        gone = {p for p in before if any(p == n or p.startswith(n + "/") for n in top_named)}
        if sub == "rm":
            self.precheck(before, before - gone, gone)
        else:
            self.precheck(set(), set(), gone | top_named)
        with self.b.worktree_lock(self.git_dir), self.locked() as lk, self.workdir() as wd:
            nxt = self.git_dir / self.lock_name
            cur = wd.put("index", lk.current or b"")
            i = self.ls_index(cur)
            r = self.git("p2", [sub, *self.call.args], index=cur, user=True, cwd=self.ctx["cwd"])
            self.echo(r.out)
            if r.err:
                gb.send(self.conn, b"E", r.err)
            if r.code:
                return r.code
            w = self.ls_index(cur)
            edits = {p for (p, _s) in set(i) ^ set(w)} | {p for k, v in w.items() if i.get(k) not in (None, v)
                                                         for p in (k[0],)}
            heads = [p for p in edits if (p, 0) in w and folds_head(p.rsplit("/", 1)[-1])]
            change = {p: w.get((p, 0)) for p in edits}
            self.ok(self.p1("update-index", "-z", "--index-info", index=nxt, stdin=index_info(change)), "update-index")
            j = self.ls_index(nxt)
            left = self.p2("ls-files", "-z", "-o", "--", *sorted(p for p in edits if (p, 0) not in w),
                           index=cur).lines() if any((p, 0) not in w for p in edits) else []
            if heads or j != w or left:
                self.force_paths(wd.put("orig", lk.current or b"", replace=True),
                                 {p: i.get((p, 0)) for p in edits})
                raise Fail(_("git {sub}: the worktree and the platform's index disagree after it ({path}); the files "
                             "were put back and the index didn't move", sub=sub,
                             path=(heads or left or sorted(edits) or ["?"])[0]))
            self.install(lk)
        self.p1("update-index", "-q", "--refresh")
        return 0

    # ----- another repo: retargeting, scratch places, bundles -----

    def retarget(self, git_dir, top, common=None, record=None) -> None:
        """This call goes on in another repo of the project's (one it just made, or a linked worktree)."""
        self.git_dir = pathlib.Path(os.path.realpath(git_dir))
        self.top = pathlib.Path(os.path.realpath(top)) if top else None
        self.common = pathlib.Path(os.path.realpath(common or git_dir))
        self.ctx = {**self.ctx, "git_dir": self.git_dir, "common": self.common, "top": self.top,
                    "record": record or self.ctx.get("record")}
        self.profiles.clear()

    def scratch_place(self, target: pathlib.Path) -> None:
        """A new repo or worktree is made only where this project alone writes (r1 S7): inside its own folders, in none
        of another sandboxed project's, and never in the temp area every sandboxed project writes."""
        self.place_ok(pathlib.Path(os.path.realpath(target.parent)) / target.name)

    def place_ok(self, real: pathlib.Path) -> None:
        """scratch_place's rules on a real path: checked once on the path as named, and again on the path the no-follow
        walk reached (real_of), so a folder above it swapped in between leads nowhere the rules refuse (slice b's
        review, 2)."""
        import isolation
        if isolation.in_system_tmp(real):
            raise gb.Answer(_("a repo in the temp area every sandboxed project writes isn't served (another project "
                              "could swap it between the platform's check and its git): make it in your run folder's "
                              "own temp folder, or in your own folders; nothing was run"))
        if any(x.casefold() == ".git" for x in real.parts):
            raise gb.Answer(_("{path} is inside a git dir; nothing was run", path=real))
        projects = self.b.projects()
        if self.b.claimant(real, projects) != self.ctx["project"]:
            raise gb.Answer(_("{path} isn't inside {project}'s own folders; nothing was run", path=real,
                              project=self.ctx["project"]))
        for other, odoc in projects.items():
            if other == self.ctx["project"] or (odoc.get("enforce") or {}).get("sandbox") is not True:
                continue
            if any(gb.within(real, r) for r in gb.project_roots({**odoc, "name": other})):
                raise gb.Answer(_("{path} is also inside {other}'s folders, which {other} writes; nothing was run",
                                  path=real, other=other))

    def root_of(self, path: pathlib.Path) -> pathlib.Path:
        roots = gb.project_roots(self.ctx["doc"])
        best = max((r for r in roots if gb.within(path, r)), key=lambda r: len(r.parts), default=None)
        if best is None:
            raise gb.Answer(_("{path} isn't inside {project}'s own folders; nothing was run", path=path,
                              project=self.ctx["project"]))
        return best

    @contextlib.contextmanager
    def bundled(self, src: str, refs: list[str]):
        """The source (a repo or a bundle file at a path) read under the project's own profile into a bundle that
        goes out on stdout into the private temp folder (r1 S3, r2: a fetch from a path can't run under P1)."""
        srcp = pathlib.Path(os.path.abspath(self.ctx["cwd"] / os.path.expanduser(src)))
        d = self.b.work()   # the broker's own folder in the private temp folder
        out = d / "src.bundle"
        try:
            with open(out, "wb") as fh:
                is_bundle = self.git("p2", ["bundle", "list-heads", str(srcp)], pin=False, cwd=self.ctx["cwd"]).code == 0
                if is_bundle:
                    r = self.git("own", ["/bin/cat", "--", str(srcp)], pin=False, cwd=self.ctx["cwd"], stdout_to=fh)
                else:
                    env = {"GIT_CEILING_DIRECTORIES": str(srcp.parent)}
                    probe = self.git("p2", ["rev-parse", "--git-dir"], pin=False, cwd=srcp, env=env)
                    if probe.code:
                        env = {"GIT_DIR": str(srcp)}
                    r = self.git("p2", ["bundle", "create", "-q", "-", *refs], pin=False, cwd=srcp, env=env,
                                 stdout_to=fh)
            if r.code:
                raise gb.Answer(_("{src} can't be read as a repo or a bundle from {project}'s sandbox ({why}); nothing "
                                  "was run", src=src, project=self.ctx["project"],
                                  why=r.err.decode("utf-8", errors="replace").strip()[-300:]), 128)
            yield out
        finally:
            import shutil
            shutil.rmtree(d, ignore_errors=True)

    def heads_of(self, bundle: pathlib.Path) -> dict[str, str]:
        r = self.ok(self.p1("bundle", "list-heads", str(bundle), readable=(str(bundle),)), "bundle list-heads")
        out = {}
        for line in r.text.splitlines():
            oid, _sp, ref = line.partition(" ")
            out[ref] = oid
        return out

    def fetch_bundle(self, bundle: pathlib.Path, specs: list[str], quiet: bool = True) -> Result:
        r = self.p1("fetch", *(["-q"] if quiet else []), "--no-write-fetch-head", str(bundle), *specs,
                    readable=(str(bundle),))
        return self.ok(r, "fetch")

    # ----- pull, fetch, clone from a path; init -----

    def op_pull_path(self) -> int:
        pos = list(self.call.pos)
        if len(pos) > 2:
            raise gb.Answer(_("pull from a path takes one branch; nothing was run"))
        src, branch = pos[0], (pos[1] if len(pos) > 1 else None)
        ref = branch if not branch or branch.startswith("refs/") else f"refs/heads/{branch}"
        _r, cur = self.head()
        with self.bundled(src, [ref or "HEAD"]) as bnd:
            heads = self.heads_of(bnd)
            oid = heads.get(ref or "HEAD") or next(iter(heads.values()), None)
            if not oid:
                raise gb.Answer(_("fatal: couldn't find remote ref {ref}; nothing was run", ref=ref or "HEAD"), 128)
            self.fetch_bundle(bnd, [ref or "HEAD"])
        return self.pull_into(oid, branch, src, cur)

    def pull_into(self, oid: str, branch: str | None, src: str, cur: str | None = None) -> int:
        """pull's second half, once the fetched commit is in the repo: a rebase onto it, or a merge of it."""
        if cur is None:
            _r, cur = self.head()
        rebase = self.has("-r") or self.opt("--rebase") not in (None, "false")
        if rebase:
            return self.rebase_commit(oid)
        if cur and not self.ancestor(cur, oid) and not self.ancestor(oid, cur) \
                and not self.has("--no-rebase", "--ff", "--no-ff", "--ff-only"):
            raise gb.Answer(_("fatal: Need to specify how to reconcile divergent branches (--rebase, --no-rebase or "
                              "--ff-only); nothing was run"), 128)
        what = f"branch '{branch}'" if branch else "HEAD"
        return self.merge_into(branch or "HEAD", oid, message=f"Merge {what} of {src}\n".encode())

    def op_fetch_path(self) -> int:
        pos = list(self.call.pos)
        src, specs = pos[0], pos[1:]
        cur_ref, _c = self.head()
        srcs = []
        for spec in specs:
            s, _colon, dst = spec.lstrip("+").partition(":")
            if dst and (not dst.startswith(("refs/heads/", "refs/tags/", "refs/remotes/")) or dst == cur_ref
                        or ".." in dst):
                raise gb.Answer(_("fetch into {ref} isn't served: only refs/heads/ (not the checked-out branch), "
                                  "refs/tags/ and refs/remotes/; nothing was run", ref=dst))
            srcs.append(s)
        refs = ["--branches", "--tags"] if any("*" in s for s in srcs) else (srcs or ["HEAD"])
        with self.bundled(src, refs) as bnd:
            args = ["fetch", *(["-q"] if self.has("-q", "--quiet") else []),
                    *(["--no-write-fetch-head"] if self.has("--no-write-fetch-head") else []),
                    *(["--no-tags"] if self.has("--no-tags") else []), str(bnd), *(specs or ["HEAD"])]
            r = self.p1(*args, readable=(str(bnd),))
        self.echo(r.out)
        if r.err:
            gb.send(self.conn, b"E", r.err.replace(os.fsencode(str(bnd)), os.fsencode(src)))
        return r.code

    def made_repo(self, target: pathlib.Path) -> pathlib.Path:
        """The repo made at target and this call retargeted to it; the new repo counted in the broker's running (by its
        place, before it is made) for the rest of the call, so scratch-remove waits for an init or a clone into it."""
        key = os.path.join(os.path.realpath(target.parent), target.name, ".git")
        self.held.enter_context(self.b.counting([key], self.sub))
        real = self.b.make_repo(self.ctx["project"], target, check=self.place_ok)
        rec = self.b.recorded(self.ctx["project"], real / ".git")
        if rec is None:
            raise Fail(_("the new repo wasn't recorded; nothing more was done"))
        self.retarget(real / ".git", real, record=rec)
        return real

    def op_init(self) -> int:
        pos = list(self.call.pos)
        if len(pos) > 1:
            raise gb.Answer(_("init takes one folder; nothing was run"))
        target = pathlib.Path(os.path.abspath(self.ctx["cwd"] / pos[0])) if pos else self.ctx["cwd"]
        self.scratch_place(target)
        real = self.made_repo(target)
        if (b := self.opt("-b", "--initial-branch")):
            self.ok(self.p1("symbolic-ref", "HEAD", self.branch_ref(b)), "symbolic-ref")
        if not self.has("-q", "--quiet"):
            self.echo(f"Initialized empty Git repository in {real}/.git/\n".encode())
        return 0

    def op_clone(self) -> int:
        pos = list(self.call.pos)
        if len(pos) > 2:
            raise gb.Answer(_("clone takes a source and a folder; nothing was run"))
        src = pos[0]
        name = pos[1] if len(pos) > 1 else os.path.basename(src.rstrip("/")).removesuffix(".git") or "repo"
        target = pathlib.Path(os.path.abspath(self.ctx["cwd"] / name))
        if os.path.lexists(target) and (not target.is_dir() or target.is_symlink() or any(target.iterdir())):
            raise gb.Answer(_("fatal: destination path '{name}' already exists and is not an empty directory; nothing "
                              "was run", name=name), 128)
        self.scratch_place(target)
        quiet = self.has("-q", "--quiet")
        if not quiet:
            self.say(_("Cloning into '{name}'...", name=name))
        with self.bundled(src, ["--branches", "--tags", "HEAD"]) as bnd:
            real = self.made_repo(target)
            heads = self.heads_of(bnd)
            specs = ["+refs/heads/*:refs/remotes/origin/*"] + ([] if self.has("--no-tags") else
                                                               ["+refs/tags/*:refs/tags/*"])
            self.fetch_bundle(bnd, specs)
        want = self.opt("-b", "--branch")
        branches = {r[len("refs/heads/"):]: o for r, o in heads.items() if r.startswith("refs/heads/")}
        if want:
            if want not in branches:
                raise Fail(_("fatal: Remote branch {name} not found; the repo was made at {path} without a checkout",
                             name=want, path=real), 128)
            branch = want
        else:
            hd = heads.get("HEAD")
            same = [b for b, o in branches.items() if o == hd]
            branch = next((b for b in ("main", "master") if b in same), same[0] if same else
                          next(iter(branches), None))
        if branch is None:
            self.say(_("warning: You appear to have cloned an empty repository."))
            return 0
        self.checkout_cloned(branch, branches[branch], src)
        return 0

    def checkout_cloned(self, branch: str, oid: str, src: str) -> None:
        """A new clone's branch made at oid, HEAD on it, and (unless --no-checkout) the worktree written."""
        self.update_refs([f"update refs/heads/{branch} {oid} {'0' * len(oid)}\n"], f"clone: from {src}")
        self.ok(self.p1("symbolic-ref", "HEAD", f"refs/heads/{branch}"), "symbolic-ref")
        if not self.has("-n", "--no-checkout"):
            self.transition(self.empty_tree(), self.tree(oid), mode="reset", before={})

    # ----- worktrees -----

    def admin_names(self) -> list[str]:
        fd = self.b.common_fd(self.ctx)
        try:
            try:
                wfd = os.open("worktrees", gb.DIRF, dir_fd=fd)
            except FileNotFoundError:
                return []
            try:
                return sorted(os.listdir(wfd))
            finally:
                os.close(wfd)
        finally:
            os.close(fd)

    def op_worktree_add(self) -> int:
        pos = list(self.call.pos)
        if not pos or len(pos) > 2:
            raise gb.Answer(_("worktree add takes a path and at most one commit; nothing was run"))
        target = pathlib.Path(os.path.abspath(self.ctx["cwd"] / pos[0]))
        if os.path.lexists(target):
            raise gb.Answer(_("fatal: '{path}' already exists; nothing was run", path=pos[0]), 128)
        self.scratch_place(target)
        commitish = pos[1] if len(pos) > 1 else None
        new = self.opt("-b") or self.opt("-B")
        creating = None
        bref = None
        if new:
            bref = self.branch_ref(new)
            oid = self.must(commitish or "HEAD")
            if bref in self.used_branches():
                raise gb.Answer(_("fatal: '{name}' is already used by another worktree; nothing was run", name=new), 128)
            if self.rev(bref) is not None and self.opt("-B") is None:
                raise gb.Answer(_("fatal: a branch named '{name}' already exists; nothing was run", name=new), 128)
            creating = (bref, oid, self.rev(bref))
        elif self.has("--detach") or (commitish and self.rev(f"refs/heads/{commitish}") is None):
            oid = self.must(commitish or "HEAD")
        elif commitish:
            bref, oid = f"refs/heads/{commitish}", self.must(f"refs/heads/{commitish}")
        else:
            bref = self.branch_ref(target.name)
            oid = self.must("HEAD")
            if self.rev(bref) is not None:
                raise gb.Answer(_("fatal: a branch named '{name}' already exists; nothing was run", name=target.name),
                                128)
            creating = (bref, oid, None)
        if bref and not creating and not self.has("-f", "--force"):
            used = self.p1("worktree", "list", "--porcelain").text
            if f"branch {bref}\n" in used + "\n":
                raise gb.Answer(_("fatal: '{name}' is already used by another worktree; nothing was run",
                                  name=bref[len("refs/heads/"):]), 128)
        self.check_tree(self.tree(oid))
        base = re.sub(r"[^A-Za-z0-9._-]", "-", target.name).lstrip(".-") or "wt"
        with self.b.worktree_lock(("admin", str(self.common))):
            taken = set(self.admin_names())
            admin = next(f"{base}{i or ''}" for i in range(0, 1000) if f"{base}{i or ''}" not in taken)
            real = self.make_worktree_dirs(target, admin, bref, oid)
        try:
            if creating:
                ref, o, prev = creating
                self.update_refs([f"update {ref} {o} {prev or '0' * 40}\n"], "branch: Created from HEAD")
            saved = (self.git_dir, self.top, self.common, self.ctx)
            self.retarget(self.common / "worktrees" / admin, real, common=self.common)
            if not self.has("--no-checkout"):
                self.transition(self.empty_tree(), self.tree(oid), mode="reset", before={})
        except BaseException:
            if "saved" in locals():
                self.git_dir, self.top, self.common, self.ctx = saved
                self.profiles.clear()
            self.drop_worktree(real, admin, quiet=True)
            if creating and creating[2] is None and self.rev(creating[0]) == creating[1]:
                self.p1("update-ref", "-d", creating[0], creating[1])
            raise
        self.say(_("Preparing worktree ({what})", what=f"new branch '{new or target.name}'" if creating else
                   (f"checking out '{bref[len('refs/heads/'):]}'" if bref else "detached HEAD")))
        return 0

    def make_worktree_dirs(self, target: pathlib.Path, admin: str, bref: str | None, oid: str) -> pathlib.Path:
        """The broker makes the worktree's folder and its gitfile through no-follow descriptors from the project's own
        folder, and the admin dir's HEAD, commondir and gitdir through the common dir's (r1 S2, S-a)."""
        real_target = pathlib.Path(os.path.realpath(target.parent)) / target.name
        root = self.root_of(real_target)
        parent = gb.open_below(root, real_target.relative_to(root).parts[:-1], create=True)
        try:
            self.place_ok(gb.real_of(parent) / real_target.name)
            os.mkdir(real_target.name, 0o755, dir_fd=parent)
            wfd = os.open(real_target.name, gb.DIRF, dir_fd=parent)
        finally:
            os.close(parent)
        try:
            real = gb.real_of(wfd)
            f = os.open(".git", LOCKF, 0o644, dir_fd=wfd)
            try:
                gb.write_fd(f, f"gitdir: {self.common}/worktrees/{admin}\n".encode())
            finally:
                os.close(f)
        finally:
            os.close(wfd)
        try:
            self.make_admin(admin, bref, oid, real)
        except BaseException:
            parent = gb.open_below(root, real_target.relative_to(root).parts[:-1])
            try:
                wfd = os.open(real_target.name, gb.DIRF, dir_fd=parent)
                try:
                    gb.unlink_at(wfd, ".git")
                finally:
                    os.close(wfd)
                os.rmdir(real_target.name, dir_fd=parent)
            except OSError:
                pass
            finally:
                os.close(parent)
            raise
        return real

    def make_admin(self, admin: str, bref: str | None, oid: str, real: pathlib.Path) -> None:
        cfd = self.b.common_fd(self.ctx)
        try:
            try:
                os.mkdir("worktrees", 0o755, dir_fd=cfd)
            except FileExistsError:
                pass
            wt = os.open("worktrees", gb.DIRF, dir_fd=cfd)
            try:
                os.mkdir(admin, 0o755, dir_fd=wt)
                afd = os.open(admin, gb.DIRF, dir_fd=wt)
            finally:
                os.close(wt)
            try:
                for name, data in (("HEAD", f"ref: {bref}\n" if bref else f"{oid}\n"), ("commondir", "../..\n"),
                                   ("gitdir", f"{real}/.git\n")):
                    f = os.open(name, LOCKF, 0o644, dir_fd=afd)
                    try:
                        gb.write_fd(f, data.encode())
                    finally:
                        os.close(f)
            finally:
                os.close(afd)
        finally:
            os.close(cfd)

    def linked(self, target: pathlib.Path) -> tuple[pathlib.Path, str]:
        """(the worktree's real path, its admin dir's name), when its gitfile and its admin dir's gitdir name each other
        exactly, read through descriptors."""
        real = pathlib.Path(os.path.realpath(target))
        root = self.root_of(real)
        try:
            fd = gb.open_below(root, real.relative_to(root).parts)
        except OSError:
            raise gb.Answer(_("fatal: '{path}' is not a working tree; nothing was run", path=target), 128) from None
        try:
            data = gb.read_at(fd, ".git", 4096) or b""
        except OSError:
            data = b""
        finally:
            os.close(fd)
        m = re.fullmatch(rb"gitdir: (.+)\n?", data)
        admin_dir = pathlib.Path(os.fsdecode(m.group(1))) if m else None
        if not admin_dir or admin_dir.parent != self.common / "worktrees":
            raise gb.Answer(_("fatal: '{path}' is not a linked working tree of this repo; nothing was run",
                              path=target), 128)
        admin = admin_dir.name
        back = self.read_admin(admin, "gitdir")
        if back is None or back.decode().strip() != f"{real}/.git":
            raise gb.Answer(_("fatal: '{path}''s admin dir doesn't name it back; nothing was run", path=target), 128)
        return real, admin

    def admin_fd(self, *parts: str) -> int:
        """A folder below the common dir (worktrees/, an admin dir), walked from its checked descriptor without
        following a link (FileNotFoundError when it isn't there)."""
        fd = self.b.common_fd(self.ctx)
        try:
            for part in parts:
                nfd = os.open(part, gb.DIRF, dir_fd=fd)
                os.close(fd)
                fd = nfd
        except BaseException:
            os.close(fd)
            raise
        return fd

    def read_admin(self, admin: str, name: str) -> bytes | None:
        try:
            afd = self.admin_fd("worktrees", admin)
        except (FileNotFoundError, NotADirectoryError, OSError):
            return None
        try:
            return gb.read_at(afd, name, 4096)
        finally:
            os.close(afd)

    def op_worktree_remove(self) -> int:
        if len(self.call.pos) != 1:
            raise gb.Answer(_("worktree remove takes one path; nothing was run"))
        real, admin = self.linked(pathlib.Path(os.path.abspath(self.ctx["cwd"] / self.call.pos[0])))
        if self.read_admin(admin, "locked") is not None:
            raise gb.Answer(_("fatal: the worktree is locked; nothing was run"), 128)
        if not self.has("-f", "--force"):
            r = self.p1("status", "--porcelain", "-z", "--untracked-files=normal",
                        git_dir=self.common / "worktrees" / admin, top=real)
            if r.code or r.out:
                raise gb.Answer(_("fatal: '{path}' contains modified or untracked files, use --force to delete it; "
                                  "nothing was run", path=self.call.pos[0]), 128)
        self.drop_worktree(real, admin)
        return 0

    def drop_worktree(self, real: pathlib.Path, admin: str, quiet: bool = False) -> None:
        """The worktree's files removed as the project, under its own profile (as session_worktree.drop's removal job);
        only when nothing but the gitfile is left does the broker remove it, the folder, and the admin dir."""
        script = ("import os, shutil, sys\nos.chdir(sys.argv[1])\nfor n in os.listdir('.'):\n"
                  "    if n == '.git':\n        continue\n"
                  "    shutil.rmtree(n) if os.path.isdir(n) and not os.path.islink(n) else os.unlink(n)\n")
        r = self.git("own", [sys.executable, "-I", "-c", script, str(real)], pin=False, cwd=self.ctx["cwd"])
        root = self.root_of(real)
        parent = gb.open_below(root, real.relative_to(root).parts[:-1])
        try:
            wfd = os.open(real.name, gb.DIRF, dir_fd=parent)
            try:
                left = sorted(set(os.listdir(wfd)) - {".git"})
                if left or r.code:
                    if quiet:
                        return
                    raise Fail(_("the worktree's files couldn't all be removed ({path} is left); git's files for it "
                                 "were kept", path=left[0] if left else real))
                st = os.stat(".git", dir_fd=wfd, follow_symlinks=False)
                if stat.S_ISREG(st.st_mode):
                    os.unlink(".git", dir_fd=wfd)
            finally:
                os.close(wfd)
            os.rmdir(real.name, dir_fd=parent)
        finally:
            os.close(parent)
        self.drop_admin(admin)

    def drop_admin(self, admin: str) -> None:
        try:
            wt = self.admin_fd("worktrees")
        except FileNotFoundError:
            return
        try:
            try:
                afd = os.open(admin, gb.DIRF, dir_fd=wt)
            except FileNotFoundError:
                return
            try:
                _clear(afd)
            finally:
                os.close(afd)
            os.rmdir(admin, dir_fd=wt)
        finally:
            os.close(wt)

    def op_worktree_prune(self) -> int:
        """Admin dirs whose worktree is gone: only one whose gitdir names a path inside the project's own folders where
        nothing is left (git's own rule, without its expiry); one outside them (the owner's own), a locked one, or one
        that can't be read is kept (slice b's review, 3). Under the same lock as worktree add."""
        dry = self.has("-n", "--dry-run")
        verbose = dry or self.has("-v", "--verbose")
        roots = gb.project_roots(self.ctx["doc"])
        with self.b.worktree_lock(("admin", str(self.common))):
            for admin in self.admin_names():
                if self.read_admin(admin, "locked") is not None:
                    continue
                gitdir = (self.read_admin(admin, "gitdir") or b"").decode("utf-8", errors="replace").strip()
                if not gitdir.endswith("/.git") or not os.path.isabs(gitdir):
                    continue
                where = pathlib.Path(gitdir[:-len("/.git")])
                if not any(gb.within(where, r) for r in roots) or os.path.lexists(gitdir) or os.path.lexists(where):
                    continue
                if verbose:
                    self.say(_("Removing worktrees/{name}: gitdir file points to non-existent location", name=admin))
                if not dry:
                    self.drop_admin(admin)
        return 0

    # ----- by name, whole under P1 -----

    def ref_ok(self, ref: str, symbolic_target: bool = False) -> None:
        """S1: only refs/heads/, refs/tags/ and refs/notes/ (HEAD → refs/heads/… for symbolic-ref)."""
        if not ref.startswith(("refs/heads/", "refs/tags/", "refs/notes/")) or ".." in ref or ref.endswith("/"):
            raise gb.Answer(git_allow.message(git_allow.Call(git_allow.REFUSED, reason=_(
                "{ref}: only refs/heads/, refs/tags/ and refs/notes/ are written by name (root refs, pseudo-refs and "
                "refs/replace/ change what the owner's git sees)", ref=ref))))
        if symbolic_target and not ref.startswith("refs/heads/"):
            raise gb.Answer(git_allow.message(git_allow.Call(git_allow.REFUSED, reason=_(
                "HEAD points only at a branch (refs/heads/…)"))))

    def commit_ok(self, value: str) -> None:
        """B2 on a branch about to be written by name: its commit's tree (a tag or a note isn't checked out)."""
        if value and set(value) - set("0") and (oid := self.rev(value)) is not None:
            self.check_tree(self.tree(oid))

    def op_update_ref(self) -> int:
        if self.has("--stdin"):
            if self.has("-z"):
                raise gb.Answer(git_allow.message(git_allow.Call(git_allow.REFUSED, reason=_(
                    "update-ref --stdin takes lines here, not -z"))))
            data = self.stdin or b""
            for rec in data.split(b"\n"):
                words = rec.decode("utf-8", errors="replace").split(" ")
                verb = words[0].strip()
                if verb in ("", "start", "prepare", "commit", "abort", "option"):
                    continue
                if verb not in ("update", "create", "delete", "verify") or len(words) < 2:
                    raise gb.Answer(git_allow.message(git_allow.Call(git_allow.REFUSED, reason=_(
                        "update-ref --stdin: only update, create, delete and verify lines"))))
                self.ref_ok(words[1].strip())
                if verb in ("update", "create") and len(words) > 2 and words[1].startswith("refs/heads/"):
                    self.commit_ok(words[2].strip())
            return self.whole_p1(user_stdin=True)
        if not self.call.pos:
            raise gb.Answer(_("update-ref needs a ref; nothing was run"))
        self.ref_ok(self.call.pos[0])
        if not self.has("-d") and self.call.pos[0].startswith("refs/heads/") and len(self.call.pos) > 1:
            self.commit_ok(self.call.pos[1])
        if self.call.pos[0].startswith("refs/heads/") and self.call.pos[0] in self.used_branches():
            raise gb.Answer(_("fatal: '{name}' is checked out in a worktree: move it there; nothing was run",
                              name=self.call.pos[0][len("refs/heads/"):]), 128)
        return self.whole_p1()

    def op_symbolic_ref(self) -> int:
        pos = self.call.pos
        if len(pos) == 1:
            return self.whole_p1()
        if len(pos) != 2 or pos[0] != "HEAD":
            raise gb.Answer(git_allow.message(git_allow.Call(git_allow.REFUSED, reason=_(
                "symbolic-ref writes only HEAD"))))
        self.ref_ok(pos[1], symbolic_target=True)
        return self.whole_p1()

    def op_tag(self) -> int:
        for p in self.call.pos[:1]:
            if not self.has("-d", "--delete"):
                self.branch_ref(p)
        return self.whole_p1(user_stdin=True)

    def op_write_tree(self) -> int:
        self.b.check_index(self.ctx)
        return self.whole_p1()

    def op_update_index(self) -> int:
        return self.index_op(user_stdin=True)

    def op_read_tree(self) -> int:
        return self.index_op()

    def index_op(self, user_stdin: bool = False) -> int:
        """update-index and read-tree without -u: under P1 on the lock (a copy of the index), checked (B2, no gitlink),
        and only then renamed into place."""
        with self.locked() as lk:
            nxt = self.git_dir / self.lock_name
            r = self.git("p1", [self.call.sub, *self.call.args], index=nxt, user=True, cwd=self.ctx["cwd"],
                         stdin=self.stdin if user_stdin else None)
            self.echo(r.out)
            if r.err:
                gb.send(self.conn, b"E", r.err)
            if r.code:
                return r.code
            if self.has("-n", "--dry-run"):
                return 0
            heads, links = self.b.bad_entries(self.read_lock(lk), self.ctx)
            if heads or links:
                self.say(_("a tracked path named HEAD or a submodule entry can't enter the index through the platform "
                           "({path}); the index is unchanged", path=(heads or links)[0]))
                return gb.NOT_RUN
            self.install(lk)
        return 0

    def op_branch(self) -> int:
        pos = list(self.call.pos)
        ref, cur = self.head()
        if self.has("-d", "-D", "--delete"):
            return self.branch_delete(pos, ref)
        if self.has("-m", "-M", "--move"):
            return self.branch_move(pos, ref)
        if (up := self.opt("-u", "--set-upstream-to")) is not None:
            name = pos[0] if pos else (ref or "").removeprefix("refs/heads/")
            edits = self.upstream_edits(name, up)
            self.config(edits)
            return 0
        if self.has("--unset-upstream"):
            name = pos[0] if pos else (ref or "").removeprefix("refs/heads/")
            have = {k.lower() for k, _v in self.config_pairs()}
            self.config([["--unset", f"branch.{name}.{k}"] for k in ("remote", "merge")
                         if f"branch.{name}.{k}".lower() in have])
            return 0
        if not pos or len(pos) > 2:
            raise gb.Answer(_("branch takes a name and at most a start point; nothing was run"))
        bref = self.branch_ref(pos[0])
        start = pos[1] if len(pos) > 1 else "HEAD"
        oid = self.must(start)
        prev = self.rev(bref)
        if prev is not None and not self.has("-f", "--force"):
            raise gb.Answer(_("fatal: a branch named '{name}' already exists; nothing was run", name=pos[0]), 128)
        if prev is not None and (bref == ref or bref in self.used_branches()):
            raise gb.Answer(_("fatal: cannot force update the branch '{name}' used by this worktree; nothing was run",
                              name=pos[0]), 128)
        self.commit_ok(oid)
        edits = self.upstream_edits(pos[0], start) if self.has("-t", "--track") else []
        self.config_ok(edits)
        self.update_refs([f"update {bref} {oid} {prev or '0' * 40}\n"], f"branch: Created from {start}")
        if edits:
            self.config(edits)
        return 0

    def used_branches(self) -> set[str]:
        """The branches checked out in any worktree of this repo (git refuses to force, delete or rename those)."""
        r = self.p1("worktree", "list", "--porcelain")
        return {line[len("branch "):] for line in r.text.splitlines() if line.startswith("branch ")}

    def config_pairs(self) -> list:
        fd = self.b.common_fd(self.ctx)
        try:
            return self.b._pairs_of(fd)
        finally:
            os.close(fd)

    def upstream_edits(self, name: str, up: str) -> list[list[str]]:
        full = self.p1("rev-parse", "--symbolic-full-name", up).text.strip()
        m = re.fullmatch(r"refs/remotes/([^/]+)/(.+)", full)
        if m:
            return [[f"branch.{name}.remote", m.group(1)], [f"branch.{name}.merge", f"refs/heads/{m.group(2)}"]]
        if full.startswith("refs/heads/"):
            return [[f"branch.{name}.remote", "."], [f"branch.{name}.merge", full]]
        raise gb.Answer(_("fatal: the upstream {up} isn't a branch; nothing was run", up=up), 128)

    def branch_delete(self, names: list[str], ref: str | None) -> int:
        remote = self.has("-r", "--remotes")
        force = self.has("-D") or self.has("-f", "--force")
        _r, cur = self.head()
        pairs = {k.lower() for k, _v in self.config_pairs()}
        for name in names:
            full = f"refs/remotes/{name}" if remote else self.branch_ref(name)
            oid = self.rev(full)
            if oid is None:
                raise gb.Answer(_("error: branch '{name}' not found; nothing was run", name=name), 1)
            if full == ref or (not remote and full in self.used_branches()):
                raise gb.Answer(_("error: cannot delete branch '{name}' used by this worktree; nothing was run",
                                  name=name), 1)
            if not remote and not force and cur and not self.ancestor(oid, cur):
                raise gb.Answer(_("error: the branch '{name}' is not fully merged (use -D); nothing was run",
                                  name=name), 1)
            self.update_refs([f"delete {full} {oid}\n"], "branch: deleted")
            if not remote and any(k.startswith(f"branch.{name.lower()}.") for k in pairs):
                self.config([["--remove-section", f"branch.{name}"]])
            self.say(_("Deleted branch {name} (was {oid}).", name=name, oid=oid[:7]))
        return 0

    def branch_move(self, pos: list[str], ref: str | None) -> int:
        if len(pos) == 1:
            old, new = (ref or "").removeprefix("refs/heads/"), pos[0]
        elif len(pos) == 2:
            old, new = pos
        else:
            raise gb.Answer(_("branch -m takes the old and the new name; nothing was run"))
        oref, nref = self.branch_ref(old), self.branch_ref(new)
        oid = self.rev(oref)
        if oid is None:
            raise gb.Answer(_("error: branch '{name}' not found; nothing was run", name=old), 1)
        prev = self.rev(nref)
        if oref != ref and oref in self.used_branches() or nref in self.used_branches():
            raise gb.Answer(_("fatal: '{name}' is checked out in a worktree: move it there; nothing was run",
                              name=old if oref in self.used_branches() else new), 128)
        if prev is not None and not self.has("-M"):
            raise gb.Answer(_("fatal: a branch named '{name}' already exists; nothing was run", name=new), 128)
        self.update_refs([f"update {nref} {oid} {prev or '0' * 40}\n", f"delete {oref} {oid}\n"],
                         f"Branch: renamed {oref} to {nref}")
        if ref == oref:
            self.ok(self.p1("symbolic-ref", "-m", f"Branch: renamed {oref} to {nref}", "HEAD", nref), "symbolic-ref")
        pairs = {k.lower() for k, _v in self.config_pairs()}
        if any(k.startswith(f"branch.{old.lower()}.") for k in pairs):
            self.config([["--rename-section", f"branch.{old}", f"branch.{new}"]])
        return 0
