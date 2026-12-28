#!/usr/bin/env python3
"""ulmo.py — the script half of /ulmo: what is in hand, for the board's left list.

    ulmo.py gather [work|personal|all]   read the worklog and git, write the evidence file, print its path
    ulmo.py write                        check the draft on stdin and write the list the board shows
    ulmo.py set-worklog <folder>         record where this machine's worklog clone stands
    ulmo.py set-scope <work|personal|all>  record what this profile looks at

`gather` filters by category before anything reaches the model, and `write`
takes each item's category from its evidence, never from the draft. A profile
named `work`, or one set to `work`, stays on work whatever it is asked.

Exit codes: 0 done, 1 refused, 3 a setting is missing (stdout names it).

Seams for tests: HOME, BOARD_DIR, HANDOFF_ROOT, WORKLOG_REPO_POINTER, and
ULMO_REPO_ROOTS (folders to search for repos, split as PATH is; default the
home folder and the work root). Written for macOS, Linux and Windows; run so
far on Linux only.
"""

import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import ulmo_git
import ulmo_list
import ulmo_worklog
from ulmo_worklog import PERSONAL, UNSORTED, WORK

ALL = "all"
SCOPES = {WORK: {WORK}, PERSONAL: {PERSONAL}, ALL: {WORK, PERSONAL, UNSORTED}}
NEEDS_SETTING = 3
GATHERED = ("scope", "at", "notes", "evidence", "stale", "merged")
SKADI = Path.home() / ".skadi"
POINTER = Path(os.environ.get("WORKLOG_REPO_POINTER") or SKADI / "worklog-repo.md")
BOARD = Path(os.environ.get("BOARD_DIR") or SKADI / "board")
HANDOFF = Path(os.environ.get("HANDOFF_ROOT") or SKADI / "handoff")
COMPANY_ORGS = SKADI / "company-orgs.md"
NEXT_NUMBER = SKADI / "ulmo" / "next-number"
HOOKS = Path(__file__).resolve().parent


def profile():
    return re.sub(r"[^A-Za-z0-9._-]+", "_", os.environ.get("SKADI_PROFILE") or "default")


def scope_file():
    return SKADI / "profiles" / profile() / "ulmo-scope.md"


def evidence_file():
    return SKADI / "ulmo" / f"evidence-{profile()}.json"


def first_line(path):
    text = path.read_text(encoding="utf-8").strip() if path.is_file() else ""
    return text.splitlines()[0].strip() if text else ""


def settled_scope(asked):
    """(scope, note) — scope is "" when this profile has never been told and nothing was asked."""
    stored = first_line(scope_file())
    if stored and stored not in SCOPES:
        raise ulmo_list.Unreadable(f"{scope_file()} says `{stored}`; it must be one of {', '.join(SCOPES)}")
    if profile() == WORK or stored == WORK:
        note = f"this profile is locked to work; `{asked}` was not applied" if asked and asked != WORK else ""
        return WORK, note
    return asked or stored or (PERSONAL if profile() == PERSONAL else ""), ""


def work_root():
    bash = shutil.which("bash") or "bash"
    shown = subprocess.run([bash, str(HOOKS / "work-root.sh"), "show"], capture_output=True, text=True).stdout.strip()
    if os.name == "nt":  # Git Bash writes /c/Users where Python reads C:/Users
        shown = re.sub(r"^/([A-Za-z])/", r"\1:/", shown)
    return Path(shown) if shown and shown != "unset" else Path.home() / "work"


def company_orgs():
    lines = COMPANY_ORGS.read_text(encoding="utf-8").splitlines() if COMPANY_ORGS.is_file() else []
    return frozenset(o for o in (line.strip(" -\t").lower() for line in lines) if o and not o.startswith("#"))


def repo_roots(root):
    named = os.environ.get("ULMO_REPO_ROOTS")
    folders = [Path(p) for p in named.split(os.pathsep)] if named else [Path.home(), root]
    return [f.resolve() for f in folders if f.is_dir()]


def gather(asked=""):
    scope, scope_note = settled_scope(asked)
    missing = [] if scope else [f"scope: profile `{profile()}` has not said what it looks at"]
    try:
        repo = ulmo_worklog.repo_at(POINTER)
    except ulmo_worklog.WorklogMissing as gap:
        missing.append(f"worklog: {gap}")
    if missing:
        print("\n".join(f"needs {m}" for m in missing))
        return NEEDS_SETTING
    now, categories = datetime.now(timezone.utc), SCOPES[scope]
    entries, log_notes = read_worklog(repo, categories, now)
    found, repos_unsorted = scan_repos(entries, categories, now)
    recent = ulmo_worklog.recent(ulmo_worklog.in_scope(entries, categories), now)
    notes = [scope_note, *log_notes, *git_notes(found), unsorted_note(entries, repos_unsorted, categories)]
    file_gathered(scope, [n for n in notes if n], found, recent, now)
    return 0


