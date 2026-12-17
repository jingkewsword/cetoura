"""A single offline GPU worker. No torch import in the tray process."""

from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path
import struct
import subprocess
import sys
import threading

import numpy as np

log = logging.getLogger("cetoura")
BACKENDS = {
    "fast": "快速模型 · CPU",
    "cpu": "千问 0.6B · CPU INT8",
    "cuda06": "千问 0.6B · CUDA FP16（约 2 GiB 显存）",
    "cuda17": "千问 1.7B · CUDA FP16（约 4.3 GiB 显存）",
    "rocm06": "千问 0.6B · RX 9070 XT · ROCm FP16",
    "rocm17": "千问 1.7B · RX 9070 XT · ROCm FP16",
}
ROCM = {"rocm06": "qwen-fp16", "rocm17": "qwen-17-fp16"}
FOLDERS = {"cuda06": "qwen-fp16", "cuda17": "qwen-17-fp16", **ROCM}


def selection(cfg):
    if not cfg.get("qwen_final"):
        return "fast"
    name = cfg.get("final_backend")
    return name if isinstance(name, str) and name in FOLDERS else "cpu"


def component(backend=None):
    # Only run the bundled component, never an executable from user settings.
    root = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]
    return root / ("rocm" if backend in ROCM else "cuda")


def weights(backend, model_dir=None):
    # 旧版自带权重的试用包把权重放在对应运行库旁。
    if model_dir:
        folder = Path(model_dir) / FOLDERS[backend]
        if folder.is_dir():
            return folder
        # 0.0.2 的 models 与 rocm 相邻。只读取旧包权重，不接受旧包的脚本或解释器。
        if backend in ROCM and folder.parent.name.lower() == "models":
            legacy = folder.parent.parent / "rocm" / FOLDERS[backend]
            if (legacy.parent.parent / "9070XT-自检.cmd").is_file() and (legacy / "config.json").is_file():
                return legacy
    return component(backend) / FOLDERS[backend]


def installed(backend, model_dir=None):
    root = component(backend)
    return ((root / "runtime/python.exe").is_file()
            and (root / "cuda_worker.py").is_file()
            and (root / "native_asr.py").is_file()
            and (weights(backend, model_dir) / "config.json").is_file())


def _response(pipe):
    line = pipe.readline(65537)
    if len(line) > 65536 or not line.endswith(b"\n"):
        raise ValueError("Invalid GPU response")
    response = json.loads(line)
    if not isinstance(response, dict):
        raise ValueError("Invalid GPU reply")
    if "error" in response:
        code = response["error"]
        if isinstance(code, str) and re.fullmatch(r"[a-z_]+:[A-Za-z0-9_]{1,48}", code):
            raise WorkerError(code)
        raise ValueError("Invalid GPU error")
    return response


class WorkerError(RuntimeError):
    """Only a stage and exception class cross the diagnostic boundary."""


class CudaWorker:
    """One blocking request per segment, serialized by the engine's decode lock."""

    def __init__(self, backend):
        if backend not in FOLDERS:
            raise ValueError("Unknown GPU model")
        self.backend = backend
        self.amd = backend in ROCM
        self.label = "ROCm" if self.amd else "CUDA"
        self.failure = None
        self.device = ""
        self.model_dir = None
        self.state = "loading"
        self._process = None
        self._guard = threading.Lock()
        self._seq = 0
        self.started = threading.Event()

    @property
    def ready(self):
        proc = self._process
        if self.state == "ready" and proc and proc.poll() is not None:
            self._fail("exited")
        return self.state == "ready"

    def start(self):
        threading.Thread(target=self._load, name="gpu-warmup", daemon=True).start()

    def _load(self):
        try:
            if not installed(self.backend, self.model_dir):
                raise FileNotFoundError("GPU component missing")
            root = component(self.backend)
            with self._guard:
                if self.state != "loading":
                    return
                self._process = proc = subprocess.Popen(
                    [str(root / "runtime/python.exe"), "-I", "-B", "-u", "-X", "utf8",
                     str(root / "cuda_worker.py"), self.backend, str(weights(self.backend, self.model_dir).resolve())],
                    cwd=root, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    env=dict(os.environ, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1"),
                )
            timer = self._deadline(90)
            try:
                hello = _response(proc.stdout)
                if self.amd:
                    if hello.pop("mode", None) != "original-math":
                        raise ValueError("Unexpected ROCm mode")
                    device = hello.pop("device", None)
                    if not isinstance(device, str) or not re.fullmatch(r"RX 9070 XT / gfx1201 / [0-9]{1,3}", device):
                        raise ValueError("Wrong ROCm device")
                    self.device = device
                if hello != {"ready": self.backend, "protocol": 1}:
                    raise ValueError("GPU handshake failed")
            finally:
                timer.cancel()
            with self._guard:
                if self.state == "loading":
                    self.state = "ready"
                    log.info("定稿已就绪 %s %s", self.backend, self.device or "CUDA Graph")
        except WorkerError as exc:
            self._fail(str(exc))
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
            if reason:
                self.failure = reason
            proc, self._process = self._process, None
        if reason:
            log.warning("%s 定稿不可用（%s），回退 CPU", self.label, reason)
        exited = True
        if proc:
            try:
                if proc.poll() is None:
                    proc.kill()
                proc.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                exited = False
                log.warning("GPU 进程退出延迟")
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
                raise ValueError("Stale GPU result")
            return reply["text"] if self.ready else None
        except WorkerError as exc:
            self._fail(str(exc))
            return None
        except Exception as exc:
            self._fail(type(exc).__name__)
            return None
        finally:
            timer.cancel()
