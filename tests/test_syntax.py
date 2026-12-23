from __future__ import annotations

import os
import shutil
import sys
from typing import Any, ClassVar
from unittest import mock

from claude_code_guardrails.hook import Call
from claude_code_guardrails.syntax import file_after, syntax_problem

from tests.support import ProjectCase


class FileAfterTest(ProjectCase):
    def after(self, tool: str, name: str = "notes/n.txt", **inputs: Any) -> str | None:
        return file_after(Call(tool, {"file_path": name, **inputs}, str(self.project), ""))

    def edit(self, old: object, new: object = "X", **inputs: Any) -> str | None:
        return self.after("Edit", old_string=old, new_string=new, **inputs)

    def test_a_write_leaves_its_content(self) -> None:
        self.assertEqual(self.after("Write", content="x"), "x")
        self.assertIsNone(self.after("Write"))

    def test_an_edit_leaves_the_file_with_the_edit_made(self) -> None:
        self.assertEqual(self.edit("as it was"), "notes/n.txt X\n")
        self.assertEqual(self.edit("t", replace_all=True), "noXes/n.XxX as iX was\n")

    def test_an_edit_the_tool_will_refuse_is_left_to_the_tool(self) -> None:
        for old, new in (("missing", "X"), ("t", "X"), ("", "X"), (1, "X"), ("as", None)):
            with self.subTest(old=old, new=new):
                self.assertIsNone(self.edit(old, new))

    def test_an_edit_can_make_a_file(self) -> None:
        self.assertEqual(self.edit("", "x", name="new"), "x")
        self.assertIsNone(self.edit("y", "x", name="new"))

    def test_a_file_that_is_no_text_is_left_alone(self) -> None:
        (self.project / "image").write_bytes(b"\xff\xfe")
        self.assertIsNone(self.edit("a", name="image"))

    def test_several_edits_are_made_in_order(self) -> None:
        first = {"old_string": "as it was", "new_string": "one"}
        second = {"old_string": "one", "new_string": "two"}
        self.assertEqual(self.after("MultiEdit", edits=[first, second]), "notes/n.txt two\n")
        self.assertIsNone(self.after("MultiEdit", edits=[second, first]))
        self.assertIsNone(self.after("MultiEdit", edits=["not an edit"]))
        self.assertEqual(self.after("MultiEdit", edits="x"), "notes/n.txt as it was\n")


class PatientCase(ProjectCase):
    """The guard waits seconds for a parser, and a busy machine can take longer to start one."""

    def setUp(self) -> None:
        super().setUp()
        for limit in ("hook.TIME_LIMIT_SECONDS", "syntax.PARSE_SECONDS"):
            patched = mock.patch(f"claude_code_guardrails.{limit}", 60)
            patched.start()
            self.addCleanup(patched.stop)


class ProblemCase(PatientCase):
    def assert_problem(self, path: str, text: str, problem: str) -> None:
        self.assertIn(problem, syntax_problem(path, text) or "no problem")

    def assert_parses(self, path: str, text: str) -> None:
        self.assertIsNone(syntax_problem(path, text))


class KindTest(ProblemCase):
    def test_a_file_is_read_as_what_it_is(self) -> None:
        for path, first_line, kind in (
            ("a.sh", "", "bash"), ("a.bash", "", "bash"), ("a.py", "", "python"),
            ("a", "#!/bin/sh\n", "bash"), ("a", "#!/usr/bin/env bash\n", "bash"),
            ("a", "#!/usr/bin/python3\n", "python"), ("a.py", "#!/bin/sh\n", "python"),
        ):  # fmt: skip
            with self.subTest(path=path, first_line=first_line):
                self.assert_problem(path, f"{first_line}x = (\n", kind)

    def test_what_is_no_script_is_not_read(self) -> None:
        for path, text in (("a.txt", "x = ("), ("a", "#!/usr/bin/perl\nx = ("), ("a", "# sh\n(")):
            with self.subTest(path=path, text=text):
                self.assert_parses(path, text)

    def test_zsh_is_read_by_zsh_or_not_at_all(self) -> None:
        for path, text in (("a.zsh", "for f in *(N) {"), ("a.sh", "#!/bin/zsh\nfor f in *(N) {")):
            if shutil.which("zsh"):
                self.assert_problem(path, text, "zsh -n: ")
            with mock.patch("shutil.which", return_value=None):
                self.assert_parses(path, text)


class PythonTest(ProblemCase):
    def test_what_does_not_parse_is_named_with_its_line(self) -> None:
        self.assert_problem("a.py", "x = 1\ny = )\n", "python line 2: ")
        self.assert_problem("a.py", "x = 1\n\n'\0'\n", "python line 3: a null byte")
        self.assert_problem("a.py", "# coding: nonsense\n", "python line 1: unknown encoding")

    def test_odd_text_that_python_reads_is_no_problem(self) -> None:
        for text in ("\ufeffx = 1\n", "x = '\ud800'\n", "x = '\\d'\n", "# coding: latin-1\n", ""):
            with self.subTest(text):
                self.assert_parses("a.py", text)

    def test_a_newer_python_on_the_machine_has_the_last_word(self) -> None:
        accepts = self.write("yes/python3", "#!/bin/sh\nexit 0\n")
        refuses = self.write("no/python3", "#!/bin/sh\nexit 1\n")
        for python in (accepts, refuses):
            python.chmod(0o755)
        for found, parses in ((str(accepts), True), (str(refuses), False), (None, False)):
            with (
                self.subTest(found),
                mock.patch("shutil.which", return_value=found),
                mock.patch.object(sys, "version_info", mock.Mock(minor=9)),
            ):
                problem = syntax_problem("a.py", "syntax of the future\n")
                self.assertEqual(problem is None, parses)


