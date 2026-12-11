# -*- coding: utf-8 -*-
"""麦克风采集：16 kHz 单声道 float32，回调线程里累积帧。"""

from __future__ import annotations

import threading
import time

import numpy as np

SAMPLE_RATE = 16000


class Recorder:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.frames: list[np.ndarray] = []
        self.stream = None
        self.recording = False
        self.started_at = 0.0
        self._lock = threading.Lock()

    def _callback(self, indata, _frames, _time, _status):  # noqa: ANN001
        with self._lock:
            if self.recording:
                self.frames.append(indata[:, 0].copy())

    def start(self) -> None:
        import sounddevice as sd

        if self.recording:
            return
        with self._lock:
            self.frames = []
        self.stream = sd.InputStream(
            samplerate=SAMPLE_RATE,
            channels=1,
            dtype="float32",
            blocksize=1024,
            device=self.cfg.get("device"),
            callback=self._callback,
        )
        self.stream.start()
        self.started_at = time.time()
        self.recording = True

    def stop(self) -> np.ndarray:
        if not self.recording:
            return np.zeros(0, dtype=np.float32)
        self.recording = False
        try:
            if self.stream is not None:
                self.stream.stop()
                self.stream.close()
        except Exception:
            pass
        self.stream = None
        with self._lock:
            frames, self.frames = self.frames, []
        if not frames:
            return np.zeros(0, dtype=np.float32)
        return np.concatenate(frames)

    def snapshot(self) -> np.ndarray:
        with self._lock:
            frames = list(self.frames)
        return np.concatenate(frames) if frames else np.zeros(0, dtype=np.float32)

    def seconds(self) -> float:
        return time.time() - self.started_at if self.recording else 0.0

    @staticmethod
    def rms(samples: np.ndarray) -> float:
        if samples.size == 0:
            return 0.0
        return float(np.sqrt(np.mean(np.square(samples))))
