#!/bin/bash
# Offline tests for halbarad-forge.sh — the GitHub PR / GitLab MR delta pass of /halbarad.
# HALBARAD_FORGE_FIXTURE_DIR feeds pre-recorded CLI answers (user.json,
# search-<qualifier>.json, <owner>_<repo>-<number>-<part>.json, or a `fail` file) so
# the real parse and cursor logic runs with no network and no gh. GitLab answers carry a gl- prefix
# (gl-user.json, gl-search-<author|reviewer>.json, gl-todos-<pending|done>.json,
# gl-<project-id>-<iid>-<notes|detail>.json). Run: bash halbarad-forge.test.sh
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
TOOL="$HERE/halbarad-forge.sh"
JIRA_TOOL="$HERE/halbarad-jira.sh" # serves the cursor and last verbs of every source
pass=0
fail=0
ROOT="$(mktemp -d)"
trap 'rm -rf "$ROOT"' EXIT

check() {
  if [[ "$2" == "$3" ]]; then echo "  ok  · $1"; pass=$((pass + 1))
  else echo "  FAIL · $1 — expected [$2] got [$3]"; fail=$((fail + 1)); fi
}

ME="larry"
VIV="viv"
DAN="dan"
CURSOR="2026-11-24T08:00:00Z"
NOW="2026-11-24T12:00:00Z"

at() { echo "2026-11-24T$1:00Z"; } # at <HH:MM>

pr() { # pr <repo> <number> <author> <state> <HH:MM updated> <title> — one search row
  echo "{\"number\":$2,\"title\":\"$6\",\"url\":\"https://github.com/$1/pull/$2\",\"state\":\"$4\",\"isDraft\":false,\"updatedAt\":\"$(at "$5")\",\"author\":{\"login\":\"$3\"},\"repository\":{\"nameWithOwner\":\"$1\"}}"
}

cmt() { # cmt <login> <HH:MM> <body> — an issue comment or an inline review comment
  echo "{\"user\":{\"login\":\"$1\"},\"created_at\":\"$(at "$2")\",\"body\":\"$3\"}"
}

rev() { # rev <login> <HH:MM> <state> <body>
  echo "{\"user\":{\"login\":\"$1\"},\"submitted_at\":\"$(at "$2")\",\"state\":\"$3\",\"body\":\"$4\"}"
}

evt() { # evt <event> <actor> <HH:MM> [<requested reviewer>]
  local target=""
  [[ -n "${4:-}" ]] && target=",\"requested_reviewer\":{\"login\":\"$4\"}"
  echo "{\"event\":\"$1\",\"created_at\":\"$(at "$3")\",\"actor\":{\"login\":\"$2\"}$target}"
}

push() { # push <login> <HH:MM> — one commit on the PR
  echo "{\"author\":{\"login\":\"$1\"},\"commit\":{\"author\":{\"name\":\"$1\"},\"committer\":{\"date\":\"$(at "$2")\"}}}"
}

put() { # put <fixture-dir> <repo> <number> <part> <json>
  echo "$5" >"$1/${2/\//_}-$3-$4.json"
}

blank() { # blank <fixture-dir> <repo> <number> — every part empty until a case fills it
  local part
  for part in comments reviews inline events commits; do put "$1" "$2" "$3" "$part" '[]'; done
  put "$1" "$2" "$3" checks '{"statusCheckRollup":[]}'
}

