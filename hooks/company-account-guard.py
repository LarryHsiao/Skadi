#!/usr/bin/env python3
"""PreToolUse hook (Bash): under a profile whose external runner is scoped to
work (`scope=work` in its subagent-runner.md), deny a call that runs Codex or
the work Claude account anywhere but beneath the machine's declared work root.
CLAUDE.md already asks a session to run `subagent-runner.sh show` first; this
holds the one that types the CLI without asking.

Where a call may run is not decided here: `subagent-runner.sh show` is asked in
the folder the call would run in, so the guard and the rule cannot disagree. A
folder the text does not settle (`cd "$(…)"`) reads as outside.

It reads the command's text, with enough shell to follow quotes, heredocs,
substitutions, subshells, `cd` and plain variables. A call hidden in a script,
an `eval`, or a heredoc fed to a shell is not seen. It guards against a slip,
not against intent. Commands the user types with `!`, or in another terminal,
never reach it.

Fails open: a malformed payload, or an error in the guard itself, lets the
command through with one line on stderr. A broken guard must not stop work.
"""

import itertools
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
RUNNER = HERE / "subagent-runner.sh"
MENTION_RE = re.compile(r"codex|claude")
HEREDOC_RE = re.compile(
    r"<<-?[ \t]*(['\"]?)(\w+)\1([^\n]*)\n(?:.*?\n)??[ \t]*\2(?=[ \t]*(?:\n|\)|$))", re.S)
ASSIGNMENT_RE = re.compile(r"(\w+)=(.*)", re.S)
VARIABLE_RE = re.compile(r"\$(?:\{(\w+)\}|(\w+))")
# Stands where a substitution's output would, whose text cannot be known.
UNKNOWN = "\0"
# Stands where a redirection operator was; the word after it is its target.
REDIRECTION = " \1 "
REDIRECT_RE = re.compile(r"[<>]+[&|]?")
LAUNCHERS = frozenset((
    "if", "then", "do", "else", "elif", "while", "until", "!", "{", "time", "env", "exec",
    "command", "nice", "nohup", "sudo", "xargs", "timeout", "gtimeout", "caffeinate",
    "stdbuf", "npx", "bunx", "rtk", "export"))
# Launcher options whose value is the next word.
VALUED_OPTIONS = frozenset((
    "-u", "-C", "-I", "-n", "-P", "-L", "-d", "-a", "-s", "-k", "--signal", "--kill-after",
    "--unset", "--user", "--max-args", "--max-procs"))
SHELLS = frozenset(("bash", "sh", "zsh"))
SHELL_SCRIPT_RE = re.compile(r"-[a-z]*c")
CODEX = "codex"
CLAUDE_NAMES = frozenset(("claude", "claude-work"))
CODEX_WORK_VERBS = frozenset(("exec", "e", "review"))
# What each CLI answers about itself, sending no folder's content.
SELF_VERBS = frozenset(("auth", "login", "logout", "mcp", "plugin", "doctor", "update"))
SELF_OPTIONS = frozenset(("--version", "-v", "-V", "--help", "-h"))
ADDED_FOLDERS = "--add-dir"
FOLDER_OPTIONS = ("--cd", "-C", ADDED_FOLDERS)
REASON = (
    "Blocked: this runs {account} from {folder}, which is not beneath this "
    "machine's declared work root, so personal code would reach the company "
    "account. Use the Agent tool instead. For work code, run it from a folder "
    "named literally beneath the root that `~/.claude/hooks/work-root.sh show` prints."
)


class Shell:
    """What the text read so far has settled: the folder and the variables.
    A folder of None is one the text does not settle."""

    def __init__(self, folder, variables):
        self.folder = folder
        self.variables = variables

    def copy(self):
        return Shell(self.folder, dict(self.variables))

    def expanded(self, word):
        """The word with ~ and variables filled in, or None when it holds one
        that is not known."""
        known = {**self.variables, "PWD": self.folder or UNKNOWN}
        text = VARIABLE_RE.sub(lambda m: known.get(m.group(1) or m.group(2), UNKNOWN), word)
        if UNKNOWN in text or "$" in text:
            return None
        if text == "~" or text.startswith("~/"):
            return self.variables.get("HOME", "~") + text[1:]
        return text

    def resolved(self, word):
        """The folder this word names from here, or None."""
        path = self.expanded(word)
        if path is None or path == "-":
            return None
        if os.path.isabs(path):
            return path
        return os.path.join(self.folder, path) if self.folder else None


