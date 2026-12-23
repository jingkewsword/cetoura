"""Real native callbacks through a synthetic PortAudio transport. No device I/O."""
from pathlib import Path
import threading
import unittest
from unittest.mock import Mock, patch

import numpy as np
import sounddevice as sd

from app import audio, native
from app.segments import LiveTranscript, chunks

DLL = native.load(Path(__file__).resolve().parents[1] / "experiments/gpui-overlay/native/target/release")


class Stream:
    active = True
    closed = False
    first = last = None

    def __init__(self, **kw):
        self.options = kw

    def feed(self, a, flags=0):
        ptr = sd._ffi.from_buffer(a)
        return self.options["callback"](ptr, sd._ffi.NULL, a.size, sd._ffi.NULL, flags, self.options["userdata"])

    def start(self):
        if self.first is not None:
            self.feed(self.first)

    def stop(self, **kw):
        if self.last is not None:
            self.feed(self.last)
        self.active = False

    def close(self, **kw):
        self.closed = True


@unittest.skipUnless(DLL, "build release native component before running callback tests")
class NativeCapture(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(native, "lib", DLL))
        self.enterContext(patch.object(sd, "_StreamBase", Stream))
        self.enterContext(patch.object(sd, "InputStream", side_effect=AssertionError("unexpected fallback")))
        self.rec = audio.Recorder({"max_seconds": 600, "device": 17})
        self.addCleanup(self.rec.stop, discard=True)

    def test_boundaries_and_stream_order(self):
        data = np.random.default_rng(5).uniform(-1, 1, 970 * 512 + 31).astype("float32")
        self.enterContext(patch.object(Stream, "first", data[:512]))
        self.enterContext(patch.object(Stream, "last", data[-31:]))
        preview, seen, ready = [], [], threading.Event()
        def decode(samples):
            seen.append(samples)
            ready.set()
            return "合成"
        live = LiveTranscript(decode, preview.append, lambda _: None)
        self.addCleanup(live.cancel)
        self.rec.start(live.feed)
        stream = self.rec.stream
        kw = stream.options
        self.assertEqual([kw[k] for k in ("samplerate", "channels", "dtype", "blocksize", "device")],
                         [16000, 1, "float32", 512, 17])
        for i in range(512, data.size-31, 512):
            self.assertEqual(stream.feed(data[i:i+512]), 0)
        self.assertTrue(ready.wait(2))
        np.testing.assert_array_equal(self.rec.snapshot(4800), data[-4831:-31])
        self.assertAlmostEqual(self.rec.level(), self.rec.rms(data[-4831:-31]), places=5)
        result = self.rec.stop()
        live.finish()
        self.assertTrue(stream.closed)
        self.assertEqual(self.rec.stop().size, 0)
        np.testing.assert_array_equal(result, data)
        np.testing.assert_array_equal(np.concatenate(seen), data)
        self.assertEqual([len(a) for a in seen], [len(a) for a in chunks(data)])
        self.assertAlmostEqual(self.rec.signal[0], self.rec.rms(data), places=5)
        self.assertEqual(self.rec.signal[1], np.abs(data).max())
        self.assertTrue(preview)
        self.assertEqual(preview[0].size, 512)

    def test_full_and_input_errors_do_not_return_partial_take(self):
        self.rec.cfg["max_seconds"] = 5
        data = np.zeros(7*16000, np.float32)
        for flag in (0, 1, 2):
            self.rec.start()
            stream = self.rec.stream
            self.assertEqual(stream.feed(data), 0)
            self.assertEqual(stream.feed(data[:1], flag), 2)
            self.assertTrue(self.rec.failed())
            with self.assertRaises(audio.CaptureError):
                self.rec.stop()
            self.assertTrue(stream.closed)
        self.rec.start()
        self.rec.stream.active = False
        self.assertTrue(self.rec.failed())
        with self.assertRaises(audio.CaptureError):
            self.rec.stop()

    def test_cancel_restart_and_start_error(self):
        with patch.object(Stream, "start", side_effect=OSError("busy")):
            with self.assertRaises(OSError):
                self.rec.start()
        self.assertFalse(self.rec.recording)
        received = []
        self.rec.start(received.append)
        self.rec.stream.feed(np.ones(19, np.float32))
        self.rec.stop(discard=True)
        self.assertEqual(received, [])
        self.rec.start(received.append)
        self.rec.stream.feed(np.zeros(8, np.float32))
        result = self.rec.stop()
        self.assertEqual(self.rec.signal, (0, 0))
        self.assertEqual(len(received), 1)
        np.testing.assert_array_equal(result, received[0])

    def test_key_path_cancel_error_then_one_final(self):
        from queue import Queue
        from tests.test_delivery import controller
        self.enterContext(patch("app.main.tray_mod.set_state"))
        c = controller()
        c.cfg.update(mode="hold", partial_enabled=False, dictation_stats=False,
                     log_timing=False, save_transcript=False, save_audio=False)
        c.recorder, c.state = self.rec, "idle"
        c.engine.loaded, c.engine.gpu = True, None
        c.engine.decode_segment.return_value = "合成"
        c.paste = Mock(return_value=None)
        events = Queue()
        c.post = lambda cmd, value: events.put((cmd, value))
        data = np.linspace(.1, .8, 16000, dtype=np.float32)
        c._handle_key("press", 1.)
        c.recorder.stream.feed(data[:512])
        c.cancel_recording()
        c._handle_key("press", 3.)
        c.recorder.stream.feed(data[:512], 2)
        c.level_tick(c.session)
        self.assertEqual(c.state, "idle")
        c.engine.decode_segment.assert_not_called()
        c.paste.assert_not_called()
        c._handle_key("press", 5.)
        for i in range(0, len(data), 512):
            c.recorder.stream.feed(data[i:i+512])
        c._handle_key("release", 6.)
        event = events.get(timeout=2)
        c.handle(*event)
        c.handle(*event)
        np.testing.assert_array_equal(c.engine.decode_segment.call_args.args[0], data)
        c.paste.assert_called_once()

    def test_late_callback_after_driver_error(self):
        self.rec.start()
        stream = self.rec.stream
        stream.stop = stream.close = Mock(side_effect=OSError("disconnected"))
        with self.assertRaises(audio.CaptureError):
            self.rec.stop()
        self.rec.start()
        self.assertEqual(stream.feed(np.ones(512, np.float32)), 2)
        self.assertEqual(self.rec.stop().size, 0)

    def test_consumer_exception_stops_take(self):
        self.rec.start(Mock(side_effect=RuntimeError()))
        self.rec.stream.feed(np.zeros(512, np.float32))
        with self.assertRaises(audio.CaptureError):
            self.rec.stop()
