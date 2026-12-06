# posh-git style bash prompt for the Pi:
#   student@group2:~/Documents/FinalProject [main ≡ -> origin/main]$
#   ≡ level with upstream, ↑n ahead, ↓n behind, +staged ~unstaged ?untracked
# Install (from the PC):
#   scp deploy/git_prompt.sh student@group2.local:.git_prompt.sh
#   ssh student@group2.local "grep -q git_prompt ~/.bashrc || echo '[ -f ~/.git_prompt.sh ] && . ~/.git_prompt.sh  # git_prompt' >> ~/.bashrc"

__tc_git_status() {
  local branch up counts ahead behind s="" flags=""
  branch=$(git symbolic-ref --short HEAD 2>/dev/null) \
    || branch=$(git rev-parse --short HEAD 2>/dev/null) \
    || return 0
  up=$(git rev-parse --abbrev-ref --symbolic-full-name '@{u}' 2>/dev/null)
  if [ -n "$up" ]; then
    counts=$(git rev-list --left-right --count "$up"...HEAD 2>/dev/null)
    behind=${counts%%[[:space:]]*}
    ahead=${counts##*[[:space:]]}
    if [ "${ahead:-0}" = 0 ] && [ "${behind:-0}" = 0 ]; then
      s=" ≡"
    else
      [ "${ahead:-0}" != 0 ] && s+=" ↑$ahead"
      [ "${behind:-0}" != 0 ] && s+=" ↓$behind"
    fi
    s+=" -> $up"
  fi
  git diff --cached --quiet 2>/dev/null || flags+=" +"
  git diff --quiet 2>/dev/null || flags+=" ~"
  [ -n "$(git ls-files --others --exclude-standard 2>/dev/null | head -n1)" ] && flags+=" ?"
  printf ' \[\e[33m\][\[\e[36m\]%s\[\e[33m\]%s\[\e[31m\]%s\[\e[33m\]]\[\e[00m\]' "$branch" "$s" "$flags"
}

__tc_set_ps1() {
  local title='\[\e]0;\u@\h: \w\a\]'
  PS1="${title}\[\e[01;32m\]\u@\h\[\e[00m\]:\[\e[01;34m\]\w\[\e[00m\]$(__tc_git_status)\$ "
}

case "$PROMPT_COMMAND" in
  *__tc_set_ps1*) ;;
  *) PROMPT_COMMAND="__tc_set_ps1${PROMPT_COMMAND:+; $PROMPT_COMMAND}" ;;
esac
