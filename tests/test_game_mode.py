"""Manual CUDA suspension. No device, microphone or user profile required."""
import queue
import sys
import threading
import time
import unittest
from unittest.mock import Mock, patch

import numpy as np

from app import tray
from app.asr import AsrEngine
from app.game_mode import GameMode
from app.main import Controller


class ManualGameModeTests(unittest.TestCase):
    def setUp(self):
        c = self.c = Controller.__new__(Controller)
        c.q = queue.Queue()
        c.state = "idle"
        c.stopping = False
        c.after = Mock()
        c.tray = Mock()
        c.overlay = Mock()
        c.session = 0
        c.cfg = dict(qwen_final=True, final_backend="cuda17")
        e = self.engine = c.engine = AsrEngine(c.cfg)
        e._ready = True
        e._final, e._online = object(), object()
        self.first = e.gpu = self.worker("cuda17")
        c.game = GameMode(c)
        factory = patch("app.asr.CudaWorker", side_effect=self.worker)
        self.factory = factory.start()
        self.addCleanup(factory.stop)

    @staticmethod
    def worker(name):
        w = Mock(backend=name, ready=False, started=threading.Event())
        w.close.side_effect = lambda: w.started.set() or True
        return w

    def dispatch(self, cmd="game_toggle"):
        self.c.post(cmd)
        self.c.poll()

    def wait(self, predicate):
        end = time.monotonic() + 3
        while not predicate():
            if time.monotonic() >= end:
                self.fail("timeout waiting for tray event")
            time.sleep(.005)
            self.c.poll()

    def toggle(self):
        self.dispatch()
        self.wait(lambda: not self.c.game._switching)

    def test_preserves_cpu_preview_and_preferences_and_restores_after_warmup(self):
        e = self.engine
        cpu, preview = e._final, e._online
        self.toggle()
        self.assertTrue(self.c.game.enabled)
        self.first.close.assert_called_once()
        self.assertIsNone(e.gpu)
        self.assertIn("游戏模式", e.final_status)
        self.assertEqual(self.c.cfg, dict(qwen_final=True, final_backend="cuda17"))
        self.toggle()
        w = e.gpu
        self.assertFalse(self.c.game.enabled)
        self.assertIs(cpu, e._final)
        self.assertIs(preview, e._online)
        audio = np.ones(1000, dtype=np.float32)
        with patch.object(e, "_decode_once", return_value="本地测试"):
            self.assertEqual(e.decode_segment(audio), "本地测试")
        self.assertEqual(e.last_backend, "cpu")
        w.ready = True
        w.started.set()
        self.wait(lambda: "已恢复" in self.c.tray.notify.call_args.args[0])
        w.decode.return_value = "恢复成功"
        self.assertEqual(e.decode_segment(audio), "恢复成功")
        self.assertEqual(e.last_backend, "cuda17")

    def test_busy_defers_and_allows_cancelling_pending_request(self):
        for state in ("recording", "decoding", "awaiting_confirm"):
            self.c.state = state
            self.dispatch()
            self.assertTrue(self.c.game.pending)
            self.dispatch()
            self.assertFalse(self.c.game.pending)
            self.first.close.assert_not_called()
        self.dispatch()
        self.dispatch("cancel")
        self.assertEqual(self.c.state, "idle")
        self.wait(lambda: not self.c.game._switching)
        self.first.close.assert_called_once()

    def test_switch_does_not_block_event_loop_or_interrupt_decode(self):
        with self.engine._lock:
            self.dispatch()
            self.assertFalse(self.c.game.available)
            self.first.close.assert_not_called()
        self.wait(lambda: not self.c.game._switching)
        self.first.close.assert_called_once()

    def test_reload_and_backend_change_while_suspended(self):
        self.toggle()
        e = self.engine
        e.close()
        e.cfg["final_backend"] = "cuda06"
        e.switch_backend()
        self.factory.assert_not_called()
        e._ready = True
        self.toggle()
        self.factory.assert_called_once_with("cuda06")
        e.gpu.started.set()

    def test_cpu_or_remote_does_not_force_cuda(self):
        self.toggle()
        self.engine.cfg = dict(qwen_final=False, final_backend="cpu")
        self.assertTrue(self.c.game.available)
        self.toggle()
        self.assertFalse(self.c.game.available)
        self.toggle()
        self.factory.assert_not_called()

    def test_failed_warmup_does_not_loop(self):
        self.toggle()
        self.toggle()
        self.engine.gpu.started.set()
        self.wait(lambda: "预热失败" in self.c.tray.notify.call_args.args[0])
        self.factory.assert_called_once()

    def test_suspend_during_warmup_ignores_late_notification(self):
        self.toggle()
        self.toggle()
        old = self.engine.gpu
        self.toggle()
        self.assertTrue(old.started.is_set())
        old.ready = True
        self.c.tray.notify.reset_mock()
        self.c.handle("game_ready", old)
        self.c.tray.notify.assert_not_called()
        self.assertIsNone(self.engine.gpu)

    def test_exit_stops_late_restore(self):
        self.toggle()
        self.engine.shutdown_gpu()
        self.engine.set_game_mode(False)
        self.factory.assert_not_called()

    def test_unconfirmed_exit_is_reported(self):
        self.first.close.side_effect = None
        self.first.close.return_value = False
        self.toggle()
        self.assertIn("未能确认", self.c.tray.notify.call_args.args[0])

    @unittest.skipUnless(sys.platform == "win32", "Windows tray")
    def test_real_menu_item_sends_toggle_and_tracks_checkmark(self):
        with patch("pystray.Icon") as icon:
            tray.build(self.c)
            from pystray import Menu
            items = icon.call_args.args[3].items
            item, settings, about, gap, quit_item = items[-5:]
            self.assertIs(gap, Menu.SEPARATOR)
            self.assertEqual([settings.text, about.text, quit_item.text], ["设置…", "关于鲸尾", "退出"])
            self.assertIn("游戏模式", item.text)
            self.engine.cfg = dict(final_backend="cpu")
            self.assertFalse(item.enabled)
            self.assertIn("仅本地 CUDA", item.text)
            self.engine.cfg = self.c.cfg
            self.assertTrue(item.enabled)
            self.assertFalse(item.checked)
            item(self.c.tray)
            self.c.poll()
            self.wait(lambda: not self.c.game._switching)
            self.assertTrue(item.checked)
            self.assertIn("已暂停", item.text)
            with patch.object(self.c, "open_settings") as open_settings:
                settings(self.c.tray)
                about(self.c.tray)
                self.c.poll()
                self.assertEqual([c.args for c in open_settings.call_args_list], [(), ("about",)])
