from __future__ import annotations

import io
import multiprocessing
import os
import sys
import time
from contextlib import redirect_stderr
from typing import Any, ClassVar
from unittest import mock

from claude_code_guardrails.claims import clear
from claude_code_guardrails.state import exclusive

from tests.support import ProjectCase, Ran

FILE = "notes/n.txt"


class ClaimsCase(ProjectCase):
    config: ClassVar[dict[str, Any]] = {
        "claims": {"ttl_seconds": 100, "takeover_ttl_seconds": 120, "exempt": ["*.log"]},
        "decision_log": {"sample_allow_every": 0},
    }

    def attempt(self, session: str, name: str = FILE) -> Ran:
        return self.hook("claims-guard", "Write", session, file_path=str(self.project / name))

    def ledger(self) -> list[list[str]]:
        text = self.state("claims.tsv").read_text(encoding="utf-8")
        return [row.split("\t") for row in text.splitlines()]

    def age(self, seconds: int) -> None:
        """Moves every claim back in time."""
        rows = [[str(int(since) - seconds), *rest] for since, *rest in self.ledger()]
        text = "".join("\t".join(row) + "\n" for row in rows)
        self.state("claims.tsv").write_text(text, encoding="utf-8")


class GuardTest(ClaimsCase):
    def test_one_session_holds_a_file_until_its_claim_runs_out(self) -> None:
        self.assertEqual(self.attempt("a").code, 0)
        self.assertEqual(self.attempt("a").code, 0)
        self.assertEqual(len(self.ledger()), 1)
        self.age(70)
        said = self.attempt("b")
        self.assertEqual(said.code, 2)
        self.assertIn("holder: a (claimed 1 minutes ago)", said.err)
        self.assertIn(f'claims-clear --session "a" "{self.project}/{FILE}"', said.err)
        self.assertIn(f'claims-takeover --session "b" "{self.project}/{FILE}"', said.err)
        self.age(40)
        self.assertEqual(self.attempt("b").code, 0)

    def test_a_claim_is_never_from_the_future(self) -> None:
        now = int(time.time())
        for seconds in (0.4, 0.6):
            with mock.patch("time.time", return_value=now + seconds):
                self.attempt("a")
                self.assertIn("(claimed 0 minutes ago)", self.attempt("b").err)

    def test_two_names_of_one_file_are_one_claim(self) -> None:
        os.symlink("n.txt", self.project / "notes/link")
        self.attempt("a", "notes/link")
        self.assertEqual(self.attempt("b").code, 2)

    def test_on_a_disk_that_ignores_case_so_do_claims(self) -> None:
        upper = str(self.project / "NOTES/N.TXT")
        with mock.patch("claude_code_guardrails.path_rules.FOLD_CASE", True):
            self.attempt("a")
            self.assertEqual(self.attempt("b", "NOTES/N.TXT").code, 2)
            self.job("claims-takeover", "--session", "b", upper, "why")
            self.assertEqual(self.attempt("a").code, 2)
            self.attempt("b")
            ran = self.job("claims-clear", "--session", "b", upper)
            self.assertEqual(ran.out, "Released 1 claim(s) held by b.\n")
        with mock.patch("claude_code_guardrails.path_rules.FOLD_CASE", False):
            self.attempt("a", "new/x")
            self.assertEqual(self.attempt("b", "new/X").code, 0)

    def test_what_needs_no_claim(self) -> None:
        for name in ("x.log", str(self.base / "elsewhere")):
            self.attempt("a", name)
            self.assertEqual(self.attempt("b", name).code, 0)
        self.assertEqual(self.hook("claims-guard", "Write", "a").code, 0)
        self.assertFalse(self.state("claims.tsv").exists())

    def test_the_session_can_come_from_the_environment(self) -> None:
        os.environ["GUARDRAILS_SESSION_ID"] = "mine"
        self.attempt("a")
        self.assertEqual(self.ledger()[0][1], "mine")
        del os.environ["GUARDRAILS_SESSION_ID"]
        self.attempt("", "sub/x")
        self.assertEqual(self.ledger()[1][1], "unknown")

    def test_a_tab_or_a_newline_cannot_break_a_row(self) -> None:
        self.attempt("a\tb\n", "odd\tname\n.txt")
        self.assertEqual(self.ledger()[0][1:], ["a\\tb\\n", f"{self.project}/odd\\tname\\n.txt"])
        self.assertEqual(self.attempt("c", "odd\tname\n.txt").code, 2)

    def test_a_row_that_cannot_be_read_is_dropped_alone(self) -> None:
        self.attempt("a")
        good = self.state("claims.tsv").read_text(encoding="utf-8")
        self.state("claims.tsv").write_text(f"x\ty\tz\nonly one field\n{good}", encoding="utf-8")
        self.assertEqual(self.attempt("b").code, 2)


