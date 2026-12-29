#!/usr/bin/env python3
"""The pull request half of /ulmo: the user's own open ones, and those their review is asked on.

Reads only, through the `gh` and `glab` calls halbarad_forge.py already makes.
GitHub drops a pull request from the review search once the review is given;
GitLab does not, so there the reviewer's own state is read. Each search takes
the first 100 answers. GitLab has only been run against recorded answers.
"""

import re
from dataclasses import dataclass, field, replace
from datetime import datetime
from urllib.parse import quote

from halbarad_forge import EXIT_NOT_CONFIGURED, ForgeFailure, gh_json, gitlab_host, glab_json, in_parallel, username_of
from halbarad_jira import parse_ts
from ulmo_git import ref_of

FORGES = ("GitHub", "GitLab")
OPEN, MERGED, CLOSED = "open", "merged", "closed"
REF_RE = re.compile(r"(pr:github\.com/|mr:([^/]+)/)(.+)[#!](\d+)")
GITHUB_SEARCH = "search/issues?per_page=100&q=is:pr+is:open+archived:false+{}:@me"
REVIEW_GIVEN = {"reviewed", "approved", "requested_changes"}
PREFIXES = ("pr:", "mr:")  # in the order of FORGES
LOGGED_OUT = "please run:  gh auth login"  # how gh answers with no login at all; an expired one says otherwise
SEARCH_LIMIT = 100


@dataclass(frozen=True)
class Pull:
    """One pull or merge request as it stands on its forge."""

    ref: str
    state: str
    at: datetime
    title: str
    author: str
    project: str
    branch: str = ""  # the ref ulmo_git gives the branch it comes from; "" when that is not known
    branch_project: str = ""
    draft: bool = False
    mine: bool = False


@dataclass
class Found:
    pulls: list = field(default_factory=list)
    unread: dict = field(default_factory=dict)  # {forge: why its answer did not arrive}
    absent: dict = field(default_factory=dict)  # {forge: what this machine lacks to ask it}
    whole: list = field(default_factory=list)  # the forges whose searches answered, and in full

    def leaves_out(self, ref):
        """True when the forge was fully searched and did not name this one."""
        return forge_of(ref) in self.whole and all(p.ref != ref for p in self.pulls)


def is_pull(ref):
    return ref.startswith(PREFIXES)


def forge_of(ref):
    return FORGES[PREFIXES.index(ref[:3])]


def open_pulls():
    found = Found()
    for forge, read in zip(FORGES, (_github_open, _gitlab_open)):
        try:
            pulls, whole = _told(read)
            found.pulls += pulls
            found.whole += [forge] if whole else []
        except ForgeFailure as failure:
            lacks = failure.exit_code == EXIT_NOT_CONFIGURED or LOGGED_OUT in str(failure)
            (found.absent if lacks else found.unread)[forge] = str(failure)
    return found


def standing(refs):
    """({ref: Pull}, [refs whose answer did not arrive])."""
    asked = in_parallel(_standing_or_none, refs)
    return {p.ref: p for p in asked if p}, [ref for ref, p in zip(refs, asked) if not p]


def _standing_or_none(ref):
    try:
        return _told(lambda: _one(ref))
    except ForgeFailure:
        return None


def _told(read):
    try:
        return read()
    except (AttributeError, KeyError, TypeError, ValueError, OSError) as fault:
        raise ForgeFailure(f"unexpected answer ({type(fault).__name__}: {fault})") from fault


def _one(ref):
    _, host, path, number = REF_RE.fullmatch(ref).groups()
    if not host:
        return _github_one(path, number)
    if host != _gitlab_name():
        raise ForgeFailure(f"glab is not logged in to {host}")
    return _gitlab_pull(glab_json(["api", f"projects/{quote(path, safe='')}/merge_requests/{number}"],
                                  f"{path.replace('/', '_')}-{number}.json"), host)


def _gitlab_name():
    """GITLAB_HOST may be written as an address; the refs carry the bare name."""
    return gitlab_host().lower().split("://")[-1].rstrip("/")


def _github_open():
    """(pulls, whether the searches answered in full). The user's own first: one they also review is told once."""
    mine, asked = (gh_json(["api", GITHUB_SEARCH.format(who)], f"open-{who}.json")
                   for who in ("author", "review-requested"))
    own = in_parallel(_github_own, mine["items"])
    met = {p.ref for p in own}
    whole = not any(found.get("incomplete_results") or found.get("total_count", 0) > len(found["items"]) for found in (mine, asked))
    return own + [p for p in map(_github_found, asked["items"]) if p.ref not in met], whole


def _github_own(row):
    """With its branch, which the search leaves out; without, where its repo will not be read alone."""
    try:
        return _told(lambda: _github_one(_github_path(row), row["number"], mine=True))
    except ForgeFailure:
        return replace(_github_found(row), mine=True)


def _github_path(row):
    return row["repository_url"].split("/repos/", 1)[1].lower()


def _github_found(row):
    path = _github_path(row)
    return Pull(f"pr:github.com/{path}#{row['number']}", OPEN, parse_ts(row["updated_at"]), row["title"],
                row["user"]["login"], f"github.com/{path}", draft=bool(row.get("draft")))


def _github_one(path, number, mine=False):
    row = gh_json(["api", f"repos/{path}/pulls/{number}"], f"{path.replace('/', '_')}-{number}.json")
    source = (row["head"].get("repo") or {}).get("full_name")  # none once a fork is deleted
    project = f"github.com/{source.lower()}" if source else ""
    return Pull(f"pr:github.com/{path}#{number}", MERGED if row["merged"] else row["state"], parse_ts(row["updated_at"]),
                row["title"], row["user"]["login"], f"github.com/{path}",
                ref_of(project, row["head"]["ref"]) if project else "", project, bool(row["draft"]), mine)


def _gitlab_open():
    host = _gitlab_name()
    me = glab_json(["api", "user"], "user.json")["username"]
    mine, asked = (glab_json(["api", f"merge_requests?scope=all&state=opened&{who}_username={me}&per_page={SEARCH_LIMIT}"], f"open-{who}.json")
                   for who in ("author", "reviewer"))
    waiting = [row for row, due in zip(asked, in_parallel(lambda row: _review_due(row, me), asked)) if due]
    own = [_gitlab_pull(row, host, mine=True) for row in mine]
    met = {p.ref for p in own}
    whole = max(len(mine), len(asked)) < SEARCH_LIMIT
    return own + [p for p in (_gitlab_pull(row, host) for row in waiting) if p.ref not in met], whole


def _review_due(row, me):
    reviewers = glab_json(["api", f"projects/{row['project_id']}/merge_requests/{row['iid']}/reviewers"],
                          f"{row['project_id']}-{row['iid']}-reviewers.json")
    return not any(r["user"]["username"] == me and r["state"] in REVIEW_GIVEN for r in reviewers)


def _gitlab_pull(row, host, mine=False):
    path = row["references"]["full"].rsplit("!", 1)[0].lower()
    project = f"{host}/{path}"
    own_branch = row["source_project_id"] == row["target_project_id"]  # a fork is told by number only
    state = {"merged": MERGED, "closed": CLOSED}.get(row["state"], OPEN)
    return Pull(f"mr:{project}!{row['iid']}", state, parse_ts(row["updated_at"]), row["title"], username_of(row), project,
                ref_of(project, row["source_branch"]) if own_branch else "", project if own_branch else "",
                bool(row.get("draft")), mine)
