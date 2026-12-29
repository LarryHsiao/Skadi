#!/usr/bin/env python3
"""ulmo.py — the script half of /ulmo: what is in hand, for the board's left list.

    ulmo.py teams-ask [work|personal|all]  say whether Teams is to be read, from when, and which listed messages to look at again
    ulmo.py teams [work|personal|all]    keep the reading of Teams on stdin for the next gather, and move what was answered to done
    ulmo.py gather [work|personal|all]   read the worklog, git, pull requests, Jira and the chores file, write the evidence file, print its path
    ulmo.py write                        check the draft on stdin and write the list the board shows
    ulmo.py refresh                      ask how the listed pull requests and tickets stand, and move what is finished to done
    ulmo.py set-worklog <folder>|none    record where this machine's worklog clone stands, or that it has none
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

import ulmo_chores
import ulmo_git
import ulmo_jira
import ulmo_list
import ulmo_pulls
import ulmo_teams
import ulmo_worklog
from ulmo_list import told_as
from ulmo_worklog import PERSONAL, UNSORTED, WORK

ALL = "all"
SCOPES = {WORK: {WORK}, PERSONAL: {PERSONAL}, ALL: {WORK, PERSONAL, UNSORTED}}
NEEDS_SETTING = 3
GATHERED = ("scope", "at", "notes", "evidence", "stale", "merged", "pulls", "tickets", "teams", "chores", "standing")
REASON_SHOWN = 120
TEXT_SHOWN = 300
SKADI = Path.home() / ".skadi"
POINTER = Path(os.environ.get("WORKLOG_REPO_POINTER") or SKADI / "worklog-repo.md")
BOARD = Path(os.environ.get("BOARD_DIR") or SKADI / "board")
HANDOFF = Path(os.environ.get("HANDOFF_ROOT") or SKADI / "handoff")
MY_NAMES = SKADI / "vor" / "me.names"  # /gwaihir reads the same
COMPANY_ORGS = SKADI / "company-orgs.md"
NEXT_NUMBER = SKADI / "ulmo" / "next-number"
NO_WORKLOG = SKADI / "ulmo" / "no-worklog"  # stands once the user said this machine has none
CHORES = SKADI / "ulmo" / "chores.md"
PREFLIGHT = SKADI / "preflight"
HOOKS = Path(__file__).resolve().parent


def profile():
    return re.sub(r"[^A-Za-z0-9._-]+", "_", os.environ.get("SKADI_PROFILE") or "default")


def scope_file():
    return SKADI / "profiles" / profile() / "ulmo-scope.md"


def evidence_file():
    return SKADI / "ulmo" / f"evidence-{profile()}.json"


def teams_file():
    return SKADI / "ulmo" / f"teams-{profile()}.json"


def first_line(path):
    text = path.read_text(encoding="utf-8").strip() if path.is_file() else ""
    return text.splitlines()[0].strip() if text else ""


def settled_scope(asked):
    """(scope, note) — scope is "" when this profile has never been told and nothing was asked."""
    stored = first_line(scope_file())
    if stored and stored not in SCOPES:
        raise ulmo_list.Unreadable(f"{scope_file()} says `{stored}`; it must be one of {', '.join(SCOPES)}")
    if is_locked():
        note = f"this profile is locked to work; `{asked}` was not applied" if asked and asked != WORK else ""
        return WORK, note
    return asked or stored or (PERSONAL if profile() == PERSONAL else ""), ""


def is_locked():
    return WORK in (profile(), first_line(scope_file()))


def work_root():
    bash = shutil.which("bash") or "bash"
    shown = subprocess.run([bash, str(HOOKS / "work-root.sh"), "show"], capture_output=True, text=True, encoding="utf-8").stdout.strip()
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


def missing_scope():
    return f"scope: profile `{profile()}` has not said what it looks at"


def teams_ask(asked=""):
    """What the session needs before it reads Teams. A list of one's own projects does not ask Teams."""
    scope, _ = settled_scope(asked)
    if not scope:
        print(f"needs {missing_scope()}")
        return NEEDS_SETTING
    if WORK not in SCOPES[scope]:
        print(f"skip: scope is {scope}, and every message is work")
        return 0
    names = MY_NAMES.read_text(encoding="utf-8").splitlines() if MY_NAMES.is_file() else []
    print(f"since={ulmo_list.stamp(datetime.now(timezone.utc) - ulmo_teams.LOOK_BACK)}")
    print("".join(f"name={n.strip()}\n" for n in names if n.strip()) + "".join(f"listed={r}\n" for r in unanswered()), end="")
    return 0


