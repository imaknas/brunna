#!/bin/sh -c exec${IFS}"${0%/*}/py"${IFS}"$0"${IFS}"$@"
"""One of the git broker's own operations that isn't a git command (docs/design/git-broker.md, step 5, slice 5c), asked
on the socket sandboxed-run names (<prefix>GIT_SOCKET), with the same proof of the project as any git request:

  broker_op.py exclude-add <pattern>   the pattern as one line of the repo's info/exclude (shared by its worktrees), from
                                       the working folder's repo, when it isn't there yet
  broker_op.py memory-fetch <track>    the platform's memory repo's branch into this memory checkout's tracking ref
  broker_op.py land <commit>           the default branch fast-forwarded to this commit, once the broker's own checks
                                       and the merge tiers pass (merge-branch, for a switched-on project)
  broker_op.py scratch-remove <path>   a scratch repo of the project's (one the platform made, not its workspace's)
                                       removed whole: a hook repo of the pre-commit framework's that its own removal
                                       can't take away under the fence

Exit: the broker's code; 2 when there is no socket or it can't be reached (a project whose git doesn't go through the
platform has no socket: its callers write the file themselves)."""
from __future__ import annotations

import pathlib
import socket
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import git_broker  # noqa: E402
import git_wrapper  # noqa: E402
import names  # noqa: E402

OPS = {"exclude-add": ("pattern",), "memory-fetch": ("track",), "land": ("commit",), "scratch-remove": ("path",)}


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in OPS or len(argv) - 1 != len(OPS[argv[0]]):
        sys.stderr.write(f"usage: broker_op.py {{{'|'.join(OPS)}}} …\n")
        return 2
    path = names.env("GIT_SOCKET")
    if not path:
        sys.stderr.write("broker_op: no git broker socket here\n")
        return 2
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        git_broker.unix_connect(s, path)
    except OSError as e:
        sys.stderr.write(f"broker_op: the platform's git broker can't be reached ({e.strerror or e})\n")
        return 2
    try:
        return git_wrapper.converse(s, {"op": argv[0], **dict(zip(OPS[argv[0]], argv[1:]))}, git_broker)
    finally:
        s.close()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
