#!/bin/bash
# Offline tests for tidy-scan.sh. Run from anywhere: bash tidy-scan.test.sh
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
HOOK="$HERE/tidy-scan.sh"
pass=0
fail=0

check() { # desc expected actual
  if [[ "$2" == "$3" ]]; then echo "  ok  · $1"; pass=$((pass + 1))
  else echo "  FAIL · $1 — expected [$2] got [$3]"; fail=$((fail + 1)); fi
}

WORK=$(cd "$(mktemp -d)" && pwd -P) # git reports real paths; macOS temp dirs sit behind a symlink
trap 'rm -rf "$WORK"' EXIT

# Offline seams: no merged PR anywhere, no tracker reachable, unless a test says otherwise.
export TIDY_PR_CMD="$WORK/pr-none.sh"
export TIDY_TICKET_CMD="$WORK/ticket-unknown.sh"
printf '#!/bin/bash\nexit 0\n' > "$WORK/pr-none.sh"
printf '#!/bin/bash\necho unknown\n' > "$WORK/ticket-unknown.sh"
chmod +x "$WORK/pr-none.sh" "$WORK/ticket-unknown.sh"

git_() { git -c commit.gpgsign=false -c user.email=t@t -c user.name=t "$@"; }

# Fresh origin + clone on master, one commit. Prints the clone path.
new_repo() { # name
  local o="$WORK/$1.git" c="$WORK/$1"
  git init -q --bare -b master "$o"
  git clone -q "$o" "$c" 2>/dev/null
  ( cd "$c" && git checkout -q -b master 2>/dev/null; echo base > f; git add f; git_ commit -q -m base; git push -q origin master; git remote set-head origin master >/dev/null )
  echo "$c"
}

# Print the verdict for <kind> <name> from a scan run in the current directory.
verdict() { # kind name
  "$HOOK" scan --no-fetch --target master 2>/dev/null | awk -F'\t' -v k="$1" -v n="$2" '$1==k && $2==n {print $3}'
}

# ── a branch merged by ancestry, present on both sides ──
R=$(new_repo basic)
(
  cd "$R" || exit
  git checkout -q -b feat/done; echo a > a; git add a; git_ commit -q -m a; git push -q origin feat/done
  git checkout -q master; git merge -q --no-ff -m merge feat/done; git push -q origin master
)
check "merged local+remote branch is safe" "safe" "$(cd "$R" && verdict branch feat/done)"

# ── origin/HEAD is a pointer, not a branch ──
check "origin/HEAD yields no row" "" "$(cd "$R" && verdict remote origin)"

# ── a branch not merged ──
(
  cd "$R" || exit
  git checkout -q -b feat/wip; echo w > w; git add w; git_ commit -q -m w; git checkout -q master
)
check "unmerged branch is unmerged" "unmerged" "$(cd "$R" && verdict branch feat/wip)"

# ── merged, but the remote tip moved on ──
(
  cd "$R" || exit
  git checkout -q -b feat/moved; echo m > m; git add m; git_ commit -q -m m; git push -q origin feat/moved
  git checkout -q master; git merge -q --no-ff -m merge2 feat/moved; git push -q origin master
  git checkout -q feat/moved; echo m2 >> m; git add m; git_ commit -q -m m2; git push -q origin feat/moved; git checkout -q master
  git reset -q --hard HEAD
  git branch -q -f feat/moved feat/moved~1
)
check "remote tip ahead of merged local is diverged" "diverged" "$(cd "$R" && verdict branch feat/moved)"

# ── the branch you stand on is never a candidate ──
check "current branch is current" "current" "$(cd "$R" && verdict branch master)"

# ── remote-only branch already merged ──
(
  cd "$R" || exit
  git checkout -q -b feat/remote-only; echo r > r; git add r; git_ commit -q -m r; git push -q origin feat/remote-only
  git checkout -q master; git merge -q --no-ff -m merge3 feat/remote-only; git push -q origin master
  git branch -q -D feat/remote-only
)
check "merged remote-only branch is safe" "safe" "$(cd "$R" && verdict remote feat/remote-only)"