class Script:
    """Shell text, read one character at a time into its simple commands."""

    def __init__(self, text, shell):
        self.text = HEREDOC_RE.sub(lambda m: " " + m.group(3), text).replace("\\\n", " ")
        self.shell = shell
        self.at = 0
        self.piece = ""
        self.quote = ""
        self.outer = []  # what each open substitution or subshell interrupted

    def commands(self):
        """Each simple command with the Shell it runs under, innermost first.
        The consumer updates that Shell in place, so a `cd` holds for what
        follows it; a subshell or substitution works on a copy."""
        while self.at < len(self.text):
            ch = self.text[self.at]
            if self.quote == "'" or ch == "\\":
                self._literal(ch)
            elif self.outer and not self.quote and ch == self.outer[-1][0]:
                yield self.piece, self.shell
                _, self.piece, self.quote, self.shell = self.outer.pop()
                self.at += 1
            elif ch == "`" or self.text.startswith("$(", self.at):
                self._enter(ch, UNKNOWN)
            elif self.quote or ch == '"' or ch == "'":
                self._quoted(ch)
            elif ch in ";&|\n()":  # an unopened `)` ends a case pattern
                yield self.piece, self.shell
                self.piece = ""
                self._enter(ch, "") if ch == "(" else self._skip(1)
            else:
                self._plain(ch)
        yield self.piece, self.shell

    def _skip(self, count):
        self.at += count

    def _literal(self, ch):
        width = 1 if self.quote == "'" else 2
        if self.quote == "'" == ch:
            self.quote = ""
        self.piece += self.text[self.at:self.at + width]
        self._skip(width)

    def _quoted(self, ch):
        if ch == self.quote:
            self.quote = ""
        elif not self.quote:
            self.quote = ch
        self.piece += ch
        self._skip(1)

    def _enter(self, ch, left_behind):
        closing = "`" if ch == "`" else ")"
        self.outer.append((closing, self.piece + left_behind, self.quote, self.shell))
        self.piece, self.quote, self.shell = "", "", self.shell.copy()
        self._skip(2 if ch == "$" else 1)

    def _plain(self, ch):
        """An unquoted character: a comment, a redirection, or itself."""
        if ch == "#" and (not self.piece or self.piece[-1].isspace()):
            end = self.text.find("\n", self.at)
            self.at = len(self.text) if end < 0 else end
        elif ch in "<>":
            before = self.piece.rstrip("0123456789")  # the `2` of `2>`
            if not before or before[-1].isspace():
                self.piece = before
            self.piece += REDIRECTION
            self._skip(REDIRECT_RE.match(self.text, self.at).end() - self.at)
        else:
            self.piece += ch
            self._skip(1)


def words_of(piece):
    """The piece's words, each redirection and its target left out."""
    try:
        words = shlex.split(piece)
    except ValueError:  # an unbalanced quote: a rough reading beats none
        words = piece.split()
    mark = REDIRECTION.strip()
    return [word for before, word in zip([""] + words, words) if mark not in (before, word)]


def unwrapped(words, shell):
    """(command words, variables set for it) once assignments and launchers
    are taken off the front."""
    own = {}
    rest = list(words)
    launched = False
    while rest:
        assignment = ASSIGNMENT_RE.fullmatch(rest[0])
        if assignment:
            value = shell.expanded(assignment.group(2))
            own[assignment.group(1)] = UNKNOWN if value is None else value
        elif rest[0] in LAUNCHERS:
            launched = True
        elif launched and rest[0] in VALUED_OPTIONS and rest[1:] and not watched(rest[1]):
            rest.pop(0)
        elif not (launched and re.fullmatch(r"-.*|\d+[smhd]?", rest[0])):
            break
        rest.pop(0)
    return rest, own


