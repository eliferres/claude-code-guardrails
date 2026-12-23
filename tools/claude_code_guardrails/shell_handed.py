"""The scripts a program is handed: in its arguments, or on its input.

`sh -c`, `eval`, `ssh host "..."`, `find -exec` and a heredoc fed to bash all run
another command written in their arguments or on their input.
"""

from __future__ import annotations

import re
from typing import NamedTuple

from .shell_commands import Program, Wrapper, program_name, program_of, takes_next
from .shell_output import Input, as_text, file_text
from .shell_parse import parse
from .shell_tree import Line, Pipeline, Redirect, Script, Simple, Word, commands_of, with_inner
from .shell_words import SUBSTITUTION, UnreadableError, plain

# `sh -c` inside `sh -c` inside `sh -c`: more than that is built to hide something.
MOST_NESTED = 3

SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "ash", "mksh", "fish", "csh", "tcsh"}
IN_SHELL = {"eval", "source", "."}  # these run code in the shell itself
_INTERPRETER = re.compile(r"python(?:\d+(?:\.\d+)*)?|node|perl|ruby")
_STANDARD_INPUT = {"-", "/dev/stdin", "/dev/fd/0", "/proc/self/fd/0"}

# Programs that start others in ways too many to follow, so that every argument of
# theirs may be a command. The first set runs it on another machine or disk.
REMOTE = {"ssh", "docker", "podman", "kubectl"}
LAUNCHERS = REMOTE | {
    "at", "batch", "entr", "expect", "find", "flock", "ltrace", "osascript", "parallel",
    "runuser", "screen", "script", "strace", "su", "tmux", "watch",
}  # fmt: skip
_FIND_RUNS = {"-exec", "-execdir", "-ok", "-okdir"}
_SSH = Wrapper("BDEFIJLOPQRSWbceilmopw")


class Handed(NamedTuple):
    """A script a program is handed: `here` runs in this shell, `remote` on another machine."""

    script: Script
    here: bool = False
    remote: bool = False
    was_input: bool = False  # it was on the input, so nothing is left there for it to read


def is_interpreter(name: str) -> bool:
    """Whether a program runs the code it is given: a shell, eval, source, Python and the like."""
    return name in SHELLS | IN_SHELL or bool(_INTERPRETER.fullmatch(name))


def code_scripts(program: Program, redirects: tuple[Redirect, ...]) -> list[Script]:
    """The scripts whose output an interpreter runs as code: the curl of `bash <(curl x)`."""
    if not is_interpreter(program.name):
        return []
    place = _first_operand(program.args)
    words = program.args if program.name == "eval" else program.args[place : place + 1]
    scripts = [script for word in words for script in word.scripts]
    for redirect in redirects:
        if redirect.operator in ("<", "<<<") or (redirect.heredoc and _reads_script(program)):
            scripts += redirect.scripts
    return scripts


def _first_operand(args: tuple[Word, ...]) -> int:
    place = 0
    while place < len(args) and args[place].text[:1] in ("-", "+") and args[place].text != "-":
        place += (
            2 if re.fullmatch(r"[-+][A-Za-z]*[oO]|--(?:rcfile|init-file)", args[place].text) else 1
        )
    return place


def script_text(program: Program) -> str | None:
    """The text a `sh -c`, an eval or a trap runs, or None when there is none."""
    if program.name == "eval":
        return " ".join(map(as_text, program.args))
    place = _first_operand(program.args)
    if place >= len(program.args):
        return None
    if program.name == "trap":
        return as_text(program.args[place])
    takes_script = any(
        re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", word.text) for word in program.args[:place]
    )
    if program.name in SHELLS and takes_script:
        return as_text(program.args[place])
    return None


def _reads_script(program: Program) -> bool:
    """Whether an interpreter takes its code from its input: `bash` and `bash -s x`."""
    place = _first_operand(program.args)
    if place == len(program.args) or plain(program.args[place].text) in _STANDARD_INPUT:
        return True
    options = program.args[:place] if program.name in SHELLS else ()
    return any(re.match(r"-[A-Za-z]*s", option.text) for option in options)


def runs_input(program: Program) -> bool:
    """Whether a program runs what it reads as code. Raises UnreadableError.

    So do a shell with no script of its own, `. /dev/stdin`, `eval "$(cat)"`, and
    whatever starts one of these.
    """
    if program.name == "eval" and any("$" in word.text for word in program.args):
        return True
    if program.name != "eval" and is_interpreter(program.name) and _reads_script(program):
        return True
    return _takes_commands(program) or any(
        runs_input(program_of(command))
        for handed in handed_scripts(program)
        for command in simple_commands(handed.script)
    )


def simple_commands(script: Script) -> list[Simple]:
    """Every simple command in a script, however deep inside others."""
    commands = [each for command in commands_of(script) for each in with_inner(command)]
    return [command for command in commands if isinstance(command, Simple)]


def handed_scripts(program: Program, on_input: Input = ()) -> list[Handed]:
    """Every script a program runs from its arguments or its input. Raises UnreadableError."""
    if program.name in LAUNCHERS:
        return _launched(program, on_input)
    here = program.name in IN_SHELL and program.in_shell
    text = script_text(program)
    if text is not None:
        return [Handed(parse(text), here)]
    if program.name not in SHELLS and program.name not in IN_SHELL:
        return []
    if _reads_script(program):
        return [Handed(parse(text), here, was_input=True) for text in on_input]
    text = file_text(program.args[_first_operand(program.args)])
    return [Handed(parse(text), here)] if text else []


def _launched(program: Program, on_input: Input) -> list[Handed]:
    """What a launcher may run.

    That is every argument that holds several words, the rest of the line from the
    first argument that names a command worth reading, and for some their input.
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
    if _takes_commands(program):
        found += [Handed(parse(text), remote=remote, was_input=True) for text in on_input]
    return found


def _takes_commands(program: Program) -> bool:
    """Whether a launcher runs its input as shell commands: `ssh host`, `at noon`, `su bob`."""
    if program.name != "ssh":
        return program.name in ("at", "batch", "su")
    operands, args = 0, iter(program.args)
    for word in args:
        text = plain(word.text)
        if not text.startswith("-"):
            operands += 1
        elif takes_next(text, _SSH):
            next(args, None)
    return operands < 2  # a second one is the command to run there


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