# A fixture world: seven PRs, five of which are news for the user.
#   app#1 mine · mention, changes requested, failed CI, an own comment to ignore
#   app#2 dan's · review asked of the user, a commit, a request for another reviewer
#   web#3 dan's · reaches the brief through a mention alone
#   app#4 mine · only my own comment after the cursor
#   app#5 mine · quiet since before the cursor
#   app#6 mine · merged by dan
#   web#8 dan's · reviewed by me earlier, a new commit
build_fixture() {
  local fx="$1"
  mkdir -p "$fx"
  echo "{\"login\":\"$ME\"}" >"$fx/user.json"
  local a b c d e f g
  a="$(pr acme/app 1 "$ME" open 11:20 "Crashlytics provider not overridden")"
  b="$(pr acme/app 2 "$DAN" open 11:10 "Tolgee key naming")"
  c="$(pr acme/web 3 "$DAN" open 11:00 "Queue check")"
  d="$(pr acme/app 4 "$ME" open 11:45 "My own edit only")"
  e="$(pr acme/app 5 "$ME" open 07:00 "Before the cursor")"
  f="$(pr acme/app 6 "$ME" closed 11:30 "Offline sync queue")"
  g="$(pr acme/web 8 "$DAN" open 11:05 "Retry policy")"
  echo "[$a,$d,$e,$f]" >"$fx/search-author.json"
  echo "[$b]" >"$fx/search-review-requested.json"
  echo "[$a,$c]" >"$fx/search-mentions.json"
  echo "[$g]" >"$fx/search-reviewed-by.json"
  blank "$fx" acme/app 1; blank "$fx" acme/app 2; blank "$fx" acme/web 3; blank "$fx" acme/app 4
  blank "$fx" acme/app 5; blank "$fx" acme/app 6; blank "$fx" acme/web 8
  put "$fx" acme/app 1 comments "[$(cmt $VIV 10:02 '@larry can you confirm the fix covers it'),$(cmt $ME 10:03 'my own note'),$(cmt $VIV 07:00 'old note before the cursor')]"
  put "$fx" acme/app 1 reviews "[$(rev $VIV 10:30 CHANGES_REQUESTED 'needs a test')]"
  put "$fx" acme/app 1 inline "[$(cmt $DAN 10:40 'rename this')]"
  put "$fx" acme/app 1 checks "{\"statusCheckRollup\":[{\"__typename\":\"CheckRun\",\"name\":\"test\",\"conclusion\":\"FAILURE\",\"completedAt\":\"$(at 11:00)\"},{\"__typename\":\"CheckRun\",\"name\":\"lint\",\"conclusion\":\"SUCCESS\",\"completedAt\":\"$(at 11:00)\"}]}"
  put "$fx" acme/app 2 events "[$(evt review_requested "$DAN" 09:20 "$ME"),$(evt review_requested "$DAN" 09:25 "$VIV")]"
  put "$fx" acme/app 2 commits "[$(push "$DAN" 11:00)]"
  put "$fx" acme/web 3 comments "[$(cmt $DAN 11:00 '@larry please check')]"
  put "$fx" acme/app 4 comments "[$(cmt $ME 11:45 'a note to myself')]"
  put "$fx" acme/app 5 comments "[$(cmt $VIV 07:00 'quiet since then')]"
  put "$fx" acme/app 6 events "[$(evt closed "$DAN" 11:30),$(evt merged "$DAN" 11:30)]"
  put "$fx" acme/web 8 commits "[$(push "$DAN" 11:05)]"
}

run() { # run <cursor-file> <now> [args...] — stdout is the JSON, rc is the tool's
  local cf="$1" now="$2"
  shift 2
  HALBARAD_CURSOR_FILE="$cf" HALBARAD_NOW="$now" HALBARAD_FORGE_FIXTURE_DIR="$FX" bash "$TOOL" "$@" 2>/dev/null
}

cursor_file() { mkdir -p "$ROOT/$1"; echo "$ROOT/$1/cursor.md"; } # one folder per case, so no stored list is shared

field() { jq -r --arg k "$1" ".items[] | select(.key == \$k) | $2" <<<"$out"; }

# ── 1 · the delta: which PRs are news, and why ──
FX="$ROOT/fx1"; build_fixture "$FX"
CF="$(cursor_file t1)"
echo "prs: $CURSOR" >"$CF"
out="$(run "$CF" "$NOW" prs)"
expected_keys='["acme/app#6","acme/app#1","acme/app#2","acme/web#8","acme/web#3"]'
check "items are the PRs others touched since the cursor, newest first, each once" "$expected_keys" "$(jq -c '[.items[].key]' <<<"$out")"
expected_kinds='["comment","changes_requested","inline_comment","ci"]'
check "app#1 lists others' activity only, in time order" "$expected_kinds" "$(field 'acme/app#1' '[.changes[].kind] | tojson')"
check "app#1 flags changes requested and failed CI" "true/true" "$(field 'acme/app#1' '"\(.changes_requested)/\(.ci_failed)"')"
expected_mention="1/viv/@larry can you confirm the fix covers it"
check "app#1 keeps the one mention after the cursor, with its quote" "$expected_mention" "$(field 'acme/app#1' '"\(.mentions | length)/\(.mentions[0].who)/\(.mentions[0].quote)"')"
check "app#2 is a review asked of the user, not their own PR" "true/true/false" "$(field 'acme/app#2' '"\(.review_requested_of_me)/\(.review_requested)/\(.authored)"')"
check "app#2 counts the request to the user and the commit, not the request for another reviewer" "review_requested,commit" "$(field 'acme/app#2' '[.changes[].kind] | join(",")')"
check "web#3 reaches the brief through the mention alone" "false/1" "$(field 'acme/web#3' '"\(.authored)/\(.mentions | length)"')"
check "app#6 reads merged, with one change by dan (the close is folded in)" "merged/merged/dan" "$(field 'acme/app#6' '"\(.state)/\([.changes[].kind] | join(","))/\(.changes[0].who)"')"
check "web#8 reaches the brief through the earlier review and the new commit" "commit" "$(field 'acme/web#8' '[.changes[].kind] | join(",")')"

