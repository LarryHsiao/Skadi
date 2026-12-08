#!/bin/bash
# Offline tests for legolas-fetch.sh. LEGOLAS_JIRA_FIXTURE_DIR feeds recorded
# REST answers (myself.json, issue-<KEY>.json, comments-<KEY>.json,
# remotelink-<KEY>.json, children-<PARENT>.json, or a `fail` file), so the real
# parse runs with no network. Run: bash hooks/legolas-fetch.test.sh
set -uo pipefail

TOOL="$(cd "$(dirname "$0")" && pwd)/legolas-fetch.sh"
pass=0
fail=0
ROOT="$(mktemp -d)"
trap 'rm -rf "$ROOT"' EXIT
export LEGOLAS_JIRA_URL="https://jira.example.test"
export LEGOLAS_DONE_STATUSES_FILE="$ROOT/no-such-list.json"
export LEGOLAS_SNAPSHOT_FILE="$ROOT/scratch-snapshots.json"

check() {
  if [[ "$2" == "$3" ]]; then echo "  ok  · $1"; pass=$((pass + 1))
  else echo "  FAIL · $1 — expected [$2] got [$3]"; fail=$((fail + 1)); fi
}

ME="me-account"

issue_json() { # issue_json <key> <summary> <status> <category> <priority> <parent-key|-> <links-json> <description-json>
  local parent="null"
  [[ "$6" != "-" ]] && parent="{\"key\":\"$6\"}"
  echo "{\"key\":\"$1\",\"fields\":{\"summary\":\"$2\",\"status\":{\"name\":\"$3\",\"statusCategory\":{\"key\":\"$4\"}},\"priority\":{\"name\":\"$5\"},\"issuetype\":{\"name\":\"Sub-task\"},\"assignee\":{\"accountId\":\"$ME\",\"displayName\":\"Larry Hsiao\"},\"parent\":$parent,\"issuelinks\":$7,\"description\":$8}}"
}

link() { # link <type> <inward|outward> <key> <status> <category>
  local phrase_in phrase_out
  case "$1" in
    Blocks) phrase_in="is blocked by"; phrase_out="blocks" ;;
    *) phrase_in="relates to"; phrase_out="relates to" ;;
  esac
  echo "{\"type\":{\"name\":\"$1\",\"inward\":\"$phrase_in\",\"outward\":\"$phrase_out\"},\"${2}Issue\":{\"key\":\"$3\",\"fields\":{\"summary\":\"linked $3\",\"status\":{\"name\":\"$4\",\"statusCategory\":{\"key\":\"$5\"}},\"priority\":{\"name\":\"High\"}}}}"
}

