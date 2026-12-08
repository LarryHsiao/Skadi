#!/usr/bin/env python3
"""Tests for legolas_classify — the Jira-only sorting of a ticket's family.

Run: python3 hooks/test_legolas_classify.py
"""

import unittest

import legolas_classify


def link(key, dependency, category, relation="is blocked by"):
    return {"key": key, "url": f"u/{key}", "summary": f"linked {key}", "relation": relation,
            "dependency": dependency, "status": {"name": category, "category": category},
            "priority": "Medium"}


def item(key, category="indeterminate", priority="Medium", links=None):
    return {"key": key, "url": f"u/{key}", "summary": f"s {key}", "type": "Sub-task",
            "status": {"name": category, "category": category}, "priority": priority,
            "assignee": "Larry", "assignee_is_me": True, "links": links or []}


def answer(self_item, children=None, siblings=None):
    data = dict(self_item)
    data.update({"children": children or [], "siblings": siblings or []})
    return data


def by_key(result):
    return {entry["key"]: entry for entry in result["items"]}


class StateTest(unittest.TestCase):
    def test_an_open_blocker_marks_the_item_blocked(self):
        expected = ("blocked", ["PSG-2"])
        result = by_key(legolas_classify.classify(answer(item("PSG-1", links=[link("PSG-2", "waits_on", "new")]))))
        self.assertEqual(expected, (result["PSG-1"]["state"], [w["key"] for w in result["PSG-1"]["waits_on"]]))

    def test_a_finished_blocker_leaves_the_item_ready(self):
        expected = ("ready", [])
        result = by_key(legolas_classify.classify(answer(item("PSG-1", links=[link("PSG-2", "waits_on", "done")]))))
        self.assertEqual(expected, (result["PSG-1"]["state"], result["PSG-1"]["waits_on"]))

    def test_a_done_item_is_done_and_never_critical(self):
        expected = ("done", False)
        result = by_key(legolas_classify.classify(answer(item("PSG-1", category="done", priority="Highest"))))
        self.assertEqual(expected, (result["PSG-1"]["state"], result["PSG-1"]["critical"]))


class DoneEnoughTest(unittest.TestCase):
    def test_an_item_in_a_done_enough_status_counts_as_done(self):
        expected = "done"
        data = answer(item("PSG-1", category="indeterminate"))
        data["status"]["name"] = "4. DEV QA"
        result = by_key(legolas_classify.classify(data, done_enough=("4. DEV QA",)))
        self.assertEqual(expected, result["PSG-1"]["state"])

    def test_a_blocker_in_a_done_enough_status_no_longer_blocks(self):
        expected = ("ready", [])
        blocker = link("PSG-2", "waits_on", "indeterminate")
        blocker["status"]["name"] = "5. UAT@DEMO"
        result = by_key(legolas_classify.classify(answer(item("PSG-1", links=[blocker])), done_enough=("5. UAT@DEMO",)))
        self.assertEqual(expected, (result["PSG-1"]["state"], result["PSG-1"]["waits_on"]))

    def test_without_the_list_only_the_done_category_counts(self):
        expected = "ready"
        data = answer(item("PSG-1", category="indeterminate"))
        data["status"]["name"] = "4. DEV QA"
        result = by_key(legolas_classify.classify(data))
        self.assertEqual(expected, result["PSG-1"]["state"])


