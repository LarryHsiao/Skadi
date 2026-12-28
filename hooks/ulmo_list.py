#!/usr/bin/env python3
"""The list /ulmo keeps for the board: checked, numbered, and written whole.

One file per category, `todo-work.json` and `todo-personal.json`, so two
profiles on one machine never overwrite each other and one locked to work never
opens the other's. A number is given once and stays with its matter for good.
"""

import json
import os
from collections import Counter
from datetime import timedelta, timezone

from ulmo_git import STALE_AFTER
from ulmo_worklog import PERSONAL, UNSORTED, WORK

CHANNEL = "todo"
DONE_KEPT = timedelta(days=7)
TEXT_LIMITS = {"title": 40, "why": 60, "next": 100}
DONE_WHY_LIMIT = 20
NOW, HALF, WAIT, NEXT, STALE = "now", "half", "wait", "next", "stale"
GROUPS = (NOW, HALF, WAIT, NEXT, STALE)
SIZES = ("小", "中", "大")
BALLS = ("你", "session", "別人", "要到場", "還沒開始")
OPTIONAL = {"number", "refs", "maybe_done", "blocks"}
FIELDS = {"group", "size", "ball", *TEXT_LIMITS} | OPTIONAL


class Refused(Exception):
    """The draft breaks a rule; `problems` says every one, and nothing was written."""

    def __init__(self, problems):
        super().__init__("; ".join(problems))
        self.problems = problems


class Unreadable(Exception):
    """One of /ulmo's own files holds something it cannot use; the message names the file."""


def read_json(path, fields):
    try:
        held = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as fault:
        raise Unreadable(f"{path} is not JSON: {fault}") from fault
    lacking = [f for f in fields if not isinstance(held, dict) or f not in held]
    if lacking:
        raise Unreadable(f"{path} lacks {', '.join(lacking)}")
    return held


def file_of(category):
    return WORK if category == WORK else PERSONAL


def files_for(categories):
    return sorted({file_of(c) for c in categories})


def load(board, categories):
    """{file: channel} for the files this scope may open; one never written is empty."""
    channels = {}
    for name in files_for(categories):
        path = board / f"todo-{name}.json"
        channels[name] = read_json(path, ("items", "done")) if path.is_file() else {"items": [], "done": []}
    return channels


def open_items(channels, categories):
    return [i for c in channels.values() for i in c["items"] if i["category"] in categories]


def built(draft, gathered, channels, categories, first_number, now):
    """({file: channel}, summary, next free number), or Refused.

    `gathered` is what the draft was written from: `at`, its time; `evidence`, {short id: {"ref",
    "category", "at", "moving", "must"}}; `stale`, branches idle past 30 days; and
    `merged`, {category: refs of landed branches still standing}. `draft` holds
    `gather`, `items` and `done`. Short ids are dealt anew by every gather, so a
    draft that names another gather is refused.
    """
    evidence = gathered["evidence"]
    before = {i["number"]: i for i in open_items(channels, categories)}
    problems = _problems(draft, gathered, before)
    if problems:
        raise Refused(problems)
    items, number = _numbered(draft, evidence, before, max(first_number, _highest(channels) + 1), now)
    closed = [_closed(before[d["number"]], d["why"], now) for d in draft.get("done", [])]
    summary = {
        "added": [i["number"] for i in items if i["number"] not in before],
        "closed": [c["number"] for c in closed],
        "items": sorted(items, key=_rank),
    }
    filed = _filed(items, closed, channels, categories, now)
    _add_foot(filed, items, gathered, categories)
    return filed, summary, number


def _highest(channels):
    return max((i["number"] for c in channels.values() for i in c["items"] + c["done"]), default=0)


def _numbered(draft, evidence, before, number, now):
    """(the items, the next free number)."""
    items = []
    for raw, old in zip(draft["items"], _continued(draft, evidence, before)):
        items.append(_item(raw, evidence, old, old["number"] if old else number, now))
        number += old is None
    return items, number


