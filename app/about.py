# -*- coding: utf-8 -*-
"""读取随包分发的许可证供 GPUI 展示。"""
import sys
from pathlib import Path


def resource_dir() -> Path:
    """打包后是 exe 解包目录，开发态是项目根目录。"""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return Path(__file__).resolve().parent.parent


def read_resource(name: str) -> str:
    try:
        return (resource_dir() / name).read_text(encoding="utf-8")
    except OSError:
        return ""