class CriticalTest(unittest.TestCase):
    def test_a_high_priority_open_item_is_critical(self):
        expected = (True, ["priority High"])
        result = by_key(legolas_classify.classify(answer(item("PSG-1", priority="High"))))
        self.assertEqual(expected, (result["PSG-1"]["critical"], result["PSG-1"]["critical_reasons"]))

    def test_holding_up_open_work_is_critical(self):
        expected = (True, ["holds up PSG-3"], ["PSG-3"])
        result = by_key(legolas_classify.classify(answer(item("PSG-1", links=[link("PSG-3", "blocks", "new", "blocks")]))))
        entry = result["PSG-1"]
        self.assertEqual(expected, (entry["critical"], entry["critical_reasons"], [h["key"] for h in entry["holds_up"]]))

    def test_holding_up_finished_work_is_not_critical(self):
        expected = (False, [])
        result = by_key(legolas_classify.classify(answer(item("PSG-1", links=[link("PSG-3", "blocks", "done", "blocks")]))))
        self.assertEqual(expected, (result["PSG-1"]["critical"], result["PSG-1"]["holds_up"]))

    def test_a_medium_or_missing_priority_is_not_critical(self):
        expected = (False, False)
        result = by_key(legolas_classify.classify(answer(item("PSG-1"), children=[item("PSG-2", priority=None)])))
        self.assertEqual(expected, (result["PSG-1"]["critical"], result["PSG-2"]["critical"]))


class EdgeTest(unittest.TestCase):
    def test_an_item_with_no_status_counts_as_open(self):
        expected = "ready"
        data = answer(item("PSG-1"))
        data["status"] = None
        result = by_key(legolas_classify.classify(data))
        self.assertEqual(expected, result["PSG-1"]["state"])

    def test_a_blocked_high_priority_item_stays_critical(self):
        expected = ("blocked", True)
        data = answer(item("PSG-1", priority="High", links=[link("PSG-2", "waits_on", "new")]))
        result = by_key(legolas_classify.classify(data))
        self.assertEqual(expected, (result["PSG-1"]["state"], result["PSG-1"]["critical"]))

    def test_same_role_items_sort_by_key_number_not_text(self):
        expected = ["PSG-1", "PSG-9", "PSG-10"]
        data = answer(item("PSG-1"), siblings=[item("PSG-10"), item("PSG-9")])
        result = legolas_classify.classify(data)
        self.assertEqual(expected, [e["key"] for e in result["items"]])

    def test_a_key_with_no_number_sorts_first(self):
        expected = 0
        result = legolas_classify.key_number("PSG-x")
        self.assertEqual(expected, result)


class RelatedTest(unittest.TestCase):
    def test_only_open_non_dependency_links_are_kept_as_related(self):
        expected = ["PSG-4"]
        links = [link("PSG-4", None, "indeterminate", "relates to"), link("PSG-5", None, "done", "relates to")]
        result = by_key(legolas_classify.classify(answer(item("PSG-1", links=links))))
        self.assertEqual(expected, [r["key"] for r in result["PSG-1"]["related_open"]])

    def test_a_related_link_never_blocks_on_its_own(self):
        expected = "ready"
        links = [link("PSG-4", None, "new", "relates to")]
        result = by_key(legolas_classify.classify(answer(item("PSG-1", links=links))))
        self.assertEqual(expected, result["PSG-1"]["state"])


class FamilyTest(unittest.TestCase):
    def test_roles_are_named_and_critical_items_lead(self):
        expected = [("PSG-9", "sibling"), ("PSG-1", "self"), ("PSG-2", "child"), ("PSG-8", "sibling")]
        data = answer(item("PSG-1"), children=[item("PSG-2")],
                      siblings=[item("PSG-8"), item("PSG-9", priority="Highest")])
        result = legolas_classify.classify(data)
        self.assertEqual(expected, [(e["key"], e["role"]) for e in result["items"]])

    def test_a_lone_ticket_yields_itself_alone(self):
        expected = ["PSG-1"]
        result = legolas_classify.classify(answer(item("PSG-1")))
        self.assertEqual(expected, [e["key"] for e in result["items"]])

    def test_counts_tally_each_state(self):
        expected = {"ready": 1, "blocked": 1, "done": 1, "critical": 1}
        data = answer(item("PSG-1", priority="High"),
                      children=[item("PSG-2", links=[link("PSG-1", "waits_on", "indeterminate")]),
                                item("PSG-3", category="done")])
        result = legolas_classify.classify(data)
        self.assertEqual(expected, result["counts"])


