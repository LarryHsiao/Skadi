#!/usr/bin/env python3
"""Offline tests for pr-review-collect.py: counting rules, size, buckets, cache.

Run: python3 hooks/test_pr_review_collect.py
The forge is never reached: classification tests feed normalized records, and
the end-to-end tests put stub `gh` / `glab` scripts on PATH.
"""
import importlib.util
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "pr-review-collect.py"
_spec = importlib.util.spec_from_file_location("pr_review_collect", SCRIPT)
prc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(prc)

OPERATOR = "larry"
VERDICT = (
    "> ▰▰▱ **Hold** — two flaws stand\n\n"
    "## Worth keeping\n- `a.dart` — clean seam\n\n"
    "## To pass\n\n"
    "### Blocker\n- `lib/login.dart` — token expiry not retried\n  - Fix: retry once\n\n"
    "### Nice to have\n- `lib/a.dart` — name the literal\n  - Fix: const\n"
    "- `lib/b.dart` — guard empty list\n  - Fix: firstOrNull\n"
    "- `lib/c.dart` — split method\n  - Fix: extract\n\n"
    "### Nit\n- `lib/d.dart` — typo\n  - Fix: rename\n"
)
BLESS = "> **All resolve** — every row mended\n"


def raw(state="merged", files=None, threads=(), comments=(), reviews=()):
    return {
        "state": state,
        "author": OPERATOR,
        "size": None,
        "files": files if files is not None else [{"path": "lib/a.dart", "additions": 30, "deletions": 10}],
        "threads": list(threads),
        "comments": list(comments),
        "reviews": list(reviews),
    }


def thread(author="danny", bot=False, path="lib/a.dart", line=3, body="why?"):
    return {"author": author, "bot": bot, "path": path, "line": line, "body": body}


def comment(author="danny", bot=False, body="note", created_at="2026-12-01T00:00:00Z"):
    return {"author": author, "bot": bot, "body": body, "created_at": created_at}


def review(author="danny", bot=False, body="", state="COMMENTED", inline=0):
    return {"author": author, "bot": bot, "body": body, "state": state, "inline": inline}


