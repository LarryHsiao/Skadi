---
name: nardol
description: Use when the user runs /nardol. Lists the /amon-sul watches the sweep lists call for — one anduin watch per project in pipeline_projects.md and one moria watch for mend_repos.md — and says which are not ready (routing missing from the Skadi state this folder reads) or are already riding. Read-only; it starts nothing.
purpose: Lists the /amon-sul commands that cover every project and mend repo, with what each still lacks.
user_invocable: true
stage: vigil
composes: amon-sul:companion
---

# Nardol — The Beacon List

Nardol was one of Gondor's beacon hills: it showed which fires were to be lit.
This skill shows which watches to light. It lights none.

## Workflow

### 1. Read the lists

```bash
~/.claude/hooks/sweep-watches.py "$PWD"
```

It prints JSON: `tickets` (one entry per pipeline line), `mend`, `missing_lists`,
`notes`, `profile`, `folder`. On a non-zero exit, show the error and stop.

### 2. Render

Lead with how many watches have their routing and are not already riding, then the
two lanes. `state_mapping.md` and `base_branch.md` are not checked here. For each command, save
it first with `~/.claude/hooks/orthanc-copy.py block-<n>.txt` (quoted heredoc) and
put `⧉ copy:block-<n>.txt` above the code block that shows it. Copy the command
text exactly; never rewrite a filter.

**Ticket lane** — per entry in `tickets`:

- `command` null → show `line` and `problem`; offer no command.
- `missing` non-empty → mark it **not ready**, name each missing file, and say not
  to start it yet. `/anduin` does not refuse such a project. Without
  `repo_routing.md` its plan stage still posts counsel on tickets with no codebase
  context; without either file the forge stops on each ticket.
- For each missing file, `write_to` is the file this folder reads: the profile's
  shared one, unless the folder carries its own copy. The line belongs there. When
  `found_in` lists places holding the project's line, name them so the user can
  copy that line across. `skadi-state.sh migrate` is not the tool for this: it
  copies one folder's own old memory, not a line found elsewhere. When `found_in`
  is empty, say no line was found in the places searched.
- `running` set → mark it **riding now** in session `<running>`; offer no second watch.

Still show the command of a not-ready entry, below its gap.

**Mend lane** — `mend.command` with the repos it covers. Name every repo in
`mend.running` with its session; a locked hall is skipped, not an error.

Print every path in `missing_lists` as a list that is absent or empty, and every
line of `notes`.

### 3. Close with the terms

State these once, beneath the commands:

- Each command goes in its own session. Routing is shared across the profile's
  folders, except where a folder carries its own copy, so start from `folder` to
  get what was checked here.
- These watches run unattended: they open PRs and push commits.
- Before arming one, run the same sweep once attended to seed its prompts, as
  `/amon-sul` requires: `/anduin <tracker> <project> --filter … --confirm`, or
  `/moria`. A `--dry-run` only previews and does not replace that attended run.
- A filter naming a single state is refused by `/rhovanion` and is not checked here:
  the filter must still match tickets after `[FORTH]` moves them.
- `running` only sees a sweep that is mid-ride. A watch sleeping between rides holds
  no lock and is not listed, so check the board and your panes before starting one.

## Rules

- Never start a watch, never run `/amon-sul`, `/anduin` or `/moria` from here.
- Never write or migrate routing, and never edit either list.
