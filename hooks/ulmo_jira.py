#!/usr/bin/env python3
"""The Jira half of /ulmo: the unfinished tickets assigned to the user.

Reads only, through halbarad-jira.sh, which finds the login. Every ticket
counts as work, so nothing here is asked for a list of one's own projects.
Run so far against recorded answers only.
"""

import json
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from halbarad_jira import EXIT_NOT_CONFIGURED, parse_ts
from ulmo_pulls import OPEN

SCRIPT = Path(__file__).resolve().parent / "halbarad-jira.sh"
PREFIX = "jira:"
ENDED, AWAY = "ended", "away"  # finished in Jira; open, and no longer the user's
STAGES = {"new": "not begun", "indeterminate": "begun"}


@dataclass(frozen=True)
class Ticket:
    ref: str
    state: str
    status: str  # as the project names it
    stage: str
    at: datetime
    title: str
    due: str = ""  # a date, YYYY-MM-DD, when the ticket has one
    release: str = ""  # the date of its next release, when it has no due date
    sprint: str = ""  # the date its running sprint ends on; None when Jira did not tell of sprints
    url: str = ""  # its web page, when the site is known

    def named_in(self, text):
        key = re.escape(self.ref[len(PREFIX):])
        return bool(re.search(rf"(?<![A-Z0-9]){key}(?!\d)", text.upper()))


@dataclass(frozen=True)
class Found:
    tickets: list = field(default_factory=list)
    answered: bool = False
    unread: str = ""  # why the answer did not arrive
    absent: str = ""  # what this machine lacks to ask


class JiraSilent(Exception):
    """No usable answer; `lacks` is True when this machine has no login for it."""

    def __init__(self, reason, lacks=False):
        super().__init__(reason)
        self.lacks = lacks


def is_ticket(ref):
    return ref.startswith(PREFIX)


def open_tickets():
    try:
        return Found(_asked("open")[0], answered=True)
    except JiraSilent as silence:
        return Found(absent=str(silence)) if silence.lacks else Found(unread=str(silence))


def standing(refs):
    """({ref: Ticket}, [refs whose answer did not arrive])."""
    if not refs:
        return {}, []
    try:
        tickets, unread = _asked("standing", *(ref[len(PREFIX):] for ref in refs))
    except JiraSilent:
        return {}, list(refs)
    return {t.ref: t for t in tickets}, unread


def _asked(verb, *keys):
    ran = subprocess.run([shutil.which("bash") or "bash", str(SCRIPT), verb, *keys],
                         capture_output=True, text=True, encoding="utf-8")
    try:
        answer = json.loads(ran.stdout)
        if ran.returncode:
            raise JiraSilent(answer["reason"], ran.returncode == EXIT_NOT_CONFIGURED)
        return [_ticket(row) for row in answer["tickets"]], [PREFIX + key for key in answer["unread"]]
    except (KeyError, TypeError, ValueError) as fault:
        said = (ran.stderr.strip().splitlines() or [f"{type(fault).__name__}: {fault}"])[-1]
        raise JiraSilent(f"unexpected answer ({said})") from fault


def _ticket(row):
    state = ENDED if row["category"] == "done" else OPEN if row["assigned"] else AWAY
    return Ticket(PREFIX + row["key"], state, row["status"], STAGES.get(row["category"], "begun"),
                  parse_ts(row["updated"]), row["summary"],
                  row["due"], row["release"], row["sprint"], row["url"])
