"""Which folder each command of a script runs in, as far as reading it can tell.

The walk follows a script the way the shell runs it and keeps every state the
shell may be in: a `cd` after && may not have run, a branch may not have been
taken, a loop may have gone round any number of times. A command is then judged in
each folder it may run in. A move the walk cannot read loses the folder, which is
a state of its own.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from itertools import chain
from typing import NamedTuple

from .path_rules import temp_folder
from .shell_commands import ASSIGNMENT, UNKNOWN, Handed, Program, handed_scripts, program_of
from .shell_tree import Command, Compound, Pipeline, Redirect, Script, Simple, Word, scripts_of
from .shell_words import (
    UnreadableError,
    as_value,
    brace_expansions,
    glob_matches,
    is_glob,
    plain,
    quote,
)

MOST_NESTED = 3
MOST_CALLS = 8
MOST_VALUES = 100
MOST_SHELLS = 32
MOST_PUSHED = 6
MOST_STEPS = 10_000

# $name or ${name}, but not $name:h or $name[1], which zsh reads as a part of the value.
_BY_NAME = re.compile(
    r"\$(?:\{([A-Za-z_][A-Za-z0-9_]*)\}|([A-Za-z_][A-Za-z0-9_]*)(?![A-Za-z0-9_:\[]))"
)
_FROM_ENVIRONMENT = ("HOME", "TMPDIR")
_DECLARES = {"declare", "export", "local", "readonly", "typeset"}
_SETS_VARIABLES = {"getopts", "mapfile", "printf", "read", "readarray", "unset", "vared"}
_MOVES_FILES = {"ln", "mv", "rm", "rmdir", "unlink"}
# After any other program a folder that is not there now may be.
_MAKES_NO_FOLDER = {
    "", ":", "[", "cat", "dd", "echo", "eval", "false", "grep", "head", "ls", "pwd", "rm", "rmdir",
    "sed", "sleep", "sort", "tail", "tee", "test", "touch", "true", "unlink", "wait",
}  # fmt: skip


class Shell(NamedTuple):
    """One state the shell may be in. A folder of None is one the walk lost track of."""

    folder: str | None
    previous: str | None = None
    stack: tuple[str | None, ...] = ()  # what pushd has put aside, newest first
    variables: tuple[tuple[str, str | None], ...] = ()  # marked as `shell_words` does
    functions: tuple[tuple[str, int], ...] = ()  # each name and the id of its body

    def value(self, name: str) -> str | None:
        """What a variable holds, or None when that is not known."""
        kept = {"PWD": self.folder, "OLDPWD": self.previous}.get(name)
        if kept is not None:
            return quote(kept)
        assigned = dict(self.variables)
        if name in assigned:
            return assigned[name]
        value = os.environ.get(name) if name in _FROM_ENVIRONMENT else None
        return quote(value) if value and not re.search(r"\s", value) else None

    def assign(self, name: str, value: str | None) -> Shell:
        """The state after `name=value`. A value the shell would split is not followed."""
        kept = [pair for pair in self.variables if pair[0] != name]
        known = None if value is None or re.search(r"\s", value) else as_value(value)
        return self._replace(variables=tuple(sorted([*kept, (name, known)])))

    def lost(self) -> Shell:
        """The state after a move that could have gone anywhere."""
        return self._replace(folder=None, previous=None, stack=())


Shells = frozenset[Shell]
_NONE: Shells = frozenset()


class Placed(NamedTuple):
    """A program, what it opens, and every state it may find the shell in and leave it in."""

    program: Program
    redirects: tuple[Redirect, ...]
    shells: Shells
    left: Shells


class _Ways(NamedTuple):
    """The states a command may leave: where it succeeded, and where it failed."""

    done: Shells
    failed: Shells = _NONE

    @property
    def all(self) -> Shells:
        return self.done | self.failed


def placed_commands(script: Script, folder: str | None) -> list[Placed]:
    """Every simple command of a script, with the states it may run in. Raises UnreadableError."""
    walk = _Walk()
    walk.script(script, frozenset([Shell(folder)]))
    return list(walk.placed.values())


def expand(word: Word, shell: Shell) -> str | None:
    """The word with ~ and the variables whose value is known written out.

    None when anything else is left for the shell to work out: another
    substitution, a variable of unknown value, ~user, a zsh modifier such as $x:h.
    """
    text = _home(word.text, shell)
    for place, script in enumerate(word.scripts):
        text = text.replace(f"$({place})", _printed(script, shell) or "$")
    known = _BY_NAME.sub(lambda match: _or_dollar(shell.value(match[1] or match[2])), text)
    return None if re.search(r"[$(]|^~", known) else known


def wildcard_matches(text: str, shell: Shell) -> list[str]:
    """What the wildcards of an expanded word match, each name as the shell would pass it on."""
    if not is_glob(text) or (shell.folder is None and not text.startswith("/")):
        return []
    start = "" if text.startswith("/") else os.path.join(shell.folder or "", "")
    return [quote(name[len(start) :]) for name in glob_matches(quote(start) + text)]


def _or_dollar(value: str | None) -> str:
    """A live $ is how `expand` sees that something is still unknown."""
    return "$" if value is None else value


def _home(text: str, shell: Shell) -> str:
    """The text with a leading ~ written out, or one after a name and =, where bash takes it too."""
    found = re.match(r"([A-Za-z_][A-Za-z0-9_]*=)?~([+-]?)(?=/|$)", text)
    if found is None:
        return text
    name = {"": "HOME", "+": "PWD", "-": "OLDPWD"}[found.group(2)]
    return (found.group(1) or "") + _or_dollar(shell.value(name)) + text[found.end() :]


def _printed(script: Script, shell: Shell) -> str | None:
    """What `pwd`, `git rev-parse --show-toplevel` or `mktemp -d` prints; None for the rest."""
    command = _only_command(script)
    if command == "mktemp -d":
        return quote(os.path.join(temp_folder(), UNKNOWN))
    if command == "pwd":
        return shell.value("PWD")
    if command == "git rev-parse --show-toplevel" and shell.folder is not None:
        return _repository(shell.folder)
    return None


def _only_command(script: Script) -> str:
    """The words of a script that is one simple command, or nothing."""
    commands = [each for line in script for _, piped in line.pipelines for each in piped.commands]
    if len(commands) != 1 or not isinstance(commands[0], Simple):
        return ""
    return " ".join(plain(word.text) for word in commands[0].words)


def _repository(folder: str) -> str | None:
    """The top folder of the git checkout a folder is in, as text for a word."""
    while not os.path.exists(os.path.join(folder, ".git")):
        if folder == os.path.dirname(folder):
            return None
        folder = os.path.dirname(folder)
    return quote(folder)


class _Walk:
    def __init__(self) -> None:
        self.placed: dict[int, Placed] = {}
        self.read: dict[int, tuple[Program, list[Handed]]] = {}
        self.bodies: dict[int, Script] = {}  # of the functions, by id
        self.disk_changed = False  # an earlier command may have made a folder
        self.removed: set[str] = set()  # what an earlier rm may have taken away
        self.relinked: set[str] = set()  # what an earlier ln or mv may lead elsewhere
        self.broken: list[Shells] = []  # where break and continue left each open loop
        self.returned: list[Shells] = []  # and return each open call
        self.steps = 0
        self.calls = 0
        self.nested = 0

    def script(self, script: Script, shells: Shells) -> _Ways:
        ways = _Ways(shells)
        for line in script:
            before = ways.all
            ways = self._line(line.pipelines, before)
            if line.end.startswith("&"):
                # It runs in a copy of the shell, which zsh makes only at the last && or ||.
                ways = _Ways(before | self._line(line.pipelines[:-1], before).all)
        return ways

    def _line(self, pipelines: tuple[tuple[str, Pipeline], ...], shells: Shells) -> _Ways:
        ways = _Ways(shells, shells)
        for joined, pipeline in pipelines:
            if joined == "&&":
                after = self._pipeline(pipeline, ways.done)
                ways = _Ways(after.done, ways.failed | after.failed)
            elif joined == "||":
                after = self._pipeline(pipeline, ways.failed)
                ways = _Ways(ways.done | after.done, after.failed)
            else:
                ways = self._pipeline(pipeline, shells)
        return ways

    def _pipeline(self, pipeline: Pipeline, shells: Shells) -> _Ways:
        ways = _Ways(shells, shells)
        before: Command | None = None
        for command in pipeline.commands:
            if isinstance(command, Simple) and id(command) not in self.read:
                program = program_of(command)
                handed = handed_scripts(program, command.redirects, before)
                self.read[id(command)] = (program, handed)
            ways = self._command(command, shells)
            before = command
        if len(pipeline.commands) > 1:  # bash runs each in a copy, zsh the last one in the shell
            ways = _Ways(shells | ways.all, shells | ways.all)
        if "coproc" in pipeline.prefixes:
            ways = _Ways(shells, shells)
        return _Ways(ways.failed, ways.done) if pipeline.prefixes.count("!") % 2 else ways

    def _command(self, command: Command, shells: Shells) -> _Ways:
        if not shells:
            return _Ways(_NONE)  # nothing reaches it
        self.steps += len(shells)
        if self.steps > MOST_STEPS:
            raise UnreadableError("a script with more steps than the guard follows")
        shells = _limited(shells)
        for script in scripts_of(command):
            self.script(script, shells)
        if isinstance(command, Simple):
            ways = self._simple(command, shells)
        else:
            self._place(command, Program(""), shells, shells)
            ways = _COMPOUND[command.kind](self, command, shells)
            if not command.closed:
                ways = _Ways(frozenset(shell.lost() for shell in ways.all))
        if any(map(_may_not_open, command.redirects)):  # then the command does not run at all
            ways = _Ways(ways.done, ways.failed | shells)
        return ways

    def _place(self, command: Command, program: Program, shells: Shells, left: Shells) -> None:
        before = self.placed.get(id(command))
        if before:
            shells, left = shells | before.shells, left | before.left
        self.placed[id(command)] = Placed(program, command.redirects, shells, left)

    # Simple commands.

    def _simple(self, command: Simple, shells: Shells) -> _Ways:
        program, handed = self.read[id(command)]
        ways = self._run(program, handed, shells)
        if command.aliased:  # a shell may leave an alias alone in the script that defines it
            ways = _Ways(ways.done | shells, ways.failed | shells)
        self._place(command, program, shells, ways.all)
        return ways

    def _run(self, program: Program, handed: list[Handed], shells: Shells) -> _Ways:
        if not program.name and not program.wrappers:
            return _Ways(self._assigned(program.assignments, shells))
        done, failed = _NONE, _NONE
        calls: dict[int, set[Shell]] = {}
        for shell in shells:
            calls.setdefault(dict(shell.functions).get(program.name, 0), set()).add(shell)
        for body, callers in calls.items():
            if body:
                ways = self._call(self.bodies[body], frozenset(callers))
            else:
                ways = self._start(program, handed, frozenset(callers))
            done, failed = done | ways.done, failed | ways.failed
        return _Ways(done, failed)

    def _start(self, program: Program, handed: list[Handed], shells: Shells) -> _Ways:
        builtin = _BUILTINS.get(program.name) if program.in_shell else None
        if builtin:
            ways = builtin(self, program, shells)
            if all(word.text != "command" for word in program.wrappers):
                return ways
            # bash's `command cd` moves the shell; zsh's looks for a program of that name.
            return _Ways(ways.done | shells, ways.failed | shells)
        if program.name in _MOVES_FILES:
            self._note_paths(program, shells)
        self.disk_changed = self.disk_changed or program.name not in _MAKES_NO_FOLDER
        return self._hand(program, handed, shells)

    def _hand(self, program: Program, handed: list[Handed], shells: Shells) -> _Ways:
        """The scripts a program is handed. Only eval runs one in this shell."""
        ways = _Ways(shells, shells)
        self.nested += 1
        if handed and self.nested > MOST_NESTED:
            raise UnreadableError(f"a script handed on more than {MOST_NESTED} times")
        for each in handed:
            after = _Ways(shells) if each.remote else self.script(each.script, shells)
            ways = after if each.here else ways
        self.nested -= 1
        if program.name == "eval" and any("$" in word.text for word in program.args):
            return _Ways(frozenset(shell.lost() for shell in ways.all))
        return ways

    def _call(self, body: Script, shells: Shells) -> _Ways:
        if self.calls >= MOST_CALLS:
            return _Ways(frozenset(shell.lost() for shell in shells))
        self.calls += 1
        self.returned.append(_NONE)
        ways = self.script(body, shells)
        returned = self.returned.pop()
        self.calls -= 1
        return _Ways(ways.done | returned, ways.failed | returned)

    def _note_paths(self, program: Program, shells: Shells) -> None:
        """What an rm, mv or ln names: a later cd there may fail, or lead somewhere else."""
        noted = self.relinked if program.name in ("ln", "mv") else self.removed
        for shell in shells:
            for word in program.args:
                text = expand(word, shell)
                if not text or not shell.folder:
                    continue
                path = _joined(shell.folder, text)
                for each in [] if plain(path) in noted else [plain(path), *glob_matches(path)]:
                    noted.update((each, os.path.normpath(each), os.path.realpath(each)))

    # Commands that change the shell itself.

    def _cd(self, program: Program, shells: Shells) -> _Ways:
        operands, resolves = _cd_arguments(program)
        done, failed = set(), set()
        for shell in shells:
            folder = self._destination(program, operands, shell)
            if folder is None:
                done.add(shell.lost())
                failed.add(shell)
                continue
            folder = os.path.realpath(folder) if resolves else folder
            exists = os.path.isdir(folder)
            if exists or self.disk_changed:
                done.add(shell._replace(folder=folder, previous=shell.folder))
            if not exists or _is_under(folder, self.removed):
                failed.add(shell)
        return _Ways(frozenset(done), frozenset(failed))

    def _destination(self, program: Program, operands: list[Word], shell: Shell) -> str | None:
        """The folder a cd names, or None when it cannot be read from the command."""
        if len(operands) > 1:
            return None
        text = expand(operands[0], shell) if operands else shell.value("HOME")
        if text == "-":
            return shell.previous
        name = _one_folder(text, shell)
        if name is None or _searches(program, shell, name):
            return None
        folder = os.path.normpath(plain(_joined(shell.folder or "", name)))
        return None if not os.path.isabs(folder) or _is_under(folder, self.relinked) else folder

    def _pushd(self, program: Program, shells: Shells) -> _Ways:
        if len(program.args) == 1 and not re.match(r"[-+]", program.args[0].text):
            ways = self._cd(program, shells)
            return _Ways(frozenset(map(_pushed, ways.done)), ways.failed)
        if program.args:
            return _Ways(frozenset(shell.lost() for shell in shells), shells)
        done = {
            shell._replace(
                folder=shell.stack[0],
                previous=shell.folder,
                stack=(shell.folder, *shell.stack[1:]),
            )
            for shell in shells
            if shell.stack
        }
        alone = frozenset(shell for shell in shells if not shell.stack)
        home = self._cd(program, alone).done  # where zsh goes from there; bash stays
        return _Ways(frozenset([*done, *map(_pushed, home)]), alone)

    def _popd(self, program: Program, shells: Shells) -> _Ways:
        if program.args:
            return _Ways(frozenset(shell.lost() for shell in shells), shells)
        done = {
            shell._replace(folder=shell.stack[0], previous=shell.folder, stack=shell.stack[1:])
            for shell in shells
            if shell.stack
        }
        return _Ways(frozenset(done), frozenset(shell for shell in shells if not shell.stack))

    def _exit(self, program: Program, shells: Shells) -> _Ways:
        return _Ways(_NONE) if len(program.args) < 2 else _Ways(shells, shells)

    def _break(self, _: Program, shells: Shells) -> _Ways:
        """break or continue: nothing after it in the body runs."""
        if not self.broken:
            return _Ways(shells, shells)
        self.broken = [left | shells for left in self.broken]
        return _Ways(_NONE)

    def _return(self, _: Program, shells: Shells) -> _Ways:
        if not self.returned:
            return _Ways(shells, shells)
        self.returned[-1] |= shells
        return _Ways(_NONE)

    def _source(self, _: Program, __: Shells) -> _Ways:
        lost = frozenset([Shell(None)])
        return _Ways(lost, lost)

    def _declare(self, program: Program, shells: Shells) -> _Ways:
        return _Ways(self._assigned(program.args, shells))

    def _forget(self, program: Program, shells: Shells) -> _Ways:
        """After an unset the variables it names are empty; after read and the like, unknown."""
        names = [word.text for word in program.args if re.fullmatch(r"[A-Za-z_]\w*", word.text)]
        left = "" if program.name == "unset" else None
        for name in names:
            shells = frozenset(shell.assign(name, left) for shell in shells)
        return _Ways(shells, shells)

    def _assigned(self, words: tuple[Word, ...], shells: Shells) -> Shells:
        """The shells after the assignments among some words."""
        for word in words:
            match = ASSIGNMENT.match(word.text)
            if match is None:
                continue
            value = word._replace(text=word.text[match.end() :])
            simple = match.group() == f"{match.group(1)}="
            shells = frozenset(
                shell.assign(match.group(1), expand(value, shell) if simple else None)
                for shell in shells
            )
        return shells

    # Commands that hold others.

    def _subshell(self, command: Compound, shells: Shells) -> _Ways:
        self.script(command.parts[0][1], shells)
        return _Ways(shells, shells)

    def _group(self, command: Compound, shells: Shells) -> _Ways:
        return self.script(command.parts[0][1], shells)

    def _test(self, _: Compound, shells: Shells) -> _Ways:
        return _Ways(shells, shells)

    def _branch(self, command: Compound, shells: Shells) -> _Ways:
        """An if: each condition runs where the one before it failed."""
        untaken, tested = shells, _Ways(_NONE)
        done, failed = _NONE, _NONE
        for keyword, script in command.parts:
            if keyword in ("if", "elif"):
                tested = self.script(script, untaken)
                untaken = tested.failed
                continue
            ways = self.script(script, tested.done if keyword == "then" else untaken)
            untaken = _NONE if keyword == "else" else untaken
            done, failed = done | ways.done, failed | ways.failed
        return _Ways(done | untaken, failed)

    def _clauses(self, command: Compound, shells: Shells) -> _Ways:
        """A case: any one clause runs, and with ;& the one after it too."""
        after, clause = shells, _NONE
        for keyword, script in command.parts:
            clause = self.script(script, shells | clause if keyword == ";&" else shells).all
            after |= clause
        return _Ways(after, after)

    def _loop(self, command: Compound, shells: Shells) -> _Ways:
        """A `for` goes round once for each word it is given, any other loop who knows how often."""
        name, words = _for_words(command)
        starts: dict[tuple[str | None, ...], Shells] = {}
        for shell in shells:
            texts = _texts(words, shell)
            starts[texts] = starts.get(texts, _NONE) | {shell}
        after = _NONE
        for texts, each in starts.items():
            counted = texts and all(texts)  # an empty text may be no word at all
            rounds = self._rounds if counted else self._until_settled
            after |= rounds(command, name, texts, each)
        return _Ways(after, after)

    def _rounds(
        self, command: Compound, name: str, texts: tuple[str | None, ...], shells: Shells
    ) -> Shells:
        """One round for each text, in order."""
        left = _NONE
        for text in texts:
            after, broken = self._round(command, _with_each(shells, name, (text,)))
            shells, left = _limited(after | broken), _limited(left | broken)
        return shells | left

    def _until_settled(
        self, command: Compound, name: str, texts: tuple[str | None, ...], shells: Shells
    ) -> Shells:
        """Rounds until one brings no new state."""
        merging = False  # once there are too many, for good: that way the rounds come to an end
        while True:
            changed = self.disk_changed
            after = shells.union(*self._round(command, _with_each(shells, name, texts)))
            merging = merging or len(after) > MOST_SHELLS
            after = _limited(_merged(after) if merging else after)
            if after == shells and changed == self.disk_changed:
                return shells
            shells = after

    def _round(self, command: Compound, shells: Shells) -> tuple[Shells, Shells]:
        """The states after one round, a while's test included, and those a break left it in."""
        self.broken.append(_NONE)
        stopped = _NONE
        for keyword, script in command.parts:
            shells = self.script(script, shells).all
            stopped = stopped if keyword == "do" else shells
        return shells | stopped, self.broken.pop()

    def _define(self, command: Compound, shells: Shells) -> _Ways:
        """A function. Its body is judged here too, for a call this walk does not see."""
        body = command.parts[0][1]
        if not command.words:
            return self.script(body, shells)
        self._call(body, shells)
        self.bodies[id(body)] = body
        named = {plain(word.text).lower(): id(body) for word in command.words}
        return _Ways(
            frozenset(
                shell._replace(functions=tuple(sorted({**dict(shell.functions), **named}.items())))
                for shell in shells
            )
        )


