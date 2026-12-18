---
name: tidy
description: Use when the user runs /tidy [--delete] [--target <branch>] [name...]. Lists every local branch, origin-only branch and linked worktree of the current repo with a verdict — safe to clear, or why it is held (unmerged, diverged, ticket not done, dirty, locked). A branch counts as merged by ancestry or by a merged PR/MR at its exact tip, and when its name carries a ticket key the tracker (Jira or YouTrack) must report that ticket done. Default is report only. With --delete it confirms once, then removes the safe worktrees and branches, local and remote, with `git branch -d` only.
purpose: Reports which merged branches and worktrees are safe to clear, and with --delete removes them after one confirm.
args: "[--delete] [--target <branch>] [name...]"
user_invocable: true
stage: desk
---

# Tidy

Housekeeping for a repo that has collected merged branches and finished worktrees. The judgment lives in `~/.claude/hooks/tidy-scan.sh`; this skill resolves the target, shows the verdicts, and gates the deletion.

## Ethos

- **Report first.** `/tidy` alone deletes nothing. Deletion needs `--delete` and one confirm.
- **The scan is the authority.** `delete` re-scans at the moment it acts and touches only rows that scan calls `safe`. Names the user passes narrow the set; they never widen it.
- **Safe-delete, never force.** Branches go with `git branch -d`. When git refuses, the branch and its origin copy stay, the refusal is reported, and the skill does not escalate to `-D`. The user decides whether to force it.
- **A squash-merged branch may go or stay.** `git branch -d` measures a branch against its upstream, or against the current branch when it has none. One that tracks its origin copy, and is in step with it, is deleted on both sides; its work is in the target through the merged PR/MR. One with no upstream, or whose origin branch is already gone, is refused and kept.
- **A held ticket holds the branch.** A branch whose name carries a ticket key (`PSG-123`) is safe only when the tracker reports the ticket done. An unreadable ticket counts as held, not as done.

## Argument parsing

`/tidy [--delete] [--target <branch>] [name...]`

| Argument | Required | Meaning |
|---|---|---|
| `--delete` | no | After the report, confirm once and remove the safe rows. Without it nothing is removed. |
| `--target` | no | The branch merges are measured against. Resolved when omitted (below). |
| `name...` | no | With `--delete`, restrict to these branch names or worktree paths. |

## Target resolution

First hit wins:

1. explicit `--target`
2. `base_branch.md` entry for this repo's root (the map `/celebrimbor` and `/celebrant` read — path from `~/.claude/hooks/skadi-state.sh path "${SKADI_PROFILE:-default}" "$PWD" base_branch.md`)
3. `origin/HEAD` — the script's own default when `--target` is not passed
4. `master`, else `main`

Pass the result as `--target`. When step 3 or 4 applies, omit the flag and let the script resolve.

## Workflow

### 1. Scan

```bash
~/.claude/hooks/tidy-scan.sh scan --target <target>
```

The script runs `git fetch --prune origin` first, so remote-tracking refs are current. Output is tab-separated: `kind  name  verdict  detail`.

If it exits non-zero, print its one-line message and stop. If it warns that the fetch failed, say so in the report: the verdicts rest on the last fetch.

### 2. Report

Group the rows by verdict, `safe` first. Each group is a table or list of `kind · name · detail`.

| Verdict | Meaning |
|---|---|
| `safe` | merged (ancestry, or a merged PR/MR at the exact tip), origin in step with it, ticket done or absent; for a worktree also clean and unlocked |
| `unmerged` | the tip is not in the target and no merged PR/MR ends at it |
| `diverged` | merged locally, but the origin copy holds commits the target lacks |
| `ticket not done` | merged, but the branch's ticket is still open in the tracker |
| `ticket unknown` | merged, but the tracker could not be read; nothing is assumed |
| `in worktree` | held by a worktree that cannot be removed (detail says why) |
| `dirty` · `locked` · `detached` · `prunable` · `main` | worktree states; `prunable` is a registration whose directory is gone, reported only (`git worktree prune` is the user's call) |
| `current` · `target` · `protected` | the branch you stand on, the branch merges go to, and long-lived names (`main`, `master`, `develop`, `staging`, `production`, `release/*`); never candidates |

End the report with the counts, and name the held rows with the reason each one is held. Without `--delete`, stop here.

### 3. Confirm once

With `--delete`, and at least one `safe` row in scope, ask once via AskUserQuestion. List exactly what will go:

```
Remove : <n> worktrees · <n> local branches · <n> origin branches
Rule   : git branch -d only; a refusal keeps the branch and its origin copy
Ignored: git-ignored files in those worktrees (.env, node_modules) are removed too
```

Omit the `Ignored` line when no worktree is listed.

Proceed only on the user's word. If they decline, stop; nothing has changed. If nothing is safe, say so and stop.

### 4. Delete

```bash
~/.claude/hooks/tidy-scan.sh delete --target <target> [name...]
```

### 5. Report

Print the script's rows as two lists, `deleted` and `kept`. For each `kept` row, give git's reason. `stale info` on a `remote` row means origin has moved since the last fetch, so the branch was left alone. When a `kept` branch row says the branch is not fully merged, add that it was likely squash-merged and has no upstream left to measure against, and that removing it needs the user's explicit word for `git branch -D`.

## Rules

- Never `git branch -D`, never `git worktree remove --force`, never remove a locked or dirty worktree. Removing a worktree also removes its git-ignored files (`.env`, `node_modules`); the clean check does not see them.
- A branch name that holds a lowercase or look-alike ticket key (`feature/utf-8`) is not matched; only upper-case keys (`PSG-123`) trigger the tracker check.
- Naming a branch also selects its worktree, and naming a worktree also selects its branch, when both are `safe`.
- One confirm covers the whole deletion; do not prompt per item.
- The main worktree, the current branch and the target branch are never touched.
- Read-only without `--delete`, apart from the fetch.
- The forge lookup for squash-merges uses `gh` (GitHub) or `glab` (GitLab) when present and authenticated; without them, a squash-merged branch reads `unmerged`, which is the safe side.
