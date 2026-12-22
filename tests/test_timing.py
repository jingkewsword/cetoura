"""Synthetic sessions only. No network, microphone, clipboard or real input."""
import json
from pathlib import Path
import queue
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

import numpy as np

from app import config, online_asr, paths, realtime_asr, timing
from app.main import Controller
from tests.test_realtime_asr import Server


class TimingTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(paths, "base_dir", return_value=self.root))
        self.enterContext(patch.object(online_asr, "local_files", return_value=True))
        self.enterContext(patch.object(online_asr, "credential", return_value="secret"))
        self.connect = self.enterContext(patch.object(realtime_asr, "connect"))
        self.enterContext(patch("app.main.tray_mod.set_state"))
        self.log = timing.TimingLog()
        self.addCleanup(self.log.shutdown)

    def controller(self, enabled=True, fallback=False):
        profile = dict(id="private", name="name", kind="qwen_stream", edit_mode="raw",
                       region="北京", fallback=fallback, online_hotwords_enabled=True,
                       online_hotwords="云棉", key_ref="secret")
        c = Controller.__new__(Controller)
        c._pending_delivery_retry = False
        c.cfg = dict(config.DEFAULTS, asr_active="private", asr_profiles=[profile], log_timing=enabled)
        c.timings = self.log
        self.log.enable(enabled)
        c.recorder, c.engine, c.overlay, c.archive, c.after = (Mock() for _ in range(5))
        c.recorder.stop.return_value = np.ones(8000, dtype=np.float32)
        c.recorder.rms.return_value = .5
        c.engine.decode.return_value = "本地结果"
        c.tray, c.state, c.session, c.capturing_key = None, "idle", 0, False
        c.q = queue.Queue()
        c.paste = Mock(return_value=None)
        return c

    def dictate(self, c, peer):
        self.connect.return_value = peer
        c.handle("press", (time.monotonic() - 1, (1, 2, 3, 4)))
        c._live.feed(c.recorder.stop.return_value)
        c.handle("release", time.monotonic())
        while c.state != "idle":
            c.handle(*c.q.get(timeout=2))
        c.archive.save.assert_not_called()
        self.assertEqual(len(peer.commands), 2)
        return peer.commands[0]["payload"]

    def rows(self):
        self.log.pending.join()
        return [json.loads(line) for line in timing.path().read_bytes().splitlines()]

    def test_independent_close_and_unchanged_requests(self):
        before = Server()
        before.on_finish = lambda: before.sentence(1, "模拟文本", True)
        payload = self.dictate(self.controller(False), before)
        self.assertFalse(timing.path().exists())
        self.assertIsNone(self.log.worker)
        release = threading.Event()
        self.addCleanup(release.set)

        class Slow(Server):
            def __exit__(self, *_):
                release.wait(3)
                self.closed.set()
                raise OSError("secret")

        after = Slow()
        after.on_finish = lambda: after.sentence(1, "模拟文本", True)
        c = self.controller()
        self.assertEqual(payload, self.dictate(c, after))
        c.paste.assert_called_once_with("模拟文本", (1, 2, 3, 4))
        self.assertFalse(after.closed.is_set())
        release.set()
        row, = self.rows()
        self.assertEqual(row["outcome"], "sent")
        self.assertFalse(row["fallback"])
        self.assertEqual(set(row), {"version", "id", "at", "kind", "edit", "outcome", "ms", "fallback"})
        self.assertEqual(set(row["ms"]), (set(timing.STAGES) - {"fallback", "confirmation"}) | {"close"})
        for value in ("模拟文本", "云棉", "secret", "private", "right ctrl", "name"):
            self.assertNotIn(value, str(row))
        self.assertIn("已发送 1 次", timing.summary())
        self.assertIn("P95", timing.summary())

    def test_failure_fallback_cancellation_and_epoch(self):
        for fallback in (False, True):
            c = self.controller(fallback=fallback)
            peer = Server()
            peer.on_finish = lambda: peer.sentence(1, "未完成")
            self.dictate(c, peer)
            self.assertEqual(c.engine.decode.call_count, int(fallback))
            self.assertEqual(c.paste.call_count, int(fallback))

        c = self.controller()
        self.connect.return_value = peer = Server()
        c.handle("press", (time.monotonic(), (1, 2, 3, 4)))
        self.assertTrue(peer.requested.wait(1))
        c.cancel_recording()
        c.paste.assert_not_called()
        rows = self.rows()
        self.assertEqual([r["outcome"] for r in rows], ["decode_error", "sent", "cancelled"])
        self.assertTrue(rows[1]["fallback"])
        self.assertIn("fallback", rows[1]["ms"])
        self.assertEqual(len({r["id"] for r in rows}), 3)
        self.assertNotIn("本地结果", str(rows))
        self.assertIn("共 3 次，回退 1 次", timing.summary())

        late = self.log.begin(online_asr.LOCAL)
        self.log.enable(False)
        self.log.begin(online_asr.LOCAL).finish("empty")
        self.log.enable(True)
        late.finish("sent")
        self.assertEqual(self.rows(), rows)

    def test_io_errors_rotation_restart_and_damaged_line(self):
        self.log.enable(True)
        with patch.object(timing, "_append", side_effect=PermissionError("private")):
            self.log.begin(online_asr.LOCAL).finish("silent")
            self.log.pending.join()
            self.assertFalse(timing.path().exists())
            self.assertIn("未写入", self.log.report())
        with patch.object(timing, "MAX_BYTES", 260):
            for _ in range(10):
                self.log.begin(online_asr.LOCAL).finish("silent")
            self.log.pending.join()
        files = list(timing.path().parent.iterdir())
        self.assertEqual(len(files), 4)
        self.assertTrue(all(file.stat().st_size <= 260 for file in files))
        with timing.path().open("ab") as stream:
            stream.write(b'{bad\n')
        self.assertIn("共 4 次", timing.summary())
        restarted = timing.TimingLog()
        restarted.enable(True)
        restarted.begin(online_asr.LOCAL).finish("cancelled")
        restarted.shutdown()
        self.assertIn("共 5 次", timing.summary())