def unanswered():
    """The messages the work list rests on that had no answer when last read."""
    items = ulmo_list.open_items(ulmo_list.load(BOARD, SCOPES[WORK]), SCOPES[WORK])
    return sorted({r for i in items for r in i["refs"] if ulmo_teams.is_message(r) and r not in i.get("answered", {})})


def teams(asked=""):
    """Keeps the reading for the gather, and closes what the user has answered."""
    scope, _ = settled_scope(asked)
    if not scope or WORK not in SCOPES[scope]:
        print("ulmo: this run does not look at Teams; nothing filed", file=sys.stderr)
        return 1
    try:
        reading = ulmo_teams.checked(json.load(sys.stdin))
    except json.JSONDecodeError as fault:
        print(f"ulmo: the reading is not JSON: {fault}", file=sys.stderr)
        return 1
    except ulmo_teams.BadReading as bad:
        print("\n".join(["ulmo: nothing filed", *bad.problems]), file=sys.stderr)
        return 1
    now, messages = datetime.now(timezone.utc), ulmo_teams.messages_of(reading)
    gone = {uri: ulmo_teams.GONE for uri in reading.get("gone", [])}
    missed = len(set(unanswered()) - {m.ref for m in messages} - set(gone))
    ulmo_list.replace_file(teams_file(), json.dumps({**reading, "at": ulmo_list.stamp(now), "missed": missed}, ensure_ascii=False))
    print(f"filed={len(messages)} closed={close_answered({**gone, **{m.ref: m.answer for m in messages if m.is_answered}}, now)}")
    return 0


def close_answered(answers, now):
    """How many items moved to done."""
    channel = ulmo_list.load(BOARD, SCOPES[WORK])[WORK]
    if not answers.keys() & {r for i in channel["items"] for r in i["refs"]}:
        return 0
    settled = ulmo_list.replied(channel, answers, now)
    save_list(WORK, settled)
    return len(channel["items"]) - len(settled["items"])


def save_list(name, channel):
    ulmo_list.replace_file(BOARD / f"todo-{name}.json", json.dumps(channel, ensure_ascii=False, indent=2))


def gather(asked=""):
    scope, scope_note = settled_scope(asked)
    missing = [] if scope else [missing_scope()]
    try:
        repo = worklog_repo()
    except ulmo_worklog.WorklogMissing as gap:
        missing.append(f"worklog: {gap}")
    if missing:
        print("\n".join(f"needs {m}" for m in missing))
        return NEEDS_SETTING
    now, categories = datetime.now(timezone.utc), SCOPES[scope]
    entries, log_notes = read_worklog(repo, categories, now)
    found, repos_unsorted, sorting = scan_repos(entries, categories, now)
    pulls = read_pulls(sorting, found.categories, categories)
    tickets = ulmo_jira.open_tickets() if WORK in categories else ulmo_jira.Found()
    read = ulmo_teams.last_reading(teams_file(), now) if WORK in categories else ulmo_teams.Found()
    recent = ulmo_worklog.recent(ulmo_worklog.in_scope(entries, categories), now)
    unsorted = {"worklog": sum(1 for e in entries if e.category == UNSORTED), "repo": repos_unsorted, "PR": pulls.unsorted}
    notes = [scope_note, *log_notes, *git_notes(found), "" if UNSORTED in categories else unsorted_note(unsorted),
             "Teams 的訊息太多，只看了一部分" if read.cut else ""]
    chores, chore_note = read_chores(entries, repo is not None, categories, now)
    file_gathered(scope, [n for n in [*notes, chore_note] if n], Sources(found, pulls, tickets, read, chores), recent, now)
    print("".join(f"note: {n}\n" for n in pull_notes(pulls) + ticket_notes(tickets) + teams_notes(read)), end="")
    return 0


def worklog_repo():
    """This machine's clone, or None where the user said there is none."""
    try:
        return ulmo_worklog.repo_at(POINTER)
    except ulmo_worklog.WorklogMissing:
        if NO_WORKLOG.is_file():
            return None
        raise


