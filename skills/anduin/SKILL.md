---
name: anduin
description: Use when the user runs /anduin <tracker> <project> [--filter <id-or-query>] [--max N] [--ready] [--dry-run] [--confirm]. The council→forge pipeline as one composite sweep — it rides /glorfindel (plan stage) then /aule (skeleton+forge stage) in sequence over a project, then prints one combined report ending in a plain STIRRED/QUIET/ERROR verdict. The forge stage runs UNATTENDED BY DEFAULT (--auto --max 3); pass --dry-run or --confirm to gate it. Sequential by construction, so the two stages never contend. Run it alone for a single pass, or wrap it in /amon-sul anduin … for an adaptive, single-timer watch of the whole pipeline.
purpose: Runs the council-then-forge pipeline as one composite sweep over a tracker project.
user_invocable: true
stage: vigil
composes: glorfindel:dispatch, aule:dispatch
---

# Anduin — The Great River

Anduin, the Great River, ran the length of the land from the Misty Mountains to
the Sea, carrying all things downstream on one current. So this skill: it carries
a project's tickets down the one channel from council to forge — Glorfindel rides
the plan stage, then Aulë rides the skeleton-and-forge stage — in a single pass,
on one current, never two boats jostling.

## Ethos

- **One channel, two stages, in order.** Anduin runs the council sweep first, the
  forge sweep second, within one invocation. Because they take turns under one
  call, they never run concurrently and never contend — the cure for "two watches
  fighting" is sequence, not merger.
- **Anduin conducts; the riders still ride.** Anduin posts nothing and forges
  nothing of its own. Every comment, verdict, state change, and PR is Glorfindel's
  or Aulë's doing, gated exactly as those skills gate them. Anduin only orders the
  two and sums their reports.
- **The decider sorts the tickets.** Both stages sweep the same scope; the
  skeleton-rung decider gives each ticket exactly one action, so Glorfindel acts on
  plan-rung tickets and Aulë on skeleton/forge-rung tickets. No ticket is claimed
  twice in one pass.
- **A single pass, not a loop.** Anduin sweeps once and reports. The adaptive
  cadence is `/amon-sul`'s to provide — `/amon-sul anduin …` rides Anduin on the
  back-off ladder with one wakeup slot, so the whole pipeline watches itself
  without two schedules colliding.

## Argument parsing

`/anduin <tracker> <project> [--filter <filter>] [--max N] [--ready] [--dry-run] [--confirm]`

| Argument | Required | Meaning | Stage |
|---|---|---|---|
| `<tracker>` | yes | `youtrack` (alias `yt`) or `jira` | both |
| `<project>` | yes | Project shortName / key (e.g. `URD`, `MET`) | both |
| `--filter <filter>` | no* | Tracker-aware scope, same semantics as `/glorfindel` | both |
| `--max N` | no | Forge cap per pass. **Default 3** (≤10). | forge only |
| `--ready` | no | Open PRs ready-for-review (default draft). | forge only |
| `--dry-run` | no | Plan/report only; post nothing, forge nothing. Opts the forge **out** of auto. | both |
| `--confirm` | no | Prompt before each council post, at Aulë's forge gate, and before each PR-open. Opts the forge **out** of auto. Attended runs only — under an unattended watch the first prompt freezes the ride. | both |

> **The forge runs unattended by default.** Anduin gives the forge stage
> `--auto --max 3` unless you pass a gate flag. So bare `/anduin youtrack URD`
> (or `/amon-sul anduin youtrack URD`) **opens real PRs with no further prompt**,
> up to 3 per pass. To see what would forge, run `/anduin <tracker> <project> --dry-run`
> once by hand, then arm the real watch. To forge with prompts while you are present,
> pass `--confirm`. There is no `--auto` flag to type — it is the default; the gate
> flags are how you turn it *off*.

Anduin parses these once and routes them to the two riders:

- **Council (`/glorfindel`)** receives `<tracker> <project> --filter <filter>`, plus:
  - **No gate flag given** → append `--auto`. On Jira this skips Glorfindel's post-safety prompt so the council ride runs unattended; on YouTrack it skips no gate but still turns every bootstrap prompt into a reported row. This is what keeps the **Jira** pipeline hands-off — without it, the council stage would halt at its post-safety prompt every tick.
  - **`--dry-run` given** → append `--dry-run`. Plans, posts nothing.
  - **`--confirm` given** → append `--confirm`. Prompts before each post.
  - It ignores `--max` / `--ready` (forge-only).
- **Forge (`/aule`)** receives `<tracker> <project> --filter <filter>`, plus:
  - **No gate flag given** → append `--auto --max <N, default 3>` and `--ready` if set. The forge runs unattended.
  - **`--dry-run` given** → append `--dry-run` (and `--max` / `--ready` if set). No `--auto`. Nothing forges.
  - **`--confirm` given** → append `--confirm` (and `--max` / `--ready` if set). No `--auto`. Each PR-open prompts.

  `--dry-run` and `--confirm` are mutually exclusive with the default auto, and with each other (`--dry-run` wins if both somehow appear). They are the only way to disable unattended operation on either stage.

*Filter resolution follows `/glorfindel`'s rule — explicit `--filter` wins; else
`default_filters.md` keyed by `<tracker>:<project>`; else stop with that skill's
missing-filter error.

### The filter must straddle Open *and* In Progress

This is the one trap of the pipeline. Council transitions an approved ticket to
its `forth` state (for URD, `In Progress`) — which **drops it out of a
`state:Open` filter**. If both stages share `--filter state:Open`, the forge stage
never sees the ticket the council just approved, and the pipeline stalls at the
skeleton rung.

Use a filter that includes both, so the same scope feeds both stages and the
decider sorts each ticket to its rung:

- **YouTrack:** `--filter "#Unresolved"` (every non-resolved state), or an explicit
  `--filter "state: Open, {In Progress}"`.
- **Jira:** `--filter "statusCategory != Done"` (or an explicit `status in (Open, "In Progress")`).

If the resolved filter is `state:Open` (or any single-state scope that excludes the
`forth` state), print one warning line above the combined report — the forge stage
will not see council-advanced tickets; use the broad filter above — and proceed
without asking. The council stage still works; only the hand-off stalls.

### On Jira

Both stages support Jira — Anduin passes `<tracker>` straight through. Two
differences from YouTrack to know:

- **Two rungs by default, three on request.** On Jira the default flow is council →
  forge directly: Glorfindel drafts `[COUNSEL vN]`, the human posts `[FORTH]`, and
  Aulë forges on `[COUNSEL]+[FORTH]`. The skeleton rung is opt-in there — started by
  `/celebrimbor jira <project> --ticket <id> --skeleton`, never by a sweep — and once
  a `[SKELETON]` stands, Aulë routes the ticket by `jira-skeleton-rung.py` and forges
  only after the skeleton's own `[FORTH]`. Anduin sequences the stages the same way.
- **Unattended is smoothed by `--auto`.** Glorfindel and Aulë each guard Jira with a
  post-safety prompt; Anduin's default appends `--auto` to **both** stages, so an
  unattended `/anduin jira PSG` (or `/amon-sul anduin jira PSG`) does not halt at
  those prompts each tick. Under `--auto` neither stage calls AskUserQuestion: a
  missing one-time seed (`state_mapping.md` `forth=` / `forged=` / `merged=`,
  `repo_routing.md`, `forge_routing.md`, `base_branch.md`) is reported on the
  affected row instead of asked. Run one attended pass first so those seeds exist;
  until then the affected tickets do not move. Pass `--dry-run` / `--confirm` to
  put the guards back. State mapping and filters use Jira's vocabulary (numeric
  transition IDs for `forth` / `forged`; JQL for the filter).

## Workflow

### 0. Board and lock

