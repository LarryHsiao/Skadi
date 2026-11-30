#!/bin/bash
# Usage: durin-github-list.sh <scope> [<repo>]
# Lists open GitHub PRs in the repo at <repo> (default: the cwd) for the sweep,
# read through that repo's origin remote. Any host is accepted (github.com or a
# GitHub Enterprise host); gh is pointed at it with --repo <host>/<owner>/<repo>.
#
#   <scope>:
#     mine -> --author @me
#     all  -> no author filter
#
# Emits a JSON array on stdout, one entry per PR:
#
#   [
#     {
#       "url": "https://github.com/owner/repo/pull/42",
#       "number": 42,
#       "title": "feat: add session summary hook",
#       "head": "feat-session-summary",
#       "base": "main",
#       "cross_repo": false
#     },
#     ...
#   ]
#
# The sweeper fetches per-PR comment arrays via narvi-github-comments.sh to
# build the manifest — this list hook does not estimate counts, so the comment
# bookkeeping has one source of truth.
#
# `cross_repo` is true when the head branch lives in a fork (gh's
# isCrossRepository); the sweeper skips those, since origin does not carry the
# head. PRs whose title bears `[pending]` or whose body holds the word `pending`
# (word-bounded, case-insensitive) are dropped.
#
# On failure prints {"error":"..."} and exits non-zero.
#
# Auth note: requires `gh auth login` to have been completed for the host.

set -euo pipefail
export LC_ALL=C.UTF-8

SCOPE="${1:-mine}"
REPO="${2:-.}"

if [[ "$SCOPE" != "mine" && "$SCOPE" != "all" ]]; then
  jq -cn --arg s "$SCOPE" '{error: ("scope must be `mine` or `all`, got: " + $s)}'
  exit 1
fi

if ! command -v gh >/dev/null 2>&1; then
  echo '{"error":"gh CLI not found on PATH"}'
  exit 1
fi

if ! gh auth status >/dev/null 2>&1; then
  echo '{"error":"gh is not authenticated; run `gh auth login` first"}'
  exit 1
fi

if ! git -C "$REPO" rev-parse --show-toplevel >/dev/null 2>&1; then
  jq -cn --arg r "$REPO" '{error: ("not inside a git repo: " + $r)}'
  exit 1
fi

ORIGIN_URL=$(git -C "$REPO" remote get-url origin 2>/dev/null || true)
if [[ -z "$ORIGIN_URL" ]]; then
  jq -cn --arg r "$REPO" '{error: ("no origin remote on repo: " + $r)}'
  exit 1
fi

# <scheme>://[user@]host[:port]/owner/repo[.git] (the port is dropped; gh names
# a host, not a port) or the scp form [user@]host:owner/repo[.git]. Anything
# else — a local or relative path — is refused.
repo_slug=""
if [[ "$ORIGIN_URL" =~ ^[a-z+]+://([^@/]+@)?([^/:]+)(:[0-9]+)?/([^/]+)/([^/]+)$ ]]; then
  repo_slug="${BASH_REMATCH[2]}/${BASH_REMATCH[4]}/${BASH_REMATCH[5]%.git}"
elif [[ "$ORIGIN_URL" =~ ^([^@/]+@)?([^/:]+):([^/]+)/([^/]+)$ ]]; then
  repo_slug="${BASH_REMATCH[2]}/${BASH_REMATCH[3]}/${BASH_REMATCH[4]%.git}"
fi

if [[ -z "$repo_slug" ]]; then
  jq -cn --arg u "$ORIGIN_URL" '{error: ("could not parse github origin: " + $u)}'
  exit 1
fi

raw_log=$(mktemp)
trap 'rm -f "$raw_log"' EXIT

# shellcheck disable=SC2054  # the commas belong to gh's --json field list,
# which is one argument; spaces here would make each field its own word.
args=( pr list --repo "$repo_slug" --state open --limit 100 --json url,number,title,body,headRefName,baseRefName,isCrossRepository )
if [[ "$SCOPE" == "mine" ]]; then
  args+=( --author "@me" )
fi

if ! gh "${args[@]}" >"$raw_log" 2>&1; then
  jq -cn --arg r "$repo_slug" --rawfile b "$raw_log" \
    '{error: ("gh pr list failed for " + $r), response: $b}'
  exit 1
fi

jq '
  map(select(
    ((.title // "") | test("\\[pending\\]"; "i") | not) and
    ((.body  // "") | test("\\bpending\\b"; "i") | not)
  ))
  | map({
      url: .url,
      number: .number,
      title: .title,
      head: .headRefName,
      base: .baseRefName,
      cross_repo: (.isCrossRepository // false)
    })
' "$raw_log"
