"""What commands print and read, as far as the command line itself shows it.

`echo "rm -rf x" | sh` runs what echo prints, and the same text can reach a shell
through `$(echo ...)`, `<(echo ...)`, a heredoc or a <<<.
"""

from __future__ import annotations

import re

from .shell_commands import program_of
from .shell_tree import Command, Compound, Script, Word, commands_of
from .shell_words import SUBSTITUTION, UNKNOWN, ansi_c, plain

# The texts a command may find on its input.
Input = tuple[str, ...]

_DIRECTIVE = re.compile(r"%(?:%|[-+ '#0-9.*]*[A-Za-z])")


def as_text(word: Word) -> str:
    """The characters of a word, with what each $(...) in it prints, or UNKNOWN."""

    def shown(match: re.Match[str]) -> str:
        text = printed(word.scripts[int(match[2])]) if match[1] == "$" else ""
        return text.rstrip("\n") or UNKNOWN

    return plain(SUBSTITUTION.sub(shown, word.text))


def printed(script: Script) -> str:
    """What a script prints, or "" where the command line does not show it."""
    return "".join(map(printed_by, commands_of(script)))


def printed_by(command: Command) -> str:
    """What a command prints, with every command of a group or a loop taken to run."""
    if isinstance(command, Compound):
        return "".join(printed(part) for _, part in command.parts)
    program = program_of(command)
    if program.name == "cat":
        return "".join([*map(file_text, program.args), *given(command)])
    if program.name not in ("echo", "print", "printf", "yes"):
        return ""
    return said(program.name, [as_text(word) for word in program.args])


def piped_on(command: Command, before: Input) -> Input:
    """What the next command of a pipeline may read: what this one prints, and those before it."""
    text = printed_by(command)
    return (*before, text) if text else before


def said(name: str, texts: list[str]) -> str:
    """What echo and its like, or printf, make of their arguments."""
    while texts and re.fullmatch(r"-[neErs]*-?", texts[0]):
        texts = texts[1:]
    if name == "printf":
        return _formatted(ansi_c(texts[0]), texts[1:]) if texts else ""
    text = " ".join(texts) + "\n"
    escaped = ansi_c(text)  # as zsh's echo has it, and bash's with -e
    return text if escaped == text else text + escaped


def _formatted(form: str, values: list[str]) -> str:
    """What printf prints: its format, used again for as long as that takes up values."""

    def value(match: re.Match[str]) -> str:
        if match.group() == "%%":
            return "%"
        widths = match.group().count("*")  # each is a value too, before the one it is for
        text = "".join(values[widths : widths + 1])
        del values[: widths + 1]
        return ansi_c(text) if match.group().endswith("b") else text

    text = ""
    while True:
        left = len(values)
        text += _DIRECTIVE.sub(value, form)
        if len(values) in (0, left):
            return text


def file_text(word: Word) -> str:
    """What is in the file a word names, where the command line shows it: <(echo a)."""
    match = SUBSTITUTION.fullmatch(word.text)
    return printed(word.scripts[int(match[2])]) if match and match[1] in ("<", "=") else ""


def given(command: Command) -> Input:
    """The texts a command's own redirects put on its input."""
    texts = []
    for redirect in command.redirects:
        if redirect.heredoc:
            texts.append(redirect.heredoc.body)
        elif redirect.operator == "<<<":
            texts.append(as_text(redirect.target) + "\n")
        elif redirect.operator == "<":
            texts.append(file_text(redirect.target))
    return tuple(filter(None, texts))
