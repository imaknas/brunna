#!/bin/bash -p
# Hook sessions in a git worktree up to memory tracking too.
#
# The problem: a Claude Code session opened in a worktree (e.g. `<project>/.claude/worktrees/<name>`, started by an
# agent in worktree mode) has only the git-tracked files: no .agent-memory, none of the runtime's local-only files
# (the rules file, the local settings holding the hooks; none are in version control).
# So hooks don't run, notes don't sync, and the session doesn't get memory or the cross-project rules.
#
# The approach: this script hangs off the **user-level** settings (not project level: a worktree has no project local
# settings), installed by merge-hook-settings.py --worktree. In the main checkout it does nothing (the project's own
# hooks handle it, no duplication); in a linked worktree:
#   start  symlink in the main checkout's .agent-memory and the runtime's rules file (`hub-runtime local-ignores`),
#          write the worktree's own settings file (`hub-runtime worktree-settings`: hooks, and that .agent-memory as a
#          working directory so notes written through the link don't ask), pull memory, the first time it links print the rules file
#          (`hub-runtime instructions-file`) into the context (it didn't exist yet when the session started),
#          remind when memory is behind
#   end    (SessionEnd / PreCompact) sync the memory notes, same script as the main checkout's hook; at SessionEnd the
#          session's letters are free again
#   nudge  (PostToolUse) remind when notes are behind after a git commit/push; deliver new letters from the project
#          mailbox (rate-limited)
#   start also delivers the project mailbox's letters that aren't closed yet into the context
#   prompt (UserPromptSubmit) deliver new letters from the project mailbox into the context (a user-level hook,
#          installed only with the owner's approval: U4)
#   Every event here goes through `hub-event worktree` first, outside any sandbox: the session's record, its end, its mail
#   and the reminder (the bus is in no sandbox, and a hook's output is one JSON or none). Only what's left runs below.
#   wait   (Stop, run in the background) hand over to `hub-event wait`, the waiter that wakes the idle session when a
#          letter comes (docs/design/mailbox-runtimes.md B1); its exit code is the wake
# Whose hooks: Claude Code's (runtime_claude.worktree_hooks installs them in its user-level settings, and no other runtime
# installs this script), so every call below names `--runtime claude`: hub-event and hub-runtime would otherwise read the
# hook input with runtime.default's adapter, and a default of another runtime would take them (docs/design/runtime-codex.md,
# step 0). The installed hook commands stay as they are, so hooks installed before this name it too.
# The symlink points at the same .agent-memory, and with-lock uses the same git dir, so it doesn't collide with the
# main checkout. Deleting the worktree only deletes the symlink, never the main checkout's memory.
set -uo pipefail

# The session's environment is the project's to set (its settings files' `env`), and this runs as the user: on an install
# (its settings are found from its own folder; a tree under test has none there) it starts again with what the platform's
# other hooks take of it (runtime_claude.HOOK_PASSES, the one list), before anything is run or read. Whether this is the
# run inside a sandboxed project's sandbox is an argument, which only this script gives; HUB_AS_PROJECT is never read
# from outside.
PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"; unset HUB_AS_PROJECT
_self="${BASH_SOURCE[0]}"; case "$_self" in /*) ;; *) _self="$PWD/$_self" ;; esac; _hub="${_self%/*/*}"
if [ "${1:-}" != --as-project ] && [ "${1:-}" != --clean ] && { [ -e "$_hub/.hub-home" ] || [ -e "$_hub/brunna.json" ] || [ -e "$_hub/hub.json" ]; }; then
  _user="$(/usr/bin/id -un)"; _home="${HOME:-}"; _env=()
  for _n in brunna agent-hub; do   # the account's own home, where the platform's Python is in it
    eval "_h=~$_user"; [ -x "$_h/.local/share/$_n/python/bin/python3" ] && _home="$_h" && break
  done
  for _n in $(sed -n '/^HOOK_PASSES = (/,/)$/p' "$_hub/bin/runtime_claude.py" | grep -o '"[A-Za-z_]*"' | tr -d '"') \
      $(sed -n '/^HOOK_PASSES_PLATFORM = (/,/)/p' "$_hub/bin/runtime_claude.py" | grep -o '"[A-Z_]*"' | tr -d '"' | sed 's/.*/AGENT_HUB_& BRUNNA_&/'); do
    [ -n "${!_n+x}" ] && _env+=("$_n=${!_n}")
  done
  exec /usr/bin/env -i "HOME=$_home" "PATH=$PATH" "USER=$_user" "LANG=${LANG:-C}" ${_env[@]+"${_env[@]}"} /bin/bash -p "$_self" --clean "$@"
fi
case "${1:-}" in --as-project) export HUB_AS_PROJECT=1; shift ;; --clean) shift ;; esac

