#!/usr/bin/env bash
# Test for narvi-ledger.sh. Run by hand: hooks/narvi-ledger.test.sh
# Offline: HOME points at a throwaway directory, so the ledger lands in its
# Skadi state and never touches the real one.

set -u

HERE="$(cd "$(dirname "$0")" && pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

fail=0
check() {
  local name="$1" expected="$2" actual="$3"
  if [ "$expected" = "$actual" ]; then
    echo "ok   $name"
  else
    echo "FAIL $name"
    echo "       expected: [$expected]"
    echo "       actual:   [$actual]"
    fail=1
  fi
}

REPO="$WORK/repo"
git init -q "$REPO"
LIVE="$WORK/ws-live"
STALE="$WORK/ws-stale"
mkdir -p "$LIVE"

ledger() { HOME="$WORK/home" SKADI_PROFILE=personal "$HERE/narvi-ledger.sh" "$@"; }

# 1. No ledger yet -> empty lists.
expected='{"held":[],"aborted":[]}'
check "empty ledger -> empty lists" "$expected" "$(ledger list "$REPO")"

# 2. Appends land; a held line counts only while its workspace exists.
ledger add "$REPO" held "u/pr/1" "$LIVE"
ledger add "$REPO" held "u/pr/2" "$STALE"
ledger add "$REPO" aborted "u/c/10" "u/c/12"
out=$(ledger list "$REPO"); code=$?
check "list -> exit 0" "0" "$code"
expected='[["u/pr/1","'"$LIVE"'"]]'
check "live held kept, stale held dropped" "$expected" \
  "$(printf '%s' "$out" | jq -c '.held | map([.url, .workspace])')"

# 3. An aborted line is keyed by both URLs.
expected='[["u/c/10","u/c/12"]]'
check "aborted keyed by anchor + newest" "$expected" \
  "$(printf '%s' "$out" | jq -c '.aborted | map([.anchor, .newest])')"

# 4. The file sits in the repo's Skadi state, under the named profile.
path=$(HOME="$WORK/home" "$HERE/skadi-state.sh" path personal "$REPO" narvi_ledger.md)
expected=3
check "three lines on disk" "$expected" "$(wc -l < "$path" | tr -d ' ')"

# 5. Releasing the live workspace drops its held line too.
rmdir "$LIVE"
expected=0
check "released workspace -> no held" "$expected" "$(ledger list "$REPO" | jq '.held | length')"

# 6. Unknown kind -> error JSON, non-zero, nothing written.
out=$(ledger add "$REPO" parked "a" "b"); code=$?
check "bad kind -> exit 1" "1" "$code"
check "bad kind -> error JSON" 'kind must be `held` or `aborted`, got: parked' \
  "$(printf '%s' "$out" | jq -r '.error')"
check "bad kind -> nothing appended" "3" "$(wc -l < "$path" | tr -d ' ')"

# 7. A tab inside a value would split the line -> refused.
out=$(ledger add "$REPO" aborted "$(printf 'a\tb')" "c"); code=$?
check "tab in value -> exit 1" "1" "$code"

# 8. Wrong argument count -> error JSON.
out=$(ledger list); code=$?
check "list without repo -> exit 1" "1" "$code"
check "list without repo -> error JSON" "usage: list <repo>" "$(printf '%s' "$out" | jq -r '.error')"

exit $fail
