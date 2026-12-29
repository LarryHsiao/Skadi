#!/usr/bin/env python3
"""Tests for ulmo.py — the verbs end to end, in a throwaway home."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import ulmo

SCRIPT = Path(__file__).resolve().parent / "ulmo.py"
NEEDS_SETTING = 3
WORK_WORDS, OWN_WORDS = "Ship the ledger", "Paint the boat"


class UlmoCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name).resolve()
        self.skadi, self.board = self.home / ".skadi", self.home / ".skadi" / "board"
        self.worklog, self.forge = self.home / "log", {}
        (self.worklog / "logs").mkdir(parents=True)
        at = datetime.now(timezone.utc) - timedelta(days=1)
        entries = [("work", "ledger", WORK_WORDS), ("personal", "boat", OWN_WORDS)]
        text = "".join(
            f"## {at + timedelta(minutes=n):%Y-%m-%dT%H:%M:%SZ} — aa\n\n[{c}] {p}\n{w}. Not pushed.\n\n"
            for n, (c, p, w) in enumerate(entries))
        (self.worklog / "logs" / "day.md").write_text(text, encoding="utf-8")
        for name in ("cleanup-dev-last-run", "nazgul-checks-last-review"):
            self.stamped(name, days=1)

    def stamped(self, name, days):
        """/preflight's record of a chore done that many days ago."""
        (self.skadi / "preflight").mkdir(parents=True, exist_ok=True)
        (self.skadi / "preflight" / name).write_text(f"{int(datetime.now().timestamp()) - days * 86400}\n", encoding="utf-8")

    def ulmo(self, *args, profile=None, draft=None, roots=None, stdio="utf-8"):
        kept = {k: v for k, v in os.environ.items()
                if k not in ("SKADI_PROFILE", "BOARD_DIR", "HANDOFF_ROOT", "WORKLOG_REPO_POINTER", "WORK_ROOT_POINTER", "HALBARAD_FORGE_FIXTURE_DIR",
                             "HALBARAD_JIRA_FIXTURE_DIR", "JIRA_API_TOKEN")}
        kept.update(HALBARAD_GH="no-gh-here", HALBARAD_GLAB="no-glab-here", BW_SERVE_URL="http://localhost:1", **self.forge)
        env = {**kept, "HOME": str(self.home), "USERPROFILE": str(self.home), "ULMO_REPO_ROOTS": roots or str(self.home / "repos"),
               "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": stdio, **({"SKADI_PROFILE": profile} if profile else {})}
        return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, encoding="utf-8",
                              env=env, input=draft if draft is None or isinstance(draft, str) else json.dumps(draft))

    def answers(self, **files):
        """Recorded forge answers; with any set, neither gh nor glab is run."""
        folder = self.home / "forge"
        folder.mkdir(exist_ok=True)
        self.forge.update(HALBARAD_FORGE_FIXTURE_DIR=str(folder), GITLAB_HOST="git.example.invalid")
        for name, held in files.items():
            (folder / f"{name}.json").write_text(json.dumps(held), encoding="utf-8")

    def ready(self, scope="all"):
        self.ulmo("set-worklog", str(self.worklog))
        self.ulmo("set-scope", scope)

    def evidence(self, profile="default"):
        return (self.skadi / "ulmo" / f"evidence-{profile}.md").read_text(encoding="utf-8")


class SettingTest(UlmoCase):
    def test_a_new_machine_is_told_both_things_it_lacks(self):
        ran = self.ulmo("gather")
        self.assertEqual(NEEDS_SETTING, ran.returncode)
        self.assertIn("needs scope: profile `default`", ran.stdout)
        self.assertIn("needs worklog: unset", ran.stdout)

    def test_once_answered_it_does_not_ask_again(self):
        self.ready()
        self.assertEqual([0, 0], [self.ulmo("gather").returncode for _ in range(2)])

    def test_a_machine_said_to_have_no_worklog_gathers_the_rest_until_it_has_one(self):
        self.ulmo("set-scope", "all")
        self.assertEqual("worklog: none\n", self.ulmo("set-worklog", "none").stdout)
        ran = self.ulmo("gather")
        self.assertEqual((0, True, True), (ran.returncode, "note: 這台沒有 worklog，只看其他來源" in ran.stdout, "worklog=0" in ran.stdout))
        self.ulmo("set-worklog", str(self.worklog))
        self.assertIn("worklog=2", self.ulmo("gather").stdout)
        (self.skadi / "worklog-repo.md").unlink()
        self.assertEqual(3, self.ulmo("gather").returncode)

    def test_none_covers_a_recorded_folder_that_is_gone(self):
        self.ulmo("set-scope", "all")
        (self.skadi / "worklog-repo.md").write_text(str(self.home / "gone"), encoding="utf-8")
        self.assertEqual(3, self.ulmo("gather").returncode)
        self.ulmo("set-worklog", "none")
        self.assertEqual(0, self.ulmo("gather").returncode)

    def test_a_folder_without_logs_is_not_recorded(self):
        ran = self.ulmo("set-worklog", str(self.home))
        self.assertEqual((1, False), (ran.returncode, (self.skadi / "worklog-repo.md").exists()))

    def test_a_worklog_that_has_moved_is_asked_for_again(self):
        self.ready()
        self.worklog.rename(self.home / "elsewhere")
        ran = self.ulmo("gather")
        self.assertEqual(NEEDS_SETTING, ran.returncode)
        self.assertIn("needs worklog: no logs/ folder", ran.stdout)

    def test_an_unknown_scope_or_verb_prints_the_usage(self):
        for args in (("gather", "mine"), ("set-scope", "mine"), ("sing",), ()):
            self.assertEqual(2, self.ulmo(*args).returncode)