build_world() {
  local fx="$1"
  mkdir -p "$fx"
  echo "{\"accountId\":\"$ME\",\"displayName\":\"Larry Hsiao\"}" >"$fx/myself.json"
  local desc='{"type":"doc","content":[{"type":"paragraph","content":[{"type":"inlineCard","attrs":{"url":"https://jubo.getoutline.com/doc/prd-roles-abc"}},{"type":"text","text":" see https://example.test/spec."},{"type":"inlineCard","attrs":{"url":"https://jira.example.test/browse/PSG-77#icft=PSG-77"}},{"type":"inlineCard","attrs":{"url":"https://jira.example.test/browse/PSG-77"}}]}]}'
  local links
  links="[$(link Blocks inward PSG-20 "In Progress" indeterminate),$(link Blocks outward PSG-30 "To Do" new),$(link Relates inward PSG-40 "Done" "done")]"
  issue_json PSG-10 "Map roles" "In Progress" indeterminate Medium PSG-1 "$links" "$desc" >"$fx/issue-PSG-10.json"
  echo '{"comments":[{"author":{"accountId":"mina-account","displayName":"Mina Huang"},"created":"2026-12-07T10:55:00.000+0800","body":{"type":"doc","content":[{"type":"paragraph","content":[{"type":"text","text":"design here","marks":[{"type":"link","attrs":{"href":"https://www.figma.com/design/XYZ/Roles"}}]},{"type":"text","text":" and again https://jubo.getoutline.com/doc/prd-roles-abc"}]}]}},{"author":{"accountId":"me-account","displayName":"Larry Hsiao"},"created":"2026-12-08T09:00:00.000+0800","body":{"type":"doc","content":[{"type":"paragraph","content":[{"type":"text","text":"answered"}]}]}}]}' >"$fx/comments-PSG-10.json"
  echo '[{"object":{"title":"Swagger","url":"https://api.example.test/swagger"}}]' >"$fx/remotelink-PSG-10.json"
  echo "{\"issues\":[$(issue_json PSG-12 "Child of ten" "To Do" new Highest PSG-10 "[]" null)]}" >"$fx/children-PSG-10.json"
  issue_json PSG-1 "Role mapping epic" "Design To Do" new High - "[]" '{"type":"doc","content":[{"type":"paragraph","content":[{"type":"text","text":"PRD https://jubo.getoutline.com/doc/prd-roles-abc"}]}]}' >"$fx/issue-PSG-1.json"
  echo '{"comments":[]}' >"$fx/comments-PSG-1.json"
  echo '[{"object":{"title":"Figma flow","url":"https://figma.com/board/FLOW"}}]' >"$fx/remotelink-PSG-1.json"
  { # two pages: the second is reached through nextPageToken
    echo '{"nextPageToken":"p2","issues":['
    issue_json PSG-11 "Sibling later" "To Do" new Low PSG-1 "[$(link Blocks inward PSG-10 "In Progress" indeterminate)]" null
    echo ','
    issue_json PSG-10 "Map roles" "In Progress" indeterminate Medium PSG-1 "[]" null
    echo ']}'
  } >"$fx/children-PSG-1.json"
  echo "{\"issues\":[$(issue_json PSG-9 "Sibling earlier" "Done" "done" Medium PSG-1 "[]" null)]}" >"$fx/children-PSG-1-p2.json"
}

echo "== dependencies =="
FX="$ROOT/world"
build_world "$FX"
out="$(LEGOLAS_JIRA_FIXTURE_DIR="$FX" bash "$TOOL" psg-10)"
code=$?
expected_code="0"
check "a ticket with a parent exits 0" "$expected_code" "$code"
expected_waits="PSG-20"
check "an inward Blocks link is waits_on" "$expected_waits" "$(jq -r '[.links[] | select(.dependency=="waits_on") | .key] | join(",")' <<<"$out")"
expected_blocks="PSG-30"
check "an outward Blocks link is blocks" "$expected_blocks" "$(jq -r '[.links[] | select(.dependency=="blocks") | .key] | join(",")' <<<"$out")"
expected_relates="null|relates to"
check "a Relates link carries no dependency" "$expected_relates" "$(jq -r '.links[] | select(.key=="PSG-40") | "\(.dependency)|\(.relation)"' <<<"$out")"
expected_linked_status="In Progress|indeterminate|High"
check "a linked issue carries its status and priority" "$expected_linked_status" "$(jq -r '.links[] | select(.key=="PSG-20") | "\(.status.name)|\(.status.category)|\(.priority)"' <<<"$out")"

