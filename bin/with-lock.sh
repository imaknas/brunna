#!/usr/bin/env bash
# Wrap git operations in a lock so that several Claude Code sessions (SessionStart/SessionEnd hooks firing at the
# same time) do not interfere with each other on the same repo/worktree -- without the lock, two sessions committing
# and pushing at once collide on git's own .git/index.lock, and one side's sync may fail silently.
#
# `git rev-parse --git-dir` finds the real git directory: for a worktree that is .git/worktrees/<name> (a real
# directory), not the .git in the working directory (in a worktree that is actually a file, which cannot be
# mkdir'd into); this way git status does not see the lock directory and git add -A does not pick it up by mistake.
#
# If the lock still cannot be had after the timeout, give up rather than wait forever -- better to skip this sync than
# to hang the session's whole hook.
#
# Usage: with-lock.sh <command...>
set -uo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/hubpaths.sh"

[ $# -ge 1 ] || { hub_say "usage: with-lock.sh <command...>" >&2; exit 1; }

GIT_DIR=$(git rev-parse --git-dir 2>/dev/null) || { hub_say "with-lock: not in a git repo" >&2; exit 1; }
# the git dir's lock folder, or (a project whose git goes through the platform: none of its sandboxes writes a git
# dir) one in its worktree's own platform folder; the same answer the platform's Python takes (project_git.op_lock).
# When that can't be asked, the git dir's: right for every project not switched on, and for one that is, the fence
# refuses the mkdir below loudly
LOCK_DIR=$("$HUB_ROOT/bin/py" "$HUB_ROOT/bin/project_git.py" op-lock "$PWD" 2>/dev/null) || LOCK_DIR="$GIT_DIR/agent-hub-op.lock"
# its folder may be one the project writes (<top>/.brunna/): a link there is refused, never followed
if [ -L "$(dirname "$LOCK_DIR")" ]; then
  hub_say "with-lock: {path} can't be made here; nothing was run" path="$LOCK_DIR" >&2
  exit 1
fi
mkdir -p "$(dirname "$LOCK_DIR")" 2>/dev/null
MAX_WAIT=30
waited=0

while ! mkdir "$LOCK_DIR" 2>/dev/null; do
  if [ ! -d "$LOCK_DIR" ]; then   # not held (or just released): once more, then it can't be made here (a sandbox
    mkdir "$LOCK_DIR" 2>/dev/null && break   # that writes no git dir, say)
    if [ ! -d "$LOCK_DIR" ]; then
      hub_say "with-lock: {path} can't be made here; nothing was run" path="$LOCK_DIR" >&2
      exit 1
    fi
  fi
  if [ "$waited" -ge "$MAX_WAIT" ]; then
    hub_say "with-lock: {path} is still held after {seconds}s (another session may be stuck); giving up this time. If no session or sync is at work there, one that was killed left it: rmdir '{path}'" \
      seconds="$MAX_WAIT" path="$LOCK_DIR" >&2
    exit 1
  fi
  sleep 1
  waited=$((waited + 1))
done

trap 'rmdir "$LOCK_DIR" 2>/dev/null' EXIT

"$@"
