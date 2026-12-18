"""Reading a shell command the way the shell would: words, operators, redirects,
the command word in one spelling, and the folder each command runs in."""

import glob
import os
import re
import shlex
from typing import Dict, FrozenSet, Iterator, List, NamedTuple, Optional, Set, Tuple

from .git_rules import canonical_git_args


# A heredoc body is data for the command that reads it, not more commands: a body
# line such as `> rules/x.md` must not read as a redirect. `<<<` is a here-string.
# This finds the operator; heredoc_word reads the delimiter after it.
HEREDOC = re.compile(r"(?<!<)<<(?!<)-?")
REDIRECT = re.compile(r"[0-9]*(?:&>>|&>|>>|>\||>&|>|<<<|<<-|<<|<&|<>|<)")
OPERATORS = ("&&", "||", "|&", ";;", ";", "|", "&", "(", ")", "`", "\n")
HOME = os.path.expanduser("~")

class Heredoc(NamedTuple):
    start: int         # where its << stands on the opener line
    delimiter: str     # the end line, quotes and backslashes removed
    quoted: bool       # any quote or backslash in the word: the body is not expanded
    strip_tabs: bool   # <<- : leading tabs are dropped from the body and the end line


def heredoc_word(line: str, i: int) -> Tuple[str, bool, int]:
    """The delimiter word starting at `i` (after any blanks) as the shell reads it:
    every character up to an unquoted blank or operator, with quotes and
    backslashes removed. -> (delimiter, quoted, index after the word)."""
    out: List[str] = []
    quoted, n = False, len(line)
    while i < n and line[i] in " \t":
        i += 1
    while i < n and line[i] not in " \t;&|<>()":
        c = line[i]
        if c == "\\" and i + 1 < n:
            out.append(line[i + 1])
            quoted, i = True, i + 2
        elif c in "'\"":
            end = line.find(c, i + 1)
            end = n if end < 0 else end
            body = line[i + 1:end]
            out.append(re.sub(r'\\([$`"\\])', r"\1", body) if c == '"' else body)
            quoted, i = True, end + 1
        else:
            out.append(c)
            i += 1
    return "".join(out), quoted, i


def ends_heredoc(line: str, opener: Heredoc) -> bool:
    """The shell ends a body only at a line exactly equal to the delimiter."""
    return (line.lstrip("\t") if opener.strip_tabs else line) == opener.delimiter


def arithmetic_end(line: str, start: int) -> int:
    """The index after the )) closing the (( at `start`, or the end of the line."""
    depth = 0
    for i in range(start, len(line)):
        depth += {"(": 1, ")": -1}.get(line[i], 0)
        if depth == 0:
            return i + 1
    return len(line)


def heredoc_openers(line: str) -> List[Heredoc]:
    """The heredoc openers on one line. A << inside quotes or a comment is text: read
    as an opener, it would swallow the real commands after it as a body."""
    openers: List[Heredoc] = []
    quote, i = "", 0
    starts = {match.start(): match for match in HEREDOC.finditer(line)}
    while i < len(line):
        c = line[i]
        if quote:
            if c == "\\" and quote == '"':
                i += 1
            elif c == quote:
                quote = ""
        elif c == "\\":
            i += 1
        elif c in "'\"":
            quote = c
        elif c == "#" and (i == 0 or line[i - 1] in " \t;&|("):
            break
        elif line.startswith("((", i):
            i = arithmetic_end(line, i)  # $(( )) and (( )): a << there is a shift
            continue
        elif i in starts:
            operator = starts[i]
            delimiter, quoted, i = heredoc_word(line, operator.end())
            if delimiter:
                openers.append(Heredoc(operator.start(), delimiter, quoted, operator.group() == "<<-"))
            continue
        i += 1
    return openers


def strip_heredoc_bodies(command: str) -> str:
    """The command without its heredoc bodies. A body that never ends runs to the
    end of the command, as in the shell; its opener line is kept either way."""
    kept: List[str] = []
    pending: List[Heredoc] = []
    for line in command.split("\n"):
        if pending:
            if ends_heredoc(line, pending[0]):
                pending.pop(0)
            continue
        kept.append(line)
        pending.extend(heredoc_openers(line))
    return "\n".join(kept)


ANSI_C_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b",
                  "f": "\f", "v": "\v", "\\": "\\", "'": "'", '"': '"', "?": "?"}


