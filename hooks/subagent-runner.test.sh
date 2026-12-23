#!/usr/bin/env bash
# Exercises hooks/subagent-runner.sh against a throwaway HOME and a fake PATH,
# so a real codex on this machine never decides a verdict.

set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
TEST_HOME="$TMP/home"
mkdir -p "$TEST_HOME"
FILE="$TEST_HOME/.skadi/profiles/work/subagent-runner.md"
BIN="$TMP/bin"
mkdir -p "$BIN"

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
# PROFILE unset means the work profile; set it (even to empty) to test another.
run() { HOME="$TEST_HOME" SKADI_PROFILE="${PROFILE-work}" PATH="$BIN:/usr/bin:/bin" "$HERE/subagent-runner.sh" "$@"; }

expected_unset="unset"
check "show reports unset before any init" "$expected_unset" "$(run show)"

expected_none_found="no runner found"
check "init writes nothing with no runner on PATH" "$expected_none_found" "$(run init 2>&1)"
check "file absent after empty init" "absent" "$([ -f "$FILE" ] && echo present || echo absent)"

printf '#!/bin/sh\nexit 0\n' > "$BIN/codex"; chmod +x "$BIN/codex"
expected_codex_line="codex exec --sandbox workspace-write -m {model} -"
run init >/dev/null
check "init writes the codex command on line 1" "$expected_codex_line" "$(head -1 "$FILE")"
check "init writes the three tier slugs" "3" "$(grep -c '^\(mechanical\|default\|strong\)=' "$FILE")"
check "show prints the file once set" "$(cat "$FILE")" "$(run show)"

expected_other_profile="unset"
check "another profile does not see the work runner" "$expected_other_profile" "$(PROFILE=personal run show)"
expected_default_path="$TEST_HOME/.skadi/profiles/default/subagent-runner.md"
PROFILE='' run init --none >/dev/null
check "an empty profile falls back to default" "present" "$([ -f "$expected_default_path" ] && echo present || echo absent)"

printf 'hand-edited\n' > "$FILE"
expected_kept="kept"
check "init never overwrites an existing file" "$expected_kept" "$(run init)"
check "hand edit survives a second init" "hand-edited" "$(cat "$FILE")"

rm -f "$FILE"
expected_none="none"
run init --none >/dev/null
check "init --none records the refusal" "$expected_none" "$(cat "$FILE")"
check "show prints none after refusal" "$expected_none" "$(run show)"

# ── scope=work: the runner stands only beneath the declared work root ──
ROOT="$TEST_HOME/jobs"
OUTSIDE="$TEST_HOME/hobby"
mkdir -p "$ROOT/app/lib" "$OUTSIDE" "$TEST_HOME/jobs-old"
ln -s "$OUTSIDE" "$ROOT/link-out"
ln -s "$ROOT/app" "$TEST_HOME/link-in"
DECLARED="$TEST_HOME/.skadi/work-root.md"
show_in() { (cd "$1" && run show 2>/dev/null); }

unscoped='codex exec -m {model} -
default=some-model'
printf '%s\nscope=work\n' "$unscoped" > "$FILE"

check "scoped: none while the work root is undeclared" "$expected_none" "$(show_in "$ROOT/app")"
printf '%s\n' "$ROOT" > "$DECLARED"
check "scoped: the runner beneath the root, without its scope line" "$unscoped" "$(show_in "$ROOT/app/lib")"
check "scoped: the runner at the root itself" "$unscoped" "$(show_in "$ROOT")"
check "scoped: none outside the root" "$expected_none" "$(show_in "$OUTSIDE")"
check "scoped: none in a sibling sharing the root's prefix" "$expected_none" "$(show_in "$TEST_HOME/jobs-old")"
check "scoped: none through a symlink leading out" "$expected_none" "$(show_in "$ROOT/link-out")"
check "scoped: none through .. leading out" "$expected_none" "$(show_in "$ROOT/../hobby")"
check "scoped: the runner through a symlink leading in" "$unscoped" "$(show_in "$TEST_HOME/link-in")"

printf '%s\n' "$TEST_HOME/gone" > "$DECLARED"
check "scoped: none when the declared root is gone" "$expected_none" "$(show_in "$ROOT/app")"
for bad in . .. ./ / "$TEST_HOME"; do
  printf '%s\n' "$bad" > "$DECLARED"
  check "scoped: none in a personal folder when the root is hand-written [$bad]" "$expected_none" "$(show_in "$OUTSIDE")"
done
rm "$DECLARED"; mkdir "$DECLARED"
check "scoped: none when the declaration cannot be read" "$expected_none" "$(show_in "$ROOT/app")"
rmdir "$DECLARED"; printf '%s\n' "$ROOT" > "$DECLARED"

# shellcheck disable=SC2016 # the template keeps its $HOME literal
claude_work='CLAUDE_CONFIG_DIR=$HOME/.claude-work claude -p --model {model}'
both="$unscoped
readonly=$claude_work"
printf '%s\nscope=work\n' "$both" > "$FILE"
check "scoped: the readonly runner is shown and withheld with the first" "$both|none" \
  "$(show_in "$ROOT/app")|$(show_in "$OUTSIDE")"

printf 'scope=work\n%s\n' "$claude_work" > "$FILE"
check "scoped: a claude-work runner is held to the same root" "$claude_work|none" \
  "$(show_in "$ROOT/app")|$(show_in "$OUTSIDE")"

printf '%s\r\nscope=work\r\n' "codex exec -" > "$FILE"
check "scoped: a CRLF file is still held to the root" "$expected_none" "$(show_in "$OUTSIDE")"
for odd in 'scope = work' 'Scope=work' 'scope=wrk' ' scope=work' '# scope=work' $'\xef\xbb\xbfscope=work'; do
  printf '%s\n%s\n' "$unscoped" "$odd" > "$FILE"
  check "a scope line it cannot read [$odd] yields none" "$expected_none" "$(show_in "$ROOT/app")"
done

# Root reads any file, and Git Bash ignores chmod, so ask before asserting.
chmod 000 "$FILE"
if [ -r "$FILE" ]; then
  echo "  n/a  · this platform cannot make a file unreadable"
else
  check "a runner file that cannot be read yields none" "$expected_none" "$(show_in "$ROOT/app")"
fi
chmod 600 "$FILE"

printf '%s\n' "$unscoped" > "$FILE"
check "an unscoped file is printed anywhere" "$unscoped" "$(show_in "$OUTSIDE")"

echo ""
echo "$pass passed, $fail failed"
[ "$fail" -eq 0 ]
