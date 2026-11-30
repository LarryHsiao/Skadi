#!/usr/bin/env bash
# Test for the JQL glorfindel-jira-list.sh builds. Run by hand: hooks/glorfindel-jira-list.test.sh
# Offline: the hook is copied beside a stub secret.sh, and a stub `curl` on PATH
# logs the jql it was sent and answers with one canned last page.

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
HOOKDIR="$WORK/hooks"
STUBS="$WORK/stubs"
mkdir -p "$HOOKDIR" "$STUBS"
cp "$HERE/glorfindel-jira-list.sh" "$HOOKDIR/"
export JQL_LOG="$WORK/jql.log"

cat > "$HOOKDIR/secret.sh" <<'EOF'
#!/usr/bin/env bash
echo "stub-$2"
EOF

cat > "$STUBS/curl" <<'EOF'
#!/usr/bin/env bash
out=""
while [ $# -gt 0 ]; do
  case "$1" in
    -o) out="$2"; shift ;;
    --data-urlencode) case "$2" in jql=*) printf '%s\n' "${2#jql=}" > "$JQL_LOG" ;; esac; shift ;;
  esac
  shift
done
printf '%s' '{"issues":[{"key":"PSG-1","fields":{"summary":"one"}}],"isLast":true}' > "$out"
printf '200'
EOF
chmod +x "$HOOKDIR/glorfindel-jira-list.sh" "$HOOKDIR/secret.sh" "$STUBS/curl"

run() { PATH="$STUBS:$PATH" "$HOOKDIR/glorfindel-jira-list.sh" "$@"; }

# 1. Saved-filter ID -> scoped to the named project.
expected='project = PSG AND filter = 10363'
run PSG 10363 > /dev/null
check "saved filter ID is ANDed with the project" "$expected" "$(cat "$JQL_LOG")"

# 2. Raw JQL fragment -> project clause plus the parenthesised fragment.
expected='project = PSG AND (assignee = currentUser())'
run PSG 'assignee = currentUser()' > /dev/null
check "raw fragment is ANDed with the project" "$expected" "$(cat "$JQL_LOG")"

# 3. The canned page maps to the flat {id, summary} array.
expected='[{"id":"PSG-1","summary":"one"}]'
check "page maps to flat array" "$expected" "$(run PSG 10363 | jq -c .)"

# 4. Empty filter -> error, no request.
rm -f "$JQL_LOG"
expected='filter required'
actual=$(run PSG '' | jq -r '.error' | cut -c1-15)
check "empty filter is refused" "$expected" "$actual"
check "empty filter sends no request" "absent" "$([ -e "$JQL_LOG" ] && echo present || echo absent)"

exit $fail
