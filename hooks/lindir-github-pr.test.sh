#!/usr/bin/env bash
# Tests for lindir-github-pr.sh — the default brief, and the --comments mode.
# `gh` is a stub on PATH; nothing here touches the network.

set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
HOOK="$HERE/lindir-github-pr.sh"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
FIX="$TMP/fixtures"
BIN="$TMP/bin"
mkdir -p "$FIX" "$BIN"

pass=0
fail=0
check() {
  if [ "$2" = "$3" ]; then
    echo "  ok  · $1"
    pass=$((pass + 1))
  else
    echo "  FAIL · $1 — expected [$2] got [$3]"
    fail=$((fail + 1))
  fi
}

# The stub answers by the API path it is asked for, from files in $FIX.
cat >"$BIN/gh" <<'STUB'
#!/bin/bash
args="$*"
case "$args" in
  "auth status"*) exit 0 ;;
  "pr view"*) cat "$FIX/view.json" ;;
  "pr diff"*) cat "$FIX/diff.txt" ;;
  *"/files"*) cat "$FIX/files.json" ;;
  *"/issues/"*"/comments"*) cat "$FIX/issue_comments.json" ;;
  *"/pulls/"*"/reviews"*) cat "$FIX/reviews.json" ;;
  *"/pulls/"*"/comments"*) cat "$FIX/inline_comments.json" ;;
  *"graphql"*) echo "$args" >"$FIX/graphql_args.txt"; cat "$FIX/threads.json" ;;
  *) echo "stub gh: unhandled: $args" >&2; exit 2 ;;
esac
STUB
chmod +x "$BIN/gh"

URL="https://github.com/Owner/App/pull/7"
run() { FIX="$FIX" PATH="$BIN:$PATH" /bin/bash "$HOOK" "$@"; }

cat >"$FIX/view.json" <<'JSON'
{"title":"Add quota","number":7,"author":{"login":"zed"},"state":"OPEN","headRefName":"feature/quota","baseRefName":"master","body":"desc"}
JSON
cat >"$FIX/files.json" <<'JSON'
[{"filename":"a.dart","additions":3,"deletions":1}]
JSON
echo "diff --git a/a.dart b/a.dart" >"$FIX/diff.txt"

# --- default output stays as lindir expects --------------------------------
expected='["title","number","author","state","head","base","description","files"]'
actual="$(run "$URL" | jq -c 'keys_unsorted')"
check "default brief keeps its keys" "$expected" "$actual"

expected="diff --git a/a.dart b/a.dart"
actual="$(run --diff "$URL")"
check "--diff prints the diff untouched" "$expected" "$actual"

# --- --comments, a PR nobody has spoken on ---------------------------------
echo '[]' >"$FIX/issue_comments.json"
echo '[]' >"$FIX/reviews.json"
echo '[]' >"$FIX/inline_comments.json"
echo '{"data":{"repository":{"pullRequest":{"reviewThreads":{"nodes":[]}}}}}' >"$FIX/threads.json"

expected='{"comments":[]}'
actual="$(run --comments "$URL" | jq -c .)"
check "no comments prints an empty list" "$expected" "$actual"

