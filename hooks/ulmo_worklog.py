#!/usr/bin/env python3
"""The worklog as /ulmo reads it: this machine's copy joined with GitHub's.

Entries are filed under logs/YYYY-MM-DD.md, each opening `## <utc time> — <id>`
and then `[work|personal] <project>`. Two weeks of them run to some 300,000
characters, far more than one reading needs, so `excerpts` passes on whole only
the latest of each matter and, from the older ones, the sentences that say
something is still open or has landed.
"""

import os
import re
import subprocess
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

GIT_TIMEOUT_S = 30
RECENT = timedelta(days=14)
UNSENT_AFTER = timedelta(hours=24)
QUIET_PROJECT_KEEPS = 3
LEAD = 80  # characters kept of an older entry's opening sentence
LATEST_PER_TICKET = 1
LATEST_PER_PROJECT = 3
WHOLE_UP_TO = 500  # characters; a longer entry gives its first, last and state-telling sentences
INBOX = "worklog-inbox"
WORK, PERSONAL, UNSORTED = "work", "personal", "unsorted"

ENTRY_RE = re.compile(r"^## (\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ) — (.+)$", re.MULTILINE)
HEADER_RE = re.compile(r"\[(work|personal)\]\s*([^\s—:,;]+)")
TICKET_RE = re.compile(r"\b(?!(?:UTF|SHA|ISO|RFC|GPT|CVE)-)[A-Z][A-Z0-9]+-\d+\b")
SENTENCE_RE = re.compile(r"(?<=[.;。；])\s+|(?<=[。；])|\n+")
OPEN_RE = re.compile(
    r"\b(pending|await\w*|wait\w*|open|outstanding|uncommitted|unpushed|unmerged|undeployed"
    r"|not (?:yet|run|pushed|merged|deployed|committed|checked|tested|verified|posted|sent)"
    r"|still|remain(?:s|ing)|follow-?ups?|todo|blocked|deferred|owed)\b"
    r"|待|尚未|還沒|未(?:提交|推送|合併|部署|驗證|測)|之後|下一步|卡住",
    re.IGNORECASE,
)
CLOSE_RE = re.compile(
    r"\b(merged|pushed|released|deployed|closed|shipped|published|settles?|tagged)\b|併入|合併|推上|推送|部署|上線|發版|收尾|已(?:提交|完成)|完成了",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Entry:
    at: datetime
    author: str
    category: str
    project: str
    text: str

    @property
    def ref(self):
        return f"worklog:{self.at:%Y-%m-%dT%H:%M:%SZ}/{self.author}"

    @property
    def body(self):
        """The text after its `[category] project` header."""
        return HEADER_RE.sub("", self.text, count=1).lstrip(" —:-\n") if self.project else self.text


class WorklogMissing(Exception):
    """The pointer is unset, or names no folder holding logs/."""


def parse(text):
    marks = list(ENTRY_RE.finditer(text))
    ends = [m.start() for m in marks[1:]] + [len(text)]
    return [_entry(m, text[m.end():end].strip()) for m, end in zip(marks, ends)]


def _entry(mark, body):
    header = HEADER_RE.match(body)
    category, project = header.groups() if header else (UNSORTED, "")
    at = datetime.strptime(mark.group(1), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    return Entry(at, mark.group(2).strip(), category, project, body)


def repo_at(pointer):
    """The folder the pointer names, or WorklogMissing saying which way it fails."""
    text = pointer.read_text(encoding="utf-8").strip() if pointer.is_file() else ""
    if not text:
        raise WorklogMissing("unset")
    repo = Path(text.splitlines()[0].strip()).expanduser()
    if not (repo / "logs").is_dir():
        raise WorklogMissing(f"no logs/ folder at {repo}")
    return repo


def _git(repo, *args):
    # core.quotepath off: a day file is plain ASCII, but the text piped back is not.
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=GIT_TIMEOUT_S, check=True,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
    ).stdout


def fetched(repo):
    try:
        _git(repo, "fetch", "--quiet", "origin")
        return True
    except (subprocess.SubprocessError, OSError):
        return False


def remote_entries(repo):
    """Entries on the upstream branch, or None when there is no upstream to read."""
    try:
        upstream = _git(repo, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}").strip()
        names = _git(repo, "ls-tree", "--name-only", upstream, "logs/").split()
        return [e for n in names if n.endswith(".md") for e in parse(_git(repo, "show", f"{upstream}:{n}"))]
    except (subprocess.SubprocessError, OSError):
        return None


def local_entries(repo):
    files = sorted((repo / "logs").glob("*.md"))
    return [e for f in files for e in parse(f.read_text(encoding="utf-8", errors="replace"))]


def joined(*sources):
    """Every entry once, oldest first. Two entries may share a second and an author."""
    seen = {(e.ref, e.text): e for source in sources for e in source}
    return sorted(seen.values(), key=lambda e: (e.at, e.author))


def unsent(local, remote, handoff_root, categories, now):
    """(count, oldest) of these categories' records older than a day that GitHub does not hold."""
    sent = {(e.ref, e.text) for e in remote or []}
    waiting = [e.at for e in in_scope(local, categories) if remote is not None and (e.ref, e.text) not in sent]
    inbox = Path(handoff_root) / INBOX
    if inbox.is_dir():
        mail = [f for f in inbox.glob("*.md") if _mail_category(f) in categories]
        waiting += [datetime.fromtimestamp(f.stat().st_mtime, timezone.utc) for f in mail]
    late = [at for at in waiting if now - at > UNSENT_AFTER]
    return len(late), min(late, default=None)


def _mail_category(path):
    header = HEADER_RE.search(path.read_text(encoding="utf-8", errors="replace"))
    return header.group(1) if header else UNSORTED


def in_scope(entries, categories):
    return [e for e in entries if e.category in categories]


def recent(entries, now):
    """The last 14 days whole, and from each quieter project its last few that leave something open."""
    by_project = defaultdict(list)
    for e in entries:
        by_project[e.category, e.project].append(e)
    kept = []
    for group in by_project.values():
        fresh = [e for e in group if now - e.at <= RECENT]
        kept += fresh or [e for e in group[-QUIET_PROJECT_KEEPS:] if OPEN_RE.search(e.text)]
    return sorted(kept, key=lambda e: e.at)


def excerpts(entries):
    """One dict per entry worth reading; `cut` marks one whose text is not whole."""
    latest = _latest_of_each_matter(entries)
    rows = []
    for e in entries:
        text = _gist(e.body) if e.ref in latest else _left_and_landed(e.body)
        if text:
            rows.append(_row(e, text, cut=text != e.body))
    return rows


def _tells_state(sentence):
    """Whether it says what is left, or that something landed: the second is what closes the first."""
    return bool(OPEN_RE.search(sentence) or CLOSE_RE.search(sentence))


def _left_and_landed(text):
    """The sentences that tell state, behind enough of the opening one to know what they speak of, or ""."""
    lines = _sentences(text)
    left = [s for s in lines[1:] if _tells_state(s)]
    if not left and not (lines and _tells_state(lines[0])):
        return ""
    lead = lines[0] if not left or len(lines[0]) <= LEAD else lines[0][:LEAD] + "…"
    return " ".join([lead, *left])


def _sentences(text):
    return [s.strip() for s in SENTENCE_RE.split(text) if s and s.strip()]


def _gist(text):
    if len(text) <= WHOLE_UP_TO:
        return text
    lines = _sentences(text)
    edges = {0, 1, len(lines) - 1}
    return " ".join(s for i, s in enumerate(lines) if i in edges or _tells_state(s))


def _latest_of_each_matter(entries):
    """Refs of the newest entries per ticket, taking the first ticket an entry names, or per project."""
    matters = defaultdict(list)
    for e in entries:
        named = TICKET_RE.search(e.text)
        matters[(named.group(), None) if named else (e.category, e.project)].append(e.ref)
    keeps = {matter: LATEST_PER_TICKET if matter[1] is None else LATEST_PER_PROJECT for matter in matters}
    return {ref for matter, refs in matters.items() for ref in refs[-keeps[matter]:]}


def _row(entry, text, cut):
    return {"ref": entry.ref, "at": entry.at, "category": entry.category, "project": entry.project, "text": text, "cut": cut}


def project_categories(entries):
    """{project: category} where at least four entries in five agree; else left out."""
    counts = defaultdict(lambda: defaultdict(int))
    for e in entries:
        if e.project:
            counts[e.project.lower()][e.category] += 1
    settled = {}
    for project, by_category in counts.items():
        category, most = max(by_category.items(), key=lambda kv: kv[1])
        if most * 5 >= sum(by_category.values()) * 4:
            settled[project] = category
    return settled
