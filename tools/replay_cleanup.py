"""Offline text-only A/B replay; no access to recordings, profiles or API clients."""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path

from app import cleanup, pauses, postprocess

FIXTURES = Path(__file__).with_name("boundary_pairs.jsonl")
PROFILE = dict(normalize_cjk_spaces=True, normalize_numbers=True,
               clean_pauses=True, clean_repeats=True)

# Only veto a proposed join. Do not infer that every second question mark
# starts a new sentence: “选哪个？模型来跑？” is frequently one question.
_STANDALONE = re.compile(r"^[^，,。！？!?；;\n]*(?:好吗|好么|了吗|着吗)[？?]")
_SECOND = re.compile(r"^(?:模型|引擎|工具|方法|接口|方案|语言|版本)(?:还[有在]|已经|也要|能不能|有点|有些)")


def candidate_join(parts):
    # Preserve segment positions, even when the same text occurs twice.
    kept = list(parts)
    for i, (before, after) in enumerate(zip(parts, parts[1:])):
        right = after.lstrip()
        if before.rstrip().endswith(("?", "？")) and (
                _STANDALONE.match(right) or _SECOND.match(right)):
            continue
        if pauses.join_segments((before, after)) != before + " " + after:
            kept[i] = before.rstrip()[:-1]
    return " ".join(kept)


def render(parts, *, trial=False):
    """Mirror the local worker's join → normalize → edit path, without a lexicon."""
    raw = " ".join(parts)
    if not postprocess.has_content(postprocess.normalize(raw, PROFILE)):
        return ""
    text = candidate_join(parts) if trial else pauses.join_segments(parts)
    if trial and ("\n" in text or "\r" in text):
        # Fail closed: normalizing before protecting lines can erase the break.
        # Don't edit either half of a quoted passage as standalone speech.
        if any("\n" in m[0] or "\r" in m[0] for m in cleanup.QUOTES.finditer(raw)):
            return cleanup.local_edit(postprocess.normalize(text, PROFILE), PROFILE)
        # Keep hard breaks and indentation; normalize only the line body.
        def clean_line(match):
            line = match[0]
            body = line.strip()
            if not body:
                return line
            start = len(line) - len(line.lstrip())
            cleaned = cleanup.local_edit(postprocess.normalize(body, PROFILE), PROFILE)
            return line[:start] + cleaned + line[start + len(body):]

        return re.sub(r"[^\r\n]+", clean_line, text)
    return cleanup.local_edit(postprocess.normalize(text, PROFILE), PROFILE)


def cases(path):
    with path.open(encoding="utf-8-sig") as file:
        for number, line in enumerate(file, 1):
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
                parts, ref = obj["parts"], obj["reference"]
                if (not isinstance(parts, list) or not parts
                        or not all(isinstance(p, str) and p.strip() for p in parts)
                        or (ref is not None and not isinstance(ref, str))):
                    raise ValueError
            except (TypeError, KeyError, ValueError):
                raise ValueError(f"Invalid parts/reference at line {number}") from None
            if ref is None:
                raise ValueError(f"Human reference required at line {number}")
            yield number, tuple(parts), ref


def report(path, *, show_text=False):
    counts = Counter()
    for line, parts, ref in cases(path):
        base, trial = render(parts), render(parts, trial=True)
        if base == trial == ref:
            counts["both_correct"] += 1
            continue
        status = ("regressed" if base == ref else "fixed" if trial == ref
                  else "both_wrong" if base == trial else "changed_wrong")
        counts[status] += 1
        row = dict(line=line, status=status)
        if show_text:
            row.update(parts=parts, baseline=base, candidate=trial, reference=ref)
        print(json.dumps(row, ensure_ascii=False))
    if not counts:
        raise ValueError("Empty replay file")
    print(json.dumps(dict(total=sum(counts.values()), counts=counts)))
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", nargs="?", type=Path, default=FIXTURES)
    parser.add_argument("--show-text", action="store_true", help="Print transcript differences")
    args = parser.parse_args()
    try:
        report(args.path, show_text=args.show_text)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