# --- --comments, a PR with a human, a bot, a verdict and threads -----------
cat >"$FIX/issue_comments.json" <<'JSON'
[
 {"id":1,"html_url":"u1","created_at":"2026-12-01T01:00:00Z","user":{"login":"alice","type":"User"},"body":"please rename x"},
 {"id":2,"html_url":"u2","created_at":"2026-12-01T02:00:00Z","user":{"login":"ci-bot[bot]","type":"Bot"},"body":"P2 batch stops at first failure"},
 {"id":3,"html_url":"u3","created_at":"2026-12-01T03:30:00Z","user":{"login":"larry","type":"User"},"body":"> ▰▱▱ **Hold** — one blocker\n\nrest"}
]
JSON
cat >"$FIX/reviews.json" <<'JSON'
[
 {"id":10,"html_url":"u10","submitted_at":"2026-12-01T03:00:00Z","user":{"login":"bob","type":"User"},"state":"CHANGES_REQUESTED","body":"see inline"},
 {"id":11,"html_url":"u11","submitted_at":"2026-12-01T03:10:00Z","user":{"login":"carol","type":"User"},"state":"APPROVED","body":""}
]
JSON
cat >"$FIX/inline_comments.json" <<'JSON'
[
 {"id":20,"html_url":"u20","created_at":"2026-12-01T04:00:00Z","user":{"login":"bob","type":"User"},"body":"nit","path":"a.dart","line":5,"original_line":5,"in_reply_to_id":null},
 {"id":21,"html_url":"u21","created_at":"2026-12-01T05:00:00Z","user":{"login":"dave","type":"User"},"body":"done","path":"a.dart","line":5,"original_line":5,"in_reply_to_id":20},
 {"id":22,"html_url":"u22","created_at":"2026-12-01T06:00:00Z","user":{"login":"erin","type":"User"},"body":"stale","path":"b.dart","line":null,"original_line":9,"in_reply_to_id":null}
]
JSON
cat >"$FIX/threads.json" <<'JSON'
{"data":{"repository":{"pullRequest":{"reviewThreads":{"nodes":[
 {"isResolved":true,"isOutdated":false,"comments":{"nodes":[{"databaseId":20},{"databaseId":21}]}},
 {"isResolved":false,"isOutdated":true,"comments":{"nodes":[{"databaseId":22}]}}
]}}}}}
JSON

out="$(run --comments "$URL")"

expected='[["issue","alice",false,false],["issue","ci-bot[bot]",false,false],["review","bob",false,false],["inline","bob",true,false],["inline","dave",true,false],["inline","erin",false,true]]'
actual="$(echo "$out" | jq -c '[.comments[] | [.kind, .author, .resolved, .outdated]]')"
check "comments in order, empty review and Mithrandir verdict left out" "$expected" "$actual"

expected='["ci-bot[bot]"]'
actual="$(echo "$out" | jq -c '[.comments[] | select(.bot) | .author]')"
check "only the bot is marked bot" "$expected" "$actual"

expected='[["a.dart",5],["b.dart",9]]'
actual="$(echo "$out" | jq -c '[.comments[] | select(.path != null) | select(.author != "dave") | [.path, .line]]')"
check "inline comments carry path and line, outdated falls back to its original line" "$expected" "$actual"

expected='20'
actual="$(echo "$out" | jq -c '.comments[] | select(.author == "dave") | .thread')"
check "a reply names its thread root" "$expected" "$actual"

# --- several pages of one list are read as one ------------------------------
echo '[]' >"$FIX/reviews.json"
echo '[]' >"$FIX/inline_comments.json"
printf '%s\n%s\n' \
  '[{"id":1,"html_url":"u1","created_at":"2026-12-01T01:00:00Z","user":{"login":"alice","type":"User"},"body":"page one"}]' \
  '[{"id":2,"html_url":"u2","created_at":"2026-12-01T02:00:00Z","user":{"login":"bob","type":"User"},"body":"page two"}]' \
  >"$FIX/issue_comments.json"
expected='["alice","bob"]'
actual="$(run --comments "$URL" | jq -c '[.comments[].author]')"
check "two pages of comments both arrive" "$expected" "$actual"

expected="-f owner=Owner"
actual="$(grep -o -- '-f owner=[^ ]*' "$FIX/graphql_args.txt")"
check "owner goes as a string, so a numeric name is not read as an Int" "$expected" "$actual"

expected=""
actual="$(run --comments "$URL" 2>&1 >/dev/null)"
check "a clean run writes nothing to stderr" "$expected" "$actual"

# --- failure stays loud -----------------------------------------------------
expected='{"error":"not a github pull request URL: https://example.com/x"}'
actual="$(run --comments "https://example.com/x" | jq -c .)"
check "a non-PR URL is an error" "$expected" "$actual"

echo
echo "passed: $pass · failed: $fail"
[ "$fail" -eq 0 ]
