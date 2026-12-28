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
expected_codex_line="SKADI_WORKER=1 codex exec --sandbox workspace-write -m {model} -"
run init >/dev/null
check "init writes the codex command" "$expected_codex_line" "$(sed -n 's/^command *= //p' "$FILE")"
check "show lists the seeded tool" "[codex] read, write: $expected_codex_line" "$(run show)"
expected_seeded_tiers="gpt-5.6-luna gpt-5.6-terra gpt-5.6-sol"
check "every tier of the seeded tool has its model" "$expected_seeded_tiers" \
  "$(for tier in mechanical default strong; do run pick read "$tier" --small; done | sed -n 's/^command=.*-m \(.*\) -$/\1/p' | xargs)"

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

# ── the order file: sections top to bottom, each held to its folders ──
ROOT="$TEST_HOME/clients"
OUTSIDE="$TEST_HOME/hobby"
mkdir -p "$ROOT/app/lib" "$OUTSIDE" "$TEST_HOME/clients-old"
ln -s "$OUTSIDE" "$ROOT/link-out"
ln -s "$ROOT/app" "$TEST_HOME/link-in"
run_in() { (cd "$1" && shift && run "$@" 2>/dev/null); }
# picked <folder> <pick arguments> — the name of the tool chosen
picked() { local at="$1"; shift; run_in "$at" pick "$@" | sed -n 's/^runner=//p'; }
passed_over() { local at="$1"; shift; run_in "$at" pick "$@" | sed -n 's/^passed=//p'; }

# Names no tool this repo knows, to prove none is needed.
write_order() {
  cat > "$FILE" <<'ORDER'
[first-hand]
command  = codex exec -m {model} -
use      = read, write
folders  = ~/clients
quota    = codex
limit    = read 80, write 60
estimate = mechanical 2, default 5
models   = mechanical:m-small, default:m-mid, strong:m-big

[lent-account]
command = CLAUDE_CONFIG_DIR="$HOME/.claude-acme" claude -p --model {model}
use     = read
folders = ~/clients
models  = default:c-mid
ORDER
}
# usage_log <name> <timestamp> <5h %> <5h reset> <week %> <week reset>
LOGS="$TEST_HOME/.codex/sessions/2026/12/23"
mkdir -p "$LOGS"
usage_log() {
  printf '{"timestamp":"%s","payload":{"type":"token_count","rate_limits":{"primary":{"used_percent":%s,"resets_at":%s},"secondary":{"used_percent":%s,"resets_at":%s}}}}\n{"payload":{"rate_limits":null}}\n' \
    "$2" "$3" "$4" "$5" "$6" > "$LOGS/$1.jsonl"
}
LATER=$(($(date +%s) + 3600))
PAST=$(($(date +%s) - 60))
used() { usage_log run "2026-12-23T01:00:00Z" "$1" "$LATER" "$2" "$LATER"; }

write_order
used 3 1
expected_first="first-hand"
expected_builtin="builtin"
check "the first section is chosen" "$expected_first" "$(picked "$ROOT/app/lib" read default)"
check "at the declared folder itself" "$expected_first" "$(picked "$ROOT" write default)"
expected_command="codex exec -m m-mid -"
check "the command carries the tier's model" "$expected_command" \
  "$(run_in "$ROOT" pick read default | sed -n 's/^command=//p')"
check "outside its folders nothing is chosen" "$expected_builtin" "$(picked "$OUTSIDE" read default --small)"
check "nor in a sibling sharing the prefix" "$expected_builtin" "$(picked "$TEST_HOME/clients-old" read default)"
check "nor through a symlink leading out" "$expected_builtin" "$(picked "$ROOT/link-out" read default)"
check "nor through .. leading out" "$expected_builtin" "$(picked "$ROOT/../hobby" read default)"
check "through a symlink leading in it is" "$expected_first" "$(picked "$TEST_HOME/link-in" read default)"
check "show lists both tools inside the folders" "2" "$(run_in "$ROOT" show | wc -l | tr -d ' ')"
check "show prints none outside them" "$expected_none" "$(run_in "$OUTSIDE" show)"

