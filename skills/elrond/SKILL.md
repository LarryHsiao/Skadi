---
name: elrond
description: Use when the user runs /elrond [idea], or asks in plain words whether an app or product idea is worth building ("should I build X", "evaluate this app idea", "next app"). Walks the idea through a fixed sequence — kill criteria, demand, substitutes, feasibility on real data, cost, boundaries with existing projects, monetization, a challenge round the model asks itself, then naming and recording — and writes the outcome into the idea's note in the knowledge base. Advisory; builds nothing.
purpose: Weighs a product idea through a fixed sequence of checks before any code is written.
user_invocable: true
args: "[idea name or note path]"
stage: plan
composes: remember:dispatch
---

# Elrond — Weigh an App Idea Before Building It

Elrond held the council at Rivendell that decided whether a venture should be
undertaken at all. This skill does the same for an app idea: it runs a fixed
sequence of checks, in an order where an early failure saves the later work.

## Why this skill exists

Planning Huginn (2026-12-08) showed two failure patterns:

1. **The order was driven by curiosity, not by what could kill the idea.**
   Substitutes were checked last; demand was never checked at all; no stop
   condition was set.
2. **Every correction of substance came from the user's follow-up questions,
   not from the model.** The model checked thoroughly *inside* the frame it was
   given and did not question the frame. This repeats the pattern recorded in
   the knowledge base at
   `work/claude-failures/recheck-the-prototype-premise.md`.

Step 7 (the challenge round) exists to fix pattern 2: the model asks the
user's kind of question itself, before the user has to.

## Arguments

- An idea name, or a path to its note in the knowledge base. With no argument,
  list unbuilt ideas from the knowledge base's `personal/projects/active/`
  (notes whose Status line says not built / 尚未展開 / pre-implementation) and
  ask which one.

## Before step 0: read, do not recall

Read the idea's note in full. Then read every note it links to that names a
decision (a "settled", "定案", or "verdict" line). Do not describe an idea or
a neighbouring project from memory.

## The sequence

Run the steps in order. Skip a step only when its own skip condition holds,
and carry the reason into the record (step 8). When a kill criterion from
step 0 fires, stop and go straight to step 8 to record it.

### 0. Kill criteria — before anything else

Ask the user for, or propose and get agreement on, 1–3 conditions under which
the idea is dropped or narrowed. Each must be checkable.

- Good: "If 3 of 5 people asked have never missed a deadline of this kind,
  drop it."
- Bad: "If it doesn't seem useful." (not checkable)

Precedent: `personal/projects/active/tw-revenue-drift-experiment.md`,
section 停損條件 — "decided in advance, not changed afterwards".

Record them, and re-read them at the end of every later step: each one has
fired, not fired, or is still unverified.

### 1. Who and what pain — and the cheapest evidence of demand

