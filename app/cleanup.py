"""上屏前清理。手动整理有独立的开关和档位。"""
from difflib import SequenceMatcher
import re

from .pauses import clean_pauses, clean_repeats

MODES = ("off", "local", "api")


def options(profile):
    pauses = bool(profile.get("clean_pauses"))
    repeats = bool(profile.get("clean_repeats"))
    local = pauses or repeats
    return dict(cleanup="local" if local else "api" if profile.get("polish") else "off",
                pauses=pauses if local else profile.get("prefer_pauses", True),
                repeats=repeats if local else profile.get("prefer_repeats", False))


def select(profile, cleanup, pauses, repeats):
    if cleanup not in MODES:
        raise ValueError("请选择上屏前的处理方式。")
    profile.update(clean_pauses=cleanup == "local" and pauses,
                   clean_repeats=cleanup == "local" and repeats,
                   prefer_pauses=pauses, prefer_repeats=repeats,
                   polish=cleanup == "api")


def local_edit(text, profile):
    if profile.get("clean_pauses"):
        return clean_pauses(text, repeats=bool(profile.get("clean_repeats")))
    return clean_repeats(text) if profile.get("clean_repeats") else text


def trim_ending(text):
    """只去掉整段末尾的单个中文句号，保留英文缩写、引文和省略号。"""
    return text[:-1].rstrip() if text.endswith("。") and not text.endswith("。。") else text


def checked_edit(source, proposal):
    """接口只能删停顿、填充音和已知重复。其余改动一律丢弃。"""
    if not proposal or len(proposal) >= len(source) or len(source) > 4096:
        return source
    # 引文、代码和独立答复逐字保留。先分离引文，再校验相邻文本。
    quotes = re.compile(r'(“[^”]*”|‘[^’]*’|"[^"]*"|「[^」]*」|『[^』]*』|`[^`]*`)')
    before, after = quotes.split(source), quotes.split(proposal)
    if before[1::2] != after[1::2]:
        return source
    for raw, edited in zip(before[::2], after[::2]):
        if raw == edited:
            continue
        # 合法的重复由本机规则确认，其余只允许删除，不允许新增、换词、换序。
        raw = clean_repeats(raw)
        for op, start, end, _, _ in SequenceMatcher(None, raw, edited, autojunk=False).get_opcodes():
            if op == "equal":
                continue
            gap = raw[start:end]
            if op != "delete" or not re.fullmatch(r"[，。嗯呃啊 \t]+", gap):
                return source
            if end == len(raw) or not raw[end].isalnum():
                return source
            if any(ch in gap for ch in "嗯啊呃"):
                if not start or raw[start-1] in "。！？!?\n" or "。" in gap:
                    return source
                if not (gap.endswith(("，", " ", "\t")) and
                        (gap.startswith("，") or raw[start-1] == "，")):
                    return source
            if "啊" in gap and not (start and raw[:start].endswith(("把", "需要", "改成", "换成"))):
                return source
            if "。" in gap and (not start or raw[start-1] in "吧呢吗呀啊了哦哈么嘛呗啦哇诶哟"):
                return source
    return proposal
