"""数字规范化的离线回归。"""

import unittest

from app.numerals import normalize_numbers


class NumeralTests(unittest.TestCase):
    def test_model_sizes_versions_and_device_memory(self):
        for raw, expected in (
            ("比较零点五b和一点二五 B", "比较0.5b和1.25B"),
            ("模型从三点一切到二点五", "模型从3.1切到2.5"),
            ("参数量零点五跟1.5", "参数量0.5跟1.5"),
            ("千问三点一，Qwen 二点五", "千问3.1，Qwen 2.5"),
            ("版本升级到一点二点五", "版本升级到1.2.5"),
            ("版本号更新到二点零", "版本号更新到2.0"),
            ("显卡是四零六零八G显存", "显卡是4060，8G显存"),
            ("RTX 三零六零十二GB 显存", "RTX 3060，12GB 显存"),
            ("请写“零点五B”和`版本一点二`，等三秒", "请写“零点五B”和`版本一点二`，等3秒"),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(normalize_numbers(raw), expected)
                self.assertEqual(normalize_numbers(expected), expected)

    def test_preserve_times_units_restarts_and_unlabelled_decimals(self):
        for raw in (
            "千问三点一刻开会", "版本升级到三点一刻再说", "Python三点一分下课",
            "模型从三点一刻到五点", "零点五比一点五", "千问五点零点五B了吗？",
            "一点二B站", "一点七b站", "三点五bit", "零点五billion", "一点二b/s",
            "零点五beta", "好一点吧", "一个一点五，一个二点五", "模型一点点",
            "模型从一点二到三点四点五", "三点二bps", "一二三点四五六b",
        ):
            with self.subTest(raw=raw):
                self.assertEqual(normalize_numbers(raw), raw)

    def test_serial_numbers(self):
        for raw, expected in (
            ("看看小鱼幺二幺四的新闻", "看看小鱼1214的新闻"),
            ("看看小鱼么二么四的新闻", "看看小鱼1214的新闻"),
            ("编号零零二四，尾号是幺2幺4", "编号0024，尾号是1214"),
            ("端口八零八零，型号二零六零", "端口8080，型号2060"),
            ("RTX 二零六零，九零七零XT", "RTX 2060，9070XT"),
            ("十二G 显存，六十帧，八百瓦", "12G 显存，60帧，800瓦"),
            ("版本零点零点二，Python 三点一三", "版本0.0.2，Python 3.13"),
            ("PR #一二三，issue 四五六", "PR #123，issue 456"),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(normalize_numbers(raw), expected)
                self.assertEqual(normalize_numbers(expected), expected)

    def test_explicit_context(self):
        for source, expected in (
            ("模型零点六B，占十二GB。", "模型0.6B，占12GB。"),
            ("十六 GiB，二十四fps，三点五GHz", "16 GiB，24fps，3.5GHz"),
            ("提高百分之三十，误差百分之零点零五", "提高30%，误差0.05%"),
            ("二零二六年十二月十四日", "2026年12月14日"),
            ("二〇二五年，两个月", "2025年，2个月"),
            ("两个小时十五分钟八秒", "2个小时15分钟8秒"),
            ("一千零二十毫秒，一百零五元", "1020毫秒，105元"),
            ("两千三百四十五美元，十二点五零块钱", "2345美元，12.50块钱"),
            ("三公里，两千克，五百毫升", "3公里，2千克，500毫升"),
        ):
            with self.subTest(source=source):
                result = normalize_numbers(source)
                self.assertEqual(result, expected)
                self.assertEqual(normalize_numbers(result), expected)

    def test_preserve_uncertain_text(self):
        for source in (
            "", "一些，一个人，一点点，一两个字，三四分钟，十几秒",
            "十二，二零二六，零点六，下午三点三十分",
            "一百二元，十十秒，零点点六B，百分之三四，一百零二十元",
            "一万二元，千万年，十三月，三十二日，三年级，二元组",
            "Python 3.13，B站，十二GBps，一Bug，三Git，v二B，1二GB",
            "百分之三十%，30%，0.6B，12 GB，2026年",
            "怎么一回事，什么二选一，要么二要么四，这么一说。",
            "我数一二三四，一心一意，四面八方，小幺，幺儿，三四个。",
            "版本一点点，Python 3.13，电话一个",
        ):
            with self.subTest(source=source):
                self.assertEqual(normalize_numbers(source), source)