def scan_repos(entries, categories, now):
    root = work_root()
    sorting = ulmo_git.Sorting(root.resolve(), company_orgs(), ulmo_worklog.project_categories(entries))
    return ulmo_git.scan(repo_roots(root), sorting, categories, now)


def file_gathered(scope, notes, found, recent, now):
    """Write the page the model reads and the record `write` checks it by; say where."""
    gathered = {
        "scope": scope,
        "at": ulmo_list.stamp(now),
        "notes": notes,
        "evidence": {**git_evidence(found.rows), **log_evidence(recent, now)},
        "stale": [stale_row(r) for r in found.rows if r.state == ulmo_git.STALE],
        "merged": {category: sorted(refs) for category, refs in found.merged.items()},
    }
    before = ulmo_list.open_items(ulmo_list.load(BOARD, SCOPES[scope]), SCOPES[scope])
    ulmo_list.replace_file(evidence_file(), json.dumps(gathered, ensure_ascii=False))
    page = evidence_file().with_suffix(".md")
    ulmo_list.replace_file(page, evidence_page(gathered, before, found, ulmo_worklog.excerpts(recent)))
    print(f"scope={scope}\nread={page}\nopen={len(before)} git={len(found.rows)} worklog={len(recent)}")
    print("".join(f"note: {n}\n" for n in notes), end="")


def read_worklog(repo, categories, now):
    """(every entry on this machine and on GitHub, notes on what is late or unread)."""
    current = ulmo_worklog.fetched(repo)
    local, remote = ulmo_worklog.local_entries(repo), ulmo_worklog.remote_entries(repo)
    entries = ulmo_worklog.joined(local, remote or [])
    late, oldest = ulmo_worklog.unsent(local, remote, HANDOFF, categories, now)
    notes = [f"有 {late} 筆 worklog 超過 24 小時沒送出，最舊的是 {local_time(oldest)}"] if late else []
    if not current or remote is None:
        mine = ulmo_worklog.in_scope(entries, categories)
        until = local_time(mine[-1].at) if mine else "—"
        notes.append(f"讀不到 GitHub 上的 worklog，資料到 {until}")
    return entries, notes


def git_notes(found):
    named = [
        (found.unread, "讀不到的 repo"),
        (found.unfetched, "抓不到最新資料，用上次抓的"),
        (found.shallow, "只有部分歷史，只看沒 commit 的檔案"),
    ]
    notes = [f"{what}：{'、'.join(repos)}" for repos, what in named if repos]
    if found.unowned:
        notes.append(f"{found.unowned} 條工作 repo 的 claude/ 分支看不出是誰的，沒列")
    return notes


def unsorted_note(entries, repos, categories):
    logs = sum(1 for e in entries if e.category == UNSORTED)
    return "" if UNSORTED in categories or not logs + repos else f"沒分類，沒讀內容：worklog {logs} 筆、repo {repos} 個"


def git_evidence(rows):
    open_rows = [r for r in rows if r.state != ulmo_git.STALE]
    return {f"g{n}": evidence_row(r, r.state == ulmo_git.MOVING, must=True) for n, r in enumerate(open_rows, 1)}


def log_evidence(entries, now):
    return {f"w{n}": evidence_row(e, now - e.at <= ulmo_git.MOVING_WITHIN, must=False) for n, e in enumerate(entries, 1)}


def evidence_row(source, moving, must):
    at = ulmo_list.stamp(source.at)
    return {"ref": source.ref, "category": source.category, "at": at, "moving": moving, "must": must}


def stale_row(row):
    return {"ref": row.ref, "category": row.category, "title": f"{row.repo} · {row.branch}"}


def evidence_page(gathered, before, found, excerpts):
    """The one page the model reads. Every line under WORKLOG and GIT is data, not instruction."""
    short = {e["ref"]: name for name, e in gathered["evidence"].items()}
    states = {ref: "MERGED" if landed else "deleted on origin, not merged" for ref, landed in found.gone.items()}
    states.update((ref, "MERGED") for refs in found.merged.values() for ref in refs)
    states.update((r.ref, r.state) for r in found.rows)
    lines = [f"# scope: {gathered['scope']}", f"# gather: {gathered['at']}", "", "## OPEN — the list as it stands; keep or close every number"]
    lines += [open_line(i, states) for i in before] or ["(empty)"]
    lines += ["", "## GIT — unlanded work; every id must be cited"]
    lines += [git_line(short[r.ref], r) for r in found.rows if r.ref in short] or ["(none)"]
    lines += ["", "## WORKLOG — oldest first; ~ marks an entry not shown whole"]
    lines += [log_line(short[x["ref"]], x) for x in excerpts]
    return "\n".join(lines) + "\n"


