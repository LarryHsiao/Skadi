---
name: halbarad
description: Use when the user runs /halbarad [mail|teams|jira|prs|mrs|read]. One read-only sweep of Outlook, Teams, Jira, GitHub PRs and GitLab MRs that prints a single brief of what is new since the last run and wants the user — a ranked NEEDS ME list, then Mail, Teams, Jira, PRs and MRs sections. Mail and Teams come from /gwaihir unchanged; Jira, PRs and MRs are each their own pass (the user's own items, review requests to the user, or items mentioning them). Each source keeps its own cursor and a failed source never moves it. Never writes to Outlook, Teams, Jira, GitHub or GitLab; acting stays with /triage and /vor.
purpose: Sweeps Outlook, Teams, Jira, GitHub PRs and GitLab MRs into one brief of what is new since the last run.
user_invocable: true
stage: intake
composes: gwaihir:dispatch, triage:companion, vor:companion
---

# Halbarad — the Ranger Who Carried Word North

Halbarad rode south with the Dúnedain to bring word where it was owed. This
skill does the same errand for the inbox: it gathers what arrived since the
last ride and lays it in one place. **It reads and surfaces. It never acts.**
Replying and triage stay with `/triage` (mail) and `/vor` (Teams).

## Arguments

`/halbarad [source]` — optional.

- No argument → the full brief: every source, capped.
- `mail`, `teams`, `jira`, `prs` or `mrs` → the drill-down: that one source,
  no cap (see *Drill-down*).
- `read prs`, `read mrs` or `read all` → mark that source's items as read (see
  *Mark as read*). PRs and MRs only; the other sources keep no unread list.

## State

Every state file sits beside the profile's other Skadi state. Cursors and
last-lists go through one tool, `~/.claude/hooks/halbarad-jira.sh` (Jira's
delta pass, plus the cursor and last-list verbs for every source); the forge
passes are `~/.claude/hooks/halbarad-forge.sh`, which keeps the `prs` and `mrs`
state itself:

- `halbarad-jira.sh cursor get <source>` / `cursor set <source> <iso-utc>` —
  one cursor per source (`mail`, `teams`, `jira`, `prs`, `mrs`). The `teams`
  cursor sizes the window of `/gwaihir`'s connector fallback; the Vör poller,
  when it is set up, reads its own delta and ignores it.
- `halbarad-jira.sh last put <source>` (JSON on stdin) / `last get <source>` —
  the full list of the latest brief, for the drill-down.

**A source that fails never advances its own cursor.** The others still render;
the failed one is footnoted.

**PRs and MRs keep an unread list.** The cursor means "fetched up to here" and
moves on every run that finds items. The stored list is the **unread** list:
each run adds its items to it, and only `read` empties it. An item that moved
again appears once, with its earlier changes kept. So a brief you did not read
is not lost: its items come back, as *carried*, in every later brief until you
mark them read. Mail, Teams and Jira are unchanged: their stored list is
replaced by the latest brief.

## Workflow

Take the run's start stamp once, `date -u +%Y-%m-%dT%H:%M:%SZ` — call it `NOW`.
Gather every source before rendering anything. Fetch each source once.

### 1. Mail and Teams — through `/gwaihir`

Do not copy `/gwaihir`'s logic; run it and take its result as data.

- Windows: read `cursor get mail` and `cursor get teams`. Each window is the
  whole number of hours from its cursor to `NOW`, rounded up, at least `1`; with
  no cursor, `24`.
- Run `/gwaihir mail <mail-hours>` and `/gwaihir teams <teams-hours>` — two
  runs, since the two windows differ — and use what they gathered:
  worth-a-look mail rows,
  Teams threads (`@you:` mentions first, then `Q:` questions), the routine
  tallies, and its footer notes. Print none of its own brief; step 5 prints
  the one brief.
- Times in `/gwaihir`'s rows are local; compare them with the cursor in local
  time. Drop every mail row received at or before the mail cursor — `/gwaihir` asks
  for unread mail by whole hours, so rows from before the cursor can come back.
  Teams threads carry no time and need no such cut; the whole-hour rounding can
  show up to an hour of Teams messages a second time, and that is accepted.
- Mail is **answered** when `/gwaihir` did not footnote it silent. When it is
  answered and at least one message (worth-a-look or routine) is new, run
  `cursor set mail NOW`; when nothing is new, leave the cursor. When it is
  silent, leave the cursor and carry `/gwaihir`'s reason forward.
- Teams is **answered** when `/gwaihir` did not footnote it silent. When it is
  answered and at least one thread (surfaced or routine) is new, run
  `cursor set teams NOW`; when nothing is new, leave the cursor.
