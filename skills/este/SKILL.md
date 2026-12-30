---
name: este
description: Use when the user runs /este. Computes the adherence pulse — a marker-based, per-item scorecard (with confidence tiers) of how faithfully the skadi config's rules and skills are followed across all config roots — appends the run to history, renders a Henneth dashboard, and prints its URL. Read-only over transcripts; never writes to a tracker or repo. Runs on demand; wrap in /loop or cron for a standing cadence.
purpose: Computes an adherence pulse scoring how faithfully the skadi config's rules and skills are kept.
user_invocable: true
stage: watch
composes: henneth:dispatch
---

# Estë — The Adherence Pulse

Estë, the Vala of healing and rest, measures the health of the work: how
faithfully the config's rules and skills are kept. One run scans every config
root's transcripts, scores each rubric item, and lays a dashboard in the Henneth
window.

## Run

First refresh the PR review counts, then scan:

    python3 ~/.claude/hooks/pr-review-collect.py
    python3 ~/.claude/hooks/pulse-scan.py

The collector reads the PRs Skadi opened (`~/.skadi/pulse/pr-registry.jsonl`,
written by the forge hooks) through `gh` / `glab`, and asks a model to group the
findings of each newly merged PR — one `claude -p --model sonnet` call per PR
that needs it, never again once grouped. It writes `~/.skadi/pulse/pr-review.json`,
which the scan draws as the page's *Skadi PR reviews* panel. If the collector
fails, run the scan anyway and name the failure: the panel then shows the last
file it wrote, or its empty state.

This walks Claude `projects/**/*.jsonl` and Codex `sessions/**/*.jsonl` beneath
the default, personal, and work config roots (read-only), appends a line to
`~/.skadi/pulse/history.jsonl`,
writes the board channel `~/.skadi/board/pulse.json`, and renders
`~/.skadi/henneth/adherence-pulse.html`. It prints the headline overall.

Then ensure the Henneth window is up (boot it with `/henneth` if not) and surface
the dashboard URL inline — the page follows the folder, so the pulse appears on its
own once rendered.

## Notes

- **Read-only.** The pulse reads transcripts; it never writes to a tracker or repo.
- **Markers only.** The first cut scores machine-checkable signals — per-skill
  completion and grammar rate. Two rule items (commit-footer, PR assignee) are
  defined but marked `pending` until their git/forge probes are built.
- **Subagent-backed rows under-report in Codex.** Claude exposes child
  transcripts beside the parent session; Codex rollouts do not currently expose
  the same parent-to-child path to this scanner. Separately, a skill that posts
  its verdict only in a tracker — `/council`'s `[COUNSEL]`, `/celebrimbor`'s
  `[GWAITH]` — leaves no marker in the main transcript, so those rows also read
  low. These are known limitations, not failures of the skills.
- **Only a segment that authored something owes a review.** `_owes_review`
  bills a segment when it carries an Edit/Write outside the scratch roots or
  a `sed -i`, and excludes
  one whose whole mutation was `git commit`, `mkdir`, `install.sh`, or a
  build log piped through `tee` — such a segment changed no file the review
  could read, and its diff, where one exists, belongs to work weighed in an
  earlier segment. Before this, 163 such segments sat in the denominator —
  30% of it, complying 1% of the time — so the row was largely scoring the
  config for not reviewing commits and directories. **Read the resulting jump
  (11% → 15%) as a mended denominator, not as improved conduct:** the
  correction removes a nearly all-failing population, so it flatters the
  number without any change in behaviour. It errs the other way too — a
  segment that authored only through a shell redirect, or removed a tracked
  file with `rm` or `git mv`, is excluded though it arguably owed a review.
  Since 2026-11-26 an Edit/Write whose path lies under a scratch root — the
  scratchpad, a Henneth preview, Claude's auto-memory — does not count
  either: none of it reaches a diff, and 109 such segments had sat in the
  denominator, 94 of them scored as misses, with 49 more among the waivers.
  Read that move (about 62% → 78%) the same way.
  The same predicate governs the row's `SKIPPED` count and `review.verdict`'s
  `unreviewed` count, so all three describe one population.
