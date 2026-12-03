"""The git broker's hooks (docs/design/git-broker.md, "Step 3 build list"): the platform's commit checks, run by the
broker for a commit git makes under P1 (the git-dir writer), instead of from the project's .git/hooks.

The forwarder (bin/git-hook-forwarder.c) is the one program git runs for a hook: the exec guard lets no interpreter run
(measured, M1), so it is compiled, here, when the broker starts. Nothing the build reads is a project's to write: clang
by absolute path from `xcode-select -p` (never through xcrun, whose lookup cache is in the user's temp folder, which
sandboxed projects write), the SDK named, no modules, `env -i` with TMPDIR and HOME in the broker's private temp folder.
One copy per served hook name (the guard matches the path exec'd, not the inode) in <shared>/git-broker/hooks/, rebuilt
when the source or the toolchain changes. Repos that get no hooks (scratch repos, staging repos) are given
<shared>/git-broker/no-hooks/, an empty folder.

A commit the broker serves hands git a pipe pair, named in HOOK_FORWARDER_FDS ("<write>,<read>"); the forwarder writes
one request (a 4-byte big-endian length, then NUL-terminated fields: the hook's name, "1"/"0" whether GIT_INDEX_FILE is
set, its value, the hook's arguments) and reads one verdict byte. Gate answers it:
  pre-commit   the in-flight index (`<GIT_DIR>/index`, `index.lock` or `next-index-<digits>.lock`, read through the git
               dir's descriptor, never a path) checked for B2 and gitlinks; then gate strict (no commit on main or
               master; MERGE_GATE from a request is never honoured); then commit_gate (the main checkout's test-runner
               with --index-stdin --project, the index's bytes on its stdin, its output to the caller, its exit code
               the verdict; stopped with its process group when the caller goes away)
  commit-msg   `<GIT_DIR>/COMMIT_EDITMSG`, read the same way; commits: conventional runs commit_title.py --file on a
               copy in the private temp folder
  prepare-commit-msg, post-commit   nothing of the platform's
Every other request is refused. Where the registry entry names `git_hooks` (step 3 slice 2), the project's own hook of
that name runs too, inside the project's sandbox (bin/project-hook.py through isolation.wrap: the in-flight index and
the message as copies in the project's own folder, never a path of the broker's), before the platform's checks for
the same name: pre-commit's are read after it, commit-msg's title check reads the message as the project's hook left
it. A message the project's hook changed is written back into COMMIT_EDITMSG through the git dir's descriptor (a
regular file with one link, ours, opened without following a link or blocking). post-commit's verdict is ignored, as
git ignores it. What the checks are for: the same as today's hooks, advisory against the project's own
processes (commit --no-verify skips them, here as outside); the broker adds that none of the project's code runs with
git-dir write and that the hooks that run are the platform's.

  build(etc, private_tmp) → [hook paths]          the served hooks, built or reused; raises Unavailable
  no_hooks(etc) → Path                     the empty hooks folder
  parse(payload) → (name, index, args)     one request; raises ValueError
  Gate(broker, conn, ctx, call)            .answer(payload) → verdict byte; .seen (hook names asked)
"""
from __future__ import annotations

import hashlib
import os
import pathlib
import re
import selectors
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time

BIN = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(BIN))
import hubconf  # noqa: E402
import i18n  # noqa: E402
import names  # noqa: E402

_ = i18n.domain(__file__)