class Classify(unittest.TestCase):
    def test_case1_no_comments(self):
        expected = {"human": 0, "verdicts": 0, "size": 40}
        rec = prc.classify(raw())
        self.assertEqual(expected, {"human": len(rec["human"]), "verdicts": len(rec["verdicts"]), "size": rec["size"]})

    def test_case2_danny_inline_plus_summary_and_mithrandir_verdict(self):
        r = raw(
            threads=[thread(line=1), thread(line=2), thread(line=3)],
            comments=[comment(author=OPERATOR, body=VERDICT)],
            reviews=[review(body="see comments above", inline=3)],
        )
        rec = prc.classify(r)
        expected_rows = [("blocker", 1), ("nice", 3), ("nit", 1)]
        severities = [row["severity"] for row in rec["verdicts"][0]["rows"]]
        self.assertEqual(3, len(rec["human"]))
        self.assertEqual(expected_rows, [(s, severities.count(s)) for s in ("blocker", "nice", "nit")])

    def test_case3_bless_is_not_a_verdict_and_verdicts_keep_order(self):
        second = "> ▰▱▱ **Hold** — one stands\n\n## To pass\n\n### Blocker\n- `x` — y\n  - Fix: z\n"
        r = raw(comments=[
            comment(author=OPERATOR, body=second, created_at="2026-12-03T00:00:00Z"),
            comment(author=OPERATOR, body=VERDICT, created_at="2026-12-01T00:00:00Z"),
            comment(author=OPERATOR, body=BLESS, created_at="2026-12-04T00:00:00Z"),
        ])
        expected = [5, 1]
        self.assertEqual(expected, [len(v["rows"]) for v in prc.classify(r)["verdicts"]])

    def test_worth_lines_add_no_rows_and_keep_severities(self):
        with_worth = (
            "## To pass\n\n"
            "### Nice to have\n- `lib/a.dart` — no retry cap\n  - Fix: cap at 3\n"
            "  - Worth: fix now — every offline user hits it; 1 file\n"
            "- `lib/b.dart` — three similar sums\n  - Fix: extract\n"
            "  - Worth: separate ticket — results are right today; 4 files\n\n"
            "### Nit\n- `lib/c.dart` — vague public name\n  - Fix: rename\n"
            "  - Worth: can skip — no behaviour change; 12 call sites\n"
        )
        expected = [
            {"severity": "nice", "text": "`lib/a.dart` — no retry cap"},
            {"severity": "nice", "text": "`lib/b.dart` — three similar sums"},
            {"severity": "nit", "text": "`lib/c.dart` — vague public name"},
        ]
        self.assertEqual(expected, prc.to_pass_rows(with_worth))

    def test_case4_approved_summary_not_counted(self):
        expected = 0
        rec = prc.classify(raw(reviews=[review(body="LGTM 👍", state="APPROVED")]))
        self.assertEqual(expected, len(rec["human"]))

    def test_r2_commented_summary_without_inline_counts_once(self):
        expected = 1
        rec = prc.classify(raw(reviews=[review(body="the retry loop never ends", state="CHANGES_REQUESTED")]))
        self.assertEqual(expected, len(rec["human"]))

    def test_case5_non_defect_standalone_comment_still_counts(self):
        expected = 1
        rec = prc.classify(raw(comments=[comment(body="can you rebase? thanks")]))
        self.assertEqual(expected, len(rec["human"]))

    def test_case6_bots_excluded(self):
        r = raw(
            threads=[thread(author="copilot-pull-request-reviewer", bot=True)] * 6,
            comments=[comment(author="codecov", bot=True)],
        )
        expected = 0
        self.assertEqual(expected, len(prc.classify(r)["human"]))

    def test_case7_thread_with_replies_counts_once(self):
        expected = 1
        rec = prc.classify(raw(threads=[thread()]))
        self.assertEqual(expected, len(rec["human"]))

    def test_case8_operator_reply_not_counted(self):
        r = raw(comments=[comment(author=OPERATOR, body="已處理 [`abc1234`](u)\n\n(Reply to u)")],
                threads=[thread(author=OPERATOR)])
        expected = 0
        self.assertEqual(expected, len(prc.classify(r)["human"]))

    def test_case9_merge_verdict_without_to_pass_is_reviewed_with_zero(self):
        body = "> ▰▰▰ **Merge** — sound\n\n## Worth keeping\n- `a` — b\n"
        rec = prc.classify(raw(comments=[comment(author=OPERATOR, body=body)]))
        expected = [0]
        self.assertEqual(expected, [len(v["rows"]) for v in rec["verdicts"]])

    def test_group_heading_with_suffix_still_sets_severity(self):
        body = ("> ▰▱▱ **Hold** — x\n\n## To pass\n\n### Blocker (2)\n- `a` — b\n- `c` — d\n\n"
                "## Reasoning\n- not a row\n")
        expected = ["blocker", "blocker"]
        rows = prc.to_pass_rows(body)
        self.assertEqual(expected, [r["severity"] for r in rows])

    def test_human_item_keeps_path_line_and_truncated_body(self):
        rec = prc.classify(raw(threads=[thread(body="x" * 900)]))
        item = rec["human"][0]
        expected = ("thread", "lib/a.dart", 3, prc.BODY_LIMIT)
        self.assertEqual(expected, (item["kind"], item["path"], item["line"], len(item["body"])))


class Size(unittest.TestCase):
    def test_generated_and_lock_files_excluded(self):
        files = [
            {"path": "lib/a.dart", "additions": 20, "deletions": 10},
            {"path": "pubspec.lock", "additions": 900, "deletions": 400},
            {"path": "lib/model.g.dart", "additions": 300, "deletions": 0},
            {"path": "lib/model.freezed.dart", "additions": 200, "deletions": 0},
            {"path": "lib/l10n/app_localizations_ja.dart", "additions": 80, "deletions": 0},
            {"path": "ios/Podfile.lock", "additions": 50, "deletions": 50},
        ]
        expected = 30
        self.assertEqual(expected, prc.classify(raw(files=files))["size"])

    def test_forge_total_minus_excluded_when_files_are_paged(self):
        r = raw(files=[{"path": "yarn.lock", "additions": 100, "deletions": 0}])
        r["size"] = 350
        expected = 250
        self.assertEqual(expected, prc.classify(r)["size"])


def human_item(path="lib/a.dart", line=3, body="why?"):
    return {"kind": "thread", "path": path, "line": line, "body": body}


def row(severity="nice", text="`lib/a.dart` — name the literal"):
    return {"severity": severity, "text": text}


