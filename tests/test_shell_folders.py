"""Which folder a command is found to run in, told by a last command that writes `here`."""

from __future__ import annotations

import os

from claude_code_guardrails.shell_folders import (
    MOST_SHELLS,
    MOST_VALUES,
    placed_commands,
)
from claude_code_guardrails.shell_parse import parse
from claude_code_guardrails.shell_state import expand
from claude_code_guardrails.shell_tree import Simple
from claude_code_guardrails.shell_words import UnreadableError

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
                "PWD=/; cd sub; here": "sub",
                "PWD=/; cd $PWD; here": os.path.relpath("/", self.project),
                "cd sub; OLDPWD=../tools; cd -; here": ". tools",  # zsh goes back, bash does not
                f"PWD={self.project}/tools; cd sub; cd -; here": ". tools",
                "cd sub; pushd deep; PWD=/; popd; here": "sub",
                "cd; here": "../home",
                "cd ~; here": "../home",
                "HOME=sub cd; here": "sub",
                "HOME=sub cd tools; cd; here": "../home",
                "cd sub >/dev/null; here": "sub",
                "cd /; here": os.path.relpath("/", self.project),
            }
        )

    def test_a_folder_that_may_not_be_entered_is_not(self) -> None:
        (self.project / "closed").mkdir(mode=0o600)
        self.assert_runs_in({"cd closed; here": "."})

    def test_a_cd_that_cannot_be_read_loses_the_folder(self) -> None:
        for text in (
            "cd $X; here", "cd $(a); here", "cd *; here", "cd sub tools; here", "cd -; here",
            "cd ~nobody; here", "cd +1; here", "pushd +1; here", "popd +1; here", ". a; here",
            "CDPATH=x cd sub; here", "eval a $b; here", "X=; cd $X; here", "X=; pushd $X; here",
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

    def test_the_way_back_from_an_unknown_folder_is_known(self) -> None:
        self.assert_runs_in(
            {
                "cd $X && cd - && here": ".",
                "cd $X && cd $OLDPWD && here": ".",
                "cd $X; cd -; here": f". {LOST}",  # the first cd may have failed
                "pushd $X; popd; here": ".",
                "pushd $X && pushd sub; popd; popd; here": ".",
            }
        )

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
                "exit 1 2; here": ".",  # too many arguments, so it does not exit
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
                "eval 'cd sub; a'; here": ". sub",  # a shell that cannot read it all stays
                "eval 'cd sub; a' && here": "sub",
                "source <(echo cd sub); here": "sub",
                "bash -c 'cd sub; here'": "sub",
            }
        )


class OneShellTest(FolderCase):
    def test_a_move_only_one_of_the_shells_makes_is_both(self) -> None:
        self.assert_runs_in(
            {
                "time cd sub; here": ". sub",
                "case a in a) time cd sub;; esac; here": ". sub",  # bash looks for a program
                "a | time cd sub; here": ". sub",  # zsh moves, bash looks for a program
                "command cd sub; here": ". sub",  # and here it is the reverse
                "command eval cd sub; here": ". sub",
                "/usr/bin/cd sub; here": ".",
                "/usr/bin/command cd sub; here": ".",
            }
        )

    def test_a_program_started_in_another_folder_is_somewhere(self) -> None:
        self.assert_runs_in(
            {
                "env -C sub sh -c here": LOST,
                "sudo --chdir=sub sh -c here": LOST,
                "env -C sub a; here": ".",
            }
        )


class ChildTest(FolderCase):
    def test_a_child_has_only_what_is_exported(self) -> None:
        self.assert_runs_in(
            {
                "V=sub; bash -c 'cd ./$V; here'": ". sub",
                "export V=sub; bash -c 'cd ./$V; here'": "sub",
                "V=sub; export V; bash -c 'cd ./$V; here'": "sub",
                "declare -x V=sub; bash -c 'cd ./$V; here'": "sub",
                "V=sub bash -c 'cd ./$V; here'": "sub",
                "HOME=/; bash -c 'cd; here'": os.path.relpath("/", self.project),
                "cd() { :; }; bash -c 'cd sub; here'": ". sub",
            }
        )

    def test_a_trap_runs_where_its_shell_ends(self) -> None:
        self.assert_runs_in(
            {
                "trap here EXIT; cd sub": ". sub",
                "trap here EXIT; if a; then cd sub; exit; fi; cd tools": ". sub tools",
                "(trap here EXIT; cd sub); cd tools": ". sub",
                "bash -c 'trap here EXIT; cd sub'; cd tools": ". sub",
                "f() { trap 'cd sub' EXIT; }; f; here": ". sub",  # zsh runs it as f returns
                "f() { trap 'cd sub' EXIT; }; here": ".",
                "f() { trap 'cd ..' EXIT; }; cd sub/deep; f; f; here": ". sub sub/deep",
                "trap 'trap here EXIT' EXIT; cd sub": ". sub",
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
                "for x in *.none; do exit; done; here": ".",  # with nullglob it never runs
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

    def test_a_longer_loop_still_keeps_the_shape_of_its_names(self) -> None:
        names = " ".join(f"a{number}/b" for number in range(MOST_VALUES))
        for words, texts in {
            f"{{1..{MOST_VALUES}}} -5 tools/a.sh x $V": {"[0-9-]*", "tools/*", "*", None},
            f"{names} c": {"*"},
        }.items():
            placed = placed_commands(parse(f"for x in {words}; do here $x; done"), "/")
            found = {expand(placed[-1].program.args[0], shell) for shell in placed[-1].shells}
            self.assertEqual(found, texts)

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
                "cd() { :; }; builtin cd sub; here": "sub",
                "cd() { :; }; command cd sub; here": ". sub",
                "cd() { :; }; noglob cd sub; here": ".",
                "f() { cd sub; }; a | time f; here": ". sub",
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


class PlacedTest(FolderCase):
    def test_every_command_is_placed_once_however_often_it_runs(self) -> None:
        placed = placed_commands(parse("for x in 1 2; do a; done; b"), str(self.project))
        names = [each.program.name for each in placed]
        self.assertEqual(sorted(names), ["", "a", "b"])
        self.assertTrue(all(isinstance(each.program.args, tuple) for each in placed))

    def test_a_remote_script_is_not_followed_here(self) -> None:
        self.assertEqual(self.folders("ssh host 'cd sub; here'"), "")
        self.assertIsInstance(parse("here")[0].pipelines[0][1].commands[0], Simple)
