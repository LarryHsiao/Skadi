#!/usr/bin/env bash
# The profile's outside AI tools — the CLIs a Claude session hands delegated
# work to before it spends its own quota on an Agent-tool subagent. Listed in
# ~/.skadi/profiles/<profile>/subagent-runner.md, the profile taken from
# SKADI_PROFILE (the installer stamps it into each root's settings.json), so a
# work profile may run on Codex while the personal one keeps to the Agent tool.
# Absent means never asked, `none` means asked and declined.
#
#   show, pick, exhausted   read that file; see subagent_runner.py, which holds
#                           its format
#   init                    seed the file from a tool found on PATH; write
#                           nothing (and say so) when none is found; never
#                           overwrite
#   init --none             record that this profile has no tool, so no session
#                           asks
#
# Known tools live in write_runner. Adding one is one case branch: a section
# with the tier slugs from docs/workflow/delegation.md's roster.

set -euo pipefail

FILE="$HOME/.skadi/profiles/${SKADI_PROFILE:-default}/subagent-runner.md"

write_runner() {
  case "$1" in
    codex)
      cat > "$FILE" <<'RUNNER'
# To keep this tool to some projects, add a line: folders = ~/work
[codex]
command  = SKADI_WORKER=1 codex exec --sandbox workspace-write -m {model} -
use      = read, write
quota    = codex
limit    = read 80, write 60
estimate = mechanical 2, default 5, strong 8
models   = mechanical:gpt-5.6-luna, default:gpt-5.6-terra, strong:gpt-5.6-sol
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
  show|pick|exhausted) exec python3 "$(dirname "$0")/subagent_runner.py" "$@" ;;
  init) shift; init "$@" ;;
  *)
    echo "usage: $0 show | pick read|write <tier> [--count N] [--small] | exhausted <name> [--until <epoch>] | init [--none]" >&2
    exit 2
    ;;
esac
