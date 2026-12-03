#!/bin/bash
# halbarad-forge.sh — GitHub PR / GitLab MR delta for /halbarad. Read-only.
# Thin wrapper: resolves the cursor path (the same file halbarad-jira.sh keeps),
# then hands over to halbarad_forge.py, which holds the logic and the usage text.
# The cursor and last verbs for every source stay with halbarad-jira.sh.
#
# Platforms: macOS and Windows (Git Bash); Python 3 standard library only.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"

if [[ -z "${HALBARAD_CURSOR_FILE:-}" ]]; then
  HALBARAD_CURSOR_FILE="$(bash "$HERE/skadi-state.sh" profile-path "${SKADI_PROFILE:-default}" halbarad_cursor.md)"
  export HALBARAD_CURSOR_FILE
fi

exec python3 "$HERE/halbarad_forge.py" "$@"
