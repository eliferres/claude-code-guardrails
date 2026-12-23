"""A command as one line of text, for the configured rule patterns to match.

Every command stands in it under one name with its arguments in one spelling, and
the scripts it runs through `$(...)`, `sh -c`, eval or a heredoc follow the
pipeline they belong to after a `;`, as commands of their own. The arguments of a
command no rule covers are left out: `echo "rm -rf x"` only prints.
"""

from __future__ import annotations

import re
import shlex
from collections.abc import Iterable

from .shell_commands import (
    LAUNCHERS,
    Program,
    code_words,
    handed_scripts,
    is_interpreter,
    program_of,
    script_text,
)
from .shell_options import git_arguments, rm_arguments
from .shell_tree import Command, Compound, Pipeline, Script, Simple, Word, scripts_of
from .shell_words import SUBSTITUTION, UnreadableError, plain

# `sh -c` inside `sh -c` inside `sh -c`: more than that is built to hide something.
MOST_NESTED = 3

_PROSE = re.compile(r"[\s|;&<>()]")
_CLOSED_BY = {"(": ")", "[[": "]]", "case": "esac", "if": "fi", "{": "}"}
_LOOPS = {"for", "repeat", "select", "until", "while"}
_SPELLED = {"git": git_arguments, "rm": rm_arguments}


def rule_texts(script: Script, ruled: frozenset[str] | None) -> list[str]:
    """The text the rules read, and one more with the wrappers in it if there were any.

    `ruled` holds the commands the rules cover, or None when one may cover any
    command. The wrappers come second so that a rule about `sudo` itself still has
    something to match. Raises UnreadableError.
    """
    text = _Text(ruled, keeps_wrappers=False)
    texts = [text.script(script)]
    if text.saw_wrapper:
        texts.append(_Text(ruled, keeps_wrappers=True).script(script))
    return texts


class _Text:
    def __init__(self, ruled: frozenset[str] | None, keeps_wrappers: bool) -> None:
        self.ruled = ruled
        self.keeps_wrappers = keeps_wrappers
        self.saw_wrapper = False
        self.nested = 0

    def script(self, script: Script) -> str:
        parts: list[str] = []
        for line in script:
            for joined, pipeline in line.pipelines:
                parts += [joined, self._pipeline(pipeline)]
            parts.append(line.end or ";")
        if script and not script[-1].end:
            parts.pop()
        return _joined(parts)

    def _pipeline(self, pipeline: Pipeline) -> str:
        """The commands and their pipes, then the scripts they run."""
        parts = [*pipeline.prefixes]
        after: list[str] = []
        feeds_code = [_runs_its_input(command) for command in pipeline.commands]
        before: Command | None = None
        for place, command in enumerate(pipeline.commands):
            parts.append(pipeline.pipes[place - 1] if place else "")
            if isinstance(command, Compound):
                parts.append(self._compound(command))
                after += self._runs(scripts_of(command))
            else:
                text, runs = self._simple(command, before, any(feeds_code[place + 1 :]))
                parts.append(text)
                after += runs
            before = command
        return " ; ".join([_joined(parts), *after])

    def _compound(self, command: Compound) -> str:
        parts = [command.kind, *(self._argument(word, "none") for word in command.words)]
        for keyword, script in command.parts:
            body = self.script(script)
            parts += ["" if keyword == command.kind else keyword, body]
            parts.append("" if body.endswith((";", "&")) else ";")
        parts.append("done" if command.kind in _LOOPS else _CLOSED_BY.get(command.kind, ""))
        return _joined([*parts, *self._redirects(command)])

    def _simple(
        self, command: Simple, before: Command | None, feeds_code: bool
    ) -> tuple[str, list[str]]:
        program = program_of(command)
        self.saw_wrapper = self.saw_wrapper or bool(program.wrappers)
        wrappers = [_shown(word) for word in program.wrappers] if self.keeps_wrappers else []
        kept = self._kept(program, feeds_code)
        spelled = _SPELLED.get(program.name)
        arguments = [_shown(word) for word in program.args]
        if spelled:
            arguments = spelled(arguments)
        text = _joined(
            [
                *map(shlex.quote, wrappers),
                shlex.quote(program.name) if program.name else "",
                *(_scrubbed(argument, kept) for argument in arguments),
                *self._redirects(command),
            ]
        )
        return text, self._run_by(program, command, before)

    def _run_by(self, program: Program, command: Simple, before: Command | None) -> list[str]:
        """The scripts a command runs. One whose output is run as code reads `bash < ( ... )`."""
        reader = "bash" if program.name == "eval" else program.name
        fed = [run for word in code_words(program, command.redirects) for run in word.scripts]
        others = [run for run in scripts_of(command) if not any(run is each for each in fed)]
        self.nested += 1
        scripts = handed_scripts(program, command.redirects, before)
        handed = [self._handed(each.script) for each in scripts]
        self.nested -= 1
        return [f"{reader} < {run}" for run in self._runs(fed)] + self._runs(others) + handed

    def _handed(self, script: Script) -> str:
        if self.nested > MOST_NESTED:
            raise UnreadableError(f"a script handed on more than {MOST_NESTED} times")
        return self.script(script)

    def _runs(self, scripts: Iterable[Script]) -> list[str]:
        return [f"( {self.script(script)} )" for script in scripts]

    def _redirects(self, command: Command) -> list[str]:
        return [
            f"{redirect.operator} {shlex.quote(_shown(redirect.target))}"
            for redirect in command.redirects
        ]

    def _argument(self, word: Word, kept: str) -> str:
        return _scrubbed(_shown(word), "all" if self.ruled is None else kept)

    def _kept(self, program: Program, feeds_code: bool) -> str:
        """Which arguments the text keeps: all of them, only single words, or none.

        A quoted sentence is what a command prints or records, not what it runs,
        unless something here goes on to run it.
        """
        if self.ruled is None or feeds_code or program.name in LAUNCHERS:
            return "all"
        if is_interpreter(program.name):
            return "all" if script_text(program) is None else "words"
        return "words" if program.name in self.ruled else "none"


def _runs_its_input(command: Command) -> bool:
    if isinstance(command, Compound):
        return True
    name = program_of(command).name
    return is_interpreter(name) or name in LAUNCHERS


def _shown(word: Word) -> str:
    """The word's characters, with `$(...)` where a script stands."""
    return plain(SUBSTITUTION.sub(r"\1(...)", word.text))


def _scrubbed(argument: str, kept: str) -> str:
    if kept == "none" or (kept == "words" and _PROSE.search(argument.replace("(...)", ""))):
        return "''"
    return shlex.quote(argument)


def _joined(parts: Iterable[str]) -> str:
    return " ".join(part for part in parts if part)
