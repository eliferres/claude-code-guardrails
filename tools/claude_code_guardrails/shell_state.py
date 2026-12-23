"""One state a shell may be in, and what a word stands for in it."""

from __future__ import annotations

import os
import re
from typing import NamedTuple

from .path_rules import temp_folder
from .shell_tree import Script, Simple, Word
from .shell_words import UNKNOWN, as_value, glob_matches, is_glob, plain, quote

# $name or ${name}, but not $name:h or $name[1], which zsh reads as a part of the value.
_BY_NAME = re.compile(
    r"\$(?:\{([A-Za-z_][A-Za-z0-9_]*)\}|([A-Za-z_][A-Za-z0-9_]*)(?![A-Za-z0-9_:\[]))"
)
_FROM_ENVIRONMENT = ("HOME", "TMPDIR")


class Shell(NamedTuple):
    """One state the shell may be in. A folder of None is one the walk lost track of."""

    folder: str | None
    previous: str | None = None
    stack: tuple[str | None, ...] = ()  # what pushd has put aside, newest first
    variables: tuple[tuple[str, str | None], ...] = ()  # marked as `shell_words` does
    functions: tuple[tuple[str, int], ...] = ()  # each name and the id of its body

    def value(self, name: str) -> str | None:
        """What a variable holds, or None when that is not known."""
        kept = {"PWD": self.folder, "OLDPWD": self.previous}.get(name)
        if kept is not None:
            return quote(kept)
        assigned = dict(self.variables)
        if name in assigned:
            return assigned[name]
        value = os.environ.get(name) if name in _FROM_ENVIRONMENT else None
        return quote(value) if value and not re.search(r"\s", value) else None

    def assign(self, name: str, value: str | None) -> Shell:
        """The state after `name=value`. A value the shell would split is not followed."""
        kept = [pair for pair in self.variables if pair[0] != name]
        known = None if value is None or re.search(r"\s", value) else as_value(value)
        return self._replace(variables=tuple(sorted([*kept, (name, known)])))

    def lost(self) -> Shell:
        """The state after a move that could have gone anywhere."""
        return self._replace(folder=None, previous=None, stack=())


def expand(word: Word, shell: Shell) -> str | None:
    """The word with ~ and the variables whose value is known written out.

    None when anything else is left for the shell to work out: another
    substitution, a variable of unknown value, ~user, a zsh modifier such as $x:h.
    """
    text = _home(word.text, shell)
    for place, script in enumerate(word.scripts):
        text = text.replace(f"$({place})", _printed(script, shell) or "$")
    known = _BY_NAME.sub(lambda match: _or_dollar(shell.value(match[1] or match[2])), text)
    return None if re.search(r"[$(]|^~", known) else known


def wildcard_matches(text: str, shell: Shell) -> list[str]:
    """What the wildcards of an expanded word match, each name as the shell would pass it on."""
    if not is_glob(text) or (shell.folder is None and not text.startswith("/")):
        return []
    start = "" if text.startswith("/") else os.path.join(shell.folder or "", "")
    return [quote(name[len(start) :]) for name in glob_matches(quote(start) + text)]


def _or_dollar(value: str | None) -> str:
    """A live $ is how `expand` sees that something is still unknown."""
    return "$" if value is None else value


def _home(text: str, shell: Shell) -> str:
    """The text with a leading ~ written out, or one after a name and =, where bash takes it too."""
    found = re.match(r"([A-Za-z_][A-Za-z0-9_]*=)?~([+-]?)(?=/|$)", text)
    if found is None:
        return text
    name = {"": "HOME", "+": "PWD", "-": "OLDPWD"}[found.group(2)]
    return (found.group(1) or "") + _or_dollar(shell.value(name)) + text[found.end() :]


def _printed(script: Script, shell: Shell) -> str | None:
    """What `pwd`, `git rev-parse --show-toplevel` or `mktemp -d` prints; None for the rest."""
    command = _only_command(script)
    if command == "mktemp -d":
        return quote(os.path.join(temp_folder(), UNKNOWN))
    if command == "pwd":
        return shell.value("PWD")
    if command == "git rev-parse --show-toplevel" and shell.folder is not None:
        return _repository(shell.folder)
    return None


def _only_command(script: Script) -> str:
    """The words of a script that is one simple command, or nothing."""
    commands = [each for line in script for _, piped in line.pipelines for each in piped.commands]
    if len(commands) != 1 or not isinstance(commands[0], Simple):
        return ""
    return " ".join(plain(word.text) for word in commands[0].words)


def _repository(folder: str) -> str | None:
    """The top folder of the git checkout a folder is in, as text for a word."""
    while not os.path.exists(os.path.join(folder, ".git")):
        if folder == os.path.dirname(folder):
            return None
        folder = os.path.dirname(folder)
    return quote(folder)
