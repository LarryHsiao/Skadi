---
name: manwe
description: Use when a built UI component or screen needs weighing against what it should be — whether phrased as /manwe <target> [<spec>], or in plain words such as "does this look right", "check this against the mockup", "review the render". <target> is the built page or app view to weigh (a served http(s):// URL, or a Flutter app already running on a booted emulator/simulator — captured via feanor-flutter-shot, never auto-launched). <spec> is optional — a PNG, or an HTML page/URL rendered to one, or a Henneth-approved wireframe from the same working session. With a spec, shoots the target once and names the perceptual deltas against it, the same oracle Fëanor uses. Without one, reads the target's source beside at least one sibling component (same screen or widget family) and flags divergence in layout properties — padding, spacing, sizing, typography. A single pass, never a loop, and it never edits source — findings only. Reuses Fëanor's shot hooks; never launches a browser tab or a device itself. With --human, also renders a side-by-side comparison page (spec left, shot right, overlay slider) into Henneth, asks the human to confirm by eye, and carries their word beside the model's in the verdict.
purpose: Weighs a built UI component's render against a spec, or against a sibling's actual values when no spec exists, and reports findings without editing source.
user_invocable: true
stage: forge
composes: narya:dispatch
---

# Manwë

Farthest-sighted of the Valar, who from his throne on Taniquetil sees furthest
and clearest. This skill does not mend what it sees, as [Fëanor](../feanor/SKILL.md)
does — it only looks, and says plainly what does not match.

## What it needs

- **`<target>`** — the built page or app view, as a **browser-loadable URL** (a
  running dev server, a Henneth-served page, a `file://` URL) or a **Flutter app
  already running** on a booted emulator/simulator. You boot the device and
  navigate to the target screen; Manwë only captures it.
- **`<spec>`** (optional) — the ideal to weigh against: a **PNG**, an **HTML
  page/URL** (shot to a PNG first), or a Henneth wireframe already sitting in
  `~/.skadi/henneth/` from the same session's *Previews* step. Absent a
  spec, Manwë falls back to the sibling comparison below.
- **A prototype branch the ticket cites is a spec too.** Running it is the
  truest spec there is. Extract the branch's snapshot into the scratchpad (a
  `git archive` of the branch, not a checkout — the working tree stays
  untouched), start it on its own port, and shoot it as the spec. If the copy
  borrows the project's `node_modules` by symlink, give it its own vite
  `cacheDir`: a shared `node_modules/.vite` lets the running dev server and the
  prototype re-optimize each other's deps, and the prototype renders blank
  (`styled_default is not a function`).

## Before the first shot — a page behind a login

`feanor-shot.sh` drives a headless browser with no session, so an authenticated
page shoots as its sign-in screen. Check this before the first shot, not after
a blank verdict. Where a browser tab is already open and signed in (the
claude-in-chrome extension's tab, when installed), take the target from that
tab's own capture in place of the headless shot — Manwë still opens no tab of
its own. With
no such tab, say plainly that the page cannot be shot headless and ask the user
for a screenshot of the target — never weigh the sign-in page as though it were
the target.

## With a spec

**Resolve the spec from its source before saying a part has none.** When the
plan or ticket cites a design doc (an Outline page, a Figma URL or node), open
it and weigh every built state against the frames it draws, not only the
images already saved in the repo. Never state "no spec" from local assets
alone. If the doc cannot be opened, say so, ask for its frames, and report the
parts it may draw as not weighed, whatever a sibling comparison says of them.
The verdict names the parts it weighed and the parts that had no frame, so an
`ALIGNED` on one component is not read as an `ALIGNED` on the screen. One real
case: a pass weighed a group switch against eight images saved in the repo,
said the list chips had no spec, and reported `ALIGNED`; the cited design doc
drew the chips in two frames, and the built chip differed in size, radius,
label style and position.

**When the spec is a Figma node, weigh numbers, not only the picture.** Read
the node's metadata and design context (size, padding, radius, font size and
weight) and set them beside the build's source values for each component in
the shot, both literals on one line, as Fëanor's design-tool cross-check does
(*"When the spec comes from a design tool with an MCP"* in `feanor/SKILL.md`).
A perceptual `ALIGNED` does not stand against a numeric delta over 2 logical
px or a different type size. A value that flexes with its container is weighed
by its relationship, not its pixels (*Which values to take literally*, same
file). If the node cannot be read, say so and report its numeric properties
as not weighed. One real case: with the right frame in hand, a chip read as
close enough in the screenshots; the node's numbers beside the build's code
values showed it 6 px short in height, set in a different size and weight of
type, and about 64 px off the right edge.

1. Resolve the spec image once — copy a PNG as-is, or shoot an HTML/URL spec —
   exactly as Fëanor's *"Resolve the spec image once"* step does, into
   `~/.skadi/henneth/manwe-spec.png`.
