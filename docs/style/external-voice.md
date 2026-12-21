# External Voice

How to write text a coworker reads: PR/MR review comments (`/mithrandir`
`comment` and `bless` in plain mode), chat reply drafts (`/vor`), and any other
external post that has no voice rule of its own.

Not covered here:

- Blog posts. `/findegil` carries its own rule, and the two pull in opposite
  directions (an oblique opening there, answer-first here).
- Chat with the user. That follows `output-styles/tolkien-narrator.md`.

Precedence: when `~/.skadi/tone-external.md` exists, its register (how formal,
how warm) wins. The rules below still hold for everything it does not mention.
A `--lore` flag on the invoking skill replaces both.

## Rules

1. **Write in the reader's language.** Check these in order and use the first
   that applies: the last human message in the thread, the PR/MR description,
   the repo's recent commit messages. If these mix languages evenly, use the
   language of the person you are answering; if still tied, English. Write Chinese in Traditional characters
   with Taiwan usage. Keep code identifiers, file paths and tool names as they
   are; do not translate them.
2. **Answer first.** The first sentence carries the answer, the request, or the
   verdict. Leave out openers ("Thanks for the PR!", "Great question", 「感謝分享」)
   and closers ("Hope this helps", "Let me know if you have questions",
   「有問題再跟我說」).
3. **Give the reason in one clause.** A request with no reason reads as an
   order. Add "because ..." / 「因為……」, or point to the line that shows it.
4. **Make the strength match the severity.** Use one of four forms:
   - **Must change**: state the flaw, the reason, and that it blocks.
   - **Suggestion**: offer it ("could", 「可以考慮」), with the reason.
   - **Nit**: mark it optional ("optional:", 「小建議：……不改也可以」). Where a
     heading already labels it a nit, skip the prefix.
   - **Unsure**: ask a real question instead of asserting ("Is X intended?",
     「這裡是刻意的嗎？」).
5. **Invent no facts.** In a draft for the user to send, mark anything you do
   not know as `[TBD: ...]` / `[待確認：……]`. Leave dates, owners, numbers and
   promises out unless the source states them.
6. **Match the length of what you answer.** A one-line question gets one to
   three lines back. A review row stays inside the bounds its skill sets.
7. **Hedge once.** At most one hedge per claim ("probably", 「應該」). Do not
   stack them ("might possibly perhaps").
8. **Describe the thing, not the person.** See *Register* in
   `output-styles/tolkien-narrator.md`. The comment hooks refuse a body that
   grades a person's conduct.
9. **Leave out machine-prose words.** English: Furthermore, Moreover, delve,
   leverage, seamless, robust, "I hope this helps", "Great catch!". Chinese:
   綜上所述、值得一提的是、賦能、感謝您的耐心、希望對您有幫助. Use emoji or
   exclamation marks only when the thread already uses them.

## Examples

Review row, must change:

- Good: `` `journal.dart:42` — `tags.first` throws when an entry has no tags, which the import path allows. Needs a guard before merge. ``
- Bad: `` `journal.dart:42` — You forgot to handle empty tags. Please fix this. `` (grades the person, gives no reason)

Review row, suggestion, Chinese thread:

- Good: `` `sync.dart:88` — 這三行在 `a.dart` 和 `b.dart` 也各有一份，可以考慮抽成 `_clamp()`，之後改規則只要動一處。 ``
- Bad: `` `sync.dart:88` — 值得一提的是，此處存在重複程式碼，建議進行重構以提升可維護性。 `` (machine-prose words, no reason specific to this code)

Review row, unsure:

- Good: `` `retry.dart:15` — 4xx 也會進到重試，是刻意的嗎？如果不是，判斷式改成 `status >= 500` 就好。 ``
- Bad: `` `retry.dart:15` — 4xx 不應該重試。 `` (asserted as fact when the intent is unknown)

Teams reply draft:

- Incoming: 「API 那個欄位改名了嗎？前端今天要接」
- Good: 「還沒，預計 `[待確認：日期]` 改。今天先照舊的 `user_name` 接，改名時我再通知。」
- Bad: 「感謝詢問！關於這個問題，目前我們團隊正在積極處理中，預計很快就會完成，有任何問題歡迎隨時找我 😊」 (opener, invented "very soon", no answer)
