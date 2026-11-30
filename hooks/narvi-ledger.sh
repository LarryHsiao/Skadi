#!/usr/bin/env bash
# Usage:
#   narvi-ledger.sh add <repo> held <pr-url> <workspace>
#   narvi-ledger.sh add <repo> aborted <anchor-url> <newest-comment-url>
#   narvi-ledger.sh list <repo>
#
# The Narvi ledger: what /narvi left behind that a later /durin sweep must not
# re-run on its own. One file per source repo, in Skadi state
# (skadi-state.sh path <profile> <repo> narvi_ledger.md), one tab-separated
# line per event:
#
#   held<TAB><pr-url><TAB><workspace>       Narvi kept a workspace for the PR/MR
#   aborted<TAB><anchor-url><TAB><newest>   the smith aborted that comment thread
#                                           while <newest> was its last comment
#
# Nothing prunes the file: `aborted` lines and `held` lines whose workspace is
# gone accumulate. Harmless at today's volume; delete the file to reset it.
#
# `add` appends one line and prints nothing. `list` prints the live ledger as
# JSON:
#
#   {"held":[{"url":"...","workspace":"..."}],
#    "aborted":[{"anchor":"...","newest":"..."}]}
#
# A `held` line is live only while its workspace directory exists; once the
# human releases the workspace (skadi-worktree.sh release), the line drops out
# of `list`. Every `aborted` line is listed; the sweeper matches an entry by
# both URLs, so a new reply (a new newest URL) re-opens the thread.
#
# On failure prints {"error":"..."} and exits non-zero.

set -euo pipefail
export LC_ALL=C.UTF-8

HERE="$(cd "$(dirname "$0")" && pwd)"
TAB="$(printf '\t')"

fail() {
  jq -cn --arg m "$1" '{error: $m}'
  exit 1
}

ledger_path() {
  "$HERE/skadi-state.sh" path "${SKADI_PROFILE:-default}" "$1" narvi_ledger.md 2>/dev/null
}

add_line() {
  local repo="$1" kind="$2" a="$3" b="$4" path
  case "$kind" in
    held|aborted) ;;
    *) fail "kind must be \`held\` or \`aborted\`, got: $kind" ;;
  esac
  [ -n "$a" ] && [ -n "$b" ] || fail "add $kind needs two non-empty values"
  case "$a$b" in
    *"$TAB"*|*$'\n'*) fail "ledger values must not hold a tab or newline" ;;
  esac
  path="$(ledger_path "$repo")" || fail "could not resolve the ledger path for repo: $repo"
  printf '%s\t%s\t%s\n' "$kind" "$a" "$b" >> "$path" \
    || fail "could not write the ledger: $path"
}

list_lines() {
  local path kind a b
  path="$(ledger_path "$1")" || fail "could not resolve the ledger path for repo: $1"
  [ -f "$path" ] || { echo '{"held":[],"aborted":[]}'; return; }
  while IFS="$TAB" read -r kind a b || [ -n "$kind" ]; do
    case "$kind" in
      held)
        if [ -d "$b" ]; then
          jq -cn --arg u "$a" --arg w "$b" '{kind:"held", url:$u, workspace:$w}'
        fi
        ;;
      aborted) jq -cn --arg a "$a" --arg n "$b" '{kind:"aborted", anchor:$a, newest:$n}' ;;
    esac
  done < "$path" | jq -cs '{
    held:    map(select(.kind == "held")    | del(.kind)),
    aborted: map(select(.kind == "aborted") | del(.kind))
  }'
}

verb="${1:-}"
case "$verb" in
  add)
    [ "$#" -eq 5 ] || fail "usage: add <repo> held|aborted <a> <b>"
    add_line "$2" "$3" "$4" "$5"
    ;;
  list)
    [ "$#" -eq 2 ] || fail "usage: list <repo>"
    list_lines "$2"
    ;;
  *)
    fail "expected add <repo> held|aborted <a> <b>, or list <repo>"
    ;;
esac
