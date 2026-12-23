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
_RM_LONG = (
    *_RM_LETTERS,
    "--help",
    "--no-preserve-root",
    "--one-file-system",
    "--preserve-root",
    "--version",
)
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
_NEEDS_NO_FORCE = re.compile(r"clean\.requireforce=(?:0|false|no|off)", re.IGNORECASE)
# The long options of the subcommands whose options are respelled.
_GIT_LONG = {
    "add": (
        "--all", "--chmod", "--dry-run", "--edit", "--force", "--ignore-errors",
        "--ignore-missing", "--ignore-removal", "--intent-to-add", "--interactive", "--no-all",
        "--no-ignore-removal", "--patch", "--pathspec-file-nul", "--pathspec-from-file",
        "--refresh", "--renormalize", "--sparse", "--update", "--verbose",
    ),
    "clean": ("--dry-run", "--exclude", "--force", "--interactive", "--quiet"),
    "push": (
        "--all", "--atomic", "--branches", "--delete", "--dry-run", "--exec", "--follow-tags",
        "--force", "--force-if-includes", "--force-with-lease", "--ipv4", "--ipv6", "--mirror",
        "--porcelain", "--progress", "--prune", "--push-option", "--quiet", "--receive-pack",
        "--recurse-submodules", "--repo", "--set-upstream", "--signed", "--tags", "--thin",
        "--verbose", "--verify",
    ),
    "reset": (
        "--hard", "--intent-to-add", "--keep", "--merge", "--mixed", "--patch",
        "--pathspec-file-nul", "--pathspec-from-file", "--quiet", "--recurse-submodules",
        "--refresh", "--soft",
    ),
}  # fmt: skip
_SAME = {"--branches": "--all", "--no-ignore-removal": "--all"}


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
    return _RM_LETTERS.get(_full(name, _RM_LONG), "")


def _full(option: str, names: tuple[str, ...]) -> str:
    """A long option by its whole name. rm and git take any beginning that fits only one."""
    name, equals, value = option.partition("=")
    fits = [each for each in names if each.startswith(name)] if len(name) > 2 else []
    known = name if name in fits or len(fits) != 1 else fits[0]
    return _SAME.get(known, known) + equals + value


def git_arguments(args: list[str]) -> list[str]:
    """git's arguments from the subcommand on, with the options a rule may name respelled."""
    place = 0
    while place < len(args) and args[place].startswith("-"):
        place += 2 if args[place] in _GIT_VALUES else 1
    settings, subcommand, rest = args[:place], args[place : place + 1], args[place + 1 :]
    name = "add" if subcommand == ["stage"] else "".join(subcommand)
    if name not in _GIT_LONG:
        return subcommand + rest
    end = rest.index("--") if "--" in rest else len(rest)
    options = [_full(arg, _GIT_LONG[name]) if arg[:2] == "--" else arg for arg in rest[:end]]
    if name in ("add", "push"):
        options = [each for arg in options for each in _letters(arg)]
    if name == "clean" and any(map(_NEEDS_NO_FORCE.fullmatch, settings)):
        options.insert(0, "-f")
    rest = options + rest[end:]
    return [name, *(_push_arguments(rest) if name == "push" else rest)]


def _letters(arg: str) -> list[str]:
    """`-fu` as `-f -u`. What follows an o is its value: `-foci.skip` is `-f -oci.skip`."""
    if not re.match(r"-[A-Za-z0-9]{2}", arg):
        return [arg]
    letters, option, value = arg[1:].partition("o")
    return [f"-{letter}" for letter in letters] + ([f"-{option}{value}"] if option else [])


def _push_arguments(args: list[str]) -> list[str]:
    """push's arguments with --force and --delete written out, whichever way they came.

    A refspec forces its own branch with a leading + and deletes it with a leading
    colon; the branch keeps its name, so a rule can still see that it is main.
    --force-with-lease stays as it is: it is the safe form.
    """
    options, rest = set(), []
    for arg in args:
        if arg in ("-f", "--force") or (arg.startswith("+") and len(arg) > 1):
            options.add("--force")
        elif arg in ("-d", "--delete") or re.match(r":.", arg):
            options.add("--delete")
        else:
            rest.append(_refspec(arg))
            continue
        if arg[0] in "+:":
            rest.append(_refspec(arg[1:]))
    return sorted(options, reverse=True) + rest


def _refspec(written: str) -> str:
    """A refspec with its branch by the full name, or --all for `:` and `refs/heads/*`."""
    if written.startswith("-"):
        return written
    source, colon, target = written.rpartition(":")
    if re.fullmatch(r"(?:refs/|(?:refs/)?heads/)?\*", target) or (colon and not target):
        return "--all"
    return source + colon + re.sub(r"^heads/", "refs/heads/", target)
