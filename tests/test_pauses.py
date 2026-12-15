"""自拟听写，覆盖可去掉的停顿和需要保留的语气、事实。"""
import unittest

from app.pauses import clean_pauses, clean_repeats


class PauseTests(unittest.TestCase):
    def test_connect_unfinished_questions_and_modifiers(self):
        for raw, expected in (
            ("这次测试的。结果怎么样？", "这次测试的结果怎么样？"),
            ("视频转换的。速度还行。", "视频转换的速度还行。"),
            ("本地的。整理算法，表现如何？", "本地的整理算法，表现如何？"),
            ("有没有办法。先把报表存下来？", "有没有办法先把报表存下来？"),
            ("我还是觉得，嗯，这个比较好哈。", "我还是觉得这个比较好哈。"),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(clean_pauses(raw), expected)
                self.assertEqual(clean_repeats(raw), raw)
                self.assertEqual(clean_pauses(expected, repeats=True), expected)

    def test_only_collapse_repeats_in_clear_context(self):
        for raw, expected in (
            ("不过我我我更喜欢蓝色呀。", "不过我更喜欢蓝色呀。"),
            ("我我比较倾向于周三。", "我比较倾向于周三。"),
            ("把字幕翻译翻译成英文。", "把字幕翻译成英文。"),
            ("请将表格输出输出为图片哦。", "请将表格输出为图片哦。"),
            ("文件保存 保存为草稿", "文件保存为草稿"),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(clean_pauses(raw), raw)
                self.assertEqual(clean_repeats(raw), expected)
                self.assertEqual(clean_pauses(raw, repeats=True), expected)
                self.assertEqual(clean_repeats(expected), expected)

    def test_ambiguous_restarts_and_real_boundaries(self):
        for raw in (
            "他说这是本地的。整理算法先别动。", "这是我测试的。结果他没来。",
            "我没办法。做一个吧。", "我还是觉得。这样吗？", "我爸和我我都喜欢。",
            "请读“字幕翻译翻译成”，再说「我我更喜欢」。", "把输出输出成什么样？",
            "文件输出输出成本", "注意输入和输出输出成分", "字幕翻译，翻译成英文。",
            "我还是觉得，嗯，真的吗？", "这次生成的。\n质量还行。", "不，不要改啊！",
        ):
            with self.subTest(raw=raw):
                self.assertEqual(clean_pauses(raw, repeats=True), raw)

    def test_particles_and_replies_in_long_dictation(self):
        for text in (
            "别忘了带钥匙哦，哈。啊，是么？那我现在回去拿。", "好，啊，是么？",
            "好。嗯，我知道了。你先去吧。", "这件事我知道，嗯。你说下一件吧。",
            "我觉得，啊。明天你再来吧。", "你看一下，啊，原来在这里！",
            "你先把。啊，是吗？那我再问问。", "我希望。嗯，我知道。先听我说完吧。",
            "我觉得，哦，哈。啊，是吗？", "我觉得，嗯，好的。", "我觉得，嗯，真的吗？",
            "大家都听见了吧，嗯，收到。", "就是，就是啊！", "能不能，能不能呀？",
            "可以了哦。哈哈！啊？是么？", "这件事先别说哈。知道啦！",
        ):
            with self.subTest(text=text):
                self.assertEqual(clean_pauses(text), text)
                self.assertEqual(clean_repeats(text), text)
                self.assertEqual(clean_pauses(text, repeats=True), text)

        self.assertEqual(clean_pauses("我觉得，嗯，先试试吧。啊，是么？我们，嗯，再看看哈。"),
                         "我觉得先试试吧。啊，是么？我们再看看哈。")

    def test_false_sentence_breaks_and_fillers(self):
        for raw, expected in (
            ("而且，这次要先看一下，嗯，上个月的报表。", "而且这次要先看一下上个月的报表。"),
            ("你确认一下，呃，嗯，日期吧。", "你确认一下日期吧。"),
            ("他已经出发了，嗯，车还没到。", "他已经出发了，车还没到。"),
            ("这个按钮，嗯，能不能隐藏呀？", "这个按钮能不能隐藏呀？"),
            ("我们把。嗯，发票寄到前台吧。", "我们把发票寄到前台吧。"),
            ("先用 R。生成图表，再用 SQL。处理数据。", "先用 R生成图表，再用 SQL处理数据。"),
            ("看看我们在。Alpha 组的记录。", "看看我们在Alpha 组的记录。"),
            ("客户端。自动处理订单。", "客户端自动处理订单。"),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(clean_pauses(raw), expected)
                self.assertEqual(clean_pauses(expected), expected)

    def test_clean_repeats_independently(self):
        for raw, expected in (
            ("我，我我还没讲完啊。", "我还没讲完啊。"),
            ("呃，你, 你想先去哪？", "呃，你想先去哪？"),
            ("我们我们需要，嗯，先出发。", "我们需要，嗯，先出发。"),
            ("我想说，我想说，如果下雨就不去了。", "我想说，如果下雨就不去了。"),
            ("这张表能不能，能不能再打印一份呀？", "这张表能不能再打印一份呀？"),
            ("是这样，然后然后再寄出去。", "是这样，然后再寄出去。"),
            ("这个月的账单已经寄出了。这个月的账单已经寄出了。", "这个月的账单已经寄出了。"),
            ("请把书放在第三层请把书放在第三层。", "请把书放在第三层。"),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(clean_repeats(raw), expected)
                self.assertEqual(clean_repeats(expected), expected)

    def test_repeats_are_opt_in(self):
        text = "呃，这个图标，嗯，可不可以，可不可以放大点呢？"
        self.assertEqual(clean_pauses(text), "这个图标可不可以，可不可以放大点呢？")
        self.assertEqual(clean_pauses(text, repeats=True), "这个图标可不可以放大点呢？")
        self.assertEqual(clean_repeats(text), "呃，这个图标，嗯，可不可以放大点呢？")
        self.assertEqual(clean_pauses("我觉得，嗯，我觉得明天再试吧。", repeats=True), "我觉得明天再试吧。")
        self.assertEqual(clean_pauses("我觉得，我们，我们还是走吧。", repeats=True), "我觉得我们还是走吧。")
        self.assertEqual(clean_pauses("我希望。至少，楼上也也不要太吵。", repeats=True),
                         "我希望至少楼上也不要太吵。")

    def test_preserve_emphasis_sentences_and_literals(self):
        for text in (
            "我，我爸，还有我妈。", "他，他妹妹和他哥。", "我想我想要的还是这个。",
            "不，不行！真的真的不行。", "快快快，快走！", "对对对，就是这样！",
            "可以，可以，挺好的。", "谢谢，谢谢你。", "我想想，等一下，等一下。",
            "好啊。嗯，好的。", "他到了。我们也到了。", "今天。明天。后天。",
            "你负责检查。我负责修改。", "你要用 Python。我要用 Rust。",
            "你看一下，行吗？", "你先看一下，明天再说。", "我在。这里很安全。",
            "你问我们，我们需要吗？", "成都都不错。", "他的成就就不说了。",
            "二零二六，二零二六。", "v1.0.0, v1.0.0", "明天，不对，是后天！",
            "能不能？能不能再等等？", "可不可以！可不可以呀！",
            "我觉得，\n我觉得这样更好。", "我们在。\r\n这里等你。",
            "他说「我觉得，嗯，我觉得不行」。", "“我们我们先走。”", "保留 `然后然后`。",
            "上个月的账单已经寄出了。这个月的账单已经寄出了。",
        ):
            with self.subTest(text=text):
                self.assertEqual(clean_repeats(text), text)
                self.assertEqual(clean_pauses(text, repeats=True), text)

    def test_connect_phrases(self):
        for raw, expected in (
            ("我，觉得，我们，可以，先，把，这个，问题解决掉。",
             "我觉得我们可以先把这个问题解决掉。"),
            ("我觉得，嗯，我们今天，先把，啊，这个，文件发过去吧。",
             "我觉得我们今天先把这个文件发过去吧。"),
            ("我们，嗯，先试试吧，然后，呃，再看结果。", "我们先试试吧，然后再看结果。"),
            ("我想，呃，嗯，先看一下。", "我想先看一下。"),
            ("把，啊，那个，窗口打开。", "把那个窗口打开。"),
            ("我觉得，先别改 Rust 1.85 吧。", "我觉得先别改 Rust 1.85 吧。"),
            ("先把嗯这个放回去，我想把 呃 这些留下。", "先把这个放回去，我想把这些留下。"),
            ("我觉得嗯，应该保留 0.0.2。", "我觉得应该保留 0.0.2。"),
            ("我觉得，嗯应该再试试。", "我觉得应该再试试。"),
            ("我觉得，嗯，还没准备好，别发。", "我觉得还没准备好，别发。"),
            ("我觉得，嗯，这个浮窗，呃，还是，应该再快一点吧。", "我觉得这个浮窗还是应该再快一点吧。"),
            ("如果，嗯，没有通过测试，就先别，呃，发布，好吗？", "如果没有通过测试，就先别发布，好吗？"),
            ("我们先，嗯，把这事定下来。", "我们先把这事定下来。"),
            ("我们需要，嗯，再看一下。", "我们需要再看一下。"),
            ("结果出来了，呃，但是先别发。", "结果出来了，但是先别发。"),
            ("  嗯，呃，我觉得,  嗯,  先试试。\r\n\t呃，我先走了。",
             "  我觉得先试试。\r\n\t我先走了。"),
            ("我觉得，嗯，应该改成，3.14，别碰 API v2。", "我觉得应该改成3.14，别碰 API v2。"),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(clean_pauses(raw), expected)
                self.assertEqual(clean_pauses(expected), expected)

    def test_keep_ambiguous_speech(self):
        for text in (
            "", "呃。", "嗯", "嗯？啊！", "嗯嗯，我知道了。", "嗯，好的。", "啊，原来是你！",
            "嗯，那个事儿嘛，我的意思是，先别动它吧。", "啊，真的真的不能删呀，不，不行！",
            "我啊，觉得可以啊，你呢？", "我觉得啊，还是明天吧。", "真的啊？嗯！", "好，嗯。",
            "我想想，等一下，等一下。", "我觉得，嗯，怎么说呢，还是再想想。",
            "我觉得，嗯……先等等。", "我觉得，呃，怎么讲呢？", "这个，嗯，那个，也许吧。",
            "嗯，我知道了。啊？你说什么？", "我觉得，嗯哼，应该是。", "我觉得，啊哈！",
            "我选这个，明天送到。", "我就要这个，红的那个！", "呃，嗯，啊。",
            "我，我爸和我妈。", "我，你，他，都要去。", "我觉得，我觉得先别走。",
            "先，先别急！", "我想说，如果没过就别发。", "可以，可以，真的可以！",
            "谁说的啊，难道不是吗？", "我，为什么要答应？", "你，难道没看见吗？",
            "今天，明天，后天。", "第一，先备份。第二，再恢复。", "这个，那个，都试试。",
            "这个，那个，哪个，都行。",
            "周五，不对，周四也不对。", "明天，不，后天。", "我觉得，不是这个，应该是那个。",
            "3.14，不对，3.15。先看 API v2，别换 API v3。", "价格 1,234.56，折扣 5%。",
            "1，2，3，开始！", "Rust, Python, Go", "Well, um, I don't know, OK?",
            "先别改 GitHub Actions，然后再测 foo_bar(x, y)。", "我觉得，\n嗯，先试试。",
            "他问：“嗯，真的？”她答：“啊，是的。”", "请区分‘嗯’和‘啊’，别把呃逆写错。",
            "请保留原文“我觉得，嗯，我会去。”", "我觉得呃逆很烦。", "我觉得，啊，难道不是吗？",
        ):
            with self.subTest(text=text):
                self.assertEqual(clean_pauses(text), text)