def ansi_c_word(command: str, start: int) -> Tuple[str, int]:
    """The text of the $'...' word whose $ is at `start`, and the index after it.
    Unlike '...', it takes backslash escapes, so \\' does not end it."""
    out, i, n = [], start + 2, len(command)
    while i < n:
        c = command[i]
        if c == "'":
            return "".join(out), i + 1
        if c == "\\" and i + 1 < n:
            nxt = command[i + 1]
            numeric = re.match(r"x([0-9A-Fa-f]{1,2})|([0-7]{1,3})", command[i + 1:])
            if nxt in ANSI_C_ESCAPES:
                out.append(ANSI_C_ESCAPES[nxt])
                i += 2
            elif numeric:
                hex_digits, octal = numeric.groups()
                out.append(chr(int(hex_digits, 16) if hex_digits else int(octal, 8)))
                i += 1 + len(numeric.group())
            else:
                out.append(c + nxt)
                i += 2
            continue
        out.append(c)
        i += 1
    raise ValueError("unclosed $' quote")


def shell_tokens(command: str) -> List[Tuple[str, str]]:
    """Split a command into ("word" | "op" | "redirect", text) the way the shell
    would: quotes and backslashes removed from words, operators and redirects kept
    apart even when written without spaces (`echo x>f`). Raises ValueError on an
    unclosed quote. `$(` opens a group like `(`, so a substitution's inner command
    is read as a command of its own."""
    tokens: List[Tuple[str, str]] = []
    word: List[str] = []
    in_word = False

    def flush() -> None:
        nonlocal word, in_word
        if in_word:
            tokens.append(("word", "".join(word)))
        word, in_word = [], False

    i, n = 0, len(command)
    while i < n:
        c = command[i]
        if c in " \t\r":
            flush()
            i += 1
        elif c == "\\":
            if command.startswith("\\\n", i):
                i += 2
                continue
            word.append(command[i + 1:i + 2])
            in_word = True
            i += 2
        elif c == "'":
            end = command.find("'", i + 1)
            if end < 0:
                raise ValueError("unclosed single quote")
            word.append(command[i + 1:end])
            in_word = True
            i = end + 1
        elif c == '"':
            i += 1
            while i < n and command[i] != '"':
                if command[i] == "\\" and i + 1 < n and command[i + 1] in '"\\$`':
                    i += 1
                word.append(command[i])
                i += 1
            if i >= n:
                raise ValueError("unclosed double quote")
            in_word = True
            i += 1
        elif c == "$" and command.startswith("$'", i):
            text, i = ansi_c_word(command, i)
            word.append(text)
            in_word = True
        elif c == "#" and not in_word:
            end = command.find("\n", i)
            i = n if end < 0 else end
        elif c == "$" and re.match(r"\$(IFS\b|\{IFS\})", command[i:]):
            flush()  # unquoted $IFS expands to a separator: rm${IFS}-rf is two words
            i += 4 if command.startswith("$IFS", i) else 6
        elif c == "$" and command.startswith("$(", i):
            flush()
            tokens.append(("op", "("))
            i += 2
        else:
            match = REDIRECT.match(command, i) if (not in_word or c in "<>") else None
            if match:
                flush()
                tokens.append(("redirect", match.group()))
                i = match.end()
                continue
            op = next((op for op in OPERATORS if command.startswith(op, i)), None)
            if op:
                flush()
                tokens.append(("op", op))
                i += len(op)
                continue
            word.append(c)
            in_word = True
            i += 1
    flush()
    return tokens


ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
# Words that run the command after them. Each maps to its options that take a
# value, so that value is not read as the command.
WRAPPERS = {
    "command": set(), "builtin": set(), "nohup": set(), "time": set(),
    "exec": {"-a"}, "nice": {"-n"}, "env": {"-u", "-C", "-S", "-P"},
    "sudo": {"-u", "-g", "-C", "-D", "-h", "-p", "-U", "-T", "-r", "-t"},
}
# The shell's reserved words. In command position each one opens or closes a
# group, a branch or a loop, or negates what follows, and the next word is the
# command: read as the command name, `{` would hide the rm in `{ rm -r x -f; }`.
RESERVED_WORDS = {"{", "}", "!", "if", "then", "else", "elif", "fi", "do", "done", "while", "until"}


