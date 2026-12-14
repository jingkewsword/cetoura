import base64
import json
import os
import tempfile
import threading
import tkinter as tk
import unittest
import wave
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

from app import config, envfile, online_asr as api
from app.main import Controller
from app.llm import PostEditor
from app.segments import LiveTranscript
from app.ui_settings import SettingsWindow


QWEN = dict(kind="qwen", workspace="ws-demo", region="北京", id="one", name="test")
SAMPLES = np.ones(16000, dtype=np.float32) * 0.1


class OnlineTests(unittest.TestCase):
    def test_flash(self):
        self.assertIn("ws-demo.cn-beijing.maas.aliyuncs.com/", api.endpoint(QWEN))
        with patch("urllib.request.build_opener") as build:
            response = build.return_value.open.return_value.__enter__.return_value
            response.read.return_value = json.dumps({"output": {"text": "你好"}}).encode()
            self.assertEqual(api.transcribe(QWEN, SAMPLES, "dummy"), "你好")
            request = build.return_value.open.call_args.args[0]
            data = json.loads(request.data)
            self.assertEqual(data["model"], api.FLASH)
            audio = data["input"]["messages"][0]["content"][0]["input_audio"]["data"]
            with wave.open(BytesIO(base64.b64decode(audio.split(",")[1]))) as f:
                self.assertEqual(f.getparams()[:4], (1, 2, 16000, 16000))
            response.read.return_value = b'{"output":{}}'
            with self.assertRaises(api.RecognitionError):
                api.transcribe(QWEN, SAMPLES, "dummy")

    def test_compatible_http(self):
        requests = []
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                requests.append((self.path, self.headers, self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"text":"hello"}')

            def log_message(self, *args):
                pass

        with HTTPServer(("127.0.0.1", 0), Handler) as server:
            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()
            try:
                p = dict(kind="openai", model="test", url=f"http://127.0.0.1:{server.server_port}/v1/")
                self.assertEqual(api.transcribe(p, SAMPLES), "hello")
            finally:
                server.shutdown()
                t.join()
        self.assertEqual(len(requests), 1)
        path, headers, body = requests[0]
        self.assertEqual(path, "/v1/audio/transcriptions")
        self.assertNotIn("Authorization", headers)
        self.assertIn(b'name="model"\r\n\r\ntest', body)
        self.assertIn(b'RIFF', body)
        for bad in ["http://example.org", "https://a:b@example.org", "https://example.org/?key=x"]:
            with self.assertRaises(ValueError):
                api.endpoint(dict(p, url=bad))

    def test_cancel_and_full_recording(self):
        c = Controller.__new__(Controller)
        c.cfg = dict(config.DEFAULTS, asr_active="one", asr_profiles=[dict(QWEN, fallback=True)])
        c.state, c.session, c.last_trigger = "idle", 0, "tray"
        c.root, c.overlay, c.engine, c.recorder = Mock(), Mock(), Mock(), Mock()
        c.tray, c.lexicon = None, None
        c.engine.new_preview.return_value = None
        c.post = Mock()
        with patch.object(api, "transcribe") as send, patch("app.main.tray_mod.set_state"):
            c.start_recording()
            c._live.feed(SAMPLES)
            c.cancel_recording()
            send.assert_not_called()
            c.start_recording()
            self.assertIsNone(c._live.decode)
            send.return_value = "你好。"
            c.state = "decoding"
            c._decode_worker(SAMPLES, c._live, c.session)
            send.assert_called_once_with(c.cfg["asr_profiles"][0], SAMPLES)
            c.post.assert_called_with("final", (c.session, ("你好。", "你好。")))
            send.side_effect = api.RecognitionError("服务失败")
            c.engine.decode.return_value = "完整原文"
            with patch.object(api, "local_files", return_value=True):
                c._decode_worker(SAMPLES, LiveTranscript(None), c.session)
            c.engine.decode.assert_called_once_with(SAMPLES)
            c.post.assert_called_with("final", (c.session, ("完整原文", "完整原文")))

    def test_polish_pipeline_returns_original_for_review(self):
        c = Controller.__new__(Controller)
        c.cfg = dict(config.DEFAULTS, asr_profiles=[dict(api.LOCAL, polish=True)],
                     asr_active="local", llm_provider="local", llm_local_model="model")
        c.post, c.engine, c.lexicon = Mock(), Mock(), None
        c.engine.decode.return_value = "嗯，这是原文。"
        with patch.object(PostEditor, "edit", return_value="这是原文。"):
            c.state, c.session = "decoding", 5
            c._decode_worker(SAMPLES, None, 5)
        c.post.assert_called_once_with("final", (5, ("嗯，这是原文。", "这是原文。")))

    def test_polish(self):
        cfg = dict(llm_enabled=True, llm_provider="local", llm_local_model="example", llm_task="polish")
        e = PostEditor(cfg)
        self.assertIn("不回答", e._system_prompt())
        with patch.object(e, "_complete", return_value=None):
            self.assertEqual(e.edit("这是原文。"), "这是原文。")
        reply = {"choices": [{"message": {"content": "这是原文。"}}]}
        with patch.object(e, "_complete", return_value=json.dumps(reply)):
            self.assertEqual(e.edit("嗯，这是原文。"), "嗯，这是原文。")
            self.assertEqual(e.edit("这是，嗯，原文。"), "这是原文。")


class SettingsTests(unittest.TestCase):
    def test_cleanup_switch_is_per_profile(self):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.withdraw()
        cfg = dict(config.DEFAULTS, asr_profiles=[QWEN])
        settings = SettingsWindow(Mock(root=root, cfg=cfg))
        settings.open()
        page = settings.engines
        self.assertEqual(page.cleanup.current(), 0)
        page.cleanup.current(1)
        page.cleanup.event_generate("<<ComboboxSelected>>")
        root.update()
        saved = dict(cfg)
        page.apply(saved)
        self.assertTrue(api.active(saved)["clean_pauses"])
        self.assertFalse(api.active(saved)["polish"])
        page.table.selection_set("one")
        root.update()
        self.assertEqual(page.cleanup.current(), 0)
        page.table.selection_set("local")
        root.update()
        self.assertEqual(page.cleanup.current(), 1)
        settings._close()

    def test_service_key_only_for_chosen_provider(self):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.withdraw()
        c = Mock(root=root, cfg=dict(config.DEFAULTS))
        settings = SettingsWindow(c)
        settings.open("service")
        self.assertEqual(settings.edit_tabs.index("current"), 1)
        settings.var_llm_provider.set("deepseek")
        settings.service_key.set("example-secret")
        cfg = settings._ai_config()
        self.assertEqual(settings._service_credentials(cfg), {"DEEPSEEK_API_KEY": "example-secret"})
        self.assertNotIn("example-secret", json.dumps(cfg))
        settings.var_llm_provider.set("opencode-go")
        self.assertFalse(settings._service_credentials(settings._ai_config()))
        settings._close()

    def test_bailian_text_credentials(self):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.withdraw()
        c = Mock(root=root, cfg=dict(config.DEFAULTS))
        settings = SettingsWindow(c)
        settings.open()
        settings.var_llm_provider.set("qwen")
        settings.workspace.set("ws-demo")
        settings.qwen_key.set("example-secret")
        cfg = settings._ai_config()
        keys = settings._qwen_credentials(cfg)
        self.assertNotIn("example-secret", json.dumps(cfg))
        with patch.dict(os.environ, keys):
            editor = PostEditor(dict(cfg, llm_enabled=True, llm_task="polish"))
            self.assertTrue(editor.available())
            self.assertEqual(editor._url(), "https://ws-demo.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/chat/completions")
            self.assertFalse(editor._payload("一段文字")["enable_thinking"])
        c.cfg = cfg
        settings.workspace.set("ws-another")
        self.assertFalse(settings.qwen_key.get())
        with self.assertRaises(ValueError):
            settings._qwen_credentials(settings._ai_config())
        settings._close()

    @patch("tkinter.messagebox.showerror")
    def test_profiles(self, error):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.withdraw()
        c = Mock(root=root, cfg=dict(config.DEFAULTS))
        settings = SettingsWindow(c)
        settings.open()
        page = settings.engines
        book = page.body.master.master
        book.select(page.body.master)
        root.update()
        self.assertTrue(page.table.winfo_viewable())
        page.edit()
        root.update()
        win = root.grab_current()
        form = win.winfo_children()[0]
        def entry(row):
            return form.grid_slaves(row=row)[0].winfo_children()[1]
        def accept():
            buttons = form.grid_slaves(row=12)[0].winfo_children()
            next(b for b in buttons if b.cget("text") == "确定").invoke()
            root.update()
            error.assert_not_called()
        entry(0).insert(0, "百炼")
        entry(4).insert(0, "ws-test")
        entry(7).insert(0, "dummy-test-key")
        accept()
        cfg = dict(c.cfg)
        keys = page.apply(cfg)
        self.assertEqual(len(keys), 1)
        self.assertNotIn("dummy-test-key", json.dumps(cfg))
        self.assertTrue(api.remote(cfg))
        self.assertNotIn("asr_active", c.cfg)
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ), \
                patch.object(envfile, "env_path", return_value=Path(d)/".env"), \
                patch("app.paths.config_path", return_value=Path(d)/"config.json"):
            envfile.upsert(keys)
            config.save(cfg)
            c.cfg = config.load()
            settings._close()
            settings.open()
            page = settings.engines
            root.update()
            self.assertEqual(page.current, cfg["asr_active"])
            self.assertEqual(api.credential(api.active(c.cfg)), "dummy-test-key")
            page.edit(page.current)
            root.update()
            form = root.grab_current().winfo_children()[0]
            entry(1).current(2)
            entry(6).insert(0, "whisper")
            accept()
            updated = dict(c.cfg)
            page.apply(updated)
            self.assertNotIn("key_ref", api.active(updated))
            envfile.remove_asr_keys(c.cfg, updated)
            self.assertFalse(envfile.read())
            with patch("tkinter.messagebox.askyesno", return_value=True):
                page.delete()
            page.apply(updated)
            self.assertFalse(api.remote(updated))
            settings._close()
