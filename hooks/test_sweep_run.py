#!/usr/bin/env python3
"""Offline tests for sweep-run.py, driven through its command line.

Run: python3 hooks/test_sweep_run.py
"""
import glob
import json
import os
import subprocess
import sys
import tempfile
import unittest

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sweep-run.py")
T0 = 1_000_000


class SweepRun(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.board = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def call(self, *args, sid="aaaa1111", now=T0, stdin=""):
        env = dict(os.environ, BOARD_DIR=self.board, CLAUDE_CODE_SESSION_ID=sid, SWEEP_NOW=str(now))
        return subprocess.run(
            [sys.executable, HOOK, *args], env=env, input=stdin, capture_output=True, text=True, timeout=20
        )

    def hook(self, verb, sid="aaaa1111", now=T0, event="PreToolUse", tool="Bash"):
        payload = json.dumps({"session_id": sid, "hook_event_name": event, "tool_name": tool})
        return self.call(verb, sid="", now=now, stdin=payload)

    def runs(self):
        out = []
        for path in sorted(glob.glob(os.path.join(self.board, "sweeprun-*.json"))):
            with open(path, encoding="utf-8") as fh:
                out.append(json.load(fh))
        return out

    def test_start_writes_a_running_run_listed_in_the_manifest(self):
        result = self.call("start", "durin", "--scope", "skadi", "--lock", "mend:/r")
        expected = ("durin", "skadi", "running")

        self.assertEqual(0, result.returncode, result.stderr)
        run = self.runs()[0]
        self.assertEqual(expected, (run["name"], run["scope"], run["state"]))
        with open(os.path.join(self.board, "channels.json"), encoding="utf-8") as fh:
            self.assertEqual(1, len([n for n in json.load(fh)["channels"] if n.startswith("sweeprun-")]))

    def test_end_closes_the_run_with_its_verdict(self):
        self.call("start", "durin", "--lock", "mend:/r")
        self.call("end", "durin", "--verdict", "error", "--detail", "list hook failed")
        expected = ("done", "error", "list hook failed")

        run = self.runs()[0]
        self.assertEqual(expected, (run["state"], run["verdict"], run["detail"]))

    def test_end_of_a_sweep_that_never_started_fails(self):
        result = self.call("end", "durin")

        self.assertEqual(1, result.returncode)

    def test_second_session_is_refused_and_told_the_holder(self):
        self.call("start", "durin", "--lock", "mend:/r")
        result = self.call("start", "durin", "--lock", "mend:/r", sid="bbbb2222")
        expected_code = 3

        self.assertEqual(expected_code, result.returncode)
        self.assertIn("aaaa1111", result.stdout)
        self.assertEqual(1, len(self.runs()))

    def test_a_different_key_is_not_refused(self):
        self.call("start", "durin", "--lock", "mend:/r")
        result = self.call("start", "durin", "--lock", "mend:/other", sid="bbbb2222")

        self.assertEqual(0, result.returncode, result.stdout)

    def test_ending_frees_the_lock(self):
        self.call("start", "durin", "--lock", "mend:/r")
        self.call("end", "durin")
        result = self.call("start", "durin", "--lock", "mend:/r", sid="bbbb2222")

        self.assertEqual(0, result.returncode, result.stdout)

    def test_a_silent_run_loses_its_lock_after_thirty_minutes(self):
        self.call("start", "durin", "--lock", "mend:/r")
        early = self.call("start", "durin", "--lock", "mend:/r", sid="bbbb2222", now=T0 + 1799)
        late = self.call("start", "durin", "--lock", "mend:/r", sid="bbbb2222", now=T0 + 1801)

        self.assertEqual((3, 0), (early.returncode, late.returncode))

    def test_a_beat_keeps_the_lock_alive(self):
        self.call("start", "durin", "--lock", "mend:/r")
        self.hook("beat", now=T0 + 1700)
        result = self.call("start", "durin", "--lock", "mend:/r", sid="bbbb2222", now=T0 + 3000)

        self.assertEqual(3, result.returncode)

    def test_asking_the_user_marks_waiting_and_holds_past_thirty_minutes(self):
        self.call("start", "durin", "--lock", "mend:/r")
        self.hook("beat", now=T0 + 5, tool="AskUserQuestion")
        held = self.call("start", "durin", "--lock", "mend:/r", sid="bbbb2222", now=T0 + 7200)
        expected_state = "waiting"

        self.assertEqual(expected_state, self.runs()[0]["state"])
        self.assertEqual(3, held.returncode)

    def test_the_answer_returns_the_run_to_running(self):
        self.call("start", "durin")
        self.hook("beat", now=T0 + 5, tool="AskUserQuestion")
        self.hook("beat", now=T0 + 6, tool="Bash")

        self.assertEqual("running", self.runs()[0]["state"])

    def test_a_waiting_run_expires_after_a_day(self):
        self.call("start", "durin", "--lock", "mend:/r")
        self.hook("beat", now=T0 + 5, tool="AskUserQuestion")
        result = self.call("start", "durin", "--lock", "mend:/r", sid="bbbb2222", now=T0 + 90000)

        self.assertEqual(0, result.returncode, result.stdout)

    def test_a_late_beat_does_not_revive_a_run_whose_lock_was_taken(self):
        self.call("start", "durin", "--lock", "mend:/r")
        self.call("start", "durin", "--lock", "mend:/r", sid="bbbb2222", now=T0 + 2000)
        self.hook("beat", now=T0 + 2100)
        states = {r["session"]: r["state"] for r in self.runs()}
        expected = {"aaaa1111": "lost", "bbbb2222": "running"}

        self.assertEqual(expected, states)

    def test_nested_sweeps_share_one_run_and_do_not_block_themselves(self):
        self.call("start", "anduin", "--lock", "tickets:jira:PSG")
        inner = self.call("start", "aule", "--lock", "tickets:jira:PSG")

        self.assertEqual(0, inner.returncode, inner.stdout)
        self.assertEqual(1, len(self.runs()))
        self.assertEqual(["anduin", "aule"], [f["name"] for f in self.runs()[0]["frames"]])

    def test_ending_the_inner_sweep_keeps_the_outer_running_and_locked(self):
        self.call("start", "anduin", "--lock", "tickets:jira:PSG")
        self.call("start", "aule", "--lock", "tickets:jira:PSG")
        self.call("end", "aule", "--verdict", "stirred")
        other = self.call("start", "aule", "--lock", "tickets:jira:PSG", sid="bbbb2222")

        self.assertEqual("running", self.runs()[0]["state"])
        self.assertEqual(3, other.returncode)

    def test_moria_frees_each_hall_as_its_durin_ends(self):
        self.call("start", "moria")
        self.call("start", "durin", "--lock", "mend:/r")
        self.call("end", "durin")
        other = self.call("start", "durin", "--lock", "mend:/r", sid="bbbb2222")

        self.assertEqual(0, other.returncode, other.stdout)

    def test_an_unrelated_new_sweep_closes_a_forgotten_one(self):
        self.call("start", "durin", "--lock", "mend:/r")
        self.call("start", "glorfindel", "--lock", "tickets:jira:PSG", now=T0 + 10)
        states = sorted((r["name"], r["state"]) for r in self.runs())
        expected = [("durin", "lost"), ("glorfindel", "running")]

        self.assertEqual(expected, states)

    def test_dry_run_shows_a_run_but_takes_no_lock(self):
        self.call("start", "durin", "--lock", "mend:/r", "--dry-run")
        other = self.call("start", "durin", "--lock", "mend:/r", sid="bbbb2222")

        self.assertEqual(0, other.returncode, other.stdout)
        self.assertEqual(2, len(self.runs()))

    def test_session_end_marks_the_run_lost_and_frees_the_lock(self):
        self.call("start", "durin", "--lock", "mend:/r")
        self.hook("session-end", event="SessionEnd", tool=None)
        other = self.call("start", "durin", "--lock", "mend:/r", sid="bbbb2222")

        states = {r["session"]: r["state"] for r in self.runs()}
        self.assertEqual("lost", states["aaaa1111"])
        self.assertEqual(0, other.returncode, other.stdout)

    def test_release_frees_a_stuck_lock(self):
        self.call("start", "durin", "--lock", "mend:/r")
        self.call("release", "mend:/r", sid="bbbb2222")
        other = self.call("start", "durin", "--lock", "mend:/r", sid="bbbb2222")

        self.assertEqual(0, other.returncode, other.stdout)

    def test_finished_runs_older_than_a_day_are_pruned(self):
        self.call("start", "durin")
        self.call("end", "durin")
        self.call("start", "glorfindel", sid="bbbb2222", now=T0 + 90000)

        self.assertEqual(["glorfindel"], [r["name"] for r in self.runs()])

    def test_without_a_session_id_nothing_is_locked_and_it_says_so(self):
        result = self.call("start", "durin", "--lock", "mend:/r", sid="")

        self.assertEqual(0, result.returncode)
        self.assertIn("no session id", result.stderr)
        self.assertEqual([], self.runs())

    def manifest(self):
        with open(os.path.join(self.board, "channels.json"), encoding="utf-8") as fh:
            return json.load(fh)["channels"]

    def test_an_unobtainable_mutex_does_not_hang_the_beat(self):
        self.call("start", "durin")
        with open(os.path.join(self.board, ".sweeprun.mutex"), "w") as fh:
            fh.write("x")
        result = self.hook("beat", now=T0 + 60)

        self.assertEqual(0, result.returncode)
        self.assertIn("mutex", result.stderr)

    def test_a_stale_mutex_is_taken_over(self):
        path = os.path.join(self.board, ".sweeprun.mutex")
        os.mkdir(path)
        os.utime(path, (1, 1))
        result = self.call("start", "durin")

        self.assertEqual(0, result.returncode, result.stderr)

    def test_a_refusal_after_pruning_leaves_no_dead_entry_in_the_manifest(self):
        self.call("start", "durin", sid="cccc3333")
        self.call("end", "durin", sid="cccc3333")
        self.call("start", "durin", "--lock", "mend:/r", now=T0 + 90000)
        self.call("start", "durin", "--lock", "mend:/r", sid="bbbb2222", now=T0 + 90001)
        listed = [n for n in self.manifest() if n.startswith("sweeprun-")]
        on_disk = [os.path.basename(p) for p in glob.glob(os.path.join(self.board, "sweeprun-*.json"))]

        self.assertEqual(sorted(on_disk), sorted(listed))

    def test_a_subdirectory_of_a_repo_shares_the_repo_lock(self):
        repo = os.path.join(self.board, "repo")
        os.makedirs(os.path.join(repo, "sub dir"))
        subprocess.run(["git", "init", "-q", repo], check=True)
        self.call("start", "durin", "--lock", "mend:" + repo)
        result = self.call("start", "durin", "--lock", "mend:" + os.path.join(repo, "sub dir"), sid="bbbb2222")

        self.assertEqual(3, result.returncode, result.stdout)

    def worktree_of_a_bare_repo(self, name):
        """Two such repos side by side share a parent folder, as submodules do."""
        bare, tree = os.path.join(self.board, name + ".git"), os.path.join(self.board, name + "-tree")
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(git + ["init", "-q", "--bare", bare], check=True)
        empty = subprocess.run(git + ["-C", bare, "mktree"], input="", capture_output=True, text=True, check=True)
        commit = subprocess.run(git + ["-C", bare, "commit-tree", empty.stdout.strip(), "-m", "x"],
                                capture_output=True, text=True, check=True)
        subprocess.run(git + ["-C", bare, "worktree", "add", "-q", "--detach", tree, commit.stdout.strip()], check=True)
        return tree

    def test_two_repos_whose_git_dirs_are_siblings_do_not_share_a_lock(self):
        self.call("start", "durin", "--lock", "mend:" + self.worktree_of_a_bare_repo("one"))
        result = self.call("start", "durin", "--lock", "mend:" + self.worktree_of_a_bare_repo("two"), sid="bbbb2222")

        self.assertEqual(0, result.returncode, result.stdout)

    def test_the_key_a_refusal_prints_can_be_released(self):
        tree = self.worktree_of_a_bare_repo("one")
        self.call("start", "durin", "--lock", "mend:" + tree)
        refused = self.call("start", "durin", "--lock", "mend:" + tree, sid="bbbb2222")
        printed = refused.stdout.split("release '")[1].split("'")[0]
        result = self.call("release", printed, sid="bbbb2222")

        self.assertEqual(0, result.returncode, result.stderr)

    def test_a_ticket_key_matches_whatever_its_case(self):
        self.call("start", "aule", "--lock", "tickets:jira:PSG")
        result = self.call("start", "aule", "--lock", "tickets:Jira:psg", sid="bbbb2222")

        self.assertEqual(3, result.returncode)

    def test_yt_and_youtrack_are_one_key(self):
        self.call("start", "aule", "--lock", "tickets:yt:URD")
        result = self.call("start", "aule", "--lock", "tickets:youtrack:URD", sid="bbbb2222")

        self.assertEqual(3, result.returncode)

    def test_a_pipeline_riding_a_pipeline_stays_one_run(self):
        for name in ("rhovanion", "anduin", "aule"):
            self.call("start", name)

        self.assertEqual(1, len(self.runs()))

    def test_a_long_dead_open_run_is_pruned(self):
        self.call("start", "durin")
        self.call("start", "glorfindel", sid="bbbb2222", now=T0 + 3 * 86400)

        self.assertEqual(["glorfindel"], [r["name"] for r in self.runs()])

    def test_a_subagent_call_does_not_end_a_wait(self):
        self.call("start", "durin")
        self.hook("beat", now=T0 + 5, tool="AskUserQuestion")
        payload = {"session_id": "aaaa1111", "hook_event_name": "PreToolUse", "tool_name": "Bash", "agent_id": "x"}
        self.call("beat", sid="", now=T0 + 6, stdin=json.dumps(payload))

        self.assertEqual("waiting", self.runs()[0]["state"])

    def test_a_real_sweep_does_not_join_a_leftover_dry_run(self):
        self.call("start", "moria", "--dry-run")
        self.call("start", "durin", "--lock", "mend:/r")
        other = self.call("start", "durin", "--lock", "mend:/r", sid="bbbb2222")

        self.assertEqual(3, other.returncode)

    def test_releasing_a_key_nobody_holds_fails(self):
        result = self.call("release", "mend:/nothing")

        self.assertEqual(1, result.returncode)

    def test_a_non_ascii_payload_is_read_under_a_narrow_locale(self):
        self.call("start", "durin")
        payload = json.dumps({"session_id": "aaaa1111", "hook_event_name": "PreToolUse",
                              "tool_name": "AskUserQuestion", "tool_input": "要鍛造嗎"}, ensure_ascii=False)
        env = dict(os.environ, BOARD_DIR=self.board, SWEEP_NOW=str(T0 + 5), PYTHONIOENCODING="ascii")
        subprocess.run([sys.executable, HOOK, "beat"], env=env, input=payload.encode("utf-8"), capture_output=True)

        self.assertEqual("waiting", self.runs()[0]["state"])

    def test_beat_never_fails_the_tool_call(self):
        result = self.call("beat", stdin="not json")

        self.assertEqual(0, result.returncode)


if __name__ == "__main__":
    unittest.main()
