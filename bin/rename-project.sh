#!/usr/bin/env bash
# Rename an onboarded project end to end: the agent-hub registry entry, the memory bare repo on the hub machine, the
# librarian's ~/.memory-copies copy, the librarian checkpoint, the mirror backup, the local folder (renamed along by
# default, following the ~/workspace/<name> convention), legacy-paths.tsv. When run on the hub machine (the norm
# since 2026-10-15), the hub machine's steps are done locally; when run on the laptop, they go over ssh. The memory
# history is kept in full: it is only moved, not rebuilt.
#
# Data outside its folders that is its own by a folder named after it (registry data:, ~/<old>/models): that folder
# moves to the same place named <new>, its old path left as a link, its data: and secrets: paths following; a new path
# that exists is refused before anything moves. A registry commit the config repo refuses (its pre-commit runs config
# check) is said, left staged with the command to finish, and the rename exits 1.
#
# Not done here: renaming the GitHub repo (do it first on GitHub / in the project's own session); renaming things in
# the project's code (the project's own business).
#
# origin: with --origin <URL> that isn't the repo's own origin (fetch or push URL), the repo's origin is re-pointed to
# it, fetch and push both (every url and pushurl of origin replaced), as the project (project_git.py repoint-origin:
# sandboxed when it is), after the hub machine's step and before the folder moves (the registry still names the old
# folder, which the sandbox is made from); one that fails is said with the command to do it by hand, the rename goes
# on, and it exits 1. Without --origin the registry and mirror-list take the repo's origin as it is, and a repo whose
# origin isn't the registry's paths.origin is said in the dry-run.
# The mirror backup: when origin changes, the old URL's mirror (~/git-origin/mirrors/<name>.git) is never re-pointed
# (the next mirror-backup's `remote update --prune` would drop whatever the new repo lacks: a new public repo holds
# less than the old private one). It is moved aside to <name>.before-<new>.git, which mirror-backup never touches, and
# the new URL gets a mirror of its own at the next run. Keeping or deleting the old one is the owner's call. A repo
# left with no origin ("(native)") changes neither the mirror nor mirror-list.
#
# Fails outright, without guessing, when a precondition is not met:
#   - <old> is in the project registry (projects/*.yaml), <new> is not
#   - the local folder exists and the main repo has no uncommitted changes to tracked files
#   - .agent-memory is clean and already pushed
#   - the new origin (--origin, else the repo's own) can be reached
#   - neither the new path nor the new path on the hub machine exists yet
#
# Claude sessions open in that project must be closed first: once the folder moves, their working directory is gone.
# With --apply, if any process still has its working directory in the old folder, it refuses outright (when a project
# was renamed on 2026-09-27 this was not blocked, and an open session had its working directory moved away).
#
# Usage: rename-project.sh <old> <new> [--path <new local path>] [--origin <new URL>] [--apply]
#   Without --apply it only prints what it would do. Without --path, a folder named after the old name is renamed
#   to the new name.
set -euo pipefail

HUB="${AGENT_HUB_ROOT:-$(cd "$(dirname "$0")/.." && pwd)}"
source "$(dirname "$0")/hubpaths.sh"
MIRRORS="$HUB_CONFIG/mirror-list.txt"
LEGACY="$HUB_DATA/legacy-paths.tsv"
. "$HUB/bin/minilib.sh"

fail() { echo "rename-project: $1" >&2; exit 1; }

[ $# -ge 2 ] || fail "$(hub_msg "usage: rename-project.sh <old> <new> [--path <new local path>] [--origin <new URL>] [--apply]")"
OLD="$1"; NEW="$2"; shift 2
NEW_PATH=""; NEW_ORIGIN=""; APPLY=false
while [ $# -gt 0 ]; do
  case "$1" in
    --path) NEW_PATH="$2"; shift 2 ;;
    --origin) NEW_ORIGIN="$2"; shift 2 ;;
    --apply) APPLY=true; shift ;;
    *) fail "$(hub_msg "unknown argument: {arg}" arg="$1")" ;;
  esac
done
[[ "$NEW" =~ ^[a-z0-9][a-z0-9-]*$ ]] || fail "$(hub_msg "the new name may only use lowercase letters, digits and -: {name}" name="$NEW")"

