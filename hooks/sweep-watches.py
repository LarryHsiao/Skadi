#!/usr/bin/env python3
"""sweep-watches.py [folder] — the /amon-sul watches the sweep lists call for.

Windows is untested.

Reads the profile's pipeline_projects.md and the machine's mend_repos.md and
prints JSON: one `/amon-sul anduin` per project, one `/amon-sul moria --auto`
for the mend list, and for each ticket watch the routing it would lack when
started from `folder` (default: the current one). It starts nothing and edits
no list or routing; resolving the folder's state path may create that empty
state directory, as every Skadi skill does.
"""
import glob
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROUTING_FILES = ("repo_routing.md", "forge_routing.md")
TRACKERS = ("jira", "youtrack")
GATE_FLAGS = ("--dry-run", "--confirm", "--ready", "--auto")


def sweep_run():
    """The lock reader, loaded from its hyphenated sibling so the rule lives once."""
    spec = importlib.util.spec_from_file_location("sweep_run", os.path.join(HERE, "sweep-run.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def home(*parts):
    return os.path.join(os.path.expanduser("~"), *parts)


def entries(path):
    """A Skadi list file's lines. The leading `- ` is optional, as /rhovanion and
    /moria read it; frontmatter, headings, fences and blanks are skipped."""
    try:
        with open(path, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    except OSError:
        return []
    if lines[:1] == ["---"] and "---" in lines[1:]:
        lines = lines[lines.index("---", 1) + 1:]
    found = []
    for line in (raw.strip() for raw in lines):
        line = line[2:].strip() if line.startswith("- ") else line
        line = line.strip("`")
        if line and not line.startswith(("#", "```", "<!--")):
            found.append(line)
    return found


def pipeline_list(profile, notes):
    current = home(".skadi", "profiles", profile, "rhovanion", "pipeline_projects.md")
    if os.path.exists(current):
        return current, entries(current)
    old = home(".skadi", "rhovanion", "pipeline_projects.md")
    if os.path.exists(old):
        notes.append("pipeline list read from the old path %s; /rhovanion copies it to %s on its next run" % (old, current))
        return old, entries(old)
    return current, []


def state_file(profile, folder, name):
    """The file this folder's sweeps read: its own copy, else the shared one. A helper that cannot answer is an error, never
    a quiet "route missing"."""
    bash = shutil.which("bash")
    if not bash:
        raise RuntimeError("bash not found; cannot resolve the Skadi state path")
    found = subprocess.run(
        [bash, os.path.join(HERE, "skadi-state.sh"), "path", profile, folder, name],
        capture_output=True, encoding="utf-8", timeout=30,
    )
    path = found.stdout.strip()
    if found.returncode != 0 or not path:
        raise RuntimeError("skadi-state.sh failed: %s" % found.stderr.strip())
    if sys.platform == "win32":  # Git Bash prints /c/Users/...
        path = re.sub(r"^/([a-zA-Z])/", r"\1:/", path)
    return path


def routes(path, tracker, project):
    """True when the file has a usable line keyed tracker:project or
    tracker:project:tag; a `(no repo)` value cannot be forged from."""
    key = re.compile(r"^\s*-?\s*`?%s:%s(?![\w-]).*$" % (re.escape(tracker), re.escape(project)), re.I | re.M)
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return any("(no repo)" not in line for line in key.findall(fh.read()))
    except FileNotFoundError:
        return False


def elsewhere(name, tracker, project):
    """Other places that route the project: Skadi state, then old Claude memory."""
    candidates = glob.glob(home(".skadi", "profiles", "*", name))
    candidates += glob.glob(home(".skadi", "profiles", "*", "projects", "*", name))
    candidates += glob.glob(home(".claude*", "projects", "*", "memory", name))
    return sorted(p for p in candidates if readable_route(p, tracker, project))


def readable_route(path, tracker, project):
    """For the search elsewhere only: a stray unreadable file is named and passed
    over, since it is not the file this watch depends on."""
    try:
        return routes(path, tracker, project)
    except OSError as err:
        print("sweep-watches: skipping %s: %s" % (path, err), file=sys.stderr)
        return False


def missing_routing(profile, folder, tracker, project):
    gaps = []
    for name in ROUTING_FILES:
        path = state_file(profile, folder, name)
        if not routes(path, tracker, project):
            gaps.append({"file": name, "write_to": path, "found_in": elsewhere(name, tracker, project)})
    return gaps


def holder_of(key, runs, locks):
    run = locks.holder(locks.normal_key(key), None, runs)
    return run["session"][:8] if run else None


def line_problem(tracker, rest):
    if tracker not in TRACKERS:
        return "unknown tracker %r" % tracker
    if not re.search(r"(^|\s)--filter(\s|=)", rest):
        return "no --filter on the line; /rhovanion refuses it too"
    outside = re.sub(r'"[^"]*"', "", rest).split()
    flags = [f for f in GATE_FLAGS if f in outside]
    if flags:
        return "gate flag %s on a list line; a list line carries none" % ", ".join(flags)
    return None


def ticket_watch(line, profile, folder, runs, locks):
    parts = line.split(None, 2)
    if len(parts) < 2:
        return {"line": line, "command": None, "problem": "not `<tracker> <project> --filter …`", "missing": [], "running": None}
    tracker = "youtrack" if parts[0].lower() == "yt" else parts[0].lower()
    project, rest = parts[1], parts[2] if len(parts) > 2 else ""
    row = {"line": line, "tracker": tracker, "project": project, "command": None, "problem": None, "missing": [], "running": None}
    row["problem"] = line_problem(tracker, rest)
    if row["problem"]:
        return row
    row["command"] = "/amon-sul anduin %s %s %s" % (tracker, project, rest)
    row["missing"] = missing_routing(profile, folder, tracker, project)
    row["running"] = holder_of("tickets:%s:%s" % (tracker, project), runs, locks)
    return row


def mend_watch(path, runs, locks):
    repos = entries(path)
    running = {r: holder_of("mend:" + r, runs, locks) for r in repos}
    return {
        "command": "/amon-sul moria --auto" if repos else None,
        "repos": repos,
        "running": {r: s for r, s in running.items() if s},
    }


def main(argv):
    folder = os.path.abspath(argv[0]) if argv else os.getcwd()
    if not os.path.isdir(folder):
        print("sweep-watches: no such folder: %s" % folder, file=sys.stderr)
        return 1
    profile = os.environ.get("SKADI_PROFILE") or "default"
    locks = sweep_run()
    runs = locks.load_runs()
    notes = []
    pipeline_path, lines = pipeline_list(profile, notes)
    mend_path = home(".skadi", "moria", "mend_repos.md")
    mend = mend_watch(mend_path, runs, locks)
    missing_lists = [p for p, found in ((pipeline_path, lines), (mend_path, mend["repos"])) if not found]
    json.dump({
        "profile": profile,
        "folder": folder,
        "tickets": [ticket_watch(line, profile, folder, runs, locks) for line in lines],
        "mend": mend,
        "missing_lists": missing_lists,
        "notes": notes,
    }, sys.stdout, ensure_ascii=False, indent=2)
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        sys.exit(main(sys.argv[1:]))
    except (RuntimeError, OSError, subprocess.SubprocessError) as err:
        print("sweep-watches: %s" % err, file=sys.stderr)
        sys.exit(1)
