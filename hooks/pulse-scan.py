#!/usr/bin/env python3
"""pulse-scan.py — the adherence pulse engine.

Walks Claude projects/*/*.jsonl and Codex sessions/**/*.jsonl (read-only), applies the
declarative rubric (pulse-rubric.json), and writes a per-run history line, a
board-channel snapshot, and a self-contained Henneth dashboard. Subagent
transcripts, a level deeper, are read only where a session's own reviewers are
wanted (see _review_transcripts) — never scored as sessions in their own right.

Test seams: PULSE_ROOTS (colon-separated fixture roots) overrides the config
roots; PULSE_DIR / BOARD_DIR / HENNETH_DIR override the output folders.
"""
import glob
import json
import os
import re
import shlex
import shutil
import subprocess
import sys

WINDOW_DAYS = 90
SECONDS_PER_DAY = 86400

# A gauge the assistant actually rendered: one filled bar followed by its tier
# word. gate-reminder.sh injects the empty template into every user prompt
# ("Size ▰▱▱|▰▰▱|▰▰▰ <minimum|medium|heavy>"), so a naive "Size ▰" match scores
# the hook's own reminder as compliance — 1948 raw matches across the live
# roots, of which only 252 are gates the assistant rendered.
# Known false positive: an assistant turn that quotes a past gauge back — in a
# summary, or reading a spec aloud — reads as a fresh gate. Fenced code blocks
# cannot discriminate, since a real gate is rendered inside fences too. Such a
# gate draws no reply and the judge marks it abandoned, which is excluded from
# the rate, so the cost is a slightly padded abandoned count, not a wrong rate.
# The one group captures the tier word, which the size cut files a gate or a
# task segment under (see _opening_size).
GAUGE_RE = re.compile(r"Size (?:▰▱▱|▰▰▱|▰▰▰) +(minimum|medium|heavy)")
REMINDER_RE = re.compile(r"Size ▰▱▱\|▰▰▱\|▰▰▰")

# The size bucket for a task segment no gauge stood before. It is a finding,
# not a missing value: the runs were read and no gauge was there. SIZE_ORDER is
# the order the page prints the cells in, smallest tier first.
UNGAUGED = "ungauged"
SIZE_ORDER = ("minimum", "medium", "heavy", UNGAUGED)

# The three Compliance Review patterns below ask three different questions and
# so keep three different verdict sets — per universal.md, look-alikes bearing
# different meanings stay apart. What they share is this prefix, and only it:
# lifted on its third recurrence so the full-width colon (which the rubric's
# own patterns also tolerate) cannot fall out of step between them by hand.
_VERDICT_PREFIX = r"Compliance Review[:：]\s*"

# A Compliance Review closing PASS specifically — not PASS|FAIL like
# rule.compliance-review's marker, since bug-gate cares whether the segment
# actually closed clean, not merely whether the ritual was performed.
COMPLIANCE_PASS_RE = re.compile(_VERDICT_PREFIX + r"PASS")

# Either verdict a review agent may file. bug-gate asks two different questions
# of these two patterns: COMPLIANCE_PASS_RE decides what the segment closed with
# (_segment_closes_pass), this one finds which reviewers filed (_review_times).
COMPLIANCE_VERDICT_RE = re.compile(_VERDICT_PREFIX + r"(PASS|FAIL)")

JUDGE_BATCH = 20
JUDGE_TIMEOUT = 600

# How many assistant turns may stand between a gate and the question that
# answers it. The harness splits prose from tool calls, so the legitimate shape
# is gauge, then one turn carrying the question: 18 of the 19 such gates in the
# live roots sit at exactly that distance, the 19th at four — which is the
# assistant having worked on past its own gate, and should not be credited.
GATE_QUESTION_REACH = 1


def _block_text(block):
    """One content block's prose. A SubagentHandback tool call counts as prose:
    since 2026-09-15 a subagent files its whole report through it and leaves its
    own assistant text empty, so the report would otherwise be invisible."""
    if block.get("type") in ("text", "input_text", "output_text"):
        return block.get("text", "")
    if block.get("type") == "tool_use" and block.get("name") == "SubagentHandback":
        return (block.get("input") or {}).get("message", "")
    return ""


def _turn_text(message):
    """The concatenated text of a turn — user string content or assistant text
    blocks, plus a subagent's SubagentHandback report (see _block_text)."""
    if not isinstance(message, dict):
        return ""
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(_block_text(b) for b in content if isinstance(b, dict))
    return ""


def _tool_names(message):
    """The tools an assistant turn invoked (Edit, Write, Bash, ...) — dropped by
    _turn_text, which only keeps prose. Needed to tell a free-form edit apart
    from a free-form Q&A the same run-boundary logic would otherwise conflate."""
    if not isinstance(message, dict):
        return []
    content = message.get("content")
    if not isinstance(content, list):
        return []
    return [
        b.get("name")
        for b in content
        if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name")
    ]


TOOL_RESULT_KEEP = 240
ANSWERED_MARK = "Your questions have been answered"
# The line handoff.sh prints once a worklog entry is written to its channel.
# Held to the start of a line, so a `grep -n` or a diff that shows this text
# behind a prefix is not read as a send.
WORKLOG_SENT_RE = re.compile(r"^sent to 'worklog-inbox' as '[^'\n]*' → ", re.M)


def _tool_results(message):
    """The tool results a user turn carries, as {is_error, text, tool_use_id}.
    _turn_text keeps prose only, so a turn that is purely a tool result reads
    as empty — but the plan-gate scorer must tell an answered AskUserQuestion
    from a rejected one, and only the result block says which. The text is
    clipped: the marker that decides it stands at the front. worklog_sent is read
    before the clip, since a send often follows long output. tool_use_id lets
    _tool_result_for pair a Bash call with its own answer inside a turn that
    ran several tools at once; a Codex-translated block carries none (see
    _codex_tool_result)."""
    if not isinstance(message, dict):
        return []
    content = message.get("content")
    if not isinstance(content, list):
        return []
    results = []
    for block in content:
        if not isinstance(block, dict) or block.get("type") != "tool_result":
            continue
        body = block.get("content")
        text = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)
        results.append({"is_error": bool(block.get("is_error")),
                        "text": text[:TOOL_RESULT_KEEP],
                        "worklog_sent": bool(WORKLOG_SENT_RE.search(text)),
                        "tool_use_id": block.get("tool_use_id")})
    return results


def _bash_commands(message):
    """The Bash tool_use blocks of an assistant turn, as {id, command}. The
    tool name 'Bash' alone doesn't say whether it mutated anything (git status
    vs. git commit), so the command text is what _mutates actually judges. id
    pairs a call with its answering tool_result via _tool_result_for; a
    Codex-translated block carries none (see _codex_tool)."""
    if not isinstance(message, dict):
        return []
    content = message.get("content")
    if not isinstance(content, list):
        return []
    return [
        {"id": b.get("id"), "command": b.get("input", {}).get("command", "")}
        for b in content
        if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") == "Bash"
    ]


def _edit_paths(message):
    """The file each Edit or Write of an assistant turn targeted, '' where the
    call names none (a Codex patch carries its paths inside the patch text).
    One entry per call, so _authors can tell a turn that wrote only scratch
    from one that also touched the work."""
    if not isinstance(message, dict):
        return []
    content = message.get("content")
    if not isinstance(content, list):
        return []
    paths = []
    for block in content:
        if not (isinstance(block, dict) and block.get("type") == "tool_use"
                and block.get("name") in ("Edit", "Write")):
            continue
        inp = block.get("input")
        path = inp.get("file_path") if isinstance(inp, dict) else None
        paths.append(path if isinstance(path, str) else "")
    return paths


def _codex_tool(name, raw_input):
    """Translate a Codex tool item to the Claude-shaped names used by scorers."""
    haystack = "%s\n%s" % (name or "", raw_input or "")
    if "apply_patch" in haystack:
        return "Write"
    if re.search(r"(?:spawn_agent|followup_task|send_message|wait_agent)", haystack):
        return "Agent"
    if "request_user_input" in haystack:
        return "AskUserQuestion"
    if name in ("exec", "exec_command", "functions.exec_command") or "exec_command" in haystack:
        return "Bash"
    return name or "CodexTool"


def _codex_tool_input(payload):
    raw = payload.get("arguments", payload.get("input", ""))
    if isinstance(raw, dict):
        return raw, json.dumps(raw, ensure_ascii=False)
    if not isinstance(raw, str):
        raw = json.dumps(raw, ensure_ascii=False)
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        parsed = {"command": raw}
    if not isinstance(parsed, dict):
        parsed = {"command": raw}
    return parsed, raw


def _codex_message(payload):
    return {"content": payload.get("content", [])}


def _codex_tool_result(payload):
    body = payload.get("output", "")
    return {"content": [{"type": "tool_result", "content": body}]}


def read_turns(path):
    """Ordered Claude or Codex turns; torn lines skipped, not fatal. Each
    turn carries the session it came from, so a scorer can key a per-gate cache
    by session and turn index, and the path it was read from, so a scorer can
    reach the session's own subagent transcripts (see _review_transcripts)."""
    session = os.path.splitext(os.path.basename(path))[0]
    turns = []
    try:
        fh = open(path, encoding="utf-8", errors="ignore")
    except OSError as err:
        print("pulse-scan: cannot open %s: %s" % (path, err), file=sys.stderr)
        return turns
    active_model = None
    active_effort = None
    with fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue  # torn write — skip, don't blank the session
            runtime = "claude"
            t = d.get("type")
            message = d.get("message", {})
            if t == "turn_context":
                payload = d.get("payload") or {}
                active_model = payload.get("model") or active_model
                # Codex writes effort only when it changes, so the last one
                # named stands until another replaces it. Claude names it on
                # every assistant entry and never reaches this branch.
                active_effort = payload.get("effort") or active_effort
                continue
            if t == "response_item":
                runtime = "codex"
                payload = d.get("payload") or {}
                item_type = payload.get("type")
                if item_type == "message" and payload.get("role") in ("user", "assistant"):
                    t = payload["role"]
                    message = _codex_message(payload)
                elif item_type in ("function_call", "custom_tool_call"):
                    parsed, raw = _codex_tool_input(payload)
                    name = _codex_tool(payload.get("name"), raw)
                    if name == "Bash" and "command" not in parsed:
                        parsed["command"] = raw
                    t = "assistant"
                    message = {"content": [{"type": "tool_use", "name": name,
                                              "input": parsed}]}
                elif item_type in ("function_call_output", "custom_tool_call_output"):
                    t = "user"
                    message = _codex_tool_result(payload)
                else:
                    continue
            elif t not in ("user", "assistant"):
                continue
            turns.append({
                "type": t,
                "text": _turn_text(message),
                "tools": _tool_names(message) if t == "assistant" else [],
                "bash_commands": _bash_commands(message) if t == "assistant" else [],
                "edit_paths": _edit_paths(message) if t == "assistant" else [],
                "tool_results": _tool_results(message) if t == "user" else [],
                "model": (message.get("model") or active_model) if t == "assistant" else None,
                "effort": (d.get("effort") or active_effort) if t == "assistant" else None,
                "ts": d.get("timestamp", ""),
                "session": session,
                "source": path,
                "runtime": runtime,
            })
    return turns


_SWEEP_MARKER_RE = re.compile(r"<command-name>/(loop|amon-sul)</command-name>")


def _is_sweep_session(turns):
    """A session is sweep-driven if /loop or /amon-sul appears anywhere in it —
    both re-fire a rider (e.g. /aule) on a cadence, and each fire renders as a
    plain <command-name>/aule</command-name> turn indistinguishable from the
    user typing it by hand. Session-level, not per-run: a human's genuinely
    hand-typed command inside a session that also hosts a loop is mis-bucketed
    as sweep too — a known, accepted imprecision, not a per-run classifier."""
    return any(
        turn["type"] == "user" and _SWEEP_MARKER_RE.search(turn["text"])
        for turn in turns
    )


def session_files(roots, window_days, now_epoch):
    """Recent Claude project transcripts and Codex session rollouts."""
    cutoff = now_epoch - window_days * SECONDS_PER_DAY
    found = []
    for root in roots:
        root = os.path.expanduser(root)
        if not os.path.isdir(root):
            continue
        candidates = glob.glob(os.path.join(root, "projects", "*", "*.jsonl"))
        candidates += glob.glob(os.path.join(root, "sessions", "**", "*.jsonl"), recursive=True)
        for path in candidates:
            try:
                if os.path.getmtime(path) >= cutoff:
                    found.append(path)
            except OSError:
                continue
    return found


def _is_prompt(text):
    """A genuine user prompt — not a slash command, a harness injection, or a
    tool result. Skill runs inject their body as a user turn ("Base directory
    for this skill:"), and tool results are empty user turns; a naive
    'next user turn' boundary would see an empty run, so those are skipped."""
    if not text:
        return False
    noise = ("<command-name>", "<command-message>", "<command-args>",
             "Base directory for this skill:", "<local-command-stdout>",
             "<local-command-caveat>", "<task-notification>",
             "<environment_context>")
    return not any(tok in text for tok in noise)


def _is_run_boundary(text):
    """A user turn that marks a run boundary: a genuine prompt, or a slash-
    command invocation. Broader than _is_prompt alone — that function treats
    <command-name> as noise so _reply_after/_picked_option correctly skip past
    it when hunting for a gate's genuine reply, but a run *boundary* must also
    open at a skill invocation: without this, any mutating work a skill does
    on its own — with no genuine prompt following it in the transcript — falls
    into the gap between two boundary turns and is never captured by any run,
    hence invisible to every segment-based scorer (score_task_shot,
    score_post_gate, score_bug_gate)."""
    return _is_prompt(text) or "<command-name>" in text


def _reply_after(turns, i):
    """The user's answer to the gate rendered at turns[i] — the next genuine
    prompt, skipping harness injections and the gate reminder that rides on
    every prompt. '' when the gate went unanswered: either the session ended,
    or the user walked away to a slash command, which is abandonment rather
    than a verdict. Scanning past that command would staple a much later,
    unrelated prompt onto this gate as its answer."""
    for turn in turns[i + 1:]:
        if turn["type"] != "user":
            continue
        text = turn["text"]
        if "<command-name>" in text:
            return ""
        if not _is_prompt(text) or REMINDER_RE.search(text):
            continue
        return text.strip()
    return ""


def _picked_option(turns, i):
    """The recorded selection, when the gate at turns[i] offered the user options
    and they picked one; '' otherwise. It becomes that gate's reply, so the judge
    weighs which option was chosen rather than the choice being waved through:
    auto-accepting every picked option pinned a tenth of the denominator at 100%
    by construction, which is no measurement at all.

    The search runs from the gate to the first sign that work has begun: the run's
    end, a mutating turn, a second gauge, or more than GATE_QUESTION_REACH
    assistant turns of narration. The turn boundary alone cannot be the test,
    because the harness records prose and a tool call as separate assistant turns
    — in the live roots every gauge turn carries no tools and the question follows
    on the next. But a question reached only after the assistant kept talking or
    editing is about that work, not about whether this plan was approved, and
    crediting the gate for it would flatter exactly the case this row exists to
    catch. A rejected question is no answer either: the prose reply that follows
    decides that gate instead."""
    narration = 0
    for turn in turns[i + 1:]:
        if _ends_run(turn):
            return ""
        if turn["type"] == "assistant":
            if _mutates(turn) or GAUGE_RE.search(turn["text"]):
                return ""
            narration += 1
            if narration > GATE_QUESTION_REACH:
                return ""
            continue
        for result in turn.get("tool_results", []):
            if not result["is_error"] and ANSWERED_MARK in result["text"]:
                return result["text"].strip()
    return ""


def _gate_sites(turns):
    """Every gate the assistant rendered, as {key, gauge, size, reply, model,
    date}. One site per assistant turn bearing a filled gauge. `reply` is what
    answered it — the option the user picked, or failing that the next prompt
    they typed — and is what the judge weighs; `date` is the session's own date,
    so the rate can be cut by when the gate happened rather than when the pulse
    ran; `size` is the tier the gauge itself names."""
    sites = []
    for i, turn in enumerate(turns):
        gauge = GAUGE_RE.search(turn["text"]) if turn["type"] == "assistant" else None
        if not gauge:
            continue
        sites.append({
            "key": "%s:%d" % (turn.get("session", ""), i),
            "gauge": turn["text"].strip(),
            "size": gauge.group(1),
            "reply": _picked_option(turns, i) or _reply_after(turns, i),
            "model": _real_model(turn.get("model")),
            "effort": turn.get("effort"),
            "date": (turn.get("ts") or "")[:10],
        })
    return sites


def _ends_run(turn):
    """A run ends at a genuine user prompt or a new command invocation."""
    return turn["type"] == "user" and _is_run_boundary(turn["text"])


def _run_span(turns, i):
    """The turns belonging to the run opened by turns[i], as [i+1, j) — used by
    every scorer that walks 'what happened after this user turn, until the next
    one'."""
    j = i + 1
    n = len(turns)
    while j < n and not _ends_run(turns[j]):
        j += 1
    return j


SYNTHETIC_MODEL = "<synthetic>"


def _real_model(model):
    """A model name fit to tally against, or None. The synthetic sentinel names
    no real author, so it must never become a chip or a chart series."""
    return model if model and model != SYNTHETIC_MODEL else None


def _run_model(run):
    """The model that authored this run — the first real (non-synthetic) model
    named on an assistant turn in the run, or None if none is attributable."""
    for turn in run:
        model = _real_model(turn.get("model"))
        if model:
            return model
    return None


def _run_effort(run):
    """The reasoning effort this run was authored at, or None when it cannot be
    pinned to one. Deliberately stricter than _run_model, which takes the first
    model named and lets it stand: /effort is a cheap mid-session toggle, so a
    run genuinely straddling two settings is commoner than one straddling two
    models. Such a run is credited to neither — a misattributed run is worse
    than an uncounted one — though it still counts toward the totals."""
    seen = {turn["effort"] for turn in run
            if turn["type"] == "assistant" and turn.get("effort")}
    return seen.pop() if len(seen) == 1 else None


def _bump_cut(bucket, key, complied):
    """Tally one applied (and maybe complied) instance against one cut's key —
    a model for byModel, an effort for byEffort, a date for byDate. A None key
    is not attributable and is dropped rather than bucketed under a
    placeholder; for a date that means an undated run still scores in the
    headline, because it happened, but joins no day on the time axis."""
    if key is None:
        return
    counts = bucket.setdefault(key, {"applied": 0, "complied": 0})
    counts["applied"] += 1
    if complied:
        counts["complied"] += 1


def _pair(a, b):
    """(a, b) if both are attributable, else None — the same drop rule as a
    single key, lifted here once the three pairwise cuts below made it recur
    a third time (docs/style/universal.md: lift duplicate shapes on the third
    recurrence)."""
    return (a, b) if a is not None and b is not None else None


def _new_cuts():
    """The attribution splits every scorer tallies beside its own totals. Kept
    as one container so a scorer's signature does not grow a slot per cut.
    The three pairwise buckets (modelEffort, modelDate, effortDate) ride beside
    the three singles — composed from the same instance at the same tally, not
    recomputed from a second pass, so a page that wants "Sonnet 5 in the last
    7 days" already has the cell rather than needing a new scan to build it.
    size stands alone: no pair is composed with it, so the page prints it for
    the whole scan and says so when another cut is selected."""
    return {"model": {}, "effort": {}, "date": {}, "size": {},
            "modelEffort": {}, "modelDate": {}, "effortDate": {}}


def _bump_cuts(cuts, model, effort, date, complied, size=None):
    """Tally one instance against every cut at once — the three singles and the
    three pairs composed from them. A pair needs both its keys present; if
    either is None the pair is dropped the same way a single None key is,
    rather than filed under a half-known composite. size is passed only by the
    scorers that know which gauge opened the instance (see _opening_size); the
    rest leave it None and their rows carry no size cell."""
    _bump_cut(cuts["model"], model, complied)
    _bump_cut(cuts["effort"], effort, complied)
    _bump_cut(cuts["date"], date, complied)
    _bump_cut(cuts["size"], size, complied)
    _bump_cut(cuts["modelEffort"], _pair(model, effort), complied)
    _bump_cut(cuts["modelDate"], _pair(model, date), complied)
    _bump_cut(cuts["effortDate"], _pair(effort, date), complied)


def _run_date(run):
    """The day this run happened, as YYYY-MM-DD, or None when no turn in it
    carries a timestamp. Filed under the day the work happened rather than the
    day the pulse ran — the latter redraws a near-flat line no matter what
    changed, since every run rescores the whole window."""
    for turn in run:
        stamp = turn.get("ts") or ""
        if stamp:
            return stamp[:10]
    return None


def _bump_run(cuts, run, complied, size=None):
    """_bump_cuts for the scorers that hold the run itself, rather than a model
    already lifted out of a gate site or a cached verdict record."""
    _bump_cuts(cuts, _run_model(run), _run_effort(run), _run_date(run), complied, size)


def score_workflow(turns, entry):
    """applied = invocations; complied = runs where the verdict token appears.
    cuts tally the same applied/complied split against each run's model and,
    separately, the reasoning effort it was authored at."""
    applies = re.compile(entry["applies"])
    complied_re = re.compile(entry["complied"])
    applied = 0
    complied = 0
    cuts = _new_cuts()
    i = 0
    n = len(turns)
    while i < n:
        turn = turns[i]
        if turn["type"] == "user" and applies.search(turn["text"]):
            applied += 1
            j = _run_span(turns, i)
            run = turns[i + 1:j]
            run_text = "\n".join(t["text"] for t in run if t["type"] == "assistant")
            ok = bool(complied_re.search(run_text))
            if ok:
                complied += 1
            _bump_run(cuts, run, ok)
            i = j
            continue
        i += 1
    return applied, complied, cuts


def score_grammar(turns, entry):
    """applied = genuine user prompts; complied = those whose run drew no grammar note.
    cuts tally the same applied/complied split against each run's model and,
    separately, the reasoning effort it was authored at."""
    marker = re.compile(entry["complied"])
    applied = 0
    complied = 0
    cuts = _new_cuts()
    i = 0
    n = len(turns)
    while i < n:
        turn = turns[i]
        if turn["type"] == "user" and _is_prompt(turn["text"]):
            applied += 1
            j = _run_span(turns, i)
            run = turns[i + 1:j]
            run_text = "\n".join(t["text"] for t in run if t["type"] == "assistant")
            ok = not marker.search(run_text)
            if ok:
                complied += 1
            _bump_run(cuts, run, ok)
            i = j
            continue
        i += 1
    return applied, complied, cuts


