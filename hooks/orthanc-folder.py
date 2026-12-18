#!/usr/bin/env python3
"""Hook: tell Orthanc which folder this session stands in.

Orthanc sets ORTHANC_FOLDER_FILE in each pane so its Git pane can follow an
agent into another worktree. When the variable is set, this writes the hook
input's `cwd` to the file it names: the path alone, in UTF-8. When it is not
set, this does nothing.

Runs on SessionStart, on UserPromptSubmit, and after Bash, EnterWorktree and
ExitWorktree. CwdChanged is not used: in a capture on Claude Code 2.1.352 it
fired for a `cd` but not for either worktree tool.

A subagent's call is skipped, since only the main agent's location counts.
`agent_id` marks one; `agent_type` does not, as a main session started with
`claude --agent` carries it too.

Always exits 0 and prints nothing: a hook must never disturb the turn.

Platforms: macOS, Linux, Windows (Python 3, standard library only). Tested on
macOS; on Windows run `python hooks/test_orthanc_folder.py`.
"""
import json
import os
import sys
import tempfile
from pathlib import Path


def session_folder(raw):
    """The main agent's folder named in the hook input, or "" when there is none."""
    payload = json.loads(raw)
    if not isinstance(payload, dict) or payload.get("agent_id"):
        return ""
    folder = payload.get("cwd")
    return folder if isinstance(folder, str) else ""


def holds(target, content):
    try:
        return target.read_bytes() == content
    except OSError:
        return False


def replace_content(target, content):
    """Write beside the target, then rename, so a reader never sees half a path."""
    descriptor, temporary = tempfile.mkstemp(prefix=f".{target.name}.", dir=target.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
        os.replace(temporary, target)
    except OSError:
        os.unlink(temporary)
        raise


def main():
    named = os.environ.get("ORTHANC_FOLDER_FILE")
    if not named:
        return
    try:
        content = session_folder(sys.stdin.buffer.read()).encode("utf-8")
        target = Path(named)
        if content and not holds(target, content):
            replace_content(target, content)
    except (OSError, ValueError, RecursionError):
        pass  # bad input or an unwritable target: Orthanc keeps the last folder it read


if __name__ == "__main__":
    main()
