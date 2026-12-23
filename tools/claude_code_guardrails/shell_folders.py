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

from .shell_commands import ASSIGNMENT, Program, program_of
from .shell_handed import MOST_NESTED, Handed, handed_scripts
from .shell_output import Input, given, piped_on
from .shell_state import Shell, expand, wildcard_matches
from .shell_tree import (
    Command,
    Compound,
    Pipeline,
    Redirect,
    Script,
    Simple,
    Word,
    commands_of,
    scripts_of,
)
from .shell_words import UnreadableError, brace_expansions, glob_matches, is_glob, plain, quote

MOST_CALLS = 8
MOST_VALUES = 100
MOST_SHELLS = 32
MOST_PUSHED = 6
MOST_STEPS = 10_000

_DECLARES = {"declare", "export", "local", "readonly", "typeset"}
_SETS_VARIABLES = {"getopts", "mapfile", "printf", "read", "readarray", "unset", "vared"}
_MOVES_FILES = {"ln", "mv", "rm", "rmdir", "unlink"}
_KEEP_FUNCTIONS = {"-", "nocorrect", "noglob", "time"}  # others look for a builtin or a program
# bash's `command cd` moves the shell and zsh's does not. With `time cd` it is the reverse after a
# pipe, an `if` or a case pattern, where bash runs the program of that name.
_IN_ONE_SHELL = {"command", "time"}
# After any other program a folder that is not there now may be.
_MAKES_NO_FOLDER = {
    "", ":", "[", "cat", "dd", "echo", "eval", "false", "grep", "head", "ls", "pwd", "rm", "rmdir",
    "sed", "sleep", "sort", "tail", "tee", "test", "touch", "true", "unlink", "wait",
}  # fmt: skip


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

    def or_as_before(self, shells: Shells) -> _Ways:
        """The states when the shell that runs the script may also leave the command out."""
        return _Ways(self.done | shells, self.failed | shells)


def placed_commands(script: Script, folder: str | None) -> list[Placed]:
    """Every simple command of a script, with the states it may run in. Raises UnreadableError."""
    walk = _Walk()
    walk.own_shell(script, frozenset([Shell(folder)]))
    return list(walk.placed.values())


