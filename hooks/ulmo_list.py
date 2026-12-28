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

from ulmo_git import STALE_AFTER, first_of
from ulmo_jira import AWAY, ENDED, is_ticket
from ulmo_pulls import CLOSED, MERGED, OPEN, is_pull
from ulmo_worklog import PERSONAL, WORK

CHANNEL = "todo"
DONE_KEPT = timedelta(days=7)
TEXT_LIMITS = {"title": 40, "why": 60, "next": 100}
DONE_WHY_LIMIT = 20
NOW, HALF, WAIT, NEXT, STALE = "now", "half", "wait", "next", "stale"
GROUPS = (NOW, HALF, WAIT, NEXT, STALE)
SIZES = ("小", "中", "大")
BALLS = ("你", "session", "別人", "要到場", "還沒開始")
OPTIONAL = {"number", "refs", "maybe_done", "blocks"}
UNASKED = {"at": "", "unread": []}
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
        held = read_json(path, ("items", "done")) if path.is_file() else {"items": [], "done": []}
        channels[name] = {"pulls": UNASKED, "tickets": UNASKED, **held}
    return channels


def is_lasting(ref):
    """A branch, a pull request or a ticket: it is looked at again on later runs, as an entry is not."""
    return ref.startswith("git:") or is_pull(ref) or is_ticket(ref)


def open_items(channels, categories):
    return [i for c in channels.values() for i in c["items"] if i["category"] in categories]


def built(draft, gathered, channels, categories, first_number, now):
    """({file: channel}, summary, next free number), or Refused.

    `gathered` is what the draft was written from: `at`, its time; `evidence`, {short id: {"ref",
    "category", "at", "moving", "must"}}, a ticket's row also `status`, and `with`, the ids that name it; `stale`, branches idle past 30 days; and
    `merged`, {category: refs of landed branches still standing}; `pulls`, {"at": when
    every forge answered, "unread": the forges that did not}; `tickets`, the same of Jira. `draft` holds
    `gather`, `items` and `done`. Short ids are dealt anew by every gather, so a
    draft that names another gather is refused.
    """
    before = {i["number"]: i for i in open_items(channels, categories)}
    _refuse_if(_shape_problems(draft, gathered))
    draft, evidence = _less_closed(draft, gathered, channels)
    _refuse_if(_problems(draft, evidence, before))
    items, number = _numbered(draft, evidence, before, max(first_number, _highest(channels) + 1), now)
    closed = [_closed(before[d["number"]], d["why"], now) for d in draft["done"]]
    summary = {
        "added": [i["number"] for i in items if i["number"] not in before],
        "closed": [c["number"] for c in closed],
        "items": sorted(items, key=_rank),
    }
    filed = _filed(items, closed, channels, categories, now)
    _add_foot(filed, items, gathered, categories)
    return filed, summary, number


def _refuse_if(problems):
    if problems:
        raise Refused(problems)


def _highest(channels):
    return max((i["number"] for c in channels.values() for i in c["items"] + c["done"]), default=0)


def _numbered(draft, evidence, before, number, now):
    """(the items, the next free number)."""
    items = []
    for raw, old in zip(draft["items"], _continued(draft, evidence, before)):
        items.append(_item(raw, evidence, old, old["number"] if old else number, now))
        number += old is None
    return items, number


def _shape_problems(draft, gathered):
    if not isinstance(draft, dict) or not isinstance(draft.get("items"), list):
        return ["the draft must be an object holding an `items` list"]
    if draft.get("gather") != gathered["at"]:
        return [f"the draft is for gather {draft.get('gather')}, the last one is {gathered['at']}: read it again"]
    done = draft.get("done", [])
    if not isinstance(done, list) or not all(isinstance(x, dict) for x in draft["items"] + done):
        return ["`items` and `done` must be lists of objects"]
    return []


def _less_closed(draft, gathered, channels):
    """(draft, evidence) without what `settled` closed after the gather.

    The draft still carries those items, and is right to: it was written from
    the list as it stood. What they rested on is spoken for. Unlanded work the
    draft adds to one stays, as an item of its own.
    """
    closed = {d["number"]: d.get("refs", []) for c in channels.values() for d in c["done"] if d["at"] >= gathered["at"]}
    numbers = list(closed)  # a draft's number may be anything, even what a dict cannot look up
    settled_refs = {r for refs in closed.values() for r in refs}
    evidence = {short: {**e, "must": e["must"] and e["ref"] not in settled_refs} for short, e in gathered["evidence"].items()}
    items = [i if i.get("number") not in numbers else _left_over(i, evidence) for i in draft["items"]]
    done = [d for d in draft.get("done", []) if d.get("number") not in numbers]
    return {**draft, "items": [i for i in items if i], "done": done}, evidence


def _left_over(item, evidence):
    """The item without its number, on the new work alone; None when it cites none."""
    refs = item.get("refs")
    new = [r for r in refs if isinstance(r, str) and evidence.get(r, {}).get("must")] if isinstance(refs, list) else []
    return {**{k: v for k, v in item.items() if k != "number"}, "refs": new} if new else None


def _problems(draft, evidence, before):
    done = draft["done"]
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
    return found + _torn(draft, evidence)


def _torn(draft, evidence):
    """A ticket, its branch and its pull request are one matter, and stand in one item."""
    return [f"{short} and {other} are one matter ({evidence[short]['ref']}): put them in one item"
            for i in draft["items"] for short in i.get("refs", []) for other in evidence[short].get("with", [])
            if evidence[other]["must"] and other not in i["refs"]]


