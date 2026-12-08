#!/bin/bash
# legolas-fetch.sh <KEY> [--layer web,app] — one ticket's whole neighbourhood as JSON, for /legolas.
# Read-only against Jira; the one write is the local snapshot file. Thin wrapper:
# resolves credentials (vault -> ~/.skadi/jira/config.md -> env, the order
# halbarad-jira.sh uses) and the snapshot path (Skadi profile state), then hands
# over to legolas_fetch.py, which holds the logic, the output shape and the exit
# codes.
#
# Platforms: macOS and Windows (Git Bash); Python 3 standard library only.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
SECRET="$HERE/secret.sh"

if [[ -z "${LEGOLAS_SNAPSHOT_FILE:-}" ]]; then
  # A state lookup that fails leaves the path empty: the report runs, keeping no snapshot.
  LEGOLAS_SNAPSHOT_FILE="$(bash "$HERE/skadi-state.sh" profile-path "${SKADI_PROFILE:-default}" legolas_snapshots.json || true)"
  export LEGOLAS_SNAPSHOT_FILE
fi

if [[ -z "${LEGOLAS_JIRA_FIXTURE_DIR:-}" ]]; then
  config="$HOME/.skadi/jira/config.md"
  from_config() { [[ -f "$config" ]] && awk -F'`' -v k="$1" '$0 ~ k {v=$3; sub(/^: */,"",v); print v; exit}' "$config"; }
  url="$("$SECRET" jira uri - 2>/dev/null || true)"
  email="$("$SECRET" jira username - 2>/dev/null || true)"
  export LEGOLAS_JIRA_URL="${url:-$(from_config JIRA_BASE_URL || true)}"
  export LEGOLAS_JIRA_EMAIL="${email:-$(from_config JIRA_EMAIL || true)}"
  LEGOLAS_JIRA_TOKEN="$("$SECRET" jira password JIRA_API_TOKEN 2>/dev/null || true)"
  export LEGOLAS_JIRA_TOKEN
  if [[ -z "$LEGOLAS_JIRA_URL" || -z "$LEGOLAS_JIRA_EMAIL" || -z "$LEGOLAS_JIRA_TOKEN" ]]; then
    echo '{"error":"not configured — Jira url, email or token missing"}'
    exit 2
  fi
fi

exec python3 "$HERE/legolas_fetch.py" "$@"
