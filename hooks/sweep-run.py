#!/usr/bin/env python3
"""sweep-run.py — one record per sweep run, and the lock that record holds.

    sweep-run.py start <name> [--scope S] [--lock KEY] [--dry-run]
    sweep-run.py end <name> [--verdict stirred|quiet|error] [--detail TEXT]
    sweep-run.py release <KEY>      free a stuck lock by hand
    sweep-run.py beat               hook mode: PreToolUse payload on stdin
    sweep-run.py session-end        hook mode: SessionEnd payload on stdin

A run is ~/.skadi/board/sweeprun-<id>.json, which the situation board reads.
Locks are not stored apart: a key is held while a live run carries it, so the
two cannot disagree. KEY is `tickets:<tracker>:<project>` or `mend:<repo path>`.

A sweep that rides another (anduin over aule, moria over durin) joins the outer
run as a frame rather than opening a second one.

`start` exits 3 when another session holds the key. Hook modes always exit 0: a
broken board must never block a tool call. Locks are local to this machine.

Without CLAUDE_CODE_SESSION_ID (Codex), start and end do nothing and say so.

Test seams: BOARD_DIR, SWEEP_NOW (epoch seconds).
"""
import argparse
import contextlib
import glob
import json
import os
import subprocess
import sys
import time
import uuid

CHANNEL = "sweeprun"
SILENCE_LIMIT_S = 30 * 60
WAITING_LIMIT_S = 24 * 60 * 60
DONE_KEPT_S = 24 * 60 * 60
BEAT_EVERY_S = 10
MUTEX_STALE_S = 10
BEAT_WAIT_S = 3
COMMAND_WAIT_S = 15  # past MUTEX_STALE_S, so a leftover mutex is taken over
ABANDONED_AFTER_S = 2 * 24 * 60 * 60
EXIT_LOCKED = 3
ASKING_TOOL = "AskUserQuestion"
TRACKER_ALIASES = {"yt": "youtrack"}
RIDES = {"anduin": {"glorfindel", "aule"}, "rhovanion": {"anduin"}, "moria": {"durin"}}
HERE = os.path.dirname(os.path.abspath(__file__))


def board_dir():
    return os.environ.get("BOARD_DIR") or os.path.expanduser("~/.skadi/board")


def now():
    return int(os.environ.get("SWEEP_NOW") or time.time())


@contextlib.contextmanager
def mutex(wait_s=COMMAND_WAIT_S):
    """Serialise read-check-write across sessions; mkdir is atomic on every OS."""
    os.makedirs(board_dir(), exist_ok=True)
    path = os.path.join(board_dir(), ".sweeprun.mutex")
    deadline = time.monotonic() + wait_s
    while True:
        try:
            os.mkdir(path)
            break
        except FileExistsError:
            with contextlib.suppress(OSError):
                if time.time() - os.path.getmtime(path) > MUTEX_STALE_S:
                    os.rmdir(path)
            if time.monotonic() > deadline:
                raise TimeoutError("mutex %s not obtained in %ds" % (path, wait_s))
            time.sleep(0.05)
    try:
        yield
    finally:
        with contextlib.suppress(OSError):
            os.rmdir(path)


def load_runs():
    runs = []
    for path in glob.glob(os.path.join(board_dir(), CHANNEL + "-*.json")):
        try:
            with open(path, encoding="utf-8") as fh:
                runs.append(json.load(fh))
        except (OSError, ValueError) as err:
            print("sweep-run: skipping unreadable %s: %s" % (path, err), file=sys.stderr)
    return runs


def path_of(run):
    return os.path.join(board_dir(), "%s-%s.json" % (CHANNEL, run["id"]))


def save(run):
    temp = path_of(run) + ".tmp"
    with open(temp, "w", encoding="utf-8") as fh:
        json.dump(run, fh, ensure_ascii=False, indent=2)
    os.replace(temp, path_of(run))


