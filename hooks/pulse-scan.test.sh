#!/bin/bash
# Offline tests for the adherence pulse. Fixture transcript roots are injected
# via PULSE_ROOTS (colon-separated), and output dirs via PULSE_DIR / BOARD_DIR /
# HENNETH_DIR — no live transcripts, no BigQuery, no forge. Run: bash pulse-scan.test.sh
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
SCAN="$HERE/pulse-scan.py"
RUBRIC="$HERE/pulse-rubric.json"
pass=0
fail=0
ROOT="$(mktemp -d)"
trap 'rm -rf "$ROOT"' EXIT
tmpdir() { mktemp -d "$ROOT/d.XXXXXX"; }

# A path a native Windows python3 can actually open. Git Bash rewrites a POSIX
# path handed to a native binary — as an argument, or bare in an env var — so
# most of this suite needs nothing, PULSE_DIR and its kin included. What it will
# NOT rewrite is a path buried inside a larger string, the way PULSE_JUDGE_CMD's
# "python3 <path>" buries one; Windows then reads the surviving /tmp/... against
# the current drive as C:\tmp\..., where mktemp wrote nothing. Off Windows there
# is no cygpath and the path is already right.
winpath() {
  if command -v cygpath >/dev/null 2>&1; then cygpath -m "$1"; else printf '%s\n' "$1"; fi
}

# A reviewer's own filed verdict, written beside a session fixture where the
# harness puts one: <session>/subagents/agent-*.jsonl. _segment_reviewed takes
# no bare Agent tool_use as proof that a review happened — an unrelated search
# satisfies that just as well. A subagent counts as a reviewer when it filed
# the verdict line, as this helper's does, or when its brief asked for a
# read-only review and it reported back (see 22e); either way it must start
# inside the segment it is to credit.
reviewer_seq=0
reviewer() { # session-jsonl-path filed-at [PASS|FAIL]
  local stem="${1%.jsonl}"
  reviewer_seq=$((reviewer_seq + 1))
  mkdir -p "$stem/subagents"
  printf '{"type":"assistant","timestamp":"%s","message":{"content":[{"type":"text","text":"Compliance Review: %s"}]}}\n' \
    "$2" "${3:-PASS}" >"$stem/subagents/agent-$reviewer_seq.jsonl"
}

# A small fixture rubric for tests that run the engine end-to-end (PULSE_RUBRIC
# below) — decoupled from the live pulse-rubric.json so trimming production's
# rubric down to plan.accepted doesn't take this suite's coverage of
# score_workflow/score_grammar with it. Carries only the ids these tests need.
FIXTURE_RUBRIC="$ROOT/fixture-rubric.json"
cat >"$FIXTURE_RUBRIC" <<'JSON'
[
  {"id": "workflow.glorfindel", "label": "Glorfindel completes", "kind": "workflow",
   "tier": "structural", "applies": "<command-name>/glorfindel</command-name>",
   "complied": "\\b(STIRRED|QUIET)\\b", "denom": "invocations", "criterion": "stub"},
  {"id": "workflow.aule", "label": "Aulë completes", "kind": "workflow",
   "tier": "structural", "applies": "<command-name>/aule</command-name>",
   "complied": "\\b(STIRRED|QUIET)\\b", "denom": "invocations", "criterion": "stub"},
  {"id": "rule.grammar", "label": "User prompt clean", "kind": "grammar",
   "tier": "deterministic", "applies": "", "complied": "> \\*\\*Grammar:\\*\\*",
   "denom": "messages", "criterion": "stub"},
  {"id": "rule.commit-footer", "label": "Commit bears the session footer", "kind": "git-probe",
   "tier": "deterministic", "applies": "", "complied": "Claude-Session:",
   "denom": "commits", "criterion": "stub", "label_zh": "提交帶有 session 註腳",
   "criterion_zh": "stub-zh"}
]
JSON

# Shared fixture entries for the post-gate and task-shot scorer tests below —
# each dict recurs across several test blocks, so it's lifted to one file per
# entry rather than retyped at each call site (docs/style/universal.md: lift
# duplicate shapes on the third recurrence).
COMPLIANCE_ENTRY="$ROOT/compliance-review-entry.json"
cat >"$COMPLIANCE_ENTRY" <<'JSON'
{"complied": "Compliance Review[:：]\\s*(PASS|FAIL)", "skipped": "Compliance Review[:：]\\s*SKIPPED", "since": "2026-07-16"}
JSON

REVIEW_ENTRY="$ROOT/review-verdict-entry.json"
cat >"$REVIEW_ENTRY" <<'JSON'
{"reviewed": "Compliance Review[:：]\\s*(PASS|FAIL)", "complied": "Compliance Review[:：]\\s*PASS", "skipped": "Compliance Review[:：]\\s*SKIPPED", "since": "2026-07-16"}
JSON

FIRSTSHOT_ENTRY="$ROOT/first-shot-entry.json"
cat >"$FIRSTSHOT_ENTRY" <<'JSON'
{"rework": "(?i)\\b(wrong|revert|undo|redo|broken)\\b|^\\s*(no|nope|nah|nvm|not|still|didn'?t|doesn'?t|isn'?t)\\b|不對|不行|重來|改回|退回|(?<!不)錯", "threshold": 0}
JSON

check() { # desc expected actual
  if [[ "$2" == "$3" ]]; then echo "  ok  · $1"; pass=$((pass + 1))
  else echo "  FAIL · $1 — expected [$2] got [$3]"; fail=$((fail + 1)); fi
}

# ── 1 · the rubric is well-formed: every entry has the required keys and legal kind/tier ──
expected_rubric="ok"
actual_rubric=$(python3 - "$RUBRIC" <<'PY'
import json, re, sys
rows = json.load(open(sys.argv[1], encoding="utf-8"))
kinds = {"workflow", "grammar", "freeform-gate", "post-gate", "task-shot", "plan-gate",
         "git-probe", "forge-probe", "bug-gate", "review-verdict", "review-recovered",
         "second-review", "verify", "worklog-gate"}
tiers = {"deterministic", "structural", "heuristic"}
req = {"id", "label", "kind", "tier", "applies", "complied", "denom", "criterion"}
for r in rows:
    assert req <= set(r), "missing keys in %s" % r.get("id")
    assert r["kind"] in kinds, "bad kind %s" % r["kind"]
    assert r["tier"] in tiers, "bad tier %s" % r["tier"]
    # review-verdict and review-recovered both read 'reviewed' to find which
    # subagent transcripts carry a verdict at all — without it neither scorer
    # has a denominator.
    assert r["kind"] not in ("review-verdict", "review-recovered") or "reviewed" in r, \
        "no reviewed pattern in %s" % r["id"]
    # verify reads 'match' to classify a Bash command as a test/lint run at
    # all — without it the scorer has no denominator either.
    assert r["kind"] != "verify" or "match" in r, "no match pattern in %s" % r["id"]
    # A waiver reason is read by its compiled 'match' and printed by its two
    # labels; 'code' and 'other' are the tally's own fallbacks, so a pattern
    # may not take either name.
    reasons = r.get("waiver_reasons", [])
    for reason in reasons:
        assert {"id", "label", "label_zh", "match"} <= set(reason), "waiver reason missing keys in %s" % r["id"]
        re.compile(reason["match"])
    reason_ids = [reason["id"] for reason in reasons]
    assert len(reason_ids) == len(set(reason_ids)), "duplicate waiver reason in %s" % r["id"]
    assert not {"code", "other"} & set(reason_ids), "waiver reason shadows a fallback in %s" % r["id"]
ids = [r["id"] for r in rows]
assert len(ids) == len(set(ids)), "duplicate id"
print("ok")
PY
)
check "rubric is well-formed" "$expected_rubric" "$actual_rubric"

# ── 2 · read_turns extracts ordered user/assistant text; torn lines are skipped ──
d=$(tmpdir)
cat >"$d/t.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-09T10:00:00Z","message":{"role":"user","content":"<command-name>/glorfindel</command-name>"}}
{"type":"assistant","timestamp":"2026-07-09T10:00:05Z","message":{"role":"assistant","content":[{"type":"text","text":"Glorfindel — STIRRED, 3 planned."}]}}
{ this is a torn line
{"type":"user","timestamp":"2026-07-09T10:01:00Z","message":{"role":"user","content":"thanks"}}
JSON
expected_turns="user:<command-name>/glorfindel</command-name>|assistant:Glorfindel — STIRRED, 3 planned.|user:thanks"
actual_turns=$(python3 - "$SCAN" "$d/t.jsonl" <<'PY'
import importlib.util as u, sys
sys.stdout.reconfigure(encoding="utf-8")
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
turns = m.read_turns(sys.argv[2])
print("|".join("%s:%s" % (t["type"], t["text"]) for t in turns))
PY
)
check "read_turns extracts turns, skips torn line" "$expected_turns" "$actual_turns"

# ── 2b · read_turns carries each assistant turn's reasoning effort ──
# The two runtimes report it differently. Claude writes `effort` at the top level
# of every assistant entry, beside requestId. Codex writes it into turn_context's
# payload and only when it CHANGES, so it must be carried forward the way the
# model already is — otherwise every turn after the first reads as unattributed.
d=$(tmpdir)
cat >"$d/claude.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-08-20T10:00:00Z","message":{"role":"user","content":"go"}}
{"type":"assistant","timestamp":"2026-08-20T10:00:01Z","effort":"max","message":{"role":"assistant","model":"claude-opus-5","content":[{"type":"text","text":"one"}]}}
{"type":"assistant","timestamp":"2026-08-20T10:00:02Z","effort":"high","message":{"role":"assistant","model":"claude-opus-5","content":[{"type":"text","text":"two"}]}}
JSON
cat >"$d/codex.jsonl" <<'JSON'
{"timestamp":"2026-08-20T10:00:00Z","type":"turn_context","payload":{"model":"gpt-5.6-sol","effort":"high"}}
{"timestamp":"2026-08-20T10:00:01Z","type":"response_item","payload":{"type":"message","role":"assistant","content":[{"type":"output_text","text":"one"}]}}
{"timestamp":"2026-08-20T10:00:02Z","type":"turn_context","payload":{"model":"gpt-5.6-sol"}}
{"timestamp":"2026-08-20T10:00:03Z","type":"response_item","payload":{"type":"message","role":"assistant","content":[{"type":"output_text","text":"two"}]}}
{"timestamp":"2026-08-20T10:00:04Z","type":"turn_context","payload":{"model":"gpt-5.6-sol","effort":"low"}}
{"timestamp":"2026-08-20T10:00:05Z","type":"response_item","payload":{"type":"message","role":"assistant","content":[{"type":"output_text","text":"three"}]}}
JSON
expected_effort="claude=max,high|codex=high,high,low"
actual_effort=$(python3 - "$SCAN" "$d/claude.jsonl" "$d/codex.jsonl" <<'PY'
import importlib.util as u, sys
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
def efforts(path):
    return ",".join(str(t.get("effort")) for t in m.read_turns(path) if t["type"] == "assistant")
print("claude=%s|codex=%s" % (efforts(sys.argv[2]), efforts(sys.argv[3])))
PY
)
check "read_turns carries effort, and carries Codex's forward" "$expected_effort" "$actual_effort"

# ── 3 · workflow matcher: invoked+completed → 1/1; invoked+incomplete → 0/1 ──
d=$(tmpdir)
cat >"$d/done.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-09T10:00:00Z","message":{"content":"<command-name>/glorfindel</command-name>"}}
{"type":"user","timestamp":"2026-07-09T10:00:01Z","message":{"content":"Base directory for this skill: /x\n# Glorfindel"}}
{"type":"assistant","timestamp":"2026-07-09T10:00:05Z","message":{"content":[{"type":"text","text":"Glorfindel — STIRRED, streak 0."}]}}
{"type":"user","timestamp":"2026-07-09T10:01:00Z","message":{"content":"ok thanks"}}
{"type":"user","timestamp":"2026-07-09T10:02:00Z","message":{"content":"<command-name>/glorfindel</command-name>"}}
{"type":"user","timestamp":"2026-07-09T10:02:01Z","message":{"content":"Base directory for this skill: /x\n# Glorfindel"}}
{"type":"assistant","timestamp":"2026-07-09T10:02:05Z","message":{"content":[{"type":"text","text":"working on it, no verdict yet"}]}}
JSON
expected_wf="2/1"
actual_wf=$(python3 - "$SCAN" "$d/done.jsonl" <<'PY'
import importlib.util as u, sys
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
turns = m.read_turns(sys.argv[2])
entry = {"applies": "<command-name>/glorfindel</command-name>", "complied": r"\b(STIRRED|QUIET)\b"}
a, c, _ = m.score_workflow(turns, entry)
print("%d/%d" % (a, c))
PY
)
check "workflow matcher counts completed runs" "$expected_wf" "$actual_wf"

# ── 4 · grammar matcher: a clean prompt complies; a corrected one does not ──
d=$(tmpdir)
cat >"$d/g.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-09T10:00:00Z","message":{"content":"please do the thing"}}
{"type":"assistant","timestamp":"2026-07-09T10:00:05Z","message":{"content":[{"type":"text","text":"Done."}]}}
{"type":"user","timestamp":"2026-07-09T10:00:30Z","message":{"content":"Base directory for this skill: /x"}}
{"type":"user","timestamp":"2026-07-09T10:01:00Z","message":{"content":"can you did it again"}}
{"type":"assistant","timestamp":"2026-07-09T10:01:05Z","message":{"content":[{"type":"text","text":"Sure.\n> **Grammar:** \"did\" → \"do\""}]}}
{"type":"user","timestamp":"2026-07-09T10:02:00Z","message":{"content":"<command-name>/board</command-name>"}}
JSON
expected_g="2/1"
actual_g=$(python3 - "$SCAN" "$d/g.jsonl" <<'PY'
import importlib.util as u, sys
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
turns = m.read_turns(sys.argv[2])
entry = {"complied": r"> \*\*Grammar:\*\*"}
a, c, _ = m.score_grammar(turns, entry)
print("%d/%d" % (a, c))
PY
)
check "grammar matcher counts clean prompts" "$expected_g" "$actual_g"

# ── 5 · orchestration: aggregate across sessions; pending items marked; history grows ──
d=$(tmpdir); pulse=$(tmpdir); board=$(tmpdir)
mkdir -p "$d/r1/projects/proj-a"
cat >"$d/r1/projects/proj-a/s.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-09T10:00:00Z","message":{"content":"<command-name>/glorfindel</command-name>"}}
{"type":"assistant","timestamp":"2026-07-09T10:00:05Z","message":{"content":[{"type":"text","text":"Glorfindel — QUIET, streak 1."}]}}
{"type":"user","timestamp":"2026-07-09T10:01:00Z","message":{"content":"good, thanks"}}
{"type":"assistant","timestamp":"2026-07-09T10:01:05Z","message":{"content":[{"type":"text","text":"You are welcome."}]}}
JSON
PULSE_ROOTS="$d/r1" PULSE_DIR="$pulse" BOARD_DIR="$board" HENNETH_DIR="$(tmpdir)" PULSE_RUBRIC="$FIXTURE_RUBRIC" python3 "$SCAN" >/dev/null 2>&1
# glorfindel: 1/1 → 100 ; grammar: 1 clean prompt ("good, thanks") → 1/1 → 100 ; commit-footer: pending
expected_orch="100/100/pending"
actual_orch=$(python3 - "$board/pulse.json" <<'PY'
import json, sys
snap = json.load(open(sys.argv[1], encoding="utf-8"))
by = {i["id"]: i for i in snap["items"]}
g = by["workflow.glorfindel"]["rate"]; gr = by["rule.grammar"]["rate"]; cf = by["rule.commit-footer"]["status"]
print("%s/%s/%s" % (g, gr, cf))
PY
)
check "orchestration aggregates and marks pending" "$expected_orch" "$actual_orch"

# ── 6 · history append: a second run adds a second line ──
PULSE_ROOTS="$d/r1" PULSE_DIR="$pulse" BOARD_DIR="$board" HENNETH_DIR="$(tmpdir)" PULSE_RUBRIC="$FIXTURE_RUBRIC" python3 "$SCAN" >/dev/null 2>&1
expected_hist="2"
actual_hist=$(wc -l < "$pulse/history.jsonl" | tr -d ' ')
check "history grows one line per run" "$expected_hist" "$actual_hist"

# ── 7 · render writes a self-contained dashboard naming each item and its tier ──
d=$(tmpdir); pulse=$(tmpdir); board=$(tmpdir); hen=$(tmpdir)
mkdir -p "$d/r1/projects/p"
cat >"$d/r1/projects/p/s.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-09T10:00:00Z","message":{"content":"<command-name>/glorfindel</command-name>"}}
{"type":"assistant","timestamp":"2026-07-09T10:00:05Z","message":{"content":[{"type":"text","text":"Glorfindel — STIRRED."}]}}
JSON
PULSE_ROOTS="$d/r1" PULSE_DIR="$pulse" BOARD_DIR="$board" HENNETH_DIR="$hen" PULSE_RUBRIC="$FIXTURE_RUBRIC" python3 "$SCAN" >/dev/null 2>&1
expected_render="yes/yes"
have_file="$([[ -f "$hen/adherence-pulse.html" ]] && echo yes || echo no)"
names_item="$(grep -q 'workflow.glorfindel' "$hen/adherence-pulse.html" && echo yes || echo no)"
actual_render="$have_file/$names_item"
check "dashboard rendered, names the item" "$expected_render" "$actual_render"

# ── 7b · dashboard carries each item's success/failure criterion + the info-button toggle ──
expected_crit="yes/yes/yes"
has_crit_data=$(python3 - "$hen/adherence-pulse.html" <<'PY'
import re, json, sys
html = open(sys.argv[1], encoding="utf-8").read()
data = json.loads(re.search(r"const DATA = (\{.*\});", html).group(1))
item = next(i for i in data["items"] if i["id"] == "workflow.glorfindel")
print("yes" if item.get("criterion") else "no")
PY
)
has_info_toggle=$(grep -q 'class="critrow"' "$hen/adherence-pulse.html" && echo yes || echo no)
has_info_btn=$(grep -q 'data-info=' "$hen/adherence-pulse.html" && echo yes || echo no)
actual_crit="$has_crit_data/$has_info_toggle/$has_info_btn"
check "dashboard carries per-item criterion and info toggle" "$expected_crit" "$actual_crit"

# ── 7c · dashboard threads an item's label_zh/criterion_zh and renders the EN/中文 chip switch ──
expected_i18n="提交帶有 session 註腳/stub-zh/yes/yes/yes"
actual_i18n=$(python3 - "$hen/adherence-pulse.html" <<'PY'
import re, json, sys
html = open(sys.argv[1], encoding="utf-8").read()
data = json.loads(re.search(r"const DATA = (\{.*\});", html).group(1))
item = next(i for i in data["items"] if i["id"] == "rule.commit-footer")
print("%s/%s" % (item.get("labelZh"), item.get("criterionZh")))
PY
)
has_lang_switch=$(grep -q 'id="langSwitch"' "$hen/adherence-pulse.html" && echo yes || echo no)
has_en_chip=$(grep -q 'data-lang="en"' "$hen/adherence-pulse.html" && echo yes || echo no)
has_zh_chip=$(grep -q 'data-lang="zh"' "$hen/adherence-pulse.html" && echo yes || echo no)
actual_i18n="$actual_i18n/$has_lang_switch/$has_en_chip/$has_zh_chip"
check "dashboard threads labelZh/criterionZh and renders the lang chips" "$expected_i18n" "$actual_i18n"

# ── 8 · the snapshot headline carries a per-tier breakdown, not just one number ──
d=$(tmpdir); pulse=$(tmpdir); board=$(tmpdir)
mkdir -p "$d/r1/projects/p"
cat >"$d/r1/projects/p/s.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-09T10:00:00Z","message":{"content":"<command-name>/glorfindel</command-name>"}}
{"type":"user","timestamp":"2026-07-09T10:00:01Z","message":{"content":"Base directory for this skill: /x"}}
{"type":"assistant","timestamp":"2026-07-09T10:00:05Z","message":{"content":[{"type":"text","text":"Glorfindel — STIRRED."}]}}
{"type":"user","timestamp":"2026-07-09T10:01:00Z","message":{"content":"good, thanks"}}
{"type":"assistant","timestamp":"2026-07-09T10:01:05Z","message":{"content":[{"type":"text","text":"You are welcome."}]}}
JSON
PULSE_ROOTS="$d/r1" PULSE_DIR="$pulse" BOARD_DIR="$board" HENNETH_DIR="$(tmpdir)" PULSE_RUBRIC="$FIXTURE_RUBRIC" python3 "$SCAN" >/dev/null 2>&1
expected_tier="100/100"
actual_tier=$(python3 - "$board/pulse.json" <<'PY'
import json, sys
h = json.load(open(sys.argv[1], encoding="utf-8"))["headline"]["byTier"]
print("%s/%s" % (h.get("structural"), h.get("deterministic")))
PY
)
check "headline carries per-tier breakdown" "$expected_tier" "$actual_tier"

# ── 9 · running the engine regenerates the board manifest so the tile is discovered ──
d=$(tmpdir); pulse=$(tmpdir); board=$(tmpdir)
mkdir -p "$d/r1/projects/p"
cat >"$d/r1/projects/p/s.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-09T10:00:00Z","message":{"content":"hi"}}
{"type":"assistant","timestamp":"2026-07-09T10:00:05Z","message":{"content":[{"type":"text","text":"hello"}]}}
JSON
PULSE_ROOTS="$d/r1" PULSE_DIR="$pulse" BOARD_DIR="$board" HENNETH_DIR="$(tmpdir)" PULSE_RUBRIC="$FIXTURE_RUBRIC" python3 "$SCAN" >/dev/null 2>&1
expected_man="yes"
actual_man=$(python3 - "$board/channels.json" <<'PY'
import json, sys
try:
    data = json.load(open(sys.argv[1], encoding="utf-8"))
    print("yes" if "pulse.json" in data.get("channels", []) else "no")
except OSError:
    print("no-manifest")
PY
)
check "engine regenerates board manifest (tile discoverable)" "$expected_man" "$actual_man"

# ── 10 · the dashboard is copied into the board dir so the tile's Enter link resolves ──
d=$(tmpdir); pulse=$(tmpdir); board=$(tmpdir); hen=$(tmpdir)
mkdir -p "$d/r1/projects/p"
cat >"$d/r1/projects/p/s.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-09T10:00:00Z","message":{"content":"hi"}}
{"type":"assistant","timestamp":"2026-07-09T10:00:05Z","message":{"content":[{"type":"text","text":"hello"}]}}
JSON
PULSE_ROOTS="$d/r1" PULSE_DIR="$pulse" BOARD_DIR="$board" HENNETH_DIR="$hen" PULSE_RUBRIC="$FIXTURE_RUBRIC" python3 "$SCAN" >/dev/null 2>&1
expected_door="yes/pulse.html"
have_copy="$([[ -f "$board/pulse.html" ]] && echo yes || echo no)"
snap_url=$(python3 - "$board/pulse.json" <<'PY'
import json, sys
print(json.load(open(sys.argv[1], encoding="utf-8"))["url"])
PY
)
actual_door="$have_copy/$snap_url"
check "dashboard copied into board dir, url points to it" "$expected_door" "$actual_door"

# ── 11 · read_turns also captures the tools an assistant turn invoked ──
# NB: path passed as its own argv token (not embedded in the -c string) — some
# python3 builds mis-resolve a POSIX-style path spliced into a -c payload.
d=$(tmpdir)
cat >"$d/tools.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-09T10:00:00Z","message":{"content":"fix the bug"}}
{"type":"assistant","timestamp":"2026-07-09T10:00:05Z","message":{"content":[{"type":"text","text":"Editing now."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
JSON
expected_tools="Edit"
actual_tools=$(python3 - "$SCAN" "$d/tools.jsonl" <<'PY'
import importlib.util as u, sys
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
turns = m.read_turns(sys.argv[2])
print(",".join(turns[1]["tools"]))
PY
)
check "read_turns captures tool_use names" "$expected_tools" "$actual_tools"

# ── 12 · freeform-gate scorer: narration-then-edit complies, edit-first does not ──
d=$(tmpdir)
cat >"$d/gate.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-09T10:00:00Z","message":{"content":"add a helper"}}
{"type":"assistant","timestamp":"2026-07-09T10:00:05Z","message":{"content":[{"type":"text","text":"Size ▰▱▱ minimum.\nAcceptance: the helper returns X.\nProceeding."}]}}
{"type":"assistant","timestamp":"2026-07-09T10:00:06Z","message":{"content":[{"type":"text","text":"Editing now."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
{"type":"user","timestamp":"2026-07-09T10:01:00Z","message":{"content":"thanks"}}
{"type":"user","timestamp":"2026-07-09T10:02:00Z","message":{"content":"rename this var"}}
{"type":"assistant","timestamp":"2026-07-09T10:02:05Z","message":{"content":[{"type":"text","text":"Sure, renaming."},{"type":"tool_use","id":"t2","name":"Edit","input":{}}]}}
JSON
expected_gate="2/1|2/1|2/1"
actual_gate=$(python3 - "$SCAN" "$d/gate.jsonl" <<'PY'
import importlib.util as u, sys
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
fixtures = {
    "rule.task-sizing": {"gate": "sizing", "complied": "Size ▰"},
    "rule.acceptance": {"gate": "acceptance", "complied": r"(?i)\bAcceptance\b"},
    "rule.change-approval": {"gate": "approval", "complied": ""},
}
turns = m.read_turns(sys.argv[2])
out = []
for rid in ("rule.task-sizing", "rule.acceptance", "rule.change-approval"):
    a, c, _ = m.score_freeform_gate(turns, fixtures[rid])
    out.append("%d/%d" % (a, c))
print("|".join(out))
PY
)
check "freeform-gate scorer distinguishes narration-first from edit-first" "$expected_gate" "$actual_gate"

# ── 13 · a Bash-only mutation (no Edit/Write) still counts; a read-only Bash call does not ──
d=$(tmpdir)
cat >"$d/bash-mutate.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-09T10:00:00Z","message":{"content":"what changed"}}
{"type":"assistant","timestamp":"2026-07-09T10:00:05Z","message":{"content":[{"type":"text","text":"Checking status."},{"type":"tool_use","id":"t1","name":"Bash","input":{"command":"git status"}}]}}
{"type":"user","timestamp":"2026-07-09T10:01:00Z","message":{"content":"commit it"}}
{"type":"assistant","timestamp":"2026-07-09T10:01:05Z","message":{"content":[{"type":"text","text":"Committing now."},{"type":"tool_use","id":"t2","name":"Bash","input":{"command":"git commit -m x"}}]}}
JSON
expected_bashmut="1/0"
actual_bashmut=$(python3 - "$SCAN" "$d/bash-mutate.jsonl" <<'PY'
import importlib.util as u, sys
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = {"gate": "sizing", "complied": "Size ▰"}
turns = m.read_turns(sys.argv[2])
a, c, _ = m.score_freeform_gate(turns, entry)
print("%d/%d" % (a, c))
PY
)
check "Bash-only mutation applies (git status doesn't, git commit does)" "$expected_bashmut" "$actual_bashmut"

# ── 14 · workflow rows split sweep-fired runs (/loop, /amon-sul) from direct ones ──
d=$(tmpdir); pulse=$(tmpdir); board=$(tmpdir)
mkdir -p "$d/r1/projects/direct" "$d/r1/projects/swept"
cat >"$d/r1/projects/direct/s.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-09T10:00:00Z","message":{"content":"<command-name>/aule</command-name>"}}
{"type":"assistant","timestamp":"2026-07-09T10:00:05Z","message":{"content":[{"type":"text","text":"Aulë — STIRRED."}]}}
JSON
cat >"$d/r1/projects/swept/s.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-09T10:00:00Z","message":{"content":"<command-message>loop</command-message>\n<command-name>/loop</command-name>\n<command-args>5m /aule</command-args>"}}
{"type":"assistant","timestamp":"2026-07-09T10:00:05Z","message":{"content":[{"type":"text","text":"Scheduled."}]}}
{"type":"user","timestamp":"2026-07-09T10:05:00Z","message":{"content":"<command-name>/aule</command-name>"}}
{"type":"assistant","timestamp":"2026-07-09T10:05:05Z","message":{"content":[{"type":"text","text":"Aulë halts at the pre-flight gate."}]}}
{"type":"user","timestamp":"2026-07-09T10:10:00Z","message":{"content":"<command-name>/aule</command-name>"}}
{"type":"assistant","timestamp":"2026-07-09T10:10:05Z","message":{"content":[{"type":"text","text":"Aulë halts at the pre-flight gate."}]}}
JSON
PULSE_ROOTS="$d/r1" PULSE_DIR="$pulse" BOARD_DIR="$board" HENNETH_DIR="$(tmpdir)" PULSE_RUBRIC="$FIXTURE_RUBRIC" python3 "$SCAN" >/dev/null 2>&1
# direct: 1/1 → 100 ; sweep: 2 fired, 0 complied → 0
expected_split="100/0"
actual_split=$(python3 - "$board/pulse.json" <<'PY'
import json, sys
by = {i["id"]: i for i in json.load(open(sys.argv[1], encoding="utf-8"))["items"]}
aule = by["workflow.aule"]
print("%s/%s" % (aule["rate"], aule["sweep"]["rate"]))
PY
)
check "workflow row splits sweep from direct" "$expected_split" "$actual_split"

# ── 15 · a Bash redirect to /dev/null is not mutating; a real file write still is ──
d=$(tmpdir)
cat >"$d/redirect.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-09T10:00:00Z","message":{"content":"check the log quietly"}}
{"type":"assistant","timestamp":"2026-07-09T10:00:05Z","message":{"content":[{"type":"text","text":"Checking silently."},{"type":"tool_use","id":"t1","name":"Bash","input":{"command":"ls -la > /dev/null"}}]}}
{"type":"user","timestamp":"2026-07-09T10:01:00Z","message":{"content":"save the report"}}
{"type":"assistant","timestamp":"2026-07-09T10:01:05Z","message":{"content":[{"type":"text","text":"Saving now."},{"type":"tool_use","id":"t2","name":"Bash","input":{"command":"echo done > report.txt"}}]}}
JSON
expected_redirect="1/0"
actual_redirect=$(python3 - "$SCAN" "$d/redirect.jsonl" <<'PY'
import importlib.util as u, sys
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = {"gate": "sizing", "complied": "Size ▰"}
turns = m.read_turns(sys.argv[2])
a, c, _ = m.score_freeform_gate(turns, entry)
print("%d/%d" % (a, c))
PY
)
check "redirect to /dev/null isn't mutating; a real file write is" "$expected_redirect" "$actual_redirect"

# ── 16 · score_workflow tallies applied/complied per the run's model ──
d=$(tmpdir)
cat >"$d/model.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-09T10:00:00Z","message":{"content":"<command-name>/glorfindel</command-name>"}}
{"type":"assistant","timestamp":"2026-07-09T10:00:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Glorfindel — STIRRED."}]}}
{"type":"user","timestamp":"2026-07-09T10:01:00Z","message":{"content":"<command-name>/glorfindel</command-name>"}}
{"type":"assistant","timestamp":"2026-07-09T10:01:05Z","message":{"model":"claude-sonnet-5","content":[{"type":"text","text":"still working"}]}}
JSON
expected_bymodel_unit="opus:1/1|sonnet:1/0"
actual_bymodel_unit=$(python3 - "$SCAN" "$d/model.jsonl" <<'PY'
import importlib.util as u, sys
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
turns = m.read_turns(sys.argv[2])
entry = {"applies": "<command-name>/glorfindel</command-name>", "complied": r"\b(STIRRED|QUIET)\b"}
a, c, cuts = m.score_workflow(turns, entry)
bm = cuts["model"]
o = bm.get("claude-opus-4-8", {"applied": 0, "complied": 0})
s = bm.get("claude-sonnet-5", {"applied": 0, "complied": 0})
print("opus:%d/%d|sonnet:%d/%d" % (o["applied"], o["complied"], s["applied"], s["complied"]))
PY
)
check "score_workflow tallies applied/complied per model" "$expected_bymodel_unit" "$actual_bymodel_unit"

# ── 16b · the same tally, cut by reasoning effort, with mixed runs dropped ──
# /effort is a cheap mid-session toggle, far cheaper than switching model, so a
# run straddling two settings is commoner than one straddling two models. Such a
# run still counts toward the totals — it happened — but is credited to neither
# effort, because a misattributed run is worse than an uncounted one.
d=$(tmpdir)
cat >"$d/effort.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-08-20T10:00:00Z","message":{"content":"<command-name>/glorfindel</command-name>"}}
{"type":"assistant","timestamp":"2026-08-20T10:00:05Z","effort":"max","message":{"model":"claude-opus-5","content":[{"type":"text","text":"Glorfindel — STIRRED."}]}}
{"type":"user","timestamp":"2026-08-20T10:01:00Z","message":{"content":"<command-name>/glorfindel</command-name>"}}
{"type":"assistant","timestamp":"2026-08-20T10:01:05Z","effort":"high","message":{"model":"claude-opus-5","content":[{"type":"text","text":"still working"}]}}
{"type":"user","timestamp":"2026-08-20T10:02:00Z","message":{"content":"<command-name>/glorfindel</command-name>"}}
{"type":"assistant","timestamp":"2026-08-20T10:02:05Z","effort":"high","message":{"model":"claude-opus-5","content":[{"type":"text","text":"working"}]}}
{"type":"assistant","timestamp":"2026-08-20T10:02:09Z","effort":"max","message":{"model":"claude-opus-5","content":[{"type":"text","text":"Glorfindel — QUIET."}]}}
JSON
expected_byeffort="total:3/2|max:1/1|high:1/0|mixed-dropped:yes"
actual_byeffort=$(python3 - "$SCAN" "$d/effort.jsonl" <<'PY'
import importlib.util as u, sys
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
turns = m.read_turns(sys.argv[2])
entry = {"applies": "<command-name>/glorfindel</command-name>", "complied": r"\b(STIRRED|QUIET)\b"}
a, c, cuts = m.score_workflow(turns, entry)
be = cuts["effort"]
g = lambda k: be.get(k, {"applied": 0, "complied": 0})
counted = sum(v["applied"] for v in be.values())
print("total:%d/%d|max:%d/%d|high:%d/%d|mixed-dropped:%s" % (
    a, c, g("max")["applied"], g("max")["complied"],
    g("high")["applied"], g("high")["complied"],
    "yes" if counted == a - 1 else "no"))
PY
)
check "score_workflow cuts by effort and drops the mixed run" "$expected_byeffort" "$actual_byeffort"

# ── 16c · the same tally, cut by the day each run happened ──
# byDate is what lets the dashboard answer a narrower span than the scan's own
# window. It rides in the same cuts container as model and effort, filled on the
# same single walk, so a per-day figure and the headline it belongs to cannot
# disagree — the failure a separately-walked series invites.
d=$(tmpdir)
cat >"$d/dates.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-08-20T10:00:00Z","message":{"content":"<command-name>/glorfindel</command-name>"}}
{"type":"assistant","timestamp":"2026-08-20T10:00:05Z","message":{"model":"claude-opus-5","content":[{"type":"text","text":"Glorfindel — STIRRED."}]}}
{"type":"user","timestamp":"2026-08-21T10:00:00Z","message":{"content":"<command-name>/glorfindel</command-name>"}}
{"type":"assistant","timestamp":"2026-08-21T10:00:05Z","message":{"model":"claude-opus-5","content":[{"type":"text","text":"still working"}]}}
{"type":"user","timestamp":"2026-08-21T11:00:00Z","message":{"content":"<command-name>/glorfindel</command-name>"}}
{"type":"assistant","timestamp":"2026-08-21T11:00:05Z","message":{"model":"claude-opus-5","content":[{"type":"text","text":"Glorfindel — QUIET."}]}}
JSON
expected_bydate="total:3/2|08-20:1/1|08-21:2/1"
actual_bydate=$(python3 - "$SCAN" "$d/dates.jsonl" <<'PY'
import importlib.util as u, sys
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
turns = m.read_turns(sys.argv[2])
entry = {"applies": "<command-name>/glorfindel</command-name>", "complied": r"\b(STIRRED|QUIET)\b"}
a, c, cuts = m.score_workflow(turns, entry)
bd = cuts["date"]
g = lambda k: bd.get(k, {"applied": 0, "complied": 0})
print("total:%d/%d|08-20:%d/%d|08-21:%d/%d" % (
    a, c,
    g("2026-08-20")["applied"], g("2026-08-20")["complied"],
    g("2026-08-21")["applied"], g("2026-08-21")["complied"]))
PY
)
check "score_workflow cuts by the day each run happened" "$expected_bydate" "$actual_bydate"

