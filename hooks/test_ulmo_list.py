#!/usr/bin/env python3
"""Tests for ulmo_list.py — what a draft must hold, and what the board's files then hold."""

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import ulmo_list
from ulmo_jira import Ticket
from ulmo_pulls import Pull

NOW = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)
DAY = timedelta(days=1)
GATHER = "2026-12-28T12:00:00Z"
ALL = {"work", "personal", "unsorted"}


def proof(ref, category="personal", age_days=2, moving=False, must=False):
    at = ulmo_list.stamp(NOW - age_days * DAY)
    return {"ref": ref, "category": category, "at": at, "moving": moving, "must": must}


def item(**changes):
    return {"title": "t", "why": "w", "next": "n", "group": "half", "size": "小", "ball": "你", **changes}


def gathered(evidence, **changes):
    return {"scope": "all", "at": GATHER, "notes": [], "evidence": evidence, "stale": [], "merged": {}, "pulls": {"at": GATHER, "unread": []}, "tickets": {"at": GATHER, "unread": []}, "teams": {"at": GATHER, "unread": []}, "chores": chores(), "standing": {}, **changes}


def chores(*due, rested=None, unsure=False):
    return {"due": list(due), "rested": rested or {}, "unsure": unsure}


def chore(name="清快取", category="personal", **changes):
    return {"ref": f"chore:{name}", "category": category, "title": name, "why": "距上次 34 天，每 30 天一次", "next": "/cleanup-dev",
            "at": ulmo_list.stamp(NOW - 4 * DAY), "status": "距上次 34 天", "due": "", **changes}


def day(days):
    return f"{NOW.astimezone().date() + timedelta(days=days)}"


class ListCase(unittest.TestCase):
    def setUp(self):
        self.channels = {"work": {"items": [], "done": []}, "personal": {"items": [], "done": []}}
        self.number = 1

    def run_once(self, items, evidence, done=(), now=NOW, categories=ALL, **changes):
        """One whole run, its files kept for the next."""
        draft = {"gather": GATHER, "items": items, "done": list(done)}
        channels = {n: c for n, c in self.channels.items() if n in ulmo_list.files_for(categories)}
        filed, summary, self.number = ulmo_list.built(
            draft, gathered(evidence, **changes), channels, categories, self.number, now)
        self.channels.update(filed)
        return summary

    def refusal(self, items, evidence, done=()):
        with self.assertRaises(ulmo_list.Refused) as caught:
            self.run_once(items, evidence, done)
        return caught.exception.problems

    def items(self, name="personal"):
        return self.channels[name]["items"]


class NumberTest(ListCase):
    def test_a_number_stays_with_its_matter_over_three_runs(self):
        self.run_once([item(title="a", refs=["g1"]), item(title="b", refs=["w1"])],
                      {"g1": proof("git:r#a"), "w1": proof("worklog:b")})
        self.run_once([item(number=2, title="b"), item(title="a again", refs=["g1"])], {"g1": proof("git:r#a")})
        self.run_once([item(number=1, title="a"), item(title="c", refs=["w1"])], {"w1": proof("worklog:c")},
                      done=[{"number": 2, "why": "收尾了"}])
        expected = {1: "a", 3: "c"}
        self.assertEqual(expected, {i["number"]: i["title"] for i in self.items()})

    def test_sources_gather_and_the_latest_time_wins(self):
        self.run_once([item(refs=["w1"])], {"w1": proof("worklog:old", age_days=9)})
        self.run_once([item(number=1, refs=["w1"])], {"w1": proof("worklog:new", age_days=1)})
        expected = (["worklog:new", "worklog:old"], ulmo_list.stamp(NOW - DAY))
        self.assertEqual(expected, (self.items()[0]["refs"], self.items()[0]["at"]))


def pull(ref, state, branch=""):
    return Pull(ref, state, NOW, "t", "ann", "h/r", branch)


def ticket(ref, state):
    return Ticket(ref, state, "s", "begun", NOW, "t")


