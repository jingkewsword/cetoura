"""Offline DashScope requests through urllib, with the HTTPS transport replaced."""
import base64
import http.client
import io
import json
import unittest
import urllib.error
import urllib.response
import wave
from email.message import Message
from unittest.mock import Mock, patch

import numpy as np

from app import online_asr as api


PROFILE = {"kind": "qwen", "workspace": "ws-example", "region": "北京"}
KEY = "dummy-key-for-offline-tests"
AUDIO = np.array([-1.2, 0, 0.5, 1.1], dtype=np.float32)


def reply(body, status=200, location=None):
    headers = Message()
    if location:
        headers["Location"] = location
    if not isinstance(body, bytes):
        body = json.dumps(body).encode()
    response = urllib.response.addinfourl(io.BytesIO(body), headers, "https://example.invalid", status)
    response.msg = "test"
    return response


class QwenHttpTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("urllib.request.getproxies", return_value={}))
        self.enterContext(patch("socket.create_connection", side_effect=AssertionError("network disabled")))
        self.send = self.enterContext(patch("urllib.request.HTTPSHandler.https_open"))

    def test_timer_protects_flash_limit_without_shortening_local_recording(self):
        from app.main import Controller

        c = Controller.__new__(Controller)
        c.state, c.session, c.after, c.recorder = "recording", 3, Mock(), Mock()
        c.stop_recording = Mock()
        c.recorder.seconds.return_value = 299.1
        c.overlay = Mock()
        c.recorder.level.return_value = 0.0
        c.cfg = dict(max_seconds=600, asr_profiles=[dict(PROFILE, id="one")], asr_active="local")
        c.level_tick(3)
        c.stop_recording.assert_not_called()
        c.cfg["asr_active"] = "one"
        c.level_tick(3)
        c.stop_recording.assert_called_once_with()
        c.stop_recording.reset_mock()
        c.cfg["max_seconds"] = 15
        c.recorder.seconds.return_value = 15.1
        c.level_tick(3)
        c.stop_recording.assert_called_once_with()

    def test_regions_non_streaming_and_complete_text(self):
        for region, host in (("北京", "cn-beijing"), ("新加坡", "ap-southeast-1")):
            with self.subTest(region=region):
                self.send.return_value = reply({
                    "output": {"sentence": {"text": "第二句。"}, "text": " 嗯，第一句。第二句。 "},
                    "usage": {"duration": 1},
                })
                profile = dict(PROFILE, region=region, url="https://ignored.invalid", model="ignored",
                               qwen_hotwords="private", polish=True)
                self.assertEqual(api.transcribe(profile, AUDIO, KEY), "嗯，第一句。第二句。")
                request = self.send.call_args.args[0]
                self.assertEqual(request.get_method(), "POST")
                self.assertEqual(request.full_url, f"https://ws-example.{host}.maas.aliyuncs.com"
                                 "/api/v1/services/aigc/multimodal-generation/generation")
                headers = {k.lower(): v for k, v in request.header_items()}
                self.assertEqual(headers["authorization"], "Bearer " + KEY)
                self.assertEqual(headers["content-type"], "application/json")
                self.assertEqual(headers["x-dashscope-sse"], "disable")
                data = json.loads(request.data)
                uri = data["input"]["messages"][0]["content"][0]["input_audio"]["data"]
                self.assertEqual(data, {
                    "model": "qwen-audio-3.1-asr-flash",
                    "input": {"messages": [{"role": "user", "content": [
                        {"type": "input_audio", "input_audio": {"data": uri}},
                    ]}]},
                    "parameters": {"format": "wav", "sample_rate": "16000"},
                })
                prefix, encoded = uri.split(",", 1)
                self.assertEqual(prefix, "data:audio/wav;base64")
                with wave.open(io.BytesIO(base64.b64decode(encoded, validate=True))) as wav:
                    self.assertEqual(wav.getparams()[:4], (1, 2, 16000, 4))
                    self.assertEqual(np.frombuffer(wav.readframes(4), "<i2").tolist(), [-32767, 0, 16383, 32767])

    def test_only_explicit_boolean_enables_keep_dialect(self):
        for value in (True, False, "false"):
            profile = dict(PROFILE, keep_dialect=value)
            params = json.loads(api.payload(profile, b"audio")[0])["parameters"]
            if value is True:
                self.assertIs(params["keep_dialect"], True)
            else:
                self.assertNotIn("keep_dialect", params)

    def test_invalid_destinations_and_keys_never_send(self):
        for workspace in ("bad/path", "a.b", "x@host", "-ws", "ws-", "a"*64, None):
            with self.assertRaises(ValueError):
                api.endpoint(dict(PROFILE, workspace=workspace))
        with self.assertRaises(ValueError):
            api.endpoint(dict(PROFILE, region="美国"))
        for key in ("", " ", KEY + "\r\nX: extra", "不正确"):
            with self.assertRaisesRegex(api.RecognitionError, "API Key") as caught:
                api.transcribe(PROFILE, AUDIO, key)
            self.assertNotIn(KEY, str(caught.exception))
        with patch.object(api.envfile, "read") as read, self.assertRaises(api.RecognitionError):
            api.transcribe(dict(PROFILE, key_ref="DASHSCOPE_API_KEY"), AUDIO)
        read.assert_not_called()
        self.send.assert_not_called()

    def test_invalid_audio_and_duration_limit_before_encoding(self):
        limit = 300 * 16000
        samples = np.zeros(limit + 1, dtype=np.float32)
        with patch.object(api, "wav_bytes", return_value=b"wav") as encode:
            for invalid in ([], [float("nan")], [float("inf")], [[0, 1]]):
                with self.assertRaises(api.RecognitionError):
                    api.transcribe(PROFILE, invalid, KEY)
            with self.assertRaisesRegex(api.RecognitionError, "5 分钟"):
                api.transcribe(PROFILE, samples, KEY)
            encode.assert_not_called()
            self.send.assert_not_called()
            self.send.return_value = reply({"output": {"text": "完成"}})
            self.assertEqual(api.transcribe(PROFILE, samples[:-1], KEY), "完成")

    def test_probe_sends_only_one_second_silence_and_accepts_empty_text(self):
        self.send.return_value = reply({"output": {"text": ""}})
        self.assertEqual(api.transcribe(PROFILE, AUDIO, KEY, probe=True), "")
        request = self.send.call_args.args[0]
        uri = json.loads(request.data)["input"]["messages"][0]["content"][0]["input_audio"]["data"]
        with wave.open(io.BytesIO(base64.b64decode(uri.split(",")[1]))) as wav:
            self.assertEqual(wav.getnframes(), 16000)
            self.assertEqual(wav.readframes(16000), bytes(32000))
        for text in ("", "  ", "。？！"):
            self.send.return_value = reply({"output": {"text": text}})
            with self.assertRaisesRegex(api.RecognitionError, "未识别"):
                api.transcribe(PROFILE, AUDIO, KEY)

    def test_malformed_probe_and_service_errors_are_not_success(self):
        for data in ({}, [], {"output": {}}, {"output": {"text": None}},
                     {"output": {"sentence": {"text": "片段"}}}, b"", b"data: {}", b"<html>",
                     {"code": KEY, "message": KEY, "output": {"text": ""}}, {"error": {"message": KEY}}):
            self.send.return_value = reply(data)
            with self.assertRaises(api.RecognitionError) as caught:
                api.transcribe(PROFILE, AUDIO, KEY, probe=True)
            self.assertNotIn(KEY, str(caught.exception))
        self.send.return_value = reply(b'{"output":{"text":"ok"}} trailing content')
        with patch.object(api, "MAX_RESPONSE_BYTES", 24), self.assertRaisesRegex(api.RecognitionError, "过大"):
            api.transcribe(PROFILE, AUDIO, KEY)

    def test_http_errors_hide_body_and_do_not_forward_credentials(self):
        for status, hint in ((302, "重定向"), (400, "静音"), (401, "API Key"), (403, "权限"),
                             (404, "工作空间"), (413, "音频"), (429, "额度"), (503, "稍后")):
            with self.subTest(status=status):
                self.send.reset_mock()
                self.send.return_value = reply({"message": KEY}, status, "https://other.invalid/" + KEY)
                with self.assertRaisesRegex(api.RecognitionError, hint) as caught:
                    api.transcribe(PROFILE, AUDIO, KEY, probe=True)
                self.assertIn(str(status), str(caught.exception))
                self.assertNotIn(KEY, str(caught.exception))
                self.send.assert_called_once()

    def test_timeout_and_incomplete_responses_do_not_retry(self):
        for exc, hint in ((TimeoutError(KEY), "超时"), (urllib.error.URLError(TimeoutError(KEY)), "超时"),
                          (OSError(KEY), "连接失败"), (http.client.IncompleteRead(KEY.encode()), "连接失败")):
            self.send.reset_mock()
            self.send.side_effect = exc
            with self.assertRaisesRegex(api.RecognitionError, hint) as caught:
                api.transcribe(PROFILE, AUDIO, KEY)
            self.assertNotIn(KEY, str(caught.exception))
            self.send.assert_called_once()
            self.assertGreater(self.send.call_args.args[0].timeout, 0)