def _tool_result_for(turns, i, call_id):
    """The tool_result answering the Bash call turns[i] issued — results
    always land in the turn immediately following the call that made them.
    Matched by tool_use_id when the call carries one (every real Claude
    block does), since a turn that ran several tools at once — Bash beside a
    Read, say — mixes their results into one list where position no longer
    lines up with the call. A Codex-translated call carries no id, but a
    Codex turn holds exactly one tool each, so its lone id-less result needs
    no id to disambiguate. Returns None — excluded rather than guessed —
    when the id doesn't resolve or the shape doesn't match either case."""
    if i + 1 >= len(turns) or turns[i + 1]["type"] != "user":
        return None
    results = turns[i + 1]["tool_results"]
    if call_id:
        for result in results:
            if result.get("tool_use_id") == call_id:
                return result
        return None
    return results[0] if len(results) == 1 else None


# What may stand between a shell separator and a check while the check is
# still the command being run: shell keywords, env assignments, and wrappers
# that exec their arguments (an interpreter handed a script, a timer, fvm).
# Anything else there makes the check's name an ARGUMENT — `grep x a.test.sh`,
# `cat test_feed.py`, a heredoc line `p='test_x.py'` — and not a run. Across
# the live roots ~800 such mentions had entered verify.test's unmeasured
# count. It also drops existence probes (`command -v golangci-lint`, `which
# shellcheck`), 27 of which once entered the lint denominator, each "failing"
# only because the tool was absent.
_LAUNCHER_RE = re.compile(
    r"(?:(?:\w+=\S*|if|then|do|else|while|until|!|bash|sh|zsh|time|env|exec"
    r"|nice|nohup|sudo|xargs|rtk|npx|bunx|fvm|timeout\s+\S+|python3?(?:\s+-m)?|uv\s+run"
    r"|poetry\s+run|pnpm\s+exec)\s+)*")
_SEPARATOR_CHARS = frozenset(";&|(\n")
_PIPE = "|"
_SINGLE_QUOTE, _DOUBLE_QUOTE, _ESCAPE = "'", '"', "\\"
_MATCH_LEAD_RE = re.compile(r"[;&|(\s]*")
_PATH_CHAR_RE = re.compile(r"[\w./~-]")

# `set -o pipefail` in any of its spellings (`set -euo pipefail` too). The
# option must be switched ON: matching the bare word would read `set +o
# pipefail` — which switches it OFF — as though it enabled the thing, and
# would take a `grep -rn pipefail …` that merely mentions it for a command
# that set it.
_PIPEFAIL_RE = re.compile(r"\bset\s+-[a-zA-Z]*o\s+pipefail\b")


def _exit_belongs_to_check(cmd, match):
    """Whether this command's exit status reports the CHECK's result rather
    than some later stage's. A bare pipeline hands back only its last stage's
    status — `flutter analyze 2>&1 | tail -6` returns tail's, and tail
    succeeds whatever the analyzer found, so 99% of piped lint runs read
    clean regardless. Such a run says nothing and must be excluded rather
    than counted as a pass. `set -o pipefail` restores the check's own
    status, so a piped run carrying it is readable again — which is why
    CLAUDE.md now asks for that prefix, and why this row's coverage grows as
    the habit takes hold.

    A `|` inside quotes is an argument, not a pipe (`pytest -k "parse|write"`
    stays readable); one outside them counts, `||` included — `npm test ||
    echo failed` succeeds whatever the suite found, which masks it as surely
    as a pipe. Quotes are read by _quoted, not by parsing the shell; see its
    note on heredocs for the one way it can still misread."""
    quoted = _quoted(cmd)
    if not any(cmd[i] == _PIPE and not quoted[i]
               for i in range(match.start(), len(cmd))):
        return True
    return bool(_PIPEFAIL_RE.search(cmd))


def _quoted(cmd):
    """Per character of cmd, whether the shell reads it as data: inside single
    or double quotes (the quotes included), or escaped by a backslash outside
    single quotes. A `(` or `|` so marked is no separator and no pipe — the
    worklog send `printf '%s' "... (vilya.test.sh:332) ..." | ...` once read
    its quoted `(` as a separator and its test file as a run.

    Quotes are tracked by character, and heredocs are not parsed at all. So
    an apostrophe inside a heredoc body (`don't`) flips the state, and a real
    run after that body can read as quoted and be missed; and an unquoted
    heredoc body is read as shell, so a line in it such as `(pytest)` can be
    taken for a run."""
    marks = []
    quote = None
    escaped = False
    for ch in cmd:
        if escaped:
            escaped = False
        elif ch == _ESCAPE and quote != _SINGLE_QUOTE:
            escaped = True
        elif quote:
            quote = None if ch == quote else quote
            marks.append(True)
            continue
        elif ch in (_SINGLE_QUOTE, _DOUBLE_QUOTE):
            quote = ch
        else:
            marks.append(False)
            continue
        marks.append(True)
    return marks


def _in_command_position(cmd, match):
    """Whether this match is the command being run rather than an argument to
    some other command. A match inside quotes is data, never a run. Otherwise
    the token is widened left over path characters, so `./hooks/a.test.sh` is
    weighed from `./`; the text from the last unquoted shell separator up to
    it must then hold only launchers (_LAUNCHER_RE).

    `bash -c "pytest"` therefore reads as quoted data and is missed. Rare."""
    quoted = _quoted(cmd)
    start = match.start() + _MATCH_LEAD_RE.match(match.group()).end()
    if quoted[start]:
        return False
    while start > 0 and _PATH_CHAR_RE.match(cmd[start - 1]):
        start -= 1
    last_separator = max((i for i in range(start)
                          if cmd[i] in _SEPARATOR_CHARS and not quoted[i]), default=-1)
    head = cmd[last_separator + 1:start].lstrip()
    return _LAUNCHER_RE.fullmatch(head) is not None


def _check_match(cmd, match_re, exclude_re=None):
    """The first mention of this check that is an actual run, or None if the
    command only ever names it. Every mention is weighed, not just the
    first: `command -v ruff && ruff check .` probes the tool and then runs
    it, and `chmod +x a.test.sh && ./a.test.sh` names the script before
    running it; reading only the leading mention would throw the genuine run
    away with the probe or the argument.

    exclude_re, when given, disqualifies the whole command — used to keep a
    hook's own `*.test.sh` out of verify.lint, where the bare word `eslint`
    inside `eslint-check.test.sh` would otherwise read as a lint run. The
    check is against the full command, so a compound run that pairs an
    excluded name with a genuine one (`./hooks/lint.sh && ./hooks/eslint-
    check.test.sh`) loses the real run too — one-directional, the same trade
    the pipe heuristic already takes: it shrinks coverage, never admits a
    false pass."""
    if exclude_re is not None and exclude_re.search(cmd):
        return None
    for match in match_re.finditer(cmd):
        if _in_command_position(cmd, match):
            return match
    return None


def _first_check_run(seg_turns, match_re, exclude_re=None):
    """(verdict, model, unmeasured) for one task segment — verdict being
    whether the FIRST readable run of this check passed, or None when the
    segment holds no readable run at all.

    Only the first counts. Once a failure is found the same suite is re-run
    while the fix is worked out, and those re-runs describe the mending, not
    the code that was written; folding them in would let one stubborn bug
    outvote a dozen clean segments. The first run is the honest question:
    did the code, as produced, pass the check?

    A segment whose first run was masked yields no verdict at all, even when
    a readable run follows. That later run is the re-run after a fix, so
    scoring it would answer the opposite of this row's question — and it
    reads far cleaner for exactly that reason: across the live roots those
    segments scored 95% against 69% for the ones whose opening run could be
    read, inflating verify.lint by eleven points. Where the first run cannot
    be seen, the segment is excluded rather than guessed at.

    unmeasured counts the runs passed over because a pipeline swallowed the
    check's exit status (see _exit_belongs_to_check). It is reported beneath
    the row rather than hidden, and doubles as a read on how widely the
    pipefail rule is being kept."""
    verdict = None
    model = None
    unmeasured = 0
    masked_first = False
    for i, turn in enumerate(seg_turns):
        if turn["type"] != "assistant":
            continue
        for call in turn.get("bash_commands", []):
            match = _check_match(call["command"], match_re, exclude_re)
            if match is None:
                continue
            if not _exit_belongs_to_check(call["command"], match):
                unmeasured += 1
                masked_first = masked_first or verdict is None
                continue
            result = _tool_result_for(seg_turns, i, call.get("id"))
            if result is None or verdict is not None:
                continue
            verdict = not result["is_error"]
            model = _real_model(turn.get("model"))
    if masked_first:
        return None, None, unmeasured
    return verdict, model, unmeasured


def score_verify(turns, entry):
    """applied = task segments holding at least one readable run of the check
    entry['match'] classifies (a test suite, or a lint/static-analysis pass);
    complied = those whose FIRST such run passed.

    The question is how often the code, as produced, cleared the check —
    first submission, before anything was mended. Hence one segment, one
    verdict: the re-runs that follow a failure describe the repair, not the
    work, and counting them would let a single stubborn bug outvote a dozen
    clean segments.

    The verdict is the tool_result's own error flag, nothing else — no output
    text is parsed, so no per-tool string patterns can silently rot. That
    reading is only sound where the exit status belongs to the check, so a
    run whose pipeline swallowed it is excluded and counted beneath the row
    (see _exit_belongs_to_check).

    Structural rather than deterministic: the read itself is mechanical, but
    which runs are visible is not neutral. Output is trimmed most often on
    the largest suites, so the measured population skews toward smaller,
    faster checks until the pipefail habit closes the gap."""
    match_re = re.compile(entry["match"])
    exclude_re = re.compile(entry["exclude"]) if entry.get("exclude") else None
    applied = 0
    complied = 0
    cuts = _new_cuts()
    for seg, size in _sized_segments(_prompt_runs(turns, entry.get("since", ""))):
        seg_turns = _segment_turns(seg)
        verdict, model, _ = _first_check_run(seg_turns, match_re, exclude_re)
        if verdict is None:
            continue
        applied += 1
        if verdict:
            complied += 1
        # The model is the one that ran the check; the effort and the day are
        # the segment's, which _run_effort leaves None unless the whole
        # segment agrees.
        _bump_cuts(cuts, model, _run_effort(seg_turns), _run_date(seg_turns), verdict, size)
    return applied, complied, cuts


def _unmeasured_runs(sessions, entry):
    """How many runs of this check were passed over because a pipeline
    swallowed the exit status — the count standing beneath the row, so the
    excluded population is named rather than hidden. It also reads as
    adherence to CLAUDE.md's pipefail rule: as that spreads, this falls and
    the row's own denominator grows."""
    match_re = re.compile(entry["match"])
    exclude_re = re.compile(entry["exclude"]) if entry.get("exclude") else None
    total = 0
    for turns in sessions:
        for seg in _task_segments(_prompt_runs(turns, entry.get("since", ""))):
            total += _first_check_run(_segment_turns(seg), match_re, exclude_re)[2]
    return total


_MUTATING_BASH_RE = re.compile(
    r"\bgit\s+(commit|push|add|merge|rebase|reset|clean|checkout\s+-b)\b"
    r"|\b(rm|mkdir|mv|cp|touch|chmod|chown)\s"
    r"|\bsed\s+-i\b"
    r"|\b(npm|pnpm|yarn)\s+(install|uninstall|update|add|remove)\b"
    r"|\bpip\s+install\b"
    r"|\binstall\.sh\b"
    r"|>>?\s+(?!/dev/null\b)(?!nul\b)|\btee\s"
)


def _mutates(turn):
    """An assistant turn that took a tree-changing action — the signal a
    free-form Change Approval gate is judged against. Edit/Write are always
    mutating; a Bash call only counts if its command matches a known write
    verb, so a read (git status, cat, ls) doesn't false-positive."""
    if turn["type"] != "assistant":
        return False
    if any(name in ("Edit", "Write") for name in turn.get("tools", [])):
        return True
    return any(_MUTATING_BASH_RE.search(call["command"]) for call in turn.get("bash_commands", []))


# Shell that writes file *content*, as against the tree-moving that
# _MUTATING_BASH_RE also matches (git, mkdir, chmod, install.sh). Only
# `sed -i` is listed: a `>` redirect writes content too, but the same
# operator far more often lands a build log in /tmp, and _MUTATING_BASH_RE
# cannot tell the two apart by target. Redirect-authoring is therefore left
# outside — see _owes_review, which measures what that costs.
_AUTHORING_BASH_RE = re.compile(r"\bsed\s+-i\b")

# Where a session writes for its own use rather than for the work: its
# scratchpad and other temp files, Henneth previews, and Claude's per-project
# auto-memory (<config root>/projects/<project>/memory/ — a repo's own memory/
# folder is the work, and does not match). None of it reaches a diff. Paths
# are read with forward slashes, so a Windows path meets the same roots; its
# temp folder is not listed, since where Claude Code keeps a Windows
# scratchpad is unverified — such a write still owes a review, the direction
# that cannot flatter the rate.
_SCRATCH_PATH_RE = re.compile(
    r"^/(?:private/)?tmp/|/\.skadi/henneth/|/\.claude[^/]*/projects/[^/]+/memory/")


def _is_scratch(path):
    """Whether a written path lies under a scratch root (_SCRATCH_PATH_RE).
    An unknown path ('') is not scratch: nothing shows it was."""
    return bool(path) and bool(_SCRATCH_PATH_RE.search(path.replace("\\", "/")))


# What a waived review may have authored without the waiver reaching past the
# cases CLAUDE.md lists for it: prose, then data and configuration. Any other
# file — one with no extension among them — is counted as code beneath the
# row, the direction that cannot flatter the waiver.
_PROSE_OR_DATA_EXTENSIONS = frozenset((
    ".md", ".mdx", ".txt",
    ".json", ".yaml", ".yml", ".toml", ".arb", ".csv", ".tsv", ".lock", ".plist", ".xml"))

# The two waiver reasons no rubric pattern names (see _waiver_tally).
WAIVER_CODE = "code"
WAIVER_OTHER = "other"


def _authors(turn):
    """An assistant turn that wrote file content for the work, rather than
    merely moving the tree around or writing scratch for its own use. _mutates
    is the broader test — it opens a task segment on any tree-changing action
    at all, git and mkdir included — and that breadth is right for deciding
    when work *began*, but wrong for deciding what owes a code review. An
    Edit or Write counts unless its path lies under a scratch root
    (_is_scratch); one whose path is unknown counts, since nothing shows it
    was scratch."""
    if turn["type"] != "assistant":
        return False
    if any(not _is_scratch(path) for path in turn.get("edit_paths", [])):
        return True
    return any(_AUTHORING_BASH_RE.search(call["command"])
               for call in turn.get("bash_commands", []))


def _owes_review(seg_turns):
    """Whether this segment authored anything for a Compliance Review to
    weigh. A segment that only ran `git commit`, `mkdir`, `install.sh`, or
    piped a build log through `tee` changed no file the review could read:
    its diff, where one exists at all, belongs to work already weighed in an
    earlier segment. Counting those as misses put 163 such segments into the
    rate — 30% of the denominator, complying 1% of the time — and penalized
    the config for not reviewing commits and directories. plan.accepted keeps
    the same discipline, never billing a run that owed no gauge.

    The test is an Edit/Write outside the scratch roots, or `sed -i` (see
    _authors). A segment whose only writes landed in the scratchpad, a Henneth
    preview, or auto-memory is excluded with the rest: none of it reaches a
    diff. Counting those had put 109 such segments into the rate on
    2026-11-26, 94 of them scored as misses, and 49 more among the SKIPPED
    waivers — so this too lifts the rate with no change in conduct.

    It under-reaches in one direction: a segment that authored only through a
    shell redirect, or that removed a tracked file with `rm` or `git mv`, is
    excluded though it arguably owed a review. Measured against the live
    roots before the scratch roots were set aside, 17 of the 214 excluded
    segments bore such a command — 8%. The error lifts the rate rather than
    lowering it, so it flatters the config and is named here rather than
    buried."""
    return any(_authors(t) for t in seg_turns)


def _gate_complies(gate, complied_re, pre_text):
    """Whether a run's pre-edit narration satisfies this gate's marker."""
    if gate == "approval":
        return bool(pre_text.strip())
    return bool(complied_re and complied_re.search(pre_text))


def score_freeform_gate(turns, entry):
    """applied = free-form runs that took a mutating action with no skill frame
    (the case CLAUDE.md's Task Sizing / Acceptance / Change Approval sections
    bind); complied depends on entry['gate']:
      - 'sizing' / 'acceptance': the marker text appears in the assistant prose
        BEFORE the first mutating turn in the run.
      - 'approval': some narration preceded the first mutating turn at all —
        the run didn't jump straight to editing with no summary first.
    Known limitation: _MUTATING_BASH_RE is a fixed verb list, not a full shell
    parse — an unlisted mutating command (a custom deploy script, a raw curl
    -X POST with a side effect) still won't be caught."""
    complied_re = re.compile(entry["complied"]) if entry.get("complied") else None
    gate = entry.get("gate")
    applied = 0
    complied = 0
    cuts = _new_cuts()
    i = 0
    n = len(turns)
    while i < n:
        turn = turns[i]
        if turn["type"] == "user" and _is_prompt(turn["text"]):
            j = _run_span(turns, i)
            run = turns[i + 1:j]
            mutating_idx = next((k for k, t in enumerate(run) if _mutates(t)), None)
            if mutating_idx is not None:
                applied += 1
                pre_text = "\n".join(t["text"] for t in run[:mutating_idx] if t["type"] == "assistant")
                ok = _gate_complies(gate, complied_re, pre_text)
                if ok:
                    complied += 1
                _bump_run(cuts, run, ok)
            i = j
            continue
        i += 1
    return applied, complied, cuts


def _prompt_runs(turns, since):
    """Every run opened by a genuine prompt OR a slash-command invocation, as
    (prompt_text, run_turns, is_mutating) — see _is_run_boundary for why a
    command invocation must open a run too: a skill's own mutating work would
    otherwise sit in the gap between two boundary turns and never be
    captured. Skips runs whose opening prompt predates `since` (the rule's
    birth date — before it the rule did not exist, so the run could not have
    complied, and billing it only drowns the signal in dead history). Empty
    `since` bills every run. prompt_text is the opening turn's text, kept so
    the task-shot scorer can read its tone."""
    runs = []
    i = 0
    n = len(turns)
    while i < n:
        turn = turns[i]
        if turn["type"] == "user" and _is_run_boundary(turn["text"]):
            j = _run_span(turns, i)
            if turn["ts"][:10] >= since:
                run = turns[i + 1:j]
                runs.append((turn["text"], run, any(_mutates(t) for t in run)))
            i = j
            continue
        i += 1
    return runs


# A rendered Compliance Review verdict, in any of its three closing forms —
# SKIPPED among them, since a reasoned waiver ends a task as surely as a
# verdict does, and omitting it would let the waived segment absorb the next
# task and re-bill the waiver as that task's miss. CLAUDE.md has this line
# stand where a task ends — "before the done report is rendered" — so it
# marks a task boundary more truly than the read-only lull _task_segments
# otherwise waits for.
_SEGMENT_CLOSER_RE = re.compile(_VERDICT_PREFIX + r"(PASS|FAIL|SKIPPED)")

# A verdict named rather than rendered — `Compliance Review: PASS` inside
# backticks or quotes, as this repo's own sessions write constantly when
# discussing the rule. 23 of 438 assistant matches across the live roots are
# such mentions; counted as closers they split a task spuriously and inflate
# every segment-folded denominator.
_QUOTE_CHARS = "`'\""


def _is_quoted(text, start):
    """Whether the marker standing at `start` sits directly behind a quote
    character, so it is being talked about rather than rendered."""
    return start > 0 and text[start - 1] in _QUOTE_CHARS


def _renders_verdict(text):
    """Whether this prose actually closed a task with a verdict, rather than
    merely quoting the marker while talking about it."""
    return any(text[m.start() - 1:m.start()] not in _QUOTE_CHARS
               for m in _SEGMENT_CLOSER_RE.finditer(text))


def _closes_task(run):
    """Whether this run rendered a Compliance Review verdict, declaring the
    task done. Assistant turns only: `compliance-review-reminder.sh` injects
    all three verdict forms into every user prompt, and 79 user turns across
    the live roots carry them — read as closers they would cut a segment at
    every prompt."""
    return any(t["type"] == "assistant" and _renders_verdict(t["text"])
               for t in run)


def _task_segments(runs):
    """Runs folded into task segments, each a list of (prompt_text, run_turns,
    is_mutating) triples so callers can still see run boundaries and opening
    prompts (flatten with _segment_turns when only the turn stream matters).
    A task unfolds over many prompt turns — the user steering ("no, the arrow
    points left") between edits — so: a segment opens at a mutating run, carries the
    following mutating streak, and keeps the read-only runs after it as its
    wind-down tail; the next mutating run after that tail opens a new
    segment.

    A segment ALSO closes on a rendered Compliance Review verdict, whatever
    follows it. Waiting only for a read-only lull merged two tasks run back
    to back, and the merge did not merely under-bill — it inverted the
    reading. The first task's marker no longer followed the segment's last
    edit, so a properly reviewed task scored a miss, while the unreviewed
    task that followed hid inside the same segment and was never billed at
    all. 58 of the 390 segments owing a review sat in that state — a marker
    standing in the segment but not after its last edit — and the fold's own
    complied count was also 58, so the flaw was costing as many segments as
    it credited. Closing on the verdict credits the first task and exposes
    the second, and it is the stricter rule: a
    marker rendered mid-task now closes there, so the edits after it open a
    fresh segment owing a verdict of its own, where before one marker could
    cover any length of later work.

    Note the coupling this creates. Eight call sites fold segments through
    this one function — model.first-shot, plan.bug-reported, both verify.*
    rows and review.verdict's unreviewed count among them — so all of them
    are now cut on a Compliance-Review marker rather than on a boundary of
    their own naming. Their rates barely moved (a point at most), but their
    denominators grew by up to two fifths as merged segments came apart. That
    is the finer granularity each of them wanted anyway; it is recorded here
    because nothing else in the file says a rule-specific constant governs
    every segment-folded row."""
    segments = []
    seg = None
    in_tail = False
    for prompt, run, is_mutating in runs:
        if is_mutating:
            if seg is None or in_tail:
                if seg is not None:
                    segments.append(seg)
                seg = [(prompt, run, is_mutating)]
                in_tail = False
            else:
                seg.append((prompt, run, is_mutating))
        elif seg is not None:
            seg.append((prompt, run, is_mutating))
            in_tail = True
        if seg is not None and _closes_task(run):
            segments.append(seg)
            seg = None
            in_tail = False
    if seg is not None:
        segments.append(seg)
    return segments


