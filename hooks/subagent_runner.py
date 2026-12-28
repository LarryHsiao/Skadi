#!/usr/bin/env python3
"""Which outside AI tool a delegated job goes to, on this machine and profile.

The order is written by hand in ~/.skadi/profiles/<profile>/subagent-runner.md
(the profile from SKADI_PROFILE), one section per tool, first to last:

    [codex]
    command  = SKADI_WORKER=1 codex exec --sandbox workspace-write -m {model} -
    use      = read, write
    folders  = ~/work
    quota    = codex
    limit    = read 80, write 60
    estimate = mechanical 2, default 5, strong 8
    models   = mechanical:gpt-5.6-luna, default:gpt-5.6-terra, strong:gpt-5.6-sol

`command`, `use` and `models` are required. No `folders` means any folder.
`quota = count` is for a tool that does not say what is left: every pick of it
is written down with its estimate, and those of the last five hours are its use.
No `quota` means it cannot be read, and `estimate` is the share of the 5-hour
quota, in percent, one job of that tier may burn; a tool lacking either gets one
small read-only job at a time. `none` alone means this profile has no tool.

A file that cannot be read exactly is no tool at all, never a tool with fewer
limits: an unknown key or a stray line voids the whole file, so a mistyped
`folders` cannot open a company account to every folder.

Called through subagent-runner.sh:
  show                                   the tools that may run in this folder
  pick read|write <tier> [--count N] [--small]
                                         the first one with quota to spare, or
                                         runner=builtin and why each was passed
  exhausted <name> [--until <epoch>]     leave a tool out until its reset, or
                                         for five hours when that is unknown

runner-first-guard.py and company-account-guard.py import this file, so the
rule and its guards read one answer. Runs on macOS and Windows, Python 3.9 up.
"""

import argparse
import configparser
import glob
import json
import math
import os
import re
import sys
import time
from pathlib import Path
from typing import NamedTuple

BUILTIN = "builtin"
DECLINED = "none"
UNSET = "unset"
KINDS = ("read", "write")
TIERS = ("mechanical", "default", "strong")
CODEX_QUOTA = "codex"
COUNTED_QUOTA = "count"
UNKNOWN_QUOTA = "unknown"
QUOTAS = (CODEX_QUOTA, COUNTED_QUOTA, UNKNOWN_QUOTA)
REQUIRED_KEYS = ("command", "use", "models")
KEYS = REQUIRED_KEYS + ("folders", "quota", "limit", "estimate")
DEFAULT_LIMITS = {"read": 80.0, "write": 60.0}
WINDOW_SECONDS = 5 * 60 * 60
# Past the weekly window no reset can lie; a day more allows for a skewed clock.
LONGEST_REST_SECONDS = 8 * 24 * 60 * 60
NAME_RE = re.compile(r"[\w.-]+")
HEADER_RE = re.compile(r"\[[\w.-]+\]")
CODEX_HOME_RE = re.compile(r"""(?:^|\s)CODEX_HOME=(?:"([^"]+)"|'([^']+)'|(\S+))""")
# Codex run directly, behind nothing but assignments: only then is it plain
# which account's logs to read.
ASSIGNMENTS = r"""(?:\w+=(?:"[^"]*"|'[^']*'|\S*)\s+)*"""
PLAIN_CODEX_RE = re.compile(ASSIGNMENTS + r"codex\s")
# A command that starts with one of these hides which tool it runs, and
# company-account-guard.py knows a tool by the first word of its command.
WRAPPED_RE = re.compile(ASSIGNMENTS + r"""(?:[^\s"']*/)?(?:bash|sh|zsh|fish|dash|cmd|powershell|pwsh|"""
                        r"""env|exec|export|command|eval|sudo|setsid|nice|nohup|time|timeout|gtimeout|xargs|caffeinate|stdbuf|"""
                        r"""rtk|python[\d.]*|node|deno|bun|ruby|perl|npx|bunx|npm|pnpm|yarn|uv|uvx|pipx)"""
                        r"""(?:\.exe)?(?:\s|$)""")
# How much of a Codex session log is read, from its end, and how many logs.
LOG_TAIL_BYTES = 512 * 1024
LOGS_READ = 5


class Malformed(Exception):
    """The file is there but cannot be taken at its word."""


class Tool(NamedTuple):
    name: str
    command: str
    uses: tuple
    folders: tuple
    quota: str
    limits: dict
    estimates: dict
    models: dict

    def covers(self, folder):
        """Whether this tool may work in the folder. Both sides are resolved,
        so a symlink or `..` cannot lead out."""
        if not self.folders:
            return True
        if folder is None or not os.path.isdir(folder):
            return False
        return any(holds(declared, folder) for declared in self.folders)

    def command_for(self, tier):
        return self.command.replace("{model}", self.models[tier])


