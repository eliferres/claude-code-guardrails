"""From a job name to the code that does it."""

from __future__ import annotations

import sys
from importlib import import_module
from types import ModuleType
from typing import NoReturn

from .config import die, program_name
from .hook import run_guard
from .version import __version__

# Each job imports only its own module: a hook runs on every tool call, and what it
# does not load it does not wait for.
_GUARDS = {
    "claims-guard": "claims",
    "command-guard": "command_guard",
    "file-lock": "lock",
    "syntax-guard": "syntax",
}
_COMMANDS = {
    "claims-clear": ("claims", "clear"),
    "claims-takeover": ("claims", "take_over"),
    "liveness": ("liveness", "liveness"),
    "lock-approve": ("lock", "approve"),
    "secret-scan": ("secret_scan", "secret_scan"),
}


def main(argv: list[str] | None = None) -> NoReturn:
    """Runs the job the first argument names and exits with its code."""
    job, *args = (sys.argv[1:] if argv is None else argv) or [""]
    if job == "--version":
        print(f"claude-code-guardrails {__version__}")
        sys.exit(0)
    if job in _GUARDS:
        sys.exit(run_guard(job, _load(_GUARDS[job]).guard))
    if job in _COMMANDS:
        module, function = _COMMANDS[job]
        sys.exit(getattr(_load(module), function)(args))
    die(f"usage: {program_name()} <{'|'.join(sorted([*_GUARDS, *_COMMANDS]))}> [args]")


def _load(module: str) -> ModuleType:
    return import_module(f".{module}", __package__)
