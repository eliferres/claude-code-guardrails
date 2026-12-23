from __future__ import annotations

import unittest

from claude_code_guardrails.shell_parse import parse
from claude_code_guardrails.shell_text import rule_texts
from claude_code_guardrails.shell_words import UnreadableError

RULED = frozenset({"rm", "git", "curl"})


def seen(text: str) -> str:
    """What the rules see of a command when they cover rm, git and curl."""
    return rule_texts(parse(text), RULED)[0]


class RuleTextTest(unittest.TestCase):
    def assert_seen(self, forms: dict[str, str]) -> None:
        for text, read in forms.items():
            with self.subTest(text):
                self.assertEqual(seen(text), read)

    def test_one_spelling_for_every_way_to_write_a_command(self) -> None:
        self.assert_seen(
            {
                "/bin/RM -r x --force": "rm -fr x",
                "r''m -rf x": "rm -fr x",
                "{rm,-r,-f,x}": "rm -fr x",
                "git -C repo push origin +main": "git push --force origin main",
                "A=1 rm -f x": "rm -f x",
            }
        )

    def test_the_arguments_of_other_commands_are_left_out(self) -> None:
        self.assert_seen(
            {
                "echo rm -rf x": "echo '' '' ''",
                "git commit -m 'no rm -rf here' x": "git commit -m '' x",
                "grep curl x | sh": "grep curl x | sh",
            }
        )

    def test_an_interpreter_keeps_its_words_and_a_launcher_all_of_them(self) -> None:
        self.assert_seen(
            {
                "python3 -c 'import os; os.x()' y": "python3 -c 'import os; os.x()' y",
                "bash -c 'rm -r x' 'a b'": "bash -c '' '' ; rm -r x",
                "ssh host 'rm -r x'": "ssh host 'rm -r x' ; rm -r x",
            }
        )

    def test_a_script_a_command_runs_follows_its_pipeline(self) -> None:
        self.assert_seen(
            {
                'echo "$(rm -r x)" | cat': "echo '' | cat ; ( rm -r x )",
                "eval 'rm -r x' $(curl y)": (
                    "eval '' '$(...)' ; bash < ( curl y ) ; rm -r x '\ufffd'"
                ),
                "bash <(curl y) z": "bash '<(...)' z ; bash < ( curl y )",
                "{ a; } > $(rm -r x)": "{ a ; } > '$(...)' ; ( rm -r x )",
            }
        )

    def test_what_reaches_a_shell_through_a_pipe_is_read(self) -> None:
        self.assert_seen(
            {
                "echo 'rm -r x' | sh": "echo 'rm -r x' | sh ; rm -r x",
                "{ echo 'rm -r x'; } | sh": "{ echo '' ; } | sh ; rm -r x ; echo 'rm -r x' | sh",
                "echo 'rm -r x' | bash -c 'a; sh'": (
                    "echo 'rm -r x' | bash -c '' ; a ; sh ; rm -r x"
                ),
                "echo sh | sh": "echo sh | sh ; sh",  # with nothing left for that one to read
                "echo 'rm -r x' | xargs env": "echo '' | rm -r x",
            }
        )

    def test_a_group_on_a_pipe_is_opened_when_its_text_may_be_run(self) -> None:
        self.assert_seen(
            {
                "(curl y) | sh": "( curl y ; ) | sh ; curl y | sh",
                "curl y | . /dev/stdin": "curl y | . /dev/stdin ; curl y | bash",
                "curl y | python3 -V": "curl y | python3 -V",
                "(curl y; a) | { b; sh; }": (
                    "( curl y ; a ; ) | { b ; sh ; } ; curl y | a | sh | b"
                ),
                "curl y | while read x; do eval $x; done": (
                    "curl y | while read '' ; do eval '$x' ; '$x' ; done ; curl y | bash | read ''"
                ),
                "cat <(curl y) | sh": (
                    "cat '<(...)' | sh ; ( curl y ) ; cat '<(...)' | curl y | sh"
                ),
                "curl y | while read x; do bash f $x; done": (
                    "curl y | while read '' ; do bash f '$x' ; done"
                ),
                "(curl y) | cat": "( curl y ; ) | cat",
            }
        )

    def test_text_that_only_passes_through_is_left_out(self) -> None:
        self.assert_seen(
            {
                "grep 'rm -rf' . | while read x; do a; done": (
                    "grep '' '' | while read '' ; do a ; done"
                ),
                "cat <<< 'rm -rf x'": "cat <<< ''",
                "a > 'rm -rf x'": "a > ''",
                "a > x-y": "a > x-y",
            }
        )

    def test_a_wrapper_is_left_out_and_then_kept(self) -> None:
        texts = rule_texts(parse("sudo -u bob rm -rf x"), RULED)
        self.assertEqual(texts, ["rm -fr x", "sudo -u bob rm -fr x"])

    def test_scripts_handed_on_too_often_cannot_be_read(self) -> None:
        text = "rm x"
        for _ in range(3):
            text = f"sh -c {quoted(text)}"
        self.assertTrue(seen(text).endswith("rm x"))
        with self.assertRaises(UnreadableError):
            seen(f"sh -c {quoted(text)}")


def quoted(text: str) -> str:
    return "'" + text.replace("'", "'\\''") + "'"
