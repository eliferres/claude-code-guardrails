"""Matching paths against the patterns of the config, and the temp folders."""

from __future__ import annotations

import fnmatch
import os
import sys
from collections.abc import Iterable

# macOS disks ignore case by default, so GUARDRAILS.JSON and guardrails.json name one
# file there. Folding case on every Mac also covers the rare volume that does not,
# where it can only refuse more, never less.
FOLD_CASE = sys.platform == "darwin"


def folded(path: str) -> str:
    """A path in the form that every spelling of it shares."""
    return path.lower() if FOLD_CASE else path


def path_matches(name: str, pattern: str) -> bool:
    """Whether a name fits a glob, in which `*` crosses `/`."""
    return fnmatch.fnmatchcase(folded(name), folded(pattern))


def is_pattern(text: str) -> bool:
    """Whether a path in the config holds a wildcard, and so names more than one file."""
    return any(char in text for char in "*?[")


def matched_pattern(path: str, patterns: Iterable[str], root: str) -> str | None:
    """The first pattern that covers a file, absolute or relative to the project.

    A link has two names, its own and that of the file it leads to, and a write
    through either one changes the same file, so each counts. A link that is itself
    named in the config covers the file it leads to.
    """
    names = _names(path, root)
    for pattern in patterns:
        absolute = os.path.join(root, os.path.expanduser(pattern))
        for name in names:
            if path_matches(name, absolute) or path_matches(os.path.relpath(name, root), pattern):
                return pattern
        if not is_pattern(pattern) and path_matches(names[0], os.path.realpath(absolute)):
            return pattern
    return None


def _names(path: str, root: str) -> list[str]:
    """The path with every link followed, then as it was written below the project.

    One pass from the top: realpath on each parent folder would look every one of them
    up again, which a deep path makes slow.
    """
    real, written = os.sep, ""
    for part in path.split(os.sep):
        if part == "..":  # above what the last link led to, not above the link
            real = os.path.dirname(real)
            written = real if real.startswith(root + os.sep) else ""
        elif part not in ("", "."):
            real = os.path.join(real, part)
            written = os.path.join(written, part) if written else ""
        if os.path.islink(real):
            real = os.path.realpath(real)
        if real == root:
            written = root
    return [real, written] if written not in ("", real) else [real]


def temp_folder() -> str:
    """Where mktemp makes its files."""
    return os.environ.get("TMPDIR") or "/tmp"


def temp_roots() -> set[str]:
    """The folders that hold only temporary files."""
    return {os.path.realpath(root) for root in (temp_folder(), "/tmp", "/var/tmp")}


def in_temp(path: str) -> bool:
    """Whether a path, with every link followed, lies inside a temp folder."""
    real = os.path.realpath(path)
    return any(real.startswith(root + os.sep) for root in temp_roots())