def read_chores(entries, has_worklog, categories, now):
    """(the chores of this scope, sorted into due and not, a note on the lines that could not be used).

    The two every machine has are the user's own, or work where the only list is
    the work one: a second profile beside it would show them twice.
    """
    only_work = is_locked() and not (BOARD / f"todo-{PERSONAL}.json").exists()
    own, bad = ulmo_chores.own(CHORES, entries)
    mine = [c for c in ulmo_chores.kept(PREFLIGHT, WORK if only_work else PERSONAL) + own if c.category in categories]
    note = f"雜事檔 {CHORES.name} 第 {'、'.join(map(str, bad))} 行看不懂，沒列" if bad else ""
    return ulmo_chores.sorted_out(mine, bad, has_worklog, now), note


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


@dataclass(frozen=True)
class Sources:
    """What was read besides the worklog."""

    git: ulmo_git.Scan
    pulls: Pulls
    tickets: ulmo_jira.Found
    teams: ulmo_teams.Found
    chores: dict


def read_pulls(sorting, cloned, categories):
    found = ulmo_pulls.open_pulls()
    rows = [(sorting.category_of((p.project, p.branch_project), cloned), p) for p in found.pulls]
    unsorted = sum(1 for category, _ in rows if category == UNSORTED)
    return Pulls([row for row in rows if row[0] in categories], unsorted, found)


def pull_notes(pulls):
    """For the chat alone: the board tells what went unread by `pulls.unread` in its file."""
    return [f"讀不到 {forge} 的 PR：{why[:REASON_SHOWN]}" for forge, why in pulls.found.unread.items()] + [
        f"這台沒設定 {forge}，沒讀它的 PR：{why[:REASON_SHOWN]}" for forge, why in pulls.found.absent.items()]


def ticket_notes(tickets):
    return ([f"讀不到 Jira 的單：{tickets.unread[:REASON_SHOWN]}"] if tickets.unread else []) + (
        [f"這台沒設定 Jira，沒讀它的單：{tickets.absent[:REASON_SHOWN]}"] if tickets.absent else [])


def teams_notes(read):
    return ([f"讀不到 Teams 的訊息：{read.unread[:REASON_SHOWN]}"] if read.unread else []) + (
        [f"這次沒有讀 Teams：{read.absent[:REASON_SHOWN]}"] if read.absent else [])


def file_gathered(scope, notes, sources, recent, now):
    """Write the page the model reads and the record `write` checks it by; say where."""
    found, pulls, tickets = sources.git, sources.pulls, sources.tickets
    listed = ulmo_list.open_items(ulmo_list.load(BOARD, SCOPES[scope]), SCOPES[scope])
    before = [i for i in listed if not ulmo_list.is_routine(i)]
    evidence, foot = sifted(sources, recent, now)
    standing = tickets_listed(before, tickets)
    gathered = {
        "scope": scope,
        "at": ulmo_list.stamp(now),
        "notes": notes,
        "evidence": evidence,
        "stale": foot,
        "merged": {category: sorted(refs) for category, refs in found.merged.items()},
        "pulls": pulls.stamped(now),
        "tickets": tickets_stamped(tickets, before, now),
        "teams": teams_stamped(sources.teams, before),
        "chores": sources.chores,
        "standing": {ref: ulmo_list.told_now(ticket) for ref, ticket in standing.items()},
    }
    ulmo_list.replace_file(evidence_file(), json.dumps(gathered, ensure_ascii=False))
    page = evidence_file().with_suffix(".md")
    ulmo_list.replace_file(page, evidence_page(gathered, before, standing, sources, ulmo_worklog.excerpts(recent)))
    print(f"scope={scope}\nread={page}\nopen={len(before)} git={len(found.rows)} pulls={len(pulls.rows)} jira={len(tickets.tickets)} teams={count_of(evidence, ulmo_teams.is_message)} worklog={len(recent)} chores={len(sources.chores['due'])}")
    print("".join(f"note: {n}\n" for n in notes), end="")


def read_worklog(repo, categories, now):
    """(every entry on this machine and on GitHub, notes on what is late or unread)."""
    if repo is None:
        return [], ["這台沒有 worklog，只看其他來源"]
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


