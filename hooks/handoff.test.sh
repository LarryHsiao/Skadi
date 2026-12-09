#!/usr/bin/env bash
# Test for handoff.sh — exercises send/read/list against a temp HANDOFF_ROOT.
# Run by hand:  hooks/handoff.test.sh   (also runnable under /bin/bash 3.2)

set -u

HERE="$(cd "$(dirname "$0")" && pwd)"
HOOK="$HERE/handoff.sh"

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
export HANDOFF_ROOT="$TMP/handoff"

fail=0

# Write a message file directly with a timestamp N days in the past, so age
# tests don't need to wait on the system clock. Mirrors handoff.sh's own
# frontmatter shape and GNU/BSD date fallback (rhovanion-jira-probe.sh's idiom).
mk_old_message() {
  local channel="$1" days_ago="$2" from="$3" body="$4"
  local dir="$HANDOFF_ROOT/$channel"
  mkdir -p "$dir"
  local now epoch at fname
  now="$(date -u +%s)"
  epoch=$((now - days_ago * 86400))
  at="$(date -u -d "@$epoch" +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || date -u -r "$epoch" +%Y-%m-%dT%H:%M:%SZ)"
  fname="$(printf '%s' "$at" | tr ':' '-')"
  {
    printf -- '---\n'
    printf 'from: %s\n' "$from"
    printf 'at: %s\n' "$at"
    printf -- '---\n'
    printf '%s\n' "$body"
  } >"$dir/${fname}-${from}.md"
}

