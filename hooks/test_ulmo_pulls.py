#!/usr/bin/env python3
"""Tests for ulmo_pulls.py — which pull requests are the user's to know of, on recorded answers."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import ulmo_pulls
from halbarad_forge import EXIT_NOT_CONFIGURED, ForgeFailure

HOST = "git.example.invalid"
AT = "2026-12-27T10:00:00Z"


def found(number, repo="Acme/App", **changes):
    """One row of GitHub's search."""
    return {"number": number, "title": f"t{number}", "updated_at": AT, "draft": False, "user": {"login": "ann"},
            "repository_url": f"https://api.github.com/repos/{repo}", **changes}


def pull(head="feat", source="Acme/App", **changes):
    """GitHub's answer for one pull request."""
    return {"title": "t", "updated_at": AT, "draft": False, "user": {"login": "me"}, "merged": False, "state": "open",
            "head": {"ref": head, "repo": {"full_name": source} if source else None}, **changes}


def merge_request(iid, **changes):
    return {"iid": iid, "project_id": 5, "title": f"m{iid}", "updated_at": AT, "state": "opened", "draft": False,
            "author": {"username": "bob"}, "references": {"full": f"Team/Sub/Web!{iid}"}, "source_branch": "fix",
            "source_project_id": 5, "target_project_id": 5, **changes}


class ForgeCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = mock.patch.dict(os.environ, {"HALBARAD_FORGE_FIXTURE_DIR": self.tmp.name, "GITLAB_HOST": HOST})
        env.start()
        self.addCleanup(env.stop)
        ulmo_pulls.gitlab_host.cache_clear()
        self.addCleanup(ulmo_pulls.gitlab_host.cache_clear)
        self.answers(**{"open-author": {"items": []}, "open-review-requested": {"items": []}, "gl-user": {"username": "me"},
                        "gl-open-author": [], "gl-open-reviewer": []})

    def answers(self, **files):
        for name, held in files.items():
            (Path(self.tmp.name) / f"{name}.json").write_text(json.dumps(held), encoding="utf-8")

    def pulls(self):
        return {p.ref: p for p in ulmo_pulls.open_pulls().pulls}


class GithubTest(ForgeCase):
    def test_ones_own_carries_its_branch_and_an_asked_review_its_author(self):
        self.answers(**{"open-author": {"items": [found(1)]}, "open-review-requested": {"items": [found(2)]},
                        "acme_app-1": pull()})
        own, asked = self.pulls().values()
        self.assertEqual(("pr:github.com/acme/app#1", True, "git:github.com/acme/app#feat"), (own.ref, own.mine, own.branch))
        self.assertEqual(("pr:github.com/acme/app#2", False, "ann", ""), (asked.ref, asked.mine, asked.author, asked.branch))

    def test_ones_own_that_one_also_reviews_is_told_once(self):
        self.answers(**{"open-author": {"items": [found(1)]}, "open-review-requested": {"items": [found(1)]}, "acme_app-1": pull()})
        self.assertEqual([True], [p.mine for p in self.pulls().values()])

    def test_a_repo_that_will_not_be_read_alone_costs_the_branch_only(self):
        self.answers(**{"open-author": {"items": [found(1, draft=True)]}})
        self.assertEqual([("t1", True, True, "")], [(p.title, p.mine, p.draft, p.branch) for p in self.pulls().values()])

    def test_a_fork_names_its_own_project_and_a_deleted_one_none(self):
        self.answers(**{"open-author": {"items": [found(1), found(2)]}, "acme_app-1": pull(source="Me/App"),
                        "acme_app-2": pull(source=None)})
        expected = [("github.com/me/app", "git:github.com/me/app#feat"), ("", "")]
        self.assertEqual(expected, [(p.branch_project, p.branch) for p in self.pulls().values()])