class SettledTest(ListCase):
    def settled(self, refs, *pulls, unread=(), now=NOW):
        self.run_once([item(refs=list(refs))], {short: proof(ref) for short, ref in refs.items()})
        return ulmo_list.settled(self.channels["personal"], {p.ref: p for p in pulls}, list(unread), now)

    def test_a_matter_whose_pull_request_ended_is_done_and_says_how(self):
        for states, expected in ((("merged",), "PR 已合併"), (("closed",), "PR 已關閉，沒合併"),
                                 (("merged", "closed"), "PR 已合併，部分直接關閉")):
            self.setUp()
            pulls = [pull(f"pr:h/r#{n}", state, "git:h/r#a") for n, state in enumerate(states)]
            channel = self.settled({"g1": "git:h/r#a", **{f"p{n}": p.ref for n, p in enumerate(pulls)}}, *pulls)
            self.assertEqual(([], [(1, expected)]), (channel["items"], [(d["number"], d["why"]) for d in channel["done"]]))

    def test_one_open_or_unanswered_pull_request_keeps_the_item_as_it_was(self):
        for second in ([pull("pr:h/r#2", "open")], []):
            self.setUp()
            channel = self.settled({"p1": "pr:h/r#1", "p2": "pr:h/r#2"}, pull("pr:h/r#1", "merged"), *second)
            self.assertEqual(self.items(), channel["items"])

    def test_a_branch_of_another_name_keeps_the_item_marked(self):
        channel = self.settled({"g1": "git:h/r#other", "p1": "pr:h/r#1"}, pull("pr:h/r#1", "merged", "git:h/r#a"))
        self.assertEqual(([True], []), ([i["maybe_done"] for i in channel["items"]], channel["done"]))

    def test_a_ticket_ends_its_item_and_says_how(self):
        for states, expected in ((("ended",), "Jira 單已結案"), (("away",), "Jira 單已不在你名下"),
                                 (("ended", "away"), "Jira 單已結案，部分已不在你名下")):
            self.setUp()
            tickets = [ticket(f"jira:A-{n}", state) for n, state in enumerate(states)]
            channel = self.settled({f"j{n}": t.ref for n, t in enumerate(tickets)}, *tickets)
            self.assertEqual(([], [expected]), (channel["items"], [d["why"] for d in channel["done"]]))

    def test_a_ticket_and_its_pull_request_close_together_only(self):
        done = [{"number": 1, "why": "PR 已合併，Jira 單已結案"}]
        cases = {("merged", "ended"): ([], done), ("merged", "open"): ([True], []), ("open", "ended"): ([True], []), ("open", "open"): ([False], [])}
        for (pull_state, ticket_state), expected in cases.items():
            self.setUp()
            channel = self.settled({"p1": "pr:h/r#1", "j1": "jira:A-1"}, pull("pr:h/r#1", pull_state), ticket("jira:A-1", ticket_state))
            told = [{"number": d["number"], "why": d["why"]} for d in channel["done"]]
            self.assertEqual(expected, ([i["maybe_done"] for i in channel["items"]], told))

    def test_a_ticket_that_does_not_answer_keeps_its_item_marked(self):
        channel = self.settled({"p1": "pr:h/r#1", "j1": "jira:A-1"}, pull("pr:h/r#1", "merged"), unread=["jira:A-1"], now=NOW + DAY)
        later = ulmo_list.stamp(NOW + DAY)
        self.assertEqual(([True], {"at": later, "unread": []}), ([i["maybe_done"] for i in channel["items"]], channel["pulls"]))
        self.assertEqual(["A-1"], channel["tickets"]["unread"])

    def test_a_status_is_kept_as_filed_until_jira_tells_another(self):
        self.run_once([item(refs=["j1"])], {"j1": {**proof("jira:A-1"), "status": "To Do"}})
        self.run_once([item(number=1)], {})
        self.assertEqual({"jira:A-1": "To Do"}, self.items()[0]["statuses"])
        channel = ulmo_list.settled(self.channels["personal"], {"jira:A-1": ticket("jira:A-1", "open")}, [], NOW)
        self.assertEqual({"jira:A-1": "s"}, channel["items"][0]["statuses"])

    def test_a_list_with_no_ticket_says_nothing_of_jira(self):
        self.assertEqual({"at": "", "unread": []}, self.settled({"p1": "pr:h/r#1"}, pull("pr:h/r#1", "open"))["tickets"])

    def test_an_item_with_no_pull_request_is_left_alone(self):
        self.assertEqual(1, len(self.settled({"g1": "git:h/r#a"})["items"]))

    def test_the_time_moves_only_when_all_answered(self):
        later = NOW + DAY
        self.assertEqual({"at": ulmo_list.stamp(later), "unread": []}, self.settled({"p1": "pr:h/r#1"}, now=later)["pulls"])
        self.assertEqual({"at": GATHER, "unread": ["h/r#1"]}, self.settled({"p1": "pr:h/r#1"}, unread=["pr:h/r#1"], now=later)["pulls"])

    def test_a_draft_written_before_the_close_still_stands(self):
        """The timer may close an item while the model is writing: its number and branch are spoken for."""
        self.channels["personal"] = self.settled({"g1": "git:h/r#a", "p1": "pr:h/r#1"}, pull("pr:h/r#1", "merged", "git:h/r#a"))
        evidence = {"g1": proof("git:h/r#a", must=True), "p1": proof("pr:h/r#1", must=True), "w1": proof("worklog:b")}
        self.run_once([item(number=1, refs=["g1", "p1"]), item(title="new", refs=["w1"])], evidence)
        self.assertEqual(([2], [1]), ([i["number"] for i in self.items()], [d["number"] for d in self.channels["personal"]["done"]]))

    def test_new_work_added_to_an_item_the_timer_closed_becomes_its_own_item(self):
        self.channels["personal"] = self.settled({"p1": "pr:h/r#1"}, pull("pr:h/r#1", "merged"))
        evidence = {"p1": proof("pr:h/r#1", must=True), "g2": proof("git:h/r#new", must=True)}
        self.run_once([item(number=1, refs=["p1", "g2"])], evidence)
        self.assertEqual([(2, ["git:h/r#new"])], [(i["number"], i["refs"]) for i in self.items()])

    def test_the_page_is_told_to_redraw_and_the_time_of_sorting_stays(self):
        later = NOW + DAY
        channel = self.settled({"p1": "pr:h/r#1"}, pull("pr:h/r#1", "merged"), now=later)
        self.assertEqual((ulmo_list.stamp(NOW), ulmo_list.stamp(later)), (channel["updated"], channel["refreshed"]))

    def test_a_number_closed_before_the_gather_is_refused(self):
        self.channels["personal"] = self.settled({"p1": "pr:h/r#1"}, pull("pr:h/r#1", "merged"), now=NOW - DAY)
        self.assertIn("number 1 is not on the open list", self.refusal([item(number=1)], {})[0])

    def test_an_item_without_its_number_is_known_by_its_pull_request(self):
        self.settled({"p1": "pr:h/r#1"})
        self.run_once([item(title="again", refs=["p1"])], {"p1": proof("pr:h/r#1")})
        self.assertEqual([(1, "again")], [(i["number"], i["title"]) for i in self.items()])

    def test_a_gather_that_went_unread_keeps_the_last_time(self):
        self.run_once([], {})
        self.run_once([], {}, pulls={"at": "", "unread": ["GitHub"]})
        self.assertEqual({"at": GATHER, "unread": ["GitHub"]}, self.channels["personal"]["pulls"])


