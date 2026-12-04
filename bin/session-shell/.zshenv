# The platform's zsh startup for a switched-on project's Codex sessions: their ZDOTDIR points at this folder
# (docs/design/git-broker.md, "Step 4, Codex", the owner's decision 2). The user's own ~/.zshenv, then the platform's
# wrappers first on PATH again (front.zsh). If the user's .zshenv names a ZDOTDIR of its own, their later startup files
# are read from there; zsh still reads this folder's.
typeset -g _session_zdotdir=${ZDOTDIR:-${${(%):-%x}:A:h}}
typeset -g _session_user_zdotdir=$HOME
[[ -r $HOME/.zshenv ]] && source $HOME/.zshenv
if [[ ${ZDOTDIR:-} != $_session_zdotdir ]]; then
  _session_user_zdotdir=${ZDOTDIR:-$HOME}
  ZDOTDIR=$_session_zdotdir
fi
source $_session_zdotdir/front.zsh
