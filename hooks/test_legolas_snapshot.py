#!/usr/bin/env python3
"""Tests for legolas_snapshot — what was blocked at the last run and is free now.

Run: python3 hooks/test_legolas_snapshot.py
"""

import json
import os
import tempfile
import unittest

import legolas_snapshot


def entry(key, state, waits_on=()):
    return {"key": key, "url": f"u/{key}", "summary": f"s {key}", "state": state,
            "waits_on": [{"key": k} for k in waits_on]}


class UnblockedTest(unittest.TestCase):
    def test_blocked_then_ready_is_unblocked_naming_what_freed_it(self):
        expected = [{"key": "PSG-1", "url": "u/PSG-1", "summary": "s PSG-1", "freed_by": ["PSG-2"]}]
        previous = legolas_snapshot.snapshot_of([entry("PSG-1", "blocked", ["PSG-2"])], "2026-12-07T00:00:00Z")
        result = legolas_snapshot.unblocked(previous, [entry("PSG-1", "ready")])
        self.assertEqual(expected, result)

    def test_blocked_then_done_is_not_news(self):
        expected = []
        previous = legolas_snapshot.snapshot_of([entry("PSG-1", "blocked", ["PSG-2"])], "t")
        result = legolas_snapshot.unblocked(previous, [entry("PSG-1", "done")])
        self.assertEqual(expected, result)

    def test_ready_then_ready_is_not_news(self):
        expected = []
        previous = legolas_snapshot.snapshot_of([entry("PSG-1", "ready")], "t")
        result = legolas_snapshot.unblocked(previous, [entry("PSG-1", "ready")])
        self.assertEqual(expected, result)

    def test_an_item_new_since_the_last_run_is_not_news(self):
        expected = []
        previous = legolas_snapshot.snapshot_of([], "t")
        result = legolas_snapshot.unblocked(previous, [entry("PSG-9", "ready")])
        self.assertEqual(expected, result)

    def test_two_items_freed_in_one_run_are_both_named(self):
        expected = [("PSG-1", ["PSG-3"]), ("PSG-2", ["PSG-3", "PSG-4"])]
        previous = legolas_snapshot.snapshot_of(
            [entry("PSG-1", "blocked", ["PSG-3"]), entry("PSG-2", "blocked", ["PSG-3", "PSG-4"])], "t")
        result = legolas_snapshot.unblocked(previous, [entry("PSG-1", "ready"), entry("PSG-2", "ready")])
        self.assertEqual(expected, [(r["key"], r["freed_by"]) for r in result])

    def test_a_snapshot_of_the_wrong_shape_reads_as_none(self):
        expected = [[], [], []]
        shapes = [5, {"states": [], "waits_on": []}, {"states": {"PSG-1": "blocked"}, "waits_on": 3}]
        result = [legolas_snapshot.unblocked(shape, [entry("PSG-1", "ready")]) for shape in shapes[:2]]
        result.append([r["freed_by"] for r in legolas_snapshot.unblocked(shapes[2], [entry("PSG-1", "ready")])
                       if r["freed_by"]])
        self.assertEqual(expected, result)

    def test_no_previous_run_means_nothing_unblocked(self):
        expected = []
        result = legolas_snapshot.unblocked(None, [entry("PSG-1", "ready")])
        self.assertEqual(expected, result)


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "nested", "legolas.json")

    def tearDown(self):
        self.dir.cleanup()

    def test_a_recorded_snapshot_reads_back_under_its_ticket(self):
        expected = {"taken_at": "2026-12-08T00:00:00Z", "states": {"PSG-1": "blocked"},
                    "waits_on": {"PSG-1": ["PSG-2"]}}
        legolas_snapshot.record(self.path, "PSG-1", [entry("PSG-1", "blocked", ["PSG-2"])], "2026-12-08T00:00:00Z")
        result = legolas_snapshot.load(self.path).get("PSG-1")
        self.assertEqual(expected, result)

    def test_recording_one_ticket_keeps_the_others(self):
        expected = ["PSG-1", "PSG-5"]
        legolas_snapshot.record(self.path, "PSG-1", [entry("PSG-1", "ready")], "t1")
        legolas_snapshot.record(self.path, "PSG-5", [entry("PSG-5", "ready")], "t2")
        result = sorted(legolas_snapshot.load(self.path))
        self.assertEqual(expected, result)

    def test_a_failed_write_leaves_no_temp_file_and_keeps_the_old_store(self):
        expected = (["legolas.json"], ["PSG-1"])
        legolas_snapshot.record(self.path, "PSG-1", [entry("PSG-1", "ready")], "t1")
        unserialisable_time = object()  # json.dump raises on it, midway through the write
        with self.assertRaises(TypeError):
            legolas_snapshot.record(self.path, "PSG-5", [entry("PSG-5", "ready")], unserialisable_time)
        result = (sorted(os.listdir(os.path.dirname(self.path))), sorted(legolas_snapshot.load(self.path)))
        self.assertEqual(expected, result)

    def test_a_missing_file_loads_as_empty(self):
        expected = {}
        result = legolas_snapshot.load(self.path)
        self.assertEqual(expected, result)

    def test_a_corrupt_file_loads_as_empty(self):
        expected = {}
        os.makedirs(os.path.dirname(self.path))
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write("{not json")
        result = legolas_snapshot.load(self.path)
        self.assertEqual(expected, result)

    def test_a_file_holding_a_list_loads_as_empty(self):
        expected = {}
        os.makedirs(os.path.dirname(self.path))
        with open(self.path, "w", encoding="utf-8") as handle:
            json.dump(["PSG-1"], handle)
        result = legolas_snapshot.load(self.path)
        self.assertEqual(expected, result)


if __name__ == "__main__":
    unittest.main()
