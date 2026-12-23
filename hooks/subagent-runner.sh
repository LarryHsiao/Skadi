#!/usr/bin/env bash
# The profile's external subagent runner — the CLI a Claude session hands
# delegated work to instead of spawning an Agent-tool subagent. Read from
# ~/.skadi/profiles/<profile>/subagent-runner.md, the profile taken from
# SKADI_PROFILE (the installer stamps it into each root's settings.json), so
# a work profile may run on Codex while the personal one keeps to the Agent
# tool. Absent means never asked, `none` means asked and declined.
#
#   show          print the file, or `unset` when it does not exist, or `none`
#                 when it is scoped and this folder lies outside the scope
#   init          seed the file from a runner found on PATH; write nothing
#                 (and say so) when none is found; never overwrite
#   init --none   record that this profile has no runner, so no session asks
#
# A `scope=work` line holds the whole file, whichever CLI it names, to the
# folders beneath the machine's declared work root (work-root.sh) — for a
# personal profile lent a company account, whose own projects must not reach it.
# Every doubt reads as outside: an undeclared or missing root, an unknown scope.
#
# A `readonly=` line, written by hand, names a second CLI for review and search
# (docs/workflow/delegation.md). `show` prints it with the rest.
#
# Known runners live in write_runner. Adding one is one case line: the
# command template (prompt on stdin, `{model}` for the slug) and the tier
# slugs from docs/workflow/delegation.md's roster.

set -euo pipefail

FILE="$HOME/.skadi/profiles/${SKADI_PROFILE:-default}/subagent-runner.md"

write_runner() {
  case "$1" in
    codex)
      cat > "$FILE" <<'RUNNER'
codex exec --sandbox workspace-write -m {model} -
mechanical=gpt-5.6-luna
default=gpt-5.6-terra
strong=gpt-5.6-sol
RUNNER
      ;;
    none)
      printf 'none\n' > "$FILE"
      ;;
    *)
      echo "subagent-runner: unknown runner $1" >&2
      exit 2
      ;;
  esac
}

detect_runner() {
  if command -v codex >/dev/null 2>&1; then echo codex; fi
}

# Both sides are resolved physically, so a symlink or `..` cannot lead out.
beneath_work_root() {
  local declared root here
  declared="$(bash "$(dirname "$0")/work-root.sh" show)" || return 1
  [ "$declared" != "unset" ] || return 1
  root="$(CDPATH='' cd -P -- "$declared" 2>/dev/null && pwd -P)" || return 1
  here="$(pwd -P)" || return 1
  case "$here" in
    "$root"|"$root"/*) return 0 ;;
    *) return 1 ;;
  esac
}

show() {
  if [ ! -f "$FILE" ]; then
    echo unset
    return
  fi
  local text scope
  if ! text="$(tr -d '\r' < "$FILE")"; then
    echo none
    return
  fi
  # Any mention counts, so a line written oddly closes the runner, not opens it.
  scope="$(grep -i 'scope' <<< "$text" || true)"
  if [ -z "$scope" ]; then
    cat "$FILE"
  elif [ "$scope" = "scope=work" ] && beneath_work_root; then
    grep -v '^scope=work$' <<< "$text"
  else
    echo none
  fi
}

init() {
  if [ -f "$FILE" ]; then
    echo kept
    return
  fi
  local runner
  if [ "${1:-}" = "--none" ]; then
    runner=none
  else
    runner="$(detect_runner)"
  fi
  if [ -z "$runner" ]; then
    echo "no runner found" >&2
    return
  fi
  mkdir -p "$(dirname "$FILE")"
  write_runner "$runner"
  echo "runner:         $runner -> $FILE"
}

case "${1:-}" in
  show) show ;;
  init) shift; init "$@" ;;
  *)
    echo "usage: $0 show | init [--none]" >&2
    exit 2
    ;;
esac
