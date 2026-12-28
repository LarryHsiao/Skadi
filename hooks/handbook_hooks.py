#!/usr/bin/env python3
"""Lint the scripts under hooks/ against handbook chapter IX.

    handbook_hooks.py                     check the committed tree
    handbook_hooks.py <hooks-dir> <page>

Two things must hold, and each failure prints one sentence and exits 1:

  - every script under `hooks/` that is not a test has its name on the page;
  - every name the page lists is a file under `hooks/`.

The page lists a name as `<span class="name">dir-guard</span>`, the extension
left off; a data file keeps its own (`pulse-rubric.json`). A `*` stands for a
family (`cleanup-dev-*`). A script met only in a row's prose is not listed.
"""

import fnmatch
import re
import sys
from pathlib import Path

NAME_RE = re.compile(r'<span class="name">([^<]+)</span>')
SCRIPT_SUFFIXES = (".py", ".sh")


def _is_test(file_name):
    return file_name.endswith(".test.sh") or file_name.startswith("test_")


def _covers(name, file_name):
    return any(fnmatch.fnmatchcase(written, name) for written in (file_name, Path(file_name).stem))


def problems(file_names, page_text):
    listed = set(NAME_RE.findall(page_text))
    files = [file_name for file_name in sorted(file_names) if not _is_test(file_name)]
    missing = [f"{file_name}: chapter IX has no row naming it" for file_name in files
               if file_name.endswith(SCRIPT_SUFFIXES) and not any(_covers(name, file_name) for name in listed)]
    stale = [f"chapter IX names {name}, which is no file under hooks/" for name in sorted(listed)
             if not any(_covers(name, file_name) for file_name in files)]
    return missing + stale


def check(hooks_dir, page):
    file_names = [path.name for path in Path(hooks_dir).iterdir() if path.is_file()]
    return problems(file_names, Path(page).read_text(encoding="utf-8"))


def main(argv):
    root = Path(__file__).resolve().parent.parent
    hooks_dir = Path(argv[1]) if len(argv) > 2 else root / "hooks"
    page = Path(argv[2]) if len(argv) > 2 else root / "handbook" / "hooks.html"
    found = check(hooks_dir, page)
    for problem in found:
        print(problem)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
