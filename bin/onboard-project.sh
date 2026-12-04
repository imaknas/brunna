#!/usr/bin/env bash
# Connect any project to agent-hub's memory-tracking pipeline. One approach for all, native or hosted, "brand-new"
# or "existing": assume every repo will sooner or later have a real external remote (GitHub), so the hub machine is
# never the origin of any project's main branch, and memory tracking always uses a fully isolated orphan worktree:
# this safety property shouldn't rest on a premise that expires, like "this project happens to have no external
# history yet".
#
# Purely mechanical: every step is a fixed command, nothing anywhere needs judgment. Preconditions that can be filled
# in automatically (not a git repo yet, no commits yet, no GitHub remote yet) always are; the user doesn't have to do
# them by hand before running this script. There's only one case it won't handle and exits with a failure:
# **there's commit history, but the working tree is dirty**: that means the user has real work not ready to commit,
# and the script won't guess and clear it away.
#
# Usage: onboard-project.sh [--public] [--no-remote] [--sandbox|--no-sandbox] [--push none|others|all]
#                           [--push-confirm] [--push-email <address>]... [--log <file>] <local project path>
#   run on the hub machine, new projects go in ~/workspace/<name> (since 2026-10-15 every project is on the hub
#   machine)
#   --public     make the GitHub repo public when creating it (default private)
#   --no-remote  don't create a GitHub remote automatically, stay purely local (native): only use this when you're
#                really sure the project doesn't need a backup on GitHub. Without it but with no github.owner in the
#                settings (a fresh install) there is nobody to create a repo for: the project stays local, and that is
#                said. --public then fails instead, before anything is done: a public repo was asked for
#   --sandbox    sandbox the project (enforce.sandbox, owner-only): when its agent would touch other people's data, or
#                run or read untrusted code or content (docs/design/platform-push.md section 1). Default: not
#                sandboxed (--no-sandbox), as before
#   --push       for a sandboxed project with a remote, which branches the platform may push for its sessions: none (you
#                push yourself), others (every branch but the default), all. Without it: none, plus a one-time owner
#                to-do to run `brunna push setup <name>`, whatever the remote's visibility (also when the run came from
#                an agent session). others or all makes the platform's push grant first (a write deploy key added with
#                your gh login, bin/git_push_grant.py): giving the flag is your yes, and what it does is printed first;
#                if that fails it stays none, with the to-do saying why
#   --push-confirm  the --push given was a person's typed answer (brunna connect's question): after what it does is
#                printed, it still asks [y/N] before your gh login adds the key; a no leaves none and the to-do
#   --push-email the commit emails the platform's pushes may carry (repeatable; default: check 6's proposal)
#   --log        append the steps' lines to this file instead of printing them (brunna connect): what is left on the screen
#                is the result, the push grant's own questions, warnings and errors
#
# What it does (in order):
#   1. Precondition checks and automatic fill-in:
#        - create the directory if it doesn't exist
#        - git init if it's not a git repo
#        - no commits at all: an empty first commit. What is in the folder stays as it is, not committed, for its owner
#          or an agent's session to commit; nothing of it is looked at, or published
#        - inside another repo and none itself, a repo whose files are elsewhere, no commits beside other branches that
#          have some: refused (bin/repo_guard.py)
#        - commits exist but the working tree is dirty: fail right away, no guessing, no clearing
#        - no origin, no --no-remote and github.owner set: create a GitHub repo automatically (private by default) and
#          push the current branch
#   2. git worktree add --orphan -b agent-memory .agent-memory
#   3. copy the AGENT.md/STATE.md skeleton, create an empty memory/, commit on the agent-memory branch
#   4. write .agent-memory/ into the local .git/info/exclude (the committed .gitignore is untouched)
#   5. merge (not overwrite) the hook settings into the outer .claude/settings.local.json (steps 5-6 are both
#      handed to sync-local-setup.sh):
#      deliberately not the shared settings.json: the hook commands contain the hub's path on this machine, and
#      writing them into a committed file puts a personal tool's name/paths into the repo history
#      (happened in 2026-09 in the public sycophancy-eval and the-crucible).
#      On a machine change, recover-project.sh regenerates this local file.
#   6. write the agent-hub block into the local CLAUDE.local.md (gitignored; Claude Code loads it together with
#      CLAUDE.md): the project's shared CLAUDE.md is untouched. The block is marked, and every SessionStart after
#      that regenerates it from templates/agent-instructions.md
#   7. commit nothing to the outer repo (old versions committed .gitignore)
#   8. create a bare repo on the hub machine and push the agent-memory branch there (no external remote touched)
#   9. clone a working copy on the hub machine for the librarian
#   10. if there's an external origin, add it to the mirror-backup list; otherwise skip
#   11. register in agent-hub's own project registry projects/<name>.yaml (native or hosted, always registered):
#       on a new machine or after a local folder is lost, this is the only place to find "which projects were ever
#       onboarded here", independent of any single project's own repo content
#
# A run that stopped part-way is finished by running it again: each step does only what isn't done. Notes in the folder
# (.agent-memory) are taken up only when they are this repo's own: a copy of a connected project still names the
# original's, and is refused with how to make it a project of its own.
set -euo pipefail