def normalized_tokens(tokens: List[Tuple[str, str]]) -> List[Tuple[str, str]]:
    """The tokens with every command word in one spelling: wrappers (env, command,
    sudo...) and leading VAR=value words dropped, the directory stripped (/bin/rm),
    the name lowercased (a case-insensitive filesystem runs RM as rm), and an alias
    defined earlier in the same command replaced by its value, and a brace list in
    the command word expanded. A reserved word in
    command position ({, if, do, !...) becomes a separator. Arguments are left
    exactly as written."""
    out: List[Tuple[str, str]] = []
    queue = list(tokens)
    aliases: Dict[str, str] = {}
    at_start, wrapper, head, expansions = True, None, "", 0
    while queue:
        kind, text = queue.pop(0)
        if kind != "word":
            out.append((kind, text))
            if kind == "op":
                at_start, wrapper, head = True, None, ""
            elif queue and queue[0][0] == "word":
                out.append(queue.pop(0))  # a redirect's target is never the command word
            continue
        if not at_start:
            if head == "alias" and "=" in text:
                name, value = text.split("=", 1)
                aliases[name.lower()] = value
            out.append((kind, text))
            continue
        if wrapper is not None and text.startswith("-"):
            if text in WRAPPERS[wrapper] and queue and queue[0][0] == "word":
                queue.pop(0)
            continue
        if ASSIGNMENT.match(text):
            continue
        if text in RESERVED_WORDS and wrapper in (None, "time"):  # time is a reserved word too
            out.append(("op", text))  # a separator: the next word starts a command
            wrapper = None
            continue
        if "{" in text:
            # The shell brace-expands a command word too: {rm,-rf,x} runs rm -rf x.
            # The words go back on the queue to be read from the start.
            words = brace_expansions(text)
            if words != [text]:
                queue[0:0] = [("word", word) for word in words]
                continue
        if re.search(r"[*?[]", text):
            # The shell globs a command word too: /bin/r[m] runs /bin/rm, and any
            # further matches become its first arguments.
            matches = sorted(glob.glob(text))
            if matches:
                text = matches[0]
                queue[0:0] = [("word", match) for match in matches[1:]]
        name = os.path.basename(text).lower()
        if name in WRAPPERS:
            wrapper = name
            continue
        if name in aliases and expansions < 20:  # bounded: an alias may name itself
            expansions += 1
            queue[0:0] = shell_tokens(aliases[name])
            continue
        out.append((kind, name))
        at_start, wrapper, head = False, None, name
    return out


def command_tokens(command: str) -> List[Tuple[str, str]]:
    return normalized_tokens(shell_tokens(strip_heredoc_bodies(command)))


RM_LONG_FLAGS = {"--recursive": "r", "--force": "f", "--dir": "d", "--verbose": "v",
                 "--interactive": "i"}
# Every long option GNU rm has: it takes any prefix that names exactly one of them.
RM_LONG_OPTIONS = sorted(RM_LONG_FLAGS) + ["--help", "--no-preserve-root", "--one-file-system",
                                           "--preserve-root", "--version"]


def rm_long_flag(arg: str) -> str:
    """The short letter for an rm long option, written in full or as any
    unambiguous prefix (--rec is --recursive; --v is --verbose or --version)."""
    name = arg.split("=", 1)[0]
    if name in RM_LONG_FLAGS:
        return RM_LONG_FLAGS[name]
    named = [option for option in RM_LONG_OPTIONS if option.startswith(name)]
    return RM_LONG_FLAGS.get(named[0], "") if len(named) == 1 else ""
SHELLS = {"sh", "bash", "zsh", "dash", "ksh"}
INTERPRETERS = SHELLS | {"eval", "source", ".", "node", "perl", "ruby"}
EXEC_LAUNCHERS = {
    "find", "xargs", "parallel", "ssh", "watch", "timeout", "strace", "ltrace",
    "su", "doas", "runuser", "setsid", "script", "expect", "docker", "podman",
    "kubectl", "tmux", "screen", "flock", "entr", "caffeinate", "at", "batch",
    "osascript",
}
PROSE_CHARS = set(" \t\n|;&<>()")
PIPELINE_BREAK_OPS = {";", "&&", "||", "&", "(", ")", "`", "\n"} | RESERVED_WORDS
PIPE_OPS = {"|", "|&"}


def is_interpreter(name: str) -> bool:
    return name in INTERPRETERS or bool(re.fullmatch(r"python(?:\d+(?:\.\d+)*)?", name))


