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

import re
from functools import lru_cache
from dataclasses import dataclass, field
from pathlib import Path

from pypinyin import Style, lazy_pinyin
from pypinyin.contrib.tone_convert import to_normal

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
    _term_pinyin: dict[str, tuple[str, ...]] = field(default_factory=dict, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        # 仅在本词库实例内复用常见短片段，重载词库时一起丢弃。
        self._short_pinyin = lru_cache(maxsize=512)(_pinyin)
        self._reading = lru_cache(maxsize=512)(_reading)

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
        # 2) 自定义读音先于普通同音。窗口位置只在本次 apply 内复用。
        sentence = _Sentence(out, self._short_pinyin)
        for e in self.entries:
            if e.reading and not e.is_mapping:
                target = self._reading(e.reading)
                if target:
                    sentence.replace(target, e.term, custom=True)
        if homophones:
            for e in self.entries:
                if not e.is_mapping and not e.reading and len(e.term) >= 2 and _is_chinese(e.term):
                    if e.term not in self._term_pinyin:
                        self._term_pinyin[e.term] = _pinyin(e.term)
                    sentence.replace(self._term_pinyin[e.term], e.term, custom=False)

        # 3) 英文替换只统一大小写。先筛掉不存在的字面串，再由原正则判断边界。
        out = sentence.text
        folded = None
        for e in self.entries:
            if not e.is_mapping and not e.reading and e.term.isascii() and len(e.term) >= 2:
                if folded is None:
                    folded = _fold_ascii(out)
                if e.term.lower() in folded:
                    out = _replace_ascii(out, e.term)
        return out


def _reading(value):
    # pypinyin NORMAL returns lower-case syllables without tone, ü encoded as v.
    return tuple(to_normal(x.casefold()) for x in re.split(r"[,，\s]+", value.strip()) if x)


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
            key = ("reading", " ".join(_reading(entry.reading)))
        else:
            key = ("term", entry.term.casefold())
        groups.setdefault(key, {}).setdefault(entry.term, line)
    return groups


# IGNORECASE 匹配 ASCII 时还接受这四个字符。过滤键必须覆盖它们，
# 同时避免 İ.lower() 生成两个码点，导致后面的字母无法匹配。
_SPECIAL = str.maketrans({"İ": "i", "ı": "i", "ſ": "s", "K": "k"})


def _fold_ascii(text: str) -> str:
    return text.translate(_SPECIAL).lower() if not text.isascii() else text.lower()


def _pinyin(s: str) -> tuple[str, ...]:
    return tuple(lazy_pinyin(s, style=Style.NORMAL, errors="default"))


class _Sentence:
    def __init__(self, text: str, short_pinyin):
        self._short_pinyin = short_pinyin
        self.text = text
        self._pieces: dict[str, tuple[str, ...]] = {}
        self._positions: dict[int, dict[tuple[str, ...], list[int]]] = {}

    def _index(self, n: int) -> dict[tuple[str, ...], list[int]]:
        # 按整个窗口取音，保留“银行”“行走”等词的上下文。
        positions = {}
        for i in range(len(self.text) - n + 1):
            piece = self.text[i:i + n]
            reading = self._pieces.get(piece)
            if reading is None:
                if not _is_chinese(piece):
                    continue
                if n <= 4 and len(self.text) <= 96:
                    reading = self._short_pinyin(piece)
                else:
                    reading = _pinyin(piece)
                if len(self._pieces) < 4096 and n <= 16:
                    self._pieces[piece] = reading
            positions.setdefault(reading, []).append(i)
        return positions

    def replace(self, target: tuple[str, ...], term: str, *, custom: bool) -> None:
        n = len(target)
        if not n or n > len(self.text):
            return
        if n not in self._positions:
            self._positions[n] = self._index(n)
        hits = self._positions[n].get(target)
        if not hits:
            return

        # 左起不重叠。普通同音遇到原词只前进一字，自定义读音仍消费整个窗口。
        chunks = []
        start = 0
        for i in hits:
            if i < start or (not custom and self.text[i:i + n] == term):
                continue
            chunks.extend((self.text[start:i], term))
            start = i + n
        if chunks:
            chunks.append(self.text[start:])
            changed = "".join(chunks)
            if changed != self.text:
                self.text = changed
                # 后续规则可能命中新生成的词。旧位置失效，片段自身的读音仍可用。
                self._positions.clear()


_CHINESE = re.compile(CJK_RE + "+")


def _is_chinese(s: str) -> bool:
    return bool(_CHINESE.fullmatch(s))


def _replace_ascii(text: str, term: str) -> str:
    """大小写不敏感替换英文词条（按词边界，避免误伤更长单词）。"""
    pattern = re.compile(rf"(?<![A-Za-z0-9]){re.escape(term)}(?![A-Za-z0-9])", re.IGNORECASE)
    return pattern.sub(lambda _: term, text)
