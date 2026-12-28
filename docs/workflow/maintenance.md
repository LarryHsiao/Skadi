# Maintenance — Keeping This Config Healthy

> Read before changing skadi's rules, and after any session that learned a
> lesson worth keeping. The audience is every future session, whatever its
> model tier.

## Edit covenant — who may change what

| Target | May a session change it? |
|---|---|
| Memory files (`memory/` in a project's auto-memory) | Freely — that is what memory is for. |
| `docs/workflow/*`, `docs/style/*`, `docs/tools/*` | Propose the edit and wait for the user's word (CLAUDE.md's *Free-Form Gate*). Wording fixes and factual corrections are still proposals. |
| Skills (`skills/*/SKILL.md`) | Propose + word. Never edit the copies under `~/.claude*` — repo first, then `/install`. |
| `CLAUDE.md`, `settings.json`, `hooks/*` | Propose + word, and name the blast radius: these load into (or gate) every session on every machine. |
| Live copies under `~/.claude*/` | Never. They are overwritten on the next install sweep. The repo is the source of truth. |

## Lesson write-back

- A lesson learned mid-session lands first as a **memory entry** (`feedback`
  or `project` type, per the memory format in the system prompt) — cheap,
  immediate, no approval needed.
- A lesson **graduates** into a doc or CLAUDE.md when it has earned it: it
  corrected the same mistake twice, or it applies beyond the project where it
  was learned. Graduation is a proposal (edit covenant above). After
  graduation, shrink the memory to a pointer.
- A lesson goes to the file that owns its concern — a style rule to
  `docs/style/`, a delegation rule to `docs/workflow/delegation.md` — not as
  a one-off exception threaded into a skill's prose. The container is the
  point (`docs/style/universal.md`).

## Escalation ladder — memory, doc, skill, hook

*Lesson write-back* above covers the first climb, memory into a doc. Past that
lie two more rungs, and each buys reliability in a different currency.

| Rung | Who triggers it | What it costs |
|---|---|---|
| Memory entry | this project, this machine | nothing |
| `docs/workflow/*.md` | the model, on recognising the activity — a **soft** trigger | attention, when read |
| `skills/*/SKILL.md` | the user, by typing `/name` | nothing until invoked |
| `hooks/*.sh` | nobody — it fires on its own | tokens on **every** prompt |

**Doc → skill: does the rule still apply when nobody invokes it?** A doc
constrains an activity you were already doing; a skill *is* the doing. Climb
when the guidance carries an ordered procedure, drives tools or hooks, or must
be startable by name mid-session.

- *Climb:* `/board` — the content is "run these hooks in this order, print the
  URL". The steps are the substance, and prose cannot execute them.
- *Stay:* `outline-review-doc.md` — constraints on a document the user already
  asked for. A skill would add an invocation to remember, and the constraints
  must hold on the turns nobody remembers it.

**Skill or doc → hook: is it missed in practice, and missed silently?**
Promote on evidence, never on anticipation — a `/este` rubric row low across
several consecutive runs, or the same omission recurring. A hook is the only
rung that fires unbidden, and the only one charged whether or not the activity
occurs. Reach for a *blocking* hook when the harm is irreversible
(`dir-guard.sh`), a *reminding* one when the failure is an omission.

- *Climb:* `compliance-review-reminder.sh` — owed on every task-closing turn,
  with no prose-detectable "about to claim done" signal, and the miss left no
  trace. Its shape is defended under *Why the reminder hooks are shaped as they
  are* below.
- *Stay:* a clause covering a rare branch. Charged per prompt, collected once a
  month — it belongs in the CLAUDE.md section, charged once per session.

**Descent: remove it and watch the row.** No rung is permanent. The test that
promoted a rule, read backwards, demotes it: take it out, watch its `/este` row
across several runs, restore it if the row falls. Nothing here has been demoted
yet — this records the method, not a pending case.

- *Demote:* a hook whose rule the config keeps without it, measured that way.
- *Do not:* demote because no incident has occurred under the guard. Absence of
  failure while guarded is not evidence the guard is idle.

`/este` is the evidence for both directions, but it reaches only rules bearing
a `pulse-rubric.json` row. For one that does not, the evidence is a counted
recurrence in transcripts — name how many and over what span, rather than
climbing on a feeling.

**A hook may count before it guards.** When a guard is wanted but the evidence
above is not there yet, a hook that only records misses gathers it at no cost
to the session. `register-scan.py` is the case: the Register rule "describe the
thing, not the person" had just been written, with no recorded miss, when the
hook was asked for. It is a Stop hook that logs each listed word to
`~/.skadi/register_log` and does nothing else: no output, so no tokens, and
exit 0 always, so a false hit such as "the function should have a test" cannot
interrupt a reply. Read the snippets in that log before promoting it to a
blocking hook; the raw count overstates. The log is append-only and safe to
delete. Its word list mirrors the Register bullet in
`output-styles/tolkien-narrator.md`; change both together.