class ScopeTest(UlmoCase):
    def test_work_gathers_nothing_of_ones_own(self):
        self.ulmo("set-worklog", str(self.worklog))
        for args in (("gather",), ("gather", "all"), ("gather", "personal")):
            ran = self.ulmo(*args, profile="work")
            files = "".join(p.read_text(encoding="utf-8") for p in (self.skadi / "ulmo").iterdir())
            self.assertIn(WORK_WORDS, files)
            self.assertNotIn(OWN_WORDS, files + ran.stdout)
            self.assertNotIn("boat", files + ran.stdout)

    def test_a_locked_profile_says_so_when_asked_for_more(self):
        self.ready("work")
        self.assertIn("locked to work", self.ulmo("gather", "all").stdout)

    def test_a_work_lock_is_not_lifted_by_another_answer(self):
        self.ready("work")
        ran = self.ulmo("set-scope", "all")
        self.assertEqual(1, ran.returncode)
        self.assertIn("scope=work", self.ulmo("gather").stdout)

    def test_a_company_org_and_the_work_root_make_a_repo_work(self):
        self.ready("work")
        for folder, origin in (("repos/a", "https://example.invalid/acme/a"), ("job/b", ""), ("repos/c", "")):
            repo = self.home / folder
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            if origin:
                subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", origin], check=True)
            (repo / "draft").write_text("x", encoding="utf-8")
        (self.skadi / "company-orgs.md").write_text("# orgs\n- Acme\n", encoding="utf-8")
        (self.skadi / "work-root.md").write_text(f"{self.home / 'job'}\n", encoding="utf-8")
        ran = self.ulmo("gather", roots=f"{self.home / 'repos'}{os.pathsep}{self.home / 'job'}")
        page = self.evidence()
        self.assertEqual((True, True, False), tuple(f"/{name}#" in page for name in "abc"))
        self.assertIn("抓不到最新資料，用上次抓的：example.invalid/acme/a", ran.stdout)
        self.assertIn("repo 1 個", ran.stdout)

    def test_an_entry_under_an_hour_old_is_in_hand(self):
        self.ready()
        now = f"{datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ}"
        (self.worklog / "logs" / "now.md").write_text(f"## {now} — aa\n\n[work] ledger\nBegun.\n", encoding="utf-8")
        self.ulmo("gather")
        evidence = json.loads((self.skadi / "ulmo" / "evidence-default.json").read_text(encoding="utf-8"))["evidence"]
        self.assertEqual([False, False, True], [e["moving"] for e in evidence.values()])

    def test_personal_needs_no_answer_and_an_argument_widens_it(self):
        self.ulmo("set-worklog", str(self.worklog))
        self.ulmo("gather", profile="personal")
        self.assertNotIn(WORK_WORDS, self.evidence("personal"))
        self.ulmo("gather", "all", profile="personal")
        self.assertIn(WORK_WORDS, self.evidence("personal"))


class DraftCase(UlmoCase):
    def draft(self, profile="default", **changes):
        item = {"title": "a", "why": "b", "next": "c", "group": "half", "size": "小", "ball": "你", "refs": ["w1"], **changes}
        found = next((self.skadi / "ulmo").glob(f"evidence-{profile}.json"))
        return {"gather": json.loads(found.read_text(encoding="utf-8"))["at"], "items": [item], "done": []}


class WriteTest(DraftCase):
    def test_a_good_draft_reaches_the_board(self):
        self.ready()
        self.ulmo("gather")
        ran = self.ulmo("write", draft=self.draft())
        self.assertEqual(0, ran.returncode, ran.stderr)
        manifest = json.loads((self.board / "channels.json").read_text(encoding="utf-8"))["channels"]
        self.assertEqual({"todo-personal.json", "todo-work.json"}, set(manifest))
        self.assertIn("1 [work] half a", (self.ulmo("gather"), self.evidence())[1])

    def test_a_refused_draft_writes_nothing(self):
        self.ready()
        self.ulmo("gather")
        ran = self.ulmo("write", draft=self.draft(size="huge"))
        self.assertEqual((1, False), (ran.returncode, self.board.exists()))
        self.assertIn("nothing written", ran.stderr)

    def test_write_before_gather_says_so(self):
        self.assertIn("run gather first", self.ulmo("write", draft={}).stderr)

    def test_a_lost_number_record_never_deals_a_number_twice(self):
        self.ready()
        self.ulmo("gather")
        self.ulmo("write", draft=self.draft())
        (self.skadi / "ulmo" / "next-number").unlink()
        self.ulmo("gather")
        draft = self.draft(refs=["w2"])
        draft["items"].append({**draft["items"][0], "number": 1, "refs": []})
        self.assertIn("added=[2]", self.ulmo("write", draft=draft).stdout)

    def test_a_lost_number_record_is_refused_while_a_list_is_out_of_view(self):
        self.ready()
        self.ulmo("gather")
        self.ulmo("write", draft=self.draft(refs=["w2"]))
        (self.skadi / "ulmo" / "next-number").unlink()
        self.ulmo("gather", profile="work")
        ran = self.ulmo("write", profile="work", draft=self.draft("work"))
        self.assertEqual((1, False), (ran.returncode, "Traceback" in ran.stderr))
        self.assertIn("the personal list may hold any number", ran.stderr)
        self.assertIn("from a profile not locked to work", ran.stderr)

    def test_a_broken_file_is_named(self):
        self.ready()
        self.ulmo("gather")
        draft = self.draft()
        for path, verb in ((self.board / "todo-personal.json", "write"), (self.board / "todo-personal.json", "gather"),
                           (self.skadi / "ulmo" / "evidence-default.json", "write"),
                           (self.skadi / "profiles" / "default" / "ulmo-scope.md", "gather")):
            path.parent.mkdir(parents=True, exist_ok=True)
            before = path.read_bytes() if path.exists() else None
            for text in ("{", "{}", "[]"):
                path.write_text(text, encoding="utf-8")
                ran = self.ulmo(verb, draft=draft)
                self.assertEqual((1, True, False), (ran.returncode, path.name in ran.stderr, "Traceback" in ran.stderr))
            path.write_bytes(before) if before else path.unlink()

    def test_a_work_run_leaves_the_personal_file_alone(self):
        self.ready()
        self.ulmo("gather")
        self.ulmo("write", draft=self.draft(refs=["w2"]))
        before = (self.board / "todo-personal.json").read_bytes()
        self.ulmo("gather", profile="work")
        self.assertEqual(0, self.ulmo("write", profile="work", draft=self.draft("work")).returncode)
        self.assertEqual(before, (self.board / "todo-personal.json").read_bytes())
        self.assertNotIn("boat", (self.board / "todo-work.json").read_text(encoding="utf-8"))