SOURCE = BIN / "git-hook-forwarder.c"
SERVED = ("pre-commit", "prepare-commit-msg", "commit-msg", "post-commit")   # in the order git runs them
ARITY = {"pre-commit": (0, 0), "prepare-commit-msg": (1, 3), "commit-msg": (1, 1), "post-commit": (0, 0)}
FDS_VAR = "HOOK_FORWARDER_FDS"   # fixed: the C program reads it (no brand in it: the platform's name may change)
REQUEST_MAX = 4096 * 11 + 16      # the forwarder's own cap (MAX_REQUEST)
PASS, FAIL = 0, 1
INDEX_NAME = re.compile(r"index|index\.lock|next-index-[0-9]{1,10}\.lock")
MESSAGE_NAME = "COMMIT_EDITMSG"
GATE_TIMEOUT = 60 + 1800 + 10 + 300   # the runner's worst case: its slot wait, its limit, its grace, the export
GATE_GRACE = 10 + 5               # the runner's own stop (test-runner.GRACE) before the group is killed
STATUS_MAX = (1 << 20) + 64        # project-hook.py's status frame: the message's cap and its framing
KEEPALIVE_S = 5                   # how often a silent check tells whether the caller is still there
_BUILT: dict[str, bytes] = {}     # this process's builds, by key (a test suite starts many brokers)


class Unavailable(Exception):
    """The forwarder can't be built here: the broker doesn't start (doctor says why)."""


def toolchain() -> tuple[str, str]:
    """(clang, SDK) by absolute path under the developer folder xcode-select names (the owner's setting, read from
    /var/db; never xcrun's cache)."""
    try:
        r = subprocess.run(["/usr/bin/xcode-select", "-p"], capture_output=True, text=True, timeout=20,
                           env={"PATH": "/usr/bin:/bin"}, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Unavailable(_("the Command Line Tools aren't found ({why})", why=e)) from None
    dev = pathlib.Path(r.stdout.strip()) if r.returncode == 0 and r.stdout.strip() else None
    if dev is None:
        raise Unavailable(_("the Command Line Tools aren't installed (xcode-select -p names none)"))
    clang = next((c for c in (dev / "Toolchains/XcodeDefault.xctoolchain/usr/bin/clang", dev / "usr/bin/clang")
                  if os.access(c, os.X_OK)), None)
    sdk = next((s for s in (dev / "Platforms/MacOSX.platform/Developer/SDKs/MacOSX.sdk", dev / "SDKs/MacOSX.sdk")
                if s.is_dir()), None)
    if clang is None or sdk is None:
        raise Unavailable(_("no C compiler or macOS SDK under {dev}", dev=dev))
    return os.path.realpath(clang), os.path.realpath(sdk)


def no_hooks(etc: pathlib.Path) -> pathlib.Path:
    d = etc / "no-hooks"
    d.mkdir(parents=True, exist_ok=True)
    for p in d.iterdir():   # empty, whatever was put there
        p.unlink() if not p.is_dir() or p.is_symlink() else shutil.rmtree(p)
    return d


GUARD_SOURCE = BIN / "git-ref-guard.c"
GUARD_HOOK = "reference-transaction"


def _compile(source: bytes, name: str, clang: str, sdk: str, private_tmp) -> bytes:
    """One C program built in a folder of private_tmp() (the broker's private temp folder), its binary's bytes."""
    work = pathlib.Path(tempfile.mkdtemp(prefix=f"{name}-", dir=private_tmp()))
    try:
        (work / "tmp").mkdir()
        src = work / f"{name}.c"
        src.write_bytes(source)
        out = work / name
        r = subprocess.run([clang, "-isysroot", sdk, "-fno-modules", "-std=c11", "-O2", "-Wall", "-Wextra",
                            "-Werror", "-o", str(out), str(src)], cwd=str(work), capture_output=True, text=True,
                           timeout=120, stdin=subprocess.DEVNULL,
                           env={"PATH": "/usr/bin:/bin", "HOME": str(work), "TMPDIR": str(work / "tmp") + "/",
                                "LANG": "C"})
        if r.returncode != 0 or not out.is_file():
            raise Unavailable(_("the hook forwarder didn't build: {why}",
                                why=(r.stderr.strip().splitlines() or [f"exit {r.returncode}"])[-1]))
        return out.read_bytes()
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _place(folder: pathlib.Path, files: dict[str, bytes], key: str) -> list[pathlib.Path]:
    """folder holding exactly these executables (and its marker), each renamed into place."""
    folder.mkdir(parents=True, exist_ok=True)
    marker = folder / ".built"
    paths = [folder / n for n in files]
    if marker.is_file() and marker.read_text() == key and all(p.is_file() and not p.is_symlink() for p in paths) \
            and {p.name for p in folder.iterdir()} == {*files, ".built"}:
        return paths
    for p in folder.iterdir():
        if p.name not in (*files, ".built"):
            p.unlink() if not p.is_dir() or p.is_symlink() else shutil.rmtree(p)
    for p in paths:
        new = p.with_name("." + p.name + ".new")
        new.unlink(missing_ok=True)
        fd = os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o755)
        with os.fdopen(fd, "wb") as f:
            f.write(files[p.name])
        os.replace(new, p)
    marker.write_text(key)
    return paths