def holds(outer, inner):
    """Whether `inner` is `outer` or lies beneath it. Compared as files, not as
    text, so another letter case is still the same folder."""
    if not os.path.isdir(outer):
        return False
    at = os.path.realpath(inner)
    while not os.path.samefile(at, outer):
        parent = os.path.dirname(at)
        if parent == at:
            return False
        at = parent
    return True


def profile_folder():
    return Path.home() / ".skadi/profiles" / (os.environ.get("SKADI_PROFILE") or "default")


def order_file():
    return profile_folder() / "subagent-runner.md"


def resting_file():
    return profile_folder() / "subagent-runner.state.json"


def tally_file():
    return profile_folder() / "subagent-runner.count.jsonl"


def tools():
    """The profile's tools in order: empty when it declined, None when it was
    never asked. Raises Malformed."""
    path = order_file()
    if not path.exists():
        return None
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, ValueError) as exc:
        raise Malformed("it cannot be read (%s)" % type(exc).__name__)
    if text.strip() == DECLINED:
        return []
    for line in text.split("\n"):
        header = line.strip()
        # configparser drops what follows a `]`, a folders line included.
        if len(line.splitlines()) > 1 or (
                header.startswith("[") and not HEADER_RE.fullmatch(header)):
            raise Malformed("it has a line that cannot be read: %s" % " ".join(line.split()))
    sections = configparser.ConfigParser(interpolation=None, default_section="\0")
    try:
        sections.read_string(text)
    except configparser.MissingSectionHeaderError:
        raise Malformed("it has no [name] section; the older format must be rewritten, "
                        "see docs/workflow/delegation.md")
    except configparser.Error as exc:
        raise Malformed(" ".join(str(exc).split()))
    if not sections.sections():
        raise Malformed("it names no tool; write `none` to decline")
    return [tool_from(name, dict(sections[name])) for name in sections.sections()]


def tool_from(name, fields):
    try:
        check_shape(name, fields)
        return Tool(name, fields["command"], tuple(listed(fields["use"])),
                    folders_from(fields.get("folders")), fields.get("quota", UNKNOWN_QUOTA),
                    {**DEFAULT_LIMITS, **percents(fields.get("limit"), KINDS)},
                    percents(fields.get("estimate"), TIERS), pairs(fields["models"], TIERS))
    except ValueError as exc:
        raise Malformed("[%s] %s" % (name, exc))


def check_shape(name, fields):
    """Raises ValueError for a section that is not exactly the known format."""
    if not NAME_RE.fullmatch(name) or name == BUILTIN:
        raise ValueError("is not a usable name")
    for key, value in fields.items():
        if key not in KEYS:
            raise ValueError("has an unknown key: %s" % key)
        if not value or "\n" in value:  # an indented line joins the one above
            raise ValueError("%s must be one line with a value" % key)
    missing = [key for key in REQUIRED_KEYS if key not in fields]
    if missing:
        raise ValueError("lacks %s" % ", ".join(missing))
    if not set(listed(fields["use"])) or set(listed(fields["use"])) - set(KINDS):
        raise ValueError("use takes read, write or both")
    quota = fields.get("quota", UNKNOWN_QUOTA)
    if quota not in QUOTAS:
        raise ValueError("quota takes one of %s" % ", ".join(QUOTAS))
    tool_word = re.sub(ASSIGNMENTS, "", fields["command"] + " ", count=1).strip()
    if not tool_word or WRAPPED_RE.match(fields["command"]):
        raise ValueError("command must start with the tool itself, or variables and then the tool")
    if quota == CODEX_QUOTA and not PLAIN_CODEX_RE.match(fields["command"]):
        raise ValueError("quota = codex needs a command that starts with codex itself")


def listed(value):
    return [item.strip() for item in value.split(",") if item.strip()]


def pairs(value, allowed):
    """{key: value} from `a:1, b:2` or `a 1, b 2`."""
    found = {}
    for item in listed(value or ""):
        key, _, given = re.sub(r"\s*[:\s]\s*", "\0", item, count=1).partition("\0")
        if key not in allowed or not given:
            raise ValueError("cannot read `%s`; expected one of %s with a value"
                             % (item, ", ".join(allowed)))
        if key in found:
            raise ValueError("%s is given twice" % key)
        found[key] = given
    return found


def percents(value, allowed):
    found = {key: float(given) for key, given in pairs(value, allowed).items()}
    if any(not 0 <= share <= 100 for share in found.values()):  # nan fails too
        raise ValueError("a percentage must lie between 0 and 100")
    return found


