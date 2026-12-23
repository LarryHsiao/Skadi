#!/usr/bin/env python3
"""PreToolUse hook (Bash): deny a call that runs an outside AI tool in a folder
its `folders` line does not name, in the profile's subagent-runner.md. Such a
line marks a tool lent for some projects only, a company account say. CLAUDE.md
already asks a session to run `subagent-runner.sh pick` first; this holds the
one that types the CLI without asking.

Which tools are held, and where each may run, is read through
subagent_runner.py, so the guard and the rule cannot disagree. A Codex or
Claude call is told apart by its config folder, any other CLI by its name alone.
What the text does not settle reads as the stricter case: a folder
(`cd "$(…)"`) as outside, an account as each one it could be.

When that file is malformed nobody can say which account was lent, so Codex and
every Claude account but the session's own are denied everywhere until it is
mended.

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
import sys
from pathlib import Path
from typing import NamedTuple

import subagent_runner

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
    "stdbuf", "npx", "bunx", "uvx", "rtk", "export"))
# Launcher options whose value is the next word.
VALUED_OPTIONS = frozenset((
    "-u", "-C", "-I", "-n", "-P", "-L", "-d", "-a", "-s", "-k", "--signal", "--kill-after",
    "--unset", "--user", "--max-args", "--max-procs"))
SHELLS = frozenset(("bash", "sh", "zsh"))
# What may be handed a tool that is itself a script.
INTERPRETER_RE = re.compile(r"(?:bash|sh|zsh|python[\d.]*|node|ruby|perl)(?:\.exe)?")
SHELL_SCRIPT_RE = re.compile(r"-[a-z]*c")
CODEX = "codex"
CLAUDE = "claude"
# The variable that names each CLI's config folder, and so its account.
HOME_VARIABLES = {CODEX: "CODEX_HOME", CLAUDE: "CLAUDE_CONFIG_DIR"}
# The README's alias form: `claude-acme` runs Claude on the acme profile's
# folder. A file name (`claude-md-excludes.py`) holds a dot and is no alias.
ALIAS_RE = re.compile(r"(claude|codex)-([\w-]+)")
CODEX_WORK_VERBS = frozenset(("exec", "e", "review"))
# What each CLI answers about itself, sending no folder's content.
SELF_VERBS = frozenset(("auth", "login", "logout", "mcp", "plugin", "doctor", "update"))
SELF_OPTIONS = frozenset(("--version", "-v", "-V", "--help", "-h"))
ADDED_FOLDERS = "--add-dir"
FOLDER_OPTIONS = ("--cd", "-C", ADDED_FOLDERS)
REASON = (
    "Blocked: this runs {account} from {folder}, and {file} keeps that tool to "
    "{allowed}. Use the Agent tool instead, or run it from a folder named "
    "literally beneath one of those."
)
MALFORMED_REASON = (
    "Blocked: this runs {account}, and {file} cannot be taken at its word: "
    "{why}. Until it is mended nothing says where that account may be used. Use "
    "the Agent tool instead."
)


class Account(NamedTuple):
    """Whose quota a call spends: the CLI, and its config folder if it has one."""
    cli: str
    home: str = ""

    def __str__(self):
        if self.home == UNKNOWN:
            return "%s on a config folder that cannot be told" % self.cli
        return "%s on %s" % (self.cli, self.home) if self.home else self.cli

    def same_as(self, other):
        return (self.cli == other.cli and UNKNOWN not in (self.home, other.home)
                and os.path.realpath(self.home) == os.path.realpath(other.home))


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


def unwrapped(words, shell, names):
    """(command words, variables set for it) once assignments and launchers
    are taken off the front."""
    own = {}
    cleared = dict.fromkeys(HOME_VARIABLES.values(), "")
    rest = list(words)
    launched = False
    while rest:
        assignment = ASSIGNMENT_RE.fullmatch(rest[0])
        if assignment:
            value = shell.expanded(assignment.group(2))
            own[assignment.group(1)] = UNKNOWN if value is None else value
        elif rest[0] in LAUNCHERS:
            launched = True
        elif launched and rest[0] in ("-i", "--ignore-environment"):
            own.update(cleared)
        elif launched and rest[0].startswith("--unset="):
            own[rest[0].partition("=")[2]] = ""
        elif launched and rest[0] in VALUED_OPTIONS and rest[1:] and not watched(rest[1], names):
            if rest.pop(0) in ("-u", "--unset"):
                own[rest[0]] = ""
        elif not (launched and re.fullmatch(r"-.*|\d+[smhd]?", rest[0])):
            break
        rest.pop(0)
    return rest, own


def named(word):
    """The CLI this word names, without its folder or a pinned `@version`."""
    return re.sub(r"(?<=.)@.*", "", os.path.basename(word))


def watched(word, names):
    """Whether this word names a CLI, or a shell that could start one."""
    name = named(word)
    return name in SHELLS or name in names or bool(ALIAS_RE.fullmatch(name))


def home_of(cli, variables):
    return variables.get(HOME_VARIABLES[cli]) or os.path.expanduser("~/.%s" % cli)


def alias_home(cli, profile):
    """The config folder of a profile's alias, or UNKNOWN when there is none."""
    registry = Path.home() / ".skadi/install/roots.tsv"
    if registry.is_file():
        for line in registry.read_text(encoding="utf-8").splitlines():
            fields = line.split("\t")
            if len(fields) == 3 and fields[0] == profile:
                return fields[1 if cli == CLAUDE else 2]
    home = os.path.expanduser("~/.%s-%s" % (cli, profile))
    return home if os.path.isdir(home) else UNKNOWN


