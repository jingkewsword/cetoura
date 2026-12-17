"""Guard the offline experiment without freezing known production mistakes."""
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from tools.replay_cleanup import FIXTURES, cases, render, report


class CleanupReplayTests(unittest.TestCase):
    def test_no_new_exact_match_losses(self):
        self.assertGreaterEqual(len(list(cases(FIXTURES))), 48)
        for line, parts, reference in cases(FIXTURES):
            with self.subTest(line=line):
                if render(parts) == reference:
                    self.assertEqual(render(parts, trial=True), reference)

    def test_distinguishes_continuations_inside_a_single_record(self):
        parts = ("选哪个？", "模型都装好了吗？", "选哪个？", "模型来测？")
        self.assertEqual(render(parts, trial=True), "选哪个？模型都装好了吗？选哪个模型来测？")
        self.assertEqual(render(("选哪个？模型来测？",), trial=True), "选哪个？模型来测？")

    def test_line_protection_and_numbers(self):
        quoted = "“第一行\r\n改到周三，不对，周四”"
        self.assertEqual(render((quoted,), trial=True), quoted)
        self.assertEqual(render(("等三秒。\n  再等两秒。",), trial=True), "等3秒。\n  再等2秒。")

    def test_private_replay_prints_only_line_numbers_and_counts_by_default(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "sample.jsonl"
            path.write_text('{"parts":["PRIVATE"],"reference":"EXPECTED"}\n', encoding="utf-8-sig")
            output = io.StringIO()
            with redirect_stdout(output):
                self.assertEqual(report(path), {"both_wrong": 1})
            self.assertNotIn("PRIVATE", output.getvalue())
            self.assertNotIn("EXPECTED", output.getvalue())
            path.write_text('\n{"parts":"PRIVATE","reference":"EXPECTED"}', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "^Invalid parts/reference at line 2$"):
                report(path)
