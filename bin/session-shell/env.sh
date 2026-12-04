# The platform's BASH_ENV and ENV for a switched-on project's Codex sessions (docs/design/git-broker.md, "Step 4, Codex",
# the owner's decision 2): bash reads it before a non-interactive command, sh before an interactive one. Neither has a
# user file of its own by default, so this sources none. The platform's git and uv wrappers (folders named git-wrapper
# and uv-wrapper) first on PATH again, in the order PATH has them; only folders already on PATH move, none is added.
_session_front() {
  _session_w= _session_r= _session_ifs=$IFS
  IFS=:
  for _session_d in $PATH; do
    case $_session_d in
      */git-wrapper|*/uv-wrapper) _session_w=${_session_w:+$_session_w:}$_session_d ;;
      *) _session_r=${_session_r:+$_session_r:}$_session_d ;;
    esac
  done
  IFS=$_session_ifs
  if [ -n "$_session_w" ]; then
    PATH=$_session_w${_session_r:+:$_session_r}
    export PATH
  fi
  unset _session_w _session_r _session_ifs _session_d
}
_session_front
unset -f _session_front
