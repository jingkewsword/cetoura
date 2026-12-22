"""无服务、界面和存储依赖的识别稿处理，保留整理前文本。"""
import re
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
    segmented = len(parts) > 1 and " ".join(parts) == raw
    source = raw
    if segmented and not untouched and fmt.get("normalize_cjk_spaces", True):
        # Only remove separators injected by LiveTranscript, never quoted user spaces.
        source = parts[0]
        for left, right in zip(parts, parts[1:]):
            adjacent = re.fullmatch(f"[{postprocess.CJK}]{{2}}", left[-1:] + right[:1])
            source += ("" if adjacent else " ") + right
    original = raw if untouched else postprocess.normalize(source, fmt, lexicon)
    if not postprocess.has_content(original):
        original = ""
    text = original
    if text and mode == "local":
        if (profile.get("clean_pauses") and profile.get("context", True)
                and segmented):
            joined = join_segments(parts)
            if joined != raw:
                text = postprocess.normalize(joined, fmt, lexicon)
        text = cleanup.local_edit(text, profile)
    return Prepared(original, text, mode, not untouched and fmt.get("trim_period", False))
