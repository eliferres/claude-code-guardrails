from __future__ import annotations

import os
import tempfile
import unittest

from claude_code_guardrails.shell_words import (
    BRACE_LIMIT,
    UnreadableError,
    as_value,
    brace_expansions,
    clean,
    glob_matches,
    is_glob,
    plain,
    quote,
)


class QuotingTest(unittest.TestCase):
    def test_a_quoted_character_is_not_a_live_one(self) -> None:
        self.assertNotIn("*", quote("a*b"))
        self.assertEqual(plain(quote("{a,b} * ? [c] ~ $(d) <e>")), "{a,b} * ? [c] ~ $(d) <e>")

    def test_text_cannot_bring_the_characters_that_mark_a_quoted_one(self) -> None:
        self.assertEqual(clean("a\x00b\ufdd0c\ufdefd"), "a\ufffdb\ufffdc\ufffdd")

    def test_an_unquoted_variable_makes_its_wildcards_live_again(self) -> None:
        self.assertFalse(is_glob(quote("*.json")))
        self.assertEqual(as_value(quote("*.json {a,b}")), "*.json " + quote("{a,b}"))

    def test_a_quoted_wildcard_matches_only_itself(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            for name in ("a*b", "axb"):
                open(os.path.join(folder, name), "w", encoding="utf-8").close()
            both = [os.path.join(folder, name) for name in ("a*b", "axb")]
            self.assertEqual(glob_matches(os.path.join(folder, "a*b")), both)
            self.assertEqual(glob_matches(os.path.join(folder, quote("a*b"))), both[:1])


class BraceTest(unittest.TestCase):
    def test_a_list_or_a_range_becomes_every_word_it_stands_for(self) -> None:
        for word, words in {
            "a{b,c}d": "abd acd",
            "{a,b}{c,d}": "ac ad bc bd",
            "x{a,{b,c}y}z": "xaz xbyz xcyz",
            "{{a,b},c}": "a b c",
            "{1..3}": "1 2 3",
            "{3..1}": "3 2 1",
            "{-1..1}": "-1 0 1",
            "{01..10..4}": "01 05 09",
            "{1..3..0}": "1 2 3",
            "{a..e..2}": "a c e",
            "{c..a}": "c b a",
            "a{b,}": "ab a",
            "}{a,b}": "}a }b",
            "${x}{a,b}": "${x}a ${x}b",
        }.items():
            with self.subTest(word):
                self.assertEqual(brace_expansions(word), words.split())

    def test_what_is_no_list_stays_as_it_is(self) -> None:
        for word in ("a", "{}", "{word}", "a,b", "}", "{a", "${x}", "${x,y}", "{1..x}", "{ab..cd}"):
            with self.subTest(word):
                self.assertEqual(brace_expansions(word), [word])
        endless = "{" + "1" * 80 + "..2}"
        self.assertEqual(brace_expansions(endless), [endless])

    def test_a_list_of_nothing_is_no_word(self) -> None:
        self.assertEqual(brace_expansions("{,}"), [])

    def test_a_list_of_more_words_than_the_limit_is_refused(self) -> None:
        with self.assertRaises(UnreadableError):
            brace_expansions("{a,b}" * 11)
        self.assertEqual(len(brace_expansions("{a,b}" * 10)), BRACE_LIMIT)

    def test_a_longer_range_of_numbers_is_one_glob(self) -> None:
        self.assertEqual(len(brace_expansions(f"{{1..{BRACE_LIMIT}}}")), BRACE_LIMIT)
        self.assertEqual(brace_expansions(f"a{{1..{BRACE_LIMIT + 1}}}.b"), ["a[0-9-]*.b"])
        self.assertEqual(brace_expansions("{0..9999999..-3}"), ["[0-9-]*"])
