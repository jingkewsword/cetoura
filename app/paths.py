# -*- coding: utf-8 -*-
"""路径解析：开发态与打包后（PyInstaller）都能用。"""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "cetoura"


def bundled(name: str) -> Path:
    """打包进 exe 的只读资源。"""
    root = getattr(sys, "_MEIPASS", None)
    base = Path(root) if root else Path(__file__).resolve().parent.parent
    return base / "assets" / name


def base_dir() -> Path:
    """可写数据目录：开发态=工程根；打包后优先 exe 同目录（便携），不可写则 %APPDATA%。"""
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        try:
            probe = exe_dir / ".write_probe"
            probe.write_text("1", encoding="utf-8")
            probe.unlink()
            return exe_dir
        except OSError:
            return Path(os.environ.get("APPDATA") or Path.home()) / APP_NAME
    return Path(__file__).resolve().parent.parent


def config_path() -> Path:
    return base_dir() / "config.json"


def dict_path() -> Path:
    return base_dir() / "dict.txt"


def log_path() -> Path:
    d = base_dir() / "logs"
    d.mkdir(parents=True, exist_ok=True)
    return d / "app.log"


def models_dir() -> Path:
    return base_dir() / "models"


def dsh_model_candidates() -> list[Path]:
    """DSH 语音输入插件已经下载的模型位置（优先复用，省 239MB 下载）。"""
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    root = home / ".dsh" / "speech-to-text" / "sensevoice" / "models"
    return [root / "sensevoice-onnx", root / "silero"]