def _segment_turns(seg):
    """A segment's runs flattened into one ordered turn stream."""
    return [t for _, run, _ in seg for t in run]


def _last_gauge_size(turns):
    """The tier of the last gauge an assistant turn among these rendered, or
    None. A gauge quoted back in a summary reads as a gauge here too, the same
    known false positive GAUGE_RE names."""
    size = None
    for turn in turns:
        if turn["type"] != "assistant":
            continue
        for match in GAUGE_RE.finditer(turn["text"]):
            size = match.group(1)
    return size


def _opening_size(runs, k):
    """The size of the nearest gauge standing before the task segment that
    opens at runs[k], or UNGAUGED.

    Nearest first: the segment's own opening run up to its first mutating turn
    (a gauge answered by a picked option, or rendered where no wait was owed),
    then each run before it, back to and including the previous mutating run.
    The walk stops there because a gauge beyond that run opened earlier work.

    So UNGAUGED mixes three things the transcript cannot tell apart: a later
    step of a task gauged once at its start, a session that opted out of the
    gate, and work no gate preceded. The cut shows where a rate differs by
    size; it does not say why a segment bore no gauge."""
    head = []
    for turn in runs[k][1]:
        if _mutates(turn):
            break
        head.append(turn)
    size = _last_gauge_size(head)
    j = k - 1
    while not size and j >= 0:
        _, run, is_mutating = runs[j]
        size = _last_gauge_size(run)
        if is_mutating:
            break
        j -= 1
    return size or UNGAUGED


def _sized_segments(runs):
    """_task_segments(runs), each paired with the size of the gauge that opened
    it (see _opening_size). _task_segments re-packs its triples, so a segment's
    opening run is found among `runs` by the identity of its turn list, the
    idiom _bug_gate_data uses for turns."""
    position = {id(run): k for k, (_, run, _) in enumerate(runs)}
    return [(seg, _opening_size(runs, position[id(seg[0][1])]))
            for seg in _task_segments(runs)]


def _segment_closes_pass(seg, review_times):
    """bug-gate's question: did this segment close clean? A PASS marker must
    follow its last mutating turn, AND a Compliance Review agent must have filed
    its own verdict within the segment, at or before that marker — review_times
    being when this session's reviewers reported (see _review_times).

    rule.compliance-review asked this once and no longer does: it asks only
    whether a review was done (see _segment_reviewed). A completion is the
    stronger claim, so both halves stay here. Neither suffices alone — the
    marker could be typed unearned, and a reviewer alone says nothing of how
    the segment closed.

    The window opens at the segment's start rather than its last edit, because
    CLAUDE.md's order is review, then mend the findings (more mutating turns),
    then verify, then the verdict — so the review routinely precedes the
    segment's last edit.

    The window is compared as ISO-8601 text, which the harness writes in one
    fixed UTC shape. A turn bearing no timestamp therefore falls outside every
    window: no time, no proof."""
    mutating_indices = [k for k, t in enumerate(seg) if _mutates(t)]
    if not mutating_indices:
        return False
    post = seg[mutating_indices[-1] + 1:]
    marker = next((t for t in post
                   if t["type"] == "assistant" and COMPLIANCE_PASS_RE.search(t["text"])), None)
    if marker is None:
        return False
    start = next((t["ts"] for t in seg if t["ts"]), "")
    return any(start <= ts <= marker["ts"] for ts in review_times)


# A brief that asks for a read-only review: both words must stand in it. The
# dispatch template (docs/workflow/dispatch-templates.md, Review) opens
# "Review <the diff>…" and says "Read-only — report, do not fix." a few lines
# on, so the two are matched anywhere in the brief rather than side by side.
# Across the live roots 572 of 622 subagent briefs read so; the rest were
# searches, implementers ("You are Narvi's smith…"), and naive-run testers.
_READ_ONLY_RE = re.compile(r"read[- ]only", re.I)
_REVIEW_ASK_RE = re.compile(r"\b(?:review|audit)", re.I)

# The external runner a profile may hand subagent work to instead of the Agent
# tool: codex, and `claude -p` for a second Claude account (docs/workflow/
# delegation.md). A new runner adds its command here, or its reviews read as
# never run.
_RUNNER_RE = re.compile(r"\b(?:codex\s+exec|claude\s+(?:-p|--print))\b")


def _briefs_review(text):
    """Whether this brief asks for a read-only review."""
    return bool(_READ_ONLY_RE.search(text) and _REVIEW_ASK_RE.search(text))


def _is_reviewer(rturns, verdict_re, since):
    """Whether this subagent transcript is a review that was done: it filed a
    Compliance Review verdict (verdict_re, read as _agent_verdict reads it), or
    its brief asked for a read-only review and it reported back. The two are
    taken together so that every review review.verdict counts is a review here
    too, while a reviewer whose report missed the literal line — 144 segments
    in the live roots stood so — still counts as a review done. A brief with no
    report is a dispatch, not a review."""
    if _agent_verdict(rturns, verdict_re, since) is not None:
        return True
    brief = next((t["text"] for t in rturns
                  if t["type"] == "user" and t["text"].strip()), "")
    reported = any(t["type"] == "assistant" and t["text"].strip() for t in rturns)
    return reported and _briefs_review(brief)


def _reviewer_starts(turns, verdict_re, since):
    """When each of this session's reviewers began (see _is_reviewer) — its
    transcript's first timestamp, which is when it was dispatched. Computed
    once per session and handed to every segment check, as _review_times is."""
    starts = []
    for path in _review_transcripts(turns):
        rturns = read_turns(path)
        if _is_reviewer(rturns, verdict_re, since):
            start = next((t["ts"] for t in rturns if t["ts"]), "")
            if start:
                starts.append(start)
    return starts


def _runner_reviewed(seg, i):
    """Whether seg[i] handed a read-only review to the external runner
    (_RUNNER_RE) and the call came back without error. Such a review leaves no
    transcript beside the session — its brief is the command's own text, a
    heredoc on stdin — so the main thread's Bash call is its only trace. The
    runner must be the command being run (_check_match, as the verify rows
    weigh a check): a commit message or a grep that merely names a runner
    beside the words "read-only review" ran no review."""
    turn = seg[i]
    if turn["type"] != "assistant":
        return False
    for call in turn.get("bash_commands", []):
        if _check_match(call["command"], _RUNNER_RE) and _briefs_review(call["command"]):
            result = _tool_result_for(seg, i, call.get("id"))
            if result is not None and not result["is_error"]:
                return True
    return False


def _segment_reviewed(seg, reviewer_starts):
    """Whether a review was done within this segment: a reviewer (see
    _is_reviewer) started inside it, or a runner review ran inside it (see
    _runner_reviewed). rule.compliance-review asks this and nothing more.

    The verdict line's format is not weighed — review.verdict reads the
    outcome, and a reviewer that wrote "VERDICT: PASS" did the review all the
    same. The main thread's closing marker is not required either: it still
    closes segments (_closes_task) and feeds bug-gate, but a review done
    without it is still a review done. A marker with no reviewer behind it
    earns nothing, nor does a bare Agent call: an unrelated search satisfied
    that once, and one credited segment in five had no review anywhere in its
    session.

    The window runs from the segment's first timestamp to its last, compared as
    ISO-8601 text; a reviewer that starts later belongs to what comes next."""
    stamps = [t["ts"] for t in seg if t["ts"]]
    if not stamps:
        return False
    if any(stamps[0] <= start <= stamps[-1] for start in reviewer_starts):
        return True
    return any(_runner_reviewed(seg, i) for i in range(len(seg)))


def _segment_skipped(seg, skipped_re, reviewer_starts):
    """Whether this segment's Compliance Review was explicitly, reasonedly
    waived rather than silently missed: a SKIPPED marker follows the
    segment's last mutating turn. No review evidence is required here — a
    skip marker's presence *is* the decision being recorded, not a claim that
    a review happened. A segment that was reviewed is never counted as
    skipped, even if skip-marker text also happens to appear somewhere in it —
    the review done takes priority."""
    if _segment_reviewed(seg, reviewer_starts):
        return False
    mutating_indices = [k for k, t in enumerate(seg) if _mutates(t)]
    if not mutating_indices:
        return False
    post = seg[mutating_indices[-1] + 1:]
    return any(t["type"] == "assistant" and skipped_re.search(t["text"]) for t in post)


def score_post_gate(turns, entry):
    """Like score_freeform_gate, but for gates (Compliance Review) that close
    a task rather than open it. applied = task segments that owe a review (see
    _task_segments, _owes_review) minus any explicitly skipped (see
    _segment_skipped, entry['skipped']); complied = segments in which a review
    was done (see _segment_reviewed). entry['complied'] is the verdict line a
    reviewer may file — one of the two ways _is_reviewer recognises a reviewer,
    not a marker the main thread must render. entry['since'] (optional, ISO
    date) drops runs from before the rule existed (see _prompt_runs).
    entry['skipped'] is optional — omitting it disables skip-detection
    entirely."""
    verdict_re = re.compile(entry["complied"])
    skipped_re = re.compile(entry["skipped"]) if entry.get("skipped") else None
    since = entry.get("since", "")
    reviewer_starts = _reviewer_starts(turns, verdict_re, since)
    applied = 0
    complied = 0
    cuts = _new_cuts()
    for seg, size in _sized_segments(_prompt_runs(turns, since)):
        seg_turns = _segment_turns(seg)
        if not _owes_review(seg_turns):
            continue  # nothing authored — a commit or a mkdir has no diff to weigh
        if skipped_re is not None and _segment_skipped(seg_turns, skipped_re, reviewer_starts):
            continue  # an explicit, reasoned skip is not silence — excluded from both sides
        applied += 1
        ok = _segment_reviewed(seg_turns, reviewer_starts)
        if ok:
            complied += 1
        _bump_run(cuts, seg_turns, ok, size)
    return applied, complied, cuts


def _waived_segments(sessions, entry):
    """Every segment whose Compliance Review was explicitly skipped, as
    (seg_turns, size), so the row can count them beside the rate and say what
    they were made of rather than hide the exclusion — mirrors _abandoned_gates
    for plan.accepted. Not folded into score_post_gate's own walk: that
    function excludes these from applied/complied; this yields the population
    it deliberately leaves out. Nothing when entry carries no 'skipped'
    pattern."""
    if not entry.get("skipped"):
        return
    verdict_re = re.compile(entry["complied"])
    skipped_re = re.compile(entry["skipped"])
    since = entry.get("since", "")
    for turns in sessions:
        reviewer_starts = _reviewer_starts(turns, verdict_re, since)
        for seg, size in _sized_segments(_prompt_runs(turns, since)):
            seg_turns = _segment_turns(seg)
            # same population score_post_gate bills — see _owes_review
            if _owes_review(seg_turns) and _segment_skipped(seg_turns, skipped_re, reviewer_starts):
                yield seg_turns, size


def _waiver_reason(seg_turns, skipped_re):
    """What a waived segment said for itself: the rest of the line its last
    rendered SKIPPED marker stands on, '' when it gave none. A marker quoted
    while talking about the rule is passed over, as _renders_verdict passes
    it over."""
    reason = ""
    for turn in seg_turns:
        if turn["type"] != "assistant":
            continue
        text = turn["text"]
        for match in skipped_re.finditer(text):
            if not _is_quoted(text, match.start()):
                reason = text[match.end():].split("\n", 1)[0]
    return reason


def _authorship(seg_turns):
    """(wrote_code, unreadable) for one segment: whether any file it authored
    for the work is neither prose nor data (_PROSE_OR_DATA_EXTENSIONS), and
    whether it left no path to read at all — a `sed -i`, or a Codex patch,
    whose paths ride inside the command text."""
    paths = [path for turn in seg_turns for path in turn.get("edit_paths", [])
             if path and not _is_scratch(path)]
    wrote_code = any(os.path.splitext(path)[1].lower() not in _PROSE_OR_DATA_EXTENSIONS
                     for path in paths)
    return wrote_code, not paths


def _ranked_reasons(counts, entry):
    """The reasons that drew a waiver, as [{id, label, labelZh, count}], most
    used first with ties in the rubric's order. WAIVER_CODE ranks among them;
    WAIVER_OTHER always stands last, being what is left rather than a reason.
    The two fallbacks carry no label: the page names them."""
    listed = [{"id": reason["id"], "label": reason["label"],
               "labelZh": reason["label_zh"], "count": counts[reason["id"]]}
              for reason in entry.get("waiver_reasons", []) if counts.get(reason["id"])]
    if counts.get(WAIVER_CODE):
        listed.append({"id": WAIVER_CODE, "count": counts[WAIVER_CODE]})
    ranked = sorted(listed, key=lambda reason: -reason["count"])
    if counts.get(WAIVER_OTHER):
        ranked.append({"id": WAIVER_OTHER, "count": counts[WAIVER_OTHER]})
    return ranked


def _waiver_tally(waived, entry):
    """What the waived segments (see _waived_segments) were made of:
      - byReason: how they split by the reason each gave. The first of
        entry['waiver_reasons'] whose pattern matches the reason line names
        it; one no pattern names is WAIVER_CODE when its segment authored a
        code file and WAIVER_OTHER when it did not.
      - authoredCode / unreadable: how many authored a code file, and how
        many left no path to tell (see _authorship).
      - bySize: how many each size waived, so the size line can show the
        waivers its own rate excludes.
    The reason is a keyword read of one line of prose, so byReason shows what
    the waiver is being used for; it judges no single waiver."""
    skipped_re = re.compile(entry["skipped"])
    patterns = [(reason["id"], re.compile(reason["match"]))
                for reason in entry.get("waiver_reasons", [])]
    counts = {}
    tally = {"authoredCode": 0, "unreadable": 0, "bySize": {}}
    for seg_turns, size in waived:
        wrote_code, unreadable = _authorship(seg_turns)
        tally["authoredCode"] += int(wrote_code)
        tally["unreadable"] += int(unreadable)
        tally["bySize"][size] = tally["bySize"].get(size, 0) + 1
        said = _waiver_reason(seg_turns, skipped_re)
        named = next((name for name, pattern in patterns if pattern.search(said)), None)
        reason = named or (WAIVER_CODE if wrote_code else WAIVER_OTHER)
        counts[reason] = counts.get(reason, 0) + 1
    return {"byReason": _ranked_reasons(counts, entry), **tally}


def _review_transcripts(turns):
    """Every subagent transcript this session spawned. The harness writes them
    beside the session file, at <session>/subagents/agent-*.jsonl, so a
    session's reviewers are reachable from the path read_turns recorded on its
    turns. session_files deliberately globs only one level, so these are never
    scored as sessions in their own right — only read from here."""
    if not turns:
        return []
    stem = os.path.splitext(turns[0]["source"])[0]
    return sorted(glob.glob(os.path.join(stem, "subagents", "*.jsonl")))


def _agent_verdict(turns, reviewed_re, since):
    """The Compliance Review verdict a subagent reported, as {'text': the
    matched marker ('Compliance Review: FAIL'), 'ts': when it was filed}, or
    None when this agent was no reviewer — the marker appears on no turn dated
    at or after `since`. The last match wins: a reviewer may quote
    the rule or weigh both outcomes before it settles, and the verdict is what
    it settles on. The timestamp is what lets a segment tell a review of its
    own work from one belonging to a neighbour (see _segment_closes_pass)."""
    verdict = None
    for turn in turns:
        if turn["type"] != "assistant" or turn["ts"][:10] < since:
            continue
        for match in reviewed_re.finditer(turn["text"]):
            verdict = {"text": match.group(0), "ts": turn["ts"]}
    return verdict


def _review_times(turns, reviewed_re, since):
    """When each of this session's Compliance Review agents filed its verdict —
    bug-gate's evidence that a segment closed clean (see _segment_closes_pass).
    Computed once per session and handed to every segment check — re-reading
    the subagent transcripts per segment would be quadratic in a long
    session."""
    filed = []
    for path in _review_transcripts(turns):
        verdict = _agent_verdict(read_turns(path), reviewed_re, since)
        if verdict is not None:
            filed.append(verdict["ts"])
    return filed


def _review_fail_items(turns, entry):
    """FAIL reviews located inside a task segment, each as {"key", "findings",
    "context"} for the mend-judge (MEND_JUDGE_PROMPT) to classify "mended" or
    "unmended". Walked separately from score_review_verdict's own pass because
    that pass needs no segment membership and this one does: the judge is
    shown what the segment did after the FAIL, up to its close — a real mend
    shows up there or nowhere.

    key = "<session>:<subagent transcript filename>" — unique per dispatch and
    stable across runs, since a closed transcript never changes; the shape
    _judge_pending's on-disk cache already expects a caller's key to hold.
    findings = the reviewer's own full report (the whole assistant turn
    carrying the marker), not just the matched "Compliance Review: FAIL"
    substring — the judge needs the actual findings to grade against.
    context = the segment's own turns dated after the review, concatenated —
    every edit or explanation that followed, which is where a real mend would
    leave its trace, or where its absence would. A FAIL whose timestamp falls
    inside no segment's span is skipped — there is nothing to show the judge
    followed it."""
    reviewed_re = re.compile(entry["reviewed"])
    passed_re = re.compile(entry["complied"])
    since = entry.get("since", "")
    session = turns[0]["session"] if turns else ""
    segments = [_segment_turns(seg) for seg in _task_segments(_prompt_runs(turns, since))]
    items = []
    for path in _review_transcripts(turns):
        rturns = read_turns(path)
        # _agent_verdict, not a bare passed_re.search over the turn's own text:
        # a reviewer may quote the rule ("close with PASS or FAIL") before it
        # settles on FAIL, and a bare search would match that quoted PASS.
        verdict = _agent_verdict(rturns, reviewed_re, since)
        if verdict is None or passed_re.search(verdict["text"]):
            continue
        ts = verdict["ts"]
        findings_turn = next(t for t in rturns if t["ts"] == ts)
        seg_turns = next((s for s in segments if s and s[0]["ts"] <= ts <= s[-1]["ts"]), None)
        if seg_turns is None:
            continue
        context = "\n".join(t["text"] for t in seg_turns if t["ts"] > ts and t["text"])
        items.append({"key": "%s:%s" % (session, os.path.basename(path)),
                      "findings": findings_turn["text"], "context": context})
    return items


def score_review_verdict(turns, entry):
    """applied = the Compliance Reviews this session actually ran — one per
    subagent transcript whose report carries a verdict (entry['reviewed']);
    complied = those whose FINAL result reads sound: a PASS outright, or a
    FAIL the mend-judge calls "mended" (see _review_fail_items,
    MEND_JUDGE_PROMPT) — a finding raised and then fixed before the segment
    closed is the review doing its job, not a miss against it. A FAIL left
    unjudged (the judge unreachable, or it fell inside no segment to show a
    mend in) stays uncredited here: this row asks whether the work ultimately
    shipped sound, and an unproven mend is not proof of that. review.recovered
    isolates the FAIL population alone and names the recovery rate this row's
    "final result" framing folds in but does not show on its own.

    Read from the reviewer's own transcript, never the thread's closing line,
    because the thread never writes FAIL: CLAUDE.md's order is review, then fix
    the findings, then report — so by the time the closing line is typed the
    findings are mended and it reads PASS. Scoring that line asked the
    summarizer to grade itself, and admitted a segment to the denominator by
    the very marker that scored it, so the rate could only ever read 100%.

    This asks a different question from rule.compliance-review: not whether the
    ritual was performed but, among the reviews that were, how many closed
    clean. A session that ran no review is neither credited nor penalized;
    _unreviewed_segments counts the segments that closed unreviewed so the row
    can name what it left out.

    byModel attributes a review to the model that authored the session under
    review, not the lighter model that reviewed it — the row weighs the work,
    not the reviewer. A session is near enough single-model for its first model
    to stand for the whole; that approximation is part of why the tier reads
    heuristic."""
    reviewed_re = re.compile(entry["reviewed"])
    passed_re = re.compile(entry["complied"])
    since = entry.get("since", "")
    author = _run_model(turns)
    author_effort = _run_effort(turns)
    author_date = _run_date(turns)
    session = turns[0]["session"] if turns else ""
    mend_cache = _mend_verdicts()
    applied = 0
    complied = 0
    cuts = _new_cuts()
    for path in _review_transcripts(turns):
        verdict = _agent_verdict(read_turns(path), reviewed_re, since)
        if verdict is None:
            continue
        applied += 1
        ok = bool(passed_re.search(verdict["text"]))
        if not ok:
            key = "%s:%s" % (session, os.path.basename(path))
            ok = mend_cache.get(key) == MENDED_VERDICT
        if ok:
            complied += 1
        _bump_cuts(cuts, author, author_effort, author_date, ok)
    return applied, complied, cuts


def score_review_recovered(turns, entry):
    """applied = FAIL reviews located inside a task segment (see
    _review_fail_items — a FAIL with no segment to show a mend in cannot be
    judged, so it is absent here rather than guessed at); complied = those the
    mend-judge calls "mended". Isolates the FAIL population review.verdict
    folds back into its "final result" rate: that row asks how sound the work
    shipped overall, this one asks, of the reviews that misfired, how many
    were caught and fixed before the report — the recovery rate a low
    review.verdict number does not by itself distinguish from carelessness.

    byModel attributes a recovery to the model that authored the session under
    review, mirroring score_review_verdict — the same per-session
    approximation, hence the same heuristic tier."""
    author = _run_model(turns)
    author_effort = _run_effort(turns)
    author_date = _run_date(turns)
    mend_cache = _mend_verdicts()
    applied = 0
    complied = 0
    cuts = _new_cuts()
    for item in _review_fail_items(turns, entry):
        verdict = mend_cache.get(item["key"])
        if verdict not in (MENDED_VERDICT, UNMENDED_VERDICT):
            continue
        applied += 1
        ok = verdict == MENDED_VERDICT
        if ok:
            complied += 1
        _bump_cuts(cuts, author, author_effort, author_date, ok)
    return applied, complied, cuts


