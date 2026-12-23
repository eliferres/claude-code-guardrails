"""Write claims across sessions: the guard, the release and the takeover."""

from __future__ import annotations

import hashlib
import os
import sys
import time
from typing import NamedTuple

from .config import Config, die, invocation, load_config_or_die, project_dir
from .hook import Call, Refusal, read_call
from .path_rules import folded, matched_pattern
from .state import append_row, exclusive, replace_file, state_file

CLAIM_TTL_SECONDS = 1800
TAKEOVER_TTL_SECONDS = 600

# A row is one line of three fields, so what would break one is written as an escape.
_ESCAPES = str.maketrans({"\t": "\\t", "\n": "\\n", "\r": "\\r"})


class Claim(NamedTuple):
    """A session's hold on a file: `path` is where every link to it leads."""

    since: float
    session: str
    path: str

    @property
    def minutes(self) -> int:
        """How long ago it was made."""
        return int((time.time() - self.since) // 60)

    def holds(self, path: str) -> bool:
        """Whether it is on this file."""
        return folded(self.path) == folded(path)


def _claims_file() -> str:
    return state_file("claims.tsv")


def _read_claims(config: Config) -> list[Claim]:
    """The claims still live. A row that does not read as one is dropped."""
    oldest = time.time() - config.section("claims").number("ttl_seconds", CLAIM_TTL_SECONDS)
    claims = []
    try:
        with open(_claims_file(), encoding="utf-8") as handle:
            rows = handle.read().split("\n")
    except OSError:
        return []
    for row in rows:
        try:
            since, session, path = row.split("\t")
            claim = Claim(float(since), session, path)
        except ValueError:
            continue
        if claim.since > oldest:
            claims.append(claim)
    return claims


def _write_claims(claims: list[Claim]) -> None:
    rows = [f"{int(claim.since)}\t{claim.session}\t{claim.path}\n" for claim in claims]
    replace_file(_claims_file(), "".join(rows))


def _claimed_path(path: str) -> str:
    return os.path.realpath(os.path.expanduser(path)).translate(_ESCAPES)


def _marker(path: str) -> str:
    """The file that lists the sessions a takeover of this path displaced."""
    name = folded(path).encode("utf-8", "replace")
    return state_file("takeover-" + hashlib.sha1(name).hexdigest()[:16])


def _displaced(path: str, config: Config) -> list[str]:
    """The sessions a recent takeover keeps away from a file."""
    ttl = config.section("claims").number("takeover_ttl_seconds", TAKEOVER_TTL_SECONDS)
    try:
        if time.time() - os.path.getmtime(_marker(path)) >= ttl:
            return []
        with open(_marker(path), encoding="utf-8") as handle:
            return handle.read().splitlines()
    except OSError:
        return []


def _takes_claims(path: str, config: Config) -> bool:
    """Whether a file can be claimed: it is inside the project and not exempt."""
    root, exempt = project_dir(), config.section("claims").strings("exempt")
    inside = bool(path) and folded(_claimed_path(path)).startswith(folded(root + os.sep))
    return inside and not matched_pattern(path, exempt, root)


def _this_session(call: Call) -> str:
    name = os.environ.get("GUARDRAILS_SESSION_ID") or call.session or "unknown"
    return name.translate(_ESCAPES)


def guard(call: Call, config: Config) -> Refusal | None:
    """Refuses a file another live session holds, and claims it for this one otherwise."""
    if not _takes_claims(call.path, config):
        return None
    path = _claimed_path(call.path)
    mine = _this_session(call)
    with exclusive("claims"):
        claims = _read_claims(config)
        others = [claim for claim in claims if claim.holds(path) and claim.session != mine]
        if others:
            return _held(others[-1], mine)
        if mine in _displaced(path, config):
            return _taken_over(path, mine)
        kept = [claim for claim in claims if not claim.holds(path)]
        _write_claims([*kept, Claim(time.time(), mine, path)])
    return None


def _held(claim: Claim, mine: str) -> Refusal:
    return Refusal(
        "claimed-by-another-session",
        f"BLOCKED by claims-guard: another session is already writing {claim.path}.\n"
        f"  holder: {claim.session} (claimed {claim.minutes} minutes ago)\n"
        "  Two sessions editing one file means the second write silently eats the first.\n"
        "  If that session is finished, release the claim:\n"
        f'    {invocation("claims-clear")} --session "{claim.session}" "{claim.path}"\n'
        "  If your work outranks theirs, take it over — logged, and what they were holding\n"
        "  is written to the takeover ledger so it can be picked up rather than lost:\n"
        f'    {invocation("claims-takeover")} --session "{mine}" "{claim.path}" "<why yours wins>"',
    )


def _taken_over(path: str, mine: str) -> Refusal:
    return Refusal(
        "claim-taken-over",
        f"BLOCKED by claims-guard: another session took over {path}, which this session\n"
        "  was holding. The reason is the last entry for it in .guardrails/takeover-ledger.jsonl.\n"
        "  What this session had pending there is now that session's to carry. To take the\n"
        "  file back, say why in the same ledger:\n"
        f'    {invocation("claims-takeover")} --session "{mine}" "{path}" "<why yours wins>"',
    )


def clear(argv: list[str]) -> int:
    """`claims-clear [--session <id>] [path...]`: releases a session's claims."""
    session, named = _session_and_rest(argv)
    if not session and not sys.stdin.isatty():
        session = _ending_session().translate(_ESCAPES)
    if not session:
        die(
            f"usage: {invocation('claims-clear')} [--session <id>] [path...]\n"
            "        with no --session, the id comes from GUARDRAILS_SESSION_ID or a hook payload"
        )
    config = load_config_or_die()
    paths = [_claimed_path(name) for name in named]
    with exclusive("claims"):
        claims = _read_claims(config)
        kept = [
            claim
            for claim in claims
            if claim.session != session or (paths and not any(map(claim.holds, paths)))
        ]
        _write_claims(kept)
    print(f"Released {len(claims) - len(kept)} claim(s) held by {session}.")
    return 0


def _session_and_rest(argv: list[str]) -> tuple[str, list[str]]:
    """The session that --session or the environment names, and the other arguments."""
    session, rest = os.environ.get("GUARDRAILS_SESSION_ID") or "", []
    words = iter(argv)
    for word in words:
        if word == "--session":
            session = next(words, "")
        else:
            rest.append(word)
    return session.translate(_ESCAPES), rest


def _ending_session() -> str:
    """Wired to SessionEnd, the session to clear is the one in the hook payload."""
    try:
        return read_call(sys.stdin.buffer.read()).session
    except ValueError:
        return ""


def _end_claims(path: str, taker: str, config: Config) -> Claim | None:
    """Ends every other session's claim on a file, and gives the newest of them.

    A session that an earlier takeover displaced stays displaced, unless it is the taker.
    """
    with exclusive("claims"):
        claims = _read_claims(config)
        ended = [each for each in claims if each.holds(path) and each.session != taker]
        _write_claims([claim for claim in claims if claim not in ended])
        kept_off = {*_displaced(path, config), *(claim.session for claim in ended)} - {taker}
        replace_file(_marker(path), "".join(f"{session}\n" for session in sorted(kept_off)))
    return ended[-1] if ended else None


def take_over(argv: list[str]) -> int:
    """`claims-takeover [--session <id>] <path> "<reason>"`: ends the others' claims on a file."""
    taker, words = _session_and_rest(argv)
    if len(words) < 2:
        die(
            f'usage: {invocation("claims-takeover")} [--session <id>] <path> "<one-line reason>"\n'
            "        the reason is the ledger entry a human reads later"
        )
    path, reason = _claimed_path(words[0]), words[1]
    config = load_config_or_die()
    ttl = config.section("claims").number("takeover_ttl_seconds", TAKEOVER_TTL_SECONDS)
    displaced = _end_claims(path, taker, config)
    append_row(
        "takeover-ledger.jsonl",
        {
            "ts": int(time.time()),
            "file": path,
            "reason": reason,
            "taken_by": taker or "cli",
            "displaced_session": displaced.session if displaced else None,
            "displaced_claim_age_seconds": int(time.time() - displaced.since)
            if displaced
            else None,
        },
    )
    print(f"Takeover granted for {ttl // 60} minutes, this file only: {path}")
    print(
        "Ledgered in .guardrails/takeover-ledger.jsonl — displaced session: "
        f"{displaced.session if displaced else 'none'}"
    )
    print("Whatever that session had pending is now yours to carry, not to drop.")
    return 0