def build(etc: pathlib.Path, private_tmp) -> list[str]:
    """etc/hooks: the served hooks, each a copy of the forwarder, and the ref guard as reference-transaction; etc/guard:
    the ref guard alone (git-broker.md, slice 5d). Reused when built from these sources with this toolchain."""
    clang, sdk = toolchain()
    source, guard_source = SOURCE.read_bytes(), GUARD_SOURCE.read_bytes()
    key = hashlib.sha256(b"\0".join([source, guard_source, clang.encode(), sdk.encode()])).hexdigest()
    binaries = _BUILT.get(key)
    if binaries is None and not all((etc / d / ".built").is_file() and (etc / d / ".built").read_text() == key
                                    for d in ("hooks", "guard")):
        binaries = _BUILT[key] = (_compile(source, "forwarder", clang, sdk, private_tmp),
                                  _compile(guard_source, "ref-guard", clang, sdk, private_tmp))
    if binaries is None:   # both folders built from these: read back for _place's check only
        binaries = ((etc / "hooks" / SERVED[0]).read_bytes(), (etc / "guard" / GUARD_HOOK).read_bytes())
    forwarder, guard = binaries
    paths = _place(etc / "hooks", {**{n: forwarder for n in SERVED}, GUARD_HOOK: guard}, key)
    paths += _place(etc / "guard", {GUARD_HOOK: guard}, key)
    return [os.path.realpath(p) for p in paths]


def frame(data: bytes | None) -> bytes:
    """One of project-hook.py's input frames: 1 or 0 (present), a 4-byte big-endian length, the bytes."""
    return b"\0\0\0\0\0" if data is None else b"\1" + struct.pack(">I", len(data)) + data


def parse_status(data: bytes) -> tuple[int, bytes | None] | None:
    """project-hook.py's status frame: (the hook's exit code, the message as it left it); None when there is none whole
    (the hook couldn't be run)."""
    if len(data) < 10 or data[:1] != b"S" or data[5] not in (0, 1):
        return None
    code = struct.unpack(">i", data[1:5])[0]
    n = struct.unpack(">I", data[6:10])[0]
    if len(data) != 10 + n or (data[5] == 0 and n):
        return None
    return code, (data[10:] if data[5] == 1 else None)


def parse(payload: bytes) -> tuple[str, str | None, list[str]]:
    fields = payload.split(b"\0")
    if len(fields) < 4 or fields[-1] != b"" or fields[1] not in (b"0", b"1"):
        raise ValueError("malformed")
    try:
        text = [f.decode("utf-8") for f in fields[:-1]]
    except UnicodeDecodeError:
        raise ValueError("not UTF-8") from None
    return text[0], (text[2] if text[1] == "1" else None), text[3:]