# ── squash-merged: ancestry says no, a merged PR whose head is the tip says yes ──
(
  cd "$R" || exit
  git checkout -q -b feat/squashed; echo s > s; git add s; git_ commit -q -m s; git push -q origin feat/squashed
  git checkout -q master; echo s > s; git add s; git_ commit -q -m "squash s"; git push -q origin master
)
tip=$(cd "$R" && git rev-parse feat/squashed)
printf '#!/bin/bash\n[ "$1" = feat/squashed ] && echo %s\nexit 0\n' "$tip" > "$WORK/pr-squash.sh"
chmod +x "$WORK/pr-squash.sh"
check "squash-merged branch with a merged PR at its tip is safe" "safe" \
  "$(cd "$R" && TIDY_PR_CMD="$WORK/pr-squash.sh" verdict branch feat/squashed)"
check "squash-merged branch with no PR record stays unmerged" "unmerged" "$(cd "$R" && verdict branch feat/squashed)"

# ── ticket key in the branch name: the tracker has the last word ──
(
  cd "$R" || exit
  for k in 101 102 103; do
    git checkout -q -b "feat/PSG-$k-thing"; echo "$k" > "t$k"; git add "t$k"; git_ commit -q -m "t$k"; git push -q origin "feat/PSG-$k-thing"
    git checkout -q master; git merge -q --no-ff -m "merge $k" "feat/PSG-$k-thing"; git push -q origin master
  done
)
ticket_cmd() { # reply-per-key script: PSG-101 done, PSG-102 open, PSG-103 unknown
  printf '#!/bin/bash\ncase "$1" in PSG-101) echo done;; PSG-102) echo open;; *) echo unknown;; esac\n' > "$WORK/ticket-mixed.sh"
  chmod +x "$WORK/ticket-mixed.sh"; echo "$WORK/ticket-mixed.sh"
}
TC=$(ticket_cmd)
check "merged branch with a done ticket is safe" "safe" "$(cd "$R" && TIDY_TICKET_CMD="$TC" verdict branch feat/PSG-101-thing)"
check "merged branch with an open ticket is held" "ticket not done" "$(cd "$R" && TIDY_TICKET_CMD="$TC" verdict branch feat/PSG-102-thing)"
check "merged branch whose ticket cannot be read is held" "ticket unknown" "$(cd "$R" && TIDY_TICKET_CMD="$TC" verdict branch feat/PSG-103-thing)"
check "a branch with no ticket key never asks the tracker" "safe" "$(cd "$R" && TIDY_TICKET_CMD=/nonexistent verdict branch feat/done)"

