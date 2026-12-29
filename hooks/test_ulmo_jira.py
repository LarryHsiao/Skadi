#!/usr/bin/env python3
"""Tests for ulmo_jira.py — the user's tickets, read through halbarad-jira.sh on recorded answers."""

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import ulmo_jira

ME = "me-account"


def issue(key, category="indeterminate", assignee=ME, status="In Progress"):
    return {"key": key, "fields": {"summary": f"about {key}", "updated": "2026-12-27T10:00:00.000+0800",
                                   "status": {"name": status, "statusCategory": {"key": category}},
                                   "assignee": {"accountId": assignee} if assignee else None}}


class JiraCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = mock.patch.dict(os.environ, {"HALBARAD_JIRA_FIXTURE_DIR": self.tmp.name, "HOME": self.tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.answers(myself={"accountId": ME})

    def answers(self, **files):
        for name, held in files.items():
            (Path(self.tmp.name) / f"{name.replace('__', '-')}.json").write_text(json.dumps(held), encoding="utf-8")


class OpenTest(JiraCase):
    def test_each_ticket_carries_its_status_and_whether_it_is_begun(self):
        self.answers(search={"issues": [issue("AB-1"), issue("AB-2", "new", status="To Do"), issue("AB-3", "undefined")]})
        expected = [("jira:AB-1", "In Progress", "begun", "open", "about AB-1"), ("jira:AB-2", "To Do", "not begun", "open", "about AB-2"),
                    ("jira:AB-3", "In Progress", "begun", "open", "about AB-3")]
        self.assertEqual(expected, [(t.ref, t.status, t.stage, t.state, t.title) for t in ulmo_jira.open_tickets().tickets])

    def test_a_due_date_is_carried_and_none_is_empty(self):
        dated = issue("AB-1")
        dated["fields"]["duedate"] = "2027-01-05"
        self.answers(search={"issues": [dated, issue("AB-2")]})
        self.assertEqual(["2027-01-05", ""], [t.due for t in ulmo_jira.open_tickets().tickets])

    def dated(self, **fields):
        held = issue("AB-1")
        held["fields"].update(fields)
        self.answers(search={"issues": [held]})
        return ulmo_jira.open_tickets().tickets[0]

    def test_the_release_is_the_earliest_still_to_come_out(self):
        versions = [{"releaseDate": "2027-01-02", "released": True}, {"releaseDate": "2027-01-03", "released": False, "archived": True},
                    {"name": "no date", "released": False}, {"releaseDate": "2027-02-20", "released": False},
                    {"releaseDate": "2027-01-20", "released": False}]
        self.assertEqual("2027-01-20", self.dated(fixVersions=versions).release)
        self.assertEqual("", self.dated(fixVersions=versions[:3]).release)

    def test_a_due_date_of_its_own_leaves_the_release_out(self):
        ticket = self.dated(duedate="2027-03-01", fixVersions=[{"releaseDate": "2027-01-20", "released": False}])
        self.assertEqual(("2027-03-01", ""), (ticket.due, ticket.release))

    def test_only_the_running_sprint_tells_its_end(self):
        self.answers(field=[{"id": "duedate"}, {"id": "customfield_7", "schema": {"custom": "com.pyxis.greenhopper.jira:gh-sprint"}}])
        sprints = [{"state": "closed", "endDate": "2026-12-20T12:00:00.000Z"}, {"state": "active", "endDate": "2027-01-09T12:00:00.000Z"},
                   {"state": "future", "endDate": "2027-01-23T12:00:00.000Z"}, {"state": "future"}]
        self.assertEqual("2027-01-09", self.dated(customfield_7=sprints).sprint)
        self.assertEqual(["", ""], [self.dated(customfield_7=held).sprint for held in (None, sprints[2:])])

    def test_a_sprint_that_cannot_be_read_costs_only_the_sprint(self):
        self.answers(field=[{"id": "customfield_7", "schema": {"custom": "com.pyxis.greenhopper.jira:gh-sprint"}}])
        for held in ([{"state": "active", "endDate": "soon"}], ["Sprint[state=ACTIVE,endDate=2027-01-09]"]):
            ticket = self.dated(duedate="2027-03-01", customfield_7=held)
            self.assertEqual(("2027-03-01", ""), (ticket.due, ticket.sprint))

    @unittest.skipUnless(hasattr(time, "tzset"), "a test cannot set the time zone here")
    def test_a_sprint_ends_on_the_day_of_this_machines_clock(self):
        self.answers(field=[{"id": "customfield_7", "schema": {"custom": "com.pyxis.greenhopper.jira:gh-sprint"}}])
        with mock.patch.dict(os.environ, {"TZ": "Asia/Taipei"}):
            self.assertEqual("2027-01-10", self.dated(customfield_7=[{"state": "active", "endDate": "2027-01-09T16:00:00.000Z"}]).sprint)

    def test_with_no_answer_on_the_sprint_field_the_rest_stands_and_the_sprint_is_unknown(self):
        ticket = self.dated(duedate="2027-03-01", customfield_7=[{"state": "active", "endDate": "2027-01-09T12:00:00.000Z"}])
        self.assertEqual(("2027-03-01", None), (ticket.due, ticket.sprint))

    def test_a_site_with_no_sprint_field_has_no_sprint(self):
        self.answers(field=[{"id": "customfield_7", "schema": {"custom": "other"}}])
        self.assertEqual("", self.dated().sprint)

    def test_a_failure_is_unread_with_its_reason(self):
        (Path(self.tmp.name) / "fail").write_text("HTTP 401", encoding="utf-8")
        self.assertEqual(ulmo_jira.Found(unread="HTTP 401"), ulmo_jira.open_tickets())

    def test_a_machine_with_no_login_is_absent_not_unread(self):
        bare = {k: v for k, v in os.environ.items() if not k.startswith(("JIRA_", "HALBARAD_"))}
        with mock.patch.dict(os.environ, {**bare, "BW_SERVE_URL": "http://localhost:1"}, clear=True):
            found = ulmo_jira.open_tickets()
        self.assertEqual(("", True), (found.unread, "not configured" in found.absent))

    def test_an_answer_that_is_not_json_is_unread(self):
        broken = Path(self.tmp.name) / "broken.sh"
        broken.write_text("echo oops >&2\n", encoding="utf-8")
        with mock.patch.object(ulmo_jira, "SCRIPT", broken):
            self.assertEqual("unexpected answer (oops)", ulmo_jira.open_tickets().unread)


class StandingTest(JiraCase):
    def test_a_ticket_is_ended_away_or_open(self):
        self.answers(issue__AB__1=issue("AB-1", "done"), issue__AB__2=issue("AB-2", assignee="ann"),
                     issue__AB__3=issue("AB-3", assignee=None), issue__AB__4=issue("AB-4"), issue__AB__5=issue("AB-5", "done", "ann"))
        refs = [f"jira:AB-{n}" for n in range(1, 6)]
        standing, unread = ulmo_jira.standing(refs)
        self.assertEqual((["ended", "away", "away", "open", "ended"], []), ([standing[r].state for r in refs], unread))

    def test_a_ticket_moved_to_another_project_answers_to_its_old_key(self):
        self.answers(issue__AB__1=issue("CD-9"))
        self.assertEqual(["jira:AB-1"], list(ulmo_jira.standing(["jira:AB-1"])[0]))

    def test_one_that_does_not_answer_is_named_and_the_rest_stand(self):
        self.answers(issue__AB__1=issue("AB-1"))
        standing, unread = ulmo_jira.standing(["jira:AB-1", "jira:AB-2"])
        self.assertEqual((["jira:AB-1"], ["jira:AB-2"]), (list(standing), unread))

    def test_with_jira_down_none_answers(self):
        (Path(self.tmp.name) / "fail").write_text("timeout", encoding="utf-8")
        self.assertEqual(({}, ["jira:AB-1"]), ulmo_jira.standing(["jira:AB-1"]))

    def test_with_nothing_to_ask_nothing_is_run(self):
        with mock.patch.object(ulmo_jira.subprocess, "run", side_effect=AssertionError):
            self.assertEqual(({}, []), ulmo_jira.standing([]))


class NameTest(unittest.TestCase):
    def test_a_key_is_found_whole_in_a_branch_or_title(self):
        ticket = ulmo_jira.Ticket("jira:AB-12", "open", "", "", None, "")
        expected = {"feature/ab-12-login": True, "fix_AB-12": True, "[AB-12] title": True, "AB-123": False, "CAB-12": False, "": False}
        self.assertEqual(expected, {text: ticket.named_in(text) for text in expected})


if __name__ == "__main__":
    unittest.main()
