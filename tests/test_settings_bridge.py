"""常用设置和详细设置共用配置，不传递凭据或语料。"""
import unittest
from unittest.mock import Mock, patch

import numpy as np

from app import cleanup, config, online_asr
from app.main import Controller
from app.settings_bridge import NativeSettings, draft, snapshot


class SettingsBridgeTests(unittest.TestCase):
    def setUp(self):
        self.cfg = dict(config.DEFAULTS, llm_provider="local", llm_local_model="demo",
                        llm_qwen_ref="private", llm_prompt_custom="private", asr_active="local",
                        asr_profiles=[dict(online_asr.LOCAL, clean_pauses=True),
                                      dict(id="test", kind="openai", key_ref="private")])
        self.data = snapshot(self.cfg, "就绪")

    def test_draft_isolated_per_profile(self):
        self.assertNotIn("private", str(self.data))
        self.assertEqual(self.data["cleanup"], "local")
        changed = draft(self.cfg, dict(self.data, backend="cuda17", repeats=True, pauses=False,
                                       llm_endpoint="untrusted", asr_active="test"))
        self.assertNotIn("llm_endpoint", changed)
        self.assertEqual(changed["asr_active"], "local")
        self.assertEqual(changed["final_backend"], "cuda17")
        self.assertTrue(changed["qwen_final"])
        p = online_asr.active(changed)
        self.assertTrue(p["clean_repeats"])
        self.assertFalse(p["clean_pauses"])
        self.assertTrue(online_asr.active(self.cfg)["clean_pauses"])
        self.assertEqual(changed["asr_profiles"][1], self.cfg["asr_profiles"][1])
        self.assertEqual(cleanup.local_edit("我觉得，嗯，能不能，能不能试试？", p), "我觉得，嗯，能不能试试？")

    def test_no_silent_api_or_invalid_draft(self):
        for bad in (dict(paste="false"), dict(cleanup="local", pauses=False, repeats=False),
                    dict(backend="unknown"), dict(cleanup="other")):
            with self.assertRaises(ValueError):
                draft(self.cfg, dict(self.data, **bad))
        c = Mock(cfg=dict(self.cfg, llm_provider=""))
        bridge = NativeSettings(c, Mock())
        proc = bridge.process = Mock()
        proc.poll.return_value = None
        request = dict(page="service", action="apply", settings=dict(self.data, cleanup="api"))
        bridge.handle("settings_request", proc, request)
        c.apply_settings.assert_not_called()
        self.assertIn('"ok": false', proc.stdin.write.call_args.args[0])
        bridge.handle("settings_request", proc, dict(request, action="advanced"))
        bridge.details.open.assert_called_once()
        c.apply_settings.assert_not_called()
        self.assertTrue(online_asr.active(bridge.details.open.call_args.args[1])["polish"])
        c.cfg = self.cfg
        bridge.handle("settings_request", proc, request)
        c.apply_settings.assert_called_once()
        self.assertNotIn("private", proc.stdin.write.call_args.args[0])

    def test_final_keeps_original(self):
        c = Controller.__new__(Controller)
        c.state, c.session = "decoding", 1
        c.post, c.engine, c.lexicon = Mock(), Mock(), None
        c.cfg = draft(self.cfg, dict(self.data, repeats=True, trim_period=True))
        raw = "我希望。至少，明天也也不需要再改了。"
        c.engine.decode.return_value = raw
        with patch("app.main.PostEditor") as service:
            c._decode_worker(np.ones(16000), None, 1)
            service.assert_not_called()
        c.post.assert_called_once_with("final", (1, (raw, "我希望至少明天也不需要再改了")))

    def test_format_independent(self):
        for sample in ("收到？", "是吧！", "比如 0.6B", "v1.2.", "「去吧。」", "等等。。", "好……", "啊，是么？"):
            self.assertEqual(cleanup.trim_ending(sample), sample)
        for tone in "哦哈啊嘛呢呀呗吧":
            self.assertEqual(cleanup.trim_ending(f"先听。再试{tone}。"), f"先听。再试{tone}")

    def test_guarded_service(self):
        check = cleanup.checked_edit
        for sample, bad in (("嗯，我知道了。", "我知道了。"), ("啊？你再说一次。", "你再说一次。"),
                            ("明天不能去吧。", "明天能去吧。"), ("等一下，等一下。", "等一下。"),
                            ("用 Rust 1.87 吧。", "用 Rust 1.78 吧。"), ("他问“来，嗯，吗”", "他问“来吗”"),
                            ("可以了。我们走吧。", "可以了我们走吧。"), ("行啊，我知道。", "行我知道。"),
                            ("好，啊，是么？", "好是么？"), ("好哦。明天见哈。", "好哦明天见哈。")):
            self.assertEqual(check(sample, bad), sample)
        for sample, good in (("我们，呃，先试一下。", "我们先试一下。"),
                             ("我希望。明天出发。", "我希望明天出发。"),
                             ("能不能，能不能再试试？", "能不能再试试？")):
            self.assertEqual(check(sample, good), good)
