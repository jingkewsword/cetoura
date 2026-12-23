"""GPUI 浮窗的进程边界。按钮只允许操作当前显示的这一轮听写。"""
import io
import unittest
from unittest.mock import Mock

from app.gpui_overlay import GpuiOverlay
from app.main import Controller


class OverlayTests(unittest.TestCase):
    def setUp(self):
        self.c = Controller.__new__(Controller)
        self.c.post = Mock()
        self.overlay = self.c.overlay = GpuiOverlay({}, self.c.post)
        self.c.cancel_recording = Mock()
        self.c.confirm_action = Mock()

    def test_preview_preserves_buttons_and_late_click_does_not_affect_new_session(self):
        ov = self.overlay
        ov.start_listening()
        first = ov.generation
        ov.set_text("旧" * 256 + "新的预览")
        ov.commands.get_nowait()
        cmd = ov.commands.get_nowait()
        self.assertEqual(cmd["id"], first)
        self.assertEqual(len(cmd["text"]), 256)
        self.assertTrue(cmd["text"].endswith("新的预览"))
        self.c.handle("overlay_click", (ov, first, "confirm"))
        self.c.confirm_action.assert_called_once()
        ov.show_busy()
        self.c.handle("overlay_click", (ov, ov.generation, "confirm"))
        self.c.confirm_action.assert_called_once()
        ov.start_listening()
        self.c.handle("overlay_click", (ov, first, "cancel"))
        self.c.cancel_recording.assert_not_called()
        self.c.handle("overlay_click", (ov, ov.generation, "cancel"))
        self.c.cancel_recording.assert_called_once()

    def test_hidden_preview_does_not_hide_confirmation_or_failure(self):
        ov = self.overlay
        ov.cfg["overlay_enabled"] = False
        ov.start_listening()
        ov.set_text("不显示")
        ov.set_level(.5)
        for _ in range(2):
            self.assertEqual(ov.commands.get_nowait(), {"op": "hide", "ms": 0})
        ov.show_confirm("待确认")
        self.assertEqual(ov.commands.get_nowait()["stage"], "confirm")
        ov.flash("已复制")
        self.assertEqual(ov.commands.get_nowait()["stage"], "flash")
        self.assertEqual(ov.commands.get_nowait(), {"op": "hide", "ms": 1600})

    def test_pipe_disconnect_restores_pending_text_without_delivering(self):
        c, ov = self.c, self.overlay
        c.state, c.pending_text = "awaiting_confirm", "只等待确认"
        c._fallback_overlay = Mock()
        ov.process = Mock(stdout=io.StringIO("ready\nconfirm 12\n"))
        ov._read()
        c.post.assert_any_call("overlay_click", (ov, 12, "confirm"))
        c.post.assert_called_with("overlay_exit", ov)
        c.handle("overlay_exit", ov)
        c.overlay.show_confirm.assert_called_once_with(c.pending_text)
        c.handle("overlay_exit", ov)
        c.handle("overlay_click", (ov, 12, "confirm"))
        c.confirm_action.assert_not_called()
        c._fallback_overlay.assert_called_once()

    def test_full_queue_requests_fallback_without_waiting(self):
        ov = self.overlay
        for _ in range(ov.commands.maxsize):
            ov.set_text("预览")
        ov.show_confirm("待确认")
        self.c.post.assert_called_once_with("overlay_exit", ov)

    def test_duplicate_click_and_timeout(self):
        ov = self.overlay
        ov.process = Mock(stdout=io.StringIO("ready\nkeyboard 1\nkeyboard 3\ncancel 3\n"))
        ov._read()
        self.c.post.assert_any_call("overlay_click", (ov, 1, "keyboard"))
        self.c.post.assert_any_call("overlay_click", (ov, 3, "cancel"))
        self.assertEqual(self.c.post.call_count, 3)  # includes exit
        ov.recovery("确认")
        ov.expires = 0
        self.assertFalse(ov.accepts(ov.generation))
        ov.receipt()
        self.assertFalse(ov.accepts(ov.generation))
