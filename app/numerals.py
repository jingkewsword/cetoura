"""只转换有明确单位或百分号语境的中文数字。"""

from __future__ import annotations

import re


_DIGITS = str.maketrans("零〇一二三四五六七八九", "00123456789")
_PLACES = {"千": 1000, "百": 100, "十": 10}
_CHARS = "零〇一二两三四五六七八九十百千万亿点"
# 先取完整数字串，再校验语法，避免只改写“三四分钟”的后半截。
_CANDIDATE = re.compile(
    rf"(?<![{_CHARS}0-9A-Za-z_几])"
    rf"(?:百分之(?P<percent>[{_CHARS}]+)(?![{_CHARS}0-9%％])"
    rf"|(?P<number>[{_CHARS}]+)(?P<unit>"
    r"[ \t]*(?:[KMGT]i?B|B|[kMG]?Hz|ms|fps)(?![A-Za-z0-9_])"
    r"|毫秒|秒钟?|分钟|个?小时|个月|年(?!级)|月|日|天(?!下)"
    r"|美元|欧元|港元|元(?!素|旦|组|次)|块钱|公里|厘米|毫米|米|公斤|千克|毫升|摄氏度))"
)


def _integer(raw: str) -> str | None:
    if raw == "两":
        return "2"
    value = raw.translate(_DIGITS).replace("两百", "2百").replace("两千", "2千")
    if len(value) == 1 and value.isdecimal():
        return value
    if value.startswith("十"):
        value = "1" + value

    total = 0
    previous = None
    while value:
        gap = value.startswith("0")
        if gap:
            value = value[1:]
        if not value or value[0] not in "123456789":
            return None
        place = 1 if len(value) == 1 else _PLACES.get(value[1])
        if not place or (previous is None and gap):
            return None
        # 相邻位不能加零，跳位必须有零。“一百二”有歧义，保留原文。
        if previous and (place >= previous or gap != (place * 10 < previous)):
            return None
        total += int(value[0]) * place
        previous = place
        value = value[2:]
    return str(total) if total else None


def _replace(match: re.Match[str]) -> str:
    raw = match["percent"] or match["number"]
    unit = match["unit"] or "%"
    if unit == "年" and re.fullmatch("[一二][零〇一二三四五六七八九]{3}", raw):
        return raw.translate(_DIGITS) + unit

    whole, dot, fraction = raw.partition("点")
    number = _integer(whole)
    if number is None:
        return match[0]
    if dot:
        digits = fraction.translate(_DIGITS)
        if not digits.isdecimal() or unit in {"年", "月", "日"}:
            return match[0]
        number += "." + digits
    if unit == "月" and not 1 <= int(number) <= 12:
        return match[0]
    if unit == "日" and not 1 <= int(number) <= 31:
        return match[0]
    return number + unit


def normalize_numbers(text: str) -> str:
    return _CANDIDATE.sub(_replace, text)
