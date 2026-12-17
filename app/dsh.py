"""可选的只读集成。路径比较不能触发文件系统访问。"""
from __future__ import annotations

import os
from pathlib import Path


def home():
    return Path(os.path.abspath(os.environ.get("DSH_HOME") or
                                Path(os.environ.get("USERPROFILE") or Path.home()) / ".dsh"))


def models():
    return home() / "speech-to-text" / "sensevoice" / "models"


def credentials():
    return home() / ".credentials.yaml"


def granted(cfg, field):
    if not cfg.get(field):
        return False
    target = models() if field == "dsh_models" else credentials()
    return cfg.get(field) == str(target)


def restricted(path):
    path = Path(os.path.abspath(path))
    return any(part.casefold() == ".dsh" for part in path.parts) or (bool(os.environ.get("DSH_HOME")) and path.is_relative_to(home()))


def readable(cfg, path):
    if not restricted(path):
        return True
    return granted(cfg, "dsh_models") and Path(os.path.abspath(path)).is_relative_to(models())
