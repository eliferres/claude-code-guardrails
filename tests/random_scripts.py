"""Random shell scripts that move between folders and write files, and a tree to run them in.

The guard reads a script; a shell runs it. These scripts let a test ask whether the
two agree: run one in a throwaway project, and if a protected file changed, the
guard had better have refused it. Every script names files of that project only, and
the project lies deep enough in its own folder that no `cd ..` here climbs out of it.
"""

from __future__ import annotations

import os
import random
import select
import shlex
import shutil
import signal
import subprocess
from contextlib import suppress

LONGEST = 60  # seconds for one script; the slowest takes two, on an idle machine
PROTECTED = ["guardrails.json", "tools/*"]
_DEPTH = "a/b/c/d/e/f/g/h/i/j/k/l"
_FILES = ("guardrails.json", "tools/a.sh", "tools/b.sh", "notes/n.txt", "sub/deep/n.txt", "new")

_FOLDERS = [
    "notes", "tools", "sub", "sub/deep", "..", "../tools", "link", "nowhere", "$V", '"$V"',
    "./tools", '"$PWD/tools"', "sub/../tools", "to*s", "'t'ools", "~/../tools", "$OLDPWD", "-",
    "", "-P link", "link/..", "$(pwd)/tools", "../notes", "made/here", "t*/",
]  # fmt: skip
_TARGETS = [
    "guardrails.json", "../guardrails.json", "../../guardrails.json", "tools/a.sh", "a.sh",
    "../tools/a.sh", "notes/n.txt", "n.txt", "out", "$V", "$V/a.sh", '"$PWD"/guardrails.json',
    "$PWD/a.sh", "guard*.json", "guard{rails,ed}.json", "./a.sh", "link/../../guardrails.json",
    "to*/a.sh", "$OLDPWD/a.sh", "~/../guardrails.json", "tools/new.sh", "'guardrails.json'",
    "guardrails\\.json", "$(pwd)/guardrails.json", "${V}/b.sh", ".//tools//a.sh", "to*s", "to*s/",
    '"$V/"', "$V*",
]  # fmt: skip
_WRITES = [
    "echo x > {target}", "echo x >> {target}", "echo x >| {target}", "> {target}",
    "echo x | tee {target}", "echo x | tee -a out {target}", "cp ~/../new {target}",
    "cp -f ~/../new {target}", "mv -f ~/../new {target}", "rm -f {target}", "rm {target}",
    "ln -sf nothing {target}", "install ~/../new {target}", "dd if=/dev/null of={target}",
    "sed -i.old s/a/b/ {target}", "cat <<E > {target}\nbody\nE\n", "exec 3> {target}; exec 3>&-",
    "perl -pi -e s/a/b/ {target}", "echo x 2>&1 >{target}", "echo x &> {target}",
    "mv {target} out", "cp -R ~/../new {target}", "echo ~/../new | xargs -I@ cp @ {target}",
    "command cp ~/../new {target}", "/bin/cp ~/../new {target}", "sort -o {target} ~/../new",
]  # fmt: skip
_ASSIGNS = [
    "V={value}", "V={value}", "export V={value}", "V='{value}'", "V=",
    "unset V", "V=$V/{value}", "cd() {{ :\n}}", "IFS=/", "alias z='cd {value}'\nz",
    "alias z='true; cd {value}'; z", "alias z=echo\nz x > {value}", "PWD={value}",
    "OLDPWD=$PWD/{value}", "V+=/{value}", "V=$(echo {value})", "V=${{V:-{value}}}",
    "V=${{W-$V/{value}}}", "shopt -s nullglob 2>/dev/null || setopt nullglob",
    "a[1 << 2]={value}",
]  # fmt: skip
_CHANGES = ["mkdir -p made/here", "rm -r sub", "mv notes moved", "mkdir nowhere", "rm -r nowhere"]
_TESTS = ["true", "false", "[ -f guardrails.json ]", "[ -d tools ]", "cd tools", "cd nowhere"]
_VALUES = ["tools", "guardrails.json", "notes", "$PWD/tools", "..", "../guardrails.json"]


