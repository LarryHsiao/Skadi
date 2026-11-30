# Sweep runs: the board tile and the lock

Every sweep skill reports its run through `~/.claude/hooks/sweep-run.py`. The run
shows as a tile on `/board`, and it holds the lock that keeps two sessions off the
same work. Each skill's own *Board and lock* step names its `start` arguments; the
rules below are shared.

## Start

```bash
~/.claude/hooks/sweep-run.py start <skill> --scope "<scope>" [--lock "<key>"]
```

Run it before the first step that reads or writes a tracker or forge. Append
`--dry-run` when the sweep was passed `--dry-run`: the tile shows, no lock is taken.

| Key | Held by | Meaning |
|---|---|---|
| `tickets:<tracker>:<project>` | `glorfindel`, `aule`, `anduin` | one ticket sweep per project |
| `mend:<repo path>` | `durin` | one mend sweep per repo |

A sweep dispatched by another (`rhovanion` → `anduin` → `glorfindel` / `aule`,
`moria` → `durin`) calls `start` and `end` as usual: it joins the outer run, so one
tile shows and a sweep never blocks itself.

## When the key is held (exit 3)

Another session is doing this work. Print the `locked:` line `sweep-run.py` gave, run
no later step, and run no `end`. No tile is made for the refused run. A locked stop
is **not an error**:

- a sweep that prints a verdict line, standalone or ridden, then prints
  `<Skill> — QUIET`; a dispatcher reads the `locked:` line to tell it from a quiet ride;
- under `/amon-sul` the ride counts as quiet, never as an error ride;
- `/moria` and `/rhovanion` record the row as `locked`, count it with the quiet
  rows, and go on to the next. `/rhovanion` leaves that project's cursor unmoved.

Never free another session's lock on your own. `sweep-run.py release` is for the
user to run when the holder is dead.

## End

Once `start` succeeded, **every way out of the skill runs `end`**, including early
stops, a gate answered `abort`, an error, and a dry run:

```bash
~/.claude/hooks/sweep-run.py end <skill> --verdict <stirred|quiet|error> --detail "<one short line>"
```

The verdict follows the **Stir rule** in `anduin/SKILL.md`, with one addition: a
gate or prompt the user answered by declining is `quiet`, not `error`.

## When it fails

Any other failure of `start` or `end` is one report line,
`Board: not recorded (<error>)`. The sweep goes on, without its lock if `start`
was what failed.

## Limits

- Locks are local to one machine.
- A run silent for 30 minutes, or waiting on the user for 24 hours, loses its lock.
- A run left without `end` keeps its lock while its session stays busy.
- Without `CLAUDE_CODE_SESSION_ID` (Codex) nothing is locked or shown.
- A single-ticket `/council`, `/celebrimbor` or `/narvi` takes no lock.
