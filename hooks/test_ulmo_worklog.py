#!/usr/bin/env python3
"""Tests for ulmo_worklog.py — parsing, joining and trimming the worklog."""

import os
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import ulmo_worklog as worklog

EVERYTHING = {"work", "personal", "unsorted"}
NOW = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)
DAY = timedelta(days=1)


def filed(at, body, author="abcd1234"):
    return f"## {at:%Y-%m-%dT%H:%M:%SZ} — {author}\n\n{body}\n\n"


def entry(age_days, body, author="abcd1234"):
    return worklog.parse(filed(NOW - age_days * DAY, body, author))[0]


class ParseTest(unittest.TestCase):
    def test_the_header_gives_category_and_project(self):
        expected = [("work", "alpha", "Did a thing."), ("personal", "beta", "Did another.")]
        text = filed(NOW, "[work] alpha\nDid a thing.") + filed(NOW, "[personal] beta — Did another.")
        actual = [(e.category, e.project, e.body) for e in worklog.parse(text)]
        self.assertEqual(expected, actual)

    def test_an_entry_with_no_header_is_unsorted(self):
        expected = ("unsorted", "", "Bumped a height.")
        e = entry(0, "Bumped a height.")
        self.assertEqual(expected, (e.category, e.project, e.body))

    def test_an_empty_file_holds_no_entries(self):
        self.assertEqual([], worklog.parse(""))


class RepoTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.pointer = self.root / "worklog-repo.md"

    def test_a_missing_or_blank_pointer_is_unset(self):
        for text in (None, "\n"):
            if text is not None:
                self.pointer.write_text(text, encoding="utf-8")
            with self.assertRaisesRegex(worklog.WorklogMissing, "^unset$"):
                worklog.repo_at(self.pointer)

    def test_a_folder_without_logs_is_named(self):
        self.pointer.write_text(str(self.root), encoding="utf-8")
        with self.assertRaisesRegex(worklog.WorklogMissing, "no logs/ folder"):
            worklog.repo_at(self.pointer)


class RemoteTest(RepoTest):
    def git(self, repo, *args):
        env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x", "GIT_COMMITTER_NAME": "t",
               "GIT_COMMITTER_EMAIL": "t@x"}
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, env=env)

    def test_the_local_and_the_pushed_copies_are_both_read(self):
        origin, clone = self.root / "origin", self.root / "clone"
        (origin / "logs").mkdir(parents=True)
        self.git(self.root, "init", "-q", "-b", "master", str(origin))
        shared, theirs = filed(NOW, "[work] a\nshared"), filed(NOW - DAY, "[work] a\ntheirs")
        (origin / "logs" / "2026-12-28.md").write_text(shared, encoding="utf-8")
        self.git(origin, "add", "-A")
        self.git(origin, "commit", "-qm", "one")
        self.git(self.root, "clone", "-q", str(origin), str(clone))
        (origin / "logs" / "2026-12-27.md").write_text(theirs, encoding="utf-8")
        self.git(origin, "add", "-A")
        self.git(origin, "commit", "-qm", "two")
        mine = filed(NOW - 2 * DAY, "[work] a\nmine")
        (clone / "logs" / "2026-12-26.md").write_text(mine, encoding="utf-8")

        self.assertTrue(worklog.fetched(clone))
        local, remote = worklog.local_entries(clone), worklog.remote_entries(clone)
        expected = ["mine", "theirs", "shared"]
        self.assertEqual(expected, [e.body for e in worklog.joined(local, remote)])
        self.assertEqual((1, NOW - 2 * DAY), worklog.unsent(local, remote, self.root / "none", EVERYTHING, NOW))

    def test_a_repo_with_no_upstream_reads_as_none(self):
        self.git(self.root, "init", "-q", str(self.root / "alone"))
        self.assertIsNone(worklog.remote_entries(self.root / "alone"))
        self.assertFalse(worklog.fetched(self.root / "alone"))


class PromptTest(RepoTest):
    def test_git_never_stops_to_ask_for_a_password(self):
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        with mock.patch.dict(os.environ, {"GIT_TERMINAL_PROMPT": "1"}):
            told = worklog._git(self.root, "-c", "alias.told=!echo $GIT_TERMINAL_PROMPT", "told").strip()
        self.assertEqual("0", told)