echo "== family =="
expected_parent="PSG-1|High|new"
check "the parent carries its key, priority and category" "$expected_parent" "$(jq -r '.parent | "\(.key)|\(.priority)|\(.status.category)"' <<<"$out")"
expected_siblings="PSG-9,PSG-11"
check "siblings span both pages, exclude the ticket itself, in key order" "$expected_siblings" "$(jq -r '[.siblings[].key] | join(",")' <<<"$out")"
expected_sibling_wait="PSG-10"
check "a sibling's own links are kept" "$expected_sibling_wait" "$(jq -r '.siblings[] | select(.key=="PSG-11") | .links[0].key' <<<"$out")"
expected_children="PSG-12|Highest|new"
check "the ticket's own children are listed with priority and category" "$expected_children" "$(jq -r '[.children[] | "\(.key)|\(.priority)|\(.status.category)"] | join(",")' <<<"$out")"
expected_untruncated="0"
check "nothing cut -> truncated is empty" "$expected_untruncated" "$(jq -r '.truncated | length' <<<"$out")"
expected_me_name="Larry Hsiao"
check "the answer names the user, from /myself" "$expected_me_name" "$(jq -r '.me' <<<"$out")"
expected_mine="true"
check "assignee_is_me matches the caller's account" "$expected_mine" "$(jq -r '.assignee_is_me' <<<"$out")"
expected_url="https://jira.example.test/browse/PSG-10"
check "the ticket carries its browse url" "$expected_url" "$(jq -r '.url' <<<"$out")"
expected_comment="Mina Huang|false|true"
check "comments carry their author and whether it is the user" "$expected_comment" "$(jq -r '"\(.comments[0].author)|\(.comments[0].author_is_me)|\(.comments[1].author_is_me)"' <<<"$out")"

echo "== classification =="
expected_class="PSG-10:blocked:true|PSG-12:ready:true|PSG-9:done:false|PSG-11:blocked:false"
check "the answer carries the family's sorting, critical first" "$expected_class" "$(jq -r '[.classification.items[] | "\(.key):\(.state):\(.critical)"] | join("|")' <<<"$out")"

echo '["In Progress", 42]' >"$ROOT/done-enough.json"
out_enough="$(LEGOLAS_DONE_STATUSES_FILE="$ROOT/done-enough.json" LEGOLAS_JIRA_FIXTURE_DIR="$FX" bash "$TOOL" PSG-10)"
expected_enough="PSG-12:ready|PSG-10:done|PSG-11:ready"
check "a done-enough list (non-strings skipped) frees PSG-10 and so PSG-11" "$expected_enough" "$(jq -r '[.classification.items[] | select(.key != "PSG-9") | "\(.key):\(.state)"] | join("|")' <<<"$out_enough")"
echo 'not json' >"$ROOT/broken.json"
out_broken="$(LEGOLAS_DONE_STATUSES_FILE="$ROOT/broken.json" LEGOLAS_JIRA_FIXTURE_DIR="$FX" bash "$TOOL" PSG-10)"
expected_broken="blocked"
check "a malformed list reads as none" "$expected_broken" "$(jq -r '.classification.items[] | select(.key=="PSG-10") | .state' <<<"$out_broken")"
echo '{"names":["In Progress"]}' >"$ROOT/not-a-list.json"
out_object="$(LEGOLAS_DONE_STATUSES_FILE="$ROOT/not-a-list.json" LEGOLAS_JIRA_FIXTURE_DIR="$FX" bash "$TOOL" PSG-10)"
expected_object="blocked"
check "a JSON value that is not a list reads as none" "$expected_object" "$(jq -r '.classification.items[] | select(.key=="PSG-10") | .state' <<<"$out_object")"

echo "== snapshot =="
FX5="$ROOT/moving"
cp -R "$FX" "$FX5"
SNAP="$ROOT/snapshots.json"
first="$(LEGOLAS_SNAPSHOT_FILE="$SNAP" LEGOLAS_NOW="2026-12-07T01:00:00Z" LEGOLAS_JIRA_FIXTURE_DIR="$FX5" bash "$TOOL" PSG-10)"
expected_first="null|0|blocked"
check "the first run has no previous run and nothing unblocked, and records PSG-10 blocked" "$expected_first" \
  "$(jq -r '"\(.previous_run)|\(.unblocked | length)"' <<<"$first")|$(jq -r '."PSG-10".states."PSG-10"' "$SNAP")"
jq -c '(.fields.issuelinks[] | select(.inwardIssue.key=="PSG-20") | .inwardIssue.fields.status) = {"name":"Done","statusCategory":{"key":"done"}}' \
  "$FX5/issue-PSG-10.json" >"$FX5/next.json" && mv "$FX5/next.json" "$FX5/issue-PSG-10.json"