# ── 2 · the cursor advances and the full list is kept for the drill-down ──
check "cursor moves to now" "prs: $NOW" "$(grep '^prs:' "$CF")"
check "the stored list is the full item list" "$expected_keys" \
  "$(HALBARAD_CURSOR_FILE="$CF" bash "$JIRA_TOOL" last get prs 2>/dev/null | jq -c '[.items[].key]')"

# ── 3 · a second run straight after reports nothing new ──
out2="$(run "$CF" "2026-11-24T12:01:00Z" prs)"
check "second run lists no item" "0" "$(jq '.items | length' <<<"$out2")"
check "second run leaves the cursor where the first put it" "prs: $NOW" "$(grep '^prs:' "$CF")"

# ── 4 · a gh failure leaves the cursor unmoved ──
FX="$ROOT/fx4"; build_fixture "$FX"; echo "timeout" >"$FX/fail"
CF4="$(cursor_file t4)"
echo "prs: $CURSOR" >"$CF4"
out4="$(run "$CF4" "$NOW" prs)"; rc=$?
check "failure exits 4" "4" "$rc"
check "failure names itself in the JSON" "prs/error/timeout" "$(jq -r '"\(.source)/\(.status)/\(.reason)"' <<<"$out4")"
check "failure does not move the cursor" "prs: $CURSOR" "$(grep '^prs:' "$CF4")"

# ── 5 · no cursor yet: a 24h window, then a cursor is set ──
FX="$ROOT/fx5"; build_fixture "$FX"
CF5="$(cursor_file t5)"
out5="$(run "$CF5" "$NOW" prs)"
check "first run looks back 24h" "2026-11-23T12:00:00Z" "$(jq -r '.since' <<<"$out5")"
check "first run writes a cursor" "prs: $NOW" "$(grep '^prs:' "$CF5")"

# ── 6 · window <hours> reads without touching any state ──
FX="$ROOT/fx6"; build_fixture "$FX"
CF6="$ROOT/t6/cursor.md" # its folder is never made: a window run must not make it
out6="$(run "$CF6" "$NOW" prs window 4)"
check "window looks back the hours it was given" "2026-11-24T08:00:00Z" "$(jq -r '.since' <<<"$out6")"
check "window lists the same items the cursor run did" "$expected_keys" "$(jq -c '[.items[].key]' <<<"$out6")"
absent="absent"; [[ -e "$ROOT/t6" ]] && absent="present"
check "window writes neither a cursor nor a stored list" "absent" "$absent"

# ── 7 · a missing gh is reported, not guessed at ──
CF7="$(cursor_file t7)"
out7="$(HALBARAD_CURSOR_FILE="$CF7" HALBARAD_NOW="$NOW" HALBARAD_GH=no-such-gh bash "$TOOL" prs 2>/dev/null)"; rc=$?
check "a missing gh exits 2" "2" "$rc"
check "a missing gh names the tool" "error/no-such-gh not found on PATH" "$(jq -r '"\(.status)/\(.reason)"' <<<"$out7")"

# ── 8 · bad arguments are usage errors ──
run "$CF" "$NOW" bogus >/dev/null; rc=$?
check "an unknown source exits 1" "1" "$rc"
run "$CF" "$NOW" prs window >/dev/null; rc=$?
check "window without hours exits 1" "1" "$rc"
run "$CF" "$NOW" prs window 0 >/dev/null; rc=$?
check "window of zero hours exits 1" "1" "$rc"

