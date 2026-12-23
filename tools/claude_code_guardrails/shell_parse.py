"""Reads shell text into the tree of `shell_tree`, the way bash and zsh read it.

It does not give up on grammar. A script the shell would reject still names
commands, and zsh takes forms that bash does not, so where the text does not fit
the reader leaves an unclosed command in the tree and reads on. It raises
UnreadableError only where the words themselves cannot be told apart: a quote that
never closes, or more nesting or aliases than any real script holds.
"""

from __future__ import annotations

import re
from contextlib import suppress

from .shell_tree import Command, Compound, Heredoc, Line, Pipeline, Redirect, Script, Simple, Word
from .shell_words import UnreadableError, ansi_c, brace_expansions, clean, plain, quote

DEEPEST = 60
MOST_ALIASES = 200

_BLANKS = re.compile(r"(?:[ \t\r]|\\\n|\$IFS(?![A-Za-z0-9_])|\$\{IFS[^}\n]*\})+")
_COMMENT = re.compile(r"#[^\n]*")
_RUN = re.compile(r"[^ \t\r\n;&|<>()'\"\\$`]+")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|[0-9@*#?!$-]")
_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\[[^]]*\])?\+?=")
_REDIRECT = re.compile(
    r"(?:[0-9]+|\{[A-Za-z_][A-Za-z0-9_]*\})?"
    r"(<<<|<<-?|<>|<&|<(?!\()|&>>?[|!]?|>>?&[|!]?|>>?[|!]?(?!\())"
)
_OPERATOR = re.compile(r"&&|\|\||;;&|;;|;&|;\||\|&|\||&[|!]?|;|\)")
_NO_ARGUMENTS = re.compile(r"[ \t]*\([ \t]*\)")
_COPROCESS_NAME = re.compile(r"[ \t]*[A-Za-z_][A-Za-z0-9_]*[ \t]+(?=[{(])")
_BACKTICKS = re.compile(r"`([^`\\]*(?:\\.[^`\\]*)*)`", re.DOTALL)
_ANSI_C = re.compile(r"\$'([^'\\]*(?:\\.[^'\\]*)*)'", re.DOTALL)
_IN_BRACKETS = re.compile(r"'[^']*'|\"[^\"\\]*(?:\\.[^\"\\]*)*\"|\\.|[()\[\]]", re.DOTALL)
_SUBSCRIPT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\[")

# What a run of plain text stops at inside "...", a heredoc body and ${...}, by
# the character that ends each, and what a backslash there still escapes.
_LITERAL = {
    '"': re.compile(r'[^"\\$`]+'),
    "": re.compile(r"[^\\$`]+"),
    "}": re.compile(r"[^}\\$`\"']+"),
}
_ESCAPABLE = {'"': '"\\$`\n', "": "\\$`\n"}

# In command position these end the script being read; the command they belong to
# takes them from there.
_CLOSERS = {"then", "elif", "else", "fi", "do", "done", "esac", "}"}
_PREFIXES = {"!", "time", "coproc"}
_ENDS = (";", "&", "&!", "&|")
_CLAUSE_ENDS = (";;", ";&", ";;&", ";|")


def parse(text: str) -> Script:
    """The script a piece of shell text holds. Raises UnreadableError."""
    return _Reader(clean(text), {}, 0).whole()


class _Reader:
    """One pass over the text, from `at` on; `pending` heredocs wait for their line to end."""

    def __init__(self, text: str, aliases: dict[str, str], depth: int) -> None:
        self.text = text
        self.at = 0
        self.aliases = aliases
        self.spliced: dict[str, int] = {}  # each alias used: how much text followed it
        self.splices = 0
        self.depth = depth
        self.substitutions = 0
        self.braces = 0
        self.pending: list[Heredoc] = []
        self.apart = False  # reading text taken out of its place, so places in it mean nothing

    # Scripts, lines and pipelines.

    def whole(self) -> Script:
        """Every line of the text, past whatever closes nothing."""
        return self._lines_until("")

    def _lines_until(self, closer: str) -> Script:
        lines: list[Line] = []
        while True:
            lines.extend(self._script())
            if self.at >= len(self.text):
                return tuple(lines) if not closer else (*lines, _MISFIT)
            if closer and self._take(closer):
                return tuple(lines)
            lines.append(_MISFIT)
            self.at = self._stray_end()

    def _stray_end(self) -> int:
        operator = _OPERATOR.match(self.text, self.at) or _RUN.match(self.text, self.at)
        return operator.end() if operator else self.at + 1

    def _script(self) -> Script:
        """The lines before a closing word, a bracket or a ;; that ends them, left unread."""
        self.depth += 1
        if self.depth > DEEPEST:
            raise UnreadableError(f"commands nested more than {DEEPEST} deep")
        lines = []
        while True:
            self._newlines()
            line = self._line()
            if line is None:
                break
            lines.append(line)
        self.depth -= 1
        return tuple(lines)

    def _line(self) -> Line | None:
        pipelines: list[tuple[str, Pipeline]] = []
        joined = ""
        while True:
            pipeline = self._pipeline()
            if pipeline is None:
                break
            pipelines.append((joined, pipeline))
            joined = self._take("&&", "||")
            if not joined:
                break
            self._newlines()
        return Line(tuple(pipelines), self._take(*_ENDS)) if pipelines else None

    def _pipeline(self) -> Pipeline | None:
        prefixes = self._prefixes()
        command = self._command()
        if command is None:
            return Pipeline(prefixes, (), ()) if prefixes else None
        commands = [command]
        pipes: list[str] = []
        while True:
            pipe = self._take("|&", "|")
            if not pipe:
                return Pipeline(prefixes, tuple(commands), tuple(pipes))
            self._newlines()
            pipes.append(pipe)
            commands.append(self._command() or Compound("", closed=False))

    def _prefixes(self) -> tuple[str, ...]:
        prefixes: list[str] = []
        while True:
            prefix = self._take_word(_PREFIXES)
            if not prefix:
                return tuple(prefixes)
            prefixes.append(prefix)
            if prefix == "time":
                while self._take_word({"-p", "--"}):
                    pass
            name = _COPROCESS_NAME.match(self.text, self.at) if prefix == "coproc" else None
            self.at = name.end() if name else self.at

    # Commands.

    def _command(self) -> Command | None:
        """The command that starts here, or None at a word or operator that starts none."""
        self._splice_aliases()
        redirects = self._redirects()
        if self.text.startswith("(", self.at):
            return self._parenthesis(redirects)
        start = self.at
        word = self._word(assigns=True)
        if word is None or (word.bare and word.text in _CLOSERS):
            self.at = start
            return Simple((), redirects) if redirects else None
        opening = _OPENERS.get(word.text) if word.bare else None
        if opening:
            return self._ended(opening(self, word.text), redirects)
        if _NO_ARGUMENTS.match(self.text, self.at):
            return self._function((word,), redirects)
        if _opens_glued_group(word):
            self.at = start + 1
            return self._ended(self._group(), redirects)
        return self._simple(start, word, redirects)

    def _simple(self, start: int, first: Word, redirects: tuple[Redirect, ...]) -> Simple:
        words, found = [first], list(redirects)
        aliased = any(self._inside(alias, start) for alias in self.spliced)
        assigning = True
        while True:
            self._blanks()
            assigning = assigning and _ASSIGNMENT.match(words[-1].text) is not None
            if assigning:  # X=1 ll: the command is still to come, and may be an alias
                self._splice_aliases()
            redirect = self._redirect()
            if redirect:
                found.append(redirect)
                continue
            start = self.at
            word = self._word(assigning)
            if word is None:
                break
            if self._closes_group(word.text):
                self.at -= 1
                if self.at > start:
                    words.append(word._replace(text=word.text[:-1]))
                break
            words.append(word)
        self._define_aliases(words)
        return Simple(tuple(words), tuple(found), aliased)

    def _closes_group(self, text: str) -> bool:
        """zsh ends a group at any } that closes nothing else in its word: `{ echo hi }`."""
        return self.braces > 0 and text.endswith("}") and text.count("{") < text.count("}")

    def _ended(self, command: Compound, redirects: tuple[Redirect, ...]) -> Compound:
        return command._replace(redirects=redirects + self._redirects())

    def _parenthesis(self, redirects: tuple[Redirect, ...]) -> Command:
        if _NO_ARGUMENTS.match(self.text, self.at):
            return self._function((), redirects)
        end = self._arithmetic_end()
        if end:
            return self._ended(Compound("((", words=(self._arithmetic(end),)), redirects)
        self.at += 1
        body = self._lines_until(")")
        return self._ended(Compound("(", (("(", body),)), redirects)

    def _group(self, _: str = "{") -> Compound:
        body, closed = self._braced()
        kind = "{"
        if self._take_word({"always"}):  # zsh: { try } always { clean up }
            self._take_word({"{"})
            after, closed = self._braced()
            body += after
        return Compound(kind, ((kind, body),), closed=closed)

    def _braced(self) -> tuple[Script, bool]:
        self.braces += 1
        body = self._script()
        self.braces -= 1
        return body, bool(self._take_word({"}"}))

    def _if(self, opener: str) -> Compound:
        parts = [(opener, self._script())]
        while True:
            keyword = self._take_word({"then", "elif", "else"})
            if not keyword:
                break
            parts.append((keyword, self._script()))
        closed = len(parts) > 1 and bool(self._take_word({"fi"}))
        return Compound("if", tuple(parts), closed=closed)

    def _while(self, opener: str) -> Compound:
        return self._loop(opener, ((opener, self._script()),), ())

    def _for(self, opener: str) -> Compound:
        self._blanks()
        end = self._arithmetic_end()
        words = [self._arithmetic(end)] if end else self._names_and_words()
        return self._loop(opener, (), tuple(words))

    def _names_and_words(self) -> list[Word]:
        """The words of a for: `x in a b`, or `x (a b)` in zsh, where the body follows at once."""
        words: list[Word] = []
        while len(words) != 1 or not self._at_word({"do", "{"}):
            self._blanks()
            word = self._word()
            if word is None:
                break
            words.append(word)
            if word.text == "(0)":
                break
        return words

    def _repeat(self, opener: str) -> Compound:
        self._blanks()
        count = self._word()
        return self._loop(opener, (), (count,) if count else ())

    def _loop(
        self, kind: str, parts: tuple[tuple[str, Script], ...], words: tuple[Word, ...]
    ) -> Compound:
        self._take(";")
        self._newlines()
        opener = self._take_word({"do", "{"})
        if not opener:  # zsh runs the next command as the body; it is read as that next command
            return Compound(kind, parts, words, closed=False)
        if opener == "{":
            body, closed = self._braced()
        else:
            body = self._script()
            closed = bool(self._take_word({"done"}))
        return Compound(kind, (*parts, ("do", body)), words, closed=closed)

    def _case(self, opener: str) -> Compound:
        self._blanks()
        words = [self._word() or Word()]
        self._newlines()
        parts: list[tuple[str, Script]] = []
        end, closed = ";;", bool(self._take_word({"in"}))
        while closed and not self._take_word({"esac"}):
            words.extend(self._patterns())
            closed = bool(self._take(")"))
            parts.append((")" if end == ";;" else ";&", self._script()))
            end = self._take(*_CLAUSE_ENDS) or ";;"
            self._newlines()
            closed = closed and self.at < len(self.text)
        return Compound(opener, tuple(parts), tuple(words), closed=closed)

    def _patterns(self) -> list[Word]:
        patterns: list[Word] = []
        if self.text.startswith("(", self.at):
            self.at += 1
        while True:
            self._newlines()
            word = self._word()
            if word:
                patterns.append(word)
            elif not self._take("|", "||"):
                return patterns

    def _test(self, opener: str) -> Compound:
        """`[[ ... ]]`, where < > && || and brackets compare and group."""
        words: list[Word] = []
        while True:
            self._newlines()
            if self.at >= len(self.text):
                return Compound(opener, words=tuple(words), closed=False)
            if self._take_word({"]]"}):
                return Compound(opener, words=tuple(words))
            word = None if self.text[self.at] == "(" else self._word()
            if word:
                words.append(word)
            else:
                self.at += 1

    def _function_keyword(self, _: str) -> Compound:
        names = []
        while not self._at_word({"{"}):
            self._blanks()
            name = None if self.text.startswith("(", self.at) else self._word()
            if name is None:
                break
            names.append(name)
        return self._function(tuple(names), ())

    def _function(self, names: tuple[Word, ...], redirects: tuple[Redirect, ...]) -> Compound:
        """A definition, its body the command that follows; one with no name runs at once."""
        brackets = _NO_ARGUMENTS.match(self.text, self.at)
        self.at = brackets.end() if brackets else self.at
        self._newlines()
        body = self._command()
        lines = (Line((("", Pipeline((), (body,), ())),), ""),) if body else ()
        return Compound("function", (("function", lines),), names, redirects, closed=bool(body))

    # Redirects and heredocs.

    def _redirects(self) -> tuple[Redirect, ...]:
        found: list[Redirect] = []
        while True:
            self._blanks()
            redirect = self._redirect()
            if redirect is None:
                return tuple(found)
            found.append(redirect)

    def _redirect(self) -> Redirect | None:
        match = _REDIRECT.match(self.text, self.at)
        if match is None:
            return None
        self.at = match.end()
        operator = match.group(1)
        self._blanks()
        start = self.at
        target = self._word() or Word()
        if operator not in ("<<", "<<-"):
            return Redirect(operator, target)
        written = self.text[start : self.at]
        delimiter = written if target.scripts else plain(target.text)
        quoted = any(mark in written for mark in "'\"\\")
        heredoc = Heredoc(delimiter, not quoted, operator == "<<-")
        self.pending.append(heredoc)
        return Redirect(operator, target, heredoc)

    def _bodies(self) -> None:
        """Reads the bodies of the heredocs opened on the line that just ended."""
        for heredoc in self.pending:
            heredoc.start = -1 if self.apart else self.at
            tabs = "\t*" if heredoc.strips_tabs else ""
            glued = r"|(?=\))" if self.substitutions else ""  # bash ends `$(cat <<X` at `X)`
            last = rf"^{tabs}{re.escape(heredoc.delimiter)}(?:$\n?{glued})"
            end = re.compile(last, re.MULTILINE).search(self.text, self.at)
            heredoc.body = self.text[self.at : end.start() if end else len(self.text)]
            self.at = end.end() if end else len(self.text)
            if heredoc.expands:
                heredoc.scripts = self._run_by(heredoc.body)
        self.pending = []

    def _run_by(self, body: str) -> tuple[Script, ...]:
        """The scripts in a body the shell expands, up to one that never closes."""
        scripts: list[Script] = []
        with suppress(UnreadableError):  # the shell stops there too, after running the others
            self._inner(body).literal("", scripts)
        return tuple(scripts)

    # Words.

    def _word(self, assigns: bool = False) -> Word | None:
        """The word that starts here, or None at an operator, a blank or the end.

        One that `assigns` stands where the shell takes `name=value` as an assignment.
        """
        start = self.at
        scripts: list[Script] = []
        parts = [self._subscript(scripts)] if assigns else []
        while self.at < len(self.text):
            run = _RUN.match(self.text, self.at)
            if run:
                self.at = run.end()
                parts.append(run.group())
                continue
            reader = _PIECES.get(self.text[self.at])
            piece = reader(self, scripts) if reader else None
            if piece is None:
                break
            parts.append(piece)
        if self.at == start:
            return None
        text = "".join(parts)
        return Word(text, tuple(scripts), self.text[start : self.at] == text)

    def _subscript(self, scripts: list[Script]) -> str:
        """`a[1 << 2]` of an assignment, or nothing where it holds no blank and no operator.

        bash takes those as text up to the closing bracket. zsh ends the word there and
        runs what follows, so the inside is a script of this word as well.
        """
        opening = _SUBSCRIPT.match(self.text, self.at)
        end = self._closing(opening.end(), "[]") if opening else 0
        inside = self._inner(self.text[self.at : end])
        inside._word()
        if opening is None or inside.at == len(inside.text):
            return ""
        text = self.text[opening.end() : end - 1]
        scripts.append(self._inner(text).whole())
        self.at = end
        return opening.group() + quote(text) + "]"

    def _closing(self, start: int, pair: str) -> int:
        """The place after what closes a bracket opened before `start`, or 0 if nothing does."""
        still_open = 1
        for match in _IN_BRACKETS.finditer(self.text, start):
            still_open += {pair[0]: 1, pair[1]: -1}.get(match.group(), 0)
            if not still_open:
                return match.end()
        return 0

    def _single(self, _: list[Script]) -> str:
        end = self.text.find("'", self.at + 1)
        if end < 0:
            raise UnreadableError("unclosed single quote")
        text = self.text[self.at + 1 : end]
        self.at = end + 1
        return quote(text)

    def _double(self, scripts: list[Script]) -> str:
        self.at += 1
        return self.literal('"', scripts)

    def _backslash(self, _: list[Script]) -> str:
        escaped = self.text[self.at + 1 : self.at + 2]
        self.at += 1 + len(escaped)
        return "" if escaped == "\n" else quote(escaped or "\\")

    def _dollar(self, scripts: list[Script]) -> str | None:
        """An unquoted $: an expansion, a $'...' or $"..." string, or $IFS, which splits words."""
        if self.text.startswith("$'", self.at):
            return self._ansi_c()
        if self.text.startswith('$"', self.at):
            self.at += 2
            return self.literal('"', scripts)
        if _BLANKS.match(self.text, self.at):
            return None
        return self._expansion(scripts, quoted=False)

    def _ansi_c(self) -> str:
        match = _ANSI_C.match(self.text, self.at)
        if match is None:
            raise UnreadableError("unclosed $' quote")
        self.at = match.end()
        return quote(ansi_c(match.group(1)))

    def _backtick(self, scripts: list[Script], quoted: bool = False) -> str:
        match = _BACKTICKS.match(self.text, self.at)
        if match is None:
            raise UnreadableError("unclosed backtick")
        self.at = match.end()
        inner = re.sub(r"\\([\\$`\"])" if quoted else r"\\([\\$`])", r"\1", match.group(1))
        scripts.append(self._inner(inner).whole())
        return f"$({len(scripts) - 1})"

    def _bracket(self, scripts: list[Script]) -> str | None:
        """`(` inside a word: a zsh glob group or qualifier, or an array. `f()` ends the word."""
        if _NO_ARGUMENTS.match(self.text, self.at) and self.text[self.at - 1 : self.at] != "=":
            return None
        return self._nested("", scripts)

    def _process(self, scripts: list[Script]) -> str | None:
        """`<(...)` or `>(...)`; any other < or > ends the word."""
        if not self.text.startswith("(", self.at + 1):
            return None
        return self._nested(self.text[self.at], scripts)

    def _nested(self, sign: str, scripts: list[Script]) -> str:
        self.at += len(sign) + 1
        self.substitutions += 1
        scripts.append(self._lines_until(")"))
        self.substitutions -= 1
        return f"{sign}({len(scripts) - 1})"

    def _expansion(self, scripts: list[Script], quoted: bool) -> str:
        """What follows a $: `$(...)`, `$((...))`, `${...}`, a name, or nothing special."""
        following = self.text[self.at + 1 : self.at + 2]
        if following == "(":
            self.at += 1
            end = self._arithmetic_end()
            if end:
                word = self._arithmetic(end, scripts)
                return "$" + word.text
            self.at -= 1
            return self._nested("$", scripts)
        if following == "{":
            return self._parameter(scripts, quoted)
        name = _NAME.match(self.text, self.at + 1)
        self.at = name.end() if name else self.at + 1
        return "$" + quote(name.group()) if name else quote("$")

    def _parameter(self, scripts: list[Script], quoted: bool) -> str:
        self.at += 2
        if self.text[self.at : self.at + 1] in (" ", "\t", "\n", "|"):  # ${ command; } in bash 5.3
            body, closed = self._braced()
            scripts.append(body if closed else (*body, _MISFIT))
            return f"$({len(scripts) - 1})"
        return "${" + self.literal("}", scripts, quoted) + "}"

    def literal(self, stop: str, scripts: list[Script], quoted: bool = True) -> str:
        """The text up to `stop`, in which only $, ` and the odd backslash are special.

        `stop` is the closing `"` of a string, the } of a ${...}, or nothing for a
        heredoc body or arithmetic. Quotes work only inside a ${...}, and ' only
        in one that is not itself quoted.
        """
        parts: list[str] = []
        while True:
            run = _LITERAL[stop].match(self.text, self.at)
            if run:
                self.at = run.end()
                parts.append(quote(run.group()))
            char = self.text[self.at : self.at + 1]
            if char == stop:
                self.at += len(stop)
                return "".join(parts)
            if not char:
                raise UnreadableError(f"unclosed {'double quote' if stop == chr(34) else '${'}")
            parts.append(self._special(char, stop, scripts, quoted))

    def _special(self, char: str, stop: str, scripts: list[Script], quoted: bool) -> str:
        if char == "$":
            return self._expansion(scripts, quoted)
        if char == "`":
            return self._backtick(scripts, quoted=stop == '"')
        if char == "\\":
            escaped = self.text[self.at + 1 : self.at + 2]
            if escaped in _ESCAPABLE.get(stop, escaped):
                return self._backslash(scripts)
        elif char == '"':
            return self._double(scripts)
        elif not quoted:
            return self._single(scripts)
        self.at += 1
        return quote(char)

    # Arithmetic.

    def _arithmetic_end(self) -> int:
        """The place after the )) that closes the (( here, or 0 where there is none.

        `((a); (b))` opens two brackets and is no arithmetic: the one that closes the
        inner one is not followed at once by another.
        """
        if not self.text.startswith("((", self.at):
            return 0
        end = self._closing(self.at + 2, "()")
        return end + 1 if end and self.text.startswith(")", end) else 0

    def _arithmetic(self, end: int, scripts: list[Script] | None = None) -> Word:
        found = [] if scripts is None else scripts
        reader = self._inner(self.text[self.at + 2 : end - 2])
        inner = reader.literal("", found)
        self.at = end
        return Word(quote("((") + inner + quote("))"), tuple(found))

    # Between the words.

    def _inner(self, text: str) -> _Reader:
        """A reader for text that stands apart from this one: a backtick or a heredoc body."""
        reader = _Reader(text, self.aliases, self.depth + 1)
        reader.apart = True
        return reader

    def _blanks(self) -> None:
        """Steps over blanks and a comment, which starts only where a word would."""
        blanks = _BLANKS.match(self.text, self.at)
        self.at = blanks.end() if blanks else self.at
        comment = _COMMENT.match(self.text, self.at)
        self.at = comment.end() if comment else self.at

    def _newlines(self) -> None:
        self._blanks()
        while self.text.startswith("\n", self.at):
            self.at += 1
            if self.pending:
                self._bodies()
            self._blanks()

    def _take(self, *operators: str) -> str:
        """Steps over one of these operators, if it is the next thing, and returns it."""
        self._blanks()
        match = _OPERATOR.match(self.text, self.at)
        if match is None or match.group() not in operators:
            return ""
        self.at = match.end()
        return match.group()

    def _take_word(self, words: set[str]) -> str:
        """Steps over one of these words, if it is the next thing, and returns it."""
        self._blanks()
        run = _RUN.match(self.text, self.at)
        if run is None or run.group() not in words:
            return ""
        self.at = run.end()
        return run.group()

    def _at_word(self, words: set[str]) -> bool:
        self._blanks()
        run = _RUN.match(self.text, self.at)
        return run is not None and run.group() in words

    # Aliases.

    def _splice_aliases(self) -> None:
        """Puts the text an alias stands for in its place. Inside that text it is a plain word."""
        self._blanks()
        while self.aliases:
            run = _RUN.match(self.text, self.at)
            name = run.group() if run else ""
            if run is None or name not in self.aliases or self._inside(name, self.at):
                return
            self.splices += 1
            if self.splices > MOST_ALIASES:
                raise UnreadableError(f"more than {MOST_ALIASES} uses of an alias")
            self.spliced[name] = len(self.text) - run.end()
            self.text = self.text[: self.at] + self.aliases[name] + self.text[run.end() :]

    def _inside(self, alias: str, place: int) -> bool:
        """Whether a place in the text came from an alias, counted from the end that stays put."""
        return alias in self.spliced and len(self.text) - place > self.spliced[alias]

    def _define_aliases(self, words: list[Word]) -> None:
        if words[0].text != "alias":
            return
        for word in words[1:]:
            name, equals, value = word.text.partition("=")
            if equals:
                self.aliases[name] = plain(value)


_OPENERS = {
    "{": _Reader._group,
    "[[": _Reader._test,
    "case": _Reader._case,
    "for": _Reader._for,
    "function": _Reader._function_keyword,
    "if": _Reader._if,
    "repeat": _Reader._repeat,
    "select": _Reader._for,
    "until": _Reader._while,
    "while": _Reader._while,
}
_PIECES = {
    "'": _Reader._single,
    '"': _Reader._double,
    "\\": _Reader._backslash,
    "$": _Reader._dollar,
    "`": _Reader._backtick,
    "(": _Reader._bracket,
    "<": _Reader._process,
    ">": _Reader._process,
}
# Stands in the tree where something does not belong.
_MISFIT = Line((("", Pipeline((), (Compound("", closed=False),), ())),), "")


def _opens_glued_group(word: Word) -> bool:
    """zsh reads `{rm -r x}` as a group. {} is a word, and {a,b} is a brace list."""
    text = word.text
    return text.startswith("{") and not text.startswith("{}") and brace_expansions(text) == [text]
