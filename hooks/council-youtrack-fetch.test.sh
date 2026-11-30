#!/usr/bin/env bash
# Test for council-youtrack-fetch.sh's issue fields (resolved, state).
# Run by hand: hooks/council-youtrack-fetch.test.sh
# A curl stub placed first on PATH answers the vault lookup with nothing (so
# secret.sh falls back to the env vars below) and serves canned YouTrack REST
# responses, so the hook's jq mapping runs for real with no network call.

set -u

HERE="$(cd "$(dirname "$0")" && pwd)"
HOOK="$HERE/council-youtrack-fetch.sh"

export YOUTRACK_URL="https://youtrack.example.test"
export YOUTRACK_TOKEN="dummy"
export BW_SERVE_URL="http://127.0.0.1:9"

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

stub_dir=$(mktemp -d)
trap 'rm -rf "$stub_dir"' EXIT

# Writes a curl stub that serves $1 as the issue body.
write_stub() {
  local issue="$1"
  printf '%s' "$issue" > "$stub_dir/issue.json"
  printf '%s' '[{"id":"1-1","text":"[PLAN] p","author":{"name":"Bot","login":"bot"},"created":1,"updated":1}]' \
    > "$stub_dir/comments.json"
  cat > "$stub_dir/curl" <<STUB
#!/usr/bin/env bash
out=""; url=""; prev=""
for a in "\$@"; do
  [[ "\$prev" == "-o" ]] && out="\$a"
  url="\$a"; prev="\$a"
done
case "\$url" in
  *"/list/object/items"*) exit 1 ;;
  *"/comments"*) src="$stub_dir/comments.json" ;;
  *"/api/issues/"*) src="$stub_dir/issue.json" ;;
  *) exit 1 ;;
esac
[[ -n "\$out" ]] && cat "\$src" > "\$out"
echo 200
STUB
  chmod +x "$stub_dir/curl"
}

run_hook() { PATH="$stub_dir:$PATH" "$HOOK" MET-7; }

# 1. Resolved issue with a State field -> resolved true, state named.
write_stub '{"summary":"S","description":"D","resolved":1764000000000,"customFields":[{"name":"Priority","value":{"name":"Normal"}},{"name":"State","value":{"name":"Done"}}]}'
out=$(run_hook)
expected_resolved="true"
expected_state="Done"
check "resolved issue -> resolved true" "$expected_resolved" "$(printf '%s' "$out" | jq -r '.resolved')"
check "resolved issue -> state named" "$expected_state" "$(printf '%s' "$out" | jq -r '.state')"

# 2. Unresolved issue -> resolved false.
write_stub '{"summary":"S","description":"D","resolved":null,"customFields":[{"name":"State","value":{"name":"In Progress"}}]}'
out=$(run_hook)
expected_resolved="false"
expected_state="In Progress"
check "unresolved issue -> resolved false" "$expected_resolved" "$(printf '%s' "$out" | jq -r '.resolved')"
check "unresolved issue -> state named" "$expected_state" "$(printf '%s' "$out" | jq -r '.state')"

# 3. No State field (or an empty value) -> state is the empty string.
write_stub '{"summary":"S","description":"D","customFields":[{"name":"State","value":null}]}'
out=$(run_hook)
expected_state=""
check "empty State value -> state empty" "$expected_state" "$(printf '%s' "$out" | jq -r '.state')"
write_stub '{"summary":"S","description":"D"}'
out=$(run_hook)
check "no customFields -> state empty" "$expected_state" "$(printf '%s' "$out" | jq -r '.state')"

# 4. Existing fields survive the addition.
expected_summary="S"
expected_comment_id="1-1"
check "summary survives" "$expected_summary" "$(printf '%s' "$out" | jq -r '.summary')"
check "comment id survives" "$expected_comment_id" "$(printf '%s' "$out" | jq -r '.comments[0].id')"

exit $fail
