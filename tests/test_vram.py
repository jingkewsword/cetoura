"""Synthetic pressure and tray behavior, no CUDA or input events."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import Mock, patch

from app import vram
from app.vram import CONFIRM, MIB, NORMAL, Pressure, VramWatch


class PressureTests(unittest.TestCase):
    def test_spike_sustained_threshold_hysteresis_and_recovery(self):
        pressure = Pressure()
        for second, mib, delay, low in [
                (0, 900, CONFIRM, False), (5, 1100, NORMAL, False),
                (35, 1024, CONFIRM, False), (40, 1024, CONFIRM, False),
                (45, 1024, CONFIRM, True), (50, 1025, CONFIRM, True),
                (55, 1535, CONFIRM, True), (60, 1536, NORMAL, False)]:
            reason, period = pressure.observe(mib * MIB, second)
            self.assertEqual((period, pressure.low), (delay, low))
            self.assertEqual("建议开启游戏模式" in reason, low)

    def test_sleep_and_missing_values_break_continuity(self):
        p = Pressure()
        for now in (0, 5, 200, 205):
            p.observe(0, now)
            self.assertFalse(p.low)
        p.reset()
        p.observe(0, 210)
        self.assertFalse(p.low)

    def test_wrong_handle_or_impossible_measurement_is_rejected(self):
        api = vram.Nvml.__new__(vram.Nvml)
        api.dll, api.uuid = Mock(), None
        api.dll.nvmlDeviceGetHandleByUUID.side_effect = lambda _, ptr: setattr(ptr._obj, "value", 1) or 0
        api.dll.nvmlDeviceGetUUID.side_effect = lambda _, buf, size: setattr(buf, "value", b"GPU-b") or 0
        with self.assertRaises(OSError):
            api.read(b"GPU-a")
        api.dll.nvmlDeviceGetMemoryInfo.assert_not_called()
        api.dll.nvmlDeviceGetMemoryInfo.return_value = 0
        with self.assertRaises(OSError):
            api.read(b"GPU-b")  # Zero total memory.

    def test_bounded_local_log(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("app.paths.base_dir", return_value=folder))
        with patch.object(vram, "LIMIT", 180):
            for free in range(4):
                vram._record((free * MIB, 12000 * MIB), "复核中")
        files = list((folder / "logs").iterdir())
        self.assertEqual(len(files), 2)
        for f in files:
            row = json.loads(f.read_text("utf-8"))
            self.assertEqual(set(row), {"version", "time", "free_mib", "total_mib", "reason"})
            self.assertIn(row["free_mib"], (2, 3))


class ObserverTests(unittest.TestCase):
    def setUp(self):
        c = self.c = Mock(state="idle")
        c.engine.cfg = dict(qwen_final=True, final_backend="cuda17")
        c.engine.game_mode = c.game.enabled = c.game.pending = False
        c.engine.gpu = Mock(state="ready", backend="cuda17", live_uuid=b"GPU-a")
        self.watch = VramWatch(c)
        self.api = self.enterContext(patch("app.vram.Nvml"))
        self.record = self.enterContext(patch("app.vram._record"))
        self.addCleanup(self.watch.stop)

    def replay(self, values):
        session = self.watch.session = Mock()
        session.is_set.return_value = False
        def advance(delay):
            if self.record.call_count == len(values):
                self.watch.stop()
        session.wait.side_effect = advance
        self.api.return_value.read.side_effect = [
            (mib * MIB, 12288 * MIB) if mib is not None else OSError() for mib in values]
        with patch("app.vram.time.monotonic", side_effect=range(0, 500, 5)):
            self.watch._run(session)
        self.c.engine.set_game_mode.assert_not_called()
        self.c.engine.gpu.close.assert_not_called()
        self.c.engine.switch_backend.assert_not_called()
        self.assertTrue(all(call.args[0] == "vram_status" for call in self.c.post.call_args_list))
        return [call.args[1] for call in self.record.call_args_list]

    def test_missing_sample_resets_low_run_and_never_switches(self):
        reasons = self.replay([800, 900, None, 800, 800, 800, 8000])
        self.assertIn("不作建议", reasons[2])
        self.assertEqual([i for i, s in enumerate(reasons) if "建议开启" in s], [5])
        self.assertEqual(reasons[-1], "无需避让")

    def test_busy_only_advises_waiting(self):
        self.c.state = "decoding"
        self.assertIn("听写结束后", self.replay([0, 0, 0])[-1])

    def test_unknown_device_cpu_and_manual_modes_skip_nvml(self):
        self.assertFalse(self.watch.enabled)
        for obj, attr, value in [(self.c.engine.gpu, "live_uuid", None),
                                 (self.c.game, "pending", True), (self.c.game, "enabled", True),
                                 (self.c.engine, "game_mode", True), (self.c.engine, "cfg", {})]:
            with patch.object(obj, attr, value):
                self.replay([0])
                self.record.reset_mock()
        self.api.assert_not_called()

    def test_off_during_query_drops_late_result_and_closes_reader(self):
        started, done, resume = threading.Event(), threading.Event(), threading.Event()
        def read(_):
            started.set()
            resume.wait(3)
            return 0, 12288 * MIB
        self.api.return_value.read.side_effect = read
        self.api.return_value.shutdown.side_effect = done.set
        self.watch.toggle()
        self.assertTrue(started.wait(2))
        self.watch.toggle()
        resume.set()
        self.assertTrue(done.wait(2))
        self.assertFalse(self.watch.enabled)
        self.record.assert_not_called()
        self.c.post.assert_not_called()