def _quote_arg(arg: str, *, strip_prose: bool, strip_plain: bool) -> str:
    if "$(" in arg or "`" in arg:
        return shlex.quote(arg)
    if strip_plain:
        return "''"
    if strip_prose and any(ch in PROSE_CHARS for ch in arg):
        return "''"
    return shlex.quote(arg)


def canonical_rm_args(args: List[str]) -> List[str]:
    """rm's arguments with every flag gathered into one sorted cluster in front:
    -r --force, -rv -f, --recursive -f and --rec --forc all become -fr (-frv),
    wherever they stood. -R is -r. Words after -- are operands, as rm reads them."""
    letters, rest, operands_only = set(), [], False
    for arg in args:
        if operands_only or arg == "-" or not arg.startswith("-"):
            rest.append(arg)
        elif arg == "--":
            operands_only = True
            rest.append(arg)
        elif arg.startswith("--"):
            letters.update(rm_long_flag(arg))
        else:
            letters.update(arg[1:].replace("R", "r"))
    return (["-" + "".join(sorted(letters))] if letters else []) + rest


def nested_script(name: str, args: List[str]) -> Optional[str]:
    """The command text a shell -c or eval will run, if this is one."""
    if name == "eval":
        return " ".join(args)
    if name in SHELLS:
        for index, arg in enumerate(args):
            if re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", arg) and index + 1 < len(args):
                return args[index + 1]
    return None


def render_command(words: List[str], depth: int, *, keep_args_for: Optional[Set[str]] = None,
                   pipes_to_exec: bool = False) -> str:
    name, args = words[0], words[1:]
    if name in ("rm", "git"):
        # The shell expands a brace list before either reads it: rm -{r,f} is rm -r -f.
        args = [word for arg in args for word in brace_expansions(arg)]
    if name == "rm":
        args = canonical_rm_args(args)
    elif name == "git":
        args = canonical_git_args(args)
    script = nested_script(name, args)
    keep_plain = (
        keep_args_for is None
        or pipes_to_exec
        or name in keep_args_for
        or name in EXEC_LAUNCHERS
        or is_interpreter(name)
    )
    strip_prose = (
        keep_args_for is not None
        and not pipes_to_exec
        and name not in EXEC_LAUNCHERS
        and not (is_interpreter(name) and script is None)
    )
    rendered_args = [
        _quote_arg(word, strip_prose=strip_prose, strip_plain=not keep_plain)
        for word in args
    ]
    text = " ".join([shlex.quote(name)] + rendered_args)
    if script:
        if depth >= 3:
            raise ValueError("nested script exceeds depth limit")
        inner = normalized_command(script, depth + 1, keep_args_for=keep_args_for)
        if inner is None:
            raise ValueError("unreadable nested script")
        if inner:
            text += " ; " + inner
    return text


def _segment_command_name(segment: List[Tuple[str, str]]) -> str:
    target_next = False
    for kind, text in segment:
        if kind == "word" and not target_next:
            return text
        target_next = kind == "redirect"
    return ""


def _render_segment(segment: List[Tuple[str, str]], depth: int, *,
                    keep_args_for: Optional[Set[str]], pipes_to_exec: bool) -> str:
    parts: List[str] = []
    words: List[str] = []
    target_next = False
    for kind, text in segment:
        if kind == "word" and not target_next:
            words.append(text)
            continue
        if words:
            parts.append(render_command(words, depth, keep_args_for=keep_args_for,
                                        pipes_to_exec=pipes_to_exec))
            words = []
        if kind == "word":
            parts.append(shlex.quote(text))  # a redirect's target
        else:
            parts.append(";" if text == "\n" else text)
        target_next = kind == "redirect"
    if words:
        parts.append(render_command(words, depth, keep_args_for=keep_args_for,
                                    pipes_to_exec=pipes_to_exec))
    return " ".join(parts)


