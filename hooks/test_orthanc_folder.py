#!/usr/bin/env python3
"""Tests for orthanc-folder.py — the hook that tells Orthanc which folder the session stands in."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parent / "orthanc-folder.py"
SILENT_SUCCESS = (0, b"", b"")
LONG_AGO = 1_000_000_000


class OrthancFolderTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name)
        self.target = self.directory / "folder.txt"
        self.cwd = str(self.directory / "工作 tree")

    def invoke(self, stdin, target):
        env = {k: v for k, v in os.environ.items() if k != "ORTHANC_FOLDER_FILE"}
        if target is not None:
            env["ORTHANC_FOLDER_FILE"] = str(target)
        done = subprocess.run([sys.executable, str(HOOK)], input=stdin,
                              capture_output=True, env=env, cwd=self.directory)
        return done.returncode, done.stdout, done.stderr

    def report(self, **fields):
        payload = json.dumps({"cwd": self.cwd, **fields}, ensure_ascii=False)
        return self.invoke(payload.encode("utf-8"), self.target)

    def test_the_file_holds_the_path_alone_and_no_temporary_file_stays(self):
        expected = self.cwd.encode("utf-8")
        self.assertEqual(SILENT_SUCCESS, self.report())
        self.assertEqual(expected, self.target.read_bytes())
        self.assertEqual([self.target], list(self.directory.iterdir()))

    def test_a_new_path_replaces_the_old_one(self):
        self.target.write_text("/a/much/longer/path/than/the/new/one" * 9, encoding="utf-8")
        expected = self.cwd.encode("utf-8")
        self.report()
        self.assertEqual(expected, self.target.read_bytes())

    def test_an_unchanged_path_is_not_rewritten(self):
        self.target.write_bytes(self.cwd.encode("utf-8"))
        os.utime(self.target, (LONG_AGO, LONG_AGO))
        self.assertEqual(SILENT_SUCCESS, self.report())
        self.assertEqual(LONG_AGO, self.target.stat().st_mtime)

    def test_an_unset_or_empty_variable_writes_nothing(self):
        payload = json.dumps({"cwd": self.cwd}).encode("utf-8")
        for target in (None, ""):
            with self.subTest(target=target):
                self.assertEqual(SILENT_SUCCESS, self.invoke(payload, target))
                self.assertEqual([], list(self.directory.iterdir()))

    def test_a_subagent_call_writes_nothing(self):
        self.assertEqual(SILENT_SUCCESS, self.report(agent_id="a1", agent_type="Explore"))
        self.assertFalse(self.target.exists())

    def test_a_main_session_started_as_an_agent_still_writes(self):
        expected = self.cwd.encode("utf-8")
        self.report(agent_type="reviewer")
        self.assertEqual(expected, self.target.read_bytes())

    def test_input_without_a_usable_path_is_silent_and_writes_nothing(self):
        too_deep = b"[" * 200_000
        for stdin in (b"", b"not json", b"\xff\xfe", b"[]", b"{}", too_deep,
                      b'{"cwd": ""}', b'{"cwd": 7}', b'{"cwd": "\\ud800"}'):
            with self.subTest(stdin=stdin[:20]):
                self.assertEqual(SILENT_SUCCESS, self.invoke(stdin, self.target))
                self.assertEqual([], list(self.directory.iterdir()))

    def test_an_unwritable_target_is_silent_and_leaves_no_temporary_file(self):
        occupied = self.directory / "occupied"
        occupied.mkdir()
        payload = json.dumps({"cwd": self.cwd}).encode("utf-8")
        for target in (self.directory / "missing" / "folder.txt", occupied):
            with self.subTest(target=target):
                self.assertEqual(SILENT_SUCCESS, self.invoke(payload, target))
                self.assertEqual([occupied], list(self.directory.iterdir()))


if __name__ == "__main__":
    unittest.main()
