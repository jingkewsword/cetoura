"""离线回归。无需麦克风、账号或真实键盘输入。"""

import ctypes
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from app import hotkeys, paths
from app.audio import Recorder
from app.llm import PostEditor
from app.main import Controller


class DictationTests(unittest.TestCase):
    def test_modes(self):
        c = Controller.__new__(Controller)
        c.start_recording = lambda: setattr(c, "state", "recording")
        c.stop_recording = lambda: setattr(c, "state", "idle")
        for mode, duration, active in (("hybrid", .1, True), ("hybrid", .8, False),
                                       ("hold", .1, False), ("toggle", .8, True)):
            with self.subTest(mode=mode, duration=duration):
                c.cfg = {"mode": mode}
                c.state = "idle"
                c._handle_key("press", 0)
                self.assertEqual(c.state, "recording")
                c._handle_key("release", duration)
                self.assertEqual(c.state == "recording", active)
                if active:
                    c._handle_key("press", 2)
                    c._handle_key("release", 3)
                    self.assertEqual(c.state, "idle")

    def test_unicode_input_checks_windows_result(self):
        self.assertEqual(ctypes.sizeof(hotkeys.INPUT), 40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28)
        with patch.object(hotkeys.user32, "SendInput", return_value=0) as send:
            with self.assertRaises(ValueError):
                hotkeys.send_text("不要发送\n下一行")
            send.assert_not_called()
            with self.assertRaises(hotkeys.IncompleteInput) as error:
                hotkeys.send_text("好R🐳")
            self.assertEqual((error.exception.sent, error.exception.total), (0, 8))
            count, events, size = send.call_args.args
            self.assertEqual(size, ctypes.sizeof(hotkeys.INPUT))
            self.assertEqual(count, 8)
            self.assertEqual([(e.u.ki.wVk, e.u.ki.wScan, e.u.ki.dwFlags) for e in events],
                             [(0, unit, flag) for unit in (ord("好"), 82, 0xD83D, 0xDC33)
                              for flag in (4, 6)])

    def test_tail_and_cancelled_preview(self):
        recorder = Recorder({})
        recorder.frames = [np.arange(6), np.arange(6, 10)]
        np.testing.assert_array_equal(recorder.snapshot(5), np.arange(5, 10))
        c = Controller.__new__(Controller)
        c.session, c.state, c._last_partial = 2, "recording", ""
        c.handle("partial", (1, "过期"))
        self.assertEqual(c._last_partial, "")

    def test_dict_switch(self):
        with TemporaryDirectory() as temp, patch.object(paths, "base_dir", return_value=Path(temp)), \
                patch.object(paths, "user_dir", return_value=Path(temp) / "user"):
            original = paths.prepare_dict("portable")
            original.write_text("鲸尾", encoding="utf-8")
            user = paths.prepare_dict("user")
            self.assertEqual(user.read_bytes(), b"")
            user.write_text("Rust", encoding="utf-8")
            paths.prepare_dict("portable")
            self.assertEqual(original.read_text(encoding="utf-8"), "鲸尾")
            self.assertEqual(paths.prepare_dict("user").read_text(encoding="utf-8"), "Rust")
            original.unlink()
            self.assertEqual(paths.prepare_dict("portable").read_bytes(), b"")

    def test_readonly_portable_location_is_distinct(self):
        from app import config
        with TemporaryDirectory() as temp, patch.object(paths.sys, "frozen", True, create=True), \
                patch.object(paths.sys, "executable", str(Path(temp) / "app" / "cetoura.exe")), \
                patch.object(paths, "user_dir", return_value=Path(temp) / "user"), \
                patch.object(paths, "base_dir", return_value=Path(temp) / "user"):
            self.assertNotEqual(paths.dict_path("portable"), paths.dict_path("user"))
            self.assertEqual(config.load()["dict_location"], "user")

    def test_no_implicit_editor(self):
        c = Controller.__new__(Controller)
        c.cfg = {"llm_enabled": True, "llm_provider": "deepseek"}
        c.engine = SimpleNamespace(decode=lambda samples: "嗯，我觉得还是先等等。")
        c.lexicon = None
        events = []
        c.post = lambda *args: events.append(args)
        with patch.object(PostEditor, "edit", side_effect=AssertionError):
            c.state, c.session = "decoding", 5
            c._decode_worker(np.zeros(10), None, 5)
        self.assertEqual(events, [("final", (5, ("嗯，我觉得还是先等等。", "嗯，我觉得还是先等等。")))])

    def test_format_does_not_rewrite(self):
        source = "嗯，先别改。等 Rust 跑完。"
        cfg = dict(llm_enabled=True, llm_provider="local", llm_local_model="demo")
        editor = PostEditor(cfg)
        for reply, expected in (("嗯，先别改。\n等 Rust 跑完。", "嗯，先别改。\n\n等 Rust 跑完。"),
                                ("直接改。", source)):
            body = json.dumps({"choices": [{"message": {"content": reply}}]})
            with patch.object(editor, "_complete", return_value=body):
                self.assertEqual(editor.edit(source), expected)
        with self.assertRaises(ValueError):
            PostEditor(dict(cfg, llm_local_url="https://example.com/v1"))
        self.assertNotIn("Authorization", editor._headers(""))
        online = PostEditor(dict(llm_enabled=True, llm_provider="deepseek"))
        self.assertEqual(online._payload(source)["thinking"], {"type": "disabled"})

    def test_reject_unexpected_routes(self):
        for cfg in (
            dict(llm_provider="unknown"),
            dict(llm_provider="deepseek", llm_endpoint="http://example.com"),
            dict(llm_provider="local", llm_local_url="http://localhost@example.com"),
        ):
            with self.subTest(cfg=cfg), self.assertRaises(ValueError):
                PostEditor(cfg)

    def test_credentials_do_not_reach_logs(self):
        editor = PostEditor(dict(llm_provider="deepseek", llm_enabled=True))
        with patch("app.llm.resolve_api_key", return_value=("TEST_ONLY", "env")), \
                self.assertLogs("cetoura.llm", level="DEBUG") as logs:
            self.assertTrue(editor.available())
        self.assertNotIn("TEST", "".join(logs.output))
