#!/bin/bash
# Offline tests for tone-external-inject.py, the SessionStart hook that loads
# this machine's ~/.skadi/tone-external.md into context. Each case points the
# hook at a throwaway file (TONE_EXTERNAL_FILE, or a throwaway HOME for the
# default path) and reads what it prints.
# Run: bash hooks/tone-external-inject.test.sh
set -uo pipefail

HOOK="$(cd "$(dirname "$0")" && pwd)/tone-external-inject.py"
pass=0
fail=0
ROOT="$(mktemp -d)"
trap 'rm -rf "$ROOT"' EXIT
HEADER="External-post tone for this machine, from ~/.skadi/tone-external.md. The output style's External posts rule makes it the default for those posts:"

check() {
  if [[ "$2" == "$3" ]]; then echo "  ok  · $1"; pass=$((pass + 1))
  else echo "  FAIL · $1 — expected [$2] got [$3]"; fail=$((fail + 1)); fi
}

render() { # render <exit-code> <hook-output> — prints "<exit>|<event>|<context>"
  if [[ -z "$2" ]]; then printf '%s||' "$1"; return; fi
  printf '%s|%s|%s' "$1" "$(jq -r '.hookSpecificOutput.hookEventName' <<<"$2")" \
    "$(jq -r '.hookSpecificOutput.additionalContext' <<<"$2")"
}

inject() { # inject <file> — one hook run against that file
  local out code
  out="$(echo '{}' | TONE_EXTERNAL_FILE="$1" python3 "$HOOK")"
  code=$?
  render "$code" "$out"
}

echo "== when it speaks =="
printf '# External Tone\n\n- Terse and functional.\n\n' >"$ROOT/tone.md"
expected_present="0|SessionStart|$HEADER

# External Tone

- Terse and functional."
check "a tone file -> its text, under the header, as SessionStart context" "$expected_present" "$(inject "$ROOT/tone.md")"

mkdir -p "$ROOT/home/.skadi"
printf '# Home Tone\n' >"$ROOT/home/.skadi/tone-external.md"
expected_default="0|SessionStart|$HEADER

# Home Tone"
out="$(echo '{}' | env -u TONE_EXTERNAL_FILE HOME="$ROOT/home" USERPROFILE="$ROOT/home" python3 "$HOOK")"
check "no override -> reads ~/.skadi/tone-external.md" "$expected_default" "$(render "$?" "$out")"

echo "== when it stays silent =="
expected_silent="0||"
check "no tone file -> silent, exit 0" "$expected_silent" "$(inject "$ROOT/none.md")"
printf '  \n\n' >"$ROOT/blank.md"
check "a blank file -> silent, exit 0" "$expected_silent" "$(inject "$ROOT/blank.md")"
mkdir -p "$ROOT/dir.md"
check "an unreadable path -> silent, never a crash" "$expected_silent" "$(inject "$ROOT/dir.md")"
printf '\xff\xfe tone\n' >"$ROOT/latin.md"
check "a file that is not UTF-8 -> silent, never a crash" "$expected_silent" "$(inject "$ROOT/latin.md")"

echo
echo "passed: $pass  failed: $fail"
[[ $fail -eq 0 ]]
