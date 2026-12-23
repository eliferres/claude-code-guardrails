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
            "push origin + : x": "push origin + --all x",
            "push -4f origin main": "push --force -4 origin main",
            "push -foci.skip origin main": "push --force -oci.skip origin main",
            "push -uo main origin x": "push -u -o main origin x",
            "push --del origin main": "push --delete origin main",
            "push --mirr": "push --mirror",
            "push --forc origin main": "push --forc origin main",  # which git refuses
            "push --force-w=main:1 x": "push --force-with-lease=main:1 x",
            "push -f origin heads/main": "push --force origin refs/heads/main",
            "push origin +x:heads/main": "push --force origin x:refs/heads/main",
            "push --force --branches": "push --force --all",
            "push -f origin refs/heads/*": "push --force origin --all",
            "push origin +heads/*:heads/*": "push --force origin --all",
            "push origin +:": "push --force origin --all",
            "push -f origin refs/heads/*:refs/old/*": (
                "push --force origin refs/heads/*:refs/old/*"
            ),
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
            "add --al": "add --all",
            "add --no-ignore-r": "add --all",
            "add --i x": "add --i x",
            "add -- --al": "add -- --al",
            "reset --ha": "reset --hard",
            "clean --fo -dx": "clean --force -dx",
            "-c clean.requireForce=false clean -dx": "clean -f -dx",
            "-c clean.requireForce=true clean -dx": "clean -dx",
            "commit -am x": "commit -am x",
            "--version": "",
            "": "",
        }.items():
            with self.subTest(written):
                self.assertEqual(git_arguments(written.split()), read.split())