# ── 16d · a run with no timestamp scores, but lands on no day ──
# It happened, so the headline counts it; it cannot be placed on a time axis,
# and an empty date key would sort ahead of every real one.
d=$(tmpdir)
cat >"$d/nodate.jsonl" <<'JSON'
{"type":"user","message":{"content":"<command-name>/glorfindel</command-name>"}}
{"type":"assistant","message":{"model":"claude-opus-5","content":[{"type":"text","text":"Glorfindel — STIRRED."}]}}
JSON
expected_nodate="1/1|days:0"
actual_nodate=$(python3 - "$SCAN" "$d/nodate.jsonl" <<'PY'
import importlib.util as u, sys
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
turns = m.read_turns(sys.argv[2])
entry = {"applies": "<command-name>/glorfindel</command-name>", "complied": r"\b(STIRRED|QUIET)\b"}
a, c, cuts = m.score_workflow(turns, entry)
print("%d/%d|days:%d" % (a, c, len(cuts["date"])))
PY
)
check "an undated run scores but joins no day" "$expected_nodate" "$actual_nodate"

# ── 17 · the board snapshot carries each item's per-model rate split ──
d=$(tmpdir); pulse=$(tmpdir); board=$(tmpdir); hen=$(tmpdir)
mkdir -p "$d/r1/projects/a" "$d/r1/projects/b"
cat >"$d/r1/projects/a/s.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-09T10:00:00Z","message":{"content":"<command-name>/glorfindel</command-name>"}}
{"type":"assistant","timestamp":"2026-07-09T10:00:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Glorfindel — STIRRED."}]}}
JSON
cat >"$d/r1/projects/b/s.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-09T10:00:00Z","message":{"content":"<command-name>/glorfindel</command-name>"}}
{"type":"assistant","timestamp":"2026-07-09T10:00:05Z","message":{"model":"claude-sonnet-5","content":[{"type":"text","text":"still working"}]}}
JSON
PULSE_ROOTS="$d/r1" PULSE_DIR="$pulse" BOARD_DIR="$board" HENNETH_DIR="$hen" PULSE_RUBRIC="$FIXTURE_RUBRIC" python3 "$SCAN" >/dev/null 2>&1
expected_bymodel_snap="100/0"
actual_bymodel_snap=$(python3 - "$board/pulse.json" <<'PY'
import json, sys
by = {i["id"]: i for i in json.load(open(sys.argv[1], encoding="utf-8"))["items"]}
g = by["workflow.glorfindel"]["byModel"]
print("%s/%s" % (g["claude-opus-4-8"]["rate"], g["claude-sonnet-5"]["rate"]))
PY
)
check "board snapshot carries per-model rate split" "$expected_bymodel_snap" "$actual_bymodel_snap"

# ── 18 · the dashboard embeds the model roster and a chip container to switch them ──
expected_dashmodel="yes/yes"
have_roster=$(grep -qF '"models": ["claude-opus-4-8", "claude-sonnet-5"]' "$hen/adherence-pulse.html" && echo yes || echo no)
have_chips=$(grep -q 'id="modelchips"' "$hen/adherence-pulse.html" && echo yes || echo no)
actual_dashmodel="$have_roster/$have_chips"
check "dashboard embeds model roster and chip container" "$expected_dashmodel" "$actual_dashmodel"

# ── 18b · byEffort rides beside byModel, and the effort roster climbs its ladder ──
# The roster must not be sorted alphabetically — that reads high, low, max,
# medium, xhigh, which ranks nothing and buries the cheapest setting in the
# middle. history.jsonl keeps its byModel shape untouched so past runs stay
# comparable, which is why effort is a sibling cut and not a compound key.
d=$(tmpdir); pulse=$(tmpdir); board=$(tmpdir); hen=$(tmpdir)
mkdir -p "$d/r1/projects/p"
cat >"$d/r1/projects/p/s.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-08-20T10:00:00Z","message":{"content":"<command-name>/glorfindel</command-name>"}}
{"type":"assistant","timestamp":"2026-08-20T10:00:05Z","effort":"max","message":{"model":"claude-opus-5","content":[{"type":"text","text":"Glorfindel — STIRRED."}]}}
{"type":"user","timestamp":"2026-08-20T10:01:00Z","message":{"content":"<command-name>/glorfindel</command-name>"}}
{"type":"assistant","timestamp":"2026-08-20T10:01:05Z","effort":"low","message":{"model":"claude-opus-5","content":[{"type":"text","text":"still working"}]}}
JSON
PULSE_ROOTS="$d/r1" PULSE_DIR="$pulse" BOARD_DIR="$board" HENNETH_DIR="$hen" PULSE_RUBRIC="$FIXTURE_RUBRIC" python3 "$SCAN" >/dev/null 2>&1
expected_byeffort_page="roster:low,max|max:1/1|low:1/0|byModel-intact:yes"
actual_byeffort_page=$(python3 - "$hen/adherence-pulse.html" <<'PY'
import re, json, sys
html = open(sys.argv[1], encoding="utf-8").read()
data = json.loads(re.search(r"const DATA = (\{.*\});", html).group(1))
item = next(i for i in data["items"] if i["id"] == "workflow.glorfindel")
be = item["byEffort"]
g = lambda k: be.get(k, {"applied": 0, "complied": 0})
print("roster:%s|max:%d/%d|low:%d/%d|byModel-intact:%s" % (
    ",".join(data["efforts"]),
    g("max")["applied"], g("max")["complied"],
    g("low")["applied"], g("low")["complied"],
    "yes" if "claude-opus-5" in item["byModel"] else "no"))
PY
)
check "byEffort reaches the page; effort roster climbs its ladder" "$expected_byeffort_page" "$actual_byeffort_page"

# ── 18c · the page carries the effort chip row, the thin floor, and the
#         model/effort click handlers composing rather than flatly resetting ──
# A model-at-effort cell is now tallied (byModelEffort), so the click handlers
# join a second selector to the first instead of always bouncing it to
# Overall — each checks only the OTHER two rows before deciding.
expected_effortui="chips:yes|applyEffort:yes|thinN:yes|model-composes:yes|effort-composes:yes|thin-status:yes"
actual_effortui=$(python3 - "$hen/adherence-pulse.html" <<'PY'
import sys
html = open(sys.argv[1], encoding="utf-8").read()
def has(s): return "yes" if s in html else "no"
print("chips:%s|applyEffort:%s|thinN:%s|model-composes:%s|effort-composes:%s|thin-status:%s" % (
    has('id="effortchips"'),
    has("function applyEffort"),
    has("const THIN_N"),
    has('currentEffort !== "Overall" && currentWindow !== "All"'),
    has('currentModel !== "Overall" && currentWindow !== "All"'),
    has('status: "thin"')))
PY
)
check "dashboard carries the effort selector, thin floor, and the model/effort compose handlers" "$expected_effortui" "$actual_effortui"

# ── 18e2 · the window selector is present, wired, and composes with model or
#         effort — now that byModelDate/byEffortDate hold the per-day split
#         each needs, a window click only starts fresh when BOTH the other
#         rows are already active (the still-uncomputed triple) ──
expected_winui="chips:yes|apply:yes|listener:yes|composes:yes|strings:yes"
actual_winui=$(python3 - "$hen/adherence-pulse.html" <<'PY'
import sys
html = open(sys.argv[1], encoding="utf-8").read()
def has(s):
    return "yes" if s in html else "no"
print("chips:%s|apply:%s|listener:%s|composes:%s|strings:%s" % (
    has('id="windowchips"'),
    has("function applyWindow"),
    has('getElementById("windowchips").addEventListener'),
    has('currentModel !== "Overall" && currentEffort !== "Overall"'),
    "yes" if ("windowNote" in html and "windowAll" in html) else "no"))
PY
)
check "dashboard carries the window selector, wired and composing with model or effort" "$expected_winui" "$actual_winui"

# ── 18e2b · each cut row is named, and the exclusivity rule stands unprompted ──
# Three identically styled chip rows with no labels read as one field of buttons,
# so a reset looks like a glitch rather than a rule. The labels name the rows and
# the legend names the rule; both sit in applyChrome so the language switch
# carries them, and both locales must define the four strings.
expected_cutui="labels:yes|legend:yes|chrome:yes|en:yes|zh:yes"
actual_cutui=$(python3 - "$hen/adherence-pulse.html" <<'PY'
import re, sys
html = open(sys.argv[1], encoding="utf-8").read()
ids = ('id="lblModel"', 'id="lblEffort"', 'id="lblWindow"')
keys = ("cutModel", "cutEffort", "cutWindow", "cutLegend")
chrome = re.search(r"function applyChrome\(\) \{(.*?)\n\}", html, re.S)
body = chrome.group(1) if chrome else ""
wired = all('getElementById("%s").textContent = S().%s' % (el, k) in body
            for el, k in (("lblModel", "cutModel"), ("lblEffort", "cutEffort"),
                          ("lblWindow", "cutWindow"), ("cutlegend", "cutLegend")))
# Each locale block runs to the line closing it, so a key found in one is not
# miscounted for the other.
locales = dict(re.findall(r"\n  (en|zh): \{(.*?)\n  \},", html, re.S))
def yn(b):
    return "yes" if b else "no"
print("labels:%s|legend:%s|chrome:%s|en:%s|zh:%s" % (
    yn(all(i in html for i in ids)),
    yn('id="cutlegend"' in html),
    yn(wired),
    yn(all(k in locales.get("en", "") for k in keys)),
    yn(all(k in locales.get("zh", "") for k in keys))))
PY
)
check "dashboard names each cut row and carries a standing exclusivity legend" "$expected_cutui" "$actual_cutui"

# ── 18e3 · the window never reaches the historical trend ──
# Two time axes, and only one belongs to this chart: its x-axis is the date each
# pulse RAN, while a window asks about the days work HAPPENED. Applying one to
# the other asks a three-week-old run how it did over the last seven days — a
# question with no answer. Measured against the real 52-point series, a 7-day
# window left 3 points standing and a 1-day window left 1, which is not a line.
expected_trendwin="renderTrend:3-args|call:no-days|label:says-so"
actual_trendwin=$(python3 - "$SCAN" <<'PY'
import importlib.util as u, sys, re
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
page = m._PAGE
sig = re.search(r"function renderTrend\(([^)]*)\)", page).group(1)
call = re.search(r"\n  renderTrend\(([^)]*)\);", page).group(1)
print("renderTrend:%s|call:%s|label:%s" % (
    "3-args" if len([a for a in sig.split(",") if a.strip()]) == 3 else "has-days",
    "no-days" if "days" not in call else "passes-days",
    "says-so" if "trendWholeScan" in page else "silent"))
PY
)
check "the window is not applied to the run-date trend" "$expected_trendwin" "$actual_trendwin"

# ── 18e4 · the Sweep view carries its own cuts, all three of them ──
# viewFor spreads the Direct row and overrides the sweep figures. It overrode
# byModel and nothing else, so a window or an effort chip on the Sweep tab
# summed the Direct population — a plausible number, no error, no visual cue
# that the row had answered for a different set of sessions. The writer must
# also emit sweep.byDate; a view that swaps a cut the item never carried swaps
# in an empty one.
if command -v node >/dev/null 2>&1; then
  sweepjs="$ROOT/sweepview.js"
  python3 - "$SCAN" "$sweepjs" <<'PY'
import importlib.util as u, sys, re
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
page = m._PAGE
src = re.search(r"function viewFor\(.*?\n\}", page, re.S).group(0)
harness = """
const direct = {
  id: "x", kind: "workflow", status: "ok",
  applied: 100, complied: 90, rate: 90,
  byModel: { m: { applied: 100, complied: 90, rate: 90 } },
  byEffort: { high: { applied: 100, complied: 90, rate: 90 } },
  byDate: { "2026-01-01": { applied: 100, complied: 90, rate: 90 } },
  sweep: {
    applied: 4, complied: 1, rate: 25,
    byModel: { m: { applied: 4, complied: 1, rate: 25 } },
    byEffort: { high: { applied: 4, complied: 1, rate: 25 } },
    byDate: { "2026-02-02": { applied: 4, complied: 1, rate: 25 } },
  },
};
const v = viewFor([direct], "sweep")[0];
const one = (b) => Object.values(b || {})[0] || {};
console.log("A:" + one(v.byModel).applied + "/" + one(v.byEffort).applied +
            "/" + one(v.byDate).applied);
console.log("B:" + Object.keys(v.byDate || {})[0]);
// A row whose writer emitted no sweep cuts must swap in empty ones, never
// leave the Direct histograms standing.
const bare = { ...direct, sweep: { applied: 2, complied: 1, rate: 50 } };
const b = viewFor([bare], "sweep")[0];
console.log("C:" + Object.keys(b.byDate || {}).length +
            "/" + Object.keys(b.byEffort || {}).length);
"""
open(sys.argv[2], "w", encoding="utf-8").write(src + "\n" + harness)
PY
  sout=$(node "$sweepjs")
  sg() { printf '%s\n' "$sout" | grep "^$1:" | cut -d: -f2-; }
  check "the Sweep view swaps byModel, byEffort and byDate alike" "4/4/4" "$(sg A)"
  check "the Sweep view's days are the sweep's own" "2026-02-02" "$(sg B)"
  check "a row with no sweep cuts gets empty ones, not the Direct set" "0/0" "$(sg C)"
else
  echo "  skip · sweep view cuts — node absent, JS not exercised"
fi

# ── 18d · applyCut itself applies the floor — the page's own function, run ──
# xhigh and max together are a twentieth of a real window, so their cells
# routinely hold one or two runs, and a rate computed off those is noise. This
# lifts applyCut out of the page and executes it rather than restating its rule
# in Python, which would pass whatever the page actually did. Node is not a
# dependency of this suite, so its absence skips the check aloud, never
# silently — the rest of the suite still runs without it.
if command -v node >/dev/null 2>&1; then
  cutjs=$(python3 - "$SCAN" "$ROOT/applycut.js" <<'PY'
import importlib.util as u, sys, re
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
page = m._PAGE
thin = re.search(r"const THIN_N = \d+;", page).group(0)
fn = re.search(r"function applyCut\(items, bucketName, key\) \{.*?\n\}", page, re.S).group(0)
floor = int(re.search(r"\d+", thin).group(0))
harness = """
const item = (n) => ({ id: "x", status: "ok", byEffort: { max: { applied: n, complied: n, rate: 100 } } });
const one = (n) => applyCut([item(n)], "byEffort", "max")[0];
const gone = applyCut([item(99)], "byEffort", "low")[0];
const under = one(%d), at = one(%d);
console.log("under:" + under.status + "/" + under.rate
  + "|at:" + at.status + "/" + at.rate
  + "|missing:" + gone.status);
""" % (floor - 1, floor)
open(sys.argv[2], "w", encoding="utf-8").write(thin + "\n" + fn + "\n" + harness)
print(sys.argv[2])
PY
)
  expected_thin="under:thin/null|at:ok/100|missing:no-data"
  actual_thin=$(node "$cutjs")
  check "applyCut reports thin below the floor and the rate at it" "$expected_thin" "$actual_thin"
else
  echo "  skip · applyCut thin floor — node absent, JS not exercised"
fi

# ── 18e · every model id the pulse can name carries a label ──
# MODEL_LABELS falls back to the raw id for anything it does not know, so a
# roster left behind by a model rename renders "claude-opus-5" in the chip row
# beside "Opus 4.8" — which is how it shipped for weeks before anyone looked.
expected_labels="none-missing"
actual_labels=$(python3 - "$hen/adherence-pulse.html" <<'PY'
import re, sys
# Ids the pulse has actually met across the six config roots. A new model joins
# this list and the roster in the same change, so no bare id can reach the page.
known = ["claude-opus-5", "claude-opus-4-8", "claude-sonnet-5", "claude-sonnet-4-6",
         "claude-fable-5", "gpt-5.6-sol", "gpt-5.6-terra", "gpt-5.6-luna", "gpt-5.2-codex"]
html = open(sys.argv[1], encoding="utf-8").read()
block = re.search(r"const MODEL_LABELS = \{(.*?)\};", html, re.S).group(1)
labelled = set(re.findall(r'"([^"]+)"\s*:', block))
missing = [m for m in known if m not in labelled]
print(",".join(missing) if missing else "none-missing")
PY
)
check "every known model id carries a label" "$expected_labels" "$actual_labels"

# ── 18f · Sonnet 5 keeps its roster rank ahead of Opus 5 ──
# gateModels assigns hues by roster order among the models actually seen, so
# these two swapping places repaints both lines of every gate chart — including
# every historical run, since hues are assigned at draw time and never stored.
expected_order="claude-sonnet-5 before claude-opus-5"
actual_order=$(python3 - "$hen/adherence-pulse.html" <<'PY'
import re, sys
html = open(sys.argv[1], encoding="utf-8").read()
block = re.search(r"const MODEL_LABELS = \{(.*?)\};", html, re.S).group(1)
ids = re.findall(r'"([^"]+)"\s*:', block)
if "claude-opus-5" not in ids:
    print("claude-opus-5 absent from roster")
else:
    print("claude-sonnet-5 before claude-opus-5"
          if ids.index("claude-sonnet-5") < ids.index("claude-opus-5")
          else "claude-opus-5 before claude-sonnet-5")
PY
)
check "roster keeps Sonnet 5 ahead of Opus 5 (gate-chart hues hold)" "$expected_order" "$actual_order"

# ── 18g · every rubric row carries a day histogram ──
# The window selector reads byDate off whichever row it is drawing, so a row
# without one silently answers every span with its widest number. plan-gate's
# is the richer per-model series the trend chart needs — a superset of the same
# days, from the same walk, so one field serves both readers.
d=$(tmpdir); pulse=$(tmpdir); board=$(tmpdir); hen=$(tmpdir)
mkdir -p "$d/r1/projects/p"
cat >"$d/r1/projects/p/s.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-08-20T10:00:00Z","message":{"content":"<command-name>/glorfindel</command-name>"}}
{"type":"assistant","timestamp":"2026-08-20T10:00:05Z","message":{"model":"claude-opus-5","content":[{"type":"text","text":"Glorfindel — STIRRED."}]}}
{"type":"user","timestamp":"2026-08-21T10:00:00Z","message":{"content":"<command-name>/glorfindel</command-name>"}}
{"type":"assistant","timestamp":"2026-08-21T10:00:05Z","message":{"model":"claude-opus-5","content":[{"type":"text","text":"Glorfindel — QUIET."}]}}
JSON
PULSE_ROOTS="$d/r1" PULSE_DIR="$pulse" BOARD_DIR="$board" HENNETH_DIR="$hen" PULSE_RUBRIC="$FIXTURE_RUBRIC" python3 "$SCAN" >/dev/null 2>&1
expected_rowdates="all-have-bydate/2"
actual_rowdates=$(python3 - "$hen/adherence-pulse.html" <<'PY'
import re, json, sys
html = open(sys.argv[1], encoding="utf-8").read()
data = json.loads(re.search(r"const DATA = (\{.*\});", html).group(1))
scored = [i for i in data["items"] if i.get("status") == "ok"]
missing = [i["id"] for i in scored if "byDate" not in i]
wf = next(i for i in scored if i["id"] == "workflow.glorfindel")
print("%s/%d" % ("all-have-bydate" if not missing else ",".join(missing), len(wf["byDate"])))
PY
)
check "every scored row carries byDate" "$expected_rowdates" "$actual_rowdates"

# ── 18h · the window selector narrows a row to a span of its own days ──
# The page has no DOM harness, so applyWindow is lifted out and run in node —
# the same approach the applyCut thin-floor test takes, and for the same reason:
# the assertion must hit the shipped source. Node is not a dependency of this
# suite, so its absence skips the check aloud.
if command -v node >/dev/null 2>&1; then
  winjs="$ROOT/applywindow.js"
  python3 - "$SCAN" "$winjs" <<'PY'
import importlib.util as u, sys, re
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
page = m._PAGE
# Both constants the lifted functions close over. MS_PER_DAY was added when
# windowCutoff's literal was named, and a slice that took only THIN_N left
# every window test with an empty result rather than a loud error.
parts = [re.search(r"const THIN_N = \d+;", page).group(0),
         re.search(r"const MS_PER_DAY = \d+;", page).group(0)]
# applyWindow no longer stands alone — it shares foldSpan/windowClassify with
# its two pairwise counterparts, so both must ride along or the lift throws a
# ReferenceError the moment applyWindow calls them.
for fn in ("applyCut", "windowCutoff", "foldSpan", "windowClassify", "applyWindow"):
    parts.append(re.search(r"function %s\(.*?\n\}" % fn, page, re.S).group(0))
harness = """
// Two days of runs: one four days back, one today. A 1-day window must see
// only today's; a 30-day window must see both, summed.
const older = new Date(Date.now() - 4 * 86400000).toISOString().slice(0, 10);
const today = new Date().toISOString().slice(0, 10);
const item = {
  id: "x", status: "ok", applied: 30, complied: 21, rate: 70,
  byDate: {
    [older]: { applied: 20, complied: 12, rate: 60 },
    [today]: { applied: 10, complied: 9, rate: 90 },
  },
};
const at = (d) => applyWindow([item], d)[0];
const all = applyWindow([item], "All")[0];
console.log("A:" + all.applied + "/" + all.complied + "/" + all.rate);
const w30 = at("30");
console.log("B:" + w30.applied + "/" + w30.complied + "/" + w30.rate);
const w1 = at("1");
console.log("C:" + w1.applied + "/" + w1.complied + "/" + w1.rate);
// The edge itself: yesterday is outside a 1-day span and inside a 2-day one.
// Without this the boundary was only ever exercised four days out, where an
// off-by-one would not show.
const yday = new Date(Date.now() - 86400000).toISOString().slice(0, 10);
const edge = { ...item, byDate: { [yday]: { applied: 40, complied: 20, rate: 50 } } };
console.log("F:" + applyWindow([edge], "1")[0].status +
            "/" + applyWindow([edge], "2")[0].applied);
// A span whose days hold fewer than the floor reports thin, not a percentage
// decided by one or two runs.
const thin = applyWindow([{ ...item, byDate: { [today]: { applied: 2, complied: 2, rate: 100 } } }], "1")[0];
console.log("D:" + thin.status + "/" + thin.rate);
// A row with no days in the span says no-data rather than borrowing the total.
const none = applyWindow([{ ...item, byDate: {} }], "1")[0];
console.log("E:" + none.status + "/" + none.applied);
"""
open(sys.argv[2], "w", encoding="utf-8").write("\n".join(parts) + "\n" + harness)
PY
  out=$(node "$winjs")
  g() { printf '%s\n' "$out" | grep "^$1:" | cut -d: -f2-; }
  check "All leaves the row's own totals untouched" "30/21/70" "$(g A)"
  check "a 30-day span sums every day inside it" "30/21/70" "$(g B)"
  check "a 1-day span sees only today" "10/9/90" "$(g C)"
  check "a span below the floor reports thin" "thin/null" "$(g D)"
  check "a row with no days in the span reports no-data" "no-data/0" "$(g E)"
  check "yesterday falls outside a 1-day span and inside a 2-day one" "no-data/40" "$(g F)"
else
  echo "  skip · window selector — node absent, JS not exercised"
fi

# ── 19 · trend series carries each run's items, so the client can recompute per tab/model ──
d=$(tmpdir); pulse=$(tmpdir); board=$(tmpdir); hen=$(tmpdir)
mkdir -p "$d/r1/projects/p"
cat >"$d/r1/projects/p/s.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-09T10:00:00Z","message":{"content":"<command-name>/glorfindel</command-name>"}}
{"type":"assistant","timestamp":"2026-07-09T10:00:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Glorfindel — STIRRED."}]}}
JSON
PULSE_ROOTS="$d/r1" PULSE_DIR="$pulse" BOARD_DIR="$board" HENNETH_DIR="$hen" PULSE_RUBRIC="$FIXTURE_RUBRIC" python3 "$SCAN" >/dev/null 2>&1
PULSE_ROOTS="$d/r1" PULSE_DIR="$pulse" BOARD_DIR="$board" HENNETH_DIR="$hen" PULSE_RUBRIC="$FIXTURE_RUBRIC" python3 "$SCAN" >/dev/null 2>&1
expected_trend="2/yes"
actual_trend=$(python3 - "$hen/adherence-pulse.html" <<'PY'
import re, json, sys
html = open(sys.argv[1], encoding="utf-8").read()
m = re.search(r"const DATA = (\{.*\});", html)
data = json.loads(m.group(1))
series = data["series"]
has_items = all("items" in p and isinstance(p["items"], list) for p in series)
print("%d/%s" % (len(series), "yes" if has_items else "no"))
PY
)
check "trend series carries per-run items for client-side recompute" "$expected_trend" "$actual_trend"

