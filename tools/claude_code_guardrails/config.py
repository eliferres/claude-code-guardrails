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
    """guardrails.json is missing, does not parse, or holds the wrong kind of value."""


class Section:
    """One section of guardrails.json, read by name and type."""

    def __init__(self, name: str, values: dict[str, Any]) -> None:
        self._name = name
        self._values = values

    def number(self, key: str, default: int) -> int:
        """A whole number, or the default when the config leaves it out."""
        value = self._values.get(key, default)
        if type(value) is int or (type(value) is float and math.isfinite(value)):
            return int(value)
        raise ConfigError(f"{self._name}.{key} must be a number")

    def flag(self, key: str) -> bool:
        """True or false, which is what the config means by leaving it out."""
        value = self._values.get(key, False)
        if not isinstance(value, bool):
            raise ConfigError(f"{self._name}.{key} must be true or false")
        return value

    def text(self, key: str) -> str:
        """A text the config may not leave out."""
        value = self._values.get(key)
        if not isinstance(value, str):
            raise ConfigError(f"{self._name}.{key} must be a string")
        return value

    def pattern(self, key: str) -> str:
        """A text that is a regular expression."""
        text = self.text(key)
        try:
            re.compile(text)
        except re.error as error:
            raise ConfigError(
                f"{self._name}.{key} must be a regular expression ({error})"
            ) from error
        return text

    def strings(self, key: str) -> list[str]:
        """A list of text, empty when the config leaves it out."""
        value = self._values.get(key, [])
        if not isinstance(value, list) or not all(isinstance(each, str) for each in value):
            raise ConfigError(f"{self._name}.{key} must be a list of strings")
        return value

    def entries(self, key: str) -> list[dict[str, Any]]:
        """A list of objects, empty when the config leaves it out."""
        value = self._values.get(key, [])
        if not isinstance(value, list) or not all(isinstance(each, dict) for each in value):
            raise ConfigError(f"{self._name}.{key} must be a list of objects")
        return value

    def each(self, key: str, read: Callable[[Section], T]) -> list[T]:
        """What `read` makes of each object in a list.

        One it raises ConfigError for is left out with a warning, so that a typo in one
        entry does not switch off the others.
        """
        made = [
            _read_or_warn(read, Section(f"{self._name}.{key}[{place}]", entry))
            for place, entry in enumerate(self.entries(key))
        ]
        return [each for each in made if each is not None]


def _read_or_warn(read: Callable[[Section], T], entry: Section) -> T | None:
    try:
        return read(entry)
    except ConfigError as error:
        warn(f"config {config_path()}: {error}; the guard is leaving that entry out")
        return None


class Config:
    """guardrails.json."""

    def __init__(self, values: object) -> None:
        if not isinstance(values, dict):
            raise ConfigError("the config must be a JSON object")
        self._values = values

    def section(self, name: str) -> Section:
        """A named section, empty when the config leaves it out."""
        value = self._values.get(name, {})
        if not isinstance(value, dict):
            raise ConfigError(f"{name} must be an object")
        return Section(name, value)

    def entries(self, key: str) -> list[dict[str, Any]]:
        """A list of objects at the top level of the config."""
        return Section("the config", self._values).entries(key)


def load_config(path: str | None = None) -> Config:
    """The project's config. Raises ConfigError with the reason it cannot be read."""
    try:
        with open(path or config_path(), encoding="utf-8") as handle:
            return Config(json.load(handle))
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
