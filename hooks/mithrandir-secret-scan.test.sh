#!/bin/bash
# Tests for mithrandir-secret-scan.py — the refusal of a post body that holds a secret value.
# Fixtures are assembled at run time so this file carries no whole secret.
# Run: bash mithrandir-secret-scan.test.sh
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
SCAN="$HERE/mithrandir-secret-scan.py"
pass=0
fail=0

check() { # desc expected actual
  if [[ "$2" == "$3" ]]; then echo "  ok  · $1"; pass=$((pass + 1))
  else echo "  FAIL · $1 — expected [$2] got [$3]"; fail=$((fail + 1)); fi
}

# scan <body> — "<exit>|<stdout>"
scan() {
  local out status
  out=$(printf '%s' "$1" | python -I "$SCAN" 2>/dev/null)
  status=$?
  echo "$status|$out"
}

KEY_HEAD="-----BEGIN RSA ""PRIVATE KEY-----"
AWS_KEY="AKIA""IOSFODNN7EXAMPLE"
GH_TOKEN="ghp_""abcdefghijklmnopqrstuvwxyz0123456789"
GL_TOKEN="glpat-""abcdefghij0123456789"
PASSWORD_VALUE="hunter2hunter2"

# ── hit: each pattern is refused and named by type ──
expected='1|{"error": "comment body holds a secret value (private key block)'
actual=$(scan "see config:
$KEY_HEAD
MIIEowIBAAKCAQEA")
check "a private key block is refused" "$expected" "${actual:0:${#expected}}"

expected='1|{"error": "comment body holds a secret value (AWS access key)'
actual=$(scan "key $AWS_KEY is committed at config.js:12")
check "an AWS access key is refused" "$expected" "${actual:0:${#expected}}"

expected='1|{"error": "comment body holds a secret value (GitHub token)'
actual=$(scan "token $GH_TOKEN appears in ci.yml")
check "a ghp_ token is refused" "$expected" "${actual:0:${#expected}}"

expected='1|{"error": "comment body holds a secret value (GitLab token)'
actual=$(scan "token $GL_TOKEN appears in ci.yml")
check "a glpat- token is refused" "$expected" "${actual:0:${#expected}}"

expected='1|{"error": "comment body holds a secret value (password assignment)'
actual=$(scan "db.py:9 sets password=$PASSWORD_VALUE inline")
check "a password=value assignment is refused" "$expected" "${actual:0:${#expected}}"

# ── the refusal never prints the value ──
expected="0"
actual=$(for secret in "$AWS_KEY" "$GH_TOKEN" "$GL_TOKEN" "$PASSWORD_VALUE" "MIIEowIBAAKCAQEA"; do
  out=$(scan "x $secret y
$KEY_HEAD
MIIEowIBAAKCAQEA
password=$secret")
  case "$out" in *"$secret"*) printf '1' ;; esac
done | wc -c | tr -d ' ')
check "no refusal output contains the secret value" "$expected" "$actual"

# ── miss: a clean body passes ──
expected="0|"
actual=$(scan "config.js:12 holds an AWS key; rotate it and read the value from the environment.
The password field in db.py:9 is set from a variable, not a literal: password=\$DB_PASS and password=<redacted>.")
check "a body naming secrets without values passes" "$expected" "$actual"

# ── wiring: each post hook refuses a secret before any forge call ──
STUB_DIR="$(mktemp -d)"
trap 'rm -rf "$STUB_DIR"' EXIT
CALLS="$STUB_DIR/calls"
for cli in gh glab; do
  cat > "$STUB_DIR/$cli" <<'STUB'
#!/bin/bash
# Records every invocation; every call succeeds.
printf '%s\n' "$1 $2" >> "$CALLS"
exit 0
STUB
  chmod +x "$STUB_DIR/$cli"
done

# post <hook> <url> [extra args] — body on stdin; "<exit>|<calls past auth, comma-joined>|<stdout without secret>"
post() {
  local hook="$1" url="$2" out status sent
  shift 2
  : > "$CALLS"
  out=$(printf '%s' "$BODY" | CALLS="$CALLS" PATH="$STUB_DIR:$PATH" "$HERE/$hook" "$url" "$@" 2>/dev/null)
  status=$?
  sent=$(grep -v '^auth status$' "$CALLS" | paste -sd, -)
  echo "$status|$sent|${out%% *}"
}

GH_URL="https://github.com/acme/widget/pull/7"
GL_URL="https://gitlab.example.com/acme/widget/-/merge_requests/7"
BODY="config.js:12 holds $AWS_KEY"
expected_refused='1||{"error":'
check "github comment refuses a secret before any post" "$expected_refused" "$(post mithrandir-github-comment.sh "$GH_URL")"
check "gitlab comment refuses a secret before any post" "$expected_refused" "$(post mithrandir-gitlab-comment.sh "$GL_URL")"
check "gitlab reply refuses a secret before any post" "$expected_refused" "$(post mithrandir-gitlab-reply.sh "$GL_URL" abc123)"

BODY="config.js:12 holds an AWS key; read it from the environment."
check "github comment still posts a clean body" "0|pr comment|commented:" "$(post mithrandir-github-comment.sh "$GH_URL")"
check "gitlab comment still posts a clean body" "0|mr note|commented:" "$(post mithrandir-gitlab-comment.sh "$GL_URL")"
check "gitlab reply still posts a clean body" "0|api --input|replied:" "$(post mithrandir-gitlab-reply.sh "$GL_URL" abc123)"

echo
echo "passed: $pass  failed: $fail"
[ "$fail" -eq 0 ]
