"""Which folder a command is found to run in, told by a last command that writes `here`."""

from __future__ import annotations

import os
import unittest

from claude_code_guardrails.shell_folders import (
    MOST_SHELLS,
    MOST_VALUES,
    Shell,
    expand,
    placed_commands,
)
from claude_code_guardrails.shell_parse import parse
from claude_code_guardrails.shell_tree import Simple
from claude_code_guardrails.shell_words import UnreadableError, plain

from tests.support import ProjectCase

LOST = "?"


class FolderCase(ProjectCase):
    def setUp(self) -> None:
        super().setUp()
        os.symlink("sub/deep", self.project / "link")

    def folders(self, text: str) -> str:
        """The folders that `here` may run in, relative to the project; ? for a lost one."""
        placed = placed_commands(parse(text), str(self.project))
        shells = [shell for each in placed if each.program.name == "here" for shell in each.shells]
        return " ".join(sorted({self.shown(shell.folder) for shell in shells}))

    def shown(self, folder: str | None) -> str:
        return LOST if folder is None else os.path.relpath(folder, self.project)

    def assert_runs_in(self, forms: dict[str, str]) -> None:
        for text, folders in forms.items():
            with self.subTest(text):
                self.assertEqual(self.folders(text), folders)


class MoveTest(FolderCase):
    def test_a_cd_that_can_be_read_is_followed(self) -> None:
        self.assert_runs_in(
            {
                "here": ".",
                "cd sub; here": "sub",
                "cd sub/deep; cd ..; here": "sub",
                "cd ./sub/../tools; here": "tools",
                "cd s*; here": "sub",
                "cd -P link; here": "sub/deep",
                "cd link; cd ..; here": ".",
                "cd -P link; cd ..; here": "sub",
                "cd sub; cd tools; here": "sub",  # there is no sub/tools, so that cd fails
                "cd sub; cd -; here": ".",
                "cd sub; cd $OLDPWD; here": ".",
                "cd; here": "../home",
                "cd ~; here": "../home",
                "cd sub >/dev/null; here": "sub",
                "cd /; here": os.path.relpath("/", self.project),
            }
        )

    def test_a_cd_that_cannot_be_read_loses_the_folder(self) -> None:
        for text in (
            "cd $X; here", "cd $(a); here", "cd *; here", "cd sub tools; here", "cd -; here",
            "cd ~nobody; here", "cd +1; here", "pushd +1; here", "popd +1; here", ". a; here",
            "CDPATH=x cd sub; here", "eval a $b; here",
        ):  # fmt: skip
            with self.subTest(text):
                self.assertIn(LOST, self.folders(text).split())

    def test_a_search_path_from_outside_the_command_counts_too(self) -> None:
        os.environ["CDPATH"] = "/elsewhere"
        self.assert_runs_in({"cd sub; here": f". {LOST}", "cd ./sub; here": "sub"})

    def test_pushd_and_popd(self) -> None:
        self.assert_runs_in(
            {
                "pushd sub; here": "sub",
                "pushd sub; popd; here": ".",
                "pushd sub; pushd; here": ".",
                "pushd sub; pushd ../tools; popd; here": "sub",
                "popd; here": ".",
                "pushd; here": ". ../home",  # bash stays, zsh goes home
                "pushd nowhere; here": ".",
            }
        )
        deep = "".join(f"pushd {self.project}; " for _ in range(9)) + "popd; " * 9
        self.assertIn(LOST, self.folders(deep + "here"))

    def test_a_folder_made_moved_or_removed_on_the_way(self) -> None:
        self.assert_runs_in(
            {
                "cd new; here": ".",
                "mkdir new; cd new; here": ". new",
                "rm -r sub; cd sub; here": ". sub",
                "rm -r sub; cd link; here": ". link",
                "rm x*; cd sub; here": "sub",
                "ln -sfn tools sub; cd sub; here": f". {LOST}",
                "cd $X; rm x; here": f". {LOST}",
            }
        )


class JoiningTest(FolderCase):
    def test_a_move_counts_only_where_it_ran_and_worked(self) -> None:
        self.assert_runs_in(
            {
                "cd sub && here": "sub",
                "cd nowhere && here": "",
                "cd nowhere || here": ".",
                "cd sub || cd tools; here": "sub",
                "a && cd sub; here": ". sub",
                "a || cd sub && here": ". sub",
                "! cd sub || here": "sub",
                "cd nowhere || exit; here": "",
                "a > x || cd sub; here": ". sub",
            }
        )

    def test_a_copy_of_the_shell_moves_alone(self) -> None:
        self.assert_runs_in(
            {
                "(cd sub; here); a": "sub",
                "(cd sub); here": ".",
                "cd sub & here": ".",
                "cd sub && a & here": ". sub",  # zsh runs all but the last in the shell
                "cd sub | a; here": ".",
                "a | cd sub; here": ". sub",  # zsh runs the last one in the shell
                "coproc cd sub; here": ".",
                "echo $(cd sub); here": ".",
                "bash -c 'cd sub'; here": ".",
                "env cd sub; here": ".",
                "command cd sub; here": ". sub",  # bash moves, zsh does not
                "eval cd sub; here": "sub",
                "bash -c 'cd sub; here'": "sub",
            }
        )


