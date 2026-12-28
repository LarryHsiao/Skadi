---
name: celebrant
description: Use when the user runs /celebrant [target] [--fix] [--no-review] [--full] [--auto]. Reviews the current feature branch with /mithrandir branch, then merges it into the repo's default branch with a --no-ff merge commit, pushes, and deletes the now-merged branch local and remote. An open Blocker or a Refuse stops the merge; a Hold only warns. --fix mends and commits the Nit rows first; --no-review skips the review for a branch already reviewed. Also runs a pre-merge /argonath gate (--quick by default, full under --full), whose Hold warns but does not hard-stop. Refuses a dirty tree, being already on the target, or standing on a long-lived branch (master, main, the default or base branch). One confirm before anything destructive — --auto skips it for unattended callers, and then an Argonath Hold stops the merge instead.
purpose: Reviews, then merges the current feature branch into the default branch and deletes it, local and remote.
user_invocable: true
stage: merge
composes: mithrandir:dispatch, argonath:dispatch, branch:dispatch, commit:dispatch
---

# Celebrant — The Confluence

The Celebrant, the Silverlode, runs down from the Misty Mountains through Lothlórien and pours itself into Anduin, the Great River — a tributary that joins the trunk and flows apart no longer. So this skill: a feature branch, its work done, is merged up into the repo's default branch, pushed, and cleared away — local and remote — its separate course at an end.

## Ethos

- **Reviewed before merged.** `/mithrandir branch` weighs the branch against the real target. A Blocker or a Refuse stops the run, attended or not; `--no-review` is the one deliberate way past.
- **Confirm before the confluence.** The merge, the push, and the branch delete are destructive. One gate stands before them; the slash invocation alone is not authority for the irreversible. `--auto` is that authority given up front — and with no one to weigh a warning, an Argonath Hold becomes a stop.
- **The default branch is not assumed.** Not every repo flows to `master`. The target is resolved per-repo, the same way `/celebrimbor` resolves its base.
- **Safe-delete, never force.** The branch is removed with `git branch -d` (lowercase) — since it was just merged, `-d` succeeds; if anything is off, it stops loud rather than force-deleting work.
- **A clean tree only.** A half-committed state must not ride into the default branch. A dirty working tree is refused before any change.

## Argument parsing

`/celebrant [target] [--fix] [--no-review] [--full] [--auto]`

| Argument | Required | Meaning |
|---|---|---|
| `target` | no | The branch to merge into. If omitted, resolved per the order below. |
| `--fix` | no | Have the review mend its `Nit` rows, then commit them before the merge. Blocker and Nice-to-have rows are never touched. |
| `--no-review` | no | Skip step 3 — for a branch already reviewed. Argonath still runs. |
| `--full` | no | Run the full `/argonath` gate (adds the `/nazgul` advisory row and the merged-tests escalation; the `/mithrandir` row stays off, since step 3 owns the review). Default is `/argonath --quick` — artefact commands and the secret scan only. |
| `--auto` | no | Skip the step-5 confirm. An Argonath **Hold** then stops the run before the merge, instead of warning. |

Refuse `--fix` with `--no-review` before any change, naming both flags — there is no review to mend from.

## Target resolution

The default branch is resolved in order; first hit wins:

1. explicit `target` argument
2. `base_branch.md` memory entry keyed by this repo's root path (the same map `/celebrimbor` reads)
3. `git symbolic-ref refs/remotes/origin/HEAD`, with the `refs/remotes/origin/` prefix stripped
4. fall back to `master` if it exists locally, else `main`

If none of these resolves, ask via AskUserQuestion (options `master`, `main`, plus the "Other" affordance) and stop if the user declines to name one.

## Workflow

### 1. Orient

```bash
git rev-parse --show-toplevel
git rev-parse --abbrev-ref HEAD
```

If the first errors, stop:
> Not in a git repo — nothing to merge.

Hold the repo root and the current (feature) branch. Resolve `target` per the order above.

### 2. Refuse early

- If the current branch **is** the target, stop:
  > Already on `<target>` — there is no feature branch to merge up.
- If the current branch is **protected**, stop:
  > `<branch>` is a long-lived branch — Celebrant would delete it after the merge. Merge it by hand, or cut a feature branch first.

  Protected means any of: `master`; `main`; the remote's default branch (`git symbolic-ref refs/remotes/origin/HEAD`, prefix stripped; when that is unset, the branch named by `git ls-remote --symref origin HEAD`); this repo's `base_branch.md` entry. A source that does not resolve protects nothing. No flag passes this stop.
- Check the working tree:
  ```bash
  git status --porcelain
  ```
  If the output is non-empty, stop and report the dirty paths:
  > Working tree is dirty — commit or stash first (see `/commit`, `/branch`). Refusing to merge a half-finished state into `<target>`.

Then bring the local target up to date, so the review and the gate weigh what the merge will meet. This fast-forwards `<target>` without checking it out, and creates it when only the remote has it:

```bash
git fetch origin <target>:<target>
```

