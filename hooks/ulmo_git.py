#!/usr/bin/env python3
"""The git half of /ulmo: work begun in a repo on this machine and not yet landed.

Changes no branch and no file: `git fetch` (no prune) moves the remote-tracking
refs, and the trial merge leaves loose objects for git to collect. A branch counts as merged
when its tip is in a long-lived branch, when merging it there would change
nothing, or when one commit there carries its whole patch: the last two are how
a squash-merged branch looks. One only just cut is neither merged nor open.
Pull requests are read by ulmo_pulls.py.
"""

import os
import re
import subprocess
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ulmo_worklog import PERSONAL, UNSORTED, WORK

GIT_TIMEOUT_S = 30
PARALLEL_REPOS = 8
SEARCH_DEPTH = 3
SKIPPED_FOLDERS = {"node_modules", "Library", "AppData"}
MOVING_WITHIN = timedelta(hours=1)
STALE_AFTER = timedelta(days=30)
SUBJECTS_SHOWN = 3
SQUASH_FILES_READ = 200  # a wider branch is not compared patch by patch
MERGE_TARGETS = ("main", "master", "develop", "development", "trunk")
PROTECTED_RE = re.compile(r"^(main|master|develop|development|trunk|staging|production|release[/-].*)$")
OWNER_RE = re.compile(r"(?:^[^/]*:|^\w+://[^/]+/)/?([^/:]+)/")
FULL_ORIGIN_RE = re.compile(r"\w+://|[^/.][^/]*:|[/\\]")  # a URL, host:path, or an absolute path
CUT_RE = re.compile(r"branch: Created from (?:refs/heads/|(?:refs/remotes/)?origin/)?(.+)")  # as git words a reflog
CLOUD_PREFIX = "claude/"

MOVING, HALF, STALE = "moving", "half", "stale"


def ref_of(repo, branch):
    return f"git:{repo}#{branch}"


@dataclass(frozen=True)
class Row:
    """One branch holding work that has not landed."""

    repo: str
    branch: str
    category: str
    state: str
    at: datetime
    ahead: int = 0
    unpushed: int = 0
    changed: int = 0
    untracked: int = 0
    here: bool = True
    subjects: tuple = ()

    @property
    def ref(self):
        return ref_of(self.repo, self.branch)


@dataclass
class Scan:
    rows: list = field(default_factory=list)
    merged: dict = field(default_factory=lambda: defaultdict(set))  # {category: refs of landed branches}
    gone: dict = field(default_factory=dict)  # {ref of a branch origin deleted: whether it had landed}
    unowned: int = 0
    unread: list = field(default_factory=list)
    unfetched: list = field(default_factory=list)
    shallow: list = field(default_factory=list)
    categories: dict = field(default_factory=dict)  # {project: category}, of every repo met, in scope or not


@dataclass(frozen=True)
class Tree:
    """What one checkout holds uncommitted, and when it was last touched."""

    changed: int = 0
    untracked: int = 0
    at: datetime = None


@dataclass(frozen=True)
class Sorting:
    """How a repo is told to be work or personal on this machine."""

    work_root: Path
    company_orgs: frozenset
    by_project: dict

    def category(self, repo, origin):
        if repo == self.work_root or self.work_root in repo.parents:
            return WORK
        owner = OWNER_RE.search(origin or "")
        if owner and owner.group(1).lower() in self.company_orgs:
            return WORK
        return self.by_project.get(repo.name.lower(), UNSORTED)

    def category_of(self, projects, cloned):
        """The category of a matter told by its projects' `host/path`; `cloned` is Scan.categories."""
        met = {cloned.get(p) or self.category(Path(p), f"https://{p}") for p in projects if p}
        return first_of(met)


def first_of(categories):
    """What a matter with several categories counts as: work, if any of them is."""
    return next(c for c in (WORK, PERSONAL, UNSORTED) if c in categories)


