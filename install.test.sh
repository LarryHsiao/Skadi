#!/bin/bash
# Offline tests for install.sh's global CLAUDE.md choice. The contract: the
# default root (~/.claude) carries no CLAUDE.md when a profile root actually
# stands beside it — Claude Code ignores it there (CLAUDE_CONFIG_DIR is set) and
# warns about it. A copy or a one-line stub left by an earlier install is
# removed; any other content is left alone. On a single-root machine ~/.claude *is* the
# active root and must carry the full global rules.
# Run: bash install.test.sh
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
INSTALL="$HERE/install.sh"
FULL="$HERE/CLAUDE.md"
LEGACY_STUB='# Active config lives in the profile root (e.g. ~/.claude-personal or ~/.claude-work).'
pass=0
fail=0

check() { # desc expected actual
  if [[ "$2" == "$3" ]]; then echo "  ok  · $1"; pass=$((pass + 1))
  else echo "  FAIL · $1 — expected [$2] got [$3]"; fail=$((fail + 1)); fi
}

# What stands at the given path. The whole file is compared, not its first
# line, so a reworded copy cannot quietly pass for the full text.
which_claude_md() { # path
  if [[ ! -e "$1" ]]; then echo "absent"
  elif cmp -s "$1" "$FULL"; then echo "full"
  else echo "other"; fi
}

# Each case drives the real script against its own throwaway HOME, so a profile
# root one case creates cannot be seen by another. ~19s per run on Windows;
# that is the price of testing install.sh itself rather than a copy of its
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

# ── 2 · a profile root stands beside it: the default root carries no file ──
expected_beside="absent"
mkdir -p "$TMP/beside/.claude" "$TMP/beside/.claude-personal"
run_install "$TMP/beside" "$TMP/beside/.claude"
actual_beside="$(which_claude_md "$TMP/beside/.claude/CLAUDE.md")"
check "default root beside a profile root carries no CLAUDE.md" "$expected_beside" "$actual_beside"

# ── 2b · a stub left by an earlier install is removed ──
expected_legacy="absent"
mkdir -p "$TMP/legacy/.claude" "$TMP/legacy/.claude-personal"
printf '%s\n' "$LEGACY_STUB" > "$TMP/legacy/.claude/CLAUDE.md"
run_install "$TMP/legacy" "$TMP/legacy/.claude"
actual_legacy="$(which_claude_md "$TMP/legacy/.claude/CLAUDE.md")"
check "a legacy stub beside a profile root is removed" "$expected_legacy" "$actual_legacy"

# ── 2c · an earlier full copy is removed once a profile root joins it ──
expected_earlier="absent"
mkdir -p "$TMP/earlier/.claude" "$TMP/earlier/.claude-personal"
earlier_commit="$(git -C "$HERE" log -2 --format=%H -- CLAUDE.md | tail -1)"
git -C "$HERE" show "$earlier_commit:CLAUDE.md" > "$TMP/earlier/.claude/CLAUDE.md"
run_install "$TMP/earlier" "$TMP/earlier/.claude"
actual_earlier="$(which_claude_md "$TMP/earlier/.claude/CLAUDE.md")"
check "an earlier full copy beside a profile root is removed" "$expected_earlier" "$actual_earlier"

# ── 2d · a CLAUDE.md skadi never wrote is left alone ──
expected_own="my own notes"
mkdir -p "$TMP/own/.claude" "$TMP/own/.claude-personal"
printf 'my own notes\n' > "$TMP/own/.claude/CLAUDE.md"
run_install "$TMP/own" "$TMP/own/.claude"
actual_own="$(cat "$TMP/own/.claude/CLAUDE.md")"
check "a user-authored CLAUDE.md beside a profile root is kept" "$expected_own" "$actual_own"

# ── 2e · nor is one that matches some other file of the repo ──
expected_other="other"
mkdir -p "$TMP/other/.claude" "$TMP/other/.claude-personal"
git -C "$HERE" show HEAD:docs/style/general.md > "$TMP/other/.claude/CLAUDE.md"
run_install "$TMP/other" "$TMP/other/.claude"
actual_other="$(which_claude_md "$TMP/other/.claude/CLAUDE.md")"
check "a CLAUDE.md that matches another repo file is kept" "$expected_other" "$actual_other"