class GitlabTest(ForgeCase):
    def test_a_review_already_given_is_not_waited_for(self):
        states = ("unreviewed", "review_started", "reviewed", "approved", "requested_changes")
        self.answers(**{"gl-open-reviewer": [merge_request(n) for n in range(len(states))],
                        **{f"gl-5-{n}-reviewers": [{"user": {"username": "me"}, "state": s}, {"user": {"username": "x"}, "state": "approved"}]
                           for n, s in enumerate(states)}})
        self.assertEqual({f"mr:{HOST}/team/sub/web!0", f"mr:{HOST}/team/sub/web!1"}, set(self.pulls()))

    def test_ones_own_carries_its_branch_unless_it_comes_from_a_fork(self):
        self.answers(**{"gl-open-author": [merge_request(1), merge_request(2, source_project_id=9)]})
        self.assertEqual([f"git:{HOST}/team/sub/web#fix", ""], [p.branch for p in self.pulls().values()])


class FailureTest(ForgeCase):
    def test_one_forge_failing_leaves_the_other(self):
        self.answers(**{"open-author": {"odd": 1}, "gl-open-author": [merge_request(1)]})
        met = ulmo_pulls.open_pulls()
        self.assertEqual((1, ["GitHub"], {}), (len(met.pulls), list(met.unread), met.absent))

    def test_a_forge_this_machine_cannot_ask_is_absent_not_unread(self):
        lacking = mock.Mock(side_effect=ForgeFailure("glab not found on PATH", EXIT_NOT_CONFIGURED))
        with mock.patch.object(ulmo_pulls, "_gitlab_open", lacking):
            met = ulmo_pulls.open_pulls()
        self.assertEqual(({}, ["GitLab"]), (met.unread, list(met.absent)))


    def test_a_gh_with_no_login_is_absent(self):
        lacking = mock.Mock(side_effect=ForgeFailure("To get started with GitHub CLI, please run:  gh auth login"))
        with mock.patch.object(ulmo_pulls, "_github_open", lacking):
            met = ulmo_pulls.open_pulls()
        self.assertEqual(({}, ["GitHub"]), (met.unread, list(met.absent)))

    def test_only_a_full_search_says_a_pull_request_was_left_out(self):
        ref = "pr:github.com/acme/app#9"
        for answer, expected in (({"items": []}, True), ({"items": [], "incomplete_results": True}, False),
                                 ({"items": [], "total_count": 101}, False), ({"odd": 1}, False)):
            self.answers(**{"open-review-requested": answer})
            self.assertEqual(expected, ulmo_pulls.open_pulls().leaves_out(ref), answer)

    def test_a_gitlab_page_filled_to_the_limit_is_not_a_full_search(self):
        self.answers(**{"gl-open-author": [merge_request(n) for n in range(100)]})
        self.assertEqual(["GitHub"], ulmo_pulls.open_pulls().whole)


class StandingTest(ForgeCase):
    def test_each_is_asked_for_by_name(self):
        self.answers(**{"acme_app-1": pull(merged=True, state="closed"), "acme_app-2": pull(state="closed"), "acme_app-3": pull(),
                        "gl-team_sub_web-4": merge_request(4, state="merged"), "gl-team_sub_web-5": merge_request(5, state="closed")})
        refs = [f"pr:github.com/acme/app#{n}" for n in (1, 2, 3)] + [f"mr:{HOST}/team/sub/web!{n}" for n in (4, 5)]
        standing, unread = ulmo_pulls.standing(refs)
        self.assertEqual((["merged", "closed", "open", "merged", "closed"], []), ([standing[r].state for r in refs], unread))

    def test_a_host_written_as_an_address_is_the_same_host(self):
        self.answers(**{"gl-team_sub_web-4": merge_request(4)})
        ref = f"mr:{HOST}/team/sub/web!4"
        with mock.patch.dict(os.environ, {"GITLAB_HOST": f"https://{HOST}/"}):
            ulmo_pulls.gitlab_host.cache_clear()
            self.assertEqual([ref], list(ulmo_pulls.standing([ref])[0]))

    def test_what_does_not_answer_is_named(self):
        refs = ["pr:github.com/acme/gone#1", "mr:other.example.invalid/a/b!2"]
        self.assertEqual(({}, refs), ulmo_pulls.standing(refs))


if __name__ == "__main__":
    unittest.main()
