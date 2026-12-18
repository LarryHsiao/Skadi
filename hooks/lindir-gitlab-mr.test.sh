#!/usr/bin/env bash
# Tests for lindir-gitlab-mr.sh — the default brief, and the --comments mode.
# `glab` is a stub on PATH; nothing here touches the network.

set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
HOOK="$HERE/lindir-gitlab-mr.sh"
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

# The stub answers by the subcommand it is asked for, from files in $FIX.
cat >"$BIN/glab" <<'STUB'
#!/bin/bash
args="$*"
case "$args" in
  "auth status"*) exit 0 ;;
  "mr view"*) cat "$FIX/view.json" ;;
  "mr diff"*) cat "$FIX/diff.txt" ;;
  "api"*"/discussions"*) echo "$args" >"$FIX/api_args.txt"; cat "$FIX/discussions.json" ;;
  *) echo "stub glab: unhandled: $args" >&2; exit 2 ;;
esac
STUB
chmod +x "$BIN/glab"

URL="https://gitlab.example.com/group/sub/app/-/merge_requests/7"
run() { FIX="$FIX" PATH="$BIN:$PATH" /bin/bash "$HOOK" "$@"; }

cat >"$FIX/view.json" <<'JSON'
{"title":"Add quota","iid":7,"author":{"username":"zed"},"state":"opened","source_branch":"feature/quota","target_branch":"master","description":"desc"}
JSON
printf '%s\n' 'diff --git a/a.dart b/a.dart' '--- a/a.dart' '+++ b/a.dart' '+one' >"$FIX/diff.txt"

# --- default output stays as lindir expects --------------------------------
expected='["title","number","author","state","head","base","description","files"]'
actual="$(run "$URL" | jq -c 'keys_unsorted')"
check "default brief keeps its keys" "$expected" "$actual"

# --- --comments, an MR nobody has spoken on --------------------------------
echo '[]' >"$FIX/discussions.json"

expected='{"comments":[]}'
actual="$(run --comments "$URL" | jq -c .)"
check "no discussions prints an empty list" "$expected" "$actual"

expected="--hostname gitlab.example.com"
actual="$(grep -o -- '--hostname [^ ]*' "$FIX/api_args.txt")"
check "the instance comes from the URL, not glab's default" "$expected" "$actual"

expected="projects/group%2Fsub%2Fapp/merge_requests/7/discussions"
actual="$(grep -o 'projects/[^ ]*' "$FIX/api_args.txt")"
check "the project path is URL-encoded" "$expected" "$actual"

# --- --comments, a human, a bot, a verdict, a system note and threads ------
cat >"$FIX/discussions.json" <<'JSON'
[
 {"id":"d1","notes":[{"id":101,"created_at":"2026-12-01T01:00:00Z","author":{"username":"alice"},"body":"please rename x","system":false,"resolvable":false,"resolved":false,"position":null}]},
 {"id":"d2","notes":[
   {"id":102,"created_at":"2026-12-01T02:00:00Z","author":{"username":"bob"},"body":"nit","system":false,"resolvable":true,"resolved":true,"position":{"new_path":"a.dart","new_line":5,"old_path":"a.dart","old_line":null}},
   {"id":103,"created_at":"2026-12-01T03:00:00Z","author":{"username":"dave"},"body":"done","system":false,"resolvable":true,"resolved":true,"position":{"new_path":"a.dart","new_line":5,"old_path":"a.dart","old_line":null}}]},
 {"id":"d3","notes":[{"id":104,"created_at":"2026-12-01T03:30:00Z","author":{"username":"zed"},"body":"added 1 commit","system":true,"resolvable":false,"resolved":false,"position":null}]},
 {"id":"d4","notes":[{"id":105,"created_at":"2026-12-01T04:00:00Z","author":{"username":"ci-bot","bot":true},"body":"P2 batch stops at first failure","system":false,"resolvable":false,"resolved":false,"position":null}]},
 {"id":"d5","notes":[{"id":106,"created_at":"2026-12-01T04:30:00Z","author":{"username":"larry"},"body":"> ▰▱▱ **Hold** — one blocker\n\nrest","system":false,"resolvable":false,"resolved":false,"position":null}]},
 {"id":"d6","notes":[{"id":107,"created_at":"2026-12-01T05:00:00Z","author":{"username":"erin"},"body":"stale","system":false,"resolvable":true,"resolved":false,"position":{"new_path":"b.dart","new_line":null,"old_path":"b.dart","old_line":9}}]}
]
JSON

out="$(run --comments "$URL")"

expected='[["issue","alice",false,null],["inline","bob",true,null],["inline","dave",true,null],["issue","ci-bot",false,null],["inline","erin",false,null]]'
actual="$(echo "$out" | jq -c '[.comments[] | [.kind, .author, .resolved, .outdated]]')"
check "comments in order, system notes and Mithrandir verdict left out" "$expected" "$actual"

expected='["ci-bot"]'
actual="$(echo "$out" | jq -c '[.comments[] | select(.bot) | .author]')"
check "only the bot is marked bot" "$expected" "$actual"

expected='[["a.dart",5],["a.dart",5],["b.dart",9]]'
actual="$(echo "$out" | jq -c '[.comments[] | select(.path != null) | [.path, .line]]')"
check "inline comments carry path and line, a removed line falls back to its old one" "$expected" "$actual"

expected='"d2"'
actual="$(echo "$out" | jq -c '.comments[] | select(.author == "dave") | .thread')"
check "a reply names its discussion" "$expected" "$actual"

expected="$URL#note_103"
actual="$(echo "$out" | jq -r '.comments[] | select(.author == "dave") | .url')"
check "each comment links to its note" "$expected" "$actual"

# --- several pages of one list are read as one ------------------------------
printf '%s\n%s\n' \
  '[{"id":"d1","notes":[{"id":1,"created_at":"2026-12-01T01:00:00Z","author":{"username":"alice"},"body":"page one","system":false}]}]' \
  '[{"id":"d2","notes":[{"id":2,"created_at":"2026-12-01T02:00:00Z","author":{"username":"bob"},"body":"page two","system":false}]}]' \
  >"$FIX/discussions.json"
expected='["alice","bob"]'
actual="$(run --comments "$URL" | jq -c '[.comments[].author]')"
check "two pages of discussions both arrive" "$expected" "$actual"

expected="$(cat "$FIX/diff.txt")"
actual="$(run --diff "$URL")"
check "--diff prints the diff untouched" "$expected" "$actual"

expected=""
actual="$(run --comments "$URL" 2>&1 >/dev/null)"
check "a clean run writes nothing to stderr" "$expected" "$actual"

# --- failure stays loud -----------------------------------------------------
expected='{"error":"not a gitlab merge request URL: https://example.com/x"}'
actual="$(run --comments "https://example.com/x" | jq -c .)"
check "a non-MR URL is an error" "$expected" "$actual"

echo
echo "passed: $pass · failed: $fail"
[ "$fail" -eq 0 ]
