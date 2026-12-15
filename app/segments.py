"""按采样时钟分段。每个采样只进一次定稿，暂停处只决定边界，不删音频。"""
from __future__ import annotations

import logging
import queue
import threading
import time

import numpy as np

from .audio import SAMPLE_RATE
from .postprocess import has_content

log = logging.getLogger("cetoura")

# 在 8–11 秒间找持续 192 ms 的低能量区。再多留 1.2 秒，避免刚切完就松键。
FRAME = 256
LOW = 500
HIGH = 687
WINDOW = 12
READY = int(12.2 * SAMPLE_RATE)


def split_at(samples: np.ndarray) -> int:
    window = samples[LOW * FRAME:HIGH * FRAME].reshape(-1, FRAME)
    rms = np.sqrt(np.mean(window * window, axis=1))
    scores = np.convolve(rms, np.ones(WINDOW), mode="valid")
    return (LOW + int(scores.argmin()) + WINDOW // 2) * FRAME


def chunks(samples: np.ndarray):
    while samples.size >= READY:
        cut = split_at(samples)
        yield samples[:cut]
        samples = samples[cut:]
    if samples.size:
        yield samples


class LiveTranscript:
    """每次录音独占一个有序队列。采集回调不做推理，也不等上一段完成。"""

    def __init__(self, decode, preview=None, on_preview=None):
        self.decode = decode
        self._frames = queue.SimpleQueue()
        self._cancelled = threading.Event()
        self._preview_frames = None
        self._parts = []
        self._error = None
        self._thread = None
        if decode is not None:
            self._thread = threading.Thread(target=self._run, name="dictation-final", daemon=True)
            self._thread.start()
        if preview is not None:
            self._preview_frames = queue.SimpleQueue()
            threading.Thread(target=self._preview, args=(preview, on_preview),
                             name="dictation-preview", daemon=True).start()

    def feed(self, frame):
        if self._thread is not None:
            self._frames.put(frame)
        if self._preview_frames is not None:
            self._preview_frames.put(frame)

    def _preview(self, preview, on_preview):
        previous = ""
        try:
            while not self._cancelled.is_set():
                block = self._preview_frames.get()
                if block is None:
                    return
                text = preview(block)
                if text and text != previous:
                    previous = text
                    on_preview(text)
        except Exception:
            log.exception("流式预览中断，本次录音仍将完整定稿")

    def _submit(self, samples):
        t = time.perf_counter()
        result = self.decode(samples)
        if has_content(result):
            self._parts.append(result)
        log.info("分段 %d，音频 %.2fs，解码 %.2fs", len(self._parts),
                 len(samples) / SAMPLE_RATE, time.perf_counter() - t)

    def _run(self):
        pending = []
        size = 0
        try:
            while not self._cancelled.is_set():
                frame = self._frames.get()
                if frame is None:
                    if pending and not self._cancelled.is_set():
                        self._submit(np.concatenate(pending))
                    return
                pending.append(frame)
                size += frame.size
                if size >= READY:
                    samples = np.concatenate(pending)
                    while samples.size >= READY and not self._cancelled.is_set():
                        cut = split_at(samples)
                        self._submit(samples[:cut])
                        samples = samples[cut:]
                    pending = [samples]
                    size = samples.size
        except Exception as exc:
            self._error = exc

    def _end(self):
        self._frames.put(None)
        if self._preview_frames is not None:
            self._preview_frames.put(None)

    def cancel(self):
        self._cancelled.set()
        self._end()

    @property
    def parts(self) -> tuple[str, ...]:
        """定稿完成后提供各段原文，供文字整理核对拼接位置。"""
        return tuple(self._parts)

    def finish(self) -> str:
        self._end()
        if self._thread is not None:
            self._thread.join()
        if self._error:
            raise self._error
        return " ".join(self._parts) if not self._cancelled.is_set() else ""
