"""上屏前清理。手动整理有独立的开关和档位。"""
from difflib import SequenceMatcher
import re

from .pauses import can_remove_period, clean_pauses, clean_repeats
from .text_spans import QUOTES

MODES = ("off", "raw", "local", "preview", "api")
FORMAT_KEYS = ("normalize_numbers", "normalize_cjk_spaces", "trim_period")
SMART_TASKS = ("polish", "format", "strict", "points")
SMART_DEFAULTS = dict(task="polish", voice=True, fillers=True, corrections=False, protect=True, custom="")
MODEL_FIELDS = ("llm_model", "llm_local_model", "llm_qwen_model")


def activate_profile(cfg):
    """旧配置沿用原顶层值。新方案的运行参数也提供给只读顶层配置的引擎。"""
    active = next((p for p in cfg.get("asr_profiles", []) if p.get("id") == cfg.get("asr_active")), {})
    result = dict(cfg)
    for field in (*MODEL_FIELDS, "qwen_hotwords", *FORMAT_KEYS):
        if field in active:
            result[field] = active[field]
    if "provider" in active:
        # 切换时不能把手写的地址或密钥引用带到另一个服务。
        from .llm import select_provider
        select_provider(result, active["provider"])
    return result


def smart_options(value):
    if not isinstance(value, dict):
        raise ValueError("请重新选择智能整理预设。")
    result = {k: value.get(k, v) for k, v in SMART_DEFAULTS.items()}
    if (any(type(result[k]) is not type(v) for k, v in SMART_DEFAULTS.items())
            or result["task"] not in SMART_TASKS or len(result["custom"]) > 800 or "\0" in result["custom"]):
        raise ValueError("请检查智能整理任务和附加要求（最多 800 字）。")
    return result


def mode_for(profile):
    if "edit_mode" in profile:
        return profile["edit_mode"]
    if profile.get("clean_pauses") or profile.get("clean_repeats"):
        return "local"
    return "api" if profile.get("polish") else "off"


def options(profile, cfg=None):
    pauses = bool(profile.get("clean_pauses"))
    repeats = bool(profile.get("clean_repeats"))
    local = pauses or repeats
    return dict(cleanup=mode_for(profile),
                context=profile.get("context", True),
                smart=smart_options(profile.get("smart", {})),
                **{k: profile.get(k, (cfg or {}).get(k, k == "normalize_cjk_spaces")) for k in FORMAT_KEYS},
                pauses=pauses if local else profile.get("prefer_pauses", True),
                repeats=repeats if local else profile.get("prefer_repeats", False))


def select(profile, cleanup, pauses, repeats):
    if cleanup not in MODES:
        raise ValueError("请选择上屏前的处理方式。")
    profile.update(edit_mode=cleanup, clean_pauses=cleanup == "local" and pauses,
                   clean_repeats=cleanup == "local" and repeats,
                   prefer_pauses=pauses, prefer_repeats=repeats,
                   polish=cleanup == "api")


def local_edit(text, profile):
    """每次只传一段原话。说话人、时间轴和段落元数据由调用方保留。"""
    if profile.get("clean_pauses"):
        return clean_pauses(text, repeats=bool(profile.get("clean_repeats")))
    return clean_repeats(text) if profile.get("clean_repeats") else text


def before_model(text, profile):
    smart = profile.get("smart", {})
    if smart.get("task") == "format" or not smart.get("fillers", True):
        return text
    return local_edit(text, dict(clean_pauses=profile.get("prefer_pauses", False),
                                 clean_repeats=profile.get("prefer_repeats", False)))


def trim_ending(text):
    """只去掉整段末尾的单个中文句号，保留英文缩写、引文和省略号。"""
    return text[:-1].rstrip() if text.endswith("。") and not text.endswith("。。") else text


def checked_edit(source, proposal):
    """接口只能删停顿、填充音和已知重复。其余改动一律丢弃。"""
    if not proposal or len(proposal) >= len(source) or len(source) > 4096:
        return source
    # Deleting a delimiter can merge identifiers or reverse a short reply.
    tokens = r"[A-Za-z0-9]+(?:[._+-][A-Za-z0-9]+)*"
    if re.findall(tokens, source) != re.findall(tokens, proposal):
        return source
    # 引文、代码和独立答复逐字保留。先分离引文，再校验相邻文本。
    before, after = QUOTES.split(source), QUOTES.split(proposal)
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
            if raw[:start].endswith(("不", "别", "没", "不要", "不能", "不用")):
                return source
            if "。" in gap and not can_remove_period(raw, start, end):
                return source
    return proposal
