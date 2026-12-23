from __future__ import annotations

import io
import runpy
import sys
from contextlib import redirect_stdout
from unittest import mock

from claude_code_guardrails import __version__

from tests.support import KIT, ProjectCase


class CommandLineTest(ProjectCase):
    def test_the_version(self) -> None:
        ran = self.job("--version")
        self.assertEqual((ran.code, ran.out), (0, f"claude-code-guardrails {__version__}\n"))

    def test_an_unknown_job_lists_the_known_ones(self) -> None:
        for argv in ((), ("no-such-job",)):
            ran = self.job(*argv)
            self.assertEqual(ran.code, 2)
            self.assertIn("claims-clear|claims-guard|claims-takeover|command-guard|", ran.err)

    def test_it_runs_as_a_module_and_by_its_path(self) -> None:
        by_path = str(KIT / "tools/claude_code_guardrails/__main__.py")
        for run, target in (
            (runpy.run_module, "claude_code_guardrails"),
            (runpy.run_path, by_path),
        ):
            argv = mock.patch.object(sys, "argv", ["__main__.py", "--version"])
            path = mock.patch.object(sys, "path", list(sys.path))
            with argv, path, redirect_stdout(io.StringIO()) as said:
                self.assertRaises(SystemExit, run, target, run_name="__main__")
            self.assertIn(__version__, said.getvalue())
