# Legolas — what remains on a ticket

Legolas saw riders on the plain long before anyone else could. This skill stands on
a ticket branch and looks outward: the ticket, its parent, its subtasks and
siblings, the issues linked to it, the Outline PRD and the Figma frames it names.
It reports what is still undone and in what order to take it.

`/legolas` sorts the remaining work into five groups:

- **‼️ Critical**: priority Highest/High, or an open item that blocks other open
  work. Leaving it stuck holds up the rest.
- **🔓 Newly unblocked**: blocked at the last run, now free.
- **✅ Ready**: open, and no unfinished blocker.
- **🚫 Blocked**: names the blocker and what it still waits on.
- **⬜ Open in the PRD**: rows of the Outline PRD's open-questions section not
  yet settled, and acceptance criteria whose layer no ticket in the family
  carries. Whether this ticket's code meets each criterion stays with
  `/mandos`.

Read-only against the tracker. Figma is listed as links only. The PRD is read
through the Seshat (Outline) MCP. A SessionStart nudge reminds you to run it, and
never touches the network.

## Steps

- [x] Fetch hook: ticket, parent, children, siblings, issue links, remote links,
      priority, and URLs found in descriptions and comments, as JSON; offline tests <!-- sha: 3f63539 -->
- [x] Classify from Jira alone (‼️ ✅ 🚫); `skills/legolas/SKILL.md` <!-- sha: 3f63539 -->
- [x] Snapshot per ticket in Skadi state; derive 🔓 from the previous one <!-- sha: 3f63539 -->
- [x] Read Outline PRD links through Seshat; derive ⬜ <!-- sha: 3f63539 -->
- [x] SessionStart nudge: on a ticket branch with no snapshot, or one older than 24h <!-- sha: 3f63539 -->
