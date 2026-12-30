#!/usr/bin/env python3
"""The list /ulmo keeps for the board: checked, numbered, and written whole.

One file per category, `todo-work.json` and `todo-personal.json`, so two
profiles on one machine never overwrite each other and one locked to work never
opens the other's. A number is given once and stays with its matter for good.
"""

import json
import os
from collections import Counter
from datetime import date, timedelta, timezone

from ulmo_chores import is_chore, is_kept
from ulmo_git import STALE_AFTER, first_of
from ulmo_jira import AWAY, ENDED, is_ticket
from ulmo_pulls import CLOSED, MERGED, OPEN, is_pull
from ulmo_teams import GONE, REACTED, REPLIED, is_message
from ulmo_worklog import PERSONAL, WORK

CHANNEL = "todo"
DONE_KEPT = timedelta(days=7)
TEXT_LIMITS = {"title": 40, "why": 60, "next": 100}
DONE_WHY_LIMIT = 20
DUE_SOON = 7  # days
DATES = {"dues": "due", "releases": "release", "sprints": "sprint"}  # kind of date in an item: its name in the evidence and in a Ticket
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
        channels[name] = {"pulls": UNASKED, "tickets": UNASKED, "teams": UNASKED, **held}
    return channels


def is_lasting(ref):
    """A branch, a pull request, a ticket or a message: it is looked at again on later runs, as an entry is not."""
    return ref.startswith("git:") or is_pull(ref) or is_ticket(ref) or is_message(ref)


def open_items(channels, categories):
    return [i for c in channels.values() for i in c["items"] if i["category"] in categories]


def built(draft, gathered, channels, categories, first_number, now):
    """({file: channel}, summary, next free number), or Refused.

    `gathered` is what the draft was written from: `at`, its time; `evidence`, {short id: {"ref",
    "category", "at", "moving", "must"}}, a ticket's or message's row also `status`, shown on the
    board, and `with`, the ids of the same matter, a message's also `spoken`; `stale`, what idled past
    30 days; `merged`, {category: refs of landed branches still standing}; `pulls`, `tickets` and
    `teams`, {"at": when all of it answered, "unread": what did not}; `chores`, what
    `ulmo_chores.sorted_out` gives, which no draft speaks of; `standing`, {ref: `told_now`} of the
    listed tickets that answered. `draft` holds `gather`, `items` and `done`. Short ids are dealt
    anew by every gather, so a draft for another is refused.
    """
    listed = open_items(channels, categories)
    _refuse_if(_shape_problems(draft, gathered))
    gathered = _brought_up(gathered, channels)
    before = {i["number"]: _restated(i, gathered["standing"]) for i in listed if not is_routine(i)}
    draft, evidence = _less_closed(draft, gathered, channels)
    _refuse_if(_problems(draft, evidence, before))
    items, number = _numbered(draft, evidence, before, max(first_number, _highest(channels) + 1), now)
    routine, rested, number = _routine(gathered["chores"], [i for i in listed if is_routine(i)], number, now)
    items += routine
    closed = [_closed(before[d["number"]], d["why"], now) for d in draft["done"]] + rested
    filed = _filed(items, closed, channels, categories, now)
    _add_foot(filed, items, gathered, categories)
    return filed, _summary(items, closed, listed, now), number


def _summary(items, closed, listed, now):
    known = {i["number"] for i in listed}
    return {
        "added": [i["number"] for i in items if i["number"] not in known],
        "closed": [c["number"] for c in closed],
        "items": sorted(items, key=_ranked(now)),
    }


def is_routine(item):
    """A chore's item: written by the script alone, and never joined with another."""
    return any(is_chore(r) for r in item["refs"])


def _routine(chores, listed, number, now):
    """(an item for each chore that is due, those closed because it no longer is, the next free number)."""
    old = {(i["refs"][0], i["category"]): i for i in listed}
    items = []
    for row in chores["due"]:
        held = old.pop((row["ref"], row["category"]), None)
        items.append(_routine_item(row, held, held["number"] if held else number, now))
        number += held is None
    told = {ref for ref, _ in old if is_kept(ref) or ref in chores["rested"]}
    unsure = [i for (ref, _), i in old.items() if chores["unsure"] and ref not in told]
    gone = [i for i in old.values() if i not in unsure]
    closed = [_closed(i, chores["rested"].get(i["refs"][0], "不再列在這份清單"), now) for i in gone]
    return items + unsure, closed, number