# ── quota ──
used 75 1
check "a read that lands on the limit is taken" "$expected_first" "$(picked "$ROOT" read default)"
used 76 1
check "a read past the limit is not" "$expected_builtin" "$(picked "$ROOT" read default)"
expected_reason="first-hand: 5h 76% + 5%, week 1% + 5% passes the 80% limit"
check "and the reason carries the sum" "$expected_reason" "$(passed_over "$ROOT" read default | head -1)"
check "a small read moves to the next tool" "lent-account" "$(picked "$ROOT" read default --small)"
used 56 1
check "writing stops at its own, lower limit" "$expected_builtin" "$(picked "$ROOT" write default)"
check "while reading goes on" "$expected_first" "$(picked "$ROOT" read default)"
used 1 76
check "the weekly window counts too" "$expected_builtin" "$(picked "$ROOT" read default)"
used 60 1
check "four at once fit" "$expected_first" "$(picked "$ROOT" read default --count 4)"
check "five at once do not" "$expected_builtin" "$(picked "$ROOT" read default --count 5)"
usage_log run "2026-12-23T01:00:00Z" 99 "$PAST" 1 "$LATER"
check "a window past its reset counts as unused" "$expected_first" "$(picked "$ROOT" read default)"
used 3 1
usage_log other "2026-12-23T02:00:00Z" 90 "$LATER" 1 "$LATER"
touch -t 203001010000 "$LOGS/run.jsonl"
check "the newest reading wins, not the newest file" "$expected_builtin" "$(picked "$ROOT" read default)"
used 99 1
sed 's/"rate_limits":{/"rate_limits":{"limit_id":"side_model",/;s/:99,/:0,/;s/T01/T03/' "$LOGS/run.jsonl" > "$LOGS/other.jsonl"
check "another limit's reading is not taken for Codex's own" "$expected_builtin" "$(picked "$ROOT" read default)"
rm "$LOGS/other.jsonl"
used 3 1
check "a tier with no estimate takes no ordinary job" "$expected_builtin" "$(picked "$ROOT" read strong)"
check "but takes one small read" "$expected_first" "$(picked "$ROOT" read strong --small)"
check "and only one" "$expected_builtin" "$(picked "$ROOT" read strong --small --count 2)"
check "and no small write" "$expected_builtin" "$(picked "$ROOT" write strong --small)"
rm "$LOGS/run.jsonl"
check "with no reading an ordinary read is not taken" "$expected_builtin" "$(picked "$ROOT" read default)"
printf '{"payload":{"rate_limits":{"primary":"new shape"}}}\n' > "$LOGS/run.jsonl"
check "nor with a reading in a shape it does not know" "$expected_builtin" "$(picked "$ROOT" read default)"
used 3 1; sed -i.bak 's/"primary":{[^}]*}/"primary":null/' "$LOGS/run.jsonl"
check "nor with one of the two windows missing" "$expected_builtin" "$(picked "$ROOT" read default)"
used 99 1
mkdir -p "$TEST_HOME/other-home/sessions/2026/12/23"
mv "$LOGS/run.jsonl" "$TEST_HOME/other-home/sessions/2026/12/23/"
sed -i.bak 's|^command  = codex|command  = CODEX_HOME="$HOME/other-home" codex|' "$FILE"
check "the log is read from the command's own CODEX_HOME" \
  "first-hand: 5h 99% + 5%, week 1% + 5% passes the 80% limit" "$(passed_over "$ROOT" read default | head -1)"

# ── a tool reported exhausted rests until its reset ──
write_order
used 3 1
STATE="${FILE%.md}.state.json"
run exhausted first-hand --until "$LATER" >/dev/null
check "an exhausted tool is passed over" "lent-account" "$(picked "$ROOT" read default --small)"
printf '{"first-hand": %s, "gone": "bad"}' "$LATER" > "$STATE"
check "one bad record does not free the others" "lent-account" "$(picked "$ROOT" read default --small)"
for odd in nan inf 1e20 "${LATER}000" "$PAST"; do
  check "a reset of [$odd] is refused" "1" "$(run exhausted first-hand --until "$odd" >/dev/null 2>&1; echo $?)"
