# The platform's zsh startup for a switched-on project's Codex sessions (.zshenv here says why): the user's own .zprofile,
# then the platform's wrappers first on PATH again.
[[ -r ${_session_user_zdotdir:-$HOME}/.zprofile ]] && source ${_session_user_zdotdir:-$HOME}/.zprofile
source ${_session_zdotdir:-$ZDOTDIR}/front.zsh
