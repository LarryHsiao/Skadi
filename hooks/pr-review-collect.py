#!/usr/bin/env python3
"""Collect review counts for the PRs Skadi opened, for the /este review panel.

Usage: pr-review-collect.py

Reads ${PULSE_DIR:-~/.skadi/pulse}/pr-registry.jsonl (one line per PR the forge
hooks opened) and writes ${PULSE_DIR}/pr-review.json:

  {"generated_at": "...",
   "thresholds": {"small_below": 200, "medium_max": 400},
   "prs": {"<url>": {"state", "size", "human": [...], "verdicts": [...], "fetched_at"}},
   "summary": {"buckets": {"small"|"medium"|"large"|"all":
                 {"prs", "human", "reviewed", "mithrandir",
                  "severity": {"blocker", "nice", "nit"}}},
               "open", "closed", "failed"}}

Counting, per PR (rules C1-C6, R2 of the plan):
  - human: each review thread opened by someone other than the PR author and
    not a bot; each top-level comment by such a person; a review summary only
    when its body is not empty, it is not APPROVED (PENDING and DISMISSED
    count), and its review left no inline comment.
  - verdicts: top-level comments by the PR author whose first line carries
    Mithrandir's signature. Each `- ` row under `## To pass` is one issue, its
    severity the `###` group it sits in. Bless replies carry no signature.
  - size: added + deleted lines, lock files and generated code excluded.
Bucket sums cover merged PRs only and take each PR's earliest verdict.

A merged or closed PR is final: it is read from the file and never queried
again. An open PR, or a stored record of another shape, is queried every run.
A PR whose query fails, or whose reply cannot be read, keeps its earlier
record, if any, and is counted under `failed`. Exits 0 unless the output
cannot be written. Needs `gh` and/or `glab` on PATH, signed in.

Known limits:
  - GitHub: each PR reads its first 100 files, threads, comments and reviews.
    Past that, later comments go uncounted and generated files past the
    100th are not subtracted from the size.
  - GitLab: tested only against stubs. The `/diffs` endpoint needs GitLab
    15.7+ (an older server fails the PR). A diff GitLab collapses as too
    large has an empty body and counts as 0 lines. Bots are recognised by a
    `bot` flag, a `project_N_bot` / `group_N_bot` name, or a `[bot]` suffix.
"""
import datetime
import fnmatch
import json
import os
import re
import subprocess
import sys
from pathlib import Path

SMALL_BELOW = 200
MEDIUM_MAX = 400
BODY_LIMIT = 500
QUERY_TIMEOUT_SECONDS = 60
ALL_BUCKET = "all"
BUCKETS = ("small", "medium", "large", ALL_BUCKET)
GITHUB_BOT_TYPE = "Bot"
BOT_SUFFIX = "[bot]"
RECORD_KEYS = ("state", "size", "human", "verdicts")
FINAL_STATES = ("merged", "closed")
SEVERITIES = {"Blocker": "blocker", "Nice to have": "nice", "Nit": "nit"}
VERDICT_RE = re.compile(r"^> [▰▱]{3} \*\*(Merge|Hold|Refuse)\*\* ")
GITLAB_BOT_RE = re.compile(r"^(project|group)_\d+_bot")
GITHUB_URL_RE = re.compile(r"^https?://([^/]+)/([^/]+)/([^/]+)/pull/(\d+)")
GITLAB_URL_RE = re.compile(r"^https?://([^/]+)/(.+)/-/merge_requests/(\d+)")
GENERATED = (
    "pubspec.lock", "package-lock.json", "yarn.lock", "pnpm-lock.yaml",
    "Podfile.lock", "Cargo.lock", "Gemfile.lock", "poetry.lock", "go.sum",
    "*.g.dart", "*.freezed.dart", "*.mocks.dart", "*.gr.dart",
    "app_localizations*.dart",
)
GITHUB_QUERY = """query($owner: String!, $repo: String!, $number: Int!) {
  repository(owner: $owner, name: $repo) {
    pullRequest(number: $number) {
      state additions deletions author { login }
      files(first: 100) { nodes { path additions deletions } }
      reviewThreads(first: 100) { nodes { path line
        comments(first: 1) { nodes { author { login __typename } body } } } }
      comments(first: 100) { nodes { author { login __typename } body createdAt } }
      reviews(first: 100) { nodes { author { login __typename } state body
        comments { totalCount } } }
    }
  }
}"""


