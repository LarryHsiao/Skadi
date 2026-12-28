# Delegation — Dispatching Subagents

> Read before any Agent dispatch beyond a trivial lookup. This file is the full
> law; CLAUDE.md's *Delegation Discipline* section is the always-loaded core.
> Written plain, for any model tier to execute.

## When to delegate — and when not

Delegate when the work would flood the main context with material the
conclusion does not need:

- Reading more than ~3 files just to *find* something (scans, sweeps, audits).
- Repo-wide searches across many naming conventions or locations.
- Web research (multiple fetches, cross-checking sources).
- Batch mechanical edits across many files (one writer per seam — see below).
- Any verification of your own work (see *Verification* — the author never grades itself).

Do it yourself when:

- You already know the file, symbol, or value — a single Read/Grep is cheaper
  than any spawn.
- The task needs the conversation's context to do right, and briefing it whole
  would cost more than doing it (judgment calls mid-discussion, small edits in
  files already open).

## Model roster (as of 2026-08 — verify before relying; models rot)

Choose by capability first; the runtime-specific name is an implementation
detail. Verify the current roster before dispatch because aliases and
availability change independently in Claude Code and Codex.

| Tier | Claude example | Codex example | Use for |
|---|---|---|---|
| Mechanical | `haiku` | `gpt-5.6-luna` | Grep-style search, list reduction, structured extraction, format checks, batch application of an already-solved pattern. |
| Default worker | `sonnet` | `gpt-5.6-terra` | Implementation of a specified change, medium-depth research, rule-based code review, doc writing from an outline. |
| Strong judgment | `opus` | `gpt-5.6-sol` | Design trade-offs, broad refactors, resistant debugging, review where the specification itself may be wrong. |
| Highest available | `fable` when available | `gpt-5.6-sol` at the highest supported effort | Taste, ambiguity, architecture, and adversarial judgment. Spend deliberately. |

Rules of thumb:

- When `model` is omitted, the agent uses its role definition's model if one is
  set, otherwise inherits the session's. Name a *lighter capability tier*
  explicitly whenever the role does not need the session's tier; translate it
  to a model slug supported by the active runtime.
- Reasoning effort: inherited from the session. Some harness surfaces expose
  it per-call — when one does, use `low` for mechanical stages and the high
  tiers only for verify/judge stages; when none does, the model choice alone
  carries the tiering.
- The cheapest spawn is the one that does not happen; the next cheapest runs
  on Haiku.

## External runner

Outside AI tools set up on this machine go first, in the order the machine's
owner wrote, and the session's own quota goes last. Whether to delegate at all
is settled above and does not change because quota is spare.

### Asking

From the folder the work will run in, before every dispatch:

```
~/.claude/hooks/subagent-runner.sh pick read default
runner=codex
command=SKADI_WORKER=1 codex exec --sandbox workspace-write -m gpt-5.6-terra -
because=5h 3% + 5%, week 1% + 5% within the 80% limit
```

- First word: `read` for review, search and research; `write` for work that
  edits files or must run commands, tests included, since a `read` tool may have
  no shell. Second: the tier from the roster above.
- `--count N` when N such jobs will run at once. `--small` for one short
  read-only job: a few files, one question.
- Pipe the brief to `command` on stdin. The triad, the report contract and the
  escalation ladder below hold as they do for the Agent tool.
- `runner=builtin` means use the Agent tool; each `passed=` line says why a tool
  was not chosen.

Good: a review in a project under a listed folder → `pick read default`, then
the brief piped to the command it printed.
Bad: typing `codex exec` because it answered yesterday. The quota, and the
folder, may have changed.

### The order file

`~/.skadi/profiles/<profile>/subagent-runner.md` (the profile from
`SKADI_PROFILE`), written by hand on each machine and never installed. One
section per tool, used top to bottom, named freely:

