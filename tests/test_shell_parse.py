from __future__ import annotations

import unittest

from claude_code_guardrails.shell_parse import DEEPEST, MOST_ALIASES, parse
from claude_code_guardrails.shell_text import rule_texts
from claude_code_guardrails.shell_tree import Command, Compound, Script, Simple, heredocs_of
from claude_code_guardrails.shell_words import UnreadableError, plain


def spelled(text: str) -> str:
    """A script as the rules see it when they cover every command: its tree on one line."""
    return rule_texts(parse(text), None)[0]


def words(text: str) -> list[str]:
    """The words of the only command in a script."""
    command = first(parse(text))
    assert isinstance(command, Simple)
    return [plain(word.text) for word in command.words]


def first(script: Script) -> Command:
    return script[0].pipelines[0][1].commands[0]


class WordTest(unittest.TestCase):
    def test_quotes_and_escapes_join_into_one_word(self) -> None:
        for text, read in {
            "a'b c'\"d e\"\\ f": ["ab cd e f"],
            "'' \"\"": ["", ""],
            'a "b\\"c\\d"': ["a", 'b"c\\d'],
            "a\\\nb c\\\n d": ["ab", "c", "d"],
            "a\\": ["a\\"],
            '$"a b" c': ["a b", "c"],
            "a #b\n": ["a"],
            "a#b": ["a#b"],
            "a${IFS}b$IFS'c'": ["a", "b", "c"],
            "$IFSx": ["$IFSx"],
            "a$": ["a$"],
        }.items():
            with self.subTest(text):
                self.assertEqual(words(text), read)

    def test_an_ansi_c_string_is_what_its_escapes_stand_for(self) -> None:
        for text, read in {
            r"$'a\tb\'c'": "a\tb'c",
            r"$'\x41\u0042\U00000043\104'": "ABCD",
            r"$'\cA\q\\'": "\x01\\q\\",
            r"$'\ud800'": "\ufffd",
        }.items():
            with self.subTest(text):
                self.assertEqual(words(text), [read])

    def test_a_subscript_is_one_word_and_a_script_too(self) -> None:
        for text, read in {
            "a[1 << 2]=3 b\nc": "b ; ( 1 << 2 ) ; c",
            "a[1|2]+=3 b": "b ; ( 1 | 2 )",
            "x=1 a[i;b]=2 c": "c ; ( i ; b )",
            "a[x<<2]\nb": "'a[x<<2]' ; ( x << 2 ) ; b",
            "a[$(b c)]=1 d": "d ; ( b c )",
            "a[1]=2 b": "b",
            "x a[1|b": "x 'a[1' | b",
            "a[1|b": "'a[1' | b",
        }.items():
            with self.subTest(text):
                self.assertEqual(spelled(text), read)

    def test_an_expansion_keeps_its_name_and_its_scripts(self) -> None:
        for text, read in {
            'x $a "$b" ${c:-$(d)} $1': "x '$a' '$b' '${c:-$(...)}' '$1' ; ( d )",
            'x `a \\`b\\`` "`c \\"d\\"`"': "x '$(...)' '$(...)' ; ( a '$(...)' ; ( b ) ) ; ( c d )",
            "x $((1 + (2))) $((a); b)": "x '$((1 + (2)))' '$(...)' ; ( ( a ; ) ; b )",
            "x ${a:-'}'\"}\"} y": "x '${a:-}}}' y",
            'x "${a:-\'}" y': "x '${a:-'\"'\"'}' y",
            "x ${ a; } ${ b": "x '$(...)' '$(...)' ; ( a ; ) ; ( b ; )",
            "x a<(b) >(c) =(d)": "x 'a<(...)' '>(...)' '=(...)' ; ( b ) ; ( c ) ; ( d )",
            "x *(N) a=(b c)": "x '*(...)' 'a=(...)' ; ( n ) ; ( b c )",
        }.items():
            with self.subTest(text):
                self.assertEqual(spelled(text), read)

    def test_a_word_that_never_ends_cannot_be_read(self) -> None:
        for text in ("a 'b", 'a "b', "a `b", "a $'b", "a ${b", 'a "$(b'):
            with self.subTest(text), self.assertRaises(UnreadableError):
                parse(text)


def fits(script: Script) -> bool:
    """Whether everything that opens in a script is closed again."""
    commands = [each for line in script for _, pipe in line.pipelines for each in pipe.commands]
    groups = [each for each in commands if isinstance(each, Compound)]
    return all(each.closed and all(fits(part) for _, part in each.parts) for each in groups)


