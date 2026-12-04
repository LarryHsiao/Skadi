#!/bin/bash
# Offline tests for install.sh's global CLAUDE.md choice. The contract: the
# default root (~/.claude) takes the one-line stub only when a profile root
# actually stands beside it. Claude Code loads ~/.claude/CLAUDE.md as a baseline
# alongside whichever profile is active, so on a two-root machine the full file
# would arrive twice in one context window — that is what the stub cures. On a
# single-root machine ~/.claude *is* the active root, and stubbing it would
# leave the global rules nowhere at all.
# Run: bash install.test.sh
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
INSTALL="$HERE/install.sh"
FULL="$HERE/CLAUDE.md"
STUB="$HERE/CLAUDE.stub.md"
pass=0
fail=0

check() { # desc expected actual
  if [[ "$2" == "$3" ]]; then echo "  ok  · $1"; pass=$((pass + 1))
  else echo "  FAIL · $1 — expected [$2] got [$3]"; fail=$((fail + 1)); fi
}

# Which of the two sources landed at the given path. The whole file is compared,
# not its first line, so a reworded stub cannot quietly pass for the full text.
which_claude_md() { # path
  if cmp -s "$1" "$FULL"; then echo "full"
  elif cmp -s "$1" "$STUB"; then echo "stub"
  else echo "neither"; fi
}

# Each case drives the real script against its own throwaway HOME, so a profile
# root one case creates cannot be seen by another. ~19s per run on Windows;
# three runs is the price of testing install.sh itself rather than a copy of its
# condition, which would pass while the script stayed broken.
run_install() { # home root
  HOME="$1" SKADI_LOCAL_SETTINGS="$1/settings.local.json" bash "$INSTALL" "$2" >/dev/null 2>&1
}

# How many times the settings file of a case excludes the root's CLAUDE.md. The
# script stores the path as the OS spells it, so Windows needs the C:/ form.
exclusions() { # home root
  local entry="$2/CLAUDE.md"
  command -v cygpath >/dev/null 2>&1 && entry="$(cygpath -m "$entry")"
  grep -cF "\"$entry\"" "$1/settings.local.json" 2>/dev/null || true
}

# The clone's own local settings, which no run here may change.
REAL_SETTINGS="$HERE/.claude/settings.local.json"
real_digest() { md5sum "$REAL_SETTINGS" 2>/dev/null || echo "absent"; }
expected_real="$(real_digest)"

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
# Physical form, so a symlinked temp folder (macOS) reads the same on both sides.
TMP="$(cd "$TMP" && pwd -P)"

# ── 1 · single-root machine: the default root carries the full rules ──
expected_alone="full"
mkdir -p "$TMP/alone/.claude"
run_install "$TMP/alone" "$TMP/alone/.claude"
actual_alone="$(which_claude_md "$TMP/alone/.claude/CLAUDE.md")"
check "default root alone takes the full CLAUDE.md" "$expected_alone" "$actual_alone"

# ── 2 · a profile root stands beside it: the default root steps aside ──
expected_beside="stub"
mkdir -p "$TMP/beside/.claude" "$TMP/beside/.claude-personal"
run_install "$TMP/beside" "$TMP/beside/.claude"
actual_beside="$(which_claude_md "$TMP/beside/.claude/CLAUDE.md")"
check "default root beside a profile root takes the stub" "$expected_beside" "$actual_beside"

# ── 3 · the profile root itself always carries the full rules ──
expected_profile="full"
mkdir -p "$TMP/profile/.claude-personal"
run_install "$TMP/profile" "$TMP/profile/.claude-personal"
actual_profile="$(which_claude_md "$TMP/profile/.claude-personal/CLAUDE.md")"
check "profile root takes the full CLAUDE.md" "$expected_profile" "$actual_profile"

# ── 4 · a plugin-owned skills/synced file survives the skills prune ──
# Claude Code's own plugin-sync mechanism populates $CLAUDE_DIR/skills/synced;
# skadi's skills/ tree carries no such directory, so a prune with no exclusion
# would delete it as if it were stale skadi output. It must not.
expected_synced="present"
mkdir -p "$TMP/plugin/.claude/skills/synced/some-bucket/morning"
echo "plugin file" > "$TMP/plugin/.claude/skills/synced/some-bucket/morning/SKILL.md"
run_install "$TMP/plugin" "$TMP/plugin/.claude"
if [[ -f "$TMP/plugin/.claude/skills/synced/some-bucket/morning/SKILL.md" ]]; then
  actual_synced="present"
else
  actual_synced="pruned"
fi
check "plugin-owned skills/synced file is not pruned" "$expected_synced" "$actual_synced"

# ── 5 · a root with the full file is excluded from the clone, once ──
# Case 3 installed that root already; a second run must not add a second entry.
expected_full_excluded="1"
run_install "$TMP/profile" "$TMP/profile/.claude-personal"
actual_full_excluded="$(exclusions "$TMP/profile" "$TMP/profile/.claude-personal")"
check "full CLAUDE.md is excluded once across two runs" "$expected_full_excluded" "$actual_full_excluded"