# ── worktrees: each judged by its branch, its tree, and its lock ──
W=$(new_repo wt)
merged_branch() { # name — a branch merged into master and pushed
  ( cd "$W" || exit; git checkout -q -b "$1"; echo "$1" > "$1.txt"; git add .; git_ commit -q -m "$1"; git push -q origin "$1"
    git checkout -q master; git merge -q --no-ff -m "merge $1" "$1"; git push -q origin master )
}
for b in wt-clean wt-dirty wt-locked wt-gone; do merged_branch "$b"; done
(
  cd "$W" || exit
  git checkout -q -b wt-unmerged; echo u > u.txt; git add .; git_ commit -q -m u; git checkout -q master
  git worktree add -q "$WORK/wt-clean-dir" wt-clean
  git worktree add -q "$WORK/wt-dirty-dir" wt-dirty;     echo stray > "$WORK/wt-dirty-dir/stray.txt"
  git worktree add -q "$WORK/wt-locked-dir" wt-locked;   git worktree lock "$WORK/wt-locked-dir"
  git worktree add -q "$WORK/wt-gone-dir" wt-gone;       rm -rf "$WORK/wt-gone-dir"
  git worktree add -q "$WORK/wt-unmerged-dir" wt-unmerged
  git worktree add -q --detach "$WORK/wt-detached-dir" master
)
check "clean worktree on a merged branch is safe" "safe" "$(cd "$W" && verdict worktree "$WORK/wt-clean-dir")"
check "its branch is safe, to be removed with it" "safe" "$(cd "$W" && verdict branch wt-clean)"
check "worktree with stray files is dirty" "dirty" "$(cd "$W" && verdict worktree "$WORK/wt-dirty-dir")"
check "a dirty worktree keeps its branch in worktree" "in worktree" "$(cd "$W" && verdict branch wt-dirty)"
check "locked worktree is locked" "locked" "$(cd "$W" && verdict worktree "$WORK/wt-locked-dir")"
check "a locked worktree keeps its branch in worktree" "in worktree" "$(cd "$W" && verdict branch wt-locked)"
check "worktree whose directory is gone is prunable" "prunable" "$(cd "$W" && verdict worktree "$WORK/wt-gone-dir")"
check "worktree on an unmerged branch reports the branch's verdict" "unmerged" "$(cd "$W" && verdict worktree "$WORK/wt-unmerged-dir")"
check "detached worktree is detached" "detached" "$(cd "$W" && verdict worktree "$WORK/wt-detached-dir")"

# ── delete: acts only on what a fresh scan calls safe ──
D=$(new_repo del)
mb() { # name — a branch merged into master and pushed, left checked out nowhere
  ( cd "$D" || exit; git checkout -q -b "$1"; echo "$1" > "$1.txt"; git add .; git_ commit -q -m "$1"; git push -q origin "$1"
    git checkout -q master; git merge -q --no-ff -m "merge $1" "$1"; git push -q origin master )
}
for b in d-plain d-wt d-dirty d-locked d-remote d-keep; do mb "$b"; done
(
  cd "$D" || exit
  git branch -q -D d-remote
  git checkout -q -b d-unmerged; echo u > u.txt; git add .; git_ commit -q -m u; git checkout -q master
  git worktree add -q "$WORK/d-wt-dir" d-wt
  git worktree add -q "$WORK/d-dirty-dir" d-dirty; echo stray > "$WORK/d-dirty-dir/stray.txt"
  git worktree add -q "$WORK/d-locked-dir" d-locked; git worktree lock "$WORK/d-locked-dir"
)
local_has() { git -C "$D" show-ref --verify --quiet "refs/heads/$1" && echo yes || echo no; }
remote_has() { git -C "$D" ls-remote --exit-code --heads origin "$1" >/dev/null 2>&1 && echo yes || echo no; }

out=$(cd "$D" && "$HOOK" delete --no-fetch --target master d-plain d-wt d-remote 2>&1); st=$?
check "delete exits 0" "0" "$st"
check "a safe branch is gone locally" "no" "$(local_has d-plain)"
check "a safe branch is gone on origin" "no" "$(remote_has d-plain)"
check "a safe worktree directory is removed" "no" "$([ -d "$WORK/d-wt-dir" ] && echo yes || echo no)"
check "a safe worktree's branch is gone with it" "no" "$(local_has d-wt)"
check "a safe remote-only branch is gone from origin" "no" "$(remote_has d-remote)"
check "a safe branch not named stays" "yes" "$(local_has d-keep)"
check "an unmerged branch stays" "yes" "$(local_has d-unmerged)"
check "a dirty worktree stays" "yes" "$([ -d "$WORK/d-dirty-dir" ] && echo yes || echo no)"
check "a locked worktree stays" "yes" "$([ -d "$WORK/d-locked-dir" ] && echo yes || echo no)"
check "the report names what was deleted" "1" "$(printf '%s\n' "$out" | grep -c $'^deleted\tbranch\td-plain')"

