"""在本机清理听写中的停顿和重复，不跨引文或换行改写。"""
import re

from .text_spans import QUOTES


_COMMA = r"[，,][ \t]*"
_OPENING = re.compile(rf"(^|[。！？；!?;\n])([ \t]*)(?:嗯{_COMMA})?(?:呃+{_COMMA})+(?!嗯|啊|呃)(?=\w)")
_GAP = re.compile(r"([，,。][ \t]*)((?:(?:嗯|啊|呃+)[，,。][ \t]*)*)")
_BREAK = re.compile(r"[，,。！？；：!?;:\r\n…]")
# 只有前文明显尚缺宾语或后文时，才处理没有两侧逗号的填充音。
_INLINE = re.compile(
    rf"(我觉得|我想把|我们把|先把|需要把|然后把|准备把|改成|换成)"
    rf"(?:{_COMMA}(?:嗯|呃+)[ \t]*|[ \t]*(?:嗯|呃+)(?:{_COMMA}|[ \t]*))"
    r"(?=这|那|先|再|还是|应该|可以|我们|需要)"
)
_THINK = ("怎么说", "怎么讲", "让我想", "我想想", "想一想", "等一下", "等一等")
_BOUNDARY = ("但是", "不过", "可是", "然而", "所以", "然后", "否则", "要不", "还是算了",
             "不对", "不是", "不行", "说错", "我说错", "应该说", "其实不", "算了", "难道", "怎么", "为什么")
_TIME = re.compile(r"(?:[我你他她咱]们?)?(?:今天|明天|现在|这次)")
_AUX = re.compile(r"(?:[我你他她咱]们?)?(?:今天|明天|现在|还是)?(?:想|想要|需要|应该|可以|打算|准备|先|再)")
_START = ("先", "再", "就", "要", "把", "可以", "应该", "需要", "得先")
_OBJECT = ("这个", "那个", "这些", "那些", "一个", "一种")
_QUESTION = ("能不能", "可不可以", "是不是", "要不要", "能否", "是否")
_PARTICLES = r"[哦噢喔哈啊呀哎哇唉欸嘛呢吧啦哟呐嗯呃]+"
_REPLY = ("是么", "是吗", "是啊", "是呀", "是的", "对啊", "对呀", "对了", "真的么", "真的吗",
          "好", "好啊", "好呀", "好的", "好吧", "知道了", "我知道", "我知道了", "明白了", "我明白",
          "我明白了", "收到", "谢谢")
_TOOL = re.compile(r"(?:然后|再|先|可以|需要|直接)?(?:用|使用|通过)[ \t]*[A-Za-z][A-Za-z0-9 \t_-]*")
_REQUEST = re.compile(r"(?:看|查|试|找|参考|检查|确认|考虑|处理|调整|修改|解释|对比)一下$")
_MODIFIER = re.compile(r"(?:识别|整理|转换|生成|输出|测试|处理|本地)的$")
_SUBJECT = re.compile(
    r"(?:整理算法|效果|情况|质量|速度|结果|算法|准确率|过程)"
    r"(?:怎么样|如何|能不能|能改|有没有|还行|挺好|很|比较|发挥)"
)


def _unfinished(left: str, right: str) -> bool:
    """句号只在搭配明确时去掉，避免把相邻的两句短话拼起来。"""
    if _MODIFIER.search(left):
        # “测试的。结果怎么样”与“测试的。结果他没来”中的“结果”用法不同。
        return bool(_SUBJECT.match(right)) or (left.endswith("本地的") and right == "整理算法")
    if left.endswith(("调整到", "缩放到", "放大到", "缩小到")):
        return bool(re.match(r"[一二两三四五六七八九十0-9]+倍", right))
    if left.endswith("有没有办法"):
        return right.startswith(("做一个", "用这个", "通过", "先把", "先用"))
    if left in ("而且", "并且", "以及", "因为", "所以", "但是", "如果", "假如", "至少", "起码"):
        return True
    if left.endswith(("我觉得", "我认为", "我希望", "我们把", "先把", "想把", "需要把",
                      "准备把", "然后把", "改成", "换成", "能不能", "可不可以")):
        return True
    if left.endswith(("我们在", "他们在", "需要在", "可以在", "先在", "放在")):
        return right[0].isascii() or right.startswith(("这", "那", "第", "本地", "系统", "项目"))
    if _TOOL.fullmatch(left):
        return right.startswith(("来", "去", "做", "写", "实现", "构建", "复刻", "处理", "开发", "重写", "生成"))
    return (2 <= len(left) <= 5 and left.endswith(("员", "人", "端", "器", "工具", "代理", "程序", "系统"))
            and right.startswith(("正确使用", "正常运行", "正常工作", "自动处理", "自动执行")))


