"""常用设置和详细设置共用配置，不传递凭据或语料。"""
import unittest
from unittest.mock import Mock, patch

import numpy as np

from app import cleanup, config, online_asr
from app.main import Controller


class SettingsBridgeTests(unittest.TestCase):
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
