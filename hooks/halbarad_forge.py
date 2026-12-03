#!/usr/bin/env python3
"""GitHub PR and GitLab MR delta for /halbarad. Read-only: `gh` and `glab` reads only.

    halbarad-forge.sh prs|mrs                  print the delta as JSON, advance the cursor
    halbarad-forge.sh prs|mrs window <hours>   print the delta over the last <hours>, touching no state

The cursor and last verbs of every source are halbarad-jira.sh's. A run that finds
items keeps its list for the drill-down (`halbarad-jira.sh last get prs`, likewise `mrs`).

A PR or MR is news when it is the user's own, a review is asked of them, they were
mentioned on it, or they reviewed it, and someone else did something on it after the
cursor: a comment, a review, an inline comment, a new commit, a merge, close or
reopen, a review request to the user, or (own open items only) a check turning red.

GitHub's search finds the four relations; the per-PR reads decide what moved.
GitLab finds them through the MR lists (author, reviewer) and the user's todos
(mentioned, directly addressed: the newest 100 of each state); each MR's notes decide
what moved. Those notes include GitLab's own system lines ("approved this merge
request", "added 2 commits", "requested review from @you"), which are English text
and are matched on it.

Exit codes: 0 ok · 2 gh or glab missing, or no GitLab host logged in · 4 a call
failed (the cursor is left where it was).
Platforms: macOS and Windows (Git Bash) — Python 3 standard library only.

Environment (tests set them directly):
    HALBARAD_CURSOR_FILE          cursor store
    HALBARAD_NOW                  fixed clock, ISO 8601
    HALBARAD_FORGE_FIXTURE_DIR    offline answers
    HALBARAD_GH, HALBARAD_GLAB    the gh and glab commands (default: gh, glab)
    GITLAB_HOST                   the GitLab host; unset, the first host `glab auth status`
                                  shows as logged in
"""
import json
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from functools import lru_cache

from halbarad_jira import (FIRST_RUN_WINDOW, clock, event, iso, last_path, local_label,
                           parse_ts, read_cursors, shorten, write_cursor)

EXIT_NOT_CONFIGURED = 2
EXIT_FORGE_FAILED = 4
SEARCH_SLACK = timedelta(minutes=10)
SEARCH_LIMIT = 100
PAGE_SIZE = 100
CLI_TIMEOUT_SECONDS = 120
MAX_PARALLEL_CALLS = 8  # one gh read costs ~0.7s; 70 of them in a row took 50s
SEARCH_FIELDS = "number,title,url,state,isDraft,updatedAt,author,repository"
SEARCHES = {"author": "--author=@me", "review-requested": "--review-requested=@me",
            "mentions": "--mentions=@me", "reviewed-by": "--reviewed-by=@me"}
# part: (path under repos/<repo>, whether `since` narrows the answer)
PARTS = {"comments": ("issues/{n}/comments", True), "inline": ("pulls/{n}/comments", True),
         "reviews": ("pulls/{n}/reviews", False), "events": ("issues/{n}/events", False),
         "commits": ("pulls/{n}/commits", False)}
REVIEW_KINDS = {"APPROVED": "approved", "CHANGES_REQUESTED": "changes_requested",
                "DISMISSED": "dismissed"}
EVENT_KINDS = {"merged": "merged", "closed": "closed", "reopened": "reopened",
               "ready_for_review": "ready_for_review"}
CI_FAILED = {"FAILURE", "ERROR", "TIMED_OUT", "ACTION_REQUIRED", "STARTUP_FAILURE"}
MR_STATES = {"opened": "open", "merged": "merged"}  # any other GitLab state reads closed
MR_SEARCHES = ("author", "reviewer", "todos-pending", "todos-done")
MENTION_ACTIONS = {"mentioned", "directly_addressed"}
SYSTEM_NOTE_KINDS = (  # lines GitLab writes itself, in English, matched from the start
    (re.compile(r"approved this merge request"), "approved"),
    (re.compile(r"requested changes"), "changes_requested"),
    (re.compile(r"added \d+ commits?"), "commit"),
    (re.compile(r"marked this merge request as \*\*ready\*\*"), "ready_for_review"),
    (re.compile(r"merged$"), "merged"),
    (re.compile(r"closed$"), "closed"),
    (re.compile(r"reopened$"), "reopened"),
)


