---
name: findegil
description: Use when the user runs /findegil <notes> [--en|--zh], or asks in plain words to turn notes into a blog post. Rewrites a set of notes into a blog post that reads as the author explaining something plainly rather than a press release — complete sentences, the first person where the author acted, a direct opening, uncertainty left unresolved, and a banlist of the phrases that mark machine prose. The author's own posts are the standard and win over the rule on voice; two or three questions go to the author before the first draft. Carries two rules: an English one and a Traditional Chinese port (not a translation — the banlist is language-specific and was rebuilt). Language defaults to the language the notes are written in. Renders to chat; never writes a file. Its defining constraint is that it invents nothing — no anecdote, feeling, or number absent from the notes — and closes by naming where the notes ran thin instead of filling the gap itself.
purpose: Rewrites notes into a blog post in the author's own plain voice, in English or Chinese, without inventing anything.
user_invocable: true
args: "<notes> [--en|--zh]"
stage: desk
---

# Findegil — The King's Writer

Findegil was the King's Writer in Gondor, who made the fair copy of the Red
Book. He copied faithfully; he did not embellish. That is the whole discipline
of this skill — the voice is the author's, and nothing enters the page that was not
in the notes.

## Arguments

`/findegil <notes> [--en|--zh]`

- `<notes>` — a path to a markdown or text file, or the notes pasted inline
  after the command. A path is read from disk; anything else is treated as the
  notes themselves.
- `--en` / `--zh` — which rule to apply. Mutually exclusive. When neither is
  given, pick the language the notes are predominantly written in. `--zh`
  produces Traditional Chinese.

If no notes are given, say so plainly and stop. Do not offer to invent a topic.

## Register override

This skill's output does **not** follow the `tolkien-narrator` output style.
That style governs chat replies; the artifact this skill produces is a blog post
in the author's own voice, and the two registers are far apart: a storyteller's
measured cadence against plain first-person explanation.

State nothing about this in the output. Simply write the post under the rule
below, and let the surrounding chat (the gaps list, any question you ask) keep
the ordinary register.

## Execution

1. Read the notes — from the path, or from what was pasted.
2. Pick the rule by flag, or by the notes' own language when no flag was given.
3. Read the voice samples, if any (see *Voice samples* below).
4. Ask the author what the notes leave out (see *Ask first* below), and wait for
   the answer.
5. Write the post under the rule, verbatim as it stands below. Do not paraphrase
   it into your own instructions. The samples outrank it on voice only: the
   invent-nothing rule and the banned marks still hold.
6. Render the post to chat inside a fenced block, so it can be copied whole.
7. Close with the gaps list described under *Gaps, not filler*.

## Ask first

Notes usually record what happened and leave out the author. Before writing, ask
two or three short questions, in one message, that only the author can answer:

- how they noticed the problem
- what they tried that did not work
- why they chose this option over another

Skip any the notes already answer, and skip the step when they answer all of
them. Treat the replies as part of the notes. When the author declines, or no one
is there to answer, write without them and put each on the gaps list.

- Good: 「你當時怎麼發現間隔一直停在 5 分鐘？」 — only the author knows.
- Bad: 「要不要多寫一點背景？」 — asks for permission, not for a fact.

## The rule — English

```
Rewrite these notes into a blog post.

Voice: mine, explaining something to a colleague. Plain and direct, a
little loose. Not a press release, and not a LinkedIn post doing an
impression of casual.

Keep every specific from the notes: names, numbers, dates, the exact command,
the thing that broke. The specifics are the post. If a fact isn't in the
notes, don't invent one: no made-up anecdotes, no feelings I didn't have,
no numbers I didn't measure, no commands I didn't run, no advice I didn't give.

Open by saying what the post is about and why I'm writing it. No staged
scene, no teaser.

Write complete sentences that say the thing directly. Don't chop them into
fragments for effect. Say "I" where I did, chose or thought something, and
don't add it where I didn't.

Where the notes leave something unsettled, leave it unsettled on the page:
"I think", "not sure yet", "this might be wrong". Don't resolve it for me.
That covers what I left open, not what you could not follow. Never mention
the notes inside the post; the reader has never seen them. If something in
them is unclear to you, keep it out of the post and name it in the gaps list
instead. Never guess at it on the page, and never drop it silently.

Never write: Furthermore. Moreover. Firstly. In conclusion. Delve. Leverage.
Landscape. Testament to. It's worth noting. At the end of the day.
Game-changer. Unlock. Seamless.

No em dashes, no "it's not X, it's Y", no clever line to close a paragraph.

Give it a plain title that says what it covers. No headings unless the notes
have genuinely separate parts, and then plain ones. End when the thought
ends: no summary paragraph, no call to action.
```

## The rule — Traditional Chinese

