#!/bin/bash
# tidy-scan.sh — judge which branches and worktrees of a repo are safe to clear.
#
# Usage: tidy-scan.sh scan   [--repo <path>] [--target <branch>] [--no-fetch]
#        tidy-scan.sh delete [--repo <path>] [--target <branch>] [--no-fetch] [name...]
#
# Prints one tab-separated row per candidate: <kind> <name> <verdict> <detail>
#   kind     branch (a local branch) | remote (an origin branch with no local twin)
#            | worktree (a linked worktree, named by its path)
#   verdict  safe | unmerged | diverged | ticket not done | ticket unknown |
#            current | target | protected | in worktree | locked | dirty | prunable |
#            detached | main
#
# A worktree is `safe` only when its branch is safe, its tree is clean and it
# is not locked. A branch held by a worktree that is not itself safe reads
# `in worktree`; one held by a safe worktree stays `safe` and goes with it.
#
# A branch is `safe` only when its tip is merged into the target — by ancestry,
# or by a merged PR/MR whose head is exactly that tip (squash-merges leave no
# ancestry) — and the origin copy, if any, is merged the same way.
#
# A branch whose name carries a ticket key (PSG-123) is `safe` only when the
# tracker reports that ticket done; an unreadable ticket holds the branch.
#
# Seams for tests: TIDY_PR_CMD <branch> prints the head sha of a merged PR/MR
# for that branch into the target (args: branch, target), or nothing. TIDY_TICKET_CMD <KEY> prints done|open|unknown
# (default: tidy-ticket.sh beside this script).
#
# `delete` re-scans, then acts only on rows the scan calls safe: worktrees go
# with `git worktree remove` (no --force), branches with `git branch -d` (never
# -D; a refusal is reported and the branch stays), then the origin copy. Git
# measures -d against the branch's upstream, else HEAD: a squash-merged branch
# goes when it tracks its origin copy, and is refused when it has no upstream
# or the origin branch is gone. An origin branch that moved since the last
# fetch is kept. With names, only the matching rows are touched; a branch and
# its worktree match together. Removing a worktree takes its git-ignored files.
# A `prunable` worktree (directory gone) is reported only; `git worktree prune`
# is the user's call, since it drops every such registration at once.
# Prints `deleted|kept <kind> <name> [reason]`.
#
# `scan` reads only (bar `git fetch --prune` unless --no-fetch). Cross-OS: bash + git,
# so macOS and Git Bash on Windows; the Windows path is untested on the
# author's host.

set -uo pipefail
export LC_ALL=C.UTF-8

die() { echo "tidy-scan: $1" >&2; exit 1; }

# Head sha of a PR/MR for <branch> merged into <base> on the origin forge, or
# nothing. A PR merged into some other base proves nothing about the target.
forge_pr_head() { # branch base
  local branch="$1" base="$2" url
  url=$(git remote get-url origin 2>/dev/null || true)
  case "$url" in
    *github.com*)
      command -v gh >/dev/null 2>&1 || return 0
      gh pr list --head "$branch" --base "$base" --state merged --json headRefOid --jq '.[0].headRefOid // empty' 2>/dev/null ;;
    *gitlab*)
      command -v glab >/dev/null 2>&1 || return 0
      glab mr list --source-branch "$branch" --target-branch "$base" --merged -F json 2>/dev/null | jq -r '.[0].sha // empty' 2>/dev/null ;;
  esac
  return 0
}

pr_head() { # branch
  if [[ -n "${TIDY_PR_CMD:-}" ]]; then "$TIDY_PR_CMD" "$1" "$TARGET"; else forge_pr_head "$1" "$TARGET"; fi
}

# 0 when <tip> of <branch> is merged into the target ref.
is_merged() { # branch tip
  git merge-base --is-ancestor "$2" "$TARGET_REF" 2>/dev/null && return 0
  [[ "$(pr_head "$1")" == "$2" ]]
}

