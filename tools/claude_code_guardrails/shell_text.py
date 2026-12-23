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

from .shell_commands import Program, program_of
from .shell_handed import (
    IN_SHELL,
    LAUNCHERS,
    MOST_NESTED,
    Handed,
    code_scripts,
    handed_scripts,
    is_interpreter,
    runs_input,
    script_text,
)
from .shell_options import git_arguments, rm_arguments
from .shell_output import Input, given, piped_on
from .shell_tree import Command, Compound, Pipeline, Script, Simple, Word, scripts_of, with_inner
from .shell_words import SUBSTITUTION, UnreadableError, plain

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
        self.on_input: Input = ()  # what the command being read may find there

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
        may_run = [_may_run_input(command) for command in pipeline.commands]
        outer = piped = self.on_input
        for place, command in enumerate(pipeline.commands):
            self.on_input = given(command) + piped
            text, runs = self._command(command, any(may_run[place + 1 :]))
            parts += [pipeline.pipes[place - 1] if place else "", text]
            after += runs
            piped = piped_on(command, piped)
        self.on_input = outer
        text = _joined(parts)
        opened = self._opened(pipeline.commands, may_run) if any(may_run[1:]) else text
        return " ; ".join([text, *after, *([opened] if opened != text else [])])

    def _opened(self, commands: tuple[Command, ...], may_run: list[bool]) -> str:
        """The pipeline again with its groups opened, for the rules that follow a pipe.

        `(curl x; a) | { b; eval "$(cat)"; }` is also `curl x | a | bash | b`. Of each stage
        what runs its input comes first, since what the others there print does not reach it.
        """
        parts: list[str] = []
        for place, command in enumerate(commands):
            inner = [each for each in with_inner(command) if isinstance(each, Simple)]
            programs = [program_of(each) for each in inner]
            texts = [
                self._spelled(each, program, any(may_run[place + 1 :]))
                for each, program in zip(inner, programs)
            ]
            parts += [
                text if is_interpreter(program.name) and program.name not in IN_SHELL else "bash"
                for text, program in zip(texts, programs)
                if runs_input(program)
            ]
            parts += [
                text for text, program in zip(texts, programs) if not is_interpreter(program.name)
            ]
        return " | ".join(parts)

    def _command(self, command: Command, feeds_code: bool) -> tuple[str, list[str]]:
        """A command's own text, and the scripts it runs."""
        if isinstance(command, Compound):
            return self._compound(command), self._runs(scripts_of(command))
        program = program_of(command, self.on_input)
        self.saw_wrapper = self.saw_wrapper or bool(program.wrappers)
        return self._spelled(command, program, feeds_code), self._run_by(program, command)

    def _compound(self, command: Compound) -> str:
        parts = [command.kind, *(self._argument(word, "none") for word in command.words)]
        for keyword, script in command.parts:
            body = self.script(script)
            parts += ["" if keyword == command.kind else keyword, body]
            parts.append("" if body.endswith((";", "&")) else ";")
        parts.append("done" if command.kind in _LOOPS else _CLOSED_BY.get(command.kind, ""))
        return _joined([*parts, *self._redirects(command, "words")])

    def _spelled(self, command: Simple, program: Program, feeds_code: bool) -> str:
        wrappers = [_shown(word) for word in program.wrappers] if self.keeps_wrappers else []
        kept = self._kept(program, feeds_code)
        spelled = _SPELLED.get(program.name)
        arguments = [_shown(word) for word in program.args]
        if spelled:
            arguments = spelled(arguments)
        return _joined(
            [
                *map(shlex.quote, wrappers),
                shlex.quote(program.name) if program.name else "",
                *(_scrubbed(argument, kept) for argument in arguments),
                *self._redirects(command, "all" if kept == "all" else "words"),
            ]
        )

    def _run_by(self, program: Program, command: Simple) -> list[str]:
        """The scripts a command runs. One whose output is run as code reads `bash < ( ... )`."""
        reader = "bash" if program.name == "eval" else program.name
        code = code_scripts(program, command.redirects)
        others = [run for run in scripts_of(command) if not any(run is each for each in code)]
        self.nested += 1
        handed = [self._handed(each) for each in handed_scripts(program, self.on_input)]
        self.nested -= 1
        return [f"{reader} < {run}" for run in self._runs(code)] + self._runs(others) + handed

    def _handed(self, handed: Handed) -> str:
        if self.nested > MOST_NESTED:
            raise UnreadableError(f"a script handed on more than {MOST_NESTED} times")
        outer = self.on_input
        self.on_input = () if handed.was_input else outer
        text = self.script(handed.script)
        self.on_input = outer
        return text

    def _runs(self, scripts: Iterable[Script]) -> list[str]:
        return [f"( {self.script(script)} )" for script in scripts]

    def _redirects(self, command: Command, kept: str) -> list[str]:
        return [
            f"{redirect.operator} {self._argument(redirect.target, kept)}"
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


def _may_run_input(command: Command) -> bool:
    """Whether what a command reads may be run. Any interpreter or launcher is taken to do so."""
    if isinstance(command, Simple):
        name = program_of(command).name
        if is_interpreter(name) or name in LAUNCHERS:
            return True
    inner = [each for each in with_inner(command) if isinstance(each, Simple)]
    return any(runs_input(program_of(each)) for each in inner)


def _shown(word: Word) -> str:
    """The word's characters, with `$(...)` where a script stands."""
    return plain(SUBSTITUTION.sub(r"\1(...)", word.text))


def _scrubbed(argument: str, kept: str) -> str:
    if kept == "none" or (kept == "words" and _PROSE.search(argument.replace("(...)", ""))):
        return "''"
    return shlex.quote(argument)


def _joined(parts: Iterable[str]) -> str:
    return " ".join(part for part in parts if part)
