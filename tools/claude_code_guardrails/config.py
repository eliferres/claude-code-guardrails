"""Where the project and its config are, and what the config says."""

from __future__ import annotations

import json
import os
import sys
from typing import Any, NoReturn

PROJECT_VARIABLES = ("GUARDRAILS_PROJECT_DIR", "CLAUDE_PROJECT_DIR")
DENY = 2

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
        if not isinstance(value, (int, float)):
            raise ConfigError(f"{self._name}.{key} must be a number")
        return int(value)

    def strings(self, key: str) -> list[str]:
        """A list of text, empty when the config leaves it out."""
        value = self._values.get(key) or []
        if not isinstance(value, list) or not all(isinstance(each, str) for each in value):
            raise ConfigError(f"{self._name}.{key} must be a list of strings")
        return value

    def entries(self, key: str) -> list[dict[str, Any]]:
        """A list of objects, empty when the config leaves it out."""
        value = self._values.get(key) or []
        if not isinstance(value, list) or not all(isinstance(each, dict) for each in value):
            raise ConfigError(f"{self._name}.{key} must be a list of objects")
        return value


class Config:
    """guardrails.json."""

    def __init__(self, values: object) -> None:
        if not isinstance(values, dict):
            raise ConfigError("the config must be a JSON object")
        self._values = values

    def section(self, name: str) -> Section:
        """A named section, empty when the config leaves it out."""
        value = self._values.get(name) or {}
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
