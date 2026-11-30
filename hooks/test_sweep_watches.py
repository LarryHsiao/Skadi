#!/usr/bin/env python3
"""Offline tests for sweep-watches.py against a throwaway HOME.

Run: python3 hooks/test_sweep_watches.py
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HOOKS = os.path.dirname(os.path.abspath(__file__))
HOOK = os.path.join(HOOKS, "sweep-watches.py")


class SweepWatches(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = os.path.realpath(self.tmp.name)
        self.folder = os.path.join(self.home, "work")
        self.board = os.path.join(self.home, ".skadi", "board")
        os.makedirs(self.folder)
        os.makedirs(self.board)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, relative, text):
        path = os.path.join(self.home, *relative.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return path

    def pipeline(self, *lines):
        self.write(".skadi/profiles/personal/rhovanion/pipeline_projects.md", "".join("- %s\n" % l for l in lines))

    def routing(self, state_folder, *names):
        for name in names:
            self.write(".skadi/profiles/personal/projects/%s/%s" % (state_folder, name), "- jira:PSG → x\n")

    def env(self):
        return dict(os.environ, HOME=self.home, USERPROFILE=self.home, SKADI_PROFILE="personal", BOARD_DIR=self.board)

    def run_hook(self):
        result = subprocess.run(
            [sys.executable, HOOK, self.folder], env=self.env(), capture_output=True, encoding="utf-8", timeout=60
        )
        self.assertEqual(0, result.returncode, result.stderr)
        return json.loads(result.stdout)

    def folder_state(self):
        helper = os.path.join(HOOKS, "skadi-state.sh")
        found = subprocess.run(
            ["bash", helper, "path", "personal", self.folder, "x"], env=self.env(), capture_output=True, text=True
        )
        return os.path.basename(os.path.dirname(found.stdout.strip()))

    def test_each_pipeline_line_becomes_one_anduin_watch(self):
        self.pipeline('jira PSG --filter "status = \'x\'" --max 2', 'yt HEI --filter "#Unresolved"')
        expected = [
            '/amon-sul anduin jira PSG --filter "status = \'x\'" --max 2',
            '/amon-sul anduin youtrack HEI --filter "#Unresolved"',
        ]

        self.assertEqual(expected, [t["command"] for t in self.run_hook()["tickets"]])

    def test_a_line_without_a_filter_is_refused(self):
        self.pipeline("jira PSG --max 2")
        row = self.run_hook()["tickets"][0]

        self.assertIsNone(row["command"])
        self.assertIn("--filter", row["problem"])

    def test_missing_routing_is_named_with_the_folder_that_has_it(self):
        self.pipeline('jira PSG --filter "x"')
        self.routing("other-abc", "repo_routing.md")
        row = self.run_hook()["tickets"][0]
        expected = ["repo_routing.md", "forge_routing.md"]

        self.assertEqual(expected, [m["file"] for m in row["missing"]])
        self.assertTrue(any("other-abc" in p for p in row["missing"][0]["found_in"]))
        self.assertEqual([], row["missing"][1]["found_in"])

    def test_routing_in_this_folder_leaves_nothing_missing(self):
        self.pipeline('jira PSG --filter "x"')
        self.routing(self.folder_state(), "repo_routing.md", "forge_routing.md")

        self.assertEqual([], self.run_hook()["tickets"][0]["missing"])

    def test_a_tagged_route_counts_and_a_longer_project_name_does_not(self):
        self.pipeline('jira PSG --filter "x"', 'jira PS --filter "x"')
        state = self.folder_state()
        for name in ("repo_routing.md", "forge_routing.md"):
            self.write(".skadi/profiles/personal/projects/%s/%s" % (state, name), "- jira:PSG:APP → x\n")
        rows = self.run_hook()["tickets"]

        self.assertEqual((0, 2), (len(rows[0]["missing"]), len(rows[1]["missing"])))

    def test_mend_repos_become_one_moria_watch(self):
        self.write(".skadi/moria/mend_repos.md", "---\nname: x\n---\n\n- /a/one\n- /a/two\n")
        mend = self.run_hook()["mend"]

        self.assertEqual("/amon-sul moria --auto", mend["command"])
        self.assertEqual(["/a/one", "/a/two"], mend["repos"])

    def test_absent_lists_are_named_and_give_no_command(self):
        out = self.run_hook()

        self.assertEqual([], out["tickets"])
        self.assertIsNone(out["mend"]["command"])
        self.assertEqual(2, len(out["missing_lists"]))

    def test_the_old_pipeline_path_is_read_and_said(self):
        self.write(".skadi/rhovanion/pipeline_projects.md", '- jira PSG --filter "x"\n')
        out = self.run_hook()

        self.assertEqual(1, len(out["tickets"]))
        self.assertTrue(any("old path" in n for n in out["notes"]))

    def test_lines_without_a_dash_are_read_too(self):
        self.write(".skadi/profiles/personal/rhovanion/pipeline_projects.md", '# list\n\njira PSG --filter "x"\n')
        self.write(".skadi/moria/mend_repos.md", "---\nname: x\n---\n\n/a/one\n")
        out = self.run_hook()
        expected = (['/amon-sul anduin jira PSG --filter "x"'], ["/a/one"])

        self.assertEqual(expected, ([t["command"] for t in out["tickets"]], out["mend"]["repos"]))

    def test_a_gate_flag_or_unknown_tracker_gives_no_command(self):
        self.pipeline('jira PSG --filter "x" --confirm', 'linear PSG --filter "x"', "jira", 'jira PSG --filter "a --auto b"')
        commands = [t["command"] for t in self.run_hook()["tickets"]]
        expected = [None, None, None, '/amon-sul anduin jira PSG --filter "a --auto b"']

        self.assertEqual(expected, commands)

    def test_a_no_repo_route_still_counts_as_missing(self):
        self.pipeline('jira PSG --filter "x"')
        state = self.folder_state()
        self.write(".skadi/profiles/personal/projects/%s/repo_routing.md" % state, "- jira:PSG -> (no repo)\n")
        self.write(".skadi/profiles/personal/projects/%s/forge_routing.md" % state, "- jira:PSG -> github\n")
        missing = self.run_hook()["tickets"][0]["missing"]
        expected = ["repo_routing.md"]

        self.assertEqual(expected, [m["file"] for m in missing])
        self.assertTrue(missing[0]["write_to"].endswith("repo_routing.md"))

    def test_a_folder_that_does_not_exist_is_an_error(self):
        result = subprocess.run(
            [sys.executable, HOOK, os.path.join(self.home, "nope")], env=self.env(),
            capture_output=True, encoding="utf-8", timeout=60,
        )
        expected = 1

        self.assertEqual(expected, result.returncode)

    def test_a_locked_mend_repo_is_named(self):
        repo = os.path.join(self.home, "repo")
        os.makedirs(repo)
        self.write(".skadi/moria/mend_repos.md", "- %s\n" % repo)
        subprocess.run(
            [sys.executable, os.path.join(HOOKS, "sweep-run.py"), "start", "durin", "--lock", "mend:" + repo],
            env=dict(self.env(), CLAUDE_CODE_SESSION_ID="bbbb2222"), check=True, capture_output=True,
        )
        running = self.run_hook()["mend"]["running"]
        expected = {repo: "bbbb2222"}

        self.assertEqual(expected, running)

    def test_a_present_but_empty_list_is_named_as_missing(self):
        self.write(".skadi/profiles/personal/rhovanion/pipeline_projects.md", "# nothing yet\n")
        expected = 2

        self.assertEqual(expected, len(self.run_hook()["missing_lists"]))

    def test_an_unreadable_file_elsewhere_does_not_stop_the_run(self):
        self.pipeline('jira PSG --filter "x"')
        os.makedirs(os.path.join(self.home, ".skadi", "profiles", "work", "projects", "a", "repo_routing.md"))
        expected = []

        self.assertEqual(expected, self.run_hook()["tickets"][0]["missing"][0]["found_in"])

    def test_a_shared_routing_file_serves_a_folder_with_none(self):
        self.pipeline('jira PSG --filter "x"')
        for name in ("repo_routing.md", "forge_routing.md"):
            self.write(".skadi/profiles/personal/" + name, "- jira:PSG → x\n")
        expected = []

        self.assertEqual(expected, self.run_hook()["tickets"][0]["missing"])

    def test_the_shared_file_is_where_a_missing_line_belongs(self):
        self.pipeline('jira PSG --filter "x"')
        expected = os.path.join(self.home, ".skadi", "profiles", "personal", "repo_routing.md")
        written = self.run_hook()["tickets"][0]["missing"][0]["write_to"]

        self.assertEqual(expected, os.path.normpath(written))

    def test_another_profiles_shared_route_is_named(self):
        self.pipeline('jira PSG --filter "x"')
        self.write(".skadi/profiles/work/repo_routing.md", "- jira:PSG → x\n")
        found = self.run_hook()["tickets"][0]["missing"][0]["found_in"]
        expected = 1

        self.assertEqual(expected, len(found))

    def test_a_running_sweep_is_marked(self):
        self.pipeline('jira PSG --filter "x"', 'jira OTHER --filter "x"')
        env = dict(self.env(), CLAUDE_CODE_SESSION_ID="aaaa1111")
        subprocess.run(
            [sys.executable, os.path.join(HOOKS, "sweep-run.py"), "start", "aule", "--lock", "tickets:jira:PSG"],
            env=env, check=True, capture_output=True,
        )
        rows = self.run_hook()["tickets"]

        self.assertEqual(("aaaa1111", None), (rows[0]["running"], rows[1]["running"]))


if __name__ == "__main__":
    unittest.main()