def _routine_item(row, old, number, now):
    ref = row["ref"]
    return {
        "number": number, "group": NEXT, "category": row["category"],
        "title": row["title"], "why": row["why"], "next": row["next"], "size": "小", "ball": "你",
        "maybe_done": False, "blocks": False, "at": row["at"] or (old["at"] if old else stamp(now)),
        "refs": [ref], "answered": {}, "statuses": {ref: row["status"]} if row["status"] else {},
        "dues": {ref: row["due"]} if row["due"] else {},
    }


def days_left(due, now):
    """Whole days until the date `due`, by this machine's clock; negative once it is past."""
    return (date.fromisoformat(due) - now.astimezone().date()).days


def deadlines(dates):
    """Every due and release date. A sprint's end is only shown, so it is none of them."""
    return [*dates.get("dues", {}).values(), *dates.get("releases", {}).values()]


def keeps_in_view(due, now):
    """A date about to come, or not long past, keeps idle work out of the foot."""
    return bool(due) and -STALE_AFTER.days <= days_left(due, now) <= DUE_SOON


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


def _brought_up(gathered, channels):
    """`gathered` with what `refresh` heard of a listed ticket since, once Jira had answered it in full."""
    later = [i for c in channels.values() if c.get("tickets", UNASKED)["at"] > gathered["at"] for i in c["items"]]
    newer = {
        r: {"status": i["statuses"][r], **{name: i.get(kind, {}).get(r, "") for kind, name in DATES.items()}}
        for i in later for r in i["refs"] if is_ticket(r) and r in i.get("statuses", {})
    }
    evidence = {short: {**e, **newer.get(e["ref"], {})} for short, e in gathered["evidence"].items()}
    return {**gathered, "evidence": evidence, "standing": {**gathered["standing"], **newer}}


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
    return _closed_unanswered(draft, evidence, before) + _unaccounted(draft, evidence, before)


def _closed_unanswered(draft, evidence, before):
    """A message with no answer would come back with the next reading, so its item is not closed unless another takes it over."""
    cited = {evidence[r]["ref"] for i in draft["items"] for r in i.get("refs", [])}
    closing = [before[d["number"]] for d in draft["done"]]
    return [f"done {old['number']}: a Teams message in it has no answer yet: keep it, with `maybe_done` if the rest is finished"
            for old in closing if {r for r in old["refs"] if is_message(r)} - set(old.get("answered", {})) - cited]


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
    """A ticket, its branch, its pull request and the message that names it are one matter, and stand in one item."""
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
    refs = fresh_refs + [r for r in old_refs if r not in fresh_refs]
    dates = _dates(old or {}, {e["ref"]: e for e in cited})
    idle = at < stamp(now - STALE_AFTER) and not any(keeps_in_view(on, now) for on in deadlines(dates))
    answered = {r: how for r, how in (old or {}).get("answered", {}).items() if r not in fresh_refs}
    return {
        "number": number,
        "group": STALE if idle else group,
        "category": category,
        **{name: str(raw[name]) for name in (*TEXT_LIMITS, "size", "ball")},
        "maybe_done": bool(raw.get("maybe_done")) or _maybe_answered(refs, answered, {e["ref"] for e in cited if e.get("spoken")}),
        "blocks": bool(raw.get("blocks")),
        "at": at,
        "refs": refs,
        "answered": answered,
        "statuses": {**(old or {}).get("statuses", {}), **{e["ref"]: e["status"] for e in cited if "status" in e}},
        "urls": _pages((old or {}).get("urls", {}), {e["ref"]: e for e in cited}),
        **dates,
    }


def _dates(item, told):
    """The item's dates by kind, each source in `told`, {ref: {name: date or ""}}, replacing what the item held of it."""
    dates = {}
    for kind, name in DATES.items():
        held = {**item.get(kind, {}), **{r: row[name] for r, row in told.items() if name in row}}
        dates[kind] = {r: on for r, on in held.items() if on}
    return dates


def _maybe_answered(refs, answered, spoken):
    """True when the user answered each message or wrote after it.

    With every one plainly answered, that holds only for an item with no branch,
    pull request or ticket: those tell by themselves when the work has ended.
    """
    messages = {r for r in refs if is_message(r)}
    others = {r for r in refs if is_lasting(r)} - messages
    return bool(messages) and messages <= {*answered, *spoken} and (bool(messages & spoken) or not others)