class FetchError(Exception):
    pass


# --- classification --------------------------------------------------------

def classify(raw):
    """Turn a forge-neutral raw PR into the stored record."""
    author = raw["author"]
    human = [_thread_item(t) for t in raw["threads"] if _is_person(t, author)]
    human += [_comment_item(c) for c in raw["comments"] if _is_person(c, author)]
    human += [_comment_item(r) for r in raw["reviews"] if _counts_as_summary(r, author)]
    verdicts = [_verdict(c) for c in raw["comments"] if _is_verdict(c, author)]
    return {
        "state": raw["state"],
        "size": pr_size(raw),
        "human": human,
        "verdicts": sorted(verdicts, key=lambda v: v["created_at"]),
    }


def _is_person(item, author):
    return not item["bot"] and item["author"] != author


def _counts_as_summary(review, author):
    return (_is_person(review, author) and review["body"].strip() != ""
            and review["state"] != "APPROVED" and review["inline"] == 0)


def _is_verdict(comment, author):
    return comment["author"] == author and VERDICT_RE.match(comment["body"]) is not None


def _thread_item(t):
    return {"kind": "thread", "path": t["path"], "line": t["line"], "body": t["body"][:BODY_LIMIT]}


def _comment_item(c):
    return {"kind": "comment", "path": "", "line": 0, "body": c["body"][:BODY_LIMIT]}


def _verdict(comment):
    return {"created_at": comment["created_at"], "rows": to_pass_rows(comment["body"])}


def to_pass_rows(body):
    """Each top-level `- ` row under `## To pass`, tagged with its `###` group."""
    rows, in_section, severity = [], False, None
    for line in body.splitlines():
        if line.startswith("## "):
            in_section, severity = line.strip() == "## To pass", None
        elif in_section and line.startswith("### "):
            severity = _severity(line[4:].strip())
        elif in_section and severity and line.startswith("- "):
            rows.append({"severity": severity, "text": line[2:].strip()})
    return rows


def _severity(heading):
    """`Blocker`, `Blocker (2)` and the like map to their group; anything else to None."""
    return next((key for name, key in SEVERITIES.items() if heading.startswith(name)), None)


def pr_size(raw):
    """Added + deleted lines without generated files; the forge total wins when given."""
    excluded = sum(f["additions"] + f["deletions"] for f in raw["files"] if is_generated(f["path"]))
    if raw.get("size") is not None:
        return raw["size"] - excluded
    return sum(f["additions"] + f["deletions"] for f in raw["files"]) - excluded


def is_generated(path):
    name = path.rsplit("/", 1)[-1]
    return any(fnmatch.fnmatch(name, pattern) for pattern in GENERATED)


# --- summary ---------------------------------------------------------------

def bucket(size):
    if size < SMALL_BELOW:
        return "small"
    return "medium" if size <= MEDIUM_MAX else "large"


def summarize(prs, failed):
    buckets = {name: _empty_bucket() for name in BUCKETS}
    for record in prs.values():
        if record["state"] == "merged":
            _add(buckets[bucket(record["size"])], record)
            _add(buckets[ALL_BUCKET], record)
    states = [r["state"] for r in prs.values()]
    return {"buckets": buckets, "open": states.count("open"),
            "closed": states.count("closed"), "failed": failed}


def _empty_bucket():
    return {"prs": 0, "human": 0, "reviewed": 0, "mithrandir": 0,
            "severity": {"blocker": 0, "nice": 0, "nit": 0}}


