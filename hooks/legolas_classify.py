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

Platforms: any — Python 3 standard library only.
"""

DONE_CATEGORY = "done"
CRITICAL_PRIORITIES = ("Highest", "High")
STATE_DONE = "done"
STATE_BLOCKED = "blocked"
STATE_READY = "ready"
ROLE_ORDER = ("self", "child", "sibling")
COUNT_CRITICAL = "critical"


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


def classify(answer, done_enough=()):
    members = [(answer, "self")]
    members += [(child, "child") for child in answer.get("children") or []]
    members += [(sibling, "sibling") for sibling in answer.get("siblings") or []]
    items = [sorted_item(entry, role, done_enough) for entry, role in members]
    items.sort(key=lambda e: (not e["critical"], ROLE_ORDER.index(e["role"]), key_number(e["key"])))
    return {"items": items, "counts": tally(items)}