def normalized_command(command: str, depth: int = 0, *,
                       keep_args_for: Optional[Set[str]] = None) -> Optional[str]:
    """The command rendered back to one line from its normalized tokens, so the
    configured rule patterns can be matched against executable commands without
    raw-text false positives. rm and git get their arguments in one spelling too,
    and the text a shell -c or eval runs is appended, read the same way. When
    keep_args_for is given, arguments to non-executing commands (not piped into a
    shell or interpreter) and multi-word quoted prose are scrubbed to '' while
    keeping command substitutions intact. None when the command does not parse."""
    try:
        tokens = command_tokens(command)
        out: List[str] = []
        pipeline: List[Tuple[Optional[str], List[Tuple[str, str]]]] = []
        current: List[Tuple[str, str]] = []
        pending_pipe: Optional[str] = None

        def flush_pipeline() -> None:
            nonlocal pipeline, current, pending_pipe
            if current:
                pipeline.append((pending_pipe, current))
                current, pending_pipe = [], None
            if not pipeline:
                return
            names = [_segment_command_name(seg) for _, seg in pipeline]
            for idx, (pipe_op, seg) in enumerate(pipeline):
                if pipe_op is not None:
                    out.append(pipe_op)
                downstream = names[idx + 1:]
                pipes_to_exec = any(
                    is_interpreter(n) or n in EXEC_LAUNCHERS for n in downstream if n
                )
                out.append(_render_segment(seg, depth, keep_args_for=keep_args_for,
                                           pipes_to_exec=pipes_to_exec))
            pipeline = []

        for kind, text in tokens:
            if kind == "op" and text in PIPELINE_BREAK_OPS:
                flush_pipeline()
                out.append(";" if text == "\n" else text)
            elif kind == "op" and text in PIPE_OPS:
                if current:
                    pipeline.append((pending_pipe, current))
                    current = []
                pending_pipe = text
            else:
                current.append((kind, text))
        flush_pipeline()
        return " ".join(out)
    except ValueError:
        return None


def reassigned_names(command: str) -> FrozenSet[str]:
    """$HOME and $TMPDIR are read from the guard's own environment, which is only
    right when the command does not set them itself (`TMPDIR=$HOME; rm -rf ...`).
    CDPATH, set anywhere, sends a relative cd to a folder this reading cannot name."""
    bare = re.sub(r"\$\{?(?:HOME|TMPDIR)\}?", "", command)
    names = {name for name in ("HOME", "TMPDIR") if re.search(r"\b%s\b" % name, bare)}
    if re.search(r"\bCDPATH\b", command) or os.environ.get("CDPATH"):
        names.add("CDPATH")
    return frozenset(names)


# More words than this from one brace list is a command built to hide something.
BRACE_LIMIT = 1024


def brace_expansions(word: str) -> List[str]:
    """The words the shell makes of one word by brace expansion: a{b,c}d is abd and
    acd, lists nest, and an alternative that comes out empty drops out. A range
    ({1..9}, {01..10..3}, {a..z}) makes each of its values. ${...} is a variable,
    not a list. Quotes are gone by the time a word is read here, so a
    quoted list is expanded too, which can only refuse more. Raises ValueError past
    BRACE_LIMIT words."""
    search = 0
    while True:
        start = next((i for i in range(search, len(word))
                      if word[i] == "{" and (i == 0 or word[i - 1] != "$")), None)
        if start is None:
            return [word]
        depth, commas, close = 0, [], None
        for i in range(start, len(word)):
            if word[i] == "{":
                depth += 1
            elif word[i] == "}":
                depth -= 1
                if depth == 0:
                    close = i
                    break
            elif word[i] == "," and depth == 1:
                commas.append(i)
        if close is None:  # unmatched: the shell leaves it, and reads on for a later list
            search = start + 1
            continue
        prefix, suffix = word[:start], word[close + 1:]
        if commas:
            cuts = [start] + commas + [close]
            words: List[str] = []
            for a, b in zip(cuts, cuts[1:]):
                words += brace_expansions(prefix + word[a + 1:b] + suffix)
                if len(words) > BRACE_LIMIT:
                    raise ValueError("a brace list of more than %d words" % BRACE_LIMIT)
            return [w for w in words if w]
        values = brace_range(word[start + 1:close])
        if values is not None:
            words = []
            for value in values:
                words += brace_expansions(prefix + value + suffix)
                if len(words) > BRACE_LIMIT:
                    raise ValueError("a brace list of more than %d words" % BRACE_LIMIT)
            return words
        search = start + 1  # {}, {word} or a malformed range: the shell leaves it as written