Once the arguments are resolved, report this run per `docs/workflow/sweep-board.md`:

```bash
~/.claude/hooks/sweep-run.py start anduin --scope "<tracker>/<project>" --lock "tickets:<tracker>:<project>"
```

Add `--dry-run` to that `start` command when this sweep was passed `--dry-run`; `end` takes no such flag.

Every way out afterwards runs `~/.claude/hooks/sweep-run.py end anduin --verdict <stirred|quiet|error> --detail "<line>"`.
On exit 3 stop as that document says for a held key.

### 1. Ride the council (Glorfindel)

Invoke `/glorfindel` through the Skill tool with the gate flag resolved per the
defaulting rule above:

- **No gate flag** → `/glorfindel <tracker> <project> --filter <filter> --auto` — unattended (the `--auto` skips Jira's post-safety prompt; on YouTrack it skips no gate but still turns every bootstrap prompt into a reported row).
- **`--dry-run`** → `/glorfindel <tracker> <project> --filter <filter> --dry-run`.
- **`--confirm`** → `/glorfindel <tracker> <project> --filter <filter> --confirm`.

Let it do its whole job — list, per-ticket council machinery, post `[PLAN]` /
`[COUNSEL]` / refine, transition on `[FORTH]`, and its own aggregate report. Hold
that report.

### 2. Ride the forge (Aulë)

Then invoke `/aule` through the Skill tool with the forge flags resolved per the
defaulting rule above:

- **No gate flag** → `/aule <tracker> <project> --filter <filter> --auto --max <N|3> [--ready]` — unattended forging, the default.
- **`--dry-run`** → `/aule <tracker> <project> --filter <filter> --dry-run [--max N] [--ready]`.
- **`--confirm`** → `/aule <tracker> <project> --filter <filter> --confirm [--max N] [--ready]`.

Let it do its whole job — list, rung-dispatch each qualifier to `/celebrimbor`
(skeleton or forge), close any already-forged ticket whose PR/MR has merged (step
5b — move to the `merged=` state, thread a `[METTA]` note; it runs even when
nothing is left to forge), its gate, and its aggregate report. Hold that report.

Council first is deliberate: a plan or skeleton approved earlier this pass is
transitioned and ready, so the forge stage can pick it up in the **same** pass
rather than waiting for the next.

### 3. Combined report and verdict

Print one block carrying each stage's `Total:` line (do not re-run either stage),
then a final plain verdict line the watcher can read:

```
**Anduin — pipeline pass of <tracker>:<project>**

— Council (Glorfindel): <its Total: line | empty | error: <msg>>
— Forge (Aulë):        <its Total: line | empty | error: <msg>>
— Not moving:          <ID outcome, …>   (omit when no row qualifies)

Anduin — STIRRED   (or)   Anduin — QUIET   (or)   Anduin — ERROR
```

- A stage that stopped early with nothing to sweep ("The road lies empty", no
  qualifiers) prints `empty`.
- A stage that stopped without its aggregate report (list-hook error object,
  missing filter, auth or network failure) prints `error: <msg>`.
- `Not moving:` names, by ticket ID, every row the stir rule below lists as a
  repeat failure (for example `MET-7 aborted, MET-12 error: push failed`).

Decide the verdict by the **Stir rule** below. The verdict line is the contract
`/amon-sul` reads to set its streak and error count. Always emit exactly one of the
three tokens.

## Stir rule (shared by every watcher)

This section is the single definition of movement for `/anduin`, `/amon-sul`,
`/rhovanion`, and `/moria`. Those skills point here; they do not restate it.

A row **stirs** only when it wrote something this pass:

| Rider | Stirring outcomes |
|---|---|
| Glorfindel | `drafted`, `answered`, `talked-out`, and `forth` only when its Detail carries `state <from>-><to>` (a real transition this pass) |
| Aulë | `forged` (a new forge), `carved` (a skeleton posted or redrafted), `closed` (closed on merge), `answered` |
| Durin / Moria | `forged N/N`, `forged M/N` (a new mend, pushed) |

Every other row is **quiet** for the back-off ladder, but must still be named in
the report:

- **At rest** — Glorfindel `quiet`, `untouched`, `forged`, `nay`, `farewell`,
  `skipped`, `dry-run`, and a `forth` whose Detail reads `state already …`, or carries
  no state suffix. Aulë `dry-run`, `abandoned` (PR/MR closed unmerged), and qualifiers left past
  `--max`. Durin `dry-run` and `skipped (fork head)`. These repeat on every pass while the ticket or PR
  rests; counting them as movement would pin a watch at 5 minutes.
- **Repeat failures** — Aulë `aborted`; a per-row `error` on any rider; a Glorfindel
  `forth` whose Detail reads `state unmapped …` or `state error: …`; Durin
  `aborted`, `scope-miss`, `verify-failed`, `weigh-failed`, `push-failed`,
  `narvi-stopped`; any `stalled` or
  `held` row. These come back unchanged on the next pass until a human acts, so
  re-riding faster does not help. Name each one by ID in the report.

A **`--dry-run` pass writes nothing**, so it never stirs. A watch armed with
`--dry-run` re-drafts the same plans on every tick and learns nothing new. Run
`/<sweep> … --dry-run` once by hand, then arm the real watch.

A **locked stop** — the sweep printed `sweep-run.py`'s `locked:` line because
another session holds its key (`docs/workflow/sweep-board.md`) — is **never** an
error ride. It reads QUIET. This means the ride itself stopped on a held key; a
`locked` row inside a Moria or Rhovanion ride leaves the other rows to decide. A
gate or prompt the user declined is not an error ride either.

A ride is an **error ride** when any of these holds:

- it ended without its aggregate report (list-hook error object, missing filter,
  empty list file, refused flag combination). A clean "road lies empty" or
  "nothing to mend" stop is **not** an error ride: it reads QUIET;
- a probe, auth, or network failure stopped a stage or a project, or a
  Rhovanion pipeline line was refused at parse time;
- every row it produced is `error`.

Verdict, in precedence order:

1. **ERROR** — the ride is an error ride.
2. **STIRRED** — any row stirred.
3. **QUIET** — otherwise.

For Anduin: ERROR when either stage printed `error: <msg>` or every row across
both stages is `error`; STIRRED when any row of either stage stirred; else QUIET.

## Rules

- **Anduin never posts, transitions, or forges of its own.** It only orders the two
  riders and sums their reports. Every write is Glorfindel's or Aulë's.
- **Sequential, always.** The forge sweep begins only after the council sweep
  returns. Never dispatch them in parallel — the sequence is the whole point.
- **Forge blast radius is the default, by design.** Unlike `/aule` — where `--auto`
  must be typed — Anduin forges unattended *unless gated*. Bare `/anduin` opens up
  to `--max` (default 3) real PRs per pass, and `/amon-sul anduin …` does so every
  tick the road stirs, with no flag in the invocation to signal it. This is the
  chosen default. For an unattended watch the brakes are a lower `--max` or not
  arming the watch. `--confirm` is for attended runs only: it prompts at every
  council post, Aulë's forge gate, and every PR-open, so an unattended ride
  freezes at its first prompt. Run `/anduin <tracker> <project> --dry-run` once by
  hand to see what would forge, then arm the real watch.
- **One pass per invocation.** Anduin does not self-schedule. For a loop, wrap it
  in `/amon-sul anduin …`; the watcher owns the cadence and the single wakeup.
- **A stage error does not sink the other.** If the council sweep errors, still ride
  the forge (it reads the tracker afresh); if the forge errors, the council's posts
  already stand. Record both outcomes in the combined report (`error: <msg>` for a
  failed stage), and the verdict is ERROR per the Stir rule.
- Do not surface tracker or forge tokens in logs, responses, or saved files.