class WindowsConsoleTest(DraftCase):
    """A Windows pipe defaults to cp1252, which carries no Chinese either way."""

    def test_a_chinese_note_is_printed(self):
        self.ulmo("set-scope", "all")
        self.ulmo("set-worklog", "none")
        ran = self.ulmo("gather", stdio="cp1252")
        expected = (0, True)
        self.assertEqual(expected, (ran.returncode, "note: 這台沒有 worklog" in ran.stdout), ran.stderr)

    def test_a_chinese_title_is_stored_unchanged(self):
        self.ready()
        self.ulmo("gather")
        expected = "修好中文標題"
        draft = json.dumps(self.draft(title=expected), ensure_ascii=False)
        ran = self.ulmo("write", draft=draft, stdio="cp1252")
        self.assertEqual(0, ran.returncode, ran.stderr)
        held = [json.loads(f.read_text(encoding="utf-8")) for f in self.board.glob("todo-*.json")]
        self.assertIn(expected, json.dumps(held, ensure_ascii=False))


class ChoreTest(DraftCase):
    OWN = "# 我的雜事\n換船底漆 | 30 天 | 買漆 | scraped the HULL | 自己的\n對帳 | 1 天 | 開試算表 | 對帳 | 工作\n"

    def run_whole(self, *args, profile=None, **changes):
        """gather, then a draft that speaks of the entry alone; the items by title."""
        self.ulmo("gather", *args, profile=profile)
        ran = self.ulmo("write", profile=profile, draft=self.draft(profile or "default", **changes))
        self.assertEqual("", ran.stderr)
        return {i["title"]: i for f in self.board.glob("todo-*.json") for i in json.loads(f.read_text(encoding="utf-8"))["items"]}

    def own(self, text):
        (self.skadi / "ulmo").mkdir(parents=True, exist_ok=True)
        (self.skadi / "ulmo" / "chores.md").write_text(text, encoding="utf-8")

    def test_what_preflight_keeps_is_listed_when_due_and_done_once_run(self):
        self.ready()
        self.stamped("cleanup-dev-last-run", days=34)
        held = self.run_whole()
        self.assertEqual(("距上次 34 天，每 30 天一次", "/cleanup-dev", "personal"), tuple(held["清快取"][k] for k in ("why", "next", "category")))
        self.assertNotIn("檢視審查規則", held)
        self.stamped("cleanup-dev-last-run", days=0)
        self.assertNotIn("清快取", self.run_whole(number=1))

    def test_the_users_own_are_told_by_the_worklog(self):
        self.ready()
        self.own(self.OWN)
        at = datetime.now(timezone.utc) - timedelta(days=40)
        (self.worklog / "logs" / "old.md").write_text(f"## {at:%Y-%m-%dT%H:%M:%SZ} — aa\n\n[personal] boat\nScraped the hull.\n", encoding="utf-8")
        held = self.run_whole()
        self.assertEqual(("距上次 40 天，每 30 天一次", "沒有做過的紀錄，每 1 天一次"), (held["換船底漆"]["why"], held["對帳"]["why"]))
        self.assertNotIn("換船底漆", self.evidence())

    def test_a_list_of_work_never_holds_ones_own(self):
        self.ulmo("set-worklog", str(self.worklog))
        self.own(self.OWN + "看牙 | 五月 | 打電話 | 自己的\n")
        self.stamped("cleanup-dev-last-run", days=34)
        held = self.run_whole(profile="work")
        self.assertEqual({"a", "對帳", "清快取"}, set(held))
        files = "".join(p.read_text(encoding="utf-8") for p in (*self.board.glob("*.json"), *(self.skadi / "ulmo").glob("evidence-*")))
        self.assertEqual((False, False, True), ("船" in files, "看牙" in files, "第 4 行看不懂" in files))

    def test_two_profiles_on_one_machine_list_the_shared_chores_once(self):
        self.ready()
        self.stamped("cleanup-dev-last-run", days=34)
        self.run_whole()
        self.assertIn("chores=0", self.ulmo("gather", profile="work").stdout)

    def test_without_a_worklog_ones_own_say_so_and_the_shared_ones_stand(self):
        self.ulmo("set-scope", "all")
        self.ulmo("set-worklog", "none")
        self.own(self.OWN)
        self.stamped("cleanup-dev-last-run", days=34)
        self.ulmo("gather")
        self.ulmo("write", draft={**self.draft(), "items": []})
        held = {i["title"]: i["why"] for i in json.loads((self.board / "todo-personal.json").read_text(encoding="utf-8"))["items"]}
        self.assertEqual({"清快取": "距上次 34 天，每 30 天一次", "換船底漆": "這台沒有 worklog，查不到上次時間，每 30 天一次"}, held)