ROSTER=$("$HUB/bin/py" "$HUB/bin/hubconf.py" roster)
row=$(awk -F'\t' -v n="$OLD" '$1==n' <<<"$ROSTER")
[ -n "$row" ] || fail "$(hub_msg "'{name}' is not in the project registry" name="$OLD")"
awk -F'\t' -v n="$NEW" '$1==n{f=1} END{exit !f}' <<<"$ROSTER" && fail "$(hub_msg "'{name}' is already registered" name="$NEW")"
OLD_PATH=$(echo "$row" | cut -f2); OLD_ORIGIN=$(echo "$row" | cut -f3)
if [ -z "$NEW_PATH" ]; then
  # when the folder name is the project name (the ~/workspace/<name> convention), rename it along
  [ "$(basename "$OLD_PATH")" = "$OLD" ] && NEW_PATH="$(dirname "$OLD_PATH")/$NEW" || NEW_PATH="$OLD_PATH"
fi

[ -d "$OLD_PATH/.agent-memory" ] || fail "$(hub_msg "{path}/.agent-memory does not exist" path="$OLD_PATH")"
memory_checkout "$OLD_PATH/.agent-memory" || fail "$(hub_msg "{path}/.agent-memory is not a checkout of {branch}" path="$OLD_PATH" branch="$MEMORY_BRANCH")"
[ -z "$(git -C "$OLD_PATH" status --porcelain --untracked-files=no)" ] || fail "$(hub_msg "{path} has uncommitted changes to tracked files; deal with them first" path="$OLD_PATH")"
[ -z "$(git -C "$OLD_PATH/.agent-memory" status --porcelain)" ] || fail "$(hub_msg ".agent-memory has uncommitted changes; sync it first")"
git -C "$OLD_PATH/.agent-memory" fetch -q "$MEMORY_REMOTE"
[ "$(git -C "$OLD_PATH/.agent-memory" rev-list --count @{u}..HEAD)" = 0 ] || fail "$(hub_msg ".agent-memory has commits that are not pushed")"
[ "$NEW_PATH" = "$OLD_PATH" ] || [ ! -e "$NEW_PATH" ] || fail "$(hub_msg "{path} already exists" path="$NEW_PATH")"

# the repo's origin, read as the project (its .git is the project's to write)
origin_json=$("$HUB/bin/py" "$HUB/bin/project_git.py" origin "$OLD") \
  || fail "$(hub_msg "{path}: its origin can't be read (see above); nothing was changed" path="$OLD_PATH")"
CUR_ORIGIN=$("$HUB/bin/py" -I -c 'import json,sys; print(json.load(sys.stdin)["url"] or "(native)")' <<<"$origin_json")
CUR_URLS=$("$HUB/bin/py" -I -c 'import json,sys; d=json.load(sys.stdin); print(" ".join(d.get("urls") or []) or d["url"] or "(native)")' <<<"$origin_json")
CUR_PUSH=$("$HUB/bin/py" -I -c 'import json,sys; d=json.load(sys.stdin); print(" ".join(d["push"]) or d["url"] or "(native)")' <<<"$origin_json")
GIVEN_ORIGIN="$NEW_ORIGIN"
NEW_ORIGIN="${NEW_ORIGIN:-$CUR_ORIGIN}"
# re-pointed when --origin names another URL than the one it fetches from or pushes to
REPOINT=false
if [ -n "$GIVEN_ORIGIN" ] && { [ "$CUR_URLS" != "$GIVEN_ORIGIN" ] || [ "$CUR_PUSH" != "$GIVEN_ORIGIN" ]; }; then REPOINT=true; fi
if [ "$NEW_ORIGIN" != "(native)" ]; then
  git ls-remote -q "$NEW_ORIGIN" HEAD >/dev/null 2>&1 || fail "$(hub_msg "cannot reach {origin}" origin="$NEW_ORIGIN")"
fi
OLD_MIRROR_NAME=$(basename "$OLD_ORIGIN" .git)
# the old URL's mirror is kept as it is, aside, when origin changes (see the header)
ASIDE=""
[ "$OLD_ORIGIN" = "(native)" ] || [ "$NEW_ORIGIN" = "(native)" ] || [ "$OLD_ORIGIN" = "$NEW_ORIGIN" ] \
  || ASIDE="$OLD_MIRROR_NAME.before-$NEW.git"
