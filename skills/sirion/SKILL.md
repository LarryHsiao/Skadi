---
name: sirion
description: Use when the user runs /sirion [fix|feat] [<slug>] [--mend all|blockers|none] [--no-review] [--target <branch>] [--no-merge] [--full] [--auto]. Carries local work from a dirty tree all the way into the default branch in one call — cuts a fix/ or feat/ branch (or reuses the feature branch already checked out), commits via /commit, weighs the branch with /mithrandir branch, mends its To pass findings per --mend (all by default; blockers only; or none), weighs once more when a Blocker was mended and stops unpushed if one still stands, unless --no-review skips it all, pushes the feature branch, then hands off to /celebrant (target from --target, else resolved) to merge with --no-ff, push, and delete the branch local and remote. --no-merge stops after the push. Celebrant's one confirm stands before the destructive steps unless --auto runs it unattended — then an open Blocker, a last verdict of Refuse, or an Argonath Hold stops the run instead.
purpose: Branches, commits, reviews, mends, pushes, and merges local work into the default branch in one call.
args: "[fix|feat] [<slug>] [--mend all|blockers|none] [--no-review] [--target <branch>] [--no-merge] [--full] [--auto]"
user_invocable: true
stage: merge
composes: commit:dispatch, mithrandir:dispatch, celebrant:dispatch
---

# Sirion — The River to the Sea

Sirion rose in the north of Beleriand and ran the whole length of the land to the sea. So this skill: work that stands uncommitted on the tree is carried the whole course — branched, committed, weighed, mended, pushed — until `/celebrant`, its last reach, pours it into the default branch.

## Ethos

- **Compose, do not duplicate.** Each reach is an existing skill — `/commit`, `/mithrandir branch`, `/celebrant`. Sirion orders them and carries state between them; it re-implements none.
- **The mend is the caller's choice.** `--mend` decides how much of Mithrandir's `To pass` list is fixed before the merge. Whatever is left unmended is named in the report, never dropped.
- **A mended Blocker is weighed once more.** One mend, one second review, then it goes to a human.
- **The confluence keeps its own gate.** `/celebrant` confirms once before merge, push, and delete. Sirion adds no confirm of its own; only `--auto`, passed through, removes Celebrant's — and under it Sirion stops on an open Blocker, a last verdict of Refuse, or an Argonath Hold. A review Hold is listed and merged.

## Argument parsing

`/sirion [fix|feat] [<slug>] [--mend all|blockers|none] [--no-review] [--target <branch>] [--no-merge] [--full] [--auto]`

| Argument | Required | Meaning |
|---|---|---|
| `fix` / `feat` | no | Branch prefix. Inferred from the diff when omitted: a defect corrected → `fix`, new capability → `feat`. |
| `<slug>` | no | Branch name after the prefix, kebab-case. Drafted from the diff when omitted. |
| `--mend` | no | `all` (default) — fix every `To pass` row; `blockers` — fix only `### Blocker` rows; `none` — fix nothing. Any other value: stop and name the three legal ones. |
| `--no-review` | no | Skip steps 4, 5 and 5b — no `/mithrandir`, no mend. |
| `--target <branch>` | no | The branch to merge into. Replaces the resolution in step 1 and is passed to `/celebrant`. Strip the flag and its value before reading positionals, so the branch name is never taken for a slug. |
| `--no-merge` | no | Stop after step 6 — the branch is reviewed, mended, and pushed, but not merged (to open a PR/MR instead). |
| `--full` | no | Passed through to `/celebrant`, which then runs the full `/argonath` gate. |
| `--auto` | no | Passed through to `/celebrant`, which then merges without its confirm. Sirion stops before the hand-off if a Blocker is still open or the last verdict is Refuse. |

Refuse these pairs before any change, naming both flags:

- `--no-review` with `--mend` — there is no review to mend.
- `--no-merge` with `--auto` or `--full` — both shape a merge that will not happen.

## Workflow

### 1. Orient

```bash
git rev-parse --abbrev-ref HEAD
git status --porcelain
```

`<target>` is `--target` when given. Otherwise resolve it by `/celebrant`'s *Target resolution* order — `base_branch.md` entry, then `origin/HEAD`, then `master`, then `main`. Check a given `--target` before any change — `git rev-parse --verify --quiet <target>` or `git ls-remote --exit-code --heads origin <target>`; if neither finds it, stop and name it.

If the current branch is not `<target>` but is **protected**, stop before any change — reusing it would commit to it and push it. Protected means the same as in `/celebrant` step 2, any of: `master`; `main`; the remote's default branch (`git symbolic-ref refs/remotes/origin/HEAD`, prefix stripped; when that is unset, the branch named by `git ls-remote --symref origin HEAD`); this repo's `base_branch.md` entry.
> `<branch>` is a long-lived branch — Sirion would carry it as a feature branch. Cut a feature branch first, or name it as the target.

Unless `<target>` is the current branch, bring it up to date, so step 4 weighs what the merge will meet. This fast-forwards `<target>` without checking it out, and creates it when only the remote has it:

```bash
git fetch origin <target>:<target>
```

If it fails and `<target>` resolves locally, say so in one line and carry on. If `<target>` does not resolve locally, stop and name it.

| Current branch | Tree | Action |
|---|---|---|
| `<target>` | dirty | Cut a branch — step 2. |
| `<target>` | clean | Stop: *Nothing to carry — the tree is clean on `<target>`.* |
| any other, not protected | either | Reuse it; skip step 2. Any `fix\|feat` or `<slug>` argument is ignored — say so in one line. |

On a reused branch, after step 3 count `git rev-list --count <target>..HEAD`; at `0` stop: *Nothing to carry — no commits ahead of `<target>`.*

### 2. Cut the branch

```bash
git switch -c <prefix>/<slug>
```