**`register-check.py` guards without that evidence, knowingly.** It applies the
same word list to a body the posting hooks are about to send (`mithrandir-*-comment`, `mithrandir-gitlab-reply`,
`council-*-comment`, `*-comment-edit`, `forge-*`, `narvi-*-reply`) and refuses
the post on a hit. The ladder asks for recorded misses first and there were
none; the owner asked for the guard anyway, because a post is read by other
people and cannot be unsaid, and a refusal costs one rewording before anything
is sent. It has no override: a quoted word goes in quotation marks or a code
span, anything else is reworded. `hooks/register-check-wiring.test.sh` fails
when a poster sends a body unchecked; a poster that reads its body some new way
must be named in that test. `scribe.sh` and `gh`/`glab` commands typed outside
these hooks are not covered.

## Compaction thresholds

The always-loaded set is CLAUDE.md plus the `@`-loaded style docs. Mind the
trap on any extraction: only `@docs/...` references auto-load — moving content
to a plain path silently removes it from every session's context. Move only
what is genuinely read-on-demand.

- **Prune on evidence, not on a character count.** The risk guarded against is
  degradation mode 1 — rules accreting until sessions skim them. That is an
  *attention* cost, not a token one, and `/este` measures it directly. Prune
  when its structural rows (`verify.test`, `verify.lint`) fall across several
  consecutive runs while the always-loaded weight rose. Absent that signal, a
  file that grew is not by itself a problem.
  - Measured 2026-08-26 over 22 pulse runs since 2026-07-09: weight went
    29,008 → 43,196 while overall adherence rose 52% → 73% (r = +0.70). Read
    that as *the predicted harm did not appear*, *not* as *growth helps* — the
    rubric's own denominator was mended three times in that window, and its
    criterion says plainly that such mending lifts a rate with no change in
    conduct. Re-run this correlation before leaning on it; it is a dated claim.
  - Since 2026-12-01 each pulse run records the weight itself in
    `~/.skadi/pulse/history.jsonl` — `weight.alwaysLoaded` for this set, and
    `weight.reminders` for what the `*-reminder.sh` hooks add to each prompt —
    and the dashboard prints both beneath the headline with the change since
    the first run that recorded them. Read the series from there rather than
    rebuilding it from git. First recorded: 74,451 characters always-loaded,
    past the smell test below, and about 4,845 per prompt in reminders.
- **~45,000 characters is a smell test, not a limit.** Past it, read the file
  and ask which rules have stopped earning their weight. The previous ~35,000
  was not derived from anything: it was the size on the day it was written
  (2026-07-08, actual 35,532) — a status quo dressed as a budget. Do not treat
  this number better than its predecessor deserved. If it is ever hit,
  re-measure rather than obey.
- **A single doc past ~200 lines** gets a table of contents or a split —
  whichever keeps a cold read under one screen of scanning.
- **One in, one out (soft).** When adding a rule to an always-loaded file,
  look for a rule the new one obsoletes or a section that can defer to a hook
  or referenced doc. Keep this for the discipline, not the arithmetic: it
  forces a measurement, and measuring is what catches an estimate that was
  wrong — a pruning pass on 2026-08-26 predicted 1,600 characters saved and
  delivered 371, because it sized the section rather than the duplicated part
  inside it. Size what will actually be deleted.
- **In a skadi-rooted session the always-loaded set is charged twice** — once
  as global instructions from the installed root, once as project instructions
  from the repo, the same but for rewritten paths. Any weight measured here is doubled in
  exactly the sessions that edit these rules. The remedy is not obvious (the
  repo copy is the install source), so this is recorded rather than solved.

## Authoring standard — writing for every future reader

- **Concrete and executable.** A rule states signals, an action, and where it
  applies. "Be careful with X" is not a rule; "before X, check Y; if Z, stop
  and ask" is.
- **Example-bearing.** Judgment-shaped rules carry one positive and one
  negative example (`judgment.md` is the pattern).
- **Sonnet-runnable.** If following the rule requires the judgment of a
  stronger model, the rule is not finished — decompose it until the steps are
  mechanical, or name plainly where judgment is required and what to do then
  (escalate, second opinion, ask — `judgment.md` §5).
- **Plain voice in machine-facing docs.** The Tolkien cadence belongs to chat;
  these files are read by models under token pressure.