- Name the user as a person in a situation, not a demographic ("the person in
  the family who files the paperwork", not "adults 35–55").
- Name the cheapest evidence that the pain is real. Usually: ask 5 people a
  question about their past behaviour ("How did you find out about the last
  rule change that affected you?"), not about the future ("Would you use…?").
- **Do not run the interviews.** Write the question and the five kinds of
  people to ask, and mark demand `unverified` until the user reports back.

Skip only if the user is the sole intended user (a personal tool).

### 2. Substitutes — what the user does today instead

Check three kinds, in this order:

1. **Existing products.** Search; name each with what it covers and what it
   misses.
2. **General AI assistants.** What happens if the user asks ChatGPT or Claude
   once a month? Name three failure reasons, if any. The most important one to
   test: *can the user know what to ask?* A user cannot ask about something
   they do not know exists.
3. **Do-it-yourself.** What would a skilled user build, and what would it cost
   them per month?

If a substitute covers the core at no extra cost and the idea has no answer to
it, that is a kill signal — say so plainly.

### 3. Feasibility on real data

If the idea depends on outside data (feeds, APIs, scraping), fetch a real
sample today and run the prototype or a minimal script on it. Report counts,
not impressions: hits, how many are stale, duplicates, failures per source.

- Good: "69 hits; 49 (71%) already past; 13 duplicates of one event; 4 of 24
  government feeds returned 0 items."
- Bad: "The extractor mostly works."

Write fetched data and scripts to the scratchpad, never into a repo.
Skip if the idea needs no outside data.

### 4. Cost

- Split every figure into **measured** (counted today) and **assumed** (token
  rate, output length, price). Label each one.
- Quote model prices from the `claude-api` skill's table, with its cache date.
- **Only if the idea uses AI** (otherwise skip this bullet): for each
  feature, ask whether it adds a per-user AI call. A feature whose cost grows
  with users is a design decision to make now, not later.

### 5. Boundaries with existing projects and decisions

- List every project the idea touches (shared users, shared data, a planned
  integration). **Read each one's note before proposing anything about it.**
- List every earlier decision in the idea's own note. For each new proposal,
  check whether it contradicts one.
- When a proposal changes an earlier decision, do not overwrite the earlier
  text: add a dated amendment note at the old line pointing to the new section.

Example (Huginn): proposing "send regulation changes to insurance agents as
reasons to contact clients" contradicted Snotra's settled rule against
conversion prompts. This was only found after the user asked about the
relationship; this step makes reading Snotra's note mandatory first.

### 6. Monetization

Read `personal/projects/app-monetization-stance.md` first. Then run four tests:

| Test | Question | Fails when |
|---|---|---|
| Cadence | How often will a user open it? | Monthly subscription on an app used a few times a month |
| Cost basis | Does a paid limit match a real cost? | A quantity is capped where extra quantity costs nothing |
| Tax | Is the paid feature its own value, or the free core restricted? | Paid = free with a number lowered |
| Bypass | Can a free user reach the paid value another way? | Only an interface convenience separates paid from free |

For a bypass, name what cannot be reproduced on the free tier. It must be a
difference in data (e.g. each family member has their own location), not only
a difference in display (grouping).

**Only for Metis-family apps:** read `personal/projects/active/metis-iap.md`
and `metis-pro-conversion-hub.md`; state whether the app sells the shared
`pro` entitlement or only unlocks it.

### 7. Challenge round — the model asks first

Before presenting conclusions, ask and answer each question below against the
current plan. Show the question, the answer, and whether the plan changed.

1. **Skilled user:** If the user is already expert at the obvious substitute
   (an AI assistant, a spreadsheet), what is left for this app?
2. **Changed premise:** Which group does the plan assume cannot do something
   (elders cannot use AI, agents have no tool)? If that assumption flips, which
   feature loses its reason?
3. **Bypass:** For each paid feature, how would a free user get it anyway?
4. **Old decision:** Which earlier decision, in this note or a linked one, does
   the current plan quietly contradict?
5. **Wrong user:** Is the person who pays the same person who benefits? If not,
   who decides the purchase?
6. **Platform move:** What happens when a large platform (OS, AI assistant)
   ships this as a built-in? What is left?

A question whose answer changes the plan is the point of this step, not a
failure. If no answer changes anything, say so in one line.

### 8. Naming and recording

- **Naming (optional, last):** search the knowledge base and the skills
  directory for each candidate before proposing it. Report any existing use.
- **Recording:** write a dated section into the idea's note via `/remember`
  (update the existing note; do not create a second one). It must contain:
  - the kill criteria and their status (fired / not fired / unverified);
  - each step's result, or its skip reason, or "not reached" after an early
    stop;
  - a clear split between **settled** (the user said so in this session) and
    **proposed** (everything else) — never mark a proposal settled;
  - every `unverified` item with the cheapest way to verify it.

## Output in chat

Lead with the verdict: **build**, **narrow** (name the narrower version),
**verify first** (name the one check that decides it), or **drop**. Then the
step table, one row per step 0–8; a skipped step shows its skip reason as its
result:

| Step | Result | Status |
|---|---|---|
| 0 Kill criteria | … | ✅ / ⬜ / 🚫 |

Status: ✅ done · ⬜ not done, skipped, or unverified · 🚫 blocked, or the
idea killed here.

Then the challenge-round questions whose answers changed the plan.

## Rules

- Advisory only. Never create a repo, write code, or publish anything.
- Never run interviews or contact people; write the questions for the user.
- Do not spend API money without the user's go-ahead; name the estimated cost
  first.
- One idea per run.
