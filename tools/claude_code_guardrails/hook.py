"""How a guard runs: read the tool call, judge it, log the verdict, set the exit code.

Claude Code reads exit 2 as a refusal and every other exit as a yes, and it does
not wait for a hook past its timeout. So a guard that crashes, cannot read the
call or runs out of time has checked nothing, and refuses.
"""

from __future__ import annotations

import json
import os
import signal
import sys
import time
from collections.abc import Callable
from typing import NamedTuple, NoReturn

from .config import DENY, Config, ConfigError, config_path, load_config, program_name, warn
from .state import append_row

# One allowed call in this many is logged unless the config says otherwise: at a few
# hundred tool calls a day that shows each guard's traffic within a day or two, and
# the log stays small. 0 turns the sample off.
SAMPLE_ALLOW_EVERY = 10
# Under the 10 seconds the README's wiring gives a hook.
TIME_LIMIT_SECONDS = 8
LONGEST_SUBJECT = 300


class Call(NamedTuple):
    """The tool call a guard is asked about."""

    tool: str
    inputs: dict[str, object]
    cwd: str
    session: str

    def text(self, key: str) -> str:
        """An input of the call that is text, or "" when it is missing or something else."""
        value = self.inputs.get(key)
        return value if isinstance(value, str) else ""

    @property
    def path(self) -> str:
        """The file a write names, absolute and with its links left as they are."""
        named = self.text("file_path") or self.text("notebook_path")
        return os.path.abspath(os.path.join(self.cwd, os.path.expanduser(named))) if named else ""


class Refusal(NamedTuple):
    """Why a guard says no: a rule id for the log, and the text the agent reads."""

    rule: str
    message: str


Guard = Callable[[Call, Config], "Refusal | None"]


class OutOfTimeError(Exception):
    """The time limit passed. Not an OSError: code that looks for files takes those as answers."""


def run_guard(job: str, guard: Guard) -> int:
    """Runs a guard on the call waiting on stdin and returns the exit code."""
    call, config = Call("", {}, "", ""), None
    signal.signal(signal.SIGALRM, _out_of_time)
    signal.alarm(TIME_LIMIT_SECONDS)
    try:
        call = read_call(sys.stdin.buffer.read())
        config = load_config()
        refusal = guard(call, config)
    except ConfigError as error:
        warn(f"config {config_path()}: {error}; the guard is letting this call through")
        refusal = None
    except Exception as error:
        reason = f"{type(error).__name__}: {' '.join(str(error).split())}"
        refusal = Refusal(
            "guard-error",
            f"{program_name()}: {job} hit an internal error and refused the call ({reason})",
        )
    signal.alarm(0)
    if refusal:
        _log(job, call, "deny", refusal.rule)
        sys.stderr.write(refusal.message + "\n")
        return DENY
    if _sampled(config):
        _log(job, call, "allow", None)
    return 0


def _out_of_time(*_: object) -> NoReturn:
    raise OutOfTimeError(f"no verdict after {TIME_LIMIT_SECONDS} seconds")


def read_call(payload: bytes) -> Call:
    """The call in a hook payload. Raises ValueError when it holds none."""
    values = json.loads(payload.decode("utf-8", errors="replace").strip() or "{}")
    if not isinstance(values, dict):
        raise ValueError("the hook payload is not a JSON object")
    tool, inputs, cwd, session = (
        values.get(key) for key in ("tool_name", "tool_input", "cwd", "session_id")
    )
    return Call(
        tool if isinstance(tool, str) else "",
        inputs if isinstance(inputs, dict) else {},
        cwd if isinstance(cwd, str) and os.path.isabs(cwd) else "",
        session if isinstance(session, str) else "",
    )


def _sampled(config: Config | None) -> bool:
    try:
        section = (config or load_config()).section("decision_log")
        every = section.number("sample_allow_every", SAMPLE_ALLOW_EVERY)
    except ConfigError:
        every = SAMPLE_ALLOW_EVERY
    return every > 0 and int.from_bytes(os.urandom(4), "big") % every == 0


def _log(job: str, call: Call, decision: str, rule: str | None) -> None:
    """Adds a row to the decision log. A row that cannot be written costs one warning."""
    subject = call.text("command") or call.text("file_path") or call.text("notebook_path")
    row = {
        "ts": int(time.time()),
        "guard": job,
        "decision": decision,
        "rule": rule,
        "subject": " ".join(subject.split())[:LONGEST_SUBJECT],
    }
    try:
        append_row("decisions.jsonl", row)
    except OSError as error:
        warn(f"decision log not written: {error}")