# ── GitLab fixtures: merge requests, under the same cursor rules ──
mr() { # mr <project-id> <iid> <ref> <author> <state> <HH:MM updated> <title>
  echo "{\"project_id\":$1,\"iid\":$2,\"references\":{\"full\":\"$3\"},\"author\":{\"username\":\"$4\"},\"state\":\"$5\",\"draft\":false,\"updated_at\":\"$(at "$6")\",\"title\":\"$7\",\"web_url\":\"https://gitlab.example/$3\"}"
}

todo() { # todo <action> <mr-json>
  echo "{\"action_name\":\"$1\",\"target\":$2}"
}

note() { # note <login> <HH:MM> <body> [<type>] — a human note; type DiffNote is an inline comment
  local type="null"
  [[ -n "${4:-}" ]] && type="\"$4\""
  echo "{\"author\":{\"username\":\"$1\"},\"created_at\":\"$(at "$2")\",\"system\":false,\"type\":$type,\"body\":\"$3\"}"
}

sysnote() { # sysnote <login> <HH:MM> <body> — a line GitLab writes itself
  echo "{\"author\":{\"username\":\"$1\"},\"created_at\":\"$(at "$2")\",\"system\":true,\"type\":null,\"body\":\"$3\"}"
}

gl() { # gl <fixture-dir> <name> <json>
  echo "$3" >"$1/gl-$2.json"
}

# A fixture world: eight MRs, five of which are news for the user. Project 7 is grp/app, 9 is grp/web.
#   app!11 mine · mention, changes requested, inline note, approval, commits, red pipeline, an own note
#   app!12 dan's · a review asked of the user and one asked of viv, a commit
#   web!13 dan's · reaches the brief through a pending mention todo
#   app!14 mine · only my own note after the cursor
#   app!15 mine · quiet since before the cursor
#   app!16 mine · merged by dan
#   web!17 dan's · only an "assigned" todo, which the pass does not follow
#   web!18 dan's · reaches the brief through a done directly-addressed todo
# The wording of "requested changes" and "merged" is GitLab's documented text; the live sample
# held neither, so those two lines rest on the docs. The others were read from real notes.
build_mr_fixture() {
  local fx="$1" m1 m2 m3 m4 m5 m6 m7 m8 ids
  mkdir -p "$fx"
  gl "$fx" user "{\"username\":\"$ME\"}"
  m1="$(mr 7 11 'grp/app!11' "$ME" opened 11:20 'Crashlytics provider not overridden')"
  m2="$(mr 7 12 'grp/app!12' "$DAN" opened 11:10 'Tolgee key naming')"
  m3="$(mr 9 13 'grp/web!13' "$DAN" opened 11:00 'Queue check')"
  m4="$(mr 7 14 'grp/app!14' "$ME" opened 11:45 'My own edit only')"
  m5="$(mr 7 15 'grp/app!15' "$ME" opened 07:00 'Before the cursor')"
  m6="$(mr 7 16 'grp/app!16' "$ME" merged 11:30 'Offline sync queue')"
  m7="$(mr 9 17 'grp/web!17' "$DAN" opened 11:40 'Only assigned')"
  m8="$(mr 9 18 'grp/web!18' "$DAN" opened 11:05 'Retry policy')"
  gl "$fx" search-author "[$m1,$m4,$m5,$m6]"
  gl "$fx" search-reviewer "[$m2]"
  gl "$fx" todos-pending "[$(todo mentioned "$m3")]"
  gl "$fx" todos-done "[$(todo mentioned "$m1"),$(todo directly_addressed "$m8"),$(todo assigned "$m7")]"
  for ids in 7-11 7-12 9-13 7-14 7-15 7-16 9-17 9-18; do gl "$fx" "$ids-notes" '[]'; done
  gl "$fx" 7-11-notes "[$(note $VIV 10:02 '@larry can you confirm the fix covers it'),$(note $ME 10:03 'my own note'),$(sysnote $VIV 10:30 'requested changes'),$(note $DAN 10:40 'rename this' DiffNote),$(sysnote $VIV 10:50 'approved this merge request'),$(sysnote $DAN 10:55 'added 2 commits'),$(note $VIV 07:00 'old note before the cursor')]"
  gl "$fx" 7-11-detail "{\"head_pipeline\":{\"status\":\"failed\",\"updated_at\":\"$(at 11:00)\"}}"
  gl "$fx" 7-12-notes "[$(sysnote $DAN 09:20 'requested review from @larry'),$(sysnote $DAN 09:25 'requested review from @viv'),$(sysnote $DAN 11:00 'added 1 commit')]"
  gl "$fx" 9-13-notes "[$(note $DAN 11:00 '@larry please check')]"
  gl "$fx" 7-14-notes "[$(note $ME 11:45 'a note to myself')]"
  gl "$fx" 7-14-detail '{"head_pipeline":{"status":"success","updated_at":"2026-11-24T11:45:00Z"}}'
  gl "$fx" 7-15-notes "[$(note $VIV 07:00 'quiet since then')]"
  gl "$fx" 7-16-notes "[$(sysnote $DAN 11:30 'merged')]"
  gl "$fx" 9-17-notes "[$(note $DAN 11:40 'a trap: assigned alone is no relation')]"
  gl "$fx" 9-18-notes "[$(note $DAN 11:05 '@larry thoughts?')]"
}

