"""The files the guards keep between calls, in the project's .guardrails folder."""

from __future__ import annotations

import fcntl
import json
import os
from collections.abc import Iterator
from contextlib import contextmanager

from .config import state_dir


def state_file(name: str) -> str:
    """The path of a state file, its folder made if it is not there."""
    return os.path.join(state_dir(), name)


@contextmanager
def exclusive(name: str) -> Iterator[None]:
    """Holds a state file for one process, so that reading and rewriting it is one step."""
    with open(state_file(f"{name}.lock"), "a", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def replace_file(path: str, text: str) -> None:
    """Writes a file only its owner can read, whole or not at all."""
    temporary = f"{path}.tmp.{os.getpid()}"
    with open(
        os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8"
    ) as handle:
        handle.write(text)
    os.replace(temporary, path)


def append_row(name: str, row: dict[str, object]) -> None:
    """Adds one line to a log only its owner can read."""
    handle = os.open(state_file(name), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with open(handle, "a", encoding="utf-8") as log:
        os.fchmod(handle, 0o600)  # an older version may have made it readable to all
        log.write(json.dumps(row) + "\n")