class ForgeFailure(Exception):
    """A gh or glab answer that did not arrive or could not be read."""

    def __init__(self, reason, exit_code=EXIT_FORGE_FAILED):
        super().__init__(reason)
        self.exit_code = exit_code


def read_fixture(fixture_dir, name):
    failure = os.path.join(fixture_dir, "fail")
    if os.path.exists(failure):
        with open(failure, encoding="utf-8") as handle:
            raise ForgeFailure(handle.read().strip())
    with open(os.path.join(fixture_dir, name), encoding="utf-8") as handle:
        return json.load(handle)


def run_cli(command, args, env=None, strict=True):
    """One read-only CLI call: the finished process, or a ForgeFailure naming what went wrong.
    With strict=False a non-zero exit is returned, not raised."""
    if not shutil.which(command):
        raise ForgeFailure(f"{command} not found on PATH", EXIT_NOT_CONFIGURED)
    try:
        done = subprocess.run([command, *args], capture_output=True, text=True,
                              encoding="utf-8", timeout=CLI_TIMEOUT_SECONDS, env=env)
    except subprocess.TimeoutExpired as error:
        raise ForgeFailure("timeout") from error
    if strict and done.returncode != 0:
        lines = done.stderr.strip().splitlines()
        raise ForgeFailure(lines[0] if lines else f"{command} exited {done.returncode}")
    return done


def run_gh(args):
    return json.loads(run_cli(os.environ.get("HALBARAD_GH", "gh"), args).stdout)


def gh_json(args, fixture, pages=False):
    """One gh answer as JSON; a fixture file stands in when one is set. `pages` flattens
    the list of pages `gh api --paginate --slurp` returns into one list."""
    fixture_dir = os.environ.get("HALBARAD_FORGE_FIXTURE_DIR")
    if fixture_dir:
        return read_fixture(fixture_dir, fixture)
    answer = run_gh(args)
    return [row for page in answer for row in page] if pages else answer


def login_of(row, field="user"):
    return (row.get(field) or {}).get("login", "someone")


def actor_of(row):
    return login_of(row, "actor")


def commit_author(row):
    return (row.get("author") or {}).get("login") or row["commit"]["author"]["name"]


def names_user(text, login):
    return re.search(rf"(?<![\w-])@{re.escape(login)}(?![\w-])", text or "", re.IGNORECASE) is not None


def mention_events(when, who, body, me):
    return [event(when, who, "mention", quote=shorten(body))] if names_user(body, me) else []


def others_after(rows, since, me, when_of, who_of):
    """(moment, who, row) for each row by someone else after the cursor."""
    for row in rows:
        when, who = parse_ts(when_of(row)), who_of(row)
        if when > since and who != me:
            yield when, who, row


def comment_events(rows, since, me, kind):
    changes, mentions = [], []
    for when, who, row in others_after(rows, since, me, lambda r: r["created_at"], login_of):
        changes.append(event(when, who, kind))
        mentions += mention_events(when, who, row.get("body"), me)
    return changes, mentions


def review_events(rows, since, me):
    changes, mentions = [], []
    submitted = [row for row in rows if row.get("submitted_at")]
    for when, who, row in others_after(submitted, since, me, lambda r: r["submitted_at"], login_of):
        kind, body = REVIEW_KINDS.get(row["state"], "review"), row.get("body") or ""
        if kind == "review" and not body:
            continue  # a bare review only wraps inline comments, which carry their own rows
        changes.append(event(when, who, kind))
        mentions += mention_events(when, who, body, me)
    return changes, mentions


