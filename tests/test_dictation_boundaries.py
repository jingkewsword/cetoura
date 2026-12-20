"""Snapshot of 7bd52a2, including known mistakes, on synthetic examples only."""
import unittest
from unittest.mock import patch

import numpy as np

from app import llm, segments, text_spans
from app.online_asr import RecognitionError
from tools.dictation_boundaries import CASES, replay, signal, stream_text


# Observed differences from the intended reading. Revisit rather than perpetuate
# these exceptions when comparing a new baseline.
COMMON = {
    "period-miss": "把画布调整到。两倍大小。",
    "within-part": "选哪个？模型来画图？",
}
OBSERVED = {
    "local": {**COMMON, "two-questions": "选哪个模型都装好了吗？"},
    "no-context": {
        **COMMON, "question": "选哪个？模型来画图？", "question-ascii": "能不能? 先把图放大？",
    },
    "stream": {
        **COMMON, "question": "选哪个？模型来画图？", "question-ascii": "能不能?先把图放大？",
        "english": "用 PythonAPI 处理数据。",
    },
}


class BoundaryTests(unittest.TestCase):
    def test_trigger_and_cut_are_distinct(self):
        self.assertEqual(segments.READY, 195200)
        for size in (195199, 195200, 195201):
            samples = signal(size)
            with self.subTest(size=size):
                decoded = []

                def decode(part):
                    decoded.append(part)
                    return str(len(decoded))

                live = segments.LiveTranscript(decode)
                live.feed(samples[:195199])
                if size > 195199:
                    live.feed(samples[195199:])
                live.finish()
                expected = [size] if size < 195200 else [144896, size - 144896]
                self.assertEqual([len(part) for part in decoded], expected)
                self.assertEqual([len(part) for part in segments.chunks(samples)], expected)
                np.testing.assert_array_equal(np.concatenate(decoded), samples)

    def test_online_revisions_and_order(self):
        self.assertEqual(stream_text([
            (1, "API", True), (0, "Py", False), (0, "Python", True),
            (1, " API", True), (0, "过期预览", False),
        ]), "Python API")
        with self.assertRaises(RecognitionError):
            stream_text([(0, "未定稿", False)])

    def test_snapshot(self):
        names = {case.name for case in CASES}
        self.assertEqual(len(names), len(CASES))
        for route, exceptions in OBSERVED.items():
            self.assertTrue(exceptions.keys() <= names)
            for case in CASES:
                with self.subTest(route=route, case=case.name):
                    expected = exceptions.get(case.name, case.reference)
                    if case.name in exceptions:
                        self.assertNotEqual(expected, case.reference)
                    self.assertEqual(replay(case, route)[1], expected)

    def test_raw_and_repeat_switch(self):
        for case in CASES:
            with self.subTest(case=case.name):
                raw = " ".join(case.parts)
                self.assertEqual(replay(case, "local", mode="raw"), (raw, raw))
        restart = next(case for case in CASES if case.name == "restart")
        self.assertEqual(replay(restart, "local", repeats=False)[1], restart.parts[0])

    def test_historical_quote_strategies(self):
        # Compare the old strict preprocessing and the edit-modes quote splitter
        # using only local functions. No editor or remote call is needed.
        source = "引文“定在明天，不对，后天。\n按原话记。”"
        changed = "引文“定在后天。\n按原话记。”"
        options = dict(task="strict", fillers=True, corrections=True)
        self.assertEqual(llm.light_edit(source), changed)
        with patch.object(llm, "QUOTES", text_spans.QUOTES):
            self.assertEqual(llm._smart_source(source, options), changed)
        self.assertEqual(llm._smart_source(source, options), source)