def _unjudged_fails(sessions, entry):
    """FAIL reviews review.recovered could not judge — the judge unreachable,
    or a cache miss it has not warmed yet. Reported beneath the row, mirroring
    _unreviewed_segments for review.verdict, so a low applied count reads as
    "few FAILs to recover" only when that is actually true, not when the
    judging simply never ran."""
    mend_cache = _mend_verdicts()
    return sum(1 for turns in sessions for item in _review_fail_items(turns, entry)
               if mend_cache.get(item["key"]) not in (MENDED_VERDICT, UNMENDED_VERDICT))


def _runner_wrote(turn):
    """Whether this turn handed work to the external runner (_RUNNER_RE) under
    a brief that does not call itself read-only. What it wrote leaves no trace
    in the session, so the hand-off stands for the edit — even one that failed,
    or a read-only job whose brief came from a file and so shows no such words
    here. Both can split one round into two."""
    return turn["type"] == "assistant" and any(
        _check_match(call["command"], _RUNNER_RE) and not _READ_ONLY_RE.search(call["command"])
        for call in turn.get("bash_commands", []))


def _review_record(turns, since):
    """What _review_rounds reads of a session, from one pass over its subagent
    transcripts: "reviews", each reviewer (see _is_reviewer) as {"start",
    "end", "failed"}, "end" being when its verdict was filed, or its last turn
    where its report carried no literal line; and "authored", when work was
    written — by the session (_authors), by a subagent that was no reviewer,
    or by the external runner (_runner_wrote). A subagent that wrote files and
    filed no verdict is a worker whatever its brief said: one sent to mend "a
    Blocker the read-only review found" reads to _is_reviewer as a review."""
    reviews = []
    authored = [t["ts"] for t in turns if t["ts"] and (_authors(t) or _runner_wrote(t))]
    for path in _review_transcripts(turns):
        rturns = read_turns(path)
        stamps = [t["ts"] for t in rturns if t["ts"]]
        if not stamps:
            continue
        wrote = [t["ts"] for t in rturns if t["ts"] and _authors(t)]
        verdict = _agent_verdict(rturns, COMPLIANCE_VERDICT_RE, since)
        if (wrote and verdict is None) or not _is_reviewer(rturns, COMPLIANCE_VERDICT_RE, since):
            authored += wrote
            continue
        reviews.append({"start": stamps[0], "end": verdict["ts"] if verdict else stamps[-1],
                        "failed": bool(verdict) and not COMPLIANCE_PASS_RE.search(verdict["text"])})
    return {"reviews": reviews, "authored": authored}


def _review_rounds(seg_turns, record):
    """The review rounds of one segment, in order, each {"end", "failed"}. A
    review opens a new round only when work was authored since the round before
    it ended; otherwise it joins that round, so a spec reviewer and a quality
    reviewer over the same diff are one round, not two. A round ends with its
    first review to finish: a slower one beside it does not hide the mend.

    Four things it cannot see: a mend written by a shell redirect, which
    _authors leaves out; a Blocker answered with evidence and no edit; a second
    review that fell in the next segment, because the user asked a question
    before the mend began; and a runner review's verdict, which leaves no
    transcript to read, so such a round never counts as failed. The first three
    read as no second round, the direction that cannot flatter review.second."""
    stamps = [t["ts"] for t in seg_turns if t["ts"]]
    if not stamps:
        return []
    inside = [r for r in record["reviews"] if stamps[0] <= r["start"] <= stamps[-1]]
    inside += [{"start": t["ts"], "end": t["ts"], "failed": False}
               for i, t in enumerate(seg_turns) if t["ts"] and _runner_reviewed(seg_turns, i)]
    rounds = []
    for review in sorted(inside, key=lambda r: r["start"]):
        if rounds and not any(rounds[-1]["end"] <= ts <= review["start"] for ts in record["authored"]):
            rounds[-1] = {"end": min(rounds[-1]["end"], review["end"]),
                          "failed": rounds[-1]["failed"] or review["failed"]}
        else:
            rounds.append({"end": review["end"], "failed": review["failed"]})
    return rounds


def _failed_segments(turns, entry):
    """(seg_turns, size, reviewed_again) for each task segment in which a
    review round FAILed; reviewed_again is whether another round followed."""
    since = entry.get("since", "")
    record = _review_record(turns, since)
    for seg, size in _sized_segments(_prompt_runs(turns, since)):
        seg_turns = _segment_turns(seg)
        failed = [review["failed"] for review in _review_rounds(seg_turns, record)]
        if any(failed):
            yield seg_turns, size, failed.index(True) < len(failed) - 1


def _stopped_on_fail(seg_turns, reviewed_again):
    """Whether a segment closed on FAIL with no second round. CLAUDE.md asks
    for that close when the mend leaves the checks red; whether they were red
    is not read, so a skipped second review that closes on FAIL stands here
    too, which is why the row counts these aloud."""
    return not reviewed_again and _segment_verdict(seg_turns) == "FAIL"


def score_second_review(turns, entry):
    """applied = task segments in which a review FAILed, less those that
    stopped there (see _stopped_on_fail); complied = those reviewed again after
    the mend (see _review_rounds). Asks only whether the second review ran:
    review.recovered reads whether the findings were mended."""
    applied = 0
    complied = 0
    cuts = _new_cuts()
    for seg_turns, size, reviewed_again in _failed_segments(turns, entry):
        if _stopped_on_fail(seg_turns, reviewed_again):
            continue
        applied += 1
        complied += int(reviewed_again)
        _bump_run(cuts, seg_turns, reviewed_again, size)
    return applied, complied, cuts


def _stopped_fails(sessions, entry):
    """The segments score_second_review leaves out, counted so the row can
    name them beside the rate."""
    return sum(1 for turns in sessions
               for seg_turns, _, reviewed_again in _failed_segments(turns, entry)
               if _stopped_on_fail(seg_turns, reviewed_again))


def _worklog_configured():
    """Whether this machine names a worklog repo — the same pointer, and the
    same test seam, worklog-reminder.sh reads before it asks for an entry."""
    pointer = os.environ.get("WORKLOG_REPO_POINTER",
                             os.path.expanduser("~/.skadi/worklog-repo.md"))
    return os.path.isfile(pointer) and os.path.getsize(pointer) > 0


def _segment_verdict(seg_turns):
    """The last verdict an assistant turn of this segment rendered — PASS, FAIL
    or SKIPPED — or None. A quoted marker is a mention (see _is_quoted)."""
    verdict = None
    for turn in seg_turns:
        if turn["type"] != "assistant":
            continue
        for match in _SEGMENT_CLOSER_RE.finditer(turn["text"]):
            if not _is_quoted(turn["text"], match.start()):
                verdict = match.group(1)
    return verdict


def _worklog_sent(seg_turns):
    """Whether handoff.sh confirmed a worklog entry within this segment. Only
    the confirmation counts: how the command was written cannot tell a send
    from a mention of one, nor a send that landed from one that failed. A send
    whose output was silenced or went to the background therefore reads as a
    miss; 3 of about 1,060 in the live roots did on 2026-12-23."""
    return any(result["worklog_sent"]
               for turn in seg_turns for result in turn["tool_results"])


def _worklog_segments(turns, entry):
    """This session's task segments as (seg_turns, size, verdict). Yields
    nothing for a Codex session: worklog-reminder.sh is wired for Claude only,
    so Codex is never asked for an entry and owes none."""
    if turns and turns[0]["runtime"] == "codex":
        return
    for seg, size in _sized_segments(_prompt_runs(turns, entry.get("since", ""))):
        seg_turns = _segment_turns(seg)
        yield seg_turns, size, _segment_verdict(seg_turns)


def score_worklog_gate(turns, entry):
    """applied = task segments whose last rendered verdict is PASS or FAIL;
    complied = those that sent a worklog entry before the segment ended. A
    segment closed SKIPPED is counted beside the rate (see _waived_sends), and
    one that rendered no verdict is left out: neither says plainly that a piece
    of work was finished, which is what owes an entry."""
    applied = 0
    complied = 0
    cuts = _new_cuts()
    for seg_turns, size, verdict in _worklog_segments(turns, entry):
        if verdict not in ("PASS", "FAIL"):
            continue
        applied += 1
        ok = _worklog_sent(seg_turns)
        if ok:
            complied += 1
        _bump_run(cuts, seg_turns, ok, size)
    return applied, complied, cuts


def _waived_sends(sessions, entry):
    """The segments score_worklog_gate leaves out for closing SKIPPED, split by
    whether each sent an entry anyway. Reported beneath the row: a waived review
    may close finished work or a mere lookup, and the transcript cannot tell."""
    counts = {"sent": 0, "unsent": 0}
    for turns in sessions:
        for seg_turns, _, verdict in _worklog_segments(turns, entry):
            if verdict == "SKIPPED":
                counts["sent" if _worklog_sent(seg_turns) else "unsent"] += 1
    return counts


def _unreviewed_segments(sessions, entry):
    """The task segments owing a review that had none done (see
    _segment_reviewed), split by why: 'skipped' bears an explicit, reasoned
    SKIPPED marker; 'silent' had no reviewer behind it at all. Reported beneath
    the review.verdict rate as the work it says nothing about — mirrors
    _abandoned_gates for plan.accepted, since a review never run is no verdict
    on the work. Counted per segment, where the rate itself counts reviews:
    one task may draw several reviews, or none."""
    reviewed_re = re.compile(entry["reviewed"])
    skipped_re = re.compile(entry["skipped"]) if entry.get("skipped") else None
    since = entry.get("since", "")
    counts = {"skipped": 0, "silent": 0}
    for turns in sessions:
        reviewer_starts = _reviewer_starts(turns, reviewed_re, since)
        for seg in _task_segments(_prompt_runs(turns, since)):
            seg_turns = _segment_turns(seg)
            if not _owes_review(seg_turns):
                continue  # same population score_post_gate bills — see _owes_review
            if _segment_reviewed(seg_turns, reviewer_starts):
                continue
            if skipped_re is not None and _segment_skipped(seg_turns, skipped_re, reviewer_starts):
                counts["skipped"] += 1
            else:
                counts["silent"] += 1
    return counts


def score_task_shot(turns, entry):
    """applied = task segments; complied = segments whose rework count stays
    within entry['threshold']. A rework run is a mutating run after the
    segment's first whose opening prompt reads as a correction
    (entry['rework'] regex — "no, the arrow points left"), as opposed to an
    additive follow-up ("also commit and push"), which is progress, not a
    miss. Measures the model's first-shot success, not a config rule — so no
    'since' gate by default, and the byModel split is the headline cut. The
    tone regex is a keyword heuristic; mixed-language prompts can slip it."""
    rework_re = re.compile(entry["rework"])
    threshold = entry.get("threshold", 0)
    applied = 0
    complied = 0
    cuts = _new_cuts()
    for seg in _task_segments(_prompt_runs(turns, entry.get("since", ""))):
        applied += 1
        reworks = sum(1 for prompt, _, is_mutating in seg[1:]
                      if is_mutating and rework_re.search(prompt))
        ok = reworks <= threshold
        if ok:
            complied += 1
        _bump_run(cuts, _segment_turns(seg), ok)
    return applied, complied, cuts


def _request_before(turns, index):
    """The prompt that opened the run a gate was rendered into — the request
    that gate proposed — or None when the gate stands before any prompt.

    A segment opens at a *mutating* run, and under the Free-Form Gate the
    mutating run is the one the user's assent begins: the gauge itself draws no
    edit. So a gate-proposed segment's own opening prompt is "proceed", and the
    words describing the work stand one run earlier. Across the live roots 92 of
    171 completions summarized themselves as bare assent — "proceed" 71 times —
    which no judge can attribute a later bug report to."""
    for j in range(index - 1, -1, -1):
        turn = turns[j]
        if turn["type"] == "user" and _is_run_boundary(turn["text"]):
            return turn["text"]
    return None


def _bug_gate_data(turns, since):
    """One walk over a session's task segments (the same fold _task_segments
    already gives score_task_shot/score_post_gate — called through
    _sized_segments, not modified, so those two scorers and their tests stay
    untouched), returning:
      - completions: [{"key", "summary", "model", "size", "index", "turns"}] — every
        segment that counts as a completion this row can hold responsible for a
        later bug report, in transcript order. "size" is the opening gauge's
        tier as every size cut reads it (_opening_size) — a looser join than
        the one-gate-one-segment pointer below, which decides only whether a
        gate proposed the segment. A segment is a completion when an
        accepted plan.accepted gate proposed it, or it closed with a
        Compliance Review PASS. "summary" is what the judge is shown to
        identify this completion by: the request the gate proposed where a gate
        proposed it (see _request_before), else the segment's own opening
        prompt, which for the gateless path already is the request.
      - reports: [{"key", "candidates", "message"}] — every segment, paired
        with the completions strictly before it (its candidate list) and its
        own opening prompt, for the judge to classify. A segment with no
        completions before it yet is not a report — there is nothing it
        could be describing a defect in.
      - num_segments: the total segment count, so callers can tell which
        completions have a later segment at all to be judged by.

    A gate proposes at most one segment — the first one that follows it —
    walked with a single index-ordered pointer, so a later segment with no
    fresh gate of its own does not inherit an earlier one just because none
    intervened."""
    sized = _sized_segments(_prompt_runs(turns, since))
    if not sized:
        return [], [], 0
    segments = [seg for seg, _ in sized]
    review_times = _review_times(turns, COMPLIANCE_VERDICT_RE, since)
    flattened = [_segment_turns(seg) for seg in segments]
    idx_of = {id(t): k for k, t in enumerate(turns)}
    gate_sites = [{"key": s["key"], "index": int(s["key"].rsplit(":", 1)[1])}
                  for s in _gate_sites(turns)]
    plan_verdicts = _verdicts()
    completions = []
    reports = []
    gate_ptr = 0
    for i, seg in enumerate(segments):
        seg_turns = flattened[i]
        seg_start_turn = seg[0][1][0]
        seg_start_idx = idx_of[id(seg_start_turn)]
        session = seg_start_turn.get("session", "")
        key = "%s:%d" % (session, seg_start_idx)
        if completions:
            reports.append({"key": key,
                             "candidates": [{"key": c["key"], "summary": c["summary"]}
                                            for c in completions],
                             "message": seg[0][0]})
        chosen_gate = None
        while gate_ptr < len(gate_sites) and gate_sites[gate_ptr]["index"] < seg_start_idx:
            chosen_gate = gate_sites[gate_ptr]
            gate_ptr += 1
        gate_ok = (chosen_gate is not None
                   and PLAN_VERDICTS.get(plan_verdicts.get(chosen_gate["key"])) is True)
        if gate_ok or _segment_closes_pass(seg_turns, review_times):
            proposed = _request_before(turns, chosen_gate["index"]) if gate_ok else None
            completions.append({"key": key, "summary": proposed or seg[0][0],
                                 "model": _run_model(seg_turns),
                                 "effort": _run_effort(seg_turns),
                                 "date": _run_date(seg_turns),
                                 "size": sized[i][1], "index": i,
                                 "turns": seg_turns})
    return completions, reports, len(segments)


def _judged_completions(turns, entry):
    """(completion, clean) for each completion with a later segment in the same
    transcript to observe; clean when no later segment's opening prompt was
    judged, against the running candidate list of completions before it in that
    session, to report a defect naming this completion as its target. A
    report whose named target matches no candidate counts toward neither
    side — attribution must be certain, not assumed against the nearest
    completion (see _bug_gate_data)."""
    since = entry.get("since", "")
    completions, reports, num_segments = _bug_gate_data(turns, since)
    eligible = [c for c in completions if c["index"] < num_segments - 1]
    if not eligible:
        return []
    bug_verdicts = _bug_verdicts()
    hit_targets = set()
    for rep in reports:
        verdict = bug_verdicts.get(rep["key"])
        if not verdict or verdict.get("verdict") != BUG_VERDICT or not verdict.get("against"):
            continue
        candidate_keys = {c["key"] for c in rep["candidates"]}
        if verdict["against"] in candidate_keys:
            hit_targets.add(verdict["against"])
    return [(c, c["key"] not in hit_targets) for c in eligible]


# How many review rounds a completion drew, as byRounds keys its cells.
ROUNDS_NONE = "none"
ROUNDS_ONE = "one"
ROUNDS_MORE = "more"


def _bugs_by_rounds(sessions, entry):
    """score_bug_gate's own completions, split by how many review rounds (see
    _review_rounds) each drew. A Codex session is left out, since its reviewers
    leave no transcript here and would read as no review; the cells sum to the
    row less those. A comparison, not a cause: a second round follows a FAIL, and a heavy task is reviewed per
    step, so the work with more rounds was harder to begin with."""
    counts = {key: {"applied": 0, "complied": 0} for key in (ROUNDS_NONE, ROUNDS_ONE, ROUNDS_MORE)}
    for turns in sessions:
        if turns and turns[0]["runtime"] == "codex":
            continue
        judged = _judged_completions(turns, entry)
        if not judged:
            continue
        record = _review_record(turns, entry.get("since", ""))
        for completion, clean in judged:
            rounds = len(_review_rounds(completion["turns"], record))
            cell = counts[ROUNDS_MORE if rounds > 1 else ROUNDS_ONE if rounds else ROUNDS_NONE]
            cell["applied"] += 1
            cell["complied"] += int(clean)
    return _rated_cut(counts)


def score_bug_gate(turns, entry):
    """applied = the completions _judged_completions yields; complied = those
    it calls clean."""
    applied = 0
    complied = 0
    cuts = _new_cuts()
    for c, ok in _judged_completions(turns, entry):
        applied += 1
        if ok:
            complied += 1
        _bump_cuts(cuts, c["model"], c.get("effort"), c.get("date"), ok, c.get("size"))
    return applied, complied, cuts


def _pulse_dir():
    """Where the run's history and the verdict cache live. PULSE_DIR is the test
    seam, as it is for the rest of the outputs."""
    return os.environ.get("PULSE_DIR", os.path.expanduser("~/.skadi/pulse"))


def _pending_gates(turns):
    """Every gate in one session, as the judge needs it. All of them go: a gate
    the user answered by picking an option is judged on which option they picked,
    not passed through unweighed."""
    return [{"key": gate["key"], "gauge": gate["gauge"], "reply": gate["reply"]}
            for gate in _gate_sites(turns)]


PLAN_VERDICTS = {"accepted": True, "altered": False}
ABANDONED_VERDICT = "abandoned"

# The two verdicts a bug-gate report may carry. BUG_VERDICT is read at three
# sites — the parser's legal set, the scorer, and the unattributed count — so it
# is bound once rather than retyped.
BUG_VERDICT = "bug"
UNRELATED_VERDICT = "unrelated"

# The two verdicts a mend-judge report may carry — see MEND_JUDGE_PROMPT.
MENDED_VERDICT = "mended"
UNMENDED_VERDICT = "unmended"


def _judged_gates(turns):
    """Every gate in one session that carries a verdict on the plan, as
    (gate, accepted).

    One place decides what counts as a verdict and what counts as acceptance, so
    the headline rate, the per-model split, and the date series cannot drift
    apart. Kept together deliberately: that agreement is the point, and three
    copies of the same filter would hold only until someone edited one of them."""
    verdicts = _verdicts()
    for gate in _gate_sites(turns):
        accepted = PLAN_VERDICTS.get(verdicts.get(gate["key"]))
        if accepted is not None:
            yield gate, accepted


def score_plan_gate(turns, entry):
    """applied = gates whose verdict is a verdict on the plan; complied = those
    the user accepted as proposed.

    A gate the user walked away from is excluded from both sides — silence is no
    verdict — and one the judge could not answer is likewise absent rather than
    guessed (see judged_verdicts). Every gate is judged, including those answered
    by picking an offered option: passing those through as acceptance pinned a
    tenth of the denominator at 100% by construction. The rate answers 'was the
    plan I proposed the right one', not 'was the ritual performed', so it never
    counts a run that owed no gauge."""
    applied = 0
    complied = 0
    cuts = _new_cuts()
    for gate, ok in _judged_gates(turns):
        applied += 1
        if ok:
            complied += 1
        _bump_cuts(cuts, gate["model"], gate.get("effort"), gate.get("date"), ok,
                   gate.get("size"))
    return applied, complied, cuts


def _gate_series(sessions):
    """The rate's ingredients bucketed by the date each gate happened, oldest
    first, each date carrying its own per-model split.

    The page's existing sparkline plots the date the pulse *ran* and recomputes
    over every session each time, so two dozen runs draw a near-flat line. Filing
    each gate under the day it happened is what lets a week of better plans show
    as a rise. An abandoned gate lands in no bucket, for the same reason it is
    absent from the rate — it shares the headline's one walk, so the chart and the
    headline cannot disagree. A gate whose transcript line carries no timestamp is
    the one exception: it still scores in the headline, because it happened, but it
    cannot be placed on a time axis, and an empty date would sort ahead of every
    real one as a stray leading bucket."""
    series = {}
    for turns in sessions:
        for gate, ok in _judged_gates(turns):
            if not gate["date"]:
                continue
            day = series.setdefault(gate["date"],
                                    {"applied": 0, "complied": 0, "byModel": {}})
            day["applied"] += 1
            if ok:
                day["complied"] += 1
            _bump_cut(day["byModel"], gate["model"], ok)
    return {date: {"applied": day["applied"], "complied": day["complied"],
                   "rate": _rate(day["applied"], day["complied"]),
                   "byModel": _rated_cut(day["byModel"])}
            for date, day in sorted(series.items())}


def _unattributed_bugs(sessions, entry):
    """Reports the judge called a real bug but could pin to no candidate in
    their own list, counted so the row can report them beside the rate rather
    than hide them — mirrors _abandoned_gates for plan.accepted.

    The exclusion is not symmetric with that one, and the count matters more
    for it. A report bears no row of its own; only completions do. So an
    unpinned report does not fall out of the reckoning — the completion it
    actually described stays in `applied` and, unnamed, is scored complied.
    The rate therefore reads high by up to this many, and this count is the
    only thing that says so."""
    since = entry.get("since", "")
    verdicts = _bug_verdicts()
    unattributed = 0
    for turns in sessions:
        for report in _bug_gate_data(turns, since)[1]:
            verdict = verdicts.get(report["key"])
            if not verdict or verdict.get("verdict") != BUG_VERDICT:
                continue
            if verdict.get("against") not in {c["key"] for c in report["candidates"]}:
                unattributed += 1
    return unattributed