def pull_events(rows, since, me):
    """State changes, and review requests to the user, by others after the cursor."""
    changes = []
    for when, who, row in others_after(rows, since, me, lambda r: r["created_at"], actor_of):
        if row["event"] in EVENT_KINDS:
            changes.append(event(when, who, EVENT_KINDS[row["event"]]))
        elif row["event"] == "review_requested" and login_of(row, "requested_reviewer") == me:
            changes.append(event(when, who, "review_requested", to_me=True))
    if has_kind(changes, "merged"):  # GitHub files a close beside every merge
        changes = [change for change in changes if change["kind"] != "closed"]
    return changes


def commit_events(rows, since, me):
    pushed = others_after(rows, since, me, lambda r: r["commit"]["committer"]["date"], commit_author)
    return [event(when, who, "commit") for when, who, _ in pushed]


def ci_events(rollup, since):
    changes = []
    for check in rollup:
        outcome = check.get("conclusion") or check.get("state")
        stamp = check.get("completedAt") or check.get("startedAt")
        if outcome in CI_FAILED and stamp and parse_ts(stamp) > since:
            changes.append(event(parse_ts(stamp), check.get("name") or check.get("context", "check"),
                                 "ci", to="failed"))
    return changes


def has_kind(changes, kind):
    return any(change["kind"] == kind for change in changes)


def pull_rows(pr, part, since):
    template, narrowed = PARTS[part]
    repo = pr["repository"]["nameWithOwner"]
    query = f"per_page={PAGE_SIZE}" + (f"&since={iso(since)}" if narrowed else "")
    path = f"repos/{repo}/{template.format(n=pr['number'])}?{query}"
    fixture = f"{repo.replace('/', '_')}-{pr['number']}-{part}.json"
    return gh_json(["api", "--paginate", "--slurp", path], fixture, pages=True)


def pull_activity(pr, since, me):
    """What others did on one PR after the cursor: (changes, mentions, merged at any time)."""
    comments = comment_events(pull_rows(pr, "comments", since), since, me, "comment")
    inline = comment_events(pull_rows(pr, "inline", since), since, me, "inline_comment")
    reviews = review_events(pull_rows(pr, "reviews", since), since, me)
    events = pull_rows(pr, "events", since)
    changes = pull_events(events, since, me) + commit_events(pull_rows(pr, "commits", since), since, me)
    for found, _ in (comments, inline, reviews):
        changes += found
    mentions = comments[1] + inline[1] + reviews[1]
    return changes, mentions, any(row["event"] == "merged" for row in events)


def failed_checks(pr, since):
    repo, number = pr["repository"]["nameWithOwner"], pr["number"]
    args = ["pr", "view", str(number), "--repo", repo, "--json", "statusCheckRollup"]
    answer = gh_json(args, f"{repo.replace('/', '_')}-{number}-checks.json")
    return ci_events(answer["statusCheckRollup"], since)


def moment(entry):
    return entry["at"]


def flags_of(changes):
    """The yes/no summary of a change list, shared by a fresh item and a merged unread one."""
    return {"reopened": has_kind(changes, "reopened"),
            "review_requested_of_me": any(change.get("to_me") for change in changes),
            "changes_requested": has_kind(changes, "changes_requested"),
            "ci_failed": has_kind(changes, "ci")}


def item_json(pr, authored, merged, changes, mentions):
    return {
        "key": pr["key"], "title": pr["title"],
        "url": pr["url"], "state": "merged" if merged else pr["state"].lower(),
        "draft": pr["isDraft"], "updated": pr["updatedAt"], "authored": authored,
        "review_requested": pr["requested"], **flags_of(changes),
        "changes": sorted(changes, key=moment), "mentions": sorted(mentions, key=moment),
    }


def build_item(pr, since, me):
    changes, mentions, merged = pull_activity(pr, since, me)
    authored = login_of(pr, "author") == me
    if authored and pr["state"].lower() == "open":
        changes += failed_checks(pr, since)
    if not changes:
        return None
    return item_json(pr, authored, merged, changes, mentions)


