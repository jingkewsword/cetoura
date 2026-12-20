"""A single offline CUDA worker. No torch import in the tray process."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import threading

import numpy as np

from . import paths
from .model_storage import cache_environment

log = logging.getLogger("cetoura")
BACKENDS = {
    "fast": "快速模型 · CPU",
    "cpu": "千问 0.6B · CPU INT8",
    "cuda06": "千问 0.6B · CUDA FP16（约 2 GiB 显存）",
    "cuda17": "千问 1.7B · CUDA FP16（约 4.3 GiB 显存）",
}
FOLDERS = {"cuda06": "qwen-fp16", "cuda17": "qwen-17-fp16"}


def selection(cfg):
    if not cfg.get("qwen_final"):
        return "fast"
    name = cfg.get("final_backend")
    return name if isinstance(name, str) and name in FOLDERS else "cpu"


def component():
    # Only run the bundled component, never an executable from user settings.
    root = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]
    return root / "cuda"


def weights(backend, model_dir=None):
    # 旧的自带权重试用包把权重放在 CUDA 组件旁。
    override = paths.development_models()
    if model_dir or override:
        folder = Path(model_dir or override) / FOLDERS[backend]
        if folder.parent == override or folder.is_dir():
            return folder
    return component() / FOLDERS[backend]


def installed(backend, model_dir=None):
    root = component()
    return ((root / "runtime/python.exe").is_file()
            and (root / "cuda_worker.py").is_file()
            and (root / "native_asr.py").is_file()
            and (weights(backend, model_dir) / "config.json").is_file())


def _response(pipe):
    line = pipe.readline(65537)
    if len(line) > 65536 or not line.endswith(b"\n"):
        raise ValueError("Invalid CUDA response")
    response = json.loads(line)
    if not isinstance(response, dict):
        raise ValueError("Invalid CUDA reply")
    return response


class CudaWorker:
    """One blocking request per segment, serialized by the engine's decode lock."""

    def __init__(self, backend):
        if backend not in FOLDERS:
            raise ValueError("Unknown CUDA model")
        self.backend = backend
        self.model_dir = None
        self.model_inputs = set()
        self.state = "loading"
        self._process = None
        self._guard = threading.Lock()
        self._seq = 0
        self._uuid = None
        self.started = threading.Event()

    @property
    def ready(self):
        proc = self._process
        if self.state == "ready" and proc and proc.poll() is not None:
            self._fail("exited")
        return self.state == "ready"

    @property
    def live_uuid(self):
        # Observers must never run ready's failure/cleanup path.
        proc = self._process
        if self.state == "ready" and proc and proc.poll() is None:
            return self._uuid
        return None

    def start(self):
        threading.Thread(target=self._load, name="cuda-warmup", daemon=True).start()

    def _load(self):
        try:
            if not installed(self.backend, self.model_dir):
                raise FileNotFoundError("CUDA component missing")
            root = component()
            model = weights(self.backend, self.model_dir).resolve()
            base = self.model_dir or paths.development_models() or paths.models_dir()
            inputs = self.model_inputs | {model, Path(base)}
            cache = cache_environment(paths.settings_dir() / "model-cache", inputs)
            with self._guard:
                if self.state != "loading":
                    return
                self._process = proc = subprocess.Popen(
                    [str(root / "runtime/python.exe"), "-I", "-B", "-u", "-X", "utf8",
                     str(root / "cuda_worker.py"), self.backend, str(model)],
                    cwd=root, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    env={**os.environ, **cache, "CETOURA_REPORT_DEVICE": "1"},
                )
            timer = self._deadline(90)
            try:
                reply = _response(proc.stdout)
                uuid = reply.pop("device", None)
                if reply != {"ready": self.backend, "protocol": 1}:
                    raise ValueError("CUDA handshake failed")
            finally:
                timer.cancel()
            with self._guard:
                if self.state == "loading":
                    if isinstance(uuid, str) and re.fullmatch(
                            r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", uuid.lower()):
                        self._uuid = b"GPU-" + uuid.lower().encode("ascii")
                    self.state = "ready"
                    log.info("CUDA Graph 已就绪，定稿 %s", self.backend)
        except Exception as exc:
            self._fail(type(exc).__name__)
        finally:
            self.started.set()

    def _deadline(self, seconds):
        timer = threading.Timer(seconds, self._fail, args=("timeout",))
        timer.daemon = True
        timer.start()
        return timer

    def _fail(self, reason):
        self.close(reason)

    def close(self, reason=None):
        with self._guard:
            if self.state == "closed" or (reason and self.state == "failed"):
                return self._process is None
            self.state = "failed" if reason else "closed"
            proc, self._process = self._process, None
        if reason:
            log.warning("CUDA 定稿不可用（%s），回退 CPU", reason)
        exited = True
        if proc:
            try:
                if proc.poll() is None:
                    proc.kill()
                proc.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                exited = False
                log.warning("CUDA 进程退出延迟")
            finally:
                for pipe in (proc.stdin, proc.stdout):
                    try:
                        pipe.close()
                    except OSError:
                        pass
        self.started.set()
        return exited

    def decode(self, samples):
        with self._guard:
            if self.state != "ready":
                return None
            proc = self._process
            self._seq += 1
            seq = self._seq
        timer = self._deadline(8)
        try:
            if not 0 < samples.size <= 13 * 16000:
                raise ValueError("Oversized audio block")
            proc.stdin.write(struct.pack("<II", seq, samples.size))
            proc.stdin.write(np.asarray(samples, dtype="<f4").tobytes())
            proc.stdin.flush()
            reply = _response(proc.stdout)
            if reply.get("seq") != seq or not isinstance(reply.get("text"), str):
                raise ValueError("Stale CUDA result")
            return reply["text"] if self.ready else None
        except Exception as exc:
            self._fail(type(exc).__name__)
            return None
        finally:
            timer.cancel()
