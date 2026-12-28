#!/usr/bin/env python3
"""Tests for ulmo_teams.py — what a reading of Teams must hold, and what a message names."""

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import ulmo_teams

NOW = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)
CHAT = "teams:///chats/19:abc@thread.v2/messages/1"


def row(**changes):
    return {"uri": CHAT, "from": "Ann", "where": "Care", "at": "2026-12-28T10:00:00Z", "text": "hi", "named": "mention", "answer": "none", **changes}


def message(**changes):
    return ulmo_teams.messages_of({"messages": [row(**changes)]})[0]


class CheckedTest(unittest.TestCase):
    def problems(self, reading):
        with self.assertRaises(ulmo_teams.BadReading) as caught:
            ulmo_teams.checked(reading)
        return caught.exception.problems

    def test_a_chat_and_a_channel_message_are_taken(self):
        channel = "teams:///teams/g/channels/19:x@thread.tacv2/messages/1/replies/2"
        reading = {"messages": [row(), row(uri=channel)]}
        self.assertEqual({**reading, "gone": [], "cut": False}, ulmo_teams.checked(reading))

    def test_every_fault_of_a_row_is_told(self):
        expected = ["message 1: `uri` is not a Teams message", "message 1: `named` must be one of mention, name",
                    "message 1: `answer` must be one of none, later, reply, reaction",
                    "message 1: `at` must be a time with its zone, as in 2026-12-28T05:29:11Z"]
        self.assertEqual(expected, self.problems({"messages": [row(uri="https://x", named="all", answer="yes", at="2026-12-28T10:00:00")]}))
        self.assertEqual([expected[3]], self.problems({"messages": [row(at="yesterdayZ")]}))

    def test_gone_holds_uris_alone(self):
        self.assertEqual([CHAT], ulmo_teams.checked({"messages": [], "gone": [CHAT]})["gone"])
        self.assertEqual([["`gone` must be a list of message uris"]] * 3, [self.problems({"messages": [], "gone": g}) for g in ("x", ["x"], [1])])

    def test_a_row_lacking_a_field_names_it(self):
        self.assertEqual(["message 1: needs from, text"], self.problems({"messages": [{**row(text=" "), "from": 3}]}))
        self.assertEqual(1, len(self.problems({"messages": ["x"]})))

    def test_a_reading_without_messages_must_say_why(self):
        self.assertEqual(1, len(self.problems({})))
        self.assertEqual({"absent": "no connector"}, ulmo_teams.checked({"absent": "no connector", "messages": []}))


class MessageTest(unittest.TestCase):
    def test_the_label_is_short_and_says_when_it_is_a_guess(self):
        self.assertEqual("Ann · " + "x" * 29 + "…（可能是在叫你）", message(where="x" * 31, named="name").label)

    def test_a_link_is_known_as_the_pull_request_it_opens(self):
        text = "see https://github.com/Acme/ledger/pull/7/files and https://git.example.invalid/g/sub/p/-/merge_requests/12#note"
        expected = {"pr:github.com/acme/ledger#7": True, "mr:git.example.invalid/g/sub/p!12": True, "pr:github.com/acme/ledger#77": False}
        self.assertEqual(expected, {ref: message(text=text).links_to(ref) for ref in expected})

    def test_a_long_fraction_of_a_second_is_dropped(self):
        self.assertEqual(NOW, message(at="2026-12-28T20:00:00.1234567+08:00").at)

    def test_a_long_text_is_matched_whole(self):
        self.assertTrue(message(text="x" * 400 + " https://github.com/a/b/pull/7").links_to("pr:github.com/a/b#7"))

    def test_one_met_twice_is_one_message(self):
        self.assertEqual(1, len(ulmo_teams.messages_of({"messages": [row(), row()]})))


class LastReadingTest(unittest.TestCase):
    def read(self, held, age=timedelta(0)):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "t.json"
            path.write_text(json.dumps({"at": f"{NOW - age:%Y-%m-%dT%H:%M:%SZ}", "missed": 0, **held}), encoding="utf-8")
            return ulmo_teams.last_reading(path, NOW)

    def test_one_within_the_hour_is_used_and_an_older_one_is_not(self):
        held = {"messages": [row()], "cut": False}
        self.assertEqual([1, 0], [len(self.read(held, timedelta(minutes=m)).messages) for m in (59, 61)])
        self.assertEqual("一小時內沒有讀過", self.read(held, timedelta(minutes=61)).absent)

    def test_a_failed_reading_keeps_its_reason(self):
        self.assertEqual(ulmo_teams.Found(unread="denied"), self.read({"unread": "denied"}))


if __name__ == "__main__":
    unittest.main()
