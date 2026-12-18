#!/bin/bash
# Usage: tidy-ticket.sh <TICKET-KEY>
# Prints one word: done | open | unknown.
#   done     the tracker says the ticket is resolved (Jira status category
#            "done"; YouTrack State marked resolved)
#   open     the tracker answered and the ticket is not resolved
#   unknown  no tracker answered — credentials missing, 404, network
# Tries Jira first, then YouTrack; the key's prefix does not pick the tracker,
# the first one that knows the key does. Always exits 0 — the word is the answer.

set -uo pipefail
export LC_ALL=C.UTF-8

KEY="${1:-}"
[[ -n "$KEY" ]] || { echo unknown; exit 0; }

SECRET="$(dirname "$0")/secret.sh"

jira_word() {
  local url email token body
  url=$("$SECRET" jira uri 2>/dev/null || true)
  email=$("$SECRET" jira username 2>/dev/null || true)
  token=$("$SECRET" jira password JIRA_API_TOKEN 2>/dev/null || true)
  [[ -n "$url" && -n "$email" && -n "$token" ]] || return 1
  body=$(curl -sS --fail -u "$email:$token" -H "Accept: application/json" \
    "${url%/}/rest/api/3/issue/$KEY?fields=status" 2>/dev/null) || return 1
  printf '%s' "$body" | jq -r 'if .fields.status.statusCategory.key == "done" then "done" else "open" end' 2>/dev/null
}

youtrack_word() {
  local url token body
  url=$("$SECRET" youtrack uri 2>/dev/null || true)
  token=$("$SECRET" youtrack 2>/dev/null || true)
  [[ -n "$url" && -n "$token" ]] || return 1
  body=$(curl -sS --fail -H "Authorization: Bearer $token" -H "Accept: application/json" \
    "${url%/}/api/issues/$KEY?fields=resolved" 2>/dev/null) || return 1
  printf '%s' "$body" | jq -r 'if (.resolved // null) != null then "done" else "open" end' 2>/dev/null
}

word=$(jira_word) || word=$(youtrack_word) || word=unknown
echo "${word:-unknown}"
