# Sourced last by this folder's zsh startup files: the platform's git and uv wrappers (folders named git-wrapper and
# uv-wrapper) first on PATH again, in the order PATH has them, after the user's own startup file or the system's
# (path_helper) moved them back. Only folders already on PATH move; none is added, so a wrapper the platform didn't
# serve stays out.
() {
  local -a wrappers rest
  local d
  for d in $path; do
    case $d in
      */git-wrapper|*/uv-wrapper) wrappers+=("$d") ;;
      *) rest+=("$d") ;;
    esac
  done
  (( $#wrappers )) && path=($wrappers $rest) && export PATH
}
