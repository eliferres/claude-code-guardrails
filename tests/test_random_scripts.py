"""The guard against real shells: no script it lets through may change a protected file."""

from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from unittest import mock

from claude_code_guardrails.command_guard import guard
from claude_code_guardrails.config import Config
from claude_code_guardrails.hook import Call

from tests.random_scripts import PROTECTED, Scripts, changes_protected, make_tree

SEEDS = range(150)
CONFIG = Config({"command_guard": {"rules": []}, "file_lock": {"protected": PROTECTED}})
SHELLS = [["bash"], *([["zsh", "-f"]] if shutil.which("zsh") else [])]


class RandomScriptsTest(unittest.TestCase):
    def test_what_the_guard_lets_through_changes_no_protected_file(self) -> None:
        passed = 0
        for seed in SEEDS:
            script = Scripts(seed).script()
            with self.subTest(seed=seed, script=script), tempfile.TemporaryDirectory() as base:
                if self.refused(script, make_tree(base)):
                    continue
                passed += 1
                for shell in SHELLS:
                    self.assertFalse(changes_protected(shell, script, base), shell[0])
        # Refusing everything would pass the check above, and would be no use to anyone.
        self.assertGreater(passed, len(SEEDS) / 4)

    def refused(self, script: str, project: str) -> bool:
        environment = {"GUARDRAILS_PROJECT_DIR": project, "HOME": f"{project}/home"}
        with mock.patch.dict(os.environ, environment, clear=True):
            return guard(Call("Bash", {"command": script}, project, ""), CONFIG) is not None
