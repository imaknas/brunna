#!/bin/sh -c exec${IFS}"${0%/*}/py"${IFS}"$0"${IFS}"$@"
"""One of a project's own git hooks, run inside the project's sandbox for the git broker (docs/design/git-broker.md,
"Step 3 slice 2"). The broker starts this through isolation.wrap (sandboxed-run), in a fixed environment, for a commit
it serves in a project whose registry entry names `git_hooks`; it never runs, opens or looks at anything of the
project's folder itself.

  project-hook.py --hook <name> --folder <git_hooks> --workspace <ws> --top <worktree top> --message-at <i|-1>
                  [--index-file <GIT_DIR>/<name>] -- <args>

stdin: the message (prepare-commit-msg, commit-msg), framed: one byte (1 present, 0 not), a 4-byte big-endian length,
the bytes. It is written into a fresh folder under <ws>/.brunna/hook/ (only this project's sandbox writes it; never the
temp area every sandboxed project shares), which is the hook's TMPDIR; the argument at --message-at is replaced by the
copy's path. GIT_INDEX_FILE is git's own in-flight index (--index-file), which the hook reads in place; its tools'
writes to it reach the broker, which serves them only while a pre-commit hook runs (step 3 slice 3).

The hook is <top>/<folder>/<name>; missing or not executable, it passes (git skips such a hook). It runs with git's
arguments, cwd the worktree's top, stdin empty, its stdout and stderr relayed to this program's stderr, in a session of
its own; this program waits for the hook to exit (not for its output to end), then kills its process group, so a child
it left running holds nothing of the commit's.

stdout carries one status frame and nothing else: b"S", the hook's exit code (4 bytes, big-endian, signed; a signal is
128 + its number), then the message as the hook left it, framed as on stdin. No frame means the hook couldn't be run:
the broker refuses the commit.
"""
from __future__ import annotations

import argparse
import os
import pathlib
import shutil
import signal
import stat
import struct
import subprocess
import sys
import tempfile
import threading

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import names  # noqa: E402

MESSAGE_CAP = 1 << 20


def read_frame(data: bytes, at: int) -> tuple[bytes | None, int]:
    if len(data) < at + 5 or data[at] not in (0, 1):
        raise ValueError("malformed input")
    n = struct.unpack(">I", data[at + 1:at + 5])[0]
    if len(data) < at + 5 + n:
        raise ValueError("short input")
    return (data[at + 5:at + 5 + n] if data[at] == 1 else None), at + 5 + n


def frame(data: bytes | None) -> bytes:
    return b"\0\0\0\0\0" if data is None else b"\1" + struct.pack(">I", len(data)) + data


def relay(fd: int) -> None:
    out = sys.stderr.buffer
    try:
        while chunk := os.read(fd, 1 << 16):
            out.write(chunk)
            out.flush()
    except OSError:
        pass


def stopped(signum, _frame):
    """The broker stops this program at the hook's limit or when the caller goes away (SIGTERM to its group, which the
    hook, in a session of its own, isn't in): the hook goes with it, and the copies (main's finally)."""
    raise SystemExit(128 + signum)


def read_copy(path: pathlib.Path) -> bytes:
    """The message copy as the hook left it: a regular file, no link followed, not blocking (a FIFO in its place would
    hold the commit to its limit), capped."""
    f = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        if not stat.S_ISREG(os.fstat(f).st_mode):
            raise ValueError("the hook left its message copy as something other than a file")
        chunks, n = [], 0
        while n <= MESSAGE_CAP and (chunk := os.read(f, 1 << 16)):
            chunks.append(chunk)
            n += len(chunk)
        return b"".join(chunks)
    finally:
        os.close(f)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    for opt in ("--hook", "--folder", "--workspace", "--top"):
        ap.add_argument(opt, required=True)
    ap.add_argument("--message-at", type=int, default=-1)
    ap.add_argument("--index-file")
    ap.add_argument("args", nargs="*")
    a = ap.parse_args(argv)
    data = sys.stdin.buffer.read()
    message, at = read_frame(data, 0)
    if at != len(data) or (message is None) != (a.message_at < 0):
        raise ValueError("input and arguments disagree")
    base = names.resolve(pathlib.Path(a.workspace), "product", ".{}") / "hook"
    base.mkdir(parents=True, exist_ok=True)
    work = pathlib.Path(tempfile.mkdtemp(prefix="run.", dir=base))
    proc = None
    try:
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env["TMPDIR"] = str(work)
        if a.index_file:   # git's own in-flight index: read in place, its writes served in pre-commit's window
            env["GIT_INDEX_FILE"] = a.index_file
        args = list(a.args)
        if message is not None:
            if not 0 <= a.message_at < len(args):
                raise ValueError("--message-at is past the arguments")
            (work / "COMMIT_EDITMSG").write_bytes(message)
            args[a.message_at] = str(work / "COMMIT_EDITMSG")
        hook = pathlib.Path(a.top) / a.folder / a.hook
        code = 0
        if hook.is_file() and os.access(hook, os.X_OK):
            r, w = os.pipe()
            try:
                proc = subprocess.Popen([str(hook), *args], cwd=a.top, env=env, stdin=subprocess.DEVNULL, stdout=w,
                                        stderr=w, start_new_session=True)
            finally:
                os.close(w)
            t = threading.Thread(target=relay, args=(r,), daemon=True)
            t.start()
            code = proc.wait()
            kill(proc)   # what it left running
            t.join(1)   # a child that left its session still holds the pipe: not waited for
            code = 128 - code if code < 0 else code
        after = None
        if message is not None:
            after = read_copy(work / "COMMIT_EDITMSG")
        sys.stderr.flush()
        out = sys.stdout.buffer
        out.write(b"S" + struct.pack(">i", code) + frame(after))
        out.flush()
        return 0
    finally:
        if proc is not None:
            kill(proc)
        shutil.rmtree(work, ignore_errors=True)


def kill(proc) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        pass


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, stopped)
    signal.signal(signal.SIGHUP, stopped)
    try:
        rc = main(sys.argv[1:])
    except Exception as e:   # no status frame: the broker refuses the commit and shows this
        sys.stderr.write(f"project-hook: {e}\n")
        rc = 2
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(rc)
