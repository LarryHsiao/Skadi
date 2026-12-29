#!/usr/bin/env python3
"""The Teams half of /ulmo: the messages that name the user, and whether they were answered.

Only a Claude session can reach the Microsoft 365 connector, so the session does
the reading and hands it over as JSON; this file checks it and keeps it for the
gather that follows. Every message counts as work. Run so far against made-up
readings only.
"""

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from halbarad_jira import parse_ts

PREFIX = "teams:"
MESSAGE_RE = re.compile(r"teams:///(chats/[^/\s]+|teams/[^/\s]+/channels/[^/\s]+)/messages/[^/\s]+(/replies/[^/\s]+)?")
LINK_RE = re.compile(r"https://(github\.com)/([\w.-]+/[\w.-]+)/pull/(\d+)|https://([^/\s]+)/([^\s?#]+?)/-/merge_requests/(\d+)", re.I)
ZONE_RE = re.compile(r"(Z|[+-]\d\d:?\d\d)$")
WAITING, SPOKE, REPLIED, REACTED = "none", "later", "reply", "reaction"
ANSWERS = (WAITING, SPOKE, REPLIED, REACTED)
GONE = "gone"  # deleted, or in a conversation the user has left: it can no longer be answered
NAMED = {"mention": "", "name": "（可能是在叫你）"}  # how sure it is that the user is meant
LOOK_BACK = timedelta(days=14)
KEPT_FOR = timedelta(hours=1)
NAME_SHOWN = 30
FIELDS = ("uri", "from", "where", "at", "text", "named", "answer")


@dataclass(frozen=True)
class Message:
    ref: str
    who: str
    where: str
    at: datetime
    text: str
    named: str
    answer: str

    @property
    def label(self):
        return f"{_short(self.who)} · {_short(self.where)}{NAMED[self.named]}"

    @property
    def is_answered(self):
        return self.answer in (REPLIED, REACTED)

    def links_to(self, pull_ref):
        return pull_ref.lower() in {_pull_ref(m) for m in LINK_RE.finditer(self.text)}


@dataclass(frozen=True)
class Found:
    messages: list = field(default_factory=list)
    at: str = ""  # when Teams was read; "" when it was not
    unread: str = ""  # why the answer did not arrive
    absent: str = ""  # what this session lacked to ask
    missed: int = 0  # how many of the listed ones the reading left out
    cut: bool = False  # a search stopped before its last page


class BadReading(Exception):
    """The reading breaks a rule; `problems` says every one, and nothing was filed."""

    def __init__(self, problems):
        super().__init__("; ".join(problems))
        self.problems = problems


def is_message(ref):
    return ref.startswith(PREFIX)


def checked(reading):
    """The reading as handed over, or BadReading."""
    if not isinstance(reading, dict):
        raise BadReading(["the reading must be an object"])
    for silence in ("unread", "absent"):
        if reading.get(silence):
            return {silence: str(reading[silence])}
    rows = reading.get("messages")
    if not isinstance(rows, list):
        raise BadReading(["the reading must hold `messages`, or say why not in `unread` or `absent`"])
    gone = reading.get("gone", [])
    problems = [p for n, row in enumerate(rows, 1) for p in _row_problems(n, row)]
    if not isinstance(gone, list) or not all(isinstance(uri, str) and MESSAGE_RE.fullmatch(uri) for uri in gone):
        problems.append("`gone` must be a list of message uris")
    if problems:
        raise BadReading(problems)
    return {"messages": rows, "gone": gone, "cut": bool(reading.get("cut"))}


def _row_problems(n, row):
    lacking = [f for f in FIELDS if not isinstance(row, dict) or not isinstance(row.get(f), str) or not row[f].strip()]
    if lacking:
        return [f"message {n}: needs {', '.join(lacking)}"]
    found = [] if MESSAGE_RE.fullmatch(row["uri"]) else [f"message {n}: `uri` is not a Teams message"]
    for name, allowed in (("named", NAMED), ("answer", ANSWERS)):
        if row[name] not in allowed:
            found.append(f"message {n}: `{name}` must be one of {', '.join(allowed)}")
    if not _is_time(row["at"]):
        found.append(f"message {n}: `at` must be a time with its zone, as in 2026-12-28T05:29:11Z")
    return found


def _is_time(text):
    try:
        return bool(_time(text) and ZONE_RE.search(text))
    except ValueError:
        return False


def _time(text):
    """Without its fraction, which Python before 3.11 reads only at three or six digits."""
    return parse_ts(re.sub(r"\.\d+", "", text))


def messages_of(reading):
    """One Message for each uri, however often a search met it."""
    rows = {row["uri"]: row for row in reading.get("messages", [])}
    return [Message(uri, r["from"], r["where"], _time(r["at"]), " ".join(r["text"].split()), r["named"], r["answer"])
            for uri, r in rows.items()]


def last_reading(path, now):
    """What was filed for this gather. One over an hour old no longer tells what was answered."""
    held = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    if not held or now - parse_ts(held["at"]) > KEPT_FOR:
        return Found(absent="一小時內沒有讀過")
    if "messages" not in held:
        return Found(unread=held.get("unread", ""), absent=held.get("absent", ""))
    return Found(messages_of(held), held["at"], missed=held["missed"], cut=held["cut"])


def _pull_ref(link):
    hub, project, number, host, group, iid = link.groups()
    return (f"pr:{hub}/{project}#{number}" if hub else f"mr:{host}/{group}!{iid}").lower()


def _short(name):
    name = " ".join(name.split())
    return name if len(name) <= NAME_SHOWN else name[:NAME_SHOWN - 1] + "…"
