"""The protected-file lock, and the command that mints its approval token."""

from __future__ import annotations

import os
import time
from typing import NamedTuple

from .config import Config, config_path, die, invocation, load_config_or_die, project_dir
from .hook import Call, Refusal
from .path_rules import folded, matched_pattern
from .state import append_row, replace_file, state_file

TOKEN_TTL_SECONDS = 1800


class Token(NamedTuple):
    """An approval: the files it covers, for one batch of work, until it expires."""

    batch: str
    expires: int
    files: tuple[str, ...]

    def covers(self, path: str) -> bool:
        """Whether it names the file, or a folder that holds it."""
        real = folded(os.path.realpath(path))
        named = map(folded, self.files)
        return any(real == each or (each.endswith("/") and real.startswith(each)) for each in named)


def _token_file() -> str:
    return state_file("lock-approval.token")


def read_token() -> Token | None:
    """The token on file, or None when there is none or it does not read as one."""
    try:
        with open(_token_file(), encoding="utf-8") as handle:
            head, marker, files = handle.read().partition("\nfiles:\n")
        fields = dict(line.split(": ", 1) for line in head.splitlines())
        expires = int(fields["expires"])
    except (OSError, ValueError, KeyError):
        return None
    listed = files.splitlines() if marker else []
    return Token(fields.get("batch", ""), expires, tuple(each for each in listed if each))


def guard(call: Call, config: Config) -> Refusal | None:
    """Refuses a write to a protected file that no live token names."""
    section = config.section("file_lock")
    pattern = (
        matched_pattern(call.path, section.strings("protected"), project_dir())
        if call.path
        else None
    )
    if pattern is None:
        return None
    head = (
        f"BLOCKED by file-lock-guard: {call.path} is protected "
        f"(it matches `{pattern}` in {config_path()}).\n"
    )
    mint = f'{invocation("lock-approve")} "<batch label>" "{call.path}"'
    token = read_token()
    if token is None:
        minutes = section.number("token_ttl_seconds", TOKEN_TTL_SECONDS) // 60
        return Refusal(
            "no-token",
            f"{head}  There is no approval token. Once a human has approved this change, "
            f"mint one:\n    {mint}\n"
            f"  A token names the files it covers and expires after {minutes} minutes.",
        )
    if time.time() >= token.expires:
        ago = int((time.time() - token.expires) // 60)
        return Refusal(
            "expired-token",
            f'{head}  The token for batch "{token.batch}" expired {ago} minutes ago. '
            f"Mint a fresh one:\n    {mint}",
        )
    if not token.covers(call.path):
        covered = "\n".join(f"    {each}" for each in token.files) or "    (nothing)"
        return Refusal(
            "token-does-not-cover",
            f'{head}  The open token for batch "{token.batch}" does not cover this file. '
            f"It covers:\n{covered}\n"
            "  Approval is per batch, so a live token from other work is not a yes for this\n"
            f"  one. Mint a token that names this file:\n    {mint}",
        )
    return None


def approve(argv: list[str]) -> int:
    """`lock-approve "<batch label>" <path>...`: mints the token, in place of any other."""
    if len(argv) < 2:
        die(
            f'usage: {invocation("lock-approve")} "<batch label>" <path> [more paths...]\n'
            "        a token must name every file it approves — no files, no token"
        )
    label = " ".join(argv[0].split())
    files = [_covered(path) for path in argv[1:]]
    ttl = load_config_or_die().section("file_lock").number("token_ttl_seconds", TOKEN_TTL_SECONDS)
    now = int(time.time())
    lines = [f"batch: {label}", f"expires: {now + ttl}", "files:", *files]
    replace_file(_token_file(), "\n".join(lines) + "\n")
    append_row("lock-approvals.jsonl", {"ts": now, "batch": label, "files": files})

    print(f'Approval token minted for batch "{label}" ({ttl // 60} minutes).')
    for each in files:
        print(f"  covers: {each}")
    return 0


def _covered(path: str) -> str:
    """The line a token lists a path on: the file a link leads to, a folder with its slash."""
    real = os.path.realpath(os.path.expanduser(path))
    if len(real.splitlines()) != 1:
        die(f"a token lists one path on each line, so it cannot name {real!r}")
    return os.path.join(real, "") if os.path.isdir(real) else real