# ── 3 · the profile root itself always carries the full rules ──
# "Full" for a profile root is the repo's text with its paths naming that root.
expected_profile="full"
mkdir -p "$TMP/profile/.claude-personal"
run_install "$TMP/profile" "$TMP/profile/.claude-personal"
actual_profile="$(sed -E "s#~/\.claude/(hooks|skills|docs|output-styles|statusline\.sh|settings\.json|CLAUDE\.md)#~/.claude-personal/\1#g" "$FULL" \
  | cmp -s - "$TMP/profile/.claude-personal/CLAUDE.md" && echo full || echo other)"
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

# ── 6 · a root with no CLAUDE.md adds no entry ──
expected_none_excluded="absent"
actual_none_excluded="$([[ -e "$TMP/beside/settings.local.json" ]] && echo "present" || echo "absent")"
check "a root with no CLAUDE.md writes no local settings" "$expected_none_excluded" "$actual_none_excluded"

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
expected_plain="$(sed -e "s|{{SKADI_ROOT}}|$REPO_ROOT|g" -e "s|{{SKADI_PROFILE}}|personal|g" \
  -e "s|~/\.claude/|~/.claude-personal/|g" "$HERE/settings.json")"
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

# ── 12 · an undeclared work root is named, a declared one is not ──
work_root_hints() { # home
  HOME="$1" SKADI_LOCAL_SETTINGS="$1/settings.local.json" bash "$INSTALL" "$1/.claude" 2>/dev/null \
    | grep -c '^work root undeclared' || true
}
expected_hints="1:absent:0"
mkdir -p "$TMP/rootless/.claude" "$TMP/rootless/work"
undeclared_hints="$(work_root_hints "$TMP/rootless")"
[[ -e "$TMP/rootless/.skadi/work-root.md" ]] && seeded="present" || seeded="absent"
HOME="$TMP/rootless" bash "$HERE/hooks/work-root.sh" set "$TMP/rootless/work" >/dev/null 2>&1
check "install names an undeclared work root, never writes it, and is silent once declared" \
  "$expected_hints" "$undeclared_hints:$seeded:$(work_root_hints "$TMP/rootless")"

# ── 13 · a profile root's installed files name their own root ──
# Case 3 installed that root. Data folders (galadriel and the like) are not
# installed files, so their paths are not counted here.
installed_paths='(~|\$HOME|\$\{HOME\})/\.claude/(hooks|skills|docs|output-styles|statusline\.sh|settings\.json|CLAUDE\.md)'
default_refs() { # root
  grep -rIE "$installed_paths" "$1" 2>/dev/null | wc -l | tr -d ' '
}
expected_own_root="0:yes:yes"
in_settings="$(grep -qF '~/.claude-personal/hooks/' "$TMP/profile/.claude-personal/settings.json" && echo yes || echo no)"
in_skills="$(grep -rqF '~/.claude-personal/hooks/' "$TMP/profile/.claude-personal/skills" && echo yes || echo no)"
check "a profile root's installed files name their own root" \
  "$expected_own_root" "$(default_refs "$TMP/profile/.claude-personal"):$in_settings:$in_skills"

# ── 14 · the default root keeps the paths as the repo writes them ──
expected_default_kept="yes"
actual_default_kept="$(grep -qF '~/.claude/hooks/' "$TMP/alone/.claude/settings.json" && echo yes || echo no)"
check "the default root keeps ~/.claude/ paths" "$expected_default_kept" "$actual_default_kept"

# ── 15 · a second run over a rewritten root changes nothing ──
expected_rewrites="0"
actual_rewrites="$(HOME="$TMP/profile" SKADI_LOCAL_SETTINGS="$TMP/profile/settings.local.json" \
  bash "$INSTALL" "$TMP/profile/.claude-personal" 2>/dev/null | grep -cE '^(installed|pruned):' || true)"
check "a second run over a profile root installs nothing" "$expected_rewrites" "$actual_rewrites"

