#!/usr/bin/env python3
"""Offline tests for claude-md-excludes.py against a throwaway folder.

Run: python3 hooks/test_claude_md_excludes.py
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HOOKS = os.path.dirname(os.path.abspath(__file__))
HOOK = os.path.join(HOOKS, "claude-md-excludes.py")


class ClaudeMdExcludes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.realpath(self.tmp.name)
        self.settings = os.path.join(self.root, ".claude", "settings.local.json")
        self.target = os.path.join(self.root, "home", "CLAUDE.md")
        self.entry = self.target.replace("\\", "/")

    def tearDown(self):
        self.tmp.cleanup()

    def run_hook(self):
        return subprocess.run(
            [sys.executable, HOOK, self.settings, self.target],
            capture_output=True, text=True, encoding="utf-8")

    def write(self, text, encoding="utf-8"):
        os.makedirs(os.path.dirname(self.settings), exist_ok=True)
        with open(self.settings, "w", encoding=encoding) as fh:
            fh.write(text)

    def text(self):
        with open(self.settings, encoding="utf-8") as fh:
            return fh.read()

    def test_absent_file_is_created_with_the_entry(self):
        expected = {"claudeMdExcludes": [self.entry]}
        result = self.run_hook()
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(expected, json.loads(self.text()))

    def test_existing_settings_and_entries_are_kept(self):
        self.write(json.dumps({"permissions": {"allow": ["Bash(ls)"]}, "claudeMdExcludes": ["/other/CLAUDE.md"]}))
        expected = {"permissions": {"allow": ["Bash(ls)"]}, "claudeMdExcludes": ["/other/CLAUDE.md", self.entry]}
        self.run_hook()
        self.assertEqual(expected, json.loads(self.text()))

    def test_second_run_leaves_the_file_byte_for_byte(self):
        self.run_hook()
        expected = self.text()
        result = self.run_hook()
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(expected, self.text())

    def test_file_with_a_byte_order_mark_is_read(self):
        self.write('{"model": "x"}', encoding="utf-8-sig")
        expected = {"model": "x", "claudeMdExcludes": [self.entry]}
        self.run_hook()
        self.assertEqual(expected, json.loads(self.text()))

    def test_unprintable_path_still_reports_success(self):
        self.target = os.path.join(self.root, "hé", "CLAUDE.md")
        expected = [self.target.replace("\\", "/")]
        result = subprocess.run(
            [sys.executable, HOOK, self.settings, self.target],
            capture_output=True, env=dict(os.environ, PYTHONIOENCODING="ascii", PYTHONUTF8="0"))
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(expected, json.loads(self.text())["claudeMdExcludes"])

    def test_relative_path_is_stored_absolute(self):
        expected = [os.path.join(self.root, "home", "CLAUDE.md").replace("\\", "/")]
        subprocess.run(
            [sys.executable, HOOK, self.settings, os.path.join("home", "CLAUDE.md")],
            cwd=self.root, capture_output=True, check=True)
        self.assertEqual(expected, json.loads(self.text())["claudeMdExcludes"])

    def test_backslash_form_entry_counts_as_present(self):
        expected = json.dumps({"claudeMdExcludes": [self.entry.replace("/", "\\")]})
        self.write(expected)
        self.run_hook()
        self.assertEqual(expected, self.text())

    def test_missing_argument_prints_usage(self):
        expected = 2
        result = subprocess.run([sys.executable, HOOK, self.settings], capture_output=True, text=True)
        self.assertEqual(expected, result.returncode)
        self.assertIn("usage:", result.stderr)

    def assert_left_alone(self, expected):
        self.write(expected)
        result = self.run_hook()
        self.assertEqual(1, result.returncode)
        self.assertIn("left untouched", result.stderr)
        self.assertEqual(expected, self.text())

    def test_invalid_json_is_left_untouched(self):
        self.assert_left_alone("{ not json")

    def test_top_level_that_is_not_an_object_is_left_untouched(self):
        self.assert_left_alone("[1, 2]")

    def test_excludes_that_are_not_a_list_are_left_untouched(self):
        self.assert_left_alone('{"claudeMdExcludes": "x"}')


if __name__ == "__main__":
    unittest.main()
