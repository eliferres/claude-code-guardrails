from __future__ import annotations

import json
import os
from typing import Any
from unittest import mock

from tests.support import ProjectCase

REFUSES = "echo refused\nexit 2\n"
PASSES = "exit 0\n"
RED = '[ "$(bash "$GUARD")" = refused ]\n'


class LivenessTest(ProjectCase):
    def setUp(self) -> None:
        super().setUp()
        patched = mock.patch(
            "claude_code_guardrails.liveness.kit_root", return_value=str(self.project)
        )
        patched.start()
        self.addCleanup(patched.stop)
        self.write("tests/noop-guard.sh", PASSES)
        self.write("tests/red/a.sh", RED)
        self.guard("a-guard.sh", REFUSES)
        self.manifest({"id": "a", "script": "tools/a-guard.sh", "red_tests": ["tests/red/a.sh"]})

    def guard(self, name: str, text: str) -> None:
        self.write(f"tools/{name}", text).chmod(0o755)

    def manifest(self, *guards: dict[str, Any]) -> None:
        self.configure({"guards": guards})

    def assert_fails(self, *problems: str) -> None:
        ran = self.job("liveness")
        self.assertEqual(ran.code, 1)
        self.assertIn(f"LIVENESS: FAIL ({len(problems)} problem(s))", ran.out)
        for problem in problems:
            self.assertIn(f"  - {problem}", ran.out)

    def test_a_guard_that_refuses_its_red_case_passes(self) -> None:
        ran = self.job("liveness")
        self.assertEqual((ran.code, ran.err), (0, ""))
        self.assertIn("LIVENESS: PASS — 1 guard(s)", ran.out)
        self.assertNotIn("red tests/red/a.sh", ran.out)
        self.assertIn("  red tests/red/a.sh\n", self.job("liveness", "--verbose").out)

    def test_a_guard_gone_quiet_fails(self) -> None:
        self.guard("a-guard.sh", PASSES)
        self.assert_fails("a: red case tests/red/a.sh did NOT block")

    def test_a_red_case_that_passes_without_the_guard_fails(self) -> None:
        self.write("tests/red/a.sh", "exit 0\n")
        self.assert_fails("a: red case tests/red/a.sh passes with the guard stubbed out")

    def test_a_red_case_that_hangs_fails(self) -> None:
        self.write("tests/red/a.sh", "sleep 20\n")
        with mock.patch("claude_code_guardrails.liveness.RED_TEST_SECONDS", 0.2):
            self.assert_fails("a: red case tests/red/a.sh did NOT block")

    def test_a_red_case_does_not_see_the_callers_project(self) -> None:
        os.environ["GUARDRAILS_STATE_DIR"] = "/elsewhere"
        self.write("tests/red/a.sh", f'[ -z "${{GUARDRAILS_STATE_DIR-}}" ] && {RED}')
        self.assertEqual(self.job("liveness").code, 0)

    def test_every_gap_in_the_manifest_is_a_problem(self) -> None:
        self.guard("b-guard.sh", REFUSES)
        self.write("tools/plain-guard.sh", REFUSES)
        self.manifest(
            {"id": "a", "script": "tools/a-guard.sh"},
            {"id": "gone", "script": "tools/gone-guard.sh", "red_tests": ["tests/red/a.sh"]},
            {"id": "plain", "script": "tools/plain-guard.sh", "red_tests": ["tests/red/a.sh"]},
            {"id": "none", "red_tests": ["tests/red/a.sh"]},
            {"script": "tools/a-guard.sh", "red_tests": ["tests/red/gone.sh"]},
        )
        self.assert_fails(
            "b-guard.sh is installed but missing from the manifest",
            "a: no red test",
            "gone: tools/gone-guard.sh is missing or not executable",
            "plain: tools/plain-guard.sh is missing or not executable",
            "none: its script is missing or not executable",
            "?: red test tests/red/gone.sh is missing",
        )

    def test_a_manifest_of_no_guards_proves_nothing(self) -> None:
        self.manifest()
        self.assert_fails(
            "guardrails.json lists no guards", "a-guard.sh is installed but missing from"
        )

    def test_a_manifest_that_cannot_be_read_says_why(self) -> None:
        wrong_kind = json.dumps({"guards": [{"red_tests": ["tests/red/a.sh", 5]}]})
        for text, reason in (("{", "Expecting"), (wrong_kind, "guards.red_tests must be a list")):
            self.write("guardrails.json", text)
            ran = self.job("liveness")
            self.assertEqual(ran.code, 1)
            self.assertIn(
                f"LIVENESS: cannot read {self.project}/guardrails.json ({reason}", ran.out
            )

    def test_outside_a_kit_it_says_what_is_missing(self) -> None:
        (self.project / "tests/noop-guard.sh").unlink()
        (self.project / "guardrails.json").unlink()
        ran = self.job("liveness")
        self.assertEqual((ran.code, ran.out), (2, ""))
        self.assertIn("has no guardrails.json, tests/noop-guard.sh; run it inside", ran.err)
