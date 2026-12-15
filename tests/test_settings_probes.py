"""设置窗口连接测试。使用模拟接口和事件队列，不访问真实服务。"""
import json
import queue
import threading
import unittest
from unittest.mock import Mock, patch

from app import online_asr, settings_bridge
from app.llm import PostEditor
from app.settings_bridge import NativeSettings


class ProbeTests(unittest.TestCase):
    def setUp(self):
        events = self.events = queue.Queue()
        self.controller = Mock(cfg={})
        self.controller.post = lambda event, data: events.put((event, data))
        self.bridge = NativeSettings(self.controller)
        self.addCleanup(self.bridge.close)
        self.proc = self.bridge.process = Mock()
        self.proc.poll.return_value = None
        self.asr = self.enterContext(patch.object(online_asr, "transcribe"))
        self.llm = self.enterContext(patch.object(PostEditor, "_request"))
        self.values = dict(
            asr_active="new-a",
            asr_profiles=[dict(id="new-a", kind="openai", name="模拟",
                               url="http://127.0.0.1:8000/v1", model="demo", key="asr-key")],
            provider="deepseek", llm_timeout=8, llm_key="service-key",
            llm_prompt_custom="private-instructions",
        )

    def submit(self, action, ident):
        request = dict(protocol=3, action=action, probe_id=ident)
        if action.startswith("test_"):
            request["settings"] = self.values
        self.bridge.handle("settings_request", self.proc, request)

    def receive(self, ident):
        event, payload = self.events.get(timeout=3)
        self.proc.stdin.reset_mock()
        self.bridge.handle(event, *payload)
        self.proc.stdin.write.assert_called_once()
        data = self.proc.stdin.write.call_args.args[0]
        for secret in ("asr-key", "service-key", "private-instructions"):
            self.assertNotIn(secret, data)
        reply = json.loads(data)
        self.assertEqual(reply["probe_id"], ident)
        return reply

    def prepare(self, action, ident):
        self.submit(action, ident)
        reply = self.receive(ident)
        self.assertTrue(reply["confirm"])
        self.assertIn("可能计费", reply["message"])
        self.assertFalse(self.bridge.busy)

    def test_cancel_before_confirmation_and_ignore_stale_confirmation(self):
        self.prepare("test_asr", 1)
        self.submit("cancel_probe", 1)
        self.prepare("test_service", 2)
        self.submit("confirm_probe", 1)
        self.assertEqual(self.bridge.probe.ident, 2)
        self.submit("cancel_probe", 2)
        self.assertIsNone(self.bridge.probe)
        self.asr.assert_not_called()
        self.llm.assert_not_called()

    def test_cancel_running_test_ignores_queued_result_after_retry(self):
        self.prepare("test_asr", 1)
        self.submit("confirm_probe", 1)
        event, payload = self.events.get(timeout=3)
        self.assertTrue(self.asr.call_args.kwargs["probe"])
        self.assertFalse(self.asr.call_args.args[1].any())
        self.assertEqual(self.asr.call_args.args[2], "asr-key")
        self.submit("cancel_probe", 1)
        self.assertTrue(self.asr.call_args.kwargs["cancel_event"].is_set())
        self.prepare("test_asr", 2)
        self.proc.stdin.reset_mock()
        self.bridge.handle(event, *payload)
        self.proc.stdin.write.assert_not_called()
        self.assertEqual(self.bridge.probe.ident, 2)
        self.asr.side_effect = online_asr.RecognitionError("HTTP 401")
        self.submit("confirm_probe", 2)
        reply = self.receive(2)
        self.assertFalse(reply["ok"])
        self.assertIn("401", reply["message"])
        self.assertIsNone(self.bridge.probe)

    def test_total_deadline_and_close_do_not_wait_for_network(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.asr.side_effect = lambda *a, **kw: gate.wait(3)
        self.prepare("test_asr", 1)
        with patch.object(settings_bridge, "PROBE_TIMEOUT", 0.1):
            self.submit("confirm_probe", 1)
            reply = self.receive(1)
        self.assertFalse(reply["ok"])
        self.assertIn("超时", reply["message"])
        self.assertIsNone(self.bridge.probe)
        self.assertTrue(self.asr.call_args.kwargs["cancel_event"].is_set())
        self.prepare("test_asr", 2)
        self.submit("confirm_probe", 2)
        cancelled = self.bridge.probe.cancelled
        self.bridge.close()
        self.assertTrue(cancelled.is_set())
        self.assertIsNone(self.bridge.probe)

    def test_service_uses_unsaved_key_and_fixed_sample_only_after_confirmation(self):
        self.llm.return_value = '{"choices":[{"message":{"content":"ok"}}]}'
        self.prepare("test_service", 1)
        self.llm.assert_not_called()
        self.submit("confirm_probe", 1)
        self.submit("confirm_probe", 1)
        self.assertTrue(self.receive(1)["ok"])
        self.llm.assert_called_once()
        body, key = self.llm.call_args.args
        self.assertEqual(key, "service-key")
        self.assertIn("这是一条连接测试。", body.decode())
        self.assertNotIn("private-instructions", body.decode())
        self.controller.apply_settings.assert_not_called()
        self.llm.return_value = "{}"
        self.prepare("test_service", 2)
        self.submit("confirm_probe", 2)
        self.assertFalse(self.receive(2)["ok"])

    def test_service_errors_do_not_echo_headers_or_stale_credentials(self):
        self.llm.side_effect = ValueError("Invalid header: Bearer service-key")
        self.prepare("test_service", 1)
        self.submit("confirm_probe", 1)
        self.assertFalse(self.receive(1)["ok"])
        self.values["llm_key"] = ""
        with patch.object(PostEditor, "_resolve_key", return_value="service-key\ninvalid"):
            self.submit("test_service", 2)
            self.assertFalse(self.receive(2)["ok"])
        self.llm.assert_called_once()
