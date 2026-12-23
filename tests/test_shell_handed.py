from __future__ import annotations

import unittest

from claude_code_guardrails.shell_commands import Program, program_of
from claude_code_guardrails.shell_handed import (
    code_scripts,
    handed_scripts,
    is_interpreter,
    runs_input,
)
from claude_code_guardrails.shell_output import given, piped_on
from claude_code_guardrails.shell_parse import parse
from claude_code_guardrails.shell_text import rule_texts
from claude_code_guardrails.shell_tree import Command, Simple


def commands(text: str) -> tuple[Command, ...]:
    return parse(text)[0].pipelines[0][1].commands


def program(text: str) -> Program:
    command = commands(text)[0]
    assert isinstance(command, Simple)
    return program_of(command)


class InterpreterTest(unittest.TestCase):
    def test_an_interpreter_is_known_by_its_name(self) -> None:
        for name in ("bash", "eval", ".", "python", "python3.11", "node", "ruby"):
            self.assertTrue(is_interpreter(name), name)
        for name in ("", "cat", "pythonic", "python3-config"):
            self.assertFalse(is_interpreter(name), name)

    def test_the_scripts_whose_output_an_interpreter_runs(self) -> None:
        for text, code in {
            "bash -c $(a) $(b)": "a", "bash -o pipefail -c $(a)": "a", "bash --rcfile r $(a)": "a",
            "bash +o posix $(a)": "a", "eval $(a) $(b) <<< $(c)": "a b c", "sh < <(a) > $(b)": "a",
            "python3 <(a) $(b)": "a", "cat $(a)": "", "sh <<X\n$(a)\nX": "a",
            "sh file <<X\n$(a)\nX": "", "python3 - <<X\n$(a)\nX": "a",
        }.items():  # fmt: skip
            with self.subTest(text):
                scripts = code_scripts(program(text), commands(text)[0].redirects)
                self.assertEqual(" ".join(rule_texts(each, None)[0] for each in scripts), code)

    def test_what_runs_its_input_as_code(self) -> None:
        for text in (
            "sh", "bash -", "bash -s x", "zsh /dev/stdin", "bash -c 'a | sh'", "sudo sh", "python3",
            "python3 -u -", ". /dev/stdin", "eval $x", 'eval "$(cat)"', "ssh host",
            "ssh -p 22 host", "ssh host sh", "ssh host -p 22", "docker exec -i c sh", "at noon",
            "su bob",
        ):  # fmt: skip
            with self.subTest(text):
                self.assertTrue(runs_input(program(text)))
        for text in (
            "cat", "sh file", "bash -c a", "python3 file", "python3 -s file", "python3 -c a",
            ". file", "eval a", "ssh host a", "ssh -p 22 host 'a b'", "docker exec -i c sh -c a",
            "xargs a",
        ):  # fmt: skip
            with self.subTest(text):
                self.assertFalse(runs_input(program(text)))


class InputTest(unittest.TestCase):
    def test_xargs_reads_words_of_the_command_from_its_input(self) -> None:
        for text, read in {
            "echo b c | xargs a": "a b c",
            "echo a b | xargs": "echo a b",
            "echo a b | xargs env": "a b",
            "printf '%s\\0' b c | xargs -0 a": "a b c",
            "echo \"'b c'\" | xargs a": "a 'b c'",
            'echo "it\'s" | xargs a': "a",
            "echo b | xargs -I{} a {}": "a '{}'",
        }.items():
            with self.subTest(text):
                self.assertEqual(rule_texts(parse(text), None)[0].partition(" | ")[2], read)


class HandedTest(unittest.TestCase):
    def handed(self, text: str) -> list[str]:
        """Each script the last command of a pipeline is handed, as text."""
        *before, command = commands(text)
        assert isinstance(command, Simple)
        on_input = given(command)
        for each in before:
            on_input = piped_on(each, on_input)
        return [
            rule_texts(each.script, None)[0] + " here" * each.here + " remote" * each.remote
            for each in handed_scripts(program_of(command, on_input), on_input)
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
            'sh -c "$(echo a b)"': ["a b"],
            "eval $(echo a) b": ["a b here"],
            'bash -c "$(echo "$(echo a) b")"': ["a b"],
            "bash <(echo a b)": ["a b"],
            "zsh =(printf 'a b')": ["a b"],
            "source <(echo a)": ["a here"],
            "bash <(a)": [],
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
            "echo -e 'a\\nb' | sh": ["anb ; a ; b"],  # as bash's echo has it, then as zsh's
            "printf '%s\\n' a b | sh": ["a ; b"],
            "cat <<X | sh\na\nX": ["a"],
            "cat file | sh": [],
            "ls | sh": [],
            "{ echo a; } | sh": ["a"],
            "echo a | cat | sh": ["a"],
            "sh < <(echo a)": ["a"],
            ". /dev/stdin <<< a": ["a here"],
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
            "ssh host <<< 'a b'": ["a b remote"],
            "ssh host cat <<< 'a b'": [],
            "echo a | at noon": ["a"],
        }.items():
            with self.subTest(text):
                self.assertEqual(self.handed(text), scripts)
