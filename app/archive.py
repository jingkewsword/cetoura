# -*- coding: utf-8 -*-
"""调试录音归档：默认关闭，开启后把最近 N 条录音与识别结果存到配置目录。

用途（用户视角）：
  - 把归档喂给大模型 → 找出识别错得最多的词 → 扩充词库
  - 用真实口述样本做行文风格匹配 / 后处理 prompt 调优

设计要点：
  - 默认关闭（config.debug_capture=False），开启时界面明确提示"会上盘保存你的语音"
  - 环形保留：只保留最近 debug_keep 条（默认 100，最多 500），超出自动删最旧
  - 每条两个文件：<ts>.wav（16k 单声道 PCM16）+ <ts>.json（识别文本与元数据）
  - 可一键导出 manifest.jsonl（纯文本 + 元数据，不含音频），方便直接喂给模型
  - 可一键清空；也可恢复默认关闭
"""

from __future__ import annotations

import json
import logging
import re
import sys
import time
import wave
from pathlib import Path

import numpy as np

from . import __version__, paths

log = logging.getLogger("voicetyping")
SAMPLE_RATE = 16000


def _record(path: Path) -> bool:
    return bool(re.fullmatch(r"\d{8}-\d{6}_\d{3}\.(?:wav|json)", path.name))


class Archive:
    @classmethod
    def for_settings(cls, cfg: dict) -> Archive:
        """当前配置决定归档位置，词库位置和程序目录的写权限不参与选择。"""
        return cls(paths.settings_dir(), cfg)

    def __init__(self, base_dir: Path, cfg: dict):
        self.base_dir = base_dir / "debug-sessions"
        self.cfg = cfg
        # 仅识别按版本和提交命名的试用包，不把本机路径或自定义文件名写进导出清单。
        match = re.fullmatch(r"cetoura-[\d.]+-([a-f0-9]{7,40}(?:-dirty)?)", Path(sys.executable).stem)
        self.build = match.group(1) if paths.packaged() and match else None

    def _enabled(self) -> bool:
        return bool(self.cfg.get("debug_capture", False))

    def _keep(self) -> int:
        try:
            return max(1, min(500, int(self.cfg.get("debug_keep", 100))))
        except Exception:
            return 100

    # -- 写入 ----------------------------------------------------------
    def save(self, samples: np.ndarray, text: str, meta: dict | None = None) -> None:
        if not self._enabled() or samples.size == 0 or not text:
            return
        try:
            self.base_dir.mkdir(parents=True, exist_ok=True)
            ts = time.strftime("%Y%m%d-%H%M%S")
            stem = f"{ts}_{int(time.time() * 1000) % 1000:03d}"
            wav_path = self.base_dir / f"{stem}.wav"
            with wave.open(str(wav_path), "wb") as fp:
                fp.setnchannels(1)
                fp.setsampwidth(2)
                fp.setframerate(SAMPLE_RATE)
                pcm = np.clip(samples, -1.0, 1.0)
                fp.writeframes((pcm * 32767).astype(np.int16).tobytes())
            payload = {
                "record_id": stem,
                "version": __version__,
                "build": self.build,
                "ts": ts,
                "duration": round(samples.size / SAMPLE_RATE, 2),
                "rms": round(float(np.sqrt(np.mean(np.square(samples)))), 5),
                "text": text,
                "meta": meta or {},
            }
            (self.base_dir / f"{stem}.json").write_text(
                json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            self._rotate()
        except Exception:
            log.exception("归档写入失败")

    def _rotate(self) -> None:
        try:
            wavs = sorted(p for p in self.base_dir.glob("*.wav") if _record(p))
            extra = len(wavs) - self._keep()
            for wav in wavs[:max(0, extra)]:
                for p in (wav, wav.with_suffix(".json")):
                    try:
                        p.unlink()
                    except OSError:
                        pass
        except Exception:
            pass

    # -- 统计 / 导出 ---------------------------------------------------
    def stats(self) -> tuple[int, float]:
        if not self.base_dir.exists():
            return 0, 0.0
        files = [p for p in self.base_dir.glob("*.wav") if _record(p)]
        total = sum(f.stat().st_size for f in files)
        return len(files), total / 1048576.0

    def export_manifest(self) -> Path | None:
        if not self.base_dir.exists():
            return None
        rows = []
        for js in sorted(p for p in self.base_dir.glob("*.json") if _record(p)):
            try:
                rows.append(json.loads(js.read_text(encoding="utf-8")))
            except Exception:
                continue
        out = self.base_dir / "manifest.jsonl"
        out.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows),
                       encoding="utf-8")
        return out

    def purge(self) -> int:
        if not self.base_dir.exists():
            return 0
        n = 0
        for p in list(self.base_dir.glob("*")):
            if p.name != "manifest.jsonl" and not _record(p):
                continue
            try:
                p.unlink()
                n += 1
            except OSError:
                pass
        return n