def _problems(draft, gathered, before):
    evidence = gathered["evidence"]
    if not isinstance(draft, dict) or not isinstance(draft.get("items"), list):
        return ["the draft must be an object holding an `items` list"]
    if draft.get("gather") != gathered["at"]:
        return [f"the draft is for gather {draft.get('gather')}, the last one is {gathered['at']}: read it again"]
    done = draft.get("done", [])
    if not isinstance(done, list) or not all(isinstance(x, dict) for x in draft["items"] + done):
        return ["`items` and `done` must be lists of objects"]
    found = [p for n, item in enumerate(draft["items"], 1) for p in _item_problems(n, item, evidence, before)]
    for d in done:
        if not isinstance(d.get("number"), int) or d["number"] not in before:
            found.append(f"done: {d.get('number')} is not on the open list")
        if not 0 < len(str(d.get("why", ""))) <= DONE_WHY_LIMIT:
            found.append(f"done {d.get('number')}: `why` must be 1-{DONE_WHY_LIMIT} characters")
    if found:
        return found
    return _unaccounted(draft, evidence, before)


def _item_problems(n, item, evidence, before):
    where = f"item {n} ({str(item.get('title', ''))[:20]})"
    refs = item.get("refs", [])
    if not isinstance(refs, list) or not all(isinstance(r, str) for r in refs):
        return [f"{where}: `refs` must be a list of ids"]
    if not isinstance(item.get("number", 0), int):
        return [f"{where}: `number` must be a whole number"]
    found = [f"{where}: unknown field {f}" for f in sorted(set(item) - FIELDS)]
    for name, limit in TEXT_LIMITS.items():
        if not 0 < len(str(item.get(name, ""))) <= limit:
            found.append(f"{where}: `{name}` must be 1-{limit} characters")
    for name, allowed in (("group", (HALF, WAIT, NEXT)), ("size", SIZES), ("ball", BALLS)):
        if item.get(name) not in allowed:
            found.append(f"{where}: `{name}` must be one of {', '.join(allowed)}")
    found += _mixture(where, item, evidence, before)
    found += [f"{where}: no evidence called {r}" for r in refs if r not in evidence]
    if "number" in item and item["number"] not in before:
        found.append(f"{where}: number {item['number']} is not on the open list")
    if not item.get("refs") and "number" not in item:
        found.append(f"{where}: needs `refs`, or the `number` it already has")
    return found


def _mixture(where, item, evidence, before):
    """Work and one's own never share an item: a profile locked to work would read the other half."""
    categories = {evidence[r]["category"] for r in item.get("refs", []) if r in evidence}
    if item.get("number") in before:
        categories.add(before[item["number"]]["category"])
    if WORK not in categories or len(categories) == 1:
        return []
    return [f"{where}: mixes work with {', '.join(sorted(categories - {WORK}))}: split it, or close the old number and start anew"]


def _unaccounted(draft, evidence, before):
    """Open work must not fall off the list in silence: old items and git rows alike."""
    used = [i["number"] for i in draft["items"] if "number" in i] + [d["number"] for d in draft.get("done", [])]
    found = [f"number {n} appears more than once" for n in sorted({n for n in used if used.count(n) > 1})]
    kept = {old["number"] for old in _continued(draft, evidence, before) if old}
    dropped = sorted(set(before) - set(used) - kept)
    found += [f"open item {n} ({before[n]['title']}) is neither kept nor in `done`" for n in dropped]
    cited = {r for i in draft["items"] for r in i.get("refs", [])}
    found += [f"{short} ({e['ref']}) is in no item" for short, e in evidence.items() if e.get("must") and short not in cited]
    return found


