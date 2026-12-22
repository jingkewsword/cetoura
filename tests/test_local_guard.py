"""Synthetic acceptance cases independent of the development replay pairs."""
import unittest

from app import cleanup, lexicon, postprocess, pauses

BOOK = lexicon.Lexicon([lexicon._parse_line(s) for s in
                        ("Nova|NUO4 wa2", "Anya|ān yǎ", "Acme", "软见=>软件")])
# kind, input, reference. For service checks the second input is a proposal.
CASES = [
    ("boundary", ("选哪个？", "接口已经关闭了？"), "选哪个？接口已经关闭了？"),
    ("boundary", ("用什么？", "引擎来测试？"), "用什么引擎来测试？"),
    ("boundary", ("能不能？", "先把录音暂停好吗？"), "能不能？先把录音暂停好吗？"),
    ("boundary", ("你用什么？", "工具来测？"), "你用什么？工具来测？"),
    ("boundary", ("我觉得。", "不对，先停。"), "我觉得。不对，先停。"),
    ("boundary", ("我希望。", "后天再发布。"), "我希望后天再发布。"),
    ("boundary", ("先等五秒。\r\n  再等三秒。",), "先等5秒。\r\n  再等3秒。"),
    ("boundary", ("保留「文件名\n呃，别动。」",), "保留「文件名\n呃，别动。」"),
    ("number", "CUDA 十二点六", "CUDA 12.6"),
    ("number", "Python 三点十二", "Python 3.12"),
    ("number", "版本二点十一点零", "版本2.11.0"),
    ("number", "Python 三点十分开讲", "Python 三点十分开讲"),
    ("number", "下午三点十二分", "下午三点十二分"),
    ("number", "三四秒后再试", "三四秒后再试"),
    ("number", "编号零零九五", "编号0095"),
    ("number", "百分之零点六", "0.6%"),
    ("name", "请诺娃联系安雅", "请Nova联系Anya"),
    ("name", "把软见交给安雅", "把软件交给Anya"),
    ("name", "acme Xacme acme8", "Acme Xacme acme8"),
    ("name", "保留`acme 软见`", "保留`acme 软见`"),
    ("name", "保留“软见”和软见", "保留“软见”和软件"),
    ("name", "安装软见", "安装软件"),
    ("guard", ("保留 17，42 两项", "保留 1742 两项"), "保留 17，42 两项"),
    ("guard", ("使用 A B 测试", "使用 AB 测试"), "使用 A B 测试"),
    ("guard", ("不能。现在发布。", "不能现在发布。"), "不能。现在发布。"),
    ("guard", ("不，继续。", "不继续。"), "不，继续。"),
    ("guard", ("我们，嗯，先试试。", "我们先试试。"), "我们先试试。"),
    ("guard", ("我希望。周五出发。", "我希望周五出发。"), "我希望周五出发。"),
    ("guard", ("不要更新版本", "更新版本"), "不要更新版本"),
    ("guard", ("原样保留说明", "标题：原样保留说明"), "原样保留说明"),
]


def apply(kind, source):
    if kind == "guard":
        return cleanup.checked_edit(*source)
    if kind == "boundary":
        text = postprocess.normalize(pauses.join_segments(source), {"normalize_numbers": True})
        return pauses.clean_pauses(text)
    return postprocess.normalize(source, {"normalize_numbers": True}, BOOK)


class LocalGuard(unittest.TestCase):
    def test_examples(self):
        for kind, source, expected in CASES:
            with self.subTest(kind=kind, source=source):
                self.assertEqual(apply(kind, source), expected)
