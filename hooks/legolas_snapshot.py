"""Remember each ticket family's states between /legolas runs, to name what came free.

One JSON file holds a snapshot per ticket key:

    {"PSG-5244": {"taken_at": "<iso>", "states": {"<key>": "<state>"},
                  "waits_on": {"<key>": ["<blocker key>", ...]}}}

unblocked(previous, items) names every item that was `blocked` at the last run
and is `ready` now, with the blockers it waited on then. An item that went
straight to `done`, or that is new since the last run, is not news here.

Only hard edges (Jira dependency links, as classified) are remembered: a block
the skill inferred from a comment never enters a snapshot.

Platforms: any — Python 3 standard library only.
"""

import json
import os
import tempfile

from legolas_classify import STATE_BLOCKED, STATE_READY


def snapshot_of(items, taken_at):
    return {"taken_at": taken_at,
            "states": {item["key"]: item["state"] for item in items},
            "waits_on": {item["key"]: [w["key"] for w in item.get("waits_on") or []]
                         for item in items if item.get("waits_on")}}


def as_dict(value):
    return value if isinstance(value, dict) else {}


def unblocked(previous, items):
    """Items blocked in `previous` and ready now; a snapshot of the wrong shape reads as none."""
    previous = as_dict(previous)
    states = as_dict(previous.get("states"))
    waited = as_dict(previous.get("waits_on"))
    return [{"key": item["key"], "url": item.get("url"), "summary": item.get("summary"),
             "freed_by": waited.get(item["key"], [])}
            for item in items
            if states.get(item["key"]) == STATE_BLOCKED and item["state"] == STATE_READY]


def load(path):
    """Every ticket's snapshot; a missing, corrupt or non-object file reads as none."""
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def record(path, key, items, taken_at):
    """Replace `key`'s snapshot, keep every other ticket's, write atomically.

    Each write goes through its own temp file, removed if the write fails. Two
    runs on different tickets at the same moment can still lose one update
    (read, modify, write); the next run of that ticket records it again.
    """
    data = load(path)
    data[key] = snapshot_of(items, taken_at)
    folder = os.path.dirname(path) or "."
    os.makedirs(folder, exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=folder, suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=1)
        os.replace(temp, path)
    except BaseException:
        os.unlink(temp)
        raise
