"""The git pre-push secret scan."""

from __future__ import annotations

import fnmatch
import os
import re
import subprocess
import sys
from collections.abc import Iterable, Iterator
from typing import NamedTuple

from .config import DENY, program_name

# Credential shapes with a fixed vendor prefix or frame, after the public gitleaks
# rule set. A prefix makes a hit nearly certain, which is what lets a push be
# refused outright.
SECRET_SHAPES = [
    ("aws-access-key", re.compile(r"\b(?:A3T[A-Z0-9]|AKIA|ASIA|ABIA|ACCA)[A-Z2-7]{16}\b")),
    (
        "github-token",
        re.compile(
            r"\bgh[pousr]_[A-Za-z0-9]{36,}\b|\bgithub_pat_[A-Za-z0-9_]{82}\b"
            r"|\bghs_[0-9]+_eyJ[A-Za-z0-9_-]{10,}"  # an app's, with a JWT in it
        ),
    ),
    ("gitlab-token", re.compile(r"\bglpat-[A-Za-z0-9_-]{20}\b")),
    ("slack-token", re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}")),
    ("stripe-key", re.compile(r"\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{24,}\b")),
    ("anthropic-key", re.compile(r"\bsk-ant-(?:api|admin)[0-9]{2}-[A-Za-z0-9_-]{80,}")),
    (
        "openai-key",
        re.compile(
            r"\bsk-(?:proj|svcacct|admin)-[A-Za-z0-9_-]{40,}"
            r"|\bsk-[A-Za-z0-9]{20}T3BlbkFJ[A-Za-z0-9]{20}\b"
        ),
    ),
    ("google-api-key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("npm-token", re.compile(r"\bnpm_[A-Za-z0-9]{36}\b")),
    ("private-key", re.compile(r"-----BEGIN[ A-Z0-9_-]{0,100}PRIVATE KEY(?: BLOCK)?-----")),
    (
        "slack-webhook",
        re.compile(r"https://hooks\.slack\.com/(?:services|workflows)/[A-Za-z0-9+/]{30,}"),
    ),
    ("sendgrid-key", re.compile(r"\bSG\.[A-Za-z0-9_-]{22}\.[A-Za-z0-9_-]{43}\b")),
    ("huggingface-token", re.compile(r"\bhf_[A-Za-z]{34}\b")),
    ("pypi-token", re.compile(r"\bpypi-AgEIcHlwaS5vcmc[A-Za-z0-9_-]{50,}")),
    ("stripe-webhook-secret", re.compile(r"\bwhsec_[A-Za-z0-9]{32,}\b")),
]
# A name that says secret, assigned a literal of 16 or more key characters. The
# value must mix letters and digits, which keeps placeholders such as
# "your-api-key-here" and references such as ${DB_PASSWORD} out of it. An
# unquoted value that is a call or a dotted name (b64encode(raw), cfg.api_token)
# is code computing a secret, not a secret.
_GENERIC_SECRET = re.compile(
    r"(?:api[_-]?key|secret|token|passw(?:or)?d|access[_-]?key)[a-z0-9_.-]{0,100}"
    r"[\"']?\s*[:=]\s*([\"']?)([A-Za-z0-9_+/=.-]{16,})(.?)",
    re.IGNORECASE,
)
_DOTTED_NAME = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+")

# A push sends the commits themselves, not those a `git replace` shows in their place.
_GIT = ("git", "--no-replace-objects")
_LOG = (
    "log", "-p", "-U0", "--cc", "--text", "--no-renames", "--no-color", "--no-ext-diff",
    "--no-textconv",
    "--src-prefix=a/", "--dst-prefix=b/", "--diff-filter=ACMRT", "--format=commit %H",
)  # fmt: skip
_NO_COMMIT = re.compile(r"0+")
_ESCAPED = re.compile(rb"\\([0-7]{3}|.)")
_ESCAPES = {
    b"a": b"\a",
    b"b": b"\b",
    b"f": b"\f",
    b"n": b"\n",
    b"r": b"\r",
    b"t": b"\t",
    b"v": b"\v",
}


class Finding(NamedTuple):
    """A credential shape in a line a commit adds. The line itself is never kept."""

    ref: str
    path: str
    shape: str
    commit: str


class Added(NamedTuple):
    """A line that a commit adds to a file."""

    commit: str
    path: str
    text: str


def secret_shape(line: str) -> str | None:
    """The first credential shape in a line of text, or None."""
    for rule, shape in SECRET_SHAPES:
        if shape.search(line):
            return rule
    for quote, value, after in _GENERIC_SECRET.findall(line):
        expression = after in ("(", "[") or _DOTTED_NAME.fullmatch(value)
        mixed = re.search(r"[A-Za-z]", value) and re.search(r"[0-9]", value)
        if mixed and (quote or not expression):
            return "generic-secret"
    return None


def _git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [*_GIT, *args], capture_output=True, text=True, errors="replace", check=False
    )