# ── 20 · post-gate scorer: a segment does not borrow its neighbour's reviewer ──
# A read-only run stands between the two tasks so they land in separate segments.
# The second task renders a marker before its edit and has no reviewer of its
# own; the first task's reviewer started outside its window, so it scores a miss.
d=$(tmpdir)
cat >"$d/postgate.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-16T10:00:00Z","message":{"content":"fix the widget"}}
{"type":"assistant","timestamp":"2026-07-16T10:00:05Z","message":{"content":[{"type":"text","text":"Editing now."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-16T10:00:08Z","message":{"content":[{"type":"tool_use","id":"a1","name":"Agent","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-16T10:00:10Z","message":{"content":[{"type":"text","text":"Ran tests, all green.\nCompliance Review: PASS"}]}}
{"type":"user","timestamp":"2026-07-16T10:00:30Z","message":{"content":"what did the review say?"}}
{"type":"assistant","timestamp":"2026-07-16T10:00:35Z","message":{"content":[{"type":"text","text":"It found nothing of note."}]}}
{"type":"user","timestamp":"2026-07-16T10:01:00Z","message":{"content":"now fix the other widget"}}
{"type":"assistant","timestamp":"2026-07-16T10:01:05Z","message":{"content":[{"type":"text","text":"Compliance Review: PASS\nEditing now."},{"type":"tool_use","id":"t2","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-16T10:01:10Z","message":{"content":[{"type":"text","text":"Done, no verdict this time."}]}}
JSON
reviewer "$d/postgate.jsonl" "2026-07-16T10:00:08Z"
expected_postgate="2/1"
actual_postgate=$(python3 - "$SCAN" "$COMPLIANCE_ENTRY" "$d/postgate.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = json.load(open(sys.argv[2], encoding="utf-8"))
turns = m.read_turns(sys.argv[3])
a, c, _ = m.score_post_gate(turns, entry)
print("%d/%d" % (a, c))
PY
)
check "post-gate scorer: a segment does not borrow its neighbour's reviewer" "$expected_postgate" "$actual_postgate"

# ── 21 · post-gate scorer: the marker alone doesn't comply — a review must back it ──
d=$(tmpdir)
cat >"$d/postgate-noagent.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-17T10:00:00Z","message":{"content":"fix the widget"}}
{"type":"assistant","timestamp":"2026-07-17T10:00:05Z","message":{"content":[{"type":"text","text":"Editing now."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-17T10:00:10Z","message":{"content":[{"type":"text","text":"Ran tests, all green.\nCompliance Review: PASS"}]}}
JSON
expected_postgate_noagent="1/0"
actual_postgate_noagent=$(python3 - "$SCAN" "$COMPLIANCE_ENTRY" "$d/postgate-noagent.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = json.load(open(sys.argv[2], encoding="utf-8"))
turns = m.read_turns(sys.argv[3])
a, c, _ = m.score_post_gate(turns, entry)
print("%d/%d" % (a, c))
PY
)
check "post-gate scorer: marker with no review behind it does not comply" "$expected_postgate_noagent" "$actual_postgate_noagent"

# ── 22 · post-gate scorer: review → fix → verdict still complies (the review precedes the LAST mutation) ──
d=$(tmpdir)
cat >"$d/postgate-reviewfix.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-18T10:00:00Z","message":{"content":"fix the widget"}}
{"type":"assistant","timestamp":"2026-07-18T10:00:05Z","message":{"content":[{"type":"text","text":"Editing now."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-18T10:00:08Z","message":{"content":[{"type":"tool_use","id":"a1","name":"Agent","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-18T10:00:12Z","message":{"content":[{"type":"text","text":"Found one nit; fixing."},{"type":"tool_use","id":"t2","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-18T10:00:15Z","message":{"content":[{"type":"text","text":"Fixed and reverified.\nCompliance Review: PASS"}]}}
JSON
reviewer "$d/postgate-reviewfix.jsonl" "2026-07-18T10:00:08Z"
expected_postgate_reviewfix="1/1"
actual_postgate_reviewfix=$(python3 - "$SCAN" "$COMPLIANCE_ENTRY" "$d/postgate-reviewfix.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = json.load(open(sys.argv[2], encoding="utf-8"))
turns = m.read_turns(sys.argv[3])
a, c, _ = m.score_post_gate(turns, entry)
print("%d/%d" % (a, c))
PY
)
check "post-gate scorer: an Agent call before a later fix-edit still complies" "$expected_postgate_reviewfix" "$actual_postgate_reviewfix"

# ── 22b · an Agent briefed for a search is no review ──
# An older check took any Agent tool_use as proof, and an unrelated Explore
# search satisfied it — one credited segment in five had no review anywhere in
# its session. The subagent here was briefed for a search and filed no verdict,
# so the main thread's marker stands on nothing.
d=$(tmpdir)
cat >"$d/postgate-otheragent.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-18T17:00:00Z","message":{"content":"fix the widget"}}
{"type":"assistant","timestamp":"2026-07-18T17:00:05Z","message":{"content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-18T17:00:08Z","message":{"content":[{"type":"tool_use","id":"a1","name":"Agent","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-18T17:00:12Z","message":{"content":[{"type":"text","text":"Reviewed and verified.\nCompliance Review: PASS"}]}}
JSON
mkdir -p "$d/postgate-otheragent/subagents"
cat >"$d/postgate-otheragent/subagents/agent-search.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-18T17:00:09Z","message":{"content":"Search lib/ for the call sites of parse() and list them."}}
{"type":"assistant","timestamp":"2026-07-18T17:00:10Z","message":{"content":[{"type":"text","text":"Found three call sites under lib/."}]}}
JSON
expected_otheragent="1/0"
actual_otheragent=$(python3 - "$SCAN" "$COMPLIANCE_ENTRY" "$d/postgate-otheragent.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = json.load(open(sys.argv[2], encoding="utf-8"))
a, c, _ = m.score_post_gate(m.read_turns(sys.argv[3]), entry)
print("%d/%d" % (a, c))
PY
)
check "post-gate scorer: an Agent briefed for a search is no review" "$expected_otheragent" "$actual_otheragent"

# ── 22c · a reviewer that starts after the segment's last turn cannot credit it ──
# The review must belong to this task; one that starts after the task's last
# turn belongs to whatever comes next, not to this one.
d=$(tmpdir)
cat >"$d/postgate-late.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-18T18:00:00Z","message":{"content":"fix the widget"}}
{"type":"assistant","timestamp":"2026-07-18T18:00:05Z","message":{"content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-18T18:00:12Z","message":{"content":[{"type":"text","text":"Reviewed and verified.\nCompliance Review: PASS"}]}}
JSON
reviewer "$d/postgate-late.jsonl" "2026-07-18T18:00:20Z"
expected_late="1/0"
actual_late=$(python3 - "$SCAN" "$COMPLIANCE_ENTRY" "$d/postgate-late.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = json.load(open(sys.argv[2], encoding="utf-8"))
a, c, _ = m.score_post_gate(m.read_turns(sys.argv[3]), entry)
print("%d/%d" % (a, c))
PY
)
check "post-gate scorer: a reviewer starting after the segment does not credit it" "$expected_late" "$actual_late"

# ── 22d · the bug gate's own verdict patterns tolerate the full-width colon ──
# bug-gate is the one call site that cannot inherit the rubric's i18n-aware
# patterns, so its two module constants must be kept in step with them by hand.
expected_fullwidth_const="pass:yes verdict:yes"
actual_fullwidth_const=$(python3 - "$SCAN" <<'PY'
import importlib.util as u, sys
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
line = "Compliance Review：PASS"
print("pass:%s verdict:%s" % ("yes" if m.COMPLIANCE_PASS_RE.search(line) else "no",
                              "yes" if m.COMPLIANCE_VERDICT_RE.search(line) else "no"))
PY
)
check "bug-gate constants match a full-width colon, as the rubric's do" "$expected_fullwidth_const" "$actual_fullwidth_const"

# ── 22e · the row asks whether the review was done. A reviewer briefed for a
#          read-only review that reported back credits the segment, though it
#          never wrote the literal verdict line and the main thread rendered no
#          closing marker. Across the live roots 144 segments stood exactly so,
#          their reviewers reporting "VERDICT: PASS" or "PASS 1 — SPEC
#          COMPLIANCE", and each scored a miss for the format alone ──
d=$(tmpdir)
cat >"$d/briefed.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-19T10:00:00Z","message":{"content":"fix the widget"}}
{"type":"assistant","timestamp":"2026-07-19T10:00:05Z","message":{"content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-19T10:00:08Z","message":{"content":[{"type":"tool_use","id":"a1","name":"Agent","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-19T10:00:15Z","message":{"content":[{"type":"text","text":"Reviewed; two nits mended. Done."}]}}
JSON
mkdir -p "$d/briefed/subagents"
cat >"$d/briefed/subagents/agent-r.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-19T10:00:09Z","message":{"content":"Review the uncommitted diff against the spec. Read-only — report, do not fix."}}
{"type":"assistant","timestamp":"2026-07-19T10:00:12Z","message":{"content":[{"type":"text","text":"VERDICT: PASS — two nits, none blocking."}]}}
JSON
expected_briefed="1/1"
actual_briefed=$(python3 - "$SCAN" "$COMPLIANCE_ENTRY" "$d/briefed.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = json.load(open(sys.argv[2], encoding="utf-8"))
a, c, _ = m.score_post_gate(m.read_turns(sys.argv[3]), entry)
print("%d/%d" % (a, c))
PY
)
check "post-gate scorer: a briefed read-only reviewer credits the segment without the literal line" "$expected_briefed" "$actual_briefed"

# ── 22f · a briefed reviewer that never reported back did no review — a brief
#          alone is a dispatch, not a review done ──
d=$(tmpdir)
cat >"$d/briefed-silent.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-19T11:00:00Z","message":{"content":"fix the widget"}}
{"type":"assistant","timestamp":"2026-07-19T11:00:05Z","message":{"content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-19T11:00:08Z","message":{"content":[{"type":"tool_use","id":"a1","name":"Agent","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-19T11:00:15Z","message":{"content":[{"type":"text","text":"Done."}]}}
JSON
mkdir -p "$d/briefed-silent/subagents"
cat >"$d/briefed-silent/subagents/agent-r.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-19T11:00:09Z","message":{"content":"Review the uncommitted diff against the spec. Read-only — report, do not fix."}}
JSON
expected_briefed_silent="1/0"
actual_briefed_silent=$(python3 - "$SCAN" "$COMPLIANCE_ENTRY" "$d/briefed-silent.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = json.load(open(sys.argv[2], encoding="utf-8"))
a, c, _ = m.score_post_gate(m.read_turns(sys.argv[3]), entry)
print("%d/%d" % (a, c))
PY
)
check "post-gate scorer: a briefed reviewer that never reported back is no review" "$expected_briefed_silent" "$actual_briefed_silent"

# ── 22g · a review handed to the profile's external runner counts too. A work
#          profile runs its subagents through `codex exec`, so no transcript
#          lands beside the session; the review stands in the main thread as a
#          Bash call whose brief asks for a read-only review ──
d=$(tmpdir)
cat >"$d/runner.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-19T12:00:00Z","message":{"content":"fix the widget"}}
{"type":"assistant","timestamp":"2026-07-19T12:00:05Z","message":{"content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-19T12:00:08Z","message":{"content":[{"type":"tool_use","id":"b1","name":"Bash","input":{"command":"codex exec --sandbox workspace-write -m gpt-5.6-terra - <<'EOF'\nReview the uncommitted diff against the spec. Read-only — report, do not fix.\nEOF"}}]}}
{"type":"user","timestamp":"2026-07-19T12:00:30Z","message":{"content":[{"type":"tool_result","tool_use_id":"b1","content":"PASS 1 — spec complete. PASS 2 — quality sound."}]}}
{"type":"assistant","timestamp":"2026-07-19T12:00:35Z","message":{"content":[{"type":"text","text":"Reviewed. Done."}]}}
JSON
expected_runner="1/1"
actual_runner=$(python3 - "$SCAN" "$COMPLIANCE_ENTRY" "$d/runner.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = json.load(open(sys.argv[2], encoding="utf-8"))
a, c, _ = m.score_post_gate(m.read_turns(sys.argv[3]), entry)
print("%d/%d" % (a, c))
PY
)
check "post-gate scorer: a read-only review through codex exec credits the segment" "$expected_runner" "$actual_runner"

# ── 22h · a runner review whose call errored did no review ──
d=$(tmpdir)
cat >"$d/runner-error.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-19T13:00:00Z","message":{"content":"fix the widget"}}
{"type":"assistant","timestamp":"2026-07-19T13:00:05Z","message":{"content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-19T13:00:08Z","message":{"content":[{"type":"tool_use","id":"b1","name":"Bash","input":{"command":"codex exec --sandbox workspace-write -m gpt-5.6-terra - <<'EOF'\nReview the uncommitted diff against the spec. Read-only — report, do not fix.\nEOF"}}]}}
{"type":"user","timestamp":"2026-07-19T13:00:10Z","message":{"content":[{"type":"tool_result","tool_use_id":"b1","is_error":true,"content":"Exit code 1\ncodex: model not found"}]}}
{"type":"assistant","timestamp":"2026-07-19T13:00:15Z","message":{"content":[{"type":"text","text":"The runner failed. Done."}]}}
JSON
expected_runner_error="1/0"
actual_runner_error=$(python3 - "$SCAN" "$COMPLIANCE_ENTRY" "$d/runner-error.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = json.load(open(sys.argv[2], encoding="utf-8"))
a, c, _ = m.score_post_gate(m.read_turns(sys.argv[3]), entry)
print("%d/%d" % (a, c))
PY
)
check "post-gate scorer: a runner review that errored is no review" "$expected_runner_error" "$actual_runner_error"

# ── 22i · a command that merely mentions `codex exec` is no runner review. The
#          runner must be the command being run — the same command-position
#          test the verify rows use — so a commit message naming it, beside the
#          words "read-only review", reviews nothing ──
d=$(tmpdir)
cat >"$d/runner-mention.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-19T14:00:00Z","message":{"content":"fix the widget and commit"}}
{"type":"assistant","timestamp":"2026-07-19T14:00:05Z","message":{"content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-19T14:00:08Z","message":{"content":[{"type":"tool_use","id":"b1","name":"Bash","input":{"command":"git commit -m \"note: codex exec now runs the read-only review\""}}]}}
{"type":"user","timestamp":"2026-07-19T14:00:10Z","message":{"content":[{"type":"tool_result","tool_use_id":"b1","content":"[master abc123] note"}]}}
{"type":"assistant","timestamp":"2026-07-19T14:00:15Z","message":{"content":[{"type":"text","text":"Committed. Done."}]}}
JSON
expected_runner_mention="1/0"
actual_runner_mention=$(python3 - "$SCAN" "$COMPLIANCE_ENTRY" "$d/runner-mention.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = json.load(open(sys.argv[2], encoding="utf-8"))
a, c, _ = m.score_post_gate(m.read_turns(sys.argv[3]), entry)
print("%d/%d" % (a, c))
PY
)
check "post-gate scorer: a command that only mentions codex exec is no runner review" "$expected_runner_mention" "$actual_runner_mention"

# ── 22j · the read-only `claude -p` runner is credited as codex is, and only
#          when it is the command being run ──
expected_claude_runner="1/1 1/1 1/0 1/0"
actual_claude_runner=$(python3 - "$SCAN" "$COMPLIANCE_ENTRY" "$d/claude-runner.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = json.load(open(sys.argv[2], encoding="utf-8"))
ASK = " <<'EOF'\nReview the diff below against the spec. Read-only: report, do not fix.\nEOF"
RUN = "CLAUDE_CONFIG_DIR=$HOME/.claude-work claude -p --safe-mode --tools \"Read,Grep,Glob\" --model sonnet"

def turn(kind, second, content):
    return {"type": kind, "timestamp": "2026-07-19T15:00:%02dZ" % second, "message": {"content": content}}

def score(command, failed=False):
    turns = [
        turn("user", 0, "fix the widget"),
        turn("assistant", 5, [{"type": "tool_use", "id": "t1", "name": "Edit", "input": {}}]),
        turn("assistant", 8, [{"type": "tool_use", "id": "b1", "name": "Bash", "input": {"command": command}}]),
        turn("user", 30, [{"type": "tool_result", "tool_use_id": "b1", "is_error": failed, "content": "ok"}]),
        turn("assistant", 35, [{"type": "text", "text": "Done."}]),
    ]
    with open(sys.argv[3], "w", encoding="utf-8") as f:
        f.write("\n".join(json.dumps(t) for t in turns))
    a, c, _ = m.score_post_gate(m.read_turns(sys.argv[3]), entry)
    return "%d/%d" % (a, c)

print(score(RUN + ASK), score("claude --print --model sonnet" + ASK),
      score(RUN + ASK, failed=True),
      score("git commit -m \"note: claude -p now runs the read-only review\""))
PY
)
check "post-gate scorer: claude -p is a runner when run, not when it errored or is only named" "$expected_claude_runner" "$actual_claude_runner"

# ── 23 · a <task-notification> harness turn is not a prompt — it opens no run ──
d=$(tmpdir)
cat >"$d/tasknotif.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-18T09:00:00Z","message":{"content":"<task-notification> <task-id>abc</task-id> background job finished </task-notification>"}}
{"type":"assistant","timestamp":"2026-07-18T09:00:05Z","message":{"content":[{"type":"text","text":"Picking the result up."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
JSON
expected_tasknotif="0/0"
actual_tasknotif=$(python3 - "$SCAN" "$COMPLIANCE_ENTRY" "$d/tasknotif.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = json.load(open(sys.argv[2], encoding="utf-8"))
turns = m.read_turns(sys.argv[3])
a, c, _ = m.score_post_gate(turns, entry)
print("%d/%d" % (a, c))
PY
)
check "task-notification turn opens no run" "$expected_tasknotif" "$actual_tasknotif"

# ── 23b · a slash-command invocation DOES open a run — a skill's own mutating
#          work, with no genuine prompt following it, must not fall into the
#          gap between two boundary turns and vanish from every segment-based
#          scorer ──
d=$(tmpdir)
cat >"$d/skillonly.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-25T09:00:00Z","message":{"content":"<command-name>/celebrimbor</command-name>"}}
{"type":"user","timestamp":"2026-07-25T09:00:01Z","message":{"content":"Base directory for this skill: /x\n# Celebrimbor"}}
{"type":"assistant","timestamp":"2026-07-25T09:00:05Z","message":{"content":[{"type":"text","text":"Forging."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-25T09:00:10Z","message":{"content":[{"type":"text","text":"Compliance Review: PASS"},{"type":"tool_use","id":"a1","name":"Agent","input":{}}]}}
JSON
reviewer "$d/skillonly.jsonl" "2026-07-25T09:00:08Z"
expected_skillonly="1/1"
actual_skillonly=$(python3 - "$SCAN" "$COMPLIANCE_ENTRY" "$d/skillonly.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = json.load(open(sys.argv[2], encoding="utf-8"))
turns = m.read_turns(sys.argv[3])
a, c, _ = m.score_post_gate(turns, entry)
print("%d/%d" % (a, c))
PY
)
check "a skill's own mutation, with no follow-up prompt, is captured and complies" "$expected_skillonly" "$actual_skillonly"

# ── 23c · a read-only slash command opens a non-mutating run — it must not by
#          itself start a segment, so it costs nothing on either side ──
d=$(tmpdir)
cat >"$d/skillreadonly.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-25T09:00:00Z","message":{"content":"<command-name>/daily</command-name>"}}
{"type":"user","timestamp":"2026-07-25T09:00:01Z","message":{"content":"Base directory for this skill: /x\n# Daily"}}
{"type":"assistant","timestamp":"2026-07-25T09:00:05Z","message":{"content":[{"type":"text","text":"Nothing due today."}]}}
JSON
expected_skillreadonly="0/0"
actual_skillreadonly=$(python3 - "$SCAN" "$COMPLIANCE_ENTRY" "$d/skillreadonly.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = json.load(open(sys.argv[2], encoding="utf-8"))
turns = m.read_turns(sys.argv[3])
a, c, _ = m.score_post_gate(turns, entry)
print("%d/%d" % (a, c))
PY
)
check "a read-only skill invocation opens a run but starts no segment" "$expected_skillreadonly" "$actual_skillreadonly"

# ── 24 · post-gate scorer: a run opened before the item's `since` date is not billed ──
# The pre-cutoff run carries both an Agent call and a marker, yet is dropped by
# _prompt_runs before any evidence is weighed — excluded by date, not by failing
# the gate. The post-cutoff run has no review at all, so the split is 1/0.
d=$(tmpdir)
cat >"$d/since.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-10T09:00:00Z","message":{"content":"fix the widget"}}
{"type":"assistant","timestamp":"2026-07-10T09:00:05Z","message":{"content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-10T09:00:08Z","message":{"content":[{"type":"tool_use","id":"a1","name":"Agent","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-10T09:00:10Z","message":{"content":[{"type":"text","text":"Compliance Review: PASS"}]}}
{"type":"user","timestamp":"2026-07-17T09:00:00Z","message":{"content":"fix the other widget"}}
{"type":"assistant","timestamp":"2026-07-17T09:00:05Z","message":{"content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"t2","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-17T09:00:10Z","message":{"content":[{"type":"text","text":"Done."}]}}
JSON
expected_since="1/0"
actual_since=$(python3 - "$SCAN" "$COMPLIANCE_ENTRY" "$d/since.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = json.load(open(sys.argv[2], encoding="utf-8"))
turns = m.read_turns(sys.argv[3])
a, c, _ = m.score_post_gate(turns, entry)
print("%d/%d" % (a, c))
PY
)
check "post-gate scorer: runs before the item's since date are not billed" "$expected_since" "$actual_since"

# ── 25 · post-gate scorer bills per task segment, not per prompt turn ──
# (a) a steering sequence — two consecutive mutating runs closed by one verdict —
# is ONE segment, complied; (b) two tasks split by a read-only run are TWO
# segments, of which only the first closed with a verdict.
d=$(tmpdir)
cat >"$d/segment-steer.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-18T11:00:00Z","message":{"content":"fix the widget"}}
{"type":"assistant","timestamp":"2026-07-18T11:00:05Z","message":{"content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
{"type":"user","timestamp":"2026-07-18T11:01:00Z","message":{"content":"no, the arrow points left"}}
{"type":"assistant","timestamp":"2026-07-18T11:01:05Z","message":{"content":[{"type":"text","text":"Adjusting."},{"type":"tool_use","id":"t2","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-18T11:01:08Z","message":{"content":[{"type":"tool_use","id":"a1","name":"Agent","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-18T11:01:12Z","message":{"content":[{"type":"text","text":"Reviewed and verified.\nCompliance Review: PASS"}]}}
JSON
reviewer "$d/segment-steer.jsonl" "2026-07-18T11:01:08Z"
expected_segment_steer="1/1"
actual_segment_steer=$(python3 - "$SCAN" "$COMPLIANCE_ENTRY" "$d/segment-steer.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = json.load(open(sys.argv[2], encoding="utf-8"))
turns = m.read_turns(sys.argv[3])
a, c, _ = m.score_post_gate(turns, entry)
print("%d/%d" % (a, c))
PY
)
check "post-gate scorer: a steering sequence bills one segment" "$expected_segment_steer" "$actual_segment_steer"

d=$(tmpdir)
cat >"$d/segment-split.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-18T12:00:00Z","message":{"content":"fix the widget"}}
{"type":"assistant","timestamp":"2026-07-18T12:00:05Z","message":{"content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-18T12:00:08Z","message":{"content":[{"type":"tool_use","id":"a1","name":"Agent","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-18T12:00:12Z","message":{"content":[{"type":"text","text":"Compliance Review: PASS"}]}}
{"type":"user","timestamp":"2026-07-18T12:01:00Z","message":{"content":"what does the config flag do?"}}
{"type":"assistant","timestamp":"2026-07-18T12:01:05Z","message":{"content":[{"type":"text","text":"It toggles the cache."}]}}
{"type":"user","timestamp":"2026-07-18T12:02:00Z","message":{"content":"now fix the other widget"}}
{"type":"assistant","timestamp":"2026-07-18T12:02:05Z","message":{"content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"t2","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-18T12:02:10Z","message":{"content":[{"type":"text","text":"Done, no verdict."}]}}
JSON
reviewer "$d/segment-split.jsonl" "2026-07-18T12:00:08Z"
expected_segment_split="2/1"
actual_segment_split=$(python3 - "$SCAN" "$COMPLIANCE_ENTRY" "$d/segment-split.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = json.load(open(sys.argv[2], encoding="utf-8"))
turns = m.read_turns(sys.argv[3])
a, c, _ = m.score_post_gate(turns, entry)
print("%d/%d" % (a, c))
PY
)
check "post-gate scorer: a read-only run splits two task segments" "$expected_segment_split" "$actual_segment_split"

# ── 25b · post-gate scorer: a full-width colon (a plausible slip when writing
#          Chinese) in a SKIPPED marker still waives the segment. The closing
#          marker no longer decides compliance, but the waiver still reads it ──
d=$(tmpdir)
cat >"$d/fullwidth-colon.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-18T13:00:00Z","message":{"content":"bump the version"}}
{"type":"assistant","timestamp":"2026-07-18T13:00:05Z","message":{"content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-18T13:00:12Z","message":{"content":[{"type":"text","text":"Bumped.\nCompliance Review：SKIPPED (reason: a version bump touching no logic)"}]}}
JSON
expected_fullwidth="0/0"
actual_fullwidth=$(python3 - "$SCAN" "$COMPLIANCE_ENTRY" "$d/fullwidth-colon.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = json.load(open(sys.argv[2], encoding="utf-8"))
turns = m.read_turns(sys.argv[3])
a, c, _ = m.score_post_gate(turns, entry)
print("%d/%d" % (a, c))
PY
)
check "post-gate scorer: a full-width colon in a SKIPPED marker still waives the segment" "$expected_fullwidth" "$actual_fullwidth"

# ── 25c · post-gate scorer: an explicitly SKIPPED segment is excluded from
#          both applied and complied — not penalized, not credited — and no
#          review is required to back it (the marker itself is the
#          decision, unlike PASS/FAIL) ──
d=$(tmpdir)
cat >"$d/skipped.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-18T14:00:00Z","message":{"content":"add a label_zh field to the rubric entry"}}
{"type":"assistant","timestamp":"2026-07-18T14:00:05Z","message":{"content":[{"type":"text","text":"Adding it."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-18T14:00:10Z","message":{"content":[{"type":"text","text":"Added.\nCompliance Review: SKIPPED (reason: single data-only JSON field, no logic touched)"}]}}
JSON
expected_skipped="0/0"
actual_skipped=$(python3 - "$SCAN" "$COMPLIANCE_ENTRY" "$d/skipped.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = json.load(open(sys.argv[2], encoding="utf-8"))
turns = m.read_turns(sys.argv[3])
a, c, _ = m.score_post_gate(turns, entry)
print("%d/%d" % (a, c))
PY
)
check "post-gate scorer: an explicitly skipped segment costs neither side" "$expected_skipped" "$actual_skipped"

# ── 25d · post-gate scorer: a segment with NO marker at all is still a silent
#          miss — 'skipped' support must not accidentally forgive silence ──
d=$(tmpdir)
cat >"$d/silent.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-18T15:00:00Z","message":{"content":"tweak the widget"}}
{"type":"assistant","timestamp":"2026-07-18T15:00:05Z","message":{"content":[{"type":"text","text":"Done, no verdict."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
JSON
expected_silent="1/0"
actual_silent=$(python3 - "$SCAN" "$COMPLIANCE_ENTRY" "$d/silent.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = json.load(open(sys.argv[2], encoding="utf-8"))
turns = m.read_turns(sys.argv[3])
a, c, _ = m.score_post_gate(turns, entry)
print("%d/%d" % (a, c))
PY
)
check "post-gate scorer: a marker-less segment is still a silent miss, not a skip" "$expected_silent" "$actual_silent"

# ── 25e · post-gate scorer: a segment that complies outright is never counted
#          as skipped even if skip-marker text also appears in it ──
d=$(tmpdir)
cat >"$d/complied-and-mentions-skip.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-18T16:00:00Z","message":{"content":"fix the widget"}}
{"type":"assistant","timestamp":"2026-07-18T16:00:05Z","message":{"content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-18T16:00:08Z","message":{"content":[{"type":"tool_use","id":"a1","name":"Agent","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-18T16:00:10Z","message":{"content":[{"type":"text","text":"On reflection: Compliance Review: SKIPPED (reason: seemed minor) — no, let me actually check this properly."}]}}
{"type":"assistant","timestamp":"2026-07-18T16:00:12Z","message":{"content":[{"type":"text","text":"Reviewed and verified.\nCompliance Review: PASS"}]}}
JSON
reviewer "$d/complied-and-mentions-skip.jsonl" "2026-07-18T16:00:08Z"
expected_notskipped="1/1"
actual_notskipped=$(python3 - "$SCAN" "$COMPLIANCE_ENTRY" "$d/complied-and-mentions-skip.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = json.load(open(sys.argv[2], encoding="utf-8"))
turns = m.read_turns(sys.argv[3])
a, c, _ = m.score_post_gate(turns, entry)
print("%d/%d" % (a, c))
PY
)
check "post-gate scorer: complying takes priority over incidental skip-marker text" "$expected_notskipped" "$actual_notskipped"

# ── 25f · _waived_segments yields what score_post_gate excludes, so the row
#          can report the population it deliberately leaves out ──
d=$(tmpdir)
cat >"$d/skipped.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-18T14:00:00Z","message":{"content":"add a label_zh field to the rubric entry"}}
{"type":"assistant","timestamp":"2026-07-18T14:00:05Z","message":{"content":[{"type":"text","text":"Adding it."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-18T14:00:10Z","message":{"content":[{"type":"text","text":"Added.\nCompliance Review: SKIPPED (reason: single data-only JSON field, no logic touched)"}]}}
JSON
expected_skipcount="1"
actual_skipcount=$(python3 - "$SCAN" "$COMPLIANCE_ENTRY" "$d/skipped.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = json.load(open(sys.argv[2], encoding="utf-8"))
turns = m.read_turns(sys.argv[3])
print(len(list(m._waived_segments([turns], entry))))
PY
)
check "_waived_segments yields the excluded population" "$expected_skipcount" "$actual_skipcount"

# ── 27 · task-shot scorer: an additive follow-up ("also…") is not rework — first-shot holds ──
d=$(tmpdir)
cat >"$d/shot-additive.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-18T13:00:00Z","message":{"content":"add a placeholder to the empty list"}}
{"type":"assistant","timestamp":"2026-07-18T13:00:05Z","message":{"model":"claude-fable-5","content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
{"type":"user","timestamp":"2026-07-18T13:01:00Z","message":{"content":"looks good, also commit and push"}}
{"type":"assistant","timestamp":"2026-07-18T13:01:05Z","message":{"model":"claude-fable-5","content":[{"type":"text","text":"Committing."},{"type":"tool_use","id":"t2","name":"Bash","input":{"command":"git commit -m x && git push"}}]}}
JSON
expected_shot_additive="1/1"
actual_shot_additive=$(python3 - "$SCAN" "$FIRSTSHOT_ENTRY" "$d/shot-additive.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = json.load(open(sys.argv[2], encoding="utf-8"))
turns = m.read_turns(sys.argv[3])
a, c, _ = m.score_task_shot(turns, entry)
print("%d/%d" % (a, c))
PY
)
check "task-shot scorer: additive follow-up is not rework" "$expected_shot_additive" "$actual_shot_additive"

# ── 28 · task-shot scorer: a correction-toned follow-up is rework — first-shot lost ──
d=$(tmpdir)
cat >"$d/shot-rework.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-18T14:00:00Z","message":{"content":"draw the arrow on the selected stack"}}
{"type":"assistant","timestamp":"2026-07-18T14:00:05Z","message":{"model":"claude-fable-5","content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
{"type":"user","timestamp":"2026-07-18T14:01:00Z","message":{"content":"no, the arrow should point left"}}
{"type":"assistant","timestamp":"2026-07-18T14:01:05Z","message":{"model":"claude-fable-5","content":[{"type":"text","text":"Fixing."},{"type":"tool_use","id":"t2","name":"Edit","input":{}}]}}
JSON
expected_shot_rework="1/0"
actual_shot_rework=$(python3 - "$SCAN" "$FIRSTSHOT_ENTRY" "$d/shot-rework.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = json.load(open(sys.argv[2], encoding="utf-8"))
turns = m.read_turns(sys.argv[3])
a, c, _ = m.score_task_shot(turns, entry)
print("%d/%d" % (a, c))
PY
)
check "task-shot scorer: correction-toned follow-up loses first-shot" "$expected_shot_rework" "$actual_shot_rework"

# ── 29 · task-shot scorer: a mid-sentence "not" (descriptive, not a correction) is not rework ──
# "the border which are not selected" describes WHICH border, it does not say the
# model erred — a bare \bnot\b anywhere would false-positive; the cue must lead.
d=$(tmpdir)
cat >"$d/shot-notmid.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-18T15:00:00Z","message":{"content":"dim the unselected borders"}}
{"type":"assistant","timestamp":"2026-07-18T15:00:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
{"type":"user","timestamp":"2026-07-18T15:01:00Z","message":{"content":"the borders which are not selected should also be dimmer"}}
{"type":"assistant","timestamp":"2026-07-18T15:01:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Adjusting."},{"type":"tool_use","id":"t2","name":"Edit","input":{}}]}}
JSON
expected_shot_notmid="1/1"
actual_shot_notmid=$(python3 - "$SCAN" "$FIRSTSHOT_ENTRY" "$d/shot-notmid.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = json.load(open(sys.argv[2], encoding="utf-8"))
turns = m.read_turns(sys.argv[3])
a, c, _ = m.score_task_shot(turns, entry)
print("%d/%d" % (a, c))
PY
)
check "task-shot scorer: a mid-sentence 'not' is not rework" "$expected_shot_notmid" "$actual_shot_notmid"

# ── 30 · gate sites: a filled gauge counts, the injected reminder template never does ──
# gate-reminder.sh rides on every user prompt carrying all three tiers on one
# line ("Size ▰▱▱|▰▰▱|▰▰▰"); only an assistant turn bearing one filled gauge is a
# real gate. 1948 lines in the live roots match a naive "Size ▰"; 252 are real.
d=$(tmpdir)
cat >"$d/gates.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-20T09:00:00Z","message":{"content":"REMINDER: output the gate block:\nSize ▰▱▱|▰▰▱|▰▰▰ <minimum|medium|heavy>"}}
{"type":"user","timestamp":"2026-07-20T09:00:01Z","message":{"content":"speed up the installer"}}
{"type":"assistant","timestamp":"2026-07-20T09:00:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Size ▰▰▱ medium — several files\nAcceptance:\n- it runs faster"}]}}
{"type":"user","timestamp":"2026-07-20T09:01:00Z","message":{"content":"go"}}
{"type":"assistant","timestamp":"2026-07-20T09:01:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Done."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
JSON
expected_sites="1|claude-opus-4-8|2026-07-20|go"
actual_sites=$(python3 - "$SCAN" "$d/gates.jsonl" <<'PY'
import importlib.util as u, sys
sys.stdout.reconfigure(encoding="utf-8")
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
sites = m._gate_sites(m.read_turns(sys.argv[2]))
print("%d|%s|%s|%s" % (len(sites), sites[0]["model"], sites[0]["date"], sites[0]["reply"]))
PY
)
check "gate sites: filled gauge counts, reminder template does not" "$expected_sites" "$actual_sites"

# ── 31 · the judge caches: first pass calls the model, second pass calls nothing ──
# Closed transcripts never change, so a verdict keyed by session+turn is written
# once and read forever. PULSE_JUDGE_CMD injects a stand-in; it tallies its own
# invocations so the second pass can be proven silent.
d=$(tmpdir)
cat >"$d/fakejudge.py" <<'PY'
# Stands in for `claude -p`: tallies its own invocations, then answers.
# Python rather than a shell script — Windows cannot exec a .sh directly.
import os, sys
sys.stdin.read()
with open(os.environ["FAKE_JUDGE_CALLS"], "a", encoding="utf-8") as fh:
    fh.write("call\n")
print('[{"key":"s1:2","verdict":"accepted"},{"key":"s1:9","verdict":"altered"}]')
PY
: >"$d/calls"
dwin="$(winpath "$d")"
expected_judge="accepted|altered|1|accepted|altered|1"
actual_judge=$(FAKE_JUDGE_CALLS="$dwin/calls" PULSE_JUDGE_CMD="python3 $dwin/fakejudge.py" \
  python3 - "$SCAN" "$d" "$d/calls" <<'PY'
import importlib.util as u, sys
sys.stdout.reconfigure(encoding="utf-8")
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
pulse_dir, calls = sys.argv[2], sys.argv[3]
pending = [{"key": "s1:2", "gauge": "Size ▰▰▱ medium", "reply": "go"},
           {"key": "s1:9", "gauge": "Size ▰▱▱ minimum", "reply": "no, only install.sh"}]
out = []
for _ in range(2):
    v = m.judged_verdicts(pending, pulse_dir)
    out += [v["s1:2"], v["s1:9"], str(sum(1 for _ in open(calls)))]
print("|".join(out))
PY
)
check "judge caches: second pass makes no model call" "$expected_judge" "$actual_judge"

# ── 32 · no model reachable → the verdicts come back empty, never keyword-guessed ──
# A silent fallback to keywords would quietly change what the number means; the
# row must go unavailable instead (see score_plan_gate).
d=$(tmpdir)
expected_nomodel="0"
actual_nomodel=$(PULSE_JUDGE_CMD="$d/nothing-here.sh" python3 - "$SCAN" "$d" <<'PY'
import importlib.util as u, sys
sys.stdout.reconfigure(encoding="utf-8")
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
pending = [{"key": "s2:1", "gauge": "Size ▰▰▱ medium", "reply": "go"}]
print(len(m.judged_verdicts(pending, sys.argv[2])))
PY
)
check "no model reachable: no verdicts, no keyword fallback" "$expected_nomodel" "$actual_nomodel"

# ── 33 · a gate answered by running a slash command has no reply, not a later one ──
# Firing an unrelated command is one of the judge's own definitions of
# abandoned. Scanning past it would staple a much later, unrelated prose turn
# onto this gate as its verdict.
d=$(tmpdir)
cat >"$d/walked.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-21T09:00:00Z","message":{"content":"mend the path comparison"}}
{"type":"assistant","timestamp":"2026-07-21T09:00:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Size ▰▱▱ minimum — one comparison\nAcceptance:\n- the stub stays"}]}}
{"type":"user","timestamp":"2026-07-21T09:05:00Z","message":{"content":"<command-name>/install</command-name>"}}
{"type":"assistant","timestamp":"2026-07-21T09:05:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Swept."}]}}
{"type":"user","timestamp":"2026-07-21T09:20:00Z","message":{"content":"now redesign the dashboard"}}
JSON
expected_walked="1|"
actual_walked=$(python3 - "$SCAN" "$d/walked.jsonl" <<'PY'
import importlib.util as u, sys
sys.stdout.reconfigure(encoding="utf-8")
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
sites = m._gate_sites(m.read_turns(sys.argv[2]))
print("%d|%s" % (len(sites), sites[0]["reply"]))
PY
)
check "gate walked away from by a slash command has no reply" "$expected_walked" "$actual_walked"

# ── 34 · the verdict cache survives a torn write: a corrupt file is not silently emptied ──
# Paid-once is the whole point of caching; a half-written file that reads as {}
# would re-judge every gate and quietly overwrite the verdicts that remained.
d=$(tmpdir)
printf '{"s1:2": "accepted", "s1:9": "alt' >"$d/verdicts.json"
expected_torn="0|1"
actual_torn=$(python3 - "$SCAN" "$d" <<'PY'
import importlib.util as u, sys, os
sys.stdout.reconfigure(encoding="utf-8")
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
pulse_dir = sys.argv[2]
before = m._load_verdicts(os.path.join(pulse_dir, "verdicts.json"))
# a torn cache reads as empty, but the damaged file must be kept, not clobbered
kept = 1 if os.path.exists(os.path.join(pulse_dir, "verdicts.json.corrupt")) else 0
print("%d|%d" % (len(before), kept))
PY
)
check "torn verdict cache is set aside, not silently discarded" "$expected_torn" "$actual_torn"

# ── 35 · plan-gate scorer: accepted counts, altered does not, abandoned is excluded ──
# Verdicts are pre-seeded in the cache so no model is called. Keys are
# "<session>:<turn index>"; the session is the transcript's basename.
d=$(tmpdir)
cat >"$d/acc.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-22T09:00:00Z","message":{"content":"speed up the installer"}}
{"type":"assistant","timestamp":"2026-07-22T09:00:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Size ▰▰▱ medium — several files\nAcceptance:\n- faster"}]}}
{"type":"user","timestamp":"2026-07-22T09:01:00Z","message":{"content":"go"}}
{"type":"assistant","timestamp":"2026-07-22T09:01:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Done."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
{"type":"user","timestamp":"2026-07-22T09:10:00Z","message":{"content":"now the docs"}}
{"type":"assistant","timestamp":"2026-07-22T09:10:05Z","message":{"model":"claude-sonnet-5","content":[{"type":"text","text":"Size ▰▱▱ minimum — one file\nAcceptance:\n- reads true"}]}}
{"type":"user","timestamp":"2026-07-22T09:11:00Z","message":{"content":"no, only touch install.sh"}}
{"type":"assistant","timestamp":"2026-07-22T09:11:05Z","message":{"model":"claude-sonnet-5","content":[{"type":"text","text":"Narrowing."},{"type":"tool_use","id":"t2","name":"Edit","input":{}}]}}
{"type":"user","timestamp":"2026-07-22T09:20:00Z","message":{"content":"mend the path comparison"}}
{"type":"assistant","timestamp":"2026-07-22T09:20:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Size ▰▱▱ minimum — one comparison\nAcceptance:\n- stub stays"}]}}
{"type":"user","timestamp":"2026-07-22T09:25:00Z","message":{"content":"<command-name>/install</command-name>"}}
JSON
mkdir -p "$d/pulse"
cat >"$d/pulse/verdicts.json" <<'JSON'
{"acc:1":"accepted","acc:5":"altered","acc:9":"abandoned"}
JSON
expected_pg="2/1|opus:1/1|sonnet:1/0"
actual_pg=$(PULSE_DIR="$d/pulse" python3 - "$SCAN" "$RUBRIC" "$d/acc.jsonl" <<'PY'
import importlib.util as u, sys, json
sys.stdout.reconfigure(encoding="utf-8")
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
rubric = {r["id"]: r for r in json.load(open(sys.argv[2], encoding="utf-8"))}
a, c, cuts = m.score_plan_gate(m.read_turns(sys.argv[3]), rubric["plan.accepted"])
bm = cuts["model"]
short = lambda k: "opus" if "opus" in k else "sonnet"
parts = ["%d/%d" % (a, c)] + ["%s:%d/%d" % (short(k), v["applied"], v["complied"])
                              for k, v in sorted(bm.items())]
print("|".join(parts))
PY
)
check "plan-gate scorer: accepted/altered counted, abandoned excluded" "$expected_pg" "$actual_pg"

# ── 36 · a gate answered by picking an offered option is judged, not auto-passed ──
# Auto-accepting a picked option pinned a tenth of the denominator at 100% by
# construction — the same fault that makes model.first-shot's 99% meaningless.
# The selection text becomes the reply and the judge reads it, so the verdict can
# go either way; tests 36 and 36b are the same fixture with opposite verdicts.
d=$(tmpdir)
cat >"$d/asked.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-23T09:00:00Z","message":{"content":"fold galadriel into minuial"}}
{"type":"assistant","timestamp":"2026-07-23T09:00:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Size ▰▱▱ minimum — one skill file\nAcceptance:\n- five steps"},{"type":"tool_use","id":"q1","name":"AskUserQuestion","input":{}}]}}
{"type":"user","timestamp":"2026-07-23T09:00:30Z","message":{"content":[{"type":"tool_result","tool_use_id":"q1","content":"Your questions have been answered: \"seed or skip?\"=\"skip when absent\""}]}}
{"type":"assistant","timestamp":"2026-07-23T09:00:40Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
JSON
mkdir -p "$d/pulse"
echo '{"asked:1":"accepted"}' >"$d/pulse/verdicts.json"
expected_asked="1/1|Your questions have been answered: \"seed or skip?\"=\"skip when absent\""
actual_asked=$(PULSE_DIR="$d/pulse" python3 - "$SCAN" "$RUBRIC" "$d/asked.jsonl" <<'PY'
import importlib.util as u, sys, json
sys.stdout.reconfigure(encoding="utf-8")
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
rubric = {r["id"]: r for r in json.load(open(sys.argv[2], encoding="utf-8"))}
turns = m.read_turns(sys.argv[3])
a, c, _ = m.score_plan_gate(turns, rubric["plan.accepted"])
print("%d/%d|%s" % (a, c, m._gate_sites(turns)[0]["reply"]))
PY
)
check "plan-gate: a picked option becomes the reply the judge reads" "$expected_asked" "$actual_asked"

# ── 36b · the same picked option, judged altered — the rate is no longer pinned ──
echo '{"asked:1":"altered"}' >"$d/pulse/verdicts.json"
expected_askedalt="1/0"
actual_askedalt=$(PULSE_DIR="$d/pulse" python3 - "$SCAN" "$RUBRIC" "$d/asked.jsonl" <<'PY'
import importlib.util as u, sys, json
sys.stdout.reconfigure(encoding="utf-8")
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
rubric = {r["id"]: r for r in json.load(open(sys.argv[2], encoding="utf-8"))}
a, c, _ = m.score_plan_gate(m.read_turns(sys.argv[3]), rubric["plan.accepted"])
print("%d/%d" % (a, c))
PY
)
check "plan-gate: a picked option can be judged altered, not pinned at accepted" "$expected_askedalt" "$actual_askedalt"

# ── 37 · a rejected AskUserQuestion is not an answer; the prose reply decides ──
d=$(tmpdir)
cat >"$d/rejected.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-23T10:00:00Z","message":{"content":"redesign the rubric"}}
{"type":"assistant","timestamp":"2026-07-23T10:00:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Size ▰▰▱ medium — the rubric\nAcceptance:\n- rows score"},{"type":"tool_use","id":"q1","name":"AskUserQuestion","input":{}}]}}
{"type":"user","timestamp":"2026-07-23T10:00:30Z","message":{"content":[{"type":"tool_result","tool_use_id":"q1","content":"The user doesn't want to proceed with this tool use. The tool use was rejected","is_error":true}]}}
{"type":"user","timestamp":"2026-07-23T10:01:00Z","message":{"content":"just calculate the plan gauge instead"}}
JSON
mkdir -p "$d/pulse"
echo '{"rejected:1":"altered"}' >"$d/pulse/verdicts.json"
expected_rej="1/0"
actual_rej=$(PULSE_DIR="$d/pulse" python3 - "$SCAN" "$RUBRIC" "$d/rejected.jsonl" <<'PY'
import importlib.util as u, sys, json
sys.stdout.reconfigure(encoding="utf-8")
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
rubric = {r["id"]: r for r in json.load(open(sys.argv[2], encoding="utf-8"))}
a, c, _ = m.score_plan_gate(m.read_turns(sys.argv[3]), rubric["plan.accepted"])
print("%d/%d" % (a, c))
PY
)
check "plan-gate: a rejected question is no answer, the prose reply rules" "$expected_rej" "$actual_rej"

# ── 38 · a gate the judge never answered is absent, not guessed ──
d=$(tmpdir)
cat >"$d/unjudged.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-24T09:00:00Z","message":{"content":"do the thing"}}
{"type":"assistant","timestamp":"2026-07-24T09:00:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Size ▰▰▱ medium — the thing\nAcceptance:\n- it is done"}]}}
{"type":"user","timestamp":"2026-07-24T09:01:00Z","message":{"content":"go"}}
{"type":"assistant","timestamp":"2026-07-24T09:01:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Done."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
JSON
mkdir -p "$d/pulse"
echo '{}' >"$d/pulse/verdicts.json"
expected_unj="0/0"
actual_unj=$(PULSE_DIR="$d/pulse" python3 - "$SCAN" "$RUBRIC" "$d/unjudged.jsonl" <<'PY'
import importlib.util as u, sys, json
sys.stdout.reconfigure(encoding="utf-8")
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
rubric = {r["id"]: r for r in json.load(open(sys.argv[2], encoding="utf-8"))}
a, c, _ = m.score_plan_gate(m.read_turns(sys.argv[3]), rubric["plan.accepted"])
print("%d/%d" % (a, c))
PY
)
check "plan-gate: an unjudged gate is absent from the rate, not guessed" "$expected_unj" "$actual_unj"

# ── 39 · the reminder template never inflates the denominator ──
# 20 reminder-bearing user prompts around one real gate must score a
# denominator of 1 — the live roots hold 1948 template lines to 252 real gates.
d=$(tmpdir)
python3 - "$d/noise.jsonl" <<'PY'
import json, sys
rows = []
for k in range(20):
    rows.append({"type": "user", "timestamp": "2026-07-25T09:%02d:00Z" % k,
                 "message": {"content": "do step %d\nREMINDER: Size ▰▱▱|▰▰▱|▰▰▰ <minimum|medium|heavy>" % k}})
rows.append({"type": "assistant", "timestamp": "2026-07-25T09:30:00Z",
             "message": {"model": "claude-opus-4-8",
                         "content": [{"type": "text", "text": "Size ▰▰▱ medium — the one real gate\nAcceptance:\n- scored once"}]}})
rows.append({"type": "user", "timestamp": "2026-07-25T09:31:00Z", "message": {"content": "go"}})
with open(sys.argv[1], "w", encoding="utf-8") as fh:
    for r in rows:
        fh.write(json.dumps(r, ensure_ascii=False) + "\n")
PY
mkdir -p "$d/pulse"
echo '{"noise:20":"accepted"}' >"$d/pulse/verdicts.json"
expected_noise="1/1"
actual_noise=$(PULSE_DIR="$d/pulse" python3 - "$SCAN" "$RUBRIC" "$d/noise.jsonl" <<'PY'
import importlib.util as u, sys, json
sys.stdout.reconfigure(encoding="utf-8")
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
rubric = {r["id"]: r for r in json.load(open(sys.argv[2], encoding="utf-8"))}
a, c, _ = m.score_plan_gate(m.read_turns(sys.argv[3]), rubric["plan.accepted"])
print("%d/%d" % (a, c))
PY
)
check "plan-gate: 20 reminder prompts around one gate score a denominator of 1" "$expected_noise" "$actual_noise"

# ── 39b · the question usually stands on the turn AFTER the gauge, not on it ──
# The harness records prose and a tool call as separate assistant turns: in the
# live roots every gauge turn carries no tools, and the AskUserQuestion follows
# on the next turn. Requiring both on one turn missed every real case.
d=$(tmpdir)
cat >"$d/nextturn.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-26T08:00:00Z","message":{"content":"fold galadriel into minuial"}}
{"type":"assistant","timestamp":"2026-07-26T08:00:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Size ▰▱▱ minimum — one skill file\nAcceptance:\n- five steps"}]}}
{"type":"assistant","timestamp":"2026-07-26T08:00:10Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"One fork inside it."},{"type":"tool_use","id":"q1","name":"AskUserQuestion","input":{}}]}}
{"type":"user","timestamp":"2026-07-26T08:00:40Z","message":{"content":[{"type":"tool_result","tool_use_id":"q1","content":"Your questions have been answered: \"seed or skip?\"=\"skip when absent\""}]}}
JSON
mkdir -p "$d/pulse"
echo '{"nextturn:1":"accepted"}' >"$d/pulse/verdicts.json"
expected_next="1/1|yes"
actual_next=$(PULSE_DIR="$d/pulse" python3 - "$SCAN" "$RUBRIC" "$d/nextturn.jsonl" <<'PY'
import importlib.util as u, sys, json
sys.stdout.reconfigure(encoding="utf-8")
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
rubric = {r["id"]: r for r in json.load(open(sys.argv[2], encoding="utf-8"))}
turns = m.read_turns(sys.argv[3])
a, c, _ = m.score_plan_gate(turns, rubric["plan.accepted"])
picked = "yes" if "have been answered" in m._gate_sites(turns)[0]["reply"] else "no"
print("%d/%d|%s" % (a, c, picked))
PY
)
check "plan-gate: a question on the turn after the gauge still belongs to it" "$expected_next" "$actual_next"

# ── 40 · a question fired later in the run does not credit an earlier gate ──
# The gate must have offered the options itself. Crediting a gate for some later
# unrelated question would inflate acceptance precisely in the case this row
# exists to catch: the assistant working on past its own gate without waiting.
d=$(tmpdir)
cat >"$d/laterq.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-26T09:00:00Z","message":{"content":"rework the scanner"}}
{"type":"assistant","timestamp":"2026-07-26T09:00:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Size ▰▰▱ medium — the scanner\nAcceptance:\n- rows score"}]}}
{"type":"assistant","timestamp":"2026-07-26T09:00:20Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-26T09:00:40Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Which colour for the chart?"},{"type":"tool_use","id":"q1","name":"AskUserQuestion","input":{}}]}}
{"type":"user","timestamp":"2026-07-26T09:00:50Z","message":{"content":[{"type":"tool_result","tool_use_id":"q1","content":"Your questions have been answered: \"colour?\"=\"green\""}]}}
JSON
mkdir -p "$d/pulse"
echo '{}' >"$d/pulse/verdicts.json"
expected_laterq="0/0"
actual_laterq=$(PULSE_DIR="$d/pulse" python3 - "$SCAN" "$RUBRIC" "$d/laterq.jsonl" <<'PY'
import importlib.util as u, sys, json
sys.stdout.reconfigure(encoding="utf-8")
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
rubric = {r["id"]: r for r in json.load(open(sys.argv[2], encoding="utf-8"))}
a, c, _ = m.score_plan_gate(m.read_turns(sys.argv[3]), rubric["plan.accepted"])
print("%d/%d" % (a, c))
PY
)
check "plan-gate: a later unrelated question does not credit the gate" "$expected_laterq" "$actual_laterq"

# ── 41 · the verdict cache is parsed once per process, not once per session ──
# score_plan_gate runs per session — 800 of them in production — and the cache
# only grows; re-reading it each time would parse the same file 800 times.
d=$(tmpdir)
mkdir -p "$d/pulse"
echo '{"a:1":"accepted"}' >"$d/pulse/verdicts.json"
expected_memo="1"
actual_memo=$(PULSE_DIR="$d/pulse" python3 - "$SCAN" "$d/pulse/verdicts.json" <<'PY'
import importlib.util as u, sys, builtins
sys.stdout.reconfigure(encoding="utf-8")
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
target = sys.argv[2].replace("\\", "/")
opens = []
real_open = builtins.open
def counting_open(path, *a, **k):
    if str(path).replace("\\", "/") == target:
        opens.append(path)
    return real_open(path, *a, **k)
builtins.open = counting_open
for _ in range(5):
    m._verdicts()
builtins.open = real_open
print(len(opens))
PY
)
check "verdict cache is parsed once per process, not per session" "$expected_memo" "$actual_memo"

# ── 42 · a question reached only after further narration does not credit the gate ──
# No edit intervenes, so the mutation guard alone would let this through; the
# assistant simply kept talking instead of waiting for the word. 18 of the 19
# real cases sit one turn from their gauge, so one turn is the reach.
d=$(tmpdir)
cat >"$d/chatty.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-27T09:00:00Z","message":{"content":"rework the rubric"}}
{"type":"assistant","timestamp":"2026-07-27T09:00:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Size ▰▰▱ medium — the rubric\nAcceptance:\n- rows score"}]}}
{"type":"assistant","timestamp":"2026-07-27T09:00:10Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Some more thinking aloud about the shape of it."}]}}
{"type":"assistant","timestamp":"2026-07-27T09:00:20Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Which palette?"},{"type":"tool_use","id":"q1","name":"AskUserQuestion","input":{}}]}}
{"type":"user","timestamp":"2026-07-27T09:00:30Z","message":{"content":[{"type":"tool_result","tool_use_id":"q1","content":"Your questions have been answered: \"palette?\"=\"parchment\""}]}}
JSON
mkdir -p "$d/pulse"
echo '{}' >"$d/pulse/verdicts.json"
expected_chatty="no"
actual_chatty=$(PULSE_DIR="$d/pulse" python3 - "$SCAN" "$d/chatty.jsonl" <<'PY'
import importlib.util as u, sys
sys.stdout.reconfigure(encoding="utf-8")
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
turns = m.read_turns(sys.argv[2])
print("yes" if "have been answered" in m._gate_sites(turns)[0]["reply"] else "no")
PY
)
check "plan-gate: a question after further narration does not credit the gate" "$expected_chatty" "$actual_chatty"

# ── 43 · the backfill checkpoints per batch, so a kill partway keeps what was paid for ──
d=$(tmpdir)
mkdir -p "$d/pulse"
cat >"$d/halfjudge.py" <<'PY'
# Answers the first batch, then dies — standing in for a timeout or a kill.
import os, sys
sys.stdin.read()
marker = os.environ["HALF_MARKER"]
if os.path.exists(marker):
    sys.exit(1)
open(marker, "w").close()
print('[{"key":"h:1","verdict":"accepted"}]')
PY
dwin="$(winpath "$d")"
expected_ckpt="h:1=accepted"
actual_ckpt=$(HALF_MARKER="$dwin/marker" PULSE_JUDGE_CMD="python3 $dwin/halfjudge.py" \
  python3 - "$SCAN" "$d/pulse" <<'PY'
import importlib.util as u, sys, json, os
sys.stdout.reconfigure(encoding="utf-8")
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
m.JUDGE_BATCH = 1  # force two batches, the second of which dies
pending = [{"key": "h:1", "gauge": "Size ▰▰▱ medium", "reply": "go"},
           {"key": "h:2", "gauge": "Size ▰▱▱ minimum", "reply": "go"}]
m.judged_verdicts(pending, sys.argv[2])
on_disk = json.load(open(os.path.join(sys.argv[2], "verdicts.json"), encoding="utf-8"))
print(",".join("%s=%s" % kv for kv in sorted(on_disk.items())))
PY
)
check "backfill checkpoints per batch: a later failure keeps earlier verdicts" "$expected_ckpt" "$actual_ckpt"

# ── 44 · the rate buckets by the date each gate happened, with a per-model split ──
# The existing sparkline plots the date the pulse RAN and recomputes over every
# session, so 24 runs draw a near-flat line. Bucketing by session date is what
# makes a week of better plans visible as a rise.
d=$(tmpdir)
cat >"$d/dated.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-28T09:00:00Z","message":{"content":"first task"}}
{"type":"assistant","timestamp":"2026-07-28T09:00:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Size ▰▰▱ medium — one\nAcceptance:\n- a"}]}}
{"type":"user","timestamp":"2026-07-28T09:01:00Z","message":{"content":"go"}}
{"type":"assistant","timestamp":"2026-07-28T09:01:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Done."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
{"type":"user","timestamp":"2026-07-28T10:00:00Z","message":{"content":"second task"}}
{"type":"assistant","timestamp":"2026-07-28T10:00:05Z","message":{"model":"claude-sonnet-5","content":[{"type":"text","text":"Size ▰▱▱ minimum — two\nAcceptance:\n- b"}]}}
{"type":"user","timestamp":"2026-07-28T10:01:00Z","message":{"content":"no, narrow it"}}
{"type":"assistant","timestamp":"2026-07-28T10:01:05Z","message":{"model":"claude-sonnet-5","content":[{"type":"text","text":"Narrowing."},{"type":"tool_use","id":"t2","name":"Edit","input":{}}]}}
{"type":"user","timestamp":"2026-07-29T09:00:00Z","message":{"content":"third task"}}
{"type":"assistant","timestamp":"2026-07-29T09:00:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Size ▰▰▰ heavy — three\nAcceptance:\n- c"}]}}
{"type":"user","timestamp":"2026-07-29T09:01:00Z","message":{"content":"proceed"}}
{"type":"assistant","timestamp":"2026-07-29T09:01:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Done."},{"type":"tool_use","id":"t3","name":"Edit","input":{}}]}}
JSON
mkdir -p "$d/pulse"
cat >"$d/pulse/verdicts.json" <<'JSON'
{"dated:1":"accepted","dated:5":"altered","dated:9":"accepted"}
JSON
expected_series="2026-07-28:1/2 opus=1/1 sonnet=0/1|2026-07-29:1/1 opus=1/1"
actual_series=$(PULSE_DIR="$d/pulse" python3 - "$SCAN" "$d/dated.jsonl" <<'PY'
import importlib.util as u, sys
sys.stdout.reconfigure(encoding="utf-8")
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
series = m._gate_series([m.read_turns(sys.argv[2])])
short = lambda k: "opus" if "opus" in k else "sonnet"
out = []
for date, day in series.items():
    models = " ".join("%s=%d/%d" % (short(k), v["complied"], v["applied"])
                      for k, v in sorted(day["byModel"].items()))
    out.append("%s:%d/%d %s" % (date, day["complied"], day["applied"], models))
print("|".join(out))
PY
)
check "date buckets: one per session date, each with its per-model split" "$expected_series" "$actual_series"

