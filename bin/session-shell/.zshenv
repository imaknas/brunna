# The platform's zsh startup for a switched-on project's Codex sessions: their ZDOTDIR points at this folder
# (docs/design/git-broker.md, "Step 4, Codex", the owner's decision 2). The user's own ~/.zshenv, then the platform's
# wrappers first on PATH again (front.zsh). The user's files are read with ZDOTDIR at the user's own folder (their home,
# or the ZDOTDIR their .zshenv names), so what they write there (history, compinit's dump) never lands in this folder;
# a ZDOTDIR the user had in the environment can't be seen here (the session's settings replaced it): their home is
# used.
typeset -g _session_zdotdir=${ZDOTDIR:-${${(%):-%x}:h}}   # as the settings name it, as the wrappers on PATH are
typeset -g _session_user_zdotdir=$HOME
ZDOTDIR=$_session_user_zdotdir
[[ -r $HOME/.zshenv ]] && source $HOME/.zshenv
_session_user_zdotdir=${ZDOTDIR:-$HOME}
ZDOTDIR=$_session_zdotdir
source $_session_zdotdir/front.zsh