def record(size=50, state="merged", human=(), verdicts=(), groups=None):
    rec = {"state": state, "size": size, "human": list(human),
           "verdicts": [{"created_at": f"2026-12-0{i + 1}T00:00:00Z", "rows": list(rows)} for i, rows in enumerate(verdicts)]}
    if groups is not None:
        rec["groups"] = groups
    return rec


class Summary(unittest.TestCase):
    def test_bucket_boundaries(self):
        expected = ["small", "medium", "medium", "large"]
        self.assertEqual(expected, [prc.bucket(n) for n in (199, 200, 400, 401)])

    def test_case10_open_and_closed_counted_but_not_averaged(self):
        prs = {
            "a": record(human=[human_item()] * 2, groups=[{"human": [0], "rows": []}, {"human": [1], "rows": []}]),
            "b": record(state="open", human=[human_item()] * 9),
            "c": record(state="closed", human=[human_item()] * 9),
        }
        summary = prc.summarize(prs, failed=1)
        expected = {"open": 1, "closed": 1, "failed": 1, "small_n": 1, "small_unique": 2}
        actual = {"open": summary["open"], "closed": summary["closed"], "failed": summary["failed"],
                  "small_n": summary["buckets"]["small"]["prs"], "small_unique": summary["buckets"]["small"]["unique"]}
        self.assertEqual(expected, actual)

    def test_groups_split_by_source_and_take_the_highest_severity(self):
        rec = record(300, human=[human_item(), human_item()],
                     verdicts=[[row("nice"), row("nit")], [row("blocker")]],
                     groups=[{"human": [0], "rows": [[0, 0], [1, 0]]},   # both; nice + blocker -> blocker
                             {"human": [1], "rows": []},                 # human only
                             {"human": [], "rows": [[0, 1]]}])           # mithrandir only; nit
        medium = prc.summarize({"a": rec, "b": record(300, groups=[])}, failed=0)["buckets"]["medium"]
        expected = {"prs": 2, "reviewed": 1, "judged": 2, "unique": 3, "human_only": 1, "mithrandir_only": 1,
                    "both": 1, "severity": {"blocker": 1, "nice": 0, "nit": 1}}
        self.assertEqual(expected, medium)

    def test_merged_pr_waiting_on_the_judge_is_pending_and_not_judged(self):
        prs = {"a": record(10, human=[human_item()], verdicts=[[row()]])}
        summary = prc.summarize(prs, failed=0)
        expected = (1, 1, 0, 0)
        all_ = summary["buckets"]["all"]
        self.assertEqual(expected, (summary["pending"], all_["prs"], all_["judged"], all_["unique"]))


JUDGE_STUB = """#!/usr/bin/env python3
import os, sys, time
prompt = sys.stdin.read()
time.sleep(float(os.environ.get("JUDGE_SLEEP") or 0))
with open(os.environ["JUDGE_CALLS"], "a", encoding="utf-8") as fh:
    fh.write(prompt + "\\n=====\\n")
if os.environ.get("JUDGE_FAIL"):
    sys.exit(3)
sys.stdout.write(os.environ.get("JUDGE_REPLY", ""))
"""


