#!/usr/bin/env python3
"""Tests for ulmo_git.py — which branches are open, and whose, on real throwaway repos."""

import os
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import ulmo_git

NOW = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)
DAY = timedelta(days=1)
ME = "me@example.com"
EVERYTHING = {"work", "personal", "unsorted"}


class RepoCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.origin, self.repo = self.root / "origin.git", self.root / "home" / "app"
        self.name = self.origin.as_posix().lower().strip("/").removesuffix(".git")
        self.git(self.root, "init", "-q", "--bare", "-b", "master", str(self.origin))
        self.git(self.root, "init", "-q", "-b", "master", str(self.repo))
        self.git(self.repo, "config", "user.email", ME)
        self.git(self.repo, "remote", "add", "origin", str(self.origin))
        self.commit("base", 90)
        self.git(self.repo, "push", "-q", "-u", "origin", "master")

    def git(self, repo, *args, at=NOW, email=ME):
        stamp = at.isoformat()
        env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_COMMITTER_NAME": "t", "GIT_AUTHOR_EMAIL": email,
               "GIT_COMMITTER_EMAIL": email, "GIT_AUTHOR_DATE": stamp, "GIT_COMMITTER_DATE": stamp}
        done = subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, env=env)
        return done.stdout.strip()

    def commit(self, name, age_days, email=ME):
        (self.repo / name).write_text(name, encoding="utf-8")
        self.git(self.repo, "add", name)
        self.git(self.repo, "commit", "-qm", f"add {name}", at=NOW - age_days * DAY, email=email)

    def branch(self, name, age_days, email=ME):
        """A branch off master with one commit, left with master checked out."""
        self.git(self.repo, "checkout", "-qb", name, "master")
        self.commit(name.replace("/", "-"), age_days, email)
        self.git(self.repo, "checkout", "-q", "master")

    def pushed_only(self, name, email):
        self.branch(name, 2, email)
        self.git(self.repo, "push", "-q", "origin", name)
        self.git(self.repo, "branch", "-D", name)

    def scan(self, category="personal", categories=EVERYTHING):
        sorting = ulmo_git.Sorting(self.root / "work", frozenset(), {"app": category})
        return ulmo_git.scan([self.root / "home"], sorting, categories, NOW)

    def rows(self, **kw):
        return {r.branch: r for r in self.scan(**kw)[0].rows}


