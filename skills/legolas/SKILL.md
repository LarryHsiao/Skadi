---
name: legolas
description: Use when the user runs /legolas [TICKET-ID] [--layer web,app], or asks what is still left to do on the ticket the current branch follows. Reads the Jira ticket, its parent, its children and siblings, every issue link, and the sections of the ticket's Outline PRD that hold open questions and acceptance criteria; Figma links are listed, never read. Reports what remains in six groups — ‼️ critical (priority Highest/High, holding up other open work, or a question awaiting the user), 🔓 newly unblocked since the last run, ✅ ready to take now, 🚫 blocked (and by what), ⬜ still open in the PRD (unsettled questions, acceptance criteria no ticket carries), and the count already done. Jira's Blocks links are hard edges; anything read from a Relates link, a comment or the PRD is marked inferred. With --layer, other layers' tickets appear only where they hold up yours. Read-only — never writes to the tracker or to Outline.
purpose: Reports what remains on a ticket and its family, and what to take first.
user_invocable: true
stage: plan
composes: mandos:companion
---

# Legolas — What Remains on the Road

Legolas saw riders on the plain long before anyone else could. This skill
stands on a ticket branch and looks outward: the ticket, its parent, its
children and siblings, the issues linked to it, and the documents they link.
It reports what is still undone, what can be taken now, what waits on
something else, and what must not be left stuck.

Where **/mandos** weighs whether a diff is the right code for its ticket,
Legolas weighs what work is left around it. Neither writes to the tracker.

## 1. Resolve the ticket

- An argument shaped `[A-Za-z]+-[0-9]+` names the ticket; upper-case it.
- With no argument, read `git branch --show-current` and take the first match
  of `[A-Za-z][A-Za-z0-9]+-[0-9]{1,5}(?![A-Za-z0-9])` anywhere in it
  (`feature/psg-5244-roles` → `PSG-5244`). A generated name such as
  `claude/gracious-fermat-49zlb0` ends in six letters or digits, not a ticket
  number, and matches nothing. With no match in the branch name, scan
  `git log -20 --format=%s` the same way.
- Nothing found → say in one line that this branch follows no ticket, name the
  two places looked, and stop.

Route the key's prefix through `tracker_routing.md`
(`~/.claude/hooks/skadi-state.sh path "${SKADI_PROFILE:-default}" "$PWD" tracker_routing.md`).
Only Jira is supported; a key routed to YouTrack draws one line saying so, and
stops. An unmapped prefix is tried as Jira.

`--layer <a,b>` names the user's own layers (`web,app`, `be`). Pass it on
only when the user gave it; never guess one from the repo. Without it, step
6 does not apply and the whole family is reported.

## 2. Fetch

    ~/.claude/hooks/legolas-fetch.sh <KEY> [--layer <a,b>]

One JSON object (the docstring of `hooks/legolas_fetch.py` holds the shape).
Exit `2` (not configured) or `4` (Jira failed, or no such ticket): print the
`error` field in one line and stop. Exit `1`: the key or the arguments were malformed (`--layer` takes one
comma-separated word, no spaces); print the usage line and stop.

What it carries that this skill reads:

- `classification.items` — the ticket (`role: self`), its children and
  siblings, each with `state` (`ready`, `blocked`, `done`), `waits_on`,
  `holds_up`, `related_open`, `critical` and `critical_reasons`. A status the
  team counts as done enough (the board's `ac-done-statuses.json`) is `done`,
  and frees whatever waited on it.
- Under `--layer`: `layers`, each item's `layers`, `shown` and (for shown
  open children and siblings) `comments`, `classification.other_layers`,
  `assignee` on `waits_on` and `related_open` entries, and `unblocked` limited
  to shown items.
- `me` — the user's Jira display name. `comments` — the ticket's own thread,
  newest last, each with `author_is_me`.
- `urls` — every link found, tagged `jira`, `outline`, `figma` or `other`,
  with where it was found, in the order found: the ticket's description,
  comments and remote links, then the parent's.