def tagged(key, summary, mine=False, **kwargs):
    entry = item(key, **kwargs)
    entry.update({"summary": summary, "assignee": "Larry" if mine else "Mina", "assignee_is_me": mine})
    return entry


class LayerTest(unittest.TestCase):
    LAYERS = ("web", "app")

    def shown(self, siblings, self_item=None):
        data = answer(self_item or tagged("PSG-1", "[WEB] page"), siblings=siblings)
        result = legolas_classify.classify(data, layers=self.LAYERS)
        return [e["key"] for e in result["items"] if e["shown"]]

    def test_without_layers_no_layer_fields_are_added(self):
        expected = (False, False)
        result = legolas_classify.classify(answer(tagged("PSG-1", "[BE] api")))
        self.assertEqual(expected, ("shown" in result["items"][0], "other_layers" in result))

    def test_another_layers_item_is_hidden_and_a_selected_one_shown(self):
        expected = ["PSG-1", "PSG-3"]
        self.assertEqual(expected, self.shown([tagged("PSG-2", "[BE] api"), tagged("PSG-3", "[APP] screen")]))

    def test_one_selected_tag_among_several_is_enough(self):
        expected = ["PSG-1", "PSG-2"]
        self.assertEqual(expected, self.shown([tagged("PSG-2", "[BE][web] both")]))

    def test_unknown_layer_and_my_own_items_are_shown(self):
        expected = ["PSG-1", "PSG-2", "PSG-3", "PSG-4"]
        siblings = [tagged("PSG-2", "no tag"), tagged("PSG-3", "[Bug] crash"), tagged("PSG-4", "[BE] mine", mine=True)]
        self.assertEqual(expected, self.shown(siblings))

    def test_the_ticket_itself_is_always_shown(self):
        expected = ["PSG-1"]
        self.assertEqual(expected, self.shown([], self_item=tagged("PSG-1", "[BE] api")))

    def test_a_layer_passed_in_is_recognised_as_a_layer(self):
        expected = [False, True]
        data = answer(tagged("PSG-1", "x"), siblings=[tagged("PSG-2", "[WEB] a"), tagged("PSG-3", "[QA] b")])
        result = by_key(legolas_classify.classify(data, layers=("qa",)))
        self.assertEqual(expected, [result["PSG-2"]["shown"], result["PSG-3"]["shown"]])

    def test_only_hidden_open_items_are_counted(self):
        expected = {"open": 2}
        mine = tagged("PSG-1", "[WEB] page", links=[link("PSG-2", "waits_on", "new")])
        siblings = [tagged("PSG-2", "[BE] api"), tagged("PSG-3", "[BE] job"), tagged("PSG-4", "[BE] old", category="done")]
        result = legolas_classify.classify(answer(mine, siblings=siblings), layers=self.LAYERS)
        self.assertEqual(expected, result["other_layers"])

    def test_a_related_family_ticket_carries_its_assignee(self):
        expected = "Mina"
        mine = tagged("PSG-1", "[WEB] page", links=[link("PSG-2", None, "new", "relates to")])
        data = answer(mine, siblings=[tagged("PSG-2", "[BE] api")])
        result = by_key(legolas_classify.classify(data, layers=self.LAYERS))
        self.assertEqual(expected, result["PSG-1"]["related_open"][0]["assignee"])

    def test_a_blocker_in_the_family_carries_its_assignee(self):
        expected = "Mina"
        mine = tagged("PSG-1", "[WEB] page", links=[link("PSG-2", "waits_on", "new")])
        data = answer(mine, siblings=[tagged("PSG-2", "[BE] api")])
        result = by_key(legolas_classify.classify(data, layers=self.LAYERS))
        self.assertEqual(expected, result["PSG-1"]["waits_on"][0]["assignee"])


if __name__ == "__main__":
    unittest.main()