def _connected(left: str, right: str, period: bool, filler: bool) -> bool:
    """只连接有明确搭配的两边。短词也可以组成列举或表达强调。"""
    if right.startswith(_BOUNDARY) or right.startswith(left):
        return False
    if _unfinished(left, right):
        return True
    if period:
        return False
    if left.endswith("我还是觉得"):
        return right.startswith(("这样", "这个", "应该", "可以"))
    if (_REQUEST.search(left) and (filler or right.startswith(_OBJECT))
            and not right.startswith(("我", "你", "他", "她", "别", "不", "再", "等", "行吗", "好吗", "明天"))):
        return True
    if left in ("我", "你", "他", "她", "我们", "咱们", "你们", "他们"):
        return right.startswith(("觉得", "认为", "想", "希望", "准备", "打算", "需要", "可以",
                                 "应该", "今天", "明天", "现在", "先", "再", "要", "把", "还"))
    if _TIME.fullmatch(left) or left in ("然后", "其实", "可能", "还是"):
        return right.startswith(_START)
    if left.startswith(_OBJECT) and 2 < len(left) <= 6 and right.startswith(_QUESTION + ("应该", "可以", "需要", "还是")):
        return True
    if left in _OBJECT or (left.endswith(_OBJECT) and left[:-2].endswith("把")):
        return not right.startswith(_START + ("这", "那", "哪", "一", "我", "你", "他", "她", "是", "有",
                                              "都", "也", "还", "真", "不", "别", "没", "今天", "明天"))
    if left.endswith(("帮我", "先别", "如果", "假如")):
        return True
    if left in ("觉得", "认为", "把"):
        return True
    if _AUX.fullmatch(left) or left == "我想说":
        return right.startswith(_START + _OBJECT + ("看", "试", "说", "做", "用", "让", "去", "检查",
                                                   "确认", "解决", "别", "还是", "今天", "明天"))
    return False


# 只处理句号附近两侧互相约束的搭配。“这些”也可独立作宾语，
# “理解”后也可能另起一问，不能仅凭左边的词决定。
_REFERENT = r"[这那](?:些|[个种项]|[几一二两三四五六七八九十\d]{1,3}[个种项])"
_NOUN = re.compile(r"(?:信息|数据|材料|资料|内容|参数|记录|条件|要求|结果|问题|细节)")
_TOPIC = re.compile(rf"(?:那|那么|还有|另外|我觉得|我认为|比如)?{_REFERENT}"
                    r"(?:可选|默认|配置|高级|必填|必选|新增|自定义)?"
                    r"(?:选项|参数|字段|功能|按钮|设置|步骤|条目|方案)")
_COGNITION = re.compile(r"(?:没能?|难以|不能|不太能|很难|不容易|想要?|需要)(?:马上|立刻|直接|完全|一下子)?"
                        r"(?:理解|明白|弄清楚?|看懂|听懂|搞清楚?)$")
_INDIRECT = re.compile(rf"(?:[我你他她]们?的?)?{_REFERENT}[\u4e00-\u9fff]{{1,6}}"
                       r"(?:是[做干指]?什么|有什么|怎么|如何|指的|到底是)")
_ACTIONS = ("的判断", "的分析", "的处理", "的识别", "的理解", "的描述", "的解释")


def _phrase_break(left: str, right: str, following: str) -> bool:
    if right.startswith(_ACTIONS):
        return len(left) >= 2 and not left.endswith(("了", "吗", "呢", "吧", "啊", "的"))
    if left.endswith(("这些", "那些")):
        # “我只选这些。数据？”可能是另一个问题。
        return bool(_NOUN.fullmatch(right) and not following.startswith(("?", "？", "!", "！"))
                    and not left[:-2].endswith(("就", "是", "只选", "只要", "只有", "只剩")))
    if _TOPIC.fullmatch(left):
        return right.startswith(("得有", "得加", "得给", "得配", "得写", "得标", "得附"))
    verb = _COGNITION.search(left)
    return bool(verb and not left[:verb.start()].endswith(("不", "别", "没")) and _INDIRECT.match(right))


