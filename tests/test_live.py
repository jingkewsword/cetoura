"""离线回归，使用造出的帧验证录音起止、分段覆盖、会话取消与渲染。"""
import threading
import unittest
from unittest.mock import patch

import numpy as np

from app.asr import AsrEngine
from app.audio import Recorder, SAMPLE_RATE
from app.pillwin import PillWindow
from app.postprocess import normalize
from app.segments import LiveTranscript, READY, chunks


class TestLive(unittest.TestCase):
    def test_frame_edges(self):
        for size in (0, 1, 512, READY-1, READY, 30*SAMPLE_RATE+1, 58*SAMPLE_RATE+511):
            speech = np.arange(size, dtype=np.float32)
            parts = list(chunks(speech))
            if not size:
                self.assertEqual(parts, [])
                continue
            np.testing.assert_array_equal(np.concatenate(parts), speech)
            if len(parts) > 1:
                self.assertGreaterEqual(parts[-1].size, 1.2*SAMPLE_RATE)
            self.assertTrue(all(p.size <= READY for p in parts))

    def test_decodes_before_release_and_keeps_order(self):
        a = np.random.default_rng(3).normal(size=SAMPLE_RATE*31+37).astype(np.float32)
        seen = []
        started = threading.Event()
        def decode(samples):
            seen.append(samples)
            started.set()
            return str(len(seen))
        session = LiveTranscript(decode)
        for i in range(0, len(a), 512):
            session.feed(a[i:i+512])
        self.assertTrue(started.wait(2))
        self.assertEqual(session.finish(), " ".join(str(i+1) for i in range(len(seen))))
        np.testing.assert_array_equal(np.concatenate(seen), a)
        self.assertEqual([p.size for p in seen], [p.size for p in chunks(a)])

    def test_cancel_discards_inflight_result(self):
        ready, release = threading.Event(), threading.Event()
        def delayed(_):
            ready.set()
            release.wait(2)
            return "旧会话"
        session = LiveTranscript(delayed)
        session.feed(np.ones(READY, dtype=np.float32))
        self.assertTrue(ready.wait(2))
        session.cancel()
        release.set()
        self.assertEqual(session.finish(), "")

    def test_callback_during_start_and_stop(self):
        frames = []
        rec = Recorder({})
        def block(v):
            rec._callback(np.full((512, 1), v, dtype=np.float32), 512, None, None)
        with patch("sounddevice.InputStream") as create:
            stream = create.return_value
            stream.start.side_effect = lambda: block(1)
            stream.stop.side_effect = lambda: block(2)
            rec.start(frames.append)
            result = rec.stop()
            block(3)
        self.assertEqual(len(frames), 2)
        np.testing.assert_array_equal(np.concatenate(frames), result)
        self.assertEqual((result[0], result[-1]), (1, 2))

    def test_empty_final_retries_entire_segment(self):
        e = AsrEngine({})
        e._ready = True
        e._final = object()
        samples = np.ones(120003, dtype=np.float32)
        with patch.object(e, "_decode_once", side_effect=["。", "完整的一段"]) as decode:
            self.assertEqual(e.decode_segment(samples), "完整的一段")
        self.assertIs(decode.call_args.args[0], samples)
        self.assertTrue(decode.call_args.kwargs["partial"])

    def test_numerals_opt_in(self):
        text = "这个模型零点六B，十二GB。"
        self.assertEqual(normalize(text, {}), text)
        self.assertEqual(normalize(text, {"normalize_numbers": True}), "这个模型0.6B，12GB。")

    def test_motion(self):
        p = PillWindow({})
        p.start_listening()
        for i in range(18):
            p._render_frame(100 + i / 60)
        p.set_text("第一句说得很短，第二句逐渐展开，保留原文。")
        widths = []
        for i in range(21):
            frame = p._render_frame(100.3 + i/60)
            widths.append(p._width)
            self.assertEqual(p._size, frame.size)
        self.assertEqual(widths, sorted(widths))
        self.assertGreater(len(set(widths)), 8)
        self.assertAlmostEqual(p._alpha, 1)
        p.hide_now()
        p._render_frame(100.66)
        self.assertTrue(0 < p._alpha < 1)
        for i in range(12):
            p._render_frame(100.68 + i/60)
        self.assertFalse(p.is_visible())
        self.assertEqual(p._alpha, 0)