second="$(LEGOLAS_SNAPSHOT_FILE="$SNAP" LEGOLAS_NOW="2026-12-08T01:00:00Z" LEGOLAS_JIRA_FIXTURE_DIR="$FX5" bash "$TOOL" PSG-10)"
expected_second="2026-12-07T01:00:00Z|PSG-10:PSG-20|2026-12-08T01:00:00Z"
check "a blocker finished since the last run frees PSG-10, naming it" "$expected_second" \
  "$(jq -r '"\(.previous_run)|\([.unblocked[] | "\(.key):\(.freed_by | join(","))"] | join(" "))"' <<<"$second")|$(jq -r '."PSG-10".taken_at' "$SNAP")"
blocked_dir="$ROOT/a-file-not-a-dir"
touch "$blocked_dir"
third="$(LEGOLAS_SNAPSHOT_FILE="$blocked_dir/snapshots.json" LEGOLAS_JIRA_FIXTURE_DIR="$FX5" bash "$TOOL" PSG-10)"
code=$?
expected_unwritable="0|true|PSG-10"
check "an unwritable snapshot path is named, and the report still stands" "$expected_unwritable" \
  "$code|$(jq -r '.snapshot_error != null' <<<"$third")|$(jq -r '.key' <<<"$third")"

echo '{"PSG-10": 5}' >"$ROOT/odd-snapshots.json"
odd="$(LEGOLAS_SNAPSHOT_FILE="$ROOT/odd-snapshots.json" LEGOLAS_NOW="2026-12-08T02:00:00Z" LEGOLAS_JIRA_FIXTURE_DIR="$FX5" bash "$TOOL" PSG-10)"
code=$?
expected_odd="0|null|2026-12-08T02:00:00Z"
check "a stored snapshot of the wrong shape reads as none and is replaced" "$expected_odd" \
  "$code|$(jq -r '.previous_run' <<<"$odd")|$(jq -r '."PSG-10".taken_at' "$ROOT/odd-snapshots.json")"

MODULE="$(dirname "$TOOL")/legolas_fetch.py"
rm -f "$ROOT/scratch-snapshots.json"
direct="$(env -u LEGOLAS_SNAPSHOT_FILE LEGOLAS_JIRA_FIXTURE_DIR="$FX5" python3 "$MODULE" PSG-10)"
expected_unkept="null|0|absent"
check "no snapshot path -> nothing compared, nothing written" "$expected_unkept" \
  "$(jq -r '"\(.previous_run)|\(.unblocked | length)"' <<<"$direct")|$([[ -e "$ROOT/scratch-snapshots.json" ]] && echo present || echo absent)"

echo "== urls =="
expected_outline="https://jubo.getoutline.com/doc/prd-roles-abc|PSG-10 description"
check "an inline-card Outline link keeps its first sighting" "$expected_outline" "$(jq -r '[.urls[] | select(.kind=="outline")] | .[0] | "\(.url)|\(.source)"' <<<"$out")"
expected_outline_count="1"
check "the same Outline url in three places is listed once" "$expected_outline_count" "$(jq -r '[.urls[] | select(.kind=="outline")] | length' <<<"$out")"
expected_figma="https://www.figma.com/design/XYZ/Roles,https://figma.com/board/FLOW"
check "Figma links come from a link mark and the parent's remote link" "$expected_figma" "$(jq -r '[.urls[] | select(.kind=="figma") | .url] | join(",")' <<<"$out")"
expected_bare="https://example.test/spec"
check "a bare url in text loses its trailing full stop" "$expected_bare" "$(jq -r '[.urls[] | select(.url | startswith("https://example.test")) | .url] | join(",")' <<<"$out")"
expected_jira="jira|https://jira.example.test/browse/PSG-77|1"
check "a link to this Jira is kind jira, fragment dropped, listed once" "$expected_jira" "$(jq -r '[.urls[] | select(.kind=="jira")] | "\(.[0].kind)|\(.[0].url)|\(length)"' <<<"$out")"
expected_remote_source="PSG-10 remote link: Swagger"
check "a remote link names its source" "$expected_remote_source" "$(jq -r '.urls[] | select(.url=="https://api.example.test/swagger") | .source' <<<"$out")"

