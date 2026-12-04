# Sourced last by this folder's zsh startup files: the platform's git and uv wrappers (bin/git-wrapper and
# bin/uv-wrapper beside this folder, by exact path) first on PATH again, in the order PATH has them, after the user's own
# startup file or the system's (path_helper) moved them back. Only folders already on PATH move; none is added, so a
# wrapper the platform didn't serve stays out.
() {
  local bin=${_session_zdotdir:h} d
  local -a wrappers rest
  for d in $path; do
    if [[ $d == $bin/git-wrapper || $d == $bin/uv-wrapper ]]; then
      wrappers+=("$d")
    else
      rest+=("$d")
    fi
  done
  (( $#wrappers )) && path=($wrappers $rest) && export PATH
}