AGENT_HUB="${AGENT_HUB_ROOT:-${BRUNNA_ROOT:-$(cd "$(dirname "$0")/.." && pwd)}}"
# when running on the hub machine (the norm since 2026-10-15: new projects open in the hub machine's
# ~/workspace/<name>) the hub machine's steps run locally
. "$AGENT_HUB/bin/minilib.sh"
TEMPLATES="$AGENT_HUB/templates"

fail() { echo "onboard-project: $1" >&2; exit 1; }

VISIBILITY="--private"
NO_REMOTE=false
SANDBOX=false
PUSH=""
PUSH_ARGS=()
LOG=""
while [ $# -gt 0 ]; do
  case "$1" in
    --public) VISIBILITY="--public"; shift ;;
    --no-remote) NO_REMOTE=true; shift ;;
    --sandbox) SANDBOX=true; shift ;;
    --no-sandbox) SANDBOX=false; shift ;;
    --push)
      case "${2:-}" in none|others|all) PUSH="$2"; shift 2 ;; *) fail "$(hub_msg "--push takes none, others or all")" ;; esac ;;
    --push-email)
      [ -n "${2:-}" ] || fail "$(hub_msg "--push-email takes an address")"
      PUSH_ARGS+=(--push-email "$2"); shift 2 ;;
    --push-confirm) PUSH_ARGS+=(--confirm); shift ;;
    --log)
      [ -n "${2:-}" ] || fail "$(hub_msg "--log takes a file")"
      LOG="$2"; shift 2 ;;
    --) shift; break ;;
    -*) fail "$(hub_msg "unknown argument: {arg}" arg="$1")" ;;
    *) break ;;
  esac
done
[ $# -eq 1 ] || fail "$(hub_msg "usage: onboard-project.sh [--public] [--no-remote] [--sandbox|--no-sandbox] [--push none|others|all] [--push-email <address>]... [--log <file>] <local project path>")"
# 3: what the person sees whatever --log says; 4: where a step's own stderr chatter goes (the config repo's commit hook)
exec 3>&1 4>&2
[ -z "$LOG" ] || exec >>"$LOG" 4>&1
# the platform pushes only for a sandboxed project (an unsandboxed one's agents push with your own git)
if [ "$SANDBOX" != true ] && { [ "$PUSH" = others ] || [ "$PUSH" = all ]; }; then
  fail "$(hub_msg "--push {push} is for a sandboxed project: add --sandbox" push="$PUSH")"
fi
if [ "$SANDBOX" = true ]; then
  # enforce.sandbox merged into what the caller registers (create-idea-sandbox.py's fields kept)
  ONBOARD_REGISTRY_EXTRA="$("$AGENT_HUB/bin/py" "$AGENT_HUB/bin/git_push_grant.py" extra "${ONBOARD_REGISTRY_EXTRA:-}" --sandbox)" \
    || fail "$(hub_msg "ONBOARD_REGISTRY_EXTRA is not valid JSON")"
  export ONBOARD_REGISTRY_EXTRA
fi
[ -n "$PUSH" ] && PUSH_ARGS+=(--push "$PUSH")

# --- 0. Check the connection to the hub machine, first of all: before any local/GitHub side effect.
# Later this script must create a bare repo on the hub machine; if it can't connect, the safe thing is that nothing
# else happens: no git init, no GitHub repo, no half-done state left behind.
if ! on_mini && ! ssh -o ConnectTimeout=8 -o BatchMode=yes "$MINI_HOST" true 2>/dev/null; then
  fail "$(hub_msg "cannot reach the hub machine ({host}). This script creates a bare repo there, so it stopped before doing anything (this run had no side effects): run it again once the hub machine is reachable." host="$MINI_HOST")"
fi

# asked from an agent session (the MCP server's connect_project, docs/design/newcomer-path.md B5): the folder must already
# exist and, on its real path, be strictly inside a root the owner named; checked again here, where it is used, so a
# folder swapped for a symlink after the caller's check is still refused
if [ -n "${AGENTHUB_CONNECT_ROOTS:-${BRUNNA_CONNECT_ROOTS:-}}" ]; then
  PUSH_ARGS+=(--agent)   # not a person's choice: a push left at none raises the owner's setup to-do
  [ -d "$1" ] || fail "$(hub_msg "{path} is not an existing folder" path="$1")"
  _real="$(cd "$1" && pwd -P)"; _inside=false
  IFS=: read -r -a _roots <<<"${AGENTHUB_CONNECT_ROOTS:-${BRUNNA_CONNECT_ROOTS:-}}"
  for _r in "${_roots[@]}"; do case "$_real" in "$_r"/?*) _inside=true ;; esac; done
  $_inside || fail "$(hub_msg "{path} is not inside a folder the owner named for projects" path="$_real")"