```
把以下筆記改寫成一篇部落格文章。

語氣：像我在跟同事說明一件事，直接、平實，可以口語一點。不是新聞稿，
也不是那種假裝很隨性的貼文。

筆記裡的細節全部保留：名字、數字、日期、指令、壞掉的那個東西。細節就
是文章本身。筆記裡沒有的事實不要自己補：不要編故事，不要寫我沒有的情緒，
不要生出我沒量過的數字，不要補我沒跑過的指令，也不要替我給建議。

開頭直接說這篇要講什麼、為什麼想寫，不要用一段演出來的場景開場。

用完整的句子把事情講清楚，不要為了效果把句子切碎。我做了什麼、為什麼
這樣選、我怎麼想，就用「我」寫出來；沒有這回事的句子，不要硬加「我」。
「其實」「不過」「呢」這類口語，唸起來順就可以用。

筆記裡沒想清楚的地方，就讓它留在那裡不要收尾，例如「我認為」「似乎」
「還不確定」「可能是我搞錯了」。不要幫我把話講滿。這指的是我自己沒想清楚
的事，不是你看不懂的地方。文章裡不要提到「筆記」，讀者沒看過那份東西；
你看不懂的地方不要寫進文章，改列到後面的缺口清單，不要在文章裡猜，
也不要就這樣默默丟掉。

不要出現這些詞：首先、其次、再者、綜上所述、總而言之、值得一提的是、
隨著⋯⋯的發展、在當今⋯⋯的時代、賦能、打造、助力、深耕、閉環、抓手、
顆粒度、無縫、痛點、賽道。

不要用破折號，不要用「不是 X，是 Y」的句型，段落結尾不要放金句。

標題平實，直接說這篇在講什麼。除非筆記本身就分成幾件事，否則不要下
小標；要下也用平實的。想完就停，不要總結段，不要呼籲讀者做什麼。
```

## Voice samples

The rule describes a voice; samples show it, and they are the standard. Take them
from the first of these that exists:

1. The samples, and the log of the author's corrections, that the current repo's
   `CLAUDE.md` names under *Writing Voice*.
   Read all of them, whatever their language.
2. `~/.skadi/voice/blog/`: list its `.md` and `.txt` files, and read the three
   most recently modified ones whose language matches the chosen rule.

If neither source yields a file, skip this step and say nothing about it.

Use the samples for voice only: how they explain, how often they say "I" or
「我」, sentence length, which connectives the author reaches for, how often they
hedge. Do not copy their typos. Never carry a fact, name, number or anecdote from
a sample into the post; the invent-nothing rule covers samples as much as
anything else. Where a sample and the rule disagree on voice (the samples run
longer sentences, say), the sample wins. The invent-nothing rule and the banned
marks hold even where a sample does otherwise.

When the author corrects the wording and the repo names a correction log, show the
before and after in chat as an entry ready for that log. This skill does not write
it.

## Why the Chinese rule is a port, not a translation

One line could not survive a straight translation and was rebuilt, and one exists
only in Chinese. Keep both; do not "correct" the Chinese back toward the English.

- **The banlist is a different list.** *Furthermore* and *delve* have no Chinese
  counterparts. Chinese machine prose marks itself differently: the enumerating
  首先／其次／再者, the closing 綜上所述, and the deck-speak of 賦能、賽道、
  抓手、顆粒度.
- **The line on 其實, 不過 and 呢 is Chinese only.** The author's own posts use
  them to sound spoken, and English has no matching set of words.

The two rules that carry the most weight — invent nothing, and the specifics
are the post — are language-independent and stand identical in both.

## Why this banlist differs from the chat style

`output-styles/tolkien-narrator.md` bans machine-prose phrases too, but
deliberately does **not** ban 首先／其次／再者 or 顆粒度. In conversation those
read as ordinary formal Chinese — closer to plain "first, second, third" than
to a tic — and banning them there would suppress normal structured writing
rather than machine prose.

In a blog post the mechanical 首先／其次 enumeration *is* the tell, so this
rule bans them and the chat style does not. Same words, opposite verdicts,
different surfaces. Keep them apart; a future reader tidying one list to match
the other would break whichever surface they moved.

## Gaps, not filler

The no-invention rule only holds if a thin patch in the notes has somewhere to
go other than the page. After the post, list every place the notes ran out —
a claim with no number behind it, a step whose outcome was never recorded, a
name left blank — and every passage you could not interpret, such as a figure
whose units did not resolve. Both kinds belong on this list; neither belongs
in the post.

Keep it to a few lines, in the ordinary chat register:

```
Gaps — the notes did not say:
- how long the first mirror run actually took
- whether the VPS provider was named
```

An empty list is a fine result; say so in one line rather than manufacturing an
entry. If the notes were thin enough that the post is mostly connective tissue,
say that plainly instead of padding it out.

## Not in scope

- **Writing a file.** The post renders to chat and the author places it. Writing
  into a blog repository was considered and deferred: that repository lies
  outside this session's directory, so a file destination would need a second
  session and a handoff.
- **Simplified Chinese.** `--zh` is Traditional. A Simplified rule would need
  its own banlist pass, not a character conversion.
- **Publishing anywhere.** This skill renders text. It posts nothing.
