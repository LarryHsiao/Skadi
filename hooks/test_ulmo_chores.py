#!/usr/bin/env python3
"""Tests for ulmo_chores.py — what the chores file may hold, and when a chore is due."""

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import ulmo_chores
from ulmo_worklog import Entry

NOW = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)
DAY = timedelta(days=1)


def entry(text, category="personal", days=0):
    return Entry(NOW - days * DAY, "aa", category, "boat", text)


def chore(**changes):
    return ulmo_chores.Chore(**{"name": "a", "how": "b", "category": "personal", **changes})


def told(*chores, has_worklog=True):
    return ulmo_chores.sorted_out(chores, [], has_worklog, NOW)


class FileTest(unittest.TestCase):
    def own(self, text, *entries, encoding="utf-8"):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "chores.md"
            path.write_text(text, encoding=encoding)
            return ulmo_chores.own(path, entries)

    def test_both_kinds_of_line_are_read(self):
        chores, bad = self.own("# mine\n\n換漆 | 90 天 | 買漆 | paint | 自己的\n網域 | 2027-03-01 | 續約 | 工作\n")
        expected = [("換漆", "買漆", "personal", 90, "", "paint"), ("網域", "續約", "work", 0, "2027-03-01", "")]
        self.assertEqual((expected, []), ([(c.name, c.how, c.category, c.every, c.due, c.words) for c in chores], bad))

    def test_a_mark_at_the_start_and_wide_bars_are_no_trouble(self):
        chores, bad = self.own("換漆｜90天｜買漆｜paint｜自己的\n", encoding="utf-8-sig")
        self.assertEqual((["換漆"], []), ([c.name for c in chores], bad))

    def test_an_unusable_line_is_told_by_its_number_and_the_rest_stand(self):
        lines = ["a | 90 天 | b | c | 自己的", "a | 5 天 | twice | c | 自己的", "清快取 | 5 天 | b | c | 自己的", "d | 五月 | b | 自己的",
                 "e | 2027-02-30 | b | 自己的", "f | 0 天 | b | c | 自己的", "g | 5 天 | b | 自己的", "h | 5 天 | b | | 自己的",
                 "i | 5 天 | b | c | mine", "j | 2027-03-01 | b | c | 自己的", "只有名稱", "k" * 41 + " | 5 天 | b | c | 自己的",
                 "l | 5 天 | " + "b" * 101 + " | c | 自己的", "m | 5 天 | b | c | 工作"]
        chores, bad = self.own("\n".join(lines))
        self.assertEqual((["a", "m"], list(range(2, 14))), ([c.name for c in chores], bad))

    def test_with_no_file_there_are_none(self):
        self.assertEqual(([], []), ulmo_chores.own(Path("no-such-folder") / "chores.md", []))

    def test_the_last_time_is_the_latest_entry_of_its_category_that_holds_the_words(self):
        entries = [entry("Paint done", days=9), entry("paint again", days=4), entry("PAINT", "work", days=1), entry("other", days=0)]
        chores, _ = self.own("換漆 | 90 天 | 買漆 | paint | 自己的\n", *entries)
        self.assertEqual(NOW - 4 * DAY, chores[0].last)


class KeptTest(unittest.TestCase):
    def test_the_records_of_preflight_are_read_and_a_broken_one_is_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "cleanup-dev-last-run").write_text(f"{int(NOW.timestamp())}\n", encoding="utf-8")
            (Path(tmp) / "nazgul-checks-last-review").write_text("soon", encoding="utf-8")
            expected = [("清快取", NOW), ("檢視審查規則", None)]
            self.assertEqual(expected, [(c.name, c.last) for c in ulmo_chores.kept(Path(tmp), "personal")])


class DueTest(unittest.TestCase):
    def test_it_is_due_on_the_day_and_not_before(self):
        self.assertEqual([1, 0], [len(told(chore(every=30, last=NOW - days * DAY))["due"]) for days in (30, 29)])
        self.assertIn("還沒到期", told(chore(every=30, last=NOW - 29 * DAY))["rested"]["chore:a"])

    def test_a_due_one_tells_how_long_and_since_when(self):
        row = told(chore(every=30, last=NOW - 34 * DAY))["due"][0]
        expected = ("距上次 34 天，每 30 天一次", "距上次 34 天", "2026-12-24T12:00:00Z", "")
        self.assertEqual(expected, (row["why"], row["status"], row["at"], row["due"]))

    def test_one_with_no_record_is_shown_and_says_which_way(self):
        cases = [(chore(every=30, words="x"), True), (chore(every=30, words="x"), False), (chore(every=30), False)]
        expected = [("沒有紀錄", ""), ("查不到上次", ""), ("沒有紀錄", "")]
        self.assertEqual(expected, [(r["status"], r["at"]) for c, has in cases for r in told(c, has_worklog=has)["due"]])

    def test_one_with_a_date_is_shown_from_thirty_days_before(self):
        today = NOW.astimezone().date()
        dues = [f"{today + timedelta(days=n)}" for n in (31, 30, -5)]
        shown = told(*(chore(name=due, due=due) for due in dues))
        self.assertEqual((dues[1:], {f"chore:{dues[0]}": f"到期日是 {dues[0]}"}), ([r["due"] for r in shown["due"]], shown["rested"]))

    def test_an_unusable_line_makes_the_whole_unsure(self):
        self.assertEqual([True, False], [ulmo_chores.sorted_out([], bad, True, NOW)["unsure"] for bad in ([3], [])])


if __name__ == "__main__":
    unittest.main()