- **Heading case follows the doc family.** Match the file you stand in, not the
  last doc you read; never mix both cases inside one file.
  - A name keeps its own casing wherever it falls in a heading, and outranks
    both cases: `# jq`, `# iOS Simulator`, `Text Overflow in CSS`,
    `Initializing useState with a Typed Empty Container`.
  - H1 titles are Title Case in every doc.
  - `docs/style/*` — `##` headings are Title Case: principal words capped,
    articles and short prepositions and conjunctions lowercase (`Domain Objects
    as Abstractions`), both halves of a hyphenated compound capped
    (`Main-Thread Discipline`).
  - `docs/workflow/*` and `docs/tools/*` — `##` headings are sentence case
    (`When to delegate — and when not`, `Debugging line separators`).
  - Standing exemptions, each for its own reason: `docs/style/dart-official.md`
    mirrors Effective Dart's upstream section names. `previews.md` runs Title
    Case and its section names are cited by prose elsewhere
    (`skills/galadriel/SKILL.md` names *Visual Review*), so retitling would mean
    chasing citations.
- **When a hook enforces a behavior, prose defers to the hook.** State only
  what the hook does not carry, and name the hook (the Grammar Check section
  is the pattern).

## Skill composition frontmatter

Each `SKILL.md` declares where it stands and what it relates to, in two
one-line frontmatter keys:

```
stage: forge
composes: commit:dispatch, mithrandir:companion+mend|weighed again
```

- `stage` is a lane id: `vigil`, `intake`, `plan`, `forge`, `weigh`, `merge`,
  `watch`, or `desk`. Every skill has one.
- `composes` lists the skills this one relates to, in order. An entry is
  `<skill>:<kind>`, then an optional `+mend` (the one red review cycle) and an
  optional `|<label>` (no commas — the line is parsed per comma).
  - `dispatch` — this skill calls the other.
  - `companion` — this skill names the other without calling it.
- The skill's own body must name every skill it declares, as `/name` or in bold
  as `**Name**`. A declared edge the prose never mentions is drift, and the lint
  refuses it.
- The `+mend` edges, taken together, must form one closed ring (today
  `mithrandir → moria → durin → narvi → mithrandir`); the lint refuses a lone or
  split set.
- A skill's key is its directory name, not its frontmatter `name:` — `reset`
  carries `name: git-reset`.

Three things read these keys, and nothing else keeps an edge list:

- `hooks/skill_edges.py` — the reader and the lint. Run it with no arguments to
  check the tree; it prints one sentence per problem and exits 1 on any.
- `hooks/fellowship_graph.py` — writes the Mermaid graph and the standalone-skill
  lists into `handbook/skill-fellowship.html`. After changing any `stage` or
  `composes`, run it, then commit the regenerated page; `--check` exits 1 when
  the page is out of step, and `hooks/test_fellowship_graph.py` fails on the same.
- `hooks/skills-cheatsheet-render.py` — the Composes and Used by rows on each
  cheatsheet card, rebuilt on every `/board refresh`.

## When a skill is created or changed

A skill appears in three places besides its own `SKILL.md`. Settle each in the
same change.

- **Handbook** — chapter VI (`handbook/skill-fellowship.html`) places every
  skill in a lane. Run `hooks/fellowship_graph.py` and commit the regenerated
  page; that covers the graph and the standalone lists. A skill whose behavior changed also
  needs its prose in the handbook read and amended by hand; no lint reads that prose.
  A new skill needs its `stage` and `composes` keys first (see above).
  `hooks/handbook_skills.py` fails when a skill is named on no handbook page, or
  a page names a `/name` that is no skill. When the handbook mentions a built-in
  command, add it to the `NOT_SKILLS` set in that file. `hooks/test_handbook_skills.py`
  runs the lint.
- **README** — the *What's Inside* table names `skills/` as one row and points
  to the handbook chapters, so a single skill needs no row. Edit the README only
  when a sentence there names the skill or states what it does.
- **Skill sheet** — chapter III's cheatsheet cards are rebuilt by
  `hooks/skills-cheatsheet-render.py` on every `/board refresh`. Give the
  `SKILL.md` frontmatter a `description` that reads true; the card is drawn from it.

Then run `/install`, as for any change to the live config.

## When a script under `hooks/` is added, renamed, or removed

Handbook chapter IX (`handbook/hooks.html`) lists every script under `hooks/`
except the tests. Settle its row in the same change.

- **Where** — a new script gets a row in the section it serves, or joins the row
  of its family (`earendil`, `earendil_ios`).
- **Name** — the file name without its extension, spelled as the file is:
  `skill_edges`, not `skill-edges`. A mention in a row's prose does not count.
- **Purpose** — one sentence, taken from the script's own header.

Then run `python3 hooks/test_handbook_hooks.py`. It runs the lint,
`hooks/handbook_hooks.py`, which fails when a script is not listed or a listed
name is no file. The repo has no CI, so nothing runs it for you.