def in_parallel(function, rows):
    """function over each row on a few threads, results in row order; a failure surfaces here."""
    with ThreadPoolExecutor(max_workers=MAX_PARALLEL_CALLS) as pool:
        return list(pool.map(function, rows))


def search(since, name):
    args = ["search", "prs", SEARCHES[name], f"--updated=>={iso(since - SEARCH_SLACK)}",
            "--json", SEARCH_FIELDS, "--limit", str(SEARCH_LIMIT)]
    return gh_json(args, f"search-{name}.json")


def pr_candidate(pr):
    return {**pr, "key": f"{pr['repository']['nameWithOwner']}#{pr['number']}", "requested": False}


def candidates(since):
    found = {}
    for name, prs in zip(SEARCHES, in_parallel(lambda name: search(since, name), SEARCHES)):
        for pr in prs:
            entry = found.setdefault(pr["url"], pr_candidate(pr))
            entry["requested"] = entry["requested"] or name == "review-requested"
    return list(found.values())


def newest_first(items):
    return sorted(items, key=lambda item: parse_ts(item["updated"]), reverse=True)


def delta(since):
    me = gh_json(["api", "user"], "user.json")["login"]
    fresh = [pr for pr in candidates(since) if parse_ts(pr["updatedAt"]) > since]
    built = in_parallel(lambda pr: build_item(pr, since, me), fresh)
    return newest_first([item for item in built if item])


def glab_command():
    return os.environ.get("HALBARAD_GLAB", "glab")


@lru_cache(maxsize=1)
def gitlab_host():
    """GITLAB_HOST, else the first host `glab auth status` reports as logged in. That command
    exits non-zero when any one host's token is dead, so only its text is read."""
    if os.environ.get("GITLAB_HOST"):
        return os.environ["GITLAB_HOST"]
    status = run_cli(glab_command(), ["auth", "status"], strict=False)
    found = re.search(r"Logged in to (\S+)", status.stdout + status.stderr)
    if not found:
        raise ForgeFailure("no GitLab host is logged in to glab — run: glab auth login",
                           EXIT_NOT_CONFIGURED)
    return found.group(1)


def glab_json(args, fixture, ndjson=False):
    """One glab answer as JSON; a gl- fixture file stands in when one is set. `ndjson` reads
    the one-object-per-line form `glab api --paginate --output ndjson` prints, as a list."""
    fixture_dir = os.environ.get("HALBARAD_FORGE_FIXTURE_DIR")
    if fixture_dir:
        return read_fixture(fixture_dir, f"gl-{fixture}")
    env = {**os.environ, "GITLAB_HOST": gitlab_host()}
    text = run_cli(glab_command(), args, env=env).stdout
    return [json.loads(line) for line in text.splitlines() if line.strip()] if ndjson else json.loads(text)


def username_of(row):
    return (row.get("author") or {}).get("username", "someone")


def system_kind(body, me):
    """The kind of change a GitLab system line records, or None for the lines the pass ignores."""
    if body.startswith("requested review from") and names_user(body, me):
        return "review_requested"
    return next((kind for pattern, kind in SYSTEM_NOTE_KINDS if pattern.match(body)), None)


def note_kind(row, me):
    body = row.get("body") or ""
    if row.get("system"):
        return system_kind(body.strip(), me)
    return "inline_comment" if row.get("type") == "DiffNote" else "comment"


def note_events(rows, since, me):
    changes, mentions = [], []
    for when, who, row in others_after(rows, since, me, lambda r: r["created_at"], username_of):
        kind = note_kind(row, me)
        if kind is None:
            continue
        extra = {"to_me": True} if kind == "review_requested" else {}
        changes.append(event(when, who, kind, **extra))
        if not row.get("system"):
            mentions += mention_events(when, who, row["body"], me)
    return changes, mentions


def mr_notes(mr):
    path = f"projects/{mr['project_id']}/merge_requests/{mr['number']}/notes?per_page={PAGE_SIZE}"
    return glab_json(["api", "--paginate", "--output", "ndjson", path],
                     f"{mr['project_id']}-{mr['number']}-notes.json", ndjson=True)


