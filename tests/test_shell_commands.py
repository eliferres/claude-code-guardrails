from __future__ import annotations

import os
import tempfile
import unittest

from claude_code_guardrails.shell_commands import Program, program_of
from claude_code_guardrails.shell_parse import parse
from claude_code_guardrails.shell_tree import Simple, Word
from claude_code_guardrails.shell_words import plain


def program(text: str) -> Program:
    command = parse(text)[0].pipelines[0][1].commands[0]
    assert isinstance(command, Simple)
    return program_of(command)


def shown(words: tuple[Word, ...]) -> str:
    return " ".join(plain(word.text) for word in words)


class ProgramTest(unittest.TestCase):
    def test_a_wrapper_is_stepped_over_with_its_own_options(self) -> None:
        for text in (
            "sudo -u bob -n rm x", "sudo -nu bob rm x", "sudo -ubob rm x", "sudo --user bob rm x",
            "sudo --user=bob A=1 rm x", "sudo -- rm x", "env -i -u B A=1 rm x", "command -p rm x",
            "env -S 'rm x'", "env -iS 'rm x'", "env --split-string='rm x'", "env - rm x",
            "/usr/bin/env --split-string rm x", "timeout -k 5 10 rm x", "timeout --signal=9 1 rm x",
            "nice -n 5 rm x", "nohup nice rm x", "xargs -n 1 -I{} rm x", "/usr/bin/time -o l rm x",
            "stdbuf -oL rm x", "busybox rm x", "noglob rm x", "- rm x", "=rm x", "\\rm x", "RM x",
            "xcrun -sdk macosx rm x", "xcrun --sdk macosx -f rm x", "lockf -k -t 5 l rm x",
        ):  # fmt: skip
            with self.subTest(text):
                read = program(text)
                self.assertEqual((read.name, shown(read.args)), ("rm", "x"))

    def test_a_wrapper_with_nothing_to_run_is_no_program(self) -> None:
        for text in ("sudo", "sudo -u", "env A=1", "env -S", "A=1", "> x", "timeout 5"):
            with self.subTest(text):
                self.assertEqual(program(text).name, "")

    def test_only_a_shell_keyword_keeps_the_command_in_this_shell(self) -> None:
        for text, here in {
            "cd x": True, "builtin cd x": True, "command cd x": True, "nocorrect cd x": True,
            "env cd x": False, "command env cd x": False, "sudo command cd x": False,
            "/usr/bin/cd x": False, "/usr/bin/command cd x": False, "command /usr/bin/cd x": False,
        }.items():  # fmt: skip
            with self.subTest(text):
                self.assertEqual(program(text).in_shell, here)

    def test_a_wrapper_may_start_the_command_in_another_folder(self) -> None:
        for text, moved in {
            "env -C a rm x": True, "env -iC a rm x": True, "env --chdir=a rm x": True,
            "sudo -D a rm x": True, "sudo --chdir a nice rm x": True, "env -i rm x": False,
            "sudo -C 3 rm x": False, "timeout 5 rm -C x": False, "doas -C a rm x": False,
        }.items():  # fmt: skip
            with self.subTest(text):
                self.assertEqual(program(text).moved, moved)

    def test_a_command_word_that_is_a_glob_is_what_it_matches(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            for name in ("rm", "rmdir"):
                open(os.path.join(folder, name), "w", encoding="utf-8").close()
            read = program(f"{folder}/r? x")
            self.assertEqual((read.name, shown(read.args)), ("rm", "x"))
            read = program(f"{folder}/rm* x")
            self.assertEqual((read.name, shown(read.args)), ("rm", f"{folder}/rmdir x"))
            self.assertEqual(program(f"{folder}/no* x").name, "no*")