class _Walk:
    def __init__(self) -> None:
        # What each command runs and where, by its id and the input it was read with.
        self.placed: dict[tuple[int, Input], Placed] = {}
        self.read: dict[tuple[int, Input], tuple[Program, list[Handed]]] = {}
        self.on_input: Input = ()
        self.bodies: dict[int, Script] = {}  # of the functions, by id
        self.disk_changed = False  # an earlier command may have made a folder
        self.removed: set[str] = set()  # what an earlier rm may have taken away
        self.relinked: set[str] = set()  # what an earlier ln or mv may lead elsewhere
        self.broken: list[Shells] = []  # where break and continue left each open loop
        self.returned: list[Shells] = []  # and return each open call
        self.exited = _NONE  # where an exit left the shell being read
        self.traps: dict[int, Script] = {}  # and what it will run when it ends, by id
        self.steps = 0
        self.calls = 0
        self.nested = 0

    def own_shell(self, script: Script, shells: Shells, is_function: bool = False) -> _Ways:
        """A script that has a shell to itself, and the traps it sets for the end of that."""
        outer = self.exited, self.traps
        self.exited, self.traps = _NONE, {}
        ways = self._call(script, shells) if is_function else self.script(script, shells)
        for trap in list(self.traps.values()):
            self.script(trap, ways.all | self.exited)
        self.exited, self.traps = outer
        return ways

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
        outer = piped = self.on_input
        for command in pipeline.commands:
            self.on_input = given(command) + piped
            ways = self._command(command, shells)
            piped = piped_on(command, piped) if len(pipeline.commands) > 1 else piped
        self.on_input = outer
        if len(pipeline.commands) > 1:  # bash runs each in a copy, zsh the last one in the shell
            ways = _Ways(shells | ways.all, shells | ways.all)
        if "time" in pipeline.prefixes:
            ways = ways.or_as_before(shells)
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
            self.own_shell(script, shells)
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
        key = (id(command), self.on_input)
        before = self.placed.get(key)
        if before:
            shells, left = shells | before.shells, left | before.left
        self.placed[key] = Placed(program, command.redirects, shells, left)

    # Simple commands.

    def _simple(self, command: Simple, shells: Shells) -> _Ways:
        key = (id(command), self.on_input)
        if key not in self.read:
            program = program_of(command, self.on_input)
            self.read[key] = (program, handed_scripts(program, self.on_input))
        program, handed = self.read[key]
        ways = self._run(program, handed, shells)
        if command.aliased:  # a shell may leave an alias alone in the script that defines it
            ways = ways.or_as_before(shells)
        self._place(command, program, shells, ways.all)
        return ways

    def _run(self, program: Program, handed: list[Handed], shells: Shells) -> _Ways:
        if not program.name and not program.wrappers:
            return _Ways(self._assigned(program.assignments, shells))
        done, failed = _NONE, _NONE
        calls: dict[int, set[Shell]] = {}
        by_name = {plain(word.text) for word in program.wrappers} <= _KEEP_FUNCTIONS
        for shell in shells:
            functions = dict(shell.functions) if by_name else {}
            calls.setdefault(functions.get(program.name, 0), set()).add(shell)
        for body, callers in calls.items():
            if body:
                ways = self._call(self.bodies[body], frozenset(callers))
            else:
                ways = self._start(program, handed, frozenset(callers))
            done, failed = done | ways.done, failed | ways.failed
        return _Ways(done, failed)

    def _start(self, program: Program, handed: list[Handed], shells: Shells) -> _Ways:
        builtin = _BUILTINS.get(program.name) if program.in_shell else None
        if builtin and not handed:
            ways = builtin(self, program, shells)
        else:
            if program.name in _MOVES_FILES:
                self._note_paths(program, shells)
            self.disk_changed = self.disk_changed or program.name not in _MAKES_NO_FOLDER
            ways = self._hand(program, handed, shells)
        wrappers = {plain(word.text) for word in program.wrappers}
        return ways if wrappers.isdisjoint(_IN_ONE_SHELL) else ways.or_as_before(shells)

    def _hand(self, program: Program, handed: list[Handed], shells: Shells) -> _Ways:
        """The scripts a program is handed. Only eval and source run one in this shell."""
        ways = _Ways(shells, shells)
        if program.name == "trap":
            self.traps.update((id(each.script), each.script) for each in handed)
        inside = self._inside(program, shells)
        self.nested += 1
        if handed and self.nested > MOST_NESTED:
            raise UnreadableError(f"a script handed on more than {MOST_NESTED} times")
        on_input = self.on_input
        for each in handed:
            self.on_input = () if each.was_input else on_input
            if each.here:  # V=x eval '... $V', and the $V of double quotes is the older one
                ways = self.script(
                    each.script, shells | self._assigned(program.assignments, shells)
                )
                # bash and zsh differ in what they can read, and run nothing of what they cannot.
                unread = _NONE if _is_one_command(each.script) else shells
                ways = _Ways(ways.done, ways.failed | unread)
            elif not each.remote:
                self.own_shell(each.script, inside)
        self.on_input = on_input
        self.nested -= 1
        if program.name == "eval" and any("$" in word.text for word in program.args):
            return _Ways(frozenset(shell.lost() for shell in ways.all))
        return ways

    def _inside(self, program: Program, shells: Shells) -> Shells:
        """The states that a shell which the program starts may begin in."""
        assigned = self._assigned(program.assignments, shells)  # V=x sh -c '... $V'
        names = {word.text.partition("=")[0] for word in program.assignments}
        # A script in double quotes holds this shell's values, one in single quotes the new one's.
        inside = assigned | {shell.export(names).child() for shell in assigned}
        return frozenset(shell.lost() for shell in inside) if program.moved else inside

    def _call(self, body: Script, shells: Shells) -> _Ways:
        if self.calls >= MOST_CALLS:
            return _Ways(frozenset(shell.lost() for shell in shells))
        self.calls += 1
        self.returned.append(_NONE)
        earlier, self.traps = self.traps, {}
        ways = self.script(body, shells)
        returned = self.returned.pop()
        for trap in list(self.traps.values()):  # zsh runs it here, bash when the shell ends
            returned |= self.script(trap, ways.all | returned).all
        self.traps = {**earlier, **self.traps}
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
            (given,) = self._assigned(program.assignments, frozenset([shell]))  # HOME=x cd
            texts = {expand(operands[0], shell) if operands else given.value("HOME")}
            if texts == {"-"}:  # which zsh keeps in mind, and bash looks up in $OLDPWD
                texts = {shell.previous and quote(shell.previous), given.value("OLDPWD")}
            for text in texts if len(operands) < 2 else {None}:
                folder = self._destination(program, text, shell)
                if folder is None:
                    done.update(shell.moved(None))
                    failed.add(shell)
                    continue
                folder = os.path.realpath(folder) if resolves else folder
                exists = os.path.isdir(folder) and os.access(folder, os.X_OK)
                if exists or self.disk_changed:
                    done.update(shell.moved(folder))
                if not exists or _is_under(folder, self.removed):
                    failed.add(shell)
        return _Ways(frozenset(done), frozenset(failed))

    def _destination(self, program: Program, text: str | None, shell: Shell) -> str | None:
        """The folder a cd is given, or None when it cannot be read from the command."""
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
            moved._replace(stack=(shell.folder, *shell.stack[1:]))
            for shell in shells
            if shell.stack
            for moved in shell.moved(shell.stack[0])
        }
        alone = frozenset(shell for shell in shells if not shell.stack)
        home = self._cd(program, alone).done  # where zsh goes from there; bash stays
        return _Ways(frozenset([*done, *map(_pushed, home)]), alone)

    def _popd(self, program: Program, shells: Shells) -> _Ways:
        if program.args:
            return _Ways(frozenset(shell.lost() for shell in shells), shells)
        done = {
            moved._replace(stack=shell.stack[1:])
            for shell in shells
            if shell.stack
            for moved in shell.moved(shell.stack[0])
        }
        return _Ways(frozenset(done), frozenset(shell for shell in shells if not shell.stack))

    def _exit(self, program: Program, shells: Shells) -> _Ways:
        if len(program.args) > 1:
            return _Ways(shells, shells)
        self.exited |= shells
        return _Ways(_NONE)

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
        shells = self._assigned(program.args, shells)
        if program.name == "export" or any(re.match(r"-\w*x", word.text) for word in program.args):
            names = {re.split(r"\+?=", word.text)[0] for word in program.args}
            shells = frozenset(shell.export(names) for shell in shells)
        return _Ways(shells)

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
            name, sign = match.group(1), match.group()[len(match.group(1)) :]
            value = word._replace(text=word.text[match.end() :])
            shells = frozenset(
                shell.assign(name, _assigned_text(shell.value(name), sign, expand(value, shell)))
                for shell in shells
            )
        return shells

    # Commands that hold others.

    def _subshell(self, command: Compound, shells: Shells) -> _Ways:
        self.own_shell(command.parts[0][1], shells)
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
            # An empty text may be no word at all, and with nullglob so may a glob.
            counted = texts and all(text and not is_glob(text) for text in texts)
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
        self.own_shell(body, shells, is_function=True)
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
    return shell._replace(stack=stack)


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
    """The states that differ in their variables only made one, with a * where values differ."""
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
    return values.pop() if len(values) == 1 else "*"


