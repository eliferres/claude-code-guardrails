from __future__ import annotations

import os
import tempfile
import unittest

from claude_code_guardrails.shell_commands import (
    Program,
    code_words,
    handed_scripts,
    is_interpreter,
    program_of,
)
from claude_code_guardrails.shell_parse import parse
from claude_code_guardrails.shell_text import rule_texts
from claude_code_guardrails.shell_tree import Command, Simple, Word
from claude_code_guardrails.shell_words import plain


def commands(text: str) -> tuple[Command, ...]:
    return parse(text)[0].pipelines[0][1].commands


def program(text: str) -> Program:
    command = commands(text)[0]
    assert isinstance(command, Simple)
    return program_of(command)


def shown(words: tuple[Word, ...] | list[Word]) -> str:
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
        }.items():  # fmt: skip
            with self.subTest(text):
                self.assertEqual(program(text).in_shell, here)

    def test_a_command_word_that_is_a_glob_is_what_it_matches(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            for name in ("rm", "rmdir"):
                open(os.path.join(folder, name), "w", encoding="utf-8").close()
            read = program(f"{folder}/r? x")
            self.assertEqual((read.name, shown(read.args)), ("rm", "x"))
            read = program(f"{folder}/rm* x")
            self.assertEqual((read.name, shown(read.args)), ("rm", f"{folder}/rmdir x"))
            self.assertEqual(program(f"{folder}/no* x").name, "no*")

    def test_an_interpreter_is_known_by_its_name(self) -> None:
        for name in ("bash", "eval", ".", "python", "python3.11", "node", "ruby"):
            self.assertTrue(is_interpreter(name), name)
        for name in ("", "cat", "pythonic", "python3-config"):
            self.assertFalse(is_interpreter(name), name)

    def test_the_words_an_interpreter_runs_as_code(self) -> None:
        for text, code in {
            "bash -c a b": "a", "bash -o pipefail -c a b": "a", "bash --rcfile r a": "a",
            "bash +o posix a": "a", "bash - a": "-", "eval a b <<< c": "a b c", "sh < a > b": "a",
            "python3 a b": "a", "cat a": "",
        }.items():  # fmt: skip
            with self.subTest(text):
                command = commands(text)[0]
                self.assertEqual(shown(code_words(program(text), command.redirects)), code)


class HandedTest(unittest.TestCase):
    def handed(self, text: str) -> list[str]:
        """Each script the last command of a pipeline is handed, as text."""
        *before, command = commands(text)
        assert isinstance(command, Simple)
        given = handed_scripts(
            program_of(command), command.redirects, before[-1] if before else None
        )
        return [
            rule_texts(each.script, None)[0] + " here" * each.here + " remote" * each.remote
            for each in given
        ]

    def test_a_shell_is_handed_its_script(self) -> None:
        for text, scripts in {
            "sh -c 'a b'": ["a b"],
            "bash -lc 'a' b": ["a"],
            "bash -c": [],
            "eval 'a b' c": ["a b c here"],
            "env eval a": ["a"],
            "trap a EXIT": ["a"],
            "trap": [],
            "bash file": [],
            "python3 -c a": [],
            "sh -c 'a $(b)'": ["a '$(...)' ; ( b )"],
            'sh -c "a $(b)"': ["a '\ufffd'"],
        }.items():
            with self.subTest(text):
                self.assertEqual(self.handed(text), scripts)

    def test_a_shell_reads_its_script_from_its_input(self) -> None:
        for text, scripts in {
            "bash <<< 'a b'": ["a b"],
            "bash <<X\na\nb\nX": ["a ; b"],
            "bash -s x <<< a": ["a"],
            "bash - <<< a": ["a"],
            "bash /dev/stdin <<< a": ["a"],
            "bash file <<< a": [],
            "cat <<< a": [],
            "echo 'a b' | sh": ["a b"],
            "echo -e 'a\\nb' | sh": ["a ; b"],
            "printf '%s\\n' a b | sh": ["%s ; a ; b"],
            "cat <<X | sh\na\nX": ["a"],
            "cat file | sh": [],
            "ls | sh": [],
            "{ echo a; } | sh": [],
        }.items():
            with self.subTest(text):
                self.assertEqual(self.handed(text), scripts)

    def test_a_launcher_is_handed_whatever_may_be_a_command(self) -> None:
        for text, scripts in {
            "ssh host 'a b'": ["a b remote"],
            "ssh host rm -r x": ["rm -r x remote"],
            "ssh host uptime": [],
            "docker run i sh -c 'a b'": ["a b remote", "sh -c 'a b' ; a b remote"],
            "watch 'a b' \"don't c\"": ["a b"],
            "tmux new $(a b)": [],
            "find . -exec a {} \\; -o -ok b {} +": ["a '{}'", "b '{}'"],
            "find . -execdir a b": ["a b"],
            "find . -name rm": [],
        }.items():
            with self.subTest(text):
                self.assertEqual(self.handed(text), scripts)
