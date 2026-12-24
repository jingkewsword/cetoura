"""Regression checks for routing, cancellation and foreground delivery."""

from contextlib import nullcontext
import ctypes
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import numpy as np

from app import config, dictation_stats, hotkeys, online_asr, pasteboard, paths, winutil
from app.main import Controller
from app.web_focus import Focus
from app import web_focus
from app import settings_profiles

TARGET = (1, 2, 3, 4)


def controller():
    c = Controller.__new__(Controller)
    c.cfg = dict(config.DEFAULTS)
    c._rejected_paste = set()
    c.engine, c.overlay, c.after = Mock(), Mock(), Mock()
    c.tray = c.lexicon = c._finishing = None
    c.state, c.session = "decoding", 3
    c.paste_target = TARGET
    c.post, c.archive = Mock(), Mock()
    c.last_dictation = "先前的文字"
    c.last_output, c._last_output_until = "", None
    return c


class DeliveryTests(unittest.TestCase):
    @patch("app.web_focus._caret_writable")
    def test_only_supplement_custom_without_value(self, caret):
        for evidence, expected in [(None, "unknown_type"), (False, "READ_ONLY"), (True, "writable_caret")]:
            caret.return_value = evidence
            focus = web_focus._editor(None, (1,), False, True)
            self.assertEqual(web_focus.category(focus), expected)
        caret.reset_mock()
        self.assertTrue(web_focus._editor(None, (1,), True, True).writable)
        caret.assert_not_called()
        self.assertTrue(web_focus._editor(None, (1,), False, False).caret)
        caret.assert_called_once()

    @patch("app.main.tray_mod.set_state")
    def test_silent_dispatch_and_unknown_repeat(self, _):
        c = controller()
        c._stats = stats = Mock()
        c._sample = sample = Mock()
        c.paste = Mock(return_value=winutil.InputIssue.KEYS_SENT)
        c.deliver("合成")
        stats.finish.assert_called_once_with("dispatched", 0)
        sample.finish.assert_called_once_with("dispatched")
        c.overlay.hide_now.assert_called_once()
        c.overlay.flash.assert_not_called()
        c._feedback(winutil.InputIssue.PARTIAL)
        with patch("app.main.time.monotonic", side_effect=[1, 1, 2, 2]):
            c._recover("keyboard")
            c.paste.assert_called_once()
            c._recover("keyboard")
            self.assertEqual(c.paste.call_count, 2)

    @patch("app.main.log.info")
    def test_anonymous_delivery_event(self, log):
        c = controller()
        c.cfg["log_timing"] = True
        c.paste("私密正文", None)
        self.assertIn("MISSING", str(log.call_args))
        self.assertNotIn("私密正文", str(log.call_args))
        for flag in ("log_timing", "runtime_log"):
            log.reset_mock()
            c.cfg.update(log_timing=True, runtime_log=True)
            c.cfg[flag] = False
            c.paste("私密正文", None)
            log.assert_not_called()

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

    @patch("app.main.tray_mod.set_state")
    def test_unsent_results_are_not_copies(self, _):
        for issue in (winutil.InputIssue.UNCERTAIN, winutil.InputIssue.PASTE_TIMEOUT,
                      winutil.InputIssue.RESTORE_PENDING):
            with self.subTest(issue=issue):
                c = controller()
                c._stats = stats = Mock()
                c._sample = sample = Mock()
                c.paste = Mock(return_value=issue)
                c.deliver("定稿")
                c.confirm_action()
                c.paste.assert_called_once()
                stats.finish.assert_called_once_with("failed", 0)
                sample.finish.assert_called_once_with("write_error")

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

    @patch("app.pasteboard.copy_final")
    def test_no_previous_output_or_active_recording(self, copy):
        c = controller()
        c.state, c.last_output = "idle", ""
        c.handle("copy_last", None)
        self.assertIn("没有可复制", c.overlay.flash.call_args.args[0])
        c.state, c.last_output = "recording", "旧稿"
        c.handle("copy_last", None)
        copy.assert_not_called()
        c.overlay.flash.assert_called_once()

    @patch("app.hotkeys.user32.GetAsyncKeyState", return_value=0)
    @patch("app.winutil.needs_admin_for_foreground", return_value=False)
    @patch("app.winutil.prepare_input", return_value=None)
    @patch("app.hotkeys.send_text")
    @patch("app.pasteboard.copy_final")
    def test_recheck_focus_and_send_result(self, copy, send, *_):
        c = controller()
        with patch("app.winutil.input_target", side_effect=[TARGET, (1, 9, 3, 4)]):
            self.assertTrue(c.paste("新内容", TARGET))
        self.assertTrue(c.paste("托盘", None))
        send.assert_not_called()
        with patch("app.winutil.input_target", return_value=TARGET):
            copy.reset_mock()
            self.assertEqual(c.paste("新内容", TARGET), winutil.InputIssue.KEYS_SENT)
            send.assert_called_once_with("新内容")
            copy.assert_not_called()
            send.side_effect = OSError
            self.assertEqual(c.paste("新内容", TARGET), winutil.InputIssue.UNCERTAIN)
            copy.assert_not_called()
            send.side_effect = hotkeys.IncompleteInput(0, 6)
            self.assertTrue(c.paste("新内容", TARGET))
        copy.assert_not_called()

    @patch("app.main.tray_mod.set_state")
    @patch("app.hotkeys.user32.GetAsyncKeyState", return_value=0)
    @patch("app.winutil.needs_admin_for_foreground", return_value=False)
    @patch("app.winutil.input_target", return_value=TARGET)
    @patch("app.winutil.prepare_input", return_value=None)
    @patch("app.hotkeys.user32.SendInput")
    @patch("app.pasteboard.copy_final")
    def test_partial_input_requires_manual_recovery(self, copy, send, *_):
        for accepted in (1, 2, 3, 5):
            with self.subTest(accepted=accepted):
                send.reset_mock()
                copy.reset_mock()
                send.return_value = accepted
                c = controller()
                c._sample = sample = Mock()
                c._stats = session = dictation_stats.Session()
                session.begin_call(dictation_stats.STREAM, "北京")
                session.call_success = True
                session.observe(dict(input_tokens=12, output_tokens=3))
                with tempfile.TemporaryDirectory() as root, patch.object(paths, "settings_dir", return_value=Path(root)):
                    c.handle("final", (3, ("鲸鱼", "小🐋")))
                    row = json.loads(dictation_stats.path().read_bytes())[session.day][session.call]
                sample.finish.assert_called_once_with("write_error")
                self.assertEqual((row["failed"], row["calls"], row["input"], row["output"]), (1, 1, 12, 3))
                for key in ("success", "chars", "success_samples", "call_failed", "call_cancelled"):
                    self.assertNotIn(key, row)
                self.assertEqual(c.state, "idle")
                self.assertEqual(c.pending_text, "")
                self.assertEqual(c.last_dictation, "鲸鱼")
                self.assertIn("先核对", c.overlay.flash.call_args.args[0])
                self.assertNotIn("Ctrl+V", c.overlay.flash.call_args.args[0])
                c.confirm_action()
                copy.assert_not_called()
                c.handle("copy_last", None)
                copy.assert_called_once_with("小🐋")
                send.assert_called_once()

    @patch("app.main.tray_mod.set_state")
    @patch("app.pasteboard.copy_final")
    @patch("app.winutil.input_target", return_value=TARGET)
    @patch("app.winutil.needs_admin_for_foreground", return_value=False)
    def test_success_and_failure_visibility(self, admin, target, copy, _):
        for reason, duration in ((None, .15), (winutil.InputIssue.LIMIT, 3.5)):
            c = controller()
            with patch.object(c, "_type_text", return_value=reason):
                c.deliver("内容")
            c.overlay.hide_after.assert_called_once_with(duration)
            if reason:
                copy.assert_called_once_with("内容", automatic=True)
                self.assertIn("已复制", c.overlay.flash.call_args.args[0])
            else:
                copy.assert_not_called()
                c.overlay.flash.assert_not_called()

    @patch("app.main.tray_mod.set_state")
    @patch("app.winutil.input_target", return_value=None)
    @patch("app.hotkeys.user32.GetAsyncKeyState", return_value=0)
    def test_retry_after_copy_failure(self, *_):
        c = controller()
        c._stats = stats = Mock()
        c._sample = sample = Mock()
        with patch("app.pasteboard.copy_final", side_effect=OSError):
            c.handle("final", (3, ("原文", "输出")))
        stats.finish.assert_called_once_with("failed", 0)
        sample.finish.assert_called_once_with("write_error")
        self.assertIn("找回定稿", c.overlay.flash.call_args.args[0])
        with patch("app.pasteboard.copy_final") as copy:
            c.confirm_action()
            copy.assert_not_called()
            c.handle("copy_last", None)
            copy.assert_called_once_with("输出")
        self.assertEqual(c.state, "idle")
        self.assertEqual(c.last_dictation, "原文")
        self.assertEqual(c.last_output, "输出")

    @patch("app.main.tray_mod.set_state")
    @patch("app.pasteboard.copy_final")
    def test_cancelled_confirmation_keeps_previous_output(self, copy, _):
        c = controller()
        c.cfg["paste"] = False
        c.last_output = "已提交"
        with patch("app.main.time.monotonic", return_value=100):
            c._last_output_until = 101
            c.handle("final", (3, ("新原文", "未确认")))
            self.assertEqual(c.state, "awaiting_confirm")
            c.cancel_recording()
            self.assertEqual(c.last_dictation, "新原文")
            c.handle("copy_last", None)
        copy.assert_called_once_with("已提交")

    @patch("app.main.tray_mod.set_state")
    @patch("app.main.time.monotonic", return_value=100)
    def test_recovery_expires_without_copy_extending_or_clearing_clipboard(self, clock, _):
        c = controller()
        c.paste = Mock(return_value=winutil.InputIssue.SENT_UNCONFIRMED)
        c._copy_text = Mock(return_value=True)
        result = "原样定稿 🐋\n第二行"
        c.deliver(result)
        delay, expire, deadline = c.after.call_args.args
        self.assertEqual((delay, deadline), (180000, 280))
        self.assertTrue(c.can_copy_last())
        self.assertEqual(c.last_dictation, "先前的文字")
        c._copy_text.assert_not_called()
        clock.return_value = 279
        c.handle("copy_last", None)
        c._copy_text.assert_called_once_with(result)
        c.after.assert_called_once()
        clock.return_value = 280
        self.assertFalse(c.can_copy_last())
        # The tray event may arrive first; it must guard the same deadline.
        c.handle("copy_last", None)
        self.assertEqual(c.last_output, "")
        expire(deadline)
        c._copy_text.assert_called_once_with(result)
        c.paste.assert_called_once_with(result, TARGET)

    @patch("app.main.time.monotonic", return_value=100)
    def test_new_result_replaces_old_without_stale_timer_clearing_it(self, clock):
        c = controller()
        menu = []
        c.tray = Mock()
        c.tray.update_menu.side_effect = lambda: menu.append(c.can_copy_last())
        c.paste = Mock(return_value=winutil.InputIssue.UNCERTAIN)
        c._copy_text = Mock(return_value=True)
        c.deliver("第一段")
        _, old_expire, old_deadline = c.after.call_args.args
        clock.return_value = 160
        c.deliver("第二段")
        _, expire, deadline = c.after.call_args.args
        clock.return_value = 280
        old_expire(old_deadline)
        self.assertEqual(c.last_output, "第二段")
        c.cfg["delivery_mode"] = "keyboard"
        self.assertFalse(c.can_copy_last())
        c.handle("copy_last", None)
        c._copy_text.assert_not_called()
        c.cfg["delivery_mode"] = "smart"
        self.assertTrue(c.can_copy_last())
        clock.return_value = 340
        expire(deadline)
        self.assertEqual(c.last_output, "")
        self.assertFalse(c.can_copy_last())
        self.assertEqual(menu, [True, True, False])

    @patch("app.main.tray_mod.set_state")
    @patch("app.main.time.monotonic", return_value=100)
    def test_explicit_clipboard_retry_does_not_renew_recovery(self, clock, _):
        c = controller()
        c.paste = Mock(return_value=winutil.InputIssue.PARTIAL)
        c.deliver("同一段")
        self.assertEqual(c.state, "idle")
        clock.return_value = 280
        c._expire_last_output(280)
        c._recover("keyboard")
        c.paste.assert_called_once()
        self.assertEqual(c.state, "idle")
        self.assertEqual(c.last_output, "")
        c.after.assert_called_once()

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

    @patch("app.main.PostEditor")
    @patch("app.online_asr.transcribe", side_effect=AssertionError("duplicate upload"))
    def test_message_cleanup(self, send, editor):
        for mode in ("raw", "preview", "local", "api"):
            c = controller()
            p = dict(id="m", kind="qwen_message", disfluency_removal_enabled=True,
                     edit_mode=mode, clean_pauses=True, trim_period=False)
            c.cfg.update(asr_active="m", asr_profiles=[p], llm_provider="local")
            live = Mock()
            raw = "我觉得，嗯，应该先看。"
            live.finish.return_value = raw
            editor.return_value.edit.return_value = "模型定稿"
            c._decode_worker(np.ones(16000), live, c.session)
            expected = {"local": "我觉得应该先看。", "api": "模型定稿"}.get(mode, raw)
            c.post.assert_called_once_with("final", (3, (raw, expected)))
            live.finish.assert_called_once()
            send.assert_not_called()
            self.assertEqual(editor.return_value.edit.call_count, int(mode == "api"))

    @patch("app.online_asr.local_files", return_value=True)
    def test_message_timeout_fallback(self, _):
        c = controller()
        p = dict(id="m", kind="qwen_message", fallback=True, edit_mode="raw")
        c.cfg.update(asr_active="m", asr_profiles=[p])
        live = Mock()
        live.finish.side_effect = online_asr.RecognitionError("超时")
        c.engine.decode.return_value = "本地尾字"
        c._decode_worker(np.ones(16000), live, c.session)
        c.engine.decode.assert_called_once()
        c.post.assert_called_with("final", (3, ("本地尾字", "本地尾字")))

    def test_polish_needs_a_specific_provider_and_credentials(self):
        cfg = dict(config.DEFAULTS)
        values = dict(settings_profiles.snapshot(cfg), cleanup="api")
        for provider in ("auto", "", "local"):
            with self.assertRaises(ValueError):
                settings_profiles.prepare(cfg, dict(values, provider=provider))


