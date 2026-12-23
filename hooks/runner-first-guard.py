#!/usr/bin/env python3
"""PreToolUse hook (Agent): deny a built-in subagent while an outside AI tool in
the profile's order file could take the job, and name the command to run
instead. The rule is CLAUDE.md's *Delegation Discipline*; the choice is
subagent_runner.py's, the same one `subagent-runner.sh pick` prints.

Let through: a fork, which needs this conversation; an isolated worktree and the
web-fetch agent, which need Claude's own tooling; a brief carrying the line
`runner-exempt: <reason>`; and every job for which the choice is the built-in.

The hook cannot tell whether a brief writes, so it asks as for a write, except
for the read-only agent types. A brief that only reads may therefore slip
through while quota stands between the two limits. The exemption is the
session's own word: this guards against a slip, not against intent. Agents
started by the Workflow tool never reach it.

Fails open: an order file that is malformed, or an error in the hook itself,
lets the agent start and shows the user one line.
"""

import json
import os
import re
import sys

import subagent_runner

EXEMPT_RE = re.compile(r"^[ \t]*runner-exempt:[ \t]*\S", re.M)
BUILTIN_ONLY_TYPES = frozenset(("fork", "web-fetch"))
READING_TYPES = frozenset(("Explore", "Plan"))
# The roster's Claude column in docs/workflow/delegation.md; any other model,
# or none named, is asked for as the default tier.
TIER_OF_MODEL = {"haiku": "mechanical", "opus": "strong", "fable": "strong"}
ASK = "~/.claude/hooks/subagent-runner.sh"
REASON = (
    "Blocked: {name} is set up for this folder and has quota to spare ({why}), and "
    "it goes before a built-in subagent. Pipe the same brief, on stdin, to this "
    "command, or to the one it prints when it is `pick`:\n"
    "{command}\n"
    "That is the choice for {kind} work at the {tier} tier; for another, run "
    "`{ask} pick read|write <tier>`. If the job needs "
    "this conversation or Claude-only tooling, or pick answers runner=builtin, add a "
    "line `runner-exempt: <reason>` to the brief and start the agent again."
)


def job_of(call):
    kind = "read" if call.get("subagent_type") in READING_TYPES else "write"
    return subagent_runner.Job(kind, TIER_OF_MODEL.get(call.get("model"), "default"))


def refusal(call, folder):
    """Why this agent must not start, or None."""
    if (call.get("subagent_type") in BUILTIN_ONLY_TYPES or call.get("isolation") == "worktree"
            or EXEMPT_RE.search(call.get("prompt") or "")):
        return None
    job = job_of(call)
    tool, why = subagent_runner.pick(job, folder)
    if not tool:
        return None
    command = tool.command_for(job.tier)
    if tool.quota == subagent_runner.COUNTED_QUOTA:  # only pick writes the job down
        command = "%s pick %s %s" % (ASK, job.kind, job.tier)
    return REASON.format(name=tool.name, why=why, command=command, ask=ASK,
                         kind=job.kind, tier=job.tier)


def main():
    try:
        payload = json.load(sys.stdin)
        reason = refusal(payload["tool_input"], payload.get("cwd") or os.getcwd())
    except subagent_runner.Malformed as exc:
        print(json.dumps({"systemMessage": "No outside tool is used for subagents: %s is ignored: %s"
                                           % (subagent_runner.order_file(), exc)}))
        return
    except Exception as exc:  # fail open: a broken guard must never block the call
        print(json.dumps({"systemMessage": "runner-first-guard: skipped (%s: %s)"
                                           % (type(exc).__name__, exc)}))
        return
    if reason:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }}))


if __name__ == "__main__":
    main()
