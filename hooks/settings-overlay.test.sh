#!/usr/bin/env bash
# Test for settings-overlay.py — the merge install.sh applies to a profile's
# rendered settings.json when that profile has an overlay file.
# Run by hand:  hooks/settings-overlay.test.sh   (Windows Git Bash and macOS)

set -u

HERE="$(cd "$(dirname "$0")" && pwd)"
OVERLAY="$HERE/settings-overlay.py"

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

fail=0
check() {
  # check <name> <expected> <actual>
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

# The merged settings as one compact line, so an expectation reads whole.
merged() { # base-json overlay-json
  printf '%s' "$2" > "$TMP/overlay.json"
  printf '%s' "$1" | python3 "$OVERLAY" "$TMP/overlay.json" \
    | python3 -c 'import json,sys; print(json.dumps(json.load(sys.stdin), separators=(",", ":")))'
}

expected_objects='{"env":{"A":"1","B":"2"}}'
check "an object in both is merged key by key" "$expected_objects" \
  "$(merged '{"env":{"A":"1"}}' '{"env":{"B":"2"}}')"

expected_lists='{"hooks":{"Stop":["base","overlay"]}}'
check "a list in both keeps the base items and appends the overlay's" "$expected_lists" \
  "$(merged '{"hooks":{"Stop":["base"]}}' '{"hooks":{"Stop":["overlay"]}}')"

expected_scalar='{"model":"overlay"}'
check "a plain value in both takes the overlay's" "$expected_scalar" \
  "$(merged '{"model":"base"}' '{"model":"overlay"}')"

expected_new='{"model":"base","otelHeadersHelper":"h"}'
check "a key only in the overlay is added" "$expected_new" \
  "$(merged '{"model":"base"}' '{"otelHeadersHelper":"h"}')"

expected_order='["first","second","added"]'
printf '%s' '{"added":1}' > "$TMP/overlay.json"
actual_order="$(printf '%s' '{"first":1,"second":2}' | python3 "$OVERLAY" "$TMP/overlay.json" \
  | python3 -c 'import json,sys; print(json.dumps(list(json.load(sys.stdin))))' | tr -d ' ')"
check "base keys keep their order, new keys follow" "$expected_order" "$actual_order"

expected_bom='{"a":1,"b":2}'
printf '\xef\xbb\xbf{"b":2}' > "$TMP/bom.json"
actual_bom="$(printf '%s' '{"a":1}' | python3 "$OVERLAY" "$TMP/bom.json" \
  | python3 -c 'import json,sys; print(json.dumps(json.load(sys.stdin), separators=(",", ":")))')"
check "an overlay saved with a BOM is read" "$expected_bom" "$actual_bom"

expected_invalid="1::1"
printf '{ not json' > "$TMP/invalid.json"
out="$(printf '%s' '{"a":1}' | python3 "$OVERLAY" "$TMP/invalid.json" 2>"$TMP/stderr")"
status=$?
# The file name alone: Git Bash hands Python the path in its Windows spelling.
actual_invalid="$status:$out:$(grep -cF "invalid.json" "$TMP/stderr")"
check "an invalid overlay exits 1, prints nothing, and names the file" "$expected_invalid" "$actual_invalid"

expected_array="1:"
printf '[1]' > "$TMP/array.json"
out="$(printf '%s' '{"a":1}' | python3 "$OVERLAY" "$TMP/array.json" 2>/dev/null)"
check "an overlay that is not an object exits 1 and prints nothing" "$expected_array" "$?:$out"

expected_bad_base="1:"
printf '{"b":2}' > "$TMP/overlay.json"
out="$(printf '%s' '{ not json' | python3 "$OVERLAY" "$TMP/overlay.json" 2>/dev/null)"
check "settings on stdin that are not JSON exit 1 and print nothing" "$expected_bad_base" "$?:$out"

expected_usage="2"
python3 "$OVERLAY" >/dev/null 2>&1 </dev/null
check "a missing argument exits 2" "$expected_usage" "$?"

[ "$fail" -eq 0 ] && echo "all passed"
exit "$fail"