def added_lines(revisions: list[str]) -> Iterator[Added]:
    """Every line each commit in the range adds, a merge's own changes included.

    Each commit is read on its own, so a key added and removed again before the push
    is still found: it is in the history the push publishes. Raises RuntimeError
    when git cannot read the range.
    """
    command = [*_GIT, *_LOG, *revisions, "--"]
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as log:
        assert log.stdout is not None and log.stderr is not None
        yield from _added_in(log.stdout)
        said = log.stderr.read().decode("utf-8", "replace").strip()
    if log.returncode != 0:
        raise RuntimeError(said or "git log failed")


def _added_in(diff: Iterable[bytes]) -> Iterator[Added]:
    """The added lines of a `git log -p`. One a merge adds itself has a + for every parent."""
    commit, path, parents, in_header = "", "", 1, False
    for line in diff:
        if line.startswith(b"commit "):
            commit, path, in_header = line[7:].decode().strip(), "", False
        elif line.startswith(b"diff --"):
            path, in_header = "", True
        elif in_header and line.startswith(b"+++ "):
            path = _file_name(line[4:].rstrip(b"\n"))
        elif line.startswith(b"@@"):
            parents, in_header = len(line) - len(line.lstrip(b"@")) - 1, False
        elif path and line[:parents] == b"+" * parents:
            added = line[parents:].replace(b"\0", b"")  # which UTF-16 has between its letters
            for text in re.split(r"[\r\n]", added.decode("utf-8", "replace")):
                yield Added(commit, path, text)


def _file_name(field: bytes) -> str:
    """The path in a +++ line: `b/name`, with a tab after one that holds a space, or quoted."""
    if field.startswith(b'"'):
        field = _ESCAPED.sub(_unescaped, field.rstrip(b"\t")[1:-1])
    else:
        field = field.rstrip(b"\t")
    return field[2:].decode("utf-8", "replace") if field.startswith(b"b/") else ""


def _unescaped(match: re.Match[bytes]) -> bytes:
    escape = match.group(1)
    return bytes([int(escape, 8) & 0xFF]) if len(escape) == 3 else _ESCAPES.get(escape, escape)


def _allowed_paths(top: str) -> list[str]:
    try:
        with open(os.path.join(top, ".secret-scan-allow"), encoding="utf-8") as handle:
            lines = [line.strip() for line in handle]
    except OSError:
        return []
    return [line for line in lines if line and not line.startswith("#")]


def _new_commits(local: str, remote_tip: str, remote: str) -> list[str]:
    """The revisions a push of `local` publishes to a remote.

    Only this remote's own tracking branches say what it already has: a commit on a
    private mirror is still new to a public remote. For a new branch, or a remote tip
    this clone has never seen, they are all there is to go by; a push to a bare URL
    has none and scans everything the pushed tip reaches.
    """
    if not _NO_COMMIT.fullmatch(remote_tip) and _git("cat-file", "-e", remote_tip).returncode == 0:
        return [f"{remote_tip}..{local}"]
    tracked = remote in _git("remote").stdout.split()
    return [local, *(["--not", f"--remotes={remote}"] if tracked else [])]


def _findings(pushed: list[str], remote: str, allowed: list[str]) -> set[Finding]:
    found = set()
    for line in pushed:
        fields = line.split()
        if len(fields) != 4 or _NO_COMMIT.fullmatch(fields[1]):
            continue  # a deleted ref publishes nothing new
        _, local, ref, remote_tip = fields
        for commit, path, text in added_lines(_new_commits(local, remote_tip, remote)):
            shape = secret_shape(text)
            if shape and not any(fnmatch.fnmatch(path, pattern) for pattern in allowed):
                found.add(Finding(ref, path, shape, commit[:10]))
    return found


def secret_scan(argv: list[str]) -> int:
    """The pre-push hook: exit 1 refuses the whole push.

    git runs it as `<hook> <remote name> <url>` and passes "<local ref> <local sha>
    <remote ref> <remote sha>" on stdin, one line for each ref being pushed.
    """
    top = _git("rev-parse", "--show-toplevel")
    if top.returncode != 0:
        sys.stderr.write(f"{program_name()}: not inside a git repository\n")
        return DENY
    remote = argv[0] if argv else ""
    try:
        found = _findings(
            sys.stdin.read().splitlines(), remote, _allowed_paths(top.stdout.rstrip("\n"))
        )
    except RuntimeError as error:
        sys.stderr.write(f"{program_name()}: cannot read the pushed commits: {error}\n")
        return DENY
    if not found:
        return 0
    lines = [
        f"  {ref}  {path}  ({shape}, commit {commit})\n"
        for ref, path, shape, commit in sorted(found)
    ]
    sys.stderr.write(
        "secret-scan: this push adds credential-shaped text. The values are not printed.\n"
        + "".join(lines)
        + "  A real key: take it out of every commit in this push (git rebase -i, or git commit\n"
        "  --amend for the last one), keep it in an environment variable or a secrets manager,\n"
        "  and rotate it if a copy has ever left this machine.\n"
        "  A fake key in a test fixture: list the path in .secret-scan-allow at the top of the\n"
        "  repository, one glob per line.\n"
    )
    return 1
