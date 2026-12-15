"""Regression checks for routing, cancellation and foreground delivery."""

import unittest
from unittest.mock import Mock, patch

import numpy as np

from app import config, online_asr
from app.main import Controller
from app.ui_engines import EnginePage

TARGET = (1, 2, 3, 4)


def controller():
    c = Controller.__new__(Controller)
    c.cfg = dict(config.DEFAULTS)
    c.engine, c.overlay, c.root = Mock(), Mock(), Mock()
    c.tray = c.lexicon = c._finishing = None
    c.state, c.session = "decoding", 3
    c.paste_target = TARGET
    c.post, c.archive = Mock(), Mock()
    c.last_dictation = "先前的文字"
    return c


class DeliveryTests(unittest.TestCase):
    def test_local_pauses_preserve_original_and_never_call_service(self):
        c = controller()
        c.cfg.update(asr_active="local", normalize_numbers=True, llm_enabled=True,
                     asr_profiles=[dict(online_asr.LOCAL, clean_pauses=True)])
        c.engine.decode.return_value = "我觉得，嗯，应该先看小鱼幺二幺四吧。"
        with patch("app.main.PostEditor") as editor, patch("app.online_asr.transcribe") as send:
            c._decode_worker(np.ones(16000), None, 3)
            c.post.assert_called_once_with("final", (3, (
                "我觉得，嗯，应该先看小鱼1214吧。", "我觉得应该先看小鱼1214吧。")))
            editor.assert_not_called()
            send.assert_not_called()

    def test_no_implicit_pause_or_number_cleanup(self):
        c = controller()
        raw = "我觉得，嗯，应该先看小鱼幺二幺四吧。"
        c.engine.decode.return_value = raw
        c._decode_worker(np.ones(16000), None, 3)
        c.post.assert_called_once_with("final", (3, (raw, raw)))

    def test_press_keeps_original_target(self):
        c = controller()
        c.capturing_key = False
        c.state = "idle"
        c.start_recording = lambda: setattr(c, "state", "recording")
        c.stop_recording = Mock()
        c.handle("press", (1.0, TARGET))
        c.handle("release", 1.1)
        c.handle("press", (1.4, (9, 9, 9, 9)))
        self.assertEqual(c.paste_target, TARGET)
        c.stop_recording.assert_called_once()

    @patch("app.hotkeys.user32.GetAsyncKeyState", return_value=0)
    @patch("app.winutil.needs_admin_for_foreground", return_value=False)
    @patch("app.winutil.blocked_input", return_value=False)
    @patch("app.hotkeys.send_text")
    @patch("pyperclip.copy")
    def test_recheck_focus_and_send_result(self, copy, send, *_):
        c = controller()
        with patch("app.winutil.input_target", side_effect=[TARGET, (1, 9, 3, 4)]):
            self.assertTrue(c.paste("新内容", TARGET))
        self.assertTrue(c.paste("托盘", None))
        send.assert_not_called()
        with patch("app.winutil.input_target", return_value=TARGET):
            copy.reset_mock()
            self.assertIsNone(c.paste("新内容", TARGET))
            send.assert_called_once_with("新内容")
            copy.assert_not_called()
            send.side_effect = OSError
            self.assertTrue(c.paste("新内容", TARGET))
        copy.assert_called_with("新内容")

    @patch("app.main.tray_mod.set_state")
    @patch("pyperclip.copy")
    def test_success_and_failure_visibility(self, copy, _):
        for reason, duration in ((None, .15), ("无法编辑", 3.5)):
            c = controller()
            with patch.object(c, "_type_text", return_value=reason):
                c.deliver("内容")
            c.overlay.hide_after.assert_called_once_with(duration)
            if reason:
                copy.assert_called_once_with("内容")
                self.assertIn("已复制", c.overlay.flash.call_args.args[0])
            else:
                copy.assert_not_called()
                c.overlay.flash.assert_not_called()

    @patch("app.main.tray_mod.set_state")
    def test_retry_after_copy_failure(self, _):
        c = controller()
        with patch("pyperclip.copy", side_effect=OSError):
            c.handle("final", (3, ("原文", "输出")))
        self.assertEqual(c.state, "awaiting_confirm")
        self.assertEqual(c.pending_text, "输出")
        c.paste = Mock(return_value=None)
        c.confirm_action()
        c.paste.assert_called_once_with("输出", TARGET)
        self.assertEqual(c.state, "idle")
        self.assertEqual(c.last_dictation, "原文")

    @patch("app.main.tray_mod.set_state")
    def test_stale_requests(self, _):
        c = controller()
        c.cancel_recording()
        c.state = "decoding"
        c.overlay.reset_mock()
        c.paste = Mock()
        c.handle("final", (3, ("旧原文", "旧输出")))
        c.handle("decode_notice", (3, "旧提示"))
        c.handle("decode_error", (3, "旧错误"))
        c.paste.assert_not_called()
        c.overlay.flash.assert_not_called()
        self.assertEqual(c.state, "decoding")
        self.assertEqual(c.last_dictation, "先前的文字")

    @patch("app.main.tray_mod.set_state")
    def test_cancel_during_service(self, _):
        c = controller()
        c.cfg.update(asr_active="x", asr_profiles=[dict(id="x", kind="qwen", polish=True)],
                     final_backend="cuda17", qwen_final=True, llm_provider="local", debug_capture=True)
        self.assertFalse(online_asr.local_config(c.cfg)["qwen_final"])

        def delayed(*args):
            c.cancel_recording()
            return "迟到的结果"

        with patch("app.online_asr.transcribe", side_effect=delayed) as send, \
                patch("app.main.PostEditor") as editor:
            c._decode_worker(np.ones(16000), None, 3)
            c._decode_worker(np.ones(16000), None, 3)
            send.assert_called_once()
            editor.assert_not_called()
            c.archive.save.assert_not_called()
            c.post.assert_not_called()

    @patch("app.main.tray_mod.set_state")
    @patch("app.online_asr.transcribe", side_effect=AssertionError("duplicate upload"))
    @patch("app.online_asr.start_stream")
    def test_stream_owns_live_preview_and_final(self, connect, *_):
        c = controller()
        c.state, c.recorder, c.last_trigger = "idle", Mock(), "hotkey"
        c.cfg.update(asr_active="x", asr_profiles=[dict(id="x", kind="qwen_stream")])
        c.start_recording()
        live = connect.return_value
        c.recorder.start.assert_called_once_with(live.feed)
        c.engine.new_preview.assert_not_called()
        connect.call_args.args[1]("草稿")
        c.post.assert_called_once_with("partial", (4, "草稿"))
        c.state = "decoding"
        live.finish.return_value = "定稿"
        c._decode_worker(np.ones(16000), live, c.session)
        c.post.assert_called_with("final", (4, ("定稿", "定稿")))
        live.cancel.assert_not_called()
        c.engine.decode.assert_not_called()

    @patch("app.online_asr.local_files", return_value=True)
    def test_stream_failure_uses_only_the_opted_in_local_fallback(self, _):
        c = controller()
        p = dict(id="x", kind="funasr", fallback=False)
        c.cfg.update(asr_active="x", asr_profiles=[p])
        live = Mock()
        live.finish.side_effect = online_asr.RecognitionError("断开")
        samples = np.ones(16000)
        c._decode_worker(samples, live, c.session)
        c.engine.decode.assert_not_called()
        self.assertEqual(c.post.call_args.args[0], "decode_error")
        p["fallback"] = True
        c.engine.decode.return_value = "本地"
        c._decode_worker(samples, live, c.session)
        c.engine.decode.assert_called_once_with(samples)
        c.post.assert_called_with("final", (3, ("本地", "本地")))

    def test_polish_needs_a_specific_provider_and_credentials(self):
        page = EnginePage.__new__(EnginePage)
        page.current = "local"
        page.items = {"local": dict(online_asr.LOCAL, polish=True)}
        page.keys = {}
        for provider in ("auto", "", "local"):
            with self.assertRaises(ValueError):
                page.apply(dict(config.DEFAULTS, llm_task="none", llm_provider=provider))
