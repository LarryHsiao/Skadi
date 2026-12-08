"""Sort a ticket's family by what Jira alone can tell — no judgment, no network.

classify(answer) takes legolas_fetch's answer and returns
{"items": [...], "counts": {...}} over the ticket itself, its children and its
siblings. Each item carries:

    state            done | blocked | ready
    waits_on         open dependency links this item waits on
    holds_up         open items this item holds up (a dependency link, outward)
    related_open     open links of any other type (Relates, Cloners): context only
    critical         an open item whose priority is in CRITICAL_PRIORITIES, or
                     that holds up open work
    critical_reasons why, in words

An item, or a linked issue, counts as finished when its status category is
`done` or its status name is in `done_enough`, the team's done-enough list
(the board's ac-done-statuses.json: a backend in DEV QA no longer holds up
the front end that builds on it).

A Relates link never blocks here. Whether one hides a real dependency is the
skill's call to make, from the comments, and the skill marks it inferred.
Critical items lead; then the ticket itself, its children, its siblings; key
order within each.

With `layers` (the caller's, e.g. ("web", "app")), each item also carries
`layers`, the layer tags in square brackets in its summary, and `shown`. A tag
counts as a layer when it is in KNOWN_LAYERS or among the caller's; any other
bracket ([Bug]) is not one. Shown: the ticket itself, an item assigned to the
user, one with no layer tag, or one tagged with a caller's layer. The result
adds `other_layers`: {"open": how many hidden items are still open}. waits_on and related_open entries gain the
other ticket's `assignee` when it is a family member. Nothing is removed from `items`.

Platforms: any — Python 3 standard library only.
"""

import re

DONE_CATEGORY = "done"
CRITICAL_PRIORITIES = ("Highest", "High")
STATE_DONE = "done"
STATE_BLOCKED = "blocked"
STATE_READY = "ready"
ROLE_SELF = "self"
ROLE_ORDER = (ROLE_SELF, "child", "sibling")
COUNT_CRITICAL = "critical"
KNOWN_LAYERS = ("BE", "WEB", "APP")
BRACKET_TAG = re.compile(r"\[([^\[\]]+)\]")


def is_open(entry, done_enough):
    status = entry.get("status") or {}
    return status.get("category") != DONE_CATEGORY and status.get("name") not in done_enough


def brief(link):
    return {"key": link["key"], "url": link.get("url"), "summary": link.get("summary"),
            "relation": link.get("relation"), "status": (link.get("status") or {}).get("name")}


def open_links(entry, dependency, done_enough):
    return [brief(link) for link in entry.get("links") or []
            if link.get("dependency") == dependency and is_open(link, done_enough)]


def critical_reasons(entry, holds_up):
    reasons = []
    if entry.get("priority") in CRITICAL_PRIORITIES:
        reasons.append(f"priority {entry['priority']}")
    reasons += [f"holds up {held['key']}" for held in holds_up]
    return reasons


def sorted_item(entry, role, done_enough):
    """One family member, sorted into its state."""
    waits_on = open_links(entry, "waits_on", done_enough)
    holds_up = open_links(entry, "blocks", done_enough)
    alive = is_open(entry, done_enough)
    reasons = critical_reasons(entry, holds_up) if alive else []
    state = STATE_DONE if not alive else STATE_BLOCKED if waits_on else STATE_READY
    keep = ("key", "url", "summary", "type", "status", "priority", "assignee", "assignee_is_me")
    result = {field: entry.get(field) for field in keep}
    result.update({"role": role, "state": state, "waits_on": waits_on, "holds_up": holds_up,
                   "related_open": open_links(entry, None, done_enough), "critical": bool(reasons),
                   "critical_reasons": reasons})
    return result


def key_number(key):
    tail = key.rpartition("-")[2]
    return int(tail) if tail.isdigit() else 0


def tally(items):
    counts = {STATE_READY: 0, STATE_BLOCKED: 0, STATE_DONE: 0, COUNT_CRITICAL: 0}
    for entry in items:
        counts[entry["state"]] += 1
        counts[COUNT_CRITICAL] += entry["critical"]
    return counts


def layers_of(summary, selected):
    tags = [tag.strip().upper() for tag in BRACKET_TAG.findall(summary or "")]
    return [tag for tag in tags if tag in KNOWN_LAYERS or tag in selected]


def view_through(items, selected):
    """Mark what the caller's layers show, and count the open items it hides."""
    assignees = {entry["key"]: entry["assignee"] for entry in items}
    for entry in items:
        tags = layers_of(entry["summary"], selected)
        mine = entry["role"] == ROLE_SELF or entry["assignee_is_me"]
        entry["layers"] = tags
        entry["shown"] = bool(mine or not tags or set(tags) & selected)
        for other in entry["waits_on"] + entry["related_open"]:
            if other["key"] in assignees:
                other["assignee"] = assignees[other["key"]]
    return {"open": sum(not e["shown"] and e["state"] != STATE_DONE for e in items)}


def classify(answer, done_enough=(), layers=()):
    members = [(answer, ROLE_SELF)]
    members += [(child, "child") for child in answer.get("children") or []]
    members += [(sibling, "sibling") for sibling in answer.get("siblings") or []]
    items = [sorted_item(entry, role, done_enough) for entry, role in members]
    items.sort(key=lambda e: (not e["critical"], ROLE_ORDER.index(e["role"]), key_number(e["key"])))
    result = {"items": items, "counts": tally(items)}
    if layers:
        result["other_layers"] = view_through(items, {layer.upper() for layer in layers})
    return result