- `truncated` — any list the fetch cut at its cap. Name each in the footer.
- `previous_run` and `unblocked` — when this ticket was last looked at (null
  the first time), and the items blocked then and ready now, each with
  `freed_by`. The fetch then records this run; that local snapshot file is
  its only write. So 🔓 is shown once: a run straight after finds nothing
  new. Only Jira's own dependency links are remembered, never an edge
  inferred in step 3.
- `snapshot_error` — present when that write failed. Name it in one line; the
  rest of the report still stands.

## 3. Read the threads

Jira records a hard dependency only as a `Blocks`-type link; many teams link
with `Relates` and say the rest in comments. Read the ticket itself
(`role: self`) and, under `--layer`, every item that carries its own
`comments` (shown open children and siblings). Without `--layer` those are not
fetched. "This ticket" below means whichever item's thread is being read. The
last check, landed blockers, reads git and the forge instead of a thread, and
covers the whole family either way:

- **Soft waits.** Read each `related_open` entry beside the `comments`. A
  comment saying this ticket needs that one first ("等後端", "after the API
  lands", "需要 X 先完成") makes it a wait. Under `--layer` only, a comment
  that says the item is waiting but names no linked ticket ("等後端") is a wait too: write what the
  comment names (`waits on 後端 (inferred)`). A later comment saying the other
  side is ready ("後端已寫完", "merged", "API is up") lifts it.
- **Questions put to you.** A comment that asks the user something (mentions
  `me`, or says "請你回答", "can you confirm", "要你決定") with no later
  comment whose `author_is_me` is true. Each is work without a ticket of its
  own: it goes under ‼️ as `asked of you`. When it points into a PRD ("最後有 2
  個問題"), name the document; step 4 reads it.
- **Done, but not usable.** A comment saying an item the classification
  counted `done` is still a draft PR, unmerged, or not yet on dev is noted
  beside the done count. It stays counted done; the note says not to build on
  it blind.
- **Landed blockers.** Jira status and links can lag the code. For each item
  the classification marks `blocked`, take each key in its `waits_on`; for
  each `critical` item that holds others up, take its own key. Check whether
  that blocker's work already stands on the current branch:
  `git log --merges -E --grep='<KEY>([^0-9]|$)' HEAD`, or
  `gh pr list --state merged --search '<KEY>' --json number,baseRefName,mergedAt`,
  keeping only PRs whose `baseRefName` is the current branch or a branch whose
  tip is an ancestor of `HEAD`. A merge into any other branch does not count.
  When one is found, that wait is lifted. A blocked item whose waits are all
  lifted moves to ✅, unless it is critical for another reason. The blocker
  drops `holds up` from its critical reasons, and leaves ‼️ when no other
  reason remains. Mark each lifted line with the PR, not a comment:
  `(inferred — PR #39 merged into <branch> 11-16, Jira still In Review)`.
  A merge does not prove the work complete, so the blocker keeps its Jira
  state (it is not counted done), and the footer adds one line naming it:
  `Jira status looks stale`.

Every call made here is **inferred**: mark it `(inferred)` and quote the
comment's author, date and the words that decided it (for a landed blocker,
the PR, its base and merge date instead). Never present it as
Jira's own.

## 4. Read the PRD

The PRD lives in Outline, read through the Seshat MCP. Load
`mcp__seshat__get_document_outline` and `mcp__seshat__get_document` with
ToolSearch; use only these two read tools, never a Seshat write tool. When
they are not present, list the Outline links in the footer with
`PRD: Seshat not connected — not read`.

**Which documents.** From `urls` of kind `outline`, strip any query or
fragment, then take the `id` as the last path segment. Read at most three, in
this order: every one whose `id` starts with this ticket's key in lower case
followed by `-` (`psg-5244-…`, never `psg-52441-…`); then every one starting
with the parent's key and `-`; then the rest — each group in the `urls`
order. Any beyond three are listed in the footer as not read.

**Which sections.** Call `get_document_outline`. Of its headings, take the
one at the *deepest* level whose text holds `待討論`, `待確認`,
`Open questions` or `TBD` as the open-questions section (the first, if
several share that depth); a parent heading that also names it ("11. 決策紀錄
與待討論") would pull in every decision record beneath. Take the acceptance
section the same way, by `驗收` or `Acceptance`. Copy each heading character
for character from the outline (marks such as `★` and the parentheses
included) into `get_document`'s `section`. Fetch only those, plus any section
a step-3 question points at ("第 11 節", "§11": the heading whose number
matches); never the whole document. A document with neither is listed in the
footer as read, nothing taken; a call that errors is listed with the error.

**⬜ from the open questions.** One line per row (a table) or bullet (a list):

- Skip a row marked settled: one whose item cell or bullet *begins* with
  `（已確認）`, `（已回覆）`, `（已決定）`, `Resolved` or `Done`, or is struck
  through. A word such as "done" inside the row's prose does not settle it.
- Each line: the row's number if it has one, the item in brief, its owner and
  its deadline as written. A section whose rows carry no owner or deadline (a
  list of front-end changes, say) is listed under the document's name, one
  brief line per row.
- A row due before work starts (`開工前`, `before dev`) while the ticket's
  status category is not `new` is listed first and marked `overdue` — with
  one exception. When the owner is a layer and **at least one** family ticket
  of that layer is `done`, that layer's work has begun, so the decision was
  taken one way or another: mark the row `likely settled, PRD not updated`,
  inferred. Layers map to tags: `後端`/`backend` → `[BE]`, `前端`/`Web` →
  `[WEB]`, `App` → `[APP]`.
- A row whose owner is `me` moves up to ‼️ as `asked of you`.
- A row naming another ticket (`跟 PSG-5464`) shows that key as a link beside
  it; do not fetch it.

**⬜ from the acceptance criteria.** Count the criteria. A criterion is
uncovered when the work it asks for (its action and expected result) lies in a
layer that no family ticket's tag names. Judge by that work, not by a column
naming where it is verified: "驗證方式: VitalLink Web、App" on a login
criterion means the role is checked on the app, not that the app must change.
Group uncovered criteria by layer: one ⬜ line per layer, `no [APP] ticket
carries: AC-2, AC-3 (+N)`, inferred. Whether this ticket's own code meets each
criterion is **/mandos**'s question; the footer gives the count per document,
never summed (a parent's criteria often restate the child's), and points
there.

## 5. Report

Write in the language of the conversation. Ticket keys are links, per the
tracker-key rule in `CLAUDE.md` (each item carries its `url`).

    Legolas — ABC-20  Role mapping page  (2. In Progress)
    parent ABC-10 · 1 child · 4 siblings · last looked 12-05 09:12

    ‼️ Critical (2)
      ABC-20  (this ticket)                 asked of you (inferred — Mina 12-04: "最後有 2 個要你回答的問題", PRD §11)
                                            waits on ABC-21 (inferred — Mina 12-07: "等 API 上 dev 再接")
      ABC-21  Positions API                 holds up ABC-24
    🔓 Newly unblocked (1)
      ABC-23  Yardi mapping                 freed by ABC-22 · unassigned
    ✅ Ready now (1)
      ABC-25  Copy review                   you
    🚫 Blocked (1)
      ABC-24  Role list UI                  waits on ABC-21 (In Progress)
    ⬜ Open in the PRD (2)
      #5  Web 判斷 PCC 機構的方式          後端 · 開工前 · overdue
      #12 美國 Staff Nurse 的導入說明      Derek · 上線前
    Done 1 · ABC-22 counted done, but Mina 12-07: "PR 還是草稿" (inferred)
    PRD: ABC-20 規格 (read, 25 acceptance criteria) · ABC-10 規格 (read, 7) · per-criterion check: /mandos
    Figma: Roles flow, Positions page

(In the example, row #5 is `overdue` rather than `likely settled` because no
backend ticket is done yet: ABC-21 is still in progress.)

- **Order:** ‼️, 🔓, ✅, 🚫, ⬜, then the footer. Each item is listed once,
  under the first group that claims it. One both critical and blocked sits
  under ‼️ and names its blocker there; one made critical only by a question
  to the user moves there the same way. One newly unblocked sits under 🔓 and
  names what freed it, unless it is critical; if an inferred wait from step 3
  still holds it, name that wait beside what freed it.
- **Top line:** key, summary, status; beneath it the family counts, then
  `last looked <time>` from `previous_run` (UTC) shown in this machine's
  local time zone, omitted on the first run.
- **Group headers:** each counts the lines listed under it, not
  `classification.counts`; the two differ once an item moves up to ‼️. A group
  with nothing in it is left out, except 🚫, which shows `(0)` so its absence
  reads as checked.
- **Within a group:** the ticket itself, then its children, then siblings, as
  the classification orders them; ⬜ lists overdue rows first. ✅ means free
  to start, not yours: it lists the user's own items first, then unassigned,
  then others', each naming its assignee.
- **Each line:** key, summary (ellipsed at the line's end), and the one fact
  that put it there: the blocker and its status, what it holds up, the
  priority, or the assignee (`you` when `assignee_is_me`).
- **Footer:** the done count and any done-but-not-usable note; each PRD by
  title, read or not, with the acceptance count and the pointer to
  **/mandos**; the Figma links as names only; any `Jira status looks stale`
  line from step 3's landed blockers; then `truncated` entries and any
  `snapshot_error`. Under 🔓, the first time it appears in a session, add one
  line: shown once, a run straight after will not repeat it.
- **Nothing open:** only when every group, ⬜ included, is empty — one line
  saying the family and its PRD have nothing left, and the done count.

## 6. Layer view (only with `--layer`)

The classification already marks each item `shown` and counts the rest in
`other_layers.open`. These rules override step 5 where they
differ:

- **Groups list shown items only.** A hidden item never has its own line.
- **The done count covers the whole family.** Keep step 3's "done, but not
  usable" note for a hidden ticket only when a shown item builds on it.
- **A hidden blocker is written on the line it holds**, with its status and
  assignee: `waits on ABC-21 [BE] (In Progress · Mina)`. Say `unassigned`
  when `assignee` is null, and `assignee not read` when the field is absent.
  A wait that names no ticket has neither status nor assignee.
- **An inferred wait counts the same.** A shown item a comment says is waiting
  leaves ✅ and 🔓 for 🚫 (or stays under ‼️), marked `(inferred)`.
- **Untagged is not hidden.** A shown item with empty `layers` is marked
  `layer unknown`.
- **Top line** adds the view: `view: WEB, APP`.
- **PRD open questions:** list a row when its owner is `me`, one of the
  selected layers, or empty. `前端`/`frontend` counts when `WEB` or `APP` is
  selected (wider than step 4's mapping, and for this filter only). Count the
  rest, including rows owned by another named person, in
  the footer.
- **Uncovered acceptance criteria:** list only the selected layers' lines;
  count the others in the footer.
- **Footer** adds one line:
  `Other layers: N open · M blockers outside this view (KEY, …)`.
  N is `other_layers.open`. M counts the distinct tickets written as blockers
  on listed lines that are not shown family items, inferred ones included and
  outside-family ones too. Then the PRD rows not listed.
- **Nothing open** means nothing in the shown groups; the footer line still
  prints.

The snapshot records the whole family either way, so a 🔓 on a hidden item
spent by a `--layer` run does not return on the next plain run.

## Notes

- **Read-only against Jira and Outline.** GET requests and Seshat read tools
  only. The one write is the local snapshot, `legolas_snapshots.json` in the
  profile's Skadi state.
- **Only Blocks-type links are hard edges.** On the PSG project, 59 tickets
  carried one in the 90 days to 2026-12-08, against 264 with `Relates`, so
  expect the inferred edges of step 3 to carry much of the picture. A hard
  edge can still be lifted, inferred, when the blocker's PR has merged into
  the current branch (step 3, landed blockers); Jira stays the only hard
  source, and git or the forge is named on the line.
- **Without `--layer`, siblings' blocks come from their links alone.** Their
  comments are not fetched; read one by hand when its state looks wrong.
- **Layers come from square-bracket tags in the summary** (`[BE]`, `[WEB]`,
  `[APP]`, or one passed to `--layer`). Components and labels are not read.
- **A SessionStart nudge points here.** `hooks/legolas-nudge.py` reads the
  branch and the snapshot file only, never the network, and adds one line to
  a new session on a ticket branch that this skill has never looked at, or
  last looked at over 24 hours ago. It never runs the skill itself.
- **A PRD's open-questions table often lags the work.** That is why a
  layer's row can read `likely settled`; the PRD itself is never edited here.
