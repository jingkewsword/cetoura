# -*- coding: utf-8 -*-
"""麦克风采集：16 kHz 单声道 float32，回调线程里累积帧。"""

from __future__ import annotations

import threading
import time

import numpy as np

from . import native
from .capture import BLOCK, RATE, CaptureError, Take

SAMPLE_RATE = RATE


class Recorder:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.frames: list[np.ndarray] = []
        self.stream = None
        self.recording = False
        self.started_at = 0.0
        self._lock = threading.Lock()
        self._on_frame = None
        self._take = None
        self.signal = None

    def _callback(self, indata, _frames, _time, _status):  # noqa: ANN001
        with self._lock:
            if self.recording:
                frame = indata[:, 0].copy()
                self.frames.append(frame)
                if self._on_frame is not None:
                    self._on_frame(frame)

    def start(self, on_frame=None) -> None:
        import sounddevice as sd

        if self.recording:
            return
        with self._lock:
            self.frames = []
        self.signal = None
        if native.lib and hasattr(sd, "_StreamBase"):
            take = Take(native.lib, sd, self.cfg.get("device"), self.cfg.get("max_seconds", 5), on_frame)
            self.started_at = time.monotonic()
            try:
                take.start()
            except Exception:
                take.stop(discard=True)
                raise
            self._take = take
            self.stream = take.stream
            self.recording = True
            return
        self.stream = sd.InputStream(
            samplerate=SAMPLE_RATE,
            channels=1,
            dtype="float32",
            blocksize=BLOCK,
            device=self.cfg.get("device"),
            callback=self._callback,
        )
        with self._lock:
            self._on_frame = on_frame
            self.started_at = time.monotonic()
            self.recording = True
        try:
            self.stream.start()
        except Exception:
            self.recording = False
            self._on_frame = None
            self.stream.close()
            self.stream = None
            raise

    def failed(self):
        with self._lock:
            return self._take is not None and bool(self._take.check_active())

    def level(self):
        with self._lock:
            if self._take is not None:
                return self._take.lib.capture_level(self._take.ptr)
        return self.rms(self.snapshot(4800))

    def stop(self, *, discard=False) -> np.ndarray:
        if not self.recording:
            return np.zeros(0, dtype=np.float32)
        # 先让设备交付正在处理的块。没有额外的松键后录音计时器。
        stream, self.stream = self.stream, None
        with self._lock:
            take, self._take = self._take, None
        if take is not None:
            self.recording = False
            samples, self.signal = take.stop(discard)
            return samples
        if discard:
            with self._lock:
                self._on_frame = None
        try:
            if stream is not None:
                try:
                    stream.stop()
                finally:
                    stream.close()
        except Exception:
            import logging
            logging.getLogger("cetoura").exception("关闭录音设备失败，保留已收到的音频")
        with self._lock:
            self.recording = False
            self._on_frame = None
            frames, self.frames = self.frames, []
        if not frames:
            return np.zeros(0, dtype=np.float32)
        return np.concatenate(frames)

    def snapshot(self, limit: int) -> np.ndarray:
        """只复制实时音量或预览所需的尾部，完整录音留待停止时拼接。"""
        with self._lock:
            if self._take is not None:
                return self._take.snapshot(limit)
            frames = []
            size = 0
            for frame in reversed(self.frames):
                frames.append(frame)
                size += frame.size
                if size >= limit:
                    break
        return np.concatenate(frames[::-1])[-limit:] if frames else np.zeros(0, dtype=np.float32)

    def seconds(self) -> float:
        return time.monotonic() - self.started_at if self.recording else 0.0

    @staticmethod
    def rms(samples: np.ndarray) -> float:
        if samples.size == 0:
            return 0.0
        return float(np.sqrt(np.mean(np.square(samples))))
