"""Which files a shell command writes, and the check that keeps it off protected ones.

The file lock sees the Write and Edit tools only. This is the same lock for the
shell: a redirect, tee, cp, mv, rm and the other commands below may not reach a
file the config protects.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterator
from typing import NamedTuple

from .path_rules import in_temp, is_pattern, matched_pattern, path_matches, temp_roots
from .shell_folders import Placed
from .shell_state import Shell, expand, wildcard_matches
from .shell_tree import Word
from .shell_words import UNKNOWN, brace_expansions, glob_matches, is_glob, plain, quote

# Wrappers that change neither what rm deletes nor where: not xargs, not env -C.
_HARMLESS_WRAPPERS = {"-", "command", "env", "nice", "noglob", "nohup", "sudo", "time"}
# The letters whose value is a script to run, and those whose value ends the cluster.
_IN_PLACE = {"perl": ("eE", "ImM"), "ruby": ("e", "Ir"), "sed": ("ef", "")}
# The options of a copying program whose value is the next word, which is no file it copies.
# rsync's are those in the option table of its version 3.5.0.
_COPY_VALUES = {
    "cp": re.compile(r"-[A-Za-z]*S|--(?:no-preserve|sparse|suffix)"),
    "install": re.compile(r"-[A-Za-z]*[BSfgmo]|--(?:group|mode|owner|strip-program|suffix)"),
    "ln": re.compile(r"-[A-Za-z]*S|--suffix"),
    "mv": re.compile(r"-[A-Za-z]*S|--suffix"),
    "rsync": re.compile(
        r"-[A-Za-z0-9]*[@BMTef]|--(?:address|backup-dir|block-size|bwlimit|cc|checksum-choice"
        r"|checksum-seed|chmod|chown|compare-dest|compress-choice|compress-level"
        r"|compress-threads|config|confine-root|contimeout|copy-as|copy-dest|debug|dparam"
        r"|early-input|exclude|exclude-from|files-from|filter|groupmap|iconv|include"
        r"|include-from|info|link-dest|log-file|log-file-format|log-format|max-alloc|max-delete"
        r"|max-size|min-size|modify-window|only-write-batch|out-format|outbuf|partial-dir"
        r"|password-file|port|protocol|read-batch|remote-option|rsh|rsync-path|skip-compress"
        r"|sockopts|stderr|stop-after|stop-at|suffix|temp-dir|time-limit|timeout|usermap"
        r"|write-batch|zc|zl|zt)"
    ),
}
# macOS's cp and install have a -S too, and theirs takes no value.
_COPY_VALUES_ON_MACOS = {
    "cp": re.compile(r"(?!)"),
    "install": re.compile(r"-[A-Za-z]*[Bfgmo]"),
}
_OUTPUT_OPTIONS = {
    "curl": ("o", "--output"),
    "sort": ("o", "--output"),
    "wget": ("O", "--output-document"),
}


class Hit(NamedTuple):
    """A protected file a command would change, and the pattern that covers it."""

    path: str
    pattern: str
    removes: bool
    lost: bool  # judged by its name alone, in a folder the guard lost track of


class _Target(NamedTuple):
    text: str
    removes: bool = False


def protected_write(placed: list[Placed], protected: list[str], root: str) -> Hit | None:
    """The first protected file the commands write, move or remove. Raises UnreadableError."""
    aims = dict.fromkeys(  # each one once: a loop may name the same file many times
        aim
        for command in placed
        for shell in sorted(command.shells, key=str)
        for aim in _aims(command, shell)
    )
    hits = (_hit(target, folder, protected, root) for target, folder in aims)
    return next((hit for hit in hits if hit), None)


def deletes_only_temp(placed: list[Placed]) -> bool:
    """Whether the commands do nothing but delete inside temp folders.

    Paths are resolved before the command runs, so any other command in the line (a
    link, a move, a script) could change what a temp path points at by the time rm
    reaches it. That is why only rm, a cd into temp and a plain assignment qualify.
    A temp folder itself, a `..` or a link that leads out, and a path that cannot be
    worked out all count as outside.
    """
    names = [each.program.name for each in placed]
    return "rm" in names and all(_only_temp(each) for each in placed)


def _only_temp(command: Placed) -> bool:
    program = command.program
    if not {plain(word.text) for word in program.wrappers} <= _HARMLESS_WRAPPERS:
        return False
    if program.name == "cd":  # one that fails leaves the shell as it was, to delete there
        failed = command.left & command.shells
        return not failed and all(_is_temp_folder(shell.folder) for shell in command.left)
    if program.name == "rm":
        return all(_deletes_in_temp(program.args, shell) for shell in command.shells)
    splits = any(word.text.startswith("IFS") for word in program.assignments)
    return not program.name and not splits  # a new IFS cuts paths where this does not look


def _is_temp_folder(folder: str | None) -> bool:
    return folder is not None and (in_temp(folder) or os.path.realpath(folder) in temp_roots())


def _deletes_in_temp(args: tuple[Word, ...], shell: Shell) -> bool:
    for target in _operands(_expanded(args, shell)):
        if target is None or (shell.folder is None and not target.startswith("/")):
            return False
        path = plain(os.path.join(shell.folder or "", target))  # each wildcard taken as live
        if not all(in_temp(each) for each in [path, *glob_matches(path)]):
            return False
    return True


def _aims(command: Placed, shell: Shell) -> Iterator[tuple[_Target, str | None]]:
    """Everything a command writes, as it would name it, and the folder that name is read in.

    What it cannot name is left out.
    """
    for name in ("PWD", "OLDPWD"):  # in a folder the walk does not know, either is one more
        if shell.folder is None and shell.value(name) is None:
            shell = shell.assign(name, ".")
    for redirect in command.redirects:
        if redirect.writes:
            for text in _expanded([redirect.target], shell):
                yield from [(_Target(text), shell.folder)] if text else []
    program = command.program
    writer = WRITERS.get(program.name)
    for target in writer(program.name, _passed(program.args, shell)) if writer else ():
        yield target, None if program.moved else shell.folder


def _expanded(words: tuple[Word, ...] | list[Word], shell: Shell) -> list[str | None]:
    return [
        expand(word._replace(text=text), shell)
        for word in words
        for text in brace_expansions(word.text)
    ]


def _passed(words: tuple[Word, ...], shell: Shell) -> list[str | None]:
    """The arguments as a program gets them: a wildcard gives way to the files it matches."""
    given: list[str | None] = []
    for text in _expanded(words, shell):
        given += (wildcard_matches(text, shell) if text else []) or [text]
    return given


def _operands(args: list[str | None]) -> list[str | None]:
    """The arguments that are not options; after a -- all of them are operands."""
    end = args.index("--") if "--" in args else len(args)
    before = [arg for arg in args[:end] if arg is None or arg == "-" or not arg.startswith("-")]
    return before + args[end + 1 :]


def _every_operand(_: str, args: list[str | None]) -> Iterator[_Target]:
    yield from (_Target(arg) for arg in _operands(args) if arg)


def _removed(_: str, args: list[str | None]) -> Iterator[_Target]:
    yield from (_Target(arg, removes=True) for arg in _operands(args) if arg)


def _in_place(name: str, args: list[str | None]) -> Iterator[_Target]:
    """sed, perl and ruby with -i: the files they are given, but not the script to run on them."""
    letters, enders = _IN_PLACE[name]
    if not _has_option(rf"-(?![{enders}_])[A-Za-z0-9]*i|--in-place", args):
        return
    files = [
        arg
        for before, arg in zip(["", *args], args)
        if not re.fullmatch(rf"-[A-Za-z0-9]*[{letters}]|--(?:expression|file)", before or "")
    ]
    operands = [arg for arg in _operands(files) if arg != ""]  # BSD sed: -i ''
    first = 0 if _has_option(rf"-[^-]*[{letters}]|--(?:expression|file)", args) else 1
    yield from (_Target(arg) for arg in operands[first:] if arg)


def _has_option(pattern: str, args: list[str | None]) -> bool:
    return any(arg and re.match(pattern, arg) for arg in args)


def _output_option(name: str, args: list[str | None]) -> Iterator[_Target]:
    letter, long = _OUTPUT_OPTIONS[name]
    for place, arg in enumerate(args):
        match = re.fullmatch(
            rf"-[A-Za-z0-9#:]*?{letter}(.*)|{long}(?:=(.*))?", arg or "", re.DOTALL
        )
        if match:
            following = args[place + 1] if place + 1 < len(args) else None
            text = match.group(1) or match.group(2) or following
            yield from [_Target(text)] if text else []


def _disk_dump(_: str, args: list[str | None]) -> Iterator[_Target]:
    yield from (_Target(arg[3:]) for arg in args if arg and arg.startswith("of="))


def _copied(name: str, args: list[str | None]) -> Iterator[_Target]:
    """cp and the like, with their options read as each system reads them."""
    for table in (_COPY_VALUES, _COPY_VALUES_ON_MACOS):
        if name in table:
            pairs = zip(["", *args], args)
            rest = [arg for before, arg in pairs if not table[name].fullmatch(before or "")]
            yield from _copies(name, rest)


def _copies(name: str, args: list[str | None]) -> Iterator[_Target]:
    """What a copy writes: into a folder every source keeps its own name."""
    folder, rest = _target_folder(name, args)
    operands = _operands(rest)
    if folder is None and operands:
        folder = operands.pop() if len(operands) > 1 else "."
    if folder is None:
        return
    yield _Target(folder)
    for source in operands:
        copy = os.path.basename(source.rstrip("/")) if source else ""
        if copy in ("", ".", ".."):  # x/. is everything x holds
            copy = UNKNOWN
        yield _Target(os.path.join(folder, copy))


def _target_folder(name: str, args: list[str | None]) -> tuple[str | None, list[str | None]]:
    """The folder a -t or --target-directory names, and the other arguments."""
    for place, arg in enumerate(args if name != "rsync" else []):  # its -t keeps the times
        match = re.fullmatch(r"-[A-Za-z]*?t(.*)|--t[a-z-]*(?:=(.*))?", arg or "", re.DOTALL)
        if match:
            value = match.group(1) or match.group(2)
            if value:
                return value, args[:place] + args[place + 1 :]
            return (args[place + 1 : place + 2] or [None])[0], args[:place] + args[place + 2 :]
    return None, args


def _moved(name: str, args: list[str | None]) -> Iterator[_Target]:
    folder, rest = _target_folder(name, args)
    operands = _operands(rest)
    yield from (_Target(arg, removes=True) for arg in operands[: None if folder else -1] if arg)
    yield from _copied(name, args)


WRITERS: dict[str, Callable[[str, list[str | None]], Iterator[_Target]]] = {
    "cp": _copied,
    "curl": _output_option,
    "dd": _disk_dump,
    "install": _copied,
    "ln": _copied,
    "mv": _moved,
    "patch": _every_operand,
    "perl": _in_place,
    "rm": _removed,
    "rsync": _copied,
    "ruby": _in_place,
    "sed": _in_place,
    "shred": _every_operand,
    "sort": _output_option,
    "sponge": _every_operand,
    "tee": _every_operand,
    "truncate": _every_operand,
    "unlink": _removed,
    "wget": _output_option,
}


def _hit(target: _Target, folder: str | None, protected: list[str], root: str) -> Hit | None:
    lost = folder is None and not target.text.startswith("/")
    if lost:
        path, pattern = plain(target.text), _pattern_by_name(target, protected)
    else:
        path, pattern = _pattern_by_path(
            target, os.path.join(quote(folder or ""), target.text), protected, root
        )
    return Hit(path, pattern, target.removes, lost) if pattern else None


def _pattern_by_path(
    target: _Target, marked: str, protected: list[str], root: str
) -> tuple[str, str | None]:
    """The file a target names and the pattern it hits, if any. A glob is every file it matches."""
    path = plain(marked)  # which is also what a glob that matches nothing names, in bash
    for each in [path, *(glob_matches(marked) if is_glob(marked) else [])]:
        pattern = matched_pattern(each, protected, root)
        if pattern:
            return os.path.realpath(each), pattern
    if is_glob(marked):  # it also takes a protected file that is not there yet
        exact = [pattern for pattern in protected if not is_pattern(pattern)]
        return path, _first_covered(exact, path, root)
    if target.removes and os.path.isdir(path):  # and a folder goes with all it holds
        inside = matched_pattern(os.path.join(path, UNKNOWN), protected, root)
        return path, inside or _first_covered(protected, os.path.realpath(path) + "/*", root)
    return path, None


def _first_covered(patterns: list[str], glob: str, root: str) -> str | None:
    """The first pattern that, taken as a path, a glob covers."""
    paths = (os.path.join(root, os.path.expanduser(pattern)) for pattern in patterns)
    return next((each for each, path in zip(patterns, paths) if path_matches(path, glob)), None)


def _pattern_by_name(target: _Target, protected: list[str]) -> str | None:
    """The pattern a relative target could hit in a folder the guard lost track of.

    That could be any folder, so only the last part of each name counts, and a bare
    * (tools/*) takes every name. A removal is let off that last one, unless it names
    the whole path: deleting an ordinary file in an unknown folder is too common to refuse.
    """
    written = os.path.normpath("/" + plain(target.text))  # which drops a leading ../
    name = os.path.basename(written)
    for pattern in protected:
        last = os.path.basename(pattern)
        if target.removes and not last.strip("*"):
            if any(path_matches(each, "*/" + pattern) for each in (written, written + "/*")):
                return pattern
        elif path_matches(name, last) or (is_glob(target.text) and path_matches(last, name)):
            return pattern
    return None
