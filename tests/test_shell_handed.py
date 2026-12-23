from __future__ import annotations

import unittest

from claude_code_guardrails.shell_commands import Program, program_of
from claude_code_guardrails.shell_handed import code_words, handed_scripts, is_interpreter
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


class InterpreterTest(unittest.TestCase):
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
