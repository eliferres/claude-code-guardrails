"""Where the project and its config are, and what the config says."""

from __future__ import annotations

import json
import math
import os
import re
import sys
from collections.abc import Callable
from typing import Any, NoReturn, TypeVar

PROJECT_VARIABLES = ("GUARDRAILS_PROJECT_DIR", "CLAUDE_PROJECT_DIR")
DENY = 2

T = TypeVar("T")

_JOB_SCRIPTS = {
    "claims-clear": "claims-clear.sh",
    "claims-takeover": "claims-takeover.sh",
    "lock-approve": "lock-approve.sh",
}


class ConfigError(Exception):
    """guardrails.json is missing or does not parse, or a value in it is not what it must be."""


class Section:
    """A part of guardrails.json, read by name and type.

    A value of the wrong kind costs that value and a warning, never the guard that asks for
    it. In a strict section it raises ConfigError.
    """

    def __init__(self, name: str, values: dict[str, Any], strict: bool = False) -> None:
        self._name = name
        self._values = values
        self._strict = strict

    def number(self, key: str, default: int) -> int:
        """A whole number, or the default when the config has none."""
        value = self._values.get(key, default)
        if type(value) is int or (type(value) is float and math.isfinite(value)):
            return int(value)
        self._wrong(f"{self._path(key)} must be a number", f"using {default}")
        return default

    def flag(self, key: str) -> bool:
        """True or false, which is what the config means by leaving it out."""
        value = self._values.get(key, False)
        if isinstance(value, bool):
            return value
        self._wrong(f"{self._path(key)} must be true or false", "using false")
        return False

    def text(self, key: str) -> str:
        """A text the config may not leave out. Raises ConfigError when it has none."""
        value = self._values.get(key)
        if not isinstance(value, str):
            raise ConfigError(f"{self._path(key)} must be a string")
        return value

    def pattern(self, key: str) -> str:
        """A text that is a regular expression. Raises ConfigError when it is not."""
        text = self.text(key)
        try:
            re.compile(text)
        except re.error as error:
            raise ConfigError(
                f"{self._path(key)} must be a regular expression ({error})"
            ) from error
        return text

    def strings(self, key: str) -> list[str]:
        """The strings in a list, none when the config leaves it out."""
        return [text for _, text in self._items(key, str, "strings")]

    def paths(self, key: str) -> list[str]:
        """The path patterns in a list. A folder there stands for everything it holds."""
        return [_as_pattern(text) for text in self.strings(key) if text]

    def entries(self, key: str) -> list[dict[str, Any]]:
        """The objects in a list, none when the config leaves it out."""
        return [entry for _, entry in self._items(key, dict, "objects")]

    def each(self, key: str, read: Callable[[Section], T]) -> list[T]:
        """What `read` makes of each object in a list, without those it raises ConfigError for."""
        made = [
            self._read(Section(f"{self._path(key)}[{place}]", entry, self._strict), read)
            for place, entry in self._items(key, dict, "objects")
        ]
        return [each for each in made if each is not None]

    def _read(self, entry: Section, read: Callable[[Section], T]) -> T | None:
        try:
            return read(entry)
        except ConfigError as error:
            self._wrong(str(error), "ignoring that entry")
            return None

    def _items(self, key: str, kind: type[T], named: str) -> list[tuple[int, T]]:
        """The items of one kind in a list, with their places. One without brackets is a list."""
        value = self._values.get(key, [])
        items = value if isinstance(value, list) else [value]
        found = [(place, item) for place, item in enumerate(items) if isinstance(item, kind)]
        if len(found) < len(items):
            self._wrong(f"{self._path(key)} must be a list of {named}", "ignoring everything else")
        return found

    def _path(self, key: str) -> str:
        return f"{self._name}.{key}" if self._name else key

    def _wrong(self, problem: str, instead: str) -> None:
        if self._strict:
            raise ConfigError(problem)
        warn(f"config {config_path()}: {problem}; {instead}")


class Config(Section):
    """guardrails.json as a whole."""

    def __init__(self, values: object, strict: bool = False) -> None:
        if not isinstance(values, dict):
            raise ConfigError("the config must be a JSON object")
        super().__init__("", values, strict)

    def section(self, name: str) -> Section:
        """A named section, empty when the config has none."""
        values = self._values.get(name, {})
        if not isinstance(values, dict):
            self._wrong(f"{name} must be an object", "ignoring it")
            values = {}
        return Section(name, values, self._strict)


def load_config(path: str | None = None, strict: bool = False) -> Config:
    """The project's config. Raises ConfigError with the reason it cannot be read."""
    try:
        with open(path or config_path(), encoding="utf-8") as handle:
            return Config(json.load(handle), strict)
    except OSError as error:
        raise ConfigError(error.strerror or str(error)) from error  # its text repeats the path
    except ValueError as error:
        raise ConfigError(str(error)) from error


def load_config_or_die() -> Config:
    """The config for a job a person runs, who is there to read why it cannot be."""
    try:
        return load_config()
    except ConfigError as error:
        die(f"cannot read {config_path()}: {error}")


def _folder_from(variables: tuple[str, ...]) -> str | None:
    for variable in variables:
        value = os.environ.get(variable)
        if value:
            return os.path.realpath(os.path.expanduser(value))
    return None


def kit_root() -> str:
    """The checkout this package runs from, or the project when it is an installed one.

    A checkout keeps the package in tools/, beside guardrails.json.
    """
    tools = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
    checkout = os.path.dirname(tools)
    beside = os.path.isfile(os.path.join(checkout, "guardrails.json"))
    if os.path.basename(tools) == "tools" and beside:
        return checkout
    return _folder_from(PROJECT_VARIABLES) or os.path.realpath(os.getcwd())


def project_dir() -> str:
    """The project the guards protect."""
    return _folder_from(PROJECT_VARIABLES) or kit_root()


def config_path() -> str:
    """Where the project's guardrails.json is."""
    return _folder_from(("GUARDRAILS_CONFIG",)) or os.path.join(project_dir(), "guardrails.json")


def state_dir() -> str:
    """The folder of tokens, claims and logs, made if it is not there."""
    path = _folder_from(("GUARDRAILS_STATE_DIR",)) or os.path.join(project_dir(), ".guardrails")
    os.makedirs(path, exist_ok=True)
    return path


def _as_pattern(text: str) -> str:
    """A path from the config as the matching reads it: `./tools/` is `tools/*`."""
    path = os.path.join(project_dir(), os.path.expanduser(text))
    is_folder = text.endswith("/") or os.path.isdir(path)
    return os.path.normpath(os.path.join(text, "*") if is_folder else text)


def program_name() -> str:
    """What the reader ran: the shim, which passes on its own name, or the installed command."""
    name = os.environ.get("GUARDRAILS_PROG") or os.path.basename(sys.argv[0])
    return "claude-code-guardrails" if name == "__main__.py" else name


def invocation(job: str) -> str:
    """How to run one of the jobs, in the form the reader used."""
    if os.environ.get("GUARDRAILS_PROG"):
        return os.path.join(os.path.dirname(program_name()), _JOB_SCRIPTS[job])
    return f"{program_name()} {job}"


def warn(message: str) -> None:
    """One line on stderr that changes no verdict."""
    sys.stderr.write(f"{program_name()}: warning: {message}\n")


def die(message: str) -> NoReturn:
    """Ends on a usage or configuration error: the reason on stderr, exit 2."""
    sys.stderr.write(f"{program_name()}: {message}\n")
    sys.exit(2)