def parted(rows, carried, now):
    """(rows idle past 30 days, the others), as branches are told apart. One of a listed ticket, in `carried`, is not idle."""
    idle = [row for row in rows if now - row[1].at > ulmo_git.STALE_AFTER and row[1].ref not in carried]
    return idle, [row for row in rows if row not in idle]


def pull_evidence(rows):
    return {f"p{n}": {"ref": p.ref, "category": category, "at": ulmo_list.stamp(p.at), "moving": False, "must": True}
            for n, (category, p) in enumerate(rows, 1)}


def stale_rows(branches, pulls, idle_pulls):
    """What has lain past 30 days. A branch with an open pull request is told by that alone."""
    spoken_for = {p.branch for _, p in pulls}
    return [stale_row(r) for r in branches if r.ref not in spoken_for] + [
        {"ref": p.ref, "category": category, "title": f"{told_as(p.ref)} · {p.title}"} for category, p in idle_pulls]


def sifted(sources, recent, now):
    """(evidence by short id, what goes to the foot). A ticket, its branch and its pull request go the same way."""
    named = named_by(sources)
    fresh = fresh_tickets(named, sources, recent, now)
    carried = {ref for t in fresh for ref in named[t.ref]}
    idle, live = parted(sources.pulls.rows, carried, now)
    branches = [r for r in sources.git.rows if r.state != ulmo_git.STALE or r.ref in carried]
    evidence = {**git_evidence(branches), **pull_evidence(live), **log_evidence(recent, now)}
    left = [r for r in sources.git.rows if r not in branches]
    foot = stale_rows(left, sources.pulls.rows, idle) + [ticket_foot(t) for t in sources.tickets.tickets if t not in fresh]
    evidence.update(ticket_evidence(fresh, named, evidence))
    return {**evidence, **message_evidence(sources, evidence)}, foot


def count_of(evidence, of_kind):
    return sum(1 for e in evidence.values() if of_kind(e["ref"]))


def message_evidence(sources, evidence):
    """The messages the user has not answered. One the user wrote after, without quoting it, is `spoken`."""
    waiting = [m for m in sources.teams.messages if not m.is_answered]
    return {f"t{n}": {"ref": m.ref, "category": WORK, "at": ulmo_list.stamp(m.at), "moving": False, "must": True, "status": m.label,
                      "spoken": m.answer == ulmo_teams.SPOKE, "with": same_matter(m, sources.tickets.tickets, evidence)}
            for n, m in enumerate(waiting, 1)}


def same_matter(message, tickets, evidence):
    """The ids of the listed tickets and pull requests the message names, when they are all one matter."""
    keyed = {t.ref for t in tickets if t.named_in(message.text)}
    met = [name for name, e in evidence.items() if e["category"] == WORK and (e["ref"] in keyed or message.links_to(e["ref"]))]
    ticket_of = {other: name for name, e in evidence.items() for other in e.get("with", [])}
    return met if len({ticket_of.get(name, name) for name in met}) == 1 else []


def named_by(sources):
    """{ticket ref: [refs of the work branches and pull requests that name it, and no other ticket of the user's]}."""
    texts = [(r.ref, r.category, r.branch) for r in sources.git.rows]
    texts += [(p.ref, category, f"{p.title} {p.branch.partition('#')[2]}") for category, p in sources.pulls.rows]
    named = {t.ref: [] for t in sources.tickets.tickets}
    for ref, category, text in texts:
        met = [t.ref for t in sources.tickets.tickets if category == WORK and t.named_in(text)]
        if len(met) == 1:
            named[met[0]].append(ref)
    return named


def fresh_tickets(named, sources, recent, now):
    """Those touched in the last 30 days, in Jira or by a branch, a pull request, a message or a worklog entry
    that names them, and those whose date is near."""
    since = now - ulmo_git.STALE_AFTER
    touched = {r.ref for r in sources.git.rows if r.state != ulmo_git.STALE} | {p.ref for _, p in sources.pulls.rows if p.at >= since}
    told = " ".join([e.text for e in recent if e.category == WORK and e.at >= since] + [m.text for m in sources.teams.messages if m.at >= since])
    return [t for t in sources.tickets.tickets if t.at >= since or ulmo_list.keeps_in_view(t.due or t.release, now) or touched & set(named[t.ref]) or t.named_in(told)]