echo "== no parent =="
FX2="$ROOT/orphan"
mkdir -p "$FX2"
echo '{}' >"$FX2/myself.json"
issue_json PSG-50 "Lone ticket" "To Do" new Low - "[]" null | jq -c '.fields.assignee = null' >"$FX2/issue-PSG-50.json"
echo '{"comments":[]}' >"$FX2/comments-PSG-50.json"
echo '[]' >"$FX2/remotelink-PSG-50.json"
echo "{\"issues\":[$(issue_json PSG-51 "Child" "To Do" new Low PSG-50 "[]" null)]}" >"$FX2/children-PSG-50.json"
out="$(LEGOLAS_JIRA_FIXTURE_DIR="$FX2" bash "$TOOL" PSG-50)"
expected_orphan="null|0|PSG-51|0"
check "no parent -> parent null, no siblings, children listed, no urls" "$expected_orphan" "$(jq -r '"\(.parent)|\(.siblings | length)|\(.children[0].key)|\(.urls | length)"' <<<"$out")"
expected_unknown_me="false"
check "unassigned, and no account id from /myself -> assignee_is_me false" "$expected_unknown_me" "$(jq -r '.assignee_is_me' <<<"$out")"

echo "== truncation =="
FX4="$ROOT/long"
cp -R "$FX2" "$FX4"
echo '{"total":300,"comments":[]}' >"$FX4/comments-PSG-50.json"
echo "{\"nextPageToken\":\"again\",\"issues\":[$(issue_json PSG-51 "Child" "To Do" new Low PSG-50 "[]" null)]}" >"$FX4/children-PSG-50.json"
cp "$FX4/children-PSG-50.json" "$FX4/children-PSG-50-again.json"
out="$(LEGOLAS_JIRA_FIXTURE_DIR="$FX4" bash "$TOOL" PSG-50)"
expected_truncated="comments of PSG-50: first 0 of 300,children of PSG-50: first 5 only"
check "a long thread and a children list past the page cap are both named" "$expected_truncated" "$(jq -r '.truncated | join(",")' <<<"$out")"

echo "== layers =="
FX6="$ROOT/layers"
build_world "$FX6"
echo "{\"issues\":[$(issue_json PSG-9 "[BE] Other layer" "To Do" new Medium PSG-1 "[]" null | jq -c '.fields.assignee = {"accountId":"mina-account","displayName":"Mina Huang"}')]}" >"$FX6/children-PSG-1-p2.json"
echo '{"comments":[{"author":{"accountId":"mina-account","displayName":"Mina Huang"},"created":"2026-12-07T10:55:00.000+0800","body":{"type":"doc","content":[{"type":"paragraph","content":[{"type":"text","text":"wait for the backend"}]}]}}]}' >"$FX6/comments-PSG-11.json"
echo '{"comments":[]}' >"$FX6/comments-PSG-12.json"
echo '{"key":"PSG-20","fields":{"assignee":{"accountId":"derek-account","displayName":"Derek"}}}' >"$FX6/issue-PSG-20.json"
out="$(LEGOLAS_JIRA_FIXTURE_DIR="$FX6" bash "$TOOL" PSG-10 --layer web,app)"
code=$?
expected_layers="0|WEB,APP|PSG-9"
check "--layer is accepted, upper-cased, and hides the other layer" "$expected_layers" \
  "$code|$(jq -r '.layers | join(",")' <<<"$out")|$(jq -r '[.classification.items[] | select(.shown | not) | .key] | join(",")' <<<"$out")"