class OneMatterTest(ListCase):
    EVIDENCE = {"g1": proof("git:h/r#a-1", "work", must=True), "j1": {**proof("jira:A-1", "work", must=True), "with": ["g1"]}}

    def test_a_ticket_and_its_branch_in_two_items_are_refused(self):
        self.assertEqual(["j1 and g1 are one matter (jira:A-1): put them in one item"],
                         self.refusal([item(refs=["g1"]), item(refs=["j1"])], self.EVIDENCE))

    def test_a_branch_whose_item_the_timer_closed_is_not_asked_for(self):
        at = ulmo_list.stamp(NOW)
        self.channels["work"]["done"] = [{"number": 1, "category": "work", "title": "t", "refs": ["git:h/r#a-1"], "why": "w", "at": at}]
        self.run_once([item(number=1, refs=["g1", "j1"])], self.EVIDENCE)
        self.assertEqual([["jira:A-1"]], [i["refs"] for i in self.items("work")])

    def test_an_item_without_its_number_is_known_by_its_ticket(self):
        evidence = {"j1": proof("jira:A-1", "work")}
        self.run_once([item(refs=["j1"])], evidence)
        self.run_once([item(title="again", refs=["j1"])], evidence)
        self.assertEqual([(1, "again")], [(i["number"], i["title"]) for i in self.items("work")])

    def test_ones_own_list_never_speaks_of_jira(self):
        self.run_once([], {}, tickets={"at": GATHER, "unread": ["全部"]})
        self.assertEqual((["全部"], {"at": "", "unread": []}), (self.channels["work"]["tickets"]["unread"], self.channels["personal"]["tickets"]))


MSG, OTHER = "teams:///chats/c/messages/1", "teams:///chats/c/messages/2"