fi
# the folder isn't trusted yet: every git call in it runs with its own hooks and fsmonitor off (B6)
sgit() { git -c core.hooksPath=/dev/null -c core.fsmonitor= "$@"; }
# no GitHub account to create a repo under (a fresh install): the project stays local. Settled before anything is made
GH_OWNER=""; NO_OWNER=false
if [ "$NO_REMOTE" != true ] && ! { [ -e "$1/.git" ] && sgit -C "$1" remote get-url origin >/dev/null 2>&1; }; then
  GH_OWNER=$("$AGENT_HUB/bin/py" "$AGENT_HUB/bin/hubconf.py" get github.owner 2>/dev/null) || GH_OWNER=""
  if [ -z "$GH_OWNER" ]; then
    [ "$VISIBILITY" = --private ] || fail "$(hub_msg "{settings} has no github.owner, so no public GitHub repo can be created: gh auth login, then set github.owner (nothing was done)")"
    NO_REMOTE=true
    NO_OWNER=true   # said once the guards below have passed
  fi
fi
# a folder that isn't connected as it is: refused before anything is made
WHY="$("$AGENT_HUB/bin/py" "$AGENT_HUB/bin/repo_guard.py" check "$1" 2>&1)" || fail "$WHY"
# a name with a switch record, or a folder that is, holds or sits inside a recorded one (by identity), before anything is
# written (docs/design/git-broker.md, "Switch state", r3)
WHY="$("$AGENT_HUB/bin/py" "$AGENT_HUB/bin/switch_state.py" new "$(basename "$1")" "$1" 2>&1)" \
  || fail "$(hub_msg "{why}; nothing was done" why="$WHY")"
mkdir -p "$1"
# the real path (-P): a folder given through a symlink is onboarded where it really is (docs/design/newcomer-path.md B6)
PROJ_PATH="$(cd "$1" && pwd -P)"
# where the memory bare repos live on the hub machine (hub.json git_origin), as a path its shell expands
GO_REMOTE="$(hub_json_get git_origin)"; GO_REMOTE="${GO_REMOTE:-~/git-origin}"
GO_SH="${GO_REMOTE/#\~/\$HOME}"
PROJ_NAME="$(basename "$PROJ_PATH")"
cd "$PROJ_PATH"

# --- 0b. Guard: an already onboarded project can't be onboarded again (checked before any side effect).
# Running again would create a brand-new agent-memory branch cut off from the old history: not a rescue, but a
# second memory. The most common case is "cloned again from GitHub (no .agent-memory), then called this", so looking
# only at whether .agent-memory exists locally isn't enough. The only exception is resume (local steps done, the hub
# machine's steps not yet), see below.
ROSTER=$("$AGENT_HUB/bin/py" "$AGENT_HUB/bin/hubconf.py" roster) || fail "$(hub_msg "cannot read the project registry ({path})" path="$AGENT_HUB/projects")"
# what is left after the registry entry is written: its commit, the push grant, the config applied
register_rest() {
  # Commit+push agent-hub right after registering: it used to only write the file without committing, so the
  # librarian/mirror-backup on the hub machine only saw a new project once someone happened to commit by hand (a
  # project once got stuck locally that way). Only these three files are committed; nothing else uncommitted in
  # agent-hub is touched.
  # The roster is regenerated every night as well: its failure is said, never a reason to leave the registration
  # uncommitted and skip the steps after it (11-23)
  "$AGENT_HUB/bin/gen-index-roster.sh" \
    || hub_say "Warning: the roster in index.md wasn't regenerated; the librarian does it tonight" >&2
  if "$AGENT_HUB/bin/commit-hub-files.sh" "register $PROJ_NAME (onboard-project.sh)" \
      "projects/$PROJ_NAME.yaml" mirror-list.txt index.md 2>&4; then
    hub_say "[11/11] Registered in brunna's project registry (projects/{name}.yaml), and committed" name="$PROJ_NAME"
  else
    hub_say "Warning: committing/pushing brunna's registry files failed; do it by hand (the registration itself is written)" >&2
    [ -z "$LOG" ] || hub_say "  What it said: {log}" log="$LOG" >&2
    held="$(git -C "$AGENT_HUB" rev-parse --path-format=absolute --git-path agent-hub-op.lock 2>/dev/null || true)"
    if [ -n "$held" ] && [ -d "$held" ]; then
      hub_say "  A run that stopped may have left its lock: if nothing of brunna's is at work, rmdir {path}, then run this again" path="$(printf %q "$held")" >&2
    fi
    hub_say "[11/11] Registered in brunna's project registry (projects/{name}.yaml); committing/pushing brunna failed (see the warning)" name="$PROJ_NAME"
  fi
  # A sandboxed project with a remote: which branches the platform may push for it (docs/design/platform-push.md section
  # 2), and its push grant when that isn't none; the decision and any failure are said by git_push_grant.py itself
  # (decided already, in a run that went on from one that stopped: left as it is)
  if [ -n "$origin_url" ] && ! grep -qE '^ *git_push:' "$HUB_CONFIG/projects/$PROJ_NAME.yaml" 2>/dev/null; then
    "$AGENT_HUB/bin/py" "$AGENT_HUB/bin/git_push_grant.py" onboard "$PROJ_NAME" ${PUSH_ARGS[@]+"${PUSH_ARGS[@]}"} >&3 \
      || hub_say "Warning: the platform's push for {name} was not set up; run brunna push setup {name}" name="$PROJ_NAME" >&2
  fi
  # The registration changed the config: apply it now and record that, or the status page keeps saying the config changed
  # but was not applied until someone runs brunna config apply (found on a clean macOS, 11-03). Quiet either way: where it
  # can't finish (no service manager, a linked worktree of the hub) doctor and the status page already say why.
  "$AGENT_HUB/bin/py" "$AGENT_HUB/bin/agenthub" config apply >/dev/null 2>&1 || true

  [ -n "$LOG" ] || echo
  hub_say "Done: {name} is connected to brunna." name="$PROJ_NAME" >&3
}
RECOVER_HINT="$(hub_msg "To reconnect an existing project (new machine, folder gone, fresh clone) use bin/recover-project.sh {name} [path]" name="$PROJ_NAME")"
registered_at="$(awk -F'\t' -v n="$PROJ_NAME" '$1==n{print $2; exit}' <<<"$ROSTER")"
if [ -n "$registered_at" ] && [ "$(cd "$registered_at" 2>/dev/null && pwd -P)" = "$PROJ_PATH" ] \
    && git -C "$HUB_CONFIG" status --porcelain -- "projects/$PROJ_NAME.yaml" 2>/dev/null | grep -qE '^(\?\?|A )'; then
  # the last run stopped between writing its registry entry and committing it: only what comes after is left
  hub_say "(The last run stopped after registering {name}; doing what was left)" name="$PROJ_NAME"
  origin_url=$(sgit remote get-url origin 2>/dev/null || true)
  register_rest
  exit 0
