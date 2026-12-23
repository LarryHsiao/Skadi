#!/bin/bash
# Offline tests for the company-account guard. The contract: a Bash call that
# runs a tool the profile's subagent-runner.md holds to some folders is denied
# outside them, with a reason; the same call beneath them, any other command,
# and a tool with no folders line pass silently.
# No CLI is ever run: the hook only reads the command's text.
# Run: bash company-account-guard.test.sh
#
# The commands under test are single-quoted on purpose: the hook must see `$`
# and backticks as typed, and the order file its `~`.
# shellcheck disable=SC2016,SC2088
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
HOOK="$HERE/company-account-guard.py"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
TMP="$(cd "$TMP" && pwd -P)"
HOMEDIR="$TMP/home"
JOB="$HOMEDIR/jobs/app"
HOBBY="$HOMEDIR/hobby"
mkdir -p "$JOB" "$HOBBY" "$HOMEDIR/.claude-work" "$HOMEDIR/.claude-acme" \
  "$HOMEDIR/.skadi/profiles/"{personal,work,declined,renamed,older,mixed} \
  "$HOMEDIR/.skadi/install" "$HOMEDIR/elsewhere" "$HOMEDIR/.claude-big-co"
ln -s "$HOBBY" "$JOB/link-out"
# section <name> <folders or -> <command> — one tool of an order file
section() {
  printf '[%s]\ncommand = %s\nuse = read, write\nmodels = default:m\n' "$1" "$3"
  [[ "$2" == - ]] || printf 'folders = %s\n' "$2"
}
order_of() { echo "$HOMEDIR/.skadi/profiles/$1/subagent-runner.md"; }
{ section codex '~/jobs' 'codex exec -m {model} -'
  section lent '~/jobs' 'CLAUDE_CONFIG_DIR="$HOME/.claude-work" claude -p --model {model}'
} > "$(order_of personal)"
section codex - 'codex exec -m {model} -' > "$(order_of work)"
{ section house '~/jobs' 'CLAUDE_CONFIG_DIR=~/.claude-acme claude -p --model {model}'
  section other '~/jobs' 'gemini-cli -p -m {model}'
  section script '~/jobs' '~/bin/ask.sh {model}'
  section hyphens '~/jobs' 'CLAUDE_CONFIG_DIR=~/.claude-big-co claude -p'
  section moved '~/jobs' 'CLAUDE_CONFIG_DIR=~/elsewhere claude -p'
} > "$(order_of renamed)"
printf 'codex exec -m {model} -\ndefault=m\n' > "$(order_of older)"
# One account of each CLI lent for some folders, beside one that may run anywhere.
{ section mine - 'codex exec -m {model} -'
  section company '~/jobs' 'CODEX_HOME=~/.codex-work codex exec -m {model} -'
  section own - 'CLAUDE_CONFIG_DIR=~/.claude-personal claude -p'
  section lent '~/jobs' 'CLAUDE_CONFIG_DIR=~/.claude-work claude -p'
} > "$(order_of mixed)"
printf 'moved\t%s\t%s\n' "$HOMEDIR/elsewhere" "$HOMEDIR/.codex-moved" > "$HOMEDIR/.skadi/install/roots.tsv"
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
PROFILE=work allowed "a tool with no folders line" "$HOBBY" "codex exec -"
PROFILE=declined allowed "a profile with no runner" "$HOBBY" "codex exec -"
PROFILE=absent allowed "a profile never asked" "$HOBBY" "codex exec -"

# ── the names come from the file, not from this repo ──
ACME='CLAUDE_CONFIG_DIR=~/.claude-acme claude -p hi'
PROFILE=renamed denied "another account by its config folder" "$HOBBY" "$ACME"
PROFILE=renamed denied "and by its alias" "$HOBBY" "claude-acme -p hi"
PROFILE=renamed allowed "and lets it through in its folders" "$JOB" "$ACME"
PROFILE=renamed denied "a CLI this repo has never heard of" "$HOBBY" "gemini-cli -p hi"
PROFILE=renamed denied "and behind its launcher" "$HOBBY" "npx gemini-cli -p hi"
PROFILE=renamed allowed "in its folders" "$JOB" "npx gemini-cli -p hi"
PROFILE=renamed allowed "Codex, which that file does not hold" "$HOBBY" "codex exec -"
PROFILE=renamed allowed "a Claude account it does not name" "$HOBBY" "$CLAUDE_WORK hi"