def folders_from(value):
    """The declared folders, absolute. One that holds the whole home folder is
    refused: it would let every personal project through."""
    if value is None:
        return ()
    folders = tuple(os.path.expanduser(item) for item in listed(value))
    if not folders:
        raise ValueError("folders names no folder; leave the line out for any folder")
    for folder in folders:
        if not os.path.isabs(folder):
            raise ValueError("folders must be absolute or start with ~: %s" % folder)
        if holds(folder, Path.home()):
            raise ValueError("folders is too broad, it holds your home folder: %s" % folder)
    return folders


# ── quota ──

def codex_home(command):
    named = CODEX_HOME_RE.search(command)
    if named:
        return os.path.expanduser(os.path.expandvars(next(filter(None, named.groups()))))
    return os.environ.get("CODEX_HOME") or os.path.expanduser("~/.codex")


def last_limits(path):
    """(timestamp, rate_limits) of the last reading in one Codex log, or None."""
    with open(path, "rb") as log:
        log.seek(max(0, os.path.getsize(path) - LOG_TAIL_BYTES))
        lines = log.read().splitlines()
    for line in reversed(lines):
        if b'"rate_limits"' not in line:
            continue
        try:
            entry = json.loads(line)
            limits = entry["payload"]["rate_limits"]
        except (ValueError, KeyError, TypeError):
            continue
        # A model with a limit of its own reports under another id.
        if isinstance(limits, dict) and limits.get("limit_id") in (None, CODEX_QUOTA):
            return str(entry.get("timestamp", "")), limits
    return None


def codex_usage(command, now):
    """{window: percent used} from the newest reading, or {} when there is
    none. A window past its reset counts as unused; one that is missing raises,
    since the other alone does not show there is quota."""
    logs = glob.glob(os.path.join(glob.escape(codex_home(command)), "sessions/*/*/*/*.jsonl"))
    newest = sorted(logs, key=os.path.getmtime, reverse=True)[:LOGS_READ]
    readings = [reading for reading in map(last_limits, newest) if reading]
    if not readings:
        return {}
    limits = max(readings, key=lambda reading: reading[0])[1]
    used = {}
    for window, label in (("primary", "5h"), ("secondary", "week")):
        reading = limits[window]
        used[label] = 0.0 if reading["resets_at"] <= now else float(reading["used_percent"])
    return used


def tallied_usage(name, now):
    """{window: percent used} by this file's own count. A line that cannot be
    read raises: a tally with a hole in it would show quota to spare."""
    try:
        lines = tally_file().read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        lines = []
    used = 0.0
    for entry in map(json.loads, filter(str.strip, lines)):
        at, share = float(entry["at"]), float(entry["share"])
        if not math.isfinite(at + share) or share < 0:
            raise ValueError("neither a time nor a share")
        if entry["tool"] == name and at > now - WINDOW_SECONDS:
            used += share
    return {"5h by count": used}


def tally(tool, job, now):
    """Write down a job this tool was chosen for, as one appended line, so two
    sessions picking at once both count."""
    entry = {"tool": tool.name, "at": int(now), "share": tool.estimates.get(job.tier, 0.0) * job.count}
    try:
        with open(tally_file(), "a", encoding="utf-8") as log:
            log.write(json.dumps(entry) + "\n")
    except OSError as exc:
        print("subagent-runner: this job was not counted: %s" % exc, file=sys.stderr)


def usage(tool, now):
    if tool.quota == UNKNOWN_QUOTA:
        return {}
    try:
        if tool.quota == COUNTED_QUOTA:
            return tallied_usage(tool.name, now)
        return codex_usage(tool.command, now)
    except (OSError, KeyError, TypeError, ValueError, OverflowError):
        if tool.quota == COUNTED_QUOTA:  # Codex's log format has no promise; this one is ours
            print("subagent-runner: %s cannot be read, so %s takes only small reads"
                  % (tally_file(), tool.name), file=sys.stderr)
        return {}


def is_reset(until, now):
    """Whether a tool can sensibly rest until then; false for nan."""
    return isinstance(until, (int, float)) and now < until <= now + LONGEST_REST_SECONDS


def resting(now):
    """{tool name: when it may be used again} for tools reported exhausted."""
    try:
        held = json.loads(resting_file().read_text(encoding="utf-8"))
        return {name: until for name, until in held.items() if is_reset(until, now)}
    except (OSError, ValueError, AttributeError):
        return {}


# ── the choice ──

class Job(NamedTuple):
    kind: str
    tier: str
    count: int = 1
    small: bool = False


