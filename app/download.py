# -*- coding: utf-8 -*-
"""模型下载（HuggingFace 主源 + hf-mirror 回退），带进度回调。"""

from __future__ import annotations

import urllib.request
from pathlib import Path
from typing import Callable

from . import config as cfg_mod

Progress = Callable[[str, int, int], None]  # (文件名, 已下载, 总字节)


def _download_one(url: str, dest: Path, total: int, progress: Progress | None, name: str) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "cetoura/1.0"})
    done = 0
    with urllib.request.urlopen(req, timeout=30) as resp, tmp.open("wb") as fp:
        while True:
            chunk = resp.read(256 * 1024)
            if not chunk:
                break
            fp.write(chunk)
            done += len(chunk)
            if progress:
                progress(name, done, total or done)
    if total and tmp.stat().st_size != total:
        raise IOError(f"{name} 大小不符：{tmp.stat().st_size} != {total}")
    tmp.replace(dest)


def ensure_models(model_dir: Path, vad_dir: Path, progress: Progress | None = None) -> None:
    """缺什么下什么；model.int8.onnx/tokens.txt 放 model_dir，VAD 放 vad_dir。"""
    for name, (total, urls) in cfg_mod.MODEL_ASSETS.items():
        target = (model_dir if name != "silero_vad.onnx" else vad_dir) / name
        if target.exists() and target.stat().st_size == total:
            continue
        errors = []
        for url in urls:
            try:
                _download_one(url, target, total, progress, name)
                break
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{url} -> {exc}")
        else:
            raise IOError("下载失败，请检查网络/代理：\n" + "\n".join(errors))
