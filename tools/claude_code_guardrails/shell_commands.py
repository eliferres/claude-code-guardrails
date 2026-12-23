"""The program a simple command runs, whatever its spelling.

`/bin/Rm`, `r''m`, `command rm`, `sudo -u bob rm` and `{rm,-rf,x}` all run rm.
"""

from __future__ import annotations

import os
import re
import shlex
from contextlib import suppress
from typing import NamedTuple

from .shell_parse import parse
from .shell_tree import Simple, Word, commands_of
from .shell_words import UNKNOWN, brace_expansions, glob_matches, is_glob, plain, quote

ASSIGNMENT = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)(?:\[[^]]*\])?\+?=")


class Wrapper(NamedTuple):
    """How to step over a program that runs the command after it."""

    values: str = ""  # its one-letter options that take a value
    long_values: tuple[str, ...] = ()
    operands: int = 0  # how many words of its own come before the command
    in_shell: bool = False  # the command still runs in this shell, so its cd moves it
    moves: str = ""  # its one-letter option that starts the command in another folder


_SUDO_VALUES = (
    "--chdir", "--chroot", "--close-from", "--command-timeout", "--group", "--host",
    "--other-user", "--prompt", "--role", "--type", "--user",
)  # fmt: skip
_WRAPPERS = {
    "-": Wrapper(in_shell=True),
    "arch": Wrapper("de", ("-arch",)),
    "builtin": Wrapper(in_shell=True),
    "busybox": Wrapper(),
    "caffeinate": Wrapper("tw"),
    "command": Wrapper(in_shell=True),
    "doas": Wrapper("Cu"),
    "env": Wrapper("CPSu", ("--chdir", "--split-string", "--unset"), moves="C"),
    "exec": Wrapper("a"),
    "ionice": Wrapper("cn", ("--class", "--classdata")),
    "lockf": Wrapper("t", operands=1),
    "nice": Wrapper("n", ("--adjustment",)),
    "nocorrect": Wrapper(in_shell=True),
    "noglob": Wrapper(in_shell=True),
    "nohup": Wrapper(),
    "setsid": Wrapper(),
    "stdbuf": Wrapper("eio", ("--error", "--input", "--output")),
    "sudo": Wrapper("CDRTUghprtu", _SUDO_VALUES, moves="D"),
    "time": Wrapper("fo", ("--format", "--output"), in_shell=True),
    "timeout": Wrapper("ks", ("--kill-after", "--signal"), operands=1),
    "xargs": Wrapper(
        "EIJLPRSadns",
        ("--arg-file", "--delimiter", "--max-args", "--max-chars", "--max-procs"),
    ),
    "xcrun": Wrapper("", ("--sdk", "--toolchain", "-sdk", "-toolchain")),
}


class Program(NamedTuple):
    """The program a simple command runs, by the one name all its spellings share.

    A command that only assigns variables or opens files runs none: its name is "".
    """

    name: str
    args: tuple[Word, ...] = ()
    wrappers: tuple[Word, ...] = ()  # every word stepped over to reach it: sudo -u bob
    assignments: tuple[Word, ...] = ()
    in_shell: bool = True  # not started by its path, or by a wrapper that is a program itself
    moved: bool = False  # a wrapper starts it in another folder: env -C notes


def program_of(command: Simple, on_input: tuple[str, ...] = ()) -> Program:
    """The program a simple command runs. Raises UnreadableError.

    xargs takes words of it from its input, as far as `on_input` holds them.
    """
    words = list(command.words)
    wrappers: list[Word] = []
    assignments: list[Word] = []
    in_shell, moved = True, False
    while words:
        while words and ASSIGNMENT.match(words[0].text):
            assignments.append(words.pop(0))
        words = [expanded for word in words for expanded in _expanded(word)]
        name = program_name(words)
        in_shell = in_shell and not any("/" in word.text for word in words[:1])
        wrapper = _WRAPPERS.get(name)
        if wrapper is None:
            found = (name, tuple(words[1:]), tuple(wrappers), tuple(assignments))
            return Program(*found, in_shell, moved)
        in_shell = in_shell and wrapper.in_shell
        stepped, words = _step_over(words, wrapper)
        moved = moved or any(_moves(plain(word.text), wrapper) for word in stepped)
        if name == "xargs" and not any(
            re.match(r"-[IJi]|--replace", each.text) for each in stepped
        ):
            words = [*(words or [Word("echo")]), *_words_read(on_input)]
        wrappers.extend(stepped)
    return Program("", (), tuple(wrappers), tuple(assignments), in_shell)


def _words_read(on_input: tuple[str, ...]) -> list[Word]:
    """The words xargs finds in some text; none in one with a quote that does not close."""
    words: list[str] = []
    for text in on_input:
        with suppress(ValueError):
            words += shlex.split(text.replace(UNKNOWN, " "))  # which stands for a null, too
    return [Word(quote(word)) for word in words]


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


def _step_over(words: list[Word], wrapper: Wrapper) -> tuple[list[Word], list[Word]]:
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
        place += 2 if takes_next(text, wrapper) else 1
    place += wrapper.operands
    return words[:place], words[place:]


def takes_next(option: str, wrapper: Wrapper) -> bool:
    """Whether an option's value is the next word: `-u bob` and `-iu bob`, not `-ubob`."""
    if option in wrapper.long_values:
        return True
    if option.startswith("--"):
        return False
    first = next((place for place, char in enumerate(option) if char in wrapper.values), 0)
    return first > 0 and first == len(option) - 1


def _moves(option: str, wrapper: Wrapper) -> bool:
    """Whether an option starts the command in another folder: `-C notes` or `--chdir=notes`."""
    return bool(wrapper.moves) and bool(re.match(rf"-\w*{wrapper.moves}|--chdir", option))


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
    return [word for command in commands_of(parse(text)) for word in command.words]