class Judge(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        stub = root / "judge.py"
        stub.write_text(JUDGE_STUB, encoding="utf-8")
        self.calls = root / "judge-calls.log"
        self.saved = {k: os.environ.get(k)
                      for k in ("PR_REVIEW_JUDGE_CMD", "JUDGE_CALLS", "JUDGE_REPLY", "JUDGE_FAIL", "JUDGE_SLEEP")}
        os.environ.update(PR_REVIEW_JUDGE_CMD=f'"{sys.executable}" "{stub}"', JUDGE_CALLS=str(self.calls),
                          JUDGE_REPLY="", JUDGE_FAIL="")

    def tearDown(self):
        for key, value in self.saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.tmp.cleanup()

    def judge(self, records, reply="", fail=False):
        os.environ.update(JUDGE_REPLY=reply, JUDGE_FAIL="1" if fail else "")
        return prc.judge_records(records)

    def prompts(self):
        return self.calls.read_text(encoding="utf-8").split("\n=====\n")[:-1] if self.calls.exists() else []

    def test_nothing_to_overlap_needs_no_judge(self):
        recs = {"a": record(human=[human_item(), human_item()], verdicts=[[]]),
                "b": record(verdicts=[[row(), row()]])}
        pending = self.judge(recs)
        expected = (0, 0, 2, 2)
        self.assertEqual(expected, (pending, len(self.prompts()), len(recs["a"]["groups"]), len(recs["b"]["groups"])))

    def test_union_across_two_verdicts(self):
        recs = {"a": record(verdicts=[[row("nice", "`x` — retry missing"), row("nit")], [row("blocker", "`x` — refresh fails")]])}
        self.judge(recs, reply='{"groups": [["M1", "M3"], ["M2"]]}')
        expected = [{"human": [], "rows": [[0, 0], [1, 0]]}, {"human": [], "rows": [[0, 1]]}]
        self.assertEqual(expected, recs["a"]["groups"])

    def test_cross_source_overlap(self):
        recs = {"a": record(human=[human_item(body="token 過期沒有重試"), human_item(body="rebase?")],
                            verdicts=[[row("blocker", "`lib/login.dart` — token expiry not retried")]])}
        self.judge(recs, reply='Here you go:\n{"groups": [["H1", "M1"], ["H2"]]}\n')
        expected = [{"human": [0], "rows": [[0, 0]]}, {"human": [1], "rows": []}]
        self.assertEqual(expected, recs["a"]["groups"])

    def test_prompt_labels_carry_place_severity_and_review(self):
        recs = {"a": record(human=[human_item(path="lib/login.dart", line=42, body="token\n過期")],
                            verdicts=[[row("blocker", "`lib/login.dart` — retry")]])}
        self.judge(recs, reply='{"groups": [["H1"], ["M1"]]}')
        prompt = self.prompts()[0]
        expected = (True, True)
        self.assertEqual(expected, ("H1 [lib/login.dart:42] token 過期" in prompt,
                                    "M1 [review 1 · blocker] `lib/login.dart` — retry" in prompt))

    def test_invalid_replies_leave_the_pr_pending(self):
        replies = ['{"groups": [["H1"]]}',                    # M1 missing
                   '{"groups": [["H1", "M1"], ["M1"]]}',      # M1 twice
                   '{"groups": [["H1"], ["M1"], ["M9"]]}',    # unknown key
                   '{"groups": [["H1", "M1"], []]}',          # empty group
                   '{"groups": [["H1"], [1]]}',               # non-string key
                   '{"groups": [["H1"], [["M1"]]]}',          # nested list
                   '{"groups": "H1 M1"}',                     # groups not a list
                   '[["H1", "M1"]]',                          # top-level list
                   'I could not decide.']                     # no JSON
        outcomes = []
        for reply in replies:
            recs = {"a": record(human=[human_item()], verdicts=[[row()]])}
            outcomes.append((self.judge(recs, reply=reply), "groups" in recs["a"]))
        expected = [(1, False)] * len(replies)
        self.assertEqual(expected, outcomes)

    def test_judge_timeout_leaves_the_pr_pending(self):
        recs = {"a": record(human=[human_item()], verdicts=[[row()]])}
        os.environ["JUDGE_SLEEP"] = "3"
        with unittest.mock.patch.object(prc, "JUDGE_TIMEOUT_SECONDS", 1):
            outcome = (self.judge(recs, reply='{"groups": [["H1", "M1"]]}'), "groups" in recs["a"])
        expected = (1, False)
        self.assertEqual(expected, outcome)

    def test_file_level_finding_shows_its_path_without_line(self):
        recs = {"a": record(human=[human_item(path="lib/a.dart", line=0, body="split this file")],
                            verdicts=[[row()]])}
        self.judge(recs, reply='{"groups": [["H1"], ["M1"]]}')
        expected = "H1 [lib/a.dart] split this file"
        self.assertIn(expected, self.prompts()[0])

    def test_judge_command_failure_leaves_the_pr_pending(self):
        recs = {"a": record(human=[human_item()], verdicts=[[row()]])}
        expected = (1, False)
        self.assertEqual(expected, (self.judge(recs, fail=True), "groups" in recs["a"]))

    def test_judged_and_open_prs_are_not_sent_again(self):
        recs = {"a": record(human=[human_item()], verdicts=[[row()]], groups=[{"human": [0], "rows": [[0, 0]]}]),
                "b": record(state="open", human=[human_item()], verdicts=[[row()]])}
        self.judge(recs, reply='{"groups": [["H1", "M1"]]}')
        expected = (0, False)
        self.assertEqual(expected, (len(self.prompts()), "groups" in recs["b"]))


GH_PAYLOAD = {"data": {"repository": {"pullRequest": {
    "state": "MERGED", "author": {"login": OPERATOR}, "additions": 120, "deletions": 30,
    "files": {"nodes": [{"path": "lib/a.dart", "additions": 100, "deletions": 30},
                        {"path": "pubspec.lock", "additions": 20, "deletions": 0}]},
    "reviewThreads": {"nodes": [{"path": "lib/a.dart", "line": 4, "comments": {"nodes": [
        {"author": {"login": "danny", "__typename": "User"}, "body": "off by one"}]}}]},
    "comments": {"nodes": [
        {"author": {"login": OPERATOR, "__typename": "User"}, "body": VERDICT, "createdAt": "2026-12-01T00:00:00Z"},
        {"author": {"login": "sonarcloud", "__typename": "Bot"}, "body": "quality gate", "createdAt": "2026-12-01T00:00:00Z"}]},
    "reviews": {"nodes": [{"author": {"login": "danny", "__typename": "User"}, "state": "COMMENTED",
                           "body": "", "comments": {"totalCount": 1}}]},
}}}}


class Normalize(unittest.TestCase):
    def test_github_payload(self):
        rec = prc.classify(prc.github_raw(GH_PAYLOAD))
        expected = ("merged", 130, 1, 5)
        self.assertEqual(expected, (rec["state"], rec["size"], len(rec["human"]), len(rec["verdicts"][0]["rows"])))

    def test_gitlab_payload(self):
        mr = {"state": "opened", "author": {"username": OPERATOR}}
        discussions = [
            {"notes": [{"system": False, "author": {"username": "danny"}, "body": "rename",
                        "position": {"new_path": "lib/a.dart", "new_line": 9}, "created_at": "t"}]},
            {"notes": [{"system": False, "author": {"username": OPERATOR}, "body": VERDICT, "created_at": "t"}]},
            {"notes": [{"system": True, "author": {"username": OPERATOR}, "body": "added 1 commit", "created_at": "t"}]},
            {"notes": [{"system": False, "author": {"username": "project_42_bot_ab12"}, "body": "pipeline", "created_at": "t"}]},
        ]
        diffs = [{"new_path": "lib/a.dart", "old_path": "lib/a.dart", "diff": "@@ -1,2 +1,3 @@\n-a\n+b\n+c\n d\n"},
                 {"new_path": "package-lock.json", "old_path": "package-lock.json", "diff": "@@ -1 +1 @@\n-x\n+y\n"}]
        rec = prc.classify(prc.gitlab_raw(mr, discussions, diffs))
        expected = ("open", 3, [("thread", "lib/a.dart", 9)], 5)
        human = [(h["kind"], h["path"], h["line"]) for h in rec["human"]]
        self.assertEqual(expected, (rec["state"], rec["size"], human, len(rec["verdicts"][0]["rows"])))


class Run(unittest.TestCase):
    def test_child_output_is_read_as_utf8_whatever_the_locale(self):
        # gh and glab write UTF-8; the parent's locale (cp1252/cp950 on Windows) must not decide.
        expected = "> ▰▰▱ **Hold** 已處理"
        cmd = [sys.executable, "-c", f"import sys; sys.stdout.buffer.write({expected!r}.encode('utf-8'))"]
        self.assertEqual(expected, prc._run(cmd))


GH_STUB = """#!/usr/bin/env python3
import os, sys
with open(os.environ["CALLS"], "a") as fh:
    fh.write(" ".join(sys.argv[1:3]) + "\\n")  # one line per call; the query spans many
if os.environ.get("FAIL"):
    sys.stderr.write("HTTP 502\\n")
    sys.exit(1)
sys.stdout.write(open(os.environ["PAYLOAD"]).read())
"""


class EndToEnd(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.pulse = root / "pulse"
        self.pulse.mkdir()
        stubs = root / "stubs"
        stubs.mkdir()
        gh = stubs / "gh"
        gh.write_text(GH_STUB, encoding="utf-8")
        gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
        self.calls = root / "calls.log"
        self.payload = root / "payload.json"
        judge = root / "judge.py"
        judge.write_text(JUDGE_STUB, encoding="utf-8")
        # The sample PR has a human thread and a verdict, so it goes to the judge: never the real model.
        self.env = dict(os.environ, PULSE_DIR=str(self.pulse), CALLS=str(self.calls),
                        PAYLOAD=str(self.payload), PATH=f"{stubs}{os.pathsep}{os.environ['PATH']}",
                        PR_REVIEW_JUDGE_CMD=f'"{sys.executable}" "{judge}"', JUDGE_CALLS=str(root / "judge.log"),
                        JUDGE_REPLY='{"groups": [["H1", "M1"], ["M2"], ["M3"], ["M4"], ["M5"]]}', JUDGE_FAIL="")
        url = "https://github.com/o/r/pull/7"
        (self.pulse / "pr-registry.jsonl").write_text(
            json.dumps({"url": url, "forge": "github", "opened_at": "2026-12-01T00:00:00Z"}) + "\n", encoding="utf-8")
        self.url = url

    def tearDown(self):
        self.tmp.cleanup()

    def run_collect(self, state="MERGED", fail=False):
        payload = json.loads(json.dumps(GH_PAYLOAD))
        payload["data"]["repository"]["pullRequest"]["state"] = state
        self.payload.write_text(json.dumps(payload), encoding="utf-8")
        env = dict(self.env, FAIL="1" if fail else "")
        return subprocess.run([sys.executable, str(SCRIPT)], env=env, capture_output=True, text=True)

    def output(self):
        return json.loads((self.pulse / "pr-review.json").read_text(encoding="utf-8"))

    def calls_made(self):
        return len(self.calls.read_text().splitlines()) if self.calls.exists() else 0

    def test_merged_pr_is_cached_and_not_queried_again(self):
        self.run_collect()
        second = self.run_collect()
        expected = (0, 1, 1)
        self.assertEqual(expected, (second.returncode, self.calls_made(), self.output()["summary"]["buckets"]["small"]["prs"]))

    def test_merged_pr_is_judged_once_and_counted(self):
        self.run_collect()
        self.run_collect()
        small = self.output()["summary"]["buckets"]["small"]
        judge_runs = (Path(self.tmp.name) / "judge.log").read_text(encoding="utf-8").count("\n=====\n")
        expected = (1, 5, 1, 4)
        self.assertEqual(expected, (judge_runs, small["unique"], small["both"], small["mithrandir_only"]))

    def test_open_pr_is_queried_every_run(self):
        self.run_collect(state="OPEN")
        self.run_collect(state="OPEN")
        expected = (2, 1)
        self.assertEqual(expected, (self.calls_made(), self.output()["summary"]["open"]))

    def test_case12_fetch_failure_counts_failed_and_writes_no_record(self):
        result = self.run_collect(fail=True)
        out = self.output()
        expected = (0, 1, {})
        self.assertEqual(expected, (result.returncode, out["summary"]["failed"], out["prs"]))

    def test_failed_refresh_keeps_the_earlier_open_record(self):
        self.run_collect(state="OPEN")
        self.run_collect(fail=True)
        out = self.output()
        expected = ("open", 1)
        self.assertEqual(expected, (out["prs"][self.url]["state"], out["summary"]["failed"]))

    def test_malformed_reply_counts_failed_instead_of_crashing(self):
        bad = json.loads(json.dumps(GH_PAYLOAD))
        bad["data"]["repository"]["pullRequest"]["state"] = None
        self.payload.write_text(json.dumps(bad), encoding="utf-8")
        result = subprocess.run([sys.executable, str(SCRIPT)], env=self.env, capture_output=True, text=True)
        expected = (0, 1)
        self.assertEqual(expected, (result.returncode, self.output()["summary"]["failed"]))

    def test_cached_record_of_another_shape_is_fetched_again(self):
        (self.pulse / "pr-review.json").write_text(
            json.dumps({"prs": {self.url: {"state": "merged"}}}), encoding="utf-8")
        result = self.run_collect()
        expected = (0, 1, 130)
        self.assertEqual(expected, (result.returncode, self.calls_made(), self.output()["prs"][self.url]["size"]))

    def test_blank_registry_lines_are_skipped_quietly(self):
        registry = self.pulse / "pr-registry.jsonl"
        registry.write_text("\n" + registry.read_text(encoding="utf-8") + "\n\n", encoding="utf-8")
        result = self.run_collect()
        expected = (0, "")
        self.assertEqual(expected, (result.returncode, result.stderr))

    def test_no_registry_writes_an_empty_summary(self):
        (self.pulse / "pr-registry.jsonl").unlink()
        result = self.run_collect()
        expected = (0, {}, 0)
        out = self.output()
        self.assertEqual(expected, (result.returncode, out["prs"], out["summary"]["buckets"]["all"]["prs"]))


if __name__ == "__main__":
    unittest.main()