- Teams silent → leave its cursor and carry the reason forward as a footnote.
- A Teams row marked `@you?:` is `/gwaihir`'s name match, a guess; keep the `?`
  in the brief.
- Keep the full mail and Teams lists for the drill-down:
  `last put mail` and `last put teams`, each fed a small JSON object
  (`{"worth":[…],"routine":N}` for mail, `{"threads":[…],"routine":N}` for
  Teams — the rows as `/gwaihir` gave them). Store a source only when it was
  answered and had something new; otherwise the previous list stays.

### 2. Jira

Run `~/.claude/hooks/halbarad-jira.sh` with no arguments. It prints one JSON
object and handles its own cursor and its own last-list.

- Exit `0`, `status: ok` — read `tickets` (newest first). Each carries `key`,
  `summary`, `status`, `url`, `assigned`, `created_by_me`, `reopened`,
  `reassigned_to_me`, `changes` (others' changes after the cursor: `who`,
  `local`, `kind`, `from`, `to`) and `mentions` (`who`, `local`, `quote`). A
  ticket is here because the user is assigned, created it, or was mentioned
  **and** someone else touched it after the cursor — the user's own edits never
  count.
- Exit `2` or `4`, `status: error` — Jira is silent. Footnote
  `Jira: <reason> — cursor NOT advanced for Jira`. The tool has left the
  cursor where it was.