class MessageTest(ListCase):
    def heard(self, ref=MSG, spoken=False, **changes):
        return {**proof(ref, "work", must=True), "status": "Ann · Care", "spoken": spoken, "with": [], **changes}

    def listed(self, evidence, **changes):
        self.run_once([item(refs=list(evidence), **changes)], evidence)
        return self.items("work")[0]

    def replied(self, **answers):
        refs = {"one": MSG, "two": OTHER}
        self.channels["work"] = ulmo_list.replied(self.channels["work"], {refs[n]: a for n, a in answers.items()}, NOW)
        return self.channels["work"]

    def test_who_wrote_and_where_is_filed(self):
        self.assertEqual({MSG: "Ann · Care"}, self.listed({"t1": self.heard()})["statuses"])

    def test_answered_messages_close_the_matter_and_say_how(self):
        cases = {("reply",): "Teams 已回覆", ("reaction",): "Teams 已按表情", ("reply", "reaction"): "Teams 已回覆、已按表情", ("gone",): "Teams 訊息已看不到"}
        for ways, expected in cases.items():
            self.setUp()
            self.listed({f"t{n}": self.heard(ref) for n, (ref, _) in enumerate(zip((MSG, OTHER), ways))})
            channel = self.replied(**dict(zip(("one", "two"), ways)))
            self.assertEqual(([], [expected]), (channel["items"], [d["why"] for d in channel["done"]]))

    def test_one_of_two_answered_is_kept_and_remembered(self):
        self.listed({"t1": self.heard(), "t2": self.heard(OTHER)})
        kept = self.replied(one="reply")["items"][0]
        self.assertEqual(({MSG: "reply"}, False), (kept["answered"], kept["maybe_done"]))
        self.assertEqual(["Teams 已回覆、已按表情"], [d["why"] for d in self.replied(two="reaction")["done"]])

    def test_an_answer_does_not_end_work_that_was_not_looked_at(self):
        beside = {"w1": (proof("worklog:x", "work"), True), "j1": (proof("jira:A-1", "work", must=True), False), "g1": (proof("git:h/r#b", "work", must=True), False)}
        for name, (other, expected) in beside.items():
            self.setUp()
            self.listed({"t1": self.heard(), name: other})
            self.assertEqual([expected], [i["maybe_done"] for i in self.replied(one="reply")["items"]], name)

    def test_an_unanswered_message_is_not_closed_unless_another_item_takes_it(self):
        self.listed({"t1": self.heard()})
        expected = ["done 1: a Teams message in it has no answer yet: keep it, with `maybe_done` if the rest is finished"]
        self.assertEqual(expected, self.refusal([], {}, done=[{"number": 1, "why": "x"}]))
        self.run_once([item(refs=["j1", "t1"])], {"j1": proof("jira:A-1", "work", must=True), "t1": self.heard()}, done=[{"number": 1, "why": "併入"}])
        self.assertEqual([2], [i["number"] for i in self.items("work")])

    def test_a_later_word_there_marks_it_unless_another_message_waits(self):
        self.assertTrue(self.listed({"t1": self.heard(spoken=True)})["maybe_done"])
        self.setUp()
        self.assertFalse(self.listed({"t1": self.heard(spoken=True), "t2": self.heard(OTHER)})["maybe_done"])
        self.setUp()
        self.assertTrue(self.listed({"t1": self.heard(spoken=True), "j1": proof("jira:A-1", "work", must=True)})["maybe_done"])

    def test_the_timer_waits_for_the_answer(self):
        evidence = {"t1": self.heard(), "p1": proof("pr:h/r#1", "work", must=True)}
        merged = {"pr:h/r#1": pull("pr:h/r#1", "merged")}
        self.listed(evidence)
        kept = ulmo_list.settled(self.channels["work"], merged, [], NOW)
        self.assertEqual([True], [i["maybe_done"] for i in kept["items"]])
        self.replied(one="reply")
        self.assertEqual(["PR 已合併"], [d["why"] for d in ulmo_list.settled(self.channels["work"], merged, [], NOW)["done"]])

    def test_an_item_without_its_number_is_known_by_its_message(self):
        self.listed({"t1": self.heard()})
        self.assertEqual(1, self.listed({"t1": self.heard()}, title="again")["number"])

    def test_only_the_work_list_speaks_of_teams(self):
        self.run_once([], {}, teams={"at": GATHER, "unread": ["全部"]})
        self.assertEqual((["全部"], ulmo_list.UNASKED), (self.channels["work"]["teams"]["unread"], self.channels["personal"]["teams"]))


class GroupTest(ListCase):
    def test_a_branch_that_just_moved_puts_its_item_in_hand(self):
        self.run_once([item(refs=["g1"])], {"g1": proof("git:r#a", age_days=0, moving=True)})
        self.assertEqual("now", self.items()[0]["group"])

    def test_an_item_idle_past_thirty_days_is_set_apart_and_keeps_its_number(self):
        self.run_once([item(refs=["w1"])], {"w1": proof("worklog:a", age_days=20)})
        later = NOW + 11 * DAY
        self.run_once([item(number=1)], {}, now=later)
        self.run_once([item(number=1)], {}, now=later + DAY)
        self.assertEqual([(1, "stale")], [(i["number"], i["group"]) for i in self.items()])

    def test_blocking_then_small_then_long_idle_come_first(self):
        evidence = {f"w{n}": proof(f"worklog:{n}", age_days=n) for n in range(1, 5)}
        self.run_once([item(title="new", refs=["w1"]), item(title="old", refs=["w4"]),
                       item(title="big", size="大", refs=["w3"]), item(title="blocks", size="大", blocks=True, refs=["w2"])],
                      evidence)
        self.assertEqual(["blocks", "old", "new", "big"], [i["title"] for i in self.items()])

    def test_who_waits_on_the_user_comes_before_what_waits_on_others(self):
        evidence = {"w1": proof("worklog:1", age_days=9), "w2": proof("worklog:2")}
        self.run_once([item(title="theirs", group="wait", ball="別人", refs=["w1"]), item(title="mine", group="wait", refs=["w2"])],
                      evidence)
        self.assertEqual(["mine", "theirs"], [i["title"] for i in self.items()])


class DoneTest(ListCase):
    def test_a_closed_item_moves_to_done_with_its_reason_and_leaves_after_seven_days(self):
        self.run_once([item(refs=["w1"])], {"w1": proof("worklog:a")})
        self.run_once([], {}, done=[{"number": 1, "why": "分支已併入"}])
        self.assertEqual(([], ["分支已併入"]), (self.items(), [d["why"] for d in self.channels["personal"]["done"]]))
        self.run_once([], {}, now=NOW + 8 * DAY)
        self.assertEqual([], self.channels["personal"]["done"])


