#!/usr/bin/env bash

set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
TEST_HOME="$TMP/home"
PROJECT="$TEST_HOME/projects/example"
mkdir -p "$PROJECT"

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

default_dir="$(HOME="$TEST_HOME" "$HERE/skadi-state.sh" project-dir default "$PROJECT")"
paired_dir="$(HOME="$TEST_HOME" "$HERE/skadi-state.sh" project-dir .codex "$PROJECT")"
personal_dir="$(HOME="$TEST_HOME" "$HERE/skadi-state.sh" project-dir personal "$PROJECT")"
check "paired default roots share state" "$default_dir" "$paired_dir"
check "personal profile remains isolated" different "$([ "$default_dir" != "$personal_dir" ] && echo different || echo same)"
check "path resolves below profile project" "$default_dir/jira_config.md" "$(HOME="$TEST_HOME" "$HERE/skadi-state.sh" path default "$PROJECT" jira_config.md)"

expected_profile_path="$TEST_HOME/.skadi/profiles/personal/repo_groups.md"
check "profile-path ignores the working directory" "$expected_profile_path" "$(cd "$PROJECT" && HOME="$TEST_HOME" "$HERE/skadi-state.sh" profile-path personal repo_groups.md)"
check "profile-path maps the codex alias to its profile" "$TEST_HOME/.skadi/profiles/work/repo_groups.md" "$(HOME="$TEST_HOME" "$HERE/skadi-state.sh" profile-path .codex-work repo_groups.md)"
HOME="$TEST_HOME" "$HERE/skadi-state.sh" profile-path personal >/dev/null 2>&1
check "profile-path refuses a missing filename" 1 "$?"

canonical_project="$(cd "$PROJECT" && pwd -P)"
legacy_key="${canonical_project//\//-}"
legacy="$TEST_HOME/.claude/projects/$legacy_key/memory"
mkdir -p "$legacy"
printf 'legacy value\n' > "$legacy/jira_config.md"
HOME="$TEST_HOME" "$HERE/skadi-state.sh" migrate default "$PROJECT" "$TEST_HOME/.claude" >/dev/null
check "legacy value migrates when neutral value is absent" "legacy value" "$(cat "$default_dir/jira_config.md")"

printf 'different value\n' > "$legacy/jira_config.md"
HOME="$TEST_HOME" "$HERE/skadi-state.sh" migrate default "$PROJECT" "$TEST_HOME/.claude" >/dev/null 2>&1
check "migration refuses a conflict" 2 "$?"
check "conflict does not overwrite neutral state" "legacy value" "$(cat "$default_dir/jira_config.md")"

# Routing falls back from the folder to the profile.
at() { HOME="$TEST_HOME" "$HERE/skadi-state.sh" path "$1" "$PROJECT" "$2"; }
shared="$TEST_HOME/.skadi/profiles/personal"
folder="$(HOME="$TEST_HOME" "$HERE/skadi-state.sh" project-dir personal "$PROJECT")"

for name in repo_routing.md forge_routing.md base_branch.md state_mapping.md; do
  check "$name with neither file resolves to the shared one" "$shared/$name" "$(at personal "$name")"
  mkdir -p "$shared" "$folder"
  printf 'shared\n' > "$shared/$name"
  check "$name with only a shared file resolves to it" "$shared/$name" "$(at personal "$name")"
  printf 'folder\n' > "$folder/$name"
  check "$name in the folder wins over the shared one" "$folder/$name" "$(at personal "$name")"
done
check "another profile does not see this profile's shared file" "$TEST_HOME/.skadi/profiles/work/repo_routing.md" "$(at work repo_routing.md)"
check "other state files stay per folder" "$folder/working_hours.md" "$(at personal working_hours.md)"

# A migrate must not plant a folder copy that hides the shared routing.
printf 'old route\n' > "$legacy/repo_routing.md"
rm -f "$default_dir/repo_routing.md" "$default_dir/jira_config.md"
mkdir -p "$TEST_HOME/.skadi/profiles/default"
printf 'shared\n' > "$TEST_HOME/.skadi/profiles/default/repo_routing.md"
HOME="$TEST_HOME" "$HERE/skadi-state.sh" migrate default "$PROJECT" "$TEST_HOME/.claude" >/dev/null 2>&1
check "migrate leaves a shared routing file unshadowed" absent "$([ -e "$default_dir/repo_routing.md" ] && echo present || echo absent)"
check "migrate still copies the other files" present "$([ -e "$default_dir/jira_config.md" ] && echo present || echo absent)"

echo ""
echo "── $pass passed, $fail failed ──"
[ "$fail" -eq 0 ]