- **A rendered verdict closes the task segment.** Waiting only for a
  read-only lull merged two tasks run back to back, and that merge did not
  merely under-bill — it inverted the reading: the first task's marker no
  longer followed the segment's last edit, so a properly reviewed task
  scored a miss, while the unreviewed task after it hid inside the same
  segment and was never billed at all. 58 of the 390 segments owing a review
  sat in that state — as many as the fold credited in total, its complied
  count being 58 as well.
  Closing on the verdict credits the first and exposes the second, and it is
  the *stricter* rule — a marker rendered mid-task now closes there, so the
  edits after it open a fresh segment owing a verdict of its own, where
  before one marker could cover any length of later work. It is not
  circular: over half the segments carry no marker at all and are closed by
  the lull rule as before, and the reviewer requirement still
  refuses a marker typed unearned. **This moved the rate 15% → 24% with no
  change in conduct** — the third mending of this row's arithmetic in one
  day, and like the others a truer denominator rather than improvement.
- **Compliance Review bills per task segment, not per prompt turn.**
  `rule.compliance-review` folds consecutive mutating runs (the user steering
  between edits) plus their read-only wind-down into one segment — CLAUDE.md
  owes the review once per task, "before the done report", not after every
  turn that touched a file. Known trade-off: two tasks back-to-back with no
  read-only run between them merge and bill once. A `since` date on the
  rubric entry drops runs from before the rule existed. A segment closing with
  an explicit `Compliance Review: SKIPPED (reason: …)` is excluded from both
  sides — a reasoned waiver is no silent omission — and its count stands beneath
  the row, so the exclusion is named rather than hidden.
- **Compliance Review asks whether a review was done.** A segment complies
  when a reviewer started within it: a subagent that filed its own
  `Compliance Review: PASS|FAIL`, or one briefed for a read-only review (the
  brief names both *read-only* and *review* or *audit*) that reported back —
  or a review the main thread handed to the profile's external runner
  (`codex exec` or `claude -p`) that came back clean (`_segment_reviewed`). Neither the verdict line's
  format nor the main thread's closing marker is weighed: until 2026-11-26
  the row required both, and 144 segments whose reviewer reported
  `VERDICT: PASS` or `PASS 1 — SPEC COMPLIANCE` scored a miss for the format
  alone. **Read the jump (18% → about 62%) as a changed question, not
  changed conduct.** A closing marker with no reviewer behind it still earns
  nothing, nor does a bare `Agent` call: an unrelated Explore search once
  satisfied that, and one credited segment in five sat in a session with no
  review at all. The window runs from the segment's first turn to its last;
  the reviewer is recognised by its brief's wording, one more reason the row
  stays heuristic. bug-gate keeps the stricter test — a PASS marker backed by
  a reviewer's own filed line (`_segment_closes_pass`) — since a completion
  claims more than a review done.
- **`review.verdict` traces the FINAL result, not the reviewer's first draft.**
  Where `rule.compliance-review` asks whether the review was performed at all,
  this row asks how sound the work that shipped actually was: the rate is
  (PASS, or FAIL judged mended) over every Compliance Review agent dispatched.
  The verdict is still read from the reviewer's own transcript
  (`<session>/subagents/agent-*.jsonl`), never the thread's closing line — the
  thread never writes FAIL, since CLAUDE.md's order is review, then mend the
  findings, then report, so scoring that line would ask the summarizer to
  grade itself and could only ever read 100%. But a raw FAIL is not the same
  question as a *sound outcome*: a finding that gets fixed before the report
  is the review doing its job, not a miss against it. So a FAIL folds back in
  as compliant once a mend-judge — reading the reviewer's own findings beside
  what the segment did afterward, cached in `mend-verdicts.json` — calls it
  `mended`; one it calls `unmended`, or one it could not reach at all, stays a
  miss. `review.recovered` isolates that FAIL population on its own and names
  the recovery rate this row folds in but does not show by itself. A mutating
  segment that closed with no review behind it is neither credited nor
  penalized: a review never run is no verdict on the work. That excluded
  population is reported beneath the row rather than hidden, split into
  silent and explicitly `SKIPPED` — counted per segment, where the rate itself
  counts reviews, since one task may draw several audits or none. Three
  approximations hold it in the heuristic tier: the segment fold behind that
  excluded count, `byModel` attributing a review to the model that authored
  the *session* under review rather than the run, and the mend-judge's own
  call on whether a FAIL's findings were actually addressed.