class CategoryTest(ListCase):
    def test_each_category_has_its_own_file_and_unsorted_sits_with_personal(self):
        evidence = {"w1": proof("worklog:a", "work"), "w2": proof("worklog:b"), "w3": proof("worklog:c", "unsorted")}
        self.run_once([item(refs=[r]) for r in evidence], evidence)
        self.assertEqual((["work"], {"personal", "unsorted"}),
                         ([i["category"] for i in self.items("work")], {i["category"] for i in self.items()}))

    def test_work_and_ones_own_never_share_an_item(self):
        evidence = {"w1": proof("worklog:a"), "w2": proof("worklog:b", "work")}
        self.assertIn("mixes work with personal", self.refusal([item(refs=["w1", "w2"])], evidence)[0])
        self.run_once([item(refs=["w2"])], evidence)
        self.assertIn("mixes work with personal", self.refusal([item(number=1, refs=["w1"])], evidence)[0])

    def test_a_branch_that_became_work_starts_a_new_item(self):
        self.run_once([item(refs=["g1"])], {"g1": proof("git:r#a", "unsorted")})
        self.run_once([item(refs=["g1"])], {"g1": proof("git:r#a", "work")}, done=[{"number": 1, "why": "改列工作"}])
        self.assertEqual([2], [i["number"] for i in self.items("work")])

    def test_an_unsorted_item_that_gains_a_personal_source_is_personal(self):
        self.run_once([item(refs=["w1"])], {"w1": proof("worklog:a", "unsorted")})
        self.run_once([item(number=1, refs=["w1"])], {"w1": proof("worklog:b")})
        self.assertEqual(["personal"], [i["category"] for i in self.items()])

    def test_a_narrow_run_leaves_what_it_could_not_see(self):
        evidence = {"w1": proof("worklog:a", "work"), "w3": proof("worklog:c", "unsorted")}
        self.run_once([item(refs=[r]) for r in evidence], evidence)
        work_before = self.channels["work"]
        self.run_once([item(refs=["w1"])], {"w1": proof("worklog:p")}, categories={"personal"})
        self.assertEqual(work_before, self.channels["work"])
        self.assertEqual({"personal", "unsorted"}, {i["category"] for i in self.items()})


class FootTest(ListCase):
    def test_idle_and_landed_branches_are_told_per_category(self):
        stale = [{"ref": "git:r#x", "category": "work", "title": "r · x"}, {"ref": "git:p#y", "category": "personal", "title": "p · y"}]
        self.run_once([], {}, stale=stale, merged={"work": ["git:r#1", "git:q#1", "git:r#2"], "personal": ["git:p#1"]})
        expected = {"work": (["r · x"], {"r": 2, "q": 1}), "personal": (["p · y"], {"p": 1})}
        self.assertEqual(expected, {n: (c["stale"], c["merged"]) for n, c in self.channels.items()})

    def test_an_idle_branch_an_item_speaks_of_is_not_told_twice(self):
        self.run_once([item(refs=["g1"])], {"g1": proof("git:r#x")},
                      stale=[{"ref": "git:r#x", "category": "personal", "title": "r · x"}])
        self.assertEqual([], self.channels["personal"]["stale"])

    def test_notes_of_a_wider_run_stay_out_of_the_work_file(self):
        self.run_once([], {}, notes=["讀不到的 repo：diary"])
        expected = {"work": [], "personal": ["讀不到的 repo：diary"]}
        self.assertEqual(expected, {n: c["notes"] for n, c in self.channels.items()})
        self.run_once([], {}, categories={"work"}, scope="work", notes=["late"])
        self.assertEqual(["late"], self.channels["work"]["notes"])


