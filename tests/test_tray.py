"""真实菜单描述符与主线程队列，Windows 消息、文件打开及输入输出全用替身。"""
from pathlib import Path
import queue
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from pystray import Menu
from pystray._util import win32

from app import online_asr, settings_actions, tray, tray_actions
from app.game_mode import GameMode
from app.main import Controller


def host():
    return SimpleNamespace(process=None, question=None, busy=False, trial_cancel=None,
                           in_quick=False, open=Mock(return_value=True), review=None, expire_draft=Mock())


class TrayTests(unittest.TestCase):
    def setUp(self):
        c = self.c = Controller.__new__(Controller)
        c.q = queue.Queue()
        c.session, c.state, c.last_trigger = 1, "idle", "hotkey"
        c.capturing_key = c.stopping = c._partial_busy = False
        c._temporary = c._last_output_until = None
        c.last_output = c.last_dictation = ""
        c.native_settings, c.workbench = host(), host()
        self.remote = dict(id="net", name="A&B", kind="openai", url="https://example.invalid/v1",
                           model="fake", qwen_hotwords="测试", normalize_numbers=False)
        c.cfg = dict(asr_active="local", asr_profiles=[dict(online_asr.LOCAL), self.remote])
        c.engine = Mock(cfg=c.cfg, loaded=False, gpu=None, _standby=None, _retiring=None)
        c.game = GameMode(c)
        c.tray, c.overlay = Mock(), Mock()
        for name in ("apply_settings", "open_settings", "_begin_load", "reload_model",
                     "start_recording", "stop_recording", "quit", "_copy_text", "paste"):
            setattr(c, name, Mock())
        self.confirm = self.enterContext(patch.object(tray_actions, "_confirm", return_value=False))
        self.enterContext(patch.object(online_asr, "local_files", return_value=True))

    def find(self, *prefixes):
        menu = tray.menu_for(self.c)
        for prefix in prefixes:
            row = next(r for r in menu if r is not Menu.SEPARATOR and r.text.startswith(prefix))
            menu = row.submenu
        return row

    def select(self, row):
        self.assertTrue(row.enabled)
        row(None)
        self.c.handle(*self.c.q.get_nowait())

    def output(self):
        self.c.last_output = "此前定稿"
        self.c.last_dictation = "此前原稿"
        self.c._last_output_until = time.monotonic() + 90

    def retry(self):
        c = self.c
        c._retry_audio = (time.monotonic() + 90, b"test", object(), object(), c.cfg)
        return c._retry_audio

    @patch("app.pasteboard.copy_final")
    def test_unsent_choices_never_capture_newer_content(self, copy):
        from app import unsent, data_store
        c = self.c
        self.output()
        for i in range(1, 10):
            c._delivery_id = i
            c.last_output = f"合成{i}"
            unsent.remember(c)
        self.assertEqual(len(unsent.active(c)), 8)
        self.assertNotIn("合成", repr(c._unsent))
        parent = self.find("找回定稿")
        older = list(parent.submenu)[1]
        stale = list(older.submenu)[0]
        self.select(stale)
        copy.assert_called_once_with("合成8")
        self.assertEqual(c.last_output, "合成9")
        self.select(list(older.submenu)[1])
        self.select(stale)
        copy.assert_called_once()
        c.cfg["delivery_mode"] = "keyboard"
        self.assertFalse(list(list(self.find("找回定稿").submenu)[0].submenu)[0].enabled)
        self.select(self.find("找回定稿", "清空"))
        self.assertFalse(c._unsent)
        unsent.remember(c)
        c._expire_last_output(c._last_output_until + 1)
        self.assertTrue(c._unsent)
        with patch("time.monotonic", return_value=c._last_output_until):
            c._expire_last_output(c._last_output_until)
            self.assertFalse(c._unsent)
        self.output()
        unsent.remember(c)
        data_store.forget(c)
        self.assertFalse(c._unsent)

    @patch("app.pasteboard.copy_final")
    def test_older_copy_waits_for_in_flight_paste_and_rechecks_dispatch(self, copy):
        from app import unsent
        c = self.c
        self.output()
        unsent.remember(c)
        choice = tray_actions.choice(c, "draft_copy", str(c._delivery_id))
        self.assertTrue(tray_actions.enabled(c, choice))
        for token, delay in ((Mock(wait_for=None), .2), (Mock(wait_for=7), 0), (None, .2)):
            c._temporary = token
            c._auto_paste_until = time.monotonic() + delay
            self.assertFalse(tray_actions.enabled(c, choice))
            tray_actions.dispatch(c, choice)
            copy.assert_not_called()
            self.assertIs(c._temporary, token)
            if token:
                token.close.assert_not_called()
        c._auto_paste_until = 0
        tray_actions.dispatch(c, choice)
        copy.assert_called_once_with("此前定稿")

    def test_tree_and_routes(self):
        c = self.c
        self.assertEqual([r.text for r in tray.menu_for(c) if r is not Menu.SEPARATOR], [
            "复制上一段定稿", "整理上一段…", "听写历史…", "会议…", "开始听写",
            "切换方案 · 本地默认（本机）", "本机模型", "设置…", "退出"])
        self.assertFalse(self.find("复制").enabled)
        self.assertFalse(self.find("整理").enabled)
        self.find("会议")(None)
        self.assertEqual(c.q.get_nowait(), ("open_meeting", None))
        self.select(self.find("听写历史"))
        c.workbench.open.assert_called_once_with("history")
        self.output()
        self.select(self.find("整理"))
        c.workbench.open.assert_called_with("review")
        self.select(self.find("设置"))
        c.open_settings.assert_called_once_with()
        self.select(self.find("切换", "管理"))
        c.open_settings.assert_called_with("engine")

    def test_actual_win32_backend_cancel_reopen_and_left_click_without_windows(self):
        # 使用锁定版本的 _create_menu 和消息处理，不注册窗口或运行消息循环。
        c = self.c
        self.enterContext(patch("pystray.Icon._register_class", return_value=0))
        self.enterContext(patch.object(tray.icon_mod, "make_image", return_value=object()))
        for name in ("ChangeWindowMessageFilterEx", "SetForegroundWindow", "GetCursorPos",
                     "DestroyMenu", "InsertMenuItem", "CreatePopupMenu", "TrackPopupMenuEx"):
            self.enterContext(patch.object(win32, name))
        win32.CreatePopupMenu.return_value = 10
        win32.TrackPopupMenuEx.return_value = 0
        icon = tray.build(c)
        icon._on_notify(0, win32.WM_RBUTTONUP)
        self.assertTrue(c.q.empty())
        self.assertEqual(win32.CreatePopupMenu.call_count, 3)
        icon.update_menu()
        win32.DestroyMenu.assert_not_called()
        self.retry()
        icon._on_notify(0, win32.WM_RBUTTONUP)
        self.assertIn("重试", icon.menu.items[0].text)
        self.assertTrue(c.q.empty())
        self.assertEqual(win32.DestroyMenu.call_count, 1)
        c._retry_audio = None
        # 从 Win32 扁平的命令 ID 表中选择一个子菜单项，确认不误派给相邻项。
        win32.TrackPopupMenuEx.return_value = 11  # 7 个顶层项 + 两个方案 + 分隔线 + 管理
        icon._on_notify(0, win32.WM_RBUTTONUP)
        cmd, request = c.q.get_nowait()
        self.assertEqual((cmd, request.action), ("tray_action", "manage"))
        c.paste_target = c._focus_request = c._web_id = object()
        icon._on_notify(0, win32.WM_LBUTTONUP)
        c.handle(*c.q.get_nowait())
        c.start_recording.assert_called_once()
        self.assertEqual((c.paste_target, c._focus_request, c._web_id), (None, None, None))
        c.state = "recording"
        target = c.paste_target = object()
        icon._on_notify(0, win32.WM_LBUTTONUP)
        c.handle(*c.q.get_nowait())
        c.stop_recording.assert_called_once()
        self.assertIs(c.paste_target, target)
        c.paste.assert_not_called()

    def test_retry_keeps_original_target_and_prior_copy_does_not_hide_retry(self):
        c = self.c
        self.output()
        audio = self.retry()
        self.select(self.find("复制此前"))
        c._copy_text.assert_called_once_with("此前定稿")
        self.assertIs(c._retry_audio, audio)
        self.assertTrue(self.find("整理此前").enabled)
        self.assertFalse(self.find("切换", "A").enabled)
        self.assertFalse(self.find("本机模型", "加载").enabled)
        with patch("app.main.LiveTranscript"), patch("app.main.threading.Thread"):
            self.select(self.find("重试"))
        self.assertIs(c.paste_target, audio[2])
        self.assertIs(c._focus_request, audio[3])
        self.assertIsNone(c._retry_audio)
        c.paste.assert_not_called()

    def test_expired_or_replaced_retry_and_output(self):
        c = self.c
        self.output()
        self.retry()
        old = self.find("重试")
        c._retry_audio = (0, *c._retry_audio[1:])
        self.assertFalse(any(r.text.startswith("重试") for r in tray.menu_for(c)))
        self.select(old)
        new = self.retry()
        self.select(old)
        self.assertIs(c._retry_audio, new)
        c.cfg = dict(c.cfg)
        self.assertFalse(tray_actions.retry_available(c))
        c._retry_audio = None
        copy = self.find("复制")
        c._last_output_until = 0
        self.select(copy)
        c._copy_text.assert_not_called()
        self.assertTrue(self.find("整理").enabled)
        self.output()
        c.cfg["delivery_mode"] = "keyboard"
        self.assertFalse(self.find("复制").enabled)

    def test_confirm_cancel_and_stale_start(self):
        c = self.c
        audio = self.retry()
        self.select(self.find("开始"))
        self.select(self.find("退出"))
        self.assertEqual(self.confirm.call_count, 2)
        self.assertIs(c._retry_audio, audio)
        c.quit.assert_not_called()
        start = self.find("开始")
        c.state = "recording"
        self.select(start)
        c.start_recording.assert_not_called()
        c.stop_recording.assert_not_called()
        self.select(self.find("停止"))
        c.stop_recording.assert_called_once()

    def test_saved_profile_only_restores_options_and_checks_stale_requests(self):
        c = self.c
        self.assertTrue(self.find("切换", "本地默认").checked)
        row = self.find("切换", "A&&B（在线）")
        self.select(row)
        cfg = c.apply_settings.call_args.args[0]
        self.assertEqual((cfg["asr_active"], cfg["qwen_hotwords"], cfg["normalize_numbers"]),
                         ("net", "测试", False))
        self.assertEqual(c.cfg["asr_active"], "local")
        c.cfg = dict(c.cfg)
        self.select(row)
        c.handle("tray_action", tray_actions.choice(c, "profile", "draft"))
        c.apply_settings.assert_called_once()
        self.assertNotIn("https", str(tray.menu_for(c)))

    def test_message_switch_and_stale_meeting(self):
        c = self.c
        profile = dict(id="msg", name="Message", kind="qwen_message", region="北京", workspace="",
                       intermediate_result_enabled=True, disfluency_removal_enabled=False,
                       key_ref="CETOURA_ASR_" + "A"*32)
        c.cfg["asr_profiles"].append(profile)
        with patch.object(online_asr, "credential", return_value="synthetic"):
            self.select(self.find("切换", "Message"))
        applied = c.apply_settings.call_args.args[0]
        self.assertTrue(online_asr.streaming(applied))
        self.assertEqual(online_asr.live_parameters(online_asr.active(applied)),
                         dict(intermediate_result_enabled=True, disfluency_removal_enabled=False))
        row = self.find("会议")
        with patch("app.meeting_panel.open_window") as opened:
            with patch.object(c.workbench, "busy", True):
                self.select(row)
            opened.assert_not_called()
            self.select(self.find("会议"))
            opened.assert_called_once_with(c)

    def test_save_error_and_invalid_profile_do_not_report_success(self):
        c = self.c
        c.apply_settings.side_effect = OSError("synthetic error")
        self.select(self.find("切换", "A"))
        self.remote["url"] = "bad"
        self.select(self.find("切换", "A"))
        self.assertEqual(c.tray.notify.call_count, 2)
        c.apply_settings.assert_called_once()
        self.assertEqual(c.cfg["asr_active"], "local")

    def test_busy_and_draft_gates_are_rechecked_after_popup(self):
        c = self.c
        for obj, field, value in ((c, "_cli_job", object()), (c, "_temporary", object()),
                                  (c, "state", "awaiting_confirm"), (c.native_settings, "process", object()),
                                  (c.workbench, "process", object()), (c, "_loading", Mock()),
                                  (c.workbench, "busy", True), (c.game, "_switching", True)):
            with self.subTest(field=field):
                row = self.find("切换", "A")
                with patch.object(obj, field, value):
                    self.select(row)
                    self.assertFalse(self.find("退出").enabled)
                    self.assertFalse(self.find("本机模型", "加载").enabled)
                    self.assertFalse(self.find("切换", "A").enabled)
        c.apply_settings.assert_not_called()
        self.output()
        original = self.find("整理")
        c.workbench.process = c.workbench.review = object()
        self.select(original)
        c.workbench.open.assert_not_called()
        self.select(self.find("返回整理"))
        c.workbench.open.assert_called_once_with()

    def test_model_release_retry_and_watch(self):
        c = self.c
        self.select(self.find("本机模型", "加载"))
        c._begin_load.assert_called_once()
        self.assertFalse(self.find("本机模型", "释放").enabled)
        c.engine.loaded = True
        self.select(self.find("本机模型", "重新"))
        c.reload_model.assert_called_once()
        row = self.find("本机模型", "释放")
        self.output()
        self.select(row)
        c.engine.close.assert_not_called()
        c._last_output_until = 0
        c.engine._retiring = object()
        self.select(row)
        c.engine.close.assert_called_once()
        self.assertIn("仍在退出", c.tray.notify.call_args.args[0])
        with patch.object(c.game.watch, "toggle") as toggle:
            self.select(self.find("本机模型", "开启显存"))
            toggle.assert_called_once()
        c.cfg["asr_active"] = "net"
        self.assertFalse(self.find("本机模型", "重新").enabled)

    def test_normal_copy_and_exit_confirmation(self):
        c = self.c
        self.output()
        target = c._last_target = object()
        self.select(self.find("复制"))
        c._copy_text.assert_called_once_with(c.last_output)
        self.assertIs(c._last_target, target)
        c.paste.assert_not_called()
        self.select(self.find("退出"))
        c.quit.assert_not_called()
        self.confirm.return_value = True
        self.select(self.find("退出"))
        c.quit.assert_called_once()

    def test_online_to_local_and_model_failure(self):
        c = self.c
        c.cfg.update(asr_active="net", model_dir="fake")
        with patch("app.paths.downloaded_models", return_value=Path("other")):
            self.select(self.find("切换", "本地默认"))
        self.assertEqual(c.apply_settings.call_args.args[0]["asr_active"], "local")
        c.cfg = c.apply_settings.call_args.args[0]
        with patch.object(online_asr, "local_files", return_value=False):
            self.select(self.find("本机模型", "加载"))
        c._begin_load.assert_not_called()
        c.tray.notify.assert_called_once()
        c.engine.loaded = True
        self.select(self.find("本机模型", "释放"))
        c.engine.close.assert_called_once()
        self.assertIn("已释放", c.tray.notify.call_args.args[0])

    def test_log_opens_file_not_directory(self):
        with tempfile.TemporaryDirectory() as root, patch("app.settings_actions.os.startfile") as launch:
            file = Path(root) / "app.log"
            with patch.object(settings_actions.paths, "log_path", return_value=file):
                with self.assertRaises(ValueError):
                    settings_actions.run_action(self.c, "open_log_file", {}, None, None)
                launch.assert_not_called()
                file.touch()
                settings_actions.run_action(self.c, "open_log_file", {}, None, None)
                launch.assert_called_once_with(str(file))