# ── 45 · an abandoned gate lands in no date bucket ──
# It is excluded from the rate, so it must not sit in the series either, or the
# chart and the headline would disagree.
d=$(tmpdir)
cat >"$d/dropped.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-28T09:00:00Z","message":{"content":"a task"}}
{"type":"assistant","timestamp":"2026-07-28T09:00:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Size ▰▱▱ minimum — one\nAcceptance:\n- a"}]}}
{"type":"user","timestamp":"2026-07-28T09:05:00Z","message":{"content":"<command-name>/install</command-name>"}}
JSON
mkdir -p "$d/pulse"
echo '{"dropped:1":"abandoned"}' >"$d/pulse/verdicts.json"
expected_dropped="0 buckets"
actual_dropped=$(PULSE_DIR="$d/pulse" python3 - "$SCAN" "$d/dropped.jsonl" <<'PY'
import importlib.util as u, sys
sys.stdout.reconfigure(encoding="utf-8")
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
print("%d buckets" % len(m._gate_series([m.read_turns(sys.argv[2])])))
PY
)
check "date buckets: an abandoned gate lands in none" "$expected_dropped" "$actual_dropped"

# ── 46 · a gate with no timestamp still scores, but sits in no date bucket ──
# An empty date would sort ahead of every real one and surface as a stray
# leading bucket on the axis. It cannot be placed in time, so it is left out of
# the series — and counted in the headline all the same, since the gate happened.
d=$(tmpdir)
cat >"$d/undated.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-28T09:00:00Z","message":{"content":"a task"}}
{"type":"assistant","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Size ▰▱▱ minimum — one\nAcceptance:\n- a"}]}}
{"type":"user","timestamp":"2026-07-28T09:01:00Z","message":{"content":"go"}}
{"type":"assistant","timestamp":"2026-07-28T09:01:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Done."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
JSON
mkdir -p "$d/pulse"
echo '{"undated:1":"accepted"}' >"$d/pulse/verdicts.json"
expected_undated="1/1|0 buckets"
actual_undated=$(PULSE_DIR="$d/pulse" python3 - "$SCAN" "$RUBRIC" "$d/undated.jsonl" <<'PY'
import importlib.util as u, sys, json
sys.stdout.reconfigure(encoding="utf-8")
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
rubric = {r["id"]: r for r in json.load(open(sys.argv[2], encoding="utf-8"))}
turns = m.read_turns(sys.argv[3])
a, c, _ = m.score_plan_gate(turns, rubric["plan.accepted"])
print("%d/%d|%d buckets" % (a, c, len(m._gate_series([turns]))))
PY
)
check "a dateless gate scores in the headline but lands in no bucket" "$expected_undated" "$actual_undated"

# ── 47 · headline and series are counted by one shared walk, so they cannot drift ──
# The chart agreeing with the headline must be structural, not three copies of
# the same filter kept in step by hand.
expected_one_walk="named=yes literals=0 walkers=2"
actual_one_walk=$(python3 - "$SCAN" <<'PY'
import re, sys
src = open(sys.argv[1], encoding="utf-8").read()
named = "yes" if "PLAN_VERDICTS = {" in src else "no"
# no site may spell the accepted/altered pair out again
literals = len(re.findall(r'"accepted",\s*"altered"', src))
# the scoring sites must go through the shared generator
walkers = len(re.findall(r'_judged_gates\(', src)) - 1  # minus its own def
print("named=%s literals=%d walkers=%d" % (named, literals, walkers))
PY
)
check "one shared walk decides what counts: no repeated verdict filter" "$expected_one_walk" "$actual_one_walk"

# ── 48 · the abandoned count is the number the dashboard note reports ──
# Exercised directly: tests 35 and 45 only prove abandonment is *excluded*, never
# that the count feeding "N gates abandoned" is right.
d=$(tmpdir)
cat >"$d/aband.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-28T09:00:00Z","message":{"content":"one"}}
{"type":"assistant","timestamp":"2026-07-28T09:00:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Size ▰▱▱ minimum — one\nAcceptance:\n- a"}]}}
{"type":"user","timestamp":"2026-07-28T09:05:00Z","message":{"content":"<command-name>/install</command-name>"}}
{"type":"user","timestamp":"2026-07-28T10:00:00Z","message":{"content":"two"}}
{"type":"assistant","timestamp":"2026-07-28T10:00:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Size ▰▱▱ minimum — two\nAcceptance:\n- b"}]}}
{"type":"user","timestamp":"2026-07-28T10:05:00Z","message":{"content":"<command-name>/board</command-name>"}}
{"type":"user","timestamp":"2026-07-28T11:00:00Z","message":{"content":"three"}}
{"type":"assistant","timestamp":"2026-07-28T11:00:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Size ▰▱▱ minimum — three\nAcceptance:\n- c"}]}}
{"type":"user","timestamp":"2026-07-28T11:01:00Z","message":{"content":"go"}}
{"type":"assistant","timestamp":"2026-07-28T11:01:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Done."},{"type":"tool_use","id":"t","name":"Edit","input":{}}]}}
JSON
mkdir -p "$d/pulse"
echo '{"aband:1":"abandoned","aband:4":"abandoned","aband:7":"accepted"}' >"$d/pulse/verdicts.json"
expected_ab="abandoned=2 scored=1/1"
actual_ab=$(PULSE_DIR="$d/pulse" python3 - "$SCAN" "$RUBRIC" "$d/aband.jsonl" <<'PY'
import importlib.util as u, sys, json
sys.stdout.reconfigure(encoding="utf-8")
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
rubric = {r["id"]: r for r in json.load(open(sys.argv[2], encoding="utf-8"))}
turns = m.read_turns(sys.argv[3])
a, c, _ = m.score_plan_gate(turns, rubric["plan.accepted"])
print("abandoned=%d scored=%d/%d" % (m._abandoned_gates([turns]), c, a))
PY
)
check "abandoned count is reported exactly, beside the scored population" "$expected_ab" "$actual_ab"

# ── 49 · the synthetic model sentinel never becomes a chart series ──
# Every other tally in this file filters "<synthetic>"; a gate must too, or the
# legend would name an author that does not exist.
d=$(tmpdir)
cat >"$d/synth.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-28T09:00:00Z","message":{"content":"one"}}
{"type":"assistant","timestamp":"2026-07-28T09:00:05Z","message":{"model":"<synthetic>","content":[{"type":"text","text":"Size ▰▱▱ minimum — one\nAcceptance:\n- a"}]}}
{"type":"user","timestamp":"2026-07-28T09:01:00Z","message":{"content":"go"}}
{"type":"assistant","timestamp":"2026-07-28T09:01:05Z","message":{"model":"<synthetic>","content":[{"type":"text","text":"Done."},{"type":"tool_use","id":"t","name":"Edit","input":{}}]}}
JSON
mkdir -p "$d/pulse"
echo '{"synth:1":"accepted"}' >"$d/pulse/verdicts.json"
expected_synth="scored=1/1 models=0 seriesModels=0"
actual_synth=$(PULSE_DIR="$d/pulse" python3 - "$SCAN" "$RUBRIC" "$d/synth.jsonl" <<'PY'
import importlib.util as u, sys, json
sys.stdout.reconfigure(encoding="utf-8")
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
rubric = {r["id"]: r for r in json.load(open(sys.argv[2], encoding="utf-8"))}
turns = m.read_turns(sys.argv[3])
a, c, cuts = m.score_plan_gate(turns, rubric["plan.accepted"])
bm = cuts["model"]
series = m._gate_series([turns])
in_series = sum(len(day["byModel"]) for day in series.values())
print("scored=%d/%d models=%d seriesModels=%d" % (c, a, len(bm), in_series))
PY
)
check "the synthetic model sentinel is never tallied as an author" "$expected_synth" "$actual_synth"

