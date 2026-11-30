#!/usr/bin/env bash
# Test for narvi-gitlab-comments.sh. Run by hand: hooks/narvi-gitlab-comments.test.sh
# Offline: a stub `glab` on PATH that either fails the discussions call or
# prints one canned page.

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

STUBS="$WORK/stubs"
mkdir -p "$STUBS"
cat > "$STUBS/glab" <<'EOF'
#!/usr/bin/env bash
case "$1 $2" in
  "auth status") exit 0 ;;
  "api --paginate")
    if [ -n "${FAKE_FAIL:-}" ]; then echo "404 Not Found"; exit 1; fi
    cat "$FAKE_PAGE"; exit 0 ;;
esac
exit 1
EOF
chmod +x "$STUBS/glab"

PAGE="$WORK/page.json"
cat > "$PAGE" <<'EOF'
[{"id":"d1","notes":[{"id":5,"system":false,"position":null,"body":"please rename","author":{"username":"alice"},"created_at":"t"}]}]
EOF

URL="https://gitlab.example.com/group/project/-/merge_requests/3"
run_hook() { PATH="$STUBS:$PATH" FAKE_PAGE="$PAGE" "$HERE/narvi-gitlab-comments.sh" "$URL"; }

# 1. Discussions call fails -> {"error":...} on stdout, non-zero exit.
out=$(FAKE_FAIL=1 run_hook 2>/dev/null); code=$?
expected="glab api discussions failed for $URL"
check "api failure -> exit 1" "1" "$code"
check "api failure -> error JSON on stdout" "$expected" "$(printf '%s' "$out" | jq -r '.error')"
check "api failure -> response carried" "404 Not Found" "$(printf '%s' "$out" | jq -r '.response | rtrimstr("\n")')"

# 2. Discussions call succeeds -> one overview entry.
out=$(run_hook); code=$?
expected='["overview","d1"]'
check "api success -> exit 0" "0" "$code"
check "api success -> overview entry" "$expected" "$(printf '%s' "$out" | jq -c '[.[0].kind, .[0].thread_id]')"

exit $fail
