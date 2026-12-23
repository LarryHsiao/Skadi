#!/bin/bash
# Offline tests for the company-account guard. The contract: under a profile
# whose runner is scoped to work, a Bash call that runs Codex or the work Claude
# account outside the declared work root is denied, with a reason; the same call
# beneath the root, any other command, and any unscoped profile pass silently.
# No CLI is ever run: the hook only reads the command's text.
# Run: bash company-account-guard.test.sh
#
# The commands under test are single-quoted on purpose: the hook must see `$`
# and backticks as typed.
# shellcheck disable=SC2016
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
HOOK="$HERE/company-account-guard.py"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
TMP="$(cd "$TMP" && pwd -P)"
HOMEDIR="$TMP/home"
JOB="$HOMEDIR/jobs/app"
HOBBY="$HOMEDIR/hobby"
mkdir -p "$JOB" "$HOBBY" "$HOMEDIR/.skadi/install" "$HOMEDIR/.claude-work" \
  "$HOMEDIR/.skadi/profiles/"{personal,work,declined}
ln -s "$HOBBY" "$JOB/link-out"
printf '%s\n' "$HOMEDIR/jobs" > "$HOMEDIR/.skadi/work-root.md"
printf 'work\t%s\t%s\n' "$HOMEDIR/.claude-work" "$HOMEDIR/.codex-work" > "$HOMEDIR/.skadi/install/roots.tsv"
printf 'codex exec -m {model} -\nscope=work\n' > "$HOMEDIR/.skadi/profiles/personal/subagent-runner.md"
printf 'codex exec -m {model} -\n' > "$HOMEDIR/.skadi/profiles/work/subagent-runner.md"
printf 'none\n' > "$HOMEDIR/.skadi/profiles/declined/subagent-runner.md"

pass=0
fail=0
check() { # desc expected actual
  if [[ "$2" == "$3" ]]; then echo "  ok  · $1"; pass=$((pass + 1))
  else echo "  FAIL · $1 — expected [$2] got [$3]"; fail=$((fail + 1)); fi
}

# decision <folder> <command> — "deny" (with a reason naming the Agent tool),
# "allow", or whatever else the hook said.
decision() {
  python3 -c 'import json,sys; print(json.dumps({"tool_name":"Bash","cwd":sys.argv[1],"tool_input":{"command":sys.argv[2]}}))' "$1" "$2" \
    | HOME="$HOMEDIR" SKADI_PROFILE="${PROFILE-personal}" CLAUDE_CONFIG_DIR="$HOMEDIR/.claude-personal" python3 "$HOOK" 2>&1 \
    | python3 -c '
import json, sys
raw = sys.stdin.read().strip()
if not raw:
    print("allow"); sys.exit()
try:
    out = json.loads(raw)["hookSpecificOutput"]
except ValueError:
    print(raw); sys.exit()
named = "Agent tool" in out["permissionDecisionReason"]
print(out["permissionDecision"] if named else "no reason")'
}
denied() { check "denied: $1" "deny" "$(decision "$2" "$3")"; }
allowed() { check "allowed: $1" "allow" "$(decision "$2" "$3")"; }

BRIEF=$'<<\'EOT\'\nReview this. Don\'t edit.\nEOT'
CLAUDE_WORK='CLAUDE_CONFIG_DIR="$HOME/.claude-work" claude -p --tools "Read" --model haiku'

# ── the two accounts, outside and beneath the root ──
denied  "codex exec in a personal folder" "$HOBBY" "codex exec -m x - $BRIEF"
allowed "codex exec beneath the root" "$JOB" "codex exec -m x - $BRIEF"
denied  "the work Claude account in a personal folder" "$HOBBY" "$CLAUDE_WORK $BRIEF"
allowed "the work Claude account beneath the root" "$JOB" "$CLAUDE_WORK $BRIEF"
denied  "the claude-work alias in a personal folder" "$HOBBY" "claude-work -p hi"
allowed "the profile's own Claude account anywhere" "$HOBBY" "claude -p hi"

# ── shapes the call may take ──
denied "after a pipe" "$HOBBY" "cat brief.txt | codex exec -"
denied "with options before the verb" "$HOBBY" "codex -m x exec -"
denied "codex review" "$HOBBY" "codex review --uncommitted"
denied "by its full path" "$HOBBY" "/opt/homebrew/bin/codex exec -"
denied "behind launchers" "$HOBBY" "FOO=1 timeout 60 env BAR=2 codex exec -"
denied "in a quoted substitution" "$HOBBY" 'out="$(codex exec - < brief)"; echo "$out"'
denied "in backticks" "$HOBBY" 'out=`codex exec - < brief`'
denied "inside bash -c" "$HOBBY" 'bash -c "codex exec -"'
denied "in a loop" "$HOBBY" $'for i in 1 2; do\n  codex exec - < $i\ndone'
denied "in a case branch" "$HOBBY" 'case $x in a) codex exec -;; esac'
denied "after a line continuation" "$HOBBY" $'codex \\\n  exec -'
denied "the config folder exported first" "$HOBBY" 'export CLAUDE_CONFIG_DIR=~/.claude-work; claude -p hi'
denied "the config folder through a variable" "$HOBBY" 'D=$HOME/.claude-work; CLAUDE_CONFIG_DIR=$D claude -p hi'

