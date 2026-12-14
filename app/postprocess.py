# -*- coding: utf-8 -*-
"""后处理：中文空格规整 + 词库（显式替换 / 同音 / 自定义读音）。"""

from __future__ import annotations

import re

from .lexicon import Lexicon
from .numerals import normalize_numbers

CJK = r"\u4e00-\u9fff\u3000-\u303f\uff00-\uffef"
_WORDY = re.compile(r"[\w\u4e00-\u9fff]")


def load_lexicon(path) -> Lexicon:
    return Lexicon.load(path)


def has_content(text: str) -> bool:
    """过滤静音时可能产生的纯标点或空白结果。"""
    return bool(_WORDY.search(text or ""))


def normalize(text: str, cfg: dict, lexicon: Lexicon | None = None) -> str:
    text = (text or "").strip()
    if cfg.get("normalize_cjk_spaces", True):
        text = re.sub(rf"(?<=[{CJK}])\s+(?=[{CJK}])", "", text)
        text = re.sub(rf"\s+(?=[，。！？；：、）】》」』])", "", text)
        text = re.sub(rf"(?<=[（【《「『])\s+", "", text)
        text = re.sub(r"[ \t]{2,}", " ", text)
    if cfg.get("normalize_numbers", False):
        text = normalize_numbers(text)
    if lexicon is not None and cfg.get("apply_dict", True):
        text = lexicon.apply(text, homophones=bool(cfg.get("homophones", False)))
    return text
