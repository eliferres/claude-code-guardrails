"""The scripts a program is handed: in its arguments, or on its input.

`sh -c`, `eval`, `ssh host "..."`, `find -exec` and a heredoc fed to bash all run
another command written in their arguments or on their input.
"""

from __future__ import annotations

import re
from typing import NamedTuple

from .shell_commands import Program, program_name, program_of
from .shell_parse import parse
from .shell_tree import Command, Line, Pipeline, Redirect, Script, Simple, Word
from .shell_words import SUBSTITUTION, UNKNOWN, UnreadableError, plain

SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "ash", "mksh", "fish", "csh", "tcsh"}
_INTERPRETER = re.compile(r"python(?:\d+(?:\.\d+)*)?|node|perl|ruby")

# Programs that start others in ways too many to follow, so that every argument of
# theirs may be a command. The first set runs it on another machine or disk.
REMOTE = {"ssh", "docker", "podman", "kubectl"}
LAUNCHERS = REMOTE | {
    "at", "batch", "entr", "expect", "find", "flock", "ltrace", "osascript", "parallel",
    "runuser", "screen", "script", "strace", "su", "tmux", "watch",
}  # fmt: skip
_FIND_RUNS = {"-exec", "-execdir", "-ok", "-okdir"}


class Handed(NamedTuple):
    """A script a program is handed: `here` runs in this shell, `remote` on another machine."""

    script: Script
    here: bool = False
    remote: bool = False


def is_interpreter(name: str) -> bool:
    """Whether a program runs the code it is given: a shell, eval, source, Python and the like."""
    return name in SHELLS or name in ("eval", "source", ".") or bool(_INTERPRETER.fullmatch(name))


def code_words(program: Program, redirects: tuple[Redirect, ...]) -> list[Word]:
    """The words an interpreter runs as code: a -c or -e script, a script file, its input."""
    name, args = program.name, program.args
    if not is_interpreter(name):
        return []
    fed = [redirect.target for redirect in redirects if redirect.operator in ("<", "<<<")]
    if name == "eval":
        return [*args, *fed]
    place = _first_operand(args)
    return [*args[place : place + 1], *fed]


def _first_operand(args: tuple[Word, ...]) -> int:
    place = 0
    while place < len(args) and args[place].text[:1] in ("-", "+") and args[place].text != "-":
        place += (
            2 if re.fullmatch(r"[-+][A-Za-z]*[oO]|--(?:rcfile|init-file)", args[place].text) else 1
        )
    return place


def script_text(program: Program) -> str | None:
    """The text a `sh -c`, an eval or a trap runs, or None when there is none.

    What a substitution in it will print is not known yet, and reads as UNKNOWN.
    """
    if program.name == "eval":
        return " ".join(_as_text(word) for word in program.args)
    place = _first_operand(program.args)
    if place >= len(program.args):
        return None
    if program.name == "trap":
        return _as_text(program.args[place])
    takes_script = any(
        re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", word.text) for word in program.args[:place]
    )
    if program.name in SHELLS and takes_script:
        return _as_text(program.args[place])
    return None


def _as_text(word: Word) -> str:
    return plain(SUBSTITUTION.sub(UNKNOWN, word.text))


def _printed(command: Command | None) -> str:
    """What an echo, a printf or a cat of a heredoc prints; "" where that is not known."""
    if not isinstance(command, Simple):
        return ""
    program = program_of(command)
    if program.name == "cat":
        return "\n".join(_fed(command.redirects))
    if program.name not in ("echo", "print", "printf"):
        return ""
    texts = [_as_text(word) for word in program.args if not re.fullmatch(r"-[neEr]*-?", word.text)]
    return ("\n" if program.name == "printf" else " ").join(texts).replace("\\n", "\n")


def _fed(redirects: tuple[Redirect, ...]) -> list[str]:
    """The text a command is given on its input, in the command line itself."""
    fed = [_as_text(redirect.target) for redirect in redirects if redirect.operator == "<<<"]
    return fed + [redirect.heredoc.body for redirect in redirects if redirect.heredoc]


def _reads_script(program: Program) -> bool:
    """Whether a shell takes its script from its input: `bash` and `bash -s x`, not `bash file`."""
    place = _first_operand(program.args)
    options = [word.text for word in program.args[:place] if re.match(r"-[A-Za-z]", word.text)]
    if place == len(program.args) or any("s" in option for option in options):
        return True
    return plain(program.args[place].text) in ("-", "/dev/stdin", "/dev/fd/0")


def handed_scripts(
    program: Program, redirects: tuple[Redirect, ...], before: Command | None
) -> list[Handed]:
    """Every script a program runs from its arguments or its input. Raises UnreadableError.

    `before` is the command that pipes its output into this one, if there is one.
    """
    if program.name in LAUNCHERS:
        return _launched(program)
    text = script_text(program)
    if text is not None:
        return [Handed(parse(text), here=program.name == "eval" and program.in_shell)]
    if program.name not in SHELLS or not _reads_script(program):
        return []
    return [Handed(parse(text)) for text in [*_fed(redirects), _printed(before)] if text]


def _launched(program: Program) -> list[Handed]:
    """What a launcher may run.

    That is every argument that holds several words, and the rest of the line from the
    first argument that names a command worth reading.
    """
    remote = program.name in REMOTE
    if program.name == "find":
        return [Handed(_as_script(words)) for words in _find_commands(program.args)]
    found = []
    for word in program.args:
        text = plain(word.text)
        if not re.search(r"\s", text) or SUBSTITUTION.fullmatch(word.text):
            continue
        try:
            found.append(Handed(parse(text), remote=remote))
        except UnreadableError:
            continue  # not shell text at all, as in expect or osascript; the rules see it raw
    for place, word in enumerate(program.args):
        if program_name([word]) in SHELLS | _READ_BY_ARGUMENT:
            found.append(Handed(_as_script(program.args[place:]), remote=remote))
            break
    return found


# Commands whose arguments mean the same in several spellings, or name a file they write.
_READ_BY_ARGUMENT = {"cp", "eval", "git", "install", "ln", "mv", "rm", "sed", "sudo", "tee"}


def _find_commands(args: tuple[Word, ...]) -> list[tuple[Word, ...]]:
    """The commands of a find: from each -exec up to its ; or +."""
    commands = []
    for place, word in enumerate(args):
        if word.text in _FIND_RUNS:
            rest = args[place + 1 :]
            end = next(
                (n for n, each in enumerate(rest) if plain(each.text) in (";", "+")), len(rest)
            )
            commands.append(rest[:end])
    return commands


def _as_script(words: tuple[Word, ...]) -> Script:
    return (Line((("", Pipeline((), (Simple(words),), ())),), ""),)
