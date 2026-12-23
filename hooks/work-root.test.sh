#!/usr/bin/env bash
# Exercises hooks/work-root.sh against a throwaway HOME, so this machine's own
# declaration is neither read nor changed.
# Run: bash hooks/work-root.test.sh

set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
TEST_HOME="$TMP/home"
FILE="$TEST_HOME/.skadi/work-root.md"
mkdir -p "$TEST_HOME" "$TMP/my work" "$TMP/other"

pass=0
fail=0
check() { # desc expected actual
  if [ "$2" = "$3" ]; then
    echo "  ok  · $1"
    pass=$((pass + 1))
  else
    echo "  FAIL · $1 — expected [$2] got [$3]"
    fail=$((fail + 1))
  fi
}
run() { HOME="$TEST_HOME" bash "$HERE/work-root.sh" "$@"; }
status_of() { "$@" >/dev/null 2>&1; echo "$?"; }

expected_unset="unset"
check "show reports unset before any declaration" "$expected_unset" "$(run show)"

expected_refused="1"
check "set refuses a folder that does not exist" "$expected_refused" "$(status_of run set "$TMP/missing")"
check "a refused set writes nothing" "absent" "$([ -e "$FILE" ] && echo present || echo absent)"

expected_usage="2"
check "set with no path is a usage error" "$expected_usage" "$(status_of run set)"
check "set with an empty path is a usage error" "$expected_usage" "$(status_of run set "")"
check "an unknown verb is a usage error" "$expected_usage" "$(status_of run nonsense)"

expected_root="$(cd "$TMP/my work" && pwd)"
run set "$TMP/my work" >/dev/null
check "show prints the declared folder, spaces and all" "$expected_root" "$(run show)"

expected_absolute="$(cd "$TMP/other" && pwd)"
(cd "$TMP" && run set other >/dev/null)
check "a relative path is stored absolute, replacing the old one" "$expected_absolute" "$(run show)"

run set "$TMP/missing" >/dev/null 2>&1
check "a refused set keeps the standing declaration" "$expected_absolute" "$(run show)"

mkdir -p "$TMP/decoy/other"
(cd "$TMP" && CDPATH="$TMP/decoy" run set other >/dev/null)
check "an exported CDPATH does not redirect a relative path" "$expected_absolute" "$(cat "$FILE")"

printf '%s\r\n' "$expected_absolute" > "$FILE"
check "a hand-edited CRLF file reads clean" "$expected_absolute" "$(run show)"

for broad in / "$TEST_HOME" "$TMP"; do
  check "set refuses a folder holding the whole home [$broad]" "$expected_refused" "$(status_of run set "$broad")"
done
ln -s "$TEST_HOME" "$TMP/home-link"
check "set refuses the home folder behind a symlink" "$expected_refused" "$(status_of run set "$TMP/home-link")"
mkdir -p "$TEST_HOME/work"
expected_beneath_home="$(cd "$TEST_HOME/work" && pwd)"
run set "$TEST_HOME/work" >/dev/null
check "set accepts a folder beneath home" "$expected_beneath_home" "$(run show)"

# A hand-edited declaration is held to the same limits as `set`.
for bad in . .. work / "$TEST_HOME" "$TMP" "$TMP/home-link"; do
  printf '%s\n' "$bad" > "$FILE"
  check "a hand-written root [$bad] reads as unset" "$expected_unset" "$(cd "$TEST_HOME" && run show 2>/dev/null)"
done

printf '\n' > "$FILE"
check "a blank file reads as unset" "$expected_unset" "$(run show)"

echo ""
echo "$pass passed, $fail failed"
[ "$fail" -eq 0 ]
