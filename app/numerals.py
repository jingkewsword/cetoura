"""转换明确的计量、百分比及逐位口述的编号，保留口语中的约数。"""

from __future__ import annotations

import re

from .text_spans import QUOTES


_DIGITS = str.maketrans("零〇一二三四五六七八九幺壹", "0012345678911")
_SERIAL = re.compile(r"[0-9零〇一二三四五六七八九幺壹么]{2,}")
_LABEL = re.compile(
    r"(?:编号|尾号|号码|工号|房间号|手机号|电话|验证码|订单号|账号|端口|邮编|"
    r"代码|型号|版本号|显卡|RTX|GTX|RX|PR|issue)[ \t]*(?:是|为|[:：#])?[ \t]*$",
    re.I,
)
_DEVICE = re.compile(r"[ \t]*(?:[KMGTP]i?B|[kMG]?Hz|fps|[Ww]|[Gg]|XT|Ti)(?![a-zA-Z0-9_])")
_DIGIT = r"[零〇一二三四五六七八九0-9]"
_DECIMAL = rf"{_DIGIT}{{1,2}}[点.]{_DIGIT}{{1,3}}"
_END = r"(?![零〇一二三四五六七八九0-9十百千万亿点分时刻秒半]|[.][0-9]|开会|下课|再说)"
_VERSION = re.compile(
    r"(?:版本号?|千问|(?<![A-Za-z])(?:Qwen|Python|Rust|CUDA|Node\.js|v))[ \t]*"
    r"(?:是|为|升级到|更新到|升到|改到|改为|换到|换成)?[ \t]*"
    rf"(?P<value>(?:{_DIGIT}|十)+(?:点(?:{_DIGIT}|十)+){{1,3}}){_END}", re.I,
)
_SIZE = re.compile(
    rf"(?<![零〇一二三四五六七八九十百千万亿两点0-9A-Za-z_.几])"
    rf"({_DECIMAL})[ \t]*([Bb])(?![A-Za-z0-9_站/／])"
)
_MODEL_PAIR = re.compile(
    rf"((?:模型|参数量)(?:从|由|是|用)?[ \t]*)({_DECIMAL})(换成|切到|改成|和|跟|到)({_DECIMAL}){_END}"
)
_GPU_MEMORY = re.compile(
    rf"((?:显卡|RTX|GTX|RX)[ \t]*(?:是|为)?[ \t]*)({_DIGIT}{{4}})"
    r"([一二三四五六七八九两十]{1,3})[ \t]*([Gg][Bb]?[ \t]*显存)", re.I,
)


def _serial(match: re.Match[str]) -> str:
    raw = match[0]
    before = match.string[max(0, match.start()-16):match.start()]
    after = match.string[match.end():match.end()+12]
    if before.endswith(("十", "百", "千", "万", "亿", "几", "点", "百分之")) or after.startswith(
        ("十", "百", "千", "万", "亿", "点", "俩", "两", "个", "分钟", "天")
    ):
        return raw
    # “么”通常是助词，只有重复出现在交替读数中才当作“幺”的误写。
    if "么" in raw:
        if before.endswith(("什", "怎", "这", "那", "多", "要", "为什")) or not re.fullmatch(
            r"(?:么[0-9零〇一二三四五六七八九]){2,}", raw
        ):
            return raw
        raw = raw.replace("么", "幺")
    explicit = "幺" in raw or "壹" in raw or _DEVICE.match(after)
    long_code = len(raw) >= 5 and ("零" in raw or "〇" in raw)
    if _LABEL.search(before) or long_code or (len(raw) >= 3 and explicit):
        return raw.translate(_DIGITS)
    return match[0]


def _decimal(raw: str) -> str:
    return raw.translate(_DIGITS).replace("点", ".")


def _version(match: re.Match[str]) -> str:
    # 多个小数点紧接 B 可能是说到一半改口，不拼成一个参数量。
    if match["value"].count("点") > 1 and re.match(r"[ \t]*[Bb](?![a-zA-Z])", match.string[match.end():]):
        return match[0]
    prefix = match[0][:-len(match["value"])]
    components = []
    for raw in match["value"].split("点"):
        value = _integer(raw) if "十" in raw else raw.translate(_DIGITS)
        if value is None:
            return match[0]
        components.append(value)
    return prefix + ".".join(components)


_PLACES = {"千": 1000, "百": 100, "十": 10}
_CHARS = "零〇一二两三四五六七八九十百千万亿点"
# 先取完整数字串，再校验语法，避免只改写“三四分钟”的后半截。
_CANDIDATE = re.compile(
    rf"(?<![{_CHARS}0-9A-Za-z_几])"
    rf"(?:百分之(?P<percent>[{_CHARS}]+)(?![{_CHARS}0-9%％])"
    rf"|(?P<number>[{_CHARS}]+)(?P<unit>"
    r"[ \t]*(?:[KMGTP]i?B|B(?!站|[/／])|[kMG]?Hz|ms|fps|[Gg]|[Ww])(?![A-Za-z0-9_])"
    r"|毫秒|秒钟?|分钟|个?小时|个月|年(?!级)|月|日|天(?!下)|帧|像素|瓦(?!片)|兆赫|赫兹"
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


def _gpu_memory(match: re.Match[str]) -> str:
    # 仅在显卡型号和显存单位同时出现时拆开连读的两组数。
    capacity = _integer(match[3])
    if not capacity:
        return match[0]
    return match[1] + match[2].translate(_DIGITS) + "，" + capacity + match[4]


def _normalize_chunk(text: str) -> str:
    text = _GPU_MEMORY.sub(_gpu_memory, text)
    text = _SIZE.sub(lambda m: _decimal(m[1]) + m[2], text)
    text = _VERSION.sub(_version, text)
    text = _MODEL_PAIR.sub(lambda m: m[1] + _decimal(m[2]) + m[3] + _decimal(m[4]), text)
    return _CANDIDATE.sub(_replace, _SERIAL.sub(_serial, text))


def normalize_numbers(text: str) -> str:
    parts = QUOTES.split(text)
    for i in range(0, len(parts), 2):
        parts[i] = _normalize_chunk(parts[i])
    return "".join(parts)
