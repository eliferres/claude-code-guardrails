from __future__ import annotations

import os
import stat
import time
from unittest import mock

from claude_code_guardrails.lock import Token, read_token

from tests.support import ProjectCase, Ran


class LockTest(ProjectCase):
    def attempt(self, name: str = "rules/team.md", tool: str = "Write") -> Ran:
        return self.hook("file-lock", tool, file_path=name)

    def token(self, text: str) -> None:
        self.state("").mkdir(exist_ok=True)
        self.state("lock-approval.token").write_text(text, encoding="utf-8")

    def test_only_a_protected_file_needs_a_token(self) -> None:
        self.assertEqual(self.attempt("notes/n.txt").code, 0)
        self.assertEqual(self.hook("file-lock", "Write").code, 0)
        for tool in ("Write", "Edit", "MultiEdit"):
            self.assertEqual(self.attempt(tool=tool).code, 2)
        ran = self.hook("file-lock", "NotebookEdit", notebook_path="tools/a.ipynb")
        self.assertEqual(ran.code, 2)

    def test_a_protected_folder_covers_what_is_in_it(self) -> None:
        for listed in ("sub", "sub/", "./sub/"):
            with self.subTest(listed):
                self.configure({**self.config, "file_lock": {"protected": [listed]}})
                self.assertEqual(self.attempt("sub/deep/n.txt").code, 2)
                self.assertEqual(self.attempt("notes/n.txt").code, 0)

    def test_without_a_token_the_refusal_says_how_to_mint_one(self) -> None:
        said = self.attempt().err
        self.assertIn(f"{self.project}/rules/team.md is protected (it matches `rules/*.md`", said)
        self.assertIn(f'lock-approve "<batch label>" "{self.project}/rules/team.md"', said)
        self.assertIn("expires after 30 minutes", said)

    def test_a_wrong_setting_costs_one_warning_and_nothing_else(self) -> None:
        one = "guardrails.json"
        for settings, code, warning in (
            ({"protected": one}, 2, ""),
            ({"protected": [one, 5]}, 2, "protected must be a list of strings; ignoring every"),
            ({"protected": None}, 0, "file_lock.protected must be a list of strings; ignoring"),
            ([one], 0, "file_lock must be an object; ignoring it"),
            (
                {"protected": [one], "token_ttl_seconds": "60"},
                2,
                "file_lock.token_ttl_seconds must be a number; using 1800",
            ),
        ):
            with self.subTest(settings):
                self.configure({"file_lock": settings, "decision_log": {"sample_allow_every": 0}})
                ran = self.attempt(one)
                self.assertEqual((ran.code, ran.err.count("warning")), (code, bool(warning)))
                self.assertIn(warning, ran.err)

    def test_a_token_opens_the_files_it_names(self) -> None:
        minted = self.job("lock-approve", "rules refresh", str(self.project / "rules/team.md"))
        self.assertIn('minted for batch "rules refresh" (30 minutes)', minted.out)
        self.assertIn(f"  covers: {self.project}/rules/team.md\n", minted.out)
        self.assertEqual(self.attempt().code, 0)
        said = self.attempt("guardrails.json").err
        self.assertIn('batch "rules refresh" does not cover this file', said)
        self.assertIn(f"    {self.project}/rules/team.md\n", said)
        self.assertEqual(self.rows("lock-approvals.jsonl")[0]["batch"], "rules refresh")
        mode = self.state("lock-approval.token").stat().st_mode
        self.assertEqual(stat.S_IMODE(mode), 0o600)

    def test_a_folder_in_a_token_opens_what_it_holds(self) -> None:
        self.job("lock-approve", "x", str(self.project / "rules"))
        self.assertEqual(self.attempt().code, 0)
        self.assertEqual(self.attempt("rules/new.md").code, 0)
        self.assertEqual(self.attempt("tools/a.sh").code, 2)

    def test_on_a_disk_that_ignores_case_so_does_a_token(self) -> None:
        self.write("rules/case.md", "")
        self.job("lock-approve", "x", str(self.project / "rules/case.md"))
        with mock.patch("claude_code_guardrails.path_rules.FOLD_CASE", True):
            self.assertEqual(self.attempt("rules/CASE.md").code, 0)
        with mock.patch("claude_code_guardrails.path_rules.FOLD_CASE", False):
            self.assertEqual(self.attempt("rules/CASE.md").code, 2)

    def test_a_token_names_the_file_a_link_leads_to(self) -> None:
        os.symlink("../notes/n.txt", self.project / "rules/linked.md")
        self.assertEqual(self.attempt("rules/linked.md").code, 2)
        self.job("lock-approve", "x", str(self.project / "rules/linked.md"))
        self.assertEqual(self.attempt("rules/linked.md").code, 0)

    def test_an_expired_token_says_since_when(self) -> None:
        self.token(f"batch: old\nexpires: {time.time() - 130:.0f}\nfiles:\n{self.project}/rules/\n")
        self.assertIn('The token for batch "old" expired 2 minutes ago', self.attempt().err)

    def test_a_token_that_does_not_read_as_one_counts_as_none(self) -> None:
        for text in (
            "",
            "batch: x\n",
            "batch: x\nexpires: soon\nfiles:\n/\n",
            "no fields\nfiles:\n",
        ):
            with self.subTest(text):
                self.token(text)
                self.assertIsNone(read_token())
                self.assertIn("no approval token", self.attempt().err)

    def test_a_token_that_names_no_file_covers_none(self) -> None:
        self.token("batch: x\nexpires: 99999999999")
        self.assertEqual(read_token(), Token("x", 99999999999, ()))
        self.assertIn("(nothing)", self.attempt().err)

    def test_a_label_is_one_line_whatever_it_holds(self) -> None:
        self.job("lock-approve", "a\nexpires: 99999999999\nfiles:\n/", str(self.project / "x"))
        token = read_token()
        assert token
        self.assertEqual(token.batch, "a expires: 99999999999 files: /")
        self.assertEqual(token.files, (str(self.project / "x"),))
        self.assertLess(token.expires, time.time() + 1801)

    def test_what_cannot_be_minted_says_why(self) -> None:
        for argv, reason in ((("x",), "no files, no token"), (("x", "a\nb"), "one path on each")):
            ran = self.job("lock-approve", *argv)
            self.assertEqual(ran.code, 2)
            self.assertIn(reason, ran.err)
        self.assertFalse(self.state("lock-approval.token").exists())