def _depth(shell: Shell) -> tuple[int, str]:
    return (shell.folder or "").count(os.sep), str(shell)


def _is_one_command(script: Script) -> bool:
    """Whether a script is one plain command, which every shell can read."""
    return [type(command) for command in commands_of(script)] == [Simple] and not script[0].end


def _assigned_text(held: str | None, sign: str, text: str | None) -> str | None:
    """What a variable holds after `=text` or `+=text`; None for an element of an array."""
    if sign == "=":
        return text
    return held + text if sign == "+=" and held is not None and text is not None else None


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
    """What the words of a `for` come to, one text for each round, or fewer for a long loop."""
    texts = [
        text
        for word in words
        for spelled in brace_expansions(word.text)
        for text in _named(expand(word._replace(text=spelled), shell), shell)
    ]
    if len(texts) > MOST_VALUES:
        texts = list(dict.fromkeys(map(_likeness, texts)))
    return tuple(texts) if len(texts) <= MOST_VALUES else ("*",)


def _likeness(text: str | None) -> str | None:
    """A glob for a text and those like it: any number, or any name in the same folder."""
    if text is None:
        return None
    is_number = re.fullmatch(r"-?[0-9]+", text)
    return "[0-9-]*" if is_number else os.path.join(os.path.dirname(text), "*")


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
    if not text or re.match(r"[-+]", text):  # an empty $X may be no argument at all: cd goes home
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