PROFILE=renamed denied "a verbose flag is not a question about the tool" "$HOBBY" "gemini-cli -p hi -v"
PROFILE=renamed allowed "its version alone is" "$HOBBY" "gemini-cli --version"
PROFILE=renamed denied "a pinned version of it" "$HOBBY" "npx gemini-cli@latest -p hi"
PROFILE=renamed denied "a script that is the tool" "$HOBBY" "~/bin/ask.sh m"
PROFILE=renamed denied "and handed to its interpreter" "$HOBBY" "bash ~/bin/ask.sh m"
PROFILE=renamed allowed "another script handed to one" "$HOBBY" "python3 -m pytest && bash ~/bin/other.sh"
PROFILE=renamed denied "an alias with hyphens" "$HOBBY" "claude-big-co -p hi"
PROFILE=renamed denied "an alias whose folder the install registry names" "$HOBBY" "claude-moved -p hi"
PROFILE=renamed denied "an alias whose folder cannot be found" "$HOBBY" "claude-nowhere -p hi"
PROFILE=renamed allowed "a hook whose file name begins like one" "$HOBBY" "~/.claude/hooks/claude-md-excludes.py"

# ── two accounts of one CLI, only one of them lent ──
PROFILE=mixed allowed "the free Codex account" "$HOBBY" "codex exec -"
PROFILE=mixed denied "the lent Codex account" "$HOBBY" "CODEX_HOME=~/.codex-work codex exec -"
PROFILE=mixed denied "and by its alias" "$HOBBY" "codex-work exec -"
PROFILE=mixed allowed "the lent Codex account in its folders" "$JOB" "codex-work exec -"
PROFILE=mixed denied "a Codex account the file does not name" "$HOBBY" "CODEX_HOME=~/.codex-new codex exec -"
PROFILE=mixed denied "a Codex account that cannot be told" "$HOBBY" 'CODEX_HOME="$(pick)" codex exec -'
PROFILE=mixed allowed "the free Claude account" "$HOBBY" "claude -p hi"
PROFILE=mixed denied "a Claude account that cannot be told" "$HOBBY" 'CLAUDE_CONFIG_DIR="$(pick)" claude -p hi'
denied "another Codex home, when Codex as such is lent" "$HOBBY" "CODEX_HOME=~/.codex-new codex exec -"

# ── the variable taken away again ──
DEFAULT_LENT="$HOMEDIR/.skadi/profiles/plain"; mkdir -p "$DEFAULT_LENT"
section lent '~/jobs' 'CLAUDE_CONFIG_DIR=~/.claude claude -p' > "$DEFAULT_LENT/subagent-runner.md"
PROFILE=plain denied "by env -u" "$HOBBY" "env -u CLAUDE_CONFIG_DIR claude -p hi"
PROFILE=plain denied "by env --unset=" "$HOBBY" "env --unset=CLAUDE_CONFIG_DIR claude -p hi"
PROFILE=plain denied "by env -i" "$HOBBY" "env -i claude -p hi"
PROFILE=plain denied "by unset" "$HOBBY" "unset CLAUDE_CONFIG_DIR; claude -p hi"
PROFILE=plain allowed "left in place, it is another account" "$HOBBY" "claude -p hi"

# ── a file it cannot take at its word ──
PROFILE=older denied "an alias whose folder cannot be found, anywhere" "$JOB" "claude-nowhere -p hi"
PROFILE=older denied "Codex anywhere" "$JOB" "codex exec -"
PROFILE=older denied "another Claude account anywhere" "$JOB" "$CLAUDE_WORK hi"
PROFILE=older denied "a Claude account that cannot be told" "$JOB" 'CLAUDE_CONFIG_DIR="$(pick)" claude -p hi'
PROFILE=older allowed "the session's own Claude account" "$JOB" "claude -p hi"
PROFILE=older allowed "any other command" "$JOB" "git status"
mv "$HOMEDIR/jobs" "$HOMEDIR/moved"
denied "a declared folder that is gone" "$HOMEDIR/moved/app" "codex exec -"
mv "$HOMEDIR/moved" "$HOMEDIR/jobs"

# ── a payload it cannot read stops no work ──
expected_malformed="0:"
actual_malformed="$(printf 'not json codex' | HOME="$HOMEDIR" SKADI_PROFILE=personal python3 "$HOOK" 2>/dev/null; echo "$?:")"
check "a malformed payload passes" "$expected_malformed" "$actual_malformed"

echo ""
echo "── $pass passed, $fail failed ──"
[[ "$fail" -eq 0 ]]
