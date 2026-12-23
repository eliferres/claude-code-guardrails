"""The demo receipt, checked against a real run.

usage: python3 tests/demo_transcript.py replay|picture|update

`replay` runs every command of demo/transcript.json in a throwaway copy of the
repository and compares output and exit code byte for byte. `picture` checks every
row of demo/terminal.svg back to that transcript, so the image cannot drift either.
`update` writes the transcript again from a real run.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from itertools import zip_longest
from pathlib import Path
from typing import NamedTuple, TypedDict

ROOT = Path(__file__).resolve().parent.parent
TRANSCRIPT = ROOT / "demo/transcript.json"
PICTURE = ROOT / "demo/terminal.svg"
PLACEHOLDER = "/path/to/checkout"
NOT_COPIED = (".git", "__pycache__", ".guardrails", "build", "dist", "*.egg-info", ".*_cache")
SVG = "{http://www.w3.org/2000/svg}"


class Entry(TypedDict):
    """A command of the walkthrough, what it printed and its exit code."""

    cmd: str
    out: str
    status: int


class Shown(NamedTuple):
    """The rows the picture gives one command, and those of its output."""

    command: list[str]
    output: list[str]


def recorded() -> list[Entry]:
    entries: list[Entry] = json.loads(TRANSCRIPT.read_text(encoding="utf-8"))
    return entries


def run_all(commands: list[str]) -> list[Entry]:
    """Runs the commands in order in one copy of the repository."""
    with tempfile.TemporaryDirectory(prefix="guardrails-demo.") as folder:
        copy = Path(folder) / "checkout"
        shutil.copytree(ROOT, copy, ignore=shutil.ignore_patterns(*NOT_COPIED))
        return [run(command, copy) for command in commands]


def run(command: str, copy: Path) -> Entry:
    done = subprocess.run(
        ["bash", "-c", command],
        cwd=copy,
        env={**os.environ, "GUARDRAILS_PROJECT_DIR": str(copy / "demo")},
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
    )
    # Only the copy's own path differs from one machine to the next. macOS resolves
    # /var to /private/var, so both spellings have to go, the longer one first.
    out = done.stdout.replace(str(copy.resolve()), PLACEHOLDER).replace(str(copy), PLACEHOLDER)
    return {"cmd": command, "out": out.rstrip("\n"), "status": done.returncode}


def replay() -> str:
    """What differs between the transcript and a run of its commands now, or nothing."""
    then = recorded()
    now = run_all([entry["cmd"] for entry in then])
    for number, (old, new) in enumerate(zip(then, now), 1):
        if old != new:
            return mismatch(number, new, old)
    return ""


def update() -> str:
    """Records the same commands again."""
    entries = run_all([entry["cmd"] for entry in recorded()])
    TRANSCRIPT.write_text(json.dumps(entries, indent=2) + "\n", encoding="utf-8")
    return ""


def shown_entries() -> list[Shown]:
    """The session in the picture. Its one text with a size of its own is the window's label."""
    entries: list[Shown] = []
    for element in ET.parse(PICTURE).getroot().findall(f"{SVG}text"):
        spans = element.findall(f"{SVG}tspan")
        if element.get("font-size"):
            continue
        if spans:  # the prompt, then the command
            entries.append(Shown([spans[-1].text or ""], []))
        elif element.get("class") == "cmd" and not entries[-1].output:
            entries[-1].command.append((element.text or "").lstrip())
        else:
            entries[-1].output.append(element.text or "")
    return entries


def picture() -> str:
    """What the picture shows that is not in the transcript, or nothing.

    It may stop after any command, but it shows each one whole and in order.
    """
    shown, entries = shown_entries(), recorded()
    if not 0 < len(shown) <= len(entries):
        return f"the picture shows {len(shown)} commands, the transcript has {len(entries)}"
    for number, (rows, entry) in enumerate(zip(shown, entries), 1):
        if any(not row.endswith(" \\") for row in rows.command[:-1]):
            return f"command {number} is wrapped with no backslash: {rows.command}"
        command = " ".join([*(row[:-2] for row in rows.command[:-1]), rows.command[-1]])
        if command != entry["cmd"]:
            return mismatch(number, command, entry["cmd"])
        lines = [line for line in entry["out"].splitlines() if line.strip()]
        for row, line in zip_longest(rows.output, lines, fillvalue=""):
            if row != line and not is_cut(row, line):
                return mismatch(number, row, line)
    return ""


def mismatch(number: int, found: object, wanted: object) -> str:
    where = f"command {number} of the transcript"
    return f"{where} is\n        {wanted!r}\n        and not\n        {found!r}"


def is_cut(row: str, line: str) -> bool:
    """Whether a row is the start of a line, with an ellipsis for the rest."""
    return row.endswith("…") and len(row) <= len(line) and line.startswith(row[:-1])


if __name__ == "__main__":
    jobs = {"replay": replay, "picture": picture, "update": update}
    problem = jobs[sys.argv[1]]() if sys.argv[1:] and sys.argv[1] in jobs else __doc__
    print(problem, end="\n" if problem else "")
    sys.exit(1 if problem else 0)