class PullTest(DraftCase):
    OWN, ASKED = "github.com/acme/ledger#1", "github.com/me/boat#2"

    def setUp(self):
        super().setUp()
        self.at = f"{datetime.now(timezone.utc) - timedelta(days=2):%Y-%m-%dT%H:%M:%SZ}"
        self.answers(**{"open-author": {"items": [self.found("Acme/ledger", 1)]}, "acme_ledger-1": self.single(),
                        "open-review-requested": {"items": [self.found("me/boat", 2)]}, "gl-user": {"username": "me"},
                        "gl-open-author": [], "gl-open-reviewer": []})

    def found(self, repo, number, **changes):
        return {"number": number, "title": f"title {number}", "updated_at": self.at, "user": {"login": "ann"},
                "repository_url": f"https://api.github.com/repos/{repo}", **changes}

    def single(self, **changes):
        return {"title": "title 1", "updated_at": self.at, "draft": True, "user": {"login": "me"}, "merged": False,
                "state": "open", "head": {"ref": "feat", "repo": {"full_name": "Acme/ledger"}}, **changes}

    def listed(self, scope="all"):
        """The list as filed, with the work pull request as item 1 and the other as item 2."""
        self.ready(scope)
        self.ulmo("gather")
        draft = self.draft(refs=["p1"], group="wait")
        draft["items"] += [{**draft["items"][0], "refs": ["p2"]}] if scope == "all" else []
        return self.ulmo("write", draft=draft)

    def filed(self, name):
        return json.loads((self.board / f"todo-{name}.json").read_text(encoding="utf-8"))

    def test_both_kinds_are_read_and_must_be_cited(self):
        self.ready()
        ran = self.ulmo("gather")
        self.assertIn("pulls=2", ran.stdout)
        self.assertIn(f"p1 [work] {self.OWN} yours, draft, last ", self.evidence())
        self.assertIn(f"p2 [personal] {self.ASKED} review asked of you by ann, last ", self.evidence())
        self.assertIn(f"p1 (pr:{self.OWN}) is in no item", self.ulmo("write", draft=self.draft()).stderr)

    def test_a_profile_locked_to_work_never_sees_ones_own(self):
        self.ready("work")
        ran = self.ulmo("gather")
        files = "".join(p.read_text(encoding="utf-8") for p in (self.skadi / "ulmo").iterdir())
        self.assertEqual((True, False), (self.OWN in files, "boat" in files + ran.stdout))

    def test_a_forge_that_fails_leaves_the_list_and_is_named_on_it(self):
        self.answers(**{"open-author": {}})
        self.ready()
        self.assertIn("note: 讀不到 GitHub 的 PR", self.ulmo("gather").stdout)
        self.assertEqual(0, self.ulmo("write", draft=self.draft()).returncode)
        self.assertEqual({"at": "", "unread": ["GitHub"]}, self.filed("work")["pulls"])

    def test_with_no_forge_set_up_only_the_chat_is_told(self):
        self.forge = {}
        self.ready()
        self.assertIn("note: 這台沒設定 GitHub", self.ulmo("gather").stdout)
        self.ulmo("write", draft=self.draft())
        self.assertEqual({"at": "", "unread": []}, self.filed("work")["pulls"])

    def test_one_idle_past_thirty_days_goes_to_the_foot(self):
        old = f"{datetime.now(timezone.utc) - timedelta(days=31):%Y-%m-%dT%H:%M:%SZ}"
        self.answers(**{"open-review-requested": {"items": [self.found("me/boat", 2, updated_at=old)]}})
        self.ready()
        self.ulmo("gather")
        self.ulmo("write", draft=self.draft(refs=["p1"]))
        self.assertEqual([f"{self.ASKED} · title 2"], self.filed("personal")["stale"])

    def test_an_idle_branch_with_an_open_pull_request_is_told_once(self):
        branches = [SimpleNamespace(state="stale", ref=f"git:h/r#{b}", category="work", repo="h/r", branch=b) for b in ("a", "b")]
        pulls = [("work", SimpleNamespace(ref="pr:h/r#1", branch="git:h/r#a", title="t"))]
        self.assertEqual(["h/r · b", "h/r#1 · t"], [row["title"] for row in ulmo.stale_rows(branches, pulls, pulls)])

    def test_refresh_moves_a_merged_one_to_done_and_leaves_the_rest(self):
        self.listed()
        self.answers(**{"acme_ledger-1": self.single(merged=True, state="closed"), "me_boat-2": self.single()})
        self.assertEqual("asked=2 unread=0\n", self.ulmo("refresh").stdout)
        work, own = self.filed("work"), self.filed("personal")
        self.assertEqual(([], ["PR 已合併"], [2]), (work["items"], [d["why"] for d in work["done"]], [i["number"] for i in own["items"]]))

    def test_refresh_without_an_answer_keeps_the_item_and_names_the_pull_request(self):
        self.listed()
        self.ulmo("refresh")
        own = self.filed("personal")
        self.assertEqual(([2], [self.ASKED]), ([i["number"] for i in own["items"]], own["pulls"]["unread"]))
        self.assertEqual([], self.filed("work")["pulls"]["unread"])

    def test_refresh_under_a_work_lock_never_opens_the_other_list(self):
        self.listed()
        (self.board / "todo-personal.json").write_text("{", encoding="utf-8")
        self.assertEqual("asked=1 unread=0\n", self.ulmo("refresh", profile="work").stdout)

    def test_refresh_with_nothing_to_ask_writes_nothing(self):
        ran = self.ulmo("refresh")
        self.assertEqual((0, "", False), (ran.returncode, ran.stdout, self.board.exists()))

    def test_the_next_gather_tells_how_a_listed_one_ended(self):
        self.listed()
        self.answers(**{"open-author": {"items": []}, "open-review-requested": {"items": []}, "me_boat-2": self.single()})
        for ending, changes in (("MERGED", {"merged": True}), ("closed, not merged", {"state": "closed"})):
            self.answers(**{"acme_ledger-1": self.single(**changes)})
            self.ulmo("gather")
            self.assertIn(f"pr:{self.OWN} {ending}", self.evidence())
        self.assertIn(f"pr:{self.ASKED} open, your review no longer asked", self.evidence())

    def test_a_failed_search_never_says_a_review_is_no_longer_asked(self):
        self.listed()
        self.answers(**{"open-author": {}, "me_boat-2": self.single()})
        self.ulmo("gather")
        page = self.evidence()
        self.assertEqual((True, False), (f"pr:{self.ASKED} open\n" in page, "no longer asked" in page))

    def test_refresh_reads_a_list_written_before_pull_requests_were(self):
        self.listed()
        held = self.filed("work")
        del held["pulls"]
        (self.board / "todo-work.json").write_text(json.dumps(held), encoding="utf-8")
        self.assertEqual(0, self.ulmo("refresh").returncode)
        self.assertEqual([], self.filed("work")["pulls"]["unread"])


