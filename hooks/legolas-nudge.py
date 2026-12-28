#!/usr/bin/env python3
"""SessionStart nudge: on a ticket branch, suggest /legolas when it has not looked lately.

Reads the session's cwd from the hook payload on stdin (falling back to
CLAUDE_PROJECT_DIR), takes the ticket key from the current git branch, and
checks /legolas's snapshot file for when that ticket was last looked at. It
prints one line of additionalContext when there is no snapshot or it is older
than STALE_AFTER_HOURS; otherwise nothing. No network, and it always exits 0:
a nudge must never block a session.

LEGOLAS_SNAPSHOT_FILE overrides the snapshot path; LEGOLAS_NOW fixes the clock
(tests only).
"""
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone

STALE_AFTER_HOURS = 24
HOURS_PER_DAY = 24
SHOW_DAYS_FROM_HOURS = 48
GIT_TIMEOUT_SECONDS = 3
# At most five digits, with no letter or digit after them. A generated branch
# name ends in six letters or digits (claude/gracious-fermat-49zlb0); the limit
# keeps those from reading as a ticket number even when all six are digits.
# skills/legolas/SKILL.md, step 1, states the same pattern.
KEY_IN_BRANCH = re.compile(r"[A-Za-z][A-Za-z0-9]+-[0-9]{1,5}(?![A-Za-z0-9])")
TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
SNAPSHOT_NAME = "legolas_snapshots.json"


def session_dir():
    try:
        payload = json.load(sys.stdin)
    except (ValueError, OSError):
        payload = {}
    cwd = payload.get("cwd") if isinstance(payload, dict) else None
    return cwd or os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()


def branch_in(folder):
    try:
        done = subprocess.run(["git", "-C", folder, "branch", "--show-current"],
                              capture_output=True, text=True, timeout=GIT_TIMEOUT_SECONDS)
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""


def snapshot_path():
    path = os.environ.get("LEGOLAS_SNAPSHOT_FILE")
    if path:
        return path
    state = os.path.join(os.path.dirname(os.path.abspath(__file__)), "skadi-state.sh")
    profile = os.environ.get("SKADI_PROFILE") or "default"
    try:
        done = subprocess.run(["bash", state, "profile-path", profile, SNAPSHOT_NAME],
                              capture_output=True, text=True, timeout=GIT_TIMEOUT_SECONDS)
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""


def taken_at(path, key):
    """The ticket's last snapshot time as written, or None when it has none."""
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    entry = data.get(key) if isinstance(data, dict) else None
    return entry.get("taken_at") if isinstance(entry, dict) else None


def now():
    fixed = os.environ.get("LEGOLAS_NOW")
    if fixed:
        return datetime.strptime(fixed, TIME_FORMAT).replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc)


def age_phrase(stamp):
    """`last looked at it N hours|days ago`, '' when fresh, None when unreadable."""
    try:
        then = datetime.strptime(stamp, TIME_FORMAT).replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None
    hours = int((now() - then).total_seconds() // 3600)
    if hours < STALE_AFTER_HOURS:
        return ""
    if hours < SHOW_DAYS_FROM_HOURS:
        return f"last looked at it {hours} hours ago"
    return f"last looked at it {hours // HOURS_PER_DAY} days ago"


def nudge():
    branch = branch_in(session_dir())
    match = KEY_IN_BRANCH.search(branch)
    if not match:
        return None
    key = match.group(0).upper()
    stamp = taken_at(snapshot_path(), key)
    seen = "has never looked at it" if stamp is None else age_phrase(stamp)
    if not seen:
        return None
    return (f"Branch {branch} follows {key}, and /legolas {seen}. "
            "Run /legolas to see what remains on it.")


def main():
    try:
        line = nudge()
    except Exception:  # a nudge never blocks a session
        line = None
    if line:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart",
                                                 "additionalContext": line}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
