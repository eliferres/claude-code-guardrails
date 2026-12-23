from __future__ import annotations

import os

from claude_code_guardrails.shell_folders import placed_commands
from claude_code_guardrails.shell_parse import parse
from claude_code_guardrails.shell_state import Shell, expand
from claude_code_guardrails.shell_words import plain

from tests.support import ProjectCase


class ExpansionTest(ProjectCase):
    def expansion(self, text: str, before: str = "a") -> str | None:
        """The word after `here`, as a script that starts with `before` leaves it."""
        placed = placed_commands(parse(f"{before}; here {text}"), str(self.project))
        last = placed[-1]
        values = {expand(last.program.args[0], shell) for shell in last.shells}
        return None if None in values else plain(str(*values))

    def test_what_the_command_line_shows_is_written_out(self) -> None:
        for (before, word), value in {
            ("a", "x"): "x",
            ("a", "~/x"): str(self.base / "home/x"),
            ("a", "of=~/x"): f"of={self.base}/home/x",
            ("a", "~+/x"): f"{self.project}/x",
            ("cd sub", "~-/x"): f"{self.project}/x",
            ("a", "$PWD/x"): f"{self.project}/x",
            ("a", "$(pwd)/x"): f"{self.project}/x",
            ("a", "`pwd`/x"): f"{self.project}/x",
            ("a", "$HOME/x"): str(self.base / "home/x"),
            ("V=a", "${V}b"): "ab",
            ("V='*'", "$V"): "*",
            ("export V=a", "$V"): "a",
            ("V=a; V=$V/b", "$V"): "a/b",
            ("V=a; unset V", "${V}b"): "b",
        }.items():
            with self.subTest(f"{before}; {word}"):
                self.assertEqual(self.expansion(word, before), value)

    def test_what_it_does_not_show_is_unknown(self) -> None:
        for before, word in (
            ("a", "$V"), ("a", "$(a)"), ("a", "~nobody/x"), ("V=a", "$V:h"), ("V=a", "${V%a}"),
            ("V='a b'", "$V"), ("V=a; read V", "$V"), ("V+=a", "$V"), ("V=$(a)", "$V"),
            ("cd $X", "$PWD"), ("a", "$(git rev-parse --show-toplevel)"), ("a", "$(pwd; a)"),
            ("a", "$({ pwd; })"), ("declare -r V", "$V"),
        ):  # fmt: skip
            with self.subTest(f"{before}; {word}"):
                self.assertIsNone(self.expansion(word, before))

    def test_the_top_of_a_checkout_is_found(self) -> None:
        (self.project / ".git").mkdir()
        top = "$(git rev-parse --show-toplevel)/x"
        self.assertEqual(self.expansion(top, "cd sub/deep"), f"{self.project}/x")

    def test_a_folder_mktemp_makes_lies_in_the_temp_folder(self) -> None:
        self.assertIn(str(self.base / "temp"), self.expansion("$(mktemp -d)") or "")

    def test_a_home_the_shell_would_split_is_unknown(self) -> None:
        os.environ["HOME"] = "/a b"
        self.assertIsNone(Shell("/").value("HOME"))
        self.assertIsNone(Shell("/").value("USER"))