def brace_range(inner: str) -> Optional[List[str]]:
    """The values of a range written inside braces: 1..5, 05..1..2 (zero-padded,
    every second), a..e. None when the text is not a range."""
    numbers = re.fullmatch(r"(-?[0-9]+)\.\.(-?[0-9]+)(?:\.\.(-?[0-9]+))?", inner)
    letters = re.fullmatch(r"([A-Za-z])\.\.([A-Za-z])(?:\.\.(-?[0-9]+))?", inner)
    match = numbers or letters
    if not match:
        return None
    first, last, step = match.groups()
    step_size = abs(int(step or 1)) or 1
    if letters:
        a, b = ord(first), ord(last)
    else:
        a, b = int(first), int(last)
    if abs(b - a) // step_size + 1 > BRACE_LIMIT:
        raise ValueError("a brace range of more than %d values" % BRACE_LIMIT)
    values = range(a, b + 1, step_size) if a <= b else range(a, b - 1, -step_size)
    if letters:
        return [chr(value) for value in values]
    padded = any(re.match(r"-?0[0-9]", end) for end in (first, last))
    width = max(len(first), len(last)) if padded else 0
    return [str(value).zfill(width) if value >= 0 else "-" + str(-value).zfill(width - 1)
            for value in values]


def resolve_word(word: str, cwd: Optional[str], unreadable: FrozenSet[str] = frozenset()) -> Optional[str]:
    """A shell word as a real absolute path, or None when it depends on something
    this guard cannot see: a variable other than $HOME or $TMPDIR (or one of those
    the command sets itself), a brace list, ~user, or a relative path in a folder
    it does not know."""
    known = {"HOME": HOME, "TMPDIR": os.environ.get("TMPDIR")}
    path = word
    if re.match(r"~(/|$)", path) and "HOME" not in unreadable:
        path = HOME + path[1:]
    for name, value in known.items():
        if value and name not in unreadable:
            path = re.sub(r"\$\{%s\}|\$%s\b" % (name, name), lambda _: value, path)
    if not path or path.startswith("~") or re.search(r"[$`{}]", path):
        return None
    if not os.path.isabs(path):
        if cwd is None:
            return None
        path = os.path.join(cwd, path)
    return os.path.realpath(path)


def operands(args: List[str]) -> List[str]:
    return [arg for arg in args if not arg.startswith("-") or arg == "-"]


# Words after which a cd may or may not have run, or run somewhere this reading
# cannot see: a brace group or a branch hides it, eval and source run text the
# guard never parsed. Each one leaves the folder unknown. The reserved words
# arrive as separators, the rest as command names.
FOLDER_HIDING_WORDS = RESERVED_WORDS | {
    "for", "case", "esac", "select", "function", "[[", "eval", "source", ".",
    "pushd", "popd",
}


def folder_after(name: str, args: List[str], cwd: Optional[str], unreadable: FrozenSet[str]) -> Optional[str]:
    if name in FOLDER_HIDING_WORDS:
        return None
    if name != "cd":
        return cwd
    rest = operands(args)
    if not rest:
        return None if "HOME" in unreadable else HOME
    if "CDPATH" in unreadable and not re.match(r"[/~.$]", rest[0]):
        return None
    folder = resolve_word(rest[0], cwd, unreadable)
    return folder if folder and os.path.isdir(folder) else None  # a cd that fails leaves us guessing


def moved_places(args: List[str], places: Set[str], certain: bool,
                 unreadable: FrozenSet[str]) -> Set[str]:
    """The folders a command may be in after `cd <args>` (or `pushd <folder>`) from
    any of `places`. Outside every group and branch the cd surely ran; inside or
    after one it may not have, so the folders before it stay possible. A cd the
    guard cannot read leaves no folder it can name (the empty set)."""
    landed = {folder_after("cd", args, place, unreadable) for place in (places or {None})}
    if None in landed:
        return set()
    return {folder for folder in landed if folder} | (set() if certain else places)


