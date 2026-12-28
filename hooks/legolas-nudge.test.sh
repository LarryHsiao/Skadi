#!/bin/bash
# Offline tests for legolas-nudge.py, the SessionStart reminder to run /legolas.
# Each case builds a throwaway git repo on a named branch and a snapshot file,
# fixes the clock with LEGOLAS_NOW, and reads what the hook prints.
# Run: bash hooks/legolas-nudge.test.sh
set -uo pipefail

HOOK="$(cd "$(dirname "$0")" && pwd)/legolas-nudge.py"
pass=0
fail=0
ROOT="$(mktemp -d)"
trap 'rm -rf "$ROOT"' EXIT
export LEGOLAS_NOW="2026-12-08T12:00:00Z"

check() {
  if [[ "$2" == "$3" ]]; then echo "  ok  · $1"; pass=$((pass + 1))
  else echo "  FAIL · $1 — expected [$2] got [$3]"; fail=$((fail + 1)); fi
}

repo_on() { # repo_on <dir> <branch>
  mkdir -p "$1"
  git -C "$1" init -q -b "$2"
}

nudge() { # nudge <dir> <snapshot-file> — prints the injected context, or nothing
  local out
  out="$(echo "{\"cwd\":\"$1\"}" | LEGOLAS_SNAPSHOT_FILE="$2" CLAUDE_PROJECT_DIR="$1" python3 "$HOOK")"
  [[ -n "$out" ]] && jq -r '.hookSpecificOutput.additionalContext' <<<"$out"
}

echo "== when it speaks =="
repo_on "$ROOT/a" "feature/psg-7-roles"
expected_never="Branch feature/psg-7-roles follows PSG-7, and /legolas has never looked at it. Run /legolas to see what remains on it."
check "a ticket branch never looked at -> nudge" "$expected_never" "$(nudge "$ROOT/a" "$ROOT/none.json")"

echo '{"PSG-7":{"taken_at":"2026-12-05T12:00:00Z","states":{}}}' >"$ROOT/stale.json"
expected_stale="Branch feature/psg-7-roles follows PSG-7, and /legolas last looked at it 3 days ago. Run /legolas to see what remains on it."
check "last looked 72h ago -> nudge naming the age in days" "$expected_stale" "$(nudge "$ROOT/a" "$ROOT/stale.json")"

echo '{"PSG-7":{"taken_at":"2026-12-07T09:00:00Z","states":{}}}' >"$ROOT/hours.json"
expected_hours="Branch feature/psg-7-roles follows PSG-7, and /legolas last looked at it 27 hours ago. Run /legolas to see what remains on it."
check "last looked 27h ago -> nudge naming the age in hours" "$expected_hours" "$(nudge "$ROOT/a" "$ROOT/hours.json")"

echo '{"PSG-7": 5}' >"$ROOT/odd.json"
check "a snapshot of the wrong shape reads as never looked" "$expected_never" "$(nudge "$ROOT/a" "$ROOT/odd.json")"

repo_on "$ROOT/d" "feature/psg-5244-roles"
expected_inner="Branch feature/psg-5244-roles follows PSG-5244, and /legolas has never looked at it. Run /legolas to see what remains on it."
check "a key inside the branch name -> nudge naming it" "$expected_inner" "$(nudge "$ROOT/d" "$ROOT/none.json")"
repo_on "$ROOT/e" "PSG-4929/fix/larry/x"
expected_leading="Branch PSG-4929/fix/larry/x follows PSG-4929, and /legolas has never looked at it. Run /legolas to see what remains on it."
check "a key leading the branch name -> nudge naming it" "$expected_leading" "$(nudge "$ROOT/e" "$ROOT/none.json")"
repo_on "$ROOT/h" "feature/psg-52440-roles"
expected_longest="Branch feature/psg-52440-roles follows PSG-52440, and /legolas has never looked at it. Run /legolas to see what remains on it."
check "a five-digit key, the longest it reads -> nudge naming it" "$expected_longest" "$(nudge "$ROOT/h" "$ROOT/none.json")"

echo "== when it stays silent =="
echo '{"PSG-7":{"taken_at":"2026-12-08T02:00:00Z","states":{}}}' >"$ROOT/fresh.json"
expected_silent=""
check "last looked 10h ago -> silent" "$expected_silent" "$(nudge "$ROOT/a" "$ROOT/fresh.json")"
repo_on "$ROOT/b" "master"
check "a branch with no ticket key -> silent" "$expected_silent" "$(nudge "$ROOT/b" "$ROOT/none.json")"
repo_on "$ROOT/f" "claude/gracious-fermat-49zlb0"
check "a generated branch, suffix opening with digits -> silent" "$expected_silent" "$(nudge "$ROOT/f" "$ROOT/none.json")"
repo_on "$ROOT/g" "claude/happy-curie-482913"
check "a generated branch, suffix all digits -> silent" "$expected_silent" "$(nudge "$ROOT/g" "$ROOT/none.json")"
mkdir -p "$ROOT/c"
check "not a git repo -> silent" "$expected_silent" "$(nudge "$ROOT/c" "$ROOT/none.json")"
echo '{"PSG-7":{"taken_at":"not a time"}}' >"$ROOT/badtime.json"
check "an unreadable timestamp -> silent, never a crash" "$expected_silent" "$(nudge "$ROOT/a" "$ROOT/badtime.json")"

echo "== where it looks =="
mkdir -p "$ROOT/c"
payload_first="$(echo "{\"cwd\":\"$ROOT/a\"}" | LEGOLAS_SNAPSHOT_FILE="$ROOT/none.json" CLAUDE_PROJECT_DIR="$ROOT/c" python3 "$HOOK" | jq -r '.hookSpecificOutput.additionalContext')"
check "the payload's cwd wins over CLAUDE_PROJECT_DIR" "$expected_never" "$payload_first"

echo "== it never blocks the session =="
code="$(echo 'not json' | CLAUDE_PROJECT_DIR="$ROOT/c" python3 "$HOOK" >/dev/null; echo $?)"
expected_code="0"
check "malformed stdin -> exit 0" "$expected_code" "$code"

echo
echo "$pass passed, $fail failed"
[[ $fail -eq 0 ]]
