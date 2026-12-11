#!/bin/bash
# Usage: echo "MR description markdown" | forge-gitlab-mr.sh <branch> <base> <title> [--draft|--ready] [--assignee <user>]
#   <branch>      local branch carrying the commits to ship
#   <base>        branch to target the MR at
#   <title>       one-line MR title
#   --draft       open as draft (default; glab uses Draft: prefix)
#   --ready       open as ready-for-review
#   --assignee U  assign the MR to user U (e.g. @me); omitted = unassigned
# Pushes the branch to origin, then opens an MR via `glab`.
# On success prints one line: opened: forge=gitlab url=<mr-url> number=<n>
# Two other lines exit 0 and change nothing: `skipped: forge=gitlab reason=no-commits`
# (branch not ahead of base — nothing pushed) and `exists: forge=gitlab url=<mr-url>`
# (an open MR for the branch already stands).
# On `opened` only, also appends {url,forge,opened_at} to
# ${PULSE_DIR:-~/.skadi/pulse}/pr-registry.jsonl — best effort: a write failure
# never changes the output or the exit code.
# On failure prints {"error":"...","response":"..."} and exits non-zero.
#
# Auth note: requires `glab auth login` to have been completed for the host.
# This hook does not handle credential resolution beyond what `glab` does on its own.

set -euo pipefail
export LC_ALL=C.UTF-8

BRANCH="${1:-}"
BASE="${2:-}"
TITLE="${3:-}"

if [[ -z "$BRANCH" || -z "$BASE" || -z "$TITLE" ]]; then
  echo '{"error":"usage: forge-gitlab-mr.sh <branch> <base> <title> [--draft|--ready] [--assignee <user>] (body on stdin)"}'
  exit 1
fi
shift 3

DRAFT_FLAG="--draft"
ASSIGNEE=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --draft|--ready)
      DRAFT_FLAG="$1"
      shift
      ;;
    --assignee)
      ASSIGNEE="${2:-}"
      if [[ -z "$ASSIGNEE" ]]; then
        echo '{"error":"--assignee requires a value"}'
        exit 1
      fi
      shift 2
      ;;
    *)
      jq -cn --arg a "$1" '{error: ("unknown arg: " + $a + " (expected --draft|--ready|--assignee <user>)")}'
      exit 1
      ;;
  esac
done

if ! command -v glab >/dev/null 2>&1; then
  echo '{"error":"glab CLI not found on PATH"}'
  exit 1
fi

if ! glab auth status >/dev/null 2>&1; then
  echo '{"error":"glab is not authenticated; run `glab auth login` first"}'
  exit 1
fi

if ! git rev-parse --verify "$BRANCH" >/dev/null 2>&1; then
  jq -cn --arg b "$BRANCH" '{error: ("local branch not found: " + $b)}'
  exit 1
fi

if ! git rev-parse --verify "$BASE" >/dev/null 2>&1; then
  jq -cn --arg b "$BASE" '{error: ("base branch not found locally: " + $b + "; fetch it first")}'
  exit 1
fi

# Body via stdin → tempfile, normalised to UTF-8.
body_file=$(mktemp)
trap 'rm -f "$body_file" "${push_log:-}" "${create_log:-}"' EXIT
cat > "$body_file"

"$(dirname "$0")/body-to-utf8.sh" "$body_file" MR || exit 1
python -I "$(dirname "$0")/register-check.py" "$body_file" MR || exit 1

# Nothing to ship yet: an MR needs at least one commit past the base.
ahead=$(git rev-list --count "$BASE..$BRANCH")
if [[ "$ahead" -eq 0 ]]; then
  echo "skipped: forge=gitlab reason=no-commits"
  exit 0
fi

# Re-run safety: an open MR for this branch is reported, never duplicated.
existing=$(glab mr list --source-branch "$BRANCH" -F json 2>/dev/null | jq -r '.[0].web_url // empty' || true)
if [[ -n "$existing" ]]; then
  printf 'exists: forge=gitlab url=%s\n' "$existing"
  exit 0
fi

# Push the branch.
push_log=$(mktemp)
if ! git push -u origin "$BRANCH" >"$push_log" 2>&1; then
  jq -cn --arg b "$BRANCH" --rawfile r "$push_log" \
    '{error: ("git push failed for " + $b), response: $r}'
  exit 1
fi

# Open the MR.
# glab's draft toggle is --draft (boolean); ready means we omit it.
# Unlike `gh` (which takes --body-file), `glab mr create` has no file/stdin
# form for the description — `-` opens an interactive editor — so the body is
# passed inline. Bounded by ARG_MAX (~1MB); MR bodies never approach that.
glab_args=(
  mr create
  --source-branch "$BRANCH"
  --target-branch "$BASE"
  --title "$TITLE"
  --description "$(cat "$body_file")"
  --yes
)
if [[ "$DRAFT_FLAG" == "--draft" ]]; then
  glab_args+=(--draft)
fi
if [[ -n "$ASSIGNEE" ]]; then
  glab_args+=(--assignee "$ASSIGNEE")
fi

create_log=$(mktemp)
if ! glab "${glab_args[@]}" >"$create_log" 2>&1; then
  jq -cn --arg b "$BRANCH" --rawfile r "$create_log" \
    '{error: ("glab mr create failed for " + $b), response: $r}'
  exit 1
fi

# `glab mr create` prints the MR URL on success.
url=$(grep -Eo 'https?://[^[:space:]]+' "$create_log" | tail -n1)
if [[ -z "$url" ]]; then
  jq -cn --rawfile r "$create_log" '{error:"could not parse MR url from glab output", response: $r}'
  exit 1
fi
number="${url##*/}"

# Register the MR for the /este review panel, which reads this registry.
# Best effort: a registry that cannot be written never fails the MR just opened.
registry_dir="${PULSE_DIR:-$HOME/.skadi/pulse}"
{ mkdir -p "$registry_dir" &&
  jq -cn --arg u "$url" --arg t "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
    '{url: $u, forge: "gitlab", opened_at: $t}' >> "$registry_dir/pr-registry.jsonl"; } 2>/dev/null || true

printf 'opened: forge=gitlab url=%s number=%s\n' "$url" "$number"