done
printf '{"first-hand": %s}' "$PAST" > "$STATE"
check "and returns after its reset" "$expected_first" "$(picked "$ROOT" read default)"
run exhausted first-hand >/dev/null
expected_rest="5h"
check "with no reset known it rests five hours" "$expected_rest" "$(python3 -c '
import json, sys, time
left = json.load(open(sys.argv[1]))["first-hand"] - time.time()
print("5h" if 17900 < left <= 18000 else left)' "$STATE")"
check "an unknown name is refused" "1" "$(run exhausted nobody >/dev/null 2>&1; echo $?)"
printf 'not json' > "$STATE"
check "a broken record holds nothing back" "$expected_first" "$(picked "$ROOT" read default)"
rm "$STATE"

# ── quota = count: pick itself keeps the tally ──
TALLY="${FILE%.md}.count.jsonl"
write_counted() {
  write_order
  sed -i.bak '/^\[lent-account\]/a\
quota    = count\
estimate = default 30' "$FILE"
  { sed -n '/^\[lent-account\]/,$p' "$FILE"; echo; sed '/^\[lent-account\]/,$d' "$FILE"; } > "$FILE.new"
  mv "$FILE.new" "$FILE"
}
write_counted
used 3 1
check "a read goes to the counted tool listed first" "lent-account" "$(picked "$ROOT" read default)"
check "a write goes past it" "$expected_first" "$(picked "$ROOT" write default)"
check "only its own pick was tallied" "1" "$(wc -l < "$TALLY" | tr -d ' ')"
check "asking what may run here is not tallied" "1" "$(run_in "$ROOT" show >/dev/null; wc -l < "$TALLY" | tr -d ' ')"
expected_because="5h by count 30% + 30% within the 80% limit"
check "the answer carries the tally" "$expected_because" \
  "$(run_in "$ROOT" pick read default | sed -n 's/^because=//p')"
check "past the limit the next tool is chosen" "$expected_first" "$(picked "$ROOT" read default)"
check "and that answer adds nothing" "2" "$(wc -l < "$TALLY" | tr -d ' ')"
tally() { printf '{"tool": "%s", "at": %s, "share": %s}\n' "$1" "$2" "$3"; }
NOW=$(date +%s)
{ tally lent-account $((NOW - 18060)) 60; tally first-hand "$NOW" 60; } > "$TALLY"
check "a pick older than five hours, or another tool's, does not count" "lent-account" "$(picked "$ROOT" read default)"
tally lent-account $((NOW - 17900)) 60 > "$TALLY"
check "one just inside five hours does" "$expected_first" "$(picked "$ROOT" read default)"
rm "$TALLY"
check "several at once are weighed together" "$expected_first" "$(picked "$ROOT" read default --count 3)"
run_in "$ROOT" pick read default --count 2 > /dev/null
check "and tallied together" "60.0" "$(python3 -c 'import json, sys; print(json.loads(open(sys.argv[1]).read())["share"])' "$TALLY")"
{ tally lent-account "$NOW" 60; echo; } > "$TALLY"
check "a blank line is no fault" "$expected_first" "$(picked "$ROOT" read default)"
for broken in 'not json' '[]' '{"tool": "lent-account"}' '{"tool": "lent-account", "at": "x", "share": 1}' '{"tool": "lent-account", "at": NaN, "share": 1}' "{\"tool\": \"lent-account\", \"at\": $NOW, \"share\": NaN}" \
  "$(tally lent-account "$NOW" -500)" "$(tally lent-account "1$(printf '0%.0s' {1..400})" 1)"; do
  printf '%s\n' "$broken" > "$TALLY"
  check "a tally it cannot read [$broken] allows a small read only" "$expected_first|lent-account" \
    "$(picked "$ROOT" read default)|$(picked "$ROOT" read default --small)"
done
check "and says so even when another tool takes the job" "1" \
  "$(cd "$ROOT" && run pick read default 2>&1 >/dev/null | grep -c 'count.jsonl cannot be read')"
used 90 1
check "and names the file to mend" "1" "$(passed_over "$ROOT" read default | grep -c 'count.jsonl cannot be read')"
used 3 1
rm "$TALLY"
mkdir "$TALLY"
expected_uncounted="1"
check "a pick that cannot be written down says so" "$expected_uncounted" \
  "$(cd "$ROOT" && run pick read default --small 2>&1 >/dev/null | grep -c 'was not counted')"
