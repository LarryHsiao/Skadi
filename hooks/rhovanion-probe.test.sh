#!/usr/bin/env bash
# Tests for rhovanion-jira-probe.sh and rhovanion-youtrack-probe.sh.
# Run by hand: hooks/rhovanion-probe.test.sh
# Offline: each hook is copied beside a stub secret.sh; stub `curl` and `date`
# on PATH log the query sent and answer with a canned status and body.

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
cp "$HERE/rhovanion-jira-probe.sh" "$HERE/rhovanion-youtrack-probe.sh" "$HOOKDIR/"
export QUERY_LOG="$WORK/query.log"
export CURL_STATUS_FILE="$WORK/status"
export CURL_BODY_FILE="$WORK/body"
export SAVED_BODY_FILE="$WORK/saved"
export FAKE_NOW_SEC=1700000000

cat > "$HOOKDIR/secret.sh" <<'EOF'
#!/usr/bin/env bash
echo "stub-$1-$2"
EOF

cat > "$STUBS/curl" <<'EOF'
#!/usr/bin/env bash
out="" saved=0
while [ $# -gt 0 ]; do
  case "$1" in
    -o) out="$2"; shift ;;
    --data-urlencode)
      case "$2" in
        jql=*) printf '%s\n' "${2#jql=}" > "$QUERY_LOG" ;;
        query=*) printf '%s\n' "${2#query=}" > "$QUERY_LOG" ;;
      esac
      shift ;;
    *savedQueries*) saved=1 ;;
  esac
  shift
done
if [ "$saved" = 1 ]; then
  cat "$SAVED_BODY_FILE" > "$out"
  printf '200'
else
  cat "$CURL_BODY_FILE" > "$out"
  cat "$CURL_STATUS_FILE"
fi
EOF

cat > "$STUBS/date" <<'EOF'
#!/usr/bin/env bash
echo "$FAKE_NOW_SEC"
EOF
chmod +x "$HOOKDIR"/*.sh "$STUBS/curl" "$STUBS/date"

answer() { printf '%s' "$1" > "$CURL_STATUS_FILE"; printf '%s' "$2" > "$CURL_BODY_FILE"; }
jira() { PATH="$STUBS:$PATH" "$HOOKDIR/rhovanion-jira-probe.sh" "$@"; }
yt() { PATH="$STUBS:$PATH" "$HOOKDIR/rhovanion-youtrack-probe.sh" "$@"; }

# --- Jira --------------------------------------------------------------------

# 1. 2xx -> the issue count as a plain integer.
answer 200 '{"issues":[{"key":"PSG-1"},{"key":"PSG-2"}]}'
expected='2'
check "jira: 2xx prints the count" "$expected" "$(jira PSG 'statusCategory != Done' 0)"

# 2. Cursor 0 -> no updated bound.
expected='project = PSG AND (statusCategory != Done) ORDER BY updated DESC'
check "jira: cursor 0 omits the updated bound" "$expected" "$(cat "$QUERY_LOG")"

# 3. Cursor 5 min + 1 ms ago -> ceil(5.0000167) + 1 = 7 minutes, relative.
cursor=$(( FAKE_NOW_SEC * 1000 - 300001 ))
jira PSG 'statusCategory != Done' "$cursor" > /dev/null
expected='project = PSG AND (statusCategory != Done) AND updated >= "-7m" ORDER BY updated DESC'
check "jira: relative-minutes bound" "$expected" "$(cat "$QUERY_LOG")"

# 4. Saved-filter ID -> project-scoped filter clause.
jira PSG 10363 "$cursor" > /dev/null
expected='project = PSG AND filter = 10363 AND updated >= "-7m" ORDER BY updated DESC'
check "jira: saved filter is scoped to the project" "$expected" "$(cat "$QUERY_LOG")"

# 5. Non-2xx -> error JSON and a non-zero exit.
answer 401 '{"errorMessages":["nope"]}'
out=$(jira PSG 10363 0); status=$?
expected='jira probe failed (http=401)'
check "jira: non-2xx prints error JSON" "$expected" "$(printf '%s' "$out" | jq -r '.error')"
check "jira: non-2xx exits non-zero" "1" "$status"

# 6. 2xx without .issues -> error, not a silent 0.
answer 200 '{"total":3}'
out=$(jira PSG 10363 0); status=$?
expected='jira probe: response carried no .issues key'
check "jira: missing .issues is an error" "$expected" "$(printf '%s' "$out" | jq -r '.error')"
check "jira: missing .issues exits non-zero" "1" "$status"

# 7. Empty filter and missing project key -> refused, no request.
rm -f "$QUERY_LOG"
out=$(jira PSG ''); status=$?
expected='filter required'
check "jira: empty filter is refused" "$expected" "$(printf '%s' "$out" | jq -r '.error' | cut -c1-15)"
check "jira: empty filter exits non-zero" "1" "$status"
out=$(jira '' 10363); status=$?
expected='project key required'
check "jira: missing project key is refused" "$expected" "$(printf '%s' "$out" | jq -r '.error')"
check "jira: missing project key exits non-zero" "1" "$status"
check "jira: refusals send no request" "absent" "$([ -e "$QUERY_LOG" ] && echo present || echo absent)"

# --- YouTrack ----------------------------------------------------------------

# 8. 2xx -> count of issues updated after the cursor (epoch ms, client-side).
answer 200 '[{"idReadable":"URD-1","updated":2000},{"idReadable":"URD-2","updated":1000}]'
expected='1'
check "youtrack: counts only issues past the cursor" "$expected" "$(yt URD '#Unresolved' 1500)"
expected='project: URD #Unresolved sort by: updated desc'
check "youtrack: raw fragment query" "$expected" "$(cat "$QUERY_LOG")"

# 9. Saved-query ID -> its query text is spliced in.
printf '%s' '{"name":"open","query":"#Unresolved"}' > "$SAVED_BODY_FILE"
yt URD 11-0 0 > /dev/null
expected='project: URD #Unresolved sort by: updated desc'
check "youtrack: saved query resolves to its text" "$expected" "$(cat "$QUERY_LOG")"

# 10. Non-2xx -> error JSON and a non-zero exit.
answer 503 'down'
out=$(yt URD '#Unresolved' 0); status=$?
expected='youtrack probe failed (http=503)'
check "youtrack: non-2xx prints error JSON" "$expected" "$(printf '%s' "$out" | jq -r '.error')"
check "youtrack: non-2xx exits non-zero" "1" "$status"

# 11. Empty filter and missing project key -> refused.
expected='filter required'
check "youtrack: empty filter is refused" "$expected" "$(yt URD '' | jq -r '.error' | cut -c1-15)"
expected='project key required'
check "youtrack: missing project key is refused" "$expected" "$(yt '' '#Unresolved' | jq -r '.error')"

exit $fail