class RefusalTest(ListCase):
    def test_an_open_item_left_out_is_named(self):
        self.run_once([item(title="kept", refs=["w1"])], {"w1": proof("worklog:a")})
        self.assertIn("open item 1 (kept)", self.refusal([], {})[0])

    def test_an_open_branch_left_out_is_named(self):
        self.assertEqual(["g1 (git:r#a) is in no item"], self.refusal([], {"g1": proof("git:r#a", must=True)}))

    def test_a_number_used_twice_is_refused(self):
        self.run_once([item(refs=["w1"])], {"w1": proof("worklog:a")})
        self.assertEqual(["number 1 appears more than once"], self.refusal([item(number=1)], {}, [{"number": 1, "why": "x"}]))

    def test_every_bad_field_is_told_at_once(self):
        evidence = {"w1": proof("worklog:a")}
        cases = [
            (item(refs=["w1"], title="長" * 41), "`title` must be 1-40"),
            (item(refs=["w1"], next=""), "`next` must be 1-100"),
            (item(refs=["w1"], group="now"), "`group` must be one of half, wait, next"),
            (item(refs=["w1"], size="S"), "`size` must be one of"),
            (item(refs=["w1"], ball="me"), "`ball` must be one of"),
            (item(refs=["w9"]), "no evidence called w9"),
            (item(), "needs `refs`"),
            (item(number=7), "number 7 is not on the open list"),
            (item(refs=["w1"], colour="red"), "unknown field colour"),
        ]
        problems = self.refusal([i for i, _ in cases], evidence)
        self.assertEqual([], [text for _, text in cases if not any(text in p for p in problems)])

    def test_a_done_entry_needs_a_known_number_and_a_short_reason(self):
        problems = self.refusal([], {}, [{"number": 9, "why": "很" * 21}])
        self.assertEqual(2, len(problems))

    def test_ids_and_numbers_of_the_wrong_kind_are_refused(self):
        for bad in (item(refs=None), item(refs=[["w1"]]), item(number=[1])):
            self.assertIn("must be", self.refusal([bad], {})[0])
        self.assertIn("not on the open list", self.refusal([], {}, [{"number": [1], "why": "x"}])[0])

    def test_a_draft_of_the_wrong_shape_is_refused(self):
        bad_done = {"gather": GATHER, "items": [], "done": None}
        bad_why = {"gather": GATHER, "items": [], "done": [{"number": 1, "why": 5}]}
        for draft in ([], {}, bad_done, bad_why, {"gather": GATHER, "items": ["x"]}):
            with self.assertRaises(ulmo_list.Refused):
                ulmo_list.built(draft, gathered({}), self.channels, ALL, 1, NOW)

    def test_a_draft_for_an_earlier_gather_is_refused(self):
        draft = {"gather": "2026-12-28T11:00:00Z", "items": [item(refs=["w1"])], "done": []}
        with self.assertRaisesRegex(ulmo_list.Refused, "read it again"):
            ulmo_list.built(draft, gathered({"w1": proof("worklog:a")}), self.channels, ALL, 1, NOW)


class ChoreTest(ListCase):
    def test_one_that_is_due_is_listed_without_a_draft_naming_it(self):
        summary = self.run_once([], {}, chores=chores(chore()))
        held = self.items()[0]
        expected = (1, "next", "清快取", "距上次 34 天，每 30 天一次", "/cleanup-dev", "你", {"chore:清快取": "距上次 34 天"}, {})
        self.assertEqual(expected, tuple(held[k] for k in ("number", "group", "title", "why", "next", "ball", "statuses", "dues")))
        self.assertEqual(([1], []), (summary["added"], summary["closed"]))

    def test_it_keeps_its_number_beside_items_of_a_draft(self):
        self.run_once([item(refs=["w1"])], {"w1": proof("worklog:a")}, chores=chores(chore()))
        summary = self.run_once([item(number=1), item(title="new", refs=["w1"])], {"w1": proof("worklog:b")}, chores=chores(chore(why="later")))
        self.assertEqual({1: "t", 2: "清快取", 3: "new"}, {i["number"]: i["title"] for i in self.items()})
        self.assertEqual(([3], ["later"]), (summary["added"], [i["why"] for i in self.items() if i["number"] == 2]))

    def test_once_done_it_closes_and_comes_back_as_a_new_item(self):
        self.run_once([], {}, chores=chores(chore()))
        self.run_once([], {}, chores=chores(rested={"chore:清快取": "上次 12/28，還沒到期"}))
        self.assertEqual(([], ["上次 12/28，還沒到期"]), (self.items(), [d["why"] for d in self.channels["personal"]["done"]]))
        self.run_once([], {}, chores=chores(chore()))
        self.assertEqual([2], [i["number"] for i in self.items()])

    def test_one_taken_out_of_the_file_closes_unless_a_line_was_unusable(self):
        self.run_once([], {}, chores=chores(chore("換濾心")))
        self.run_once([], {}, chores=chores(unsure=True))
        self.assertEqual(["換濾心"], [i["title"] for i in self.items()])
        self.run_once([], {}, chores=chores(chore("換漆"), unsure=True))
        self.run_once([], {}, chores=chores(rested={"chore:換漆": "上次 12/28，還沒到期"}, unsure=True))
        self.assertEqual(["換濾心"], [i["title"] for i in self.items()])
        self.run_once([], {}, chores=chores())
        self.assertEqual(([], "不再列在這份清單"), (self.items(), self.channels["personal"]["done"][0]["why"]))

    def test_one_that_stands_in_no_file_closes_whatever_the_file_holds(self):
        self.run_once([], {}, chores=chores(chore()))
        self.run_once([], {}, chores=chores(unsure=True))
        self.assertEqual([], self.items())

    def test_one_that_changes_category_moves_to_the_other_list(self):
        self.run_once([], {}, chores=chores(chore()))
        self.run_once([], {}, chores=chores(chore(category="work")))
        self.assertEqual(([], ["清快取"]), (self.items(), [i["title"] for i in self.items("work")]))

    def test_one_never_done_keeps_the_day_it_was_first_shown_and_none_goes_to_the_foot(self):
        self.run_once([], {}, chores=chores(chore(at="")))
        self.run_once([], {}, now=NOW + 40 * DAY, chores=chores(chore(at="")))
        self.assertEqual((ulmo_list.stamp(NOW), "next"), (self.items()[0]["at"], self.items()[0]["group"]))

    def test_a_draft_cannot_name_one(self):
        self.run_once([], {}, chores=chores(chore()))
        self.assertEqual(["done: 1 is not on the open list"], self.refusal([], {}, done=[{"number": 1, "why": "x"}]))

    def test_a_date_of_its_own_is_carried(self):
        self.run_once([], {}, chores=chores(chore("網域續約", status="", due=day(20))))
        self.assertEqual(({}, {"chore:網域續約": day(20)}), (self.items()[0]["statuses"], self.items()[0]["dues"]))


