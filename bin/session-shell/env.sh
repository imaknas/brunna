# The platform's BASH_ENV and ENV for a switched-on project's Codex sessions (docs/design/git-broker.md, "Step 4, Codex",
# the owner's decision 2): bash reads it before a non-interactive command, sh before an interactive one. Neither has a
# user file of its own by default, so this sources none. The platform's git and uv wrappers (bin/git-wrapper and
# bin/uv-wrapper beside this folder, by exact path: the variable that named this file says where it is) first on PATH
# again, in the order PATH has them; only folders already on PATH move, none is added.
_session_front() {
  _session_self=${BASH_ENV:-$ENV}
  _session_bin=${_session_self%/*}
  _session_bin=${_session_bin%/*}
  _session_w= _session_r= _session_ifs=$IFS
  case $- in *f*) _session_noglob=1 ;; *) _session_noglob= ;; esac
  set -f
  IFS=:
  for _session_d in $PATH; do
    if [ "$_session_d" = "$_session_bin/git-wrapper" ] || [ "$_session_d" = "$_session_bin/uv-wrapper" ]; then
      _session_w=${_session_w:+$_session_w:}$_session_d
    else
      _session_r=${_session_r:+$_session_r:}$_session_d
    fi
  done
  IFS=$_session_ifs
  [ -n "$_session_noglob" ] || set +f
  if [ -n "$_session_w" ]; then
    PATH=$_session_w${_session_r:+:$_session_r}
    export PATH
  fi
  unset _session_self _session_bin _session_w _session_r _session_ifs _session_d _session_noglob
}
_session_front
unset -f _session_front
