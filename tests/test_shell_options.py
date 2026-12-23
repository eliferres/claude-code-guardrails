from __future__ import annotations

import unittest

from claude_code_guardrails.shell_options import git_arguments, rm_arguments


class SpellingTest(unittest.TestCase):
    def test_rm_options_become_one_sorted_cluster(self) -> None:
        for written, read in {
            "-r -f x": "-fr x",
            "-Rf x": "-fr x",
            "x -v --force --recursive": "-frv x",
            "--rec --f x": "-fr x",
            "--recursive=no x": "-r x",
            "--ver x": "x",  # --verbose or --version: rm refuses it
            "--no-preserve-root x": "x",
            "--nonsense x": "x",
            "-r -- -f x": "-r -- -f x",
            "- x": "- x",
            "x y": "x y",
        }.items():
            with self.subTest(written):
                self.assertEqual(rm_arguments(written.split()), read.split())

    def test_git_push_options_are_named_and_refspecs_read(self) -> None:
        for written, read in {
            "push -f origin main": "push --force origin main",
            "push -fu origin main": "push --force -u origin main",
            "push origin +main": "push --force origin main",
            "push origin :main": "push --delete origin main",
            "push -d origin main": "push --delete origin main",
            "push origin +a :b": "push --force --delete origin a b",
            "push origin + : x": "push origin + : x",
            "push --force-with-lease origin main": "push --force-with-lease origin main",
            "push -fu -- origin +main": "push --force -u -- origin main",
            "-C repo --git-dir g --no-pager push -f": "push --force",
        }.items():
            with self.subTest(written):
                self.assertEqual(git_arguments(written.split()), read.split())

    def test_other_git_commands_keep_their_arguments(self) -> None:
        for written, read in {
            "add -Av": "add -A -v",
            "stage -A": "add -A",
            "commit -am x": "commit -am x",
            "--version": "",
            "": "",
        }.items():
            with self.subTest(written):
                self.assertEqual(git_arguments(written.split()), read.split())
