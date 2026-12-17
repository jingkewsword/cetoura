"""Offline sentence-boundary replay. All inputs are synthetic, including the audio."""
from __future__ import annotations

import json
import queue
import threading
from dataclasses import dataclass
from unittest.mock import MagicMock

import numpy as np

from app import realtime_asr, segments
from app.main import Controller


@dataclass(frozen=True)
class Case:
    name: str
    parts: tuple[str, ...]
    reference: str


# The reference describes the intended reading of each invented example.
# Do not derive it from the implementation or assume the sentence break is wrong.
CASES = (
    Case("period", ("先把。", "这张图放大。"), "先把这张图放大。"),
    Case("period-miss", ("把画布调整到。", "两倍大小。"), "把画布调整到两倍大小。"),
    Case("period-keep", ("图已经画好了。", "下一张用蓝色。"), "图已经画好了。下一张用蓝色。"),
    Case("question", ("选哪个？", "模型来画图？"), "选哪个模型来画图？"),
    Case("question-ascii", ("能不能?", "先把图放大？"), "能不能先把图放大？"),
    Case("within-part", ("选哪个？模型来画图？",), "选哪个模型来画图？"),
    Case("question-keep", ("你选哪个？", "模型来决定吗？"), "你选哪个？模型来决定吗？"),
    Case("two-questions", ("选哪个？", "模型都装好了吗？"), "选哪个？模型都装好了吗？"),
    Case("answer", ("能不能？", "好的。"), "能不能？好的。"),
    Case("quote", ("她说“选哪个？", "模型都装好了吗？”"), "她说“选哪个？模型都装好了吗？”"),
    Case("code", ("保留`x?y:z`和“版本一点二”。",), "保留`x?y:z`和“版本一点二”。"),
    Case("numbers", ("版本升级到一点二点五。", "等三秒。"), "版本升级到1.2.5。等3秒。"),
    Case("decimal", ("延迟为12.2ms。", "真的？"), "延迟为12.2ms。真的？"),
    Case("english", ("用 Python", "API 处理数据。"), "用 Python API 处理数据。"),
    Case("restart", ("我，我想先看结果。",), "我想先看结果。"),
    Case("emphasis", ("慢慢看，想想再说。",), "慢慢看，想想再说。"),
)


def signal(size):
    """A unique low-energy window at frames [560, 572), away from both edges."""
    samples = np.full(size, 0.25, dtype=np.float32)
    samples[560 * segments.FRAME:572 * segments.FRAME] = 0
    return samples


def stream_text(events):
    """Exercise the real receiver with in-memory events, bypassing connection setup."""
    session = realtime_asr.RealtimeSession.__new__(realtime_asr.RealtimeSession)
    session._frames = queue.Queue()
    session._frames.put(None)
    session._done = threading.Event()
    session._cancelled = threading.Event()
    session._on_preview = None
    session._probe = False
    session._timing = session._stats = None
    ws = MagicMock()
    messages = iter([("task-started", {})] + [
        ("result-generated", {"output": {"sentence": {
            "sentence_id": index, "text": text, "sentence_end": final,
        }}})
        for index, text, final in events
    ] + [("task-finished", {})])

    def receive(timeout):
        event, payload = next(messages)
        task = json.loads(ws.send.call_args_list[0].args[0])["header"]["task_id"]
        return json.dumps({"header": {"event": event, "task_id": task}, "payload": payload})

    ws.recv.side_effect = receive
    # The original receiver stores its result. The timing variant returns it.
    result = session._stream(ws, {"kind": "funasr"})
    return session._text if result is None else result


def replay(case, route, *, repeats=True, mode="local"):
    """Return the normalized original and final text from the real worker, before delivery."""
    if route not in ("local", "no-context", "stream"):
        raise ValueError(route)
    online = route == "stream"
    profile = dict(id="synthetic", kind="funasr" if online else "local",
                   edit_mode=mode, clean_pauses=True, clean_repeats=repeats,
                   context=route != "no-context", normalize_numbers=True,
                   normalize_cjk_spaces=True, trim_period=False)
    controller = Controller.__new__(Controller)
    controller.cfg = dict(asr_active=profile["id"], asr_profiles=[profile], debug_capture=False)
    controller.session, controller.state = 1, "decoding"
    controller.lexicon = None
    controller._stats = None
    posted = []
    controller.post = lambda event, data: posted.append((event, data))
    if online:
        final = stream_text([(i, text, True) for i, text in enumerate(case.parts)])
        live = MagicMock()
        live.finish.return_value = final
        samples = np.empty(0, dtype=np.float32)
    else:
        if len(case.parts) not in (1, 2):
            raise ValueError("local replay expects one or two parts")
        samples = signal(segments.READY if len(case.parts) == 2 else segments.READY - 1)
        parts = iter(case.parts)
        live = segments.LiveTranscript(lambda _: next(parts))
        live.feed(samples)
    controller._decode_worker(samples, live, 1)
    if len(posted) != 1 or posted[0][0] != "final":
        raise RuntimeError(posted)
    if not online and live.parts != case.parts:
        raise AssertionError((case.name, live.parts))
    return posted[0][1][1]


def main():
    for route in ("local", "no-context", "stream"):
        misses = []
        for case in CASES:
            original, result = replay(case, route)
            if result != case.reference:
                misses.append(case.name)
            print(json.dumps(dict(route=route, case=case.name, parts=case.parts,
                                  original=original, result=result, reference=case.reference),
                             ensure_ascii=False))
        print(route, len(CASES), "cases, mismatches:", ", ".join(misses) or "none")


if __name__ == "__main__":
    main()
