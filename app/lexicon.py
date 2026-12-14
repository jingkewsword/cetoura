# -*- coding: utf-8 -*-
"""词库：显式替换 + 中文同音匹配 + 自定义读音匹配。

dict.txt 每行支持三种写法：

    Acme                纯词条     → 统一英文大小写，普通中文同音匹配需单独启用
    迪艾斯艾区=>DSH       显式替换   → 识别结果里出现「迪艾斯艾区」就换成 DSH
    Luna|lu na           词条|读音   → 识别出读音为 "lu na" 的汉字串（露娜/卢娜/露那…）
                                    就换成 Luna。这就是给「不按常规读音的英文 ID / 昵称」用的。

用户开启同音纠错后，中文词条（长度 >= 2）才做同音匹配：识别结果的某个等长子串如果拼音（忽略声调）
和词条一致，就换成词条。这样「魔芋 / 魔宇 / 墨羽」都能收回到「魔芋」。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from pypinyin import Style, lazy_pinyin

CJK_RE = r"[\u4e00-\u9fff]"


@dataclass
class Entry:
    term: str
    reading: str = ""
    wrong: str = ""
    raw: str = ""

    @property
    def is_mapping(self) -> bool:
        return bool(self.wrong)


@dataclass
class Lexicon:
    entries: list[Entry] = field(default_factory=list)
    _pinyin_cache: dict[str, str] = field(default_factory=dict)

    # -- 解析 ----------------------------------------------------------
    @classmethod
    def load(cls, path: Path) -> "Lexicon":
        lex = cls()
        if not path.exists():
            return lex
        for raw in path.read_text(encoding="utf-8-sig").splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            lex.entries.append(_parse_line(line))
        lex.entries = [e for e in lex.entries if e.term]
        return lex

    # -- 对外 ----------------------------------------------------------
    @property
    def glossary(self) -> list[str]:
        return [e.term for e in self.entries]

    def apply(self, text: str, homophones: bool = False) -> str:
        if not text or not self.entries:
            return text
        out = text
        # 1) 优先匹配较长的显式替换规则
        mappings = sorted((e for e in self.entries if e.is_mapping),
                          key=lambda e: len(e.wrong), reverse=True)
        for e in mappings:
            out = out.replace(e.wrong, e.term)
        # 2) 自定义读音匹配（英文 ID / 昵称）：读音拼音 → 等长汉字串
        for e in self.entries:
            if e.reading and not e.is_mapping:
                out = self._match_reading(out, e)
        # 3) 中日文词条的同音匹配
        for e in self.entries:
            if not e.is_mapping and not e.reading and homophones and len(e.term) >= 2 and _is_chinese(e.term):
                out = self._match_homophone(out, e)
        # 4) 英文词条：大小写不敏感的整体替换
        for e in self.entries:
            if not e.is_mapping and not e.reading and e.term.isascii() and len(e.term) >= 2:
                out = _replace_ascii(out, e.term)
        return out

    # -- 内部 ----------------------------------------------------------
    def _pinyin(self, s: str) -> tuple[str, ...]:
        cached = self._pinyin_cache.get(s)
        if cached is not None:
            return tuple(cached.split("|"))
        py = tuple(lazy_pinyin(s, style=Style.NORMAL, errors="default"))
        self._pinyin_cache[s] = "|".join(py)
        return py

    def _match_reading(self, text: str, entry: Entry) -> str:
        target = tuple(part for part in entry.reading.replace(",", " ").split() if part)
        if not target:
            return text
        n = len(target)
        chars = list(text)
        i = 0
        while i + n <= len(chars):
            piece = "".join(chars[i:i + n])
            if _is_chinese(piece) and self._pinyin(piece) == target:
                chars[i:i + n] = list(entry.term)
                i += len(entry.term)
                continue
            i += 1
        return "".join(chars)

    def _match_homophone(self, text: str, entry: Entry) -> str:
        target = self._pinyin(entry.term)
        n = len(target)
        chars = list(text)
        i = 0
        while i + n <= len(chars):
            piece = "".join(chars[i:i + n])
            if _is_chinese(piece) and piece != entry.term and self._pinyin(piece) == target:
                chars[i:i + n] = list(entry.term)
                i += len(entry.term)
                continue
            i += 1
        return "".join(chars)


def _parse_line(line: str) -> Entry:
    if "=>" in line:
        wrong, term = (p.strip() for p in line.split("=>", 1))
        return Entry(term=term, wrong=wrong, raw=line)
    if "|" in line:
        term, reading = (p.strip() for p in line.split("|", 1))
        return Entry(term=term, reading=reading, raw=line)
    return Entry(term=line.strip(), raw=line)


def merge_entries(data: bytes) -> dict[tuple[str, str], dict[str, str]]:
    """按匹配条件分组，保留词条的原始写法。注释不在两份词库之间传递。"""
    groups = {}
    for raw in data.decode("utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        entry = _parse_line(line)
        if not entry.term or ("=>" in line and not entry.wrong) or ("|" in line and not entry.reading):
            continue
        if entry.wrong:
            key = ("mapping", entry.wrong)
        elif entry.reading:
            key = ("reading", " ".join(entry.reading.replace(",", " ").split()))
        else:
            key = ("term", entry.term.casefold())
        groups.setdefault(key, {}).setdefault(entry.term, line)
    return groups


def _is_chinese(s: str) -> bool:
    import re

    return bool(re.fullmatch(CJK_RE + "+", s))


def _replace_ascii(text: str, term: str) -> str:
    """大小写不敏感替换英文词条（按词边界，避免误伤更长单词）。"""
    import re

    pattern = re.compile(rf"(?<![A-Za-z0-9]){re.escape(term)}(?![A-Za-z0-9])", re.IGNORECASE)
    return pattern.sub(lambda _: term, text)