# Count the message files in a channel directory. An unmatched glob stays
# literal here (no nullglob), so the -e test filters the pattern itself; a
# missing directory therefore counts 0.
message_count() {
  local dir="$1" n=0 f
  for f in "$dir"/*.md; do
    [ -e "$f" ] && n=$((n + 1))
  done
  printf '%s\n' "$n"
}

check() {
  # check <name> <expected> <actual>
  local name="$1" expected="$2" actual="$3"
  if [ "$expected" = "$actual" ]; then
    echo "ok   $name"
  else
    echo "FAIL $name"
    echo "       expected: [$expected]"
    echo "       actual:   [$actual]"
    fail=1
  fi
}

# 1. send then read round-trips the body with from/at header.
printf 'hello world' | "$HOOK" send demo --from reviewer >/dev/null
thread="$("$HOOK" read demo)"
expected_from="from: reviewer"
check "read shows from header" "$expected_from" "$(printf '%s\n' "$thread" | grep '^from:')"
check "read shows body" "hello world" "$(printf '%s\n' "$thread" | grep 'hello world')"
check "read shows an at stamp" "1" "$(printf '%s\n' "$thread" | grep -c '^at: ')"

# 2. With no --from, the sender defaults to an 8-char session-id slice.
#    (The --from override itself is exercised by test 1, which sends as 'reviewer'.)
printf 'no flag here' | CLAUDE_CODE_SESSION_ID="0123456789abcdef" "$HOOK" send other >/dev/null
expected_default="from: 01234567"
check "default from is 8-char session slice" "$expected_default" \
  "$("$HOOK" read other | grep '^from:')"

# 3. list reports the right channel count after two channels.
expected_channels="2"
check "list shows two channels" "$expected_channels" \
  "$("$HOOK" list | grep -c '	')"
check "demo channel count is 1" "demo	1" \
  "$("$HOOK" list | grep '^demo' | cut -f1,2)"

# 4. read of a missing channel exits 0 with a notice (empty-container guard).
out="$("$HOOK" read nope)"; code=$?
check "missing channel exits 0" "0" "$code"
check "missing channel notice" "no messages in channel 'nope'" "$out"

# 5. channel name is sanitized/lowercased.
printf 'x' | "$HOOK" send "Feat/Foo Bar" >/dev/null
check "channel sanitized to lower + _" "feat_foo_bar	1" \
  "$("$HOOK" list | grep '^feat' | cut -f1,2)"

# 6. clear --all removes a channel regardless of age — today's original
#    unconditional wipe, now explicit; list no longer shows it, read notices.
printf 'bye' | "$HOOK" send temp >/dev/null
expected_clear="cleared 'temp' (1 message(s) removed)"
check "clear --all reports count removed" "$expected_clear" "$("$HOOK" clear temp --all --confirm)"
check "cleared channel gone from list" "" "$("$HOOK" list | grep '^temp' || true)"
check "cleared channel read shows notice" "no messages in channel 'temp'" \
  "$("$HOOK" read temp)"

# 7. clear of a missing channel reports no such channel.
expected_missing="no such channel 'ghost'"
check "clear missing channel notice" "$expected_missing" "$("$HOOK" clear ghost)"

# 8. clear with no flag defaults to pruning messages older than 3 days — a
#    freshly-sent message survives, the channel stays listed.
printf 'fresh' | "$HOOK" send prune-fresh >/dev/null
expected_prune_fresh="pruned 'prune-fresh' (0 of 1 message(s) removed, older than 3d)"
check "default clear keeps a fresh message" "$expected_prune_fresh" "$("$HOOK" clear prune-fresh --confirm)"
check "fresh channel still listed" "prune-fresh	1" \
  "$("$HOOK" list | grep '^prune-fresh' | cut -f1,2)"
"$HOOK" clear prune-fresh --all --confirm >/dev/null

# 9. A channel with one ancient message and one fresh one: read --older-than
#    previews just the old one, then a default clear removes only that one.
mk_old_message prune-mixed 10 archivist "an old note"
printf 'still relevant' | "$HOOK" send prune-mixed --from author >/dev/null
check "read --older-than previews only the old message" "from: archivist" \
  "$("$HOOK" read prune-mixed --older-than 1d | grep '^from:')"
expected_prune_mixed="pruned 'prune-mixed' (1 of 2 message(s) removed, older than 3d)"
check "default clear removes only the old message" "$expected_prune_mixed" \
  "$("$HOOK" clear prune-mixed --confirm)"
check "the fresh message survives" "from: author" \
  "$("$HOOK" read prune-mixed | grep '^from:')"
"$HOOK" clear prune-mixed --all --confirm >/dev/null

# 10. When every message in the channel is older than the cutoff, the emptied
#     channel directory is dropped too — no ghost 0-message channel in list.
mk_old_message prune-all-old 30 archivist "gone"
"$HOOK" clear prune-all-old --confirm >/dev/null
check "fully-pruned channel dropped from list" "" \
  "$("$HOOK" list | grep '^prune-all-old' || true)"

# 11. --older-than overrides the 3-day default.
mk_old_message prune-override 2 archivist "two days old"
expected_no_default="pruned 'prune-override' (0 of 1 message(s) removed, older than 3d)"
check "2-day-old message survives the 3d default" "$expected_no_default" \
  "$("$HOOK" clear prune-override --confirm)"
expected_override="pruned 'prune-override' (1 of 1 message(s) removed, older than 1d)"
check "--older-than 1d overrides the default and removes it" "$expected_override" \
  "$("$HOOK" clear prune-override --older-than 1d --confirm)"

# 12. --all and --older-than are mutually exclusive.
printf 'x' | "$HOOK" send prune-conflict >/dev/null
out="$("$HOOK" clear prune-conflict --all --older-than 1d 2>&1)"; code=$?
check "mutually exclusive flags exit 2" "2" "$code"
check "mutually exclusive flags message" \
  "usage: handoff.sh clear: --all and --older-than are mutually exclusive" "$out"
"$HOOK" clear prune-conflict --all --confirm >/dev/null

# 13. a malformed --older-than value is a usage error, not a numeric crash.
printf 'x' | "$HOOK" send prune-badarg >/dev/null
out="$("$HOOK" clear prune-badarg --older-than 30 2>&1)"; code=$?
check "bad --older-than value exits 2" "2" "$code"
check "bad --older-than value message" \
  "usage: handoff.sh clear: --older-than wants '<N>d' (e.g. 30d)" "$out"
"$HOOK" clear prune-badarg --all --confirm >/dev/null

# 14. read --older-than with nothing that old reports the age-specific notice.
printf 'x' | "$HOOK" send prune-readnotice >/dev/null
check "read --older-than notice when nothing matches" \
  "no messages older than 30d in channel 'prune-readnotice'" \
  "$("$HOOK" read prune-readnotice --older-than 30d)"
"$HOOK" clear prune-readnotice --all --confirm >/dev/null

# 15. Pickup consumes: a message poll prints is removed from the channel, so a
#     second poll by the same session finds nothing left to show.
SUB_A="aaaa1111bbbb2222"
"$HOOK" subscribe queue --session "$SUB_A" --from reader_a >/dev/null
printf 'take me' | "$HOOK" send queue --from writer >/dev/null
check "poll shows the message once" "take me" \
  "$("$HOOK" poll --session "$SUB_A" | grep 'take me' || true)"
expected_consumed="0"
check "the picked-up message is gone from the channel" "$expected_consumed" \
  "$(message_count "$HANDOFF_ROOT/queue")"

# 16. One consumer per message: with the first reader having taken it, a second
#     subscriber on the same channel receives nothing. This is the queue
#     semantics the design chose — asserted here so it cannot regress silently.
SUB_B="cccc3333dddd4444"
"$HOOK" subscribe queue --session "$SUB_B" --from reader_b >/dev/null
check "a second subscriber gets nothing after the first took it" "" \
  "$("$HOOK" poll --session "$SUB_B")"

# 17. A message skipped as the poller's own echo is NOT consumed — it was never
#     picked up, and the session it was written for is still owed it.
SUB_C="eeee5555ffff6666"
"$HOOK" subscribe echoes --session "$SUB_C" --from speaker >/dev/null
printf 'my own words' | "$HOOK" send echoes --from speaker >/dev/null
check "own echo is not shown" "" "$("$HOOK" poll --session "$SUB_C")"
expected_kept="1"
check "own echo survives the poll" "$expected_kept" \
  "$(message_count "$HANDOFF_ROOT/echoes")"
"$HOOK" clear echoes --all --confirm >/dev/null

# 18. A channel emptied by pickup leaves no ghost 0-message entry in list —
#     the same guarantee clear's prune already makes (test 10).
check "channel emptied by pickup dropped from list" "" \
  "$("$HOOK" list | grep '^queue' || true)"

# 19. The confirm gate: without --confirm, clear removes nothing and says so.
#     The skill's prose already asked for a confirmation and a model walked
#     past it, so the refusal lives here, where reasoning cannot reach it.
printf 'precious' | "$HOOK" send guarded >/dev/null
out="$("$HOOK" clear guarded --all 2>&1)"; code=$?
check "unconfirmed --all exits 2" "2" "$code"
check "unconfirmed --all names what it would remove" \
  "would clear 'guarded' (1 message(s)) — nothing removed" \
  "$(printf '%s' "$out" | head -1)"
check "unconfirmed --all removes nothing" "guarded	1" \
  "$("$HOOK" list | grep '^guarded	' | cut -f1,2)"

mk_old_message guarded-prune 30 archivist "old"
out="$("$HOOK" clear guarded-prune 2>&1)"; code=$?
check "unconfirmed prune exits 2" "2" "$code"
check "unconfirmed prune names what it would remove" \
  "would prune 'guarded-prune' (1 of 1 message(s), older than 3d) — nothing removed" \
  "$(printf '%s' "$out" | head -1)"
check "unconfirmed prune removes nothing" "guarded-prune	1" \
  "$("$HOOK" list | grep '^guarded-prune' | cut -f1,2)"

# A missing channel needs no confirmation — there is nothing to lose.
check "missing channel needs no confirm" "no such channel 'ghost2'" "$("$HOOK" clear ghost2)"

"$HOOK" clear guarded --all --confirm >/dev/null
"$HOOK" clear guarded-prune --all --confirm >/dev/null

# 20. send derives reply-channel from the sender's own repo, when it stands
#     in one — the field a hub channel's reader needs to route a reply back.
tmp_repo="$(mktemp -d)"
(
  cd "$tmp_repo" && git init -q
  mkdir -p sub && cd sub || exit
  printf 'hi' | CLAUDE_CODE_SESSION_ID="repotest01" "$HOOK" send inbox --from repo-sender >/dev/null
)
expected_reply="reply-channel: $(basename "$tmp_repo" | tr '[:upper:]' '[:lower:]')"
check "send derives reply-channel from repo basename" "$expected_reply" \
  "$("$HOOK" read inbox | grep '^reply-channel:')"
"$HOOK" clear inbox --all --confirm >/dev/null
rm -rf "$tmp_repo"

# 21. Outside any repo, no reply-channel field is written — absent, not a
#     usage error, per repo_channel's own contract.
tmp_norepo="$(mktemp -d)"
( cd "$tmp_norepo" \
    && printf 'hi' | CLAUDE_CODE_SESSION_ID="norepotest1" "$HOOK" send inbox2 --from norepo-sender >/dev/null )
expected_no_reply="0"
check "no reply-channel field outside a repo" "$expected_no_reply" \
  "$("$HOOK" read inbox2 | grep -c '^reply-channel:')"
"$HOOK" clear inbox2 --all --confirm >/dev/null
rm -rf "$tmp_norepo"

# 22. Words after the channel are the body; stdin is not read for it. A
#     caller whose stdin is left open (a Bash tool call) would otherwise hang
#     in cat, and words passed as arguments used to be dropped silently.
printf 'from stdin' | "$HOOK" send argbody --from argsender words as the body >/dev/null
expected_argbody="words as the body"
check "words after the channel are the body" "$expected_argbody" \
  "$("$HOOK" read argbody | grep -v '^$' | tail -n 1)"
"$HOOK" clear argbody --all --confirm >/dev/null

# 23. Flags may stand among the body words; only the words reach the body.
printf '' | "$HOOK" send argflags hello --from flagsender there >/dev/null
expected_argflags="hello there|from: flagsender"
check "flags among body words are parsed out" "$expected_argflags" \
  "$("$HOOK" read argflags | grep -v '^$' | tail -n 1)|$("$HOOK" read argflags | grep '^from:')"
"$HOOK" clear argflags --all --confirm >/dev/null

# 24. An empty body (no words, empty stdin) is refused: non-zero exit, a
#     line on stderr, and no file written.
printf '' | "$HOOK" send emptybody >/dev/null 2>"$TMP/empty.err"
empty_rc=$?
expected_empty="2|1|0"
check "empty body is refused and writes nothing" "$expected_empty" \
  "$empty_rc|$(grep -c 'empty' "$TMP/empty.err")|$(message_count "$HANDOFF_ROOT/emptybody")"

# Note: baton mode (/handoff send <channel> with no message) is the SKILL's
# job — it composes the body and pipes it to `send`, which this suite already
# covers. The composition itself is model-authored and cannot be shell-tested.

if [ "$fail" -eq 0 ]; then
  echo "--- all green ---"
else
  echo "--- failures above ---"
  exit 1
fi
