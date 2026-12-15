import base64
import json
import threading
import unittest
import wave
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
from unittest.mock import Mock, patch

import numpy as np

from app import config, settings_profiles, online_asr as api
from app.main import Controller
from app.llm import PostEditor
from app.segments import LiveTranscript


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
        c.after, c.overlay, c.engine, c.recorder = Mock(), Mock(), Mock(), Mock()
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
    def test_bailian_text_credentials(self):
        cfg = dict(config.DEFAULTS)
        values = dict(settings_profiles.snapshot(cfg), provider="qwen", llm_workspace="ws-demo",
                      llm_key="example-secret")
        saved, keys = settings_profiles.prepare_service(cfg, values)
        self.assertNotIn("example-secret", json.dumps(saved))
        self.assertIn("example-secret", keys.values())
        editor = PostEditor(dict(saved, llm_enabled=True, llm_task="polish"))
        self.assertEqual(editor._url(), "https://ws-demo.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/chat/completions")
        self.assertFalse(editor._payload("一段文字")["enable_thinking"])
        with self.assertRaises(ValueError):
            settings_profiles.prepare_service(saved, dict(values, llm_key="", llm_workspace="ws-other"))

    def test_service_key_only_for_chosen_provider(self):
        cfg = dict(config.DEFAULTS)
        values = dict(settings_profiles.snapshot(cfg), provider="deepseek", llm_key="example-secret")
        saved, keys = settings_profiles.prepare_service(cfg, values)
        self.assertEqual(keys, {"DEEPSEEK_API_KEY": "example-secret"})
        self.assertNotIn("example-secret", json.dumps(saved))