def _abandoned_gates(sessions):
    """Gates the user walked away from, counted so the row can report them
    beside the rate rather than hide the exclusion. Not folded into
    _judged_gates: that helper exists to keep the *scored* population identical
    everywhere, and this counts the population it deliberately leaves out."""
    verdicts = _verdicts()
    return sum(1 for turns in sessions for gate in _gate_sites(turns)
               if verdicts.get(gate["key"]) == ABANDONED_VERDICT)


def _rate(applied, complied):
    return round(100 * complied / applied) if applied else None


def _rated_cut(bucket):
    """{key: {applied, complied}} → the same, each bucket carrying its rate.
    Keyed by model for byModel, by effort for byEffort — the arithmetic is the
    same either way, which is why one function serves both."""
    return {k: {**c, "rate": _rate(c["applied"], c["complied"])} for k, c in bucket.items()}


def _nested_rated_cut(bucket):
    """{(outer, inner): {applied, complied}} → {outer: {inner: {..., rate}}} —
    the pairwise counterpart to _rated_cut. A tuple key cannot survive
    json.dumps (it demands str/int/float/bool/None keys), and nesting is also
    the shape the page wants: a lookup by outer key, then inner, rather than a
    flat "outer|inner" string it would have to split back apart."""
    nested = {}
    for (outer, inner), counts in bucket.items():
        nested.setdefault(outer, {})[inner] = {**counts, "rate": _rate(counts["applied"], counts["complied"])}
    return nested


def _merge_cut(total, addition):
    for key, counts in addition.items():
        bucket = total.setdefault(key, {"applied": 0, "complied": 0})
        bucket["applied"] += counts["applied"]
        bucket["complied"] += counts["complied"]


def _merge_cuts(total, addition):
    """Fold one session's cuts into the running totals, cut by cut."""
    for name, bucket in addition.items():
        _merge_cut(total[name], bucket)


def _all_models(sessions):
    """Every real (non-synthetic) model seen authoring an assistant turn across
    the scanned window — the chip roster, independent of whether a given model
    ever triggered a rubric-applicable run."""
    models = set()
    for turns in sessions:
        for turn in turns:
            model = _real_model(turn.get("model"))
            if model:
                models.add(model)
    return sorted(models)


# The ladder reasoning effort actually climbs. Sorting these alphabetically
# would read high, low, max, medium, xhigh — an order that ranks nothing and
# puts the cheapest setting in the middle.
EFFORT_ORDER = ("low", "medium", "high", "xhigh", "max")


def _all_efforts(sessions):
    """Every reasoning effort seen authoring an assistant turn across the
    scanned window — the effort chip roster, the byEffort counterpart to
    _all_models. Anything off the known ladder is appended rather than dropped,
    so a new setting still reaches the page instead of vanishing from it."""
    efforts = {turn["effort"] for turns in sessions for turn in turns
               if turn.get("effort")}
    return ([e for e in EFFORT_ORDER if e in efforts]
            + sorted(efforts.difference(EFFORT_ORDER)))


JUDGE_PROMPT = """You are grading whether a proposed plan was accepted as proposed.

Each numbered gate below gives the size-gauge block the assistant rendered and
the user's very next reply. Classify each reply as exactly one of:

  accepted  - the user let the plan proceed as proposed: a bare go-ahead
              ("go", "do it", "yes", "proceed", and the same in any language).
  altered   - the user changed what was proposed: narrowed or widened the
              scope, chose a different approach, corrected it, or declined.
              "go, but only touch install.sh" is altered, not accepted.
  abandoned - the reply is no verdict on this plan at all: the user changed
              subject, ran an unrelated command, or never answered.

When the reply reads "Your questions have been answered: ...", the gate offered
the user a choice and this is the option they picked. Weigh which option it was:
the one the gate recommended, or a decision the gate had already committed to, is
accepted; an option that narrows, redirects, or overrides what the gate proposed
is altered. Do not treat a recorded answer as acceptance merely because an answer
was given.

Reply with a JSON array and nothing else:
[{"key": "<the key given>", "verdict": "accepted|altered|abandoned"}]
"""


def _judge_argv():
    """The judging command line. PULSE_JUDGE_CMD is the test seam; either way
    the prompt arrives on stdin and JSON is expected on stdout."""
    return shlex.split(os.environ.get("PULSE_JUDGE_CMD", "claude -p"))


def _ask_judge(prompt):
    """One batched call. Returns the judge's stdout, or '' when no model
    answers — the caller leaves those gates unjudged rather than guess."""
    try:
        done = subprocess.run(_judge_argv(), input=prompt, capture_output=True,
                              text=True, encoding="utf-8", errors="replace",
                              timeout=JUDGE_TIMEOUT)
    except (OSError, ValueError, subprocess.SubprocessError) as err:
        print("pulse-scan: judge unreachable (%s)" % err, file=sys.stderr)
        return ""
    if done.returncode != 0:
        print("pulse-scan: judge exited %d: %s"
              % (done.returncode, done.stderr.strip()[:200]), file=sys.stderr)
        return ""
    return done.stdout


def _parse_verdicts(raw):
    """The JSON array a judge returned, as {key: verdict}. Anything that is not
    a legal verdict is dropped, so a malformed answer costs coverage rather
    than correctness."""
    start, end = raw.find("["), raw.rfind("]")
    if start == -1 or end <= start:
        return {}
    try:
        rows = json.loads(raw[start:end + 1])
    except ValueError:
        return {}
    legal = tuple(PLAN_VERDICTS) + (ABANDONED_VERDICT,)
    return {row["key"]: row["verdict"] for row in rows
            if isinstance(row, dict) and row.get("key")
            and row.get("verdict") in legal}


def _judge_batch(batch):
    parts = [JUDGE_PROMPT]
    for gate in batch:
        parts.append("--- key: %s\ngauge:\n%s\n\nreply:\n%s\n"
                     % (gate["key"], gate["gauge"][:1200],
                        gate["reply"][:800] or "(no reply)"))
    return _parse_verdicts(_ask_judge("\n".join(parts)))


BUG_JUDGE_PROMPT = """You are grading whether a later message in a coding assistant
transcript reports a defect in previously-completed work, and if so, which
earlier completion it targets.

Each numbered report below gives a list of candidate completions from earlier
in the same session (a short one-line summary and a candidate key each), and
the opening message of a later piece of work in that session. Classify each
report as exactly one of:

  bug       - the message reports a defect, failure, or something not working
              correctly in one of the listed candidates. Set "against" to that
              candidate's key.
  unrelated - the message is a new request, a follow-up feature, a question,
              or anything else that is not reporting a defect in prior work.

When the verdict is "bug" but no listed candidate is clearly the one being
described, still answer "bug" and set "against" to null — do not guess a
candidate just to fill the field; a wrong attribution is worse than an absent
one.

Reply with a JSON array and nothing else:
[{"key": "<the key given>", "verdict": "bug|unrelated", "against": "<candidate key or null>"}]
"""


def _parse_bug_verdicts(raw):
    """The JSON array a judge returned, as {key: {"verdict":..., "against":...}}.
    Anything that is not a legal verdict is dropped, so a malformed answer
    costs coverage rather than correctness. An "against" that is not a string
    (missing, null, or the judge inventing a non-string value) becomes None —
    attribution must be certain, not guessed."""
    start, end = raw.find("["), raw.rfind("]")
    if start == -1 or end <= start:
        return {}
    try:
        rows = json.loads(raw[start:end + 1])
    except ValueError:
        return {}
    out = {}
    for row in rows:
        if not isinstance(row, dict) or not row.get("key") or row.get("verdict") not in (BUG_VERDICT, UNRELATED_VERDICT):
            continue
        against = row.get("against")
        out[row["key"]] = {"verdict": row["verdict"],
                            "against": against if isinstance(against, str) else None}
    return out


def _bug_judge_batch(batch):
    parts = [BUG_JUDGE_PROMPT]
    for report in batch:
        candidates = "\n".join("  %s: %s" % (c["key"], c["summary"][:200])
                                for c in report["candidates"])
        parts.append("--- key: %s\ncandidates:\n%s\n\nmessage:\n%s\n"
                     % (report["key"], candidates, report["message"][:800]))
    return _parse_bug_verdicts(_ask_judge("\n".join(parts)))


MEND_JUDGE_PROMPT = """You are grading whether a Compliance Review's FAIL
findings were mended before the task's segment closed.

Each item below gives the reviewer's own findings and everything the main
thread did in that same segment afterward. Classify each as exactly one of:

  mended    - the findings (or the specific defects they named) were
              addressed by an edit or an explicit fix afterward. A partial fix
              that still leaves a named finding's core defect open is
              unmended.
  unmended  - nothing afterward addresses the findings, or the segment closed
              with the same defect still standing.

Reply with a JSON array and nothing else:
[{"key": "<the key given>", "verdict": "mended|unmended"}]
"""


def _parse_mend_verdicts(raw):
    """The JSON array a judge returned, as {key: "mended"|"unmended"}.
    Anything that is not a legal verdict is dropped, so a malformed answer
    costs coverage rather than correctness — mirrors _parse_verdicts /
    _parse_bug_verdicts."""
    start, end = raw.find("["), raw.rfind("]")
    if start == -1 or end <= start:
        return {}
    try:
        rows = json.loads(raw[start:end + 1])
    except ValueError:
        return {}
    legal = (MENDED_VERDICT, UNMENDED_VERDICT)
    return {row["key"]: row["verdict"] for row in rows
            if isinstance(row, dict) and row.get("key") and row.get("verdict") in legal}


def _mend_judge_batch(batch):
    parts = [MEND_JUDGE_PROMPT]
    for item in batch:
        parts.append("--- key: %s\nfindings:\n%s\n\nafterward:\n%s\n"
                     % (item["key"], item["findings"][:1200],
                        item["context"][:1200] or "(nothing followed)"))
    return _parse_mend_verdicts(_ask_judge("\n".join(parts)))


def _load_verdicts(path):
    """The cached verdicts, or {} when there are none. A cache that will not
    parse is set aside as <path>.corrupt rather than silently read as empty:
    losing it means paying for the whole backfill again, so the loss is made
    visible instead of quietly absorbed."""
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as fh:
            cache = json.load(fh)
    except OSError as err:
        print("pulse-scan: cannot read %s: %s" % (path, err), file=sys.stderr)
        return {}
    except ValueError:
        cache = None
    if isinstance(cache, dict):
        return cache
    os.replace(path, path + ".corrupt")
    print("pulse-scan: %s did not parse — set aside as %s.corrupt, re-judging"
          % (path, path), file=sys.stderr)
    return {}


def _save_verdicts(path, cache):
    """Written whole, then renamed into place. A half-written cache reads as
    corrupt on the next run and costs the entire backfill; os.replace is atomic
    on both POSIX and Windows, so a reader sees the old file or the new one."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(cache, fh, ensure_ascii=False, sort_keys=True)
    os.replace(tmp, path)
    _VERDICTS_MEMO.pop(path, None)


_VERDICTS_MEMO = {}


def _cached_verdicts(path):
    """The judged-verdict cache at `path`, parsed once per process. Scorers run
    once per session — 800 of them in production — and a cache only grows, so
    reading it per call would parse the same file 800 times. Keyed by path so
    plan-gate's verdicts.json and bug-gate's bug-verdicts.json get their own
    slot (as does a test pointing PULSE_DIR elsewhere); dropped on write, so a
    warmed cache is re-read rather than served stale."""
    if path not in _VERDICTS_MEMO:
        _VERDICTS_MEMO[path] = _load_verdicts(path)
    return _VERDICTS_MEMO[path]


def _verdicts():
    return _cached_verdicts(os.path.join(_pulse_dir(), "verdicts.json"))


def _bug_verdicts():
    return _cached_verdicts(os.path.join(_pulse_dir(), "bug-verdicts.json"))


def _mend_verdicts():
    return _cached_verdicts(os.path.join(_pulse_dir(), "mend-verdicts.json"))


def _judge_pending(pending, path, batch_fn):
    """{key: value} for the given items, judged once and cached on disk at
    path. A closed transcript never changes, so a verdict keyed by session and
    turn is written once and read by every run after: the first pass pays for
    the backfill, later passes call no model at all. Shared by plan-gate and
    bug-gate — only the batch-judging function and the value shape it returns
    differ. Items the judge could not answer are simply absent from the
    result — there is no keyword fallback, because a silent one would change
    what the number means without saying so."""
    cache = _load_verdicts(path)
    fresh = [item for item in pending if item["key"] not in cache]
    for start in range(0, len(fresh), JUDGE_BATCH):
        answered = batch_fn(fresh[start:start + JUDGE_BATCH])
        if answered:
            # Checkpointed per batch, not once at the end: a backfill is many
            # sequential calls, and a kill partway through must not throw away
            # every verdict already paid for.
            cache.update(answered)
            _save_verdicts(path, cache)
    return {item["key"]: cache[item["key"]]
            for item in pending if item["key"] in cache}


def judged_verdicts(pending, pulse_dir):
    """Plan-gate verdicts: {key: "accepted"|"altered"|"abandoned"}."""
    return _judge_pending(pending, os.path.join(pulse_dir, "verdicts.json"), _judge_batch)


def judged_bug_verdicts(pending, pulse_dir):
    """Bug-gate verdicts: {key: {"verdict": "bug"|"unrelated", "against": key or None}}."""
    return _judge_pending(pending, os.path.join(pulse_dir, "bug-verdicts.json"), _bug_judge_batch)


def judged_mend_verdicts(pending, pulse_dir):
    """Mend verdicts: {key: "mended"|"unmended"}."""
    return _judge_pending(pending, os.path.join(pulse_dir, "mend-verdicts.json"), _mend_judge_batch)


def _warm_gate_verdicts(sessions):
    """Judge every unjudged gate across all sessions in one pass, so the
    per-session scorer afterwards finds a warm cache and calls no model. Judging
    inside the scorer would turn one batched call into one call per session."""
    pending = [gate for turns in sessions for gate in _pending_gates(turns)]
    if pending:
        judged_verdicts(pending, _pulse_dir())


def _warm_bug_verdicts(sessions, since):
    """Judge every unjudged bug-report candidate across all sessions in one
    pass, mirroring _warm_gate_verdicts — the per-session scorer afterwards
    finds a warm cache and calls no model."""
    pending = [rep for turns in sessions for rep in _bug_gate_data(turns, since)[1]]
    if pending:
        judged_bug_verdicts(pending, _pulse_dir())


def _warm_mend_verdicts(sessions, entry):
    """Judge every unjudged FAIL review across all sessions in one pass,
    mirroring _warm_bug_verdicts — the per-session scorers (review.verdict,
    review.recovered) afterwards find a warm cache and call no model."""
    pending = [item for turns in sessions for item in _review_fail_items(turns, entry)]
    if pending:
        judged_mend_verdicts(pending, _pulse_dir())


def apply_rubric(files, rubric):
    """One result per rubric entry, aggregated across every session file.
    workflow-kind items additionally split into direct (top-level, the
    human running the rider by hand) vs sweep (item["sweep"], a /loop- or
    /amon-sul-fired repeat) — see _is_sweep_session. Every ok item also carries
    byModel/byEffort/byDate/bySize (and sweep items carry the same four under
    item.sweep), plus the three pairwise cells a composed selection reads —
    byModelEffort, byModelDate, byEffortDate — built from the same tally, not
    a second pass. A post-gate item whose entry names a 'skipped' pattern also
    carries the count of its waived segments and their tally under 'waivers'
    (see _waiver_tally). Returns (items, models) — models is the full chip
    roster, see _all_models."""
    scorers = {"workflow": score_workflow, "grammar": score_grammar,
               "freeform-gate": score_freeform_gate, "post-gate": score_post_gate,
               "review-verdict": score_review_verdict,
               "review-recovered": score_review_recovered,
               "second-review": score_second_review,
               "task-shot": score_task_shot, "plan-gate": score_plan_gate,
               "bug-gate": score_bug_gate, "verify": score_verify,
               "worklog-gate": score_worklog_gate}
    sessions = [read_turns(f) for f in files]
    session_is_sweep = [_is_sweep_session(turns) for turns in sessions]
    if any(entry["kind"] == "plan-gate" for entry in rubric):
        _warm_gate_verdicts(sessions)
    bug_entry = next((e for e in rubric if e["kind"] == "bug-gate"), None)
    if bug_entry is not None:
        _warm_bug_verdicts(sessions, bug_entry.get("since", ""))
    mend_entry = next((e for e in rubric if e["kind"] in ("review-verdict", "review-recovered")), None)
    if mend_entry is not None:
        _warm_mend_verdicts(sessions, mend_entry)
    items = []
    for entry in rubric:
        kind = entry["kind"]
        base = {"id": entry["id"], "label": entry["label"],
                "tier": entry["tier"], "kind": kind,
                "criterion": entry.get("criterion", ""),
                "labelZh": entry.get("label_zh", ""),
                "criterionZh": entry.get("criterion_zh", "")}
        # git-probe / forge-probe are not built yet; a machine with no worklog
        # repo is never asked for an entry, so its row has nothing to rate.
        if kind not in scorers or (kind == "worklog-gate" and not _worklog_configured()):
            items.append({**base, "applied": None, "complied": None,
                          "rate": None, "status": "pending"})
            continue
        try:
            applied = complied = 0
            sweep_applied = sweep_complied = 0
            cuts = _new_cuts()
            sweep_cuts = _new_cuts()
            for turns, is_sweep in zip(sessions, session_is_sweep):
                a, c, session_cuts = scorers[kind](turns, entry)
                if kind == "workflow" and is_sweep:
                    sweep_applied += a
                    sweep_complied += c
                    _merge_cuts(sweep_cuts, session_cuts)
                else:
                    applied += a
                    complied += c
                    _merge_cuts(cuts, session_cuts)
            item = {**base, "applied": applied, "complied": complied,
                     "rate": _rate(applied, complied), "status": "ok",
                     "byModel": _rated_cut(cuts["model"]),
                     "byEffort": _rated_cut(cuts["effort"]),
                     # Every row carries its own day histogram, which is what
                     # lets the dashboard answer a span narrower than the scan's
                     # own window without a second, slower scan.
                     "byDate": _rated_cut(cuts["date"]),
                     # The three pairwise cells a composed selection reads —
                     # {model: {effort: {...}}} and the two date-nested forms —
                     # built from the same tally as the singles above, not a
                     # second pass.
                     "byModelEffort": _nested_rated_cut(cuts["modelEffort"]),
                     "byModelDate": _nested_rated_cut(cuts["modelDate"]),
                     "byEffortDate": _nested_rated_cut(cuts["effortDate"]),
                     # Empty for a row whose scorer knows no gauge; the page
                     # then draws no size line beneath it.
                     "bySize": _rated_cut(cuts["size"])}
            if kind == "workflow":
                item["sweep"] = {"applied": sweep_applied, "complied": sweep_complied,
                                  "rate": _rate(sweep_applied, sweep_complied),
                                  "byModel": _rated_cut(sweep_cuts["model"]),
                                  "byEffort": _rated_cut(sweep_cuts["effort"]),
                                  "byDate": _rated_cut(sweep_cuts["date"]),
                                  "bySize": _rated_cut(sweep_cuts["size"]),
                                  "byModelEffort": _nested_rated_cut(sweep_cuts["modelEffort"]),
                                  "byModelDate": _nested_rated_cut(sweep_cuts["modelDate"]),
                                  "byEffortDate": _nested_rated_cut(sweep_cuts["effortDate"])}
            if kind == "plan-gate":
                item["abandoned"] = _abandoned_gates(sessions)
                # The same days, from the same walk over the same gates, with
                # a per-model split added for the trend chart's lines. A
                # superset of the cut above, so the window selector reads it
                # unchanged — the two cannot disagree, since neither invents a
                # gate the other misses.
                item["byDate"] = _gate_series(sessions)
            if kind == "bug-gate":
                item["unattributed"] = _unattributed_bugs(sessions, entry)
                item["byRounds"] = _bugs_by_rounds(sessions, entry)
            if kind == "post-gate" and entry.get("skipped"):
                waived = list(_waived_segments(sessions, entry))
                item["skipped"] = len(waived)
                item["waivers"] = _waiver_tally(waived, entry)
            if kind == "review-verdict":
                item["unreviewed"] = _unreviewed_segments(sessions, entry)
            if kind == "review-recovered":
                item["unjudged"] = _unjudged_fails(sessions, entry)
            if kind == "second-review":
                item["stopped"] = _stopped_fails(sessions, entry)
            if kind == "verify":
                item["unmeasured"] = _unmeasured_runs(sessions, entry)
            if kind == "worklog-gate":
                item["waivedSends"] = _waived_sends(sessions, entry)
            items.append(item)
        except re.error as err:
            print("pulse-scan: %s matcher error: %s" % (entry["id"], err), file=sys.stderr)
            items.append({**base, "applied": None, "complied": None,
                          "rate": None, "status": "error"})
    return items, _all_models(sessions), _all_efforts(sessions)


def _overall(items):
    rates = [i["rate"] for i in items if isinstance(i.get("rate"), (int, float))]
    return round(sum(rates) / len(rates)) if rates else None


def _by_tier(items):
    """Mean rate per tier, over items with a numeric rate — so the headline
    never rests on a single cross-tier number."""
    buckets = {}
    for i in items:
        if isinstance(i.get("rate"), (int, float)):
            buckets.setdefault(i["tier"], []).append(i["rate"])
    return {t: round(sum(v) / len(v)) for t, v in buckets.items()}


def _prev_overall(history_path):
    if not os.path.exists(history_path):
        return None
    last = None
    with open(history_path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                last = line
    if not last:
        return None
    try:
        return json.loads(last).get("overall")
    except ValueError:
        return None


def write_outputs(items, pulse_dir, board_dir, now_iso, window_days, door, weight):
    os.makedirs(pulse_dir, exist_ok=True)
    os.makedirs(board_dir, exist_ok=True)
    history_path = os.path.join(pulse_dir, "history.jsonl")
    overall = _overall(items)
    prev = _prev_overall(history_path)
    delta = (overall - prev) if (overall is not None and prev is not None) else None
    with open(history_path, "a", encoding="utf-8") as fh:
        # weight is written even when None: a null says this run measured
        # nothing, where an absent key says an older scanner wrote the line.
        fh.write(json.dumps({"ts": now_iso, "window": window_days,
                             "overall": overall, "weight": weight, "items": items},
                            ensure_ascii=False) + "\n")
    snapshot = {
        "channel": "pulse",
        "headline": {"overall": overall, "delta": delta, "byTier": _by_tier(items)},
        "items": items,
        "updated": now_iso,
        "url": door,
        "source": "pulse-scan",
    }
    with open(os.path.join(board_dir, "pulse.json"), "w", encoding="utf-8") as fh:
        json.dump(snapshot, fh, ensure_ascii=False, indent=2)


def _default_roots():
    override = os.environ.get("PULSE_ROOTS")
    if override:
        return override.split(":")
    # Built by formatting rather than as literal path strings: install-codex.py
    # blind-text-replaces this file's own Claude-root self-references with the
    # Codex root being installed (see its `replacements` tuple) — correct for a
    # hook's own path, but this list must survive verbatim into every profile
    # so the pulse reads all six roots, not just the codex three (doubled) it
    # was silently collapsing to.
    return [f"~/.{runtime}{suffix}"
            for runtime in ("claude", "codex")
            for suffix in ("", "-personal", "-work")]


# A doc CLAUDE.md loads into every session by naming it with a leading @.
_AT_REF_RE = re.compile(r"@(docs/[\w./-]+\.md)")

# The name that marks a UserPromptSubmit hook as one that only prints (see
# _reminder_commands), and how long one may take to answer.
_REMINDER_SUFFIX = "-reminder.sh"
REMINDER_TIMEOUT = 20


def _read_text(path):
    """A file's text, or None when it cannot be read."""
    try:
        with open(path, encoding="utf-8", errors="ignore") as fh:
            return fh.read()
    except OSError:
        return None


