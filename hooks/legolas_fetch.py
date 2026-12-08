#!/usr/bin/env python3
"""Everything /legolas needs to know about one Jira ticket, as one JSON object.

    legolas-fetch.sh <KEY> [--layer web,app]

With --layer the classification is marked for those layers (legolas_classify
holds the rule), the answer carries `layers`, `unblocked` keeps shown items
only, each shown open child or sibling item gains `comments` (past
FAMILY_COMMENT_CAP items the rest are named in `truncated`), and every ticket
outside the family that a shown open item waits on or relates to gains its
`assignee`. One of these extra reads failing is named in `truncated`, leaves
that field absent, and the report still stands.

Read-only: GET requests only. Gathers the ticket, its parent, its children
(sub-tasks or epic children), its siblings (the parent's other children), every
issue link with the linked issue's status and priority, remote links, comments,
and every URL found in the ticket's and the parent's descriptions, comments and
remote links, each tagged `jira` (a ticket reference on this Jira, its
fragment dropped), `outline`, `figma` or `other`. A bare URL in text ends at
the first space, quote, bracket or parenthesis, so an address that itself
holds a parenthesis is cut short there. `truncated` names every list cut at
its cap (children past MAX_PAGES pages, comments past COMMENT_LIMIT); it is
empty when nothing was cut.

A link counts as a dependency when its type is one of DEPENDENCY_TYPES. For all
of them Jira's inward phrase is the waiting side ("is blocked by", "has to be
done after"), so an `inwardIssue` means this issue waits on it and an
`outwardIssue` means this issue holds it up. Any other type (Relates, Cloners)
carries `dependency: null`: context, not an edge.

`me` is the user's Jira display name, from /myself.

`classification` carries legolas_classify's sorting of the family (ticket,
children, siblings) into ready / blocked / done, with the critical flag. The
team's done-enough status names are read from the board's
ac-done-statuses.json (LEGOLAS_DONE_STATUSES_FILE overrides the path); a
missing or malformed file reads as no list.

`previous_run` is when this ticket was last looked at (null the first time),
and `unblocked` names the items blocked then and ready now (legolas_snapshot).
This run's snapshot is then recorded; that local file is the only write.

Output is UTF-8 whatever the console's encoding.

A failure prints {"error": "<reason>"} instead of the answer.
Exit codes: 0 ok · 1 usage · 2 not configured · 4 Jira failed.
Platforms: macOS and Windows (Git Bash) — Python 3 standard library only.

Environment (set by legolas-fetch.sh; tests set them directly):
    LEGOLAS_JIRA_URL / _EMAIL / _TOKEN   credentials
    LEGOLAS_JIRA_FIXTURE_DIR             offline answers (tests)
    LEGOLAS_DONE_STATUSES_FILE           done-enough list path (tests)
    LEGOLAS_SNAPSHOT_FILE                snapshot store; unset keeps no snapshot
    LEGOLAS_NOW                          fixed clock, ISO 8601 (tests)
"""
import base64
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from jira_adf import adf_to_text  # noqa: E402
from legolas_classify import ROLE_SELF, STATE_DONE, classify  # noqa: E402
import legolas_snapshot  # noqa: E402

EXIT_USAGE = 1
EXIT_JIRA_FAILED = 4
HTTP_TIMEOUT_SECONDS = 30
PAGE_SIZE = 100
MAX_PAGES = 5
COMMENT_LIMIT = 200
FAMILY_COMMENT_CAP = 20
LAYER_FLAG = "--layer"
USAGE = "usage: legolas-fetch.sh <KEY> [--layer web,app]"
KEY_SHAPE = re.compile(r"^[A-Z][A-Z0-9]+-[0-9]+$")
URL_IN_TEXT = re.compile(r"https?://[^\s<>()\"'\]]+")
TRAILING_PUNCTUATION = ".,;:!?。，；：！？"
ISSUE_FIELDS = "summary,description,status,priority,issuetype,assignee,parent,issuelinks"
CHILD_FIELDS = "summary,status,priority,issuetype,assignee,issuelinks"
# Phrases read from this Jira's /rest/api/3/issueLinkType on 2026-12-08: each
# type's inward phrase is the waiting side ("is blocked by", "has to be done
# after", "Cannot start until linked issue finishes."). The Finish-to-Finish
# types wait to *finish*, not to start; they are kept as waits all the same.
# Only Blocks was seen in use (59 PSG tickets in 90 days); the rest are unproven.
DEPENDENCY_TYPES = {
    "Blocks",
    "End -> Start [Gantt]",
    "Gantt End to Start",
    "Finish-to-Start (Teamboard)",
    "Finish-to-Finish (Teamboard)",
    "Finish-to-Finish link (WBSGantt)",
}
WAITS_ON = "waits_on"
BLOCKS = "blocks"
DONE_STATUSES_FILE = "~/.skadi/board/ac-done-statuses.json"
KIND_JIRA = "jira"
KIND_OUTLINE = "outline"
KIND_FIGMA = "figma"
KIND_OTHER = "other"


