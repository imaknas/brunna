# The platform's zsh startup for a switched-on project's Codex sessions (.zshenv here says why): the user's own .zshrc,
# then the platform's wrappers first on PATH again.
[[ -r ${_session_user_zdotdir:-$HOME}/.zshrc ]] && source ${_session_user_zdotdir:-$HOME}/.zshrc
source ${_session_zdotdir:-$ZDOTDIR}/front.zsh