denied "behind env -u" "$HOBBY" "env -u CLAUDECODE $CLAUDE_WORK hi"
denied "behind timeout with a signal" "$HOBBY" "gtimeout --signal KILL 60 codex exec -"
denied "behind xargs -I" "$HOBBY" "ls | xargs -I {} codex exec {}"
denied "inside zsh -lc" "$HOBBY" 'zsh -lc "codex exec -"'
denied "inside bash -c, the config folder set before it" "$HOBBY" 'CLAUDE_CONFIG_DIR=~/.claude-work bash -c "claude -p hi"'
denied "after a leading redirect" "$HOBBY" '2>/dev/null < brief codex exec -'
denied "with a redirect touching the verb" "$HOBBY" 'codex exec<brief 2>&1'
denied "in a process substitution" "$HOBBY" 'diff <(codex exec -) out.txt'

# ── where the call runs, not where the session stands ──
denied  "cd out of the root first" "$JOB" "cd $HOBBY && codex exec -"
denied  "cd .. out of the root" "$JOB" "cd ../../hobby; codex exec -"
denied  "cd through a symlink out" "$JOB" "cd link-out && codex exec -"
allowed "cd into the root first" "$HOBBY" "cd ~/jobs/app && codex exec -"
allowed "cd in a finished subshell does not carry over" "$JOB" "(cd $HOBBY && ls); codex exec -"
denied  "cd in a finished subshell does not carry over, the other way" "$HOBBY" "(cd $JOB && ls); codex exec -"
denied  "a folder that cannot be told" "$JOB" 'cd "$(somewhere)" && codex exec -'
denied  "codex pointed out of the root by -C" "$JOB" "codex exec -C $HOBBY -"
denied  "codex pointed out of the root by --cd=" "$JOB" "codex exec --cd=$HOBBY -"
allowed "codex pointed at \$PWD after a cd into the root" "$HOBBY" 'cd ~/jobs/app && codex exec -C "$PWD" -'
allowed "cd with flags inside the root" "$JOB" "cd -P -- ../app && codex exec -"
denied  "a second added folder outside the root" "$JOB" "$CLAUDE_WORK --add-dir $JOB $HOBBY"
denied  "a folder added from outside the root" "$JOB" "$CLAUDE_WORK --add-dir $HOBBY hi"

# ── naming a CLI is not running it ──
allowed "grep for the name" "$HOBBY" 'grep -rn "codex exec" docs | head'
allowed "a commit message" "$HOBBY" 'git commit -m "note; codex exec now runs reviews"'
allowed "a heredoc body" "$HOBBY" $'git commit -F - <<\'EOT\'\nguard:\ncodex exec is held to work\nEOT'
allowed "a comment" "$HOBBY" $'ls # then\n# codex exec -\npwd'
allowed "text beside a quoted substitution" "$HOBBY" 'echo "$(date) codex exec"'
allowed "a path holding the name" "$HOBBY" "cat docs/codex exec.md"
allowed "codex asked only about itself" "$HOBBY" "codex --version && codex login status"
allowed "the work account asked only about itself" "$HOBBY" "CLAUDE_CONFIG_DIR=~/.claude-work claude auth status"

allowed "codex exec asked for help" "$HOBBY" "codex exec --help"
allowed "a codex setting that ends in a verb" "$HOBBY" "codex mcp add e"
allowed "the work account's plugin list" "$HOBBY" "CLAUDE_CONFIG_DIR=~/.claude-work claude plugin list"
allowed "a search behind xargs" "$HOBBY" "ls | xargs -0 grep -l claude-work"

# ── who it holds ──
PROFILE=work allowed "a profile whose runner carries no scope" "$HOBBY" "codex exec -"
PROFILE=declined allowed "a profile with no runner" "$HOBBY" "codex exec -"
PROFILE=absent allowed "a profile never asked" "$HOBBY" "codex exec -"
rm "$HOMEDIR/.skadi/work-root.md"
denied "any folder while no work root is declared" "$JOB" "codex exec -"

# ── a payload it cannot read stops no work ──
expected_malformed="0:"
actual_malformed="$(printf 'not json codex' | HOME="$HOMEDIR" SKADI_PROFILE=personal python3 "$HOOK" 2>/dev/null; echo "$?:")"
check "a malformed payload passes" "$expected_malformed" "$actual_malformed"

echo ""
echo "── $pass passed, $fail failed ──"
[[ "$fail" -eq 0 ]]