class NativeEditTests(unittest.TestCase):
    def setUp(self):
        self.c = controller()
        self.enterContext(patch("app.main.tray_mod.set_state"))
        self.enterContext(patch("app.hotkeys.user32.GetAsyncKeyState", return_value=0))
        self.enterContext(patch("app.winutil.needs_admin_for_foreground", return_value=False))
        self.focus = self.enterContext(patch("app.winutil.input_target", return_value=TARGET))
        self.send = self.enterContext(patch("app.hotkeys.send_text"))
        self.copy = self.enterContext(patch("app.pasteboard.copy_final"))
        user = self.user = self.enterContext(patch("app.winutil.user32"))
        user.GetWindowLongW.return_value = 0x80
        user.GetClassNameW.side_effect = self.get_class
        user.GetWindowThreadProcessId.side_effect = self.get_owner
        user.SendMessageTimeoutW.side_effect = self.message
        self.messages = []
        self.password, self.timeout, self.ignore_write = 0, None, False
        self.limit, self.length, self.selection = 8, 8, (3, 6)
        self.replacements = []

    @staticmethod
    def get_class(hwnd, buf, size):
        buf.value = "EDIT"
        return 4

    @staticmethod
    def get_owner(hwnd, pid):
        pid._obj.value = TARGET[3]
        return TARGET[2]

    def message(self, hwnd, code, wparam, lparam, flags, timeout, result):
        self.assertEqual(hwnd, TARGET[1])
        self.assertTrue(0 < timeout <= 100)
        self.assertTrue(flags & winutil.SMTO_ABORTIFHUNG)
        self.messages.append(code)
        if self.timeout == code:
            return 0
        if code == winutil.EM_GETPASSWORDCHAR:
            result._obj.value = self.password
        elif code == winutil.EM_GETLIMITTEXT:
            result._obj.value = self.limit
        elif code == winutil.WM_GETTEXTLENGTH:
            result._obj.value = self.length
        elif code == winutil.EM_GETSEL:
            for address, index in zip((wparam, lparam), self.selection):
                ctypes.c_uint32.from_address(address).value = index
        elif code == winutil.WM_PASTE:
            self.selection = (6, 6)
        elif code == winutil.EM_REPLACESEL:
            self.assertEqual(wparam, 1)  # 保留撤销
            text = ctypes.wstring_at(lparam)
            self.replacements.append(text)
            if not self.ignore_write:
                size = len(text.encode("utf-16-le")) // 2
                start, end = self.selection
                self.length += size - (end - start)
                self.selection = (start + size,) * 2
        else:
            self.fail(f"Unexpected message {code}")
        return 1

    def tearDown(self):
        self.send.assert_not_called()

    def test_replace_selection_at_limit_and_recover_exact_output(self):
        self.c.handle("final", (3, ("鲸鱼", "小🐋")))
        self.assertEqual(self.replacements, ["小🐋"])
        self.assertEqual(self.selection, (6, 6))
        self.copy.assert_not_called()
        self.c.overlay.flash.assert_not_called()
        self.c.handle("copy_last", None)
        self.copy.assert_called_once_with("小🐋")
        self.assertEqual(self.c.last_dictation, "鲸鱼")

    def test_long_selection_positions_do_not_wrap(self):
        self.length = self.limit = 70000
        self.selection = (69996, 69999)
        self.c.deliver("小🐋")
        self.assertEqual(self.replacements, ["小🐋"])
        self.copy.assert_not_called()

    def test_limit_prevents_truncation_before_overwriting_selection(self):
        self.c.deliver("大蓝🐋")
        self.assertNotIn(winutil.EM_REPLACESEL, self.messages)
        self.copy.assert_called_once_with("大蓝🐋", automatic=True)
        message = self.c.overlay.flash.call_args.args[0]
        self.assertIn("长度限制", message)
        self.assertNotIn("Ctrl+V", message)

    def test_manual_copy_failure_keeps_output_for_retry(self):
        self.c.deliver("小🐋")
        self.copy.side_effect = [OSError, None]
        self.c.handle("copy_last", None)
        self.assertIn("复制失败", self.c.overlay.flash.call_args.args[0])
        self.c.handle("copy_last", None)
        self.copy.assert_called_with("小🐋")
        self.assertIn("已复制", self.c.overlay.flash.call_args.args[0])
        self.assertEqual(self.replacements, ["小🐋"])

    def test_sensitive_or_unverified_edits_stop_before_write(self):
        self.user.GetWindowLongW.return_value = winutil.ES_PASSWORD
        self.assertEqual(self.c.paste("例子", TARGET), winutil.InputIssue.PASSWORD)
        self.assertFalse(self.messages)
        self.user.GetWindowLongW.return_value = 0x80
        self.password = 42
        self.assertEqual(self.c.paste("例子", TARGET), winutil.InputIssue.PASSWORD)
        self.password = 0
        self.timeout = winutil.EM_GETSEL
        self.assertEqual(self.c.paste("例子", TARGET), winutil.InputIssue.UNAVAILABLE)
        self.assertNotIn(winutil.EM_REPLACESEL, self.messages)
        self.copy.assert_not_called()

    def test_owner_or_style_changed(self):
        self.user.GetWindowLongW.side_effect = [0x80, 0x80 | winutil.ES_PASSWORD]
        self.assertEqual(self.c.paste("例子", TARGET), winutil.InputIssue.UNAVAILABLE)
        self.user.GetWindowLongW.side_effect = None
        self.user.GetWindowThreadProcessId.side_effect = None
        self.user.GetWindowThreadProcessId.return_value = 999
        self.assertEqual(self.c.paste("例子", TARGET), winutil.InputIssue.UNAVAILABLE)
        self.assertNotIn(winutil.EM_REPLACESEL, self.messages)
        self.copy.assert_not_called()

    def test_readonly_control_and_focus_change_prevent_writes(self):
        self.user.GetWindowLongW.return_value = winutil.ES_READONLY
        self.assertIn("只读", self.c.paste("例子", TARGET))
        self.assertNotIn(winutil.EM_REPLACESEL, self.messages)
        self.user.GetWindowLongW.return_value = 0x80
        self.focus.side_effect = [TARGET, (1, 8, 3, 4)]
        self.assertIn("焦点已变", self.c.paste("例子", TARGET))
        self.assertIn(winutil.EM_GETSEL, self.messages)
        self.assertNotIn(winutil.EM_REPLACESEL, self.messages)

    def test_write_timeout_or_ignored_write_never_replays(self):
        self.ignore_write = True
        for timeout in (winutil.EM_REPLACESEL, None):
            self.timeout = timeout
            self.messages.clear()
            self.c.paste_target = TARGET
            self.c.deliver("例子")
            self.c.confirm_action()
            self.assertEqual(self.messages.count(winutil.EM_REPLACESEL), 1)
            self.assertIn("先核对", self.c.overlay.flash.call_args.args[0])
            self.copy.assert_not_called()

    @patch("app.pasteboard.TemporaryText.install")
    def test_explicit_paste_only_once_and_restores(self, install):
        self.c.cfg["delivery_mode"] = "paste"
        install.return_value.wait_for = None
        self.c.deliver("小🐋")
        self.c.confirm_action()
        install.assert_called_once_with("小🐋")
        self.assertEqual(self.messages.count(winutil.WM_PASTE), 1)
        install.return_value.restore.assert_called_once()
        self.assertNotIn(winutil.EM_REPLACESEL, self.messages)
        self.copy.assert_not_called()

    @patch("app.pasteboard.TemporaryText.install")
    def test_paste_loses_focus_or_clipboard_after_install(self, install):
        self.c.cfg["delivery_mode"] = "paste"
        install.return_value.wait_for = None
        self.focus.side_effect = [TARGET, TARGET, None]
        self.c.deliver("小🐋")
        install.return_value.restore.assert_called_once()
        self.copy.assert_not_called()
        self.copy.reset_mock()
        self.focus.side_effect = None
        install.return_value.current.return_value = False
        self.c.paste_target = TARGET
        self.c.deliver("小🐋")
        self.assertNotIn(winutil.WM_PASTE, self.messages)
        self.copy.assert_not_called()

    @patch("app.winutil.paste_finished", return_value=False)
    @patch("app.pasteboard.TemporaryText.install")
    def test_timed_out_paste_does_not_expose_previous_clipboard_or_retry(self, install, finished):
        self.c.cfg["delivery_mode"] = "paste"
        self.timeout = winutil.WM_PASTE
        self.c.deliver("小🐋")
        self.c.confirm_action()
        token = install.return_value
        self.assertEqual(token.wait_for, TARGET[1])
        token.restore.assert_not_called()
        finished.return_value = True
        self.c._expire_clipboard(token)
        token.restore.assert_called_once()
        self.assertEqual(self.messages.count(winutil.WM_PASTE), 1)

    @patch("app.pasteboard.TemporaryText.install")
    def test_password_never_uses_any_mode(self, install):
        self.user.GetWindowLongW.return_value = winutil.ES_PASSWORD
        for mode in ("smart", "keyboard", "paste"):
            self.c.cfg["delivery_mode"] = mode
            self.assertEqual(self.c.paste("例子", TARGET), winutil.InputIssue.PASSWORD)
        self.copy.assert_not_called()
        install.assert_not_called()

    @patch("app.pasteboard.TemporaryText.install")
    @patch("app.hotkeys.user32.SendInput", return_value=4)
    @patch("app.winutil.app_name", return_value="synthetic")
    @patch("app.web_focus.request")
    @patch("app.web_focus.read", return_value=Focus((7,), True))
    def test_chromium_shortcut_but_no_console_paste(self, read, request, app, send, install):
        self.c.cfg["delivery_mode"] = "smart_paste"
        for name in ("ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS", "Chrome_RenderWidgetHostHWND"):
            self.user.GetClassNameW.side_effect = lambda hwnd, buf, size: setattr(buf, "value", name) or len(name)
            if name.startswith("Chrome"):
                self.assertEqual(self.c.paste("鲸" * 80, TARGET), winutil.InputIssue.UNAVAILABLE)
                self.c._web_id = read.return_value
            result = self.c.paste("鲸" * 80, TARGET)
            if name.startswith("Chrome"):
                self.assertEqual(request.call_count, 2)
                self.assertEqual(result, winutil.InputIssue.SENT_UNCONFIRMED)
                send.assert_called_once()
            else:
                self.assertEqual(result, winutil.InputIssue.BLOCKED)
                install.assert_not_called()
                send.assert_not_called()

    def test_controls_never_reach_replacement(self):
        self.assertEqual(self.c.paste("有\x00截断", TARGET), winutil.InputIssue.INVALID)
        self.copy.assert_not_called()
        self.assertIn("特殊字符", self.c.paste("表\t格", TARGET))
        self.assertEqual(self.c.paste("换\n行", TARGET), winutil.InputIssue.SPECIAL)
        self.assertNotIn(winutil.EM_REPLACESEL, self.messages)