def _always_loaded(root):
    """Characters a session under this config root loads before any prompt:
    its CLAUDE.md plus each `@docs/...` file CLAUDE.md names — the set
    docs/workflow/maintenance.md's compaction rule weighs. None when the root
    has no CLAUDE.md; a named doc that is missing adds nothing."""
    claude_md = _read_text(os.path.join(root, "CLAUDE.md"))
    if claude_md is None:
        return None
    docs = (_read_text(os.path.join(root, ref))
            for ref in sorted(set(_AT_REF_RE.findall(claude_md))))
    return len(claude_md) + sum(len(doc) for doc in docs if doc is not None)


def _unmeasured(why):
    """None, for a reminder count that could not be taken, with the cause on
    stderr as _ask_judge leaves its own: the page can only say "not measured",
    and whoever ran the scan needs to know which hook and why."""
    print("pulse-scan: reminders unmeasured (%s)" % why, file=sys.stderr)
    return None


def _reminder_commands(root):
    """The UserPromptSubmit hooks this root's settings.json wires whose script
    is named *-reminder.sh, as argv lists. The name is the contract: a reminder
    only prints. The pollers wired beside them (handoff-poll.sh and its kin)
    consume messages when run, so nothing else is ever executed from here.

    [] when the root has no settings.json, or it wires none: no reminder is a
    true zero. None when the file is there and does not read as hook settings,
    since nothing can then be said about what is wired."""
    path = os.path.join(root, "settings.json")
    if not os.path.exists(path):
        return []
    try:
        with open(path, encoding="utf-8") as fh:
            wired = json.load(fh).get("hooks", {}).get("UserPromptSubmit", [])
        # `or ""`: an entry with no command, or a null one, is no reminder; a
        # None handed to shlex.split raises on a new Python and reads stdin on
        # an old one.
        commands = [shlex.split(hook.get("command") or "")
                    for group in wired for hook in group.get("hooks", [])]
    except (OSError, ValueError, TypeError, AttributeError) as err:
        return _unmeasured("%s does not read as hook settings: %s" % (path, err))
    return [argv for argv in commands if argv and argv[0].endswith(_REMINDER_SUFFIX)]


def _hook_context(stdout):
    """What a hook's stdout adds to the prompt, always as text. Output that is
    not a JSON object is added as it stands. A JSON reply adds only the string
    it carries as additionalContext — nothing when it carries none, or carries
    something that is no string."""
    try:
        reply = json.loads(stdout)
    except ValueError:
        return stdout
    if not isinstance(reply, dict):
        return stdout
    specific = reply.get("hookSpecificOutput")
    context = specific.get("additionalContext") if isinstance(specific, dict) else None
    return context if isinstance(context, str) else ""


def _reminder_chars(root):
    """Characters the reminder hooks add to every prompt, measured by running
    each one (see _reminder_commands) on an empty prompt and counting what it
    emits (see _hook_context). None — unmeasured, never zero — when the
    settings do not read, when bash is absent, or when any hook times out or
    exits non-zero: the sum of the rest would understate the cost without
    saying so. A hook that exits 0 and prints nothing counts as the zero it
    is. Each script is handed to bash rather than executed, so a Windows
    python can start it; that route is untested on Windows."""
    commands = _reminder_commands(root)
    if commands is None:
        return None
    payload = json.dumps({"hook_event_name": "UserPromptSubmit", "prompt": "", "cwd": root})
    total = 0
    for argv in commands:
        script = os.path.basename(argv[0])
        try:
            done = subprocess.run(["bash", os.path.expanduser(argv[0])] + argv[1:],
                                  input=payload, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace",
                                  timeout=REMINDER_TIMEOUT, cwd=root)
        except (OSError, ValueError, subprocess.SubprocessError) as err:
            return _unmeasured("%s: %s" % (script, err))
        if done.returncode != 0:
            return _unmeasured("%s exited %d" % (script, done.returncode))
        total += len(_hook_context(done.stdout))
    return total


def _config_weight(roots):
    """{alwaysLoaded, reminders} for the heaviest config root, or None when no
    root carries a CLAUDE.md. Heaviest, because a default root may hold only
    the stub install.sh leaves beside a profile root, while every full copy is
    the same bytes; a tie falls to path order, which changes only the folder
    the reminders are run from — and worklog-reminder.sh names that folder, so
    the count moves by a few characters with it. Recorded with each run so
    maintenance.md's question — did the rows fall while the weight rose — can
    be read from history.jsonl rather than rebuilt from git."""
    weighed = []
    for root in roots:
        root = os.path.expanduser(root)
        chars = _always_loaded(root)
        if chars is not None:
            weighed.append((chars, root))
    if not weighed:
        return None
    chars, root = max(weighed)
    return {"alwaysLoaded": chars, "reminders": _reminder_chars(root)}


def _history_series(pulse_dir):
    """Every prior run as {ts, overall, items, weight}, in file order — items
    rides along so the trend can be re-cut by tab/model on the client, not just
    redraw the one cross-tier number every run was reduced to at the time;
    weight is None for a run recorded before the scanner measured it."""
    path = os.path.join(pulse_dir, "history.jsonl")
    series = []
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if isinstance(rec.get("overall"), (int, float)) and rec.get("ts"):
                    series.append({"ts": rec["ts"], "overall": rec["overall"],
                                    "items": rec.get("items", []),
                                    "weight": rec.get("weight")})
    return series


def render_dashboard(items, models, efforts, pulse_dir, henneth_dir, now_iso, weight):
    """A self-contained Henneth page with the scorecard + trend inlined. weight
    is this run's _config_weight, None when none could be measured."""
    series = _history_series(pulse_dir)
    overall = _overall(items)
    if isinstance(overall, (int, float)):
        series = series + [{"ts": now_iso, "overall": overall, "items": items,
                            "weight": weight}]
    data = json.dumps({"items": items, "series": series, "ts": now_iso,
                       "models": models, "efforts": efforts,
                       "sizes": list(SIZE_ORDER), "ungauged": UNGAUGED,
                       "weight": weight, "prReview": _pr_review(pulse_dir)})
    html = _PAGE.replace("/*DATA*/", data)
    try:
        os.makedirs(henneth_dir, exist_ok=True)
        with open(os.path.join(henneth_dir, "adherence-pulse.html"), "w", encoding="utf-8") as fh:
            fh.write(html)
    except OSError as err:
        print("pulse-scan: cannot render dashboard: %s" % err, file=sys.stderr)
        return None
    return "adherence-pulse.html"


_PR_BUCKETS = ("small", "medium", "large", "all")
_PR_BUCKET_KEYS = ("prs", "reviewed", "judged", "unique", "human_only", "mithrandir_only", "both")
_PR_SUMMARY_KEYS = ("open", "closed", "failed", "pending")
_PR_SEVERITIES = ("blocker", "nice", "nit")
_PR_THRESHOLDS = ("small_below", "medium_max")


def _pr_review(pulse_dir):
    """pr-review.json's summary and size thresholds for the page's PR panel, or
    None when the collector has not run or its file cannot be read. The per-PR
    records stay behind: the panel shows totals only. A file of any other shape
    is refused here, because the panel's script would throw on it before the
    rest of the page renders."""
    try:
        with open(os.path.join(pulse_dir, "pr-review.json"), encoding="utf-8") as fh:
            doc = json.load(fh)
        review = {"summary": doc["summary"], "thresholds": doc["thresholds"]}
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return review if _pr_review_whole(review) else None


def _pr_review_whole(review):
    """True when every count the panel reads is present and numeric."""
    number = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)
    try:
        summary, buckets = review["summary"], review["summary"]["buckets"]
        counts = [summary[k] for k in _PR_SUMMARY_KEYS]
        counts += [review["thresholds"][k] for k in _PR_THRESHOLDS]
        for name in _PR_BUCKETS:
            counts += [buckets[name][k] for k in _PR_BUCKET_KEYS]
            counts += [buckets[name]["severity"][k] for k in _PR_SEVERITIES]
    except (KeyError, TypeError):
        return False
    return all(number(v) for v in counts)