def git(repo, *args, stdin=None):
    done = subprocess.run(
        ["git", "--no-optional-locks", "-C", str(repo), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=GIT_TIMEOUT_S,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"}, input=stdin, check=True,
    )
    return done.stdout


def answer(repo, *args):
    """Git's one-line answer, or "" where git has none."""
    try:
        return git(repo, *args).strip()
    except subprocess.CalledProcessError:
        return ""


def repos_under(root, depth=SEARCH_DEPTH):
    """Git checkouts at most `depth` folders below root, never one inside another.

    The root itself is the exception: a home folder kept in git still holds projects.
    """
    try:
        is_repo = (root / ".git").is_dir()
        folders = sorted(p for p in root.iterdir() if p.is_dir() and not p.is_symlink())
    except OSError:
        return []
    own = [root] if is_repo else []
    if depth == 0 or is_repo and depth < SEARCH_DEPTH:
        return own
    named = [p for p in folders if not p.name.startswith(".") and p.name not in SKIPPED_FOLDERS]
    return own + [r for p in named for r in repos_under(p, depth - 1)]


def project_name(repo, origin):
    """`host/path`, one spelling however the origin is reached; without a full origin, the repo's own path.

    The whole address, not its tail: two projects that shared a name would be read
    as one and lose a branch in silence.
    """
    if not FULL_ORIGIN_RE.match(origin):
        return _short_path(repo)
    url = re.sub(r"^\w+://", "", origin)
    bare = re.sub(r"^[^/]*@", "", url)
    if url != origin:
        bare = re.sub(r"^([^/:]+):\d+/", r"\1/", bare)
    return "/".join(p for p in re.split(r"[:/\\]+", bare.lower()) if p).removesuffix(".git")


def _short_path(repo):
    home = Path.home()
    return repo.relative_to(home).as_posix() if home in repo.parents else repo.as_posix()


def scan(roots, sorting, categories, now, fetch=True):
    """(Scan of the repos in scope, number of repos that could not be sorted)."""
    repos = sorted({r for root in roots for r in repos_under(root)})
    origins = {r: answer(r, "remote", "get-url", "origin") for r in repos}
    sorted_repos = [(r, sorting.category(r, origins[r])) for r in repos]
    unsorted = sum(1 for _, category in sorted_repos if category == UNSORTED)
    mine = {answer(r, "config", "user.email") for r in repos} - {""}
    found, rows = Scan(categories=_by_project(sorted_repos, origins)), {}
    with ThreadPoolExecutor(PARALLEL_REPOS) as pool:
        jobs = [(r, project_name(r, origins[r]), c) for r, c in sorted_repos if c in categories]
        running = [(job, pool.submit(_scan_repo, *job, mine, now, fetch)) for job in jobs]
        for (repo, name, _), future in running:
            rows[repo] = _collect(found, name, future)
    first_clones = {name: repo for repo, name, _ in reversed(jobs)}
    found.rows = _once_per_project(rows, first_clones)
    _settle(found, {row.ref for own in rows.values() for row in own})
    return found, unsorted


def _by_project(sorted_repos, origins):
    met = defaultdict(set)
    for repo, category in sorted_repos:
        met[project_name(repo, origins[repo])].add(category)
    return {project: first_of(categories) for project, categories in met.items()}


def _collect(found, name, future):
    """Add one repo's scan to the whole, and return its rows."""
    try:
        one = future.result()
    except (subprocess.SubprocessError, OSError, ValueError):
        found.unread.append(name)
        return []
    for category, refs in one.merged.items():
        found.merged[category] |= refs
    found.gone.update(one.gone)
    found.unowned += one.unowned
    found.unfetched += one.unfetched
    found.shallow += one.shallow
    return one.rows


def _settle(found, still_open):
    """A branch one clone still works on is open, whatever another clone of the project makes of it."""
    for refs in found.merged.values():
        refs -= still_open
    for ref in still_open:
        found.gone.pop(ref, None)


def _once_per_project(rows_by_repo, first_clones):
    """A branch met in two clones is one matter, but work only one of them holds is told by clone.

    The clone's path is added to the name of every clone but the project's first,
    so a ref keeps meaning the same folder when another clone is cleaned up.
    """
    met = defaultdict(list)
    for repo, rows in rows_by_repo.items():
        for row in rows:
            met[row.ref].append((repo, row))
    kept = []
    for clones in met.values():
        held = [(repo, row) for repo, row in clones if row.changed or row.untracked or row.unpushed]
        if not held:
            kept.append(max((row for _, row in clones), key=lambda row: (row.here, row.at)))
        for repo, row in held:
            is_first = first_clones[row.repo] == repo
            kept.append(row if is_first else replace(row, repo=f"{row.repo} ({_short_path(repo)})"))
    return sorted(kept, key=lambda r: r.at, reverse=True)


def _scan_repo(repo, name, category, mine, now, fetch):
    shallow = answer(repo, "rev-parse", "--is-shallow-repository") == "true"
    must_ask = fetch and bool(answer(repo, "remote", "get-url", "origin"))
    on_origin = _fetch(repo) if must_ask else None
    local, remote, gone = ({}, {}, {}) if shallow else _branches(repo, on_origin)  # too little history to judge by
    default = answer(repo, "symbolic-ref", "--short", "refs/remotes/origin/HEAD").removeprefix("origin/")
    targets = _targets(default, local, remote)
    one = Scan(shallow=[name] if shallow else [], unfetched=[name] if must_ask and on_origin is None else [])
    one.gone = {ref_of(name, b): _is_merged(repo, tip, targets) for b, tip in gone.items()}
    trees = _trees(repo)
    for branch in sorted(set(local) | set(remote) | set(trees)):
        here = branch in local or branch in trees
        if not here and category != PERSONAL and not _is_mine(repo, remote[branch], mine):
            one.unowned += branch.startswith(CLOUD_PREFIX) and not _is_merged(repo, remote[branch], targets)
            continue
        protected = branch == default or bool(PROTECTED_RE.match(branch))
        tips = local.get(branch), remote.get(branch)
        facts, landed = _branch_row(repo, tips, trees.get(branch), targets, protected)
        one.rows += [Row(name, branch, category, _state(now - facts["at"]), **facts)] if facts else []
        if landed and not _only_cut(repo, branch, tips, targets, default):
            one.merged[category].add(ref_of(name, branch))
    return one


def _only_cut(repo, branch, tips, targets, default):
    """Whether the branch was cut here from a long-lived one and has held no work since.

    Its reflog tells it, and its tip must be a commit of the long-lived branch
    itself, not one merged in. Known limits: one cut from a tag or a sha, or
    brought forward since by a pull or a merge from there, still reads as landed;
    commits made on a detached HEAD, named late and landed by fast-forward, do not.
    """
    local, remote = tips
    if not local or remote:
        return False
    log = answer(repo, "log", "-g", "--format=%gs", f"refs/heads/{branch}").splitlines()
    moves = [m for m in log if not m.startswith("Branch: renamed")]
    cut = CUT_RE.match(moves[0]) if len(moves) == 1 else None
    if not cut or not (cut.group(1) in ("HEAD", default) or PROTECTED_RE.match(cut.group(1))):
        return False
    return any(local in git(repo, "rev-list", "--first-parent", t).split() for t in targets)


def _branches(repo, on_origin):
    """Tips by branch: (local, on origin, and those origin has deleted that are not here either)."""
    local, tracked = _tips(repo, "refs/heads/"), _tips(repo, "refs/remotes/origin/")
    if on_origin is None:
        return local, tracked, {}
    gone = {b: tip for b, tip in tracked.items() if b not in on_origin}
    held = {b: tip for b, tip in tracked.items() if b in on_origin}
    return local, held, {b: tip for b, tip in gone.items() if b not in local}


def _fetch(repo):
    """The branches origin holds now, or None when they could not be fetched."""
    try:
        git(repo, *_quiet_ssh(repo), "fetch", "--quiet", "--no-prune", "origin")
        heads = git(repo, *_quiet_ssh(repo), "ls-remote", "--heads", "origin").splitlines()
        return {line.split("\trefs/heads/", 1)[1] for line in heads}
    except subprocess.SubprocessError:
        return None


def _quiet_ssh(repo):
    """Keep ssh from asking for a passphrase, unless the user has set their own ssh command."""
    if "GIT_SSH_COMMAND" in os.environ or "GIT_SSH" in os.environ or answer(repo, "config", "core.sshCommand"):
        return ()
    return "-c", "core.sshCommand=ssh -o BatchMode=yes"


def _tips(repo, prefix):
    lines = git(repo, "for-each-ref", "--format=%(refname) %(objectname)", prefix).splitlines()
    tips = dict(line[len(prefix):].rsplit(" ", 1) for line in lines)
    tips.pop("HEAD", None)
    return tips


def _targets(default, local, remote):
    names = {default, *MERGE_TARGETS}
    return [remote[n] for n in names if n in remote] or [local[n] for n in names if n in local]


def _is_mine(repo, tip, mine):
    return answer(repo, "log", "-1", "--format=%ae", tip) in mine


def _is_merged(repo, tip, targets):
    return any(_lands_nothing(repo, tip, target) for target in targets)


def _lands_nothing(repo, tip, target):
    """Whether target already holds the tip, or its content squashed."""
    try:
        git(repo, "merge-base", "--is-ancestor", tip, target)
        return True
    except subprocess.CalledProcessError:
        pass
    try:  # git below 2.38 has no --write-tree; the branch then reads as unmerged
        tree = git(repo, "merge-tree", "--write-tree", target, tip).split("\n", 1)[0]
    except subprocess.CalledProcessError:
        tree = ""
    return tree == answer(repo, "rev-parse", f"{target}^{{tree}}") or _squashed_into(repo, tip, target)


def _squashed_into(repo, tip, target):
    """Whether one commit on target carries the branch's whole patch, and none since has taken it back."""
    try:
        base = git(repo, "merge-base", tip, target).strip()
        files = [f for f in git(repo, "diff", "--name-only", "--no-renames", "-z", base, tip).split("\0") if f]
        if not files or len(files) > SQUASH_FILES_READ:
            return False
        whole = _patch_ids(repo, git(repo, "diff", "--no-renames", base, tip))
        undone = _patch_ids(repo, git(repo, "diff", "--no-renames", tip, base))
        landed = git(repo, "log", "-p", "--no-merges", "--no-renames", "--format=commit %H", f"{base}..{target}", "--", *files)
        newest = next((p for p in _patch_ids(repo, landed) if p in whole + undone), None)
        return newest in whole
    except subprocess.SubprocessError:
        return False


def _patch_ids(repo, patches):
    """One id per patch, in the order given; `git log` gives the newest first."""
    return [line.split()[0] for line in git(repo, "patch-id", "--stable", stdin=patches).splitlines()]


def _trees(repo):
    """{branch: Tree} for every checkout of the repo that holds uncommitted work."""
    held = {}
    for block in git(repo, "worktree", "list", "--porcelain").split("\n\n"):
        path = re.search(r"^worktree (.+)$", block, re.MULTILINE)
        branch = re.search(r"^branch refs/heads/(.+)$", block, re.MULTILINE)
        if not path or not Path(path.group(1)).is_dir():
            continue
        tree = _uncommitted(Path(path.group(1)))
        if tree.changed or tree.untracked:
            held[branch.group(1) if branch else f"(no branch) {_short_path(Path(path.group(1)))}"] = tree
    return held


def _uncommitted(path):
    fields = iter(git(path, "status", "--porcelain", "-z").split("\0"))
    changed, untracked, touched = 0, 0, []
    for entry in fields:
        if not entry:
            continue
        code, name = entry[:2], entry[3:]
        if code[0] in "RC":
            next(fields, None)  # a rename carries its old name as the next field
        untracked += code == "??"
        changed += code != "??"
        touched += _touched_at(path / name)
    at = max(touched) if touched else _committed_at(path, "HEAD")
    return Tree(changed, untracked, at)


def _touched_at(path):
    try:
        return [datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)]
    except OSError:  # a deleted file leaves no time behind
        return []