def account_of(word, variables, names):
    """The account the CLI this word names would spend, or None."""
    name = named(word)
    alias = ALIAS_RE.fullmatch(name)
    if name in HOME_VARIABLES:
        return Account(name, home_of(name, variables))
    if name in names:
        return Account(name)
    return Account(alias.group(1), alias_home(*alias.groups())) if alias else None


def spends(cli, words):
    """Whether the call does work, rather than ask the CLI about itself."""
    if cli not in HOME_VARIABLES:  # its flags are not known: `-v` may be verbose
        return not (len(words) == 2 and words[1] in SELF_OPTIONS)
    if SELF_VERBS.intersection(words[1:2]) or SELF_OPTIONS.intersection(words[1:]):
        return False
    return cli != CODEX or bool(CODEX_WORK_VERBS.intersection(words[1:]))


def script_run(words, names):
    """The words from the tool on, when an interpreter is handed one."""
    if INTERPRETER_RE.fullmatch(named(words[0])):
        at = next((i for i, word in enumerate(words) if i and not word.startswith("-")), 0)
        if at and named(words[at]) in names:
            return words[at:]
    return words


def folders_of(words, shell):
    """Every folder this call would read: the one it runs in, and any it names."""
    added = []
    for i, word in enumerate(words):
        option, joined, value = word.partition("=")
        if option not in FOLDER_OPTIONS:
            continue
        if joined:
            added.append(value)
        elif option == ADDED_FOLDERS and named(words[0]).startswith(CLAUDE):
            # claude reads every word up to its next option as a folder.
            added += itertools.takewhile(lambda w: not w.startswith("-"), words[i + 1:])
        else:
            added += words[i + 1:i + 2]
    return [shell.folder] + [shell.resolved(name) for name in added]


def calls(text, shell, names):
    """(account, folder) for each AI tool call in the text."""
    for piece, here in Script(text, shell).commands():
        words, own = unwrapped(words_of(piece), here, names)
        if not words:
            here.variables.update(own)
            continue
        words = script_run(words, names)
        name = named(words[0])
        if name == "unset":
            here.variables.update(dict.fromkeys(words[1:], ""))
        elif name in ("cd", "pushd"):
            target = [w for w in words[1:] if w == "-" or not w.startswith("-")]
            here.folder = here.resolved(target[0] if target else "~")
        elif name in SHELLS:
            script = next((after for word, after in zip(words, words[1:])
                           if SHELL_SCRIPT_RE.fullmatch(word)), "")
            yield from calls(script, Shell(here.folder, {**here.variables, **own}), names)
        else:
            account = account_of(words[0], {**here.variables, **own}, names)
            if account and spends(account.cli, words):
                yield from ((account, folder) for folder in folders_of(words, here))


def lent(tools, shell):
    """[(account, tool)] for each tool, its account read from its command."""
    found = []
    for tool in tools:
        words, own = unwrapped(words_of(tool.command), shell, ())
        found.append((account_of(words[0], {**shell.variables, **own}, {named(words[0])}), tool))
    return found


def permitted(account, folder, accounts):
    """Whether the order file lets this account work in the folder. One it does
    not list is held as strictly as every listed one it could be: any account of
    that CLI when its own cannot be told, and for Codex any other account."""
    exact = [tool for holder, tool in accounts if holder.same_as(account)]
    if exact:
        return any(tool.covers(folder) for tool in exact)
    if account.home != UNKNOWN and account.cli != CODEX:
        accounts = [(holder, tool) for holder, tool in accounts if holder.home == UNKNOWN]
    return all(tool.covers(folder) for holder, tool in accounts if holder.cli == account.cli)


def refusal(text, shell):
    """Why this command must not run, or None."""
    file = subagent_runner.order_file()
    try:
        accounts = lent(subagent_runner.tools() or [], shell)
    except subagent_runner.Malformed as exc:
        own = Account(CLAUDE, home_of(CLAUDE, shell.variables))
        held = next((account for account, _ in calls(text, shell, HOME_VARIABLES)
                     if not account.same_as(own)), None)
        return held and MALFORMED_REASON.format(account=held, file=file, why=exc)
    names = {account.cli for account, _ in accounts}.union(HOME_VARIABLES)
    for account, folder in calls(text, shell, names):
        if not permitted(account, folder, accounts):
            allowed = sorted({declared for holder, tool in accounts
                              if holder.cli == account.cli for declared in tool.folders})
            return REASON.format(account=account, file=file, allowed=", ".join(allowed),
                                 folder=folder or "a folder the command does not name plainly")
    return None


def main():
    try:
        payload = json.load(sys.stdin)
        shell = Shell(payload.get("cwd") or os.getcwd(), dict(os.environ))
        reason = refusal(payload["tool_input"]["command"], shell)
    except Exception as exc:  # fail open: a broken guard must never block the call
        print("company-account-guard: skipped (%s: %s)" % (type(exc).__name__, exc), file=sys.stderr)
        return
    if reason:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }}))


if __name__ == "__main__":
    main()