out=$(cd "$D" && "$HOOK" delete --no-fetch --target master 2>&1)
check "with no names, every safe branch goes" "no" "$(local_has d-keep)"
check "an unmerged branch still stays" "yes" "$(local_has d-unmerged)"

# ── a squash-merged local is never force-deleted ──
(
  cd "$D" || exit
  git checkout -q -b d-squash; echo q > q.txt; git add .; git_ commit -q -m q; git push -q origin d-squash
  git checkout -q master; echo q > q.txt; git add .; git_ commit -q -m "squash q"; git push -q origin master
)
qtip=$(git -C "$D" rev-parse d-squash)
printf '#!/bin/bash\n[ "$1" = d-squash ] && echo %s\nexit 0\n' "$qtip" > "$WORK/pr-d.sh"; chmod +x "$WORK/pr-d.sh"
out=$(cd "$D" && TIDY_PR_CMD="$WORK/pr-d.sh" "$HOOK" delete --no-fetch --target master 2>&1)
check "git's refusal of -d is reported as kept" "1" "$(printf '%s\n' "$out" | grep -c $'^kept\tbranch\td-squash')"
check "a squash-merged local survives, never -D" "yes" "$(local_has d-squash)"
check "its origin copy survives with it" "yes" "$(remote_has d-squash)"

# git measures -d against the upstream: tracked in step, the branch goes; upstream gone, it stays
squash_tracked() { # branch — squash-merged into master, its tip known to the PR stub
  ( cd "$D" || exit; git checkout -q -b "$1"; echo "$1" > "$1.txt"; git add .; git_ commit -q -m "$1"; git push -q -u origin "$1"
    git checkout -q master; echo "$1" > "$1.txt"; git add .; git_ commit -q -m "squash $1"; git push -q origin master )
  printf '#!/bin/bash\n[ "$1" = %s ] && echo %s\nexit 0\n' "$1" "$(git -C "$D" rev-parse "$1")" > "$WORK/pr-d.sh"
}
squash_tracked d-tracked
out=$(cd "$D" && TIDY_PR_CMD="$WORK/pr-d.sh" "$HOOK" delete --no-fetch --target master d-tracked 2>&1)
check "a squash-merged branch tracking origin is deleted locally" "no" "$(local_has d-tracked)"
check "its origin copy goes with it" "no" "$(remote_has d-tracked)"
squash_tracked d-orphan
git -C "$D" push -q origin --delete d-orphan
out=$(cd "$D" && TIDY_PR_CMD="$WORK/pr-d.sh" "$HOOK" delete --no-fetch --target master d-orphan 2>&1)
check "a squash-merged branch whose origin copy is gone is kept" "1" "$(printf '%s\n' "$out" | grep -c $'^kept\tbranch\td-orphan')"
check "it survives locally" "yes" "$(local_has d-orphan)"

# ── origin moved after the last fetch: its new commit must survive delete ──
S=$(new_repo stale)
(
  cd "$S" || exit
  git checkout -q -b s-both; echo 1 > s1; git add .; git_ commit -q -m s1; git push -q -u origin s-both
  git checkout -q -b s-remote; git push -q origin s-remote
  git checkout -q master; git merge -q --ff-only s-both; git push -q origin master; git branch -q -d s-remote
  git clone -q "$WORK/stale.git" "$WORK/colleague" 2>/dev/null; cd "$WORK/colleague" || exit
  for b in s-both s-remote; do git checkout -q "$b"; echo "$b" > new; git add .; git_ commit -q -m "new on $b"; git push -q origin "$b"; done
)
expected_both=$(git -C "$WORK/colleague" rev-parse s-both)
expected_remote=$(git -C "$WORK/colleague" rev-parse s-remote)
out=$(cd "$S" && "$HOOK" delete --no-fetch --target master 2>&1)
check "a colleague's newer commit on origin survives, with a local twin" "$expected_both" "$(git -C "$WORK/stale.git" rev-parse --verify --quiet s-both)"
check "and with no local twin" "$expected_remote" "$(git -C "$WORK/stale.git" rev-parse --verify --quiet s-remote)"
check "both refusals are reported as kept, with the reason" "2" "$(printf '%s\n' "$out" | grep -c $'^kept\tremote\ts-.*stale info')"
git -C "$S" remote set-url origin "$WORK/no-such.git"
check "a failed fetch is named" "1" "$(cd "$S" && "$HOOK" scan --target master 2>&1 >/dev/null | grep -c 'fetch failed')"

