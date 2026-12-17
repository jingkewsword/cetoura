"""Offline candidate from e62f019. No application code imports this module."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from pypinyin import Style, lazy_pinyin

from app.lexicon import CJK_RE, Lexicon as Baseline, _replace_ascii


@dataclass
class Lexicon(Baseline):
    _term_pinyin: dict[str, tuple[str, ...]] = field(default_factory=dict, init=False, repr=False)

    def apply(self, text: str, homophones: bool = False) -> str:
        if not text or not self.entries:
            return text
        out = text
        # 1) 优先匹配较长的显式替换规则
        mappings = sorted((e for e in self.entries if e.is_mapping),
                          key=lambda e: len(e.wrong), reverse=True)
        for e in mappings:
            out = out.replace(e.wrong, e.term)
        # 2) 自定义读音先于普通同音。输入片段仅在本次 apply 内复用。
        sentence = _Sentence(out)
        for e in self.entries:
            if e.reading and not e.is_mapping:
                target = tuple(e.reading.replace(",", " ").split())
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


# IGNORECASE 匹配 ASCII 时还接受这四个字符。过滤键必须覆盖它们，
# 同时避免 İ.lower() 生成两个码点，导致后面的字母无法匹配。
_SPECIAL = str.maketrans({"İ": "i", "ı": "i", "ſ": "s", "K": "k"})


def _fold_ascii(text: str) -> str:
    return text.translate(_SPECIAL).lower() if not text.isascii() else text.lower()


def _pinyin(s: str) -> tuple[str, ...]:
    return tuple(lazy_pinyin(s, style=Style.NORMAL, errors="default"))


class _Sentence:
    def __init__(self, text: str):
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
                reading = self._pieces[piece] = _pinyin(piece)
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