def _add(totals, record):
    totals["prs"] += 1
    totals["human"] += len(record["human"])
    if not record["verdicts"]:
        return
    rows = record["verdicts"][0]["rows"]
    totals["reviewed"] += 1
    totals["mithrandir"] += len(rows)
    for row in rows:
        totals["severity"][row["severity"]] += 1


# --- forges ----------------------------------------------------------------

def github_raw(payload):
    pr = payload["data"]["repository"]["pullRequest"]
    return {
        "state": pr["state"].lower(),
        "author": (pr["author"] or {}).get("login", ""),
        "size": pr["additions"] + pr["deletions"],
        "files": pr["files"]["nodes"],
        "threads": [_github_thread(t) for t in pr["reviewThreads"]["nodes"] if t["comments"]["nodes"]],
        "comments": [dict(_github_who(c), body=c["body"], created_at=c["createdAt"]) for c in pr["comments"]["nodes"]],
        "reviews": [dict(_github_who(r), body=r["body"] or "", state=r["state"],
                         inline=r["comments"]["totalCount"]) for r in pr["reviews"]["nodes"]],
    }


def _github_who(node):
    who = node.get("author") or {}
    login = who.get("login", "")
    return {"author": login, "bot": who.get("__typename") == GITHUB_BOT_TYPE or login.endswith(BOT_SUFFIX)}


def _github_thread(t):
    first = t["comments"]["nodes"][0]
    return dict(_github_who(first), path=t["path"] or "", line=t["line"] or 0, body=first["body"])


def gitlab_raw(mr, discussions, diffs):
    firsts = [d["notes"][0] for d in discussions if d.get("notes") and not d["notes"][0].get("system")]
    return {
        "state": {"opened": "open", "locked": "open"}.get(mr["state"], mr["state"]),
        "author": mr["author"]["username"],
        "size": None,
        "files": [_gitlab_file(d) for d in diffs],
        "threads": [_gitlab_thread(n) for n in firsts if n.get("position")],
        "comments": [dict(_gitlab_who(n), body=n["body"], created_at=n["created_at"])
                     for n in firsts if not n.get("position")],
        "reviews": [],
    }


def _gitlab_who(note):
    who = note["author"]
    name = who.get("username", "")
    return {"author": name, "bot": bool(who.get("bot")) or bool(GITLAB_BOT_RE.match(name)) or name.endswith(BOT_SUFFIX)}


def _gitlab_thread(note):
    pos = note["position"]
    return dict(_gitlab_who(note), path=pos.get("new_path") or pos.get("old_path") or "",
                line=pos.get("new_line") or pos.get("old_line") or 0, body=note["body"])


def _gitlab_file(diff):
    lines = diff.get("diff", "").splitlines()
    added = sum(1 for ln in lines if ln.startswith("+") and not ln.startswith("+++"))
    deleted = sum(1 for ln in lines if ln.startswith("-") and not ln.startswith("---"))
    return {"path": diff.get("new_path") or diff.get("old_path") or "", "additions": added, "deletions": deleted}


def fetch(url):
    github = GITHUB_URL_RE.match(url)
    if github:
        return github_raw(_fetch_github(*github.groups()))
    gitlab = GITLAB_URL_RE.match(url)
    if gitlab:
        return gitlab_raw(*_fetch_gitlab(*gitlab.groups()))
    raise FetchError(f"not a PR or MR URL: {url}")


def _fetch_github(host, owner, repo, number):
    # -f keeps owner/repo strings (an all-digit name would turn into an Int under -F).
    cmd = ["gh", "api", "graphql", "-f", f"owner={owner}", "-f", f"repo={repo}",
           "-F", f"number={number}", "-f", f"query={GITHUB_QUERY}"]
    if host != "github.com":
        cmd[3:3] = ["--hostname", host]
    return _json_docs(_run(cmd))[0]


def _fetch_gitlab(host, project, iid):
    base = f"projects/{project.replace('/', '%2F')}/merge_requests/{iid}"
    env = dict(os.environ, GITLAB_HOST=host)
    mr = _json_docs(_run(["glab", "api", base], env))[0]
    discussions = _flatten(_json_docs(_run(["glab", "api", "--paginate", f"{base}/discussions"], env)))
    diffs = _flatten(_json_docs(_run(["glab", "api", "--paginate", f"{base}/diffs"], env)))
    return mr, discussions, diffs