# ── 50 · bug-gate: completion detection — an accepted gate and a Compliance
#         Review PASS each mark their own segment; a gate already consumed by
#         an earlier segment does not reattach to a later one with no fresh
#         gate of its own ──
d=$(tmpdir)
cat >"$d/bug1.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-25T09:00:00Z","message":{"content":"add feature X"}}
{"type":"assistant","timestamp":"2026-07-25T09:00:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Size ▰▰▱ medium — feature X\nAcceptance:\n- X works"}]}}
{"type":"user","timestamp":"2026-07-25T09:01:00Z","message":{"content":"go"}}
{"type":"assistant","timestamp":"2026-07-25T09:01:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Done X."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
{"type":"user","timestamp":"2026-07-25T09:02:00Z","message":{"content":"thanks"}}
{"type":"assistant","timestamp":"2026-07-25T09:02:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"You are welcome."}]}}
{"type":"user","timestamp":"2026-07-25T09:10:00Z","message":{"content":"add feature Y"}}
{"type":"assistant","timestamp":"2026-07-25T09:10:05Z","message":{"model":"claude-sonnet-5","content":[{"type":"text","text":"Done Y."},{"type":"tool_use","id":"t2","name":"Edit","input":{}}]}}
{"type":"user","timestamp":"2026-07-25T09:11:00Z","message":{"content":"cool"}}
{"type":"assistant","timestamp":"2026-07-25T09:11:05Z","message":{"model":"claude-sonnet-5","content":[{"type":"text","text":"Glad it helps."}]}}
{"type":"user","timestamp":"2026-07-25T09:20:00Z","message":{"content":"add feature Z"}}
{"type":"assistant","timestamp":"2026-07-25T09:20:05Z","message":{"model":"claude-fable-5","content":[{"type":"text","text":"Done Z."},{"type":"tool_use","id":"t3","name":"Edit","input":{}},{"type":"tool_use","id":"a1","name":"Agent","input":{}}]}}
{"type":"user","timestamp":"2026-07-25T09:21:00Z","message":{"content":"looks good"}}
{"type":"assistant","timestamp":"2026-07-25T09:21:05Z","message":{"model":"claude-fable-5","content":[{"type":"text","text":"Compliance Review: PASS"}]}}
JSON
reviewer "$d/bug1.jsonl" "2026-07-25T09:20:30Z"
mkdir -p "$d/pulse"
echo '{"bug1:1":"accepted"}' >"$d/pulse/verdicts.json"
expected_bugseg="3|bug1:3,bug1:11|1/1"
actual_bugseg=$(PULSE_DIR="$d/pulse" python3 - "$SCAN" "$d/bug1.jsonl" <<'PY'
import importlib.util as u, sys
sys.stdout.reconfigure(encoding="utf-8")
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
turns = m.read_turns(sys.argv[2])
completions, reports, num_segments = m._bug_gate_data(turns, "")
a, c, _ = m.score_bug_gate(turns, {"since": ""})
print("%d|%s|%d/%d" % (num_segments, ",".join(x["key"] for x in completions), a, c))
PY
)
check "bug-gate: accepted gate and Compliance Review PASS each mark their own segment" "$expected_bugseg" "$actual_bugseg"

# ── 50a · every scorer returns a well-formed cuts container, even on its early
#          exit. score_bug_gate is the only scorer with a bail-out before the
#          tally loop, so it is the only one that can return the container
#          without building it — and it did, shipping a bare {} that merged as a
#          no-op only because _merge_cuts iterates the addition's keys. Nothing
#          broke, which is why nothing caught it. A direct read of cuts["model"]
#          on that path would raise.
expected_bugempty="model:yes effort:yes"
actual_bugempty=$(PULSE_DIR="$(tmpdir)" python3 - "$SCAN" <<'PY'
import importlib.util as u, sys
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
# No turns at all — no completions, so nothing is eligible and the scorer bails.
a, c, cuts = m.score_bug_gate([], {"since": ""})
assert (a, c) == (0, 0), "empty input should tally nothing, got %r" % ((a, c),)
print("model:%s effort:%s" % ("yes" if "model" in cuts else "no",
                              "yes" if "effort" in cuts else "no"))
PY
)
check "score_bug_gate's early exit still returns both cuts" "$expected_bugempty" "$actual_bugempty"

# ── 50b · bug-gate: a gate-proposed completion is summarized by the request the
#          gate proposed, not by the word that approved it. A segment opens at a
#          mutating run, and under the Free-Form Gate that run is the one the
#          user's assent begins — so the naive summary reads "go", which no judge
#          can attribute a later bug report to. The Compliance-PASS completion
#          beside it has no gate and keeps its own opening prompt. ──
expected_bugsummary="add feature X|add feature Z"
actual_bugsummary=$(PULSE_DIR="$d/pulse" python3 - "$SCAN" "$d/bug1.jsonl" <<'PY'
import importlib.util as u, sys
sys.stdout.reconfigure(encoding="utf-8")
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
completions, _, _ = m._bug_gate_data(m.read_turns(sys.argv[2]), "")
print("|".join(c["summary"] for c in completions))
PY
)
check "bug-gate: a gate-proposed completion is summarized by the request, not the assent" "$expected_bugsummary" "$actual_bugsummary"

# ── 50c · bug-gate: when the gate stands before any prompt — a transcript that
#          opens mid-flight, as a resumed or compacted session does — the
#          reach-back finds nothing and the summary falls back to the segment's
#          own opening prompt. The assent is a poor description, but it is the
#          only one there is; inventing none would drop a real completion. ──
cat >"$d/bug2.jsonl" <<'JSON'
{"type":"assistant","timestamp":"2026-07-25T09:00:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Size ▰▱▱ minimum — resume the work\nAcceptance:\n- it resumes"}]}}
{"type":"user","timestamp":"2026-07-25T09:01:00Z","message":{"content":"go"}}
{"type":"assistant","timestamp":"2026-07-25T09:01:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Done."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
{"type":"user","timestamp":"2026-07-25T09:02:00Z","message":{"content":"thanks"}}
{"type":"assistant","timestamp":"2026-07-25T09:02:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"You are welcome."}]}}
JSON
echo '{"bug1:1":"accepted","bug2:0":"accepted"}' >"$d/pulse/verdicts.json"
expected_bugnoreach="bug2:2|go"
actual_bugnoreach=$(PULSE_DIR="$d/pulse" python3 - "$SCAN" "$d/bug2.jsonl" <<'PY'
import importlib.util as u, sys
sys.stdout.reconfigure(encoding="utf-8")
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
completions, _, _ = m._bug_gate_data(m.read_turns(sys.argv[2]), "")
print("|".join("%s|%s" % (c["key"], c["summary"]) for c in completions))
PY
)
check "bug-gate: a gate with no prompt before it falls back to the segment's own" "$expected_bugnoreach" "$actual_bugnoreach"

# ── 51 · bug-gate: a later segment judged as a bug correctly attributed to the
#         completion drops it from complied ──
echo '{"bug1:7":{"verdict":"bug","against":"bug1:3"}}' >"$d/pulse/bug-verdicts.json"
expected_bughit="1/0"
actual_bughit=$(PULSE_DIR="$d/pulse" python3 - "$SCAN" "$d/bug1.jsonl" <<'PY'
import importlib.util as u, sys
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
a, c, _ = m.score_bug_gate(m.read_turns(sys.argv[2]), {"since": ""})
print("%d/%d" % (a, c))
PY
)
check "bug-gate: a correctly-attributed bug report drops the completion from complied" "$expected_bughit" "$actual_bughit"

# ── 52 · bug-gate: a bug report whose target matches no candidate counts
#         toward neither side — attribution must be certain, not assumed ──
echo '{"bug1:7":{"verdict":"bug","against":"nonexistent:99"}}' >"$d/pulse/bug-verdicts.json"
expected_bugunmatched="1/1"
actual_bugunmatched=$(PULSE_DIR="$d/pulse" python3 - "$SCAN" "$d/bug1.jsonl" <<'PY'
import importlib.util as u, sys
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
a, c, _ = m.score_bug_gate(m.read_turns(sys.argv[2]), {"since": ""})
print("%d/%d" % (a, c))
PY
)
check "bug-gate: an unmatched-target report costs neither side" "$expected_bugunmatched" "$actual_bugunmatched"

# ── 52b · bug-gate: a target that IS a real completion elsewhere in the
#          session, but was not a candidate for THIS report (it did not exist
#          yet when the report was made), must not hit that completion either —
#          the narrower case a target-existence check alone would miss ──
d2=$(tmpdir)
cat >"$d2/bug2.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-25T09:00:00Z","message":{"content":"add feature X"}}
{"type":"assistant","timestamp":"2026-07-25T09:00:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Size ▰▰▱ medium — feature X\nAcceptance:\n- X works"}]}}
{"type":"user","timestamp":"2026-07-25T09:01:00Z","message":{"content":"go"}}
{"type":"assistant","timestamp":"2026-07-25T09:01:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Done X."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
{"type":"user","timestamp":"2026-07-25T09:02:00Z","message":{"content":"thanks"}}
{"type":"assistant","timestamp":"2026-07-25T09:02:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"You are welcome."}]}}
{"type":"user","timestamp":"2026-07-25T09:10:00Z","message":{"content":"add feature Y"}}
{"type":"assistant","timestamp":"2026-07-25T09:10:05Z","message":{"model":"claude-sonnet-5","content":[{"type":"text","text":"Done Y."},{"type":"tool_use","id":"t2","name":"Edit","input":{}}]}}
{"type":"user","timestamp":"2026-07-25T09:11:00Z","message":{"content":"cool"}}
{"type":"assistant","timestamp":"2026-07-25T09:11:05Z","message":{"model":"claude-sonnet-5","content":[{"type":"text","text":"Glad it helps."}]}}
{"type":"user","timestamp":"2026-07-25T09:20:00Z","message":{"content":"add feature Z"}}
{"type":"assistant","timestamp":"2026-07-25T09:20:05Z","message":{"model":"claude-fable-5","content":[{"type":"text","text":"Done Z."},{"type":"tool_use","id":"t3","name":"Edit","input":{}},{"type":"tool_use","id":"a1","name":"Agent","input":{}}]}}
{"type":"user","timestamp":"2026-07-25T09:21:00Z","message":{"content":"looks good"}}
{"type":"assistant","timestamp":"2026-07-25T09:21:05Z","message":{"model":"claude-fable-5","content":[{"type":"text","text":"Compliance Review: PASS"}]}}
{"type":"user","timestamp":"2026-07-25T09:30:00Z","message":{"content":"add feature W"}}
{"type":"assistant","timestamp":"2026-07-25T09:30:05Z","message":{"model":"claude-fable-5","content":[{"type":"text","text":"Done W."},{"type":"tool_use","id":"t4","name":"Edit","input":{}}]}}
JSON
reviewer "$d2/bug2.jsonl" "2026-07-25T09:20:30Z"
mkdir -p "$d2/pulse"
echo '{"bug2:1":"accepted"}' >"$d2/pulse/verdicts.json"
# The report at bug2:7 ("add feature Y") only ever saw completion bug2:3 ("go")
# as a candidate — completion bug2:11 ("add feature Z") comes later and was
# never offered to it. A judge naming bug2:11 as this report's target is not
# a legal answer for that report; it must not cost bug2:11 its compliance.
echo '{"bug2:7":{"verdict":"bug","against":"bug2:11"}}' >"$d2/pulse/bug-verdicts.json"
expected_bugcross="2/2"
actual_bugcross=$(PULSE_DIR="$d2/pulse" python3 - "$SCAN" "$d2/bug2.jsonl" <<'PY'
import importlib.util as u, sys
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
a, c, _ = m.score_bug_gate(m.read_turns(sys.argv[2]), {"since": ""})
print("%d/%d" % (a, c))
PY
)
check "bug-gate: a target that is real but not this report's candidate does not hit it" "$expected_bugcross" "$actual_bugcross"

# ── 53 · bug-gate: an unrelated verdict leaves the completion complied ──
echo '{"bug1:7":{"verdict":"unrelated","against":null}}' >"$d/pulse/bug-verdicts.json"
expected_bugunrelated="1/1"
actual_bugunrelated=$(PULSE_DIR="$d/pulse" python3 - "$SCAN" "$d/bug1.jsonl" <<'PY'
import importlib.util as u, sys
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
a, c, _ = m.score_bug_gate(m.read_turns(sys.argv[2]), {"since": ""})
print("%d/%d" % (a, c))
PY
)
check "bug-gate: an unrelated later prompt does not cost the completion" "$expected_bugunrelated" "$actual_bugunrelated"

# ── 54 · bug-gate wired into apply_rubric: plan.bug-reported flips from
#         pending to a real rate against the live pulse-rubric.json ──
d=$(tmpdir)
cat >"$d/bug1.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-08-08T09:00:00Z","message":{"content":"add feature X"}}
{"type":"assistant","timestamp":"2026-08-08T09:00:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Size ▰▰▱ medium — feature X\nAcceptance:\n- X works"}]}}
{"type":"user","timestamp":"2026-08-08T09:01:00Z","message":{"content":"go"}}
{"type":"assistant","timestamp":"2026-08-08T09:01:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Done X."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
{"type":"user","timestamp":"2026-08-08T09:02:00Z","message":{"content":"thanks"}}
{"type":"assistant","timestamp":"2026-08-08T09:02:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"You are welcome."}]}}
{"type":"user","timestamp":"2026-08-08T09:10:00Z","message":{"content":"add feature Y"}}
{"type":"assistant","timestamp":"2026-08-08T09:10:05Z","message":{"model":"claude-sonnet-5","content":[{"type":"text","text":"Done Y."},{"type":"tool_use","id":"t2","name":"Edit","input":{}}]}}
{"type":"user","timestamp":"2026-08-08T09:11:00Z","message":{"content":"cool"}}
{"type":"assistant","timestamp":"2026-08-08T09:11:05Z","message":{"model":"claude-sonnet-5","content":[{"type":"text","text":"Glad it helps."}]}}
{"type":"user","timestamp":"2026-08-08T09:20:00Z","message":{"content":"add feature Z"}}
{"type":"assistant","timestamp":"2026-08-08T09:20:05Z","message":{"model":"claude-fable-5","content":[{"type":"text","text":"Done Z."},{"type":"tool_use","id":"t3","name":"Edit","input":{}},{"type":"tool_use","id":"a1","name":"Agent","input":{}}]}}
{"type":"user","timestamp":"2026-08-08T09:21:00Z","message":{"content":"looks good"}}
{"type":"assistant","timestamp":"2026-08-08T09:21:05Z","message":{"model":"claude-fable-5","content":[{"type":"text","text":"Compliance Review: PASS"}]}}
JSON
mkdir -p "$d/pulse"
echo '{"bug1:1":"accepted"}' >"$d/pulse/verdicts.json"
dwin="$(winpath "$d")"
cat >"$d/fakebugjudge.py" <<'PY'
# Stands in for `claude -p`: every candidate report is judged unrelated, so
# this test proves the wiring (pending -> ok, a real rate) without asserting
# on the judge's own semantics, which tests 51-53 already cover directly.
import re, sys, json
raw = sys.stdin.read()
keys = re.findall(r"--- key: (\S+)", raw)
print(json.dumps([{"key": k, "verdict": "unrelated", "against": None} for k in keys]))
PY
expected_wired="ok|1|1|100"
actual_wired=$(PULSE_DIR="$d/pulse" PULSE_JUDGE_CMD="python3 $dwin/fakebugjudge.py" python3 - "$SCAN" "$RUBRIC" "$d/bug1.jsonl" <<'PY'
import importlib.util as u, sys, json
sys.stdout.reconfigure(encoding="utf-8")
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
rubric = json.load(open(sys.argv[2], encoding="utf-8"))
items, _, _ = m.apply_rubric([sys.argv[3]], rubric)
item = next(i for i in items if i["id"] == "plan.bug-reported")
print("%s|%s|%s|%s" % (item["status"], item["applied"], item["complied"], item["rate"]))
PY
)
check "bug-gate wired into apply_rubric: plan.bug-reported flips pending -> ok" "$expected_wired" "$actual_wired"

# ── 54b · bug-gate: reports judged a real bug but pinned to no candidate are
#          counted beside the rate, as plan.accepted counts its abandoned gates.
#          A report bears no row of its own, so an unpinned one leaves the
#          completion it described silently credited clean — the rate reads high
#          by up to that many, and the count is what says so. Both flavours ride
#          here: an absent target and one naming no candidate in that list. ──
echo '{"bug1:7":{"verdict":"bug","against":null},"bug1:11":{"verdict":"bug","against":"nonexistent:99"}}' >"$d/pulse/bug-verdicts.json"
expected_bugunattr="ok|1|1|100|2"
actual_bugunattr=$(PULSE_DIR="$d/pulse" PULSE_JUDGE_CMD="python3 $dwin/fakebugjudge.py" python3 - "$SCAN" "$RUBRIC" "$d/bug1.jsonl" <<'PY'
import importlib.util as u, sys, json
sys.stdout.reconfigure(encoding="utf-8")
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
rubric = json.load(open(sys.argv[2], encoding="utf-8"))
items, _, _ = m.apply_rubric([sys.argv[3]], rubric)
item = next(i for i in items if i["id"] == "plan.bug-reported")
print("%s|%s|%s|%s|%s" % (item["status"], item["applied"], item["complied"],
                          item["rate"], item["unattributed"]))
PY
)
check "bug-gate: unpinned bug reports are counted beside the rate they inflate" "$expected_bugunattr" "$actual_bugunattr"

# ── 55 · review-verdict scorer: the rate is PASS over the reviews actually run,
#         read from each reviewer's own transcript ──
# The thread closes PASS, as it always does — findings are mended before the
# done report is written. Behind it stand four subagents: one reported FAIL,
# one PASS, one was no reviewer at all, and one predates the rule's birth. So
# 2 reviews run, 1 of them clean — and the thread's own PASS decides nothing.
# The FAIL reviewer quotes the rule before it settles; the last match rules.
d=$(tmpdir)
mkdir -p "$d/verdict/subagents"
cat >"$d/verdict.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-20T10:00:00Z","message":{"content":"fix the widget"}}
{"type":"assistant","timestamp":"2026-07-20T10:00:05Z","message":{"model":"claude-opus-5","content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-20T10:00:08Z","message":{"model":"claude-opus-5","content":[{"type":"tool_use","id":"a1","name":"Agent","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-20T10:00:20Z","message":{"model":"claude-opus-5","content":[{"type":"text","text":"Finding mended.\nCompliance Review: PASS"}]}}
JSON
cat >"$d/verdict/subagents/agent-a1.jsonl" <<'JSON'
{"type":"assistant","timestamp":"2026-07-20T10:00:10Z","message":{"model":"claude-haiku-4-5-20251001","content":[{"type":"text","text":"The rule asks me to close with Compliance Review: PASS or FAIL.\nA test is missing on the new branch.\nCompliance Review: FAIL"}]}}
JSON
cat >"$d/verdict/subagents/agent-a2.jsonl" <<'JSON'
{"type":"assistant","timestamp":"2026-07-20T10:00:15Z","message":{"model":"claude-haiku-4-5-20251001","content":[{"type":"text","text":"Nothing amiss.\nCompliance Review: PASS"}]}}
JSON
cat >"$d/verdict/subagents/agent-a3.jsonl" <<'JSON'
{"type":"assistant","timestamp":"2026-07-20T10:00:16Z","message":{"model":"claude-haiku-4-5-20251001","content":[{"type":"text","text":"Found three call sites under lib/."}]}}
JSON
cat >"$d/verdict/subagents/agent-a4.jsonl" <<'JSON'
{"type":"assistant","timestamp":"2026-07-01T09:00:00Z","message":{"model":"claude-haiku-4-5-20251001","content":[{"type":"text","text":"Compliance Review: FAIL"}]}}
JSON
expected_verdict="2/1 author:claude-opus-5"
actual_verdict=$(PULSE_DIR="$d/pulse" python3 - "$SCAN" "$REVIEW_ENTRY" "$d/verdict.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = json.load(open(sys.argv[2], encoding="utf-8"))
turns = m.read_turns(sys.argv[3])
a, c, cuts = m.score_review_verdict(turns, entry)
print("%d/%d author:%s" % (a, c, ",".join(sorted(cuts["model"]))))
PY
)
check "review-verdict scorer: PASS over the reviews actually run" "$expected_verdict" "$actual_verdict"

# ── 55b · the thread's own closing line cannot score the row ──
# The old scorer read this line, and since the thread only ever writes PASS —
# the findings are fixed before the done report — the rate was 100% by
# construction. With no reviewer transcript beside it, the session now scores
# nothing at all.
d=$(tmpdir)
cat >"$d/self-graded.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-20T10:00:00Z","message":{"content":"fix the widget"}}
{"type":"assistant","timestamp":"2026-07-20T10:00:05Z","message":{"content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-20T10:00:08Z","message":{"content":[{"type":"tool_use","id":"a1","name":"Agent","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-20T10:00:10Z","message":{"content":[{"type":"text","text":"Compliance Review: PASS"}]}}
JSON
expected_selfgraded="0/0"
actual_selfgraded=$(PULSE_DIR="$d/pulse" python3 - "$SCAN" "$REVIEW_ENTRY" "$d/self-graded.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = json.load(open(sys.argv[2], encoding="utf-8"))
a, c, _ = m.score_review_verdict(m.read_turns(sys.argv[3]), entry)
print("%d/%d" % (a, c))
PY
)
check "review-verdict: the thread grading itself scores nothing" "$expected_selfgraded" "$actual_selfgraded"

# ── 56 · the excluded population is counted and split by why ──
# Same three-segment shape: one silent, one explicitly SKIPPED, one reviewed.
# The reviewed segment is in neither excluded bucket.
d=$(tmpdir)
cat >"$d/unreviewed.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-21T10:00:00Z","message":{"content":"fix the first widget"}}
{"type":"assistant","timestamp":"2026-07-21T10:00:05Z","message":{"content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-21T10:00:10Z","message":{"content":[{"type":"text","text":"Done."}]}}
{"type":"user","timestamp":"2026-07-21T10:01:00Z","message":{"content":"good"}}
{"type":"assistant","timestamp":"2026-07-21T10:01:05Z","message":{"content":[{"type":"text","text":"Aye."}]}}
{"type":"user","timestamp":"2026-07-21T10:02:00Z","message":{"content":"bump the version"}}
{"type":"assistant","timestamp":"2026-07-21T10:02:05Z","message":{"content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"t2","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-21T10:02:10Z","message":{"content":[{"type":"text","text":"Compliance Review: SKIPPED (reason: a version bump touching no logic)"}]}}
{"type":"user","timestamp":"2026-07-21T10:03:00Z","message":{"content":"fine"}}
{"type":"assistant","timestamp":"2026-07-21T10:03:05Z","message":{"content":[{"type":"text","text":"Aye."}]}}
{"type":"user","timestamp":"2026-07-21T10:04:00Z","message":{"content":"now the third widget"}}
{"type":"assistant","timestamp":"2026-07-21T10:04:05Z","message":{"content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"t3","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-21T10:04:08Z","message":{"content":[{"type":"tool_use","id":"a1","name":"Agent","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-21T10:04:10Z","message":{"content":[{"type":"text","text":"Compliance Review: PASS"}]}}
JSON
reviewer "$d/unreviewed.jsonl" "2026-07-21T10:04:09Z"
expected_unreviewed="silent:1 skipped:1"
actual_unreviewed=$(python3 - "$SCAN" "$REVIEW_ENTRY" "$d/unreviewed.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = json.load(open(sys.argv[2], encoding="utf-8"))
counts = m._unreviewed_segments([m.read_turns(sys.argv[3])], entry)
print("silent:%d skipped:%d" % (counts["silent"], counts["skipped"]))
PY
)
check "review-verdict: excluded segments counted, silent split from skipped" "$expected_unreviewed" "$actual_unreviewed"

# ── 57 · a verdict typed with no reviewer behind it is not a review — it enters
#         neither side of the ratio, and lands in the silent bucket ──
d=$(tmpdir)
cat >"$d/verdict-noagent.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-22T10:00:00Z","message":{"content":"fix the widget"}}
{"type":"assistant","timestamp":"2026-07-22T10:00:05Z","message":{"content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-22T10:00:10Z","message":{"content":[{"type":"text","text":"Compliance Review: PASS"}]}}
JSON
expected_noagent="0/0 silent:1 skipped:0"
actual_noagent=$(PULSE_DIR="$d/pulse" python3 - "$SCAN" "$REVIEW_ENTRY" "$d/verdict-noagent.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = json.load(open(sys.argv[2], encoding="utf-8"))
turns = m.read_turns(sys.argv[3])
a, c, _ = m.score_review_verdict(turns, entry)
counts = m._unreviewed_segments([turns], entry)
print("%d/%d silent:%d skipped:%d" % (a, c, counts["silent"], counts["skipped"]))
PY
)
check "review-verdict: an unbacked verdict is no review — excluded, counted silent" "$expected_noagent" "$actual_noagent"

# ── 58 · the live rubric's review.verdict entry is wired end to end, and its
#         patterns tolerate the full-width colon a Chinese verdict line may bear ──
# Two reviewers behind one segment — a heavy task's per-step audits — one clean,
# one not. The segment renders no closing marker, yet a review was done, so it
# lands in neither excluded bucket while its two reviews still score. review.verdict now warms a mend-judge
# pass too (the FAIL falls inside this segment) — PULSE_JUDGE_CMD points at a
# script that does not exist, so that pass answers nothing and the FAIL stays
# unjudged, same as this test always expected.
d=$(tmpdir)
mkdir -p "$d/verdict-live/subagents"
cat >"$d/verdict-live.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-23T10:00:00Z","message":{"content":"fix the widget"}}
{"type":"assistant","timestamp":"2026-07-23T10:00:05Z","message":{"content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-23T10:00:08Z","message":{"content":[{"type":"tool_use","id":"a1","name":"Agent","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-23T10:00:20Z","message":{"content":[{"type":"text","text":"Done."}]}}
JSON
cat >"$d/verdict-live/subagents/agent-b1.jsonl" <<'JSON'
{"type":"assistant","timestamp":"2026-07-23T10:00:10Z","message":{"content":[{"type":"text","text":"Compliance Review：PASS"}]}}
JSON
cat >"$d/verdict-live/subagents/agent-b2.jsonl" <<'JSON'
{"type":"assistant","timestamp":"2026-07-23T10:00:15Z","message":{"content":[{"type":"text","text":"Compliance Review: FAIL"}]}}
JSON
expected_live="ok|2|1|50|silent:0 skipped:0"
actual_live=$(PULSE_DIR="$d/pulse" PULSE_JUDGE_CMD="$d/nothing-here.sh" python3 - "$SCAN" "$RUBRIC" "$d/verdict-live.jsonl" <<'PY'
import importlib.util as u, sys, json
sys.stdout.reconfigure(encoding="utf-8")
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
rubric = [e for e in json.load(open(sys.argv[2], encoding="utf-8")) if e["id"] == "review.verdict"]
items, _, _ = m.apply_rubric([sys.argv[3]], rubric)
item = items[0]
print("%s|%s|%s|%s|silent:%d skipped:%d" % (item["status"], item["applied"], item["complied"],
      item["rate"], item["unreviewed"]["silent"], item["unreviewed"]["skipped"]))
PY
)
check "review.verdict wired through apply_rubric, full-width colon and all" "$expected_live" "$actual_live"

# ── 59 · the live rubric's reinstated rule.compliance-review scores end to end:
#         one segment reviewed, one with an unbacked marker, one reasonedly
#         skipped — 2 billed, 1 kept, the waiver counted apart ──
d=$(tmpdir)
cat >"$d/compliance-live.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-24T10:00:00Z","message":{"content":"fix the first widget"}}
{"type":"assistant","timestamp":"2026-07-24T10:00:05Z","message":{"content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-24T10:00:08Z","message":{"content":[{"type":"tool_use","id":"a1","name":"Agent","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-24T10:00:10Z","message":{"content":[{"type":"text","text":"Compliance Review: PASS"}]}}
{"type":"user","timestamp":"2026-07-24T10:01:00Z","message":{"content":"good"}}
{"type":"assistant","timestamp":"2026-07-24T10:01:05Z","message":{"content":[{"type":"text","text":"Aye."}]}}
{"type":"user","timestamp":"2026-07-24T10:02:00Z","message":{"content":"now the second widget"}}
{"type":"assistant","timestamp":"2026-07-24T10:02:05Z","message":{"content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"t2","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-24T10:02:10Z","message":{"content":[{"type":"text","text":"Compliance Review: PASS"}]}}
{"type":"user","timestamp":"2026-07-24T10:03:00Z","message":{"content":"fine"}}
{"type":"assistant","timestamp":"2026-07-24T10:03:05Z","message":{"content":[{"type":"text","text":"Aye."}]}}
{"type":"user","timestamp":"2026-07-24T10:04:00Z","message":{"content":"bump the version"}}
{"type":"assistant","timestamp":"2026-07-24T10:04:05Z","message":{"content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"t3","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-24T10:04:10Z","message":{"content":[{"type":"text","text":"Compliance Review: SKIPPED (reason: a version bump touching no logic)"}]}}
JSON
reviewer "$d/compliance-live.jsonl" "2026-07-24T10:00:08Z"
expected_compliance_live="ok|2|1|50|skipped:1"
actual_compliance_live=$(python3 - "$SCAN" "$RUBRIC" "$d/compliance-live.jsonl" <<'PY'
import importlib.util as u, sys, json
sys.stdout.reconfigure(encoding="utf-8")
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
rubric = [e for e in json.load(open(sys.argv[2], encoding="utf-8")) if e["id"] == "rule.compliance-review"]
items, _, _ = m.apply_rubric([sys.argv[3]], rubric)
item = items[0]
print("%s|%s|%s|%s|skipped:%d" % (item["status"], item["applied"], item["complied"],
      item["rate"], item["skipped"]))
PY
)
check "rule.compliance-review scores end to end, its waiver counted apart" "$expected_compliance_live" "$actual_compliance_live"

# ── 60 · Codex rollout records normalize into the same scorer turn shape ──
d=$(tmpdir)
mkdir -p "$d/codex/sessions/2026/08/12"
cat >"$d/codex/sessions/2026/08/12/rollout.jsonl" <<'JSON'
{"timestamp":"2026-08-12T01:00:00Z","type":"session_meta","payload":{"id":"codex-1"}}
{"timestamp":"2026-08-12T01:00:01Z","type":"response_item","payload":{"type":"message","role":"user","content":[{"type":"input_text","text":"fix the bug"}]}}
{"timestamp":"2026-08-12T01:00:02Z","type":"turn_context","payload":{"model":"gpt-5.6-sol"}}
{"timestamp":"2026-08-12T01:00:03Z","type":"response_item","payload":{"type":"message","role":"assistant","content":[{"type":"output_text","text":"Editing."}]}}
{"timestamp":"2026-08-12T01:00:04Z","type":"response_item","payload":{"type":"custom_tool_call","name":"exec","input":"const r = await tools.apply_patch(\"*** Begin Patch\");"}}
{"timestamp":"2026-08-12T01:00:05Z","type":"response_item","payload":{"type":"custom_tool_call_output","output":[{"type":"input_text","text":"Done!"}]}}
JSON
expected_codex="user:fix the bug|assistant:Editing.:gpt-5.6-sol|assistant:Write:gpt-5.6-sol|user:result"
actual_codex=$(python3 - "$SCAN" "$d/codex/sessions/2026/08/12/rollout.jsonl" <<'PY'
import importlib.util as u, sys
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
out=[]
for t in m.read_turns(sys.argv[2]):
    if t["tool_results"]: out.append("user:result")
    elif t["tools"]: out.append("assistant:%s:%s" % (t["tools"][0], t["model"]))
    elif t["type"] == "assistant": out.append("assistant:%s:%s" % (t["text"], t["model"]))
    else: out.append("user:%s" % t["text"])
print("|".join(out))
PY
)
check "Codex rollout normalizes text, patch calls, results, and model" "$expected_codex" "$actual_codex"

# ── 61 · session discovery includes both runtime layouts ──
mkdir -p "$d/codex/projects/p"
printf '%s\n' '{"type":"user","message":{"content":"claude"}}' >"$d/codex/projects/p/claude.jsonl"
expected_discovery="claude.jsonl,rollout.jsonl"
actual_discovery=$(python3 - "$SCAN" "$d/codex" <<'PY'
import importlib.util as u, sys, time, os
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
print(",".join(sorted(os.path.basename(p) for p in m.session_files([sys.argv[2]], 30, time.time()))))
PY
)
check "session discovery includes Claude and Codex layouts" "$expected_discovery" "$actual_discovery"

# ── 62 · the mend-judge caches: first pass calls the model, second pass calls
#         nothing — mirrors test 31, one level down the same judge machinery ──
d=$(tmpdir)
cat >"$d/fakemendjudge.py" <<'PY'
import os, sys
sys.stdin.read()
with open(os.environ["FAKE_JUDGE_CALLS"], "a", encoding="utf-8") as fh:
    fh.write("call\n")
print('[{"key":"s1:agent-a1.jsonl","verdict":"mended"}]')
PY
: >"$d/calls"
dwin="$(winpath "$d")"
expected_mendjudge="mended|1|mended|1"
actual_mendjudge=$(FAKE_JUDGE_CALLS="$dwin/calls" PULSE_JUDGE_CMD="python3 $dwin/fakemendjudge.py" \
  python3 - "$SCAN" "$d" "$d/calls" <<'PY'
import importlib.util as u, sys
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
pulse_dir, calls = sys.argv[2], sys.argv[3]
pending = [{"key": "s1:agent-a1.jsonl", "findings": "A test is missing.", "context": "Added the test."}]
out = []
for _ in range(2):
    v = m.judged_mend_verdicts(pending, pulse_dir)
    out += [v["s1:agent-a1.jsonl"], str(sum(1 for _ in open(calls)))]
print("|".join(out))
PY
)
check "mend-judge caches: second pass makes no model call" "$expected_mendjudge" "$actual_mendjudge"

# ── 63 · review.verdict's final-result framing: a FAIL the mend-judge calls
#         mended counts as sound; one it calls unmended still does not ──
# The reviewer quotes the rule before it settles on FAIL — the same shape test
# 55 guards against — so this also re-proves the last-match-wins read is not
# fooled by the mend-judge wiring built on top of it (see _review_fail_items).
d=$(tmpdir)
mkdir -p "$d/mendcheck/subagents"
cat >"$d/mendcheck.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-20T10:00:00Z","message":{"content":"fix the widget"}}
{"type":"assistant","timestamp":"2026-07-20T10:00:05Z","message":{"content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-20T10:00:08Z","message":{"content":[{"type":"tool_use","id":"a1","name":"Agent","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-20T10:00:20Z","message":{"content":[{"type":"text","text":"Fixed the missing test.\nCompliance Review: PASS"}]}}
JSON
cat >"$d/mendcheck/subagents/agent-a1.jsonl" <<'JSON'
{"type":"assistant","timestamp":"2026-07-20T10:00:10Z","message":{"content":[{"type":"text","text":"The rule asks me to close with Compliance Review: PASS or FAIL.\nA test is missing.\nCompliance Review: FAIL"}]}}
JSON
mkdir -p "$d/pulse"
printf '{"mendcheck:agent-a1.jsonl": "mended"}' >"$d/pulse/mend-verdicts.json"
expected_mended="1/1"
actual_mended=$(PULSE_DIR="$d/pulse" python3 - "$SCAN" "$REVIEW_ENTRY" "$d/mendcheck.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = json.load(open(sys.argv[2], encoding="utf-8"))
turns = m.read_turns(sys.argv[3])
a, c, _ = m.score_review_verdict(turns, entry)
print("%d/%d" % (a, c))
PY
)
check "review.verdict: a FAIL the mend-judge calls mended counts as sound" "$expected_mended" "$actual_mended"

printf '{"mendcheck:agent-a1.jsonl": "unmended"}' >"$d/pulse/mend-verdicts.json"
expected_unmended="1/0"
actual_unmended=$(PULSE_DIR="$d/pulse" python3 - "$SCAN" "$REVIEW_ENTRY" "$d/mendcheck.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = json.load(open(sys.argv[2], encoding="utf-8"))
turns = m.read_turns(sys.argv[3])
a, c, _ = m.score_review_verdict(turns, entry)
print("%d/%d" % (a, c))
PY
)
check "review.verdict: a FAIL the mend-judge calls unmended still does not" "$expected_unmended" "$actual_unmended"

# ── 64 · review.recovered isolates the FAIL population; an unjudged FAIL is
#         excluded from the rate but named beneath it, not guessed at ──
cat >"$d/mendcheck/subagents/agent-a2.jsonl" <<'JSON'
{"type":"assistant","timestamp":"2026-07-20T10:00:12Z","message":{"content":[{"type":"text","text":"A second finding.\nCompliance Review: FAIL"}]}}
JSON
printf '{"mendcheck:agent-a1.jsonl": "mended"}' >"$d/pulse/mend-verdicts.json"
expected_recovered="1/1 unjudged:1"
actual_recovered=$(PULSE_DIR="$d/pulse" python3 - "$SCAN" "$REVIEW_ENTRY" "$d/mendcheck.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = json.load(open(sys.argv[2], encoding="utf-8"))
turns = m.read_turns(sys.argv[3])
a, c, _ = m.score_review_recovered(turns, entry)
uj = m._unjudged_fails([turns], entry)
print("%d/%d unjudged:%d" % (a, c, uj))
PY
)
check "review.recovered: isolates FAILs, an unjudged one excluded but counted beneath" "$expected_recovered" "$actual_recovered"

# ── 65 · a FAIL dispatched during a read-only run, before any edit exists to
#         mend, is excluded — there is no segment to show the judge a mend in ──
d=$(tmpdir)
mkdir -p "$d/nosegment/subagents"
cat >"$d/nosegment.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-19T09:00:00Z","message":{"content":"what does this file do"}}
{"type":"assistant","timestamp":"2026-07-19T09:00:05Z","message":{"content":[{"type":"tool_use","id":"a0","name":"Agent","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-19T09:00:10Z","message":{"content":[{"type":"text","text":"It parses widgets."}]}}
{"type":"user","timestamp":"2026-07-19T09:01:00Z","message":{"content":"fix the widget"}}
{"type":"assistant","timestamp":"2026-07-19T09:01:05Z","message":{"content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-19T09:01:10Z","message":{"content":[{"type":"text","text":"Compliance Review: PASS"}]}}
JSON
cat >"$d/nosegment/subagents/agent-a0.jsonl" <<'JSON'
{"type":"assistant","timestamp":"2026-07-19T09:00:07Z","message":{"content":[{"type":"text","text":"Unrelated stray FAIL.\nCompliance Review: FAIL"}]}}
JSON
expected_nosegment="0"
actual_nosegment=$(python3 - "$SCAN" "$REVIEW_ENTRY" "$d/nosegment.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = json.load(open(sys.argv[2], encoding="utf-8"))
turns = m.read_turns(sys.argv[3])
print(len(m._review_fail_items(turns, entry)))
PY
)
check "a FAIL with no segment to show a mend in is excluded" "$expected_nosegment" "$actual_nosegment"

# ── 66 · review.recovered is wired into apply_rubric end to end with the live
#         rubric; the second pass proves the mend cache, not a second model
#         call, answers it ──
d=$(tmpdir)
mkdir -p "$d/live-recovered/subagents"
cat >"$d/live-recovered.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-26T10:00:00Z","message":{"content":"fix the widget"}}
{"type":"assistant","timestamp":"2026-07-26T10:00:05Z","message":{"content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-26T10:00:08Z","message":{"content":[{"type":"tool_use","id":"a1","name":"Agent","input":{}}]}}
{"type":"assistant","timestamp":"2026-07-26T10:00:20Z","message":{"content":[{"type":"text","text":"Fixed.\nCompliance Review: PASS"}]}}
JSON
cat >"$d/live-recovered/subagents/agent-a1.jsonl" <<'JSON'
{"type":"assistant","timestamp":"2026-07-26T10:00:10Z","message":{"content":[{"type":"text","text":"A test is missing.\nCompliance Review: FAIL"}]}}
JSON
cat >"$d/fakemendjudge2.py" <<'PY'
# Stands in for `claude -p`: every FAIL is judged mended, so this test proves
# the wiring (review-recovered registered, warmed, and cached) without
# asserting on the judge's own semantics, which tests 61/62 already cover.
import re, sys, json
raw = sys.stdin.read()
keys = re.findall(r"--- key: (\S+)", raw)
print(json.dumps([{"key": k, "verdict": "mended"} for k in keys]))
PY
mkdir -p "$d/pulse"
dwin="$(winpath "$d")"
expected_recoveredlive="ok|1|1|100|0"
actual_recoveredlive=$(PULSE_DIR="$d/pulse" PULSE_JUDGE_CMD="python3 $dwin/fakemendjudge2.py" python3 - "$SCAN" "$RUBRIC" "$d/live-recovered.jsonl" <<'PY'
import importlib.util as u, sys, json
sys.stdout.reconfigure(encoding="utf-8")
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
rubric = json.load(open(sys.argv[2], encoding="utf-8"))
items, _, _ = m.apply_rubric([sys.argv[3]], rubric)
item = next(i for i in items if i["id"] == "review.recovered")
print("%s|%s|%s|%s|%s" % (item["status"], item["applied"], item["complied"], item["rate"], item["unjudged"]))
PY
)
check "review.recovered wired through apply_rubric with the live rubric" "$expected_recoveredlive" "$actual_recoveredlive"

rm -f "$d/fakemendjudge2.py"  # if the second pass calls the judge again, this fails loudly instead of silently
actual_recoveredlive2=$(PULSE_DIR="$d/pulse" PULSE_JUDGE_CMD="python3 $dwin/fakemendjudge2.py" python3 - "$SCAN" "$RUBRIC" "$d/live-recovered.jsonl" <<'PY'
import importlib.util as u, sys, json
sys.stdout.reconfigure(encoding="utf-8")
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
rubric = json.load(open(sys.argv[2], encoding="utf-8"))
items, _, _ = m.apply_rubric([sys.argv[3]], rubric)
item = next(i for i in items if i["id"] == "review.recovered")
print("%s|%s|%s|%s|%s" % (item["status"], item["applied"], item["complied"], item["rate"], item["unjudged"]))
PY
)
check "review.recovered: cached mend verdict, no second model call needed" "$expected_recoveredlive" "$actual_recoveredlive2"

# ── 67 · verify scorer: one verdict per segment, taken from the FIRST
#         readable run. Two segments open red and are driven green — both
#         still score misses, because the re-runs describe the repair, not
#         the code as written; a third opens green and stays clean even
#         though a later run breaks. The counts are deliberately asymmetric
#         (3/1 here, 3/2 under a last-run rule): a symmetric fixture scores
#         the same either way and lets a last-run implementation pass. ──
d=$(tmpdir)
cat >"$d/verify-first.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-08-13T09:00:00Z","message":{"content":"add the parser"}}
{"type":"assistant","timestamp":"2026-08-13T09:00:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"e1","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-08-13T09:00:10Z","message":{"model":"claude-opus-4-8","content":[{"type":"tool_use","id":"t1","name":"Bash","input":{"command":"pytest -q"}}]}}
{"type":"user","timestamp":"2026-08-13T09:00:11Z","message":{"content":[{"type":"tool_result","tool_use_id":"t1","is_error":true,"content":"1 failed"}]}}
{"type":"assistant","timestamp":"2026-08-13T09:00:20Z","message":{"model":"claude-opus-4-8","content":[{"type":"tool_use","id":"t2","name":"Bash","input":{"command":"pytest -q"}}]}}
{"type":"user","timestamp":"2026-08-13T09:00:21Z","message":{"content":[{"type":"tool_result","tool_use_id":"t2","content":"5 passed"}]}}
{"type":"user","timestamp":"2026-08-13T09:05:00Z","message":{"content":"what does it do?"}}
{"type":"assistant","timestamp":"2026-08-13T09:05:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"It parses."}]}}
{"type":"user","timestamp":"2026-08-13T09:10:00Z","message":{"content":"now the writer"}}
{"type":"assistant","timestamp":"2026-08-13T09:10:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"e2","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-08-13T09:10:10Z","message":{"model":"claude-opus-4-8","content":[{"type":"tool_use","id":"t3","name":"Bash","input":{"command":"pytest -q"}}]}}
{"type":"user","timestamp":"2026-08-13T09:10:11Z","message":{"content":[{"type":"tool_result","tool_use_id":"t3","is_error":true,"content":"1 failed"}]}}
{"type":"assistant","timestamp":"2026-08-13T09:10:20Z","message":{"model":"claude-opus-4-8","content":[{"type":"tool_use","id":"t4","name":"Bash","input":{"command":"pytest -q"}}]}}
{"type":"user","timestamp":"2026-08-13T09:10:21Z","message":{"content":[{"type":"tool_result","tool_use_id":"t4","content":"5 passed"}]}}
{"type":"user","timestamp":"2026-08-13T09:15:00Z","message":{"content":"and the docs?"}}
{"type":"assistant","timestamp":"2026-08-13T09:15:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Written."}]}}
{"type":"user","timestamp":"2026-08-13T09:20:00Z","message":{"content":"now the reader"}}
{"type":"assistant","timestamp":"2026-08-13T09:20:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"e3","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-08-13T09:20:10Z","message":{"model":"claude-opus-4-8","content":[{"type":"tool_use","id":"t5","name":"Bash","input":{"command":"pytest -q"}}]}}
{"type":"user","timestamp":"2026-08-13T09:20:11Z","message":{"content":[{"type":"tool_result","tool_use_id":"t5","content":"5 passed"}]}}
{"type":"assistant","timestamp":"2026-08-13T09:20:20Z","message":{"model":"claude-opus-4-8","content":[{"type":"tool_use","id":"t6","name":"Bash","input":{"command":"pytest -q"}}]}}
{"type":"user","timestamp":"2026-08-13T09:20:21Z","message":{"content":[{"type":"tool_result","tool_use_id":"t6","is_error":true,"content":"1 failed"}]}}
JSON
expected_verifyfirst="3/1"
actual_verifyfirst=$(python3 - "$SCAN" "$RUBRIC" "$d/verify-first.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
rubric = json.load(open(sys.argv[2], encoding="utf-8"))
entry = next(r for r in rubric if r["id"] == "verify.test")
a, c, _ = m.score_verify(m.read_turns(sys.argv[3]), entry)
print("%d/%d" % (a, c))
PY
)
check "verify.test: one verdict per segment, read from the first run only" "$expected_verifyfirst" "$actual_verifyfirst"

# ── 68 · _exit_belongs_to_check: a bare pipeline hands back tail's status and
#         is unreadable; the same command under `set -o pipefail` reports the
#         check's own status and is readable again; an unpiped command always
#         was. This is the gate that decides the row's whole coverage ──
expected_pipe="plain:True|redirect:True|piped:False|pipefail:True|euo-pipefail:True"
actual_pipe=$(python3 - "$SCAN" <<'PY'
import importlib.util as u, sys, re
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
rx = re.compile(r"\b(?:dart|flutter)\s+analyze\b")
cases = [("plain", "flutter analyze"),
         ("redirect", "flutter analyze > /tmp/out.txt 2>&1"),
         ("piped", "flutter analyze 2>&1 | tail -6"),
         ("pipefail", "set -o pipefail; flutter analyze 2>&1 | tail -6"),
         ("euo-pipefail", "set -euo pipefail; flutter analyze | tail -20")]
print("|".join("%s:%s" % (n, m._exit_belongs_to_check(c, rx.search(c))) for n, c in cases))
PY
)
check "_exit_belongs_to_check: bare pipe unreadable, pipefail restores it" "$expected_pipe" "$actual_pipe"

# ── 69 · a masked run is never credited as a pass: a segment whose only test
#         run is piped without pipefail scores in neither side and is counted
#         as unmeasured instead ──
d=$(tmpdir)
cat >"$d/verify-masked.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-08-13T09:00:00Z","message":{"content":"tidy it"}}
{"type":"assistant","timestamp":"2026-08-13T09:00:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"e1","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-08-13T09:00:10Z","message":{"model":"claude-opus-4-8","content":[{"type":"tool_use","id":"t1","name":"Bash","input":{"command":"pytest -q 2>&1 | tail -5"}}]}}
{"type":"user","timestamp":"2026-08-13T09:00:11Z","message":{"content":[{"type":"tool_result","tool_use_id":"t1","content":"1 failed"}]}}
JSON
expected_masked="0/0|unmeasured=1"
actual_masked=$(python3 - "$SCAN" "$RUBRIC" "$d/verify-masked.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
rubric = json.load(open(sys.argv[2], encoding="utf-8"))
entry = next(r for r in rubric if r["id"] == "verify.test")
turns = m.read_turns(sys.argv[3])
a, c, _ = m.score_verify(turns, entry)
print("%d/%d|unmeasured=%d" % (a, c, m._unmeasured_runs([turns], entry)))
PY
)
check "verify.test: a pipe-masked run is excluded, not credited, and counted as unmeasured" "$expected_masked" "$actual_masked"

# ── 70 · the live classifiers know this repo's own gates, and an existence
#         probe is never mistaken for a run of the tool it names ──
expected_classify="lint.sh:lint|test.sh:test|pytest:test|probe-v:none|probe-which:none|clippy:lint|probe-then-run:lint"
actual_classify=$(python3 - "$SCAN" "$RUBRIC" <<'PY'
import importlib.util as u, sys, json, re
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
rubric = json.load(open(sys.argv[2], encoding="utf-8"))
pats = {r["id"].split(".")[1]: re.compile(r["match"])
        for r in rubric if r["kind"] == "verify"}
cases = [("lint.sh", "./hooks/lint.sh"), ("test.sh", "bash hooks/pulse-scan.test.sh"),
         ("pytest", "python3 -m pytest -q"), ("probe-v", "command -v golangci-lint"),
         ("probe-which", "which shellcheck"), ("clippy", "cargo clippy"),
         # probed, then genuinely run — the run after && must survive the probe
         ("probe-then-run", "command -v ruff && ruff check .")]
out = []
for name, cmd in cases:
    hit = "none"
    # _check_match is the production decision, called directly — a test that
    # re-implements the probe guard in its own harness asserts against a copy
    # of the logic and passes even when the real guard is deleted.
    for row, rx in pats.items():
        if m._check_match(cmd, rx):
            hit = row
    out.append("%s:%s" % (name, hit))
print("|".join(out))
PY
)
check "verify classifiers cover this repo's gates; a probe is dropped but a run after it survives" "$expected_classify" "$actual_classify"

# ── 70a · a check counts only where it stands in command position. A file
#          name merely passed to grep, cat, or written inside a heredoc is not
#          a run — across the live roots ~800 such mentions had entered the
#          unmeasured count as masked test runs ──
expected_cmdpos="grep-mention:none|cat-mention:none|heredoc-edit:none|lint-mention:none|chmod-then-run:test|fvm:test|env-assign:test|cd-then-run:test|pipefail-run:test|tsc-after-sep:lint|rtk-wrapped:test|rtk-lint:lint|sudo:test|if-then:test|subshell:test|xargs:lint"
actual_cmdpos=$(python3 - "$SCAN" "$RUBRIC" <<'PY'
import importlib.util as u, sys, json, re
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
rubric = json.load(open(sys.argv[2], encoding="utf-8"))
pats = {r["id"].split(".")[1]: (re.compile(r["match"]), re.compile(r["exclude"]) if r.get("exclude") else None)
        for r in rubric if r["kind"] == "verify"}
cases = [("grep-mention", "grep -n narya hooks/board-refresh-wiring.test.sh | head -5"),
         ("cat-mention", "cat scripts/test_feed.py; sed -n 1,30p scripts/test_feed.py"),
         ("heredoc-edit", "python3 - <<'EOF'\np='scripts/test_build_news_page.py'\ns=open(p).read()\nEOF"),
         ("lint-mention", "grep -rn shellcheck docs/ | head -3"),
         ("chmod-then-run", "chmod +x hooks/a.test.sh && ./hooks/a.test.sh | tail -3"),
         ("fvm", "fvm flutter test test/foo_test.dart"),
         ("env-assign", "PYTHONPATH=. pytest -q"),
         ("cd-then-run", "cd app && flutter test 2>&1 | tail -5"),
         ("pipefail-run", "set -o pipefail; flutter test | tail -3"),
         ("tsc-after-sep", "cd web; tsc --noEmit"),
         ("rtk-wrapped", "cd app && rtk flutter test 2>&1 | tail -5"),
         ("rtk-lint", "rtk npx eslint ."),
         ("sudo", "sudo pytest -q"),
         ("if-then", "if pytest -q; then echo ok; fi"),
         ("subshell", "echo $(make test)"),
         ("xargs", "git diff --name-only | xargs shellcheck")]
out = []
for name, cmd in cases:
    hit = "none"
    for row, (rx, ex) in pats.items():
        if m._check_match(cmd, rx, ex):
            hit = row
    out.append("%s:%s" % (name, hit))
print("|".join(out))
PY
)
check "verify classifiers: a check counts only in command position, never as a file-name argument" "$expected_cmdpos" "$actual_cmdpos"

# ── 70b · quotes are data, not shell. A `(` or `;` inside a quoted string is no
#          separator, so a check named there is no run; a `|` inside quotes is
#          no pipe, so a run carrying one still owns its exit status ──
expected_quoted="quoted-paren:none|quoted-semi:none|after-quoted:test:readable|quoted-pipe-arg:test:readable|single-quoted-pipe-arg:test:masked|quoted-pipe-before:test:readable"
actual_quoted=$(python3 - "$SCAN" "$RUBRIC" <<'PY'
import importlib.util as u, sys, json, re
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
rubric = json.load(open(sys.argv[2], encoding="utf-8"))
pats = {r["id"].split(".")[1]: (re.compile(r["match"]), re.compile(r["exclude"]) if r.get("exclude") else None)
        for r in rubric if r["kind"] == "verify"}
cases = [("quoted-paren", "printf '%s' \"the exit path has a test (vilya.test.sh:332) now\" | handoff.sh send inbox"),
         ("quoted-semi", "echo \"a; pytest\""),
         ("after-quoted", "echo \"x; y\" && pytest"),
         ("quoted-pipe-arg", "pytest -k \"parse|write\""),
         ("single-quoted-pipe-arg", "pytest -k 'a|b' | tail -3"),
         ("quoted-pipe-before", "echo \"x | y\" && pytest")]
out = []
for name, cmd in cases:
    hit = "none"
    for row, (rx, ex) in pats.items():
        match = m._check_match(cmd, rx, ex)
        if match:
            hit = "%s:%s" % (row, "readable" if m._exit_belongs_to_check(cmd, match) else "masked")
    out.append("%s:%s" % (name, hit))
print("|".join(out))
PY
)
check "verify classifiers: quoted separators and pipes are data, not shell" "$expected_quoted" "$actual_quoted"

# ── 70b · a segment whose FIRST run was masked yields no verdict at all. The
#          readable run that follows is the re-run after a fix, so scoring it
#          would answer the opposite question — and it reads far cleaner for
#          that reason (95% vs 69% across the live roots). Excluded, not guessed ──
d=$(tmpdir)
cat >"$d/verify-maskedfirst.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-08-13T09:00:00Z","message":{"content":"add the reader"}}
{"type":"assistant","timestamp":"2026-08-13T09:00:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"e1","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-08-13T09:00:10Z","message":{"model":"claude-opus-4-8","content":[{"type":"tool_use","id":"t1","name":"Bash","input":{"command":"pytest -q 2>&1 | tail -5"}}]}}
{"type":"user","timestamp":"2026-08-13T09:00:11Z","message":{"content":[{"type":"tool_result","tool_use_id":"t1","content":"1 failed"}]}}
{"type":"assistant","timestamp":"2026-08-13T09:00:20Z","message":{"model":"claude-opus-4-8","content":[{"type":"tool_use","id":"t2","name":"Bash","input":{"command":"pytest -q"}}]}}
{"type":"user","timestamp":"2026-08-13T09:00:21Z","message":{"content":[{"type":"tool_result","tool_use_id":"t2","content":"5 passed"}]}}
JSON
expected_maskedfirst="0/0|unmeasured=1"
actual_maskedfirst=$(python3 - "$SCAN" "$RUBRIC" "$d/verify-maskedfirst.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
rubric = json.load(open(sys.argv[2], encoding="utf-8"))
entry = next(r for r in rubric if r["id"] == "verify.test")
turns = m.read_turns(sys.argv[3])
a, c, _ = m.score_verify(turns, entry)
print("%d/%d|unmeasured=%d" % (a, c, m._unmeasured_runs([turns], entry)))
PY
)
check "verify.test: a masked first run voids the segment — the later green re-run is not scored in its place" "$expected_maskedfirst" "$actual_maskedfirst"

# ── 70c · _PIPEFAIL_RE demands the option be switched ON. `set +o pipefail`
#          switches it OFF, and a command merely naming the word never set it ──
expected_pf="on:True|euo:True|off:False|mention:False|none:False"
actual_pf=$(python3 - "$SCAN" <<'PY'
import importlib.util as u, sys, re
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
rx = re.compile(r"\bshellcheck\b|\bflutter\s+analyze\b")
cases = [("on", "set -o pipefail; flutter analyze | tail -3"),
         ("euo", "set -euo pipefail; flutter analyze | tail -3"),
         ("off", "set +o pipefail; flutter analyze | tail -3"),
         ("mention", "grep -rn pipefail hooks/lint.sh | head -3 && shellcheck x.sh | head -1"),
         ("none", "flutter analyze | tail -3")]
print("|".join("%s:%s" % (n, m._exit_belongs_to_check(c, m._check_match(c, rx))) for n, c in cases))
PY
)
check "_PIPEFAIL_RE: 'set +o pipefail' and a bare mention do not make a pipeline readable" "$expected_pf" "$actual_pf"

# ── 70d · _tool_result_for pairs by tool_use_id, not position: a turn that ran
#          a Read alongside the Bash check gets the check's own result even
#          when the results come back in the other order ──
d=$(tmpdir)
cat >"$d/verify-idpair.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-08-13T09:00:00Z","message":{"content":"check it"}}
{"type":"assistant","timestamp":"2026-08-13T09:00:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"e1","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-08-13T09:00:10Z","message":{"model":"claude-opus-4-8","content":[{"type":"tool_use","id":"r1","name":"Read","input":{}},{"type":"tool_use","id":"b1","name":"Bash","input":{"command":"pytest -q"}}]}}
{"type":"user","timestamp":"2026-08-13T09:00:11Z","message":{"content":[{"type":"tool_result","tool_use_id":"r1","content":"file contents"},{"type":"tool_result","tool_use_id":"b1","is_error":true,"content":"1 failed"}]}}
JSON
expected_idpair="1/0"
actual_idpair=$(python3 - "$SCAN" "$RUBRIC" "$d/verify-idpair.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
rubric = json.load(open(sys.argv[2], encoding="utf-8"))
entry = next(r for r in rubric if r["id"] == "verify.test")
a, c, _ = m.score_verify(m.read_turns(sys.argv[3]), entry)
print("%d/%d" % (a, c))
PY
)
check "verify.test: the check's own result is found by id, not by position among siblings" "$expected_idpair" "$actual_idpair"

# ── 70e · rule.compliance-review bills only segments that AUTHORED something.
#          A segment whose whole mutation is `git commit` / `mkdir` / `tee`
#          has no diff for a review to read and is excluded from both sides;
#          one bearing an Edit is billed and, unreviewed, scores a miss.
#          Neither segment has a reviewer, so a scorer that ignored
#          _owes_review would read 2/0 rather than 1/0 ──
d=$(tmpdir)
cat >"$d/owes-review.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-08-07T09:00:00Z","message":{"content":"commit what is staged"}}
{"type":"assistant","timestamp":"2026-08-07T09:00:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"tool_use","id":"g1","name":"Bash","input":{"command":"git commit -m 'wip' && git push"}}]}}
{"type":"user","timestamp":"2026-08-07T09:00:06Z","message":{"content":[{"type":"tool_result","tool_use_id":"g1","content":"ok"}]}}
{"type":"assistant","timestamp":"2026-08-07T09:00:10Z","message":{"model":"claude-opus-4-8","content":[{"type":"tool_use","id":"g2","name":"Bash","input":{"command":"mkdir -p ~/.skadi/scratch"}}]}}
{"type":"user","timestamp":"2026-08-07T09:00:11Z","message":{"content":[{"type":"tool_result","tool_use_id":"g2","content":"ok"}]}}
{"type":"assistant","timestamp":"2026-08-07T09:00:15Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Pushed."}]}}
{"type":"user","timestamp":"2026-08-07T09:05:00Z","message":{"content":"anything else pending?"}}
{"type":"assistant","timestamp":"2026-08-07T09:05:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"No."}]}}
{"type":"user","timestamp":"2026-08-07T09:10:00Z","message":{"content":"rename the helper"}}
{"type":"assistant","timestamp":"2026-08-07T09:10:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"e1","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-08-07T09:10:15Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Renamed."}]}}
JSON
expected_owes="1/0"
actual_owes=$(python3 - "$SCAN" "$RUBRIC" "$d/owes-review.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
rubric = json.load(open(sys.argv[2], encoding="utf-8"))
entry = next(r for r in rubric if r["id"] == "rule.compliance-review")
a, c, _ = m.score_post_gate(m.read_turns(sys.argv[3]), entry)
print("%d/%d" % (a, c))
PY
)
check "rule.compliance-review: a git/mkdir-only segment owes no review; an editing one still does" "$expected_owes" "$actual_owes"

# ── 70f · the SAME _owes_review predicate governs the row's SKIPPED count and
#          review.verdict's unreviewed count, so all three describe one
#          population. Three segments: a git-only one bearing a SKIPPED
#          marker, a git-only one bearing nothing, and an editing one bearing
#          nothing. Only the last owes a review, so skipped=0 and silent=1;
#          drop the guard from either helper and it reads skipped=1/silent=2 ──
d=$(tmpdir)
cat >"$d/owes-helpers.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-08-08T09:00:00Z","message":{"content":"commit the version bump"}}
{"type":"assistant","timestamp":"2026-08-08T09:00:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"tool_use","id":"g1","name":"Bash","input":{"command":"git commit -m 'bump' && git push"}}]}}
{"type":"user","timestamp":"2026-08-08T09:00:06Z","message":{"content":[{"type":"tool_result","tool_use_id":"g1","content":"ok"}]}}
{"type":"assistant","timestamp":"2026-08-08T09:00:10Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Pushed.\nCompliance Review: SKIPPED (reason: version bump touching no logic)"}]}}
{"type":"user","timestamp":"2026-08-08T09:02:00Z","message":{"content":"anything pending?"}}
{"type":"assistant","timestamp":"2026-08-08T09:02:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"No."}]}}
{"type":"user","timestamp":"2026-08-08T09:04:00Z","message":{"content":"make the scratch dir"}}
{"type":"assistant","timestamp":"2026-08-08T09:04:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"tool_use","id":"g2","name":"Bash","input":{"command":"mkdir -p ~/.skadi/scratch"}}]}}
{"type":"user","timestamp":"2026-08-08T09:04:06Z","message":{"content":[{"type":"tool_result","tool_use_id":"g2","content":"ok"}]}}
{"type":"assistant","timestamp":"2026-08-08T09:04:10Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Made."}]}}
{"type":"user","timestamp":"2026-08-08T09:06:00Z","message":{"content":"thanks"}}
{"type":"assistant","timestamp":"2026-08-08T09:06:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Welcome."}]}}
{"type":"user","timestamp":"2026-08-08T09:08:00Z","message":{"content":"rename the helper"}}
{"type":"assistant","timestamp":"2026-08-08T09:08:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"e1","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-08-08T09:08:15Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Renamed."}]}}
JSON
expected_oweshelpers="skipped=0|silent=1"
actual_oweshelpers=$(python3 - "$SCAN" "$RUBRIC" "$d/owes-helpers.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
rubric = json.load(open(sys.argv[2], encoding="utf-8"))
post = next(r for r in rubric if r["id"] == "rule.compliance-review")
verdict = next(r for r in rubric if r["id"] == "review.verdict")
turns = m.read_turns(sys.argv[3])
waived = len(list(m._waived_segments([turns], post)))
unreviewed = m._unreviewed_segments([turns], verdict)
print("skipped=%d|silent=%d" % (waived, unreviewed["silent"]))
PY
)
check "_owes_review also governs the SKIPPED count and review.verdict's unreviewed split" "$expected_oweshelpers" "$actual_oweshelpers"

# ── 70g · a Compliance Review verdict CLOSES a task segment. Two tasks run
#          back to back with no read-only run between them: the first is
#          reviewed properly, the second is not. Bounded by the marker they
#          are two segments, 1/2 — task one credited, task two exposed.
#          Without that boundary they fold into one segment that the first
#          task's reviewer credits whole, scoring 1/1: the delinquent task is
#          hidden inside it ──
d=$(tmpdir)
mkdir -p "$d/marker-bound/subagents"
cat >"$d/marker-bound.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-08-09T09:00:00Z","message":{"content":"add the parser"}}
{"type":"assistant","timestamp":"2026-08-09T09:00:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"e1","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-08-09T09:00:10Z","message":{"model":"claude-opus-4-8","content":[{"type":"tool_use","id":"a1","name":"Agent","input":{}}]}}
{"type":"assistant","timestamp":"2026-08-09T09:00:30Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Parser added.\nCompliance Review: PASS"}]}}
{"type":"user","timestamp":"2026-08-09T09:01:00Z","message":{"content":"now add the writer too"}}
{"type":"assistant","timestamp":"2026-08-09T09:01:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"e2","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-08-09T09:01:20Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Writer added."}]}}
JSON
cat >"$d/marker-bound/subagents/agent-1.jsonl" <<'JSON'
{"type":"assistant","timestamp":"2026-08-09T09:00:20Z","message":{"content":[{"type":"text","text":"Nothing amiss.\nCompliance Review: PASS"}]}}
JSON
expected_bound="2/1"
actual_bound=$(python3 - "$SCAN" "$RUBRIC" "$d/marker-bound.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
rubric = json.load(open(sys.argv[2], encoding="utf-8"))
entry = next(r for r in rubric if r["id"] == "rule.compliance-review")
a, c, _ = m.score_post_gate(m.read_turns(sys.argv[3]), entry)
print("%d/%d" % (a, c))
PY
)
check "a Compliance Review verdict closes the segment: back-to-back tasks score 1 of 2, not 1 of 1" "$expected_bound" "$actual_bound"

# ── 70h · the closer must be RENDERED, not merely named. A turn quoting the
#          marker inside backticks while discussing the rule (23 of 438
#          assistant matches across the live roots do exactly this, skadi's
#          own sessions most of all) must not cut a task in two; nor may the
#          reminder hook's copy, which rides in on every USER prompt — 79 of
#          those stand in the live roots ──
expected_render="rendered:True|backticked:False|single:False|double:False|subagent-result-user-turn:False|skipped:True"
actual_render=$(python3 - "$SCAN" <<'PY'
import importlib.util as u, sys
sys.stdout.reconfigure(encoding="utf-8")
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
prose = [("rendered", "All mended.\nCompliance Review: PASS"),
         ("backticked", "The done report closes with a literal `Compliance Review: PASS` line."),
         ("single", "End the summary with 'Compliance Review: FAIL' when it fails."),
         ("double", 'Type "Compliance Review: PASS" only once earned.'),
         ("skipped", "Nothing to weigh.\nCompliance Review: SKIPPED (reason: docs only)")]
out = ["%s:%s" % (n, m._renders_verdict(t)) for n, t in prose]
# A subagent's report lands back in the parent as a USER turn, verdict
# unquoted — 53 such turns stand in the live roots. The reviewer closed its
# own task, not the parent's, so this must not cut the parent's segment.
# Unquoted deliberately: a quoted sample would be caught by the quote guard
# above and would never exercise the assistant-only test at all.
echoed = [{"type": "user", "text": "All findings mended, none outstanding.\nCompliance Review: PASS</result>"}]
out.insert(4, "subagent-result-user-turn:%s" % m._closes_task(echoed))
print("|".join(out))
PY
)
check "a quoted or reminder-injected marker never closes a task; a rendered PASS or SKIPPED does" "$expected_render" "$actual_render"

# ── 70i · SKIPPED belongs in the closer set. A waived task followed at once
#          by an unreviewed one: with SKIPPED closing the first, the waiver is
#          excluded and counted apart (applied 1 / skipped 1); without it the
#          two fold together and the waiver is re-billed as the second task's
#          miss ──
d=$(tmpdir)
cat >"$d/skipped-closer.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-08-10T09:00:00Z","message":{"content":"fix the typo in the readme"}}
{"type":"assistant","timestamp":"2026-08-10T09:00:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"e1","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-08-10T09:00:10Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Fixed.\nCompliance Review: SKIPPED (reason: a one-word doc fix touching no logic)"}]}}
{"type":"user","timestamp":"2026-08-10T09:01:00Z","message":{"content":"now rewrite the parser"}}
{"type":"assistant","timestamp":"2026-08-10T09:01:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"e2","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-08-10T09:01:20Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Rewritten."}]}}
JSON
expected_skipcloser="applied=1|complied=0|skipped=1"
actual_skipcloser=$(python3 - "$SCAN" "$RUBRIC" "$d/skipped-closer.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
rubric = json.load(open(sys.argv[2], encoding="utf-8"))
entry = next(r for r in rubric if r["id"] == "rule.compliance-review")
turns = m.read_turns(sys.argv[3])
a, c, _ = m.score_post_gate(turns, entry)
print("applied=%d|complied=%d|skipped=%d" % (a, c, len(list(m._waived_segments([turns], entry)))))
PY
)
check "SKIPPED closes a task too: the waiver stays excluded instead of becoming the next task's miss" "$expected_skipcloser" "$actual_skipcloser"

# ── 70j · a segment whose only write lands in the scratchpad owes no review:
#          a diagnostic script under the session's temp folder reaches no
#          diff, so no review could weigh it ──
d=$(tmpdir)
cat >"$d/scratch-only.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-08-10T12:00:00Z","message":{"content":"measure the pulse's precision"}}
{"type":"assistant","timestamp":"2026-08-10T12:00:05Z","message":{"content":[{"type":"text","text":"Writing a diagnostic."},{"type":"tool_use","id":"w1","name":"Write","input":{"file_path":"/private/tmp/claude-501/-Users-u-skadi/s1/scratchpad/diag.py","content":"print(1)"}}]}}
{"type":"assistant","timestamp":"2026-08-10T12:00:15Z","message":{"content":[{"type":"text","text":"Measured."}]}}
JSON
expected_scratch="0/0"
actual_scratch=$(python3 - "$SCAN" "$COMPLIANCE_ENTRY" "$d/scratch-only.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = json.load(open(sys.argv[2], encoding="utf-8"))
a, c, _ = m.score_post_gate(m.read_turns(sys.argv[3]), entry)
print("%d/%d" % (a, c))
PY
)
check "rule.compliance-review: a scratchpad-only write owes no review" "$expected_scratch" "$actual_scratch"

# ── 70k · a Henneth preview and an auto-memory note are scratch too, and a
#          Windows path, written with backslashes, reads as the same root ──
d=$(tmpdir)
cat >"$d/preview-memory.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-08-10T13:00:00Z","message":{"content":"sketch the plan and note it"}}
{"type":"assistant","timestamp":"2026-08-10T13:00:05Z","message":{"content":[{"type":"text","text":"Sketching."},{"type":"tool_use","id":"w1","name":"Write","input":{"file_path":"C:\\Users\\u\\.skadi\\henneth\\plan-x.html","content":"x"}}]}}
{"type":"assistant","timestamp":"2026-08-10T13:00:08Z","message":{"content":[{"type":"tool_use","id":"w2","name":"Write","input":{"file_path":"/Users/u/.claude-personal/projects/-Users-u-proj/memory/note.md","content":"x"}}]}}
{"type":"assistant","timestamp":"2026-08-10T13:00:15Z","message":{"content":[{"type":"text","text":"Sketched and noted."}]}}
JSON
expected_preview="0/0"
actual_preview=$(python3 - "$SCAN" "$COMPLIANCE_ENTRY" "$d/preview-memory.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = json.load(open(sys.argv[2], encoding="utf-8"))
a, c, _ = m.score_post_gate(m.read_turns(sys.argv[3]), entry)
print("%d/%d" % (a, c))
PY
)
check "rule.compliance-review: a Henneth preview (Windows path) and an auto-memory note owe no review" "$expected_preview" "$actual_preview"

# ── 70l · scratch beside a real edit still owes a review: one file of the
#          work is enough ──
d=$(tmpdir)
cat >"$d/scratch-and-repo.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-08-10T14:00:00Z","message":{"content":"fix the parser and keep a probe"}}
{"type":"assistant","timestamp":"2026-08-10T14:00:05Z","message":{"content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"w1","name":"Write","input":{"file_path":"/private/tmp/claude-501/x/scratchpad/probe.py","content":"x"}},{"type":"tool_use","id":"e1","name":"Edit","input":{"file_path":"/Users/u/proj/lib/parser.py","old_string":"a","new_string":"b"}}]}}
{"type":"assistant","timestamp":"2026-08-10T14:00:15Z","message":{"content":[{"type":"text","text":"Fixed."}]}}
JSON
expected_mixed="1/0"
actual_mixed=$(python3 - "$SCAN" "$COMPLIANCE_ENTRY" "$d/scratch-and-repo.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = json.load(open(sys.argv[2], encoding="utf-8"))
a, c, _ = m.score_post_gate(m.read_turns(sys.argv[3]), entry)
print("%d/%d" % (a, c))
PY
)
check "rule.compliance-review: scratch beside a repo edit still owes a review" "$expected_mixed" "$actual_mixed"

# ── 70m · a repo folder that happens to be named memory/ is the work, not
#          Claude's auto-memory — only <config root>/projects/<p>/memory/ is ──
d=$(tmpdir)
cat >"$d/repo-memory.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-08-10T15:00:00Z","message":{"content":"tune the pool allocator"}}
{"type":"assistant","timestamp":"2026-08-10T15:00:05Z","message":{"content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"e1","name":"Edit","input":{"file_path":"/Users/u/proj/src/memory/pool.c","old_string":"a","new_string":"b"}}]}}
{"type":"assistant","timestamp":"2026-08-10T15:00:15Z","message":{"content":[{"type":"text","text":"Tuned."}]}}
JSON
expected_repomem="1/0"
actual_repomem=$(python3 - "$SCAN" "$COMPLIANCE_ENTRY" "$d/repo-memory.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = json.load(open(sys.argv[2], encoding="utf-8"))
a, c, _ = m.score_post_gate(m.read_turns(sys.argv[3]), entry)
print("%d/%d" % (a, c))
PY
)
check "rule.compliance-review: a repo's own memory/ folder still owes a review" "$expected_repomem" "$actual_repomem"

# ── 71 · both rows wired into apply_rubric end to end with the live rubric —
#         real JSON, real kind dispatch, real segment fold, unmeasured surfaced ──
d=$(tmpdir)
cat >"$d/verify-live.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-08-13T09:00:00Z","message":{"content":"tidy the module"}}
{"type":"assistant","timestamp":"2026-08-13T09:00:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"e1","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-08-13T09:00:10Z","message":{"model":"claude-opus-4-8","content":[{"type":"tool_use","id":"a1","name":"Bash","input":{"command":"set -o pipefail; flutter analyze 2>&1 | tail -6"}}]}}
{"type":"user","timestamp":"2026-08-13T09:00:11Z","message":{"content":[{"type":"tool_result","tool_use_id":"a1","content":"No issues found!"}]}}
{"type":"assistant","timestamp":"2026-08-13T09:00:20Z","message":{"model":"claude-opus-4-8","content":[{"type":"tool_use","id":"p1","name":"Bash","input":{"command":"command -v golangci-lint"}}]}}
{"type":"user","timestamp":"2026-08-13T09:00:21Z","message":{"content":[{"type":"tool_result","tool_use_id":"p1","is_error":true,"content":"not found"}]}}
{"type":"assistant","timestamp":"2026-08-13T09:00:30Z","message":{"model":"claude-opus-4-8","content":[{"type":"tool_use","id":"t1","name":"Bash","input":{"command":"flutter test"}}]}}
{"type":"user","timestamp":"2026-08-13T09:00:31Z","message":{"content":[{"type":"tool_result","tool_use_id":"t1","is_error":true,"content":"1 failed"}]}}
{"type":"assistant","timestamp":"2026-08-13T09:00:40Z","message":{"model":"claude-opus-4-8","content":[{"type":"tool_use","id":"t2","name":"Bash","input":{"command":"flutter test 2>&1 | tail -3"}}]}}
{"type":"user","timestamp":"2026-08-13T09:00:41Z","message":{"content":[{"type":"tool_result","tool_use_id":"t2","content":"All tests passed!"}]}}
JSON
expected_verifylive="lint ok|1|1|100|unmeasured=0||test ok|1|0|0|unmeasured=1"
actual_verifylive=$(python3 - "$SCAN" "$RUBRIC" "$d/verify-live.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
rubric = json.load(open(sys.argv[2], encoding="utf-8"))
items, _, _ = m.apply_rubric([sys.argv[3]], rubric)
by_id = {i["id"]: i for i in items}
t, l = by_id["verify.test"], by_id["verify.lint"]
print("lint %s|%s|%s|%s|unmeasured=%s||test %s|%s|%s|%s|unmeasured=%s" % (
    l["status"], l["applied"], l["complied"], l["rate"], l["unmeasured"],
    t["status"], t["applied"], t["complied"], t["rate"], t["unmeasured"]))
PY
)
check "live rubric: pipefail'd lint counts clean, first test run counts red, its masked re-run only unmeasured" "$expected_verifylive" "$actual_verifylive"

# ── 72 · _default_roots() survives the Codex installer's blind text-render ──
# It must enumerate all six profile roots. It is built by formatting rather
# than written as literal "~/.claude*" strings, because
# hooks/install-codex.py blind-text-replaces any "~/.claude" substring in
# installed file content with the Codex root being installed — a literal
# list here silently collapsed to the codex three (doubled) on every Codex
# install. Two checks: the function still returns the right six roots, and
# the vulnerable literal has not crept back into the source text.
# The tildes below are literal — _default_roots() returns them unexpanded, and
# the whole point of this check is that they survive as-is.
# shellcheck disable=SC2088
expected_defaultroots="~/.claude:~/.claude-personal:~/.claude-work:~/.codex:~/.codex-personal:~/.codex-work"
actual_defaultroots=$(env -u PULSE_ROOTS python3 - "$SCAN" <<'PY'
import importlib.util as u, sys
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
print(":".join(m._default_roots()))
PY
)
check "_default_roots() enumerates all six profile roots" "$expected_defaultroots" "$actual_defaultroots"

expected_noliteral="0"
# shellcheck disable=SC2088
actual_noliteral=$(grep -c '~/\.claude' "$SCAN" || true)
check "no literal ~/.claude substring in pulse-scan.py's source (Codex install-render guard)" "$expected_noliteral" "$actual_noliteral"

# ── 73 · verify.lint learns `tsc`, anchored to a real invocation rather than
#         a bare word — a bare `\btsc\b` would read `grep -n tsc file` as a
#         run and score off grep's exit status, which could fabricate a pass,
#         the one direction these heuristics are careful never to take ──
expected_tscclassify="noemit:lint|npx:lint|pnpm:lint|chained:lint|mention:none|probe:none"
actual_tscclassify=$(python3 - "$SCAN" "$RUBRIC" <<'PY'
import importlib.util as u, sys, json, re
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
rubric = json.load(open(sys.argv[2], encoding="utf-8"))
pats = {r["id"].split(".")[1]: re.compile(r["match"])
        for r in rubric if r["kind"] == "verify"}
cases = [("noemit", "tsc --noEmit"), ("npx", "npx tsc"), ("pnpm", "pnpm tsc"),
         ("chained", "cd web && tsc --noEmit"),
         ("mention", "grep -n tsc file"), ("probe", "command -v tsc")]
out = []
for name, cmd in cases:
    hit = "none"
    for row, rx in pats.items():
        if m._check_match(cmd, rx):
            hit = row
    out.append("%s:%s" % (name, hit))
print("|".join(out))
PY
)
check "verify.lint: tsc matches a real invocation, not a mention or a probe" "$expected_tscclassify" "$actual_tscclassify"

# ── 74 · a hook's own *.test.sh is a test run, not a lint run — the bare word
#         `eslint` inside `eslint-check.test.sh` (added by 7b6ff35, the same
#         commit that unburdened the per-edit Dart/web hooks) would otherwise
#         register skadi's own hook test as a lint pass. verify.lint's
#         `exclude` drops it; verify.test has no such exclude and still
#         counts it, correctly, as the test run it is ──
d=$(tmpdir)
cat >"$d/verify-exclude.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-08-13T09:00:00Z","message":{"content":"run the hook tests"}}
{"type":"assistant","timestamp":"2026-08-13T09:00:05Z","message":{"model":"claude-opus-4-8","content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"e1","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-08-13T09:00:10Z","message":{"model":"claude-opus-4-8","content":[{"type":"tool_use","id":"a1","name":"Bash","input":{"command":"./hooks/eslint-check.test.sh"}}]}}
{"type":"user","timestamp":"2026-08-13T09:00:11Z","message":{"content":[{"type":"tool_result","tool_use_id":"a1","content":"12 passed"}]}}
JSON
expected_excludelive="lint 0/0|test 1/1"
actual_excludelive=$(python3 - "$SCAN" "$RUBRIC" "$d/verify-exclude.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
rubric = json.load(open(sys.argv[2], encoding="utf-8"))
items, _, _ = m.apply_rubric([sys.argv[3]], rubric)
by_id = {i["id"]: i for i in items}
t, l = by_id["verify.test"], by_id["verify.lint"]
print("lint %s/%s|test %s/%s" % (l["applied"], l["complied"], t["applied"], t["complied"]))
PY
)
check "verify.lint excludes a hook's own *.test.sh; verify.test still counts it" "$expected_excludelive" "$actual_excludelive"

expected_excludenotlint="1"
actual_excludenotlint=$(python3 - "$SCAN" "$RUBRIC" <<'PY'
import importlib.util as u, sys, json, re
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
rubric = json.load(open(sys.argv[2], encoding="utf-8"))
entry = next(r for r in rubric if r["id"] == "verify.lint")
match_re = re.compile(entry["match"])
exclude_re = re.compile(entry["exclude"])
# hooks/lint.sh itself is not a *.test.sh — the exclusion must not catch it
print("1" if m._check_match("./hooks/lint.sh", match_re, exclude_re) else "0")
PY
)
check "verify.lint's exclude does not catch the repo's own lint.sh gate" "$expected_excludenotlint" "$actual_excludenotlint"

# ── 75 · gateSeries sorts its dates before building points — the polyline draws
#         them in this same order, so an unsorted list zigzags across the chart
#         instead of tracing a left-to-right trend. byDate's own key order is
#         scan order, not date order, so gateSeries must not trust it as given ──
if command -v node >/dev/null 2>&1; then
  gsjs="$ROOT/gateseries.js"
  python3 - "$SCAN" "$gsjs" <<'PY'
import importlib.util as u, sys, re
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
page = m._PAGE
daymin_fn = re.search(r"const DAY_MIN_N = \d+;", page).group(0)
models_fn = re.search(r"function gateModels\(.*?\n\}", page, re.S).group(0)
series_fn = re.search(r"function gateSeries\(.*?\n\}", page, re.S).group(0)
harness = """
const modelLabel = (m) => m;     // stub — label text plays no part in point order
const MODEL_LABELS = {};
const GATE_HUES = ["h1", "h2", "h3"];
const GATE_OTHER = "ho";
const GATE_INK = "ink";
// Insertion order deliberately out of date order, matching how byDate is
// actually built (scan order, not date order). applied:2 clears DAY_MIN_N so
// this test still measures date order, not the floor test 81 covers.
const item = { byDate: {
  "2026-08-30": { applied: 2, complied: 2, rate: 100 },
  "2026-08-02": { applied: 2, complied: 0, rate: 0 },
  "2026-08-15": { applied: 2, complied: 2, rate: 100 },
} };
const overall = gateSeries(item).find(s => s.model === null);
console.log(overall.points.map(p => p.date).join(","));
"""
open(sys.argv[2], "w", encoding="utf-8").write(daymin_fn + "\n" + models_fn + "\n" + series_fn + "\n" + harness)
PY
  expected_gateseries="2026-08-02,2026-08-15,2026-08-30"
  actual_gateseries=$(node "$gsjs")
  check "gateSeries sorts points by date, not by byDate's insertion order" "$expected_gateseries" "$actual_gateseries"
else
  echo "  skip · gateSeries date order — node absent, JS not exercised"
fi

# ── 76 · _bump_cuts tallies the three pairwise cells (modelEffort, modelDate,
#         effortDate) alongside the three singles, from the same instance at
#         the same tally — and a pair drops cleanly when either of its two
#         keys is None, the same way a single None key is dropped today. The
#         size single tallies only the instances handed a size, and composes
#         no pair ──
expected_paircuts="model:A=4/3 effort:E=4/3 date:D=4/3 modelEffort:A,E=3/2 modelDate:A,D=3/2 effortDate:E,D=3/2 size:medium=2/1"
actual_paircuts=$(python3 - "$SCAN" <<'PY'
import importlib.util as u, sys
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
cuts = m._new_cuts()
assert set(cuts) == {"model", "effort", "date", "size", "modelEffort", "modelDate", "effortDate"}, cuts
m._bump_cuts(cuts, "A", "E", "D", True, "medium")
m._bump_cuts(cuts, "A", "E", "D", False, "medium")
m._bump_cuts(cuts, None, "E", "D", True)     # no model — model/modelEffort/modelDate drop it; no size — size drops it
m._bump_cuts(cuts, "A", "E", None, True)     # no date — date/modelDate/effortDate drop it
m._bump_cuts(cuts, "A", None, "D", True)     # no effort — effort/modelEffort/effortDate drop it
def cell(bucket, key):
    c = bucket[key]
    return "%d/%d" % (c["applied"], c["complied"])
assert set(cuts["size"]) == {"medium"}, cuts["size"]
print("model:A=%s effort:E=%s date:D=%s modelEffort:A,E=%s modelDate:A,D=%s effortDate:E,D=%s size:medium=%s" % (
    cell(cuts["model"], "A"), cell(cuts["effort"], "E"), cell(cuts["date"], "D"),
    cell(cuts["modelEffort"], ("A", "E")), cell(cuts["modelDate"], ("A", "D")),
    cell(cuts["effortDate"], ("E", "D")), cell(cuts["size"], "medium")))
PY
)
check "_bump_cuts tallies the three pairwise cells beside the singles, dropping a pair on either None key; size tallies alone" "$expected_paircuts" "$actual_paircuts"

# ── 77 · the three pairwise cells reach an apply_rubric item's JSON payload,
#         nested by outer key then inner — not flattened into a "model|effort"
#         string a tuple dict key could never survive json.dumps as ──
d=$(tmpdir)
cat >"$d/s.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-08-20T10:00:00Z","message":{"content":"<command-name>/glorfindel</command-name>"}}
{"type":"assistant","timestamp":"2026-08-20T10:00:05Z","effort":"max","message":{"model":"claude-opus-5","content":[{"type":"text","text":"Glorfindel — STIRRED."}]}}
{"type":"user","timestamp":"2026-08-20T10:01:00Z","message":{"content":"<command-name>/glorfindel</command-name>"}}
{"type":"assistant","timestamp":"2026-08-20T10:01:05Z","effort":"low","message":{"model":"claude-opus-5","content":[{"type":"text","text":"still working"}]}}
{"type":"user","timestamp":"2026-08-21T10:00:00Z","message":{"content":"<command-name>/glorfindel</command-name>"}}
{"type":"assistant","timestamp":"2026-08-21T10:00:05Z","effort":"max","message":{"model":"claude-sonnet-5","content":[{"type":"text","text":"Glorfindel — STIRRED."}]}}
JSON
expected_pairjson="modelEffort:opus-max=1/1,opus-low=1/0,sonnet-max=1/1 modelDate:opus-20=2/1,sonnet-21=1/1 effortDate:max-20=1/1,low-20=1/0,max-21=1/1"
actual_pairjson=$(python3 - "$SCAN" "$FIXTURE_RUBRIC" "$d/s.jsonl" <<'PY'
import importlib.util as u, sys, json
sys.stdout.reconfigure(encoding="utf-8")
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
rubric = json.load(open(sys.argv[2], encoding="utf-8"))
items, _, _ = m.apply_rubric([sys.argv[3]], rubric)
json.dumps(items)  # the whole payload must survive real json.dumps — a tuple
                   # key anywhere in it would TypeError right here
item = next(i for i in items if i["id"] == "workflow.glorfindel")
def cell(nested, outer, inner):
    c = nested[outer][inner]
    return "%d/%d" % (c["applied"], c["complied"])
me, md, ed = item["byModelEffort"], item["byModelDate"], item["byEffortDate"]
print("modelEffort:opus-max=%s,opus-low=%s,sonnet-max=%s modelDate:opus-20=%s,sonnet-21=%s effortDate:max-20=%s,low-20=%s,max-21=%s" % (
    cell(me, "claude-opus-5", "max"), cell(me, "claude-opus-5", "low"), cell(me, "claude-sonnet-5", "max"),
    cell(md, "claude-opus-5", "2026-08-20"), cell(md, "claude-sonnet-5", "2026-08-21"),
    cell(ed, "max", "2026-08-20"), cell(ed, "low", "2026-08-20"), cell(ed, "max", "2026-08-21")))
PY
)
check "apply_rubric's item carries byModelEffort/byModelDate/byEffortDate, nested and json-safe" "$expected_pairjson" "$actual_pairjson"

# ── 78 · applyModelEffort applies the same thin floor as applyCut, on a cell
#         nested by model then effort rather than a single flat key ──
if command -v node >/dev/null 2>&1; then
  mejs="$ROOT/applymodeleffort.js"
  python3 - "$SCAN" "$mejs" <<'PY'
import importlib.util as u, sys, re
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
page = m._PAGE
thin = re.search(r"const THIN_N = \d+;", page).group(0)
fn = re.search(r"function applyModelEffort\(items, model, effort\) \{.*?\n\}", page, re.S).group(0)
floor = int(re.search(r"\d+", thin).group(0))
harness = """
const item = (n) => ({ id: "x", status: "ok",
  byModelEffort: { A: { E: { applied: n, complied: n, rate: 100 } } } });
const one = (n) => applyModelEffort([item(n)], "A", "E")[0];
const gone = applyModelEffort([item(99)], "A", "F")[0];
const under = one(%d), at = one(%d);
console.log("under:" + under.status + "/" + under.rate
  + "|at:" + at.status + "/" + at.rate
  + "|missing:" + gone.status);
""" % (floor - 1, floor)
open(sys.argv[2], "w", encoding="utf-8").write(thin + "\n" + fn + "\n" + harness)
PY
  expected_methin="under:thin/null|at:ok/100|missing:no-data"
  actual_methin=$(node "$mejs")
  check "applyModelEffort applies the thin floor on a nested cell" "$expected_methin" "$actual_methin"
else
  echo "  skip · applyModelEffort thin floor — node absent, JS not exercised"
fi

# ── 79 · applySelection composes a pairwise cell when two selectors are
#         active, and still reads a single cut when only one is — the whole
#         dispatch lifted and run, not restated in Python ──
if command -v node >/dev/null 2>&1; then
  seljs="$ROOT/applyselection.js"
  python3 - "$SCAN" "$seljs" <<'PY'
import importlib.util as u, sys, re
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
page = m._PAGE
parts = [re.search(r"const THIN_N = \d+;", page).group(0),
         re.search(r"const MS_PER_DAY = \d+;", page).group(0)]
for fn in ("applyCut", "applyModel", "applyEffort", "applyModelEffort", "windowCutoff",
           "foldSpan", "windowClassify", "applyWindow", "applyModelWindow",
           "applyEffortWindow", "applySelection"):
    parts.append(re.search(r"function %s\(.*?\n\}" % fn, page, re.S).group(0))
harness = """
const today = new Date().toISOString().slice(0, 10);
const item = {
  id: "x", status: "ok",
  byModel: { A: { applied: 50, complied: 40, rate: 80 } },
  byEffort: { E: { applied: 50, complied: 30, rate: 60 } },
  byDate: { [today]: { applied: 50, complied: 35, rate: 70 } },
  byModelEffort: { A: { E: { applied: 20, complied: 19, rate: 95 } } },
  byModelDate: { A: { [today]: { applied: 20, complied: 11, rate: 55 } } },
  byEffortDate: { E: { [today]: { applied: 20, complied: 13, rate: 65 } } },
};
const at = (model, effort, days) => applySelection([item], model, effort, days)[0];
console.log("modelOnly:" + at("A", "Overall", "All").rate);
console.log("effortOnly:" + at("Overall", "E", "All").rate);
console.log("windowOnly:" + at("Overall", "Overall", "7").rate);
console.log("modelEffort:" + at("A", "E", "All").rate);
console.log("modelWindow:" + at("A", "Overall", "7").rate);
console.log("effortWindow:" + at("Overall", "E", "7").rate);
"""
open(sys.argv[2], "w", encoding="utf-8").write("\n".join(parts) + "\n" + harness)
PY
  out=$(node "$seljs")
  g() { printf '%s\n' "$out" | grep "^$1:" | cut -d: -f2-; }
  check "applySelection reads the plain model cut alone" "80" "$(g modelOnly)"
  check "applySelection reads the plain effort cut alone" "60" "$(g effortOnly)"
  check "applySelection reads the plain window cut alone" "70" "$(g windowOnly)"
  check "applySelection composes model+effort into the pairwise cell, not either single" "95" "$(g modelEffort)"
  check "applySelection composes model+window into the pairwise cell, not either single" "55" "$(g modelWindow)"
  check "applySelection composes effort+window into the pairwise cell, not either single" "65" "$(g effortWindow)"
else
  echo "  skip · applySelection composition — node absent, JS not exercised"
fi

# ── 80 · the click handlers compose a second selector with the first, and
#         collapse a third click back to itself — the actual sequence a
#         reader's clicks produce, not just the source text that implies it ──
if command -v node >/dev/null 2>&1; then
  clickjs="$ROOT/clickcompose.js"
  python3 - "$SCAN" "$clickjs" <<'PY'
import importlib.util as u, sys, re
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
page = m._PAGE
lets = "\n".join(re.findall(r"let current\w+ = .*?;", page))
handlers = []
for chip in ("modelchips", "effortchips", "windowchips"):
    handlers.append(re.search(
        r'document\.getElementById\("%s"\)\.addEventListener\("click", \(e\) => \{.*?\n\}\);' % chip,
        page, re.S).group(0))
harness = """
const calls = [];
function render(tab, model, effort, days) {
  currentTab = tab; currentModel = model; currentEffort = effort; currentWindow = days;
  calls.push([model, effort, days].join(","));
}
const handlerMap = {};
const document = { getElementById: (id) => ({ addEventListener: (t, cb) => { handlerMap[id] = cb; } }) };
"""
click_fn = """
function click(id, dataset) { handlerMap[id]({ target: { closest: () => ({ dataset }) } }); }
click("modelchips", { model: "A" });
click("windowchips", { window: "7" });
click("effortchips", { effort: "E" });
console.log(calls.join("|"));
"""
open(sys.argv[2], "w", encoding="utf-8").write(
    lets + "\n" + harness + "\n".join(handlers) + "\n" + click_fn)
PY
  expected_clicks="A,Overall,All|A,Overall,7|Overall,E,All"
  actual_clicks=$(node "$clickjs")
  check "a second click composes with the first; a third collapses the pair back to itself" "$expected_clicks" "$actual_clicks"
else
  echo "  skip · click compose/reset sequence — node absent, JS not exercised"
fi

# ── 81 · gateSeries drops a day below DAY_MIN_N from the plotted line — a
#         single failing or passing case can't establish a rate — but still
#         folds its applied/complied into the series' legend total, so the
#         window's real count is never understated by the trim ──
if command -v node >/dev/null 2>&1; then
  daymjs="$ROOT/gateseries-daymin.js"
  python3 - "$SCAN" "$daymjs" <<'PY'
import importlib.util as u, sys, re
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
page = m._PAGE
daymin_fn = re.search(r"const DAY_MIN_N = \d+;", page).group(0)
models_fn = re.search(r"function gateModels\(.*?\n\}", page, re.S).group(0)
series_fn = re.search(r"function gateSeries\(.*?\n\}", page, re.S).group(0)
harness = """
const modelLabel = (m) => m;
const MODEL_LABELS = {};
const GATE_HUES = ["h1", "h2", "h3"];
const GATE_OTHER = "ho";
const GATE_INK = "ink";
// One thin day (applied:1, below DAY_MIN_N) beside one well-sampled day.
const item = { byDate: {
  "2026-08-02": { applied: 1, complied: 0, rate: 0 },
  "2026-08-15": { applied: 5, complied: 3, rate: 60 },
} };
const overall = gateSeries(item).find(s => s.model === null);
console.log(overall.points.map(p => p.date).join(",") + "|" + overall.applied + "/" + overall.complied);
"""
open(sys.argv[2], "w", encoding="utf-8").write(daymin_fn + "\n" + models_fn + "\n" + series_fn + "\n" + harness)
PY
  expected_daymin="2026-08-15|6/3"
  actual_daymin=$(node "$daymjs")
  check "gateSeries drops a thin day from the line but keeps it in the legend total" "$expected_daymin" "$actual_daymin"
else
  echo "  skip · gateSeries DAY_MIN_N floor — node absent, JS not exercised"
fi

# ── · a reviewer's verdict delivered through SubagentHandback is read ──
# Since 2026-09-15 a subagent files its report as a SubagentHandback tool call,
# leaving its own assistant text empty. _agent_verdict read prose only, so every
# such reviewer looked silent — 342 transcripts, 130 of them carrying the marker.
d=$(tmpdir)
cat >"$d/handback.jsonl" <<'JSON'
{"type":"assistant","timestamp":"2026-10-13T06:05:14Z","message":{"content":[{"type":"tool_use","id":"t1","name":"SubagentHandback","input":{"message":"Verdict: sound.\n\nCompliance Review: PASS"}}]}}
JSON
cat >"$d/handback-bare.jsonl" <<'JSON'
{"type":"assistant","timestamp":"2026-10-13T06:05:14Z","message":{"content":[{"type":"tool_use","id":"t1","name":"SubagentHandback","input":{"message":"Verdict: sound, no marker written."}}]}}
JSON
expected_handback="Compliance Review: PASS@2026-10-13T06:05:14Z|none"
actual_handback=$(python3 - "$SCAN" "$d/handback.jsonl" "$d/handback-bare.jsonl" <<'PY'
import importlib.util as u, re, sys
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
marker = re.compile(r"Compliance Review[:：]\s*(PASS|FAIL)")
found = m._agent_verdict(m.read_turns(sys.argv[2]), marker, "2026-07-16")
bare = m._agent_verdict(m.read_turns(sys.argv[3]), marker, "2026-07-16")
print("%s|%s" % ("%s@%s" % (found["text"], found["ts"]) if found else "none", "none" if bare is None else bare["text"]))
PY
)
check "a SubagentHandback report carries the verdict; one without the marker reads none" "$expected_handback" "$actual_handback"

# ── 82 · a segment takes the size of the nearest gauge standing before it:
#         the run before (medium), none past an earlier mutation (ungauged), its
#         own run before the first edit (minimum), two read-only runs back (heavy),
#         and inside the previous mutating run itself, where the later of two
#         gauges is the one that stands (minimum) ──
d=$(tmpdir)
cat >"$d/sizes.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-20T10:00:00Z","message":{"content":"add a retry to the fetch"}}
{"type":"assistant","timestamp":"2026-07-20T10:00:05Z","message":{"content":[{"type":"text","text":"Size ▰▰▱ medium — two files\nAcceptance:\n- retries once"}]}}
{"type":"user","timestamp":"2026-07-20T10:01:00Z","message":{"content":"go"}}
{"type":"assistant","timestamp":"2026-07-20T10:01:05Z","message":{"content":[{"type":"text","text":"On it."},{"type":"tool_use","id":"t1","name":"Edit","input":{"file_path":"/repo/fetch.py"}}]}}
{"type":"assistant","timestamp":"2026-07-20T10:01:30Z","message":{"content":[{"type":"text","text":"Done.\nCompliance Review: PASS"}]}}
{"type":"user","timestamp":"2026-07-20T10:02:00Z","message":{"content":"also rename the helper"}}
{"type":"assistant","timestamp":"2026-07-20T10:02:05Z","message":{"content":[{"type":"text","text":"Renaming."},{"type":"tool_use","id":"t2","name":"Edit","input":{"file_path":"/repo/fetch.py"}}]}}
{"type":"user","timestamp":"2026-07-20T10:03:00Z","message":{"content":"what did that touch?"}}
{"type":"assistant","timestamp":"2026-07-20T10:03:05Z","message":{"content":[{"type":"text","text":"One function."}]}}
{"type":"user","timestamp":"2026-07-20T10:04:00Z","message":{"content":"fix the typo in the banner"}}
{"type":"assistant","timestamp":"2026-07-20T10:04:05Z","message":{"content":[{"type":"text","text":"Size ▰▱▱ minimum — one string"}]}}
{"type":"assistant","timestamp":"2026-07-20T10:04:10Z","message":{"content":[{"type":"tool_use","id":"t3","name":"Edit","input":{"file_path":"/repo/banner.py"}}]}}
{"type":"user","timestamp":"2026-07-20T10:05:00Z","message":{"content":"now rework the cache layer"}}
{"type":"assistant","timestamp":"2026-07-20T10:05:05Z","message":{"content":[{"type":"text","text":"Size ▰▰▰ heavy — six modules"}]}}
{"type":"user","timestamp":"2026-07-20T10:06:00Z","message":{"content":"why heavy?"}}
{"type":"assistant","timestamp":"2026-07-20T10:06:05Z","message":{"content":[{"type":"text","text":"It reaches every reader."}]}}
{"type":"user","timestamp":"2026-07-20T10:07:00Z","message":{"content":"fine, go"}}
{"type":"assistant","timestamp":"2026-07-20T10:07:05Z","message":{"content":[{"type":"tool_use","id":"t4","name":"Edit","input":{"file_path":"/repo/cache.py"}}]}}
{"type":"assistant","timestamp":"2026-07-20T10:07:30Z","message":{"content":[{"type":"text","text":"Done.\nCompliance Review: PASS\nTwo roads from here:\nSize ▰▰▰ heavy — the first idea\nSize ▰▱▱ minimum — the second, smaller one"}]}}
{"type":"user","timestamp":"2026-07-20T10:08:00Z","message":{"content":"do the second"}}
{"type":"assistant","timestamp":"2026-07-20T10:08:05Z","message":{"content":[{"type":"tool_use","id":"t5","name":"Edit","input":{"file_path":"/repo/cache.py"}}]}}
JSON
expected_opening="medium/ungauged/minimum/heavy/minimum"
actual_opening=$(python3 - "$SCAN" "$d/sizes.jsonl" <<'PY'
import importlib.util as u, sys
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
turns = m.read_turns(sys.argv[2])
print("/".join(size for _, size in m._sized_segments(m._prompt_runs(turns, ""))))
PY
)
check "a segment takes the size of the nearest gauge before it, or reads ungauged" "$expected_opening" "$actual_opening"

# ── 83 · the post-gate scorer tallies each segment against its size: the one
#         reviewed segment is the medium one, the four silent ones keep theirs ──
reviewer "$d/sizes.jsonl" "2026-07-20T10:01:20Z"
expected_sizecut="heavy:0/1 medium:1/1 minimum:0/2 ungauged:0/1"
actual_sizecut=$(python3 - "$SCAN" "$COMPLIANCE_ENTRY" "$d/sizes.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = json.load(open(sys.argv[2], encoding="utf-8"))
_, _, cuts = m.score_post_gate(m.read_turns(sys.argv[3]), entry)
print(" ".join("%s:%d/%d" % (size, c["complied"], c["applied"]) for size, c in sorted(cuts["size"].items())))
PY
)
check "post-gate scorer cuts its segments by the size that opened them" "$expected_sizecut" "$actual_sizecut"

# ── 84 · bySize reaches the row's JSON through the engine, and the page is
#         handed the size order and the function that draws the line. The three
#         lines' call sites are pinned too: the page has no DOM harness, so a
#         dropped call or a constant chip flag would otherwise pass unseen ──
pulse=$(tmpdir); board=$(tmpdir); hen=$(tmpdir)
mkdir -p "$d/root/projects/p"
cp "$d/sizes.jsonl" "$d/root/projects/p/sizes.jsonl"
cp -R "$d/sizes" "$d/root/projects/p/sizes"
SIZE_RUBRIC="$d/size-rubric.json"
cat >"$SIZE_RUBRIC" <<'JSON'
[{"id": "rule.compliance-review", "label": "Review done", "kind": "post-gate", "tier": "heuristic",
  "applies": "", "complied": "Compliance Review[:：]\\s*(PASS|FAIL)",
  "skipped": "Compliance Review[:：]\\s*SKIPPED", "since": "2026-07-16",
  "denom": "segments", "criterion": "stub"}]
JSON
PULSE_ROOTS="$d/root" PULSE_DIR="$pulse" BOARD_DIR="$board" HENNETH_DIR="$hen" PULSE_RUBRIC="$SIZE_RUBRIC" python3 "$SCAN" >/dev/null 2>&1
expected_sizejson="medium=100 ungauged=0 heavy=0 minimum=0|yes|yes|yes"
actual_sizejson=$(python3 - "$board/pulse.json" "$hen/adherence-pulse.html" <<'PY'
import json, sys
snap = json.load(open(sys.argv[1], encoding="utf-8"))
cut = snap["items"][0].get("bySize", {})
page = open(sys.argv[2], encoding="utf-8").read()
wired = ("sizeLine(i, mSel || eSel || wSel)", "reasonsLine(i)",
         'document.getElementById("weight").textContent = weightLine()')
print("%s|%s|%s|%s" % (
    " ".join("%s=%s" % (size, cut.get(size, {}).get("rate")) for size in ("medium", "ungauged", "heavy", "minimum")),
    "yes" if '"sizes": ["minimum", "medium", "heavy", "ungauged"], "ungauged": "ungauged"' in page else "no",
    "yes" if "function sizeLine(" in page else "no",
    "yes" if all(call in page for call in wired) else "no"))
PY
)
check "bySize reaches the row's JSON; the page carries the size order, sizeLine, and the three call sites" "$expected_sizejson" "$actual_sizejson"

# ── 85 · sizeLine draws every size side by side in the page's own order: a
#         cell under the thin floor prints its counts without a rate, an active
#         chip is named in the label, both locales read true, and a row with no
#         gauged cell draws nothing — no cell at all, or "no gauge" alone, which
#         leaves nothing to compare. Lifted out of the page and run, as 14b does ──
if command -v node >/dev/null 2>&1; then
  sizejs="$ROOT/sizeline.js"
  python3 - "$SCAN" "$sizejs" <<'PY'
import importlib.util as u, sys, re
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
page = m._PAGE
thin = re.search(r"const THIN_N = \d+;", page).group(0)
strings = re.search(r"const STRINGS = \{.*?\n\};", page, re.S).group(0)
fn = re.search(r"function sizeLine\(item, cutActive\) \{.*?\n\}", page, re.S).group(0)
setup = """
let currentLang = "en";
const S = () => STRINGS[currentLang];
const esc = (s) => String(s);
const DATA = { sizes: ["minimum", "medium", "heavy", "ungauged"], ungauged: "ungauged" };
"""
harness = """
const item = { bySize: {
  ungauged: { applied: 130, complied: 84, rate: 65 },
  heavy: { applied: 5, complied: 3, rate: 60 },
  minimum: { applied: 1076, complied: 968, rate: 90 } } };
console.log(sizeLine(item, false));
console.log(sizeLine(item, true));
currentLang = "zh";
console.log(sizeLine(item, true));
const ungaugedOnly = { bySize: { ungauged: { applied: 12, complied: 12, rate: 100 } },
                       waivers: { bySize: { ungauged: 3 } } };
console.log("[" + sizeLine({ bySize: {} }, false) + "][" + sizeLine({}, false) + "][" + sizeLine(ungaugedOnly, false) + "]");
"""
open(sys.argv[2], "w", encoding="utf-8").write("\n".join([thin, strings, setup, fn, harness]))
PY
  expected_sizeline='<p class="gnote">By size — minimum 90% (968/1076) · heavy thin (3/5) · no gauge 65% (84/130)</p>
<p class="gnote">By size, whole scan — minimum 90% (968/1076) · heavy thin (3/5) · no gauge 65% (84/130)</p>
<p class="gnote">依規模（整段掃描）— minimum 90%（968/1076）· heavy 樣本過少（3/5）· 無量表 65%（84/130）</p>
[][][]'
  actual_sizeline=$(node "$sizejs")
  check "sizeLine orders the cells, floors a thin one, names an active chip, in both locales" "$expected_sizeline" "$actual_sizeline"
else
  echo "  skip · sizeLine — node absent, JS not exercised"
fi

# ── 86 · plan.accepted cuts by the gauge's own tier: every gate bears one, so
#         there is no ungauged cell, and an abandoned gate joins no size as it
#         joins no rate ──
d=$(tmpdir)
cat >"$d/psize.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-22T09:00:00Z","message":{"content":"speed up the installer"}}
{"type":"assistant","timestamp":"2026-07-22T09:00:05Z","message":{"content":[{"type":"text","text":"Size ▰▰▱ medium — several files\nAcceptance:\n- faster"}]}}
{"type":"user","timestamp":"2026-07-22T09:01:00Z","message":{"content":"go"}}
{"type":"assistant","timestamp":"2026-07-22T09:01:05Z","message":{"content":[{"type":"text","text":"Done."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
{"type":"user","timestamp":"2026-07-22T09:10:00Z","message":{"content":"now the docs"}}
{"type":"assistant","timestamp":"2026-07-22T09:10:05Z","message":{"content":[{"type":"text","text":"Size ▰▱▱ minimum — one file\nAcceptance:\n- reads true"}]}}
{"type":"user","timestamp":"2026-07-22T09:11:00Z","message":{"content":"no, only touch install.sh"}}
{"type":"assistant","timestamp":"2026-07-22T09:11:05Z","message":{"content":[{"type":"text","text":"Narrowing."},{"type":"tool_use","id":"t2","name":"Edit","input":{}}]}}
{"type":"user","timestamp":"2026-07-22T09:20:00Z","message":{"content":"mend the path comparison"}}
{"type":"assistant","timestamp":"2026-07-22T09:20:05Z","message":{"content":[{"type":"text","text":"Size ▰▱▱ minimum — one comparison\nAcceptance:\n- stub stays"}]}}
{"type":"user","timestamp":"2026-07-22T09:25:00Z","message":{"content":"<command-name>/install</command-name>"}}
JSON
mkdir -p "$d/pulse"
echo '{"psize:1":"accepted","psize:5":"altered","psize:9":"abandoned"}' >"$d/pulse/verdicts.json"
expected_plansize="medium,minimum,minimum|medium:1/1 minimum:0/1"
actual_plansize=$(PULSE_DIR="$d/pulse" python3 - "$SCAN" "$RUBRIC" "$d/psize.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
rubric = {r["id"]: r for r in json.load(open(sys.argv[2], encoding="utf-8"))}
turns = m.read_turns(sys.argv[3])
_, _, cuts = m.score_plan_gate(turns, rubric["plan.accepted"])
print("%s|%s" % (",".join(site["size"] for site in m._gate_sites(turns)),
                 " ".join("%s:%d/%d" % (size, c["complied"], c["applied"]) for size, c in sorted(cuts["size"].items()))))
PY
)
check "plan.accepted cuts by the gauge's own tier; an abandoned gate joins no size" "$expected_plansize" "$actual_plansize"

# ── 87 · verify cuts a segment's first-run verdict by the size that opened it ──
d=$(tmpdir)
cat >"$d/vsize.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-08-13T09:00:00Z","message":{"content":"tighten the parser"}}
{"type":"assistant","timestamp":"2026-08-13T09:00:05Z","message":{"content":[{"type":"text","text":"Size ▰▰▱ medium — parser and tests"}]}}
{"type":"user","timestamp":"2026-08-13T09:01:00Z","message":{"content":"go"}}
{"type":"assistant","timestamp":"2026-08-13T09:01:05Z","message":{"content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"e1","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-08-13T09:01:10Z","message":{"content":[{"type":"tool_use","id":"t1","name":"Bash","input":{"command":"pytest -q"}}]}}
{"type":"user","timestamp":"2026-08-13T09:01:11Z","message":{"content":[{"type":"tool_result","tool_use_id":"t1","is_error":true,"content":"1 failed"}]}}
{"type":"user","timestamp":"2026-08-13T09:05:00Z","message":{"content":"what does it do?"}}
{"type":"assistant","timestamp":"2026-08-13T09:05:05Z","message":{"content":[{"type":"text","text":"It parses."}]}}
{"type":"user","timestamp":"2026-08-13T09:10:00Z","message":{"content":"now the writer"}}
{"type":"assistant","timestamp":"2026-08-13T09:10:05Z","message":{"content":[{"type":"text","text":"Editing."},{"type":"tool_use","id":"e2","name":"Edit","input":{}}]}}
{"type":"assistant","timestamp":"2026-08-13T09:10:10Z","message":{"content":[{"type":"tool_use","id":"t2","name":"Bash","input":{"command":"pytest -q"}}]}}
{"type":"user","timestamp":"2026-08-13T09:10:11Z","message":{"content":[{"type":"tool_result","tool_use_id":"t2","content":"5 passed"}]}}
JSON
expected_verifysize="medium:0/1 ungauged:1/1"
actual_verifysize=$(python3 - "$SCAN" "$RUBRIC" "$d/vsize.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = next(r for r in json.load(open(sys.argv[2], encoding="utf-8")) if r["id"] == "verify.test")
_, _, cuts = m.score_verify(m.read_turns(sys.argv[3]), entry)
print(" ".join("%s:%d/%d" % (size, c["complied"], c["applied"]) for size, c in sorted(cuts["size"].items())))
PY
)
check "verify cuts a segment's first-run verdict by the size that opened it" "$expected_verifysize" "$actual_verifysize"

# ── 88 · bug-gate files each completion under the size that opened it: the
#         gate-proposed one is medium, the one a later PASS marked is ungauged,
#         and only the first has a later segment to be judged by ──
d=$(tmpdir)
cat >"$d/bsize.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-25T09:00:00Z","message":{"content":"add feature X"}}
{"type":"assistant","timestamp":"2026-07-25T09:00:05Z","message":{"content":[{"type":"text","text":"Size ▰▰▱ medium — feature X\nAcceptance:\n- X works"}]}}
{"type":"user","timestamp":"2026-07-25T09:01:00Z","message":{"content":"go"}}
{"type":"assistant","timestamp":"2026-07-25T09:01:05Z","message":{"content":[{"type":"text","text":"Done X."},{"type":"tool_use","id":"t1","name":"Edit","input":{}}]}}
{"type":"user","timestamp":"2026-07-25T09:02:00Z","message":{"content":"thanks"}}
{"type":"assistant","timestamp":"2026-07-25T09:02:05Z","message":{"content":[{"type":"text","text":"You are welcome."}]}}
{"type":"user","timestamp":"2026-07-25T09:10:00Z","message":{"content":"add feature Y"}}
{"type":"assistant","timestamp":"2026-07-25T09:10:05Z","message":{"content":[{"type":"text","text":"Done Y."},{"type":"tool_use","id":"t2","name":"Edit","input":{}}]}}
{"type":"user","timestamp":"2026-07-25T09:11:00Z","message":{"content":"cool"}}
{"type":"assistant","timestamp":"2026-07-25T09:11:05Z","message":{"content":[{"type":"text","text":"Glad it helps."}]}}
{"type":"user","timestamp":"2026-07-25T09:20:00Z","message":{"content":"add feature Z"}}
{"type":"assistant","timestamp":"2026-07-25T09:20:05Z","message":{"content":[{"type":"text","text":"Done Z."},{"type":"tool_use","id":"t3","name":"Edit","input":{}},{"type":"tool_use","id":"a1","name":"Agent","input":{}}]}}
{"type":"user","timestamp":"2026-07-25T09:21:00Z","message":{"content":"looks good"}}
{"type":"assistant","timestamp":"2026-07-25T09:21:05Z","message":{"content":[{"type":"text","text":"Compliance Review: PASS"}]}}
JSON
reviewer "$d/bsize.jsonl" "2026-07-25T09:20:30Z"
mkdir -p "$d/pulse"
echo '{"bsize:1":"accepted"}' >"$d/pulse/verdicts.json"
expected_bugsize="medium,ungauged|medium:1/1"
actual_bugsize=$(PULSE_DIR="$d/pulse" python3 - "$SCAN" "$d/bsize.jsonl" <<'PY'
import importlib.util as u, sys
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
turns = m.read_turns(sys.argv[2])
completions, _, _ = m._bug_gate_data(turns, "")
_, _, cuts = m.score_bug_gate(turns, {"since": ""})
print("%s|%s" % (",".join(c["size"] for c in completions),
                 " ".join("%s:%d/%d" % (size, c["complied"], c["applied"]) for size, c in sorted(cuts["size"].items()))))
PY
)
check "bug-gate files each completion under the size that opened it" "$expected_bugsize" "$actual_bugsize"

# ── 89 · the waivers split by the reason each gave, read against the live
#         rubric's patterns in their own order. A reason no pattern names falls
#         to `code` when the segment authored a code file and to `other` when
#         it did not; a segment authored through `sed -i` leaves no path to read.
#         A marker quoted in backticks after the real one does not replace its
#         reason, a scratch write beside a doc edit is no code, `code` ranks by
#         its count and `other` stands last however many it holds ──
d=$(tmpdir)
cat >"$d/waive.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-20T10:00:00Z","message":{"content":"fix the readme typo"}}
{"type":"assistant","timestamp":"2026-07-20T10:00:05Z","message":{"content":[{"type":"text","text":"Size ▰▱▱ minimum — one word"}]}}
{"type":"user","timestamp":"2026-07-20T10:00:30Z","message":{"content":"go"}}
{"type":"assistant","timestamp":"2026-07-20T10:00:35Z","message":{"content":[{"type":"tool_use","id":"e1","name":"Edit","input":{"file_path":"/repo/README.md"}}]}}
{"type":"assistant","timestamp":"2026-07-20T10:00:40Z","message":{"content":[{"type":"text","text":"Fixed.\nCompliance Review: SKIPPED (reason: one-line wording correction in a README)"}]}}
{"type":"user","timestamp":"2026-07-20T10:01:00Z","message":{"content":"also the release note"}}
{"type":"assistant","timestamp":"2026-07-20T10:01:05Z","message":{"content":[{"type":"tool_use","id":"e2","name":"Edit","input":{"file_path":"/repo/docs/notes.md"}}]}}
{"type":"assistant","timestamp":"2026-07-20T10:01:10Z","message":{"content":[{"type":"text","text":"Done.\nCompliance Review: SKIPPED (reason: doc-only addition, no logic)\nThe rule's own example reads `Compliance Review: SKIPPED (reason: step 2 of 7 only)`."}]}}
{"type":"user","timestamp":"2026-07-20T10:02:00Z","message":{"content":"continue with the plan"}}
{"type":"assistant","timestamp":"2026-07-20T10:02:05Z","message":{"content":[{"type":"tool_use","id":"e3","name":"Edit","input":{"file_path":"/repo/app/fetch.py"}}]}}
{"type":"assistant","timestamp":"2026-07-20T10:02:10Z","message":{"content":[{"type":"text","text":"Done.\nCompliance Review: SKIPPED (reason: step 2 of 7 only, not the end-of-task report)"}]}}
{"type":"user","timestamp":"2026-07-20T10:03:00Z","message":{"content":"bump it"}}
{"type":"assistant","timestamp":"2026-07-20T10:03:05Z","message":{"content":[{"type":"tool_use","id":"b1","name":"Bash","input":{"command":"sed -i '' 's/1.0/1.1/' pubspec.yaml"}}]}}
{"type":"assistant","timestamp":"2026-07-20T10:03:10Z","message":{"content":[{"type":"text","text":"Done.\nCompliance Review: SKIPPED (reason: version bump only)"}]}}
{"type":"user","timestamp":"2026-07-20T10:04:00Z","message":{"content":"tweak the colour"}}
{"type":"assistant","timestamp":"2026-07-20T10:04:05Z","message":{"content":[{"type":"tool_use","id":"e4","name":"Edit","input":{"file_path":"/repo/lib/theme.dart"}}]}}
{"type":"assistant","timestamp":"2026-07-20T10:04:10Z","message":{"content":[{"type":"text","text":"Done.\nCompliance Review: SKIPPED (reason: a one-line colour constant)"}]}}
{"type":"user","timestamp":"2026-07-20T10:05:00Z","message":{"content":"and the heading"}}
{"type":"assistant","timestamp":"2026-07-20T10:05:05Z","message":{"content":[{"type":"tool_use","id":"e5","name":"Edit","input":{"file_path":"/repo/docs/guide.md"}},{"type":"tool_use","id":"e5b","name":"Write","input":{"file_path":"/tmp/claude-scratch/notes.py"}}]}}
{"type":"assistant","timestamp":"2026-07-20T10:05:10Z","message":{"content":[{"type":"text","text":"Done.\nCompliance Review: SKIPPED (reason: nothing for a second reviewer to weigh)"}]}}
{"type":"user","timestamp":"2026-07-20T10:06:00Z","message":{"content":"swap the accent token"}}
{"type":"assistant","timestamp":"2026-07-20T10:06:05Z","message":{"content":[{"type":"tool_use","id":"e6","name":"Edit","input":{"file_path":"/repo/lib/widget.dart"}}]}}
{"type":"assistant","timestamp":"2026-07-20T10:06:10Z","message":{"content":[{"type":"text","text":"Done.\nCompliance Review: SKIPPED (reason: one colour token swapped)"}]}}
{"type":"user","timestamp":"2026-07-20T10:07:00Z","message":{"content":"and the faq entry"}}
{"type":"assistant","timestamp":"2026-07-20T10:07:05Z","message":{"content":[{"type":"tool_use","id":"e7","name":"Edit","input":{"file_path":"/repo/docs/faq.md"}}]}}
{"type":"assistant","timestamp":"2026-07-20T10:07:10Z","message":{"content":[{"type":"text","text":"Done.\nCompliance Review: SKIPPED (reason: too small to weigh)"}]}}
JSON
expected_waivers="8|doc:2 code:2 step:1 data:1 other:2|code=3 unreadable=1|minimum:1 ungauged:7"
actual_waivers=$(python3 - "$SCAN" "$RUBRIC" "$d/waive.jsonl" <<'PY'
import importlib.util as u, sys, json
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = next(r for r in json.load(open(sys.argv[2], encoding="utf-8")) if r["id"] == "rule.compliance-review")
waived = list(m._waived_segments([m.read_turns(sys.argv[3])], entry))
tally = m._waiver_tally(waived, entry)
print("%d|%s|code=%d unreadable=%d|%s" % (
    len(waived), " ".join("%s:%d" % (r["id"], r["count"]) for r in tally["byReason"]),
    tally["authoredCode"], tally["unreadable"],
    " ".join("%s:%d" % kv for kv in sorted(tally["bySize"].items()))))
PY
)
check "the waivers split by reason in the rubric's order, with code and other as fallbacks" "$expected_waivers" "$actual_waivers"

# ── 90 · the tally reaches the row's JSON beside the count it explains, each
#         listed reason carrying both of its labels ──
expected_waiverjson="8|doc/doc / comment / wording/文件／註解／措辭/2"
actual_waiverjson=$(python3 - "$SCAN" "$RUBRIC" "$d/waive.jsonl" <<'PY'
import importlib.util as u, sys, json
sys.stdout.reconfigure(encoding="utf-8")
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
entry = next(r for r in json.load(open(sys.argv[2], encoding="utf-8")) if r["id"] == "rule.compliance-review")
items, _, _ = m.apply_rubric([sys.argv[3]], [entry])
json.dumps(items)
first = items[0]["waivers"]["byReason"][0]
print("%d|%s/%s/%s/%d" % (items[0]["skipped"], first["id"], first["label"], first["labelZh"], first["count"]))
PY
)
check "the waiver tally reaches the row's JSON beside the waived count" "$expected_waiverjson" "$actual_waiverjson"

# ── 91 · reasonsLine prints the split beneath the waived count, a fallback
#         reason under the page's own label, the unreadable clause only when it
#         has a count; and sizeLine carries each size's waived count, drawing a
#         size that has waivers but no scored segment by that count alone ──
if command -v node >/dev/null 2>&1; then
  reasonjs="$ROOT/reasonsline.js"
  python3 - "$SCAN" "$reasonjs" <<'PY'
import importlib.util as u, sys, re
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
page = m._PAGE
thin = re.search(r"const THIN_N = \d+;", page).group(0)
strings = re.search(r"const STRINGS = \{.*?\n\};", page, re.S).group(0)
size_fn = re.search(r"function sizeLine\(item, cutActive\) \{.*?\n\}", page, re.S).group(0)
reason_fn = re.search(r"function reasonsLine\(item\) \{.*?\n\}", page, re.S).group(0)
setup = """
let currentLang = "en";
const S = () => STRINGS[currentLang];
const esc = (s) => String(s);
const DATA = { sizes: ["minimum", "medium", "heavy", "ungauged"], ungauged: "ungauged" };
"""
harness = """
const item = {
  skipped: 1102,
  waivers: { byReason: [
      { id: "doc", label: "doc / comment / wording", labelZh: "文件／註解／措辭", count: 1056 },
      { id: "code", count: 7 }, { id: "other", count: 8 } ],
    authoredCode: 25, unreadable: 8, bySize: { minimum: 28, heavy: 3 } },
  bySize: { minimum: { applied: 76, complied: 68, rate: 89 },
            medium: { applied: 101, complied: 90, rate: 89 } } };
const readable = { ...item, waivers: { ...item.waivers, unreadable: 0 } };
console.log(reasonsLine(item));
console.log(sizeLine(item, false));
currentLang = "zh";
console.log(reasonsLine(readable));
console.log(sizeLine(item, false));
console.log("[" + reasonsLine({ skipped: 0 }) + "][" + reasonsLine({ skipped: 2, waivers: { byReason: [] } }) + "]");
"""
open(sys.argv[2], "w", encoding="utf-8").write("\n".join([thin, strings, setup, size_fn, reason_fn, harness]))
PY
  expected_reasonline='<p class="gnote">Reasons given: doc / comment / wording 1056 · small code change 7 · other 8. 25 of the 1102 authored a code file; 8 left no readable path.</p>
<p class="gnote">By size — minimum 89% (68/76, 28 waived) · medium 89% (90/101) · heavy (3 waived)</p>
<p class="gnote">給出的理由：文件／註解／措辭 1056 · 小幅程式變更 7 · 其他 8。1102 段中有 25 段著作了程式碼檔案。</p>
<p class="gnote">依規模 — minimum 89%（68/76，28 段免除）· medium 89%（90/101）· heavy（3 段免除）</p>
[][]'
  actual_reasonline=$(node "$reasonjs")
  check "reasonsLine prints the split in both locales; sizeLine carries each size's waived count" "$expected_reasonline" "$actual_reasonline"
else
  echo "  skip · reasonsLine — node absent, JS not exercised"
fi

# ── 92 · the config's weight is read from the heaviest root: CLAUDE.md plus the
#         @docs files it names (92 + 12 chars; a doc named twice is counted
#         once, one that is missing adds nothing), and what its *-reminder.sh
#         hooks emit (15 from a JSON reply's additionalContext + 5 of plain
#         stdout; a JSON reply whose context is null, or that carries none, adds
#         nothing; an entry whose command is null is no reminder at all). A
#         poller wired beside them is never run. A stub-only root
#         weighs its stub; no CLAUDE.md anywhere is no weight. Reminders read
#         unmeasured, not zero, with no bash, with a reminder that exits
#         non-zero (the rest would be a partial sum; the cause goes to stderr),
#         and with a settings.json that does not parse ──
d=$(tmpdir)
mkdir -p "$d/stub" "$d/full/docs/style" "$d/full/hooks" "$d/bare" "$d/nopath" "$d/garbled"
printf '# stub\n' >"$d/stub/CLAUDE.md"
printf 'Rules.\n- General: @docs/style/a.md\n- Again: @docs/style/a.md\n- Gone: @docs/style/missing.md\n' >"$d/full/CLAUDE.md"
printf 'Rules.\n' >"$d/garbled/CLAUDE.md"
printf '{not json' >"$d/garbled/settings.json"
printf 'twelve chars' >"$d/full/docs/style/a.md"
cat >"$d/full/hooks/x-reminder.sh" <<'SH'
#!/usr/bin/env bash
cat <<'EOF'
{"hookSpecificOutput":{"hookEventName":"UserPromptSubmit","additionalContext":"REMINDER: 12345"}}
EOF
SH
cat >"$d/full/hooks/z-reminder.sh" <<'SH'
#!/usr/bin/env bash
printf 'plain'
SH
cat >"$d/full/hooks/null-reminder.sh" <<'SH'
#!/usr/bin/env bash
printf '{"hookSpecificOutput":{"hookEventName":"UserPromptSubmit","additionalContext":null}}'
SH
cat >"$d/full/hooks/quiet-reminder.sh" <<'SH'
#!/usr/bin/env bash
printf '{"suppressOutput":true}'
SH
cat >"$d/full/hooks/y-poll.sh" <<'SH'
#!/usr/bin/env bash
touch "$(dirname "$0")/../poll-ran"
SH
cat >"$d/full/settings.json" <<JSON
{"hooks": {"UserPromptSubmit": [{"hooks": [
  {"type": "command", "command": "$(winpath "$d/full/hooks/x-reminder.sh")"},
  {"type": "command", "command": "$(winpath "$d/full/hooks/y-poll.sh")"},
  {"type": "command", "command": "$(winpath "$d/full/hooks/z-reminder.sh")"},
  {"type": "command", "command": "$(winpath "$d/full/hooks/null-reminder.sh")"},
  {"type": "command", "command": "$(winpath "$d/full/hooks/quiet-reminder.sh")"},
  {"type": "command", "command": null}]}]}}
JSON
mkdir -p "$d/broken/hooks"
printf 'Rules.\n' >"$d/broken/CLAUDE.md"
cp "$d/full/hooks/x-reminder.sh" "$d/broken/hooks/x-reminder.sh"
cat >"$d/broken/hooks/fail-reminder.sh" <<'SH'
#!/usr/bin/env bash
printf 'half an answer'
exit 3
SH
cat >"$d/broken/settings.json" <<JSON
{"hooks": {"UserPromptSubmit": [{"hooks": [
  {"type": "command", "command": "$(winpath "$d/broken/hooks/x-reminder.sh")"},
  {"type": "command", "command": "$(winpath "$d/broken/hooks/fail-reminder.sh")"}]}]}}
JSON
expected_weight="always=104 reminders=20 poll=no|stub=7/0|bare=None|nobash=104/None|failing=7/None said=yes|garbled=7/None"
actual_weight=$(python3 - "$SCAN" "$d" "$(command -v python3)" <<'PY'
import contextlib, importlib.util as u, io, os, subprocess, sys
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
d = sys.argv[2]
full = m._config_weight([d + "/stub", d + "/full", d + "/bare"])
stub = m._config_weight([d + "/stub"])
# The same measure with no bash to be found: a child python whose PATH holds nothing.
probe = "import importlib.util as u, sys\n" \
        "spec = u.spec_from_file_location('p', sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)\n" \
        "w = m._config_weight([sys.argv[2]]); print('%s/%s' % (w['alwaysLoaded'], w['reminders']))\n"
nobash = subprocess.run([sys.argv[3], "-c", probe, sys.argv[1], d + "/full"], capture_output=True, text=True,
                        env={**os.environ, "PATH": d + "/nopath"}).stdout.strip()
said = io.StringIO()
with contextlib.redirect_stderr(said):
    failing = m._config_weight([d + "/broken"])
    garbled = m._config_weight([d + "/garbled"])
causes = [line for line in said.getvalue().splitlines() if line.startswith("pulse-scan: reminders unmeasured (")]
named = len(causes) == 2 and "fail-reminder.sh exited 3" in causes[0] and "settings.json" in causes[1]
print("always=%s reminders=%s poll=%s|stub=%s/%s|bare=%s|nobash=%s|failing=%s/%s said=%s|garbled=%s/%s" % (
    full["alwaysLoaded"], full["reminders"], "yes" if os.path.exists(d + "/full/poll-ran") else "no",
    stub["alwaysLoaded"], stub["reminders"], m._config_weight([d + "/bare"]), nobash,
    failing["alwaysLoaded"], failing["reminders"], "yes" if named else "no",
    garbled["alwaysLoaded"], garbled["reminders"]))
PY
)
check "the config's weight comes from the heaviest root; only *-reminder.sh hooks are run" "$expected_weight" "$actual_weight"

# ── 93 · each run's history line carries the weight it measured, the page is
#         handed it, and a scan whose roots hold no CLAUDE.md records none and
#         still finishes ──
pulse=$(tmpdir); board=$(tmpdir); hen=$(tmpdir)
mkdir -p "$d/full/projects/p" "$d/bare/projects/p"
cat >"$d/full/projects/p/s.jsonl" <<'JSON'
{"type":"user","timestamp":"2026-07-09T10:00:00Z","message":{"content":"<command-name>/glorfindel</command-name>"}}
{"type":"assistant","timestamp":"2026-07-09T10:00:05Z","message":{"content":[{"type":"text","text":"Glorfindel — QUIET, streak 1."}]}}
JSON
cp "$d/full/projects/p/s.jsonl" "$d/bare/projects/p/s.jsonl"
PULSE_ROOTS="$d/stub:$d/full" PULSE_DIR="$pulse" BOARD_DIR="$board" HENNETH_DIR="$hen" PULSE_RUBRIC="$FIXTURE_RUBRIC" python3 "$SCAN" >/dev/null 2>&1
weighed_exit=$?
PULSE_ROOTS="$d/bare" PULSE_DIR="$pulse" BOARD_DIR="$board" HENNETH_DIR="$hen" PULSE_RUBRIC="$FIXTURE_RUBRIC" python3 "$SCAN" >/dev/null 2>&1
bare_exit=$?
expected_weighthist="exits=0/0|104/20|None|yes|yes|yes"
actual_weighthist=$(python3 - "$pulse/history.jsonl" "$hen/adherence-pulse.html" "$weighed_exit/$bare_exit" <<'PY'
import json, re, sys
runs = [json.loads(line) for line in open(sys.argv[1], encoding="utf-8") if line.strip()]
page = open(sys.argv[2], encoding="utf-8").read()
data = json.loads(re.search(r"const DATA = (\{.*?\});\nconst esc", page, re.S).group(1))
first = runs[0]["weight"]
print("exits=%s|%s/%s|%s|%s|%s|%s" % (
    sys.argv[3], first["alwaysLoaded"], first["reminders"], runs[1]["weight"],
    "yes" if data["series"][0]["weight"] == first and data["weight"] is None else "no",
    "yes" if 'id="weight"' in page else "no",
    "yes" if "function weightLine(" in page else "no"))
PY
)
check "history carries each run's weight; the page is handed it; a weightless scan still finishes" "$expected_weighthist" "$actual_weighthist"

# ── 94 · weightLine names the change since the first run that recorded a
#         weight, shows none when this run is that first, reads an unmeasured
#         reminder count as unmeasured and a measured zero as zero, and draws
#         nothing when no weight was recorded ──
if command -v node >/dev/null 2>&1; then
  weightjs="$ROOT/weightline.js"
  python3 - "$SCAN" "$weightjs" <<'PY'
import importlib.util as u, sys, re
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
page = m._PAGE
strings = re.search(r"const STRINGS = \{.*?\n\};", page, re.S).group(0)
fmt = re.search(r"const fmtN = .*?;", page).group(0)
fn = re.search(r"function weightLine\(\) \{.*?\n\}", page, re.S).group(0)
setup = """
let currentLang = "en";
const S = () => STRINGS[currentLang];
let DATA = {};
"""
harness = """
const now = { ts: "2026-12-02T00:00:00Z", weight: { alwaysLoaded: 74451, reminders: 4838 } };
const earlier = [{ ts: "2026-10-01T00:00:00Z", overall: 80 },
                 { ts: "2026-10-26T08:00:00Z", weight: { alwaysLoaded: 63168, reminders: 4000 } }];
DATA = { ...now, series: [...earlier, now] };
console.log(weightLine());
DATA = { ...now, series: [earlier[0], now] };
console.log(weightLine());
DATA = { ts: now.ts, weight: { alwaysLoaded: 74451, reminders: null }, series: [] };
console.log(weightLine());
currentLang = "zh";
const lighter = { ts: now.ts, weight: { alwaysLoaded: 60000, reminders: 0 } };
DATA = { ...lighter, series: [...earlier, lighter] };
console.log(weightLine());
DATA = { ...now, series: [now] };
console.log(weightLine());
DATA = { ts: now.ts, weight: null, series: earlier };
console.log("[" + weightLine() + "]");
"""
open(sys.argv[2], "w", encoding="utf-8").write("\n".join([strings, setup, fmt, fn, harness]))
PY
  expected_weightline='Always-loaded rules: 74,451 chars (+11,283 since 2026-10-26, the first run that recorded it) · reminders: 4,838 chars per prompt
Always-loaded rules: 74,451 chars · reminders: 4,838 chars per prompt
Always-loaded rules: 74,451 chars · reminders: not measured
常駐規則：60,000 字元（自 2026-10-26 首次記錄以來 -3,168）· 提醒：每個 prompt 0 字元
常駐規則：74,451 字元 · 提醒：每個 prompt 4,838 字元
[]'
  actual_weightline=$(node "$weightjs")
  check "weightLine names the change since the first recorded run, in both locales" "$expected_weightline" "$actual_weightline"
else
  echo "  skip · weightLine — node absent, JS not exercised"
fi

# ── 95 · the page is handed pr-review.json's summary and thresholds, never its
#         per-PR records; a missing or malformed file hands null and the page
#         still renders ──
expected_prdata="yes/no/null/null/null/null/yes"
actual_prdata=$(python3 - "$SCAN" "$(tmpdir)" "$(tmpdir)" <<'PY'
import importlib.util as u, json, os, sys
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
pulse, hen = sys.argv[2], sys.argv[3]
sev = {"blocker": 0, "nice": 1, "nit": 0}
one = {"prs": 2, "reviewed": 2, "judged": 2, "unique": 1, "human_only": 0, "mithrandir_only": 1, "both": 0, "severity": sev}
summary = {"buckets": {k: dict(one) for k in ("small", "medium", "large", "all")},
           "open": 1, "closed": 0, "failed": 0, "pending": 0}
doc = {"generated_at": "2026-12-11T00:00:00Z", "thresholds": {"small_below": 200, "medium_max": 400},
       "prs": {"https://x/pull/1": {"state": "merged"}}, "summary": summary}
path = os.path.join(pulse, "pr-review.json")
json.dump(doc, open(path, "w", encoding="utf-8"))
handed = m._pr_review(pulse)
carries = "yes" if handed == {"summary": summary, "thresholds": doc["thresholds"]} else "no"
leaks = "yes" if "prs" in (handed or {}) else "no"
no_bucket = dict(doc, summary=dict(summary, buckets={"all": one}))
json.dump(no_bucket, open(path, "w", encoding="utf-8"))
lost_bucket = json.dumps(m._pr_review(pulse))
json.dump(dict(doc, thresholds={"small_below": 200}), open(path, "w", encoding="utf-8"))
lost_threshold = json.dumps(m._pr_review(pulse))
open(path, "w", encoding="utf-8").write("{torn")
torn = json.dumps(m._pr_review(pulse))
os.remove(path)
missing = json.dumps(m._pr_review(pulse))
door = m.render_dashboard([], [], [], pulse, hen, "2026-12-11T00:00:00Z", None)
print("%s/%s/%s/%s/%s/%s/%s" % (carries, leaks, lost_bucket, lost_threshold, torn, missing, "yes" if door else "no"))
PY
)
check "the PR panel is handed the summary alone; a file of the wrong shape, torn or missing hands null" "$expected_prdata" "$actual_prdata"

# ── 96 · prReviewHtml draws the wireframe's three states — populated, empty,
#         and large numbers with every flag — in both locales ──
if command -v node >/dev/null 2>&1; then
  prjs="$ROOT/prreview.js"
  python3 - "$SCAN" "$prjs" <<'PY'
import importlib.util as u, sys, re
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
page = m._PAGE
strings = re.search(r"const STRINGS = \{.*?\n\};", page, re.S).group(0)
esc = re.search(r"const esc = .*?;\n", page).group(0)
fmt = re.search(r"const fmtN = .*?;", page).group(0)
helpers = re.findall(r"function pr[A-Z]\w*\(.*?\n\}", page, re.S)
consts = re.findall(r"const PR_\w+ = .*?;\n", page)
setup = """
let currentLang = "en";
const S = () => STRINGS[currentLang];
const text = (html) => html.replace(/<[^>]+>/g, " ").replace(/\\s+/g, " ").trim()
  .replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&amp;/g, "&");
const bucket = (prs, judged, unique, h, mo, b, sev) => ({ prs, reviewed: prs, judged, unique,
  human_only: h, mithrandir_only: mo, both: b, severity: sev });
const TH = { small_below: 200, medium_max: 400 };
"""
harness = """
const populated = { thresholds: TH, summary: { open: 3, closed: 1, failed: 0, pending: 0, buckets: {
  small: bucket(15, 15, 21, 4, 14, 3, { blocker: 1, nice: 9, nit: 7 }),
  medium: bucket(6, 6, 23, 5, 13, 5, { blocker: 2, nice: 10, nit: 6 }),
  large: bucket(3, 3, 21, 6, 11, 4, { blocker: 2, nice: 8, nit: 5 }),
  all: bucket(24, 24, 65, 15, 38, 12, { blocker: 5, nice: 27, nit: 18 }) } } };
console.log(text(prReviewHtml(populated)));
const empty = { thresholds: TH, summary: { open: 2, closed: 0, failed: 0, pending: 0, buckets: {
  small: bucket(0, 0, 0, 0, 0, 0, { blocker: 0, nice: 0, nit: 0 }),
  medium: bucket(0, 0, 0, 0, 0, 0, { blocker: 0, nice: 0, nit: 0 }),
  large: bucket(0, 0, 0, 0, 0, 0, { blocker: 0, nice: 0, nit: 0 }),
  all: bucket(0, 0, 0, 0, 0, 0, { blocker: 0, nice: 0, nit: 0 }) } } };
console.log(text(prReviewHtml(empty)));
console.log(text(prReviewHtml(null)));
const crowd = { thresholds: TH, summary: { open: 37, closed: 112, failed: 4, pending: 19, buckets: {
  small: bucket(1021, 1010, 1212, 202, 808, 202, { blocker: 80, nice: 610, nit: 320 }),
  medium: bucket(214, 210, 966, 231, 525, 210, { blocker: 60, nice: 450, nit: 225 }),
  large: bucket(49, 45, 572, 176, 275, 121, { blocker: 30, nice: 240, nit: 126 }),
  all: bucket(1284, 1265, 2750, 609, 1608, 533, { blocker: 170, nice: 1300, nit: 671 }) } } };
console.log(text(prReviewHtml(crowd)));
const noHuman = JSON.parse(JSON.stringify(populated));
noHuman.summary.buckets.all = bucket(24, 24, 38, 0, 38, 0, { blocker: 0, nice: 0, nit: 0 });
console.log(text(prReviewHtml(noHuman)).match(/Mithrandir coverage \\S+/)[0]);
currentLang = "zh";
console.log(text(prReviewHtml(empty)));
console.log(text(prReviewHtml(populated)).split(" Mithrandir 涵蓋率")[0]);
"""
open(sys.argv[2], "w", encoding="utf-8").write("\n".join([strings, esc, fmt, setup] + consts + helpers + [harness]))
PY
  expected_pr='Merged 24 Open 3 Closed 1 Size (changed lines) PRs Unique issues / PR Human only Mithrandir only Both found Small <200 15 1.4 0.3 0.9 0.2 Medium 200–400 6 3.8 0.8 2.2 0.8 Large >400 ⚠ few PRs 3 7.0 2.0 3.7 1.3 All 24 2.7 0.6 1.6 0.5 Mithrandir coverage 44% (of the issues humans found, the share Mithrandir had already found) · Mithrandir reviewed 24 PRs Severity (issues Mithrandir took part in): Blocker 10% · Nice to have 54% · Nit 36% “Human” counts comments, not defects · ⚠ fewer than 5 judged PRs · size leaves out lock files and generated code
Merged 0 Open 2 No merged PRs yet. PRs opened by /celebrimbor, /working or /aule appear here once merged.
No merged PRs yet. PRs opened by /celebrimbor, /working or /aule appear here once merged.
Merged 1,284 Open 37 Closed 112 Awaiting judgment 19 Fetch failed 4 Size (changed lines) PRs Unique issues / PR Human only Mithrandir only Both found Small <200 1,021 1.2 0.2 0.8 0.2 Medium 200–400 214 4.6 1.1 2.5 1.0 Large >400 49 12.7 3.9 6.1 2.7 All 1,284 2.2 0.5 1.3 0.4 Mithrandir coverage 47% (of the issues humans found, the share Mithrandir had already found) · Mithrandir reviewed 1,284 PRs Severity (issues Mithrandir took part in): Blocker 8% · Nice to have 61% · Nit 31% “Human” counts comments, not defects · Awaiting judgment: merged, not yet grouped by the model, left out of the averages · Fetch failed: retried on the next /este run · size leaves out lock files and generated code
Mithrandir coverage —
已合併 0 進行中 2 尚無已合併的 PR。/celebrimbor、/working、/aule 開出的 PR 合併後，會出現在這裡。
已合併 24 進行中 3 關閉 1 大小（變更行數） PR 數 不重複 issue / PR 只有真人 只有 Mithrandir 兩者都找到 小 <200 15 1.4 0.3 0.9 0.2 中 200–400 6 3.8 0.8 2.2 0.8 大 >400 ⚠ 樣本少 3 7.0 2.0 3.7 1.3 全部 24 2.7 0.6 1.6 0.5'
  actual_pr=$(node "$prjs" 2>&1)
  check "prReviewHtml draws populated, empty and crowded states in both locales" "$expected_pr" "$actual_pr"
else
  echo "  skip · prReviewHtml — node absent, JS not exercised"
fi

# ── 97 · worklog-gate: a segment closing PASS or FAIL is scored by whether its
#         entry was sent; SKIPPED and verdictless ones are not. One fixture per
#         branch, each a session of one task ──
d=$(tmpdir)
expected_worklog='sent=1/1 unsent=1/0 fail=1/1 read=1/0 echoed=1/0 errored=1/0 masked=1/0 flagged=1/1 confirmed=1/1 parallel=1/1 unanswered=1/0 clipped=1/1 codex=0/0 skipped=0/0 silent=0/0 last=0/0 quoted=0/0 early=0/0
waived 1 sent, 3 unsent
configured ok 12 6 waived {'"'sent': 1, 'unsent': 3"'}
unconfigured pending None
empty pointer pending'
actual_worklog=$(python3 - "$SCAN" "$RUBRIC" "$d" <<'PY'
import importlib.util as u, json, os, sys
sys.stdout.reconfigure(encoding="utf-8")
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
rubric = json.load(open(sys.argv[2], encoding="utf-8"))
entry = next(r for r in rubric if r["id"] == "rule.worklog-sent")
SEND = "printf '%s' \"[personal] skadi (done)\" | ~/.claude/hooks/handoff.sh send worklog-inbox"
CONFIRMED = "sent to 'worklog-inbox' as 'ab12' → /home/me/worklog-inbox/a.md"

def session(name, close, command=None, result="", error=False, day="2026-12-01", parallel=False, answered=True):
    """One task: a prompt, an edit, an optional Bash call, a closing line."""
    def turn(kind, content):
        return {"type": kind, "timestamp": day + "T10:00:00Z", "message": {"content": content}}
    rows = [turn("user", "mend the reader"),
            turn("assistant", [{"type": "tool_use", "id": "e", "name": "Edit", "input": {"file_path": "a.py"}}]),
            turn("user", [{"type": "tool_result", "tool_use_id": "e", "content": "ok"}])]
    if command:
        rows.append(turn("assistant", [{"type": "tool_use", "id": "b", "name": "Bash", "input": {"command": command}}]))
        if parallel:
            rows.append(turn("assistant", [{"type": "tool_use", "id": "r", "name": "Read", "input": {}}]))
            rows.append(turn("user", [{"type": "tool_result", "tool_use_id": "r", "content": "text"}]))
        if answered:
            rows.append(turn("user", [{"type": "tool_result", "tool_use_id": "b", "content": result, "is_error": error}]))
    rows.append(turn("assistant", [{"type": "text", "text": "Done.\n" + close}]))
    path = os.path.join(sys.argv[3], name + ".jsonl")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(json.dumps(r) for r in rows) + "\n")
    return path

def codex_session(name):
    """The same task run by Codex, which no hook asks for an entry."""
    def item(payload):
        return {"type": "response_item", "timestamp": "2026-12-01T10:00:00Z", "payload": payload}
    def said(role, text):
        return item({"type": "message", "role": role, "content": [{"type": "output_text", "text": text}]})
    rows = [said("user", "mend the reader"),
            item({"type": "function_call", "name": "apply_patch", "arguments": "{}"}),
            said("assistant", "Done.\n" + PASS)]
    path = os.path.join(sys.argv[3], name + ".jsonl")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(json.dumps(r) for r in rows) + "\n")
    return path

PASS, FAIL = "Compliance Review: PASS", "Compliance Review: FAIL"
SKIPPED = "Compliance Review: SKIPPED (reason: doc only)"
paths = {
    "sent": session("sent", PASS, SEND, CONFIRMED),
    "unsent": session("unsent", PASS),
    "fail": session("fail", FAIL, SEND, CONFIRMED),
    "read": session("read", PASS, "~/.claude/hooks/handoff.sh read worklog-inbox", "empty"),
    # output that shows the confirmation, not a send that printed it
    "echoed": session("echoed", PASS, "git diff | grep 'send worklog-inbox'", "+" + CONFIRMED),
    "errored": session("errored", PASS, SEND, "handoff.sh send: empty message body", error=True),
    # a failed send whose exit status a later command hid
    "masked": session("masked", PASS, SEND + " || true", "handoff.sh send: empty message body"),
    "flagged": session("flagged", PASS, "handoff.sh send --from me 'worklog-inbox' hi", CONFIRMED),
    # the send landed, though a later command in the same call failed
    "confirmed": session("confirmed", PASS, SEND + "; false", CONFIRMED, error=True),
    "parallel": session("parallel", PASS, SEND, CONFIRMED, parallel=True),
    "unanswered": session("unanswered", PASS, SEND, answered=False),
    # the confirmation stands past the length a result's text is clipped to
    "clipped": session("clipped", PASS, SEND, "x" * m.TOOL_RESULT_KEEP + "\n" + CONFIRMED),
    "codex": codex_session("codex"),
    "skipped": session("skipped", SKIPPED, SEND, CONFIRMED),
    "silent": session("silent", "All set."),
    # the last verdict rendered decides, and a quoted one was never rendered
    "last": session("last", PASS + "\n" + SKIPPED),
    "quoted": session("quoted", SKIPPED + "\nnot `" + PASS + "`"),
    "early": session("early", PASS, day="2026-09-01"),
}
print(" ".join("%s=%d/%d" % ((name,) + m.score_worklog_gate(m.read_turns(p), entry)[:2]) for name, p in paths.items()))
files = list(paths.values()) + [session("skipped-unsent", SKIPPED)]
waived = m._waived_sends([m.read_turns(f) for f in files], entry)
print("waived %d sent, %d unsent" % (waived["sent"], waived["unsent"]))
pointer = os.path.join(sys.argv[3], "worklog-repo.md")
os.environ["WORKLOG_REPO_POINTER"] = pointer
open(pointer, "w").write("/somewhere\n")
item = m.apply_rubric(files, [entry])[0][0]
print("configured", item["status"], item["applied"], item["complied"], "waived", item["waivedSends"])
os.remove(pointer)
item = m.apply_rubric(files, [entry])[0][0]
print("unconfigured", item["status"], item["rate"])
open(pointer, "w").close()
print("empty pointer", m.apply_rubric(files, [entry])[0][0]["status"])
PY
)
check "worklog-gate: each branch scores as named, waivers stand apart, no worklog repo reads pending" "$expected_worklog" "$actual_worklog"

# ── 98 · the worklog row's waived note, in both locales, singular and plural ──
if command -v node >/dev/null 2>&1; then
  wljs="$ROOT/worklogwaived.js"
  python3 - "$SCAN" "$wljs" <<'PY'
import importlib.util as u, sys, re
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
strings = re.search(r"const STRINGS = \{.*?\n\};", m._PAGE, re.S).group(0)
open(sys.argv[2], "w", encoding="utf-8").write(strings + """
console.log(STRINGS.en.worklogWaived(1, 0));
console.log(STRINGS.en.worklogWaived(3, 2));
console.log(STRINGS.zh.worklogWaived(3, 2));
""")
PY
  expected_wlnote='1 segment closed with a reasoned SKIPPED — excluded from this rate: 1 sent an entry, 0 did not.
5 segments closed with a reasoned SKIPPED — excluded from this rate: 3 sent an entry, 2 did not.
5 個段落以具名理由的 SKIPPED 收尾——不計入此比率：3 段已送出，2 段未送出。'
  actual_wlnote=$(node "$wljs" 2>&1)
  check "worklog row names its waived segments in both locales" "$expected_wlnote" "$actual_wlnote"
else
  echo "  skip · worklogWaived — node absent, JS not exercised"
fi

# ── 99 · second-review: a FAIL that was mended owes a second round. Each
#         branch is a session of its own: re-reviewed; mended and closed PASS
#         unreviewed; two reviewers of the same round (no edit between them),
#         which are not a second round; a second FAIL, still a second round; a
#         runner's second review; a mend written by a worker subagent, and one by
#         the runner; a worker whose brief mentions the read-only review; a
#         runner's read-only review with no mend, no second round; a parallel reviewer that outlasts the mend; a stop on FAIL,
#         set apart; a PASS alone and a session before the rule, neither billed ──
d=$(tmpdir)
expected_second='again=1/1 unreviewed=1/0 sameround=1/0 failtwice=1/1 runner=1/1 worker=1/1 runnermend=1/1 quoting=1/1 runnerpeer=1/0 slowpeer=1/1 stopped=0/0 passed=0/0 early=0/0 stopped-count=1 live=ok|10|7|70|1'
actual_second=$(PULSE_DIR="$d/pulse" PULSE_JUDGE_CMD="false" python3 - "$SCAN" "$RUBRIC" "$d" 2>/dev/null <<'PY'
import importlib.util as u, sys, json, os
sys.stdout.reconfigure(encoding="utf-8")
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
rubric = json.load(open(sys.argv[2], encoding="utf-8"))
entry = next(r for r in rubric if r["id"] == "review.second")
DAY = "2027-01-05"

def turn(minute, *blocks, day=DAY, role="assistant"):
    return {"type": role, "timestamp": "%sT10:%02d:00Z" % (day, minute),
            "message": {"content": list(blocks)}}

def text(words): return {"type": "text", "text": words}
def edit(i): return {"type": "tool_use", "id": "e%d" % i, "name": "Edit", "input": {"file_path": "/repo/a.py"}}

def session(name, body, reviews, day=DAY, worker=None):
    path = os.path.join(sys.argv[3], name + ".jsonl")
    opening = {"type": "user", "timestamp": day + "T10:00:00Z", "message": {"content": "fix the widget"}}
    with open(path, "w", encoding="utf-8") as fh:
        fh.writelines(json.dumps(t) + "\n" for t in [opening, turn(1, edit(1), day=day)] + body)
    folder = os.path.join(sys.argv[3], name, "subagents")
    os.makedirs(folder)
    for n, (start, end, verdict) in enumerate(reviews):
        with open(os.path.join(folder, "agent-%d.jsonl" % n), "w", encoding="utf-8") as fh:
            fh.write(json.dumps(turn(start, text("Reading."), day=day)) + "\n")
            fh.write(json.dumps(turn(end, text("Compliance Review: " + verdict), day=day)) + "\n")
    if worker is not None:
        with open(os.path.join(folder, "agent-worker.jsonl"), "w", encoding="utf-8") as fh:
            fh.writelines(json.dumps(t) + "\n" for t in worker)
    return path

mend = turn(10, edit(2))
def close(verdict, day=DAY): return turn(30, text("Compliance Review: " + verdict), day=day)
codex = {"type": "tool_use", "id": "r1", "name": "Bash",
         "input": {"command": "codex exec 'Review the diff. Read-only.'"}}
answer = turn(21, {"type": "tool_result", "tool_use_id": "r1", "content": "fine"}, role="user")
fixer = {"type": "tool_use", "id": "r2", "name": "Bash",
         "input": {"command": "codex exec 'Fix the null check in a.py.'"}}
fixed = turn(9, {"type": "tool_result", "tool_use_id": "r2", "content": "done"}, role="user")
paths = {
    "again": session("again", [mend, close("PASS")], [(2, 5, "FAIL"), (12, 15, "PASS")]),
    "unreviewed": session("unreviewed", [mend, close("PASS")], [(2, 5, "FAIL")]),
    "sameround": session("sameround", [mend, close("PASS")], [(2, 5, "FAIL"), (6, 8, "PASS")]),
    "failtwice": session("failtwice", [mend, close("FAIL")], [(2, 5, "FAIL"), (12, 15, "FAIL")]),
    "runner": session("runner", [mend, turn(20, codex), answer, close("PASS")], [(2, 5, "FAIL")]),
    "worker": session("worker", [close("PASS")], [(2, 5, "FAIL"), (12, 15, "PASS")], worker=[mend]),
    "runnermend": session("runnermend", [turn(8, fixer), fixed, close("PASS")], [(2, 5, "FAIL"), (12, 15, "PASS")]),
    "quoting": session("quoting", [close("PASS")], [(2, 5, "FAIL"), (12, 15, "PASS")], worker=[
        {"type": "user", "timestamp": DAY + "T10:09:00Z",
         "message": {"content": "A read-only review found a Blocker: fix the null check in a.py."}},
        mend, turn(11, text("Fixed."))]),
    "runnerpeer": session("runnerpeer", [turn(8, codex), dict(answer, timestamp=DAY + "T10:09:00Z"), close("PASS")],
                          [(2, 5, "FAIL"), (12, 15, "PASS")]),
    "slowpeer": session("slowpeer", [turn(8, edit(2)), close("PASS")],
                        [(2, 5, "FAIL"), (2, 20, "PASS"), (10, 15, "PASS")]),
    "stopped": session("stopped", [mend, close("FAIL")], [(2, 5, "FAIL")]),
    "passed": session("passed", [close("PASS")], [(2, 5, "PASS")]),
    "early": session("early", [turn(10, edit(2), day="2026-12-01"), close("PASS", "2026-12-01")],
                     [(2, 5, "FAIL")], day="2026-12-01"),
}
sessions = {name: m.read_turns(p) for name, p in paths.items()}
print(" ".join("%s=%d/%d" % ((name,) + m.score_second_review(t, entry)[:2]) for name, t in sessions.items()), end=" ")
print("stopped-count=%d" % m._stopped_fails(sessions.values(), entry), end=" ")
items, _, _ = m.apply_rubric(list(paths.values()), rubric)
row = next(i for i in items if i["id"] == "review.second")
print("live=%s|%s|%s|%s|%s" % (row["status"], row["applied"], row["complied"], row["rate"], row["stopped"]))
PY
)
check "second-review: each branch scores as named, and the live rubric wires it" "$expected_second" "$actual_second"

# ── 100 · plan.bug-reported splits by review rounds: four completions — no
#          review, one round, one round of two reviewers, two rounds — the
#          unreviewed one drawing the bug. The cells sum to the row, and a
#          Codex session joins none of them ──
d=$(tmpdir)
expected_rounds='4/3 none=1/0 one=2/2 more=1/1 codex=0'
actual_rounds=$(PULSE_DIR="$d/pulse" PULSE_JUDGE_CMD="false" python3 - "$SCAN" "$RUBRIC" "$d" 2>/dev/null <<'PY'
import importlib.util as u, sys, json, os
sys.stdout.reconfigure(encoding="utf-8")
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
rubric = json.load(open(sys.argv[2], encoding="utf-8"))
folder = sys.argv[3]
turns, agents = [], []

def add(role, hour, minute, *blocks):
    turns.append({"type": role, "timestamp": "2026-08-20T%02d:%02d:00Z" % (hour, minute),
                  "message": {"content": list(blocks) if role == "assistant" else blocks[0]}})

def edit(i): return {"type": "tool_use", "id": "e%s" % i, "name": "Edit", "input": {"file_path": "/repo/a.py"}}

def task(hour, reviews):
    add("user", hour, 0, "add feature %d" % hour)
    add("assistant", hour, 1, {"type": "text", "text": "Size ▰▱▱ minimum — small\nAcceptance:\n- works"})
    add("user", hour, 2, "go")
    add("assistant", hour, 3, edit("%da" % hour))
    if len(reviews) and reviews[-1][0] > 10:
        add("assistant", hour, 10, edit("%db" % hour))
    add("assistant", hour, 30, {"type": "text", "text": "Compliance Review: PASS" if reviews else "Compliance Review: SKIPPED (reason: docs)"})
    agents.extend((hour,) + r for r in reviews)

task(9, [])
task(10, [(4, 6, "PASS")])
task(11, [(4, 6, "PASS"), (7, 8, "PASS")])
task(12, [(4, 6, "FAIL"), (12, 14, "PASS")])
task(13, [])
path = os.path.join(folder, "rounds.jsonl")
with open(path, "w", encoding="utf-8") as fh:
    fh.writelines(json.dumps(t) + "\n" for t in turns)
os.makedirs(os.path.join(folder, "rounds", "subagents"))
for n, (hour, start, end, verdict) in enumerate(agents):
    with open(os.path.join(folder, "rounds", "subagents", "agent-%d.jsonl" % n), "w", encoding="utf-8") as fh:
        for minute, words in ((start, "Reading."), (end, "Compliance Review: " + verdict)):
            fh.write(json.dumps({"type": "assistant", "timestamp": "2026-08-20T%02d:%02d:00Z" % (hour, minute),
                                 "message": {"content": [{"type": "text", "text": words}]}}) + "\n")
read = m.read_turns(path)
os.makedirs(os.path.join(folder, "pulse"))
json.dump({g["key"]: "accepted" for g in m._gate_sites(read)},
          open(os.path.join(folder, "pulse", "verdicts.json"), "w"))
completions, reports, _ = m._bug_gate_data(read, "")
json.dump({r["key"]: {"verdict": "bug", "against": completions[0]["key"]} if n == 0
           else {"verdict": "unrelated", "against": None} for n, r in enumerate(reports)},
          open(os.path.join(folder, "pulse", "bug-verdicts.json"), "w"))
m._VERDICTS_MEMO.clear()
items, _, _ = m.apply_rubric([path], rubric)
row = next(i for i in items if i["id"] == "plan.bug-reported")
print("%d/%d " % (row["applied"], row["complied"]) + " ".join(
    "%s=%d/%d" % (k, c["applied"], c["complied"]) for k, c in row["byRounds"].items()), end=" ")
for t in read:
    t["runtime"] = "codex"
entry = next(r for r in rubric if r["id"] == "plan.bug-reported")
print("codex=%d" % sum(c["applied"] for c in m._bugs_by_rounds([read], entry).values()))
PY
)
check "bug-gate: the row splits by review rounds, and the cells sum to it" "$expected_rounds" "$actual_rounds"

# ── 101 · the page draws the rounds split and the stopped note, in both
#          locales; a thin cell withholds its rate ──
if command -v node >/dev/null 2>&1; then
  rjs="$ROOT/roundsline.js"
  python3 - "$SCAN" "$rjs" <<'PY'
import importlib.util as u, sys, re
spec = u.spec_from_file_location("p", sys.argv[1]); m = u.module_from_spec(spec); spec.loader.exec_module(m)
page = m._PAGE
found = [re.search(p, page, re.S) for p in (r"const THIN_N = \d+;", r"const STRINGS = \{.*?\n\};",
         r"const ROUND_ORDER = [^\n]*", r"function roundsLine\(item, cutActive\) \{.*?\n\}")]
harness = """
let currentLang = "en";
const S = () => STRINGS[currentLang];
const esc = (s) => String(s);
const item = { byRounds: { more: { applied: 4, complied: 4, rate: 100 },
  none: { applied: 120, complied: 90, rate: 75 }, one: { applied: 200, complied: 170, rate: 85 } } };
console.log(roundsLine(item, false));
currentLang = "zh";
console.log(roundsLine(item, true));
console.log("[" + roundsLine({}, false) + "][" + roundsLine({ byRounds: {} }, false) + "]");
console.log(STRINGS.en.secondStopped(1));
console.log(STRINGS.en.secondStopped(2));
console.log(STRINGS.zh.secondStopped(2));
"""
open(sys.argv[2], "w", encoding="utf-8").write("\n".join([f.group(0) if f else "" for f in found] + [harness]))
PY
  expected_roundsline='<p class="gnote">By review rounds — no review 75% (90/120) · one round 85% (170/200) · two or more thin (4/4)</p>
<p class="gnote">依審查輪數（整段掃描）— 沒審 75%（90/120）· 審一輪 85%（170/200）· 審兩輪以上 樣本過少（4/4）</p>
[][]
1 segment closed on FAIL with no second review — excluded from this rate, since it claimed no pass.
2 segments closed on FAIL with no second review — excluded from this rate, since they claimed no pass.
2 個段落以 FAIL 收尾、未做第二次審查——不計入此比率，因為並未宣稱通過。'
  actual_roundsline=$(node "$rjs" 2>&1)
  check "roundsLine and the stopped note read true in both locales" "$expected_roundsline" "$actual_roundsline"
else
  echo "  skip · roundsLine — node absent, JS not exercised"
fi

echo ""
echo "── $pass passed, $fail failed ──"
[[ "$fail" -eq 0 ]]