class Gate:
    """Answers one served commit's hook requests (Broker.run calls answer for each, its timeout paused meanwhile)."""

    def __init__(self, broker, conn, ctx: dict, call):
        self.b, self.conn, self.ctx, self.call = broker, conn, ctx, call
        self.seen: list[str] = []
        self.made: tuple[str | None, str | None] | None = None   # (HEAD's branch, HEAD) when post-commit ran
        self.broken = False   # a request over the limit: the pipe is no longer read
        self.gd = str(ctx["git_dir"])
        self.doc = ctx["doc"]

    def say(self, text: str) -> None:
        import git_broker
        try:
            git_broker.send(self.conn, b"E", (text.rstrip("\n") + "\n").encode())
        except OSError:
            pass

    def refuse(self, text: str) -> int:
        self.say(text)
        return FAIL

    def answer(self, payload: bytes) -> int:
        try:
            name, index, args = parse(payload)
        except ValueError:
            return self.refuse(_("git: a hook's request couldn't be read; the commit is refused"))
        self.seen.append(name)
        if name not in SERVED or not ARITY[name][0] <= len(args) <= ARITY[name][1]:
            return self.refuse(_("git: the hook {hook} isn't one the platform serves; the commit is refused",
                                 hook=name))
        # the call's slot is given back while the check runs: the gate's tests may call the broker themselves
        import git_broker
        sem = self.b.slot(self.ctx["project"])
        sem.release()
        try:
            if name == "pre-commit":
                return self.pre_commit(index)
            if name == "commit-msg":
                return self.commit_msg(index, args)
            if name == "prepare-commit-msg":
                return self.prepare_commit_msg(index, args)
            return self.post_commit(index)
        except git_broker.Answer as e:   # the git dir replaced meanwhile, say: refused, and git stopped by its hook
            return self.refuse(str(e))
        finally:
            sem.acquire()

    def read(self, path: str | None, ok, cap: int) -> bytes | None:
        """A file the hook named, only as <GIT_DIR>/<an accepted name>, read through the git dir's descriptor."""
        import git_broker
        if not path or os.path.dirname(path) != self.gd or not ok(os.path.basename(path)):
            return None
        fd = self.b.git_dir_fd(self.ctx)
        try:
            return git_broker.read_at(fd, os.path.basename(path), cap)
        except OSError:
            return None
        finally:
            os.close(fd)

    def branch(self) -> str | None:
        import git_broker
        fd = self.b.git_dir_fd(self.ctx)
        try:
            head = git_broker.read_at(fd, "HEAD", 4096) or b""
        except OSError:
            head = b""
        finally:
            os.close(fd)
        m = re.match(rb"ref: refs/heads/(\S+)\s*$", head)
        return m.group(1).decode("utf-8", errors="replace") if m else None

    def pre_commit(self, index: str | None) -> int:
        import git_broker
        if self.project_hook("pre-commit", index, []) != PASS:
            return FAIL
        data = self.read(index, lambda n: INDEX_NAME.fullmatch(n) is not None, git_broker.INDEX_CAP)
        if data is None:
            return self.refuse(_("git: the index the commit is written from isn't in this repo's git dir; the commit "
                                 "is refused"))
        try:
            heads, links = self.b.bad_entries(data, self.ctx)
        except git_broker.Answer:
            return self.refuse(_("git: the index the commit is written from can't be checked; the commit is refused"))
        if heads:
            return self.refuse(_("a tracked path named HEAD can't be committed through the platform ({path}): a file "
                                 "of that name is a git-dir shape; the commit is refused", path=heads[0]))
        if links:
            return self.refuse(_("a submodule entry can't be committed through the platform ({path}): submodules "
                                 "aren't served (the owner's decision); the commit is refused", path=links[0]))
        branch = self.branch()
        if self.doc.get("gate") == "strict" and branch in ("main", "master"):
            return self.refuse(_("This project has the merge gate on (gate: strict): no direct commits to {branch}. "
                                 "Work in your own worktree/branch and finish with {cli} merge-branch.", branch=branch,
                                 cli=names.current("cli")))
        if self.doc.get("commit_gate") is True:
            return self.tests(data, "merge" if branch in ("main", "master") else "commit")
        return PASS

    def prepare_commit_msg(self, index: str | None, args: list[str]) -> int:
        return self.project_hook("prepare-commit-msg", index, args)

    def post_commit(self, index: str | None) -> int:
        if self.made is None:
            self.made = self.b.head_of(self.ctx)   # before the project's hook: the commit git just made
        self.project_hook("post-commit", index, [])   # the commit is made: git ignores the verdict, and so do we
        return PASS

    def commit_msg(self, index: str | None, args: list[str]) -> int:
        import git_broker
        if self.project_hook("commit-msg", index, args) != PASS:
            return FAIL
        path = args[0]
        data = self.read(path, lambda n: n == MESSAGE_NAME, git_broker.MESSAGE_CAP)
        if data is None:
            return self.refuse(_("git: the commit message isn't in this repo's git dir; the commit is refused"))
        if self.doc.get("commits") != "conventional":
            return PASS
        private_tmp = self.b.tmp
        work = pathlib.Path(tempfile.mkdtemp(prefix="commit-msg-", dir=private_tmp()))
        try:
            (work / MESSAGE_NAME).write_bytes(data)
            # its cwd is no repo: commit_title's check for the platform's own repo answers no (a switched-on project is
            # sandboxed, never the platform)
            return self.child([*hubconf.launch(BIN / "commit_title.py"), "--file", str(work / MESSAGE_NAME)], work,
                              None, 60)
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def project_hook(self, name: str, index: str | None, args: list[str]) -> int:
        """The project's own hook of this name (registry git_hooks), inside its sandbox: PASS when there is none. The
        message hooks' first argument is the message, sent as a copy and written back when the hook changed it."""
        import git_broker
        folder = self.doc.get("git_hooks")
        if not folder:
            return PASS
        after_commit = name == "post-commit"
        # git's own in-flight index, as git names it (<GIT_DIR>/<name>, M4): read in place by the hook (M7a); its tools'
        # writes to it are served in pre-commit's window (git-broker.md step 3 slice 3)
        idx = index if index and os.path.dirname(index) == self.gd and INDEX_NAME.fullmatch(os.path.basename(index)) \
            else None
        message = None
        if name in ("prepare-commit-msg", "commit-msg"):
            message = self.read(args[0], lambda n: n == MESSAGE_NAME, git_broker.MESSAGE_CAP)
            if message is None:
                return self.refuse(_("git: the commit message isn't in this repo's git dir; the commit is refused"))
        import registry
        ws = str(registry.dirs(self.doc).get("workspace") or "")
        argv = [*hubconf.launch(BIN / "project-hook.py"), "--hook", name, "--folder", folder, "--workspace", ws,
                "--top", str(self.ctx["top"]), "--message-at", "0" if message is not None else "-1",
                *(["--index-file", idx] if idx else []), "--", *args]
        status = bytearray()
        try:
            wrapped, env = self.sandboxed(argv)
        except Exception as e:   # noqa: BLE001 - whatever stops the wrapping, the hook isn't run (and nothing passes)
            wrapped = None
            self.say(str(e))
        window = name == "pre-commit" and idx is not None and wrapped is not None
        if window:
            base = os.path.basename(idx)
            self.b.open_window(self.gd, {base, *(["index.lock"] if base.startswith("next-index-") else [])})
        drained = True
        try:
            if wrapped is not None:
                try:
                    self.child(wrapped, self.ctx["top"], frame(message), GATE_TIMEOUT, env=env, status=status)
                except OSError as e:
                    status = bytearray()
                    self.say(str(e))
        finally:
            if window:   # on every way out: no call of the window runs on after it (a stale lock, the checks' read)
                drained = self.b.close_window(self.gd, git_broker.setting("timeout_s", 600) + 30)
        if not drained:
            return self.refuse(_("git: a git call the project's pre-commit hook started was still running after it "
                                 "ended; the commit is refused"))
        got = parse_status(bytes(status))
        if got is None:
            if after_commit:
                self.say(_("git: the project's post-commit hook couldn't be run in its sandbox (the commit is made)"))
                return PASS
            return self.refuse(_("git: the project's {hook} hook couldn't be run in its sandbox; the commit is refused",
                                 hook=name))
        hook_code, after = got
        if hook_code != 0:
            if not after_commit:
                self.say(_("git: the project's {hook} hook refused the commit (exit {code})", hook=name,
                           code=hook_code))
            return FAIL
        if message is not None and after is not None and after != message:
            if len(after) > git_broker.MESSAGE_CAP:
                return self.refuse(_("git: the message the project's {hook} hook left is over {n} bytes; the commit is "
                                     "refused", hook=name, n=git_broker.MESSAGE_CAP))
            try:
                self.b.write_message(self.ctx, after)
            except OSError as e:
                return self.refuse(_("git: the message the project's {hook} hook left couldn't be written back ({why}); "
                                     "the commit is refused", hook=name, why=e.strerror or e))
        return PASS

    def sandboxed(self, argv: list[str]) -> tuple[list[str], dict]:
        """argv inside the project's sandbox (sandboxed-run), in an environment built from nothing: none of the
        broker's own, and no descriptor of its (child closes them)."""
        import isolation
        env = isolation.kept_env({k: os.environ[k] for k in ("PATH", "LANG", "HOME") if k in os.environ})
        return isolation.wrap(self.ctx["project"], self.ctx["top"], argv), env

    def runner_argv(self, moment: str) -> list[str]:
        """The main checkout's test runner, as the commit gate's hook runs it (render-project-settings), the index's
        bytes on its stdin instead of a path, and the project named."""
        return [*hubconf.launch(hubconf.MAIN / "bin" / "test-runner.py"), "--index-stdin", "--project",
                self.ctx["project"], "--when", moment]

    def land_argv(self, commit: str) -> list[str]:
        """The main checkout's test runner on a commit's own tree, for land (git-broker.md slice 5d)."""
        return [*hubconf.launch(hubconf.MAIN / "bin" / "test-runner.py"), "--rev", commit, "--project",
                self.ctx["project"], "--when", "merge"]

    def tests(self, index: bytes, moment: str) -> int:
        return self.child(self.runner_argv(moment), self.ctx["top"], index, GATE_TIMEOUT)

    def child(self, argv: list[str], cwd, stdin: bytes | None, timeout: float, env: dict | None = None,
              status: bytearray | None = None) -> int:
        """A check's program: its output to the caller's stderr; its exit code the verdict (0 passes); stopped with its
        process group at its limit or when the caller goes away. env: the whole environment (default: the broker's
        without git's); status: its stdout is collected there instead, and only its stderr goes to the caller."""
        import git_broker
        if env is None:
            env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") and k != FDS_VAR}
        proc = subprocess.Popen(argv, cwd=str(cwd), env=env, start_new_session=True,
                                stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                                stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE if status is not None else subprocess.STDOUT)
        if stdin is not None:
            threading.Thread(target=git_broker._feed, args=(proc, stdin), daemon=True).start()
        sel = selectors.DefaultSelector()
        sel.register(proc.stdout, selectors.EVENT_READ)
        if status is not None:
            sel.register(proc.stderr, selectors.EVENT_READ)
        deadline = time.monotonic() + timeout
        alive = time.monotonic() + KEEPALIVE_S
        try:
            while sel.get_map():
                left = deadline - time.monotonic()
                if time.monotonic() >= alive:   # an empty frame: a caller gone fails the send (the stop below)
                    git_broker.send(self.conn, b"E", b"")
                    alive = time.monotonic() + KEEPALIVE_S
                if left <= 0:
                    git_broker._stop(proc, GATE_GRACE)
                    self.say(_("git: the commit's check was stopped after {s} seconds", s=int(timeout)))
                    proc.wait()
                    return FAIL
                for key, _ev in sel.select(timeout=min(left, 0.5)):
                    chunk = os.read(key.fileobj.fileno(), 1 << 16)
                    if not chunk:
                        sel.unregister(key.fileobj)
                        continue
                    if status is not None and key.fileobj is proc.stdout:
                        status += chunk[:max(0, STATUS_MAX + 1 - len(status))]   # past the cap: no whole frame
                        continue
                    git_broker.send(self.conn, b"E", chunk)
        except BaseException:
            git_broker._stop(proc, GATE_GRACE)   # the caller went away: the runner stops its tiers itself first
            proc.wait()
            raise
        finally:
            sel.close()
            proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()
        code = proc.wait()
        return PASS if code == 0 else FAIL
