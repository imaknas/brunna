#!/bin/sh -c exec${IFS}"${0%/*}/py"${IFS}"$0"${IFS}"$@"
"""Runs one command a confined run's rules name (docs/design/run-rule-tools.md), for the platform's run server
(bin/run_tools.py), which has checked it. Never a shell: argv as given.

This process, not the server, owns the command's process group: the agent may end the server within a second and not ask
twice, and the command must not outlive it. So stdin stays open for as long as the server wants the command; when it
closes, or on SIGTERM, or past the limit, the group is killed.

  stdin: one line, {argv, cwd, env, limit_s}, then kept open; stdout: {"code": …, "text": stdout and stderr as they came,
  "cut": characters left out of the middle, "ended": "time" | null} or {"error": why it could not start}
Standard library only.
"""
from __future__ import annotations

import json
import os
import selectors
import signal
import subprocess
import sys
import time

HEAD, TAIL = 20_000, 40_000   # bytes kept of a long output: how it began and how it ended


def kill(p) -> None:
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except OSError:
        pass
    p.wait()


def gone(*_a) -> None:
    raise SystemExit(1)


def run(req: dict) -> dict | None:
    """None: the server closed its side; nobody is there to answer."""
    try:
        p = subprocess.Popen(req["argv"], cwd=req["cwd"], env=req["env"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, start_new_session=True)
    except (OSError, ValueError) as e:
        return {"error": getattr(e, "strerror", None) or str(e)}
    head, tail, left_out, ended, open_ = b"", b"", 0, None, True
    end = time.monotonic() + req["limit_s"]
    try:
        with selectors.DefaultSelector() as sel:
            sel.register(p.stdout, selectors.EVENT_READ, "out")
            sel.register(0, selectors.EVENT_READ, "server")
            done = None   # when the command itself ended: what it left running gets a moment to finish writing
            while True:
                now = time.monotonic()
                if now > end:
                    ended = "time"
                    break
                if done is None and p.poll() is not None:
                    done = now
                if done is not None and (not open_ or now > done + 1):
                    break
                for key, _mask in sel.select(0.1):
                    chunk = os.read(key.fd, 1 << 16)
                    if key.data == "server":
                        if not chunk:
                            return None
                    elif not chunk:
                        sel.unregister(p.stdout)   # it may go on with its output closed
                        open_ = False
                    else:
                        room = HEAD - len(head)
                        head += chunk[:room]
                        tail += chunk[max(0, room):]
                        if len(tail) > TAIL:
                            left_out += len(tail) - TAIL
                            tail = tail[-TAIL:]
    finally:
        code = p.poll()
        kill(p)
    text = head.decode("utf-8", "replace") + (f"\n[… {left_out} bytes left out …]\n" if left_out else "") + tail.decode("utf-8", "replace")
    return {"code": code, "text": text, "ended": ended}


def main() -> int:
    signal.signal(signal.SIGTERM, gone)
    line = b""
    while not line.endswith(b"\n"):   # unbuffered: the selector must see the end of stdin itself
        chunk = os.read(0, 1 << 16)
        if not chunk:
            return 1
        line += chunk
    if (got := run(json.loads(line))) is None:
        return 1
    sys.stdout.write(json.dumps(got))
    return 0


if __name__ == "__main__":
    sys.exit(main())