class TicketTest(DraftCase):
    def setUp(self):
        super().setUp()
        self.jira = self.home / "jira"
        self.jira.mkdir()
        self.answers(**{"open-author": {"items": []}, "open-review-requested": {"items": []}, "gl-user": {"username": "me"},
                        "gl-open-author": [], "gl-open-reviewer": []})
        self.forge["HALBARAD_JIRA_FIXTURE_DIR"] = str(self.jira)
        self.recorded("myself", {"accountId": "me"})
        self.recorded("search", {"issues": [self.issue("AB-1"), self.issue("AB-2", "new")]})

    def recorded(self, name, held):
        (self.jira / f"{name}.json").write_text(json.dumps(held), encoding="utf-8")

    def issue(self, key, category="indeterminate", assignee="me", idle_days=2, due=None):
        at = f"{datetime.now(timezone.utc) - timedelta(days=idle_days):%Y-%m-%dT%H:%M:%SZ}"
        return {"key": key, "fields": {"summary": f"about {key}", "updated": at, "assignee": {"accountId": assignee}, "duedate": due,
                                       "status": {"name": f"{category} status", "statusCategory": {"key": category}}}}

    def pull_naming(self, key, idle_days=2):
        at = self.issue(key, idle_days=idle_days)["fields"]["updated"]
        self.answers(**{"open-review-requested": {"items": [{
            "number": 7, "title": f"{key} login", "updated_at": at, "user": {"login": "ann"},
            "repository_url": "https://api.github.com/repos/acme/ledger"}]}})

    def filed(self):
        return json.loads((self.board / "todo-work.json").read_text(encoding="utf-8"))

    def listed(self):
        self.ready("work")
        self.ulmo("gather")
        draft = self.draft(refs=["j1"])
        draft["items"].append({**draft["items"][0], "refs": ["j2"]})
        return self.ulmo("write", draft=draft)

    def test_each_ticket_is_shown_with_its_status_and_must_be_cited(self):
        self.ready("work")
        self.assertIn("jira=2", self.ulmo("gather").stdout)
        page = self.evidence()
        self.assertIn("j1 [work] AB-1 indeterminate status, begun, last ", page)
        self.assertIn("j2 [work] AB-2 new status, not begun, last ", page)
        self.assertIn("j1 (jira:AB-1) is in no item", self.ulmo("write", draft=self.draft()).stderr)

    def test_a_pull_request_naming_the_ticket_is_one_matter_with_it(self):
        self.pull_naming("AB-1")
        self.ready("work")
        self.ulmo("gather")
        self.assertIn("begun, one matter with p1, last ", self.evidence())

    def test_a_list_of_ones_own_never_asks_jira(self):
        (self.jira / "fail").write_text("asked", encoding="utf-8")
        self.ready("personal")
        ran = self.ulmo("gather")
        self.assertEqual((True, False), ("jira=0" in ran.stdout, "Jira" in ran.stdout))

    def test_jira_down_leaves_the_list_and_is_named_on_it(self):
        self.listed()
        (self.jira / "fail").write_text("HTTP 401", encoding="utf-8")
        self.assertIn("note: 讀不到 Jira 的單：HTTP 401", self.ulmo("gather").stdout)
        self.assertIn("jira:AB-1 not seen this run", self.evidence())
        draft = self.draft(number=1)
        draft["items"].append({**draft["items"][0], "number": 2})
        self.assertEqual(0, self.ulmo("write", draft=draft).returncode)
        self.assertEqual(([1, 2], ["全部"]), (sorted(i["number"] for i in self.filed()["items"]), self.filed()["tickets"]["unread"]))

    def test_with_no_login_the_board_is_told_only_once_a_ticket_is_listed(self):
        self.listed()
        del self.forge["HALBARAD_JIRA_FIXTURE_DIR"]
        told = {}
        for name in ("listed", "bare"):
            self.assertIn("note: 這台沒設定 Jira", self.ulmo("gather").stdout)
            told[name] = json.loads((self.skadi / "ulmo" / "evidence-default.json").read_text(encoding="utf-8"))["tickets"]["unread"]
            (self.board / "todo-work.json").unlink(missing_ok=True)
        self.assertEqual({"listed": ["全部"], "bare": []}, told)

    def test_a_due_date_is_shown_filed_and_keeps_an_idle_ticket_listed(self):
        due = f"{datetime.now().date() + timedelta(days=3)}"
        self.recorded("search", {"issues": [self.issue("AB-1", idle_days=40, due=due), self.issue("AB-2", idle_days=40)]})
        self.ready("work")
        self.assertIn("jira=2", self.ulmo("gather").stdout)
        self.assertIn(f"j1 [work] AB-1 indeterminate status, begun, due {due}, last ", self.evidence())
        self.ulmo("write", draft=self.draft(refs=["j1"]))
        held = self.filed()
        self.assertEqual(({"jira:AB-1": due}, "half", ["AB-2 · about AB-2"]), (held["items"][0]["dues"], held["items"][0]["group"], held["stale"]))

    def test_a_release_and_a_sprint_reach_the_evidence_and_the_board(self):
        near = f"{datetime.now().date() + timedelta(days=3)}"
        held = self.issue("AB-1", idle_days=40)
        held["fields"].update(fixVersions=[{"releaseDate": near, "released": False}], customfield_7=[{"state": "active", "endDate": f"{near}T12:00:00.000Z"}])
        self.recorded("search", {"issues": [held]})
        self.recorded("field", [{"id": "customfield_7", "schema": {"custom": "com.pyxis.greenhopper.jira:gh-sprint"}}])
        self.ready("work")
        self.ulmo("gather")
        self.assertIn(f"begun, release {near}, sprint ends {near}, last ", self.evidence())
        self.ulmo("write", draft=self.draft(refs=["j1"]))
        filed = self.filed()["items"][0]
        self.assertEqual(({"jira:AB-1": near}, {"jira:AB-1": near}, {}), (filed["releases"], filed["sprints"], filed["dues"]))

    def rewritten(self, **answers):
        """The list's one item, kept by a second run in which Jira answers so."""
        due = f"{datetime.now().date() + timedelta(days=3)}"
        self.recorded("search", {"issues": [self.issue("AB-1", due=due)]})
        self.ready("work")
        self.ulmo("gather")
        self.ulmo("write", draft=self.draft(refs=["j1"]))
        for name, held in answers.items():
            self.recorded(name.replace("__", "-"), held)
        self.ulmo("gather")
        ran = self.ulmo("write", draft=self.draft(number=1, refs=[]))
        self.assertEqual("", ran.stderr)
        return due, self.filed()["items"][0]

    def test_one_given_to_someone_else_loses_its_date_at_the_next_run(self):
        _, held = self.rewritten(search={"issues": []}, issue__AB__1=self.issue("AB-1", "new", assignee="ann", due="2027-01-05"))
        self.assertEqual(({}, {"jira:AB-1": "new status"}), (held["dues"], held["statuses"]))
        self.assertIn("no longer assigned to you", self.evidence())

    def test_one_the_search_leaves_out_takes_its_date_from_its_own_answer(self):
        _, held = self.rewritten(search={"issues": []}, issue__AB__1=self.issue("AB-1", due="2027-01-05"))
        self.assertEqual({"jira:AB-1": "2027-01-05"}, held["dues"])

    def test_with_no_answer_it_keeps_what_it_had(self):
        due, held = self.rewritten(search={"issues": []})
        self.assertEqual(({"jira:AB-1": due}, {"jira:AB-1": "indeterminate status"}), (held["dues"], held["statuses"]))

    def test_a_cited_one_keeps_its_sprint_when_the_field_is_not_told(self):
        ends = f"{datetime.now().date() + timedelta(days=3)}"
        held = self.issue("AB-1")
        held["fields"]["customfield_7"] = [{"state": "active", "endDate": f"{ends}T12:00:00.000Z"}]
        self.recorded("search", {"issues": [held]})
        self.recorded("field", [{"id": "customfield_7", "schema": {"custom": "com.pyxis.greenhopper.jira:gh-sprint"}}])
        self.ready("work")
        self.ulmo("gather")
        self.ulmo("write", draft=self.draft(refs=["j1"]))
        (self.jira / "field.json").unlink()
        self.ulmo("gather")
        self.assertEqual("", self.ulmo("write", draft=self.draft(number=1, refs=["j1"])).stderr)
        self.assertEqual({"jira:AB-1": ends}, self.filed()["items"][0]["sprints"])

    def test_an_idle_one_left_to_the_foot_takes_its_date_too(self):
        _, held = self.rewritten(search={"issues": [self.issue("AB-1", idle_days=40)]})
        self.assertEqual({}, held["dues"])

    def test_an_idle_ticket_goes_to_the_foot_unless_live_work_names_it(self):
        self.recorded("search", {"issues": [self.issue("AB-1", idle_days=31), self.issue("AB-2", idle_days=31)]})
        self.pull_naming("AB-1")
        self.ready("work")
        self.ulmo("gather")
        self.ulmo("write", draft=self.draft(refs=["j1", "p1"]))
        self.assertEqual(["AB-2 · about AB-2"], self.filed()["stale"])

    def test_an_idle_pull_request_stays_with_its_live_ticket(self):
        self.pull_naming("AB-1", idle_days=31)
        self.ready("work")
        self.ulmo("gather")
        self.assertIn("begun, one matter with p1, last ", self.evidence())

    def test_an_idle_ticket_a_late_entry_names_is_listed(self):
        self.recorded("search", {"issues": [self.issue("AB-1", idle_days=31)]})
        self.ready("work")
        log = next(self.worklog.glob("logs/*.md"))
        log.write_text(log.read_text(encoding="utf-8").replace("Ship the ledger", "Ship AB-1"), encoding="utf-8")
        self.ulmo("gather")
        self.assertIn("j1 [work] AB-1", self.evidence())

    def test_the_status_is_filed_and_an_empty_answer_counts_as_one(self):
        self.listed()
        self.assertEqual([{"jira:AB-1": "indeterminate status"}, {"jira:AB-2": "new status"}],
                         [i["statuses"] for i in sorted(self.filed()["items"], key=lambda i: i["number"])])
        self.recorded("search", {"issues": []})
        self.ulmo("gather")
        tickets = json.loads((self.skadi / "ulmo" / "evidence-default.json").read_text(encoding="utf-8"))["tickets"]
        self.assertEqual((True, []), (bool(tickets["at"]), tickets["unread"]))

    def test_refresh_closes_what_ended_or_passed_on(self):
        self.listed()
        self.recorded("issue-AB-1", self.issue("AB-1", "done"))
        self.recorded("issue-AB-2", self.issue("AB-2", assignee="ann"))
        self.assertEqual("asked=2 unread=0\n", self.ulmo("refresh").stdout)
        self.assertEqual({1: "Jira 單已結案", 2: "Jira 單已不在你名下"}, {d["number"]: d["why"] for d in self.filed()["done"]})

    def test_the_next_gather_tells_how_a_listed_one_ended(self):
        self.listed()
        self.recorded("search", {"issues": []})
        self.recorded("issue-AB-1", self.issue("AB-1", "done"))
        self.recorded("issue-AB-2", self.issue("AB-2", assignee="ann"))
        self.ulmo("gather")
        self.assertIn("jira:AB-1 FINISHED", self.evidence())
        self.assertIn("jira:AB-2 no longer assigned to you", self.evidence())