class DueTest(ListCase):
    def ticket(self, number, due, release="", sprint="", **changes):
        return {**proof(f"jira:A-{number}", "work", must=True, **changes), "status": "s", "due": due, "release": release, "sprint": sprint, "with": []}

    def titles(self, *evidence):
        """Titles as sorted, each item named by the place it had in the draft."""
        named = {f"j{n}": e for n, e in enumerate(evidence, 1)}
        self.run_once([item(title=short, refs=[short]) for short in named], named)
        return [i["title"] for i in self.items("work")]

    def test_past_and_near_dates_come_first_the_earliest_before_the_rest(self):
        dues = ["", day(7), day(-3), day(8), day(0)]
        self.assertEqual(["j3", "j5", "j2"], self.titles(*(self.ticket(n, due, age_days=9 - n) for n, due in enumerate(dues, 1)))[:3])

    def test_a_date_eight_days_off_changes_no_order(self):
        self.assertEqual(["j1", "j2"], self.titles(self.ticket(1, "", age_days=5), self.ticket(2, day(8), age_days=2)))

    def test_idle_work_with_a_date_near_or_not_long_past_is_not_in_the_foot(self):
        expected = {day(7): "half", day(-30): "half", day(8): "stale", day(-31): "stale", "": "stale"}
        self.titles(*(self.ticket(n, due, age_days=40) for n, due in enumerate(expected, 1)))
        self.assertEqual(expected, {i["dues"].get(i["refs"][0], ""): i["group"] for i in self.items("work")})

    def test_a_date_taken_off_the_ticket_leaves_the_item(self):
        self.titles(self.ticket(1, day(3)))
        self.run_once([item(number=1, refs=["j1"])], {"j1": self.ticket(1, "")})
        self.assertEqual({}, self.items("work")[0]["dues"])

    def test_a_release_presses_as_a_due_date_does_and_a_sprint_never(self):
        tickets = [self.ticket(1, "", sprint=day(1)), self.ticket(2, day(5)), self.ticket(3, "", release=day(3)), self.ticket(4, "", release=day(8))]
        self.assertEqual(["j3", "j2", "j1", "j4"], self.titles(*tickets))

    def test_idle_work_with_a_release_near_is_not_in_the_foot_but_with_a_sprint_alone_is(self):
        self.titles(self.ticket(1, "", release=day(3), age_days=40), self.ticket(2, "", sprint=day(3), age_days=40))
        self.assertEqual({"j1": "half", "j2": "stale"}, {i["title"]: i["group"] for i in self.items("work")})

    def test_a_ticket_not_cited_this_run_takes_what_jira_says_now(self):
        first = {"j1": self.ticket(1, day(3), release=day(3), sprint=day(3), age_days=40)}
        self.run_once([item(refs=["j1"])], first)
        self.run_once([item(number=1)], {}, standing={"jira:A-1": {"status": "Review", "due": "", "release": "", "sprint": day(5)}})
        held = self.items("work")[0]
        self.assertEqual(({"jira:A-1": "Review"}, {}, {}, {"jira:A-1": day(5)}, "stale"),
                         tuple(held[k] for k in ("statuses", "dues", "releases", "sprints", "group")))

    def told(self, due, status="old"):
        return {"jira:A-1": {"status": status, "due": due, "release": "", "sprint": ""}}

    def refreshed(self, at, unread=()):
        """The list once the timer asked at `at`, and Jira told of another date."""
        self.run_once([item(refs=["j1"])], {"j1": self.ticket(1, day(3))})
        standing = {"jira:A-1": Ticket("jira:A-1", "open", "Review", "", NOW, "t", day(9))}
        self.channels["work"] = ulmo_list.settled(self.channels["work"], standing, list(unread), at)

    def test_what_the_timer_heard_after_the_gather_is_not_undone(self):
        for raw, evidence in ((item(number=1), {}), (item(number=1, refs=["j1"]), {"j1": self.ticket(1, day(3))}),
                              (item(refs=["j1"]), {"j1": self.ticket(1, day(3))})):
            self.setUp()
            self.refreshed(NOW + timedelta(minutes=1))
            self.run_once([raw], evidence, standing=self.told(day(3)))
            self.assertEqual(({"jira:A-1": "Review"}, {"jira:A-1": day(9)}), (self.items("work")[0]["statuses"], self.items("work")[0]["dues"]))

    def test_the_gather_wins_over_a_timer_that_ran_before_it_or_was_not_answered_in_full(self):
        for at, unread in ((NOW - 2 * DAY, ()), (NOW + timedelta(minutes=1), ("jira:A-2",))):
            self.setUp()
            self.refreshed(at, unread)
            self.run_once([item(number=1)], {}, standing=self.told(day(4)))
            self.assertEqual(({"jira:A-1": "old"}, {"jira:A-1": day(4)}), (self.items("work")[0]["statuses"], self.items("work")[0]["dues"]))

    def test_a_sprint_jira_did_not_tell_of_is_kept_and_one_that_is_over_is_not(self):
        for sprint, expected in ((None, {"jira:A-1": day(4)}), ("", {})):
            self.setUp()
            self.run_once([item(refs=["j1"])], {"j1": self.ticket(1, "", sprint=day(4))})
            told = Ticket("jira:A-1", "open", "s", "", NOW, "t", "", "", sprint)
            self.assertEqual(expected, ulmo_list.settled(self.channels["work"], {"jira:A-1": told}, [], NOW)["items"][0]["sprints"])
            self.run_once([item(number=1)], {}, standing={"jira:A-1": ulmo_list.told_now(told)})
            self.assertEqual(expected, self.items("work")[0]["sprints"])

    def test_a_ticket_jira_says_nothing_of_keeps_what_it_had(self):
        self.run_once([item(refs=["j1"])], {"j1": self.ticket(1, day(3))})
        self.run_once([item(number=1)], {})
        self.assertEqual(({"jira:A-1": "s"}, {"jira:A-1": day(3)}), (self.items("work")[0]["statuses"], self.items("work")[0]["dues"]))

    def test_the_timer_takes_over_the_release_and_the_sprint(self):
        self.run_once([item(refs=["j1", "j2"])], {f"j{n}": self.ticket(n, "", release=day(3), sprint=day(2)) for n in (1, 2)})
        standing = {f"jira:A-{n}": Ticket(f"jira:A-{n}", state, "s", "", NOW, "t", "", day(6), day(4)) for n, state in ((1, "open"), (2, "ended"))}
        held = ulmo_list.settled(self.channels["work"], standing, [], NOW)["items"][0]
        self.assertEqual(({"jira:A-1": day(6)}, {"jira:A-1": day(4)}), (held["releases"], held["sprints"]))

    def test_the_timer_keeps_the_date_as_jira_has_it_and_drops_an_ended_one(self):
        self.run_once([item(refs=["j1", "j2"])], {"j1": self.ticket(1, day(3)), "j2": self.ticket(2, day(1))})
        standing = {f"jira:A-{n}": Ticket(f"jira:A-{n}", state, "s", "", NOW, "t", day(5)) for n, state in ((1, "open"), (2, "ended"))}
        settled = ulmo_list.settled(self.channels["work"], standing, [], NOW)
        self.assertEqual({"jira:A-1": day(5)}, settled["items"][0]["dues"])


