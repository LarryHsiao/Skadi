#!/usr/bin/env python3
"""Add one CLAUDE.md path to the claudeMdExcludes list of a settings file.

install.sh calls this so a session inside the skadi clone does not load the
rules twice: once from the repo and once from the installed copy.

Usage: claude-md-excludes.py <settings-file> <claude-md-path>

Every other setting is kept. A file that cannot be read as a JSON object, or
whose claudeMdExcludes is not a list, is left untouched and the exit is 1.
"""
import json
import os
import sys

KEY = "claudeMdExcludes"


def forward(path):
    """The path with forward slashes, the one form stored and compared."""
    return path.replace("\\", "/")


def settings_in(path):
    """The settings held by the file; empty when there is no file."""
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8-sig") as fh:
        settings = json.load(fh)
    if not isinstance(settings, dict) or not isinstance(settings.get(KEY, []), list):
        raise ValueError("expected an object with a list under " + KEY)
    return settings


def save(path, settings):
    """Write beside the target first, so a failed write leaves it whole."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    staging = path + ".tmp"
    with open(staging, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(settings, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    os.replace(staging, path)


def exclude(settings_path, claude_md):
    """Record the path in the settings file and return the line to report."""
    entry = forward(os.path.abspath(claude_md))
    settings = settings_in(settings_path)
    excluded = settings.get(KEY, [])
    if entry in [forward(str(item)) for item in excluded]:
        return "up to date:     %s excludes %s" % (settings_path, entry)
    settings[KEY] = excluded + [entry]
    save(settings_path, settings)
    return "excluded:       %s in %s" % (entry, settings_path)


def main(argv):
    if len(argv) != 3:
        print("usage: claude-md-excludes.py <settings-file> <claude-md-path>", file=sys.stderr)
        return 2
    # A path the console cannot spell must not fail a write that succeeded.
    sys.stdout.reconfigure(errors="backslashreplace")
    try:
        line = exclude(argv[1], argv[2])
    except (OSError, ValueError) as error:
        print("left untouched: %s (%s)" % (argv[1], error), file=sys.stderr)
        return 1
    print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