expected_sibling_comment="wait for the backend"
check "a shown open sibling carries its comments" "$expected_sibling_comment" \
  "$(jq -r '.classification.items[] | select(.key=="PSG-11") | .comments[0].text' <<<"$out" | tr -d '\r\n')"
expected_blocker="Derek"
check "a blocker outside the family carries its assignee" "$expected_blocker" \
  "$(jq -r '.classification.items[] | select(.key=="PSG-10") | .waits_on[0].assignee' <<<"$out")"
out="$(LEGOLAS_JIRA_FIXTURE_DIR="$FX" bash "$TOOL" PSG-10)"
expected_plain="null|false"
check "without --layer no layer fields and no sibling comments appear" "$expected_plain" \
  "$(jq -r '"\(.layers)|\([.classification.items[] | has("comments")] | any)"' <<<"$out")"
for bad in "--layer" "--layer ," "--lair web"; do
  LEGOLAS_JIRA_FIXTURE_DIR="$FX" bash "$TOOL" PSG-10 $bad >/dev/null
  code=$?
  check "'$bad' exits 1" "1" "$code"
done

rm "$FX6/comments-PSG-12.json" "$FX6/issue-PSG-20.json"
out="$(LEGOLAS_JIRA_FIXTURE_DIR="$FX6" bash "$TOOL" PSG-10 --layer web)"
code=$?
expected_partial="0|true|true|false"
check "a failed extra read is named, the field left absent, the report kept" "$expected_partial" \
  "$code|$(jq -r '[.truncated[] | startswith("comments of PSG-12 not read")] | any' <<<"$out")|$(jq -r '[.truncated[] | startswith("assignee of PSG-20 not read")] | any' <<<"$out")|$(jq -r '.classification.items[] | select(.key=="PSG-10") | .waits_on[0] | has("assignee")' <<<"$out")"

FX7="$ROOT/many"
build_world "$FX7"
many="$(for n in $(seq 101 121); do issue_json "PSG-$n" "[WEB] s$n" "To Do" new Low PSG-1 "[]" null; echo ,; done)"
echo "{\"issues\":[${many%,}]}" >"$FX7/children-PSG-1-p2.json"
echo '{"key":"PSG-20","fields":{"assignee":null}}' >"$FX7/issue-PSG-20.json"
for n in 11 12 $(seq 101 121); do echo '{"comments":[]}' >"$FX7/comments-PSG-$n.json"; done
out="$(LEGOLAS_JIRA_FIXTURE_DIR="$FX7" bash "$TOOL" PSG-10 --layer web)"
expected_capped="comments not read: PSG-119, PSG-120, PSG-121"
check "past the family comment cap the rest are named" "$expected_capped" \
  "$(jq -r '.truncated[] | select(startswith("comments not read"))' <<<"$out" | tr -d '\r')"

FX8="$ROOT/freed"
build_world "$FX8"
echo "{\"issues\":[$(issue_json PSG-9 "[BE] Hidden" "To Do" new Low PSG-1 "[]" null | jq -c '.fields.assignee = null')]}" >"$FX8/children-PSG-1-p2.json"
for n in 11 12; do echo '{"comments":[]}' >"$FX8/comments-PSG-$n.json"; done
echo '{"key":"PSG-20","fields":{"assignee":null}}' >"$FX8/issue-PSG-20.json"
echo '{"PSG-10":{"taken_at":"2026-12-07T01:00:00Z","states":{"PSG-9":"blocked","PSG-12":"blocked"}}}' >"$ROOT/freed.json"
out="$(LEGOLAS_SNAPSHOT_FILE="$ROOT/freed.json" LEGOLAS_JIRA_FIXTURE_DIR="$FX8" bash "$TOOL" PSG-10 --layer web)"
expected_freed="PSG-12"
check "a hidden item that came free is not reported as unblocked" "$expected_freed" \
  "$(jq -r '[.unblocked[].key] | join(",")' <<<"$out" | tr -d '\r')"