def watched(word):
    """Whether this word names a CLI, or a shell that could start one."""
    return os.path.basename(word) in SHELLS | CLAUDE_NAMES | {CODEX}


def work_claude_root():
    """The work profile's Claude config folder on this machine."""
    registry = Path.home() / ".skadi/install/roots.tsv"
    if registry.is_file():
        for line in registry.read_text(encoding="utf-8").splitlines():
            fields = line.split("\t")
            if len(fields) == 3 and fields[0] == "work":
                return fields[1]
    return str(Path.home() / ".claude-work")


def account_of(words, variables):
    """The company account these command words would spend, or None."""
    name = os.path.basename(words[0])
    if SELF_VERBS.intersection(words[1:2]) or SELF_OPTIONS.intersection(words[1:]):
        return None
    if name == CODEX:
        return "Codex" if CODEX_WORK_VERBS.intersection(words[1:]) else None
    if name not in CLAUDE_NAMES:
        return None
    root = variables.get("CLAUDE_CONFIG_DIR", "")
    if name == "claude-work" or root == UNKNOWN or (
            root and os.path.realpath(root) == os.path.realpath(work_claude_root())):
        return "the work Claude account"
    return None


def folders_of(words, shell):
    """Every folder this call would read: the one it runs in, and any it names."""
    named = []
    for i, word in enumerate(words):
        option, joined, value = word.partition("=")
        if option not in FOLDER_OPTIONS:
            continue
        if joined:
            named.append(value)
        elif option == ADDED_FOLDERS and os.path.basename(words[0]) in CLAUDE_NAMES:
            # claude reads every word up to its next option as a folder.
            named += itertools.takewhile(lambda w: not w.startswith("-"), words[i + 1:])
        else:
            named += words[i + 1:i + 2]
    return [shell.folder] + [shell.resolved(name) for name in named]


def company_calls(text, shell):
    """(account, folder) for each company-account call in the text."""
    for piece, here in Script(text, shell).commands():
        words, own = unwrapped(words_of(piece), here)
        if not words:
            here.variables.update(own)
            continue
        name = os.path.basename(words[0])
        if name in ("cd", "pushd"):
            target = [w for w in words[1:] if w == "-" or not w.startswith("-")]
            here.folder = here.resolved(target[0] if target else "~")
        elif name in SHELLS:
            script = next((after for word, after in zip(words, words[1:])
                           if SHELL_SCRIPT_RE.fullmatch(word)), "")
            yield from company_calls(script, Shell(here.folder, {**here.variables, **own}))
        else:
            account = account_of(words, {**here.variables, **own})
            if account:
                yield from ((account, folder) for folder in folders_of(words, here))


def scoped():
    """Whether this profile's runner is held to work. Any mention counts, as it
    does in subagent-runner.sh."""
    profile = os.environ.get("SKADI_PROFILE") or "default"
    runner = Path.home() / ".skadi/profiles" / profile / "subagent-runner.md"
    return runner.is_file() and "scope" in runner.read_text(encoding="utf-8").lower()


def beneath_work_root(folder):
    if folder is None or not os.path.isdir(folder):
        return False
    shown = subprocess.run(["bash", str(RUNNER), "show"], cwd=folder,
                           capture_output=True, text=True, timeout=10)
    return shown.returncode == 0 and shown.stdout.strip() not in ("", "none", "unset")


def main():
    try:
        payload = json.load(sys.stdin)
        text = payload["tool_input"]["command"]
        if not MENTION_RE.search(text) or not scoped():
            return
        shell = Shell(payload.get("cwd") or os.getcwd(), dict(os.environ))
        denied = next(((account, folder) for account, folder in company_calls(text, shell)
                       if not beneath_work_root(folder)), None)
    except Exception as exc:  # fail open: a broken guard must never block the call
        print("company-account-guard: skipped (%s: %s)" % (type(exc).__name__, exc), file=sys.stderr)
        return
    if denied:
        account, folder = denied
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": REASON.format(
                account=account, folder=folder or "a folder the command does not name plainly"),
        }}))


if __name__ == "__main__":
    main()
