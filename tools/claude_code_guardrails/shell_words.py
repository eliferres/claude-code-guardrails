"""Shell words as text, with the characters a quote made literal kept apart.

`rm '*'` and `rm *` hold the same characters and do different things. Once its
quotes are gone, a word has to remember which of its special characters were
quoted, so `quote` stores each of those as a Unicode noncharacter, which no text
may hold, and a live one keeps its own code. Every later step can then use plain
string operations: a `{` it finds opens a brace list, and a `*` is a glob.

A substitution stands in the text as its place among the word's scripts:
`$(pwd)/a` is `$(0)/a`. A live round bracket never means anything else.
"""

from __future__ import annotations

import glob
import re
from typing import NamedTuple

SPECIAL = "{},*?[]~$()<>"
_QUOTED = {ord(char): 0xFDD0 + place for place, char in enumerate(SPECIAL)}
_PLAIN = {quoted: char for char, quoted in _QUOTED.items()}
_NEVER_TEXT = dict.fromkeys([0, *range(0xFDD0, 0xFDF0)], "\ufffd")
_LIVE_WILDCARDS = {_QUOTED[ord(char)]: char for char in "*?["}
_IN_GLOB = {
    quoted: f"[{chr(char)}]" if chr(char) in "*?[" else chr(char)
    for char, quoted in _QUOTED.items()
}

SUBSTITUTION = re.compile(r"([$<>=]?)\(([0-9]+)\)")
# Stands for text that only running the command would show.
UNKNOWN = "\ufffd"

_ANSI_C_ESCAPE = re.compile(
    r"\\(?:x([0-9A-Fa-f]{1,2})|u([0-9A-Fa-f]{1,4})|U([0-9A-Fa-f]{1,8})|([0-7]{1,3})|c(.)|(.))",
    re.DOTALL,
)
_ANSI_C_NAMED = dict(zip("abeEfnrtv", "\a\b\x1b\x1b\f\n\r\t\v"))

# More words than this from one brace list is a command built to hide something.
BRACE_LIMIT = 1024
_BRACE = re.compile(r"\$?\{|\}|,")
_NUMBERS = re.compile(r"(-?[0-9]{1,18})\.\.(-?[0-9]{1,18})(?:\.\.(-?[0-9]{1,18}))?")
_LETTERS = re.compile(r"([A-Za-z])\.\.([A-Za-z])(?:\.\.(-?[0-9]{1,18}))?")
_LONGEST_RANGE = 3 * 19 + 2 * 2


class UnreadableError(ValueError):
    """A command this reader cannot follow, and the reason."""


def clean(text: str) -> str:
    """The text a command arrives as, without a null or any character `quote` uses."""
    return text.translate(_NEVER_TEXT)


def quote(text: str) -> str:
    """Text whose special characters are only characters."""
    return text.translate(_QUOTED)


def plain(text: str) -> str:
    """The characters of a word, quoted or not."""
    return text.translate(_PLAIN)


def as_value(text: str) -> str:
    """A variable's value as an unquoted $name gives it: its wildcards are live again."""
    return text.translate(_LIVE_WILDCARDS)


def ansi_c(text: str) -> str:
    """What the inside of a $'...' string stands for once its escapes are read."""
    return clean(_ANSI_C_ESCAPE.sub(_ansi_c_character, text))


def _ansi_c_character(match: re.Match[str]) -> str:
    """What one backslash escape of a $'...' string stands for."""
    *numbers, control, single = match.groups()
    if control:
        return chr(ord(control.upper()) & 0x1F)
    if single:
        return _ANSI_C_NAMED.get(single, single if single in "\\'\"?" else match.group())
    digits = next(number for number in numbers if number)
    value = int(digits, 8 if numbers[3] else 16)
    return chr(value) if value < 0xD800 or 0xDFFF < value < 0x110000 else "\ufffd"


def is_glob(text: str) -> bool:
    """Whether the shell would expand the word against the files on disk."""
    return any(char in text for char in "*?[")


def glob_matches(text: str) -> list[str]:
    """The files a word's live wildcards match, in order; a quoted one is a character."""
    return sorted(glob.glob(text.translate(_IN_GLOB)))


class _BraceList(NamedTuple):
    start: int
    commas: list[int]
    end: int


def brace_expansions(word: str) -> list[str]:
    """The words the shell makes of one: a{b,c}d is abd and acd, {1..3} is 1, 2 and 3.

    Lists nest, and a word that comes out empty drops out. Raises UnreadableError past
    BRACE_LIMIT words.
    """
    if _first_list(word) is None:
        return [word]
    return [expanded for expanded in _expanded(word) if expanded]


def _expanded(word: str) -> list[str]:
    found = _first_list(word)
    if found is None:
        return [word]
    tails = _expanded(word[found.end + 1 :])
    words: list[str] = []
    for choice in _choices(word, found):
        for middle in _expanded(choice):
            words.extend(word[: found.start] + middle + tail for tail in tails)
            if len(words) > BRACE_LIMIT:
                raise UnreadableError(f"a brace list of more than {BRACE_LIMIT} words")
    return words


def _first_list(word: str) -> _BraceList | None:
    """The leftmost brace list or range. `${x}`, `{}` and `{word}` are none."""
    found: list[_BraceList] = []
    opened: list[_BraceList] = []
    for match in _BRACE.finditer(word):
        sign, place = match.group(), match.start()
        if sign == ",":
            if opened:
                opened[-1].commas.append(place)
        elif sign != "}":
            opened.append(_BraceList(-1 if sign == "${" else place, [], 0))
        elif opened:
            closed = opened.pop()._replace(end=place)
            if closed.start >= 0 and (closed.commas or _is_range(word[closed.start + 1 : place])):
                found.append(closed)
    return min(found, default=None)


def _choices(word: str, found: _BraceList) -> list[str]:
    if not found.commas:
        return _range(word[found.start + 1 : found.end])
    cuts = [found.start, *found.commas, found.end]
    return [word[cut + 1 : following] for cut, following in zip(cuts, cuts[1:])]


def _is_range(inner: str) -> bool:
    if len(inner) > _LONGEST_RANGE:
        return False
    return bool(_NUMBERS.fullmatch(inner) or _LETTERS.fullmatch(inner))


def _range(inner: str) -> list[str]:
    """The values of 1..5, 05..1..2 (zero-padded, every second one) or a..e."""
    first, last, step = [*inner.split(".."), "1"][:3]
    letters = first.isalpha()
    start, stop = (ord(first), ord(last)) if letters else (int(first), int(last))
    stride = max(abs(int(step)), 1)
    if abs(stop - start) // stride >= BRACE_LIMIT:
        raise UnreadableError(f"a brace range of more than {BRACE_LIMIT} values")
    values = range(start, stop + 1, stride) if start <= stop else range(start, stop - 1, -stride)
    if letters:
        return [quote(chr(value)) for value in values]
    padded = any(re.match(r"-?0[0-9]", end) for end in (first, last))
    width = max(len(first), len(last)) if padded else 0
    return [str(value).zfill(width) for value in values]
