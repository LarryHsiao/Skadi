#!/usr/bin/env bash
# Test for durin-github-list.sh and durin-gitlab-list.sh. Run by hand: hooks/durin-list.test.sh
# Offline: throwaway repos whose origin URLs are never fetched, and stub `gh` /
# `glab` on PATH that log their arguments and print a canned PR/MR list.

set -u

HERE="$(cd "$(dirname "$0")" && pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

fail=0
check() {
  local name="$1" expected="$2" actual="$3"
  if [ "$expected" = "$actual" ]; then
    echo "ok   $name"
  else
    echo "FAIL $name"
    echo "       expected: [$expected]"
    echo "       actual:   [$actual]"
    fail=1
  fi
}

# --- stubs -----------------------------------------------------------------
STUBS="$WORK/stubs"
mkdir -p "$STUBS"
CALLS="$WORK/calls.log"

cat > "$STUBS/gh" <<'EOF'
#!/usr/bin/env bash
echo "gh $*" >> "$CALLS"
case "$1 $2" in
  "auth status") exit 0 ;;
  "pr list") cat "$FAKE_LIST"; exit 0 ;;
esac
exit 1
EOF

cat > "$STUBS/glab" <<'EOF'
#!/usr/bin/env bash
echo "glab $*" >> "$CALLS"
case "$1 $2" in
  "auth status") exit 0 ;;
  "api --paginate") cat "$FAKE_LIST"; exit 0 ;;
esac
exit 1
EOF
chmod +x "$STUBS/gh" "$STUBS/glab"

GH_LIST="$WORK/gh-list.json"
cat > "$GH_LIST" <<'EOF'
[
  {"url":"u/1","number":1,"title":"feat: a","body":"stop spending time","headRefName":"a","baseRefName":"main","isCrossRepository":false},
  {"url":"u/2","number":2,"title":"feat: b","body":"Tests: Pending","headRefName":"b","baseRefName":"main","isCrossRepository":false},
  {"url":"u/3","number":3,"title":"[PENDING] c","body":"","headRefName":"c","baseRefName":"main","isCrossRepository":false},
  {"url":"u/4","number":4,"title":"feat: d","body":null,"headRefName":"d","baseRefName":"main","isCrossRepository":true}
]
EOF

GL_LIST="$WORK/gl-list.json"
cat > "$GL_LIST" <<'EOF'
[
  {"web_url":"u/1","iid":1,"title":"feat: a","description":"an impending change","source_branch":"a","target_branch":"main","source_project_id":7,"target_project_id":7},
  {"web_url":"u/2","iid":2,"title":"feat: b","description":"pending review","source_branch":"b","target_branch":"main","source_project_id":7,"target_project_id":7},
  {"web_url":"u/4","iid":4,"title":"feat: d","description":null,"source_branch":"d","target_branch":"main","source_project_id":9,"target_project_id":7}
]
EOF

new_repo() {
  rm -rf "$WORK/repo"
  git init -q "$WORK/repo"
  git -C "$WORK/repo" remote add origin "$1"
  : > "$CALLS"
}

# Run a hook from an unrelated cwd ($WORK, no git tree), naming the repo.
run_from_elsewhere() {
  local hook="$1" list="$2"
  (cd "$WORK" && PATH="$STUBS:$PATH" CALLS="$CALLS" FAKE_LIST="$list" \
    "$HERE/$hook" all "$WORK/repo")
}

summary() { jq -c 'map([.number, .cross_repo])'; }

# 1. GitHub Enterprise host, dotted repo name, repo named from another cwd.
new_repo "git@github.example.com:owner/my.repo.git"
out=$(run_from_elsewhere durin-github-list.sh "$GH_LIST"); code=$?
expected_repo="--repo github.example.com/owner/my.repo"
check "github repo arg -> exit 0" "0" "$code"
check "github host parse -> gh pointed at host/owner/repo" "1" \
  "$(grep -c -- "pr list $expected_repo " "$CALLS")"

# 2. Word-bounded pending (spending kept, Pending dropped), [PENDING] title
#    dropped, cross_repo carried through.
expected='[[1,false],[4,true]]'
check "github pending word + cross_repo" "$expected" "$(printf '%s' "$out" | summary)"

# 3. https origin on github.com.
new_repo "https://github.com/owner/repo.git"
run_from_elsewhere durin-github-list.sh "$GH_LIST" >/dev/null
check "github https origin -> github.com/owner/repo" "1" \
  "$(grep -c -- "pr list --repo github.com/owner/repo " "$CALLS")"

# 4. Unparseable origin -> error JSON, non-zero.
new_repo "/some/local/path.git"
out=$(run_from_elsewhere durin-github-list.sh "$GH_LIST"); code=$?
check "github unparseable origin -> exit 1" "1" "$code"
check "github unparseable origin -> error JSON" "could not parse github origin: /some/local/path.git" \
  "$(printf '%s' "$out" | jq -r '.error')"

# 4b. ssh:// origin with a port -> the port is dropped from the host.
new_repo "ssh://git@ghe.example.com:2222/owner/repo.git"
run_from_elsewhere durin-github-list.sh "$GH_LIST" >/dev/null
check "github ssh origin with port -> port dropped" "1" \
  "$(grep -c -- "pr list --repo ghe.example.com/owner/repo " "$CALLS")"

# 4c. Relative-path origin -> refused, gh never asked for a list.
new_repo "../owner/repo"
out=$(run_from_elsewhere durin-github-list.sh "$GH_LIST"); code=$?
check "github relative origin -> exit 1" "1" "$code"
check "github relative origin -> no pr list call" "0" "$(grep -c -- "pr list" "$CALLS")"

# 5. Default repo is the cwd.
new_repo "https://github.com/owner/repo.git"
out=$(cd "$WORK/repo" && PATH="$STUBS:$PATH" CALLS="$CALLS" FAKE_LIST="$GH_LIST" \
  "$HERE/durin-github-list.sh" all); code=$?
check "github default repo = cwd -> exit 0" "0" "$code"

# 6. Repo argument that is no git tree -> error JSON naming it.
out=$(cd "$WORK" && PATH="$STUBS:$PATH" CALLS="$CALLS" FAKE_LIST="$GH_LIST" \
  "$HERE/durin-github-list.sh" all "$WORK/stubs"); code=$?
check "github non-repo arg -> exit 1" "1" "$code"
check "github non-repo arg -> error JSON" "not inside a git repo: $WORK/stubs" \
  "$(printf '%s' "$out" | jq -r '.error')"

# 7. GitLab: repo named from another cwd, host exported, pending word, cross_repo.
new_repo "git@gitlab.example.com:group/sub/project.git"
out=$(run_from_elsewhere durin-gitlab-list.sh "$GL_LIST"); code=$?
expected='[[1,false],[4,true]]'
check "gitlab repo arg -> exit 0" "0" "$code"
check "gitlab project path from named repo" "1" \
  "$(grep -c "api --paginate projects/group%2Fsub%2Fproject/merge_requests" "$CALLS")"
check "gitlab pending word + cross_repo" "$expected" "$(printf '%s' "$out" | summary)"

exit $fail