def pipeline_events(mr, since):
    """A red head pipeline that went red after the cursor, as one change."""
    path = f"projects/{mr['project_id']}/merge_requests/{mr['number']}"
    detail = glab_json(["api", path], f"{mr['project_id']}-{mr['number']}-detail.json")
    pipeline = detail.get("head_pipeline") or {}
    if pipeline.get("status") == "failed" and parse_ts(pipeline["updated_at"]) > since:
        return [event(parse_ts(pipeline["updated_at"]), "pipeline", "ci", to="failed")]
    return []


def build_mr_item(mr, since, me):
    changes, mentions = note_events(mr_notes(mr), since, me)
    authored = mr["author"]["login"] == me
    if authored and mr["state"] == "open":
        changes += pipeline_events(mr, since)
    if not changes:
        return None
    return item_json(mr, authored, mr["state"] == "merged", changes, mentions)


def mr_candidate(mr):
    return {"key": mr["references"]["full"], "number": mr["iid"], "project_id": mr["project_id"],
            "title": mr["title"], "url": mr["web_url"], "state": MR_STATES.get(mr["state"], "closed"),
            "isDraft": bool(mr.get("draft")), "updatedAt": mr["updated_at"],
            "author": {"login": username_of(mr)}, "requested": False}


def mr_search(name, me, since):
    """The MRs one relation finds: a list by author or reviewer, or the targets of the user's todos."""
    if name in ("author", "reviewer"):
        path = (f"merge_requests?scope=all&state=all&{name}_username={me}"
                f"&updated_after={iso(since - SEARCH_SLACK)}&per_page={PAGE_SIZE}")
        return glab_json(["api", path], f"search-{name}.json")
    todos = glab_json(["api", f"todos?type=MergeRequest&state={name.split('-')[1]}&per_page={PAGE_SIZE}"],
                      f"{name}.json")
    return [todo["target"] for todo in todos if todo["action_name"] in MENTION_ACTIONS]


def mr_candidates(since, me):
    found = {}
    for name, mrs in zip(MR_SEARCHES, in_parallel(lambda name: mr_search(name, me, since), MR_SEARCHES)):
        for mr in mrs:
            entry = found.setdefault(mr["web_url"], mr_candidate(mr))
            entry["requested"] = entry["requested"] or (name == "reviewer" and entry["state"] == "open")
    return list(found.values())


def mr_delta(since):
    me = glab_json(["api", "user"], "user.json")["username"]
    fresh = [mr for mr in mr_candidates(since, me) if parse_ts(mr["updatedAt"]) > since]
    built = in_parallel(lambda mr: build_mr_item(mr, since, me), fresh)
    return newest_first([item for item in built if item])


DELTAS = {"prs": delta, "mrs": mr_delta}


def gather(source, since):
    try:
        return DELTAS[source](since)
    except (KeyError, TypeError, ValueError) as error:
        raise ForgeFailure(f"unexpected answer ({type(error).__name__}: {error})") from error


def since_of(stored, now):
    try:
        return parse_ts(stored) if stored else now - FIRST_RUN_WINDOW
    except ValueError as error:
        raise ForgeFailure(f"unreadable cursor ({stored})") from error


def report_failure(source, failure):
    print(json.dumps({"source": source, "status": "error", "reason": str(failure)}, ensure_ascii=False))
    return failure.exit_code


def brief_json(source, since, now, items, carried=()):
    return json.dumps({"source": source, "status": "ok", "since": iso(since),
                       "since_local": local_label(since), "now": iso(now),
                       "now_local": local_label(now), "items": items, "carried": list(carried)},
                      ensure_ascii=False)


def read_stored(path):
    """The stored unread brief, or None when none is kept. An unreadable file fails the run
    loudly: carrying nothing in its place would drop unread items without a word."""
    if not os.path.exists(path):
        return None
    unreadable = ForgeFailure(f"unreadable stored list ({path}) — `read` clears it")
    try:
        with open(path, encoding="utf-8") as handle:
            stored = json.load(handle)
    except ValueError as error:
        raise unreadable from error
    if not isinstance(stored, dict) or not isinstance(stored.get("items"), list):
        raise unreadable
    return stored


