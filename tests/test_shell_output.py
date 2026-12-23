from __future__ import annotations

import unittest

from claude_code_guardrails.shell_output import given, printed
from claude_code_guardrails.shell_parse import parse


class PrintedTest(unittest.TestCase):
    def assert_prints(self, forms: dict[str, str]) -> None:
        for text, output in forms.items():
            with self.subTest(text):
                self.assertEqual(printed(parse(text)), output)

    def test_echo(self) -> None:
        self.assert_prints(
            {
                "echo a 'b  c'": "a b  c\n",
                "echo -n -e a": "a\n",
                "print -r -- a": "a\n",
                "echo $(echo a) b": "a b\n",
                "echo $(a) b": "\ufffd b\n",
                "echo 'a\\tb'": "a\\tb\na\tb\n",  # bash's echo, and zsh's
            }
        )

    def test_printf(self) -> None:
        self.assert_prints(
            {
                "printf": "",
                "printf a b": "a",
                "printf -- '%s-%5s\\n' a b c": "a-b\nc-\n",
                "printf '100%% %s' a": "100% a",
                "printf '100%%' a": "100%",
                "printf '%s %b' 'a\\tb' 'a\\tb'": "a\\tb a\tb",
                'printf "%\'d|" 1000 2': "1000|2|",
                "printf '%*s|' 5 a 3 b": "a|b|",
                "printf '%(x)T' 5": "%(x)T",
            }
        )

    def test_what_cat_shows_and_what_nothing_does(self) -> None:
        self.assert_prints(
            {
                "cat <<X\na\nX": "a\n",
                "cat <(echo a) - <<< b": "a\nb\n",
                "cat file": "",
                "ls": "",
            }
        )

    def test_a_group_prints_all_that_is_in_it(self) -> None:
        self.assert_prints({"echo a; { echo b; if c; then echo d; fi; }": "a\nb\nd\n"})

    def test_what_a_command_is_given(self) -> None:
        command = parse("a <<X <<< b < <(echo c) < d > e\nf\nX")[0].pipelines[0][1].commands[0]
        self.assertEqual(given(command), ("f\n", "b\n", "c\n"))