The uncommitted changes ride onto the new branch. If the name already exists, stop and report it — never overwrite.

### 3. Commit

Skip when the tree is clean. Otherwise invoke `/commit` via the Skill tool (no `--push`).

### 4. Review

Skip steps 4, 5 and 5b under `--no-review`.

Invoke `/mithrandir branch --base <target>` via the Skill tool. Hold its verdict (Merge / Hold / Refuse, with tier) and its `## To pass` rows by severity group. No `## To pass` section means no rows — skip step 5.

If Mithrandir stops because the branch has no diff against `<target>`, carry on with the review recorded as `nothing to review`. If it ends any other way without a verdict, stop and give its reason: step 7 tells `/celebrant` the review is settled, so an unread branch must not reach it.

### 5. Mend

| `--mend` | Rows fixed |
|---|---|
| `all` | Blocker, Nice to have, Nit |
| `blockers` | Blocker only |
| `none` | none — skip to step 6 |

Fix each selected row in the working tree, reading the cited `file:line` first. When the row carries a `Fix:` line, follow that route; if reading the cited line shows the route will not work, leave the row and name the reason in the report instead of improvising a different edit. When a row cannot be fixed without a decision only the user can make — a `Fix:` line that offers options or admits the route is unclear is one — leave it and name it in the report. Run the project's static analysis once after the fixes (whatever `/argonath`'s detection names, or the repo's own lint command); on a failure, mend it and re-run once; if it still fails, stop per *Rules*. Then invoke `/commit` once for all the mends.

### 5b. Weigh again

Only when step 4 listed a Blocker and `--mend` is `all` or `blockers`. With no Blocker there is no second review — `/celebrant`'s `/argonath` gate weighs the smaller mends.

1. If step 5 left any Blocker unfixed, stop as below; there is no point weighing again.
2. Run the project's tests (whatever `/argonath`'s detection names, or the repo's own test command). On a failure, stop per *Rules*. With no such command, say so and carry on.
3. Dispatch one fresh read-only agent (`general-purpose`, `model: opus`) — never weigh in this session, which made the mends. Brief it to run `/mithrandir branch --base <target>` in this repo, edit nothing, check each of step 4's Blocker rows (pasted verbatim), and return the verdict and the full `## To pass` list, with any of those rows not closed listed under `### Blocker`. Write `runner-exempt: needs the Skill tool to run /mithrandir` in the brief. If the dispatch is refused or returns no verdict, stop per *Rules*.
   Its verdict replaces step 4's from here on. Its rows join step 4's unfixed ones, the same row counted once.
4. No Blocker: carry on to step 6. Smaller rows it raises are reported as left open, not mended.

A Blocker still standing — left unfixed, mended badly, or raised by the mend itself — stops the run, attended or not. Do not push, do not hand off, and do not mend or weigh a third time:
> `<n>` Blocker(s) still standing after the mend. `<branch>` is not pushed or merged by this run; its commits stand locally.

List each Blocker row beneath it, render the *Report* with every other row left open, and leave the decision to the user.

### 6. Push

```bash
git push -u origin HEAD
```

Under `--no-merge`, stop here and render the *Report* with `Merged : — --no-merge`.

### 7. Hand off

**Under `--auto`, check the review first.** Stop here, and do **not** invoke `/celebrant`, when a Blocker is still open, or when the last verdict is **Refuse**:
> `<n>` Blocker(s) still open, verdict `<Merge | Hold | Refuse>` — `--auto` will not merge past it. `<branch>` stays pushed.

List the Blocker rows beneath it, or, for a Refuse with none, the verdict's one-line reason.

Under `--no-review` no review ran, so this check cannot fire: `--auto --no-review` merges with no review at all, gated by Argonath alone.

Print the carry — beside Celebrant's confirm when attended, as a plain record under `--auto`:

```
Branch : <branch>  (<cut | reused>)
Commits: <n> ahead of <target>
Review : <Merge | Hold | Refuse> (<tier>)<, second review>; <nothing to review>; <skipped — --no-review>
Mend   : <all|blockers|none> — fixed <n>, left open <n> (<Blockers open: n>); <skipped — --no-review>
```

Then invoke `/celebrant <target> --no-review` via the Skill tool, adding `--full` and `--auto` when they were given. `--no-review` always goes along: step 4 or 5b has already weighed the branch, or the caller declined the review.

Attended: under `--no-review` `/celebrant` neither re-runs `/mithrandir` nor stops on a Blocker, so this carry is where a Blocker left open is seen. Sirion still hands off; Celebrant's confirm is the gate. If the user declines there, stop: the branch stays pushed and intact.

## Report

```
Branch : <branch>  → <target>
Review : <Merge | Hold | Refuse> (<tier>)<, second review> | nothing to review | skipped — --no-review
Mend   : fixed <n> · left open <n> (<rows, one line each>)
Merged : <✓ | ✓ unattended — --auto | declined | — --no-merge | stopped — Blocker standing, not pushed | stopped — Blocker open (--auto) | stopped — Refuse (--auto) | stopped — Argonath Hold (--auto) | stopped — reason>
```

## Rules

- Never force-push and never force-delete; `/celebrant` owns the merge and delete and keeps its `-d` rule.
- A conflict, a failed push, a failed analysis or test run, or a review that ended without a verdict stops the flow where it stands — report it, and do not hand off to `/celebrant`.
- Unfixed rows under `--mend blockers` or `none` are reported, never silently dropped.
- One mend and one second review at most (step 5b). A Blocker still standing after them stops the run before the push.
- `--auto` never prompts. Past the push it stops, leaving the branch pushed and intact, on a Blocker left open by `--mend none`, a last verdict of Refuse, or an Argonath Hold. A review Hold does not stop it; its open rows go into the report.
