"""Liveness: prove every guard in the manifest still goes red."""

from __future__ import annotations

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from typing import NamedTuple

from .config import DENY, ConfigError, Section, kit_root, load_config, program_name

RED_TEST_SECONDS = 60
AT_ONCE = 4


class Entry(NamedTuple):
    """A guard in the manifest: its script, and the cases that must make it refuse."""

    id: str
    script: str
    red_tests: tuple[str, ...]


class _Report(NamedTuple):
    """What checking one guard found: lines to print, and problems."""

    lines: list[str]
    problems: list[str]


def liveness(argv: list[str]) -> int:
    """Runs every red case against its guard.

    It checks the kit it ships in and no other, so CI cannot be pointed at a friendlier copy.
    """
    kit = kit_root()
    needed = ("guardrails.json", "tools", os.path.join("tests", "noop-guard.sh"))
    missing = [name for name in needed if not os.path.exists(os.path.join(kit, name))]
    if missing:
        sys.stderr.write(
            f"{program_name()}: {kit} has no {', '.join(missing)}; run it inside a kit checkout\n"
        )
        return DENY
    manifest_path = os.path.join(kit, "guardrails.json")
    try:
        manifest = _manifest(manifest_path)
    except ConfigError as error:
        print(f"LIVENESS: cannot read {manifest_path} ({error})")
        return 1
    problems = _unlisted(kit, manifest)
    if not manifest:
        problems.insert(0, "guardrails.json lists no guards — nothing is being proved")
    with ThreadPoolExecutor(AT_ONCE) as pool:
        reports = [_check(kit, entry, "--verbose" in argv, pool) for entry in manifest]
    for report in reports:
        for line in report.lines:
            print(line)
        problems += report.problems
    return _verdict(problems, len(manifest))


def _manifest(path: str) -> list[Entry]:
    """The guards the config lists. Raises ConfigError: a list with a mistake proves nothing."""
    return [
        Entry(
            str(each.get("id", "?")),
            str(each.get("script", "")),
            tuple(Section("guards", each, strict=True).strings("red_tests")),
        )
        for each in load_config(path, strict=True).entries("guards")
    ]


def _unlisted(kit: str, manifest: list[Entry]) -> list[str]:
    """An installed *-guard.sh the manifest does not list is one liveness never runs."""
    listed = {entry.script for entry in manifest}
    return [
        f"{name} is installed but missing from the manifest"
        " — an unlisted guard is one nobody is testing"
        for name in sorted(os.listdir(os.path.join(kit, "tools")))
        if name.endswith("-guard.sh") and f"tools/{name}" not in listed
    ]


def _check(kit: str, entry: Entry, verbose: bool, pool: ThreadPoolExecutor) -> _Report:
    if not entry.script or not os.access(os.path.join(kit, entry.script), os.X_OK):
        script = entry.script or "its script"
        return _Report([], [f"{entry.id}: {script} is missing or not executable"])
    if not entry.red_tests:
        untested = "a guard nobody proves can still block is a guard nobody can trust"
        return _Report([], [f"{entry.id}: no red test — {untested}"])
    problems = list(pool.map(lambda test: _red_test_problem(kit, entry, test), entry.red_tests))
    shown = [
        f"  red {test}"
        for test, problem in zip(entry.red_tests, problems)
        if verbose and not problem
    ]
    return _Report(
        [*shown, f"{entry.id:<18} {len(entry.red_tests)} red case(s)"],
        [f"{entry.id}: {problem}" for problem in problems if problem],
    )


def _red_test_problem(kit: str, entry: Entry, test: str) -> str:
    """Runs a red case against its guard and against a stub that never refuses.

    Passing with the guard and failing with the stub is what shows that the guard
    did the refusing.
    """
    path = os.path.join(kit, test)
    if not os.path.isfile(path):
        return f"red test {test} is missing"
    if not _passes(path, os.path.join(kit, entry.script)):
        return f"red case {test} did NOT block — the guard has gone quiet"
    if _passes(path, os.path.join(kit, "tests", "noop-guard.sh")):
        return f"red case {test} passes with the guard stubbed out — it proves nothing"
    return ""


def _passes(test: str, guard: str) -> bool:
    """Runs a red case with its guard in $GUARD.

    An inherited GUARDRAILS_* variable would leak the caller's project into it.
    """
    kept = {name: value for name, value in os.environ.items() if not name.startswith("GUARDRAILS_")}
    try:
        result = subprocess.run(
            ["bash", test],
            env={**kept, "GUARD": guard},
            timeout=RED_TEST_SECONDS,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return False
    return result.returncode == 0


def _verdict(problems: list[str], guards: int) -> int:
    if problems:
        print(f"\nLIVENESS: FAIL ({len(problems)} problem(s))")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    print(f"\nLIVENESS: PASS — {guards} guard(s), every one still goes red on demand.")
    return 0