class JiraFailure(Exception):
    """A Jira answer that did not arrive or could not be read."""


def fetch(path, params=None):
    """GET one Jira path as JSON; a fixture file stands in when one is set."""
    fixture_dir = os.environ.get("LEGOLAS_JIRA_FIXTURE_DIR")
    if fixture_dir:
        return fetch_fixture(fixture_dir, path, params or {})
    url = os.environ["LEGOLAS_JIRA_URL"].rstrip("/") + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    login = f'{os.environ["LEGOLAS_JIRA_EMAIL"]}:{os.environ["LEGOLAS_JIRA_TOKEN"]}'
    request = urllib.request.Request(
        url, headers={"Authorization": "Basic " + base64.b64encode(login.encode()).decode()}
    )
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_SECONDS) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        raise JiraFailure(f"HTTP {error.code} on {path}") from error
    except TimeoutError as error:
        raise JiraFailure(f"timeout on {path}") from error
    except (urllib.error.URLError, ValueError, OSError) as error:
        raise JiraFailure(f"unreachable ({error})") from error


def fetch_fixture(fixture_dir, path, params):
    """Map a REST path to a fixture file name; a `fail` file fails every call."""
    failure = os.path.join(fixture_dir, "fail")
    if os.path.exists(failure):
        with open(failure, encoding="utf-8") as handle:
            raise JiraFailure(handle.read().strip())
    name = fixture_name(path, params)
    file_path = os.path.join(fixture_dir, name)
    if not os.path.exists(file_path):
        raise JiraFailure(f"HTTP 404 on {path}")
    with open(file_path, encoding="utf-8") as handle:
        return json.load(handle)


def fixture_name(path, params):
    if path == "/rest/api/3/myself":
        return "myself.json"
    if path == "/rest/api/3/search/jql":
        page = f'-{params["nextPageToken"]}' if "nextPageToken" in params else ""
        return "children-" + params["jql"].split("=")[1].strip() + page + ".json"
    parts = path.split("/")
    if parts[-1] == "comment":
        return f"comments-{parts[-2]}.json"
    if parts[-1] == "remotelink":
        return f"remotelink-{parts[-2]}.json"
    return f"issue-{parts[-1]}.json"


def browse_url(key):
    base = os.environ.get("LEGOLAS_JIRA_URL", "").rstrip("/")
    return f"{base}/browse/{key}"


def status_of(fields):
    status = fields.get("status") or {}
    return {"name": status.get("name") or "",
            "category": (status.get("statusCategory") or {}).get("key") or ""}


def name_of(value, attribute="name"):
    return (value or {}).get(attribute)


def summarize(issue, me):
    """The fields every issue in the answer carries, whatever its role."""
    fields = issue.get("fields") or {}
    assignee = fields.get("assignee") or {}
    return {
        "key": issue.get("key") or "",
        "url": browse_url(issue.get("key") or ""),
        "summary": fields.get("summary") or "",
        "type": name_of(fields.get("issuetype")),
        "status": status_of(fields),
        "priority": name_of(fields.get("priority")),
        "assignee": assignee.get("displayName"),
        "assignee_is_me": me is not None and assignee.get("accountId") == me,
    }


def link_entry(link):
    """One issue link, seen from the issue that carries it."""
    link_type = link.get("type") or {}
    inward = "inwardIssue" in link
    other = link.get("inwardIssue") if inward else link.get("outwardIssue")
    fields = (other or {}).get("fields") or {}
    dependency = None
    if link_type.get("name") in DEPENDENCY_TYPES:
        dependency = WAITS_ON if inward else BLOCKS
    return {
        "relation": link_type.get("inward") if inward else link_type.get("outward"),
        "type": link_type.get("name"),
        "dependency": dependency,
        "key": (other or {}).get("key") or "",
        "url": browse_url((other or {}).get("key") or ""),
        "summary": fields.get("summary") or "",
        "status": status_of(fields),
        "priority": name_of(fields.get("priority")),
    }


def with_links(issue, me):
    entry = summarize(issue, me)
    links = ((issue.get("fields") or {}).get("issuelinks")) or []
    entry["links"] = [link_entry(link) for link in links]
    return entry


