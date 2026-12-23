"""What a shell command is made of, once it has been read.

A script is a tuple of lines, a line is pipelines joined by && and ||, a pipeline
is commands joined by |, and a command is simple (words and redirects) or
compound (a group, a branch, a loop, a function). Whatever a word runs when the
shell expands it, `$(...)` or `<(...)`, is a script of its own inside that word.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import NamedTuple, Union

Script = tuple["Line", ...]
Command = Union["Simple", "Compound"]


class Word(NamedTuple):
    """One word: its text as `shell_words` marks it, and the scripts it runs."""

    text: str = ""
    scripts: tuple[Script, ...] = ()
    bare: bool = False  # written with no quote and no substitution


class Heredoc:
    """A heredoc's body, filled in once the line that opened it has ended."""

    def __init__(self, delimiter: str, expands: bool, strips_tabs: bool) -> None:
        self.delimiter = delimiter
        self.expands = expands  # an unquoted delimiter: the body runs its $(...)
        self.strips_tabs = strips_tabs
        self.start = -1  # where the body begins in the text; -1 for one inside backticks
        self.body = ""
        self.scripts: tuple[Script, ...] = ()


class Redirect(NamedTuple):
    """`operator target`, with the body when it opens a heredoc."""

    operator: str
    target: Word
    heredoc: Heredoc | None = None

    @property
    def scripts(self) -> tuple[Script, ...]:
        """The scripts its target and its heredoc run."""
        return self.target.scripts + (self.heredoc.scripts if self.heredoc else ())

    @property
    def writes(self) -> bool:
        """Whether it writes a file: `>&2` and `2>&-` only copy or close a handle."""
        if ">" not in self.operator:
            return False
        return not (
            self.operator.endswith("&") and self.target.text.strip("0123456789") in ("", "-")
        )


class Simple(NamedTuple):
    """A command as written, words first, whatever order its redirects came in."""

    words: tuple[Word, ...]
    redirects: tuple[Redirect, ...] = ()
    aliased: bool = False  # read out of the text an alias stands for


class Compound(NamedTuple):
    """A command that holds others: `kind` is the word that opens it.

    Each part is the word it follows (then, do...) and its script; a clause of a
    case follows its `)`, or `;&` when the clause before runs on into it. One that is
    not `closed` does not fit the grammar: the shell stops there, or takes a form
    this reader does not know.
    """

    kind: str
    parts: tuple[tuple[str, Script], ...] = ()
    words: tuple[Word, ...] = ()
    redirects: tuple[Redirect, ...] = ()
    closed: bool = True


class Pipeline(NamedTuple):
    """Commands joined by the operators in `pipes`, after any `!`, time or coproc."""

    prefixes: tuple[str, ...]
    commands: tuple[Command, ...]
    pipes: tuple[str, ...]


class Line(NamedTuple):
    """Pipelines, each with the && or || before it, and what ends them: ; & or nothing."""

    pipelines: tuple[tuple[str, Pipeline], ...]
    end: str


def scripts_of(command: Command) -> Iterator[Script]:
    """Every script the command's own words, redirects and heredoc bodies run."""
    for word in command.words:
        yield from word.scripts
    for redirect in command.redirects:
        yield from redirect.scripts


def commands_of(script: Script) -> Iterator[Command]:
    """The commands of a script, those inside another command left out."""
    return (
        command
        for line in script
        for _, pipeline in line.pipelines
        for command in pipeline.commands
    )


def with_inner(command: Command) -> Iterator[Command]:
    """A command and every command inside it: in its parts, words, redirects and heredocs."""
    yield command
    parts = [part for _, part in command.parts] if isinstance(command, Compound) else []
    for script in (*parts, *scripts_of(command)):
        for inner in commands_of(script):
            yield from with_inner(inner)


def heredocs_of(script: Script) -> Iterator[tuple[Command, Heredoc]]:
    """Every heredoc in a script with the command that reads it, nested ones included."""
    for command in commands_of(script):
        for each in with_inner(command):
            for redirect in each.redirects:
                if redirect.heredoc:
                    yield each, redirect.heredoc
