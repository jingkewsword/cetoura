"""快速设置首次提示。只启用临时目录、模拟的托盘和设置窗口。"""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from app import config, paths, privacy
from app.main import Controller


class QuickStartTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.user = self.root / "user"
        self.enterContext(patch.object(paths, "packaged", return_value=True))
        self.enterContext(patch.object(paths, "user_dir", return_value=self.user))
        self.enterContext(patch.object(paths, "program_dir", side_effect=lambda: self.program))
        self.enterContext(patch.object(paths, "base_dir", side_effect=lambda: self.program))
        self.addCleanup(paths._settings_dir.cache_clear)
        self.install("v1")
        for name in ("tray_mod", "AsrEngine", "audio.Recorder", "winutil.describe",
                     "postprocess.load_lexicon", "Controller._make_overlay", "Controller.register_hotkeys"):
            self.enterContext(patch("app.main." + name))

    def install(self, name, *, portable=False, bundled=True):
        self.program = self.root / name
        self.program.mkdir(exist_ok=True)
        if portable:
            (self.program / "portable.flag").touch()
        if bundled:
            folder = self.program / "models"
            folder.mkdir(exist_ok=True)
            for asset in config.MODEL_ASSETS:
                (folder / asset).touch()
        paths._settings_dir.cache_clear()

    def launch(self, expected, *, opened=True, demo=False, on_open=None):
        c = Controller(demo=demo)
        c.native_settings.open = Mock(return_value=opened, side_effect=on_open)
        c.settings_unavailable = Mock()
        # 使用 Controller.run 和真实定时队列，只执行计划中的打开设置事件。
        with patch("app.main.threading.Thread") as thread, patch.object(c.timers, "run"):
            c.run()
            if c.needs_setup:
                thread.assert_not_called()
            else:
                thread.assert_called_once_with(target=c._safe_load, daemon=True)
                thread.return_value.start.assert_called_once()
        for event in c.timers.queue:
            if event.action == c.open_settings:
                event.action(*event.argument)
        if expected is None:
            c.native_settings.open.assert_not_called()
        else:
            c.native_settings.open.assert_called_once_with(expected)
        if opened:
            c.settings_unavailable.assert_not_called()
        else:
            c.settings_unavailable.assert_called_once()
        return c

    def test_bundled_first_prompt_then_close_without_applying_across_versions(self):
        (self.program / "defaults.json").write_text('{"hotkey":"f8","save_audio":true}')
        self.assertEqual(config.load()["hotkey"], "f8")
        self.assertFalse(paths.config_path().exists())
        c = self.launch("quick_first")
        saved = paths.config_path().read_bytes()
        self.assertFalse(json.loads(saved)["save_audio"])
        self.assertEqual(json.loads(saved)["hotkey"], "f8")
        # 跳过与关窗均无 apply 请求，只收到设置组件正常退出通知。
        proc = c.native_settings.process = Mock()
        c.handle("settings_exit", (proc, 0))
        self.assertEqual(paths.config_path().read_bytes(), saved)
        self.launch(None)
        self.install("v2")
        (self.program / "defaults.json").write_text('{"hotkey":"f9"}')
        self.assertEqual(self.launch(None).cfg["hotkey"], "f8")
        self.assertEqual(paths.config_path().read_bytes(), saved)

    def test_unbundled_first_prompt_then_old_setup_route(self):
        self.install("small", bundled=False)
        c = self.launch("quick_first")
        self.launch("engine")
        folder = Path(c.cfg["model_dir"])
        folder.mkdir()
        for asset in config.MODEL_ASSETS:
            (folder / asset).touch()
        self.launch(None)

    def test_upgrade_preserves_existing_settings_and_legacy_pair(self):
        old = self.program / "config.json"
        old.write_bytes(b'{"hotkey":"f6","debug_capture":true}')
        (self.program / ".env").write_bytes(b"TEST=example")
        self.assertEqual(self.launch(None).cfg["hotkey"], "f6")
        self.assertEqual((self.user / ".env").read_bytes(), b"TEST=example")
        self.assertEqual(old.read_bytes(), b'{"hotkey":"f6","debug_capture":true}')
        for data in (b'{"hotkey":"f7"}', b"{}", b"broken"):
            paths.config_path().write_bytes(data)
            self.launch(None)
            self.assertEqual(paths.config_path().read_bytes(), data)

    def test_residual_credentials_and_independent_portable_location(self):
        self.user.mkdir()
        (self.user / ".env").write_bytes(b"TEST=example")
        self.launch(None)
        shared = paths.config_path().read_bytes()
        self.install("usb", portable=True)
        self.launch("quick_first")
        self.launch(None)
        self.assertEqual((self.user / "config.json").read_bytes(), shared)
        self.install("other-usb", portable=True)
        (self.program / ".env").write_bytes(b"TEST=old")
        self.launch(None)
        self.install("v2")
        self.launch(None)

    def test_demo_and_failed_launch_do_not_consume_first_prompt(self):
        self.launch(None, demo=True)
        self.assertFalse(paths.config_path().exists())
        self.launch("quick_first", opened=False)
        self.launch(None, demo=True)
        self.launch("quick_first")
        self.launch(None)

    def test_failed_marker_write_does_not_report_window_failure(self):
        with patch.object(privacy, "replace_file", side_effect=PermissionError), self.assertLogs("cetoura"):
            self.launch("quick_first")
        self.launch("quick_first")
        self.launch(None)

    def test_parallel_configuration_change_survives_open_and_marker_write(self):
        def change_before_open(page):
            cfg = json.loads(paths.config_path().read_bytes())
            cfg.update(hotkey="f5", unrelated="preserve")
            paths.config_path().write_text(json.dumps(cfg))
            return True

        self.launch("quick_first", on_open=change_before_open)
        cfg = self.launch(None).cfg
        self.assertEqual((cfg["hotkey"], cfg["unrelated"]), ("f5", "preserve"))
        self.install("usb", portable=True)
        original = privacy.replace_file

        def race(path, data, stamp):
            path.write_bytes(b'{"hotkey":"f4"}')
            return original(path, data, stamp)

        with patch.object(privacy, "replace_file", side_effect=race), self.assertLogs("cetoura"):
            self.launch("quick_first")
        self.assertEqual(paths.config_path().read_bytes(), b'{"hotkey":"f4"}')
        self.launch(None)