FX9="$ROOT/related"
cp -R "$FX8" "$FX9"
jq -c --argjson open "$(link Relates inward PSG-60 "To Do" new)" '.fields.issuelinks += [$open]' \
  "$FX9/issue-PSG-10.json" >"$FX9/next.json" && mv "$FX9/next.json" "$FX9/issue-PSG-10.json"
echo '{"key":"PSG-60","fields":{"assignee":{"displayName":"Derek"}}}' >"$FX9/issue-PSG-60.json"
out="$(LEGOLAS_JIRA_FIXTURE_DIR="$FX9" bash "$TOOL" PSG-10 --layer web)"
expected_related="Derek"
check "a related ticket outside the family carries its assignee" "$expected_related" \
  "$(jq -r '.classification.items[] | select(.key=="PSG-10") | .related_open[0].assignee' <<<"$out" | tr -d '\r')"

echo "== encoding =="
FX10="$ROOT/chinese"
build_world "$FX10"
issue_json PSG-10 "職稱對照" "In Progress" indeterminate Medium PSG-1 "[]" null >"$FX10/issue-PSG-10.json"
out="$(PYTHONUTF8=0 PYTHONIOENCODING=cp1252 LEGOLAS_JIRA_FIXTURE_DIR="$FX10" bash "$TOOL" PSG-10)"
code=$?
expected_chinese="0|職稱對照"
check "a cp1252 console still gets Chinese text as UTF-8" "$expected_chinese" \
  "$code|$(jq -r '.summary' <<<"$out" | tr -d '\r')"
mkdir -p "$ROOT/chinese-down"
echo "無法連線 — timeout" >"$ROOT/chinese-down/fail"
out="$(PYTHONUTF8=0 PYTHONIOENCODING=cp1252 LEGOLAS_JIRA_FIXTURE_DIR="$ROOT/chinese-down" bash "$TOOL" PSG-10)"
code=$?
expected_chinese_error="4|無法連線 — timeout"
check "a cp1252 console still gets a Chinese error" "$expected_chinese_error" \
  "$code|$(jq -r '.error' <<<"$out" | tr -d '\r')"

echo "== failures =="
FX3="$ROOT/down"
mkdir -p "$FX3"
echo "HTTP 503 on /rest/api/3/myself" >"$FX3/fail"
out="$(LEGOLAS_JIRA_FIXTURE_DIR="$FX3" bash "$TOOL" PSG-10)"
code=$?
expected_fail="4|HTTP 503 on /rest/api/3/myself"
check "a Jira failure exits 4 and names the reason" "$expected_fail" "$code|$(jq -r '.error' <<<"$out")"
out="$(LEGOLAS_JIRA_FIXTURE_DIR="$FX" bash "$TOOL" PSG-99)"
code=$?
expected_missing="4|HTTP 404 on /rest/api/3/issue/PSG-99"
check "an unknown ticket exits 4 with the 404" "$expected_missing" "$code|$(jq -r '.error' <<<"$out")"
out="$(LEGOLAS_JIRA_FIXTURE_DIR="$FX" bash "$TOOL" not-a-key)"
code=$?
expected_usage="1"
check "a malformed key exits 1" "$expected_usage" "$code"
out="$(LEGOLAS_JIRA_FIXTURE_DIR="$FX" bash "$TOOL")"
code=$?
check "a missing key exits 1" "$expected_usage" "$code"
mkdir -p "$ROOT/home"
out="$(env -u LEGOLAS_JIRA_FIXTURE_DIR -u JIRA_URL -u JIRA_USERNAME -u JIRA_API_TOKEN -u JIRA_TOKEN \
  HOME="$ROOT/home" BW_SERVE_URL="http://127.0.0.1:9" bash "$TOOL" PSG-10)"
code=$?
expected_unconfigured="2|not configured — Jira url, email or token missing"
check "no vault, no config, no env -> exits 2" "$expected_unconfigured" "$code|$(jq -r '.error' <<<"$out")"

echo
echo "$pass passed, $fail failed"
[[ $fail -eq 0 ]]
