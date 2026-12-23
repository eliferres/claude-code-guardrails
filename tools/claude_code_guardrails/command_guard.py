"""The command guard: the configured rules, the temp allowance, and shell writes."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import NamedTuple

from .config import Config, Section, config_path, project_dir
from .hook import Call, Refusal
from .shell_folders import placed_commands
from .shell_parse import parse
from .shell_text import rule_texts
from .shell_tree import Script
from .shell_words import UnreadableError
from .shell_write import WRITERS, Hit, deletes_only_temp, protected_write

LONGEST_SHOWN = 1000

# The command names a rule's pattern opens with: \brm\s+..., \b(curl|wget)\b...
_OPENING_NAMES = re.compile(r"(?:\\b)?\(?((?:[\w.-]+\|)*[\w.-]+)\)?(?:\\b|\\s)")
# A brace list or range the shell would expand: not quoted, escaped or ${...}.
_QUOTED = re.compile(r"'[^']*'|\"(?:\\.|[^\"\\])*\"")
_BRACE_LIST = re.compile(r"(?<![\\$])\{[^{}\s]*(?:,|\.\.)[^{}\s]*\}")


class Rule(NamedTuple):
    """One entry of command_guard.rules."""

    id: str
    pattern: str
    blocks: str
    instead: str
    commands: frozenset[str]  # the commands it covers; empty when that cannot be told
    allow_in_temp: bool

    @classmethod
    def read(cls, entry: Section) -> Rule:
        """A rule as the config writes it, its commands taken from its pattern if need be."""
        pattern, named = entry.pattern("pattern"), entry.strings("commands")
        if not named:
            opening = _OPENING_NAMES.match(pattern)
            named = opening.group(1).split("|") if opening else []
        return cls(
            entry.text("id"),
            pattern,
            entry.text("blocks"),
            entry.text("instead"),
            frozenset(name.lower() for name in named),
            entry.flag("allow_in_temp"),
        )


class Allowed(NamedTuple):
    """One entry of command_guard.allowlist: a pattern for whole commands one rule lets pass."""

    rule: str
    command: str

    @classmethod
    def read(cls, entry: Section) -> Allowed:
        """An entry as the config writes it."""
        return cls(entry.text("rule"), entry.pattern("command"))


class _Reading:
    """A command read as far as it can be: its tree, and why there is none if so."""

    def __init__(self, command: str, folder: str) -> None:
        self.command = command
        self.flat = " ".join(command.split())
        self.folder = folder or None
        self.script: Script = ()
        self.problem = ""
        try:
            self.script = parse(command)
        except UnreadableError as error:
            self.problem = str(error)

    @property
    def shown(self) -> str:
        """The command as a refusal shows it."""
        return self.flat if len(self.flat) <= LONGEST_SHOWN else self.flat[:LONGEST_SHOWN] + "…"


def guard(call: Call, config: Config) -> Refusal | None:
    """Refuses a command a rule matches, or one that writes a protected file."""
    command = call.text("command")
    if not command.strip():
        return None
    reading = _Reading(command, call.cwd)
    section = config.section("command_guard")
    rules, allowlist = section.each("rules", Rule.read), section.each("allowlist", Allowed.read)
    return _broken_rule(reading, rules, allowlist) or _shell_write(
        reading, config.section("file_lock").strings("protected")
    )


def _broken_rule(reading: _Reading, rules: list[Rule], allowlist: list[Allowed]) -> Refusal | None:
    ruled = frozenset(name for rule in rules for name in rule.commands)
    texts_for = {  # a rule for any command also reads what the others leave out
        named: _rule_texts(reading, ruled if named else None)
        for named in {bool(rule.commands) for rule in rules}
    }
    for rule in rules:
        texts = texts_for[bool(rule.commands)]
        blocks = rule.blocks
        if not any(re.search(rule.pattern, text) for text in texts or [reading.flat]):
            if texts or (rule.commands and not _may_run(reading.command, rule.commands)):
                continue
            blocks = (
                "a command the guard cannot read safely, naming a command this rule covers: "
                + blocks
            )
        if _is_allowed(rule, reading, allowlist):
            continue
        return Refusal(
            rule.id,
            f"BLOCKED by command-guard [{rule.id}]: {blocks}\n"
            f"  command: {reading.shown}\n"
            f"  instead: {rule.instead}\n"
            f"  If this exact command is genuinely safe here, allowlist it in {config_path()}"
            " under\n"
            f'  command_guard.allowlist: {{"rule": "{rule.id}", "command": "^...$", '
            '"why": "..."}.\n'
            "  The pattern must match the whole command, so an allowlist entry frees one\n"
            "  command, never a shape.",
        )
    return None


def _may_run(command: str, names: Iterable[str]) -> bool:
    """Whether text that could not be read may run one of these commands.

    A brace list may spell any name ({r,}m is rm), so one counts as naming them all.
    """
    if _BRACE_LIST.search(_QUOTED.sub("", command)):
        return True
    named = "|".join(map(re.escape, names))
    return bool(re.search(rf"(?i)\b(?:{named})\b", re.sub(r"[\\'\"]", "", command)))


def _rule_texts(reading: _Reading, ruled: frozenset[str] | None) -> list[str]:
    """What the patterns are matched against; nothing for a command that cannot be read."""
    try:
        return [] if reading.problem else rule_texts(reading.script, ruled)
    except UnreadableError:
        return []


def _is_allowed(rule: Rule, reading: _Reading, allowlist: list[Allowed]) -> bool:
    for entry in allowlist:
        if entry.rule == rule.id and re.fullmatch(entry.command, reading.flat):
            return True
    if not rule.allow_in_temp or reading.problem:
        return False
    try:
        return deletes_only_temp(placed_commands(reading.script, reading.folder))
    except UnreadableError:
        return False


def _shell_write(reading: _Reading, protected: list[str]) -> Refusal | None:
    if not protected:
        return None
    try:
        if reading.problem:
            raise UnreadableError(reading.problem)
        placed = placed_commands(reading.script, reading.folder)
        hit = protected_write(placed, protected, project_dir())
    except UnreadableError as error:  # which is not harmless: it may still write
        could_write = ">" in reading.command or _may_run(reading.command, WRITERS)
        return _unreadable_write(reading, error) if could_write else None
    return _refused_write(reading, hit) if hit else None


def _unreadable_write(reading: _Reading, error: UnreadableError) -> Refusal:
    return Refusal(
        "shell-write-protected",
        "BLOCKED by command-guard [shell-write-protected]: this command could write a\n"
        f"  file and cannot be read safely ({error}), so the guard cannot tell whether it\n"
        "  touches a protected one.\n"
        f"  command: {reading.shown}\n"
        "  instead: fix the quoting, or make the change with the Write or Edit tool.",
    )


def _refused_write(reading: _Reading, hit: Hit) -> Refusal:
    what = f"{hit.path}, a protected file"
    if hit.lost:
        what = (
            f"{hit.path} in a folder the guard lost track of (after source, or a cd it\n"
            "  cannot read), where it could be a protected file"
        )
    instead = (
        "make the change with the Write or Edit tool, where the file lock asks\n"
        "  for an approval token; a shell write would go around that check."
    )
    if hit.removes:
        instead = (
            "leave it where it is, and ask the person you work for to move or delete it;\n"
            "  no approval token covers that."
        )
    return Refusal(
        "shell-write-protected",
        "BLOCKED by command-guard [shell-write-protected]: this command "
        f"{'moves or deletes' if hit.removes else 'writes'} {what}\n"
        f"  (it matches `{hit.pattern}` in {config_path()}).\n"
        f"  command: {reading.shown}\n"
        f"  instead: {instead}",
    )