def _committed_at(repo, tip):
    seconds = answer(repo, "log", "-1", "--format=%ct", tip)
    return datetime.fromtimestamp(int(seconds or 0), timezone.utc)


def _count(repo, span):
    return int(git(repo, "rev-list", "--count", *span))


def _newer_tip(repo, local, remote):
    if not (local and remote):
        return local or remote
    behind = subprocess.run(["git", "-C", str(repo), "merge-base", "--is-ancestor", local, remote], timeout=GIT_TIMEOUT_S)
    return remote if behind.returncode == 0 else local


def _branch_row(repo, tips, tree, targets, protected):
    """(facts of an open branch or None, whether it is a landed one).

    A long-lived branch that origin holds counts only what is unpushed.
    """
    local, remote = tips
    tip = _newer_tip(repo, local, remote)
    landed = bool(tip) and not protected and _is_merged(repo, tip, targets)
    unpushed = _count(repo, [local, f"^{remote}"]) if local and remote else 0
    counted = tip and not landed and not (protected and remote)
    ahead = _count(repo, [tip, *(f"^{t}" for t in targets)]) if counted else 0
    if local and not remote:
        unpushed = ahead
    tree = tree or Tree()
    if not (ahead or unpushed and not landed or tree.at):
        return None, landed
    facts = {"ahead": ahead, "unpushed": unpushed, "changed": tree.changed, "untracked": tree.untracked,
             "here": bool(local or tree.at), **_last_work(repo, tip, ahead or unpushed, tree)}
    return facts, landed and not tree.at


def _last_work(repo, tip, commits, tree):
    times = [tree.at] if tree.at else []
    if not commits:
        return {"at": max(times)}
    subjects = git(repo, "log", f"-{min(commits, SUBJECTS_SHOWN)}", "--format=%s", tip).splitlines()
    return {"at": max([*times, _committed_at(repo, tip)]), "subjects": tuple(subjects)}


def _state(idle):
    if idle <= MOVING_WITHIN:
        return MOVING
    return STALE if idle > STALE_AFTER else HALF
