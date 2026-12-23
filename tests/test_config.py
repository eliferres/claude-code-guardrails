from __future__ import annotations

import io
import os
import shutil
import sys
from contextlib import redirect_stderr
from unittest import mock

from claude_code_guardrails import config
from claude_code_guardrails.config import Config, ConfigError, Section

from tests.support import KIT, ProjectCase


class SectionTest(ProjectCase):
    def test_a_value_left_out_has_a_default(self) -> None:
        section = Config({}).section("claims")
        self.assertEqual(section.number("ttl_seconds", 5), 5)
        self.assertEqual((section.strings("exempt"), section.entries("rules")), ([], []))
        self.assertFalse(section.flag("on"))

    def test_a_value_of_the_wrong_kind_is_named(self) -> None:
        values = {"a": "text", "b": [1], "c": True, "d": float("inf"), "e": None, "f": "("}
        section = Config({"claims": values}).section("claims")
        for key in ("a", "c", "d", "e"):
            with self.assertRaisesRegex(ConfigError, f"claims.{key} must be a number"):
                section.number(key, 1)
        with self.assertRaisesRegex(ConfigError, "claims.a must be true or false"):
            section.flag("a")
        with self.assertRaisesRegex(ConfigError, "claims.left_out must be a string"):
            section.text("left_out")
        with self.assertRaisesRegex(ConfigError, r"claims.f must be a regular expression \(miss"):
            section.pattern("f")
        for key in ("a", "b", "e"):
            with self.assertRaisesRegex(ConfigError, f"claims.{key} must be a list of strings"):
                section.strings(key)
            with self.assertRaisesRegex(ConfigError, f"claims.{key} must be a list of objects"):
                section.entries(key)

    def test_an_entry_that_cannot_be_read_is_left_out_alone(self) -> None:
        def name(entry: Section) -> str:
            return entry.text("name")

        section = Config({"x": {"list": [{"name": "a"}, {}, {"name": "b"}]}}).section("x")
        with redirect_stderr(io.StringIO()) as said:
            self.assertEqual(section.each("list", name), ["a", "b"])
        self.assertIn("x.list[1].name must be a string; the guard is leaving", said.getvalue())
        self.assertEqual(said.getvalue().count("\n"), 1)


class PlaceTest(ProjectCase):
    def test_the_project_is_what_the_environment_says(self) -> None:
        self.assertEqual(config.project_dir(), str(self.project))
        del os.environ["GUARDRAILS_PROJECT_DIR"]
        os.environ["CLAUDE_PROJECT_DIR"] = str(self.base / "home")
        self.assertEqual(config.project_dir(), str(self.base / "home"))
        self.assertEqual(config.config_path(), str(self.base / "home/guardrails.json"))

    def test_or_else_the_checkout_the_kit_runs_from(self) -> None:
        del os.environ["GUARDRAILS_PROJECT_DIR"]
        self.assertEqual(config.project_dir(), str(KIT))
        self.assertEqual(config.kit_root(), str(KIT))

    def test_an_installed_kit_has_no_checkout(self) -> None:
        installed = self.base / "lib/claude_code_guardrails/config.py"
        with mock.patch.object(config, "__file__", str(installed)):
            self.assertEqual(config.kit_root(), str(self.project))
            del os.environ["GUARDRAILS_PROJECT_DIR"]
            self.assertEqual(config.kit_root(), os.path.realpath(os.getcwd()))

    def test_the_config_and_the_state_can_lie_elsewhere(self) -> None:
        elsewhere = str(self.base / "elsewhere")
        os.environ["GUARDRAILS_CONFIG"] = f"{elsewhere}/mine.json"
        os.environ["GUARDRAILS_STATE_DIR"] = elsewhere
        self.assertEqual(config.config_path(), f"{elsewhere}/mine.json")
        self.assertEqual(config.state_dir(), elsewhere)
        self.assertTrue(os.path.isdir(elsewhere))
        shutil.rmtree(elsewhere)

    def test_a_missing_config_names_its_path_once(self) -> None:
        (self.project / "guardrails.json").unlink()
        ran = self.job("lock-approve", "label", "x")
        self.assertEqual(ran.code, 2)
        self.assertEqual(ran.err.count("guardrails.json"), 1)


class NameTest(ProjectCase):
    def test_hints_name_what_the_reader_ran(self) -> None:
        shim, installed = "kit/tools/file-lock-guard.sh", "claude-code-guardrails"
        for prog, argv0, program, hint in (
            (shim, "x", shim, "kit/tools/lock-approve.sh"),
            ("", f"/bin/{installed}", installed, f"{installed} lock-approve"),
            ("", "/x/__main__.py", installed, f"{installed} lock-approve"),
        ):
            ran_as = mock.patch.dict(os.environ, {"GUARDRAILS_PROG": prog})
            with ran_as, mock.patch.object(sys, "argv", [argv0]):
                self.assertEqual(config.program_name(), program)
                self.assertEqual(config.invocation("lock-approve"), hint)
