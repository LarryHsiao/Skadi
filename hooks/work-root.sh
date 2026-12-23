#!/usr/bin/env bash
# This machine's work root — the folder its work projects live beneath,
# declared once in ~/.skadi/work-root.md as one absolute path. It is a choice
# about the machine, so nothing guesses it: install.sh names an undeclared
# root and leaves the writing to the user. What to do about `unset` belongs to
# each caller (worklog-reminder.sh falls back to ~/work).
#
#   show         print the declared path, or `unset`
#   set <path>   declare an existing folder, stored absolute
#
# WORK_ROOT_POINTER overrides the file's location (tests).

set -euo pipefail

FILE="${WORK_ROOT_POINTER:-$HOME/.skadi/work-root.md}"

show() {
  local root=""
  if [ -f "$FILE" ]; then root="$(head -n 1 "$FILE" | tr -d '\r')"; fi
  echo "${root:-unset}"
}

declare_root() {
  local root
  # An exported CDPATH would make cd echo, and look elsewhere for a relative path.
  if ! root="$(CDPATH='' cd -- "$1" 2>/dev/null && pwd)"; then
    echo "work-root: no such folder: $1" >&2
    exit 1
  fi
  mkdir -p "$(dirname "$FILE")"
  printf '%s\n' "$root" > "$FILE"
  echo "work root:      $root -> $FILE"
}

usage() {
  echo "usage: $0 show | set <path>" >&2
  exit 2
}

case "${1:-}" in
  show) show ;;
  set)
    [ -n "${2:-}" ] || usage
    declare_root "$2"
    ;;
  *) usage ;;
esac