```
[company-claude]
command  = CLAUDE_CONFIG_DIR="$HOME/.claude-work" claude -p --setting-sources "" --settings "$HOME/.skadi/profiles/work/settings.overlay.json" --strict-mcp-config --no-session-persistence --tools "Read,Grep,Glob" --model {model}
use      = read
folders  = ~/work
quota    = count
limit    = read 80
estimate = mechanical 2, default 8, strong 16
models   = mechanical:haiku, default:sonnet, strong:opus

[codex]
command  = SKADI_WORKER=1 codex exec --sandbox workspace-write -m {model} -
use      = read, write
folders  = ~/work
quota    = codex
limit    = read 80, write 60
estimate = mechanical 2, default 5, strong 8
models   = mechanical:gpt-5.6-luna, default:gpt-5.6-terra, strong:gpt-5.6-sol
```

| Key | Meaning |
|---|---|
| `command` | The CLI, prompt on stdin, `{model}` replaced by the tier's model. It starts with the tool itself, or variables and then the tool; a shell, interpreter or launcher such as `npx` in front is refused. |
| `use` | `read`, `write`, or both. |
| `folders` | Where it may run, `~` or absolute, commas between. **Leave it out only for a tool that may see every project.** |
| `quota` | `codex` reads the 5-hour and weekly use from Codex's own session logs; `command` must then start with `codex`, with nothing before it but variables. `count` is for a tool that does not report what is left: `pick` writes down each job it sends there, and the estimates of the last five hours are its use. Left out, the quota cannot be read. |
| `limit` | The highest use, in percent, a job may reach. Default `read 80, write 60`: a writer cut off midway costs more than a reader. |
| `estimate` | What one job of a tier may burn of the 5-hour quota, in percent. The same figure is added to the weekly use, which overstates it. |
| `models` | The model for each tier. A tier left out is never sent to this tool. |

- Start a Codex command with `SKADI_WORKER=1`. Codex runs the installed hooks,
  and without it a worker joins the repo's handoff channel and can consume its
  messages; `handoff-autosub.sh` and `handoff-poll.sh` exit when it is set.
- A tool whose quota cannot be read, or a tier with no `estimate`, takes one
  small read-only job at a time.
- `company-account-guard.py` holds a tool to its `folders` by the first word of
  `command`, and tells Codex and Claude accounts apart by `CODEX_HOME` and
  `CLAUDE_CONFIG_DIR`. While any Codex tool is held, a Codex account the file
  does not list is held too.
- A count sees only what `pick` sent. Run `pick` once per dispatch, and use its
  answer: a pick not used is still counted, and a command typed again without
  `pick` is not. The account owner's own sessions, and the weekly limit, are not
  counted either; when the tool reports its limit, `exhausted` covers both.
- The tally is `subagent-runner.count.jsonl` beside the order file. Should a
  line of it be unreadable, the tool takes only small reads until the file is
  mended or removed. The count goes by the section's name, so renaming a tool
  starts it at zero.
- `none` alone means this profile has no outside tool. No file means nobody
  asked yet.
- A file with an unknown key, a stray line or the older format is ignored whole,
  with the reason printed: a mistyped `folders` must not open a company account
  to every project. Until it is mended, `company-account-guard.py` denies Codex
  and every Claude account but the session's own.
- The `[codex]` estimates are the highest seen for `default` and `strong` over
  187 `codex exec` runs on a team plan (2026-12); `mechanical` had 3 runs and is
  a guess. Those for `[company-claude]` are not measured at all: they allow about
  ten `default` jobs in five hours. The two limits are starting values, not
  measurements. Another plan needs its own figures.

### When quota runs out

- A tool reports its limit reached → `subagent-runner.sh exhausted <name>`, with
  `--until <epoch>` when it names the reset; without, it is left out for five
  hours. Then `pick` again, and name the switch in the report.
- A writer cut off midway leaves a half-made change. Read `git diff` first, then
  brief the successor on what stands and what is left. Do not start it over.
- One heavy job can burn a window at once. Split it, send the parts one after
  another, and `pick` before each.
- A poor answer is not a spent quota: that follows the escalation ladder below.
- Not logged in, or the CLI fails to start: treat it as spent, and say which.