- **`review.recovered` is the FAIL-only twin: of the reviews that misfired, how
  many were caught and fixed?** review.verdict's final-result framing means a
  low number there does not, by itself, distinguish "reviews are working —
  findings get fixed" from "findings are shipping unfixed." This row answers
  that directly: applied is every FAIL located inside a task segment (one
  outside any segment — a review dispatched during a purely read-only run,
  before any edit exists to mend — has nothing to show a mend in, and is
  absent rather than guessed at); complied is the ones the same mend-judge
  calls `mended`. A FAIL the judge could not reach is excluded from both sides
  and named beneath the row as `unjudged`, the same discipline as
  `plan.accepted`'s abandoned count. Heuristic tier for the same reason
  `plan.accepted` and `plan.bug-reported` are: the call is a model's judgment,
  cached per review so a closed transcript is never re-judged.
- **`review.second` asks whether a FAIL got its second review.** CLAUDE.md owes
  one mend and one second review to a Blocker. Applied is each task segment in
  which a review filed FAIL; complied is those where another round began after
  the mend, whatever that round found.
  - Reviews with no edit between them are one round (`_review_rounds`), so a
    spec reviewer and a quality reviewer over one diff are not a second review.
  - A mend counts whoever wrote it: the session, a worker subagent, or the
    external runner.
  - A segment that closed on FAIL with no second round is counted beneath the
    row, not in it: it claimed no pass. Whether its checks were red is not
    read, so look at that count when it grows.
  - It reads low for a mend written by a shell redirect, a Blocker answered
    with evidence and no edit, or a question from the user before the mend,
    which splits the task in two. It reads high in a heavy task, where the next
    step's review looks like a second round, and where a runner job briefed
    from a file, or one that failed, stands between two reviewers of one diff.
    A runner's FAIL is not seen.
  - It starts at 2026-12-31. **Since the same rule, a reviewer files FAIL only
    for a Blocker, and a second review adds a second verdict**, so
    `review.verdict` and `review.recovered` can move with no change in conduct.
    Do not compare them across that date.
- **`plan.bug-reported` names each completion by its request, and its rate leans
  high.** The row asks whether a finished piece of work drew a bug report later in
  the same session, so a *high* rate is the good reading. Two things shape it.
  First, a task segment opens at its *mutating* run, and under the Free-Form Gate
  that is the run the user's assent begins — so a completion's own opening prompt
  is "proceed", which no judge can pin a later bug report to. The candidate list
  therefore describes each completion by the request standing before the gauge,
  which is what the gate proposed. Second, a report the judge calls a real bug but
  cannot pin to any candidate is dropped rather than guessed at, and the
  completion it silently described stays counted clean — so the rate reads high by
  up to the unattributed count, which stands beneath the row rather than hiding
  behind the ⓘ. Both approximations hold the row in the heuristic tier.
  - `byRounds` splits the same completions by review rounds: none, one, two or
    more. Read it as a comparison, not a cause: a second round follows a FAIL,
    and a heavy task is reviewed per step, so that work was harder to begin
    with. A cell under ten prints "thin" with its counts. Codex sessions are
    left out: their reviewers leave no transcript here.
- **`verify.test` and `verify.lint` ask how often the code, as produced,
  cleared the check on its first submission.** One task segment yields one
  verdict, taken from the *first* readable run of the suite or the linter in
  that segment. Only the first: the re-runs that follow a failure describe
  the repair, not the work, and folding them in would let one stubborn bug
  outvote a dozen clean segments. The verdict is the `tool_result`'s own
  error flag and nothing else — no output text is parsed, so no per-tool
  string pattern can silently rot.