# Long-lived names are never candidates, however merged their tip looks.
is_protected() { # branch
  case "$1" in main|master|develop|development|trunk|staging|production|release/*|release-*) return 0 ;; esac
  return 1
}

# Verdict for a merged branch: `safe`, or the ticket hold its key earns.
ticket_gate() { # branch
  local key reply cmd="${TIDY_TICKET_CMD:-$(dirname "$0")/tidy-ticket.sh}"
  key=$(printf '%s' "$1" | grep -oE '[A-Z][A-Z0-9]+-[0-9]+' | head -1)
  [[ -z "$key" ]] && { echo safe; return; }
  reply=$("$cmd" "$key" 2>/dev/null)
  case "$reply" in
    done) echo safe ;;
    open) echo "ticket not done" ;;
    *) echo "ticket unknown" ;;
  esac
}

# The origin tip of <branch>, or nothing.
remote_tip() { git rev-parse --verify --quiet "refs/remotes/origin/$1"; }

branch_verdict() { # branch
  local b="$1" tip rtip
  [[ "$b" == "$CURRENT" ]] && { echo current; return; }
  [[ "$b" == "$TARGET" ]] && { echo target; return; }
  is_protected "$b" && { echo protected; return; }
  tip=$(git rev-parse "refs/heads/$b")
  is_merged "$b" "$tip" || { echo unmerged; return; }
  rtip=$(remote_tip "$b")
  if [[ -n "$rtip" && "$rtip" != "$tip" ]] && ! is_merged "$b" "$rtip"; then
    echo diverged; return
  fi
  ticket_gate "$b"
}

# One row per worktree: <path> <branch|""> <main|locked|prunable|detached|"">,
# split on the unit separator (\037) — a tab is whitespace to `read`, and
# would swallow the empty branch of a detached worktree.
worktree_table() {
  git worktree list --porcelain | awk -v RS= -F'\n' '{
    path = ""; br = ""; flag = ""
    for (i = 1; i <= NF; i++) {
      if ($i ~ /^worktree /) path = substr($i, 10)
      else if ($i ~ /^branch refs\/heads\//) br = substr($i, 19)
      else if ($i == "detached" && flag == "") flag = "detached"
      else if ($i ~ /^prunable/ && flag != "locked") flag = "prunable"
      else if ($i ~ /^locked/) flag = "locked"
    }
    if (NR == 1) flag = "main"
    printf "%s\037%s\037%s\n", path, br, flag
  }'
}

# Verdict for a worktree: its flag, else a stray file, else its branch's word.
worktree_verdict() { # path branch flag
  [[ -n "$3" ]] && { echo "$3"; return; }
  [[ -n "$(git -C "$1" status --porcelain 2>/dev/null)" ]] && { echo dirty; return; }
  branch_verdict "$2"
}

# The worktree-table row holding <branch>, or nothing.
worktree_row_of() { printf '%s\n' "$WT_TABLE" | awk -F'\037' -v b="$1" '$2 == b { print; exit }'; }

# A merged branch held by a worktree that cannot go with it is `in worktree`.
branch_row() { # branch
  local b="$1" v row path flag wv
  v=$(branch_verdict "$b")
  row=$(worktree_row_of "$b")
  if [[ "$v" == safe && -n "$row" ]]; then
    IFS=$'\037' read -r path _ flag <<<"$row"
    wv=$(worktree_verdict "$path" "$b" "$flag")
    if [[ "$wv" == safe ]]; then
      printf 'branch\t%s\tsafe\tworktree %s\n' "$b" "$path"
    else
      printf 'branch\t%s\tin worktree\t%s (%s)\n' "$b" "$path" "$wv"
    fi
    return
  fi
  printf 'branch\t%s\t%s\t\n' "$b" "$v"
}

scan_branches() {
  local b
  while IFS= read -r b; do branch_row "$b"; done < <(git for-each-ref --format='%(refname:short)' refs/heads)
}

scan_worktrees() {
  local path branch flag top
  top=$(git rev-parse --show-toplevel)
  while IFS=$'\037' read -r path branch flag; do
    [[ "$flag" == main || "$path" == "$top" ]] && continue
    printf 'worktree\t%s\t%s\t%s\n' "$path" "$(worktree_verdict "$path" "$branch" "$flag")" "$branch"
  done <<<"$WT_TABLE"
}

scan_remotes() {
  local ref b tip verdict
  while IFS= read -r ref; do
    b="${ref#refs/remotes/origin/}"
    [[ "$b" == "HEAD" || "$b" == "$TARGET" ]] && continue
    git show-ref --verify --quiet "refs/heads/$b" && continue
    tip=$(git rev-parse "$ref")
    if is_protected "$b"; then verdict=protected
    elif is_merged "$b" "$tip"; then verdict=$(ticket_gate "$b")
    else verdict=unmerged; fi
    printf 'remote\t%s\t%s\t\n' "$b" "$verdict"
  done < <(git for-each-ref --format='%(refname)' refs/remotes/origin/)
}

resolve_target() {
  if [[ -n "$TARGET" ]]; then return; fi
  TARGET=$(git symbolic-ref --short refs/remotes/origin/HEAD 2>/dev/null | sed 's|^origin/||')
  if [[ -z "$TARGET" ]]; then
    if git show-ref --verify --quiet refs/heads/master; then TARGET=master; else TARGET=main; fi
  fi
}

need_value() { [[ $# -ge 2 ]] || die "$1 needs a value"; }

# Parse the flags both verbs share; whatever is left is a name to act on.
parse_args() {
  REPO=""; FETCH=1; TARGET=""; NAMES=""
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --repo) need_value "$@"; REPO="$2"; shift 2 ;;
      --target) need_value "$@"; TARGET="$2"; shift 2 ;;
      --no-fetch) FETCH=0; shift ;;
      --*) die "unknown flag '$1'" ;;
      *) NAMES="$NAMES$1"$'\n'; shift ;;
    esac
  done
}

prepare() {
  [[ -n "$REPO" ]] && { cd "$REPO" || die "cannot enter $REPO"; }
  git rev-parse --show-toplevel >/dev/null 2>&1 || die "not a git repo"
  if [[ $FETCH -eq 1 ]] && ! git fetch --quiet --prune origin 2>/dev/null; then
    echo "tidy-scan: fetch failed; verdicts rest on the last fetch" >&2
  fi
  resolve_target
  CURRENT=$(git rev-parse --abbrev-ref HEAD)
  if git show-ref --verify --quiet "refs/remotes/origin/$TARGET"; then TARGET_REF="origin/$TARGET"; else TARGET_REF="$TARGET"; fi
  WT_TABLE=$(worktree_table)
}

all_rows() { scan_worktrees; scan_branches; scan_remotes; }

cmd_scan() {
  parse_args "$@"
  prepare
  all_rows
}

# 0 when no names were given, or the row's name or detail is one of them.
selected() { # name detail
  [[ -z "$NAMES" ]] && return 0
  printf '%s' "$NAMES" | grep -qxF -e "$1" || { [[ -n "$2" ]] && printf '%s' "$NAMES" | grep -qxF -e "$2"; }
}

# The lease names the tip the scan judged: if origin has moved since the last
# fetch, the push is refused and the newer commits stay.
delete_remote() { # branch
  local err
  if err=$(git push --quiet --force-with-lease="refs/heads/$1:$(remote_tip "$1")" origin --delete "$1" 2>&1); then printf 'deleted\tremote\t%s\n' "$1"
  else printf 'kept\tremote\t%s\t%s\n' "$1" "$(printf '%s' "$err" | grep -v '^To ' | head -1)"; fi # git names the remote first, the reason after
}

# `-d` only: when git refuses, the branch and its origin copy both stay.
delete_branch() { # branch
  local err
  if err=$(git branch -d "$1" 2>&1); then
    printf 'deleted\tbranch\t%s\n' "$1"
    [[ -n "$(remote_tip "$1")" ]] && delete_remote "$1"
  else
    printf 'kept\tbranch\t%s\t%s\n' "$1" "$(printf '%s' "$err" | head -1)"
  fi
}

delete_worktree() { # path
  local err
  if err=$(git worktree remove "$1" 2>&1); then printf 'deleted\tworktree\t%s\n' "$1"
  else printf 'kept\tworktree\t%s\t%s\n' "$1" "$(printf '%s' "$err" | head -1)"; fi
}

cmd_delete() {
  local rows kind name verdict detail
  parse_args "$@"
  prepare
  rows=$(all_rows)
  while IFS=$'\t' read -r kind name verdict detail; do
    selected "$name" "$detail" || continue
    case "$kind:$verdict" in
      worktree:safe) delete_worktree "$name" ;;
      branch:safe) delete_branch "$name" ;;
      remote:safe) delete_remote "$name" ;;
    esac
  done <<<"$rows"
}

verb="${1:-}"
shift || true
case "$verb" in
  scan) cmd_scan "$@" ;;
  delete) cmd_delete "$@" ;;
  *) die "unknown verb '${verb:-(none)}' — expected 'scan' or 'delete'" ;;
esac
