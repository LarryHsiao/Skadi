#!/bin/bash
# Offline tests for runner-first-guard. The contract: a built-in subagent is
# denied, with the command to run instead, while an outside tool could take the
# job; the exempt kinds, and every case where the choice is the built-in, pass
# silently; a malformed order file or a broken payload passes with one line for
# the user. No CLI is ever run.
# Run: bash runner-first-guard.test.sh
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
HOOK="$HERE/runner-first-guard.py"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
HOMEDIR="$TMP/home"
JOB="$HOMEDIR/clients/app"
HOBBY="$HOMEDIR/hobby"
ORDER="$HOMEDIR/.skadi/profiles/any/subagent-runner.md"
LOGS="$HOMEDIR/.codex/sessions/2026/12/23"
mkdir -p "$JOB" "$HOBBY" "$LOGS" "$(dirname "$ORDER")"

pass=0
fail=0
check() { # desc expected actual
  if [[ "$2" == "$3" ]]; then echo "  ok  · $1"; pass=$((pass + 1))
  else echo "  FAIL · $1 — expected [$2] got [$3]"; fail=$((fail + 1)); fi
}
used() { # percent of the 5-hour window
  local later=$(($(date +%s) + 3600))
  printf '{"timestamp":"t","payload":{"rate_limits":{"primary":{"used_percent":%s,"resets_at":%s},"secondary":{"used_percent":1,"resets_at":%s}}}}\n' \
    "$1" "$later" "$later" > "$LOGS/run.jsonl"
}
hook() { HOME="$HOMEDIR" SKADI_PROFILE=any CODEX_HOME='' python3 "$HOOK"; }
# answer <folder> <tool_input JSON> — "allow", "deny <the command named>", or
# "told <the user's line>"
answer() {
  printf '{"tool_name":"Agent","cwd":"%s","tool_input":%s}' "$1" "$2" | hook 2>&1 | python3 -c '
import json, sys
raw = sys.stdin.read().strip()
if not raw:
    print("allow"); sys.exit()
said = json.loads(raw)
if "systemMessage" in said:
    print("told", said["systemMessage"].count("\n") + 1); sys.exit()
said = said["hookSpecificOutput"]
print(said["permissionDecision"], said["permissionDecisionReason"].splitlines()[1])'
}

cat > "$ORDER" <<'FILE'
[some-tool]
command  = codex exec -m {model} -
use      = read, write
folders  = ~/clients
quota    = codex
estimate = mechanical 2, default 5, strong 8
models   = mechanical:m-small, default:m-mid, strong:m-big
FILE
used 3
GENERAL='{"subagent_type":"general-purpose","model":"sonnet","prompt":"Review the diff."}'
DENY_DEFAULT="deny codex exec -m m-mid -"

check "a general agent is sent to the outside tool" "$DENY_DEFAULT" "$(answer "$JOB" "$GENERAL")"
check "so is one with no type and no model" "$DENY_DEFAULT" "$(answer "$JOB" '{"prompt":"x"}')"
check "haiku asks for the mechanical tier" "deny codex exec -m m-small -" "$(answer "$JOB" '{"model":"haiku","prompt":"x"}')"
check "opus asks for the strong tier" "deny codex exec -m m-big -" "$(answer "$JOB" '{"model":"opus","prompt":"x"}')"

check "a fork passes" "allow" "$(answer "$JOB" '{"subagent_type":"fork","prompt":"x"}')"
check "web-fetch passes" "allow" "$(answer "$JOB" '{"subagent_type":"web-fetch","prompt":"x"}')"
check "a worktree agent passes" "allow" "$(answer "$JOB" '{"isolation":"worktree","prompt":"x"}')"
check "a remote agent does not" "$DENY_DEFAULT" "$(answer "$JOB" '{"isolation":"remote","prompt":"x"}')"
check "a brief with a written exemption passes" "allow" "$(answer "$JOB" '{"prompt":"Do it.\nrunner-exempt: needs this conversation\n"}')"
check "an exemption with no reason does not" "$DENY_DEFAULT" "$(answer "$JOB" '{"prompt":"runner-exempt:\nDo it."}')"
check "nor one only mentioned mid-line" "$DENY_DEFAULT" "$(answer "$JOB" '{"prompt":"Explain what runner-exempt: x means."}')"

check "outside the tool's folders the built-in passes" "allow" "$(answer "$HOBBY" "$GENERAL")"
used 70
check "past the write limit it passes" "allow" "$(answer "$JOB" "$GENERAL")"
check "a reading agent is still sent out" "$DENY_DEFAULT" "$(answer "$JOB" '{"subagent_type":"Explore","prompt":"x"}')"
used 3
cp "$ORDER" "$TMP/order"
sed -i.bak 's/^quota .*/quota = count/' "$ORDER"
check "for a counted tool it names pick, which keeps the tally" \
  "deny ~/.claude/hooks/subagent-runner.sh pick read default" "$(answer "$JOB" '{"subagent_type":"Explore","prompt":"x"}')"
check "and tallies nothing itself" "none" "$(ls "${ORDER%.md}.count.jsonl" 2>/dev/null || echo none)"
mv "$TMP/order" "$ORDER"
rm "$LOGS/run.jsonl"
check "with no quota reading it passes" "allow" "$(answer "$JOB" "$GENERAL")"

used 3
printf 'codex exec -m {model} -\ndefault=m\n' > "$ORDER"
check "a malformed order file passes, with one line for the user" "told 1" "$(answer "$JOB" "$GENERAL")"
printf 'none\n' > "$ORDER"
check "a declined profile passes" "allow" "$(answer "$JOB" "$GENERAL")"
rm "$ORDER"
check "a machine with no order file passes" "allow" "$(answer "$JOB" "$GENERAL")"

expected_broken="0:1"
actual_broken="$(out="$(printf 'not json' | hook 2>/dev/null)"; echo "$?:$(grep -c '"systemMessage": "runner-first-guard: skipped' <<< "$out")")"
check "a malformed payload passes, with one line for the user" "$expected_broken" "$actual_broken"

echo ""
echo "── $pass passed, $fail failed ──"
[[ "$fail" -eq 0 ]]