def _pushed(shell: Shell) -> Shell:
    """The state a pushd leaves: the folder it came from on the stack, under a limit."""
    stack = (shell.previous, *shell.stack)
    if len(stack) > MOST_PUSHED:  # below that, a folder the walk no longer knows
        stack = (*stack[:MOST_PUSHED], None)
    return shell if shell.folder is None else shell._replace(stack=stack)


def _limited(shells: Shells) -> Shells:
    """At most MOST_SHELLS states. Past that, first variables are forgotten and then folders."""
    if len(shells) <= MOST_SHELLS:
        return shells
    merged = _merged(shells)
    if len(merged) <= MOST_SHELLS:
        return merged
    known = sorted((shell for shell in merged if shell.folder is not None), key=_depth)
    return frozenset([Shell(None), *known[: MOST_SHELLS - 1]])


def _merged(shells: Shells) -> Shells:
    """The states that differ in their variables only made one, which knows what they agree on."""
    alike: dict[Shell, list[dict[str, str | None]]] = {}
    for shell in shells:
        alike.setdefault(shell._replace(variables=()), []).append(dict(shell.variables))
    return frozenset(
        shell._replace(
            variables=tuple((name, _agreed(name, held)) for name in sorted({*chain(*held)}))
        )
        for shell, held in alike.items()
    )