class BranchTest(RepoCase):
    def test_a_clean_repo_with_nothing_open_has_no_rows(self):
        self.assertEqual({}, self.rows())

    def test_a_branch_is_moving_half_done_or_stale_by_its_age(self):
        for name, age in (("fresh", 1 / 48), ("half", 3), ("old", 31)):
            self.branch(name, age)
        expected = {"fresh": "moving", "half": "half", "old": "stale"}
        self.assertEqual(expected, {b: r.state for b, r in self.rows().items()})

    def test_a_branch_moves_for_one_hour(self):
        self.branch("inside", 59 / 1440)
        self.branch("outside", 61 / 1440)
        self.assertEqual({"inside": "moving", "outside": "half"}, {b: r.state for b, r in self.rows().items()})

    def test_a_branch_just_cut_is_neither_listed_nor_landed(self):
        self.git(self.repo, "branch", "just-cut")
        self.git(self.repo, "branch", "--no-track", "from-origin", "origin/master")
        self.git(self.repo, "branch", "first-name")
        self.git(self.repo, "branch", "-m", "first-name", "renamed")
        found, _ = self.scan()
        self.assertEqual(([], set()), (found.rows, found.merged["personal"]))

    def test_a_checkout_of_a_branch_that_landed_still_counts_as_landed(self):
        self.pushed_only("feat", ME)
        self.git(self.repo, "checkout", "-q", "feat")
        self.git(self.repo, "checkout", "-q", "master")
        self.git(self.repo, "merge", "-q", "--ff-only", "feat")
        self.git(self.repo, "push", "-q", "origin", "master", ":feat")
        self.assertEqual({ulmo_git.ref_of(self.name, "feat")}, self.scan()[0].merged["personal"])

    def test_work_begun_under_another_name_or_none_still_counts_as_landed(self):
        self.pushed_only("feat", ME)
        self.git(self.repo, "branch", "--no-track", "copy", "origin/feat")
        self.git(self.repo, "checkout", "-q", "--detach")
        self.commit("nameless", 2)
        self.git(self.repo, "checkout", "-qb", "named-late")
        self.git(self.repo, "checkout", "-q", "master")
        self.git(self.repo, "merge", "-q", "--no-ff", "-m", "both", "copy", "named-late")
        self.git(self.repo, "push", "-q", "origin", "master")
        expected = {ulmo_git.ref_of(self.name, b) for b in ("feat", "copy", "named-late")}
        self.assertEqual(expected, self.scan()[0].merged["personal"])

    def test_a_row_tells_what_is_ahead_and_unpushed(self):
        self.branch("feat", 3)
        self.git(self.repo, "push", "-q", "origin", "feat")
        self.git(self.repo, "checkout", "-q", "feat")
        self.commit("more", 2)
        row = self.rows()["feat"]
        self.assertEqual((2, 1, ("add more", "add feat")), (row.ahead, row.unpushed, row.subjects))

    def test_a_merged_branch_is_counted_not_listed(self):
        self.branch("landed", 3)
        self.git(self.repo, "merge", "-q", "--no-ff", "-m", "merge", "landed")
        self.git(self.repo, "push", "-q")
        found, _ = self.scan()
        self.assertEqual(([], 1), (found.rows, len(found.merged["personal"])))

    def test_a_squash_merged_branch_is_merged_even_after_master_moves_on(self):
        self.branch("squashed", 3)
        self.git(self.repo, "merge", "-q", "--squash", "squashed")
        self.git(self.repo, "commit", "-qm", "squash")
        self.commit("later", 1)
        self.git(self.repo, "push", "-q")
        found, _ = self.scan()
        self.assertEqual(([], 1), (found.rows, len(found.merged["personal"])))

    def test_a_squash_merged_branch_is_merged_even_when_its_file_changed_again(self):
        self.branch("squashed", 3)
        self.git(self.repo, "merge", "-q", "--squash", "squashed")
        self.git(self.repo, "commit", "-qm", "squash")
        (self.repo / "squashed").write_text("rewritten since", encoding="utf-8")
        self.git(self.repo, "commit", "-qam", "again")
        self.git(self.repo, "push", "-q")
        found, _ = self.scan()
        self.assertEqual(([], {f"git:{self.name}#squashed"}), (found.rows, found.merged["personal"]))

    def test_the_default_branch_is_never_offered_for_clearing(self):
        self.git(self.repo, "push", "-q", "origin", "master:dev")
        self.git(self.repo, "fetch", "-q")
        self.git(self.repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/dev")
        self.assertEqual(set(), self.scan()[0].merged["personal"])

    def test_a_branch_deleted_on_origin_is_no_longer_listed(self):
        self.pushed_only("gone", ME)
        self.git(self.origin, "branch", "-D", "gone")
        found, _ = self.scan()
        self.assertEqual(([], {f"git:{self.name}#gone": False}), (found.rows, found.gone))

    def test_a_branch_merged_then_deleted_on_origin_is_known_to_have_landed(self):
        self.pushed_only("claude/task", ME)
        self.git(self.repo, "merge", "-q", "--squash", "origin/claude/task")
        self.git(self.repo, "commit", "-qm", "squash")
        self.git(self.repo, "push", "-q")
        self.git(self.origin, "branch", "-D", "claude/task")
        self.git(self.repo, "config", "fetch.prune", "true")
        found, _ = self.scan()
        self.assertEqual(({f"git:{self.name}#claude/task": True}, set()), (found.gone, found.merged["personal"]))

    def test_a_squash_merge_taken_back_leaves_the_branch_open(self):
        self.branch("feat", 3)
        self.git(self.repo, "merge", "-q", "--squash", "feat")
        self.git(self.repo, "commit", "-qm", "squash")
        self.git(self.repo, "revert", "--no-edit", "HEAD")
        self.git(self.repo, "push", "-q")
        self.assertIn("feat", self.rows())

    def test_a_release_branch_never_pushed_is_listed(self):
        self.branch("release/2", 3)
        self.assertEqual(1, self.rows()["release/2"].ahead)

    def test_a_commit_on_master_not_pushed_is_listed(self):
        self.commit("local", 2)
        row = self.rows()["master"]
        self.assertEqual((0, 1, "half"), (row.ahead, row.unpushed, row.state))

    def test_the_newer_remote_tip_stands_for_the_branch(self):
        self.branch("feat", 3)
        self.git(self.repo, "checkout", "-q", "feat")
        self.commit("cloud", 1)
        self.git(self.repo, "push", "-q", "origin", "feat")
        self.git(self.repo, "reset", "-q", "--hard", "HEAD~1")
        row = self.rows()["feat"]
        self.assertEqual((2, 0), (row.ahead, row.unpushed))


class UncommittedTest(RepoCase):
    def touch(self, name, age_days, text="changed"):
        path = self.repo / name
        path.write_text(text, encoding="utf-8")
        stamp = (NOW - age_days * DAY).timestamp()
        os.utime(path, (stamp, stamp))

    def test_changed_and_untracked_files_make_a_row(self):
        self.touch("base", 2)
        self.touch("new", 4)
        row = self.rows()["master"]
        self.assertEqual((1, 1, NOW - 2 * DAY), (row.changed, row.untracked, row.at))

    def test_a_deleted_file_alone_takes_the_last_commit_time(self):
        (self.repo / "base").unlink()
        row = self.rows()["master"]
        self.assertEqual((1, "stale"), (row.changed, row.state))

    def test_a_linked_worktree_is_read_too(self):
        self.git(self.repo, "worktree", "add", "-q", "-b", "side", str(self.root / "side"))
        (self.root / "side" / "draft").write_text("x", encoding="utf-8")
        self.assertEqual(1, self.rows()["side"].untracked)

    def test_a_merged_branch_with_uncommitted_files_is_not_offered_for_clearing(self):
        self.git(self.repo, "checkout", "-qb", "again")
        self.touch("base", 2)
        found, _ = self.scan()
        self.assertEqual((["again"], 0), ([r.branch for r in found.rows], len(found.merged["personal"])))

    def test_two_detached_checkouts_are_two_rows(self):
        for name in ("one", "two"):
            self.git(self.repo, "worktree", "add", "-q", "--detach", str(self.root / name))
            (self.root / name / "draft").write_text("x", encoding="utf-8")
        expected = {f"(no branch) {(self.root / name).as_posix()}" for name in ("one", "two")}
        self.assertEqual(expected, set(self.rows()))


class NameTest(RepoCase):
    def test_two_projects_in_folders_of_one_name_keep_both_branches(self):
        other = self.root / "home" / "own" / "app"
        self.git(self.root, "clone", "-q", str(self.origin), str(other))
        self.git(other, "remote", "set-url", "origin", "https://example.invalid/me/app")
        self.branch("feat", 3)
        self.git(other, "branch", "feat", "master")
        self.git(other, "checkout", "-q", "feat")
        (other / "draft").write_text("x", encoding="utf-8")
        found, _ = self.scan()
        self.assertEqual((2, 2), (len(found.rows), len({r.ref for r in found.rows})))

    def test_two_clones_of_one_origin_are_one_matter(self):
        self.branch("feat", 3)
        self.git(self.repo, "push", "-q", "origin", "feat")
        self.git(self.root, "clone", "-q", str(self.origin), str(self.root / "home" / "again"))
        self.assertEqual(["feat"], [r.branch for r in self.scan()[0].rows])

    def test_an_origin_reads_the_same_however_it_is_reached(self):
        origins = ("git@host:Me/app.git", "https://u:p@ss@host/me/app", "https://token@host/me/app", "ssh://git@host:22/me/app/")
        self.assertEqual({"host/me/app"}, {ulmo_git.project_name(Path("/a/x"), o) for o in origins})

    def test_projects_that_share_a_tail_or_a_host_keep_names_apart(self):
        origins = ("git@host:alpha/web/app.git", "git@host:beta/web/app.git", "git@other:alpha/web/app.git")
        self.assertEqual(3, len({ulmo_git.project_name(Path("/a/x"), o) for o in origins}))

    def test_a_repo_with_no_full_origin_goes_by_its_path(self):
        for origin in ("", "../origin.git", "sibling.git"):
            self.assertEqual("/a/x", ulmo_git.project_name(Path("/a/x"), origin))

    def test_two_clones_each_holding_unpushed_commits_are_both_listed(self):
        again = self.root / "home" / "again"
        self.git(self.root, "clone", "-q", str(self.origin), str(again))
        self.branch("feat", 3)
        self.git(again, "checkout", "-qb", "feat")
        (again / "other").write_text("x", encoding="utf-8")
        self.git(again, "add", "other")
        self.git(again, "commit", "-qm", "other work")
        rows = self.scan()[0].rows
        self.assertEqual({"add feat", "other work"}, {r.subjects[0] for r in rows})

    def test_two_clones_each_holding_uncommitted_files_are_both_listed(self):
        again = self.root / "home" / "again"
        self.git(self.root, "clone", "-q", str(self.origin), str(again))
        for repo, count in ((self.repo, 1), (again, 2)):
            for n in range(count):
                (repo / f"draft{n}").write_text("x", encoding="utf-8")
        rows = self.scan()[0].rows
        self.assertEqual(({1, 2}, 2), ({r.untracked for r in rows}, len({r.ref for r in rows})))
        (again / "draft0").unlink()
        (again / "draft1").unlink()
        kept = [r.ref for r in self.scan()[0].rows]
        self.assertEqual([r.ref for r in rows if r.untracked == 1], kept)

    def test_a_branch_one_clone_still_works_on_is_not_offered_for_clearing(self):
        again = self.root / "home" / "again"
        self.branch("feat", 3)
        self.git(self.repo, "merge", "-q", "feat")
        self.git(self.repo, "push", "-q", "origin", "master", "feat")
        self.git(self.root, "clone", "-q", "-b", "feat", str(self.origin), str(again))
        (again / "draft").write_text("x", encoding="utf-8")
        found, _ = self.scan()
        self.assertEqual((["feat"], set()), ([r.branch for r in found.rows], found.merged["personal"]))

    def test_a_home_folder_kept_in_git_still_shows_its_projects(self):
        self.git(self.root, "init", "-q", str(self.root / "home"))
        self.assertEqual([self.root / "home", self.repo], ulmo_git.repos_under(self.root / "home"))


class OwnerTest(RepoCase):
    def test_in_a_work_repo_only_my_remote_branches_are_listed(self):
        self.pushed_only("mine", ME)
        self.pushed_only("theirs", "other@example.com")
        self.pushed_only("claude/unknown", "noreply@anthropic.com")
        found, _ = self.scan(category="work")
        self.assertEqual((["mine"], 1), ([r.branch for r in found.rows], found.unowned))

    def test_in_a_personal_repo_every_remote_branch_is_mine(self):
        self.pushed_only("claude/task", "noreply@anthropic.com")
        self.assertFalse(self.rows()["claude/task"].here)


class ScopeTest(RepoCase):
    def test_a_repo_out_of_scope_gives_no_rows(self):
        self.branch("feat", 3)
        self.assertEqual({}, self.rows(category="personal", categories={"work"}))

    def test_an_unsorted_repo_out_of_scope_is_only_counted(self):
        self.branch("feat", 3)
        found, unsorted = self.scan(category="unsorted", categories={"work"})
        self.assertEqual(([], 1), (found.rows, unsorted))

    def test_the_work_root_then_the_company_org_then_the_worklog_decide(self):
        sorting = ulmo_git.Sorting(Path("/w"), frozenset({"acme"}), {"site": "personal"})
        cases = {
            ("/w/tool", ""): "work",
            ("/h/tool", "https://github.com/Acme/tool.git"): "work",
            ("/h/tool", "git@gitlab.com:acme/group/tool.git"): "work",
            ("/h/tool", "ssh://git@host:22/acme/tool"): "work",
            ("/h/Site", "https://github.com/me/site"): "personal",
            ("/h/tool", "https://github.com/me/tool"): "unsorted",
        }
        self.assertEqual(cases, {(p, o): sorting.category(Path(p), o) for p, o in cases})


class PullCategoryTest(RepoCase):
    def test_a_pull_request_is_sorted_by_clone_then_owner_then_worklog(self):
        sorting = ulmo_git.Sorting(Path("/w"), frozenset({"acme"}), {"site": "personal"})
        cloned = {"h/me/tool": "work", "h/me/fork": "personal"}
        expected = {("h/me/tool",): "work", ("h/acme/x",): "work", ("h/me/site",): "personal", ("h/me/x", ""): "unsorted",
                    ("h/up/fork", "h/me/fork"): "personal"}
        self.assertEqual(expected, {p: sorting.category_of(p, cloned) for p in expected})

    def test_a_scan_tells_the_category_of_repos_out_of_scope_too(self):
        self.assertEqual({self.name: "work"}, self.scan("work", {"personal"})[0].categories)


class DepthTest(unittest.TestCase):
    def test_repos_are_found_three_folders_down_and_no_deeper(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            third, fourth = root / "a" / "b" / "third", root / "a" / "b" / "c" / "fourth"
            for repo in (third, fourth):
                (repo / ".git").mkdir(parents=True)
            self.assertEqual([third], ulmo_git.repos_under(root))


class TroubleTest(RepoCase):
    def test_a_folder_that_refuses_reading_is_passed_over(self):
        with mock.patch.object(Path, "is_dir", side_effect=PermissionError):
            self.assertEqual([], ulmo_git.repos_under(self.root))

    def test_an_ssh_command_of_the_users_own_is_left_alone(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("GIT_SSH_COMMAND", None)
            os.environ.pop("GIT_SSH", None)
            self.assertIn("core.sshCommand=ssh -o BatchMode=yes", ulmo_git._quiet_ssh(self.repo))
            self.git(self.repo, "config", "core.sshCommand", "ssh -i ~/.ssh/own")
            self.assertEqual((), ulmo_git._quiet_ssh(self.repo))

    def test_an_unreachable_remote_is_named_and_the_rest_still_read(self):
        self.branch("feat", 3)
        self.git(self.repo, "remote", "set-url", "origin", str(self.root / "gone"))
        found, _ = self.scan()
        self.assertEqual((["gone"], ["feat"]), ([n.rsplit("/", 1)[1] for n in found.unfetched], [r.branch for r in found.rows]))

    def test_a_shallow_clone_judges_no_branch(self):
        self.branch("feat", 3)
        self.git(self.repo, "push", "-q", "origin", "feat")
        shallow = self.root / "home" / "thin"
        self.git(self.root, "clone", "-q", "--depth", "1", "--no-single-branch", f"file://{self.origin}", str(shallow))
        sorting = ulmo_git.Sorting(self.root / "work", frozenset(), {"thin": "personal"})
        found, _ = ulmo_git.scan([shallow], sorting, EVERYTHING, NOW)
        self.assertEqual(([], ["origin"]), (found.rows, [Path(n).name for n in found.shallow]))

    def test_a_broken_repo_is_named_and_skipped(self):
        broken = self.root / "home" / "broken"
        (broken / ".git").mkdir(parents=True)
        found, _ = self.scan()
        self.assertEqual(["broken"], [Path(n).name for n in found.unread])


if __name__ == "__main__":
    unittest.main()