HUB="${AGENT_HUB_ROOT:-${BRUNNA_ROOT:-$(cd "$(dirname "$0")/.." && pwd)}}"
source "$(dirname "${BASH_SOURCE[0]}")/hubpaths.sh"
event="${1:-}"

# where the repo is, from the .git pointer files (bin/gitdirs.py), not from git: this part runs as the user before it
# knows whose repo it is, and the repo's config can hang even rev-parse
_found="$("$HUB/bin/py" "$HUB/bin/gitdirs.py" "$PWD" 2>/dev/null)"; _rc=$?
if [ "$_rc" = 127 ]; then   # seen, as a hook's failure is, and no exit code the tool takes for a refusal: no session is stopped
  # only in a linked worktree of an onboarded project, found with the shell alone: its .git file says where the main checkout is
  _d="$PWD"; while [ -n "$_d" ] && [ ! -e "$_d/.git" ]; do _d="${_d%/*}"; done
  _g=""; [ -n "$_d" ] && [ -f "$_d/.git" ] && IFS= read -r _g <"$_d/.git"
  _g="${_g#gitdir: }"; case "$_g" in */.git/worktrees/*) ;; *) exit 0 ;; esac
  [ -d "${_g%/.git/worktrees/*}/.agent-memory" ] || exit 0
  hub_say "brunna: the platform's Python was not found, so this session gets no memory or mail here; run bin/setup-python once on this machine" | tee /dev/stderr
  exit 127
fi
IFS=$'\t' read -r top git_dir common <<<"$_found" || exit 0
[ "$_rc" = 0 ] && [ -n "$common" ] || exit 0
[ "$git_dir" = "$common" ] && exit 0          # main checkout: the project's own hooks handle it
main=$(dirname "$common")                      # <main checkout>/.git → <main checkout>
[ -d "$main/.agent-memory" ] || exit 0         # not an onboarded project
# wait (Stop, in the background): the runtime's waiter that wakes an idle session for a letter
# (docs/design/mailbox-runtimes.md B1). Handed over before stdin is read, never as the project (it reads only the
# platform's sessions folder, which no sandbox reaches), its exit code passed on
[ "$event" = wait ] && exec "$HUB/bin/py" "$HUB/bin/hub-event" --runtime claude wait
cd "$top" || exit 0
# the hook JSON (stdin) can be read only once, and both memory-nudge and hubbus need it
hook_json=""
[ -t 0 ] || IFS= read -r -t 1 hook_json || true

# The session's process record, its end and its mail, outside any sandbox (the secrets folder and the bus are in none): a
# session here is judged and told like any other (hubbus Live), and one that exits frees what it holds
if [ -z "${HUB_AS_PROJECT:-}" ] && [ -n "$hook_json" ]; then
  printf '%s' "$hook_json" | "$HUB/bin/py" "$HUB/bin/hub-event" --runtime claude worktree "$event" 2>/dev/null
fi

# Hooks run outside the agent's sandbox, with the user's authority. For a sandboxed project, everything below (git in
# its repo, files it can plant, such as the marker or the rules file that get printed into the session) runs as the
# project instead (project_git.py run-as → sandboxed-run); its memory sync is the platform's bundle path. What runs
# here first, finding the repo above, starts no git. $top and $main are read from the folder and from pointer files the
# project can write: whose this is is project_git.worktree_scope's call, from the folder the hook's input names first.
if [ -z "${HUB_AS_PROJECT:-}" ]; then
  scope=$(printf '%s' "$hook_json" | "$HUB/bin/py" "$HUB/bin/hub-event" --runtime claude worktree-scope "$top" "$main")
  case $? in
    0) project="${scope%%$'\t'*}"; owner="${scope#*$'\t'}"   # by its name from here: the folder can change after this look
       [ "$event" = end ] && exec "$HUB/bin/py" "$HUB/bin/project_git.py" sync-memory --lock "$project"
       # the worktree's settings (its sandbox, the platform's hooks) are the platform's to write: the project can't
       # write them there itself (the sandbox's protect list), so they are a plain file written here, not a link
       [ "$event" = start ] || exit 0   # a prompt or a tool call has nothing left to do as the project
       # a folder swapped for a link elsewhere isn't this project's to run in, nor another's to print from into this session
       # (a folder outside the project's own, such as a worktree an app made elsewhere, is left as it is: nothing is run or
       # printed from it. The session there has no sandbox and no hooks, so it is told, in words that name only the project
       # the platform knows it by and nothing from the folder: docs/design/workspace-apps.md, "Sandboxed projects")
       case "$top/" in "$owner/"*) ;; *)
         hub_say "(brunna: this session is in a git worktree of {project}, outside {project}'s own folder, and {project} runs in a sandbox. A session here has none of that sandbox, its deny rules or the platform's hooks, and gets no memory, mail or rules. To keep them, open the session in {project}'s own folder, or use the coding agent's own worktree mode there.)" project="$project"
         exit 0 ;; esac
       "$HUB/bin/py" "$HUB/bin/render-project-settings.py" --worktree "$top" 2>/dev/null
       AGENT_HUB_OFFLINE=1 "$HUB/bin/py" "$HUB/bin/project_git.py" run-as "$project" "$top" -- \
         /bin/bash -p "$HUB/bin/worktree-memory.sh" --as-project "$event" </dev/null
       exit 0 ;;
    3) ;;
    4) [ "$event" = start ] && hub_say "(this folder's .git says it is a worktree of {main}, but {main} doesn't list it, so this session gets no mail or memory here. If it was moved by hand, run git worktree repair in {main}.)" main="$main"
       exit 0 ;;
    *) exit 0 ;;
  esac
fi

case "$event" in
  start)
    linked=""
    if [ ! -e .agent-memory ]; then
      ln -s "$main/.agent-memory" .agent-memory && linked=1
    fi
    # the worktree's own settings, a plain file: the platform's hooks, and the main checkout's .agent-memory as a working
    # directory, or every note written through the link asks (runtime_claude.install_worktree; Claude Code takes no
    # permissions from a settings file that is a link). A sandboxed project's is render-project-settings', above, and
    # the project can't write it.
    if [ -z "${HUB_AS_PROJECT:-}" ]; then
      "$HUB/bin/py" "$HUB/bin/hub-runtime" --runtime claude worktree-settings "$top" "$main" >/dev/null 2>&1
    fi
    # the runtime's local-only files (rules file, local settings; `hub-runtime local-ignores`) are all in the main
    # checkout, not in the worktree (gitignored): symlink in any still missing (the settings file only if the step above
    # failed), add them to the shared info/exclude. Claude Code reloads settings live
    for f in $("$HUB/bin/py" "$HUB/bin/hub-runtime" local-ignores 2>/dev/null); do
      if [ ! -e "$f" ] && [ -f "$main/$f" ]; then
        mkdir -p "$(dirname "$f")" && ln -s "$main/$f" "$f"
      fi
      # whether linked here or written above: never a file to commit
      if [ -e "$f" ] || [ -L "$f" ]; then
        grep -qxF "$f" "$common/info/exclude" 2>/dev/null || exclude_add "$common/info/exclude" "$f"
      fi
    done
    # the .agent-memory/ rule only matches a directory; the symlink needs its own exclude (info/exclude is shared by
    # all worktrees)
    grep -qxF ".agent-memory" "$common/info/exclude" 2>/dev/null || exclude_add "$common/info/exclude" ".agent-memory"
    # the main checkout's, by name: what sits here could have been changed since it was looked at, and this folder may be out
    # where others can write. Only a memory checkout (a plain folder's git is the user's repo's, and the pull moved its
    # main)
    (memory_checkout "$main/.agent-memory" && cd "$main/.agent-memory" \
      && "$HUB/bin/with-lock.sh" "$HUB/bin/memory-pull.sh") >/dev/null 2>&1
    instr=$("$HUB/bin/py" "$HUB/bin/hub-runtime" --runtime claude instructions-file "$PWD" 2>/dev/null)
    if [ -n "$linked" ] && [ -n "$instr" ] && [ -f "$instr" ]; then
      hub_say "(this session is in a git worktree of {main}. Memory is linked to the main checkout's .agent-memory;
 {file} did not exist yet when the session started, so here it is; follow it:)" main="$main" file="$instr"
      cat "$instr"
    fi
    "$HUB/bin/py" "$HUB/bin/memory-nudge.py" --session-start 2>/dev/null
    # the nightly worktree cleanup (bin/worktrees.py auto_prune) deleted dependencies here: say how to rebuild them,
    # so the first test run isn't a puzzle
    # (in its git dir, or, for a project whose git goes through the platform, in the worktree's own platform folder)
    for pruned in "$git_dir/agent-hub-deps-pruned" "$top/.brunna/agent-hub-deps-pruned" "$top/.agent-hub/agent-hub-deps-pruned"; do
      [ -f "$pruned" ] || continue
      hub_say "(while this worktree sat idle, the nightly cleanup removed dependencies that can be rebuilt, to save space; rebuild them before running code or tests:)"
      sed 's/^/  /' "$pruned"
      hub_say "  once rebuilt, remove the marker: rm \"{marker}\"" marker="$pruned"
    done
    ;;
  end)
    # (a plain folder is checked again by the sync, but with-lock runs git before it). How it went is recorded for the
    # next session's start (memory_health.py)
    [ -e "$main/.agent-memory/.git" ] && "$HUB/bin/py" "$HUB/bin/memory_health.py" sync "$main/.agent-memory"
    ;;
esac
exit 0
