"""The syntax guard: parse a script as a Write or Edit would leave it."""

from __future__ import annotations

import ast
import os
import re
import shutil
import subprocess
import sys
import warnings
from typing import Any

from .config import Config, project_dir
from .hook import Call, Refusal
from .path_rules import matched_pattern
from .shell_parse import parse
from .shell_tree import Command, Heredoc, heredocs_of
from .shell_words import UnreadableError, plain

PARSE_SECONDS = 5
NEWEST_PYTHON = 20

# `python3 -c '` followed by its body, with any flags (and one flag value) between.
_PYTHON_C = re.compile(r"python(?:3(?:\.[0-9]+)?)?\s+(?:-[A-Za-z]+(?:\s+[^-\s'\"]\S*)?\s+)*-c\s+'")
_PYTHON = re.compile(r"python(?:3(?:\.[0-9]+)?)?")
_PARSE = "import ast, sys; ast.parse(sys.stdin.buffer.read())"


def guard(call: Call, config: Config) -> Refusal | None:
    """Refuses a write that would leave a shell or Python file that does not parse."""
    if not call.path or call.tool not in ("Write", "Edit", "MultiEdit"):
        return None
    patterns = config.section("syntax_check").strings("paths")
    if not matched_pattern(call.path, patterns, project_dir()):
        return None
    text = file_after(call)
    problem = None if text is None else syntax_problem(call.path, text)
    if problem is None:
        return None
    return Refusal(
        "unparseable",
        f"BLOCKED by syntax-guard: this {call.tool} would leave {call.path} unparseable.\n"
        f"  {problem}\n"
        "  instead: make the change so the whole file parses after it. A hook that does not\n"
        "  parse fails on every call that runs it, including the call that would fix it.",
    )


def file_after(call: Call) -> str | None:
    """The text the file would hold once the call lands.

    None when the tool itself will refuse it (old_string missing, or found more than
    once without replace_all), which is that tool's refusal to make, not this guard's.
    """
    if call.tool == "Write":
        content = call.inputs.get("content")
        return content if isinstance(content, str) else None
    text = _file_now(call.path)
    edits = call.inputs.get("edits") if call.tool == "MultiEdit" else [call.inputs]
    for edit in edits if isinstance(edits, list) else []:
        text = _edited(text, edit) if isinstance(edit, dict) else None
        if text is None:
            return None
    return text


def _file_now(path: str) -> str | None:
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.read()
    except (OSError, UnicodeDecodeError):
        return None


def _edited(text: str | None, edit: dict[str, Any]) -> str | None:
    old, new, everywhere = edit.get("old_string"), edit.get("new_string"), edit.get("replace_all")
    if not isinstance(old, str) or not isinstance(new, str):
        return None
    if not old:  # an empty old_string makes the file
        return None if text else new
    if text is None or old not in text or (text.count(old) > 1 and not everywhere):
        return None
    return text.replace(old, new, -1 if everywhere else 1)


def syntax_problem(path: str, text: str) -> str | None:
    """What stops a script from parsing, or None: it parses, or is no script this guard reads."""
    kind = _script_kind(path, text)
    if kind == "py":
        return _python_error(text)
    if kind is None or not shutil.which(kind):
        return None  # with no zsh here to ask, better silent than parsed as the wrong shell
    result = subprocess.run(
        [kind, "-n", "/dev/stdin"],
        input=text.encode("utf-8", "replace"),
        capture_output=True,
        timeout=PARSE_SECONDS,
        check=False,
    )
    if result.returncode != 0:
        said = result.stderr.decode("utf-8", "replace").replace("/dev/stdin", path)
        return f"{kind} -n: {' '.join(said.strip().splitlines()[-3:])}"
    return _embedded_problem(text)


def _script_kind(path: str, text: str) -> str | None:
    """bash, zsh, py, or None for a file this guard does not parse.

    A zsh shebang wins over a .sh name: zsh syntax such as glob qualifiers is not bash.
    """
    extension = os.path.splitext(path)[1]
    first = text.split("\n", 1)[0] if text.startswith("#!") else ""
    if extension == ".zsh" or re.search(r"\bzsh\b", first):
        return "zsh"
    if extension in (".sh", ".bash"):
        return "bash"
    if extension == ".py" or "python" in first:
        return "py"
    return "bash" if re.search(r"\b(?:ba)?sh\b", first) else None


# Python, in a file of its own or inside a shell script.


def _python_error(text: str) -> str | None:
    """Why Python cannot parse the text, unless a newer Python on this machine can."""
    if "\0" in text:
        return f"python line {_line_of(text, text.index(chr(0)))}: a null byte"
    source = text.encode("utf-8", "replace")  # as bytes, for only those may open with a BOM
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # an odd escape such as "\d" is not an error
            ast.parse(source)
    except SyntaxError as error:
        problem = f"python line {error.lineno or 1}: {error.msg}"
        return None if _parses_in_newer_python(source) else problem
    return None


