"""Refuse a post body that holds a secret value.

Usage: python -I mithrandir-secret-scan.py < body
  exit 0  no secret pattern stands in the body
  exit 1  a pattern matched; prints the JSON error the posting hooks emit,
          naming each matched type and never the matched text

A verdict posted to a PR/MR leaves a permanent copy in the thread, and
/narvi reads it back. Where a finding concerns a secret, the post names it by
file, line, variable or field, not by value. The rule lives in
skills/mithrandir/SKILL.md; this check holds it where the prose cannot.

The patterns are the high-signal few, so an honest body is not stopped:
private key blocks, AWS access keys, ghp_ and glpat- tokens, and a
password= assignment with a literal value. The value must run three or more
characters before any <, >, $, {, } or %, so a placeholder or a variable
(password=<redacted>, password=$DB_PASS) passes. Known gaps, left on purpose:
password: and JSON-style "password": "..." are not matched, and a short or
$-bearing literal (password=ab$cd) slips through.

Fails closed on a body that is not UTF-8: it is read with replacement
characters and scanned all the same. A body that cannot be read at all
exits 1.

Platforms: macOS, Linux, Windows (Python 3, standard library only). Tested on
macOS; on Windows run `bash hooks/mithrandir-secret-scan.test.sh` from Git Bash.
"""

import json
import re
import sys

PATTERNS = (
    ("private key block",
     re.compile(r"-----BEGIN (?:[A-Z]+ )*PRIVATE KEY(?: BLOCK)?-----")),
    ("AWS access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("GitHub token", re.compile(r"\bghp_[A-Za-z0-9]{20,}")),
    ("GitLab token", re.compile(r"\bglpat-[A-Za-z0-9_\-]{20,}")),
    ("password assignment",
     re.compile(r"\bpassword\s*=\s*[\"']?[^\s\"'<>${}%]{3,}", re.IGNORECASE)),
)
REFUSAL = (
    "comment body holds a secret value ({types}). Name the secret by file, "
    "line, variable or field, without its value or a snippet that contains "
    "it, then post again."
)


def types_found(body):
    """The type of each pattern that matches, in pattern order, once each."""
    return [name for name, pattern in PATTERNS if pattern.search(body)]


def main():
    try:
        body = sys.stdin.buffer.read().decode("utf-8", errors="replace")
    except Exception as trouble:
        print(json.dumps({"error": "secret scan could not read the body: %s"
                          % type(trouble).__name__}))
        return 1
    found = types_found(body)
    if not found:
        return 0
    print(json.dumps({"error": REFUSAL.format(types="; ".join(found))},
                     ensure_ascii=False))
    return 1


if __name__ == "__main__":
    sys.exit(main())