def _agreed(name: str, held: list[dict[str, str | None]]) -> str | None:
    values = {variables.get(name) for variables in held}
    return values.pop() if len(values) == 1 else None


def _depth(shell: Shell) -> tuple[int, str]:
    return (shell.folder or "").count(os.sep), str(shell)


def _may_not_open(redirect: Redirect) -> bool:
    if redirect.heredoc or redirect.operator == "<<<" or redirect.target.text == "/dev/null":
        return False
    return redirect.writes or not redirect.operator.endswith("&")


def _for_words(command: Compound) -> tuple[str, tuple[Word, ...]]:
    """The variable of a `for name in words`, and the words; nothing for any other loop."""
    words = command.words
    if command.kind != "for" or len(words) < 3 or plain(words[1].text) != "in":
        return "", ()
    return words[0].text, words[2:]


def _texts(words: tuple[Word, ...], shell: Shell) -> tuple[str | None, ...]:
    """What the words of a `for` come to, one text for each round. Too many are one unknown."""
    texts = [
        text
        for word in words
        for spelled in brace_expansions(word.text)
        for text in _named(expand(word._replace(text=spelled), shell), shell)
    ]
    return tuple(texts) if len(texts) <= MOST_VALUES else (None,)


def _named(text: str | None, shell: Shell) -> list[str] | list[str | None]:
    """The files a word stands for. With none, or too many to follow, it stands for itself."""
    found = wildcard_matches(text, shell) if text else []
    return found if 0 < len(found) <= MOST_VALUES else [text]


