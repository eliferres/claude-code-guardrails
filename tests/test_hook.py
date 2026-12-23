from __future__ import annotations

import json
import os
import signal
import stat
import sys
import time
from contextlib import suppress
from unittest import mock

from claude_code_guardrails.config import Config
from claude_code_guardrails.hook import Call, Refusal, read_call, run_guard

from tests.support import ProjectCase


class CallTest(ProjectCase):
    def test_a_payload_becomes_a_call(self) -> None:
        payload = {"tool_name": "Write", "tool_input": {"a": "b"}, "cwd": "/x", "session_id": "s"}
        self.assertEqual(
            read_call(json.dumps(payload).encode()), Call("Write", {"a": "b"}, "/x", "s")
        )

    def test_a_field_of_the_wrong_kind_counts_as_missing(self) -> None:
        payload = {"tool_name": 1, "tool_input": [], "cwd": "relative", "session_id": None}
        self.assertEqual(read_call(json.dumps(payload).encode()), Call("", {}, "", ""))
        self.assertEqual(read_call(b" \n"), Call("", {}, "", ""))

    def test_a_payload_that_holds_no_call_is_an_error(self) -> None:
        for payload in (b"{", b"[1]", b'"text"'):
            with self.subTest(payload), self.assertRaises(ValueError):
                read_call(payload)

    def test_the_path_is_absolute_with_its_links_as_they_are(self) -> None:
        for named, path in {
            "a/../b": "/x/b", "/y/z": "/y/z", "~/c": f"{self.base}/home/c", "": "",
        }.items():  # fmt: skip
            self.assertEqual(Call("Write", {"file_path": named}, "/x", "").path, path)
        self.assertEqual(Call("NotebookEdit", {"notebook_path": "n"}, "/x", "").path, "/x/n")
        self.assertEqual(Call("Write", {"file_path": 3}, "/x", "").path, "")


class RunTest(ProjectCase):
    def test_a_refusal_exits_2_and_is_logged(self) -> None:
        ran = self.hook("file-lock", "Write", file_path="guardrails.json")
        self.assertEqual((ran.code, ran.out), (2, ""))
        (row,) = self.rows("decisions.jsonl")
        self.assertLess(time.time() - row.pop("ts"), 5)
        logged = {"guard": "file-lock", "decision": "deny", "rule": "no-token"}
        self.assertEqual(row, {**logged, "subject": "guardrails.json"})

    def test_the_log_is_for_its_owner_only_even_one_made_open(self) -> None:
        log = self.state("decisions.jsonl")
        log.parent.mkdir()
        log.touch(0o644)
        self.hook("file-lock", "Write", file_path="guardrails.json")
        self.assertEqual(stat.S_IMODE(log.stat().st_mode), 0o600)

    def test_one_allowed_call_in_n_is_logged(self) -> None:
        for every, share in ((0, 0), (1, 1), (4, 0.25)):
            self.configure({"decision_log": {"sample_allow_every": every}})
            with mock.patch.object(os, "urandom", side_effect=self.counting()):
                for _ in range(16):
                    self.hook("file-lock", "Write", file_path="notes/n.txt")
            log = self.state("decisions.jsonl")
            rows = self.rows("decisions.jsonl") if log.exists() else []
            self.assertEqual(len(rows), 16 * share)
            if rows:
                self.assertEqual((rows[0]["decision"], rows[0]["rule"]), ("allow", None))
                log.unlink()

    def counting(self) -> list[bytes]:
        return [number.to_bytes(4, "big") for number in range(16)]

    def test_a_config_that_cannot_be_read_lets_the_call_through_with_one_warning(self) -> None:
        for text, reason in {
            "{": "Expecting",
            "[]": "JSON object",
            '{"file_lock": 1}': "object",
            '{"file_lock": []}': "object",
            '{"file_lock": null}': "object",
            '{"file_lock": {"protected": null}}': "list of strings",
        }.items():
            with self.subTest(text):
                self.write("guardrails.json", text)
                ran = self.hook("file-lock", "Write", file_path="guardrails.json")
                self.assertEqual((ran.code, ran.err.count("\n")), (0, 1))
                self.assertIn("warning", ran.err)
                self.assertIn(reason, ran.err)

    def test_a_log_that_cannot_be_written_changes_no_verdict(self) -> None:
        os.environ["GUARDRAILS_STATE_DIR"] = str(self.write("in-the-way", ""))
        ran = self.hook("command-guard", "Bash", command="echo x > guardrails.json")
        self.assertEqual(ran.code, 2)
        self.assertEqual(ran.err.count("decision log not written"), 1)


class FailureTest(ProjectCase):
    def test_a_guard_that_crashes_refuses_in_one_line(self) -> None:
        def broken(_: Call, __: Config) -> Refusal | None:
            raise RuntimeError("two\nlines")

        with (
            mock.patch.dict("claude_code_guardrails.cli._GUARDS", {"file-lock": "broken"}),
            mock.patch("claude_code_guardrails.cli._load", return_value=mock.Mock(guard=broken)),
        ):
            ran = self.hook("file-lock", "Write", file_path="x")
        self.assertEqual((ran.code, ran.err.count("\n")), (2, 1))
        self.assertIn("(RuntimeError: two lines)", ran.err)
        self.assertEqual(self.rows("decisions.jsonl")[-1]["rule"], "guard-error")

    def test_a_payload_that_cannot_be_read_is_refused(self) -> None:
        self.assertEqual(self.job("command-guard", stdin=b"not json").code, 2)

    def test_a_guard_that_runs_out_of_time_refuses(self) -> None:
        def slow(_: Call, __: Config) -> Refusal | None:
            signal.setitimer(signal.ITIMER_REAL, 0.01)  # the alarm, without the wait
            for seconds in [0.05] * 60:
                with suppress(OSError):  # as glob does for a folder it cannot read
                    time.sleep(seconds)
            return None

        with (
            mock.patch.object(sys, "stdin", mock.Mock(buffer=mock.Mock(read=lambda: b""))),
            mock.patch.object(sys, "stderr") as said,
        ):
            self.assertEqual(run_guard("slow", slow), 2)
        self.assertIn("OutOfTimeError: no verdict after 8 seconds", said.write.call_args[0][0])