def _continued(draft, evidence, before):
    """The open item each draft item carries on, or None. One with no number is known by a shared branch."""
    named = {x.get("number") for x in draft["items"] + draft.get("done", [])}
    free = {n: o for n, o in before.items() if n not in named}
    carried = []
    for raw in draft["items"]:
        if "number" in raw:
            carried.append(before[raw["number"]])
            continue
        branches = {evidence[r]["ref"] for r in raw["refs"] if evidence[r]["ref"].startswith("git:")}
        is_work = WORK in {evidence[r]["category"] for r in raw["refs"]}
        match = next((n for n, o in free.items() if branches & set(o["refs"]) and (o["category"] == WORK) == is_work), None)
        carried.append(free.pop(match, None))
    return carried


def _item(raw, evidence, old, number, now):
    cited = [evidence[r] for r in raw.get("refs", [])]
    old_refs = old["refs"] if old else []
    fresh_refs = [e["ref"] for e in cited]
    categories = {e["category"] for e in cited} | ({old["category"]} if old else set())
    category = next(c for c in (WORK, PERSONAL, UNSORTED) if c in categories)
    at = max([e["at"] for e in cited] + ([old["at"]] if old else []))
    group = NOW if any(e["moving"] for e in cited) else raw["group"]
    return {
        "number": number,
        "group": STALE if at < stamp(now - STALE_AFTER) else group,
        "category": category,
        **{name: str(raw[name]) for name in (*TEXT_LIMITS, "size", "ball")},
        "maybe_done": bool(raw.get("maybe_done")),
        "blocks": bool(raw.get("blocks")),
        "at": at,
        "refs": fresh_refs + [r for r in old_refs if r not in fresh_refs],
    }


def _closed(item, why, now):
    return {"number": item["number"], "category": item["category"], "title": item["title"], "why": why, "at": stamp(now)}


def _rank(item):
    """Within a group: what blocks another first, then the small, then the longest idle.

    Of what is waiting, whoever waits on the user comes before what waits on others.
    """
    on_others = item["group"] == WAIT and item["ball"] != "你"
    return GROUPS.index(item["group"]), on_others, not item["blocks"], SIZES.index(item["size"]), item["at"]


def _filed(items, closed, channels, categories, now):
    """Each file whole again. What this scope could not see in it is carried over untouched."""
    oldest = stamp(now - DONE_KEPT)
    filed = {}
    for name, channel in channels.items():
        unseen = [i for i in channel["items"] if i["category"] not in categories]
        mine = [i for i in items if file_of(i["category"]) == name]
        done = [c for c in closed if file_of(c["category"]) == name]
        kept = [d for d in channel["done"] if d["at"] > oldest]
        filed[name] = {
            "id": f"todo-{name}",
            "channel": CHANNEL,
            "category": name,
            "updated": stamp(now),
            "items": sorted(mine + unseen, key=_rank),
            "done": done + kept,
        }
    return filed


def _add_foot(filed, items, gathered, categories):
    """What stands beneath the list: idle branches no item speaks of, and landed ones to clear."""
    listed = {r for i in items for r in i["refs"]}
    idle = [s for s in gathered["stale"] if s["ref"] not in listed]
    for name, channel in filed.items():
        seen = {c for c in categories if file_of(c) == name}
        channel["stale"] = [i["title"] for i in idle if i["category"] in seen]
        channel["merged"] = _by_repo(ref for c in seen for ref in gathered["merged"].get(c, []))
        # Notes of a wider run may name one's own repos, so the work file takes only a work run's.
        channel["notes"] = gathered["notes"] if name != WORK or gathered["scope"] == WORK else []
        channel["scope"] = gathered["scope"]


def _by_repo(refs):
    """{repo: how many}, the most first: /tidy clears one repo at a time, so a bare total would not say where."""
    return dict(Counter(ref.removeprefix("git:").split("#", 1)[0] for ref in sorted(refs)).most_common())


def stamp(at):
    return at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def replace_file(path, text):
    """Whole or not at all, so a run cut short leaves the last list standing."""
    path.parent.mkdir(parents=True, exist_ok=True)
    draft = path.with_name(f".{path.name}.{os.getpid()}")
    draft.write_text(text, encoding="utf-8")
    os.replace(draft, path)
