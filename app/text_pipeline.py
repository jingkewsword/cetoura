"""无服务、界面和存储依赖的识别稿处理，保留整理前文本。"""
from typing import NamedTuple

from . import cleanup, postprocess
from .pauses import join_segments


class Prepared(NamedTuple):
    original: str
    text: str
    mode: str
    trim: bool


def prepare_text(raw, cfg, profile, lexicon, parts=()):
    mode = cleanup.mode_for(profile)
    fmt = dict(cfg, **{k: profile[k] for k in cleanup.FORMAT_KEYS if k in profile})
    untouched = mode in ("raw", "preview") or (
        mode == "api" and profile.get("smart", {}).get("task") == "format")
    original = raw if untouched else postprocess.normalize(raw, fmt, lexicon)
    if not postprocess.has_content(original):
        original = ""
    text = original
    if text and mode == "local":
        if (profile.get("clean_pauses") and profile.get("context", True)
                and len(parts) > 1 and " ".join(parts) == raw):
            joined = join_segments(parts)
            if joined != raw:
                text = postprocess.normalize(joined, fmt, lexicon)
        text = cleanup.local_edit(text, profile)
    return Prepared(original, text, mode, not untouched and fmt.get("trim_period", False))