# ── 9 · the MR delta: which merge requests are news, and why ──
FX="$ROOT/gx9"; build_mr_fixture "$FX"
CF9="$(cursor_file t9)"
echo "mrs: $CURSOR" >"$CF9"
out="$(run "$CF9" "$NOW" mrs)"
expected_mr_keys='["grp/app!16","grp/app!11","grp/app!12","grp/web!18","grp/web!13"]'
check "items are the MRs others touched since the cursor, newest first, each once" "$expected_mr_keys" "$(jq -c '[.items[].key]' <<<"$out")"
expected_mr_kinds="comment,changes_requested,inline_comment,approved,commit,ci"
check "app!11 lists others' activity only, in time order" "$expected_mr_kinds" "$(field 'grp/app!11' '[.changes[].kind] | join(",")')"
check "app!11 flags changes requested and a red pipeline" "true/true" "$(field 'grp/app!11' '"\(.changes_requested)/\(.ci_failed)"')"
expected_mr_mention="1/viv/@larry can you confirm the fix covers it"
check "app!11 keeps the one mention after the cursor, with its quote" "$expected_mr_mention" "$(field 'grp/app!11' '"\(.mentions | length)/\(.mentions[0].who)/\(.mentions[0].quote)"')"
check "app!12 is a review asked of the user, not their own MR" "true/true/false" "$(field 'grp/app!12' '"\(.review_requested_of_me)/\(.review_requested)/\(.authored)"')"
check "app!12 counts the request to the user and the commit, not the request to viv" "review_requested,commit" "$(field 'grp/app!12' '[.changes[].kind] | join(",")')"
check "web!13 reaches the brief through the pending mention todo alone" "false/1" "$(field 'grp/web!13' '"\(.authored)/\(.mentions | length)"')"
check "web!18 reaches the brief through the done directly-addressed todo" "comment/1" "$(field 'grp/web!18' '"\([.changes[].kind] | join(","))/\(.mentions | length)"')"
check "app!16 reads merged, with one change by dan" "merged/merged/dan" "$(field 'grp/app!16' '"\(.state)/\([.changes[].kind] | join(","))/\(.changes[0].who)"')"

# ── 10 · each source keeps its own cursor and its own stored list ──
check "the mrs cursor moves to now" "mrs: $NOW" "$(grep '^mrs:' "$CF9")"
CF10="$(cursor_file t10)"
printf 'prs: %s\nmrs: %s\n' "$CURSOR" "$CURSOR" >"$CF10"
run "$CF10" "$NOW" mrs >/dev/null
check "an mrs run leaves the prs cursor where it was" "prs: $CURSOR" "$(grep '^prs:' "$CF10")"
check "the stored mrs list is the full item list" "$expected_mr_keys" \
  "$(HALBARAD_CURSOR_FILE="$CF10" bash "$JIRA_TOOL" last get mrs 2>/dev/null | jq -c '[.items[].key]')"

# ── 11 · a glab failure leaves the cursor unmoved ──
FX="$ROOT/gx11"; build_mr_fixture "$FX"; echo "timeout" >"$FX/fail"
CF11="$(cursor_file t11)"
echo "mrs: $CURSOR" >"$CF11"
out11="$(run "$CF11" "$NOW" mrs)"; rc=$?
check "an mrs failure exits 4" "4" "$rc"
check "an mrs failure names itself in the JSON" "mrs/error/timeout" "$(jq -r '"\(.source)/\(.status)/\(.reason)"' <<<"$out11")"
check "an mrs failure does not move the cursor" "mrs: $CURSOR" "$(grep '^mrs:' "$CF11")"