fi
if awk -F'\t' -v n="$PROJ_NAME" '$1==n{f=1} END{exit !f}' <<<"$ROSTER"; then
  fail "$(hub_msg "'{name}' is already in the project registry (projects/{name}.yaml): it cannot be onboarded again. {hint}" name="$PROJ_NAME" hint="$RECOVER_HINT")"
fi
# an installed service owns <services_root>/<name> and the party id project:<name> (docs/design/service-ecosystem.md 2a)
if [ -d "$HUB_CONFIG/services" ] && ls "$HUB_CONFIG/services" 2>/dev/null | tr '[:upper:]' '[:lower:]' \
     | grep -qxF "$(printf %s "$PROJ_NAME" | tr '[:upper:]' '[:lower:]').yaml"; then
  fail "$(hub_msg "'{name}' is an installed service's name (brunna service list): pick another name for the project" name="$PROJ_NAME")"
fi
if [ ! -e .agent-memory ] && mini_sh "git --git-dir=\"$GO_SH/${PROJ_NAME}-memory.git\" show-ref --verify --quiet refs/heads/agent-memory" 2>/dev/null; then
  fail "$(hub_msg "the hub machine already has {name}-memory.git (with agent-memory history): this name was onboarded before. {hint}" name="$PROJ_NAME" hint="$RECOVER_HINT")"
fi
if [ -d .git ] && existing_origin=$(sgit remote get-url origin 2>/dev/null); then
  same=$(awk -F'\t' -v o="$existing_origin" -v n="$PROJ_NAME" '$3==o && $1!=n{print $1}' <<<"$ROSTER")
  [ -z "$same" ] || fail "$(hub_msg "this repo (origin {origin}) was onboarded as '{name}' (under another folder name). Reconnect it with bin/recover-project.sh {name} [path]; to rename it, use bin/rename-project.sh" origin="$existing_origin" name="$same")"
fi

