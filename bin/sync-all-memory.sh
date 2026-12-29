#!/usr/bin/env bash
# For every project in the project registry (projects/*.yaml) that has a local .agent-memory, run the memory sync
# once more: the safety net for the SessionEnd/PreCompact hooks. If a session didn't end normally (crashed, or left
# open), the memory/ notes written that day stay in the project's local .agent-memory, where the librarian (which reads
# the bare repos) can't see them.
#
# Runs on the hub machine (local.agent-hub.sync-all-memory), hourly via launchd: the manifest's paths
# (~/workspace/<name>).
# (The old copy on the laptop, local.sync-all-memory, was removed on 10-29: after every project moved to the hub
# machine on 10-15 it had nothing to do.)
# Zero LLM cost; nothing to commit, nothing done.
#
# Per project: run git-sync-memory.sh under with-lock (only adds memory/ and STATE.md, never git add -A), which also pushes
# the commits that haven't gone out yet (e.g. the last push failed, or sync-local-setup.sh's AGENT.md commit). How each sync
# went is recorded (memory_health.py: what the project's next session is told), and a project that keeps failing is
# alerted. A code remote that has the project's memory branch is told once, from what this machine knows of it (no network).
set -uo pipefail

HUB="${AGENT_HUB_ROOT:-${BRUNNA_ROOT:-$(cd "$(dirname "$0")/.." && pwd)}}"
source "$(dirname "${BASH_SOURCE[0]}")/hubpaths.sh"
SERVER="$(hub_server)"   # the machine that runs the hub (hub.json hosts.server); empty = this one
LOG_DIR="$HUB/.logs"
mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/sync-all-memory-$(date +%Y-%m-%d).log"

log() { echo "[$(date '+%H:%M:%S')] $*" >>"$LOG"; }

# First check the hub machine is reachable. If not (the laptop is away from home, the tailnet is down; happened on
# 2026-09-30, 10-08 and 10-13), only commit locally, don't push, and log a single line for the whole round:
# otherwise every project waits for its own SSH timeout, piling up hundreds of failure lines a day. The first round
# after the connection is back pushes the commits that didn't go out.
# On the hub machine (~/git-origin is local) the memory remote is a local path; no check needed.
GIT_ORIGIN="$(hub_json_get git_origin)"; GIT_ORIGIN="${GIT_ORIGIN:-~/git-origin}"; GIT_ORIGIN="${GIT_ORIGIN/#\~/$HOME}"
if [ -z "$SERVER" ] || [ -d "$GIT_ORIGIN" ] || ssh -o ConnectTimeout=10 -o BatchMode=yes "$SERVER" true 2>/dev/null; then
  OFFLINE=""
else
  OFFLINE=1
  log "$(hub_msg "cannot reach the hub machine; this round commits locally and does not push")"
fi
export AGENT_HUB_OFFLINE="$OFFLINE"

# The registry's paths only: git runs below as the user, and a folder left behind by a project that left the registry, or one
# nobody registered, is nobody's to vouch for. Each path is done only once.
health() { "$HUB/bin/py" "$HUB/bin/memory_health.py" "$@" >>"$LOG" 2>&1; }
"$HUB/bin/py" "$HUB/bin/hubconf.py" roster | cut -f1,2 | awk -F'\t' '!seen[$2]++' | while IFS=$'\t' read -r name path; do
  mem="$path/.agent-memory"
  [ -d "$mem" ] || continue
  (
    # by the name, before going anywhere: a sandboxed project's .git is its own to write, and so is the link at .agent-memory, so no git
    # runs here at all (not even with-lock's rev-parse, which a FIFO named by its config can hang). Its job commits, merges and
    # bundles everything the bare repo lacks, taking the lock itself; the platform fetches the bundle (project_git.py)
    "$HUB/bin/py" "$HUB/bin/project_git.py" sandboxed-project "$name"
    case $? in
      0) "$HUB/bin/py" "$HUB/bin/project_git.py" sync-memory --lock "$name" >>"$LOG" 2>&1 \
           || log "$(hub_msg "{name}: git-sync-memory failed" name="$name")"
         health alert "$name"
         exit 0 ;;
      3) ;;
      *) log "$(hub_msg "{name}: could not tell whether it is sandboxed; skipped" name="$name")"; exit 0 ;;
    esac
    # never through a link: what runs below is that folder's config, as the user
    if [ -L "$mem" ]; then log "$(hub_msg "{name}: its memory folder is a link; skipped" name="$name")"; exit 0; fi
    # a plain folder is not connected memory (the hub's own, memory: false): git there is the user's repo's, and the sync
    # pushed the user's branch. Before with-lock, which runs git too
    # (a rebase under way has no branch checked out: the sync says that)
    if ! memory_checkout "$mem" && ! (cd "$mem" && memory_toplevel . && memory_under_way); then
      log "$(hub_msg "{name}: its memory folder is not a checkout of {branch}; skipped" name="$name" branch="$MEMORY_BRANCH")"
      health not-a-checkout "$name" "$mem"
      health alert "$name"
      exit 0
    fi
    cd "$mem" || exit 1
    before=$(git rev-parse HEAD)
    ahead=""; memory_ahead && ahead=1
    health sync "$mem" "$name" || log "$(hub_msg "{name}: git-sync-memory failed" name="$name")"
    health alert "$name"
    if [ "$(git rev-parse HEAD)" != "$before" ]; then
      if [ -n "$OFFLINE" ]; then
        log "$(hub_msg "{name}: committed new memory; not pushed yet (cannot reach the hub machine)" name="$name")"
      else
        log "$(hub_msg "{name}: committed and pushed new memory" name="$name")"
      fi
    elif [ -n "$ahead" ] && ! memory_ahead; then
      log "$(hub_msg "{name}: pushed the commits that had not gone out" name="$name")"
    fi
  )
done
health close-gone
exit 0