def clock(epoch):
    return time.strftime("%m-%d %H:%M", time.localtime(epoch))


def objection(tool, job, folder, now):
    """(why this tool cannot take the job, None) or (None, why it can)."""
    until = resting(now).get(tool.name)
    if not tool.covers(folder):
        return "not for this folder", None
    if job.kind not in tool.uses:
        return "not for %s work" % job.kind, None
    if job.tier not in tool.models:
        return "no model for the %s tier" % job.tier, None
    if until:
        return "out of quota until %s" % clock(until), None
    used = usage(tool, now)
    estimate = tool.estimates.get(job.tier)
    if (not used or estimate is None) and not (job.small and job.kind == "read" and job.count == 1):
        unreadable = "quota cannot be read"
        if tool.quota == COUNTED_QUOTA:
            unreadable = "%s cannot be read" % tally_file()
        unknown = unreadable if not used else "no estimate for the %s tier" % job.tier
        return "%s, so it takes one small read-only job at a time" % unknown, None
    share = (estimate or 0) * job.count
    limit = tool.limits[job.kind]
    sums = ", ".join("%s %g%% + %g%%" % (window, part, share) for window, part in used.items())
    if any(part + share > limit for part in used.values()):
        return "%s passes the %g%% limit" % (sums, limit), None
    return None, "%s within the %g%% limit" % (sums, limit) if used else "a small read-only job"


def pick(job, folder, now=None):
    """(tool, why) for the first tool that can take the job, or (None, reasons)
    when the built-in subagent should. Raises Malformed."""
    now = time.time() if now is None else now
    passed = []
    for tool in tools() or []:
        against, why = objection(tool, job, folder, now)
        if not against:
            return tool, why
        passed.append("%s: %s" % (tool.name, against))
    return None, passed


# ── the command line ──

def say_malformed(exc):
    print("subagent-runner: %s is ignored: %s" % (order_file(), exc), file=sys.stderr)


def show(_):
    try:
        found = tools()
    except Malformed as exc:
        say_malformed(exc)
        found = []
    if found is None:
        print(UNSET)
        return
    here = [tool for tool in found if tool.covers(os.getcwd())]
    for tool in here:
        print("[%s] %s: %s" % (tool.name, ", ".join(tool.uses), tool.command))
    if not here:
        print(DECLINED)


def show_pick(args):
    job = Job(args.kind, args.tier, args.count, args.small)
    try:
        tool, why = pick(job, os.getcwd())
    except Malformed as exc:
        say_malformed(exc)
        tool, why = None, ["every tool: %s is ignored: %s" % (order_file(), exc)]
    if tool:
        if tool.quota == COUNTED_QUOTA:
            tally(tool, job, time.time())
        print("runner=%s\ncommand=%s\nbecause=%s" % (tool.name, tool.command_for(job.tier), why))
        return
    print("runner=%s" % BUILTIN)
    for reason in why:
        print("passed=%s" % reason)


def rest(args):
    if args.name not in [tool.name for tool in tools() or []]:
        sys.exit("subagent-runner: no tool named %s in %s" % (args.name, order_file()))
    now = time.time()
    until = now + WINDOW_SECONDS if args.until is None else args.until
    if not is_reset(until, now):
        sys.exit("subagent-runner: --until takes a time in epoch seconds, within the next 8 days")
    held = {**resting(now), args.name: until}
    path = resting_file()
    fresh = path.with_name("%s.%d" % (path.name, os.getpid()))
    fresh.write_text(json.dumps(held) + "\n", encoding="utf-8")
    os.replace(fresh, path)
    print("%s is left out until %s" % (args.name, clock(until)))


def positive(text):
    count = int(text)
    if count < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return count


def main():
    for stream in (sys.stdout, sys.stderr):  # a Windows console may not be UTF-8
        stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="subagent-runner.sh")
    verbs = parser.add_subparsers(dest="verb", required=True)
    verbs.add_parser("show").set_defaults(run=show)
    choose = verbs.add_parser("pick")
    choose.add_argument("kind", choices=KINDS)
    choose.add_argument("tier", choices=TIERS)
    choose.add_argument("--count", type=positive, default=1)
    choose.add_argument("--small", action="store_true")
    choose.set_defaults(run=show_pick)
    spent = verbs.add_parser("exhausted")
    spent.add_argument("name")
    spent.add_argument("--until", type=float)
    spent.set_defaults(run=rest)
    args = parser.parse_args()
    try:
        args.run(args)
    except Malformed as exc:
        say_malformed(exc)
        sys.exit(1)


if __name__ == "__main__":
    main()
