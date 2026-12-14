"""合成听写与模拟模型回复。测试不接触麦克风、网络或系统剪贴板。"""
import json
import sys
import time
import tkinter as tk
import unittest
from tkinter import ttk
from types import SimpleNamespace
from unittest.mock import patch

from app import config
from app.llm import MODEL_TASKS, PRESETS, PostEditor, light_edit
from app.ui_review import ReviewWindow
from app.ui_settings import SettingsWindow


SOURCE = "呃，我觉得，我觉得先别改 Rust 1.85 吧。等验证完再说。"
LIGHT = "我觉得先别改 Rust 1.85 吧。等验证完再说。"
LOCAL = dict(llm_enabled=True, llm_provider="local", llm_local_model="demo")


def response(text, finish="stop"):
    return json.dumps({"choices": [{"message": {"content": text}, "finish_reason": finish}]})


class PresetTests(unittest.TestCase):
    def test_offline_never_needs_service(self):
        self.assertEqual(config.DEFAULTS["llm_task"], "none")
        with patch("app.llm.detect_provider") as detect, patch("app.llm.resolve_api_key") as key, \
                patch.object(PostEditor, "_request") as send:
            for enabled in (True, False):
                for task in ("none", "light", "unknown", None, []):
                    editor = PostEditor(dict(llm_enabled=enabled, llm_task=task))
                    self.assertEqual(editor.edit(SOURCE), LIGHT if task == "light" else SOURCE)
            self.assertEqual(PostEditor(dict(llm_task="light", llm_provider="broken")).edit(SOURCE), LIGHT)
            detect.assert_not_called()
            key.assert_not_called()
            send.assert_not_called()

    def test_light_edits(self):
        for raw, expected in (
            (SOURCE, LIGHT),
            ("嗯，呃，我我还没说完呢。", "我还没说完呢。"),
            ("明天，不对，是后天再开吧。", "后天再开吧。"),
            ("改到周五，我说错了，应该是周四。", "改到周四。"),
            ("呃，我觉得明天，不对，后天。", "我觉得后天。"),
            ("我想说，我想说，如果没过就别发。", "我想说，如果没过就别发。"),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(light_edit(raw), expected)

    def test_light_preserves_ambiguous_speech(self):
        for raw in (
            "嗯，那个事儿嘛，我的意思是，先别动它吧。",
            "啊，真的真的不能删呀，不，不行！",
            "我、我妈和我爸都去。", "我想想，等一下，等一下。",
            "我，我爸和我妈。", "我想我想要的还是这个。", "明天，不对，后天也不对。",
            "如果 Windows 11 不支持，那就别上 GitHub，行吗？",
            "3.14，不对，3.15。先看 API v2，别换 API v3。",
            "  不定在周五，可能是周四。\n嗯嗯，我知道了。", "呃。", "嗯",
        ):
            with self.subTest(raw=raw):
                self.assertEqual(light_edit(raw), raw)

    def test_model_tasks_require_switch(self):
        with patch.object(PostEditor, "_request") as send, patch("app.llm.resolve_api_key") as key:
            for task in MODEL_TASKS:
                editor = PostEditor(dict(llm_task=task, llm_enabled=False, llm_provider="deepseek"))
                self.assertFalse(editor.available())
                self.assertEqual(editor.edit(SOURCE), SOURCE)
            key.assert_not_called()
            send.assert_not_called()

    def test_numbered_items_are_not_summary(self):
        editor = PostEditor(dict(LOCAL, llm_task="strict", llm_prompt_custom="改成摘要"))
        reply = LIGHT.replace("。等", "。\n等")
        with patch.object(editor, "_request", return_value=response(reply)) as send:
            self.assertEqual(editor.edit(SOURCE), "1. 我觉得先别改 Rust 1.85 吧。\n2. 等验证完再说。")
            body, key = send.call_args.args
            self.assertEqual(key, "")
            messages = json.loads(body)["messages"]
            self.assertIn(LIGHT, messages[1]["content"])
            self.assertNotIn("改成摘要", messages[0]["content"])
        for bad in (response(reply.replace("别", "")), response(reply.replace("1.85", "1.86")),
                    response(reply.replace("1.85", "1.\n85")), response(reply.replace("Rust", "Ru\nst")),
                    response(reply.replace("Rust", "rust")), response(reply, "length"), None):
            with patch.object(editor, "_complete", return_value=bad):
                self.assertEqual(editor.edit(SOURCE), SOURCE)

    def test_original_options(self):
        for task, reply, expected in (
            ("format", SOURCE.replace("。等", "。\n等"), SOURCE.replace("。等", "。\n\n等")),
            ("format", LIGHT, SOURCE),
            ("points", "先别改 Rust 1.85。", "先别改 Rust 1.85。"),
        ):
            editor = PostEditor(dict(LOCAL, llm_task=task, llm_prompt_custom="第一人称"))
            with patch.object(editor, "_request", return_value=response(reply)):
                self.assertEqual(editor.edit(SOURCE), expected)
                self.assertEqual("第一人称" in editor.preview_prompts()[0], task == "points")

    def test_online_presets_use_selected_provider(self):
        for provider in ("deepseek", "opencode-go"):
            editor = PostEditor(dict(llm_enabled=True, llm_provider=provider, llm_task="strict"))
            with self.subTest(provider=provider), patch("app.llm.resolve_api_key", return_value=("mock", "test")), \
                    patch.object(editor, "_request", return_value=response(LIGHT)) as request:
                self.assertEqual(editor.edit(SOURCE), "1. " + LIGHT)
                self.assertEqual(request.call_args.args[1], "mock")
                self.assertEqual(editor.provider, provider)


@unittest.skipUnless(sys.platform == "win32", "Windows Tk")
class PresetWindowTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        request = patch.object(PostEditor, "_request", return_value=response("模拟回复"))
        self.send = request.start()
        self.addCleanup(request.stop)

    def test_settings_round_trip(self):
        cfg = dict(LOCAL, llm_task="legacy")
        settings = SettingsWindow(SimpleNamespace(root=self.root, cfg=cfg))
        nb = ttk.Notebook(self.root)
        settings._page_ai(nb, cfg)
        self.assertEqual(settings._ai_config()["llm_task"], "none")
        for key, label in PRESETS.items():
            settings.preset.set(label)
            settings._refresh_prompt_preview()
            saved = settings._ai_config()
            self.assertEqual(saved["llm_task"], key)
            self.assertEqual(saved["llm_local_model"], "demo")
            self.assertNotIn("失败", settings.txt_prompt.get("1.0", "end"))
        self.send.assert_not_called()

    def test_switch_never_sends_and_stale_window_keeps_edits(self):
        review = ReviewWindow(self.root, dict(LOCAL, llm_task="light"), SOURCE)
        review.win.withdraw()
        with patch.object(review.win, "clipboard_clear") as clear, \
                patch.object(review.win, "clipboard_append") as append:
            self.assertEqual(review.task.get(), PRESETS["light"])
            review.run.invoke()
            deadline = time.monotonic() + 3
            while review.busy and time.monotonic() < deadline:
                self.root.update()
            self.assertEqual(review.preview.get("1.0", "end-1c"), LIGHT)
            review.preview.insert("end", "保留")
            review.task.set(PRESETS["points"])
            review.task.event_generate("<<ComboboxSelected>>")
            self.assertEqual(review.editor.task, "points")
            review.invalidate()
            review.generate()
            self.assertEqual(review.preview.get("1.0", "end-1c"), LIGHT + "保留")
            self.send.assert_not_called()
            clear.assert_not_called()
            append.assert_not_called()

    def test_service_disabled_still_allows_light(self):
        review = ReviewWindow(self.root, dict(llm_task="strict"), SOURCE)
        review.win.withdraw()
        self.assertTrue(review.run.instate(["disabled"]))
        review.task.set(PRESETS["light"])
        review.task.event_generate("<<ComboboxSelected>>")
        self.assertFalse(review.run.instate(["disabled"]))
        self.send.assert_not_called()
