# -*- coding: utf-8 -*-
"""sherpa-onnx 推理封装（SenseVoiceSmall）。"""

from __future__ import annotations

import threading
from pathlib import Path

import numpy as np

SAMPLE_RATE = 16000


class ModelMissing(RuntimeError):
    pass


class AsrEngine:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self._rec = None
        self._vad = None
        self._lock = threading.Lock()

    # -- 生命周期 ------------------------------------------------------
    @property
    def loaded(self) -> bool:
        return self._rec is not None

    def close(self) -> None:
        with self._lock:
            self._rec = None
            self._vad = None

    def load(self) -> None:
        import sherpa_onnx

        if self._rec is not None:
            return
        model_dir = Path(self.cfg["model_dir"])
        model = model_dir / self.cfg.get("model_file", "model.int8.onnx")
        tokens = model_dir / self.cfg.get("tokens_file", "tokens.txt")
        if not model.exists() or not tokens.exists():
            raise ModelMissing(
                f"模型文件缺失：{model}\n请在「设置 → 下载模型」里下载，或把 DSH 已下载的模型目录指过来。"
            )
        engine = self.cfg.get("engine", "sensevoice")
        common = dict(
            num_threads=int(self.cfg.get("num_threads", 2)),
            provider="cpu",
            debug=False,
        )
        with self._lock:
            if engine == "paraformer":
                self._rec = sherpa_onnx.OfflineRecognizer.from_paraformer(
                    paraformer=str(model), tokens=str(tokens), **common
                )
            else:
                self._rec = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                    model=str(model),
                    tokens=str(tokens),
                    language=str(self.cfg.get("language", "auto")),
                    use_itn=bool(self.cfg.get("use_itn", True)),
                    **common,
                )
            self._vad = None

    # -- 推理 ----------------------------------------------------------
    def _ensure_vad(self):
        import sherpa_onnx

        if self._vad is not None:
            return self._vad
        path = Path(self.cfg.get("vad_model") or "")
        if not path.exists():
            self._vad = False
            return False
        config = sherpa_onnx.VadModelConfig()
        config.silero_vad.model = str(path)
        config.silero_vad.threshold = 0.5
        config.silero_vad.min_silence_duration = 0.5
        config.silero_vad.min_speech_duration = 0.25
        config.silero_vad.max_speech_duration = float(self.cfg.get("segment_seconds", 30))
        config.silero_vad.window_size = 512
        config.sample_rate = SAMPLE_RATE
        config.num_threads = 1
        config.provider = "cpu"
        self._vad = sherpa_onnx.VoiceActivityDetector(config, buffer_size_in_seconds=120)
        return self._vad

    def _decode_once(self, samples: np.ndarray) -> str:
        stream = self._rec.create_stream()
        stream.accept_waveform(SAMPLE_RATE, samples)
        self._rec.decode_stream(stream)
        return (stream.result.text or "").strip()

    def decode(self, samples: np.ndarray) -> str:
        """整段识别；超过 segment_seconds 时用 VAD 切段。"""
        if samples.size == 0:
            return ""
        with self._lock:
            rec = self._rec
        if rec is None:
            raise RuntimeError("模型未加载")
        seg = float(self.cfg.get("segment_seconds", 30)) * SAMPLE_RATE
        if samples.size <= seg:
            with self._lock:
                return self._decode_once(samples)
        with self._lock:
            vad = self._ensure_vad()
            if not vad:
                texts = []
                for start in range(0, samples.size, int(seg)):
                    texts.append(self._decode_once(samples[start:start + int(seg)]))
                return " ".join(t for t in texts if t)
            vad.reset()
            texts = []
            step = 512
            for start in range(0, samples.size - step + 1, step):
                vad.accept_waveform(samples[start:start + step])
                while not vad.empty():
                    texts.append(self._decode_once(np.asarray(vad.front.samples, dtype=np.float32)))
                    vad.pop()
            vad.flush()
            while not vad.empty():
                texts.append(self._decode_once(np.asarray(vad.front.samples, dtype=np.float32)))
                vad.pop()
            return " ".join(t for t in texts if t)

    def decode_partial(self, samples: np.ndarray) -> str:
        """准实时：只解最近 partial_window 秒，控制 CPU 开销。"""
        if samples.size == 0:
            return ""
        window = float(self.cfg.get("partial_window", 12.0)) * SAMPLE_RATE
        chunk = samples[-int(window):] if samples.size > window else samples
        with self._lock:
            return self._decode_once(chunk)