class ModeTests(unittest.TestCase):
    def setUp(self):
        self.c = controller()
        self.enterContext(patch("app.main.tray_mod.set_state"))
        self.enterContext(patch("app.hotkeys.user32.GetAsyncKeyState", return_value=0))
        self.enterContext(patch("app.winutil.needs_admin_for_foreground", return_value=False))
        self.focus = self.enterContext(patch("app.winutil.input_target", return_value=TARGET))
        self.prepare = self.enterContext(patch("app.winutil.prepare_input", return_value=None))
        self.send = self.enterContext(patch("app.hotkeys.send_text"))
        self.copy = self.enterContext(patch("app.pasteboard.copy_final"))
        self.install = self.enterContext(patch("app.pasteboard.TemporaryText.install"))
        self.install.return_value.wait_for = None
        self.keys = self.enterContext(patch("app.hotkeys.user32.SendInput", return_value=4))

    @patch("app.winutil.chromium", return_value=True)
    @patch("app.winutil.app_name", return_value="synthetic")
    @patch("app.web_focus.request")
    def test_late_reply_requires_original_safe_target(self, request, *_):
        import queue
        for result in (Focus((2,), True), Focus((1,), False), winutil.InputIssue.PASSWORD, Focus((1,), True)):
            c = controller()
            c._focus_request = Mock()
            c._focus_request.get.side_effect = [queue.Empty, Focus((1,), True)]
            request.return_value.get.return_value = result
            c.deliver("合成")
        self.send.assert_called_once_with("合成")
        self.copy.assert_not_called()

    @patch("app.winutil.chromium", return_value=True)
    def test_shared_window_alone_never_authorizes_even_manual(self, _):
        for mode in (None, "keyboard", "paste", "retry_paste"):
            self.assertEqual(self.c.paste("合成", TARGET, mode), winutil.InputIssue.UNAVAILABLE)
        self.send.assert_not_called()
        self.keys.assert_not_called()
        self.install.assert_not_called()

    def test_hotkey_collision_and_no_synthetic_enter(self):
        for spec in ("ctrl", "left ctrl", "v", "ctrl+v"):
            c = controller()
            c.cfg.update(delivery_mode="smart_paste", hotkey=spec)
            for mode in (None, "retry_paste"):
                self.assertEqual(c.paste("换\n行", TARGET, mode), winutil.InputIssue.HOTKEY)
        self.keys.assert_not_called()
        self.send.assert_not_called()
        self.install.assert_not_called()
        for spec in ("alt+v", "right ctrl", "f9"):
            self.assertFalse(hotkeys.paste_triggers_hotkey(spec))

    @patch("app.main.log.info")
    def test_anonymous_format_categories_obey_both_gates(self, log):
        self.install.side_effect = pasteboard.UnsupportedFormat("private-format-identifier")
        for runtime, timing in ((True, True), (True, False), (False, True)):
            self.c.cfg.update(delivery_mode="smart_paste", runtime_log=runtime, log_timing=timing)
            log.reset_mock()
            self.c.paste("鲸"*80, TARGET)
            self.assertEqual(any("snapshot" in str(x) for x in log.call_args_list), runtime and timing)
            self.assertNotIn("private-format", str(log.call_args_list))
            self.assertNotIn("鲸", str(log.call_args_list))

    @patch("app.web_focus.request")
    @patch("app.web_focus.read", return_value=winutil.InputIssue.READ_ONLY)
    def test_same_hwnd_without_current_identity_never_auto_copies(self, read, request):
        c = self.c
        c._web_id = Focus((17,), True)
        c.deliver("合成")
        self.assertEqual(c._unsent[0].text, "合成")
        self.copy.assert_not_called()
        self.send.assert_not_called()
        self.install.assert_not_called()

    def test_automatic_copy_needs_known_non_sensitive_target(self):
        for reason in (winutil.InputIssue.MISSING, winutil.InputIssue.DENIED, winutil.InputIssue.CHANGED,
                       winutil.InputIssue.PASSWORD, winutil.InputIssue.UNAVAILABLE, winutil.InputIssue.BLOCKED):
            self.c._last_target = TARGET
            self.assertIsNone(self.c._auto_copy(reason, "合成"))
        self.copy.assert_not_called()
        self.copy.side_effect = pasteboard.UnsupportedFormat("other")
        self.c.paste = Mock(return_value=winutil.InputIssue.LIMIT)
        self.c.deliver("合成")
        self.copy.assert_called_once_with("合成", automatic=True)
        self.assertEqual(self.c._unsent[0].text, "合成")
        self.assertIn("已保留原剪贴板", self.c.overlay.flash.call_args.args[0])

    @patch("app.web_focus.input_target", return_value=TARGET)
    @patch("app.web_focus.time.sleep")
    @patch("app.web_focus._identity")
    def test_capture_keeps_original_identity(self, identity, sleep, target):
        unknown = Focus((3,), False, True)
        for second, expected in ((Focus((3,), True, True), Focus((3,), True, True)),
                                 (Focus((4,), True), winutil.InputIssue.CHANGED),
                                 (winutil.InputIssue.UNAVAILABLE, unknown),
                                 (winutil.InputIssue.PASSWORD, winutil.InputIssue.PASSWORD)):
            identity.side_effect = [unknown, second]
            self.assertEqual(web_focus._capture(None, TARGET, float("inf")), expected)
        self.assertEqual(sleep.call_count, 4)

    @patch("app.winutil.chromium", return_value=True)
    @patch("app.winutil.app_name", return_value="synthetic")
    @patch("app.web_focus.request")
    @patch("app.web_focus.read", return_value=Focus((3,), True, True))
    def test_custom_editor_rechecks_short_and_long(self, read, *_):
        c = self.c
        c._web_id = Focus((3,), False, True)
        c.deliver("短句")
        self.send.assert_called_once_with("短句")
        c._web_id = Focus((3,), True, True)
        c.paste_target = TARGET
        c.deliver("长" * 81)
        self.keys.assert_called_once()
        self.install.assert_called_once()
        self.send.assert_called_once()
        self.copy.assert_not_called()
        self.assertEqual(c.overlay.hide_now.call_count, 2)

    @patch("app.web_focus.request")
    @patch("app.web_focus.read", return_value=Focus((3,), False, True))
    def test_unknown_custom_requires_same_explicit_target(self, read, *_):
        from app.gpui_overlay import GpuiOverlay
        c = self.c
        c.cfg.update(beep=False, copy_on_failure=True)
        ov = c.overlay = GpuiOverlay(c.cfg, c.post)
        c._web_id = read.return_value
        c.deliver("定稿")
        self.copy.assert_not_called()
        self.assertEqual(ov.stage, "recovery")
        def click():
            c.handle("overlay_click", (ov, ov.generation, "keyboard"))
        click()
        read.return_value = Focus((4,), True)
        click()
        self.send.assert_not_called()
        self.assertEqual(ov.stage, "copy_only")
        c._web_id = read.return_value = Focus((3,), False, True)
        c.paste_target = TARGET
        c.deliver("定稿")
        read.return_value = Focus((3,), True, True)
        click()
        self.send.assert_not_called()
        old = ov.generation
        click()
        c.handle("overlay_click", (ov, old, "keyboard"))
        self.send.assert_called_once_with("定稿")
        self.assertIsNone(c._web_id)
        self.assertIsNone(ov.stage)

    @patch("app.web_focus.request")
    @patch("app.web_focus.read")
    def test_unknown_custom_opt_out_and_protected_controls(self, read, *_):
        for mode, enabled in (("keyboard", True), ("smart", False)):
            c = self.c
            c.cfg.update(delivery_mode=mode, copy_on_failure=enabled)
            c._web_id = read.return_value = Focus((3,), False, True)
            c.paste_target = TARGET
            c.deliver("定稿")
        c.cfg.update(delivery_mode="smart", copy_on_failure=True)
        for issue in (winutil.InputIssue.PASSWORD, winutil.InputIssue.DISABLED,
                      winutil.InputIssue.READ_ONLY, winutil.InputIssue.BLOCKED):
            c._web_id = issue
            c.paste_target = TARGET
            c.deliver("定稿")
        self.copy.assert_not_called()
        self.send.assert_not_called()
        self.install.assert_not_called()

    def test_legacy_modes_keep_manual_paste_and_smart_consent(self):
        for size in (5, 79, 80, 81, 480):
            self.assertEqual(self.c.paste("鲸" * size, TARGET), winutil.InputIssue.KEYS_SENT)
            self.send.assert_called_with("鲸" * size)
        self.c.deliver("甲\n乙")
        self.assertIn("托盘", self.c.overlay.flash.call_args.args[0])
        self.install.assert_not_called()
        self.keys.assert_not_called()
        c = controller()
        c.cfg["delivery_mode"] = "paste"
        c.deliver("鲸" * 80)
        self.assertEqual(c.last_output, "鲸" * 80)
        c.after.assert_any_call(30000, c._expire_clipboard, self.install.return_value)
        self.assertIn("30 秒内粘贴", c.overlay.flash.call_args.args[0])
        self.keys.assert_not_called()

    @patch("app.main.time.monotonic", return_value=100)
    def test_manual_paste_can_be_replaced_before_expiry(self, clock):
        c = self.c
        c.cfg["delivery_mode"] = "paste"
        first = pasteboard.TemporaryText(10, 11, b"original")
        second = pasteboard.TemporaryText(20, 21, b"original")
        with patch.object(pasteboard, "_locked", return_value=nullcontext()), \
                patch.object(pasteboard, "_write") as write, \
                patch.object(pasteboard, "user") as user:
            def install(text):
                token = first if text == "第一段" else second
                if token is second:
                    write.assert_called_once_with(b"original")
                user.GetClipboardOwner.return_value = token.hwnd
                user.GetClipboardSequenceNumber.return_value = token.sequence
                return token

            self.install.side_effect = install
            self.assertIn("30 秒内粘贴", c.paste("第一段", TARGET))
            clock.return_value = 102
            self.assertIn("30 秒内粘贴", c.paste("第二段", TARGET))
            c.after.assert_any_call(30000, c._expire_clipboard, first)
            c.after.assert_any_call(30000, c._expire_clipboard, second)
            clock.return_value = 130
            c._expire_clipboard(first)
            self.assertIs(c._temporary, second)
            write.assert_called_once_with(b"original")
        self.keys.assert_not_called()

    @patch("app.main.time.sleep")
    @patch("app.main.time.monotonic", return_value=100)
    def test_quit_after_manual_paste_does_not_wait_or_overwrite(self, clock, sleep):
        c = self.c
        c.cfg["delivery_mode"] = "paste"
        c.native_settings = c._live = None
        c.game = Mock()
        c.timings, c.timers = Mock(), Mock(queue=[])
        token = self.install.return_value = pasteboard.TemporaryText(10, 11, b"original")
        with patch.object(pasteboard, "_locked", return_value=nullcontext()), \
                patch.object(pasteboard, "_write") as write, \
                patch.object(pasteboard, "user") as user:
            user.GetClipboardOwner.return_value = token.hwnd
            user.GetClipboardSequenceNumber.return_value = token.sequence
            self.assertIn("30 秒内粘贴", c.paste("旧听写", TARGET))
            clock.return_value = 102
            # 同一窗口所有者的新序号也不是这次临时复制。
            user.GetClipboardSequenceNumber.return_value += 1
            c.quit()
            sleep.assert_not_called()
            write.assert_not_called()
            user.DestroyWindow.assert_called_once()
        self.assertTrue(c.stopping)
        self.assertIsNone(c._temporary)
        self.keys.assert_not_called()

    @patch("app.main.time.monotonic", return_value=10)
    def test_persistent_shortcut_also_reserves_read_window(self, clock):
        c = self.c
        c.cfg["delivery_mode"] = "smart_paste"
        c._receipt = 41
        self.install.return_value = pasteboard.Persistent(41)
        with patch("app.pasteboard.user") as user:
            user.GetClipboardSequenceNumber.return_value = 41
            self.assertEqual(c.paste("长" * 80, TARGET), winutil.InputIssue.SENT_UNCONFIRMED)
            self.assertEqual(c._auto_paste_until, 10.3)
            clock.return_value = 10.1
            self.assertEqual(c.paste("乙" * 80, TARGET), winutil.InputIssue.RESTORE_PENDING)
            self.install.assert_called_once()
            self.keys.assert_called_once()

    def test_auto_paste_threshold_and_delayed_restore(self):
        self.c.paste("鲸" * 79, TARGET)
        self.send.assert_called_once_with("鲸" * 79)
        self.install.assert_not_called()
        self.keys.assert_not_called()
        for mode, text in (("smart_paste", "鲸" * 80), ("smart_paste", "换\n行")):
            c = controller()
            c.cfg["delivery_mode"] = mode
            c._stats, c._sample = Mock(), Mock()
            stats = c._stats
            self.keys.reset_mock()
            token = self.install.return_value
            token.reset_mock()
            with patch("app.main.time.monotonic", return_value=1) as clock:
                c.deliver(text)
                c.overlay.hide_now.assert_called_once()
                c.confirm_action()
                stats.finish.assert_called_once_with("dispatched", 0)
                self.assertEqual(c.last_output, text)
                c.overlay.flash.assert_not_called()
                self.install.assert_called_with(text)
                self.keys.assert_called_once()
                count, events, _ = self.keys.call_args.args
                self.assertEqual(count, 4)
                self.assertEqual([(e.u.ki.wVk, e.u.ki.dwFlags) for e in events],
                                 [(17, 0), (86, 0), (86, 2), (17, 2)])
                c.after.assert_any_call(300, c._expire_clipboard, token)
                self.assertFalse(c._restore_clipboard())
                clock.return_value = 2
                c._expire_clipboard(Mock())
                token.restore.assert_not_called()
                c._expire_clipboard(token)
                token.restore.assert_called_once()
        self.send.assert_called_once()
        self.copy.assert_not_called()

    def test_recheck_before_shortcut(self):
        self.c.cfg["delivery_mode"] = "smart_paste"
        text = "鲸" * 80
        self.c.paste(text, None)
        self.install.assert_not_called()
        self.focus.side_effect = [TARGET, TARGET, None]
        self.c.paste(text, TARGET)
        self.focus.side_effect = None
        self.prepare.side_effect = [None, winutil.InputIssue.PASSWORD]
        self.c.paste(text, TARGET)
        self.prepare.side_effect = None
        self.install.return_value.current.return_value = False
        self.c.paste(text, TARGET)
        self.install.return_value.current.return_value = True
        with patch("app.hotkeys.user32.GetAsyncKeyState", side_effect=lambda vk: 0x8000 if vk == 86 else 0):
            self.c.paste(text, TARGET)
        self.assertEqual(self.install.return_value.restore.call_count, 4)
        self.keys.assert_not_called()
        self.copy.assert_not_called()
        self.send.assert_not_called()

    def test_partial_shortcut_releases_only_and_preserves_output(self):
        for sent, releases in ((0, []), (1, [17]), (2, [86, 17]), (3, [17])):
            c = controller()
            c.cfg["delivery_mode"] = "smart_paste"
            self.keys.reset_mock()
            self.copy.reset_mock()
            self.keys.side_effect = [sent] + [1] * len(releases)
            c.deliver("鲸" * 80)
            c.confirm_action()
            self.assertEqual(c.last_output, "鲸" * 80)
            c.overlay.flash.assert_called_once()
            self.assertEqual(self.keys.call_count, 1 + len(releases))
            for call, vk in zip(self.keys.call_args_list[1:], releases):
                self.assertEqual(call.args[0], 1)
                key = ctypes.cast(call.args[1], ctypes.POINTER(hotkeys.INPUT)).contents.u.ki
                self.assertEqual((key.wVk, key.dwFlags), (vk, 2))
            if sent:
                self.copy.assert_not_called()
            else:
                self.copy.assert_called_once_with("鲸" * 80, automatic=True)
        self.send.assert_not_called()

    def test_zero_send_does_not_overwrite_pending_restore_or_external_copy(self):
        for pending in (True, False):
            c = controller()
            c.cfg["delivery_mode"] = "smart_paste"
            token = self.install.return_value
            token.restore.return_value = not pending
            token.superseded = not pending
            self.keys.return_value = 0
            c.deliver("鲸" * 81)
            self.copy.assert_not_called()
            self.send.assert_not_called()

    def test_keyboard_never_uses_clipboard_even_on_failure_or_copy_command(self):
        self.c.cfg["delivery_mode"] = "keyboard"
        self.send.side_effect = hotkeys.IncompleteInput(0, 200)
        self.c.deliver("鲸" * 100)
        self.send.assert_called_once()
        self.c.handle("copy_last", None)
        self.c.paste("例子", None)
        self.assertEqual(self.c.state, "idle")
        self.keys.assert_not_called()
        self.copy.assert_not_called()
        self.install.assert_not_called()

    def test_tray_copy_retires_scheduled_restore(self):
        self.c.cfg["delivery_mode"] = "smart_paste"
        self.c.deliver("鲸" * 80)
        token = self.install.return_value
        self.c.handle("copy_last", None)
        self.copy.assert_called_once_with("鲸" * 80)
        token.close.assert_called_once()
        self.c._expire_clipboard(token)
        token.restore.assert_not_called()

    def test_long_native_avoids_clipboard_and_keyboard(self):
        edit = self.prepare.return_value = Mock(spec=winutil.EditReplacement)
        edit.replace.return_value = None
        self.c.deliver("鲸" * 100)
        edit.replace.assert_called_once_with()
        self.keys.assert_not_called()
        self.send.assert_not_called()
        self.copy.assert_not_called()
        self.install.assert_not_called()

    def test_rich_clipboard_is_not_replaced_or_replayed(self):
        self.c.cfg["delivery_mode"] = "paste"
        self.install.side_effect = OSError
        self.c.deliver("示例")
        self.c.confirm_action()
        self.install.assert_called_once()
        self.send.assert_not_called()
        self.copy.assert_not_called()
        self.assertEqual(self.c.last_output, "示例")

    @patch("app.winutil.chromium", return_value=True)
    @patch("app.winutil.app_name", return_value="chrome.exe")
    @patch("app.web_focus.request")
    @patch("app.web_focus.read", return_value=Focus((1, 22), True))
    def test_browser_routes_and_focus(self, read, *_):
        c = self.c
        c._web_id = Focus((1, 22), True)
        self.assertEqual(c.paste("字", TARGET), winutil.InputIssue.KEYS_SENT)
        self.send.assert_called_once()
        self.assertEqual(c.paste("字"*80, TARGET), winutil.InputIssue.SENT_UNCONFIRMED)
        self.keys.assert_called_once()
        read.return_value = Focus((1, 23), True)
        self.assertEqual(c.paste("字", TARGET), winutil.InputIssue.CHANGED)
        read.return_value = winutil.InputIssue.PASSWORD
        self.assertEqual(c.paste("字", TARGET), winutil.InputIssue.PASSWORD)
        self.send.assert_called_once()
        self.keys.assert_called_once()

    @patch("app.winutil.chromium", return_value=True)
    @patch("app.winutil.app_name", return_value="msedge.exe")
    @patch("app.web_focus.request")
    @patch("app.web_focus.read", return_value=Focus((1, 22), True))
    def test_zero_only_fallback_and_application_memory(self, *_):
        c = self.c
        c._web_id = Focus((1, 22), True)
        self.send.side_effect = hotkeys.IncompleteInput(0, 2)
        self.keys.return_value = 0
        self.assertEqual(c.paste("字", TARGET), winutil.InputIssue.REJECTED)
        self.keys.assert_called_once()
        self.assertEqual(c.paste("字", TARGET), winutil.InputIssue.REJECTED)
        self.keys.assert_called_once()
        self.assertEqual(c._rejected_paste, {"msedge.exe"})
        self.send.side_effect = hotkeys.IncompleteInput(1, 2)
        with patch("app.winutil.app_name", return_value="other.exe"):
            self.assertEqual(c.paste("字", TARGET), winutil.InputIssue.PARTIAL)
        self.keys.assert_called_once()

    @patch("app.recovery_sound.play")
    def test_recovery_generation_and_copy_off(self, sound):
        from app.gpui_overlay import GpuiOverlay
        c = self.c
        c.cfg["copy_on_failure"] = False
        ov = c.overlay = GpuiOverlay(c.cfg, c.post)
        self.focus.return_value = None
        c.deliver("定稿")
        self.copy.assert_not_called()
        first = ov.generation
        self.copy.side_effect = [OSError, None]
        c.handle("overlay_click", (ov, first, "copy"))
        self.assertEqual(ov.stage, "copy_only")
        c.handle("overlay_click", (ov, ov.generation, "copy"))
        self.assertEqual(ov.stage, "receipt")
        sound.assert_called_once()
        self.focus.return_value = TARGET
        c.handle("overlay_click", (ov, first, "keyboard"))
        self.send.assert_not_called()
        ident = ov.generation
        for _ in range(2):
            c.handle("overlay_click", (ov, ident, "keyboard"))
        self.send.assert_not_called()
        self.assertEqual(self.copy.call_count, 2)

    @patch("app.winutil.chromium", return_value=True)
    @patch("app.winutil.app_name", return_value="chrome.exe")
    @patch("app.web_focus.request")
    @patch("app.web_focus.read", return_value=Focus((1, 22), True))
    def test_long_zero_paste_rechecks_before_keyboard(self, read, *_):
        c = self.c
        c._web_id = read.return_value
        self.keys.return_value = 0
        text = "鲸" * 80
        self.assertEqual(c.paste(text, TARGET), winutil.InputIssue.KEYS_SENT)
        self.keys.assert_called_once()
        self.send.assert_called_once_with(text)
        self.install.return_value.restore.assert_called_once()
        self.send.reset_mock()
        for changed in (Focus((1, 23), True), winutil.InputIssue.PASSWORD, winutil.InputIssue.UNAVAILABLE):
            # Each independent utterance starts with its own protection state.
            # A changed target must stay protected after the temporary restore.
            attempt = controller()
            attempt._web_id = c._web_id
            read.side_effect = [c._web_id, c._web_id, changed, changed]
            self.assertIn(attempt.paste(text, TARGET), (winutil.InputIssue.CHANGED, changed))
            self.assertTrue(attempt._protect_clipboard)
        read.side_effect = None
        self.assertEqual(c.paste("换\n行", TARGET), winutil.InputIssue.REJECTED)
        c._web_id = read.return_value = Focus((1, 22), False)
        self.assertEqual(c.paste(text, TARGET), winutil.InputIssue.UNAVAILABLE)
        self.send.assert_not_called()

    @patch("app.winutil.chromium", return_value=True)
    @patch("app.winutil.app_name", return_value="chrome.exe")
    @patch("app.web_focus.request")
    @patch("app.web_focus.read", return_value=Focus((1, 22), True))
    def test_no_replay_or_rich_clipboard_overwrite(self, read, *_):
        for sent in (1, 4):
            c = controller()
            c._web_id = read.return_value
            self.keys.return_value = sent
            c.deliver("鲸" * 80)
        self.send.assert_not_called()
        self.install.side_effect = OSError
        self.send.side_effect = hotkeys.IncompleteInput(0, 160)
        self.c._web_id = read.return_value
        self.c.deliver("鲸" * 80)
        self.send.assert_called_once()
        self.copy.assert_not_called()

    @patch("app.recovery_sound.play")
    @patch("app.winutil.chromium", return_value=True)
    @patch("app.winutil.app_name", return_value="chrome.exe")
    def test_focus_timeout_still_allows_direct_copy(self, app, chromium, sound):
        from app.gpui_overlay import GpuiOverlay
        import queue
        c = self.c
        c._focus_request = queue.Queue()
        ov = c.overlay = GpuiOverlay(c.cfg, c.post)
        c.deliver("定稿")
        self.assertEqual(ov.stage, "copy_only")
        sound.assert_called_once()
        self.copy.assert_not_called()
        c.handle("overlay_click", (ov, ov.generation, "copy"))
        self.copy.assert_called_once_with("定稿")
        self.assertEqual(ov.stage, "receipt")
        self.send.assert_not_called()
        self.keys.assert_not_called()

    @patch("app.winutil.chromium", return_value=True)
    @patch("app.winutil.app_name", return_value="orca.exe")
    @patch("app.web_focus.request")
    @patch("app.web_focus.read", return_value=Focus((1, 22), True))
    def test_long_borrow_failures_and_fallback_bounds(self, read, *_):
        for error, issue in ((pasteboard.ClipboardBusy, winutil.InputIssue.COPY_BUSY),
                             (pasteboard.UnsupportedFormat, winutil.InputIssue.CLIPBOARD_FORMAT),
                             (pasteboard.ClipboardChanged, winutil.InputIssue.CLIPBOARD_CHANGED)):
            self.install.side_effect = error("private")
            for text in ("鲸"*80, "鲸"*81, "鲸"*477, "甲\n乙"):
                c = controller()
                c._web_id = read.return_value
                self.send.reset_mock()
                c.cfg.update(log_timing=True, runtime_log=True)
                with self.assertLogs("cetoura", level="INFO") as log:
                    result = c.paste(text, TARGET)
                self.assertIn(issue.name, str(log.output))
                self.assertNotIn("private", str(log.output))
                if error is pasteboard.ClipboardChanged or "\n" in text:
                    self.assertEqual(result, issue)
                    self.send.assert_not_called()
                else:
                    self.assertEqual(result, winutil.InputIssue.KEYS_SENT)
                    self.send.assert_called_once_with(text)
        self.keys.assert_not_called()
        self.copy.assert_not_called()

    @patch("app.web_focus.request")
    @patch("app.web_focus.read")
    def test_transient_focus_and_writable_evidence(self, read, _):
        c = self.c
        c._web_id = Focus((3,), True)
        read.side_effect = [winutil.InputIssue.UNAVAILABLE, Focus((3,), False)]
        self.assertEqual(c.paste("短句", TARGET), winutil.InputIssue.UNAVAILABLE)
        self.send.assert_not_called()
        read.side_effect = [Focus((3,), False)]
        self.assertEqual(c._check_web(TARGET), winutil.InputIssue.UNAVAILABLE)

    @patch("app.main.time.monotonic", return_value=100)
    @patch("app.web_focus.request")
    @patch("app.web_focus.read", return_value=Focus((3,), True))
    def test_missing_initial_identity_cannot_be_replaced_by_new_target(self, read, request, clock):
        from app.gpui_overlay import GpuiOverlay
        c = self.c
        c.cfg["beep"] = False
        ov = c.overlay = GpuiOverlay(c.cfg, c.post)
        c._web_id = winutil.InputIssue.UNAVAILABLE
        c.deliver("定稿")

        def click():
            clock.return_value += 1
            c.handle("overlay_click", (ov, ov.generation, "keyboard"))

        self.focus.return_value = None
        click()
        request.assert_not_called()
        self.focus.return_value = TARGET
        click()
        read.return_value = Focus((4,), True)
        click()
        read.return_value = winutil.InputIssue.PASSWORD
        click()
        self.send.assert_not_called()
        read.return_value = Focus((3,), True)
        click()
        self.send.assert_not_called()
        ident = ov.generation
        click()
        c.handle("overlay_click", (ov, ident, "keyboard"))
        self.send.assert_not_called()
        self.assertEqual(ov.stage, "copy_only")
        self.install.assert_not_called()
        self.copy.assert_not_called()

    @patch("app.winutil.chromium", return_value=True)
    @patch("app.winutil.app_name", return_value="synthetic")
    @patch("app.web_focus.request")
    @patch("app.web_focus.read")
    def test_pending_identity_requires_same_writable_at_each_step(self, read, *_):
        for current in (Focus((4,), True), Focus((3,), False), winutil.InputIssue.PASSWORD,
                        winutil.InputIssue.BLOCKED, winutil.InputIssue.UNAVAILABLE):
            c = controller()
            c._web_id = web_focus.Pending((3,))
            read.return_value = current
            c.deliver("定稿")
            self.assertEqual(c._unsent[0].text, "定稿")
        self.install.assert_not_called()
        self.send.assert_not_called()
        self.copy.assert_not_called()
        c = controller()
        c._web_id = web_focus.Pending((3,))
        read.side_effect = [Focus((3,), True), Focus((3,), False)]
        c.deliver("长" * 80)
        self.keys.assert_not_called()
        self.install.return_value.restore.assert_called_once()
        c._web_id, c.paste_target = web_focus.Pending((3,)), TARGET
        read.side_effect = [Focus((3,), True)]
        c.deliver("下一段")
        self.send.assert_called_once_with("下一段")
        self.assertEqual(c._unsent[0].text, "长" * 80)

    @patch("app.web_focus.input_target", return_value=TARGET)
    @patch("app.web_focus.time.sleep")
    @patch("app.web_focus._identity")
    def test_pending_never_reanchors(self, identity, *_):
        anchor = web_focus.Pending((3,))
        for current, expected in [(Focus((3,), True), anchor), (Focus((4,), True), winutil.InputIssue.CHANGED),
                                  (winutil.InputIssue.PASSWORD, winutil.InputIssue.PASSWORD)]:
            identity.side_effect = [anchor, current]
            self.assertEqual(web_focus._capture(None, TARGET, float("inf")), expected)
