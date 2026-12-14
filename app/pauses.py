"""只处理听写中局部可辨认的停顿，保留原来的句界。"""
import re


_COMMA = r"[，,][ \t]*"
_QUOTES = re.compile(r'(“[^“”\n]*”|‘[^‘’\n]*’|"[^"\n]*"|`[^`\n]*`)')
_OPENING = re.compile(rf"(^|[。！？；!?;\n])([ \t]*)(?:嗯{_COMMA})?(?:呃+{_COMMA})+(?!嗯|啊|呃)(?=\w)")
_GAP = re.compile(rf"({_COMMA})((?:(?:嗯|啊|呃+){_COMMA})*)")
_BREAK = re.compile(r"[，,。！？；：!?;:\n…]")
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


def _connected(left: str, right: str) -> bool:
    """只连接有明确搭配的两边。短词也可以组成列举或表达强调。"""
    if right.startswith(_BOUNDARY) or right.startswith(left):
        return False
    if left in ("我", "你", "他", "她", "我们", "咱们", "你们", "他们"):
        return right.startswith(("觉得", "认为", "想", "希望", "准备", "打算", "需要", "可以",
                                 "应该", "今天", "明天", "现在", "先", "再", "要", "把", "还"))
    if _TIME.fullmatch(left) or left in ("然后", "其实", "可能", "还是"):
        return right.startswith(_START)
    if left.startswith(_OBJECT) and 2 < len(left) <= 6 and right.startswith(("应该", "可以", "需要", "还是")):
        return True
    if left in _OBJECT or (left.endswith(_OBJECT) and left[:-2].endswith("把")):
        return not right.startswith(_START + ("这", "那", "哪", "一", "我", "你", "他", "她", "是", "有",
                                              "都", "也", "还", "真", "不", "别", "没", "今天", "明天"))
    if left.endswith(("我觉得", "我认为", "我希望", "想把", "我们把", "先把", "需要把", "然后把",
                      "准备把", "换成", "改成", "帮我", "先别", "如果", "假如")):
        return True
    if left in ("觉得", "认为", "把"):
        return True
    if _AUX.fullmatch(left) or left == "我想说":
        return right.startswith(_START + _OBJECT + ("看", "试", "说", "做", "用", "让", "去", "检查",
                                                   "确认", "解决", "别", "还是", "今天", "明天"))
    return False


def _close_gap(match: re.Match) -> str:
    text = match.string
    # 限制检查范围，避免听写很长时反复扫描整段。
    left = _BREAK.split(text[max(0, match.start() - 12):match.start()])[-1].strip()
    right = _BREAK.split(text[match.end():match.end() + 12], 1)[0].strip()
    if not left or not right or not left[-1].isalnum() or not right[0].isalnum():
        return match[0]
    if right in ("不", "别", "没", "是", "对") or right.startswith(_THINK + ("嗯", "啊", "呃")):
        return match[0]
    if _connected(left, right):
        return ""
    # 分句之间有填充音时仍留一个逗号。孤立的“啊”可能是感叹。
    if "呃" in match[2] and left not in ("嗯", "啊", "呃"):
        return match[1]
    return match[0]


def clean_pauses(text: str) -> str:
    """移除高置信度的填充音和把短语拆开的逗号。"""
    parts = _QUOTES.split(text)
    for i in range(0, len(parts), 2):
        chunk = _OPENING.sub(r"\1\2", parts[i])
        chunk = _INLINE.sub(r"\1", chunk)
        parts[i] = _GAP.sub(_close_gap, chunk)
    return "".join(parts)
