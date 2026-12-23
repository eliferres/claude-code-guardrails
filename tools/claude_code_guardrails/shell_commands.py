"""The program a simple command runs, whatever its spelling.

`/bin/Rm`, `r''m`, `command rm`, `sudo -u bob rm` and `{rm,-rf,x}` all run rm.
"""

from __future__ import annotations

import os
import re
from typing import NamedTuple

from .shell_parse import parse
from .shell_tree import Simple, Word
from .shell_words import brace_expansions, glob_matches, is_glob, plain

ASSIGNMENT = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)(?:\[[^]]*\])?\+?=")


class _Wrapper(NamedTuple):
    """How to step over a program that runs the command after it."""

    values: str = ""  # its one-letter options that take a value
    long_values: tuple[str, ...] = ()
    operands: int = 0  # how many words of its own come before the command
    in_shell: bool = False  # the command still runs in this shell, so its cd moves it


_SUDO_VALUES = (
    "--chdir", "--chroot", "--close-from", "--command-timeout", "--group", "--host",
    "--other-user", "--prompt", "--role", "--type", "--user",
)  # fmt: skip
_WRAPPERS = {
    "-": _Wrapper(in_shell=True),
    "arch": _Wrapper("de", ("-arch",)),
    "builtin": _Wrapper(in_shell=True),
    "busybox": _Wrapper(),
    "caffeinate": _Wrapper("tw"),
    "command": _Wrapper(in_shell=True),
    "doas": _Wrapper("Cu"),
    "env": _Wrapper("CPSu", ("--chdir", "--split-string", "--unset")),
    "exec": _Wrapper("a"),
    "ionice": _Wrapper("cn", ("--class", "--classdata")),
    "nice": _Wrapper("n", ("--adjustment",)),
    "nocorrect": _Wrapper(in_shell=True),
    "noglob": _Wrapper(in_shell=True),
    "nohup": _Wrapper(),
    "setsid": _Wrapper(),
    "stdbuf": _Wrapper("eio", ("--error", "--input", "--output")),
    "sudo": _Wrapper("CDRTUghprtu", _SUDO_VALUES),
    "time": _Wrapper("fo", ("--format", "--output")),
    "timeout": _Wrapper("ks", ("--kill-after", "--signal"), operands=1),
    "xargs": _Wrapper(
        "EIJLPRSadns",
        ("--arg-file", "--delimiter", "--max-args", "--max-chars", "--max-procs"),
    ),
}


class Program(NamedTuple):
    """The program a simple command runs, by the one name all its spellings share.

    A command that only assigns variables or opens files runs none: its name is "".
    """

    name: str
    args: tuple[Word, ...] = ()
    wrappers: tuple[Word, ...] = ()  # every word stepped over to reach it: sudo -u bob
    assignments: tuple[Word, ...] = ()
    in_shell: bool = True  # not started by a wrapper that is a program itself


def program_of(command: Simple) -> Program:
    """The program a simple command runs. Raises UnreadableError."""
    words = list(command.words)
    wrappers: list[Word] = []
    assignments: list[Word] = []
    in_shell = True
    while words:
        while words and ASSIGNMENT.match(words[0].text):
            assignments.append(words.pop(0))
        words = [expanded for word in words for expanded in _expanded(word)]
        name = program_name(words)
        wrapper = _WRAPPERS.get(name)
        if wrapper is None:
            return Program(name, tuple(words[1:]), tuple(wrappers), tuple(assignments), in_shell)
        in_shell = in_shell and wrapper.in_shell
        stepped, words = _step_over(words, wrapper)
        wrappers.extend(stepped)
    return Program("", (), tuple(wrappers), tuple(assignments), in_shell)


def _expanded(word: Word) -> list[Word]:
    return [word._replace(text=text) for text in brace_expansions(word.text)]


def program_name(words: list[Word]) -> str:
    """The program the first word names, as the shell would find it, in lower case.

    The word is a glob like any other: /bin/r[m] is /bin/rm, and any further match
    becomes the first argument. A disk that ignores case runs RM as rm.
    """
    if not words:
        return ""
    if is_glob(words[0].text):
        matches = glob_matches(words[0].text)
        words[:1] = [Word(match) for match in matches] or words[:1]
    return os.path.basename(plain(words[0].text).lstrip("=")).lower()


def _step_over(words: list[Word], wrapper: _Wrapper) -> tuple[list[Word], list[Word]]:
    """The wrapper's own words, and the words of the command it runs."""
    place = 1
    while place < len(words):
        text = plain(words[place].text)
        if text == "--":
            place += 1
            break
        if not text.startswith("-") or (text == "-" and place > 1):
            break
        if _splits_string(words, place, text):
            continue
        place += 2 if _takes_next(text, wrapper) else 1
    place += wrapper.operands
    return words[:place], words[place:]


def _takes_next(option: str, wrapper: _Wrapper) -> bool:
    """Whether an option's value is the next word: `-u bob` and `-iu bob`, not `-ubob`."""
    if option in wrapper.long_values:
        return True
    if option.startswith("--"):
        return False
    first = next((place for place, char in enumerate(option) if char in wrapper.values), 0)
    return first > 0 and first == len(option) - 1


def _splits_string(words: list[Word], place: int, text: str) -> bool:
    """`env -S 'rm -r x'` runs the words inside its value; they take its place here."""
    if plain(words[0].text).rpartition("/")[2] != "env":
        return False
    match = re.match(r"-[iv0]*S(.*)|--split-string(?:=(.*))?$", text, re.DOTALL)
    if match is None:
        return False
    value = match.group(1) or match.group(2)
    end = place + 1
    if not value:
        value = plain(words[place + 1].text) if place + 1 < len(words) else ""
        end += 1
    words[place:end] = _words_of(value)
    return True


def _words_of(text: str) -> list[Word]:
    commands = [
        command for line in parse(text) for _, piped in line.pipelines for command in piped.commands
    ]
    return [word for command in commands for word in command.words]
