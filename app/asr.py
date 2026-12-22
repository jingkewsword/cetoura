# -*- coding: utf-8 -*-
"""快速预览和离线分段定稿。"""

from __future__ import annotations

import logging
import threading
from pathlib import Path

import numpy as np

from . import paths
from .model_storage import read_roots
from .gpu import BACKENDS, CudaWorker, FOLDERS, selection
from .segments import chunks
from .postprocess import has_content

SAMPLE_RATE = 16000


STREAM_FILES = ("tokens.txt", "encoder.int8.onnx", "decoder.onnx", "joiner.int8.onnx")


def streaming_ready(model_dir=None) -> bool:
    directory = Path(model_dir or paths.development_models() or paths.models_dir()) / "x-asr"
    return all((directory / name).is_file() for name in STREAM_FILES)


def qwen_dir(model_dir=None) -> Path:
    return Path(model_dir or paths.development_models() or paths.models_dir()) / "qwen3-asr"


def qwen_ready(model_dir=None) -> bool:
    directory = qwen_dir(model_dir)
    return all((directory / name).is_file() for name in (
        "conv_frontend.onnx", "encoder.int8.onnx", "decoder.int8.onnx",
        "tokenizer/vocab.json", "tokenizer/merges.txt", "tokenizer/tokenizer_config.json"))


class ModelMissing(RuntimeError):
    pass


