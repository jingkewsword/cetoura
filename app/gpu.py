"""A single offline CUDA worker. No torch import in the tray process."""

from __future__ import annotations

import json
import logging
import os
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
    if model_dir:
        folder = Path(model_dir) / FOLDERS[backend]
        if folder.is_dir():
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
        self.state = "loading"
        self._process = None
        self._guard = threading.Lock()
        self._seq = 0
        self.started = threading.Event()
        self._activate = threading.Event()

    @property
    def live_state(self):
        proc = self._process
        if self.state in ("ready", "standby") and proc and proc.poll() is not None:
            self._fail("exited")
        return self.state

    @property
    def ready(self):
        return self.live_state == "ready"

    def start(self, *, standby=False):
        threading.Thread(target=self._load, args=(standby,), name="cuda-warmup", daemon=True).start()

    def resume(self):
        """Request a load even if imports have not finished yet."""
        with self._guard:
            if self.state not in ("loading", "standby"):
                return False
            if self._process is not None and self._process.poll() is not None:
                return False
            self._activate.set()
            return True

    def _expect(self, proc, phase):
        timer = self._deadline(90)
        try:
            if _response(proc.stdout) != {phase: self.backend, "protocol": 1}:
                raise ValueError("CUDA handshake failed")
        finally:
            timer.cancel()

    def _load(self, standby=False):
        try:
            if not installed(self.backend, self.model_dir):
                raise FileNotFoundError("CUDA component missing")
            root = component()
            with self._guard:
                if self.state != "loading":
                    return
                cmd = [str(root / "runtime/python.exe"), "-I", "-B", "-u", "-X", "utf8",
                       str(root / "cuda_worker.py")]
                if standby:
                    cmd.append("--standby")
                cmd.extend([self.backend, str(weights(self.backend, self.model_dir).resolve())])
                self._process = proc = subprocess.Popen(
                    cmd,
                    cwd=root, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    env=dict(os.environ, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1"),
                )
            if standby:
                self._expect(proc, "standby")
                with self._guard:
                    if self.state != "loading":
                        return
                    self.state = "standby"
                log.info("轻量待机已就绪，等待恢复 %s", self.backend)
                self._activate.wait()
                with self._guard:
                    if self.state != "standby":
                        return
                    self.state = "loading"
                proc.stdin.write(b"R")
                proc.stdin.flush()
            self._expect(proc, "ready")
            with self._guard:
                if self.state == "loading":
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
            self._activate.set()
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
