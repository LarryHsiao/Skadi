"""The recurring half of /ulmo: chores that have come due again.

Two are known without being told, from the times /preflight keeps. The user's
own stand one a line in `~/.skadi/ulmo/chores.md`:

    name | 30 天 | how to do it | words to look for in the worklog | 自己的
    name | 2027-03-01 | how to do it | 自己的

The first kind was last done when a worklog entry of its category last held the
words, and is due once that many days have passed. The second is shown from 30
days before its date until the date in the file is moved on. No model reads the
file or writes any of the text; `ulmo_list.built` numbers what is due.
"""

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from ulmo_worklog import PERSONAL, WORK

PREFIX = "chore:"
KEPT = (("清快取", 30, "/cleanup-dev", "cleanup-dev-last-run"),
        ("檢視審查規則", 30, "讀 skills/nazgul/checks，再跑 /nazgul reviewed", "nazgul-checks-last-review"))
CATEGORIES = {"工作": WORK, "自己的": PERSONAL}
SHOWN_BEFORE = timedelta(days=30)
NAME_LIMIT, HOW_LIMIT = 40, 100  # what the list holds in a title and a next step
EVERY_RE = re.compile(r"([1-9]\d{0,3})\s*天")
DATE_RE = re.compile(r"\d{4}-\d\d-\d\d")


@dataclass(frozen=True)
class Chore:
    name: str
    how: str
    category: str
    every: int = 0  # days; 0 for one with a date
    due: str = ""
    words: str = ""  # what its worklog entries say; "" for one /preflight keeps
    last: datetime = None

    @property
    def ref(self):
        return PREFIX + self.name


def is_chore(ref):
    return ref.startswith(PREFIX)


def is_kept(ref):
    """Whether it is one of the two that stand in no file of the user's."""
    return ref in {PREFIX + name for name, *_ in KEPT}


def kept(folder, category):
    """The two /preflight keeps the time of, in `folder`."""
    return [Chore(name, how, category, every, last=_stamped(folder / stamp)) for name, every, how, stamp in KEPT]


def _stamped(path):
    text = path.read_text(encoding="utf-8", errors="replace").strip() if path.is_file() else ""
    return datetime.fromtimestamp(int(text), timezone.utc) if re.fullmatch(r"[0-9]{1,11}", text) else None


def own(path, entries):
    """(the chores of the user's file, the numbers of the lines that could not be used)."""
    text = path.read_text(encoding="utf-8-sig", errors="replace") if path.is_file() else ""
    chores, bad = [], []
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        chore = _chore([part.strip() for part in re.split(r"[|｜]", line)], entries)
        taken = {c.name for c in chores} | {name for name, *_ in KEPT}
        if chore and chore.name not in taken:
            chores.append(chore)
        else:
            bad.append(number)
    return chores, bad


def _chore(parts, entries):
    """The chore a line tells of, or None."""
    if len(parts) not in (4, 5) or not all(parts) or parts[-1] not in CATEGORIES:
        return None
    (name, when, how), category = parts[:3], CATEGORIES[parts[-1]]
    if len(name) > NAME_LIMIT or len(how) > HOW_LIMIT:
        return None
    every = EVERY_RE.fullmatch(when)
    if every and len(parts) == 5:
        return Chore(name, how, category, int(every[1]), words=parts[3], last=_last_told(parts[3], category, entries))
    return Chore(name, how, category, due=when) if len(parts) == 4 and _is_date(when) else None


def _is_date(text):
    try:
        return bool(DATE_RE.fullmatch(text) and date.fromisoformat(text))
    except ValueError:
        return False


def _last_told(words, category, entries):
    return max((e.at for e in entries if e.category == category and words.casefold() in e.text.casefold()), default=None)


def sorted_out(chores, bad, has_worklog, now):
    """What `ulmo_list.built` files: `due`, a row for each chore to show; `rested`, {ref: why it is not
    shown}; `unsure`, whether a line was unusable, so that one missing here may only be mistyped."""
    due, rested = [], {}
    for chore in chores:
        row, why = _dated(chore, now) if chore.due else _recurring(chore, has_worklog, now)
        if row:
            due.append({"ref": chore.ref, "category": chore.category, "title": chore.name, "next": chore.how, **row})
        else:
            rested[chore.ref] = why
    return {"due": due, "rested": rested, "unsure": bool(bad)}


def _dated(chore, now):
    """(row, "") or (None, why not yet)."""
    shown_from = date.fromisoformat(chore.due) - SHOWN_BEFORE
    if now.astimezone().date() < shown_from:
        return None, f"到期日是 {chore.due}"
    at = datetime(shown_from.year, shown_from.month, shown_from.day).astimezone()
    return {"at": _stamp(at), "why": f"到期日 {chore.due}", "status": "", "due": chore.due}, ""


def _recurring(chore, has_worklog, now):
    """(row, "") or (None, why not yet). `at` is when it came due, "" when that is not known."""
    often = f"每 {chore.every} 天一次"
    if not chore.last:
        unknown = chore.words and not has_worklog
        why = "這台沒有 worklog，查不到上次時間" if unknown else "沒有做過的紀錄"
        return {"at": "", "why": f"{why}，{often}", "status": "查不到上次" if unknown else "沒有紀錄", "due": ""}, ""
    days = (now - chore.last).days
    if days < chore.every:
        return None, f"上次 {chore.last.astimezone():%m/%d}，還沒到期"
    since = f"距上次 {days} 天"
    return {"at": _stamp(chore.last + timedelta(days=chore.every)), "why": f"{since}，{often}", "status": since, "due": ""}, ""


def _stamp(at):
    return at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