def _run(cmd, env=None):
    try:
        # gh and glab write UTF-8; never let the locale (cp1252, cp950 on Windows) decode it.
        done = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace",
                              env=env, timeout=QUERY_TIMEOUT_SECONDS)
    except (OSError, subprocess.TimeoutExpired) as err:
        raise FetchError(f"{cmd[0]}: {err}") from err
    if done.returncode != 0:
        raise FetchError(f"{cmd[0]} exited {done.returncode}: {done.stderr.strip()[:200]}")
    return done.stdout


def _json_docs(text):
    """Every JSON document in text: `glab api --paginate` prints one per page."""
    decoder, docs, pos = json.JSONDecoder(), [], 0
    try:
        while pos < len(text.rstrip()):
            doc, pos = decoder.raw_decode(text, pos)
            docs.append(doc)
            while pos < len(text) and text[pos].isspace():
                pos += 1
    except json.JSONDecodeError as err:
        raise FetchError(f"unreadable forge reply: {err}") from err
    if not docs:
        raise FetchError("empty forge reply")
    return docs


def _flatten(pages):
    return [item for page in pages for item in (page if isinstance(page, list) else [page])]


# --- files -----------------------------------------------------------------

def pulse_dir():
    return Path(os.environ.get("PULSE_DIR") or Path.home() / ".skadi" / "pulse")


def read_registry(path):
    urls = []
    for line in _registry_lines(path):
        try:
            url = json.loads(line)["url"]
        except (ValueError, KeyError, TypeError):
            print(f"pr-review: skipped an unreadable registry line: {line[:80]}", file=sys.stderr)
            continue
        if url not in urls:
            urls.append(url)
    return urls


def _registry_lines(path):
    if not path.exists():
        return []
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, ValueError) as err:
        print(f"pr-review: could not read {path}: {err}", file=sys.stderr)
        return []
    return [line for line in text.splitlines() if line.strip()]


def load_records(path):
    """Stored records of the expected shape; any other is dropped and so fetched again."""
    try:
        prs = json.loads(path.read_text(encoding="utf-8")).get("prs", {})
    except (OSError, ValueError, AttributeError):
        return {}
    if not isinstance(prs, dict):
        return {}
    return {url: rec for url, rec in prs.items() if isinstance(rec, dict) and all(k in rec for k in RECORD_KEYS)}


def refresh(urls, records):
    """Query every PR that is not final; return the failure count."""
    failed = 0
    for url in urls:
        if records.get(url, {}).get("state") in FINAL_STATES:
            continue
        try:
            records[url] = dict(classify(fetch(url)), fetched_at=_now())
        except (FetchError, KeyError, TypeError, AttributeError, IndexError, ValueError) as err:
            # A reply of an unexpected shape is a failed fetch, never a crash.
            print(f"pr-review: {url}: {err}", file=sys.stderr)
            failed += 1
    return failed


def write_output(path, records, failed):
    out = {"generated_at": _now(), "thresholds": {"small_below": SMALL_BELOW, "medium_max": MEDIUM_MAX},
           "prs": records, "summary": summarize(records, failed)}
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return out["summary"]


def _now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def main():
    folder = pulse_dir()
    output = folder / "pr-review.json"
    urls = read_registry(folder / "pr-registry.jsonl")
    records = {url: rec for url, rec in load_records(output).items() if url in urls}
    failed = refresh(urls, records)
    try:
        folder.mkdir(parents=True, exist_ok=True)
        summary = write_output(output, records, failed)
    except OSError as err:
        print(f"pr-review: could not write {output}: {err}", file=sys.stderr)
        return 1
    print(f"pr-review: {len(records)} PRs (merged {summary['buckets']['all']['prs']}, "
          f"open {summary['open']}, closed {summary['closed']}), {failed} failed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