# ── 6 · a stub root adds no entry ──
expected_stub_excluded="absent"
actual_stub_excluded="$([[ -e "$TMP/beside/settings.local.json" ]] && echo "present" || echo "absent")"
check "stub root writes no local settings" "$expected_stub_excluded" "$actual_stub_excluded"

# ── 7 · invalid settings survive, and the install still completes ──
expected_broken="0:{ not json:1"
mkdir -p "$TMP/broken/.claude-personal"
printf '{ not json' > "$TMP/broken/settings.local.json"
HOME="$TMP/broken" SKADI_LOCAL_SETTINGS="$TMP/broken/settings.local.json" \
  bash "$INSTALL" "$TMP/broken/.claude-personal" >/dev/null 2>"$TMP/broken/stderr"
status=$?
warnings="$(grep -c '^warning: .* not excluded' "$TMP/broken/stderr" || true)"
actual_broken="$status:$(cat "$TMP/broken/settings.local.json"):$warnings"
check "invalid settings are untouched, warned about, and the install completes" "$expected_broken" "$actual_broken"

# ── 8 · a profile with no overlay gets settings.json exactly as rendered ──
# Case 3 installed that root with no overlay file beside its profile.
REPO_ROOT="$(git -C "$HERE" rev-parse --show-toplevel 2>/dev/null || echo "$HERE")"
expected_plain="$(sed -e "s|{{SKADI_ROOT}}|$REPO_ROOT|g" -e "s|{{SKADI_PROFILE}}|personal|g" "$HERE/settings.json")"
actual_plain="$(cat "$TMP/profile/.claude-personal/settings.json")"
check "no overlay leaves settings.json as rendered" "$expected_plain" "$actual_plain"

# One fact about a settings file, read as JSON.
setting() { # file python-expression-over-d
  python3 -c 'import json,sys; d=json.load(open(sys.argv[1], encoding="utf-8")); print(eval(sys.argv[2]))' "$1" "$2"
}

# ── 9 · a profile's overlay is merged into its settings.json ──
# Skadi's own values stay, the overlay's keys are added, and a hook list in both
# keeps skadi's entries with the overlay's after them.
base_prompt_hooks="$(setting "$HERE/settings.json" 'len(d["hooks"]["UserPromptSubmit"])')"
expected_overlaid="work:1:helper:$((base_prompt_hooks + 1)):overlay-hook"
mkdir -p "$TMP/overlaid/.claude-work" "$TMP/overlaid/.skadi/profiles/work"
cat > "$TMP/overlaid/.skadi/profiles/work/settings.overlay.json" <<'EOF'
{
  "env": { "OVERLAY_KEY": "1" },
  "otelHeadersHelper": "helper",
  "hooks": { "UserPromptSubmit": [ { "hooks": [ { "type": "command", "command": "overlay-hook" } ] } ] }
}
EOF
run_install "$TMP/overlaid" "$TMP/overlaid/.claude-work"
actual_overlaid="$(setting "$TMP/overlaid/.claude-work/settings.json" \
  '":".join([d["env"]["SKADI_PROFILE"], d["env"]["OVERLAY_KEY"], d["otelHeadersHelper"], str(len(d["hooks"]["UserPromptSubmit"])), d["hooks"]["UserPromptSubmit"][-1]["hooks"][0]["command"]])')"
check "the work overlay is merged into the work settings.json" "$expected_overlaid" "$actual_overlaid"

# ── 10 · a second run finds the merged file up to date ──
expected_stable="1"
actual_stable="$(HOME="$TMP/overlaid" SKADI_LOCAL_SETTINGS="$TMP/overlaid/settings.local.json" \
  bash "$INSTALL" "$TMP/overlaid/.claude-work" 2>/dev/null | grep -c '^up to date: .*/settings\.json$' || true)"
check "a second run reports the merged settings.json up to date" "$expected_stable" "$actual_stable"

# ── 11 · an invalid overlay stops the install and leaves settings.json alone ──
expected_bad_overlay="stopped:kept:1"
printf '{ not json' > "$TMP/overlaid/.skadi/profiles/work/settings.overlay.json"
before_bad="$(md5sum < "$TMP/overlaid/.claude-work/settings.json")"
if HOME="$TMP/overlaid" SKADI_LOCAL_SETTINGS="$TMP/overlaid/settings.local.json" \
  bash "$INSTALL" "$TMP/overlaid/.claude-work" >/dev/null 2>"$TMP/overlaid/stderr"; then
  bad_status="completed"
else
  bad_status="stopped"
fi
[[ "$(md5sum < "$TMP/overlaid/.claude-work/settings.json")" == "$before_bad" ]] && bad_kept="kept" || bad_kept="changed"
bad_named="$(grep -c 'settings\.overlay\.json' "$TMP/overlaid/stderr" || true)"
check "an invalid overlay stops the install, keeps settings.json, and is named" \
  "$expected_bad_overlay" "$bad_status:$bad_kept:$bad_named"

# ── 12 · the clone's own settings are as they were ──
check "the real settings.local.json is unchanged" "$expected_real" "$(real_digest)"

echo ""
echo "── $pass passed, $fail failed ──"
[[ "$fail" -eq 0 ]]