class TeamsTest(DraftCase):
    URI = "teams:///chats/19:abc@thread.v2/messages/{}"

    def setUp(self):
        super().setUp()
        self.ready("work")

    def message(self, number=1, days=2, **changes):
        at = f"{datetime.now(timezone.utc) - timedelta(days=days):%Y-%m-%dT%H:%M:%SZ}"
        return {"uri": self.URI.format(number), "from": "Ann", "where": "Care", "at": at, "text": "please look", "named": "mention", "answer": "none", **changes}

    def heard(self, *messages, **changes):
        ran = self.ulmo("teams", draft={"messages": list(messages), **changes})
        self.assertEqual(0, ran.returncode, ran.stderr)
        return ran.stdout

    def filed(self):
        return json.loads((self.board / "todo-work.json").read_text(encoding="utf-8"))

    def listed(self, *messages):
        self.heard(*messages)
        self.ulmo("gather")
        ran = self.ulmo("write", draft=self.draft(refs=[f"t{n}" for n, _ in enumerate(messages, 1)]))
        self.assertEqual(0, ran.returncode, ran.stderr)

    def test_a_message_that_names_the_user_is_shown_and_must_be_cited(self):
        self.heard(self.message(), self.message(2, named="name", answer="later"), self.message(3, answer="reply"))
        self.assertIn(" teams=2 ", self.ulmo("gather").stdout)
        page = self.evidence()
        self.assertIn("t1 [work] Ann · Care, sent ", page)
        self.assertIn("t2 [work] Ann · Care（可能是在叫你）, you wrote there later, sent ", page)
        self.assertIn("is in no item", self.ulmo("write", draft=self.draft()).stderr)

    def test_a_list_of_ones_own_never_reads_teams(self):
        self.heard(self.message(text="secret plan"))
        self.assertIn("skip: scope is personal", self.ulmo("teams-ask", "personal", profile="personal").stdout)
        self.assertEqual(1, self.ulmo("teams", "personal", profile="personal", draft={"messages": []}).returncode)
        ran = self.ulmo("gather", "personal", profile="personal")
        self.assertEqual((False, False), ("Teams" in ran.stdout, "secret plan" in self.evidence("personal")))

    def test_the_session_is_told_from_when_whom_and_which(self):
        self.assertIn("needs scope", self.ulmo("teams-ask", profile="fresh").stdout)
        (self.skadi / "vor").mkdir()
        (self.skadi / "vor" / "me.names").write_text("Lar\n\n", encoding="utf-8")
        self.listed(self.message(), self.message(2))
        self.heard(self.message(answer="reply"), self.message(2))
        lines = self.ulmo("teams-ask").stdout.splitlines()
        since = f"since={datetime.now(timezone.utc) - timedelta(days=14):%Y-%m-%dT}"
        self.assertEqual((True, ["name=Lar", f"listed={self.URI.format(2)}"]), (lines[0].startswith(since), lines[1:]))

    def test_an_answer_moves_it_to_done(self):
        self.listed(self.message())
        self.assertEqual("filed=1 closed=1\n", self.heard(self.message(answer="reaction")))
        self.assertEqual(([], ["Teams 已按表情"]), (self.filed()["items"], [d["why"] for d in self.filed()["done"]]))
        self.ulmo("gather")
        self.assertIn("## TEAMS — messages that name the user, not answered; every id must be cited\n(none)", self.evidence())

    def test_a_deleted_message_ends_its_matter(self):
        self.listed(self.message())
        self.assertEqual("filed=0 closed=1\n", self.heard(gone=[self.URI.format(1)]))
        self.assertEqual((["Teams 訊息已看不到"], ""), ([d["why"] for d in self.filed()["done"]], self.ulmo("teams-ask").stdout.partition("listed=")[2]))
        self.ulmo("gather")
        self.assertEqual([], json.loads((self.skadi / "ulmo" / "evidence-default.json").read_text(encoding="utf-8"))["teams"]["unread"])

    def test_the_next_gather_tells_how_a_listed_one_stands(self):
        self.listed(self.message(), self.message(2), self.message(3))
        self.heard(self.message(answer="reply"), self.message(2, answer="later"))
        self.ulmo("gather")
        page = self.evidence()
        self.assertIn("Teams Ann · Care answered; Teams Ann · Care you wrote there later; Teams Ann · Care not seen this run", page)
        teams = json.loads((self.skadi / "ulmo" / "evidence-default.json").read_text(encoding="utf-8"))["teams"]
        self.assertEqual((True, ["1 則"]), (bool(teams["at"]), teams["unread"]))

    def test_a_message_naming_a_ticket_and_its_pull_request_is_one_matter(self):
        jira = self.home / "jira"
        jira.mkdir()
        (jira / "myself.json").write_text('{"accountId": "me"}', encoding="utf-8")
        idle = f"{datetime.now(timezone.utc) - timedelta(days=40):%Y-%m-%dT%H:%M:%SZ}"
        rows = [{"key": key, "fields": {"summary": "s", "updated": idle, "assignee": {"accountId": "me"},
                                        "status": {"name": "Doing", "statusCategory": {"key": "indeterminate"}}}} for key in ("AB-1", "AB-2")]
        (jira / "search.json").write_text(json.dumps({"issues": rows}), encoding="utf-8")
        self.answers(**{"open-author": {"items": []}, "gl-user": {"username": "me"}, "gl-open-author": [], "gl-open-reviewer": [],
                        "open-review-requested": {"items": [{"number": 7, "title": "AB-1 x", "updated_at": self.message()["at"], "user": {"login": "ann"},
                                                             "repository_url": "https://api.github.com/repos/acme/ledger"}]}})
        self.forge["HALBARAD_JIRA_FIXTURE_DIR"] = str(jira)
        link = "https://github.com/Acme/ledger/pull/7"
        self.heard(self.message(text=f"AB-1 {link}?"), self.message(2, text=link), self.message(3, text="AB-1 or AB-2?"))
        self.ulmo("gather")
        held = json.loads((self.skadi / "ulmo" / "evidence-default.json").read_text(encoding="utf-8"))["evidence"]
        self.assertEqual({"t1": ["p1", "j1"], "t2": ["p1"], "t3": []}, {t: held[t]["with"] for t in ("t1", "t2", "t3")})

    def test_a_reading_that_failed_is_named_and_the_list_stands(self):
        self.listed(self.message())
        told = {}
        for silence in ("unread", "absent"):
            self.assertEqual(0, self.ulmo("teams", draft={silence: "no consent"}).returncode)
            told[silence] = "no consent" in self.ulmo("gather").stdout
            self.assertEqual(0, self.ulmo("write", draft=self.draft(number=1, refs=[])).returncode)
            self.assertEqual((1, ["全部"]), (len(self.filed()["items"]), self.filed()["teams"]["unread"]))
        self.assertEqual({"unread": True, "absent": True}, told)

    def test_no_reading_or_an_old_one_is_told_in_the_chat(self):
        self.assertIn("note: 這次沒有讀 Teams：一小時內沒有讀過", self.ulmo("gather").stdout)
        self.heard(self.message())
        path = self.skadi / "ulmo" / "teams-default.json"
        held = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps({**held, "at": self.message()["at"]}), encoding="utf-8")
        ran = self.ulmo("gather")
        self.assertEqual((True, True), ("note: 這次沒有讀 Teams" in ran.stdout, " teams=0 " in ran.stdout))
        self.ulmo("write", draft=self.draft())
        self.assertEqual({"at": "", "unread": []}, self.filed()["teams"])

    def test_a_search_cut_short_is_told_on_the_board(self):
        self.heard(cut=True)
        self.assertIn("note: Teams 的訊息太多，只看了一部分", self.ulmo("gather").stdout)

    def test_a_bad_reading_is_refused_whole(self):
        for bad, expected in (("{", "not JSON"), ([], "must be an object"), ({"messages": [self.message(answer="maybe")]}, "`answer` must be one of")):
            ran = self.ulmo("teams", draft=bad)
            self.assertEqual((1, True), (ran.returncode, expected in ran.stderr), ran.stderr)
        self.assertFalse((self.skadi / "ulmo" / "teams-default.json").exists())


if __name__ == "__main__":
    unittest.main()