def children_of(key, me, truncated):
    """Every issue whose parent is `key`, with its links, oldest key first.

    Past MAX_PAGES pages the rest is dropped and named in `truncated`.
    """
    issues, token = [], None
    for _ in range(MAX_PAGES):
        params = {"jql": f"parent = {key}", "fields": CHILD_FIELDS, "maxResults": PAGE_SIZE}
        if token:
            params["nextPageToken"] = token
        page = fetch("/rest/api/3/search/jql", params)
        issues += page.get("issues", [])
        token = page.get("nextPageToken")
        if not token:
            break
    if token:
        truncated.append(f"children of {key}: first {len(issues)} only")
    return sorted((with_links(issue, me) for issue in issues), key=lambda item: key_order(item["key"]))


def key_order(key):
    project, _, number = key.rpartition("-")
    return (project, int(number) if number.isdigit() else 0)


def harvest_urls(node, found):
    """Every web address in an ADF tree: card and link attributes, and bare text."""
    if isinstance(node, list):
        for child in node:
            harvest_urls(child, found)
        return
    if not isinstance(node, dict):
        return
    attrs = node.get("attrs") or {}
    for attribute in ("url", "href"):
        if isinstance(attrs.get(attribute), str):
            found.append(attrs[attribute])
    if node.get("type") == "text":
        found.extend(URL_IN_TEXT.findall(node.get("text") or ""))
    harvest_urls(node.get("marks") or [], found)
    harvest_urls(node.get("content") or [], found)


def jira_host():
    return (urllib.parse.urlparse(os.environ.get("LEGOLAS_JIRA_URL", "")).hostname or "").lower()


def url_kind(url):
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    if host and host == jira_host():
        return KIND_JIRA
    if host == "getoutline.com" or host.endswith(".getoutline.com"):
        return KIND_OUTLINE
    if host == "figma.com" or host.endswith(".figma.com"):
        return KIND_FIGMA
    return KIND_OTHER


def tagged_urls(sources):
    """Deduplicate (url, source) pairs, first sighting wins, and tag each by kind."""
    seen, out = set(), []
    for url, source in sources:
        clean = url.rstrip(TRAILING_PUNCTUATION)
        kind = url_kind(clean)
        if kind == KIND_JIRA:
            clean = urllib.parse.urldefrag(clean).url
        if not clean.startswith(("http://", "https://")) or clean in seen:
            continue
        seen.add(clean)
        out.append({"url": clean, "kind": kind, "source": source})
    return out


def remote_links(key):
    links = fetch(f"/rest/api/3/issue/{key}/remotelink")
    return [{"title": (link.get("object") or {}).get("title") or "",
             "url": (link.get("object") or {}).get("url") or ""} for link in links]


def comments(key, truncated):
    """The first COMMENT_LIMIT comments; a longer thread is named in `truncated`."""
    answer = fetch(f"/rest/api/3/issue/{key}/comment", {"maxResults": COMMENT_LIMIT})
    found = answer.get("comments", [])
    total = answer.get("total", len(found))
    if total > len(found):
        truncated.append(f"comments of {key}: first {len(found)} of {total}")
    return found


def url_sources(key, issue, issue_comments, issue_remote):
    """(url, source) pairs from one issue's description, comments and remote links."""
    pairs = []
    description = []
    harvest_urls((issue.get("fields") or {}).get("description"), description)
    pairs += [(url, f"{key} description") for url in description]
    for comment in issue_comments:
        found = []
        harvest_urls(comment.get("body"), found)
        author = name_of(comment.get("author"), "displayName") or "?"
        pairs += [(url, f"{key} comment by {author}") for url in found]
    pairs += [(link["url"], f"{key} remote link: {link['title']}") for link in issue_remote]
    return pairs


def comment_entry(comment, me):
    author = comment.get("author") or {}
    return {"author": author.get("displayName"),
            "author_is_me": me is not None and author.get("accountId") == me,
            "created": comment.get("created"),
            "text": adf_to_text(comment.get("body"))}


def parent_block(parent_key, me, truncated):
    """The parent with its links, its own URL sources, and its children (siblings)."""
    parent = fetch(f"/rest/api/3/issue/{parent_key}", {"fields": ISSUE_FIELDS})
    parent_comments = comments(parent_key, truncated)
    parent_remote = remote_links(parent_key)
    entry = with_links(parent, me)
    entry["description"] = adf_to_text((parent.get("fields") or {}).get("description"))
    sources = url_sources(parent_key, parent, parent_comments, parent_remote)
    return entry, sources, children_of(parent_key, me, truncated)


def gather(key, myself):
    truncated = []
    me = myself.get("accountId")
    issue = fetch(f"/rest/api/3/issue/{key}", {"fields": ISSUE_FIELDS})
    issue_comments = comments(key, truncated)
    issue_remote = remote_links(key)
    out = with_links(issue, me)
    out["me"] = myself.get("displayName")
    out["description"] = adf_to_text((issue.get("fields") or {}).get("description"))
    out["comments"] = [comment_entry(comment, me) for comment in issue_comments]
    out["remote_links"] = issue_remote
    out["children"] = children_of(key, me, truncated)
    sources = url_sources(key, issue, issue_comments, issue_remote)
    out["parent"], out["siblings"] = None, []
    parent_key = name_of((issue.get("fields") or {}).get("parent"), "key")
    if parent_key:
        out["parent"], parent_sources, family = parent_block(parent_key, me, truncated)
        out["siblings"] = [item for item in family if item["key"] != key]
        sources += parent_sources
    out["urls"] = tagged_urls(sources)
    out["truncated"] = truncated
    return out


