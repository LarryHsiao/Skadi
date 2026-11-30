---
name: durin
description: Use when the user runs /durin [--repo <path>] [--scope mine|all] [--max N] [--dry-run] [--auto] [--confirm]. Sweeps open PRs/MRs in a repo's forge that bear unaddressed comments, dispatches /narvi per URL with --no-confirm (at most --max PRs/MRs per sweep, default 3), and aggregates one report. --auto skips the outer confirm gate and forges the manifest unattended. The forge is auto-detected from the repo's origin remote (github | gitlab). One repo per invocation — cd into the project tree first, or name it with --repo <path>.
purpose: Sweeps a repo's open PRs and MRs for unaddressed comments and answers them with code.
user_invocable: true
stage: vigil
composes: narvi:dispatch+mend
---

# Durin — The Sweep at the Doors

Narvi was the dwarf-smith who wrought the West-gate of Khazad-dûm; Durin the Deathless was the king whose halls Narvi served. So this skill: where Narvi answers the comments left upon one PR or MR, Durin walks every doorway in turn, summons Narvi at each that bears an unaddressed word, and brings back one report of all.

## Ethos

- **Durin walks; Narvi still answers.** Per-URL behavior matches `/narvi --no-confirm` exactly. Durin never amends more than Narvi would.
- **One repo per invocation.** The sweep scopes to one repo — the cwd's git tree, or the `--repo <path>` tree when that flag is given — read through its `origin` remote, the same source-repo contract Narvi enforces, just applied across many PR/MR URLs. `--repo` retargets the single sweep; it does not enable a multi-repo sweep. Fanning out across many repos is `/moria`, which calls `/durin --repo <root>` once per repo in your global mend list.
- **One outer gate, not N inner ones.** The human approves the whole sweep once after seeing the manifest; per-URL confirm prompts would make the sweep painful at scale. The gate is on for non-dry-run runs unless `--auto` is passed, which stands in for the human's word up front.
- **Silent skip on quiet PRs.** A PR with zero unaddressed comments (after Narvi's trail-marker dedup) is dropped from the manifest before the gate. Durin shows only what merits work.
- **Bounded by default.** `--max N` caps the PRs/MRs dispatched per sweep at 3 (hard ceiling 10). Each dispatch runs an opus smith per comment; a first sweep of a busy repo under `--scope all` would otherwise dispatch every PR at once. The rest wait for the next sweep.
- **Silent skip on pending PRs.** A PR whose title bears the bracketed tag `[PENDING]` (case-insensitive) or whose body/description contains the word `pending` (whole word, case-insensitive — `spending` does not count) is dropped at the list step — the author has marked the door closed for now, and Durin does not knock.

## Argument parsing

`/durin [--repo <path>] [--scope mine|all] [--max N] [--dry-run] [--auto] [--confirm]`

| Argument | Required | Meaning |
|---|---|---|
| `--repo <path>` | no | Sweep the repo at `<path>` instead of the cwd's git tree. The path must be a git tree; its `origin` decides the forge. Absent → the cwd, as before. |
| `--scope mine\|all` | no | `mine` (default) — PRs/MRs the user authored. `all` — every open PR/MR in the repo. |
| `--max N` | no | Cap on PRs/MRs dispatched per sweep. Default 3. Refuse `N < 1` with *"--max must be a positive integer."*; cap at 10 with a one-line warning when `N > 10`. |
| `--dry-run` | no | Render the manifest, never write to the forge. Overrides `--auto` — a dry run writes nothing. |
| `--auto` | no | Skip the outer confirm gate; forge the manifest unattended. Mirrors `/aule --auto`. |
| `--confirm` | no | Redundant with the default-on outer gate; included for parallel with `/glorfindel`. |

The forge is **not** an argument — it is auto-detected from `git remote get-url origin` (see step 1b). If no forge answers for the host, Durin stops with a plain error.

## Forge dispatch

| Forge | List hook | Per-URL skill |
|---|---|---|
| `github` | `~/.claude/hooks/durin-github-list.sh` | `/narvi <url> --no-confirm` |
| `gitlab` | `~/.claude/hooks/durin-gitlab-list.sh` | `/narvi <url> --no-confirm` |

Both list hooks take `<scope> <source-repo>` and emit the same JSON shape — `[{url, number, title, head, base, cross_repo}, ...]` — so Durin's body is forge-blind below this line. The comments hooks Narvi already owns (`narvi-github-comments.sh` / `narvi-gitlab-comments.sh`) are reused per URL to build the manifest; Durin does not duplicate their fetch logic.

## Workflow

### 0. Board and lock

As soon as the source repo is resolved (step 1a), before anything else touches it, report this run per `docs/workflow/sweep-board.md`:

```bash
~/.claude/hooks/sweep-run.py start durin --scope "<repo basename>" --lock "mend:<source-repo>"
```

Add `--dry-run` to that `start` command when this sweep was passed `--dry-run`; `end` takes no such flag.

Every way out afterwards runs `~/.claude/hooks/sweep-run.py end durin --verdict <stirred|quiet|error> --detail "<line>"`.
On exit 3 stop as that document says for a held key.

### 1. Pre-flight

In order:

a. **Source repo.** If `--repo <path>` was given, the source repo is that path — validate it with `git -C <path> rev-parse --show-toplevel`; if that fails, stop with: *"Durin cannot ride from there — <path> is no git tree."* Otherwise run `git rev-parse --show-toplevel` from cwd; if cwd is not in a git tree, stop with: *"Durin cannot ride from here — there is no git tree at this place."*

b. **Forge detection.** Run `git -C <source-repo> remote get-url origin`. If absent, stop with: *"This repo has no `origin` remote — Durin has no road to walk."* Take the host portion of the URL. If it is `github.com`, the forge is `github`. If it contains `gitlab` (case-insensitive), the forge is `gitlab`. Otherwise probe the host: `glab auth status --hostname <host>` succeeding → `gitlab`; else `gh auth status --hostname <host>` succeeding → `github`; else stop with: *"No forge CLI is logged in to <host> — run `gh auth login --hostname <host>` or `glab auth login --hostname <host>`."* Bind the matching list hook and per-URL skill from the dispatch table.

c. **Forge auth sanity.** Run `gh auth status` (github) or `glab auth status` (gitlab). If either fails, surface the message and stop.

d. **`--max` sanity.** Resolve `<max>`: 3 when `--max` is absent; refuse `N < 1`; cap at 10 with the warning *"Durin caps a sweep at 10 PR/MR(s); the rest wait for the next sweep."*

e. **Read the ledger.** Read the Narvi ledger for the source repo:

   ```bash
   ~/.claude/hooks/narvi-ledger.sh list <source-repo>
   ```

   It prints `{"held":[{url, workspace}], "aborted":[{anchor, newest}]}`, written by Narvi:

   - `held` — Narvi kept a workspace for that PR/MR. The hook lists only live entries: once the human releases the workspace directory, the entry drops out.
   - `aborted` — the smith aborted the comment thread at `anchor` when its newest comment was `newest`.

   On `{"error":"..."}` or a non-zero exit, surface the error and stop — a sweep that cannot read the ledger would re-run held and aborted work.

f. **Fetch.** Run `git -C <source-repo> fetch origin` so the `origin/<base>..origin/<head>` refs step 3c's dedup reads are current. Without this, a comment addressed and pushed by another session (or a prior sweep whose refs were never fetched here) could re-manifest.

There is **no clean-tree gate** on the source repo — Narvi never commits there, and Durin never branches it either. The human may be mid-edit on a wholly unrelated branch while Durin sweeps.

### 2. List the open PRs/MRs

Invoke the resolved list hook:

```bash
<list-hook> <scope> <source-repo>
```

`<scope>` is `mine` unless `--scope all` was passed. Always pass `<source-repo>`; the hook reads that repo's `origin`, not the cwd's. Parse the JSON array.

- If the hook prints `{"error":"..."}`, exits non-zero, or prints something that is not a JSON array, surface the output and stop.
- If the array is empty, stop with: *"The road lies empty — no open PR/MR matching the scope."*
- The list hook itself drops entries whose title bears `[PENDING]` (case-insensitive) or whose description contains the word `pending`; the skill body never sees them. If every open PR/MR is pending, the array arrives empty and the "road lies empty" message stands.
- Entries with `cross_repo: true` have their head branch in a fork, which `origin` does not carry. Do not fetch their comments; give each a report row `skipped (fork head)`.
- Entries whose URL has a `held` entry in the ledger (step 1e) are not fetched either; give each a report row `held (workspace kept at <workspace>)`. A held PR/MR waits for the human to inspect and release that workspace (`~/.claude/hooks/skadi-worktree.sh release <workspace>`).

### 3. Build the manifest

For each remaining PR/MR in the list (in the order the hook returned), dispatch Narvi's existing comments hook to find what stands unaddressed:

```bash
<narvi-comments-hook> <url>
```

Where `<narvi-comments-hook>` is `~/.claude/hooks/narvi-github-comments.sh` (github) or `~/.claude/hooks/narvi-gitlab-comments.sh` (gitlab).

For each PR/MR:

a. Parse the comments-hook JSON. On `{"error":"..."}`, a non-zero exit, or stdout that is not a JSON array, record the URL as `error` with the message and continue to the next URL — one PR/MR's failure does not halt the sweep. Empty or unparseable output is never "no comments".

b. **Aborted-before skip.** Drop each entry whose first comment's URL and last comment's URL match an `aborted` entry's `anchor` and `newest` in the ledger. Count the drops as `<k> aborted before`. A new reply on the thread changes its last comment URL, so the entry returns.

c. **Trail-marker dedup.** For each comment entry, extract the first comment's URL and check the head branch for an existing `See: <url>` footer:

   ```bash
   git -C <source-repo> log "origin/<base>..origin/<head>" --format=%H --grep="See: <url>" --fixed-strings
   ```

   Drop entries whose URL is already in the log — Narvi addressed them on a prior run. If the `git log` command itself fails (for example `origin/<head>` does not exist), record the URL as `error` with git's message and continue; a failed log is never zero matches. Note: this dedup reads from the source repo's refs only (no workspace acquired here); pre-flight step 1f's fetch is what makes "reflects what has actually been pushed" true — without it, these refs could be stale.

d. **Silent skip if the remainder is empty.** A PR/MR with zero unaddressed comments after dedup is dropped from the manifest entirely. No row, no report.

The manifest's row count is the PRs/MRs that actually carry work.

e. **Apply `--max`.** Keep the first `<max>` manifest rows. The rest are not dispatched this sweep; count them as `<k> more await the next sweep`.

### 4. Render the manifest and the gate

Print one table:

```
Durin at <repo-slug> — <forge> — scope <mine|all>

| # | PR/MR | Title | Unaddressed |
|---|---|---|---|
| 1 | #42  | feat: add session summary hook | 3 |
| 2 | #45  | fix: avoid empty list crash    | 2 |
| 3 | #48  | chore: bump deps               | 2 |

Total: 3 PR/MR(s), 7 unaddressed comment(s).
Skipped: <k> more await the next sweep · <k> held · <k> fork head · <k> aborted before   (omit zero counts; omit the line when all are zero)
```

When the manifest has no rows, print the `skipped (fork head)` and `held` rows (if any) as the report, then stop with: *"Nothing to mend — every PR/MR is quiet, held, or a fork head."* Skip steps 5–7.

Then:

- **`--dry-run`**: stop. The manifest is the deliverable; nothing further.
- **`--auto`** (and not `--dry-run`): skip the gate; proceed straight to step 5. The flag is the user's word for the whole sweep, given up front.
- **Otherwise**: AskUserQuestion (options: `forge all <N>` / `abort`). On `abort`, stop. On `forge all`, proceed to step 5.

The slash invocation alone is not authority for a forge-write across N PRs/MRs; the outer gate is always on unless `--dry-run` or `--auto`.

### 5. Per-URL Narvi dispatch

For each URL in the manifest, in order, invoke the Narvi skill:

```
/narvi <url> --repo <source-repo> --no-confirm
```

Use the Skill tool with `skill: narvi`, `args: "<url> --repo <source-repo> --no-confirm"`. The `--repo` flag makes Narvi use `<source-repo>` as its source repo instead of the cwd. Each invocation re-enters Narvi's full workflow (worktree acquire, smith dispatch, verify, weigh, push, reply, workspace release) for that one URL. The `--no-confirm` flag bypasses Narvi's inner gate — Durin has already taken the user's word for the whole sweep.

Capture each Narvi run's outcome for the report. A Narvi-side abort (smith scope-miss, push failure, malformed return) does not stop the sweep — Durin records the row and proceeds to the next URL.

Map each run to an outcome from Narvi's report rows: Narvi stopped before its report (pre-flight failure, or every comment already bears a commit) → `narvi-stopped (<reason>)`; `Workspace: kept at <path> (scope-miss …)` → `scope-miss`; `Weighed: not reached (verification …)` → `verify-failed`; `Weighed: <N> blocker(s) standing` → `weigh-failed`; `Pushed: no` with commits forged and none of the above → `push-failed`; `Pushed: no` with nothing forged → `aborted`; `Pushed: yes` → `forged N/N` or `forged M/N` by the count of `forged` rows.

### 6. Aggregate the report

Print one block:

```
Durin at <repo-slug> — <forge>

| # | PR/MR | Title | Outcome | Detail |
|---|---|---|---|---|
| 1 | [#42](<url>) | feat: session summary hook | forged 3/3 | workspace released |
| 2 | [#45](<url>) | fix: avoid empty list crash | scope-miss | smith left edits uncommitted on comment #2; workspace kept at <path> |
| 3 | [#48](<url>) | chore: bump deps           | aborted    | smith aborted both comments |
| 4 | [#51](<url>) | feat: fork contribution    | skipped (fork head) | — |

Total: 4 PR/MR(s) — 1 fully forged, 0 partial, 1 aborted, 1 failed, 1 skipped, 0 errors.
Skipped: 2 more await the next sweep · 1 aborted before
Kept workspaces:
- <path> (#45, scope-miss)
```

`failed` counts `scope-miss`, `verify-failed`, `weigh-failed`, `push-failed` and `narvi-stopped`; `skipped` counts `skipped (fork head)` and `held` rows. Carry through only the step-4 `Skipped:` counts that have no row here — `more await the next sweep` and `aborted before`; the held and fork-head PRs/MRs are already rows. List every workspace Narvi kept this sweep, and every live `held` workspace, under `Kept workspaces:` (omit the block when there are none).

Outcome vocabulary:

| Outcome | Meaning |
|---|---|
| `forged N/N` | Every unaddressed comment landed as a commit, push succeeded, replies posted. If any reply failed, say `replies failed (<k>)` in Detail. |
| `forged M/N` | Some comments forged, some aborted; push succeeded for the ones that did. M < N. |
| `aborted` | No comments forged — smith aborted every entry. No push. |
| `scope-miss` | The smith left uncommitted edits, so Narvi halted. No push. Workspace kept. |
| `verify-failed` | Smith forged commits but Narvi's mandatory pre-push verification (tests/lint) failed. No push attempted. Commits live in the workspace. |
| `weigh-failed` | Smith forged commits and they passed tests and lint, but Narvi's pre-push weigh of its own amendments left a Blocker standing after its one mend round. No push attempted. Commits live in the workspace. |
| `push-failed` | Smith forged commits but the push (or earlier git step) failed. Commits live in the workspace. |
| `narvi-stopped (<reason>)` | Narvi stopped before the smith ran — remote mismatch, auth failure, workspace acquire failure, `pull --ff-only` rejection, or every comment already bears a commit. Nothing committed; workspace released. |
| `skipped (fork head)` | The head branch lives in a fork (`cross_repo: true`). Not dispatched. |
| `held (workspace kept at <path>)` | A prior Narvi run kept a workspace for this PR/MR and it still exists. Not dispatched until the human releases it. |
| `error` | The comments-hook or the dedup `git log` failed for this URL. The PR/MR was never dispatched. |
| `dry-run` | Reached only when `--dry-run` was set — not present in this report; the dry-run path stops at step 4. |

Do not reproduce per-comment commit shas in this report — they live on Narvi's per-URL report blocks (already rendered by each Narvi dispatch in step 5). Durin's aggregate is the bird's-eye view.

### 7. Send the worklog entry

Only when at least one URL's outcome is `forged N/N` or `forged M/N` — a push landed. A sweep that forged nothing completed no task and earns no entry.

Send one entry for the whole sweep (not one per PR/MR — Narvi skips its own entry under `--no-confirm`), with the body on stdin:

```bash
printf '%s' "$ENTRY" | ~/.claude/hooks/handoff.sh send worklog-inbox
```

`$ENTRY` opens with `[<category>] <repo basename>`. `<category>` is `work` when the swept repo lies beneath the work root (the absolute path in `~/.skadi/worklog-work-root.md` when that file exists, else `~/work`) and `personal` otherwise. `<repo basename>` is the basename of the swept repo (the `--repo` tree when given, else the cwd's git root), never a worktree name. The paragraph beneath names the PR/MR URLs mended, the forged and aborted counts, and any `scope-miss`, `verify-failed` or `weigh-failed` rows. Under `/moria`, each hall's Durin sends its own entry, so a sweep of N repos leaves N entries, each labelled with its own repo; Moria sends none of its own.

A failed send is one trailing report line, `Worklog: send failed (<error>)`, never a stop. On success print `Worklog: sent`.

## Rules

- One repo per invocation. The sweep scopes to one repo — the cwd's git tree, or the `--repo <path>` tree when given — via its `origin` remote only. `--repo` retargets that single sweep; it does not make the sweep span repos. Many repos are swept by calling Durin once per root (what `/moria` does).
- Forge is auto-detected from the origin host. The skill does not accept a forge argument.
- `--dry-run` stops at the manifest. No outer confirm, no per-URL dispatch.
- The outer confirm gate is always on for non-dry-run runs, unless `--auto` is passed. The slash invocation alone is not authority; `--auto` is the explicit word that stands in for the gate.
- Per-URL Narvi dispatch uses `--no-confirm`. Durin owns the gate; Narvi answers without re-asking.
- A Narvi-side abort or error on one URL does not halt the sweep. Record and continue.
- Do not duplicate Narvi's per-comment commit-and-push logic — dispatch the skill instead. One source of truth for the per-URL workflow.
- Do not surface forge tokens in logs, responses, or saved files.
- Sweep order is the order returned by the list hook. At most `--max` (default 3, ceiling 10) PRs/MRs are dispatched per sweep.
- PRs/MRs with a fork head, or with a `held` entry in the Narvi ledger, are never dispatched. Comment threads with a matching `aborted` ledger entry are dropped until a new reply arrives.
- After the report, one worklog entry goes to `worklog-inbox` (step 7) when any push landed. A failed send is reported, never fatal.
