"""Offline tool contracts, using generated PCM and a fake decoder only."""
import io
import json
from pathlib import Path
import tempfile
import unittest
import wave
from contextlib import redirect_stdout, redirect_stderr

from tools.capture_cleanup_case import capture, main
from tools.replay_cleanup import cases


class CaptureCaseTests(unittest.TestCase):
    def test_real_segment_queue_preserves_order_before_cleanup(self):
        import numpy as np
        from app import segments
        seen = []
        configs = []
        closed = []

        class Decoder:
            def __init__(self, cfg):
                configs.append(cfg)
            def load(self):
                pass
            def decode_segment(self, samples):
                seen.append(samples.copy())
                return ("用什么？", "版本过期了没？")[len(seen) - 1]
            def close(self):
                closed.append(True)

        with tempfile.TemporaryDirectory() as directory:
            wav = Path(directory) / "generated.wav"
            samples = np.full(segments.READY, 8192, dtype="<i2")
            samples[560 * segments.FRAME:572 * segments.FRAME] = 0
            with wave.open(str(wav), "wb") as out:
                out.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                out.writeframes(samples.tobytes())
            row = capture(wav, Path(directory), engine_factory=Decoder)
            self.assertEqual(row["parts"], ["用什么？", "版本过期了没？"])
            self.assertIsNone(row["reference"])
            self.assertEqual([len(part) for part in seen], [144896, segments.READY - 144896])
            np.testing.assert_array_equal(np.concatenate(seen), samples.astype(np.float32) / 32768)
            self.assertFalse(configs[0]["qwen_final"])
            self.assertEqual(closed, [True])
            self.assertNotIn(str(wav), json.dumps(row))

    def test_cli_writes_private_template_and_requires_manual_reference(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "case.jsonl"
            args = ["explicit.wav", "--model-dir", "explicit-model", "--output", str(output)]
            def fake(*args, **kwargs):
                return dict(parts=["PRIVATE"], reference=None, source="offline_wav_redecode")
            log = io.StringIO()
            with redirect_stdout(log):
                self.assertEqual(main(args, capture_fn=fake), 0)
            self.assertNotIn("PRIVATE", log.getvalue())
            with self.assertRaisesRegex(ValueError, "Human reference required at line 1"):
                list(cases(output))
            original = output.read_bytes()
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                main(args, capture_fn=lambda *a, **k: self.fail("must not decode twice"))
            self.assertEqual(original, output.read_bytes())
            row = json.loads(output.read_text())
            row["reference"] = "EXPECTED"
            output.write_text(json.dumps(row), encoding="utf-8")
            self.assertEqual(list(cases(output)), [(1, ("PRIVATE",), "EXPECTED")])

    def test_invalid_audio_is_rejected_before_model_load(self):
        with tempfile.TemporaryDirectory() as directory:
            wav = Path(directory) / "generated.wav"
            with wave.open(str(wav), "wb") as out:
                out.setparams((2, 2, 16000, 0, "NONE", "not compressed"))
                out.writeframes(b"\0" * 32)
            with self.assertRaisesRegex(ValueError, "Expected PCM16"):
                capture(wav, directory, engine_factory=lambda cfg: self.fail("model must not load"))
