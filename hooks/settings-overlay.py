#!/usr/bin/env python3
"""Merge a profile's settings overlay into rendered settings.json text.

install.sh calls this for a profile that has
~/.skadi/profiles/<profile>/settings.overlay.json, so settings that belong to
one profile on one machine (a work telemetry endpoint, say) survive each
install without living in the repo.

Usage: settings-overlay.py <overlay-file>   (settings on stdin, merged on stdout)

An object in both is merged key by key, a list in both keeps the base items and
appends the overlay's, and any other value takes the overlay's. An overlay that
cannot be read as a JSON object, or settings on stdin that are not JSON, print
nothing and the exit is 1.

Runs on Windows and macOS: both streams are UTF-8 bytes, never the console's
code page, and lines end in LF.
"""
import json
import sys


def merged(base, overlay):
    """The base with the overlay laid over it."""
    if isinstance(base, dict) and isinstance(overlay, dict):
        result = dict(base)
        for key, value in overlay.items():
            result[key] = merged(base[key], value) if key in base else value
        return result
    if isinstance(base, list) and isinstance(overlay, list):
        return base + overlay
    return overlay


def overlay_in(path):
    """The overlay held by the file, which must be a JSON object."""
    with open(path, encoding="utf-8-sig") as fh:
        overlay = json.load(fh)
    if not isinstance(overlay, dict):
        raise ValueError("expected a JSON object")
    return overlay


def main(argv):
    if len(argv) != 2:
        print("usage: settings-overlay.py <overlay-file> < settings.json", file=sys.stderr)
        return 2
    try:
        overlay = overlay_in(argv[1])
        settings = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    except (OSError, ValueError) as error:
        print("settings overlay not applied: %s (%s)" % (argv[1], error), file=sys.stderr)
        return 1
    text = json.dumps(merged(settings, overlay), indent=2, ensure_ascii=False)
    sys.stdout.buffer.write(text.encode("utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
