"""rm and git arguments in one spelling, so that one rule pattern sees every form.

`rm -r --forc x`, `rm x -Rf` and `rm --recursive -f x` all become `rm -fr x`, and
every way of forcing or deleting a branch with git push becomes --force or --delete.
"""

from __future__ import annotations

import re

_RM_LETTERS = {
    "--dir": "d",
    "--force": "f",
    "--interactive": "i",
    "--recursive": "r",
    "--verbose": "v",
}
# rm takes any prefix that names exactly one of its long options.
_RM_LONG = [
    *_RM_LETTERS,
    "--help",
    "--no-preserve-root",
    "--one-file-system",
    "--preserve-root",
    "--version",
]
# git's options before the subcommand that take the next word as their value.
_GIT_VALUES = {
    "--attr-source",
    "--config-env",
    "--exec-path",
    "--git-dir",
    "--namespace",
    "--super-prefix",
    "--work-tree",
    "-C",
    "-c",
}


def rm_arguments(args: list[str]) -> list[str]:
    """rm's arguments with every option in one sorted cluster in front.

    -R is -r. Words after -- are operands, as rm reads them.
    """
    letters: set[str] = set()
    rest: list[str] = []
    for place, arg in enumerate(args):
        if arg == "--":
            rest += args[place:]
            break
        if arg.startswith("--"):
            letters.update(_rm_letter(arg.partition("=")[0]))
        elif arg.startswith("-") and arg != "-":
            letters.update(arg[1:].replace("R", "r"))
        else:
            rest.append(arg)
    return (["-" + "".join(sorted(letters))] if letters else []) + rest


def _rm_letter(name: str) -> str:
    named = [name] if name in _RM_LONG else [each for each in _RM_LONG if each.startswith(name)]
    return _RM_LETTERS.get(named[0], "") if len(named) == 1 else ""


def git_arguments(args: list[str]) -> list[str]:
    """git's arguments from the subcommand on, with those of push and add respelled."""
    place = 0
    while place < len(args) and args[place].startswith("-"):
        place += 2 if args[place] in _GIT_VALUES else 1
    subcommand, rest = args[place : place + 1], args[place + 1 :]
    if subcommand == ["push"]:
        return subcommand + _push_arguments(rest)
    if subcommand in (["add"], ["stage"]):
        return ["add", *_split_clusters(rest)]
    return subcommand + rest


def _push_arguments(args: list[str]) -> list[str]:
    """push's arguments with --force and --delete written out, whichever way they came.

    A refspec forces its own branch with a leading + and deletes it with a leading
    colon; the branch keeps its name, so a rule can still see that it is main.
    --force-with-lease stays as it is: it is the safe form.
    """
    options, rest = set(), []
    for arg in _split_clusters(args):
        if arg in ("-f", "--force") or (arg.startswith("+") and len(arg) > 1):
            options.add("--force")
        elif arg in ("-d", "--delete") or re.match(r":.", arg):
            options.add("--delete")
        else:
            rest.append(arg)
            continue
        if arg[0] in "+:":
            rest.append(arg[1:])
    return sorted(options, reverse=True) + rest


def _split_clusters(args: list[str]) -> list[str]:
    """`-fu` as `-f -u`, up to a -- that ends the options."""
    split: list[str] = []
    for place, arg in enumerate(args):
        if arg == "--":
            return split + args[place:]
        if re.fullmatch(r"-[A-Za-z]{2,}", arg):
            split += [f"-{letter}" for letter in arg[1:]]
        else:
            split.append(arg)
    return split