class GrammarTest(unittest.TestCase):
    def assert_spelled(self, forms: dict[str, str]) -> None:
        for text, read in forms.items():
            with self.subTest(text):
                self.assertEqual(spelled(text), read)
                self.assertTrue(fits(parse(text)))

    def test_lines_and_pipelines(self) -> None:
        self.assert_spelled(
            {
                "a; b & c && d || e": "a ; b & c && d || e",
                "a\n\n# b\nc": "a ; c",
                "a &&\n b |\n c": "a && b | c",
                "a |& b &| c": "a |& b &| c",
                "! a": "! a",
                "time -p -- a": "time a",
                "coproc a": "coproc a",
                "coproc NAME { a; }": "coproc { a ; }",
                "": "",
            }
        )

    def test_groups_and_tests(self) -> None:
        self.assert_spelled(
            {
                "{ a; b; } > c": "{ a ; b ; } > c",
                "(a; b) 2> c": "( a ; b ; ) > c",
                "((x = 1 << 2)) && a": "(( '((x = 1 << 2))' && a",
                "((a); b)": "( ( a ; ) ; b ; )",
                "((a); (b))": "( ( a ; ) ; ( b ; ) ; )",
                "echo $((a); (b))": "echo '$(...)' ; ( ( a ; ) ; ( b ; ) )",
                "[[ a < b && (c || d) ]] && e": "[[ a b c d ]] && e",
            }
        )

    def test_branches(self) -> None:
        self.assert_spelled(
            {
                "if a; then b; elif c; then d; else e; fi": (
                    "if a ; then b ; elif c ; then d ; else e ; fi"
                ),
                "case x in a|b) c;; (d) e;& *) f\nesac": "case x a b d '*' ) c ; ) e ; ;& f ; esac",
            }
        )

    def test_loops(self) -> None:
        self.assert_spelled(
            {
                "while a; do b; done": "while a ; do b ; done",
                "until a; do b; done": "until a ; do b ; done",
                "for x in a b; do c; done": "for x in a b do c ; done",
                "for x\ndo c; done": "for x do c ; done",
                "for x do c; done": "for x do c ; done",
                "for x in a; { b; }": "for x in a do b ; done",
                "for ((;;)); do a; done": "for '((;;))' do a ; done",
                "repeat 3 { a; }": "repeat 3 do a ; done",
                "select x in a; do b; done": "select x in a do b ; done",
            }
        )

    def test_functions(self) -> None:
        for text in ("f() { a; }", "f ( )\n{ a; }", "function f { a; }", "function f() { a; }"):
            with self.subTest(text):
                self.assertEqual(spelled(text), "function f { a ; } ;")
        self.assert_spelled(
            {
                "f() a": "function f a ;",
                "function f g { a; }": "function f g { a ; } ;",
                "() { a; }; b": "function { a ; } ; ; b",
            }
        )

    def test_forms_only_zsh_takes(self) -> None:
        self.assert_spelled(
            {
                "{a b}": "{ a b ; }",
                "{ echo {} x{y} }": "{ echo '{}' 'x{y}' ; }",
                "{ a } always { b }": "{ a ; b ; }",
            }
        )
        # A loop over one command, with no do: its end is not found, so nothing after it counts.
        for text, read in {
            "for x (a b) c": "for x '(...)' done ; ( a b ) ; c",
            "repeat 3 a": "repeat 3 done ; a",
        }.items():
            self.assertEqual(spelled(text), read)
            self.assertFalse(fits(parse(text)))

    def test_a_closing_word_is_a_word_anywhere_but_first(self) -> None:
        self.assertEqual(words("echo then } fi {"), ["echo", "then", "}", "fi", "{"])
        self.assertEqual(words("{}"), ["{}"])

    def test_what_closes_nothing_is_stepped_over(self) -> None:
        for text in ("a ) b", "a ;; b", "a; fi b", "a; } b", "a | | b", "a && ; b"):
            with self.subTest(text):
                self.assertIn(" b", spelled(text))

    def test_a_command_that_does_not_fit_the_grammar_is_left_unclosed(self) -> None:
        for text in (
            "{ a", "( a", "if a", "if a; then b", "while a", "while a; do b", "for", "repeat",
            "((a", "case", "case x", "case x in a) b", "case x in a b", "[[ a", "f()", "function",
        ):  # fmt: skip
            with self.subTest(text):
                self.assertFalse(fits(parse(text)))

    def test_nesting_past_any_real_script_cannot_be_read(self) -> None:
        self.assertTrue(parse("{ " * (DEEPEST - 1) + "a"))
        for text in ("{ " * DEEPEST + "a", "$(" * DEEPEST + "a"):
            with self.assertRaises(UnreadableError):
                parse(text)