# notes already here: only this repo's own are taken up. A copy of a connected project (cp -a) holds a .agent-memory whose
# .git still names the original's repo: git run in it would work on the original's notes and settings
RESUME=false
notes_not_ours() {   # why, and how to connect this folder as a project of its own
  local id; id="$(sed -n 's/^gitdir: *//p' .agent-memory/.git 2>/dev/null)"
  case "$id" in */.git/worktrees/?*) id="${id##*/}" ;; *) id="" ;; esac
  fail "$(hub_msg "the notes in {notes} aren't this folder's ({owner}): it looks like a copy of another project, and connecting it would take over that project's notes. To connect it as a project of its own, remove the copied notes (the other project keeps its own), then run this again:
  {commands}" notes="$PROJ_PATH/.agent-memory" owner="$1" \
    commands="rm -rf $(printf %q "$PROJ_PATH/.agent-memory")${id:+ $(printf %q "$PROJ_PATH/.git/worktrees/$id")}; git -C $(printf %q "$PROJ_PATH") branch -D agent-memory")"
}
if [ -e .agent-memory ] || [ -L .agent-memory ]; then
  if [ -L .agent-memory ] || [ ! -f .agent-memory/.git ] || [ ! -e .git ]; then
    fail "$(hub_msg "{path} isn't a notes folder of this repo's: move it away, then run this again" path="$PROJ_PATH/.agent-memory")"
  fi
  notes_git="$(sgit -C .agent-memory rev-parse --git-common-dir 2>/dev/null)" || notes_git=""
  [ -z "$notes_git" ] || notes_git="$(cd .agent-memory && cd "$notes_git" && pwd -P)"
  if [ "$notes_git" != "$(cd "$(sgit rev-parse --git-common-dir)" && pwd -P)" ]; then
    if [ -z "$notes_git" ]; then   # what its .git names isn't there: a folder that was moved, most likely
      fail "$(hub_msg "{notes} names a repo that isn't there ({repo}). If this folder was moved, run {command}, then run this again" notes="$PROJ_PATH/.agent-memory" repo="$(sed -n 's/^gitdir: *//p' .agent-memory/.git)" command="git -C $(printf %q "$PROJ_PATH") worktree repair .agent-memory")"
    fi
    notes_not_ours "$notes_git"
  fi
  [ "$(sgit -C .agent-memory symbolic-ref -q HEAD)" = refs/heads/agent-memory ] \
    || fail "$(hub_msg "{path} isn't a notes folder of this repo's: move it away, then run this again" path="$PROJ_PATH/.agent-memory")"
  # whose memory repo they are sent to: a copy that was repaired still names the other project's. One nothing was pushed
  # to yet is nobody's
  notes_url="$(sgit remote get-url "$MEMORY_REMOTE" 2>/dev/null || true)"
  if [ -n "$notes_url" ] && [ "${notes_url##*/}" != "$PROJ_NAME-memory.git" ]; then
    case "$notes_url" in
      /*) ! git --git-dir="$notes_url" show-ref --verify --quiet refs/heads/agent-memory 2>/dev/null || notes_not_ours "$notes_url" ;;
      *) notes_not_ours "$notes_url" ;;
    esac
  fi
  # the hub machine's bare repo, when it has the branch: these notes' own when its commits are in their history (the last
  # run stopped after pushing them); otherwise another project's of this name
  pushed="$(mini_sh "git --git-dir=\"$GO_SH/${PROJ_NAME}-memory.git\" rev-parse -q --verify refs/heads/agent-memory" 2>/dev/null || true)"
  if [ -n "$pushed" ] && ! { [ -n "$notes_url" ] && sgit -C .agent-memory merge-base --is-ancestor "$pushed" HEAD 2>/dev/null; }; then
    fail "$(hub_msg ".agent-memory already exists and the hub machine already has its bare repo (agent-memory branch pushed): this project should already be onboarded")"
  fi
  RESUME=true
fi
# the hub machine's place for this project's notes may be a repo, or a folder, of the user's: only a memory repo's is used
mini_sh "b=\"$GO_SH/${PROJ_NAME}-memory.git\"; [ ! -e \"\$b\" ] || { refs=\$(git --git-dir=\"\$b\" for-each-ref --format='%(refname)' 2>/dev/null) || exit 3
[ -z \"\$(printf '%s\n' \"\$refs\" | grep -vxE 'refs/heads/agent-memory|refs/(brunna|agent-hub)/.*')\" ] || exit 3; }" || { rc=$?
  [ $rc != 3 ] || fail "$(hub_msg "{path} is there and isn't a repo of brunna's notes: move it away, or give this folder another name, then run this again (nothing was done)" path="$GO_REMOTE/$PROJ_NAME-memory.git")"
  exit $rc; }
# the name brunna's remote for the notes has may be the user's own remote's: only one that names a memory repo of this hub's
# is replaced
if [ -e .git ]; then
  notes_url="$(sgit remote get-url "$MEMORY_REMOTE" 2>/dev/null || true)"
  case "$notes_url" in
    ""|"$_GIT_ORIGIN"/*-memory.git|"${MINI_HOST:-/}:~/git-origin/"*-memory.git) ;;
    *) fail "$(hub_msg "this repo has a remote named {name} ({url}), the name brunna's own for the notes has: git -C {path} remote rename {name} <another name>, then run this again (nothing was done)" name="$MEMORY_REMOTE" url="$notes_url" path="$PROJ_PATH")" ;;
  esac
fi
# a GitHub repo the last run made (brunna.creating, set before it and taken away after the push) and didn't push to yet
if [ -e .git ] && creating="$(sgit config --local --get brunna.creating)"; then
  made="$(sgit remote get-url origin 2>/dev/null || true)"; made="${made%.git}"
  branch="$(sgit branch --show-current)"
  if [ -n "$made" ] && [ "${made%"$creating"}" != "$made" ] && ! sgit rev-parse -q --verify "refs/remotes/origin/$branch" >/dev/null; then
    fail "$(hub_msg "the last run made the GitHub repo {repo}, this folder's origin, and stopped before pushing to it: {command}, then run this again" repo="$creating" command="git -C $(printf %q "$PROJ_PATH") push -u origin $(printf %q "$branch")")"
  fi
  [ -z "$made" ] || sgit config --local --unset brunna.creating
fi

# --- 1. precondition checks and automatic fill-in ---
if [ ! -d .git ]; then
  sgit init -q
fi

origin_url=$(sgit remote get-url origin 2>/dev/null || true)
# the hub machine as the ssh host of origin (only when hosts.server is set: an empty name would match every URL), or a
# memory bare repo path
on_hub=false
case "$origin_url" in */git-origin/*) on_hub=true ;; esac
if [ -n "$MINI_HOST" ]; then
  case "$origin_url" in "$MINI_HOST":*|*@"$MINI_HOST":*|ssh://"$MINI_HOST"[:/]*|ssh://*@"$MINI_HOST"[:/]*) on_hub=true ;; esac
fi
$on_hub && fail "$(hub_msg "origin points at the hub machine, which the current design never does: this project is probably left over from the old onboarding; deal with it by hand first")"

if sgit rev-parse HEAD >/dev/null 2>&1 && [ -z "$(sgit ls-tree HEAD)" ]; then
  :   # an empty first commit (a run that stopped made it): what is in the folder is its owner's to commit
elif sgit rev-parse HEAD >/dev/null 2>&1; then
  # There's commit history: this is the case where the user's real work needs protecting; the working tree must be
  # clean, no guessing, no automatic clearing.
  # What an earlier run that stopped left (the notes, the agents' local files) is the platform's, not theirs
  LOCAL=()
  while IFS= read -r f; do [ -z "$f" ] || LOCAL+=(":(exclude,glob)**/${f#\*\*/}"); done \
    < <("$AGENT_HUB/bin/py" "$AGENT_HUB/bin/repo_guard.py" local)
  [ -z "$(sgit status --porcelain -- . ":(exclude).agent-memory" ${LOCAL[@]+"${LOCAL[@]}"})" ] || fail "$(hub_msg "the working tree is not clean (uncommitted changes or untracked files): clean it up yourself, then run again")"
else
  # No commits at all: the worktree for the notes needs one, so an empty one is made (--only: what may be staged stays so).
  # What is in the folder is its owner's to commit. The agents' files of this machine never are (sync-local-setup excludes
  # the installed ones' in every repo)
  exclude="$(sgit rev-parse --git-path info/exclude)"; mkdir -p "$(dirname "$exclude")"
  while IFS= read -r f; do
    ! grep -qxF "$f" "$exclude" 2>/dev/null || continue
    [ ! -s "$exclude" ] || [ -z "$(tail -c1 "$exclude")" ] || echo >> "$exclude"
    printf '%s\n' "$f" >> "$exclude"
  done < <("$AGENT_HUB/bin/py" "$AGENT_HUB/bin/repo_guard.py" local)
  sgit commit -q --only --allow-empty -m "chore: initial commit"
  [ -z "$(find . -mindepth 1 -maxdepth 1 -not -name .git | head -1)" ] \
    || hub_say "The files in the folder stay as they are, not committed: they are yours, or an agent's session's, to commit"
fi

if $RESUME; then
  hub_say "(Notes from a run that stopped are here; continuing, without redoing what is done)"
elif sgit show-ref --verify --quiet refs/heads/agent-memory; then
  fail "$(hub_msg "the agent-memory branch exists but the .agent-memory worktree does not: probably a run that failed halfway; clean up by hand first (git branch -D agent-memory), then run again")"
fi

if [ -z "$origin_url" ] && [ "$NO_REMOTE" != true ]; then
  # GH_OWNER: the settings' github.owner, read above
  outer_branch=$(sgit branch --show-current)
  push_again="git -C $(printf %q "$PROJ_PATH") push -u origin $(printf %q "$outer_branch")"
  sgit config --local brunna.creating "$GH_OWNER/$PROJ_NAME"
  gh repo create "$GH_OWNER/$PROJ_NAME" $VISIBILITY --source=. --remote=origin || {
    sgit config --local --unset brunna.creating
    fail "$(hub_msg "the GitHub repo {repo} was not created (see above). If a run that stopped made it already: {command}, then run this again" repo="$GH_OWNER/$PROJ_NAME" command="git -C $(printf %q "$PROJ_PATH") remote add origin git@github.com:$GH_OWNER/$PROJ_NAME.git && $push_again")"
  }
  sgit remote set-url origin "git@github.com:${GH_OWNER}/${PROJ_NAME}.git"
  sgit push -u origin "$outer_branch" \
    || fail "$(hub_msg "the GitHub repo is made and is this folder's origin, but the push failed (see above): {command}, then run this again" command="$push_again")"
  sgit config --local --unset brunna.creating
  origin_url=$(sgit remote get-url origin)
fi

if $NO_OWNER && [ -z "$origin_url" ]; then
  hub_say "No GitHub repo: {settings} has no github.owner, so {name} stays on this machine only. To create repos for later projects: gh auth login, then set github.owner" name="$PROJ_NAME" >&3
fi
if [ -n "$origin_url" ]; then
  hub_say "[1/11] Preconditions OK: {name} (external remote: {origin})" name="$PROJ_NAME" origin="$origin_url"
else
  hub_say "[1/11] Preconditions OK: {name} (no remote, stays local only)" name="$PROJ_NAME"
fi

if [ ! -e .agent-memory ]; then
  # --- 2. create the orphan worktree ---
  # -f: a worktree git still lists at this path, its folder gone, is no reason to stop
  sgit worktree add -f --orphan -b agent-memory .agent-memory -q
  hub_say "[2/11] Created the .agent-memory worktree (agent-memory branch, fully separate from the main branch)"

fi
# where the notes go, before anything below may send them: a copied folder's settings still name the original's repo.
# remote add isn't idempotent: in a run that goes on from one that stopped it may be set already
if sgit remote get-url "$MEMORY_REMOTE" >/dev/null 2>&1; then
  sgit remote set-url "$MEMORY_REMOTE" "$(mini_memory_url "$PROJ_NAME")"
else
  sgit remote add "$MEMORY_REMOTE" "$(mini_memory_url "$PROJ_NAME")"
fi

if ! sgit -C .agent-memory rev-parse -q --verify HEAD >/dev/null; then
  # --- 3. copy the skeleton, commit ---
  cp "$TEMPLATES/AGENT.md" .agent-memory/AGENT.md
  # the placeholder is content (the content language); the librarian rewrites it
  { printf '# STATE\n\n'; hub_content "> Maintained by the cross-project agent (the librarian), rewritten only when something substantive changes. It
> has not started running yet, so for now this file is only a placeholder."; echo; } > .agent-memory/STATE.md
  mkdir -p .agent-memory/memory
  touch .agent-memory/memory/.gitkeep
  # Rules enabled for every project (content in templates/rules/, put into CLAUDE.local.md by sync-local-setup.sh).
  # New projects get engineering registered by default since 2026-09-27 and multi-agent-review since 2026-10-27;
  # existing projects were all given them the same day.
  printf 'engineering\nmulti-agent-review\n' > .agent-memory/RULES
  sgit -C .agent-memory add -- AGENT.md STATE.md RULES memory/.gitkeep
  sgit -C .agent-memory commit -q -m "init: brunna memory skeleton (AGENT.md/STATE.md/memory)"
  hub_say "[3/11] Skeleton files in place and committed on the agent-memory branch"
fi

# --- 4. ignore .agent-memory/ ---
# Written into the local .git/info/exclude, not .gitignore: .gitignore gets committed, and not even the name
# `.agent-memory/` should go into the repo (whether it goes public later is undecided).
# sync-local-setup.sh (steps 5-6, every SessionStart, recover) also makes sure of this.
"$AGENT_HUB/bin/sync-local-setup.sh" --quiet . >/dev/null
sgit check-ignore -q .agent-memory || fail "$(hub_msg ".agent-memory is not ignored, stopping (otherwise git add -A would add it as an embedded repo)")"
hub_say "[4/11] .agent-memory/ is excluded in .git/info/exclude (.gitignore untouched)"

# --- 5-6. Local-only setup: the hooks (.claude/settings.local.json) and the agent-hub block in CLAUDE.local.md:
# neither goes into the repo (they contain the hub's path and names, which a public repo would leak).
# Handed to sync-local-setup.sh, the same logic as recover and every SessionStart.
setup_said="$("$AGENT_HUB/bin/sync-local-setup.sh" .)" || { setup_rc=$?; printf '%s\n' "$setup_said"; exit "$setup_rc"; }
[ -z "$setup_said" ] || printf '%s\n' "$setup_said"
# its warnings (a tracked rules file, this machine's paths in committed files) reach the person under --log too: a ⚠️
# line of its own, or the block a ⚠️ opens
[ -z "$LOG" ] || LC_ALL=C awk '/⚠️/ { block = !/^sync-local-setup:/; print; next } /^sync-local-setup:/ { block = 0 } block' \
  <<<"$setup_said" >&3
# say only what this runtime really has (with no coding agent there is neither; sync-local-setup said why)
rt_has() { "$AGENT_HUB/bin/py" "$AGENT_HUB/bin/hub-runtime" has "$1" >/dev/null 2>&1; }
if rt_has instructions && rt_has lifecycle; then
  hub_say "[5-6/11] Hooks and the rules-file block are in place (not version-controlled)"
elif rt_has instructions; then
  hub_say "[5-6/11] The rules-file block is in place (not version-controlled); this runtime has no hooks"
elif rt_has lifecycle; then
  hub_say "[5-6/11] Hooks are in place (not version-controlled); this runtime has no rules file"
else
  hub_say "[5-6/11] No hooks and no rules-file block: this runtime has neither ({settings} runtime.default)"
fi

# --- 7. commit nothing to the outer repo ---
# This used to commit .gitignore (with the tool's name in the message, even); now the local setup is all in
# ignored/excluded files, and this machinery never shows up in the project repo's history.
hub_say "[7/11] No changes to the outer repo, nothing committed"

# --- 8. create the bare repo on the hub machine, push the agent-memory branch ---
mini_sh "mkdir -p \"$GO_SH\" && git init --bare -q \"$GO_SH/${PROJ_NAME}-memory.git\""
# Note: the remote branch is deliberately named agent-memory like the local one, not main: a different name makes
# branch.agent-memory.merge point at refs/heads/main, which works (it's the only ref on the remote anyway) but looks
# like a misconfiguration, and people (or other agents) easily mistake it for a bug and go digging.
sgit -C .agent-memory push -u "$MEMORY_REMOTE" agent-memory:agent-memory -q
# The hub machine's git init.defaultBranch is main, so a new bare repo's HEAD points at refs/heads/main by default;
# but only agent-memory is ever pushed here, main never exists, HEAD dangles, and the plain git clone in the next
# step gets nothing. Point HEAD at the right branch explicitly.
mini_sh "git --git-dir=\"$GO_SH/${PROJ_NAME}-memory.git\" symbolic-ref HEAD refs/heads/agent-memory"
if on_mini; then   # this machine is the hub machine: say where, not "on the hub machine"
  hub_say "[8/11] Memory bare repo created ({path}), agent-memory branch pushed" path="$GO_REMOTE/$PROJ_NAME-memory.git"
else
  hub_say "[8/11] Bare repo created on the hub machine, agent-memory branch pushed"
fi

# --- 9. clone a working copy on the hub machine for the librarian ---
# without symlinks (core.symlinks=false): the librarian reads its files, and a committed link must not point it elsewhere
# cloned beside its place and moved there, so one that stops half-way leaves nothing in it; one that is there already is
# kept when it is a copy of these notes
mini_sh "set -e; c=~/.memory-copies/${PROJ_NAME}; b=\"$GO_SH/${PROJ_NAME}-memory.git\"; mkdir -p ~/.memory-copies
if [ -e \"\$c\" ]; then
  [ -e \"\$c/.git\" ] && git --git-dir=\"\$b\" cat-file -e \"\$(git -C \"\$c\" rev-parse -q --verify HEAD)\" 2>/dev/null && [ \"\$(git -C \"\$c\" remote get-url origin)\" -ef \"\$b\" ] || exit 3
else
  t=~/.memory-copies/.new-${PROJ_NAME}; rm -rf \"\$t\"; mkdir \"\$t\"; trap 'rm -rf \"\$t\"' EXIT
  git clone -q --config core.symlinks=false \"\$b\" \"\$t/c\" && mv \"\$t/c\" \"\$c\"
fi" || { rc=$?
  [ $rc != 3 ] || fail "$(hub_msg "{path} is there and isn't a copy of this project's notes: move it away, then run this again" path="~/.memory-copies/$PROJ_NAME")"
  exit $rc; }
if on_mini; then
  hub_say "[9/11] Cloned the librarian's memory copy to ~/.memory-copies/{name}" name="$PROJ_NAME"
else
  hub_say "[9/11] Cloned the librarian's memory copy on the hub machine to ~/.memory-copies/{name}" name="$PROJ_NAME"
fi

# --- 10. add to the mirror-backup list only when there's an external origin ---
# (what the config takes there, bin/config-check: one more line it refuses would make the whole config invalid)
if [ -n "$origin_url" ] && ! [[ "$origin_url" =~ ^(git@[A-Za-z0-9_.-]+:|https://[A-Za-z0-9_.-]+/)[A-Za-z0-9_./-]+$ ]]; then
  hub_say "[10/11] The mirror backup takes no remote such as {origin}, not added to it" origin="$origin_url"
elif [ -n "$origin_url" ]; then
  source "$AGENT_HUB/bin/hubpaths.sh"
  touch "$HUB_CONFIG/mirror-list.txt"
  if ! grep -qxF "$origin_url" "$HUB_CONFIG/mirror-list.txt"; then
    echo "$origin_url" >> "$HUB_CONFIG/mirror-list.txt"
  fi
  hub_say "[10/11] Added to the mirror-backup list"
else
  hub_say "[10/11] No external remote, not added to the mirror-backup list"
fi

# --- 11. register in agent-hub's project registry projects/<name>.yaml (always, origin or not) ---
manifest_origin="${origin_url:-(native)}"
# ONBOARD_REGISTRY_EXTRA (JSON): fields the caller wants registered too (create-idea-sandbox.sh's type: idea etc.),
# in the same commit as the registration, so there's no window of "registered but the fields not filled in yet"
"$AGENT_HUB/bin/py" "$AGENT_HUB/bin/registry.py" add "$PROJ_NAME" "$PROJ_PATH" "$manifest_origin" \
    "$GO_REMOTE/${PROJ_NAME}-memory.git" ${ONBOARD_REGISTRY_EXTRA:+--extra "$ONBOARD_REGISTRY_EXTRA"} \
  || fail "$(hub_msg "adding to the project registry failed (projects/{name}.yaml)" name="$PROJ_NAME")"
register_rest