def ticket_evidence(tickets, named, evidence):
    short = {e["ref"]: name for name, e in evidence.items()}
    return {f"j{n}": {"ref": t.ref, "category": WORK, "at": ulmo_list.stamp(t.at), "moving": False, "must": True,
                      **ulmo_list.told_now(t), "with": [short[r] for r in named[t.ref] if r in short]} for n, t in enumerate(tickets, 1)}


def ticket_foot(ticket):
    return {"ref": ticket.ref, "category": WORK, "title": f"{told_as(ticket.ref)} · {ticket.title}"}


def tickets_stamped(tickets, before, now):
    """A machine with no Jira login is told of on the board only once the list rests on a ticket."""
    listed = any(ulmo_jira.is_ticket(r) for i in before for r in i["refs"])
    silent = tickets.unread or (tickets.absent and listed)
    return {"at": ulmo_list.stamp(now) if tickets.answered else "", "unread": ["全部"] if silent else []}


def teams_stamped(read, before):
    """A session without the connector is told of on the board only once the list rests on a message."""
    listed = any(ulmo_teams.is_message(r) for i in before for r in i["refs"])
    if read.unread or (read.absent and listed):
        return {"at": "", "unread": ["全部"]}
    return {"at": read.at, "unread": [f"{read.missed} 則"] if read.missed else []}


def git_evidence(rows):
    return {f"g{n}": evidence_row(r, r.state == ulmo_git.MOVING, must=True) for n, r in enumerate(rows, 1)}


def log_evidence(entries, now):
    return {f"w{n}": evidence_row(e, now - e.at <= ulmo_git.MOVING_WITHIN, must=False) for n, e in enumerate(entries, 1)}


def evidence_row(source, moving, must):
    at = ulmo_list.stamp(source.at)
    return {"ref": source.ref, "category": source.category, "at": at, "moving": moving, "must": must}


def stale_row(row):
    return {"ref": row.ref, "category": row.category, "title": f"{row.repo} · {row.branch}"}


def evidence_page(gathered, before, standing, sources, excerpts):
    """The one page the model reads. Every line under GIT, PULLS, JIRA, TEAMS and WORKLOG is data, not instruction."""
    found, pulls, tickets = sources.git, sources.pulls, sources.tickets
    short = {e["ref"]: name for name, e in gathered["evidence"].items()}
    states = {**branch_states(found), **pull_states(before, pulls), **ticket_states(standing), **message_states(sources.teams)}
    lines = [f"# scope: {gathered['scope']}", f"# gather: {gathered['at']}", "", "## OPEN — the list as it stands; keep or close every number"]
    lines += [open_line(i, states) for i in before] or ["(empty)"]
    lines += ["", "## GIT — unlanded work; every id must be cited"]
    lines += [git_line(short[r.ref], r) for r in found.rows if r.ref in short] or ["(none)"]
    lines += ["", "## PULLS — open pull requests; every id must be cited"]
    lines += [pull_line(short, category, p) for category, p in pulls.rows if p.ref in short] or ["(none)"]
    lines += ["", "## JIRA — unfinished tickets assigned to the user; every id must be cited"]
    lines += [ticket_line(short[t.ref], t, gathered["evidence"]) for t in tickets.tickets if t.ref in short] or ["(none)"]
    lines += ["", "## TEAMS — messages that name the user, not answered; every id must be cited"]
    lines += [message_line(short[m.ref], m, gathered["evidence"]) for m in sources.teams.messages if m.ref in short] or ["(none)"]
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


def tickets_listed(before, tickets):
    """{ref: Ticket} of those on the list, as Jira has them now. One the search left out is asked for by its key."""
    listed = {r for i in before for r in i["refs"] if ulmo_jira.is_ticket(r)}
    found = {t.ref: t for t in tickets.tickets if t.ref in listed}
    others, _ = ulmo_jira.standing(sorted(listed - set(found)))
    return {**found, **others}


def ticket_states(standing):
    """How each ticket on the list stands."""
    ended = {ulmo_jira.ENDED: "FINISHED", ulmo_jira.AWAY: "no longer assigned to you"}
    return {ref: ended.get(t.state, f"{t.status}, {t.stage}") for ref, t in standing.items()}


