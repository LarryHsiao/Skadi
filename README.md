# Skadi

<img src="assets/icon.svg" alt="Skadi icon — a pen nib" width="48" height="48">

My personal configuration for [Claude Code](https://docs.anthropic.com/en/docs/claude-code)
and [Codex](https://learn.chatgpt.com/docs/codex). Global instructions, skills,
hooks, safety policy, and workflow state are version-controlled here and
installed into paired `~/.claude*` and `~/.codex*` homes by `install.sh`.

This page covers installing and using it. How the pieces work — the work
loop, the ticket→PR machine, every skill and hook — is told in the
[handbook](#the-handbook).

## Setup

```bash
git clone git@github.com:LarryHsiao/Skadi.git ~/skadi
cd ~/skadi
./install.sh --all           # install every registered pair
./install.sh ~/.claude-work  # backward-compatible Claude-only install
./install.sh --codex ~/.codex-work
./install.sh --pair ~/.claude-work ~/.codex-work
```

A machine with no registry is registered with **one** pair — `~/.claude` and
`~/.codex`. Extra profiles are never taken by default; `--pair` adds one, and
`--all` then keeps every registered row in step. Pair mappings live in
`~/.skadi/install/roots.tsv`. Re-running is safe: Codex authentication,
sessions, `config.toml`, unrelated rules/hooks/skills, and user text outside
Skadi's marked `AGENTS.md` block are preserved. After installing a Codex home,
start a new session and use `/hooks` once to review and trust the new or
changed lifecycle hooks.

A machine that keeps no default Claude root edits `roots.tsv`: remove the
`default` row and point another row's Codex root at `~/.codex`. `--all` installs
only the listed rows. Running `claude` without `CLAUDE_CONFIG_DIR` creates
`~/.claude` again.

**This repo is the source of truth.** `~/.claude*/` and Skadi-owned files
under `~/.codex*/` are installed copies. Make changes here first, then
propagate with `/install` (inside a session) — it walks every registered pair,
where a bare `./install.sh` syncs only the default one. The repo writes paths to
installed files as `~/.claude/…`; a Claude root elsewhere gets them rewritten to
itself, so each profile runs its own hooks and skills. Codex homes receive
the same skill tree rendered into Codex's strict frontmatter, `$skill`
invocations, and hook paths. Paired homes share Skadi routing and preferences
under `~/.skadi/profiles/`, but never authentication or chat history.

Inside this clone the repo's `CLAUDE.md` and its installed copy would both load.
For each Claude home that takes the full file, `install.sh` adds that copy to
`claudeMdExcludes` in the clone's git-ignored `.claude/settings.local.json`
(`hooks/claude-md-excludes.py`; needs Python 3). Sessions here therefore follow
the repo's rules, and other repos are unaffected. Check the script with
`python3 hooks/test_claude_md_excludes.py`.

### Launching a profile

Neither tool reads the registry at launch — each is pointed at a home by an
environment variable, so an unqualified `claude` or `codex` always speaks for
the default one:

```bash
CLAUDE_CONFIG_DIR="$HOME/.claude-work" claude
CODEX_HOME="$HOME/.codex-work" codex
```

Bind each to a word in `~/.zshrc` (or `~/.bashrc`) rather than retyping it:

```bash
alias claude-work='CLAUDE_CONFIG_DIR="$HOME/.claude-work" claude'
alias codex-work='CODEX_HOME="$HOME/.codex-work" codex'
```

### The terminal: Orthanc

Skadi works in any terminal, but it is built beside
[Orthanc](https://github.com/LarryHsiao/orthanc), a desktop terminal for macOS
and Windows that holds several sessions in one window. Install it from its
[releases page](https://github.com/LarryHsiao/orthanc/releases). Each pane
starts a shell, so type `claude` or `codex` in it as usual.

- **Click-to-copy blocks.** When a reply hands you a multi-line command, Skadi
  marks it with a `⧉ copy:<name>` line (`hooks/orthanc-copy.py`). In an Orthanc
  pane that line is a link; one click copies the block exactly, with no gutter
  or hard wraps. Elsewhere it is one stray line.
- **Several sessions side by side.** Split panes by hotkey and run a different
  profile in each (`CLAUDE_CONFIG_DIR=… claude`). A pane that finishes a burst of
  activity while unfocused lights its bar until you look.
- **Files as references.** With Claude running, drop or paste a file onto a pane
  and Orthanc writes its path as an `@`-reference; Claude Code then reads the
  file or loads the image.

## Using it

Skills are slash commands — `/name` in Claude, `$name` in Codex — and the
same installed workflow answers to both. Three things happen without being
asked:

- **Every free-form change opens with a gate** — a size gauge, acceptance
  outcomes, non-goals, and a change summary — and waits for your word before
  the first edit. Slash-invoked skills run straight through; read-only turns
  are exempt. "Just do it" stands the gate down for the session.
- **Every completed task closes with a review and a fresh verification** —
  a read-only agent checks the diff against what was asked, findings are
  mended, and the tests run again in the same turn before "done" is spoken.
  One recorded case: an approved rule that passed 1,687 tests still drew a
  FAIL from a fresh reviewer, with two real flaws the suite could not see —
  see [*Verification*](docs/workflow/delegation.md#verification--the-author-never-grades-itself).
- **The statusline** under every turn shows project, diff, model, quota,
  standing windows, and sky with a quote; inside an Orthanc window with a status
  bar, quota, shared windows, sky, and quote move to that bar. Codex uses its native
  `/statusline` picker instead.

The turn-by-turn ritual is chapter I of the handbook; the ticket→PR machine
(`/council` → `/celebrimbor` → `/mithrandir` and their sweeps) is chapter II;
the skills catalogue is chapter III.

### The standing windows

Four local servers outlive a single turn and earn a clickable row on the
statusline. Each is booted, or reused if already up, by one call; the ports
are fixed so the URLs never drift.

| Window | Call | Port | What it shows |
|---|---|---|---|
| Situation board | `/board` | 10000 | Tickets in progress, growth, stability, the attention band, and the `/ulmo` list of work in hand — and the handbook at `/handbook/` |
| Henneth | `/henneth` | 10001 | The gallery of rendered artifacts — wireframes, dashboards, previews |
| Plan mirror | `/galadriel` | 10002 | The project's `docs/plans/` concepts with their step progress |
| Handbook | `./handbook.sh` | rides the board | The chapters below |

`/minuial` — the morning ritual — lights all of them in one call, then refreshes
the board, prints the `/halbarad` brief, and computes the `/este` pulse.

### The handbook

A browsable HTML field guide — `./handbook.sh` opens it, served by the
situation board.

| Chapter | What it tells |
|---|---|
| I. [The Work Loop](handbook/work-loop.html) | From a task's weighing to the word "done" — gate, previews, implementation loop, compliance review, fresh verification |
| II. [Plan · Forge · Review](handbook/plan-forge-review.html) | How a ticket becomes a merged change — the council→forge→review machine, the comment grammar that threads it, the skeleton-stage arc |
| III. Skills Cheatsheet | Every skill, one card each, generated from the `SKILL.md` files on each `/board refresh`; served by Henneth |
| IV. [The Rúmil Road](handbook/rumil-flow.html) | How a product spec becomes an engineering plan |
| V. [The Untracked Road](handbook/untracked-road.html) | The same arc as II, with no issue tracker at its centre |
| VI. [The Fellowship of Skills](handbook/skill-fellowship.html) | One map of every skill by the stage of work it serves |
| VII. [The Standing Machinery](handbook/standing-machinery.html) | What outlives a turn — windows, daemons, the external runner, the profile registry |
| VIII. [The Instruments](handbook/instruments.html) | The statusline row by row, the `/este` and `/fidelity` scorecards, the session's habits |
| IX. [The Hooks](handbook/hooks.html) | Every script under `hooks/`, grouped by what it serves |

Chapters I and II open with an animated reel, playable in the page with an
EN / 繁中 toggle: one requirement's road from ticket to merge, and one task's
loop from sizing to "done". Recorded, they look like this:

![The big loop: a ticket goes from intake through plan, forge and review to merge](assets/reel-ticket-to-merge.gif)

![The small loop: one task goes from sizing through the implementation loop to "done"](assets/reel-work-loop.gif)

## What's Inside

| Path | Purpose |
|---|---|
| `CLAUDE.md` | Global instructions loaded into every conversation |
| `AGENTS.md` | Runtime-neutral global instructions installed into Codex homes |
| `assets/` | The repo icon — a pen nib, embedded above — and the two handbook reels recorded as GIFs |
| `settings.json` | Model, permissions, plugins, and hook definitions |
| `codex/hooks.json` | Native Codex lifecycle-hook definitions |
| `codex/rules/skadi.rules` | Native Codex command escalation policy |
| `statusline.sh` | The terminal status line — eight rows of project, diff, model, quota, standing windows, and sky. See handbook chapter VIII |
| `hooks/` | Shell scripts that run before/after tool calls, or serve as a skill's hands. See handbook chapter IX |
| `hooks/lint.sh` | Shellcheck gate over the scripts a branch changed — `./hooks/lint.sh` (add paths to widen it) |
| `hooks/orthanc-copy.py` | Saves a block meant for hand-copying and prints the `⧉ copy:` marker [Orthanc](#the-terminal-orthanc) turns into a click-to-copy link |
| `hooks/orthanc-folder.py` | Writes the session's current folder to the file `ORTHANC_FOLDER_FILE` names, so [Orthanc](#the-terminal-orthanc)'s Git pane can follow an agent into another worktree; silent when the variable is unset |
| `skills/` | Custom slash-command skills. See handbook chapters III and VI |
| `docs/` | Style guides, tool guides, and workflow notes referenced from `CLAUDE.md` via `@docs/...` |
| `output-styles/` | Output style definitions, copied into `~/.claude/output-styles/`; `tolkien-narrator` is the default `outputStyle` in `settings.json` |
| `previews/henneth/skadi-theme.css` | Shared parchment stylesheet copied beside the Henneth preview artifacts |
| `previews/ithildin-report-*.png` | Two screenshots of a sample `/ithildin` report, shown in handbook chapter VI |
| `install.sh` | Copy installer (idempotent, safe to re-run) |
| `handbook/` | The HTML handbook — the cover, the nine chapters above, and the two animated reels (`reel-*.html`) that open chapters I and II |
| `handbook.sh` | Open the handbook, served by the situation board — `./handbook.sh` |
| `tests/` | Python tests for the Jira hooks and the skeleton-rung deriver, plus a guard that no handbook page breaks a line inside Chinese text; the rest ride beside their hooks as `*.test.sh` / `test_*.py` |

`/nardol` and its script are untested on Windows; check them there with
`python3 hooks/test_sweep_watches.py`. So is the `/este` pulse's reminder
count, which hands each `*-reminder.sh` hook to `bash`; check it there with
`bash hooks/pulse-scan.test.sh`. The PR review collector behind its PR panel
reads `gh` / `glab` output as UTF-8 for Windows' sake, and that path is unrun
there too; check it with `python hooks/test_pr_review_collect.py`. Nor has
`hooks/orthanc-folder.py` run there; check it with
`python hooks/test_orthanc_folder.py`. `/ulmo` has run on Linux only; check it
on macOS or Windows with `python3 hooks/test_ulmo.py`,
`python3 hooks/test_ulmo_git.py` and `python3 hooks/test_ulmo_chores.py`. Its GitLab
and Jira halves have met recorded answers only, and its Teams half made-up readings. `hooks/send-guard.py` has not run on Windows;
check it with `python hooks/test_send_guard.py`.

## Machine-local state

`~/.skadi/` holds runtime state that `install.sh` does not create and git does
not track — sweep cursors, the handoff mailbox, routing. Most of it regenerates on
demand and costs nothing to lose.

Routing (`repo_routing.md`, `forge_routing.md`, `base_branch.md`,
`state_mapping.md`) is one file per profile in `~/.skadi/profiles/<profile>/`,
serving every folder; losing it means answering those prompts again. To override
it for one folder, put a whole copy of the file in the directory
`hooks/skadi-state.sh project-dir <profile> <folder>` prints.

One file does not. **`~/.skadi/tone-external.md`** sets the register for every
PR/MR and tracker comment and description Skadi writes; the *External posts*
rule in `output-styles/tolkien-narrator.md` reads it. Its presence changes that
default, its absence means plain human tone. Either way, `/mithrandir`'s forge
posts and `/vor`'s drafts also follow `docs/style/external-voice.md`; where the
two disagree on register, this file wins. It is written by hand, no install run
recreates it, and nothing versions it — a lost disk takes it with it, so keep a
copy somewhere private.

It is kept out of this repo **deliberately**: it describes a personal
communication register, and this repo is public. Do not "fix" the gap by
committing it.

**`~/.skadi/voice/blog/`** holds a few posts you wrote yourself, as `.md` or
`.txt`. `/findegil` reads the three most recent in the post's language and
copies only their voice (sentence length, connectives, how often you say "I"),
never their facts; on voice they win over its rule. A repo whose `CLAUDE.md` names
its own samples under *Writing Voice* is used first. With neither, `/findegil`
writes from its rule alone. The folder stays out of this repo for the same reason
as `tone-external.md`.

**`~/.skadi/profiles/<profile>/subagent-runner.md`** lists the outside AI tools
a session in that profile hands delegated work to before it spends its own quota
on an Agent-tool subagent, or `none`. One `[name]` section per tool, used top to
bottom, each with its command, the folders it may run in, and how much of its
quota may be used; the format is in `docs/workflow/delegation.md`. Per profile
on purpose: a machine may hold `codex` and still want it only for work.
`install.sh` never writes it — it prints a hint per unset profile — and the
first session there that wants a subagent asks once.
`SKADI_PROFILE=<profile> hooks/subagent-runner.sh init` seeds it from a tool
found on `PATH`, `init --none` records the refusal, `show` prints the tools for
the current folder, and `pick read default` names the one to use now.
To lend a personal profile a company account for work only, give that tool a
`folders` line. `hooks/company-account-guard.py` denies a session that types the
tool's CLI itself from elsewhere. It reads the command's text, so a call inside
a script gets by, and it never touches what you type in a terminal.
`hooks/runner-first-guard.py` denies a built-in subagent while a listed tool
could take the job. A file in the older format (a bare command on line 1) is
ignored until it is rewritten; meanwhile Codex, and every Claude account but the
session's own, are denied.

**`~/.skadi/work-root.md`** names the folder this machine's work projects live
beneath, one absolute path. Declare it once per machine with
`hooks/work-root.sh set <path>`, which refuses a folder that does not exist or
one that holds your whole home folder; `show` prints it, or `unset`.
`install.sh` never writes it and prints a hint while it is undeclared. The
worklog reminder takes its default category from it, falling back to `~/work`.
It replaces `~/.skadi/worklog-work-root.md`, which is no longer read: a machine
that had one declares again.

**`~/.skadi/profiles/<profile>/settings.overlay.json`** holds settings that
belong to one profile on one machine — a work telemetry endpoint and its hooks,
say. `install.sh` writes each root's `settings.json` whole, so a setting added
to the live file by hand or by another installer is gone after the next run; a
setting in the overlay is merged in on every run instead
(`hooks/settings-overlay.py`). An object in both is merged key by key, a list
in both keeps skadi's items and appends the overlay's, and any other value
takes the overlay's. A profile with no overlay gets `settings.json` exactly as
rendered. An overlay that cannot be read as a JSON object stops the install at
the settings step, with that root's live `settings.json` left as it was; fix
the overlay and run the install again. `install.sh` never writes the file.

### Mechanism cache (Pengolodh)

`~/.skadi/mechanisms/<repo-key>/index.md` — one small file per repo, created
on first use by `hooks/pengolodh.sh`. Nothing here needs setup to work:

| What | Default | Optional upgrade |
|---|---|---|
| Storage root | `~/.skadi/mechanisms/` | Override with `PENGOLODH_DIR` |
| Version control | None — plain files on one machine | `git -C ~/.skadi/mechanisms/ init` (offered by `/pengolodh status` when absent) |
| Cross-machine sync | Off, even with git present | `touch ~/.skadi/mechanisms/.autosync` (offered by `status` once git exists) |

Git and `.autosync` are two separate switches on purpose — see
`docs/workflow/mechanism-cache.md` for why commit is automatic once git
exists but pull/push are not, and why a diverged sync stops rather than
auto-merging. Skipping both entirely costs nothing but cross-machine
accumulation; the cache still injects into every session on the machine
that wrote it.

## License

MIT