class ClearTest(ClaimsCase):
    def test_a_session_releases_one_file_or_all_of_them(self) -> None:
        for name in (FILE, "a", "b"):
            self.attempt("s", name)
        self.attempt("t", "c")
        ran = self.job("claims-clear", "--session", "s", str(self.project / "a"))
        self.assertEqual((ran.code, ran.out), (0, "Released 1 claim(s) held by s.\n"))
        self.assertEqual(self.job("claims-clear", "--session", "s").out[:10], "Released 2")
        self.assertEqual([row[1] for row in self.ledger()], ["t"])

    def test_the_session_can_be_the_one_that_ends(self) -> None:
        self.attempt("s")
        ran = self.job("claims-clear", stdin=b'{"session_id": "s"}')
        self.assertEqual(ran.out, "Released 1 claim(s) held by s.\n")

    def test_without_a_session_it_says_how(self) -> None:
        for stdin in (b"", b"{}", b"not json"):
            ran = self.job("claims-clear", stdin=stdin)
            self.assertEqual(ran.code, 2)
            self.assertIn("usage: ", ran.err)

    def test_at_a_terminal_it_does_not_wait_for_a_payload(self) -> None:
        terminal = mock.Mock(isatty=lambda: True)
        with mock.patch.object(sys, "stdin", terminal), redirect_stderr(io.StringIO()) as said:
            self.assertRaises(SystemExit, clear, ["--session"])
        self.assertIn("usage: ", said.getvalue())


class TakeoverTest(ClaimsCase):
    def take_over(self, session: str = "b") -> Ran:
        with mock.patch.dict(os.environ, {"GUARDRAILS_SESSION_ID": session}):
            return self.job("claims-takeover", str(self.project / FILE), "release is blocked")

    def test_the_winner_writes_and_the_displaced_session_waits(self) -> None:
        self.attempt("a")
        ran = self.take_over()
        self.assertIn("granted for 2 minutes, this file only", ran.out)
        self.assertIn("displaced session: a", ran.out)
        said = self.attempt("a")
        self.assertEqual(said.code, 2)
        self.assertIn("another session took over", said.err)
        self.assertEqual(self.attempt("b").code, 0)
        self.assertIn("holder: b", self.attempt("a").err)
        (row,) = self.rows("takeover-ledger.jsonl")
        self.assertEqual((row["reason"], row["taken_by"]), ("release is blocked", "b"))
        self.assertEqual(row["displaced_session"], "a")
        self.assertLess(row["displaced_claim_age_seconds"], 5)

    def test_a_second_takeover_lets_no_displaced_session_back(self) -> None:
        self.attempt("a")
        self.take_over()
        self.take_over()
        self.assertEqual(self.attempt("a").code, 2)
        self.assertEqual(self.attempt("b").code, 0)
        self.take_over("c")
        self.assertEqual([self.attempt(name).code for name in "abc"], [2, 2, 0])

    def test_a_displaced_session_can_take_the_file_back(self) -> None:
        self.attempt("a")
        self.take_over()
        self.assertIn('claims-takeover --session "a" ', self.attempt("a").err)
        path = str(self.project / FILE)
        self.job("claims-takeover", "--session", "a", path, "mine is a hotfix")
        self.assertEqual(self.attempt("a").code, 0)
        self.assertEqual(self.rows("takeover-ledger.jsonl")[-1]["taken_by"], "a")

    def test_the_displaced_session_may_return_once_the_takeover_runs_out(self) -> None:
        self.attempt("a")
        self.take_over()
        (marker,) = self.state("").glob("takeover-*[!l]")
        old = time.time() - 121
        os.utime(marker, (old, old))
        self.assertEqual(self.attempt("a").code, 0)

    def test_a_file_nobody_holds_can_be_taken_too(self) -> None:
        ran = self.job("claims-takeover", str(self.project / FILE), "why")
        self.assertIn("displaced session: none", ran.out)
        (row,) = self.rows("takeover-ledger.jsonl")
        self.assertEqual((row["taken_by"], row["displaced_session"]), ("cli", None))
        self.assertEqual(self.job("claims-takeover", "x").code, 2)


class ExclusiveTest(ProjectCase):
    def test_a_second_process_waits_for_the_first(self) -> None:
        context = multiprocessing.get_context("spawn")
        started, done = context.Event(), context.Event()
        with exclusive("claims"):
            other = context.Process(target=_hold, args=(started, done))
            other.start()
            self.assertTrue(started.wait(20))
            self.assertFalse(done.wait(0.2))
        self.assertTrue(done.wait(20))
        other.join()


def _hold(started: Any, done: Any) -> None:
    started.set()
    with exclusive("claims"):
        done.set()