def commands_in_folder(command: str, cwd: Optional[str]) -> Iterator[
        Tuple[str, List[str], List[Tuple[str, str]], Optional[str], FrozenSet[str]]]:
    """-> (name, args, [(redirect operator, its target)], folder it runs in, every
    folder it may run in) per simple command, with the command word in its
    normalized spelling. A `cd` into an existing folder moves the folder for the
    commands after it, until the end of the subshell it ran in. `pushd <folder>`
    moves it the same way, and popd returns to the folder before the matching
    pushd. After a group or branch, where a cd may or may not have run, the folder
    is unknown (None) but the folders it may be are still listed; after a move the
    guard cannot read (cd -, a variable, CDPATH, pushd +N, eval, source, any move
    inside a loop) that list is empty too. A move inside a function definition may
    run whenever the function is called, so it leaves the folder unknown for the
    rest of the command."""
    unreadable = reassigned_names(command)
    words: List[str] = []
    redirects: List[Tuple[str, str]] = []
    pending = None
    places: Set[str] = {cwd} if cwd else set()
    branched = False  # past a group or branch: a later move may not have run
    # Each open loop and function definition, named by what closes it. A loop runs
    # from its for/while/until/select through its condition ("loop" until its body
    # opens) to the "done" or "loop}" closing its body; a function from its name
    # ("function" until its body opens) to the "function}" closing it; "}" is a
    # group nested in either. A move inside a loop may run any number of times.
    frames: List[str] = []
    moved_in_function = False  # the folder is unknown from here on
    before_op = "\n"  # the operator before the command being read
    # The folder, and where it may be, before each pushd still open.
    pushed: List[Tuple[Optional[str], Set[str]]] = []
    # The folder, where it may be, and the pushd stack, outside each open subshell.
    outer: List[Tuple[Optional[str], Set[str], List[Tuple[Optional[str], Set[str]]]]] = []
    in_backtick = False
    tokens = command_tokens(command) + [("op", "\n")]
    for index, (kind, text) in enumerate(tokens):
        if kind == "redirect":
            pending = text
            continue
        if kind == "word":
            if pending is not None:
                redirects.append((pending, text))
                pending = None
            else:
                words.append(text)
            continue
        if text == "(" and len(words) == 1 and tokens[index + 1:index + 2] == [("op", ")")]:
            frames.append("function")  # name() opens a function definition
        if words or redirects:
            name, args = (words[0], words[1:]) if words else ("", [])
            if moved_in_function:
                cwd, places = None, set()
            yield name, args, redirects, cwd, frozenset(places)
            if name == "function":
                # `function f { cd ..; }` reads as one command: past the {, its
                # arguments are the first words of the body.
                body = args[args.index("{") + 1:] if "{" in args else []
                frames.append("function}" if body else "function")
                moved_in_function = moved_in_function or any(arg in ("cd", "pushd", "popd") for arg in body)
            if name in ("for", "select"):
                frames.append("loop")
            in_function = any(frame.startswith("function") for frame in frames)
            if frames and name in ("cd", "pushd", "popd"):
                cwd, places, pushed = None, set(), []  # it may run again, or at any call
                moved_in_function = moved_in_function or in_function
            elif name in ("cd", "pushd", "popd") and text in ("|", "|&"):
                pass  # piped into something: it runs in a subshell and moves nothing
            elif name in ("cd", "pushd") and (name == "cd" or len(args) == 1 and not re.match(r"[+-]", args[0])):
                # After ||, the move runs only if what came before it failed; at the
                # end of a pipeline it runs in a subshell in bash, in the shell in zsh.
                maybe = before_op in ("||", "|", "|&")
                if name == "pushd":
                    pushed.append((cwd, set(places)))
                cwd = folder_after("cd", args, cwd, unreadable) if not maybe else None
                places = moved_places(args, places, not branched and not maybe, unreadable)
            elif name == "popd" and not args and pushed:
                maybe = before_op in ("||", "|", "|&")
                cwd, before = pushed.pop()
                cwd = cwd if not maybe else None
                places = before if not branched and not maybe else places | before
            elif name in ("pushd", "popd", "eval", "source", "."):
                # No folder, +N, -N or -n, or text the guard never parsed: lost.
                cwd, places, pushed = None, set(), []
            else:
                cwd = folder_after(name, args, cwd, unreadable)
                branched = branched or name in FOLDER_HIDING_WORDS
        words, redirects, pending = [], [], None
        before_op = text
        if text in FOLDER_HIDING_WORDS:
            cwd, branched = None, True
        if text in ("while", "until"):
            frames.append("loop")
        elif text in ("do", "{") and frames:
            if frames[-1] in ("loop", "function"):
                frames[-1] = "done" if text == "do" else frames[-1] + "}"
            else:
                frames.append("done" if text == "do" else "}")
        elif frames and (text == "done" and frames[-1] == "done"
                         or text == "}" and frames[-1] in ("}", "loop}", "function}")):
            frames.pop()
        opens = text == "(" or (text == "`" and not in_backtick)
        closes = text == ")" or (text == "`" and in_backtick)
        if text == "`":
            in_backtick = not in_backtick
        if opens:
            outer.append((cwd, set(places), list(pushed)))
        elif closes and outer:
            cwd, places, pushed = outer.pop()
