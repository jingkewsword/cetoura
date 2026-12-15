"""分段接缝、三档听写和模型授权的合成回归。"""
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

from app import cleanup, config, online_asr, settings_actions, settings_profiles
from app.llm import PostEditor
from app.main import Controller
from app.pauses import join_segments
from app.segments import LiveTranscript
from app.settings_tools import Review


def response(text):
    return json.dumps({"choices": [{"message": {"content": text}}]})


def configured(mode, task="polish", **kwargs):
    profile = dict(online_asr.LOCAL, smart=dict(cleanup.SMART_DEFAULTS, task=task, **kwargs))
    cleanup.select(profile, mode, True, True)
    return dict(config.DEFAULTS, asr_active="local", asr_profiles=[profile],
                llm_provider="local", llm_local_model="example")


def deliver(cfg, *parts):
    c = Controller.__new__(Controller)
    c.state, c.session, c.cfg = "decoding", 7, cfg
    c.post, c.lexicon = Mock(), None
    live = LiveTranscript(None)
    live._parts.extend(parts)
    c._decode_worker(np.ones(16000), live, 7)
    assert c.post.call_args.args[0] == "final"
    return c.post.call_args.args[1][1]


class Modes(unittest.TestCase):
    def test_context_requires_a_real_cut_and_an_enabled_rule(self):
        cfg = configured("local")
        left, right = "有没有办法？", "先用本机模型验证？"
        original = left + right
        with patch.object(PostEditor, "_request") as send:
            self.assertEqual(deliver(cfg, left, right), (original, "有没有办法先用本机模型验证？"))
            self.assertEqual(deliver(cfg, original), (original, original))
            online_asr.active(cfg)["context"] = False
            self.assertEqual(deliver(cfg, left, right), (original, original))
            send.assert_not_called()

    def test_keep_independent_replies_quotes_and_restarts(self):
        for a, b in (
            ("你有没有办法？", "做一个给我看。"), ("能不能？", "不过我还不确定。"),
            ("用什么？", "模型是本机的。"), ("请选择什么？", "嗯，我知道了。"),
            ("“有没有办法？", "做一个样例。”"), ("用什么？", "先等等。"),
        ):
            self.assertEqual(join_segments((a, b)), a + " " + b)
        self.assertEqual(join_segments(("选哪个。", "模型更合适？")), "选哪个 模型更合适？")

    def test_verbatim_and_manual_dont_edit_or_send(self):
        raw = "我觉得，嗯，先等三秒。"
        for mode in ("raw", "preview"):
            cfg = dict(configured(mode), normalize_numbers=True, trim_period=True, llm_enabled=True)
            with patch("app.main.PostEditor") as editor:
                self.assertEqual(deliver(cfg, raw), (raw, raw))
                editor.assert_not_called()

    def test_manual_smart_is_separate_from_other_model_tasks(self):
        cfg = configured("preview", "points", custom="分开列出疑问")
        c = SimpleNamespace(cfg=cfg, last_dictation="请先测试 Rust 1.85，明天决定。")
        with patch.object(PostEditor, "_complete", return_value=response("先测 Rust 1.85，明天决定。")) as send:
            review = Review(c)
            self.assertEqual(review.task, "smart")
            self.assertFalse(review.select("strict")[1]["review"]["enabled"])
            self.assertTrue(review.select("smart")[1]["review"]["enabled"])
            self.assertIn("分开列出疑问", review.editor.preview_prompts()[0])
            send.assert_not_called()
            self.assertEqual(review.generate()[1]["review_result"], "先测 Rust 1.85，明天决定。")
            send.assert_called_once()

    def test_automatic_fails_closed(self):
        raw = "先等三秒。保留 Rust 1.85。"
        cfg = dict(configured("api", "format"), trim_period=True, normalize_numbers=True)
        with patch.object(PostEditor, "_complete", return_value=response(raw.replace("。保", "。\n保"))):
            self.assertEqual(deliver(cfg, raw), (raw, raw.replace("。保", "。\n\n保")))
        for reply in (response(raw.replace("1.85", "1.86")), None):
            with patch.object(PostEditor, "_complete", return_value=reply):
                self.assertEqual(deliver(cfg, raw), (raw, raw))
        with patch.object(PostEditor, "_complete") as send:
            self.assertEqual(deliver(configured("api", "points"), raw), (raw, raw))
            send.assert_not_called()

    def test_protected_summary_and_optional_filler_cleanup(self):
        raw = "我们，嗯，先测 Rust 1.85。"
        with patch.object(PostEditor, "_complete", return_value=response("先测 Rust 1.86。")):
            c = SimpleNamespace(cfg=configured("preview", "points"), last_dictation=raw)
            review = Review(c)
            review.select("smart")
            self.assertEqual(review.generate()[1]["review_result"], raw)
        with patch.object(PostEditor, "_complete", return_value=response("我们先测 Rust 1.85。")):
            self.assertEqual(deliver(configured("api", fillers=False), raw), (raw, raw))
            self.assertEqual(deliver(configured("api"), raw)[1], "我们先测 Rust 1.85。")

    def test_corrections_and_preview_use_the_same_prompt(self):
        cfg = configured("api", "polish", corrections=True)
        raw = "明天，不对，是后天出发。"
        with patch.object(PostEditor, "_complete", return_value=response("后天出发。")):
            self.assertEqual(deliver(cfg, raw)[1], "后天出发。")
            self.assertEqual(deliver(configured("api"), raw)[1], raw)
        smart = dict(cleanup.SMART_DEFAULTS, task="format", corrections=True, custom="按话题分段")
        editor = PostEditor(dict(llm_task="format", smart=smart))
        with patch.object(PostEditor, "_request") as send:
            _, patch_data = settings_actions.run_action(None, "smart_prompt", {"smart": smart}, None, None, None)
            self.assertIn(editor.preview_prompts()[0], patch_data["prompt_preview"])
            self.assertNotIn("日期改口", patch_data["prompt_preview"])
            send.assert_not_called()

    def test_draft_roundtrip_and_invalid_values(self):
        cfg = configured("preview", "points", custom="区分设想和决定")
        values = settings_profiles.snapshot(cfg)
        values.update(context=False, smart_slots=[None, values["smart"]])
        saved, _ = settings_profiles.prepare(cfg, values)
        reopened = settings_profiles.snapshot(saved)
        for key in ("smart", "smart_slots", "cleanup", "context"):
            self.assertEqual(reopened[key], values[key])
        for bad in (dict(cleanup="api"), dict(smart={"custom": "x" * 801}), dict(smart={"task": "bad"}),
                    dict(context="false"), dict(smart_slots=[None] * 4), dict(smart={"protect": 1})):
            with self.assertRaises(ValueError):
                settings_profiles.prepare(cfg, dict(values, **bad))

    def test_legacy_settings_remain_local(self):
        cfg = dict(config.DEFAULTS, normalize_numbers=True, asr_active="local",
                   asr_profiles=[dict(online_asr.LOCAL, clean_pauses=True)])
        saved, _ = settings_profiles.prepare(cfg, settings_profiles.snapshot(cfg))
        self.assertEqual(online_asr.active(saved)["edit_mode"], "local")
        with patch("app.main.PostEditor") as editor:
            self.assertEqual(deliver(saved, "我们，嗯，先等三秒。")[1], "我们先等3秒。")
            editor.assert_not_called()
