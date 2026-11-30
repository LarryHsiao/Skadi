#!/bin/bash
# Usage: durin-gitlab-list.sh <scope> [<repo>]
# Lists open GitLab MRs in the repo at <repo> (default: the cwd) for the sweep,
# read through that repo's origin remote.
#
#   <scope>:
#     mine -> mine only (assignee or author = current user)
#     all  -> every open MR in the project
#
# Emits a JSON array on stdout, one entry per MR:
#
#   [
#     {
#       "url": "https://gitlab.com/group/project/-/merge_requests/42",
#       "number": 42,
#       "title": "feat: add session summary hook",
#       "head": "feat-session-summary",
#       "base": "main",
#       "cross_repo": false
#     },
#     ...
#   ]
#
# The sweeper fetches per-MR comment arrays via narvi-gitlab-comments.sh to
# build the manifest — this list hook does not estimate counts, so the comment
# bookkeeping has one source of truth.
#
# `cross_repo` is true when the MR's source project differs from its target
# (a fork); the sweeper skips those, since origin does not carry the head. MRs
# whose title bears `[pending]` or whose description holds the word `pending`
# (word-bounded, case-insensitive) are dropped.
#
# On failure prints {"error":"..."} and exits non-zero.
#
# Auth note: requires `glab auth login` to have been completed for the host.

set -euo pipefail
export LC_ALL=C.UTF-8

SCOPE="${1:-mine}"
REPO="${2:-.}"

if [[ "$SCOPE" != "mine" && "$SCOPE" != "all" ]]; then
  jq -cn --arg s "$SCOPE" '{error: ("scope must be `mine` or `all`, got: " + $s)}'
  exit 1
fi

if ! command -v glab >/dev/null 2>&1; then
  echo '{"error":"glab CLI not found on PATH"}'
  exit 1
fi

if ! glab auth status >/dev/null 2>&1; then
  echo '{"error":"glab is not authenticated; run `glab auth login` first"}'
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

project_path=""
gl_host=""
if [[ "$ORIGIN_URL" =~ ^git@([^:]+):(.+)$ ]]; then
  gl_host="${BASH_REMATCH[1]}"
  project_path="${BASH_REMATCH[2]%.git}"
elif [[ "$ORIGIN_URL" =~ ^https?://([^/]+)/(.+)$ ]]; then
  gl_host="${BASH_REMATCH[1]}"
  project_path="${BASH_REMATCH[2]%.git}"
fi

if [[ -z "$project_path" || -z "$gl_host" ]]; then
  jq -cn --arg u "$ORIGIN_URL" '{error: ("could not parse gitlab origin: " + $u)}'
  exit 1
fi

export GITLAB_HOST="$gl_host"
ENCODED="${project_path//\//%2F}"

raw_log=$(mktemp)
trap 'rm -f "$raw_log"' EXIT

api_args=( "projects/$ENCODED/merge_requests?state=opened&per_page=100" )
if [[ "$SCOPE" == "mine" ]]; then
  api_args=( "projects/$ENCODED/merge_requests?state=opened&scope=created_by_me&per_page=100" )
fi

if ! glab api --paginate "${api_args[@]}" >"$raw_log" 2>&1; then
  jq -cn --arg p "$project_path" --rawfile b "$raw_log" \
    '{error: ("glab api merge_requests failed for " + $p), response: $b}'
  exit 1
fi

jq -s 'add // []
  | map(select(
      ((.title       // "") | test("\\[pending\\]"; "i") | not) and
      ((.description // "") | test("\\bpending\\b"; "i") | not)
    ))
  | map({
      url: .web_url,
      number: .iid,
      title: .title,
      head: .source_branch,
      base: .target_branch,
      cross_repo: (.source_project_id != .target_project_id)
    })' "$raw_log"
