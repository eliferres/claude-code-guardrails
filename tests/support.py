"""What the Python tests share: a throwaway project that the guards take for their own."""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any, ClassVar, NamedTuple
from unittest import mock

from claude_code_guardrails.cli import main

KIT = Path(__file__).resolve().parent.parent
SHIPPED: dict[str, Any] = json.loads((KIT / "guardrails.json").read_text(encoding="utf-8"))
FILES = ("rules/team.md", "tools/a.sh", "notes/n.txt", "sub/deep/n.txt")


class Ran(NamedTuple):
    """What a job printed, and its exit code."""

    code: int
    out: str
    err: str


class ProjectCase(unittest.TestCase):
    """Each test gets a project with a few files, a home folder and a temp folder.

    Nothing of the environment the tests run in reaches the code but PATH.
    """

    config: ClassVar[dict[str, Any]] = {
        "file_lock": {"protected": ["guardrails.json", "tools/*", "rules/*.md"]},
        "decision_log": {"sample_allow_every": 0},
    }

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()
        self.project = self.base / "project"
        for name in FILES:
            self.write(name, f"{name} as it was\n")
        self.configure(self.config)
        for name in ("home", "temp"):
            (self.base / name).mkdir()
        environment = {
            "GUARDRAILS_PROJECT_DIR": str(self.project),
            "HOME": str(self.base / "home"),
            "PATH": os.environ["PATH"],
            "TMPDIR": str(self.base / "temp"),
        }
        patched = mock.patch.dict(os.environ, environment, clear=True)
        patched.start()
        self.addCleanup(patched.stop)

    def write(self, name: str, text: str) -> Path:
        path = self.project / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def configure(self, config: object) -> None:
        self.write("guardrails.json", json.dumps(config))

    def state(self, name: str) -> Path:
        return self.project / ".guardrails" / name

    def rows(self, name: str) -> list[dict[str, Any]]:
        """The rows of one of the logs the guards keep."""
        return [json.loads(line) for line in self.state(name).read_text("utf-8").splitlines()]

    def job(self, *argv: str, stdin: bytes = b"") -> Ran:
        """Runs a job of the command line in this process."""
        out, err = io.StringIO(), io.StringIO()
        given = mock.patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(stdin)))
        with given, redirect_stdout(out), redirect_stderr(err):
            try:
                main(list(argv))
            except SystemExit as done:
                return Ran(int(done.code or 0), out.getvalue(), err.getvalue())

    def hook(self, job: str, tool: str, session: str = "", **inputs: object) -> Ran:
        """Runs a guard on a tool call made in the project folder."""
        payload = {
            "tool_name": tool,
            "tool_input": inputs,
            "cwd": str(self.project),
            "session_id": session,
        }
        return self.job(job, stdin=json.dumps(payload).encode())