def _parses_in_newer_python(source: bytes) -> bool:
    """The python3 that runs the guard may be older than the one the script is for."""
    for minor in range(NEWEST_PYTHON, sys.version_info.minor, -1):
        python = shutil.which(f"python3.{minor}")
        if python:
            result = subprocess.run(
                [python, "-I", "-W", "ignore", "-c", _PARSE],
                input=source,
                capture_output=True,
                timeout=PARSE_SECONDS,
                check=False,
            )
            return result.returncode == 0
    return False


def _embedded_error(body: str) -> str | None:
    """Why Python embedded in a script cannot be parsed.

    A body inside a double-quoted shell string (an eval or ssh argument, or test
    data) reaches Python only after the shell drops its backslash escapes, so it
    gets a second reading that way before it counts as broken.
    """
    error = _python_error(body)
    if error and '\\"' in body:
        unescaped = body.replace('\\"', '"').replace("\\$", "$").replace("\\\\", "\\")
        return error if _python_error(unescaped) else None
    return error


def _embedded_problem(script: str) -> str | None:
    """Python inside a shell file that will not run as written.

    bash -n cannot see it: to bash a single-quoted body is just a string, and an
    apostrophe in it ends that string early. With an even quote count the file still
    passes bash -n, and the Python runs cut off at the apostrophe.
    """
    # The two legal ways to write an apostrophe inside single quotes ('\'' and
    # '"'"') read as one ordinary character, as the shell would join them.
    script = script.replace("'\"'\"'", "_").replace("'\\''", "_")
    try:
        heredocs = [each for each in heredocs_of(parse(script)) if each[1].start >= 0]
    except UnreadableError:
        heredocs = []
    return _dash_c_problem(script, heredocs) or _heredoc_problem(script, heredocs)


def _line_of(script: str, position: int) -> int:
    return script.count("\n", 0, position) + 1


def _dash_c_problem(script: str, heredocs: list[tuple[Command, Heredoc]]) -> str | None:
    for match in _PYTHON_C.finditer(script):
        end = script.find("'", match.end())
        before = script[script.rfind("\n", 0, match.start()) + 1 : match.start()]
        # Inside a heredoc body the text is data for that body's reader.
        inside = any(
            each.start <= match.start() < each.start + len(each.body) for _, each in heredocs
        )
        if end < 0 or inside or before.lstrip().startswith("#"):
            continue
        body = script[match.end() : end]
        last_line = body.rsplit("\n", 1)[-1]
        if _is_apostrophe(last_line, script[end + 1 :]):
            return (
                f"line {_line_of(script, end)}: an apostrophe inside the single-quoted python3 -c "
                "body ends the shell string early, so Python would run only up to "
                f"{last_line.strip()[-40:]!r}. Reword it without the apostrophe, or move the "
                "Python into a quoted heredoc."
            )
        error = _embedded_error(body)
        if error:
            return (
                f"the python3 -c body opening at line {_line_of(script, match.start())} does not "
                f"compile ({error})"
            )
    return None


def _is_apostrophe(before: str, after: str) -> bool:
    """Whether the quote that ends a body for the shell is an apostrophe in the text of the body.

    `before` is the line up to it. A body that really ends there is followed by a blank, a
    newline or an operator, so a letter means an apostrophe inside a word. One after a word
    (the users' files) can only stand in a comment. There the sentence goes on after it, or
    the quote that was meant to end the body stands at the start of a later line. Arguments
    may follow a body as well, and there the next quote on the line opens a word.
    """
    if re.match(r"\w", after):
        return True
    in_comment = "#" in re.sub(r'"(?:\\.|[^"\\])*"', "", before)
    between, closing, _ = after.partition("'")
    goes_on = re.match(r"[ \t]+[A-Za-z]", between) or re.search(r"\n[ \t]*$", between)
    opens_word = re.fullmatch(r"[^\n]*[ \t=]", between)
    return in_comment and bool(closing and goes_on and not opens_word)


def _heredoc_problem(script: str, heredocs: list[tuple[Command, Heredoc]]) -> str | None:
    for command, heredoc in heredocs:
        # Only a quoted delimiter: the shell expands the body of an unquoted one first.
        if heredoc.expands or not _python_runs_input(command):
            continue
        body = re.sub(r"(?m)^\t+", "", heredoc.body) if heredoc.strips_tabs else heredoc.body
        error = _embedded_error(body)
        if error:
            return (
                f"the Python in heredoc {heredoc.delimiter} opening at line "
                f"{_line_of(script, heredoc.start - 1)} does not compile ({error})"
            )
    return None


def _python_runs_input(command: Command) -> bool:
    """Whether a command runs its input as Python: `python3 -`, not `python3 tool.py`."""
    words = [plain(word.text) for word in command.words]
    for place, word in enumerate(words):
        if _PYTHON.fullmatch(os.path.basename(word)):
            options = [each for each in words[place + 1 :] if each != "-u"]
            return not options or options[0] == "-"
    return False