rmdir "$TALLY"
run exhausted lent-account --until "$LATER" >/dev/null
check "a counted tool reported exhausted still rests" "$expected_first" "$(picked "$ROOT" read default)"
rm "$STATE"

# ── a file it cannot take at its word is no tool at all ──
void() { # desc — FILE is already written
  check "void: $1" "$expected_builtin|$expected_none" \
    "$(picked "$ROOT" read default)|$(run_in "$ROOT" show)"
  check "void, and says why: $1" "1" "$(cd "$ROOT" && run show 2>&1 >/dev/null | grep -c 'is ignored')"
}
printf 'codex exec -m {model} -\ndefault=m-mid\nscope=work\n' > "$FILE"; void "the older format"
edited() { write_order; sed -i.bak "$1" "$FILE"; }
edited 's/^folders /folder  /'; void "a mistyped key"
edited 's/^folders  =/  folders =/'; void "an indented line, which would join the one above"
edited 's/^folders  = .*/folders = clients/'; void "a relative folder"
edited 's/^folders  = .*/folders = ~/'; void "the home folder"
edited 's/^folders  = .*/folders = \//'; void "a folder holding home"
edited 's/^folders  = .*/folders =/'; void "an empty folder list"
edited 's/^use  .*/use = read, delete/'; void "an unknown use"
edited 's/^limit  .*/limit = read 800/'; void "a limit past 100"
edited 's/^limit  .*/limit = read lots/'; void "a limit that is no number"
edited 's/^models  .*/models = m-mid/'; void "a model with no tier"
edited '/^models/d'; void "a missing key"
edited 's/^\[first-hand\]/[builtin]/'; void "a reserved name"
edited 's/^\[lent-account\]/[first-hand]/'; void "the same name twice"
edited 's/^\[first-hand\]/[first-hand] folders = ~\/clients/;/^folders /d'; void "text after a section header"
edited $'s/^command  = .*/&\u2028folders = ~\\/clients/;/^folders /d'
void "a line broken by a separator only some readers see"
edited 's/^limit  .*/limit = write 10, write 99/'; void "a limit given twice"
edited 's/^command  = .*/command = bash -lc "CODEX_HOME=\/nowhere codex exec -"/'; void "a Codex quota behind a wrapper"
for bare in 'CODEX_HOME=~\/x' 'A=1 B=2' 'export A=1'; do
  edited "s/^command = CLAUDE.*/command = $bare/"; void "a command that names no tool [$bare]"
done
for wrapper in setsid bash 'env -i' python3 /usr/bin/python3.12 npx uvx sudo; do
  edited "s|^command = CLAUDE.*|command = A=1 $wrapper ask {model}|"; void "a command behind a wrapper [$wrapper]"
done
: > "$FILE"; void "an empty file"

# Root reads any file, and Git Bash ignores chmod, so ask before asserting.
write_order
chmod 000 "$FILE"
if [ -r "$FILE" ]; then
  echo "  n/a  · this platform cannot make a file unreadable"
else
  void "a file that cannot be read"
fi
chmod 600 "$FILE"

{ printf '\xef\xbb\xbf'; sed 's/$/\r/' "$FILE"; } > "$FILE.crlf" && mv "$FILE.crlf" "$FILE"
check "a CRLF file with a byte-order mark reads the same" "$expected_first|$expected_builtin" \
  "$(picked "$ROOT" read default)|$(picked "$OUTSIDE" read default)"
write_order; sed -i.bak '/^folders/d' "$FILE"
check "a tool with no folders line runs anywhere" "$expected_first" "$(picked "$OUTSIDE" write default)"
sed -i.bak 's/^\[first-hand\]/[公司]/' "$FILE"
check "a name in any script is printed on any console" "公司" "$(PYTHONIOENCODING=cp1252 picked "$OUTSIDE" write default)"
printf 'none\n' > "$FILE"
check "a declined profile keeps to the built-in" "$expected_builtin" "$(picked "$ROOT" read default --small)"
rm "$FILE"
check "so does one never asked" "$expected_builtin" "$(picked "$ROOT" read default --small)"

echo ""
echo "$pass passed, $fail failed"
[ "$fail" -eq 0 ]