## Handbook figures

`previews/ithildin-report-top.png` and `previews/ithildin-report-docked.png` are
static screenshots of a sample `/ithildin` report, shown in handbook chapter VI.
Nothing regenerates them. Retake both when the report's look changes — its
layout, the badges, the player.

To retake them:

1. Render a sample report with `hooks/ithildin-report.py <manifest.json>`: six
   acceptance criteria with real screenshots, a recording, and one criterion
   with verdict `fail`. The manifest fields are in the hook's docstring.
2. Capture the top of the page in a headless Chrome sized 1280 × 800. Capture
   the second picture after a *real* scroll to the second criterion. A one-shot
   `feanor-shot.sh` does not deliver the scroll events the docking script waits
   for, so the player never docks; use a browser session that can scroll, and
   capture with the DevTools protocol's `Page.captureScreenshot`. Do not stage
   the docked state with forced classes — the picture should be the page itself.
3. Save both as lossless PNGs under `previews/`, optimised with
   `magick in.png -strip -define png:compression-level=9 out.png` (about
   150–200 KB each).

`hooks/board-server.test.sh` checks both files are served as images under
`/previews/`. The figure sits outside chapter VI's generated regions, so
`fellowship_graph.py --check` is unaffected by it.

## Known degradation modes — and their preventions

1. **Rule accretion.** Every incident adds a rule; the always-loaded weight
   bloats until sessions start skimming. *Prevention:* the compaction
   thresholds above, applied on sight, not on schedule.
2. **Dual codebooks drifting.** CLAUDE.md sections, these docs, and plugin
   skills (superpowers) each speak to the same gates and slowly diverge.
   *Prevention:* CLAUDE.md carries the precedence line; every rule lives in
   exactly one home, and other surfaces point to it.
3. **Prose and hooks drifting apart.** A section describes a behavior; the
   hook that enforces it changes; the section now lies. *Prevention:* the
   defer-to-hook rule above — the less the prose repeats the hook, the less
   there is to drift.
4. **Stale rosters and tool names.** Model names, flags, and skill names rot
   silently. *Prevention:* date-stamp roster-like content (see
   `delegation.md`) and verify before relying on any dated claim.
5. **Ritual compliance.** Gauges, acceptances, and reviews get rendered pro
   forma — present in form, empty in substance. *Prevention:* an acceptance
   line must be a checkable outcome with same-turn evidence; a review must
   name file:line or say PASS. Anything that cannot fail is not a check —
   delete it or sharpen it.

## Why the reminder hooks are shaped as they are

`gate-reminder.sh` and `compliance-review-reminder.sh` both re-inject their
gate's trigger into *every* user prompt. Their specifications live in
CLAUDE.md; this is the reasoning behind their shape, kept here so the
always-loaded file carries the rule and not its defence.

- **Why every turn, not only closing ones.** A hook can detect *about to
  mutate* from a tool call, but not *about to claim done* from prose. There is
  no reliable signal for the second, so the always-inject pattern is the one
  that has held. It pays context on every turn to avoid missing the turn that
  matters.
- **Why the review reminder names the agent dispatch.** `pulse-rubric.json`'s
  `rule.compliance-review` credits a segment only when a reviewer ran within
  it — a subagent briefed for a read-only review, or one handed to the
  profile's runner — and never on the verdict line alone. A reminder nudging
  toward the literal marker alone would teach it to be typed unearned —
  corrupting the very measure it exists to protect. A reminder must never make
  the metric easier to satisfy than the behaviour it stands for.
- **Cost, when trimming.** These two hooks are charged per prompt, not per
  task. A clause covering a rare branch does not belong in them; put it in the
  CLAUDE.md section instead, which is charged once per session.
- **`orthanc-copy-reminder.sh` joined the family after a doc-only rule was
  missed twice.** The Copyable Blocks rule named only "shell or code" blocks,
  so a release note (prose) slipped past it, and no hook re-injected it. The
  trigger now reads "any block the user will paste somewhere else", and the
  hook restates it each turn. The next rung, `orthanc-copy-scan.py`, is a Stop
  hook that blocks a reply whose shell or markdown fence lacks a working
  marker; it was added once the user reported the marker missing again. It
  still misfires on a shell fence shown only to be read, an accepted cost of
  one marker line. Untagged fences are exempt because the gate and Done blocks
  use them. It is registered for Claude only; Codex's adapter handling of a
  block decision is unverified.
- **`ticket-link-reminder.sh` followed the same path.** *Links in Chat*'s
  ticket-key rule lived in CLAUDE.md alone and drew no per-turn nudge, so it
  could lapse like the Orthanc rule did. The hook only reminds; the URL is
  still resolved from `tracker_routing.md` and `secret.sh`, so no host is
  written into it.