class FileTest(unittest.TestCase):
    def test_a_locked_scope_opens_only_its_own_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            board = Path(tmp)
            (board / "todo-personal.json").write_text("not json", encoding="utf-8")
            ulmo_list.replace_file(board / "todo-work.json", json.dumps({"items": [], "done": []}))
            self.assertEqual(["work"], list(ulmo_list.load(board, {"work"})))
            self.assertEqual(2, len(list(board.iterdir())))


class TicketPageTest(unittest.TestCase):
    URL = "https://j.example/browse/A-1"

    def told(self, url):
        return ulmo_list.told_now(Ticket("jira:A-1", "open", "s", "", NOW, "t", url=url))

    def test_the_page_is_told_only_when_known(self):
        self.assertEqual(self.URL, self.told(self.URL)["url"])
        self.assertNotIn("url", self.told(""))

    def test_a_filed_item_carries_the_page(self):
        cited = {"ref": "jira:A-1", "category": "work", "at": ulmo_list.stamp(NOW), "moving": False, "url": self.URL}
        raw = {"refs": ["j1"], "group": "wait", "title": "t", "why": "w", "next": "n", "size": "小", "ball": "你"}
        self.assertEqual({"jira:A-1": self.URL}, ulmo_list._item(raw, {"j1": cited}, None, 1, NOW)["urls"])

    def test_a_listed_item_gains_the_page_at_refresh(self):
        held = {"refs": ["jira:A-1"], "statuses": {}}
        self.assertEqual({"jira:A-1": self.URL}, ulmo_list._restated(held, {"jira:A-1": self.told(self.URL)})["urls"])

    def test_a_silent_answer_keeps_the_page(self):
        held = {"refs": ["jira:A-1"], "urls": {"jira:A-1": self.URL}}
        self.assertEqual({"jira:A-1": self.URL}, ulmo_list._restated(held, {})["urls"])


if __name__ == "__main__":
    unittest.main()