def done_enough_statuses():
    """The board's done-enough list; absent, unreadable or malformed reads as empty."""
    path = os.environ.get("LEGOLAS_DONE_STATUSES_FILE") or os.path.expanduser(DONE_STATUSES_FILE)
    try:
        with open(path, encoding="utf-8") as handle:
            names = json.load(handle)
    except (OSError, ValueError):
        return ()
    if not isinstance(names, list):
        return ()
    return tuple(name for name in names if isinstance(name, str))


def add_family_comments(answer, me):
    """Comments for every shown open child and sibling: where soft waits are said."""
    wanted = [item for item in answer["classification"]["items"]
              if item["role"] != ROLE_SELF and item["shown"] and item["state"] != STATE_DONE]
    for item in wanted[:FAMILY_COMMENT_CAP]:
        try:
            found = comments(item["key"], answer["truncated"])
        except JiraFailure as failure:
            answer["truncated"].append(f"comments of {item['key']} not read: {failure}")
            continue
        item["comments"] = [comment_entry(comment, me) for comment in found]
    if len(wanted) > FAMILY_COMMENT_CAP:
        skipped = ", ".join(item["key"] for item in wanted[FAMILY_COMMENT_CAP:])
        answer["truncated"].append(f"comments not read: {skipped}")


def add_linked_assignees(answer):
    """A link carries no assignee; ask for each linked ticket the family did not supply."""
    others = [other for item in answer["classification"]["items"]
              if item["shown"] and item["state"] != STATE_DONE
              for other in item["waits_on"] + item["related_open"] if "assignee" not in other]
    found, failed = {}, set()
    for other in others:
        key = other["key"]
        if key not in found and key not in failed:
            try:
                issue = fetch(f"/rest/api/3/issue/{key}", {"fields": "assignee"})
            except JiraFailure as failure:
                failed.add(key)
                answer["truncated"].append(f"assignee of {key} not read: {failure}")
                continue
            found[key] = name_of((issue.get("fields") or {}).get("assignee"), "displayName")
        if key in found:
            other["assignee"] = found[key]


def remember(answer, key):
    """Compare with the last run's snapshot, then record this one.

    With no snapshot path set, nothing is compared or kept. A write that fails
    is named in `snapshot_error`; the report still stands.
    """
    path = os.environ.get("LEGOLAS_SNAPSHOT_FILE")
    items = answer["classification"]["items"]
    previous = legolas_snapshot.as_dict(legolas_snapshot.load(path).get(key) if path else None)
    answer["previous_run"] = previous.get("taken_at")
    shown = [item for item in items if item.get("shown", True)]
    answer["unblocked"] = legolas_snapshot.unblocked(previous, shown)
    if not path:
        return
    now = os.environ.get("LEGOLAS_NOW") or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        legolas_snapshot.record(path, key, items, now)
    except OSError as error:
        answer["snapshot_error"] = str(error)


def parse_args(args):
    """(key, layers) from the command line, or None when it is malformed."""
    if not args or not KEY_SHAPE.match(args[0].upper()):
        return None
    if len(args) == 1:
        return args[0].upper(), []
    if len(args) != 3 or args[1] != LAYER_FLAG:
        return None
    layers = [part.strip().upper() for part in args[2].split(",") if part.strip()]
    return (args[0].upper(), layers) if layers else None


def look(key, layers):
    """The whole answer for one ticket, sorted, and viewed through `layers` if any."""
    myself = fetch("/rest/api/3/myself")
    answer = gather(key, myself)
    answer["classification"] = classify(answer, done_enough_statuses(), layers)
    if layers:
        answer["layers"] = layers
        add_family_comments(answer, myself.get("accountId"))
        add_linked_assignees(answer)
    return answer


def main(argv):
    # A Windows console or pipe defaults to cp1252, which cannot hold ticket text.
    sys.stdout.reconfigure(encoding="utf-8")
    parsed = parse_args(argv[1:])
    if not parsed:
        print(json.dumps({"error": USAGE}))
        return EXIT_USAGE
    key, layers = parsed
    try:
        answer = look(key, layers)
    except JiraFailure as failure:
        print(json.dumps({"error": str(failure), "key": key}, ensure_ascii=False))
        return EXIT_JIRA_FAILED
    remember(answer, key)
    print(json.dumps(answer, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