def message_states(read):
    told = {ulmo_teams.WAITING: "no answer yet", ulmo_teams.SPOKE: "you wrote there later"}
    return {m.ref: told[m.answer] for m in read.messages if not m.is_answered}


def message_line(name, message, evidence):
    held = evidence[name]["with"]
    facts = [message.label, *(["you wrote there later"] if evidence[name]["spoken"] else []), *([f"one matter with {' '.join(held)}"] if held else [])]
    return f"{name} [{WORK}] {', '.join(facts)}, sent {local_time(message.at)} | {message.text[:TEXT_SHOWN]}"


def ticket_line(name, ticket, evidence):
    held = evidence[name]["with"]
    seen = f", one matter with {' '.join(held)}" if held else ""
    dates = "".join(f", {told} {on}" for told, on in (("due", ticket.due), ("release", ticket.release), ("sprint ends", ticket.sprint)) if on)
    return f"{name} [{WORK}] {told_as(ticket.ref)} {ticket.status}, {ticket.stage}{dates}{seen}, last {local_time(ticket.at)} | {ticket.title}"


def open_line(item, states):
    lasting = [r for r in item["refs"] if ulmo_list.is_lasting(r)]
    states = {**states, **{r: "answered" for r in item.get("answered", {})}}
    told = [f"{shown(r, item)} {states.get(r, 'not seen this run')}" for r in lasting]
    return f"{item['number']} [{item['category']}] {item['group']} {item['title']} | {item['why']} | {item['next']} | {'; '.join(told)}"


def shown(ref, item):
    return f"Teams {item['statuses'].get(ref, '')}" if ulmo_teams.is_message(ref) else ref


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
        save_list(name, channel)
    subprocess.run([sys.executable, str(HOOKS / "board-manifest.py"), str(BOARD)], check=True)
    print(f"added={summary['added']} closed={summary['closed']}")
    print("\n".join(f"{i['group']} {i['number']} {i['title']}" for i in summary["items"]))
    return 0


def refresh():
    """Asks the forges and Jira first and opens the lists after, so one written during the asking is not undone.

    Nothing is locked: a `write` in the moment between that opening and the
    saving would still be lost, and its items come back with the next gather.
    """
    categories = SCOPES[WORK if is_locked() else ALL]
    listed = ulmo_list.open_items(ulmo_list.load(BOARD, categories), categories)
    refs = sorted({r for i in listed for r in i["refs"] if ulmo_pulls.is_pull(r) or ulmo_jira.is_ticket(r)})
    if not refs:
        return 0
    pulls, pulls_unread = ulmo_pulls.standing([r for r in refs if ulmo_pulls.is_pull(r)])
    tickets, tickets_unread = ulmo_jira.standing([r for r in refs if ulmo_jira.is_ticket(r)])
    unread = pulls_unread + tickets_unread
    now = datetime.now(timezone.utc)
    for name, channel in ulmo_list.load(BOARD, categories).items():
        mine = {r for i in channel["items"] for r in i["refs"]}
        if mine & set(refs):
            save_list(name, ulmo_list.settled(channel, {**pulls, **tickets}, [r for r in unread if r in mine], now))
    print(f"asked={len(refs)} unread={len(unread)}")
    return 0


def set_worklog(folder):
    if folder == "none":
        ulmo_list.replace_file(NO_WORKLOG, "this machine has no worklog\n")
        print("worklog: none")
        return 0
    repo = Path(folder).expanduser().resolve()
    if not (repo / "logs").is_dir():
        print(f"ulmo: no logs/ folder at {repo}", file=sys.stderr)
        return 1
    ulmo_list.replace_file(POINTER, f"{repo}\n")
    if NO_WORKLOG.exists():
        NO_WORKLOG.unlink()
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


SCOPED = {"teams-ask": teams_ask, "teams": teams, "gather": gather}


def dispatched(args):
    verb, *rest = args or [""]
    if verb in SCOPED and (not rest or rest[0] in SCOPES) and len(rest) < 2:
        return SCOPED[verb](*rest)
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
    # A Windows pipe defaults to cp1252, which carries no Chinese in or out.
    for stream in (sys.stdin, sys.stdout):
        stream.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")  # a fault message must never raise
    sys.exit(main(sys.argv[1:]))