# ── review fixes: a flag with no value, the PR's base, protected names, names that never widen ──
out=$(cd "$R" && perl -e 'alarm 5; exec @ARGV' "$HOOK" scan --target 2>&1); st=$? # perl: macOS has no timeout(1); a hang ends in SIGALRM, 142
check "a flag missing its value stops instead of looping" "1" "$st"

# gh is asked about merged PRs into the target only, never any base
P=$(new_repo prbase)
( cd "$P" || exit; git checkout -q -b feat/stacked; echo x > x; git add .; git_ commit -q -m x; git push -q origin feat/stacked; git checkout -q master
  git remote set-url origin git@github.com:o/r.git )
mkdir -p "$WORK/fakebin"
printf '#!/bin/bash\necho "$@" >> "%s/gh.log"\n' "$WORK" > "$WORK/fakebin/gh"; chmod +x "$WORK/fakebin/gh"
( cd "$P" && PATH="$WORK/fakebin:$PATH" TIDY_PR_CMD='' "$HOOK" scan --no-fetch --target master >/dev/null 2>&1 )
check "the forge lookup names the target as the PR base" "1" "$(grep -c -e '--base master' "$WORK/gh.log")"

# long-lived names are never candidates, merged or not
(
  cd "$R" || exit
  for b in develop release/1.0 staging; do git branch -q "$b" master; git push -q origin "$b"; done
  git branch -q -D release/1.0   # leave it origin-only
)
check "develop is protected" "protected" "$(cd "$R" && verdict branch develop)"
check "release/* on origin is protected" "protected" "$(cd "$R" && verdict remote release/1.0)"
check "staging is protected" "protected" "$(cd "$R" && verdict branch staging)"

# names narrow, never widen
out=$(cd "$D" && "$HOOK" delete --no-fetch --target master d-unmerged 2>&1)
check "naming an unmerged branch deletes nothing" "yes" "$(local_has d-unmerged)"

# a remote-only branch held by its ticket survives delete
(
  cd "$R" || exit
  git checkout -q -b feat/PSG-102-remote; echo z > z; git add .; git_ commit -q -m z; git push -q origin feat/PSG-102-remote
  git checkout -q master; git merge -q --no-ff -m mz feat/PSG-102-remote; git push -q origin master; git branch -q -D feat/PSG-102-remote
)
out=$(cd "$R" && TIDY_TICKET_CMD="$TC" "$HOOK" delete --no-fetch --target master 2>&1)
check "a remote-only branch with an open ticket survives delete" "yes" \
  "$(git -C "$R" ls-remote --exit-code --heads origin feat/PSG-102-remote >/dev/null 2>&1 && echo yes || echo no)"

# prunable registrations are reported, never pruned by delete
(
  cd "$W" || exit; git worktree add -q "$WORK/pr-gone-dir" -b pr-gone master; rm -rf "$WORK/pr-gone-dir"
)
before=$(git -C "$W" worktree list --porcelain | grep -c prunable)
out=$(cd "$W" && "$HOOK" delete --no-fetch --target master 2>&1)
check "delete leaves every prunable registration alone" "$before" "$(git -C "$W" worktree list --porcelain | grep -c prunable)"

echo
echo "tidy-scan: $pass passed, $fail failed"
[[ $fail -eq 0 ]]
