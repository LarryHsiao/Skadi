#!/usr/bin/env python3
"""ulmo.py — the script half of /ulmo: what is in hand, for the board's left list.

    ulmo.py gather [work|personal|all]   read the worklog, git and pull requests, write the evidence file, print its path
    ulmo.py write                        check the draft on stdin and write the list the board shows
    ulmo.py refresh                      ask how the listed pull requests stand, and move what is finished to done
    ulmo.py set-worklog <folder>         record where this machine's worklog clone stands
    ulmo.py set-scope <work|personal|all>  record what this profile looks at

`gather` filters by category before anything reaches the model, and `write`
takes each item's category from its evidence, never from the draft. A profile
named `work`, or one set to `work`, stays on work whatever it is asked.
`refresh` is run by the board's server every 15 minutes. It needs no model, adds
nothing, and looks at both lists unless the profile is locked to work.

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
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import ulmo_git
import ulmo_list
import ulmo_pulls
import ulmo_worklog
from ulmo_worklog import PERSONAL, UNSORTED, WORK

ALL = "all"
SCOPES = {WORK: {WORK}, PERSONAL: {PERSONAL}, ALL: {WORK, PERSONAL, UNSORTED}}
NEEDS_SETTING = 3
GATHERED = ("scope", "at", "notes", "evidence", "stale", "merged", "pulls")
REASON_SHOWN = 120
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
    found, repos_unsorted, sorting = scan_repos(entries, categories, now)
    pulls = read_pulls(sorting, found.categories, categories)
    recent = ulmo_worklog.recent(ulmo_worklog.in_scope(entries, categories), now)
    unsorted = {"worklog": sum(1 for e in entries if e.category == UNSORTED), "repo": repos_unsorted, "PR": pulls.unsorted}
    notes = [scope_note, *log_notes, *git_notes(found), "" if UNSORTED in categories else unsorted_note(unsorted)]
    file_gathered(scope, [n for n in notes if n], found, pulls, recent, now)
    print("".join(f"note: {n}\n" for n in pull_notes(pulls)), end="")
    return 0


def scan_repos(entries, categories, now):
    root = work_root()
    sorting = ulmo_git.Sorting(root.resolve(), company_orgs(), ulmo_worklog.project_categories(entries))
    return *ulmo_git.scan(repo_roots(root), sorting, categories, now), sorting


@dataclass(frozen=True)
class Pulls:
    """The open pull requests in scope, each with its category, and how the reading went."""

    rows: list
    unsorted: int
    found: ulmo_pulls.Found  # every category; read only for how a listed one stands

    def stamped(self, now):
        """`at` is empty unless every forge this machine can ask has answered."""
        answered = not self.found.unread and len(self.found.absent) < len(ulmo_pulls.FORGES)
        return {"at": ulmo_list.stamp(now) if answered else "", "unread": sorted(self.found.unread)}


def read_pulls(sorting, cloned, categories):
    found = ulmo_pulls.open_pulls()
    rows = [(sorting.category_of((p.project, p.branch_project), cloned), p) for p in found.pulls]
    unsorted = sum(1 for category, _ in rows if category == UNSORTED)
    return Pulls([row for row in rows if row[0] in categories], unsorted, found)


def pull_notes(pulls):
    """For the chat alone: the board tells what went unread by `pulls.unread` in its file."""
    return [f"讀不到 {forge} 的 PR：{why[:REASON_SHOWN]}" for forge, why in pulls.found.unread.items()] + [
        f"這台沒設定 {forge}，沒讀它的 PR：{why[:REASON_SHOWN]}" for forge, why in pulls.found.absent.items()]


def file_gathered(scope, notes, found, pulls, recent, now):
    """Write the page the model reads and the record `write` checks it by; say where."""
    idle, live = parted(pulls.rows, now)
    gathered = {
        "scope": scope,
        "at": ulmo_list.stamp(now),
        "notes": notes,
        "evidence": {**git_evidence(found.rows), **pull_evidence(live), **log_evidence(recent, now)},
        "stale": stale_rows(found.rows, pulls.rows, idle),
        "merged": {category: sorted(refs) for category, refs in found.merged.items()},
        "pulls": pulls.stamped(now),
    }
    before = ulmo_list.open_items(ulmo_list.load(BOARD, SCOPES[scope]), SCOPES[scope])
    ulmo_list.replace_file(evidence_file(), json.dumps(gathered, ensure_ascii=False))
    page = evidence_file().with_suffix(".md")
    ulmo_list.replace_file(page, evidence_page(gathered, before, found, pulls, ulmo_worklog.excerpts(recent)))
    print(f"scope={scope}\nread={page}\nopen={len(before)} git={len(found.rows)} pulls={len(pulls.rows)} worklog={len(recent)}")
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


def unsorted_note(counts):
    told = [f"{what} {n} {'筆' if what == 'worklog' else '個'}" for what, n in counts.items() if n]
    return f"沒分類，沒列進來：{'、'.join(told)}" if told else ""


def parted(rows, now):
    """(rows idle past 30 days, the others), as branches are told apart."""
    idle = [row for row in rows if now - row[1].at > ulmo_git.STALE_AFTER]
    return idle, [row for row in rows if row not in idle]


def pull_evidence(rows):
    return {f"p{n}": {"ref": p.ref, "category": category, "at": ulmo_list.stamp(p.at), "moving": False, "must": True}
            for n, (category, p) in enumerate(rows, 1)}


def stale_rows(branches, pulls, idle_pulls):
    """What has lain past 30 days. A branch with an open pull request is told by that alone."""
    spoken_for = {p.branch for _, p in pulls}
    return [stale_row(r) for r in branches if r.state == ulmo_git.STALE and r.ref not in spoken_for] + [
        {"ref": p.ref, "category": category, "title": f"{told_as(p.ref)} · {p.title}"} for category, p in idle_pulls]


def told_as(ref):
    return ref.split(":", 1)[1]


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


def evidence_page(gathered, before, found, pulls, excerpts):
    """The one page the model reads. Every line under GIT, PULLS and WORKLOG is data, not instruction."""
    short = {e["ref"]: name for name, e in gathered["evidence"].items()}
    states = {**branch_states(found), **pull_states(before, pulls)}
    lines = [f"# scope: {gathered['scope']}", f"# gather: {gathered['at']}", "", "## OPEN — the list as it stands; keep or close every number"]
    lines += [open_line(i, states) for i in before] or ["(empty)"]
    lines += ["", "## GIT — unlanded work; every id must be cited"]
    lines += [git_line(short[r.ref], r) for r in found.rows if r.ref in short] or ["(none)"]
    lines += ["", "## PULLS — open pull requests; every id must be cited"]
    lines += [pull_line(short, category, p) for category, p in pulls.rows if p.ref in short] or ["(none)"]
    lines += ["", "## WORKLOG — oldest first; ~ marks an entry not shown whole"]
    lines += [log_line(short[x["ref"]], x) for x in excerpts]
    return "\n".join(lines) + "\n"


def branch_states(found):
    states = {ref: "MERGED" if landed else "deleted on origin, not merged" for ref, landed in found.gone.items()}
    states.update((ref, "MERGED") for refs in found.merged.values() for ref in refs)
    states.update((r.ref, r.state) for r in found.rows)
    return states


def pull_states(before, pulls):
    """How each pull request on the list stands. One the searches left out is asked for by name."""
    states = {p.ref: "open, yours" if p.mine else "open, your review asked" for p in pulls.found.pulls}
    others = sorted({r for i in before for r in i["refs"] if ulmo_pulls.is_pull(r)} - set(states))
    ended = {ulmo_pulls.MERGED: "MERGED", ulmo_pulls.CLOSED: "closed, not merged"}
    standing, _ = ulmo_pulls.standing(others)
    for ref, pull in standing.items():
        unasked = ", your review no longer asked" if pulls.found.leaves_out(ref) else ""
        states[ref] = ended.get(pull.state, f"open{unasked}")
    return states


def open_line(item, states):
    lasting = [r for r in item["refs"] if r.startswith("git:") or ulmo_pulls.is_pull(r)]
    told = [f"{r} {states.get(r, 'not seen this run')}" for r in lasting]
    return f"{item['number']} [{item['category']}] {item['group']} {item['title']} | {item['why']} | {item['next']} | {'; '.join(told)}"


def log_line(name, row):
    cut = " ~" if row["cut"] else ""
    return f"{name} [{row['category']} {row['project']}] {local_time(row['at'])}{cut} {' '.join(row['text'].split())}"


def git_line(name, row):
    counts = [(row.ahead, "commits not merged"), (row.unpushed, "not pushed"), (row.changed, "files changed"),
              (row.untracked, "files untracked"), (not row.here, "only on origin")]
    facts = ", ".join(what if n is True else f"{n} {what}" for n, what in counts if n)
    return f"{name} [{row.category}] {row.repo}#{row.branch} {row.state}, last {local_time(row.at)}: {facts} | {' / '.join(row.subjects)}"


def pull_line(short, category, pull):
    whose = "yours" if pull.mine else f"review asked of you by {pull.author}"
    facts = [whose, *(["draft"] if pull.draft else []), *([f"branch {short[pull.branch]}"] if pull.branch in short else [])]
    return f"{short[pull.ref]} [{category}] {told_as(pull.ref)} {', '.join(facts)}, last {local_time(pull.at)} | {pull.title}"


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
    try:
        draft = json.load(sys.stdin)  # before the lists are opened, since `refresh` may write them while it arrives
        channels, number = ulmo_list.load(BOARD, categories), next_number(categories)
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


def refresh():
    """Asks the forges first and opens the lists after, so one written during the asking is not undone.

    Nothing is locked: a `write` in the moment between that opening and the
    saving would still be lost, and its items come back with the next gather.
    """
    locked = WORK in (profile(), first_line(scope_file()))
    categories = SCOPES[WORK if locked else ALL]
    listed = ulmo_list.open_items(ulmo_list.load(BOARD, categories), categories)
    refs = sorted({r for i in listed for r in i["refs"] if ulmo_pulls.is_pull(r)})
    if not refs:
        return 0
    standing, unread = ulmo_pulls.standing(refs)
    now = datetime.now(timezone.utc)
    for name, channel in ulmo_list.load(BOARD, categories).items():
        mine = {r for i in channel["items"] for r in i["refs"]}
        if mine & set(refs):
            settled = ulmo_list.settled(channel, standing, [told_as(r) for r in unread if r in mine], now)
            ulmo_list.replace_file(BOARD / f"todo-{name}.json", json.dumps(settled, ensure_ascii=False, indent=2))
    print(f"asked={len(refs)} unread={len(unread)}")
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
    if verb == "refresh" and not rest:
        return refresh()
    if verb == "set-worklog" and len(rest) == 1:
        return set_worklog(rest[0])
    if verb == "set-scope" and len(rest) == 1 and rest[0] in SCOPES:
        return set_scope(rest[0])
    print(__doc__.split("\n\n")[1], file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