If it fails (no remote, or a local `<target>` with commits of its own) and `<target>` resolves locally, say so in one line and carry on. If `<target>` does not resolve locally, stop and name it.

### 3. Review

Skip under `--no-review`.

Invoke `/mithrandir branch --base <target>` via the Skill tool, adding `--fix` when it was given. Hold its verdict (Merge / Hold / Refuse) and its `## To pass` rows by severity. Mithrandir renders before it mends, so under `--fix` the *open rows* below leave out the Nits it reports as fixed.

**Under `--fix`, land the mends.** When Mithrandir left the tree changed, invoke `/commit` via the Skill tool; if the commit fails, stop and report it. Then, if the branch stands on the remote, push it:

```bash
git ls-remote --exit-code origin refs/heads/<feature> && git push origin <feature>
```

Without that push, `git branch -d` in step 6 refuses a branch that is ahead of its upstream. If the branch is on the remote and the push fails, stop and report it.

**Then apply the gate:**

| Review | Outcome |
|---|---|
| Any `### Blocker` row, `(contested)` ones included, or **Refuse** | Stop. |
| **Hold**, no Blocker | Carry on; the verdict and its open rows go into step 5 as a warning. |
| **Merge**, no Blocker | Carry on. |
| Mithrandir stopped because the branch has no diff against `<target>` | Carry on; the row reads `nothing to review`. |
| Ended any other way without a verdict | Stop, and give its reason. An unread branch is not a clean one. |

The stop message, under `--auto` or not:
> Blocked — `<n>` Blocker(s) open, verdict `<Merge | Hold | Refuse>`. `<feature>` is not merged. Mend and run `/celebrant` again, or pass `--no-review` to merge regardless.

List the Blocker rows beneath it — or, for a Refuse with none, the verdict's one-line reason — and name any mends already committed. Never re-run with `--no-review` unasked.

### 4. Pre-merge gate

Invoke `/argonath` via the Skill tool — `/argonath --quick --target <target>` by default, or `/argonath --target <target> --no-verdict` when `--full` was given. It runs after any mend, so it tests the code that will merge. Capture its **Pass / Hold** verdict.

Unless `--auto` (below), a **Hold** does not stop the flow here. Carry it into the confirm step as a warning; the user keeps the final say.

Under `--auto` there is no confirm to carry it to, so a **Hold** stops the run:
> Argonath holds — `--auto` will not merge past it. `<feature>` is not merged.

Name any mends step 3 committed, and whether they were pushed.

### 5. Confirm once

Present the plan via AskUserQuestion, including both verdicts:

```
Merge  : <feature> → <target>
Steps  : pull <target> · merge --no-ff · push · delete <feature> (local + remote if present)
Review : <Merge | Hold — with one-line reason and the open rows | nothing to review | skipped — --no-review>
Mended : <n> Nit rows, committed          ← only under --fix
Gate   : <Pass | Hold — with one-line reason>
```

Proceed only on the user's word. If they decline, stop — nothing is merged. Name any mends step 3 committed, and whether they were pushed.

Under `--auto`, skip this step: print the same block as plain text, then go straight to step 6.

### 6. Run the flow

```bash
git checkout <target>
git pull origin <target>
git merge --no-ff --no-edit <feature>
git push
```

`git pull origin <target>` is explicit rather than bare, so a `<target>` with no
upstream tracking branch still updates cleanly. If `git pull` or `git merge`
reports a conflict, **stop**: leave the tree as git left it, report the conflicting paths, and do **not** push or delete. The user resolves the conflict by hand.

On a clean merge and push, remove the branch:

```bash
git branch -d <feature>
```

Then delete the remote branch only if it exists:

```bash
git ls-remote --exit-code --heads origin <feature> && git push origin --delete <feature>
```

A remote branch that is absent is not an error — skip the remote delete silently.

### 7. Report

```
Merged : <feature> → <target>
Commit : <merge-commit subject>
Cleared: local ✓  remote <✓ | — absent>
Review : <Merge | Hold — open rows, one line each | nothing to review | skipped — --no-review>
Mended : <n> Nit rows · left <n> (<row — reason>)          ← only under --fix
Gate   : <Pass | Hold>
Confirm: <given | skipped — --auto>
```

A run stopped by the review, or under `--auto` by an Argonath Hold, renders no report — the stop message from step 3 or step 4 stands in its place.

## Rules

- Never `git branch -D` (force) — only `-d`. If `-d` refuses, surface why and stop; do not escalate to force.
- Never merge a dirty tree, and never merge while standing on the target or on a protected branch (step 2).
- One confirm gate covers the whole destructive sequence; do not prompt per git command. `--auto` removes that gate and nothing else — the review gate and the dirty-tree, on-target, protected-branch, conflict, and `-d` rules all still stop the run, and an Argonath Hold stops it too.
- A review **Hold** and an Argonath **Hold** are different things: the first only warns, even under `--auto`, and its open rows are listed in the report; the second stops an `--auto` run.
- On any conflict, stop with the tree as git left it — no push, no delete.
- This skill operates on local + remote branches, not on the forge — it opens and closes no PR/MR.