# ── 12 · window <hours> reads MRs without touching any state ──
FX="$ROOT/gx12"; build_mr_fixture "$FX"
out12="$(run "$ROOT/t12/cursor.md" "$NOW" mrs window 4)"
check "the MR window lists the same items the cursor run did" "$expected_mr_keys" "$(jq -c '[.items[].key]' <<<"$out12")"
absent="absent"; [[ -e "$ROOT/t12" ]] && absent="present"
check "the MR window writes neither a cursor nor a stored list" "absent" "$absent"

# ── 13 · a missing glab is reported, not guessed at ──
CF13="$(cursor_file t13)"
out13="$(HALBARAD_CURSOR_FILE="$CF13" HALBARAD_NOW="$NOW" HALBARAD_GLAB=no-such-glab bash "$TOOL" mrs 2>/dev/null)"; rc=$?
check "a missing glab exits 2" "2" "$rc"
check "a missing glab names the tool" "error/no-such-glab not found on PATH" "$(jq -r '"\(.status)/\(.reason)"' <<<"$out13")"

# ── Unread list: items stay until marked read ──
LATER="2026-11-24T13:00:00Z"
build_later_fixture() { # one new PR (web#9), and app#2 moves again with a second commit by dan
  local fx="$1" n m
  mkdir -p "$fx"
  echo "{\"login\":\"$ME\"}" >"$fx/user.json"
  n="$(pr acme/web 9 "$DAN" open 12:30 'A later PR')"
  m="$(pr acme/app 2 "$DAN" open 12:40 'Tolgee key naming')"
  echo '[]' >"$fx/search-author.json"; echo '[]' >"$fx/search-review-requested.json"
  echo '[]' >"$fx/search-mentions.json"; echo "[$n,$m]" >"$fx/search-reviewed-by.json"
  blank "$fx" acme/web 9; blank "$fx" acme/app 2
  put "$fx" acme/web 9 comments "[$(cmt $DAN 12:30 'first look')]"
  put "$fx" acme/app 2 commits "[$(push "$DAN" 12:40)]"
}
stored_keys() { HALBARAD_CURSOR_FILE="$1" bash "$JIRA_TOOL" last get "$2" 2>/dev/null | jq -c '[.items[].key]'; }

# ── 14 · a run that finds items adds them to the unread list; older ones are carried ──
FX="$ROOT/fx14a"; build_fixture "$FX"
CF14="$(cursor_file t14)"
echo "prs: $CURSOR" >"$CF14"
out14a="$(run "$CF14" "$NOW" prs)"
check "the first run carries an empty list from before" "array/0" "$(jq -r '"\(.carried | type)/\(.carried | length)"' <<<"$out14a")"
FX="$ROOT/fx14b"; build_later_fixture "$FX"
out14b="$(run "$CF14" "$LATER" prs)"
check "the later run's items are only the newly moved ones, newest first" '["acme/app#2","acme/web#9"]' "$(jq -c '[.items[].key]' <<<"$out14b")"
expected_carried='["acme/app#6","acme/app#1","acme/web#8","acme/web#3"]'
check "the unread items from the first run are carried, not repeated" "$expected_carried" "$(jq -c '[.carried[].key]' <<<"$out14b")"
expected_unread='["acme/app#2","acme/web#9","acme/app#6","acme/app#1","acme/web#8","acme/web#3"]'
check "the stored list holds every unread item once, newest first" "$expected_unread" "$(stored_keys "$CF14" prs)"
expected_app2="review_requested,commit,commit/true"
check "an item that moved again keeps its earlier changes and its review flag" "$expected_app2" \
  "$(HALBARAD_CURSOR_FILE="$CF14" bash "$JIRA_TOOL" last get prs | jq -r '.items[] | select(.key == "acme/app#2") | "\([.changes[].kind] | join(","))/\(.review_requested_of_me)"')"
check "the run's own item shows only the new change" "commit" "$(jq -r '.items[] | select(.key == "acme/app#2") | [.changes[].kind] | join(",")' <<<"$out14b")"