def _continued(draft, evidence, before):
    """The open item each draft item carries on, or None. One with no number is known by a lasting ref they share."""
    named = {x.get("number") for x in draft["items"] + draft.get("done", [])}
    free = {n: o for n, o in before.items() if n not in named}
    carried = []
    for raw in draft["items"]:
        if "number" in raw:
            carried.append(before[raw["number"]])
            continue
        lasting = {evidence[r]["ref"] for r in raw["refs"] if is_lasting(evidence[r]["ref"])}
        is_work = WORK in {evidence[r]["category"] for r in raw["refs"]}
        match = next((n for n, o in free.items() if lasting & set(o["refs"]) and (o["category"] == WORK) == is_work), None)
        carried.append(free.pop(match, None))
    return carried


def _item(raw, evidence, old, number, now):
    cited = [evidence[r] for r in raw.get("refs", [])]
    old_refs = old["refs"] if old else []
    fresh_refs = [e["ref"] for e in cited]
    categories = {e["category"] for e in cited} | ({old["category"]} if old else set())
    category = first_of(categories)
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
        "statuses": {**(old or {}).get("statuses", {}), **{e["ref"]: e["status"] for e in cited if "status" in e}},
    }


def _closed(item, why, now):
    return {**{name: item[name] for name in ("number", "category", "title", "refs")}, "why": why, "at": stamp(now)}


def settled(channel, standing, unread, now):
    """The channel once the forges and Jira have been asked: a matter whose pull requests and tickets have all ended is done.

    With only the one or the other known to have ended, or another branch in it,
    which was not looked at, it is marked as maybe done. `standing` is {ref: Pull or Ticket};
    `unread`, the refs that did not answer, leave the time of the last full
    answer as it was.
    `refreshed` tells the page to redraw; `updated` stays the time of the last sorting.
    """
    items, closed = [], []
    for item in (_restated(i, standing) for i in channel["items"]):
        pulls, tickets = ([standing.get(r) for r in item["refs"] if of_kind(r)] for of_kind in (is_pull, is_ticket))
        ended = [all(m and m.state != OPEN for m in kind) for kind in (pulls, tickets) if kind]
        if not any(ended):
            items.append(item)
        elif not all(ended) or {r for r in item["refs"] if r.startswith("git:")} - {p.branch for p in pulls}:
            items.append({**item, "maybe_done": True})
        else:
            closed.append(_closed(item, _ending({m.state for m in pulls + tickets}), now))
    return {**channel, "items": items, "done": closed + _recent(channel["done"], now), "refreshed": stamp(now),
            "pulls": _last_asked(channel, "pulls", is_pull, unread, now),
            "tickets": _last_asked(channel, "tickets", is_ticket, unread, now)}


def _restated(item, standing):
    """The item with each ticket's status as Jira has it now."""
    now_at = {r: standing[r].status for r in item["refs"] if is_ticket(r) and r in standing}
    return {**item, "statuses": {**item.get("statuses", {}), **now_at}}


def _last_asked(channel, name, of_kind, unread, now):
    """`at` and `unread` of one kind, as they were when the channel holds none of it."""
    if not any(of_kind(r) for i in channel["items"] for r in i["refs"]):
        return channel[name]
    silent = [told_as(r) for r in unread if of_kind(r)]
    return {"at": channel[name]["at"] if silent else stamp(now), "unread": silent}


def _ending(states):
    """Why a matter is done, by the states its pull requests and tickets ended in."""
    told = {
        frozenset({MERGED}): "PR 已合併",
        frozenset({CLOSED}): "PR 已關閉，沒合併",
        frozenset({MERGED, CLOSED}): "PR 已合併，部分直接關閉",
        frozenset({ENDED}): "Jira 單已結案",
        frozenset({AWAY}): "Jira 單已不在你名下",
        frozenset({ENDED, AWAY}): "Jira 單已結案，部分已不在你名下",
    }
    return "，".join(told[kind] for kind in (frozenset({MERGED, CLOSED}) & states, frozenset({ENDED, AWAY}) & states) if kind)


def told_as(ref):
    return ref.split(":", 1)[1]


def _recent(done, now):
    return [d for d in done if d["at"] > stamp(now - DONE_KEPT)]


def _rank(item):
    """Within a group: what blocks another first, then the small, then the longest idle.

    Of what is waiting, whoever waits on the user comes before what waits on others.
    """
    on_others = item["group"] == WAIT and item["ball"] != "你"
    return GROUPS.index(item["group"]), on_others, not item["blocks"], SIZES.index(item["size"]), item["at"]


def _filed(items, closed, channels, categories, now):
    """Each file whole again. What this scope could not see in it is carried over untouched."""
    filed = {}
    for name, channel in channels.items():
        unseen = [i for i in channel["items"] if i["category"] not in categories]
        mine = [i for i in items if file_of(i["category"]) == name]
        done = [c for c in closed if file_of(c["category"]) == name]
        filed[name] = {
            "id": f"todo-{name}",
            "channel": CHANNEL,
            "category": name,
            "updated": stamp(now),
            "items": sorted(mine + unseen, key=_rank),
            "done": done + _recent(channel["done"], now),
            "pulls": channel.get("pulls", UNASKED),
            "tickets": channel.get("tickets", UNASKED),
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
        for kind in ("pulls", "tickets") if name == WORK else ("pulls",):  # every ticket is work
            channel[kind] = {**gathered[kind], "at": max(gathered[kind]["at"], channel[kind]["at"])}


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