- **The pipeline caveat is what governs these two rows' coverage.** A bare
  pipeline returns only its last stage's status: `flutter analyze 2>&1 | tail
  -6` hands back `tail`'s, and `tail` succeeds whatever the analyzer found.
  Measured raw, 99% of piped lint runs read clean against 77% of unpiped ones
  — a 22-point gap that is the pipe manufacturing passes, not the code being
  cleaner. Such a run is therefore *excluded* and counted beneath the row as
  `unmeasured`, never credited as a pass. `set -o pipefail` restores the
  check's own status, so a piped run carrying it is readable again — which is
  why CLAUDE.md now asks for that prefix, and why these rows' coverage grows
  as the habit takes hold. The `unmeasured` count doubles as a read on how
  widely that rule is being kept.
- **Both `verify.*` rows are `structural`, not `deterministic`.** The read
  itself is mechanical, but *which* runs are visible is not neutral: output
  is trimmed most often on the largest suites, so the measured population
  skews toward smaller, faster checks until pipefail closes the gap. An
  existence probe (`command -v golangci-lint`) is not a run and never counts;
  this repo's own `hooks/lint.sh` and `*.test.sh` gates are classified
  alongside the standard tools. `verify.lint` carries the thinnest
  denominator on the board — read its short-run movement with care.
- **A `PostToolUse` hook's own runs never entered either row, and still
  don't.** Both scorers walk `bash_commands` off assistant turns only
  (`pulse-scan.py:592`), and a hook fires outside that stream entirely —
  `read_turns` drops every record type but `user`/`assistant`
  (`pulse-scan.py:232`). So when `hooks/flutter-analyze.sh` (deleted
  2026-08-14) still ran `flutter analyze` and the whole `flutter test` suite
  silently after every `.dart` write, neither row ever saw it; and today's
  `hooks/eslint-check.sh`, which still lints every web edit automatically, is
  equally invisible. Removing the hook's analysis and test calls therefore
  changed nothing either row measured — what it changed is that the model
  itself now runs both, as CLAUDE.md's "Analysis and tests have named
  moments" names. Read these two rows' denominators growing since
  2026-08-14 as coverage of a discipline made explicit, not as a shift in
  conduct; the `since` gate on both entries stays at 2026-08-12 because the
  metric's *definition* never changed, only what it now has occasion to see.
  `verify.lint`'s `match` also gained `tsc` (anchored to an invocation, not a
  bare word, so a stray `grep tsc` mention can't fabricate a pass) and an
  `exclude` for `*.test.sh` — without it, running this repo's own
  `hooks/eslint-check.test.sh` registered as a lint pass off the bare word
  `eslint` in its filename, a false positive the same commit introduced by
  adding that file. `verify.test` needs no such exclude: a `*.test.sh` run is
  a genuine test run there.
- **First-shot rate measures the model, not a rule.** `model.first-shot` asks a
  different question from every other row: not "did the model keep the config's
  rule" but "how good is the model" — what fraction of task segments landed
  without the user coming back to correct it. Within a segment (the same task
  fold `rule.compliance-review` uses), a *rework* run is a mutating run after
  the first whose opening prompt reads as a correction (`rework` regex — "no,
  the arrow points left"; both English and Chinese cues). An *additive*
  follow-up ("also commit and push") is progress, not a miss, and does not
  count. A segment is first-shot when its rework count stays within
  `threshold` (default 0 — strict). Read the `byModel` split, not the overall
  rate: the point is comparing Opus / Sonnet / Fable. The tone regex is a
  keyword heuristic — a mixed-language or oddly-phrased correction can slip it,
  so the row reads slightly optimistic; it sits in the heuristic tier for that
  reason.
- **Each row is also cut by task size.** Beneath a row the page prints one cell
  per size — `minimum`, `medium`, `heavy`, and "no gauge" — as a rate with its
  counts (`bySize` in the row's JSON). `plan.accepted` files a gate under the
  tier its own gauge names. The segment rows (`rule.compliance-review`,
  `rule.worklog-sent`, `plan.bug-reported`, both `verify.*`) file a segment
  under the nearest gauge standing before it: its own opening run up to the first edit, then each
  earlier run back to and including the previous mutating one
  (`_opening_size`). "No gauge" therefore mixes three things the transcript
  cannot tell apart: a later step of a task gauged once at its start, a session
  that opted out of the gate, and work no gate preceded. The cut shows where a
  rate differs by size; it does not say why a segment bore no gauge.
  - The cells answer for the whole scan. No size × model, effort or window cell
    is tallied, so the line opens "By size, whole scan" when a chip is selected.
  - A cell under ten instances prints "thin" with its counts, the floor the
    model and effort chips keep.
  - A row with no gauged cell draws no size line: "no gauge" alone is the row's
    own figure under another name.
  - `review.verdict` and `review.recovered` carry no size cell: they are scored
    per reviewer transcript, not per segment.
  - On `rule.compliance-review` each cell also names how many segments of that
    size waived the review, because the rate leaves waivers out of both sides.
    Measured 2026-12-01: `minimum` 89% (67/75, 28 waived), `medium` 89% (90/101,
    7 waived), `heavy` 81% (17/21), no gauge 65% (86/132, 67 waived).
- **The waived count is split by the reason given.** Beneath
  `rule.compliance-review`'s waived count the page prints how the SKIPPED
  segments divide (`waivers` in the row's JSON): the reason line each gave is
  matched, in order, against the entry's `waiver_reasons` patterns in
  `pulse-rubric.json`; a reason no pattern names falls to "small code change"
  when the segment authored a code file and to "other" when it did not. The
  line then says how many waived segments authored a file that is neither prose
  nor data, and how many left no path to read (`sed -i`, a Codex patch).
  - The split is a keyword read of one line of prose. It shows what the waiver
    is being used for; it is no verdict on any single waiver.
  - "Mid-task step, review deferred" is not a waiver in CLAUDE.md's sense: it
    is a SKIPPED line written at a step report inside a multi-step task. A
    rendered SKIPPED also closes the segment, so such a task is scored as
    several segments.
  - Measured 2026-12-01, of 102 waivers: 56 doc / comment / wording, 14 data /
    config / version, 11 mid-task step, 7 small code change, 4 no net change,
    2 reviewed elsewhere, 8 other; 25 authored a code file.
- **`rule.worklog-sent` asks whether a reviewed task sent its worklog entry.**
  Applied is each task segment whose last rendered verdict is `PASS` or `FAIL`;
  complied is those that sent to `worklog-inbox` within the segment.
  - Only the confirmation line `handoff.sh` prints is read as a send. One whose
    output was silenced or went to the background reads as a miss.
  - A segment closed `SKIPPED` is counted beneath the row as sent or unsent.
    The unsent ones are no miss count: many closed a lookup, which owes nothing.
  - Work with no verdict line, such as a session that only deployed, is not
    seen. Neither is a Codex session: no hook asks Codex for an entry.
  - One late entry covering several tasks credits only the segment it was sent
    in, so the row reads low for a session that settles its worklog at the end.
  - It reads `pending` where `~/.skadi/worklog-repo.md` is absent or empty.
  - It counts and guards nothing. Read it before adding a Stop hook that blocks
    on a missing entry (`docs/workflow/maintenance.md`, *Escalation ladder*).
- **Each run records the config's own weight.** `history.jsonl` carries
  `weight.alwaysLoaded` — the characters of `CLAUDE.md` plus each `@docs/...`
  file it names, read from the heaviest config root — and `weight.reminders`,
  the characters the `*-reminder.sh` hooks wired under `UserPromptSubmit` add
  to each prompt. The page prints both beneath the headline, with the change
  since the first run that recorded a weight. This is the series
  `docs/workflow/maintenance.md`'s compaction rule reads.
  - The reminder count is taken by running each `*-reminder.sh` hook on an
    empty prompt. Only that name is run: the pollers wired beside them consume
    messages. It reads "not measured" when `settings.json` does not parse, when
    `bash` is absent, or when any hook times out or exits non-zero — the rest
    would be a partial sum — and the scan names the cause on stderr. A JSON
    reply counts only the string it carries as `additionalContext`. It is
    untested on Windows.
  - `worklog-reminder.sh` names the folder it runs in, so the count moves by a
    few characters with the root measured.
  - Runs recorded before 2026-12-01 carry no weight, and none was backfilled.
    First recorded: 74,451 always-loaded, about 4,845 per prompt.
- **Success/failure is one click away.** Every rubric item carries a plain-language
  `criterion` — what counts as a pass, what counts as a miss (✓ … · ✗ …). On the
  dashboard each row bears an ⓘ button; clicking it unfolds the criterion beneath
  the row, clicking again folds it. The text is the single source: it lives on the
  rubric entry, flows into the page's data, and reads the same as this skill's notes.
- **Honest tiers.** Each item carries a confidence tier, and the headline shows a
  figure per tier; a single cross-tier average is shown too, but always labelled as
  such and never standing alone.
- **Standing cadence.** The skill arms nothing. For a recurring pulse, wrap it:
  `/loop 6h /este`, or a cron.
- **Tests ride beside the hook** — `pulse-scan.test.sh` runs offline via injected
  fixture roots (`PULSE_ROOTS`).
