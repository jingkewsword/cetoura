"""全为自拟文本。单条用例只含一个发言段，未给出目标时应原样保留。"""
import json
import unittest
from unittest.mock import patch

from app import cleanup, llm
from app.text_pipeline import prepare_text


LOCAL = dict(edit_mode="local", clean_pauses=True, clean_repeats=True)
CASES = [
    ("复核这些。数据，如果通过再发布。", "复核这些数据，如果通过再发布。"),
    ("对采样误差。的判断。去判断偏差有多大。", "对采样误差的判断，去判断偏差有多大。"),
    ("根据上周的分析。来分析库存变化。", "根据上周的分析，来分析库存变化。"),
    ("这两个选项。得有点说明，不然分不清。", "这两个选项得有点说明，不然分不清。"),
    ("那些按钮。得加个图标。", "那些按钮得加个图标。"),
    ("我不能马上不太能马上理解。你这三个步骤是什么？",
     "我不能马上，不太能马上理解你这三个步骤是什么？"),
    ("想搞清楚。那两项设置如何生效。", "想搞清楚那两项设置如何生效。"),
    ("用弹窗。呃，小浮窗来提示 LM 的状态。", "用弹窗，小浮窗来提示 LM 的状态。"),
    ("加个图表。呃，新表用来展示数据。", "加个图表，新表用来展示数据。"),
    ("我的意思是。我的意思是如果失败就别重试。", "我的意思是如果失败就别重试。"),
    ("我觉得。 我觉得。 我觉得先等等。", "我觉得先等等。"),
    ("就这些。数据，明天再核对。",),
    ("只能给这些。数据？",),
    ("我只要这些。内容，过几天再说。",),
    ("我不想理解。这个按钮怎么用？",),
    ("我已经检查过这些参数。得给同事答复。",),
    ("我先选这些。参数已经生效。",),
    ("我已经理解。这个按钮怎么用？",),
    ("我不能理解。这是怎么回事？",),
    ("我想知道。怎么才能明白？",),
    ("你看这些？信息，完整吗？",),
    ("这几个方案。得看预算。",),
    ("用户已确认选项。得给他答复。",),
    ("用侧栏。小工具栏来展示图标。",),
    ("我觉得！我觉得还是不行。",),
    ("我们需要。我们需要吗？",),
    ("不能。马上不太能接受。",),
    ("不是，不是。不要改成 LLM，原文是 LM。",),
    ("如果超过 600 秒。否则不要重试。",),
    ("我希望。乙：先等等。",),
    ("请看这些。\r信息，先跳过。",),
    ("对上次的处理。\n来处理另一件事。",),
    ("他说“我觉得。我觉得先等等。”",),
    ("保留 `这些。数据，先不动。`",),
    ("按 v1.2.3 处理。API/v2 和 UTF-8 保留。",),
]


class SpokenCleanupTests(unittest.TestCase):
    def test_spoken_phrases(self):
        for raw, *target in CASES:
            expected = target[0] if target else raw
            with self.subTest(raw=raw):
                result = cleanup.local_edit(raw, LOCAL)
                self.assertEqual(result, expected)
                self.assertEqual(cleanup.local_edit(result, LOCAL), result)

    def test_each_turn_keeps_its_own_boundaries(self):
        segments = [
            ("甲", 5, 15, "复核这些。"),
            ("乙", 15, 20, "资料，已经核对过了。"),
            ("乙", 30, 37, "我认为。"),
            ("乙", 50, 63, "我认为应该等一等。"),
        ]
        edited = [(who, t0, t1, cleanup.local_edit(text, LOCAL)) for who, t0, t1, text in segments]
        self.assertEqual(edited, segments)

    def test_mode_and_preference_switches(self):
        raw = "我想说。我想说先检查这些。参数，如果不行就等 600 秒。"
        pauses = raw.replace("这些。", "这些")
        repeats = raw.removeprefix("我想说。")
        for mode in ("raw", "preview"):
            profile = dict(LOCAL, edit_mode=mode, trim_period=True, normalize_numbers=True)
            self.assertEqual(prepare_text(raw, {}, profile, None), (raw, raw, mode, False))
        for p, r, target in [(False, False, raw), (False, True, repeats),
                             (True, False, pauses), (True, True, pauses.removeprefix("我想说。"))]:
            profile = dict(LOCAL, clean_pauses=p, clean_repeats=r)
            self.assertEqual(prepare_text(raw, {}, profile, None).text, target)
            smart = dict(prefer_pauses=p, prefer_repeats=r)
            self.assertEqual(cleanup.before_model(raw, smart), target)
            for options in (dict(task="format"), dict(task="strict", fillers=False), dict(fillers=False)):
                self.assertEqual(cleanup.before_model(raw, dict(smart, smart=options)), raw)

    def test_mock_service_receives_just_prepared_text_in_the_existing_template(self):
        raw = "我希望。我希望先核对这些。条件，再启用 API v2。"
        for task, fillers, expected in (
            ("polish", True, "我希望先核对这些条件，再启用 API v2。"),
            ("polish", False, raw), ("strict", False, raw), ("format", True, raw),
        ):
            smart = dict(task=task, fillers=fillers)
            profile = dict(smart=smart, prefer_pauses=True, prefer_repeats=True)
            editor = llm.PostEditor(dict(llm_enabled=True, llm_task=task, smart=smart,
                                         llm_provider="local", llm_local_model="synthetic"))
            with self.subTest(task=task, fillers=fillers), patch.object(editor, "_request", return_value=None) as send:
                source = cleanup.before_model(raw, profile)
                self.assertEqual(editor.edit(source), source)
                sent = json.loads(send.call_args.args[0])["messages"]
                self.assertEqual(sent, [{"role": "system", "content": editor._system_prompt()},
                                        {"role": "user", "content": editor._user_prompt(expected)}])

    def test_no_permission_to_replace_negation_or_change_identifier(self):
        raw = "我不能直接，不太能直接判断 LM 的效果？"
        for proposal in ("我不太能直接判断 LM 的效果？", "我不能直接，不太能直接判断 LLM 的效果？",
                         "我不能直接，不太能直接判断 LM 的效果。"):
            self.assertEqual(cleanup.checked_edit(raw, proposal), raw)