_PAGE = """<meta charset="utf-8">
<link rel="stylesheet" href="skadi-theme.css">
<title>Adherence Pulse</title>
<link rel="icon" href="data:image/svg+xml,<svg xmlns=%22http://www.w3.org/2000/svg%22 viewBox=%220 0 16 16%22><text y=%2213%22 font-size=%2214%22>%F0%9F%93%8A</text></svg>">
<style>
  body{font-family:ui-sans-serif,system-ui,sans-serif;margin:1.2rem;}
  .kpi{font-size:2.4rem;font-weight:700;}
  .weight{font-size:.72rem;color:#87795e;margin:.2rem 0 0;}
  .trendlabel{font-size:.7rem;color:#87795e;margin-top:.6rem;}
  table{border-collapse:collapse;width:100%;margin-top:.6rem;font-size:.85rem;}
  th,td{text-align:left;padding:.35rem .5rem;border-bottom:1px solid #cbb89a;}
  th{font-size:.7rem;text-transform:uppercase;letter-spacing:.04em;color:#87795e;}
  /* the notes beneath a row can run long; they must not squeeze a rate or a count onto two lines */
  #rows td:nth-child(2),#rows td:nth-child(3){white-space:nowrap;}
  tbody tr:nth-child(even){background:rgba(203,184,154,.12);}
  .tiergroup td{padding-top:.9rem;font-size:.68rem;text-transform:uppercase;letter-spacing:.06em;color:#87795e;border-bottom:1px solid #cbb89a;}
  .badge{font-size:.6rem;text-transform:uppercase;border:1px solid #cbb89a;border-radius:999px;padding:.05rem .4rem;}
  .badge.pending,.badge.no-sweep,.badge.no-data,.badge.thin{border-color:#a99b7d;} .badge.error{border-color:#a33;color:#a33;}
  .pending{opacity:.5;} .meter{height:6px;background:#e2d6bb;border-radius:999px;overflow:hidden;margin-top:.25rem;}
  .meter i{display:block;height:100%;background:#7a5c2e;}
  .tabs{display:flex;gap:.4rem;margin:.6rem 0 .2rem;}
  .tabbtn{border:1px solid #cbb89a;border-radius:6px;padding:.3rem .8rem;font-size:.8rem;background:none;cursor:pointer;color:inherit;}
  .tabbtn.active{background:#7a5c2e;color:#fff;border-color:#7a5c2e;}
  .tabnote{font-size:.7rem;color:#87795e;margin:.2rem 0 0;}
  .modelchips{display:flex;gap:.35rem;margin:.5rem 0 .2rem;flex-wrap:wrap;}
  .cutrow{display:flex;align-items:center;gap:.5rem;}
  /* fixed width, so the three labels align into one scannable column */
  .cutlabel{font-size:.7rem;color:#87795e;width:3.5rem;flex:none;text-align:right;}
  /* bottom margin, not .tabnote's top: adjacent margins collapse to the larger */
  .cutlegend{font-size:.7rem;color:#87795e;margin:.35rem 0 .6rem;}
  .chip{border:1px solid #cbb89a;border-radius:999px;padding:.18rem .7rem;font-size:.72rem;background:none;cursor:pointer;color:inherit;}
  .chip.active{background:#a68a52;color:#fff;border-color:#a68a52;}
  .info{border:1px solid #cbb89a;border-radius:999px;width:1.15rem;height:1.15rem;line-height:1;font-size:.8rem;padding:0;background:none;cursor:pointer;color:#87795e;vertical-align:middle;}
  .info:hover{border-color:#7a5c2e;color:#7a5c2e;} .info.active{background:#7a5c2e;color:#fff;border-color:#7a5c2e;}
  .critrow{display:none;} .critrow.open{display:table-row;}
  .critrow td{background:rgba(203,184,154,.18);border-bottom:1px solid #cbb89a;}
  .crit{font-size:.78rem;line-height:1.5;color:#5c5138;padding:.15rem .1rem;}
  .crit .ok{color:#3f7a3f;font-weight:700;} .crit .no{color:#a33;font-weight:700;}
  .gaterow td{background:rgba(203,184,154,.10);border-bottom:1px solid #cbb89a;}
  .gatewrap{display:flex;gap:1.1rem;align-items:flex-start;flex-wrap:wrap;padding:.35rem .1rem .55rem;}
  .gatewrap svg{background:rgba(203,184,154,.14);border:1px solid #cbb89a;border-radius:3px;}
  .gaxis{font:400 8px/1 ui-sans-serif,system-ui,sans-serif;fill:#87795e;}
  .glegend{font-size:.72rem;color:#4a4235;}
  .glegend div{margin:.2rem 0;white-space:nowrap;}
  .glegend i{display:inline-block;width:.85rem;height:.18rem;vertical-align:middle;margin-right:.35rem;}
  .glegend b{font-variant-numeric:tabular-nums;}
  .gnote{font-size:.72rem;color:#87795e;font-style:italic;margin:.15rem 0 0;}
  .gempty{font-size:.78rem;color:#87795e;font-style:italic;padding:.55rem .1rem;}
  .headerrow{display:flex;justify-content:space-between;align-items:baseline;flex-wrap:wrap;gap:.5rem;}
  .langswitch{display:flex;gap:.35rem;}
  .prreview{margin-top:2rem;}
  .prreview h2{font-size:1.05rem;margin:.2rem 0 .1rem;}
  .prcounts{font-size:.8rem;display:flex;gap:.9rem;flex-wrap:wrap;margin:.5rem 0 .2rem;}
  .prcounts b,.prfacts b,.prtable td{font-variant-numeric:tabular-nums;}
  .prwarn,.prfew{color:#a33;} .prfew{font-size:.75rem;}
  /* exact values never truncate: a narrow window scrolls the table instead */
  .prwrap{overflow-x:auto;}
  .prtable th,.prtable td{text-align:right;white-space:nowrap;}
  .prtable th:first-child,.prtable td:first-child{text-align:left;}
  .prtotal td{font-weight:700;border-top:2px solid #cbb89a;}
  .prfacts{font-size:.8rem;margin:.6rem 0 .2rem;line-height:1.6;}
  .prfoot{font-size:.7rem;color:#87795e;margin-top:.3rem;}
  .prempty{font-size:.85rem;color:#87795e;font-style:italic;padding:.9rem .1rem;}
</style>
<div class="headerrow">
  <h1 id="pageTitle">Adherence Pulse</h1>
  <div class="langswitch" id="langSwitch">
    <button class="chip" data-lang="en">EN</button>
    <button class="chip" data-lang="zh">中文</button>
  </div>
</div>
<div class="tabs" id="tabs">
  <button class="tabbtn active" data-tab="direct">Direct</button>
  <button class="tabbtn" data-tab="sweep">Sweep</button>
</div>
<div class="cutrow"><span class="cutlabel" id="lblModel"></span><div class="modelchips" id="modelchips"></div></div>
<div class="cutrow"><span class="cutlabel" id="lblEffort"></span><div class="modelchips" id="effortchips"></div></div>
<div class="cutrow"><span class="cutlabel" id="lblWindow"></span><div class="modelchips" id="windowchips"></div></div>
<div class="cutlegend" id="cutlegend"></div>
<div class="tabnote" id="tabnote"></div>
<div class="kpi" id="overall">—</div>
<div class="weight" id="weight"></div>
<div class="trendlabel" id="trendlabel">trend, by run date</div>
<svg id="spark" width="320" height="60"></svg>
<table>
  <thead><tr><th id="colItem">Item</th><th id="colRate">Rate</th><th id="colN">n</th></tr></thead>
  <tbody id="rows"></tbody>
</table>
<section class="prreview">
  <h2 id="prTitle"></h2>
  <p class="tabnote" id="prScope"></p>
  <div id="prBody"></div>
</section>
<script>
const DATA = /*DATA*/;
const esc = (s) => String(s == null ? "" : s).replace(/[&<>]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;"}[c]));
const criterionHtml = (s) => esc(s)
  .replace(/✓/g, '<span class="ok">✓</span>')
  .replace(/✗/g, '<span class="no">✗</span>');
const TIER_ORDER = ["heuristic", "structural", "deterministic"];
const tierRank = (t) => { const i = TIER_ORDER.indexOf(t); return i === -1 ? TIER_ORDER.length : i; };

const STRINGS = {
  en: {
    title: "Adherence Pulse",
    tabDirect: "Direct", tabSweep: "Sweep",
    trend: "trend, by run date",
    colItem: "Item", colRate: "Rate", colN: "n",
    overall: "Overall",
    pending: "pending", error: "error", noSweep: "no sweep data", noData: "no data",
    thin: "thin",
    infoTitle: "What counts as success / failure",
    modelNote: (m) => ` · showing only ${m}'s runs, recomputed independently.`,
    effortNote: (e) => ` · showing only runs at ${e} effort, recomputed independently.`,
    windowNote: (d) => ` · showing only the last ${d} days, summed from each row's own days. A span omits any run whose transcript carried no date; only All counts those.`,
    modelEffortNote: (m, e) => ` · showing only ${m}'s runs at ${e} effort, recomputed independently.`,
    modelWindowNote: (m, d) => ` · showing only ${m}'s runs from the last ${d} days, summed from each row's own days.`,
    effortWindowNote: (e, d) => ` · showing only runs at ${e} effort from the last ${d} days, summed from each row's own days.`,
    windowAll: "All",
    trendWholeScan: "whole scan",
    cutModel: "Model", cutEffort: "Effort", cutWindow: "Window",
    cutLegend: "Model, effort and window compose two at a time — pick a second and it narrows the first instead of resetting it; a third collapses the pair back to itself, since a three-way cell was never tallied.",
    tabNotes: {
      direct: "workflow rows count sessions with no /loop or /amon-sul in them — a hand-typed command inside such a session is still counted as sweep.",
      sweep: "workflow rows only — grammar and free-form gate rows carry no sweep concept, so they're dropped from this tab.",
    },
    tiers: { heuristic: "heuristic", structural: "structural", deterministic: "deterministic" },
    gateEmpty: "No plan gate has been judged yet — the rate and its trend fill in as gauges are answered.",
    gateAbandoned: (n) => `${n} gate${n === 1 ? "" : "s"} abandoned — excluded from the rate, since silence is no verdict on a plan.`,
    reviewExcluded: (silent, skipped) => `Excluded from this rate: ${silent} segment${silent === 1 ? "" : "s"} closed with no review${skipped ? `, ${skipped} explicitly skipped` : ""} — a review never run is no verdict on the work.`,
    reviewWaived: (n) => `${n} segment${n === 1 ? "" : "s"} waived the review with a reasoned SKIPPED — excluded from this rate, neither credited nor penalized.`,
    bugUnattributed: (n) => `${n} bug report${n === 1 ? "" : "s"} named no completion — each still counts its target clean, so this rate reads high by up to that many.`,
    runsUnmeasured: (n) => `${n} run${n === 1 ? "" : "s"} piped their output without 'set -o pipefail', so the exit status read is the pipe's, not the check's — excluded rather than counted as passes.`,
    worklogWaived: (sent, unsent) => `${sent + unsent} segment${sent + unsent === 1 ? "" : "s"} closed with a reasoned SKIPPED — excluded from this rate: ${sent} sent an entry, ${unsent} did not.`,
    secondStopped: (n) => `${n} segment${n === 1 ? "" : "s"} closed on FAIL with no second review — excluded from this rate, since ${n === 1 ? "it" : "they"} claimed no pass.`,
    byRounds: "By review rounds — ", byRoundsWholeScan: "By review rounds, whole scan — ",
    rounds: { none: "no review", one: "one round", more: "two or more" },
    bySize: "By size — ", bySizeWholeScan: "By size, whole scan — ",
    sizes: { ungauged: "no gauge" },
    sizeCell: (label, rate, complied, applied, waived) => `${label} ${rate} (${complied}/${applied}${waived ? `, ${waived} waived` : ""})`,
    sizeWaivedOnly: (label, waived) => `${label} (${waived} waived)`,
    sizeJoin: " · ",
    waiverReasons: { code: "small code change", other: "other" },
    waiverLine: (reasons, code, total, unreadable) => `Reasons given: ${reasons}. ${code} of the ${total} authored a code file${unreadable ? `; ${unreadable} left no readable path` : ""}.`,
    weightLine: (chars, change, since, reminders) => `Always-loaded rules: ${chars} chars${change ? ` (${change} since ${since}, the first run that recorded it)` : ""} · reminders: ${reminders ? `${reminders} chars per prompt` : "not measured"}`,
    day: (n) => `${n} day${n === 1 ? "" : "s"}`,
    gateAria: "Plan acceptance rate by session date, one line per model",
    prTitle: "Skadi PR reviews",
    prScope: "PRs Skadi opened and merged, and how many issues review found in them. Not affected by the Direct/Sweep tabs or the model, effort and window filters above.",
    prMerged: "Merged", prOpen: "Open", prClosed: "Closed", prPending: "Awaiting judgment", prFailed: "Fetch failed",
    prCols: ["Size (changed lines)", "PRs", "Unique issues / PR", "Human only", "Mithrandir only", "Both found"],
    prSmall: "Small", prMedium: "Medium", prLarge: "Large", prAll: "All",
    prFew: "⚠ few PRs",
    prCoverage: "Mithrandir coverage", prCoverageWhat: " (of the issues humans found, the share Mithrandir had already found)",
    prReviewed: (n) => `Mithrandir reviewed ${fmtN(n)} PR${n === 1 ? "" : "s"}`,
    prSeverity: "Severity (issues Mithrandir took part in): ",
    prSev: { blocker: "Blocker", nice: "Nice to have", nit: "Nit" },
    prHumanNote: "“Human” counts comments, not defects",
    prFewNote: (n) => `⚠ fewer than ${n} judged PRs`,
    prPendingNote: "Awaiting judgment: merged, not yet grouped by the model, left out of the averages",
    prFailedNote: "Fetch failed: retried on the next /este run",
    prSizeNote: "size leaves out lock files and generated code",
    prEmpty: "No merged PRs yet. PRs opened by /celebrimbor, /working or /aule appear here once merged.",
  },
  zh: {
    title: "遵循度脈動",
    tabDirect: "直接", tabSweep: "掃描",
    trend: "趨勢（依執行日期）",
    colItem: "項目", colRate: "比率", colN: "n",
    overall: "總體",
    pending: "待建", error: "錯誤", noSweep: "無掃描資料", noData: "無資料",
    thin: "樣本過少",
    infoTitle: "什麼算通過／未通過",
    modelNote: (m) => `．僅顯示 ${m} 的執行紀錄，獨立重新計算。`,
    effortNote: (e) => `．僅顯示 ${e} 推理強度的執行紀錄，獨立重新計算。`,
    windowNote: (d) => `．僅顯示最近 ${d} 天，由各列自己的逐日明細加總而來。轉錄檔未帶日期的執行不屬於任何一段時間窗口，只有「全部」會計入它們。`,
    modelEffortNote: (m, e) => `．僅顯示 ${m} 在 ${e} 推理強度下的執行紀錄，獨立重新計算。`,
    modelWindowNote: (m, d) => `．僅顯示 ${m} 最近 ${d} 天的執行紀錄，由各列自己的逐日明細加總而來。`,
    effortWindowNote: (e, d) => `．僅顯示 ${e} 推理強度最近 ${d} 天的執行紀錄，由各列自己的逐日明細加總而來。`,
    windowAll: "全部",
    trendWholeScan: "整段掃描",
    cutModel: "模型", cutEffort: "推理強度", cutWindow: "時間窗口",
    cutLegend: "模型、推理強度與時間窗口最多兩兩合成——選了第二項，會收窄第一項而非讓它回到總體；選到第三項，組合會收回為它自己，因為三者交叉的儲存格從未被統計過。",
    tabNotes: {
      direct: "workflow 類項目計入沒有 /loop 或 /amon-sul 的 session——這類 session 裡手動輸入的指令仍算作 sweep。",
      sweep: "只涵蓋 workflow 類項目——grammar 與 free-form gate 沒有 sweep 的概念，因此不列入這個分頁。",
    },
    tiers: { heuristic: "啟發式", structural: "結構性", deterministic: "確定性" },
    gateEmpty: "尚未有任何計畫關卡被判定——比率與趨勢會隨著量表被回答而逐漸填入。",
    gateAbandoned: (n) => `${n} 個關卡遭放棄——不計入比率，沉默不代表對計畫的任何判決。`,
    reviewExcluded: (silent, skipped) => `不計入此比率：${silent} 個段落未經審查即收尾${skipped ? `，另有 ${skipped} 個明示略過` : ""}——未曾進行的審查，對成果不構成任何判決。`,
    reviewWaived: (n) => `${n} 個段落以具名理由的 SKIPPED 免除審查——不計入此比率，既不記功亦不記過。`,
    bugUnattributed: (n) => `${n} 筆缺陷回報指不出對應的完成項——它們的目標仍被算作乾淨，因此此比率最多高估這麼多。`,
    runsUnmeasured: (n) => `${n} 次執行把輸出接上管線卻未加 'set -o pipefail'，讀到的結束碼屬於管線而非檢查本身——予以排除，而不是記成通過。`,
    worklogWaived: (sent, unsent) => `${sent + unsent} 個段落以具名理由的 SKIPPED 收尾——不計入此比率：${sent} 段已送出，${unsent} 段未送出。`,
    secondStopped: (n) => `${n} 個段落以 FAIL 收尾、未做第二次審查——不計入此比率，因為並未宣稱通過。`,
    byRounds: "依審查輪數 — ", byRoundsWholeScan: "依審查輪數（整段掃描）— ",
    rounds: { none: "沒審", one: "審一輪", more: "審兩輪以上" },
    bySize: "依規模 — ", bySizeWholeScan: "依規模（整段掃描）— ",
    sizes: { ungauged: "無量表" },
    sizeCell: (label, rate, complied, applied, waived) => `${label} ${rate}（${complied}/${applied}${waived ? `，${waived} 段免除` : ""}）`,
    sizeWaivedOnly: (label, waived) => `${label}（${waived} 段免除）`,
    sizeJoin: "· ",
    waiverReasons: { code: "小幅程式變更", other: "其他" },
    waiverLine: (reasons, code, total, unreadable) => `給出的理由：${reasons}。${total} 段中有 ${code} 段著作了程式碼檔案${unreadable ? `；${unreadable} 段沒有可讀的路徑` : ""}。`,
    weightLine: (chars, change, since, reminders) => `常駐規則：${chars} 字元${change ? `（自 ${since} 首次記錄以來 ${change}）` : " "}· 提醒：${reminders ? `每個 prompt ${reminders} 字元` : "未量測"}`,
    day: (n) => `${n} 天`,
    gateAria: "依 session 日期呈現的計畫接受率，每個模型一條線",
    prTitle: "Skadi PR 審查",
    prScope: "Skadi 開出、已合併的 PR，審查時被找出幾個問題。不受上方直接／掃描分頁，以及模型、推理強度、時間窗口篩選影響。",
    prMerged: "已合併", prOpen: "進行中", prClosed: "關閉", prPending: "待判斷", prFailed: "查詢失敗",
    prCols: ["大小（變更行數）", "PR 數", "不重複 issue / PR", "只有真人", "只有 Mithrandir", "兩者都找到"],
    prSmall: "小", prMedium: "中", prLarge: "大", prAll: "全部",
    prFew: "⚠ 樣本少",
    prCoverage: "Mithrandir 涵蓋率", prCoverageWhat: "（真人找到的問題中，Mithrandir 事先也找到的比例）",
    prReviewed: (n) => `Mithrandir 審過 ${fmtN(n)} 個 PR`,
    prSeverity: "嚴重度（有 Mithrandir 參與的 issue）：",
    prSev: { blocker: "Blocker", nice: "Nice to have", nit: "Nit" },
    prHumanNote: "「真人」算的是留言數，不等於缺陷數",
    prFewNote: (n) => `⚠ 已判斷的 PR 少於 ${n} 個`,
    prPendingNote: "待判斷：已合併但模型還沒分組，暫不計入平均",
    prFailedNote: "查詢失敗：下次執行 /este 會重試",
    prSizeNote: "大小已扣除 lock 檔與產生的程式碼",
    prEmpty: "尚無已合併的 PR。/celebrimbor、/working、/aule 開出的 PR 合併後，會出現在這裡。",
  },
};
let currentLang = (navigator.language || "en").toLowerCase().startsWith("zh") ? "zh" : "en";
const S = () => STRINGS[currentLang];
const statusLabel = (status) => ({
  pending: S().pending, error: S().error, "no-sweep": S().noSweep, "no-data": S().noData,
  thin: S().thin,
}[status] || status);
const tierLabel = (t) => S().tiers[t] || t;
const itemLabel = (i) => (currentLang === "zh" && i.labelZh) ? i.labelZh : i.label;
const itemCriterion = (i) => (currentLang === "zh" && i.criterionZh) ? i.criterionZh : i.criterion;

// Order is load-bearing, not cosmetic: gateModels ranks the models a chart
// actually saw by their position here, and gateSeries hands out hues by that
// rank. So Opus 5 sits below Sonnet 5 rather than at the head where its
// capability would put it — the two swapping places repaints both lines of
// every gate chart, historical runs included, since hues are assigned at draw
// time and never stored. An unlisted id falls back to itself and renders raw,
// which is why superseded models keep their entries.
const MODEL_LABELS = {
  "claude-opus-4-8": "Opus 4.8",
  "claude-sonnet-5": "Sonnet 5",
  "claude-opus-5": "Opus 5",
  "claude-sonnet-4-6": "Sonnet 4.6",
  "claude-fable-5": "Fable 5",
  "gpt-5.6-sol": "Codex Sol",
  "gpt-5.6-terra": "Codex Terra",
  "gpt-5.6-luna": "Codex Luna",
  "gpt-5.2-codex": "Codex 5.2",
};
const modelLabel = (m) => m === "Overall" ? S().overall : (MODEL_LABELS[m] || m);

function viewFor(items, tab) {
  if (tab !== "sweep") return items;
  return items.filter(i => i.kind === "workflow").map(i => {
    if (i.status !== "ok") return i;
    const sw = i.sweep ||
      { applied: 0, complied: 0, rate: null, byModel: {}, byEffort: {}, byDate: {},
        bySize: {}, byModelEffort: {}, byModelDate: {}, byEffortDate: {} };
    // EVERY cut is swapped, not just byModel — the three pairwise cells
    // included. A spread that carried one of them over from the Direct view
    // would leave that chip, or a composed pair touching it, summing the
    // wrong population — silently, since the number is plausible and the row
    // shows no sign it answered for a different set of sessions.
    return { ...i, rate: sw.rate, applied: sw.applied, complied: sw.complied,
             byModel: sw.byModel || {}, byEffort: sw.byEffort || {},
             byDate: sw.byDate || {}, bySize: sw.bySize || {},
             byModelEffort: sw.byModelEffort || {},
             byModelDate: sw.byModelDate || {}, byEffortDate: sw.byEffortDate || {},
             status: sw.applied ? "ok" : "no-sweep" };
  });
}

// Below this many runs a cell reports "thin" instead of a percentage. Measured
// on the first real window rather than guessed: of 17 effort cells, 7 were
// high — every one above 48 runs — and the largest of the other 10 held 7. At a
// floor of 1 the page would have printed "xhigh 100%" off a single run; at 5 it
// printed "max 40%" off five, a figure consistent with anything from roughly
// 1% to 66%. Ten shows nothing outside high today, which is the honest report:
// effort has barely varied yet. Cells become real as they cross it.
//
// Nothing is hidden by this — the n column still prints "2 / 5" beside the
// word. Only the percentage, the part that would lie, is withheld. It guards
// the model cut on the same terms; a rarely-used model earns the same caution.
const THIN_N = 10;

// The per-item trend chart's own floor — smaller than THIN_N because a single
// day naturally carries far fewer judged cases than a 7/30/90-day window.
// Below this, one failing or passing case swings the day's dot to a bare 0%
// or 100%, a coin-flip dressed as a rate; the day is dropped from the LINE
// but its cases still count toward the legend's window total below.
const DAY_MIN_N = 2;

// A single-key cut. byModel and byEffort are flat splits of the same totals;
// applyModelEffort below reads the pairwise cell instead when both a model
// and an effort are chosen together.
function applyCut(items, bucketName, key) {
  if (key === "Overall") return items;
  return items.map(i => {
    if (i.status !== "ok") return i;
    const cell = (i[bucketName] || {})[key];
    if (!cell) return { ...i, rate: null, applied: 0, complied: 0, status: "no-data" };
    if (cell.applied < THIN_N) {
      return { ...i, rate: null, applied: cell.applied, complied: cell.complied, status: "thin" };
    }
    return { ...i, rate: cell.rate, applied: cell.applied, complied: cell.complied };
  });
}

function applyModel(items, model) {
  return applyCut(items, "byModel", model);
}

function applyEffort(items, effort) {
  return applyCut(items, "byEffort", effort);
}

// The one pairwise cell with no date axis: model and effort chosen together,
// doubly nested (model, then effort) rather than a flat "model|effort" key —
// classified the same no-data/thin/ok way applyCut classifies its single cell.
function applyModelEffort(items, model, effort) {
  return items.map(i => {
    if (i.status !== "ok") return i;
    const cell = ((i.byModelEffort || {})[model] || {})[effort];
    if (!cell) return { ...i, rate: null, applied: 0, complied: 0, status: "no-data" };
    if (cell.applied < THIN_N) {
      return { ...i, rate: null, applied: cell.applied, complied: cell.complied, status: "thin" };
    }
    return { ...i, rate: cell.rate, applied: cell.applied, complied: cell.complied };
  });
}

// The oldest day a span still includes, as the YYYY-MM-DD its byDate keys use.
// A declaration, not a const arrow: the test lifts this out of _PAGE by
// matching `function <name>(`, as it does for every other function it exercises.
const MS_PER_DAY = 86400000;

// A span of N days counts today as the first, so it reaches back N-1.
function windowCutoff(days) {
  return new Date(Date.now() - (Number(days) - 1) * MS_PER_DAY).toISOString().slice(0, 10);
}

// A span, not a split — byDate (or a byModelDate/byEffortDate row) is summed
// across the days inside it. Shared by applyWindow and its two pairwise
// counterparts below, which differ only in which per-day histogram they hand
// in: the item's own byDate, or one row of a byModelDate/byEffortDate nest.
//
// A span is also never quite "All", even at the scan's own width: a run whose
// transcript line carried no timestamp scores in the totals but joins no day,
// so it is present in All and absent from every span. That is the honest
// reading — it happened, but it cannot be placed on a time axis.
function foldSpan(byDate, cutoff) {
  const inSpan = Object.entries(byDate || {}).filter(([d]) => d >= cutoff);
  const applied = inSpan.reduce((a, [, c]) => a + c.applied, 0);
  const complied = inSpan.reduce((a, [, c]) => a + c.complied, 0);
  return { hasData: inSpan.length > 0, applied, complied };
}

function windowClassify(item, cutoff, pickByDate) {
  const { hasData, applied, complied } = foldSpan(pickByDate(item), cutoff);
  if (!hasData) return { ...item, rate: null, applied: 0, complied: 0, status: "no-data" };
  if (applied < THIN_N) return { ...item, rate: null, applied, complied, status: "thin" };
  return { ...item, applied, complied, rate: Math.round((100 * complied) / applied) };
}

function applyWindow(items, days) {
  if (days === "All") return items;
  const cutoff = windowCutoff(days);
  return items.map(i => i.status !== "ok" ? i : windowClassify(i, cutoff, x => x.byDate));
}

// model and window chosen together: the model's own day-by-day slice, summed
// across the span, rather than the model's whole-history rate or the whole
// fleet's rate for that span.
function applyModelWindow(items, model, days) {
  const cutoff = windowCutoff(days);
  return items.map(i => i.status !== "ok" ? i : windowClassify(i, cutoff, x => (x.byModelDate || {})[model]));
}

// effort and window chosen together — the effort-axis twin of applyModelWindow.
function applyEffortWindow(items, effort, days) {
  const cutoff = windowCutoff(days);
  return items.map(i => i.status !== "ok" ? i : windowClassify(i, cutoff, x => (x.byEffortDate || {})[effort]));
}

// One cut, or a composed pair of two — never all three, since a model × effort
// × window cell was never tallied; the interaction the file used to say was
// simply uncomputed now has two of its three faces, but not the third. When
// two of the three selectors are active the matching pairwise cell answers;
// with one, the plain cut; with none, the item stands as scanned. The click
// handlers below hold the invariant that at most two are ever active at
// once — a third click collapses the standing pair back to Overall/All rather
// than attempting the still-uncomputed triple.
// The spans the window chips offer. "All" is the scan's own width and is not a
// span: it alone includes runs that carry no date.
const WINDOWS = ["All", "1", "7", "30", "90"];

function applySelection(items, model, effort, days) {
  const m = model !== "Overall", e = effort !== "Overall", w = Boolean(days) && days !== "All";
  if (m && e) return applyModelEffort(items, model, effort);
  if (m && w) return applyModelWindow(items, model, days);
  if (e && w) return applyEffortWindow(items, effort, days);
  if (w) return applyWindow(items, days);
  if (e) return applyEffort(items, effort);
  return applyModel(items, model);
}

// Every size side by side beneath the row, in DATA.sizes' order: comparing
// minimum against heavy should cost no clicks, as the gate chart's lines cost
// none. The cells answer for the whole scan — no size × model, × effort or
// × window cell was tallied — so when a chip is active the label says so, the
// way the trend label does under a window. A cell under THIN_N keeps its
// counts and withholds the rate, the floor applyCut holds.
//
// Where the row carries waivers, each cell also names how many its size
// waived: the rate leaves those out of both sides, so without the count a size
// that waives a quarter of its segments would read like one that waives none.
// A size with waivers and no scored segment is drawn by that count alone.
// Counts are printed as the row's own n column prints them, ungrouped.
//
// A row with no gauged cell draws nothing: "no gauge" standing alone is the
// row's own figure under another name, and leaves nothing to compare.
function sizeLine(item, cutActive) {
  const waivedBy = (item.waivers || {}).bySize || {};
  const cells = (DATA.sizes || [])
    .map(size => ({ size, cell: (item.bySize || {})[size], waived: waivedBy[size] || 0 }))
    .filter(c => (c.cell && c.cell.applied) || c.waived);
  if (!cells.some(c => c.size !== DATA.ungauged)) return "";
  const parts = cells.map(({ size, cell, waived }) => {
    const name = S().sizes[size] || size;
    if (!(cell && cell.applied)) return S().sizeWaivedOnly(name, waived);
    return S().sizeCell(name, cell.applied < THIN_N ? S().thin : cell.rate + "%",
      cell.complied, cell.applied, waived);
  });
  const label = cutActive ? S().bySizeWholeScan : S().bySize;
  return `<p class="gnote">${esc(label + parts.join(S().sizeJoin))}</p>`;
}

// The bug row's completions split by how many review rounds each drew. Like
// sizeLine's, these cells answer for the whole scan and say so under a chip.
const ROUND_ORDER = ["none", "one", "more"];
function roundsLine(item, cutActive) {
  const parts = ROUND_ORDER
    .map(key => ({ key, cell: (item.byRounds || {})[key] }))
    .filter(c => c.cell && c.cell.applied)
    .map(({ key, cell }) => S().sizeCell(S().rounds[key],
      cell.applied < THIN_N ? S().thin : cell.rate + "%", cell.complied, cell.applied, 0));
  if (!parts.length) return "";
  const label = cutActive ? S().byRoundsWholeScan : S().byRounds;
  return `<p class="gnote">${esc(label + parts.join(S().sizeJoin))}</p>`;
}

// Six- and seven-digit character counts read better grouped; nothing else on
// the page groups its digits.
const fmtN = (n) => Number(n).toLocaleString("en-US");

// The config's own weight, beneath the headline: what every session loads
// before a prompt, and what the reminder hooks add to each one. The change is
// read against the first run in the series that recorded a weight; when this
// run is that first there is nothing to compare with, and none is shown. A
// reminder count the scan could not take reads "not measured", never zero.
function weightLine() {
  const now = DATA.weight;
  if (!now || typeof now.alwaysLoaded !== "number") return "";
  const first = (DATA.series || []).find(p => p.weight && typeof p.weight.alwaysLoaded === "number");
  const since = first && first.ts !== DATA.ts ? first : null;
  const delta = since ? now.alwaysLoaded - since.weight.alwaysLoaded : 0;
  const change = since ? (delta < 0 ? "-" : "+") + fmtN(Math.abs(delta)) : "";
  const reminders = typeof now.reminders === "number" ? fmtN(now.reminders) : "";
  return S().weightLine(fmtN(now.alwaysLoaded), change, since ? since.ts.slice(0, 10) : "", reminders);
}

// What the waived count above it was made of: the reason each waiver gave,
// most used first, then how many authored a code file. A reason the rubric
// names brings its own two labels; the tally's two fallbacks are named here.
function reasonsLine(item) {
  const tally = item.waivers;
  if (!tally || !(tally.byReason || []).length) return "";
  const name = (r) => (currentLang === "zh" && r.labelZh) || r.label || S().waiverReasons[r.id] || r.id;
  const reasons = tally.byReason.map(r => `${name(r)} ${r.count}`).join(" · ");
  return `<p class="gnote">${esc(S().waiverLine(reasons, tally.authoredCode, item.skipped, tally.unreadable))}</p>`;
}

function overallFor(items, tab, model, effort, days) {
  const viewed = applySelection(viewFor(items, tab), model, effort, days);
  const rated = viewed.filter(i => typeof i.rate === "number");
  return rated.length ? Math.round(rated.reduce((a,i)=>a+i.rate,0)/rated.length) : null;
}

// "Overall" is an aggregate, not a peer of the models, so it wears neutral ink;
// only the models take a categorical hue. Hues are assigned in this fixed order
// and never cycled — a fourth model folds into one muted "other" rather than
// repeating a colour and lying about identity. Validated with the dataviz
// palette checker on a light surface: all six checks pass, worst adjacent pair
// ΔE 23.3 under protanopia and 24.0 with normal vision. The theme's own brown
// and green failed that check at ΔE 2.4, which is why these are not them.
const GATE_HUES = ["#1a5fb4", "#a8551a", "#6b3fa0"];
const GATE_OTHER = "#87795e";
const GATE_INK = "#4a4235";

// Roster order first, then anything unrecognised — so a hue belongs to a model,
// not to its rank in the data, and adding a model never repaints the others.
function gateModels(byDate, dates) {
  const seen = new Set();
  dates.forEach(d => Object.keys(byDate[d].byModel || {}).forEach(m => seen.add(m)));
  const roster = Object.keys(MODEL_LABELS);
  return roster.filter(m => seen.has(m)).concat([...seen].filter(m => !roster.includes(m)));
}

function gateSeries(item) {
  // Sorted, not raw insertion order: `points` below feeds the polyline
  // directly, and an out-of-order date list draws a line that zigzags
  // across the chart instead of tracing a left-to-right trend.
  const dates = Object.keys(item.byDate || {}).sort();
  if (!dates.length) return [];
  const models = gateModels(item.byDate, dates);
  const at = (d, m) => m === null ? item.byDate[d] : (item.byDate[d].byModel || {})[m];
  const build = (label, m, colour) => {
    const cells = dates.map(d => ({ date: d, cell: at(d, m) })).filter(p => p.cell);
    // The legend carries the series' total across the window, not its last point.
    // Showing the latest day there made every line read "100%" beside a headline
    // of 73% — numbers that look like totals must be totals.
    const applied = cells.reduce((a, p) => a + p.cell.applied, 0);
    const complied = cells.reduce((a, p) => a + p.cell.complied, 0);
    return {
      label, colour, model: m, applied, complied,
      rate: applied ? Math.round(100 * complied / applied) : null,
      points: cells.filter(p => p.cell.applied >= DAY_MIN_N)
        .map(p => ({ date: p.date, rate: p.cell.rate,
                     n: p.cell.complied + "/" + p.cell.applied })),
    };
  };
  const out = [build(modelLabel("Overall"), null, GATE_INK)];
  models.forEach((m, k) => out.push(
    build(modelLabel(m), m, k < GATE_HUES.length ? GATE_HUES[k] : GATE_OTHER)));
  return out.filter(s => s.points.length);
}

const GATE_BOX = { W: 300, H: 74, L: 26, B: 15, T: 7 };

function gateScales(dates) {
  const { W, H, L, B, T } = GATE_BOX;
  return {
    x: (d) => dates.length > 1
      ? L + (dates.indexOf(d) / (dates.length - 1)) * (W - L - 6) : L + (W - L - 6) / 2,
    y: (v) => T + (1 - v / 100) * (H - B - T),
  };
}

// The selected model's line draws at full strength; the rest dim to a faint
// wash rather than vanish outright — the point is comparison at a glance
// ("was this model the outlier"), which a hidden line can't answer. The
// selected line draws last so it never sits under a dimmed one.
const GATE_DIM_OPACITY = 0.22;

function gateLines(series, scale, selectedModel) {
  const isSelected = (s) =>
    selectedModel === "Overall" ? s.model === null : s.model === selectedModel;
  const ordered = [...series].sort((a, b) => isSelected(a) - isSelected(b));
  return ordered.map(s => {
    const dim = !isSelected(s);
    const opacity = dim ? GATE_DIM_OPACITY : 1;
    const at = (p) => `${scale.x(p.date).toFixed(1)},${scale.y(p.rate).toFixed(1)}`;
    const dots = s.points.map(p =>
      `<circle cx="${scale.x(p.date).toFixed(1)}" cy="${scale.y(p.rate).toFixed(1)}" r="4"
        fill="${s.colour}" fill-opacity="${opacity}" stroke="rgba(252,252,251,.9)"
        stroke-opacity="${opacity}" stroke-width="2"
        ><title>${esc(s.label)} · ${esc(p.date)} · ${esc(p.rate)}% (${esc(p.n)})</title></circle>`).join("");
    return `<polyline fill="none" stroke="${s.colour}" stroke-opacity="${opacity}" stroke-width="2"
      stroke-linejoin="round" points="${s.points.map(at).join(" ")}"/>${dots}`;
  }).join("");
}

function gateLegend(series, abandoned) {
  const rows = series.map(s =>
    `<div><i style="background:${s.colour}"></i>${esc(s.label)} — <b>${esc(s.rate)}%</b>
      <span class="gaxis">${esc(s.complied)}/${esc(s.applied)} over ${esc(S().day(s.points.length))}</span></div>`);
  if (abandoned) {
    rows.push(`<p class="gnote">${esc(S().gateAbandoned(abandoned))}</p>`);
  }
  return rows.join("");
}

function gateChart(item, model) {
  const series = gateSeries(item);
  if (!series.length) {
    return `<div class="gempty">${esc(S().gateEmpty)}</div>`;
  }
  const dates = [...new Set(series.flatMap(s => s.points.map(p => p.date)))].sort();
  const { W, H, L, B, T } = GATE_BOX;
  return `<div class="gatewrap">
    <svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img"
      aria-label="${esc(S().gateAria)}">
      <line x1="${L}" y1="${T}" x2="${L}" y2="${H - B}" stroke="#cbb89a"/>
      <line x1="${L}" y1="${H - B}" x2="${W - 4}" y2="${H - B}" stroke="#cbb89a"/>
      <text class="gaxis" x="2" y="${T + 4}">100</text>
      <text class="gaxis" x="14" y="${H - B + 3}">0</text>
      ${gateLines(series, gateScales(dates), model)}
      <text class="gaxis" x="${L}" y="${H - 4}">${esc(dates[0])}</text>
      ${dates.length > 1 ? `<text class="gaxis" x="${W - 4}" y="${H - 4}"
        text-anchor="end">${esc(dates[dates.length - 1])}</text>` : ""}
    </svg>
    <div class="glegend">${gateLegend(series, item.abandoned)}</div>
  </div>`;
}

// The window is deliberately NOT passed down here. This chart's x-axis is the
// date each pulse RAN; a window asks about the days work HAPPENED. Applying one
// to the other asks each historical run how it did over the last few days —
// a question with no meaning and, for an older run, no answer: measured against
// the real series, a 7-day window left 3 of 52 points standing and a 1-day
// window left 1, which is not a line. Two time axes stacked is one too many, so
// the trend keeps answering for the whole scan and the label says so.
function renderTrend(tab, model, effort) {
  const spark = document.getElementById("spark");
  const pts = (DATA.series || [])
    .map(p => ({ ts: p.ts, overall: overallFor(p.items || [], tab, model, effort) }))
    .filter(p => typeof p.overall === "number");
  const W = 320, H = 60, PAD = 14;
  if (!pts.length) { spark.innerHTML = ""; return; }
  const times = pts.map(p => Date.parse(p.ts));
  const vals = pts.map(p => p.overall);
  const tMin = Math.min(...times), tMax = Math.max(...times);
  const vMax = Math.max(...vals, 100), vMin = Math.min(...vals, 0);
  const x = (t) => times.length > 1 ? ((t - tMin) / Math.max(1, tMax - tMin)) * W : W / 2;
  const y = (v) => (H - PAD) - ((v - vMin) / Math.max(1, vMax - vMin)) * (H - PAD);
  const linePts = times.map((t, i) => `${x(t)},${y(vals[i])}`).join(" ");
  const fmt = (t) => new Date(t).toISOString().slice(0, 10);
  const dots = times.map((t, i) =>
    `<circle cx="${x(t)}" cy="${y(vals[i])}" r="2.5" fill="#7a5c2e"><title>${esc(pts[i].ts)} — ${esc(vals[i])}%</title></circle>`
  ).join("");
  spark.innerHTML =
    `<polyline fill="none" stroke="#7a5c2e" stroke-width="2" points="${linePts}"/>${dots}` +
    `<text x="0" y="${H}" font-size="9" fill="#87795e">${esc(fmt(tMin))}</text>` +
    `<text x="${W}" y="${H}" font-size="9" text-anchor="end" fill="#87795e">${esc(fmt(tMax))}</text>`;
}

let currentTab = "direct";
let currentModel = "Overall";
let currentEffort = "Overall";
let currentWindow = "All";

function render(tab, model, effort, days) {
  currentTab = tab;
  currentModel = model;
  currentEffort = effort;
  currentWindow = days;
  const mSel = model !== "Overall", eSel = effort !== "Overall", wSel = days !== "All";
  const cutNote = (mSel && eSel) ? S().modelEffortNote(modelLabel(model), effort)
    : (mSel && wSel) ? S().modelWindowNote(modelLabel(model), days)
    : (eSel && wSel) ? S().effortWindowNote(effort, days)
    : wSel ? S().windowNote(days)
    : mSel ? S().modelNote(modelLabel(model))
    : eSel ? S().effortNote(effort) : "";
  // The composition cap stands in the legend at all times, not only once a cut
  // is chosen: the reader who has not yet clicked is exactly the one who needs
  // to know the three rows compose two at a time, never all three.
  document.getElementById("tabnote").textContent = S().tabNotes[tab] + cutNote;
  document.getElementById("modelchips").innerHTML = ["Overall", ...DATA.models].map(m =>
    `<button class="chip ${m === model ? "active" : ""}" data-model="${esc(m)}">${esc(modelLabel(m))}</button>`
  ).join("");
  document.getElementById("effortchips").innerHTML = ["Overall", ...DATA.efforts].map(e =>
    `<button class="chip ${e === effort ? "active" : ""}" data-effort="${esc(e)}">${esc(e === "Overall" ? S().overall : e)}</button>`
  ).join("");
  document.getElementById("windowchips").innerHTML = WINDOWS.map(w =>
    `<button class="chip ${w === days ? "active" : ""}" data-window="${esc(w)}">${esc(w === "All" ? S().windowAll : S().day(Number(w)))}</button>`
  ).join("");
  const items = applySelection(viewFor(DATA.items, tab), model, effort, days);
  const rated = items.filter(i => typeof i.rate === "number");
  const overall = rated.length ? Math.round(rated.reduce((a,i)=>a+i.rate,0)/rated.length) : null;
  document.getElementById("overall").textContent = overall == null ? "—" : overall + "%";
  document.getElementById("weight").textContent = weightLine();
  document.getElementById("trendlabel").textContent =
    `${S().trend} · ${tab === "sweep" ? S().tabSweep : S().tabDirect} · ${days !== "All" ? S().trendWholeScan : effort !== "Overall" ? effort : modelLabel(model)}`;
  renderTrend(tab, model, effort);

  const groups = {};
  items.forEach(i => { (groups[i.tier] = groups[i.tier] || []).push(i); });
  const rowHtml = (i) => {
    const rate = i.status !== "ok" ? statusLabel(i.status) : (i.rate == null ? "—" : i.rate + "%");
    const n = i.applied == null ? "" : i.complied + " / " + i.applied;
    const bar = typeof i.rate === "number" ? `<div class="meter"><i style="width:${i.rate}%"></i></div>` : "";
    const statusBadge = i.status !== "ok" ? `<span class="badge ${esc(i.status)}">${esc(statusLabel(i.status))}</span>` : "";
    const info = i.criterion ? `<button class="info" data-info="${esc(i.id)}" title="${esc(S().infoTitle)}">&#9432;</button>` : "";
    // The exclusion stands beside the rate rather than behind the ⓘ: a rate
    // read without knowing how many segments never earned a verdict misleads.
    const excluded = i.unreviewed && (i.unreviewed.silent + i.unreviewed.skipped) > 0
      ? `<p class="gnote">${esc(S().reviewExcluded(i.unreviewed.silent, i.unreviewed.skipped))}</p>` : "";
    const waived = i.skipped ? `<p class="gnote">${esc(S().reviewWaived(i.skipped))}</p>` : "";
    const reasons = reasonsLine(i);
    const unpinned = i.unattributed ? `<p class="gnote">${esc(S().bugUnattributed(i.unattributed))}</p>` : "";
    const unmeasured = i.unmeasured ? `<p class="gnote">${esc(S().runsUnmeasured(i.unmeasured))}</p>` : "";
    const sends = i.waivedSends && (i.waivedSends.sent + i.waivedSends.unsent) > 0
      ? `<p class="gnote">${esc(S().worklogWaived(i.waivedSends.sent, i.waivedSends.unsent))}</p>` : "";
    const stopped = i.stopped ? `<p class="gnote">${esc(S().secondStopped(i.stopped))}</p>` : "";
    const rounds = roundsLine(i, mSel || eSel || wSel);
    const sizes = sizeLine(i, mSel || eSel || wSel);
    const critRow = i.criterion ? `<tr class="critrow" data-crit="${esc(i.id)}"><td colspan="3"><div class="crit">${criterionHtml(itemCriterion(i))}</div></td></tr>` : "";
    // The rate above obeys the selected chip, as every row does; the chart below
    // still draws every model's line — comparing them costs no clicks — but dims
    // every line except the selected one's, so the chip's choice reads there too.
    const gateRow = i.byDate !== undefined
      ? `<tr class="gaterow"><td colspan="3">${gateChart(i, model)}</td></tr>` : "";
    return `<tr class="${i.status !== "ok" ? "pending" : ""}">
      <td><code>${esc(i.id)}</code> ${info} ${statusBadge}<br>${esc(itemLabel(i))}${bar}${excluded}${waived}${reasons}${unpinned}${unmeasured}${sends}${stopped}${rounds}${sizes}</td>
      <td>${esc(rate)}</td><td>${esc(n)}</td></tr>${critRow}${gateRow}`;
  };
  document.getElementById("rows").innerHTML = Object.keys(groups).sort((a, b) => tierRank(a) - tierRank(b)).map(t =>
    `<tr class="tiergroup"><td colspan="3">${esc(tierLabel(t))}</td></tr>` + groups[t].map(rowHtml).join("")
  ).join("");
}

document.querySelectorAll(".tabbtn").forEach(btn => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".tabbtn").forEach(b => b.classList.remove("active"));
    btn.classList.add("active");
    render(btn.dataset.tab, currentModel, currentEffort, currentWindow);
  });
});
// A second selector joins the first, composing a pair the backend actually
// tallied; a third collapses the standing pair back to itself, since a model
// × effort × window cell was never computed. Each handler asks only about the
// OTHER two rows — if both are already active (a pair not involving this row),
// this click cannot extend it, so it starts fresh instead of attempting the
// uncomputed triple.
document.getElementById("modelchips").addEventListener("click", (e) => {
  const btn = e.target.closest(".chip");
  if (!btn) return;
  const pairAlready = currentEffort !== "Overall" && currentWindow !== "All";
  render(currentTab, btn.dataset.model,
         pairAlready ? "Overall" : currentEffort,
         pairAlready ? "All" : currentWindow);
});
document.getElementById("effortchips").addEventListener("click", (e) => {
  const btn = e.target.closest(".chip");
  if (!btn) return;
  const pairAlready = currentModel !== "Overall" && currentWindow !== "All";
  render(currentTab,
         pairAlready ? "Overall" : currentModel,
         btn.dataset.effort,
         pairAlready ? "All" : currentWindow);
});
document.getElementById("windowchips").addEventListener("click", (e) => {
  const btn = e.target.closest(".chip");
  if (!btn) return;
  const pairAlready = currentModel !== "Overall" && currentEffort !== "Overall";
  render(currentTab,
         pairAlready ? "Overall" : currentModel,
         pairAlready ? "Overall" : currentEffort,
         btn.dataset.window);
});
document.getElementById("rows").addEventListener("click", (e) => {
  const btn = e.target.closest(".info");
  if (!btn) return;
  const row = document.querySelector(`.critrow[data-crit="${CSS.escape(btn.dataset.info)}"]`);
  if (!row) return;
  const open = row.classList.toggle("open");
  btn.classList.toggle("active", open);
});

// The PR panel answers to the language alone: the filters above slice session
// transcripts, and these counts come from the forge, not from a transcript.
const PR_BUCKETS = ["small", "medium", "large", "all"];
const PR_SEVERITIES = ["blocker", "nice", "nit"];
const PR_FEW_BELOW = 5;

function prReviewHtml(review) {
  const sum = review && review.summary;
  const counts = prCountsHtml(sum);
  if (!sum || !sum.buckets.all.prs) return counts + `<div class="prempty">${esc(S().prEmpty)}</div>`;
  const head = S().prCols.map(c => `<th>${esc(c)}</th>`).join("");
  const rows = PR_BUCKETS.map(b => prRowHtml(b, sum.buckets[b], review.thresholds)).join("");
  return `${counts}<div class="prwrap"><table class="prtable"><thead><tr>${head}</tr></thead>` +
    `<tbody>${rows}</tbody></table></div>${prFactsHtml(sum.buckets.all)}${prFootHtml(sum)}`;
}

function prCountsHtml(sum) {
  if (!sum) return "";
  const merged = sum.buckets.all.prs;
  if (!merged && !sum.open && !sum.closed && !sum.failed) return "";
  const part = (label, n, warn) => `<span${warn ? ' class="prwarn"' : ""}>${esc(label)} <b>${fmtN(n)}</b></span>`;
  return `<div class="prcounts">${[
    part(S().prMerged, merged), part(S().prOpen, sum.open),
    sum.closed ? part(S().prClosed, sum.closed) : "",
    sum.pending ? part(S().prPending, sum.pending, true) : "",
    sum.failed ? part(S().prFailed, sum.failed, true) : ""].join("")}</div>`;
}

function prRowHtml(name, b, th) {
  const per = (n) => b.judged ? (n / b.judged).toFixed(1) : "—";
  const few = b.judged < PR_FEW_BELOW ? ` <span class="prfew">${esc(S().prFew)}</span>` : "";
  const cells = [b.unique, b.human_only, b.mithrandir_only, b.both].map(n => `<td>${per(n)}</td>`).join("");
  return `<tr${name === "all" ? ' class="prtotal"' : ""}><td>${esc(prBucketLabel(name, th))}${few}</td>` +
    `<td>${fmtN(b.prs)}</td>${cells}</tr>`;
}

function prBucketLabel(name, th) {
  const small = th.small_below, medium = th.medium_max;
  return { small: `${S().prSmall} <${small}`, medium: `${S().prMedium} ${small}–${medium}`,
           large: `${S().prLarge} >${medium}`, all: S().prAll }[name];
}

function prFactsHtml(all) {
  // Coverage: of the issues a human raised, the share Mithrandir had also named.
  const raised = all.human_only + all.both;
  const coverage = raised ? Math.round(100 * all.both / raised) + "%" : "—";
  const total = PR_SEVERITIES.reduce((t, k) => t + all.severity[k], 0);
  const share = (k) => total ? Math.round(100 * all.severity[k] / total) + "%" : "—";
  const severity = PR_SEVERITIES.map(k => `${esc(S().prSev[k])} <b>${share(k)}</b>`).join(" · ");
  return `<div class="prfacts">${esc(S().prCoverage)} <b>${coverage}</b>${esc(S().prCoverageWhat)} · ` +
    `${esc(S().prReviewed(all.reviewed))}<br>${esc(S().prSeverity)}${severity}</div>`;
}

function prFootHtml(sum) {
  const few = PR_BUCKETS.some(b => sum.buckets[b].judged < PR_FEW_BELOW);
  const notes = [S().prHumanNote, few ? S().prFewNote(PR_FEW_BELOW) : "",
    sum.pending ? S().prPendingNote : "", sum.failed ? S().prFailedNote : "", S().prSizeNote];
  return `<div class="prfoot">${notes.filter(Boolean).map(esc).join(" · ")}</div>`;
}

function renderPrReview() {
  document.getElementById("prTitle").textContent = S().prTitle;
  document.getElementById("prScope").textContent = S().prScope;
  document.getElementById("prBody").innerHTML = prReviewHtml(DATA.prReview);
}

function applyChrome() {
  document.title = S().title;
  document.getElementById("pageTitle").textContent = S().title;
  document.querySelectorAll("#langSwitch .chip").forEach(b => {
    b.classList.toggle("active", b.dataset.lang === currentLang);
  });
  document.querySelectorAll(".tabbtn").forEach(b => {
    b.textContent = b.dataset.tab === "sweep" ? S().tabSweep : S().tabDirect;
  });
  document.getElementById("colItem").textContent = S().colItem;
  document.getElementById("colRate").textContent = S().colRate;
  document.getElementById("colN").textContent = S().colN;
  document.getElementById("lblModel").textContent = S().cutModel;
  document.getElementById("lblEffort").textContent = S().cutEffort;
  document.getElementById("lblWindow").textContent = S().cutWindow;
  document.getElementById("cutlegend").textContent = S().cutLegend;
  renderPrReview();
}
document.getElementById("langSwitch").addEventListener("click", (e) => {
  const btn = e.target.closest(".chip");
  if (!btn || btn.dataset.lang === currentLang) return;
  currentLang = btn.dataset.lang;
  applyChrome();
  render(currentTab, currentModel, currentEffort, currentWindow);
});
applyChrome();
render("direct", "Overall", "Overall", "All");
</script>
"""