def merged_item(old, new):
    """One item that moved again: the newest state, with the earlier changes kept."""
    changes = {(c["at"], c["who"], c["kind"]): c
               for c in old.get("changes", []) + new["changes"]}
    mentions = {(m["at"], m["who"]): m for m in old.get("mentions", []) + new["mentions"]}
    merged = sorted(changes.values(), key=moment)
    return {**new, **flags_of(merged), "changes": merged,
            "mentions": sorted(mentions.values(), key=moment)}


def unread_after(older, items):
    """The unread list once this run's items join it: each key once, newest first."""
    earlier = {item["key"]: item for item in older}
    fresh = [merged_item(earlier[item["key"]], item) if item["key"] in earlier else item
             for item in items]
    fresh_keys = {item["key"] for item in items}
    return newest_first(fresh + [item for item in older if item["key"] not in fresh_keys])


def run_delta(source, cursor_path):
    now = clock()
    path = last_path(cursor_path, source)
    try:
        stored = read_stored(path)
        since = since_of(read_cursors(cursor_path).get(source), now)
        items = gather(source, since)
    except ForgeFailure as failure:
        return report_failure(source, failure)
    older = stored["items"] if stored else []
    fresh_keys = {item["key"] for item in items}
    carried = [item for item in older if item["key"] not in fresh_keys]
    if items:
        first = parse_ts(stored["since"]) if stored and "since" in stored else since
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(brief_json(source, first, now, unread_after(older, items)))
        write_cursor(cursor_path, source, iso(now))
    print(brief_json(source, since, now, items, carried))
    return 0


def cleared_count(path):
    """How many unread items a stored list held; an unreadable one counts as none."""
    try:
        stored = read_stored(path)
    except ForgeFailure:
        return 0
    return len(stored["items"]) if stored else 0


def run_read(cursor_path, args):
    """Mark a source's unread list as read: drop the stored list, move no cursor."""
    sources = list(DELTAS) if args == ["all"] else args
    if len(args) != 1 or any(source not in DELTAS for source in sources):
        return usage()
    cleared = 0
    for source in sources:
        path = last_path(cursor_path, source)
        cleared += cleared_count(path)
        if os.path.exists(path):
            os.remove(path)
    print(json.dumps({"source": args[0], "status": "ok", "cleared": cleared}))
    return 0


def run_window(source, args):
    """The delta over the last <hours>, read-only: no cursor moves, no list is kept."""
    if len(args) != 1 or not args[0].isdigit() or int(args[0]) < 1:
        print("usage: window <hours> (a whole number, at least 1)", file=sys.stderr)
        return 1
    now = clock()
    since = now - timedelta(hours=int(args[0]))
    try:
        items = gather(source, since)
    except ForgeFailure as failure:
        return report_failure(source, failure)
    print(brief_json(source, since, now, items))
    return 0


def usage():
    sources = "|".join(DELTAS)
    print(f"usage: halbarad-forge.sh <{sources}> [window <hours>] | read <{sources}|all>",
          file=sys.stderr)
    return 1


def main(argv):
    # Titles are often CJK; a Windows console defaults to cp1252 and would crash on print.
    sys.stdout.reconfigure(encoding="utf-8")
    if not argv or argv[0] not in (*DELTAS, "read"):
        return usage()
    if argv[0] in DELTAS and argv[1:2] == ["window"]:
        return run_window(argv[0], argv[2:])
    cursor_path = os.environ.get("HALBARAD_CURSOR_FILE")
    if not cursor_path:
        print("halbarad-forge: HALBARAD_CURSOR_FILE is not set", file=sys.stderr)
        return EXIT_NOT_CONFIGURED
    if argv[0] == "read":
        return run_read(cursor_path, argv[1:])
    return run_delta(argv[0], cursor_path) if len(argv) == 1 else usage()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