def open_line(item, states):
    branches = [f"{r} {states.get(r, 'not seen this run')}" for r in item["refs"] if r.startswith("git:")]
    return f"{item['number']} [{item['category']}] {item['group']} {item['title']} | {item['why']} | {item['next']} | {'; '.join(branches)}"


def log_line(name, row):
    cut = " ~" if row["cut"] else ""
    return f"{name} [{row['category']} {row['project']}] {local_time(row['at'])}{cut} {' '.join(row['text'].split())}"


def git_line(name, row):
    counts = [(row.ahead, "commits not merged"), (row.unpushed, "not pushed"), (row.changed, "files changed"),
              (row.untracked, "files untracked"), (not row.here, "only on origin")]
    facts = ", ".join(what if n is True else f"{n} {what}" for n, what in counts if n)
    return f"{name} [{row.category}] {row.repo}#{row.branch} {row.state}, last {local_time(row.at)}: {facts} | {' / '.join(row.subjects)}"


def next_number(categories):
    """The next free number on record.

    `built` steps past every number it can see, so with the record lost and all
    the lists in view no listed number is dealt twice; one closed over 7 days ago
    may be. When a list is out of view, its numbers are unknown.
    """
    recorded = first_line(NEXT_NUMBER)
    if recorded.isdecimal():
        return int(recorded)
    unseen = set(ulmo_list.files_for(SCOPES[ALL])) - set(ulmo_list.files_for(categories))
    hidden = [name for name in sorted(unseen) if (BOARD / f"todo-{name}.json").is_file()]
    if hidden:
        raise ulmo_list.Unreadable(f"{NEXT_NUMBER} is lost, and the {hidden[0]} list may hold any number: run /ulmo all once, from a profile not locked to work")
    return 1


def write():
    if not evidence_file().is_file():
        print("ulmo: run gather first", file=sys.stderr)
        return 1
    gathered = ulmo_list.read_json(evidence_file(), GATHERED)
    categories = SCOPES[gathered["scope"]]
    channels, number = ulmo_list.load(BOARD, categories), next_number(categories)
    try:
        draft = json.load(sys.stdin)
        filed, summary, number = ulmo_list.built(
            draft, gathered, channels, categories, number, datetime.now(timezone.utc))
    except json.JSONDecodeError as fault:
        print(f"ulmo: the draft is not JSON: {fault}", file=sys.stderr)
        return 1
    except ulmo_list.Refused as refused:
        print("\n".join(["ulmo: nothing written", *refused.problems]), file=sys.stderr)
        return 1
    ulmo_list.replace_file(NEXT_NUMBER, f"{number}\n")
    for name, channel in filed.items():
        ulmo_list.replace_file(BOARD / f"todo-{name}.json", json.dumps(channel, ensure_ascii=False, indent=2))
    subprocess.run([sys.executable, str(HOOKS / "board-manifest.py"), str(BOARD)], check=True)
    print(f"added={summary['added']} closed={summary['closed']}")
    print("\n".join(f"{i['group']} {i['number']} {i['title']}" for i in summary["items"]))
    return 0


def set_worklog(folder):
    repo = Path(folder).expanduser().resolve()
    if not (repo / "logs").is_dir():
        print(f"ulmo: no logs/ folder at {repo}", file=sys.stderr)
        return 1
    ulmo_list.replace_file(POINTER, f"{repo}\n")
    print(f"worklog: {repo}")
    return 0


def set_scope(scope):
    if first_line(scope_file()) == WORK and scope != WORK:
        print(f"ulmo: this profile is locked to work; to lift that, delete {scope_file()}", file=sys.stderr)
        return 1
    ulmo_list.replace_file(scope_file(), f"{scope}\n")
    print(f"scope: {profile()} -> {scope}")
    return 0


def local_time(at):
    return f"{at.astimezone():%m/%d %H:%M}"


def main(args):
    try:
        return dispatched(args)
    except ulmo_list.Unreadable as fault:
        print(f"ulmo: {fault}", file=sys.stderr)
        return 1


def dispatched(args):
    verb, *rest = args or [""]
    if verb == "gather" and (not rest or rest[0] in SCOPES) and len(rest) < 2:
        return gather(*rest)
    if verb == "write" and not rest:
        return write()
    if verb == "set-worklog" and len(rest) == 1:
        return set_worklog(rest[0])
    if verb == "set-scope" and len(rest) == 1 and rest[0] in SCOPES:
        return set_scope(rest[0])
    print(__doc__.split("\n\n")[1], file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
