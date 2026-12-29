#!/usr/bin/env python3
"""PreToolUse hook (Microsoft 365 connector): ask the user before anything goes
out under their name — a Teams message, a mail, an invitation or its answer, an
automatic reply. Reading and drafting pass untouched.

The matcher in settings.json picks the tools, by the end of their name, since the
connector is called differently in the CLI and in a cloud session. This script
answers "ask" to whatever reaches it and reads no input, so none can make it
fail. A machine where it cannot start at all, without python3 say, does not ask.

The prompt appears in auto mode too. With nobody there to answer, `claude -p`
refuses the call, and a scheduled cloud session waits.
"""

import json

print(json.dumps({"hookSpecificOutput": {
    "hookEventName": "PreToolUse",
    "permissionDecision": "ask",
    "permissionDecisionReason": "This goes out to other people under your account.",
}}))
