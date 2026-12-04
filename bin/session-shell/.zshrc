# The platform's zsh startup for a switched-on project's Codex sessions (.zshenv here says why): the user's own .zshrc,
# read with ZDOTDIR at the user's folder, then the platform's wrappers first on PATH again.
ZDOTDIR=${_session_user_zdotdir:-$HOME}
[[ -r $ZDOTDIR/.zshrc ]] && source $ZDOTDIR/.zshrc
ZDOTDIR=${_session_zdotdir:-${${(%):-%x}:h}}
source $ZDOTDIR/front.zsh