# ── 15 · an empty run keeps the unread list and still reports it ──
FX="$ROOT/fx15"; build_later_fixture "$FX"; echo '[]' >"$FX/search-reviewed-by.json"
out15="$(run "$CF14" "2026-11-24T14:00:00Z" prs)"
check "an empty run lists no new item" "0" "$(jq '.items | length' <<<"$out15")"
check "an empty run still carries every unread item" "$expected_unread" "$(jq -c '[.carried[].key]' <<<"$out15")"
check "an empty run leaves the stored list as it was" "$expected_unread" "$(stored_keys "$CF14" prs)"

# ── 16 · a failed run leaves the unread list alone ──
FX="$ROOT/fx16"; build_later_fixture "$FX"; echo "timeout" >"$FX/fail"
run "$CF14" "2026-11-24T14:30:00Z" prs >/dev/null
check "a failed run keeps the stored list" "$expected_unread" "$(stored_keys "$CF14" prs)"

# ── 17 · the window verb neither reads nor shows the unread list ──
FX="$ROOT/fx17"; build_later_fixture "$FX"
out17="$(run "$CF14" "$LATER" prs window 2)"
check "the window carries nothing" "0" "$(jq '.carried | length' <<<"$out17")"

# ── 18 · read empties one source's list and moves no cursor ──
printf 'prs: %s\nmrs: %s\n' "$NOW" "$NOW" >"$CF14"
echo '{"source":"mrs","status":"ok","items":[{"key":"g/p!1"}]}' | HALBARAD_CURSOR_FILE="$CF14" bash "$JIRA_TOOL" last put mrs
out18="$(run "$CF14" "$LATER" read prs)"; rc=$?
check "read prs reports how many it cleared" "ok/6" "$(jq -r '"\(.status)/\(.cleared)"' <<<"$out18")"
check "read exits 0" "0" "$rc"
check "read prs empties the prs list" "" "$(stored_keys "$CF14" prs)"
check "read prs leaves the mrs list" '["g/p!1"]' "$(stored_keys "$CF14" mrs)"
check "read moves no cursor" "$(printf 'prs: %s\nmrs: %s' "$NOW" "$NOW")" "$(cat "$CF14")"
out18b="$(run "$CF14" "$LATER" read prs)"
check "reading an empty list clears nothing and is no error" "ok/0" "$(jq -r '"\(.status)/\(.cleared)"' <<<"$out18b")"
FX="$ROOT/fx18"; build_fixture "$FX"
run "$CF14" "$NOW" prs >/dev/null
out18c="$(run "$CF14" "$LATER" read all)"
check "read all clears every source" "ok/all" "$(jq -r '"\(.status)/\(.source)"' <<<"$out18c")"
check "read all empties the mrs list too" "" "$(stored_keys "$CF14" mrs)"
check "after read, the next run does not bring the items back" "0/0" \
  "$(FX="$ROOT/fx18"; run "$CF14" "$LATER" prs | jq -r '"\(.items | length)/\(.carried | length)"')"

# ── 20 · an unreadable stored list fails the run loudly, and read clears it ──
FX="$ROOT/fx20"; build_later_fixture "$FX"
CF20="$(cursor_file t20)"
LAST20="$ROOT/t20/halbarad_last_prs.json"
echo "prs: $NOW" >"$CF20"
for broken in '{not json' '[]' '{"items": 5}'; do
  printf '%s' "$broken" >"$LAST20"
  out20="$(run "$CF20" "$LATER" prs)"; rc=$?
  check "a stored list reading [$broken] exits 4" "4/error" "$rc/$(jq -r .status <<<"$out20")"
  check "that failure moves no cursor" "prs: $NOW" "$(cat "$CF20")"
  check "that failure leaves the stored file for read to clear" "$broken" "$(cat "$LAST20")"
done
run "$CF20" "$LATER" read prs >/dev/null
check "read removes an unreadable stored list" "absent" "$([[ -e "$LAST20" ]] && echo present || echo absent)"
check "the run after that succeeds" "ok" "$(run "$CF20" "$LATER" prs | jq -r .status)"

# ── 21 · read needs a known source ──
run "$CF14" "$LATER" read >/dev/null; check "read with no source exits 1" "1" "$?"
run "$CF14" "$LATER" read bogus >/dev/null; check "read with an unknown source exits 1" "1" "$?"

echo
echo "halbarad-forge: $pass passed, $fail failed"
[[ "$fail" -eq 0 ]]