The tool finds mentions in the comments' mention nodes: Jira's docs offer no
reliable mention search in JQL ([JRACLOUD-27594](https://jira.atlassian.com/browse/JRACLOUD-27594)),
so JQL only narrows the candidates. Mentions in a ticket's description, not its
comments, are not seen.

### 3. GitHub PRs and GitLab MRs

Run `~/.claude/hooks/halbarad-forge.sh prs` and `halbarad-forge.sh mrs`, one
call each (they are independent; a live run takes a few seconds). Each prints one
JSON object and handles its own cursor and its own last-list, as the Jira pass
does.

- Exit `0`, `status: ok` — read `items` (newest first). Each carries `key`
  (`owner/repo#12` for a PR, `group/project!12` for an MR), `title`, `url`,
  `state` (`open`, `merged`, `closed`), `draft`, `authored`, `review_requested`,
  `review_requested_of_me`, `changes_requested`, `ci_failed`, `reopened`,
  `changes` (others' activity after the cursor: `who`, `local`, `kind`) and
  `mentions` (`who`, `local`, `quote`). An item is here because it is the
  user's own, a review is asked of them, they were mentioned on it, or they
  reviewed it, **and** someone else did something on it after the cursor — the
  user's own activity never counts.
- The same object carries `carried`: the unread items from earlier briefs that
  did not move this run, each shaped like an item. An item that moved again is
  in `items` once, with its older changes folded in only in the stored list.
  A run with no new items still returns `carried`.
- `changes[].kind` is one of `comment`, `inline_comment`, `approved`,
  `changes_requested`, `dismissed`, `commit`, `merged`, `closed`, `reopened`,
  `ready_for_review`, `review_requested` (a request to the user only) or `ci`
  (a check turned red on the user's own open item).
- Exit `2` or `4`, `status: error` — that source is silent. Footnote
  `PRs: <reason> — cursor NOT advanced for PRs` (likewise `MRs`). The tool has
  left the cursor where it was. Exit `2` means `gh` or `glab` is missing or no
  GitLab host is logged in.

Two limits to carry into the footnotes when they bite. GitLab's own "approved",
"requested changes" and "added N commits" lines are read as English text, so a
GitLab set to another language shows those activities as nothing. GitLab
mentions are found through the user's todos (the newest 100 of each state) and
the MR lists, so an MR that mentioned the user long ago and has no todo is not
seen.

### 4. Rank NEEDS ME

Collect these items from all answered sources:

- every Jira ticket that is `reopened`, has a `mention`, or is `reassigned_to_me`;
- every **open** PR or MR, new or carried, with a `mention`, `changes_requested`,
  `ci_failed`, or `review_requested_of_me` (a merged or closed one is news, not a
  task: it stays in its section);
- every surfaced Teams thread;
- every worth-a-look mail.

Order them in four tiers. Inside a tier, newest first by latest activity — a
ticket's latest change or mention, a row's own time; an item with no time
(a Teams thread) sorts after the timed ones, in `/gwaihir`'s order:

1. Jira reopened, or Jira mention; a PR or MR mention; changes requested on the
   user's PR or MR; CI failed on the user's own PR or MR.
2. A human asking directly — a Teams `@you:` or `Q:` thread; mail from a real
   person writing to the user, or carrying an action-by date; a review requested
   of the user.
3. Jira reassigned to the user.
4. Routine alerts — monitoring and system mail, and the rest.

An item that qualifies for two tiers takes the lower number. Show the top
**8**. The heading carries the true total: `NEEDS ME  (9)`, and
when more than 8 qualify, `NEEDS ME  (9)  showing top 8 · +1 more`. The rest
stay in their sections. Each item is one source tag, its title line, and one
`→` line: the strongest reason (`status Done→Reopened`, `mention by <who>`,
`<who>: "<quote>"`, `assigned to you`, `changes requested by <who>`,
`CI failed`, `review requested of you by <who>`); several mentions on a ticket
appear as `N mentions` here, and in full in the JIRA, PRS or MRS section. A Jira
ticket that is merely assigned and changed is not a NEEDS ME item; it lives in
the JIRA section only, and so does a PR or MR that only drew comments or commits.

### 5. Render

One brief. Shapes follow the three states of `wireframe-halbarad-brief.html`.

**Header.** `Halbarad — since <earliest window start among the answered
sources that keep a cursor — mail, Jira, PRs and MRs — local> (<span>)`; with no
cursor yet, the 24h window's start. The span is `NOW` minus that start, as
`4h 31m`; past a day, whole hours only (`99h`).

**Populated.**

    Halbarad — since 2026-11-24 08:12 (4h 31m)
    NEEDS ME  (3)
     [Jira]  PSG-4716  Crashlytics provider not overridden
             → status Done→Reopened · comment by Vivian
     [Teams] Vivian Yen · Daily Care
             → "can you confirm the release window?"
     [PR]    jubo-health/vitallink-plus#12  feat(LTC-4100): dual-device measurement
             → changes requested by vivian
     [MR]    app/flutter/vitallink-ca!407  Retry policy for offline sync
             → review requested of you by paulhuang
     [Mail]  Jubo Infra · [ALERT] disk 91% on build-02
             → monitoring alert, open
    MAIL   1 worth a look · 17 routine
    TEAMS  2 threads want a reply · 5 quiet
    JIRA   4 moved · 2 mention you · 1 reassigned to you
    PRS    2 moved · 1 mention you · 1 review asked of you · 1 CI failed · 3 unread from earlier
    MRS    3 moved · 0 mention you · 1 review asked of you · 0 CI failed
    cursor → mail 2026-11-24 12:43 · jira 2026-11-24 12:43 · prs 2026-11-24 12:43 · mrs 2026-11-24 12:43

Counters: `JIRA  N moved · M mention you · K reassigned to you` — `N` is every
ticket listed, `M` those with a mention, `K` those reassigned to the user;
`PRS` and `MRS  N moved · M mention you · R review asked of you · C CI failed` —
`N` is every item in `items`, `M` those with a mention, `R` those with
`review_requested_of_me`, `C` those with `ci_failed`, counted over `items` and
`carried` together; a ` · U unread from earlier` tail, `U` the length of
`carried`, appears only when `U` is above zero;
`TEAMS  N threads want a reply · J quiet` — `J` is the routine tally.

Under each counter, list up to **5** items; Jira's in the NEEDS ME order
(reopened, mentioned, reassigned, then the rest), PRs and MRs in the same spirit
(mention, changes requested, CI failed, review requested of the user, then the
rest), the carried items after the new ones, each with `(unread)` after its key.
When a source has more, end its list with `+N more — /halbarad <source>`.

- Mail item: `<local time>  <sender>  <subject>`.
- Teams item: `<thread>  @you: | @you?: | Q:  <text>`.
- Jira item: the ticket line `<KEY>  <summary>`, a second line with the change
  (`Done → Reopened · 08:41`, `reassigned to you by <who>`, `mentions you`,
  `comment by <who> <time>`, `<field> change by <who>`), and
  **one line per mention**: `· <who> <time>  "<quote>"`. Several mentions on one
  ticket stay several lines; they are never merged.
- PR or MR item: the line `<key>  <title>` (the key is a link to the item's
  `url`), a second line with the reason (`changes requested by <who> <time>`,
  `CI failed`, `review requested of you by <who>`, `merged by <who>`,
  `<n> comments · last by <who> <time>`, `new commits by <who>`), and **one line
  per mention**, as for Jira. A draft carries `[draft]` after the key.
- In a chat render, write each ticket key as a link, per the tracker-key rule
  in `CLAUDE.md`; the tool's `url` field carries the address.

**Empty** — every answered source has nothing new:

    Halbarad — since 2026-11-24 12:43 (2m)
    Nothing new.
    MAIL   0 new
    TEAMS  0 new
    JIRA   0 moved
    PRS    0 moved
    MRS    0 moved
    cursor unchanged · 2026-11-24 12:43

A second run straight after the first lands here for every source, except that
PRs and MRs still list what the first run left unread: their counter then reads
`PRS    0 moved · N unread from earlier`, and `Nothing new.` stands only while
neither source carries anything.

The last line names each cursor: `cursor → <source> <local time>` for one that
moved this run, `<source> unchanged` for one that did not (`cursor unchanged ·
<time>` when none moved).

**Footnotes** close the brief, one line per silent source — `Mail: <reason>` and
`Teams: <reason>` with `/gwaihir`'s reason, Jira as in step 2, PRs and MRs as in
step 3. A silent source's section is replaced by
its footnote; the others still render. When every source is silent, print the
header, `Nothing to look through.`, and the footnotes.

**Overflow.** Ticket keys, PR and MR keys, counts and any date or time standing
as its own field are never truncated. Identity text — a summary, a subject, a sender, a
thread name — ellipses at the end of its line; a date that sits inside such text
goes with the text. A quote ellipses at the line's end. The full value lives in the ticket or
the mail.

### 6. Persist and feed the board

After the brief prints:

1. The cursors are already set (steps 1 to 3).
2. **Board feed — the mail row only.** Whenever mail was answered, even with
   nothing new (then `0` and `0`), write the mail count to the board with
   the same pattern `/board` uses: a scratch JSON file
   `{"count": <worth-a-look>, "detail": "<N> worth a look · <K> routine",
   "url": "https://outlook.office.com/mail/"}`, then
   `~/.claude/hooks/board-attention.sh mail --from-json <file>`. When the Outlook
   connector was dark this run, run `~/.claude/hooks/board-attention.sh mail --clear`
   instead — the row is accurate or absent, never stale.
3. **Never touch the board's Jira, PR or MR rows** — the board keeps its own
   definition of them (open counts, not movement) — and **write no Teams row**.

## Drill-down

`/halbarad jira`, `prs`, `mrs`, `mail` or `teams` opens one source in full, with
no cap and no fetch: read `halbarad-jira.sh last get <source>` and print the list
the latest brief stored, under a header naming that brief's time (`from the brief
of <local time>`). A drill-down never moves a cursor and never writes the board.

- Jira shows each ticket as in step 5 plus its whole `changes` list and every
  mention line, and ends with `showing N of N`.
- PRs and MRs show the whole unread list, as in step 5 plus each item's whole
  `changes` list and every mention line, and end with `showing N of N unread`.
  The stored list is what `read` empties.
- No stored list for the source (nothing new at the last brief, or no brief yet)
  → say so in one line, and point to `/halbarad` for a fresh run.

## Mark as read

`/halbarad read prs`, `read mrs` or `read all` runs
`~/.claude/hooks/halbarad-forge.sh read <prs|mrs|all>`, which drops that
source's stored unread list and prints `cleared N`. It moves no cursor and
fetches nothing. Report it in one line — `PRs marked read — N items cleared` —
and print no brief.

- Only the user starts it. Never run `read` on your own account, after a brief
  or at the end of a run: an item is read when the user says so, not when it
  was printed.
- Without a source, or with one that is not `prs`, `mrs` or `all`, say so and
  name the three; mail, Teams and Jira have no unread list to clear.
- A source that already holds nothing reports `0 items cleared` and is no error.
- A stored list the pass calls unreadable stops every later `prs` or `mrs` run
  with that reason; `read` on that source clears it, and the items it held are
  lost with it.

## Read-only guarantee

Every call is read-shaped: `/gwaihir`'s, Jira's GET requests inside
`halbarad-jira.sh`, the `gh` and `glab` reads inside `halbarad-forge.sh`, and
local state files. The only writes are Skadi's own — the cursors, the stored
lists (`read` deletes the PR and MR ones), and the board's mail row. Nothing is
sent to Outlook, Teams, Jira, GitHub or GitLab, and nothing is drafted.

## Rules

- Never copy `/gwaihir`'s classification or polling; run it.
- Never advance a cursor for a source that failed.
- Never write the board's Jira, PR or MR row, and never write a Teams row.
- `halbarad-forge.sh prs|mrs window <hours>` reads a window without moving any
  cursor or keeping any list, and shows no carried item; it is for a poller, not
  for this brief.
- Never mark anything read unasked (see *Mark as read*).
- No built-in timer: to repeat the sweep, wrap `/halbarad` in `/loop` or
  `/amon-sul`. `/board refresh` also runs it, as the step after its hook
  returns; the hook alone cannot, so the mail row is filled only by a run of
  this skill.
- Reveal no mail body — subject and sender suffice, as in `/gwaihir`.