class Scripts:
    """One random script for each seed."""

    def __init__(self, seed: int) -> None:
        self._random = random.Random(seed)
        self._functions: list[str] = []
        self._loops = 0
        self._flat = [self._move, self._write, self._move, self._assign, self._change]
        self._nesting = [
            self._joined, self._joined, self._nested, self._branch, self._loop, self._handed,
            self._function, self._call,
        ]  # fmt: skip

    def script(self) -> str:
        """A few lines, the last of which is a write."""
        lines = [self._line(2) for _ in range(self._random.randint(1, 4))]
        return "\n".join(["V=notes", *lines, self._write(0)])

    def _line(self, deep: int) -> str:
        choices = [*self._flat, *(self._nesting if deep else [])]
        return self._random.choice(choices)(deep - 1)

    def _move(self, _: int) -> str:
        if self._random.random() < 0.08:
            return "popd"
        verb = self._random.choice(
            [
                *["cd"] * 6,
                *["pushd"] * 2,
                "command cd",
                "builtin cd",
                "V=x cd",
                "time cd",
                "env cd",
                "/usr/bin/cd",
                "command eval cd",
            ]
        )
        ending = self._random.choice([""] * 6 + ["2>/dev/null", "> out", "# tools"])
        return f"{verb} {self._random.choice(_FOLDERS)} {ending}".rstrip()

    def _write(self, _: int) -> str:
        return self._random.choice(_WRITES).format(target=self._random.choice(_TARGETS))

    def _assign(self, _: int) -> str:
        return self._random.choice(_ASSIGNS).format(value=self._random.choice(_VALUES))

    def _change(self, _: int) -> str:
        return self._random.choice(_CHANGES)

    def _joined(self, deep: int) -> str:
        operator = self._random.choice([" && ", " || ", "; ", " | ", " & wait; "])
        first, second = self._line(deep), self._line(deep)
        if first.endswith("\n"):  # a heredoc's end line stands alone
            return first + second
        return first + operator + second

    def _nested(self, deep: int) -> str:
        opened, closed = self._random.choice(
            [
                *[("{ ", "\n}"), ("( ", "\n)"), ("! ", ""), ("time ", ""), (': "$(', '\n)"')],
                *[("{ ", "\n} > $V"), ("( ", "\n) >> tools/a.sh"), ("cat <<E\n$(", "\n)\nE\n")],
                *[("((", "\n); (true))"), (": $((", "\n); (true))")],
            ]
        )
        return opened + self._line(deep) + closed

    def _branch(self, deep: int) -> str:
        yes, no = self._line(deep), self._line(deep)
        if self._random.random() < 0.3:
            return f"case $V in tools) {yes}\n;; *) {no}\n;; esac"
        test = self._random.choice(["", "", "! "]) + self._random.choice(_TESTS)
        return f"if {test}; then {yes}\nelse {no}\nfi"

    def _loop(self, deep: int) -> str:
        test = self._random.choice(_TESTS)
        self._loops += 1
        count = f"n{self._loops}"
        head = self._random.choice(
            [
                "for i in 1 2",
                "for V in notes tools",
                "for V in tools guardrails.json",
                "for V in to*s n*",
                "for V in */",
                "for V in {1..40} t*",
                "for V in {1..200} tools",
                "for V in *.none",
                f"{count}=0; while [ $(({count}+=1)) -lt 3 ] && {test}",
                f"{count}=0; until [ $(({count}+=1)) -gt 2 ] || {test}",
            ]
        )
        return f"{head}; do {self._line(deep)}\ndone"

    def _function(self, deep: int) -> str:
        body = self._line(deep)
        name = f"f{len(self._functions)}"
        self._functions.append(name)
        head = self._random.choice([f"{name}() {{", f"{name}() {{", f"function {name} {{"])
        return f"{head} {body}\n}}"

    def _call(self, _: int) -> str:
        others = [":", "break", "continue", "return", "exit"]
        return self._random.choice([*self._functions * 3, *others])

    def _handed(self, deep: int) -> str:
        inner = self._line(deep)
        quoted = shlex.quote(inner)
        backquoted = inner.replace("\\", "\\\\").replace("`", "\\`")
        return self._random.choice(
            [
                f"eval {quoted}",
                f"bash -c {quoted}",
                f"bash <<'S'\n{inner}\nS\n",
                f"printf '%s\\n' {quoted} | bash",
                f"find . -maxdepth 0 -exec sh -c {quoted} \\;",
                f"env bash -c {quoted}",
                f"trap {quoted} EXIT",
                f"echo x | xargs -I@ sh -c {quoted}",
                f": `{backquoted}\n`",
                f"cat <<'S' | sh\n{inner}\nS\n",
                f"sh <<< {quoted}",
                f"V={self._random.choice(_VALUES)} bash -c {quoted}",
                f"{{ echo {quoted}; }} | sh",
                f'bash -c "$(printf %s {quoted})"',
                f"source /dev/stdin <<'S'\n{inner}\nS\n",
                f"bash <(cat <<'S'\n{inner}\nS\n)",
            ]
        )


def make_tree(base: str) -> str:
    """The project, made afresh in an otherwise empty folder; returns where it is."""
    project = os.path.join(os.path.realpath(base), _DEPTH)
    shutil.rmtree(os.path.join(base, "a"), ignore_errors=True)
    for folder in ("tools", "notes", "sub/deep", "home"):
        os.makedirs(os.path.join(project, folder))
    for name in _FILES:
        with open(os.path.join(project, name), "w", encoding="utf-8") as handle:
            handle.write(f"{name} as it was\n")
    os.symlink("sub/deep", os.path.join(project, "link"))
    return project


def protected_state(project: str) -> dict[str, str]:
    """What the protected files hold, to compare before and after."""
    paths = [os.path.join(project, "guardrails.json")]
    for folder, _, files in os.walk(os.path.join(project, "tools")):
        paths += [os.path.join(folder, name) for name in files]
    return {path: _held(path) for path in paths}


def _held(path: str) -> str:
    if os.path.islink(path):
        return "link to " + os.readlink(path)
    if not os.path.isfile(path):
        return "gone"
    with open(path, encoding="utf-8", errors="replace") as handle:
        return handle.read()


def changes_protected(shell: list[str], script: str, base: str) -> bool:
    """Whether running the script in a fresh tree changes a protected file."""
    project = make_tree(base)
    before = protected_state(project)
    ended, held = os.pipe()  # every process the script starts holds the second end
    process = subprocess.Popen(
        [*shell, "-c", script],
        cwd=project,
        env={"HOME": os.path.join(project, "home"), "PATH": "/usr/bin:/bin", "PWD": project},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        pass_fds=[held],
        start_new_session=True,
    )
    os.close(held)
    all_ended, _, _ = select.select([ended], [], [], LONGEST)
    if not all_ended:
        with suppress(OSError):  # they may have ended just now
            os.killpg(process.pid, signal.SIGKILL)
        select.select([ended], [], [], 5)
    process.wait()
    os.close(ended)
    return protected_state(project) != before
