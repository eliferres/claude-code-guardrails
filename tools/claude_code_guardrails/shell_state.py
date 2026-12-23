"""One state a shell may be in, and what a word stands for in it."""

from __future__ import annotations

import os
import re
from typing import NamedTuple

from .path_rules import temp_folder
from .shell_output import said
from .shell_tree import Script, Simple, Word, commands_of
from .shell_words import UNKNOWN, as_value, glob_matches, is_glob, plain, quote

# $name, ${name} or ${name:-default}, but not $name:h or $name[1], a part of the value in zsh.
_BY_NAME = re.compile(
    r"\$(?:\{(?P<braced>[A-Za-z_][A-Za-z0-9_]*)(?:(?P<colon>:?)[-=](?P<default>[^{}]*))?\}"
    r"|(?P<bare>[A-Za-z_][A-Za-z0-9_]*)(?![A-Za-z0-9_:\[]))"
)
# A group or a qualifier of a glob: zsh's (a|b) and *(.), bash's @(a|b).
_GLOB_GROUP = re.compile(r"(?<![$<>=])[@+!?*]?\(([0-9]+)\)")
# With no more than a prefix the folder is made in the temp folder, or else where a template says.
_NEW_FOLDER = re.compile(r"mktemp (?:-d|-dt [^/ ]+|-d -t [^/ ]+|-d (?P<parent>/\S*/)[^/ ]+)")
_FROM_ENVIRONMENT = ("HOME", "TMPDIR")
_FOLDERS = ("PWD", "OLDPWD")


class Shell(NamedTuple):
    """One state the shell may be in. A folder of None is one the walk lost track of."""

    folder: str | None
    previous: str | None = None
    stack: tuple[str | None, ...] = ()  # what pushd has put aside, newest first
    variables: tuple[tuple[str, str | None], ...] = ()  # marked as `shell_words` does
    exported: tuple[str, ...] = ()  # the names of those a program started here has too
    functions: tuple[tuple[str, int], ...] = ()  # each name and the id of its body

    def value(self, name: str) -> str | None:
        """What a variable holds, or None when that is not known."""
        assigned = dict(self.variables)
        if name in assigned:
            return assigned[name]
        folder = {"PWD": self.folder, "OLDPWD": self.previous}.get(name)
        if folder is not None:
            return quote(folder)
        value = os.environ.get(name) if name in _FROM_ENVIRONMENT else None
        return quote(value) if value and not re.search(r"\s", value) else None

    def is_unset(self, name: str) -> bool:
        """Whether a variable surely holds nothing: no line sets it, and no shell starts with it."""
        has_value = name in dict(self.variables) or name in os.environ or name in _FOLDERS
        return not has_value

    def assign(self, name: str, value: str | None) -> Shell:
        """The state after `name=value`. A value the shell would split is not followed."""
        kept = [pair for pair in self.variables if pair[0] != name]
        known = None if value is None or re.search(r"\s", value) else as_value(value)
        return self._replace(variables=tuple(sorted([*kept, (name, known)])))

    def export(self, names: set[str]) -> Shell:
        """The state after `export name...`."""
        return self._replace(exported=tuple(sorted({*self.exported, *names})))

    def child(self) -> Shell:
        """The state a shell started here begins in: no function, and only what is exported."""
        given = {*self.exported, *os.environ}
        variables = [(name, text if name in given else "") for name, text in self._own()]
        return Shell(self.folder, self.previous, variables=tuple(variables))

    def moved(self, folder: str | None) -> list[Shell]:
        """The states after a move. An assigned PWD is the folder it came from in bash only."""
        assigned = dict(self.variables).get("PWD")
        previous = {self.folder, plain(assigned) if assigned else self.folder}
        after = self._replace(folder=folder, variables=self._own())
        return [after._replace(previous=each) for each in previous]

    def lost(self) -> Shell:
        """The state after a move that could have gone anywhere."""
        return self._replace(folder=None, previous=None, stack=(), variables=self._own())

    def _own(self) -> tuple[tuple[str, str | None], ...]:
        """The variables no move changes."""
        return tuple(pair for pair in self.variables if pair[0] not in _FOLDERS)


def expand(word: Word, shell: Shell) -> str | None:
    """The word with ~ and the variables whose value is known written out.

    None when anything else is left for the shell to work out: another
    substitution, a variable of unknown value, ~user, a zsh modifier such as $x:h.
    """

    def value(match: re.Match[str]) -> str:
        name, default = match["braced"] or match["bare"], match["default"]
        held = shell.value(name)
        if default is not None and (shell.is_unset(name) or (match["colon"] and held == "")):
            return _BY_NAME.sub(value, default)
        return _or_dollar(held)

    def group(match: re.Match[str]) -> str:
        inner = [part for each in commands_of(word.scripts[int(match[1])]) for part in each.words]
        return "$" if any(":" in part.text for part in inner) else "*"  # *(:h) names another file

    text = _GLOB_GROUP.sub(group, _home(word.text, shell))
    for place, script in enumerate(word.scripts):
        text = text.replace(f"$({place})", _printed(script, shell) or "$")
    known = _BY_NAME.sub(value, text)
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
    """What an echo of known words, `pwd`, `mktemp -d` or git's top folder prints, or None."""
    commands = list(commands_of(script))
    if len(commands) != 1 or not isinstance(commands[0], Simple):
        return None
    texts = [expand(word, shell) for word in commands[0].words]
    words = [plain(text) for text in texts if text is not None]
    if len(words) < len(texts):
        return None
    if words[:1] not in (["echo"], ["print"], ["printf"]):
        return _printed_folder(" ".join(words), shell)
    text = said(words[0], words[1:]).rstrip("\n")
    return as_value(quote(text)) if "\n" not in text else None


def _printed_folder(command: str, shell: Shell) -> str | None:
    """The folder a command prints, as text for a word."""
    made = _NEW_FOLDER.fullmatch(command)
    if made:
        return quote(os.path.join(made["parent"] or temp_folder(), UNKNOWN))
    if shell.folder is not None and command == "pwd":
        return quote(shell.folder)
    if shell.folder is not None and command == "git rev-parse --show-toplevel":
        return _repository(shell.folder)
    return None


def _repository(folder: str) -> str | None:
    """The top folder of the git checkout a folder is in, as text for a word."""
    while not os.path.exists(os.path.join(folder, ".git")):
        if folder == os.path.dirname(folder):
            return None
        folder = os.path.dirname(folder)
    return quote(folder)