def replied(channel, answers, now):
    """The channel once Teams was read: a matter that rests on answered messages alone is done.

    `answers` is {ref: how the user answered, or that it is gone}. A message answered in an item that
    also cites a branch, a pull request or a ticket changes nothing until they
    end. One that cites a worklog entry is marked as maybe done, since the work
    it tells of was not looked at.
    """
    items, closed = [], []
    for item in channel["items"]:
        messages = {r for r in item["refs"] if is_message(r)}
        answered = {**item.get("answered", {}), **{r: how for r, how in answers.items() if r in messages}}
        if messages and messages == set(item["refs"]) == set(answered):
            closed.append(_closed(item, _answer_told(set(answered.values())), now))
        else:
            maybe = item["maybe_done"] or _maybe_answered(item["refs"], answered, set())
            items.append({**item, "answered": answered, "maybe_done": maybe})
    return {**channel, "items": items, "done": closed + _recent(channel["done"], now), "refreshed": stamp(now)}


def _answer_told(ways):
    told = {REPLIED: "已回覆", REACTED: "已按表情", GONE: "訊息已看不到"}
    return f"Teams {'、'.join(told[way] for way in told if way in ways)}"


def _closed(item, why, now):
    return {**{name: item[name] for name in ("number", "category", "title", "refs")}, "why": why, "at": stamp(now)}


def settled(channel, standing, unread, now):
    """The channel once the forges and Jira have been asked: a matter whose pull requests and tickets have all ended is done.

    With only the one or the other known to have ended, or in it another branch,
    which was not looked at, or a message not answered, it is marked as maybe done. `standing` is {ref: Pull or Ticket};
    `unread`, the refs that did not answer, leave the time of the last full
    answer as it was.
    `refreshed` tells the page to redraw; `updated` stays the time of the last sorting.
    """
    items, closed = [], []
    told = {r: told_now(t) for r, t in standing.items() if is_ticket(r)}
    for item in (_restated(i, told) for i in channel["items"]):
        pulls, tickets = ([standing.get(r) for r in item["refs"] if of_kind(r)] for of_kind in (is_pull, is_ticket))
        ended = [all(m and m.state != OPEN for m in kind) for kind in (pulls, tickets) if kind]
        if not any(ended):
            items.append(item)
        elif not all(ended) or _not_looked_at(item, pulls):
            items.append({**item, "maybe_done": True})
        else:
            closed.append(_closed(item, _ending({m.state for m in pulls + tickets}), now))
    return {**channel, "items": items, "done": closed + _recent(channel["done"], now), "refreshed": stamp(now),
            "pulls": _last_asked(channel, "pulls", is_pull, unread, now),
            "tickets": _last_asked(channel, "tickets", is_ticket, unread, now)}


def _not_looked_at(item, pulls):
    """The branches no pull request of the item speaks for, and the messages with no answer when Teams was last read."""
    unanswered = {r for r in item["refs"] if is_message(r)} - set(item.get("answered", {}))
    return unanswered | {r for r in item["refs"] if r.startswith("git:")} - {p.branch for p in pulls}


def told_now(ticket):
    """What an item shows of a ticket, less what Jira did not tell. One that ended or is no longer the user's keeps no date."""
    dates = {name: getattr(ticket, name) if ticket.state == OPEN else "" for name in DATES.values()}
    page = {"url": ticket.url} if ticket.url else {}
    return {"status": ticket.status, **page, **{name: on for name, on in dates.items() if on is not None}}


def _pages(held, told):
    """{ref: web page} of an item's tickets; one `told` says nothing of keeps the page it had."""
    return {**held, **{r: row["url"] for r, row in told.items() if is_ticket(r) and "url" in row}}


def _restated(item, told):
    """The item with each ticket's status and dates as in `told`, {ref: `told_now`}; one missing there keeps its own."""
    mine = {r: told[r] for r in item["refs"] if r in told}
    return {**item, "statuses": {**item.get("statuses", {}), **{r: row["status"] for r, row in mine.items()}},
            "urls": _pages(item.get("urls", {}), mine), **_dates(item, mine)}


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


def _ranked(now):
    """The sorting key: within a group, what is past its date or due within the week, the earliest first, then by `_rank`."""
    def key(item):
        due = min(deadlines(item), default="")
        pressing = bool(due) and days_left(due, now) <= DUE_SOON
        group, *rest = _rank(item)
        return group, not pressing, due if pressing else "", *rest
    return key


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
            "items": sorted(mine + unseen, key=_ranked(now)),
            "done": done + _recent(channel["done"], now),
            "pulls": channel.get("pulls", UNASKED),
            "tickets": channel.get("tickets", UNASKED),
            "teams": channel.get("teams", UNASKED),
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
        for kind in ("pulls", "tickets", "teams") if name == WORK else ("pulls",):  # every ticket and message is work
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
