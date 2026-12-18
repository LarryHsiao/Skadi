#!/bin/bash
# Offline tests for tidy-ticket.sh. Run from anywhere: bash tidy-ticket.test.sh
# The hook is copied beside a stub secret.sh, and a stub curl goes first on
# PATH, so its jq reading runs for real with no vault and no network.
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
pass=0
fail=0

check() { # desc expected actual
  if [[ "$2" == "$3" ]]; then echo "  ok  · $1"; pass=$((pass + 1))
  else echo "  FAIL · $1 — expected [$2] got [$3]"; fail=$((fail + 1)); fi
}

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
mkdir "$WORK/bin"
cp "$HERE/tidy-ticket.sh" "$WORK/tidy-ticket.sh"

# Credentials exist only for the trackers named in SERVED.
cat > "$WORK/secret.sh" <<'STUB'
#!/bin/bash
case " $SERVED " in *" $1 "*) ;; *) exit 1 ;; esac
if [[ "${2:-}" == uri ]]; then echo "https://$1.example.test/"; else echo dummy; fi
STUB

# Serves the body file of the tracker asked; with none, fails as --fail does.
cat > "$WORK/bin/curl" <<'STUB'
#!/bin/bash
for url in "$@"; do :; done
case "$url" in
  https://jira.example.test/rest/api/3/issue/PSG-1\?*) cat "$BODIES/jira" 2>/dev/null || exit 22 ;;
  https://youtrack.example.test/api/issues/PSG-1\?*) cat "$BODIES/youtrack" 2>/dev/null || exit 22 ;;
  *) exit 6 ;;
esac
STUB
chmod +x "$WORK/secret.sh" "$WORK/bin/curl"

JIRA_DONE='{"fields":{"status":{"statusCategory":{"key":"done"}}}}'
JIRA_OPEN='{"fields":{"status":{"statusCategory":{"key":"indeterminate"}}}}'

# The hook's word for PSG-1 when the trackers answer with these bodies; an
# empty body means that tracker does not know the key.
word() { # served jira-body youtrack-body
  rm -rf "$WORK/bodies"; mkdir "$WORK/bodies"
  [[ -n "$2" ]] && printf '%s' "$2" > "$WORK/bodies/jira"
  [[ -n "$3" ]] && printf '%s' "$3" > "$WORK/bodies/youtrack"
  SERVED="$1" BODIES="$WORK/bodies" PATH="$WORK/bin:$PATH" bash "$WORK/tidy-ticket.sh" PSG-1
}

check "a Jira ticket in the done category is done" "done" "$(word "jira youtrack" "$JIRA_DONE" "")"
check "a Jira ticket in any other category is open" "open" "$(word "jira youtrack" "$JIRA_OPEN" "")"
check "Jira answers first when both know the key" "open" "$(word "jira youtrack" "$JIRA_OPEN" '{"resolved":1700000000000}')"
check "a key Jira does not know is asked of YouTrack" "done" "$(word "jira youtrack" "" '{"resolved":1700000000000}')"
check "YouTrack alone answers when Jira has no credentials" "done" "$(word "youtrack" "" '{"resolved":1700000000000}')"
check "an unresolved YouTrack ticket is open" "open" "$(word "youtrack" "" '{"resolved":null}')"
check "a key no tracker knows is unknown" "unknown" "$(word "jira youtrack" "" "")"
check "no credentials at all is unknown" "unknown" "$(word "" "$JIRA_DONE" "")"
check "an answer that is not JSON is unknown" "unknown" "$(word "jira" "<html>login</html>" "")"
check "no key is unknown" "unknown" "$(SERVED="" bash "$WORK/tidy-ticket.sh")"

echo
echo "tidy-ticket: $pass passed, $fail failed"
[[ $fail -eq 0 ]]