class AsrEngine:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self._rec = None
        self._final = None
        self._online = None
        self.gpu = None
        self._standby = None
        self._retiring = None
        self.game_mode = False
        self._shutdown = False
        self.last_backend = None
        self._lock = threading.Lock()
        self._preview_lock = threading.Lock()
        self._ready = False

    # -- 生命周期 ------------------------------------------------------
    @property
    def loaded(self) -> bool:
        return self._ready

    def close(self) -> None:
        with self._lock, self._preview_lock:
            self.stop_gpu()
            self._ready = False
            self._rec = None
            self._final = None
            self._online = None

    def stop_gpu(self):
        # Only one child can exist. A parked child never participates in decoding.
        self._retiring = self.gpu or self._standby or self._retiring
        self.gpu = self._standby = None
        if self._retiring is not None:
            if not self._retiring.close():
                return False
            self._retiring = None
        return True

    def shutdown_gpu(self):
        # A queued tray action must not restart CUDA during application exit.
        with self._lock:
            self._shutdown = True
            self.stop_gpu()

    def set_game_mode(self, enabled):
        """Only suspend local CUDA. Keep CPU and preview models, and the saved choice."""
        with self._lock:
            self.game_mode = enabled
            if enabled:
                stopped = self.stop_gpu()
                if stopped and self.loaded:
                    self._select_gpu()
                return stopped, None
            if self.loaded:
                self._select_gpu()
            return self._retiring is None, self.gpu

    def switch_backend(self):
        """切换千问时保留已加载的 CPU 模型与流式预览。"""
        with self._lock:
            self._select_gpu()

    def _select_gpu(self):
        if self._shutdown:
            return
        backend = selection(self.cfg)
        parked = self._standby
        if self.game_mode:
            if backend not in FOLDERS or not self.cfg.get("cuda_standby", False):
                self.stop_gpu()
            elif parked is None or parked.backend != backend:
                if self.stop_gpu():
                    self._standby = CudaWorker(backend)
                    self._standby.model_dir = self.cfg.get("model_dir")
                    self._standby.model_inputs = read_roots(self.cfg)
                    self._standby.start(standby=True)
            return
        if parked is not None and parked.backend == backend and parked.resume():
            self.gpu, self._standby = parked, None
            return
        if self.gpu is not None and self.gpu.backend == backend:
            return
        if self.stop_gpu() and backend in FOLDERS:
            self.gpu = CudaWorker(backend)
            self.gpu.model_dir = self.cfg.get("model_dir")
            self.gpu.model_inputs = read_roots(self.cfg)
            self.gpu.start()

    @property
    def final_status(self):
        gpu = self.gpu
        cpu = BACKENDS["cpu" if self._final else "fast"]
        if self._retiring is not None:
            return "CUDA 进程尚未确认退出，暂用 " + cpu
        if not self.loaded:
            return "正在加载本地模型…" if self.cfg.get("preload_local", True) else "首次听写时加载本地模型"
        if self.game_mode and selection(self.cfg) in FOLDERS:
            parked = self._standby
            status = ""
            if parked is not None:
                status = {"standby": "轻量待机就绪 · ", "loading": "正在准备轻量待机 · "}.get(
                    parked.live_state, "轻量待机不可用 · ")
            return "游戏模式 · " + status + "暂用 " + cpu
        if gpu is None:
            return "当前定稿  " + cpu
        if gpu.ready:
            return "已就绪  " + BACKENDS[gpu.backend]
        if gpu.state in ("loading", "standby"):
            return "CUDA 正在预热，暂用 " + cpu
        return "CUDA 不可用，已回退到 " + cpu

    def load(self) -> None:
        if self.cfg.get("_model_blocked"):
            raise ModelMissing("尚未授权读取 DSH 模型。请在设置的高级选项授权，或另选目录。")
        import sherpa_onnx

        if self.loaded:
            return
        model_dir = Path(self.cfg["model_dir"])
        model = model_dir / self.cfg.get("model_file", "model.int8.onnx")
        tokens = model_dir / self.cfg.get("tokens_file", "tokens.txt")
        if not model.exists() or not tokens.exists():
            raise ModelMissing(
                f"模型文件缺失：{model}\n请在「设置 → 听写方案」中下载基础模型或选择已有目录。"
            )
        engine = self.cfg.get("engine", "sensevoice")
        common = dict(
            num_threads=int(self.cfg.get("num_threads", 2)),
            provider="cpu",
            debug=False,
        )
        with self._lock:
            if self.loaded:
                return
            if not self.game_mode:
                self._select_gpu()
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
            self._online = None
            if self.cfg.get("qwen_final"):
                try:
                    if not qwen_ready(model_dir):
                        raise ModelMissing("缺少 Qwen3-ASR 文件")
                    d = qwen_dir(model_dir)
                    self._final = sherpa_onnx.OfflineRecognizer.from_qwen3_asr(
                        conv_frontend=str(d / "conv_frontend.onnx"),
                        encoder=str(d / "encoder.int8.onnx"),
                        decoder=str(d / "decoder.int8.onnx"),
                        tokenizer=str(d / "tokenizer"),
                        hotwords=self.cfg.get("qwen_hotwords", ""),
                        max_total_len=1024, max_new_tokens=384, **common,
                    )
                except Exception:
                    logging.getLogger("cetoura").exception("Qwen3-ASR 加载失败，继续使用本地快速模型")
                    self._final = None

            if self.cfg.get("stream_preview") and self.cfg.get("partial_enabled", True):
                try:
                    if not streaming_ready(model_dir):
                        raise ModelMissing("缺少 X-ASR 文件")
                    folder = model_dir / "x-asr"
                    tokens, encoder, decoder, joiner = (str(folder / name) for name in STREAM_FILES)
                    self._online = sherpa_onnx.OnlineRecognizer.from_transducer(
                        tokens=tokens, encoder=encoder, decoder=decoder, joiner=joiner,
                        num_threads=min(2, common["num_threads"]), provider="cpu",
                    )
                except Exception:
                    logging.getLogger("cetoura").exception("流式预览不可用，改用快速模型")
            self._ready = True
            if self.game_mode:
                self._select_gpu()

    @property
    def streaming(self):
        return self._online is not None

    def new_preview(self):
        """每次按下都创建新流。释放时不追加静音，最终结果由离线模型独立生成。"""
        model = self._online
        if model is None:
            return None
        stream = model.create_stream()

        def accept(frame):
            with self._preview_lock:
                stream.accept_waveform(SAMPLE_RATE, frame)
                text = None
                while model.is_ready(stream):
                    model.decode_stream(stream)
                    text = model.get_result(stream)
                return text

        return accept

    # -- 推理 ----------------------------------------------------------
    def _decode_once(self, samples: np.ndarray, partial: bool = False) -> str:
        recognizer = self._rec if partial or self._final is None else self._final
        stream = recognizer.create_stream()
        stream.accept_waveform(SAMPLE_RATE, samples)
        recognizer.decode_stream(stream)
        return (stream.result.text or "").strip()

    def decode_segment(self, samples: np.ndarray, *, stats=None) -> str:
        """CUDA、CPU 千问、快速模型依次回退，每次都使用同一段原始音频。"""
        if not samples.size or np.max(np.abs(samples)) < 1e-5:
            return ""
        if not self.loaded:
            self.load()
        with self._lock:
            gpu = self.gpu
            if gpu is not None and gpu.ready:
                text = gpu.decode(samples)
                if text and has_content(text):
                    self.last_backend = gpu.backend
                    if stats:
                        stats.local(gpu.backend)
                    return text
            if self._final is not None:
                try:
                    text = self._decode_once(samples)
                    if has_content(text):
                        self.last_backend = "cpu"
                        if stats:
                            stats.local("cpu")
                        return text
                except Exception:
                    logging.getLogger("cetoura").exception("本段千问定稿失败，改用快速模型")
            self.last_backend = "fast"
            text = self._decode_once(samples, partial=True)
            if stats and has_content(text):
                stats.local("paraformer" if self.cfg.get("engine") == "paraformer" else "fast")
            return text if has_content(text) else ""

    def decode(self, samples: np.ndarray, *, stats=None) -> str:
        """文件输入与麦克风共用同一个切点规则，含末尾不足一帧的采样。"""
        return " ".join(filter(None, (self.decode_segment(block, stats=stats) for block in chunks(samples))))

    def decode_partial(self, samples: np.ndarray) -> str:
        """准实时：只解最近 partial_window 秒，控制 CPU 开销。"""
        if samples.size == 0:
            return ""
        window = float(self.cfg.get("partial_window", 12.0)) * SAMPLE_RATE
        chunk = samples[-int(window):] if samples.size > window else samples
        with self._lock:
            return self._decode_once(chunk, partial=True)