# ── 16 · a default root reached through a link is still the default root ──
# Windows without symlink rights copies instead of linking; the case is then skipped.
mkdir -p "$TMP/linked/real-claude"
if MSYS=winsymlinks:nativestrict ln -s "$TMP/linked/real-claude" "$TMP/linked/.claude" 2>/dev/null; then
  run_install "$TMP/linked" "$TMP/linked/.claude"
  expected_linked="yes"
  actual_linked="$(grep -qF '~/.claude/hooks/' "$TMP/linked/.claude/settings.json" && echo yes || echo no)"
  check "a linked default root keeps ~/.claude/ paths" "$expected_linked" "$actual_linked"
else
  echo "  skip · a linked default root — this machine cannot make a symlink"
fi

# ── 17 · a root outside HOME is named by its absolute path, overlay included ──
mkdir -p "$TMP/outside/home/.skadi/profiles/work" "$TMP/outside/elsewhere/.claude-work"
cat > "$TMP/outside/home/.skadi/profiles/work/settings.overlay.json" <<'EOF'
{ "otelHeadersHelper": "~/.claude/hooks/from-overlay.sh" }
EOF
run_install "$TMP/outside/home" "$TMP/outside/elsewhere/.claude-work"
outside_root="$TMP/outside/elsewhere/.claude-work"
command -v cygpath >/dev/null 2>&1 && outside_root="$(cygpath -m "$outside_root")"
expected_outside="$outside_root/hooks/from-overlay.sh:0"
actual_outside="$(setting "$TMP/outside/elsewhere/.claude-work/settings.json" 'd["otelHeadersHelper"]'):$(default_refs "$TMP/outside/elsewhere/.claude-work")"
check "a root outside HOME gets absolute paths, in the overlay too" "$expected_outside" "$actual_outside"

# ── 18 · a root whose name would break a hook command is refused ──
expected_refused="stopped:1"
mkdir -p "$TMP/spaced/.claude with space"
if HOME="$TMP/spaced" SKADI_LOCAL_SETTINGS="$TMP/spaced/settings.local.json" \
  bash "$INSTALL" "$TMP/spaced/.claude with space" >/dev/null 2>"$TMP/spaced/stderr"; then
  refused="completed"
else
  refused="stopped"
fi
check "a root with a space is refused and named" \
  "$expected_refused" "$refused:$(grep -c '^cannot rewrite paths' "$TMP/spaced/stderr" || true)"

# ── 19 · the repo never names one profile's installed files ──
# A profile path written into the source would reach every root unrewritten.
expected_profile_paths="0"
actual_profile_paths="$(git -C "$HERE" grep -IE '(~|\$HOME|\$\{HOME\})/\.claude-(personal|work)/(hooks|skills|docs|output-styles|statusline\.sh)' \
  -- skills docs output-styles settings.json CLAUDE.md | wc -l | tr -d ' ')"
check "no rule, skill or setting names a profile's own installed files" "$expected_profile_paths" "$actual_profile_paths"

# ── 20 · nothing keeps its data under the default root ──
# ~/.claude is one root among several and may be deleted; data belongs in ~/.skadi.
expected_data_paths="0"
# Matches the ~/ form and the joined forms, quoted either way.
data_path='\.claude["'\'']? *[/,] *["'\'']?(galadriel|previews|\.pomodoro)'
actual_data_paths="$(git -C "$HERE" grep -IE "$data_path" \
  -- hooks skills docs output-styles codex statusline.sh settings.json CLAUDE.md ':!docs/plans' | wc -l | tr -d ' ')"
check "no installable file keeps data under the default root" "$expected_data_paths" "$actual_data_paths"
expected_spellings="5"
actual_spellings="$(printf '%s\n' '~/.claude/galadriel' 'Path.home() / ".claude" / "galadriel"' \
  "os.path.join(home, '.claude', 'previews')" '$HOME/.claude/.pomodoro_state' 'root / ".claude"/"previews"' \
  | grep -cE "$data_path")"
check "the data-path guard reads every spelling" "$expected_spellings" "$actual_spellings"

# ── 21 · the clone's own settings are as they were ──
check "the real settings.local.json is unchanged" "$expected_real" "$(real_digest)"

echo ""
echo "── $pass passed, $fail failed ──"
[[ "$fail" -eq 0 ]]