### When the Agent tool is right anyway

A task that needs this conversation's live context or Claude-only tooling. The
brief then carries the line `runner-exempt: <reason>`, because
`hooks/runner-first-guard.py` denies a built-in subagent while an outside tool
could take the job. A `fork`, an `isolation: "worktree"` spawn and the
`web-fetch` agent pass without it. The guard does not see agents started by the
Workflow tool, and takes the exemption at its word.

### A second Claude account as a reader

`[company-claude]` above is that case; its config root is in the machine's
`~/.skadi/install/roots.tsv`. Keep every flag, with `-p` first, where `/este`
looks for it: `--tools` leaves no way to write, and
`--setting-sources ""` keeps out the user and project settings, whose hooks
could write elsewhere or drain this repo's handoff channel.
`--strict-mcp-config` keeps out the MCP servers. The worker so started has no
shell and loads no `CLAUDE.md`, so put the diff and the rules to weigh it by in
the brief.

`--settings` hands back the one part of the settings the account's owner needs:
the profile's `settings.overlay.json` (README), here its usage telemetry. The
overlay's hooks run in the worker too, so keep out of it any hook that writes to
the tree or reads a handoff channel. Leave the flag out where the profile has no
overlay. Do not use `--safe-mode` in place of these two flags: measured on
Claude Code 2.1.357, it still sends the token counts but skips
`otelHeadersHelper`, so they go out with no credential.

## The dispatch triad — every delegation prompt carries all three

1. **Goal and why.** What to produce and why it matters — the subagent has not
   seen this conversation. Hand the text directly; never point it at a plan
   file or memory entry to "find its piece".
2. **Acceptance.** Observable outcomes that mark success — checkable, not
   vague. "Returns the list of files where X is defined, with line numbers",
   not "investigate X".
3. **Report format.** What shape the answer takes, and a size cap.

Templates for the five common shapes: `dispatch-templates.md`.

## Report contract

- Subagents return **conclusions plus `file:line` references** — never file
  dumps, never transcripts of what they read.
- A long artifact (a report, a generated file, a big diff) lands **on disk**;
  the reply carries its path and a three-line summary.
- A subagent that is blocked says so and names what it lacks. Answer plainly
  and re-dispatch — do not retry the same prompt at the same model and expect
  a different result.

## One writer per seam

Two implementation subagents on overlapping files race, and the merge is yours
to untangle. Read-only investigations parallelize freely; when uncertain
whether two tasks touch the same seam, dispatch them serially.

## Separate concern, separate review

Work discovered mid-flight — a dead-code chain stumbled on while wiring a
feature, a stray lint fix, an unrelated tidy — is not always safe to fold into
the branch in hand, even when nothing races the same file. The test is not
*"could this run in parallel"* but *"would this want separate review"*: if the
discovered work carries a different commit verb (`chore:` against `feat:`) and
a reviewer could approve it without understanding the task at hand, stand it
up on its own worktree, its own branch, its own PR/MR — folded into the
feature diff, a thirty-second approval becomes a hunt through unrelated
changes, and that tax lands on the human, not the machine.

Small work that is genuinely entangled with the change in hand — a refactor's
own cleanup, a rename it forces — stays as a separate commit on the same
branch; the rule guards against mixing *concerns*, not against tidying what
the current change itself disturbed. `isolation: "worktree"` on the Agent tool
makes the separate-branch path cheap when the discovered work is also
delegable; a plain `git worktree add` covers the case where it is not.

## Escalation ladder

| Situation | Action |
|---|---|
| Mechanical-tier agent fails once, with a sound brief | Re-dispatch at the default-worker tier. Do not iterate prompts at the mechanical tier. |
| Default-worker agent fails twice on the *same* subtask | Re-dispatch at the strong-judgment tier (or the session tier if higher), **carrying the full failure trail** — both attempts, their errors, what was already ruled out. |
| A hard subtask is solved and the same pattern repeats elsewhere | Push the solved pattern *down*: batch-apply at the mechanical/default-worker tier with the worked example in the prompt. |
| Two full rounds at the top available tier fail | Stop. Report the failure trail to the user; do not burn a third round. |