def _with_each(shells: Shells, name: str, texts: tuple[str | None, ...]) -> Shells:
    """The states with the variable set to each text; unchanged when there is none."""
    if not texts:
        return shells
    return _limited(frozenset(shell.assign(name, text) for shell in shells for text in texts))


def _is_under(folder: str, paths: set[str]) -> bool:
    """Whether a folder, as named or with its links followed, is one of the paths or in one."""
    names = (folder + os.sep, os.path.realpath(folder) + os.sep) if paths else ()
    return any(name.startswith(path + os.sep) for name in names for path in paths)


def _joined(folder: str, text: str) -> str:
    return text if text.startswith("/") else os.path.join(quote(folder), text)


def _cd_arguments(program: Program) -> tuple[list[Word], bool]:
    """The folders a cd is given, and whether -P has it follow their links."""
    operands = [word for word in program.args if not re.fullmatch(r"--|-[LPeqs@]+", word.text)]
    return operands, any(re.fullmatch(r"-\w*P\w*", word.text) for word in program.args)


def _one_folder(text: str | None, shell: Shell) -> str | None:
    """The folder a cd's argument stands for, its wildcards read, or None when it is not one."""
    if text is None or re.match(r"[-+]", text):
        return None
    if not is_glob(text):
        return text
    found = wildcard_matches(text, shell)
    return found[0] if len(found) == 1 else None


