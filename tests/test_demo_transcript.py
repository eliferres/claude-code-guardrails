"""The check of the demo picture: what it takes for the transcript, and what it does not."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import demo_transcript

ENTRIES = [
    {"cmd": "one --long option", "out": "first line\n\nsecond line", "status": 0},
    {"cmd": "two", "out": "", "status": 1},
]
PROMPT = '<text><tspan>$ </tspan><tspan class="cmd">{}</tspan></text>'
WRAPPED = '<text class="cmd">  {}</text>'
OUTPUT = "<text>{}</text>"
LABEL = '<text font-size="9">a window</text>'
FIRST = [PROMPT.format("one --long \\"), WRAPPED.format("option")]
LINES = [OUTPUT.format("first line"), OUTPUT.format("second line")]


class PictureTest(unittest.TestCase):
    def problem(self, *rows: str) -> str:
        with tempfile.TemporaryDirectory() as folder:
            picture, transcript = Path(folder, "a.svg"), Path(folder, "a.json")
            svg = f'<svg xmlns="http://www.w3.org/2000/svg">{LABEL}{"".join(rows)}</svg>'
            picture.write_text(svg, encoding="utf-8")
            transcript.write_text(json.dumps(ENTRIES), encoding="utf-8")
            with mock.patch.multiple(demo_transcript, PICTURE=picture, TRANSCRIPT=transcript):
                return demo_transcript.picture()

    def test_a_picture_of_the_transcript(self) -> None:
        two = PROMPT.format("two")
        self.assertEqual(self.problem(*FIRST, *LINES, two), "")
        self.assertEqual(self.problem(*FIRST, *LINES), "")  # it may stop after a command
        self.assertEqual(self.problem(*FIRST, OUTPUT.format("first…"), LINES[1]), "")

    def test_a_picture_of_anything_else(self) -> None:
        for name, rows in {
            "nothing": [],
            "a row missing": [*FIRST, LINES[0]],
            "a row too many": [*FIRST, *LINES, LINES[1]],
            "rows in another order": [*FIRST, *reversed(LINES)],
            "a wrapped row after the output": [FIRST[0], *LINES, FIRST[1]],
            "another command": [PROMPT.format("one"), *LINES],
            "a wrapped command with no backslash": [PROMPT.format("one --long"), FIRST[1], *LINES],
            "a command too many": [*FIRST, *LINES, *[PROMPT.format("two")] * 2],
            "a cut that is not the start": [*FIRST, OUTPUT.format("line…"), LINES[1]],
        }.items():
            with self.subTest(name):
                self.assertNotEqual(self.problem(*rows), "")
