# -*- coding: utf-8 -*-
"""路径解析：开发态与打包后（PyInstaller）都能用。"""

from __future__ import annotations

import os
import sys
import tempfile
from functools import lru_cache
from pathlib import Path

APP_NAME = "cetoura"


def packaged() -> bool:
    return bool(getattr(sys, "frozen", False))


def user_dir() -> Path:
    return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "jksword" / APP_NAME


def bundled(name: str) -> Path:
    """打包进 exe 的只读资源。"""
    root = getattr(sys, "_MEIPASS", None)
    base = Path(root) if root else Path(__file__).resolve().parent.parent
    return base / "assets" / name


@lru_cache(maxsize=1)
def base_dir() -> Path:
    """检查程序目录能否存放便携词库。日志跟随 settings_dir。"""
    if packaged():
        exe_dir = program_dir()
        try:
            with tempfile.TemporaryFile(dir=exe_dir):
                pass
            return exe_dir
        except OSError:
            return user_dir()
    return Path(__file__).resolve().parent.parent


def program_dir() -> Path:
    """随版本分发的模型和便携词库始终相对程序定位。"""
    if packaged():
        return Path(sys.executable).resolve().parent
    return base_dir()


@lru_cache(maxsize=1)
def _settings_dir(program: Path, user: Path) -> Path:
    # 启动时确定一次，避免运行中增删标记让配置、密钥和录音归档分离。
    return program if (program / "portable.flag").is_file() else user


def settings_dir() -> Path:
    if not packaged():
        return base_dir()
    return _settings_dir(program_dir(), user_dir())


def config_path() -> Path:
    return settings_dir() / "config.json"


def dict_path(location: str = "portable") -> Path:
    if location == "user":
        return user_dir() / "dict.txt"
    if location != "portable":
        raise ValueError("请选择个人词库位置。")
    return program_dir() / "dict.txt"


def prepare_dict(location: str) -> Path:
    """按需创建空词库。启动和切换均不读取另一个位置的内容。"""
    target = dict_path(location)
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.is_file():
        with target.open("xb"):
            pass
    return target


def log_path() -> Path:
    d = settings_dir() / "logs"
    from .privacy import ensure_safe
    ensure_safe(d)
    d.mkdir(parents=True, exist_ok=True)
    return d / "app.log"


def models_dir() -> Path:
    """兼容旧模型位置。新下载不写入这里。"""
    bundled = program_dir() / "models"
    if packaged():
        shared = settings_dir() / "models"
        if all((shared / name).is_file() for name in ("model.int8.onnx", "tokens.txt")):
            return shared
        if not (bundled / "model.int8.onnx").is_file():
            return shared
    return bundled


def development_models() -> Path | None:
    """仅在源码进程中覆盖读取位置，不写入设置。"""
    value = None if packaged() else os.environ.get("CETOURA_MODEL_ROOT")
    return Path(os.path.abspath(value)) if value else None


DOWNLOAD_FOLDER = Path("model-downloads/sensevoice-2024-07-17")


def downloaded_models() -> Path:
    return settings_dir() / DOWNLOAD_FOLDER


def dsh_model_candidates() -> list[Path]:
    from . import dsh
    root = dsh.models()
    return [root / "sensevoice-onnx", root / "silero"]