class EmbeddedTest(ProblemCase):
    def test_python_inside_a_shell_script_is_read_too(self) -> None:
        for text, problem in {
            "python3 -c 'x = ('\n": "body opening at line 1 does not compile (python line 1: ",
            "a\npython -I -W ignore -c '\nx\n= 1\n'\n": "body opening at line 2",
            "python3 -c '\n# it isn't so\n'\n'": "line 2: an apostrophe inside",
            "python3 -c 'x = 1'st'2'\n": "line 1: an apostrophe inside",
            "python3 -c '\n# the users' files aren't\nx = 1\n'\n": "line 2: an apostrophe",
            "python3 -c '\n# for all users'\nx=1\n'\na 'b' # it's\n": "line 2: an apostrophe",
            "python3 - <<'EOF'\nx = (\nEOF\n": "heredoc EOF opening at line 1 does not compile",
            "a\npython3 <<'X'\nx = (\nX\n": "heredoc X opening at line 2",
            "python3 -u - <<-'X'\n\tx = 1\n\t\ty\n\tX\n": "no problem",
            "/usr/bin/python3.11 <<'X'\nx = (\nX\n": "heredoc X",
            "a | sudo python3 - <<'X'\nx = (\nX\n": "heredoc X",
        }.items():
            with self.subTest(text):
                self.assert_problem("a.sh", text, problem)

    def test_what_only_looks_like_python_is_left_alone(self) -> None:
        for text in (
            "python3 -c 'x = 1'\n", "# python3 -c 'x = ('\n", "python3 tool.py <<'X'\nx = (\nX\n",
            "python3 <<X\nx = ($y\nX\n", "cat <<'X'\npython3 -c 'x = ('\nX\n",
            "cat <<'X'\nx = (\nX\n", "python3 -c \"it's\"\n", "python3 -c 'x = 1 # done'\n",
            "python3 -c 'x = 1 # done' | awk '{print $1}'\n",
            "python3 -c 'x = 1 # done'\n# it's\necho 'x' y\n",
            "python3 -c 'print(\"#ffaa00\")' and 'more'\n",
            "python3 -c 'x = 1 # done' a 'b c' 'd'\n", "python3 -c 'x = 1 # done' a b='c d'\n",
        ):  # fmt: skip
            with self.subTest(text):
                self.assert_parses("a.sh", text)

    def test_an_apostrophe_written_the_long_way_is_one_character(self) -> None:
        self.assert_parses("a.sh", "python3 -c 'print(\"it'\\''s\")'\n")
        self.assert_parses("a.sh", "python3 -c 'print(\"it'\"'\"'s\")'\n")

    def test_a_body_inside_a_double_quoted_string_loses_its_backslashes_first(self) -> None:
        self.assert_parses("a.sh", 'eval "python3 -c \'print(\\"\\$x\\")\'"\n')
        self.assert_problem("a.sh", 'eval "python3 -c \'print(\\"x\\"\'"\n', "does not compile")

    def test_a_script_the_guard_cannot_follow_still_has_its_one_liners_read(self) -> None:
        deep = "{ " * 70 + "a" + "; }" * 70 + "\npython3 -c 'x = ('\n"
        self.assert_problem("a.sh", deep, "body opening at line 2")


class GuardTest(PatientCase):
    config: ClassVar[dict[str, Any]] = {
        "syntax_check": {"paths": ["tools/*"]},
        "decision_log": {"sample_allow_every": 0},
    }

    def attempt(self, tool: str, name: str, content: str = "if") -> int:
        return self.hook("syntax-guard", tool, file_path=name, content=content).code

    def test_only_a_write_to_a_listed_file_is_read(self) -> None:
        self.assertEqual(self.attempt("Write", "tools/a.sh"), 2)
        self.assertEqual(self.attempt("Write", "tools/a.sh", "a\n"), 0)
        self.assertEqual(self.attempt("Write", "notes/a.sh"), 0)
        self.assertEqual(self.attempt("NotebookEdit", "tools/a.sh"), 0)
        self.assertEqual(self.attempt("Write", ""), 0)

    def test_the_refusal_names_the_file_and_the_problem(self) -> None:
        said = self.hook("syntax-guard", "Write", file_path="tools/a.sh", content="x\nif\n").err
        path = os.path.join(self.project, "tools/a.sh")
        self.assertIn(f"this Write would leave {path} unparseable", said)
        self.assertIn(f"  bash -n: {path}: line ", said)