class UnsentTest(RepoTest):
    def test_a_record_still_in_the_mailbox_counts_once_a_day_old(self):
        inbox = self.root / "worklog-inbox"
        inbox.mkdir()
        old, new = inbox / "old.md", inbox / "new.md"
        for f, age in ((old, 3 * DAY), (new, DAY / 2)):
            f.write_text("x", encoding="utf-8")
            stamp = (NOW - age).timestamp()
            os.utime(f, (stamp, stamp))
        self.assertEqual((1, NOW - 3 * DAY), worklog.unsent([], [], self.root, EVERYTHING, NOW))

    def test_late_records_of_another_category_are_not_counted(self):
        inbox = self.root / "worklog-inbox"
        inbox.mkdir()
        (inbox / "mine.md").write_text("[personal] boat\nx", encoding="utf-8")
        stamp = (NOW - 3 * DAY).timestamp()
        os.utime(inbox / "mine.md", (stamp, stamp))
        self.assertEqual((0, None), worklog.unsent([entry(5, "[personal] b\nx")], [], self.root, {"work"}, NOW))

    def test_an_unread_remote_does_not_make_every_entry_late(self):
        self.assertEqual((0, None), worklog.unsent([entry(5, "[work] a\nx")], None, self.root, EVERYTHING, NOW))


class RecentTest(unittest.TestCase):
    def test_an_entry_is_recent_for_fourteen_days(self):
        inside, outside = entry(13.9, "[work] a\nDone.", "in"), entry(14.1, "[work] a\nDone.", "out")
        self.assertEqual([inside], worklog.recent([outside, inside], NOW))

    def test_a_quiet_project_keeps_only_its_last_open_entries(self):
        entries = [
            entry(60, "[work] quiet\nStill pending: one."),
            entry(50, "[work] quiet\nAll done."),
            entry(45, "[work] quiet\nStill pending: two."),
            entry(40, "[work] quiet\nAlso done."),
            entry(1, "[work] busy\nDone."),
        ]
        expected = ["Still pending: two.", "Done."]
        self.assertEqual(expected, [e.body for e in worklog.recent(entries, NOW)])

    def test_out_of_scope_entries_are_dropped(self):
        entries = [entry(1, "[work] a\nx"), entry(1, "[personal] b\ny"), entry(1, "z")]
        self.assertEqual(["y"], [e.body for e in worklog.in_scope(entries, {"personal"})])


class ExcerptsTest(unittest.TestCase):
    def test_only_the_latest_of_a_ticket_is_whole(self):
        entries = [
            entry(3, "[work] a\nABC-1: began. Not pushed. Tests pass.", "one"),
            entry(2, "[work] a\nABC-1: tidied. Tests pass.", "two"),
            entry(1, "[work] a\nABC-1: merged.", "three"),
        ]
        expected = [("ABC-1: began. Not pushed.", True), ("ABC-1: merged.", False)]
        self.assertEqual(expected, [(x["text"], x["cut"]) for x in worklog.excerpts(entries)])

    def test_a_long_latest_entry_keeps_its_edges_and_open_sentences(self):
        middle = " ".join(f"Filler number {n} says little." for n in range(40))
        text = f"First. Second. {middle} Still waiting on review. {middle} Last."
        actual = worklog.excerpts([entry(1, f"[work] a\n{text}")])[0]
        self.assertEqual("First. Second. Still waiting on review. Last.", actual["text"])
        self.assertTrue(actual["cut"])

    def test_the_entry_that_closes_a_matter_is_kept(self):
        words = ["Fixed login. Not pushed.", "Checked the build. Pushed and merged the login fix.", "One.", "Two.", "Three."]
        entries = [entry(9 - n, f"[work] a\n{w}", f"s{n}") for n, w in enumerate(words)]
        self.assertEqual(words, [x["text"] for x in worklog.excerpts(entries)])

    def test_chinese_closing_words_are_seen(self):
        words = ["登入修正尚未合併。", "登入修正已合併。", "報表已部署。", "設定已提交並完成。", "一。", "二。", "三。"]
        entries = [entry(9 - n, f"[work] a\n{w}", f"s{n}") for n, w in enumerate(words)]
        self.assertEqual(words, [x["text"] for x in worklog.excerpts(entries)])

    def test_a_standard_name_is_not_a_ticket(self):
        entries = [entry(2, "[work] a\nReads UTF-8 now."), entry(1, "[work] b\nWrites UTF-8 now.")]
        self.assertEqual(2, len(worklog.excerpts(entries)))

    def test_chinese_open_words_are_seen(self):
        entries = [entry(5 - n, f"[personal] b\n第{n}件做好了。尚未提交。") for n in range(4)]
        self.assertEqual("第0件做好了。 尚未提交。", worklog.excerpts(entries)[0]["text"])


class ProjectCategoryTest(unittest.TestCase):
    def test_a_project_is_sorted_only_when_four_in_five_agree(self):
        entries = [entry(1, "[work] Alpha\nx")] * 4 + [entry(1, "[personal] alpha\nx")]
        entries += [entry(1, "[work] beta\nx"), entry(1, "[personal] beta\nx")]
        self.assertEqual({"alpha": "work"}, worklog.project_categories(entries))


if __name__ == "__main__":
    unittest.main()