def _close_gap(match: re.Match) -> str:
    text = match.string
    # 限制检查范围，避免听写很长时反复扫描整段。
    left = _BREAK.split(text[max(0, match.start() - 12):match.start()])[-1].strip()
    tail = text[match.end():match.end() + 16]
    right = _BREAK.split(tail, 1)[0].strip()
    if not left or not right or not left[-1].isalnum() or not right[0].isalnum():
        return match[0]
    if right in ("不", "别", "没", "是", "对") or right.startswith(_THINK + ("嗯", "啊", "呃")):
        return match[0]
    # “啊。”属于上一句，“啊，是吗？”可能是下一句的反应。
    # 只有“把，啊，这个…”等缺宾语的搭配才把“啊”视作填充音。
    if "。" in match[2] or re.fullmatch(_PARTICLES, right):
        return match[0]
    if "啊" in match[2] and not (match[1][0] != "。" and left.endswith(("把", "改成", "换成"))
                               and right.startswith(_OBJECT)):
        return match[0]
    if right in _REPLY and (match[2] or match[1][0] == "。"):
        return match[0]
    period = "。" in match[0]
    if period:
        # 说话人标签不是后半句。仅看当前行，时间段由调用者分开传入。
        following = tail[len(right):].lstrip(" \t")
        if following.startswith(("：", ":")):
            return match[0]
        if _phrase_break(left, right, following):
            return ""
        # 名词化的动作又以动词起句，只软化断点，不删掉前一种说法。
        if (left.endswith(_ACTIONS) and len(right) > 3
                and right.startswith(("去" + left[-2:], "来" + left[-2:]))):
            return "，"
    if _connected(left, right, period, bool(match[2])):
        return ""
    # 句首的“嗯”可能是答复。分句之间只移除填充音，留下逗号。
    if period or left in ("嗯", "啊", "呃"):
        return match[0]
    if "呃" in match[2] or ("嗯" in match[2] and len(left) > 1 and left not in _OBJECT):
        return match[1]
    return match[0]


# 单字重复限于起句且后接谓语，避免把“我，我爸”视作口吃。
_STUTTER = re.compile(r"(?<![\w、])([我你他她])(?:[，, \t]*\1)+(?=们?[想觉说还不没再要会得能先把希准])")
_PREFERENCE = re.compile(
    r"(?P<before>(?<![\w、])|但是|可是|其实|因为|所以|然后|不过|只是)"
    r"我(?:[ \t]*我)+(?=(?:更|比较)(?:倾向于|喜欢))"
)
# 仅在宾语和结果补语明确时收起相邻重复，保留“想想”“看看”等口语。
_VERB_REPEAT = re.compile(
    r"(数字|文字|结果|内容|字幕|表格|格式|文件)"
    r"(输出|转换|识别|整理|翻译|生成|保存)(?:[ \t]*\2)+(?=成(?!分|本|果|就)|为)"
)
_ADVERB = re.compile(r"也(?:[，, \t]*也)+(?=不|没|应该|可以|需要|要|能|会|得|想|希望)")
_RESTART = re.compile(
    r"(能不能|可不可以|要不要|(?<![\w、])(?:是不是|我觉得|我认为|我想说|我的意思是|我想(?=[，,])|我们|咱们|然后|就是|因为|但是))"
    rf"(?:[，, \t]*\1)+(?=(?:{_COMMA})?(?!{_PARTICLES}(?!\w))\w)"
)
# 跨句号只折叠尚未成句的完全相同起句。问句、完整答复和独立强调保留。
_BROKEN_START = re.compile(
    r"(?:^|(?<=[，,。！？；!?;\r\n]))(我觉得|我认为|我想说|我的意思是|我们需要|我们应该|我希望)"
    r"(?:。[ \t]*\1)+(?=先|再|应该|需要|可以|要把|把|这个|这样|这是|的是|我们|如果)"
)
# 两种否定的程度不同，保留两遍说法，只显出改口位置。
_HESITATION = re.compile(r"(?<![不并没])不能(马上|立刻|直接|完全)(?=不太能\1(?:理解|明白|确认|判断|决定|接受|确定))")
# 在清除句首犹豫音前检查“名词 + 犹豫 + 同类名词 + 用途”。保留两个名词。
_RENAMING = re.compile(
    rf"([\u4e00-\u9fff])([窗框栏页板图表])。[ \t]*呃+{_COMMA}"
    r"(?=[小大新旧主副][\u4e00-\u9fff]{0,2}\2(?:来|用来)(?:显示|提示|展示|提醒|预览|说明|记录|标记|呈现))"
)
# 长段重复要求整段完全一致，不猜测相似句、数字、专名或改口。
_DUPLICATE = re.compile(r"(?<!\w)([\u4e00-\u9fff]{8,64}?)(?:[，,。 \t]*\1)+(?=$|[，,。\r\n])")


