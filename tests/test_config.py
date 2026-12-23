from __future__ import annotations

import io
import os
import shutil
import sys
from collections.abc import Callable
from contextlib import redirect_stderr
from unittest import mock

from claude_code_guardrails import config
from claude_code_guardrails.config import Config, ConfigError

from tests.support import KIT, ProjectCase


class SectionTest(ProjectCase):
    def warning(self, read: Callable[[], object], value: object) -> str:
        """What reading a value says, once it is the value the guard should go on with."""
        with redirect_stderr(io.StringIO()) as said:
            self.assertEqual(read(), value)
        return said.getvalue().partition("guardrails.json: ")[2]

    def test_a_value_left_out_has_a_default(self) -> None:
        section = Config({}).section("claims")
        self.assertEqual(self.warning(lambda: section.number("ttl_seconds", 5), 5), "")
        self.assertEqual(self.warning(lambda: section.strings("exempt"), []), "")
        self.assertEqual(self.warning(lambda: section.flag("on"), False), "")

    def test_a_value_of_the_wrong_kind_costs_no_more_than_that_value(self) -> None:
        values = {"text": "1800", "list": ["a", 1, {"b": 2}], "yes": True, "endless": float("inf")}
        section = Config({"x": values}).section("x")
        for read, value, said in (
            (lambda: section.number("text", 5), 5, "x.text must be a number; using 5"),
            (lambda: section.number("yes", 5), 5, "x.yes must be a number; using 5"),
            (lambda: section.number("endless", 5), 5, "x.endless must be a number; using 5"),
            (lambda: section.flag("text"), False, "x.text must be true or false; using false"),
            (
                lambda: section.strings("list"),
                ["a"],
                "x.list must be a list of strings; ignoring everything else",
            ),
            (
                lambda: section.entries("list"),
                [{"b": 2}],
                "x.list must be a list of objects; ignoring everything else",
            ),
            (
                lambda: section.strings("yes"),
                [],
                "x.yes must be a list of strings; ignoring everything else",
            ),
        ):
            with self.subTest(said):
                self.assertEqual(self.warning(read, value), f"{said}\n")

    def test_a_section_of_the_wrong_kind_counts_as_left_out(self) -> None:
        config = Config({"claims": []})
        said = self.warning(lambda: config.section("claims").number("ttl_seconds", 5), 5)
        self.assertEqual(said, "claims must be an object; ignoring it\n")

    def test_a_list_of_one_needs_no_brackets(self) -> None:
        section = Config({"x": {"text": "a", "object": {"b": 1}}}).section("x")
        self.assertEqual(self.warning(lambda: section.strings("text"), ["a"]), "")
        self.assertEqual(self.warning(lambda: section.entries("object"), [{"b": 1}]), "")

    def test_a_folder_among_the_paths_stands_for_what_it_holds(self) -> None:
        for listed, read in {
            "tools/": "tools/*", "tools": "tools/*", "./tools/": "tools/*", "./tools/*": "tools/*",
            "sub//deep": "sub/deep/*", "not-there-yet/": "not-there-yet/*", "./": "*",
            "rules/*.md": "rules/*.md", "guardrails.json": "guardrails.json", "~": "~/*",
        }.items():  # fmt: skip
            with self.subTest(listed):
                section = Config({"x": {"paths": [listed, ""]}}).section("x")
                self.assertEqual(section.paths("paths"), [read])

    def test_a_strict_config_raises_instead(self) -> None:
        config = Config({"x": {"n": "1", "l": [1]}, "y": [], "z": [{}]}, strict=True)
        for read, problem in (
            (lambda: config.section("x").number("n", 5), "x.n must be a number"),
            (lambda: config.section("x").strings("l"), "x.l must be a list of strings"),
            (lambda: config.section("y"), "y must be an object"),
            (lambda: config.each("z", lambda entry: entry.text("id")), "z[0].id must be a string"),
        ):
            with self.assertRaises(ConfigError) as raised:
                read()
            self.assertEqual(str(raised.exception), problem)

    def test_an_entry_that_cannot_be_read_is_left_out_alone(self) -> None:
        entries = [{"name": "a"}, "b", {}, {"name": "("}, {"name": "c"}]
        section = Config({"x": {"list": entries}}).section("x")
        with redirect_stderr(io.StringIO()) as said:
            self.assertEqual(section.each("list", lambda entry: entry.pattern("name")), ["a", "c"])
        for problem in (
            "x.list must be a list of objects; ignoring everything else\n",
            "x.list[2].name must be a string; ignoring that entry\n",
            "x.list[3].name must be a regular expression (missing ), unterminated subpattern at",
        ):
            self.assertIn(f"guardrails.json: {problem}", said.getvalue())
        self.assertEqual(said.getvalue().count("\n"), 3)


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