"Fails" means: wrong result, or blocked for reasons a better model would
resolve — *with the brief itself sound*. A flawed brief (missing information,
a wrong search pattern, an unstated constraint) is not a model failure: mend
the brief and re-dispatch at the **same** tier. Escalation fixes thin
capability, not bad instructions (`judgment.md` §2's negative example).

## Verification — the author never grades itself

- Acceptance is judged by a **fresh-context agent** that did not produce the
  work, or by a mechanical check (tests, a real run) that cannot flatter.
- Files written → a read-back: the verifier opens the files and confirms
  content matches the acceptance, not just that paths exist.
- Code changed → tests or a real run, per CLAUDE.md's *Implementation Loop*
  (fresh, same-turn).
- High-risk judgment calls (destructive actions, security-relevant findings,
  "is this bug real?") → a **second opinion**: an independent agent prompted
  to *refute* the conclusion. Two independent confirmations beat one confident
  author.
- When the main session did the work itself, the same rule holds: the
  Compliance Review (CLAUDE.md) is that fresh pair of eyes.

**Evidence (2026-12-03, a web front-end project).** A filter bar was changed
to send on every change. For a custom range built from two date pickers, the
session recommended a rule — send only once both dates have changed — and the
user approved it. Three new tests went red then green; `tsc`, two repo lints
and the full suite (1,687 tests) passed. A fresh read-only reviewer, briefed on
that rule alone, returned `Compliance Review: FAIL` with two findings the green
run could not see:

- Only the period control held sends back. Changing any other filter still
  sent the pending range, so the bar showed one range and sent another.
- MUI X DatePicker 5.0.20 fires no `onChange` when an ordinary pick lands on
  the day already held (`usePickerState.js:59` in the library). After choosing
  Custom the end date is already today, so the common "start..today" range
  could not be sent by picking dates. The tests could not show it: they
  replaced the pickers with plain `<input>`s, whose change event always
  changes the value. This claim comes from reading the library source; no
  live run has shown it (see the outcome below).

Nothing was reported done or committed. What the case shows, and what it does
not:

- A green suite flattered here, because a test double stood in for the real
  component; the fresh reviewer, reading the library's source, did not.
- The reviewer ran on the author's own model (`claude-sonnet-5-5`, read from
  its transcript). No stronger tier was seen in the catch: the transcript
  lists an advisor tool bound to a stronger model, but no call to it. The
  brief named the one rule, its file and function, seven cases to trace, and
  the open question with a pointer to the library's source; it left out the
  author's reasoning.
- That open question took one file read to settle. The library source had not
  been read when the rule was recommended, so the approval rested on an
  unchecked premise.
- One case, not a rate: of six reviews in that session this was the only FAIL;
  the other five passed with minor notes.

**Outcome of the same case.** The user dropped the second rule on the author's
recommendation and chose a simpler one: choosing Custom alone sends nothing;
after that every valid change to a date is sent at once, so what the bar shows
is what the next send carries. The other option offered, a debounce of about
800 ms, was not chosen. The change was written test-first: two tests failed on
the old code and passed after it, and the dropped rule's state and three tests
were removed. A second fresh read-only review of the simplified code returned
`Compliance Review: PASS`, again on the author's own model. It left three small
debts, kept as known exceptions, and one comment nit, which was fixed. The
change was committed and pushed, and CI passed on the test, test-server and
pins jobs (a `build` job showed as skipped; the cause was not looked into).

A live check on a temporary local filter bar (reverted, nothing committed from
it) showed that choosing Custom sent no request and that picking a start date
sent exactly one. Picking today as the end date sent nothing, but that cannot
be told apart from the author's own guard against re-sending an identical
payload. So the claim above, that the picker fires no change for the day it
already holds, still rests on the source reading and not on an observation.