# the mirrors' folder on the hub machine, as mirror-backup.sh finds it (hub.json git_origin); a ~ path is expanded there
GO_MIRRORS="$(hub_json_get git_origin || true)"; GO_MIRRORS="${GO_MIRRORS:-~/git-origin}/mirrors"
case "$GO_MIRRORS" in "~/"*) go_mirrors="~/$(printf %q "${GO_MIRRORS#"~/"}")" ;; *) go_mirrors=$(printf %q "$GO_MIRRORS") ;; esac

mini_sh "[ -d ~/git-origin/$OLD-memory.git ] && [ ! -e ~/git-origin/$NEW-memory.git ] && [ ! -e ~/.memory-copies/$NEW ]" \
  || fail "$(hub_msg "on the hub machine, the old bare repo is missing or a path with the new name already exists")"
# The hub's own scripts on the hub machine: from another machine taken to sit where this machine's does under home
# (as the checkpoint's path below)
case "$HUB" in
  "$HOME"/*) on_mini && hubdir=$(printf %q "$HUB") || hubdir="~/$(printf %q "${HUB#"$HOME"/}")" ;;
  *) hubdir=$(printf %q "$HUB") ;;
esac
# a project with a switch record (docs/design/git-broker.md, "Switch state", S1) is renamed only switched off: the
# order is `brunna git-broker off`, the rename, then `brunna git-broker rebuild`
rc=0; recorded=$(mini_sh "$hubdir/bin/py $hubdir/bin/switch_state.py recorded $(printf %q "$OLD") $(printf %q "$NEW")") || rc=$?
case "$rc" in
  1) ;;
  0) fail "$(hub_msg "{names} has a switch record: run brunna git-broker off {names} first, then the rename, then brunna git-broker rebuild; nothing was changed" names="$(echo $recorded)")" ;;
  *) fail "$(hub_msg "the hub machine's switch records can't be read; nothing was changed")" ;;
esac
# its runtime folder (<services_root>/<name>: what its long-running services run in, its data and secrets under it)
# moves along, first of all, and the old path is left as a link to the new one, so paths already handed to other
# projects keep working; a folder that is itself a link (another disk) moves as the link
RUNTIMES=$(mini_sh "$hubdir/bin/py $hubdir/bin/hubconf.py path services_root") \
  || fail "$(hub_msg "the hub machine's services_root can't be read; nothing was changed")"
o=$(printf %q "$RUNTIMES/$OLD"); n=$(printf %q "$RUNTIMES/$NEW")
RUNTIME_STATE=$(mini_sh "if [ -L $o ] && [ \"\$(readlink $o)\" = $(printf %q "$NEW") ] && [ -e $n ]; then echo moved
elif [ -e $n ] || [ -L $n ]; then echo taken
elif [ -e $o ] || [ -L $o ]; then echo move
else echo none; fi") || fail "$(hub_msg "the hub machine can't be asked about {path}; nothing was changed" path="$RUNTIMES/$OLD")"
case "$RUNTIME_STATE" in
  move) runtime_line="$(hub_msg "mv {old} → {new}, and {old} left as a link to it" old="$RUNTIMES/$OLD" new="$RUNTIMES/$NEW")" ;;
  moved) runtime_line="$(hub_msg "already moved to {new} (an earlier run)" new="$RUNTIMES/$NEW")" ;;
  taken) fail "$(hub_msg "on the hub machine, {path} already exists" path="$RUNTIMES/$NEW")" ;;
  *) runtime_line="$(hub_msg "(no runtime folder)")" ;;
esac
# its data outside its folders that is its own by a folder named after it (registry data:, project_data.named_folder:
# ~/<old>/models) moves too, that folder (the topmost named <old>) to the same place named <new>, with a link left as
# the runtime folder's; several paths in one folder move it once. Its data: and secrets: paths follow in the registry.
# On the hub machine, where the data is
DATA_PLAN=$("$HUB/bin/py" "$HUB/bin/registry.py" rename-data "$OLD" "$NEW") \
  || fail "$(hub_msg "the data folders named after {name} can't move this way (see above); nothing was changed" name="$OLD")"
# a ~/ path quoted for the hub machine's shell, its ~ left to expand there
hub_q() { case "$1" in "~/"*) echo "~/$(printf %q "${1#"~/"}")" ;; *) printf %q "$1" ;; esac; }
DATA_SRC=(); DATA_DST=(); DATA_STATE=()
while IFS=$'\t' read -r src dst; do
  [ -n "$src" ] || continue
  o=$(hub_q "$src"); n=$(hub_q "$dst")
  state=$(mini_sh "if [ -L $o ] && [ \"\$(readlink $o)\" = $(printf %q "$NEW") ] && [ -e $n ]; then echo moved
elif [ -e $n ] || [ -L $n ]; then echo taken
elif [ -e $o ] || [ -L $o ]; then echo move
else echo none; fi" </dev/null) || fail "$(hub_msg "the hub machine can't be asked about {path}; nothing was changed" path="$src")"
  [ "$state" != taken ] || fail "$(hub_msg "on the hub machine, {path} already exists; nothing was changed" path="$dst")"
  DATA_SRC+=("$src"); DATA_DST+=("$dst"); DATA_STATE+=("$state")
done <<<"$DATA_PLAN"
REFS=$("$HUB/bin/py" "$HUB/bin/registry.py" rename-refs "$OLD" "$NEW") || fail "$(hub_msg "the registry can't be read; nothing was changed")"
LITS=$("$HUB/bin/py" "$HUB/bin/registry.py" rename-literals "$OLD")
# a venv writes its own absolute path into its scripts: one in a folder that moves keeps working only through the old
# path, so each is rebuilt after the move (12-02: 65 scripts of two venvs ran through the transition links)
VENVS=$({ find "$OLD_PATH" -maxdepth 3 -name pyvenv.cfg -not -path "*/node_modules/*" 2>/dev/null || true; } | sed 's|/pyvenv.cfg$||' | sort)
if [ "$RUNTIME_STATE" = move ]; then   # -L: a runtime folder that is a link (another disk) is searched too
  VENVS="$VENVS
$({ mini_sh "find -L $o -maxdepth 3 -name pyvenv.cfg 2>/dev/null" || true; } | sed 's|/pyvenv.cfg$||' | sort)"
fi
VENVS=$(echo "$VENVS" | sed '/^$/d' | tr '\n' ' ')

# remote: the name of the git remote (a token)
if [ "$NEW_PATH" != "$OLD_PATH" ]; then folder="mv $OLD_PATH → $NEW_PATH + git worktree repair"
else folder="$(hub_msg "the local folder stays where it is")"; fi
hub_say "rename-project: {old} → {new}
  projects/<name>.yaml    name {old} → {new}
                          path {old_path} → {new_path}
                          origin {old_origin} → {new_origin}
                          memory ~/git-origin/{old}-memory.git → ~/git-origin/{new}-memory.git
  mirror-list.txt         {old_origin} → {new_origin}
  hub machine             mv ~/git-origin/{old}-memory.git → {new}-memory.git
                          mv ~/.memory-copies/{old} → ~/.memory-copies/{new} (origin points at the new bare repo)
                          mv .state/{old}.sha → {new}.sha
                          mirrors/{old_mirror}.git kept as it is (if origin changes: moved aside, see below)
  this machine            remote {remote} → {url}
                          {folder}
  runtime folder          {runtime}
  other entries           consumes and callers naming {old}: {refs}
  by hand                 service run/env strings that spell the runtime folder out: {lits}
                          venvs to rebuild after the move (their scripts name the old path): {venvs}" \
  old="$OLD" new="$NEW" old_path="$OLD_PATH" new_path="$NEW_PATH" old_origin="$OLD_ORIGIN" new_origin="$NEW_ORIGIN" \
  old_mirror="$OLD_MIRROR_NAME" remote="$MEMORY_REMOTE" url="$(mini_memory_url "$NEW")" folder="$folder" \
  runtime="$runtime_line" refs="${REFS:-$(hub_msg "none")}" lits="${LITS:-$(hub_msg "none")}" venvs="${VENVS:-$(hub_msg "none")}"
for i in ${DATA_SRC[@]+"${!DATA_SRC[@]}"}; do
  case "${DATA_STATE[$i]}" in
    move) line="$(hub_msg "mv {old} → {new}, and {old} left as a link to it" old="${DATA_SRC[$i]}" new="${DATA_DST[$i]}")" ;;
    moved) line="$(hub_msg "already moved to {new} (an earlier run)" new="${DATA_DST[$i]}")" ;;
    *) line="$(hub_msg "{old} isn't there: only the paths are renamed, to {new}" old="${DATA_SRC[$i]}" new="${DATA_DST[$i]}")" ;;
  esac
  hub_say "  data folder             {line}; its data: and secrets: paths follow" line="$line"
done
if $REPOINT; then
  hub_say "  origin                  {path}: origin {cur} → {new} (fetch and push)" path="$OLD_PATH" cur="$CUR_PUSH" new="$NEW_ORIGIN"
elif [ -z "$GIVEN_ORIGIN" ] && { [ "$CUR_ORIGIN" != "$OLD_ORIGIN" ] || [ "$CUR_PUSH" != "$CUR_ORIGIN" ]; }; then
  hub_say "Note: {path}'s origin ({cur}, pushes to {push}) is not the registry's paths.origin ({reg}): the registry and mirror-list take {cur}. To point the repo somewhere else, give --origin <URL>" \
    path="$OLD_PATH" cur="$CUR_ORIGIN" push="$CUR_PUSH" reg="$OLD_ORIGIN"
fi
[ -z "$ASIDE" ] || hub_say "  mirror backup           mirrors/{old}.git (of {url}) moved aside to {aside}, never updated or pruned again; the new URL gets its own mirror. Keeping or deleting the old one is yours to decide" \
  old="$OLD_MIRROR_NAME" url="$OLD_ORIGIN" aside="$ASIDE"
# the platform credentials that move, if any (they are on the hub machine: listed here only when this is it)
! on_mini || "$HUB/bin/py" "$HUB/bin/credentials.py" rename "$OLD" "$NEW"
$APPLY || { hub_say "(dry-run; add --apply to carry it out)"; exit 0; }

if [ "$NEW_PATH" != "$OLD_PATH" ]; then
  # Working directories in this folder or any subfolder (a session in a worktree has its own in a subfolder: 10-25
  # review). hubconf asks lsof where there is one, else reads /proc (common on Linux), and says "?" when the listing failed or
  # hasn't its own process: an lsof that fails is never "nobody is using it" (lsof's own exit can't tell the two)
  users=$("$HUB/bin/py" "$HUB/bin/hubconf.py" cwd-users "$OLD_PATH") ||
    users="? ($(hub_msg "which processes work there can't be found out"))"
  users="${users:+$users }"   # the message puts its text right after the list
  # a dedicated exit code (75 = EX_TEMPFAIL, "in use right now"): the caller (project-rename.py) checks the code,
  # not the wording
  [ -z "$users" ] || { hub_say "rename-project: processes still have their working directory in {path}: {users}(close that project's agent sessions / terminal tabs first, then run again)" path="$OLD_PATH" users="$users" >&2; exit 75; }
fi

# --- the runtime folder, first: if it can't move, nothing else has ---
if [ "$RUNTIME_STATE" = move ]; then
  mini_bash_stdin <<EOF || fail "$(hub_msg "moving the runtime folder {old} → {new} failed (see above); nothing else was changed, so fix that and run again" old="$RUNTIMES/$OLD" new="$RUNTIMES/$NEW")"
set -euo pipefail
[ ! -e $n ] && [ ! -L $n ] || { echo "$n exists" >&2; exit 1; }
mv $o $n
ln -s $(printf %q "$NEW") $o
EOF
  hub_say "[hub machine] runtime folder moved to {new}; {old} links to it until the projects holding its paths have moved (then remove the link)" old="$RUNTIMES/$OLD" new="$RUNTIMES/$NEW"
fi
RUNTIME_MOVED=(); [ "$RUNTIME_STATE" = none ] || RUNTIME_MOVED=(--runtime-moved)
FOLDERS_MOVED=false; [ "$RUNTIME_STATE" != move ] || FOLDERS_MOVED=true

# --- the data folders named after it, next: every new path checked before the first moves ---
data_check=""; data_move=""; data_moving=""
for i in ${DATA_SRC[@]+"${!DATA_SRC[@]}"}; do
  [ "${DATA_STATE[$i]}" = move ] || continue
  o=$(hub_q "${DATA_SRC[$i]}"); n=$(hub_q "${DATA_DST[$i]}")
  data_check="$data_check
[ ! -e $n ] && [ ! -L $n ] || { echo $(printf %q "${DATA_DST[$i]} exists") >&2; exit 1; }"
  data_move="$data_move
mv $o $n
ln -s $(printf %q "$NEW") $o"
  data_moving="$data_moving ${DATA_SRC[$i]}"
done
if [ -n "$data_move" ]; then
  if [ "$RUNTIME_STATE" = move ]; then
    data_failed="$(hub_msg "moving the data folders on the hub machine stopped (see above): one already moved is linked from its old path, and nothing else was changed but the runtime folder; fix that and run again, which carries on from there")"
  else
    data_failed="$(hub_msg "moving the data folders on the hub machine stopped (see above): one already moved is linked from its old path, and nothing else was changed; fix that and run again, which carries on from there")"
  fi
  mini_bash_stdin <<EOF || fail "$data_failed"
set -euo pipefail
$data_check
$data_move
EOF
  hub_say "[hub machine] data folders moved:{folders}; each old path links to its new one" folders="$data_moving"
  FOLDERS_MOVED=true
fi

# --- hub machine ---
# The librarian's checkpoint (<name>.sha) is in the hub's run state (hubpaths.sh HUB_STATE). From another machine the
# hub machine's hub is taken to sit where this machine's does under home, the same assumption as the other ~ paths
# sent there
case "$HUB_STATE" in
  "$HOME"/*) on_mini && ckpt=$(printf %q "$HUB_STATE") || ckpt="~/$(printf %q "${HUB_STATE#"$HOME"/}")" ;;
  *) ckpt=$(printf %q "$HUB_STATE") ;;
esac
# The copy is moved holding its writer lock (bin/memlock.py: refused at once while the librarian, the registrar,
# consolidate or a restore writes in it), and not while a restore that stopped waits to be finished (its record is
# named after the old name). The hub's own scripts on the hub machine: the same assumption as the checkpoint's
unfinished=$(printf %q "$(hub_msg "a restore of {name} didn't finish; run brunna state restore {name} first" name="$OLD")")
# exit 75 from memlock (busy) or 74 (a restore to finish): nothing was moved; anything else may have moved part of it
mini_bash_stdin <<EOF || { rc=$?; ! $FOLDERS_MOVED || hub_say "Note: the runtime and data folders moved above stay moved, links left; a run again finds them moved" >&2; [ $rc = 75 ] || [ $rc = 74 ] && fail "$(hub_msg "nothing was moved on the hub machine (see above); try again")"; fail "$(hub_msg "moving the memory repo and copy on the hub machine stopped partway (see above): check ~/git-origin and ~/.memory-copies there before trying again")"; }
set -euo pipefail
export RENAME_UNFINISHED=$unfinished
$hubdir/bin/py $hubdir/bin/memlock.py hold ~/.memory-copies/$OLD --who rename -- bash -c '
set -euo pipefail
[ ! -e $ckpt/restore/$OLD/record.json ] || { echo "\$RENAME_UNFINISHED" >&2; exit 74; }
mv ~/git-origin/$OLD-memory.git ~/git-origin/$NEW-memory.git
mv ~/.memory-copies/$OLD ~/.memory-copies/$NEW
git -C ~/.memory-copies/$NEW remote set-url origin ~/git-origin/$NEW-memory.git
git -C ~/.memory-copies/$NEW fetch -q origin
[ -f $ckpt/$OLD.sha ] && mv $ckpt/$OLD.sha $ckpt/$NEW.sha || true
# what was written of its sandbox settings, and what of the user was kept; what stays behind is never put back elsewhere
$hubdir/bin/py $hubdir/bin/render-project-settings.py --renamed $OLD $NEW $(printf %q "$NEW_PATH") || true
# the platform credentials and their statuses (bin/credentials.py rename: nothing moves unless every place is free)
$hubdir/bin/py $hubdir/bin/credentials.py rename $OLD $NEW --apply
'
EOF
# The old URL's mirror, moved aside (never re-pointed: the header). Only when origin really was a URL: a project
# without a remote has origin "(native)", which once went straight into the remote script, a bash syntax error after
# the mv before it had run (the 10-25 idea-upgrade trial run; idea sandboxes have no remote)
if [ -n "$ASIDE" ]; then
  a=$(printf %q "$ASIDE"); m=$(printf %q "$OLD_MIRROR_NAME.git")
  # exit 3: there is no mirror of it there to move
  rc=0; mini_bash_stdin <<EOF || rc=$?
set -euo pipefail
[ -d $go_mirrors/$m ] || exit 3
[ ! -e $go_mirrors/$a ] || { echo "$GO_MIRRORS/$ASIDE exists" >&2; exit 1; }
mv $go_mirrors/$m $go_mirrors/$a
EOF
  case "$rc" in
    0) ;;
    3) hub_say "Note: no mirror {old}.git in {dir}, so none was moved aside; if the old one is kept elsewhere, move it out of the mirrors' folder by hand" old="$OLD_MIRROR_NAME" dir="$GO_MIRRORS" ;;
    *) hub_say "Note: the old mirror {old}.git couldn't be moved aside (see above): move it out of {dir} by hand before the next mirror backup" old="$OLD_MIRROR_NAME" dir="$GO_MIRRORS" ;;
  esac
fi
hub_say "[hub machine] bare repo / ~/.memory-copies / checkpoint / mirror renamed"

# --- local ---
# origin, as the project, while the registry still names the folder it is in (the sandbox is made from it); the hub
# machine's part is done by now, so one that fails is said, with the command, and the rest goes on
REPOINT_FAILED=false
if $REPOINT; then
  if "$HUB/bin/py" "$HUB/bin/project_git.py" repoint-origin "$OLD" "$NEW_ORIGIN"; then
    hub_say "[local] origin → {url} (fetch and push)" url="$NEW_ORIGIN"
  else
    REPOINT_FAILED=true
    hub_say "⚠️ {path}: origin couldn't be re-pointed to {url} (see above); the rename goes on. Once it is done, in the new folder: {command}" \
      path="$OLD_PATH" url="$NEW_ORIGIN" command="git remote set-url origin $(printf %q "$NEW_ORIGIN") && git config --unset-all remote.origin.pushurl" >&2
  fi
fi
git -C "$OLD_PATH" remote set-url "$MEMORY_REMOTE" "$(mini_memory_url "$NEW")"
if [ "$NEW_PATH" != "$OLD_PATH" ]; then
  # every worktree of the repo, not only the notes': the ones inside the folder move with it, the others stay where they
  # are, and either way both sides name the other by its path
  OLD_REAL="$(cd "$OLD_PATH" && pwd -P)"
  worktrees=()
  while IFS= read -r line; do
    case "$line" in "worktree "*) worktrees+=("${line#worktree }") ;; esac
  done < <(git -C "$OLD_PATH" worktree list --porcelain)
  mkdir -p "$(dirname "$NEW_PATH")"
  mv "$OLD_PATH" "$NEW_PATH"
  NEW_REAL="$(cd "$NEW_PATH" && pwd -P)"
  lost=()
  for wt in "${worktrees[@]}"; do
    case "$wt" in
      "$OLD_REAL") continue ;;
      "$OLD_REAL"/*) wt="$NEW_REAL${wt#"$OLD_REAL"}" ;;
      "$OLD_PATH"/*) wt="$NEW_REAL${wt#"$OLD_PATH"}" ;;
    esac
    if [ ! -d "$wt" ] || ! git -C "$NEW_PATH" worktree repair "$wt" >/dev/null 2>&1; then
      lost+=("$wt")   # on a disk that isn't here now, or removed by hand
      continue
    fi
    # a session's links into the project's folder (worktree-memory.sh made them: the notes, the local-only files)
    while IFS= read -r -d '' link; do
      to="$(readlink "$link")"
      case "$to" in
        "$OLD_PATH"/*) ln -sfn "$NEW_PATH${to#"$OLD_PATH"}" "$link" ;;
        "$OLD_REAL"/*) ln -sfn "$NEW_REAL${to#"$OLD_REAL"}" "$link" ;;
      esac
    done < <(find "$wt" -maxdepth 2 -type l -print0 2>/dev/null)
  done
  for wt in ${lost[@]+"${lost[@]}"}; do
    hub_say "Note: the worktree {path} can't be reached now, so it still names the old folder. Once it can: {command}" path="$wt" command="git -C $(printf %q "$NEW_PATH") worktree repair $(printf %q "$wt")"
  done
fi
git -C "$NEW_PATH/.agent-memory" fetch -q "$MEMORY_REMOTE"
[ "$(git -C "$NEW_PATH/.agent-memory" rev-parse HEAD)" = "$(git -C "$NEW_PATH/.agent-memory" rev-parse @{u})" ] \
  || fail "$(hub_msg "after the move, .agent-memory does not match the hub machine; stopping for a manual check")"
"$HUB/bin/sync-local-setup.sh" --quiet "$NEW_PATH" >/dev/null || true
# The coding agents' records named after the folder's path (sessions' transcripts, auto memory) move with it, their old
# names left as links (runtime_ports.folder_moved: each adapter's own): sessions the Desktop app keeps at the old path
# then read the one copy there is (12-02: copied records forked)
if [ "$NEW_PATH" != "$OLD_PATH" ]; then
  moved=$("$HUB/bin/py" "$HUB/bin/runtime_ports.py" folder-moved "$OLD_PATH" "$NEW_PATH") \
    || fail "$(hub_msg "moving the coding agents' records of the folder stopped partway (see above); the folder itself has moved: check their records folder before going on")"
  while IFS=$'\t' read -r rec dest backup; do
    [ -n "$rec" ] || continue
    if [ "$rec" = skipped ]; then
      hub_say "[local] the coding agents' records of the folder were left where they are: {why}" why="$dest"
    elif [ -n "$backup" ]; then
      hub_say "[local] {dest} already existed: what it lacked was added, the old record kept as {backup}" dest="$dest" backup="$backup"
    fi
  done <<<"$moved"
  hub_say "[local] the coding agents' records of the folder moved to the new path, their old names linked to them"
  hub_say "Note: if this project has project-scoped MCP servers (claude mcp list), their settings are stored under the old path; add them again in the new folder"
fi
# the old path stays as a link to the new one: the Desktop app keeps each session's folder as it was when it started,
# and a session reopened there must find its folder (brunna takes it as the new name: it reads the real path). It is
# recorded in legacy-paths.tsv; remove it once no session of the app has its folder there
if [ "$NEW_PATH" != "$OLD_PATH" ] && [ ! -e "$OLD_PATH" ] && [ ! -L "$OLD_PATH" ]; then
  ln -s "$NEW_PATH" "$OLD_PATH" && hub_say "[local] {old} left as a link to {new}, for sessions the app keeps there (remove it once none is left)" old="$OLD_PATH" new="$NEW_PATH"
fi
hub_say "[local] remote / folder / worktree updated"

# --- registry ---
# the project registry is the source of truth (jobs, services, privacy labels are all in it and move together)
"$HUB/bin/py" "$HUB/bin/registry.py" rename "$OLD" "$NEW" "$NEW_PATH" "$NEW_ORIGIN" "~/git-origin/$NEW-memory.git" ${RUNTIME_MOVED[@]+"${RUNTIME_MOVED[@]}"} \
  || fail "$(hub_msg "renaming the registry entry failed (projects/{old}.yaml → {new}.yaml); the other steps are done, so fix the registry entry by hand" old="$OLD" new="$NEW")"
# transcripts under the old name count toward the new name: rename it in legacy-paths.tsv and record the old path
# that moved away too
awk -F'\t' -v OFS='\t' -v o="$OLD" -v n="$NEW" '$1==o{$1=n} {print}' "$LEGACY" > "$LEGACY.tmp" && mv "$LEGACY.tmp" "$LEGACY"
[ "$NEW_PATH" != "$OLD_PATH" ] && printf '%s\t%s\t%s\n' "$NEW" "$OLD_PATH" "$(hub_msg "where it was before the rename ({old})" old="$OLD")" >> "$LEGACY"
if [ "$OLD_ORIGIN" != "$NEW_ORIGIN" ] && [ "$NEW_ORIGIN" != "(native)" ] && grep -qxF "$OLD_ORIGIN" "$MIRRORS"; then
  { grep -vxF "$OLD_ORIGIN" "$MIRRORS" || true; } > "$MIRRORS.tmp"   # grep exits 1 when it was the only line
  echo "$NEW_ORIGIN" >> "$MIRRORS.tmp"; mv "$MIRRORS.tmp" "$MIRRORS"
fi
"$HUB/bin/gen-index-roster.sh"
refs_files=(); for r in $REFS; do refs_files+=("projects/$r.yaml"); done
commit=("$HUB/bin/commit-hub-files.sh" "rename project $OLD → $NEW (rename-project.sh)"
    "projects/$OLD.yaml" "projects/$NEW.yaml" "projects/$OLD" "projects/$NEW" ${refs_files[@]+"${refs_files[@]}"}
    legacy-paths.tsv mirror-list.txt index.md)
# a refused commit (the config repo's pre-commit runs config check) leaves the change staged: said, with the command to
# finish, and the rename exits 1
COMMIT_FAILED=false
if ! "${commit[@]}"; then
  COMMIT_FAILED=true
  sq="'\\''"; again="$(for a in "${commit[@]}"; do printf "'%s' " "${a//"'"/$sq}"; done)"
  if ! git -C "$HUB_CONFIG" diff --cached --quiet -- "${commit[@]:2}" 2>/dev/null; then
    hub_say "⚠️ the registry change is staged in {dir} but not committed (see above). Fix what refused it, then: {command}" \
      dir="$HUB_CONFIG" command="$again" >&2
  else
    hub_say "⚠️ committing the registry change in {dir} failed (see above): check it is committed and pushed, else once fixed: {command}" \
      dir="$HUB_CONFIG" command="$again" >&2
  fi
fi
hub_say "Done: {old} → {new}. Open a new agent session in {path} (the old session's working directory is gone)." old="$OLD" new="$NEW" path="$NEW_PATH"
# its services come up under the new name at the next render (every 15 minutes); a sandboxed one is denied its moved
# folder until then
[ "$RUNTIME_STATE" = none ] || hub_say "Now run: brunna config apply (its services, under their new labels)"
if [ -n "$VENVS" ]; then
  now=$(echo "$VENVS" | tr ' ' '\n' | sed -e "s|^$OLD_PATH/|$NEW_PATH/|" ${RUNTIMES:+-e "s|^$RUNTIMES/$OLD/|$RUNTIMES/$NEW/|"} | tr '\n' ' ')
  hub_say "Rebuild these venvs at their new paths (their scripts still name the old one): {venvs}" venvs="$now"
fi
! $REPOINT_FAILED && ! $COMMIT_FAILED || exit 1