class RedirectTest(unittest.TestCase):
    def test_a_redirect_stands_anywhere_in_a_command(self) -> None:
        for text, read in {
            "> b a <c 2>&1 d": "a d > b < c >& 1",
            "a {fd}>b 3<>c &>>d >|e >!f": "a > b <> c &>> d >| e >! f",
            "a <<< b c": "a c <<< b",
            "a >": "a > ''",
            "> a": "> a",
        }.items():
            with self.subTest(text):
                self.assertEqual(spelled(text), read)

    def test_copying_or_closing_a_handle_writes_no_file(self) -> None:
        for text, writes in {
            "a > b": True, "a >& b": True, "a &> b": True, "a <> b": True, "a >&2": False,
            "a 2>&-": False, "a 2>&1-": False, "a < b": False, "a <&3": False,
        }.items():  # fmt: skip
            with self.subTest(text):
                command = first(parse(text))
                self.assertEqual(command.redirects[0].writes, writes)


class HeredocTest(unittest.TestCase):
    def bodies(self, text: str) -> list[str]:
        return [heredoc.body for _, heredoc in heredocs_of(parse(text))]

    def test_a_body_ends_at_its_delimiter_alone_on_a_line(self) -> None:
        for text, bodies in {
            "a <<X\nb\n X\nXX\nX\nc": ["b\n X\nXX\n"],
            "a <<-X\n\tb\n\tX\nc": ["\tb\n"],
            "a <<'E F'\nb\nE F\nc": ["b\n"],
            'a <<E"O"F\nb\nEOF\nc': ["b\n"],
            "a <<X <<Y; b\n1\nX\n2\nY\nc": ["1\n", "2\n"],
            "a >b <<X\n1\nX\nc": ["1\n"],
            "a <<X | b\n1\nX\nc": ["1\n"],
            "a <<X\nb": ["b"],
            "{ a <<X; }\nb\nX": ["b\n"],
            "if a; then b <<X; fi\n1\nX": ["1\n"],
            "a $(b <<X\n1\nX)": ["1\n"],
        }.items():
            with self.subTest(text):
                self.assertEqual(self.bodies(text), bodies)

    def test_an_unquoted_delimiter_lets_the_body_run_its_substitutions(self) -> None:
        body = '$(a) `b` \\$(c) "d"\n'
        self.assertEqual(spelled(f"x <<X\n{body}X\n"), "x << X ; ( a ) ; ( b )")
        self.assertEqual(spelled(f"x <<'X'\n{body}X\n"), "x << X")

    def test_a_substitution_that_never_closes_ends_the_scripts_of_a_body(self) -> None:
        self.assertEqual(spelled("x <<X\n$(a) ${b\nX\n"), "x << X ; ( a )")

    def test_a_nested_body_and_one_in_backticks_are_found(self) -> None:
        self.assertEqual(self.bodies("x <<A\n$(y <<B\n1\nB\n)\nA\n")[1:], ["1\n"])
        ((_, heredoc),) = heredocs_of(parse("`a <<X\n1\nX\n`"))
        self.assertEqual((heredoc.body, heredoc.start), ("1\n", -1))


class AliasTest(unittest.TestCase):
    def test_an_alias_is_read_as_the_text_it_stands_for(self) -> None:
        for text, read in {
            "alias x=y; x z": "y z",
            "alias x=y; A=1 x z": "y z",
            "alias ls='ls -G'; ls": "ls -G",
            "alias a=b b=a; a": "a",
            "alias x='y; x'; x z": "y ; x z",
            "alias x=; x y": "y",
            "alias x; x": "x",
        }.items():
            with self.subTest(text):
                self.assertEqual(spelled(text).split(" ; ", 1)[1], read)

    def test_only_what_an_alias_stands_for_is_marked(self) -> None:
        script = parse("alias x='y; b' y='a; c'; x; d")
        commands = [line.pipelines[0][1].commands[0] for line in script]
        marks = [isinstance(command, Simple) and command.aliased for command in commands]
        self.assertEqual(marks, [False, True, True, True, False])

    def test_aliases_that_multiply_cannot_be_read(self) -> None:
        doubling = " ".join(f"a{n}='a{n + 1}; a{n + 1}'" for n in range(MOST_ALIASES))
        with self.assertRaises(UnreadableError):
            parse(f"alias {doubling}\na0")