def publish():
    manifest = os.path.join(HERE, "board-manifest.py")
    subprocess.run([sys.executable, manifest, board_dir()], check=False)


def is_open(run):
    return run["state"] in ("running", "waiting")


def is_live(run):
    limit = WAITING_LIMIT_S if run["state"] == "waiting" else SILENCE_LIMIT_S
    return is_open(run) and now() - run["updated"] <= limit


def locks_of(run):
    return {f["lock"] for f in run["frames"] if f.get("lock")}


def holder(key, session, runs):
    for run in runs:
        if run["session"] != session and is_live(run) and key in locks_of(run):
            return run
    return None


def close(run, state, detail=None, verdict=None):
    run.update(state=state, verdict=verdict, frames=[], updated=now())
    if detail:
        run["detail"] = detail
    save(run)


def repo_root(path):
    """The git directory a repo's checkouts share, so subdirectories and linked
    worktrees lock the same key; the path itself when it is no git tree. The git
    directory, not its parent: submodules and bare repos share parents."""
    path = os.path.realpath(os.path.expanduser(path))
    try:
        found = subprocess.run(
            ["git", "-C", path, "rev-parse", "--git-common-dir"],
            capture_output=True, encoding="utf-8", errors="replace", timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return os.path.normcase(path)
    if found.returncode != 0:
        return os.path.normcase(path)
    common = os.path.realpath(os.path.join(path, found.stdout.strip()))
    return os.path.normcase(common)


def normal_key(key):
    if key and key.startswith("mend:"):
        return "mend:" + repo_root(key[len("mend:"):])
    if key and key.startswith("tickets:"):
        _, tracker, project = (key.casefold().split(":", 2) + ["", ""])[:3]
        return "tickets:%s:%s" % (TRACKER_ALIASES.get(tracker, tracker), project)
    return key


def joinable(run, args):
    """A real sweep never joins a dry run: it would take no lock and say nothing."""
    if run["dry_run"] and not args.dry_run:
        return False
    return any(args.name in RIDES.get(f["name"], ()) for f in run["frames"])


def prune(runs):
    for run in runs:
        kept = ABANDONED_AFTER_S if is_open(run) else DONE_KEPT_S
        if now() - run["updated"] > kept:
            with contextlib.suppress(OSError):
                os.remove(path_of(run))


def refusal(key, other):
    minutes = (now() - other["updated"]) // 60
    return (
        "locked: %s is held by %s in session %s (%s, last active %dm ago). "
        "If that run is dead: ~/.claude/hooks/sweep-run.py release '%s'"
        % (key, other["name"], other["session"][:8], other["state"], minutes, key)
    )


def start(args, session):
    key = None if args.dry_run else normal_key(args.lock)
    with mutex():
        runs = load_runs()
        prune(runs)
        other = holder(key, session, runs) if key else None
        if other:
            publish()
            print(refusal(key, other))
            return EXIT_LOCKED
        mine = [r for r in runs if r["session"] == session and is_open(r)]
        run = next((r for r in mine if joinable(r, args)), None)
        if run is None:
            for stale in mine:
                close(stale, "lost", detail="superseded by a new %s" % args.name)
            run = new_run(args, session)
        if run["dry_run"]:
            key = None
        run["frames"].append({"name": args.name, "scope": args.scope, "lock": key})
        run.update(state="running", updated=now())
        save(run)
        publish()
    print("started %s (%s)" % (args.name, run["id"]))
    return 0


def new_run(args, session):
    return {
        "channel": CHANNEL, "id": uuid.uuid4().hex[:12], "name": args.name,
        "scope": args.scope, "session": session, "dry_run": args.dry_run,
        "state": "running", "verdict": None, "detail": None, "frames": [],
        "started": now(), "updated": now(),
    }


def end(args, session):
    with mutex():
        for run in load_runs():
            names = [f["name"] for f in run["frames"]]
            if run["session"] != session or args.name not in names:
                continue
            del run["frames"][len(names) - 1 - names[::-1].index(args.name):]
            if run["frames"]:
                run["updated"] = now()
                save(run)
            else:
                close(run, "done", detail=args.detail, verdict=args.verdict)
            break
        else:
            print("sweep-run: no open %s run in this session" % args.name, file=sys.stderr)
            return 1
        publish()
    print("ended %s" % args.name)
    return 0


def release(args):
    key, freed = normal_key(args.key), 0
    with mutex():
        for run in load_runs():
            if is_open(run) and key in locks_of(run):
                close(run, "lost", detail="released by hand")
                freed += 1
        publish()
    if not freed:
        print("sweep-run: no open run holds %s" % key, file=sys.stderr)
        return 1
    print("released %s (%d run(s))" % (key, freed))
    return 0


def beat_one(run, state, runs):
    expired = not is_live(run)
    if expired and any(holder(k, run["session"], runs) for k in locks_of(run)):
        close(run, "lost", detail="lock taken after a silence")
        return
    if state == run["state"] and not expired and now() - run["updated"] < BEAT_EVERY_S:
        return
    run.update(state=state, updated=now())
    save(run)


def open_runs_of(session):
    """Read without the mutex, so a session running no sweep never waits on it."""
    if not session or not glob.glob(os.path.join(board_dir(), CHANNEL + "-*.json")):
        return []
    return [r for r in load_runs() if r["session"] == session and is_open(r)]


def beat(payload):
    session = payload.get("session_id")
    mine = open_runs_of(session)
    if not mine:
        return
    # A subagent's call while the user is being asked does not end the wait.
    if payload.get("agent_id") and all(r["state"] == "waiting" for r in mine):
        return
    asking = payload.get("tool_name") == ASKING_TOOL and payload.get("hook_event_name") == "PreToolUse"
    with mutex(BEAT_WAIT_S):
        runs = load_runs()
        for run in runs:
            if run["session"] == session and is_open(run):
                beat_one(run, "waiting" if asking else "running", runs)


def session_end(payload):
    session = payload.get("session_id")
    if not open_runs_of(session):
        return
    with mutex(BEAT_WAIT_S):
        for run in load_runs():
            if run["session"] == session and is_open(run):
                close(run, "lost", detail="session ended")
        publish()


def hook_mode(action):
    try:
        action(json.loads(sys.stdin.buffer.read().decode("utf-8", "replace")))
    except Exception as err:  # a board fault must never block the tool call
        print("sweep-run: %s" % err, file=sys.stderr)
    return 0


def parse(argv):
    parser = argparse.ArgumentParser(prog="sweep-run.py")
    verbs = parser.add_subparsers(dest="verb", required=True)
    starting = verbs.add_parser("start")
    starting.add_argument("name")
    starting.add_argument("--scope")
    starting.add_argument("--lock")
    starting.add_argument("--dry-run", action="store_true")
    ending = verbs.add_parser("end")
    ending.add_argument("name")
    ending.add_argument("--verdict", choices=("stirred", "quiet", "error"))
    ending.add_argument("--detail")
    verbs.add_parser("release").add_argument("key")
    verbs.add_parser("beat")
    verbs.add_parser("session-end")
    return parser.parse_args(argv)


def main(argv):
    args = parse(argv)
    if args.verb == "beat":
        return hook_mode(beat)
    if args.verb == "session-end":
        return hook_mode(session_end)
    try:
        return command(args)
    except OSError as err:  # TimeoutError included: say so, never hang or trace
        print("sweep-run: %s" % err, file=sys.stderr)
        return 1


def command(args):
    if args.verb == "release":
        return release(args)
    session = os.environ.get("CLAUDE_CODE_SESSION_ID")
    if not session:
        print("sweep-run: no session id; %s runs without a lock or a tile" % args.name, file=sys.stderr)
        return 0
    return start(args, session) if args.verb == "start" else end(args, session)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
