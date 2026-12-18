"""The command guard: configured rules, the temp allowance, and shell writes."""

import os
import re
import sys
from typing import Any, Dict, List, Optional

from .config import config_path, guard_config
from .decisions import deny, hook_input
from .path_rules import deletes_only_temp
from .shell import normalized_command
from .shell_write import shell_write_check


def safe_temp_delete(command: str, cwd: Optional[str]) -> bool:
    try:
        return deletes_only_temp(command, cwd)
    except ValueError:
        return False


# The command names a rule's pattern opens with: \brm\s+..., \b(curl|wget)\b...
RULE_COMMANDS = re.compile(r"(?:\\b)?\(?((?:[\w.-]+\|)*[\w.-]+)\)?(?:\\b|\\s)")
# A brace list or range the shell would expand: not quoted, escaped or ${...}.
QUOTED = re.compile(r"'[^']*'|\"(?:\\.|[^\"\\])*\"")
BRACE_EXPRESSION = re.compile(r"(?<![\\$])\{[^{}\s]*(,|\.\.)[^{}\s]*\}")


def names_ruled_command(rule: Dict[str, Any], command: str) -> bool:
    """For a command the careful reading could not parse: does its raw text, with
    quotes and backslashes dropped, name a command the rule covers? A rule with
    an explicit `commands` list checks those names; otherwise the names are read
    from the start of its pattern. A rule with neither, or a brace expression the
    shell would expand ({r,}m is rm), counts as named, so an unreadable command
    is refused rather than passed."""
    if BRACE_EXPRESSION.search(QUOTED.sub("", command)):
        return True
    if rule.get("commands"):
        raw_names = rule["commands"]
    else:
        match = RULE_COMMANDS.match(rule["pattern"])
        if not match:
            return True
        raw_names = match.group(1).split("|")
    names = "|".join(re.escape(name) for name in raw_names)
    return bool(re.search(r"(?i)\b(%s)\b" % names, re.sub(r"[\\'\"]", "", command)))


PROSE_CHARS = set(" \t\n|;&<>()")


def strip_quoted_prose(normalized: str) -> str:
    """Replace multi-word or operator-bearing single-quoted shlex arguments with ''
    so explanatory text like `echo "chmod 0777 file"` does not trip command rules,
    while single-token quoted arguments like `git add '*'` and `git add ':/'` stay
    visible. Nested scripts (`sh -c`, `eval`) are already expanded unquoted after `;`."""
    out: List[str] = []
    i, n = 0, len(normalized)
    while i < n:
        if normalized[i] != "'":
            out.append(normalized[i])
            i += 1
            continue
        start = i
        body: List[str] = []
        while i < n:
            if normalized[i] == "'":
                end = normalized.find("'", i + 1)
                if end < 0:
                    out.append(normalized[start:])
                    return "".join(out)
                body.append(normalized[i + 1:end])
                i = end + 1
                if normalized.startswith('"\'"', i):
                    body.append("'")
                    i += 3
                    continue
                break
            break
        joined = "".join(body)
        if "$(" in joined or "`" in joined:
            out.append(normalized[start:i])
        else:
            out.append("''" if any(ch in PROSE_CHARS for ch in joined) else normalized[start:i])
    return "".join(out)


def command_guard() -> None:
    payload = hook_input()
    command = (payload.get("tool_input") or {}).get("command") or ""
    if not command.strip():
        sys.exit(0)
    flat = " ".join(command.split())
    cwd = payload.get("cwd")
    cwd = os.path.realpath(cwd) if isinstance(cwd, str) and os.path.isabs(cwd) else None
    config = guard_config("command_guard")
    allowlist = config.get("allowlist") or []
    # When normalized_command() parses the shell line, match rules only against its
    # executable commands (with quoted multi-word prose stripped); nested scripts
    # (`sh -c`, `eval`) are already expanded unquoted after `;`. Fall back to raw text
    # only when the command did not parse, so unparseable text still fails closed.
    normalized = normalized_command(command)
    spellings = [strip_quoted_prose(normalized)] if normalized is not None else [flat]

    for rule in config.get("rules") or []:
        blocks = rule["blocks"]
        if not any(re.search(rule["pattern"], text) for text in spellings):
            if normalized is not None or not names_ruled_command(rule, command):
                continue
            blocks = ("a command the guard cannot read safely, naming a command this rule covers: "
                      + blocks)
        if rule.get("allow_in_temp") and safe_temp_delete(command, cwd):
            continue
        if any(entry.get("rule") == rule["id"] and re.fullmatch(entry.get("command", r"(?!)"), flat)
               for entry in allowlist):
            continue
        deny(
            "BLOCKED by command-guard [%s]: %s\n"
            "  command: %s\n"
            "  instead: %s\n"
            "  If this exact command is genuinely safe here, allowlist it in %s under\n"
            "  command_guard.allowlist: {\"rule\": \"%s\", \"command\": \"^...$\", \"why\": \"...\"}.\n"
            "  The pattern must match the whole command, so an allowlist entry frees one\n"
            "  command, never a shape."
            % (rule["id"], blocks, flat, rule["instead"], config_path(), rule["id"]),
            rule["id"])
    shell_write_check(command, flat, cwd)
    sys.exit(0)