def _regenerate_board_manifest(board_dir):
    """Mirror the sibling channel writers — regenerate the board manifest so the
    pulse tile is discovered. Best-effort; a missing manifest script is not fatal."""
    here = os.path.dirname(os.path.abspath(__file__))
    manifest = os.path.join(here, "board-manifest.py")
    if not os.path.exists(manifest):
        return
    try:
        subprocess.run([sys.executable, manifest, board_dir],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    except OSError:
        pass


def _copy_dashboard_to_board(henneth_dir, board_dir):
    """Copy the rendered dashboard into the board dir so the tile's Enter link
    resolves — the board server serves the board dir, not the Henneth dir. Mirrors
    board-growth.sh. Returns the board-relative door, or None if the copy fails."""
    src = os.path.join(henneth_dir, "adherence-pulse.html")
    dst = os.path.join(board_dir, "pulse.html")
    try:
        os.makedirs(board_dir, exist_ok=True)
        shutil.copyfile(src, dst)
        return "pulse.html"
    except OSError as err:
        print("pulse-scan: cannot copy dashboard to board: %s" % err, file=sys.stderr)
        return None


def main():
    from datetime import datetime, timezone
    here = os.path.dirname(os.path.abspath(__file__))
    rubric_path = os.environ.get("PULSE_RUBRIC", os.path.join(here, "pulse-rubric.json"))
    rubric = json.load(open(rubric_path, encoding="utf-8"))
    now = datetime.now(timezone.utc)
    now_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    pulse_dir = _pulse_dir()
    board_dir = os.environ.get("BOARD_DIR", os.path.expanduser("~/.skadi/board"))
    henneth_dir = os.environ.get("HENNETH_DIR", os.path.expanduser("~/.skadi/henneth"))
    files = session_files(_default_roots(), WINDOW_DAYS, now.timestamp())
    items, models, efforts = apply_rubric(files, rubric)
    weight = _config_weight(_default_roots())
    door = render_dashboard(items, models, efforts, pulse_dir, henneth_dir, now_iso, weight)
    board_door = _copy_dashboard_to_board(henneth_dir, board_dir) if door else None
    write_outputs(items, pulse_dir, board_dir, now_iso, WINDOW_DAYS, board_door, weight)
    _regenerate_board_manifest(board_dir)
    overall = _overall(items)
    print("adherence pulse: overall %s%% across %d sessions" %
          (overall if overall is not None else "—", len(files)))


if __name__ == "__main__":
    main()
