#!/usr/bin/env python3
"""SessionStart hook: load this machine's external-post tone into context.

~/.skadi/tone-external.md lives on each machine, outside the repo, and is never
installed or synced. The output style's External posts rule makes the tone it
describes the default for external posts whenever the file exists. That rule
once asked the model to read the file before posting; counted on 2026-12-15
over this machine's Claude Code transcripts since 2026-08-15, the first post
went out unread in 20 of 29 sessions that posted.
Loading the file at session start takes the step out of the model's memory.

Prints the file under a one-line header as additionalContext when it exists
and holds text; prints nothing otherwise. Always exits 0: a missing, blank,
unreadable or non-UTF-8 file leaves the session as it was, and a hook must
never block a session.

TONE_EXTERNAL_FILE overrides the path (tests only).

Platforms: macOS, Linux, Windows (Python 3, standard library only). Tested on
macOS; on Windows run `bash hooks/tone-external-inject.test.sh` from Git Bash.
"""
import json
import os
from pathlib import Path

HEADER = (
    "External-post tone for this machine, from ~/.skadi/tone-external.md. "
    "The output style's External posts rule makes it the default for those posts:"
)


def tone_file():
    override = os.environ.get("TONE_EXTERNAL_FILE")
    return Path(override) if override else Path.home() / ".skadi" / "tone-external.md"


def tone_text(path):
    try:
        return path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return ""


def main():
    text = tone_text(tone_file())
    if not text:
        return
    payload = {"hookSpecificOutput": {"hookEventName": "SessionStart",
                                      "additionalContext": f"{HEADER}\n\n{text}"}}
    print(json.dumps(payload))


if __name__ == "__main__":
    main()