class CompoundTest(FolderCase):
    def test_branches(self) -> None:
        self.assert_runs_in(
            {
                "if a; then cd sub; fi; here": ". sub",
                "if cd sub; then here; fi": "sub",
                "if cd sub; then a; else here; fi": "",
                "if cd nowhere; then a; elif b; then a; else here; fi": ".",
                "if a; then cd sub; else cd tools; fi; here": "sub tools",
                "case $x in a) cd sub;; b) cd tools;; esac; here": ". sub tools",
                "case $x in a) cd sub;& b) here;; esac": ". sub",
                "[[ a ]] && cd sub; here": ". sub",
                "((a)) || cd sub; here": ". sub",
                "{ cd sub; }; here": "sub",
                "{ cd sub; here": "sub",
            }
        )

    def test_loops(self) -> None:
        self.assert_runs_in(
            {
                "cd sub/deep; for x in 1 2; do cd ..; done; here": ".",
                "cd sub/deep; for x in 1 2; do cd ..; break; done; here": ". sub",
                "for x in sub tools; do cd $x; cd ..; done; here": ".",
                "for x in sub; do cd $x; here; done": "sub",
                "for x in s*; do cd $x; done; here": "sub",
                'for x in s* t*/; do cd "$x"; here; cd ..; done': "sub tools",
                "for x in $X s*; do cd $x; done; here": f". {LOST} sub",
                "X=; for x in $X; do cd sub; done; here": ". sub",
                "for x in; do cd sub; done; here": ". sub",
                "if a; then cd sub; fi; for x in */; do cd $x; here; cd ..; done": (
                    "link notes rules sub sub/deep tools"
                ),
                "repeat 2 { cd sub; }; here": ". sub",
                "while cd sub; do break; cd deep; done; here": ". sub",
                "until cd sub; do :; done; here": ". sub",
                "for x in 1 2; do continue; cd sub; done; here": ".",
                "break; here": ".",
            }
        )

    def test_a_long_loop_forgets_values_before_folders(self) -> None:
        self.assert_runs_in(
            {
                "for x in {1..60}; do a $x; done; here": ".",
                "for x in {1..60}; do break; done; here": ".",
                "N=sub; for x in {1..60}; do break; done; cd $N; here": "sub",
                "for x in {1..60}; do break; done; cd $x; here": f". {LOST}",
                "N=sub; while a; do X=x$X; done; cd $N; here": "sub",
                "N=sub; while a; do X=x$X; N=$X; done; cd $N; here": f". {LOST} sub",
            }
        )

    def test_a_loop_over_many_files_keeps_the_glob(self) -> None:
        for number in range(MOST_VALUES + 1):
            (self.project / f"many-{number}").touch()
        placed = placed_commands(parse("for x in many*; do here $x; done"), str(self.project))
        texts = {expand(placed[-1].program.args[0], shell) for shell in placed[-1].shells}
        self.assertEqual(texts, {"many*"})

    def test_a_loop_may_climb_to_the_root(self) -> None:
        deep = self.project / "sub/deep"
        climbed = {self.shown(str(folder)) for folder in (deep, *deep.parents)}
        found = self.folders("cd sub/deep; while a; do cd ..; done; here")
        self.assertEqual(set(found.split()), climbed)

    def test_functions(self) -> None:
        self.assert_runs_in(
            {
                "f() { cd sub; }; here": ".",
                "f() { cd sub; }; f; here": "sub",
                "f() { cd sub; }; F; here": "sub",  # a disk that ignores case is not asked
                "f() { return; cd sub; }; f; here": ".",
                "f() { cd sub; return; }; f; here": "sub",
                "f() { here; }; cd sub; f": ". sub",
                "cd() { :; }; cd sub; here": ".",
                "() { cd sub; }; here": "sub",
                "return; here": ".",
                "if a; then f() { cd sub; }; fi; f; here": ". sub",
            }
        )
        self.assertIn(LOST, self.folders("f() { cd sub; cd ..; f; }; f; here"))

    def test_an_alias_may_be_left_alone(self) -> None:
        self.assert_runs_in({"alias x='cd sub'\nx\nhere": ". sub"})


class LimitTest(FolderCase):
    def test_states_past_the_limit_become_one_lost_folder(self) -> None:
        for number in range(MOST_SHELLS + 5):
            (self.project / f"d{number}").mkdir()
        moves = "".join(f"if a; then cd {self.project}/d{n}; fi; " for n in range(MOST_SHELLS + 5))
        (here,) = placed_commands(parse(moves + "here"), str(self.project))[-1:]
        self.assertEqual(len(here.shells), MOST_SHELLS)
        self.assertIn(None, {shell.folder for shell in here.shells})

    def test_a_script_of_too_many_steps_cannot_be_read(self) -> None:
        loops = "while a; do " * 20 + "if b; then cd ..; fi; pushd sub" + "; done" * 20
        with self.assertRaises(UnreadableError):
            self.folders(loops)

    def test_a_script_handed_on_too_often_cannot_be_read(self) -> None:
        with self.assertRaises(UnreadableError):
            self.folders("eval eval eval eval here")


class ExpansionTest(FolderCase):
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


class PlacedTest(FolderCase):
    def test_every_command_is_placed_once_however_often_it_runs(self) -> None:
        placed = placed_commands(parse("for x in 1 2; do a; done; b"), str(self.project))
        names = [each.program.name for each in placed]
        self.assertEqual(sorted(names), ["", "a", "b"])
        self.assertTrue(all(isinstance(each.program.args, tuple) for each in placed))

    def test_a_remote_script_is_not_followed_here(self) -> None:
        self.assertEqual(self.folders("ssh host 'cd sub; here'"), "")
        self.assertIsInstance(parse("here")[0].pipelines[0][1].commands[0], Simple)


if __name__ == "__main__":
    unittest.main()