2. Shoot `<target>` once into `~/.skadi/henneth/manwe-shot.png`, via
   `feanor-shot.sh` (web) or `feanor-flutter-shot.sh` (Flutter). If the hook exits
   non-zero, stop and fail loud — there is nothing to weigh. For a Flutter target
   whose source has moved since the app was last reloaded, reload it first
   (`~/.claude/hooks/flutter-daemon.sh reload`, the `/narya` skill) and shoot only
   on a `0` — a verdict weighed against a stale binary is worse than none.
3. Read both images and name the deltas — Fëanor's oracle (*"The oracle"* in
   `feanor/SKILL.md`): perceptual, not pixel diff; color, layout, proportion,
   spacing, presence, typography, ordered by how much each moves the eye.
4. Report `ALIGNED` (no material deltas) or `DELTAS` (the checklist) — one pass,
   no retry, no edit. A `DELTAS` verdict is a finding for the caller to act on or
   name as a knowing exception, not a defect Manwë fixes itself.

## Without a spec

1. Shoot `<target>` once, the same way, for a visual sanity check — obvious
   breakage (overflow, misalignment, a missing element) is worth naming even with
   no spec to measure against. Where an icon and a text share a row, measure both
   ink centres with `feanor-ink-centre.sh`, per Fëanor's *"Judge an icon and a
   text sharing a row by their ink"* rule, and flag a gap over 1 logical px. The
   sibling comparison below reads source values and cannot see this, because
   both boxes can sit centred while the glyphs do not.
2. Find at least one sibling of the component being weighed — another instance of
   the same widget in the same screen, or the same component family elsewhere in
   the working tree. Infer it from the target's source location; ask once if more
   than one plausible sibling exists and they disagree.
3. Read the sibling's actual current source values — not its name or intent —
   for the properties a reader expects to match: padding, margin, spacing, sizing,
   typography. This is the same discipline the Compliance Review's sibling-string
   check already applies to user-facing text, generalized to layout.
   When the target hands text to a **shared component's prop** (`helperText`,
   `label`, `caption`), the caller's props do not show how that text looks —
   the component may hardcode its own colour and size (a form helper in a grey
   tone at 12px, where the sibling used body text in the secondary colour).
   Read that component's source for the colour, size and typography it applies.
   Where both pages are open in a browser, compare their computed styles
   (`getComputedStyle` colour and font-size) rather than judging by eye.
4. Report `REASONABLE` (the shot looks sound and no compared property diverges) or
   `DIVERGENT` (name each divergent property, target's value beside the sibling's).

## With `--human` — the eye's double confirm

`/manwe <target> [<spec>] --human` runs the pass above unchanged, then puts the
verdict before the human's eye. Without the flag nothing below happens.

1. Take the pairs. One `<target> <spec>` pair, several of them, or captures
   already in the session (a flow of frames against their shots) — one page
   covers all. A pair with no spec or no shot yet is still listed.
2. Write a manifest to the scratchpad and render it:

       ~/.claude/hooks/manwe-compare.py <manifest.json>

   Manifest fields are in the hook's docstring: `slug` (target or feature — one
   page per run, never overwriting another's), `title`, and per pair `title`,
   `spec`, `shot`, optional `specLabel`/`shotLabel`, `specHint`/`shotHint`
   (what the human must do for a missing side, e.g. "choose a protocol and I'll
   shoot it"), and `notes` (the measured deltas from the pass). The hook writes
   `manwe-compare-<slug>.html` and copies the images into a
   `manwe-compare-<slug>/` folder beside it (cleared on each run of the same
   slug); the page draws spec left and shot right at the same CSS width, with a
   collapsible Overlay and opacity slider per pair.
   Where the spec and shot differ in device pixels (a 1024 lp PNG against a
   2048 px iPad shot) the page's equal widths already line up one logical px.
3. Print the page URL — the port is in `~/.skadi/henneth/.henneth-port` (boot
   `/henneth` first if it is absent): `http://localhost:<port>/manwe-compare-<slug>.html`.
4. Ask the human with `AskUserQuestion`: **Matches** or **Mismatch (describe)**.
5. Carry both words in the verdict line, the model's first and the human's beside
   it: `DELTAS (human: matches)`, `ALIGNED (human: mismatch — <their words>)`.
   The two may disagree; report the disagreement, do not settle it.

Still findings only — the flag adds an observer, not an editor.

## Notes

- **Single pass, not a loop.** Fëanor mends until aligned or capped; Manwë looks
  once and reports. Chase a `DELTAS` or `DIVERGENT` verdict by editing the source
  and re-running Manwë, or hand the fix to Fëanor when a spec is in hand and the
  loop is wanted.
- **The review reads, it does not write** — same rule as the Compliance Review's.
  A finding is surfaced, never silently patched.
- **Shots land in Henneth** the same way Fëanor's do, newest first, so the target
  and (when present) the spec sit side by side for the eye as well as the model.
- **Headless browser / Flutter requirements** are Fëanor's — see its *Notes* — since
  the same hooks are reused verbatim.