def _deduplicate(chunk: str) -> str:
    chunk = _BROKEN_START.sub(r"\1", chunk)
    chunk = _DUPLICATE.sub(r"\1", chunk)
    chunk = _STUTTER.sub(r"\1", chunk)
    chunk = _PREFERENCE.sub(r"\g<before>我", chunk)
    chunk = _VERB_REPEAT.sub(r"\1\2", chunk)
    chunk = _ADVERB.sub("也", chunk)
    return _RESTART.sub(r"\1", chunk)


def can_remove_period(text: str, start: int, end: int) -> bool:
    """Require local evidence at the exact boundary a service wants to delete."""
    match = _GAP.match(text, start)
    return bool(match and match.end() == end and _close_gap(match) == "")


def clean_repeats(text: str) -> str:
    """单独清理口吃、重复起句和成段重复的识别结果。"""
    parts = QUOTES.split(text)
    for i in range(0, len(parts), 2):
        parts[i] = _deduplicate(parts[i])
    return "".join(parts)


def clean_pauses(text: str, *, repeats: bool = False) -> str:
    """清理停顿，可选择同时移除重复。"""
    parts = QUOTES.split(text)
    for i in range(0, len(parts), 2):
        chunk = _RENAMING.sub(r"\1\2，", parts[i])
        chunk = _OPENING.sub(r"\1\2", chunk)
        chunk = _INLINE.sub(r"\1", chunk)
        chunk = _HESITATION.sub(r"不能\1，", chunk)
        # 连句前先处理起句，免得“我觉得，我们，我们…”失去起句边界。
        if repeats:
            chunk = _deduplicate(chunk)
        chunk = _GAP.sub(_close_gap, chunk)
        parts[i] = _deduplicate(chunk) if repeats else chunk
    return "".join(parts)


_NEXT_QUESTION = re.compile(r"^[^，,。！？!?；;\n]*(?:好吗|好么|了吗|着吗|了没)[？?]")
_NEW_CLAUSE = re.compile(r"^(?:模型|引擎|工具|方法|接口|方案|语言|版本)(?:还[有在]|已经|也要|能不能|有点|有些)")


def join_segments(parts: tuple[str, ...]) -> str:
    """只检查引擎切段时额外产生的标点，不在整篇文字里猜问句边界。"""
    if len(parts) < 2:
        return " ".join(parts)
    result = list(parts)
    for i, (before, after) in enumerate(zip(parts, parts[1:])):
        left, right = before.rstrip(), after.lstrip()
        if not left.endswith(("。", "？", "?")) or not right:
            continue
        # 引用、复述和明显的独立反应都保留。不要在同一识别段内删除问号。
        if any(c in before + after for c in '“”‘’「」『』"`\r\n'):
            continue
        if left.endswith(("？", "?")) and (_NEXT_QUESTION.match(right) or _NEW_CLAUSE.match(right)):
            continue
        prefix = _BREAK.split(left[:-1])[-1].strip()
        tail = _BREAK.split(right, 1)[0].strip()
        if not tail or tail.startswith(_BOUNDARY + _THINK) or tail in _REPLY:
            continue
        if prefix.startswith(("你", "您", "他问", "我问", "她问")) or tail.endswith(("吧", "啊", "呀")):
            continue
        request = (prefix.endswith(("有没有办法", "能不能", "可不可以"))
                   and tail.startswith(("做一个", "用这个", "通过", "先把", "先用"))
                   and not tail.endswith(("给我看", "试试", "看看")))
        noun = (prefix.endswith(("用什么", "选择什么", "选哪个"))
                and tail.startswith(("引擎", "模型", "工具", "方法", "接口", "方案", "语言", "版本"))
                and not tail.startswith(("模型是", "引擎是", "工具是", "方案是")))
        if request or noun:
            result[i] = left[:-1]
    return " ".join(result)