def _searches(program: Program, shell: Shell, name: str) -> bool:
    """Whether CDPATH may send a cd to a folder the command does not show."""
    if re.match(r"\.{0,2}/|\.\.?$", name):
        return False
    names = [word.text.partition("=")[0] for word in program.assignments]
    names += [name for name, _ in shell.variables]
    return "CDPATH" in names or bool(os.environ.get("CDPATH"))


_BUILTINS: dict[str, Callable[[_Walk, Program, Shells], _Ways]] = {
    ".": _Walk._source,
    "break": _Walk._break,
    "cd": _Walk._cd,
    "chdir": _Walk._cd,
    "continue": _Walk._break,
    "exit": _Walk._exit,
    "popd": _Walk._popd,
    "pushd": _Walk._pushd,
    "return": _Walk._return,
    "source": _Walk._source,
    **dict.fromkeys(_DECLARES, _Walk._declare),
    **dict.fromkeys(_SETS_VARIABLES, _Walk._forget),
}
_COMPOUND: dict[str, Callable[[_Walk, Compound, Shells], _Ways]] = {
    "": _Walk._test,
    "(": _Walk._subshell,
    "((": _Walk._test,
    "[[": _Walk._test,
    "case": _Walk._clauses,
    "for": _Walk._loop,
    "function": _Walk._define,
    "if": _Walk._branch,
    "repeat": _Walk._loop,
    "select": _Walk._loop,
    "until": _Walk._loop,
    "while": _Walk._loop,
    "{": _Walk._group,
}
