# -*- coding: utf-8 -*-
"""本地密钥与环境变量：读写设置目录中的 ``.env``（不进版本控制）。

**存储原则**：密钥只落本地文件或系统环境变量，绝不写进 ``config.json``，
也绝不进 git。``.env.example`` 是提交用的模板，``.env`` 被 .gitignore 排除。

**解析优先级**（高 → 低）：

1. 进程环境变量
2. ``.env`` 文件
3. DSH 的 ``~/.dsh/.credentials.yaml``（装了 DSH 就能直接复用）

格式只支持最常见的一种，够用且不引依赖::

    KEY=value
    export KEY=value      # 前缀 export 也认
    # 注释
"""

from __future__ import annotations

import os
import re
from pathlib import Path

_ENV_NAME = ".env"


def env_path() -> Path:
    """凭据与 config.json 使用同一目录。"""
    from . import paths

    return paths.settings_dir() / _ENV_NAME


def parse(text: str) -> dict[str, str]:
    """解析 ``.env`` 文本。看不懂的行直接跳过，不报错。"""
    out: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].lstrip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key and value:
            out[key] = value
    return out


def read(path: Path | None = None) -> dict[str, str]:
    """读 ``.env``；文件不存在返回空 dict。"""
    target = Path(path) if path is not None else env_path()
    try:
        return parse(target.read_text(encoding="utf-8"))
    except OSError:
        return {}


def upsert(updates: dict[str, str], path: Path | None = None) -> Path:
    """写入或更新若干键，**保留原有注释和其他键**。

    只改传入的键；其余行原样保留。写完后同步进 ``os.environ``，
    这样同进程内立刻可见，不用重启。
    """
    target = Path(path) if path is not None else env_path()
    try:
        lines = target.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        lines = ["# cetoura 本地配置（不提交到 git）", ""]

    written: set[str] = set()
    out: list[str] = []
    for raw in lines:
        stripped = raw.strip()
        if stripped and not stripped.startswith("#") and not stripped.startswith("export "):
            key = stripped.split("=", 1)[0].strip()
            if key in updates:
                out.append(f"{key}={updates[key]}")
                written.add(key)
                continue
        out.append(raw)

    for key, value in updates.items():
        if key not in written:
            out.append(f"{key}={value}")

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(out).rstrip() + "\n", encoding="utf-8")
    for key, value in updates.items():
        os.environ[key] = value
    return target


REGIONS = {"北京": "cn-beijing", "新加坡": "ap-southeast-1"}


def bailian_host(workspace, region):
    if region == "北京" and workspace == "":
        return "https://dashscope.aliyuncs.com"
    if (not isinstance(region, str) or region not in REGIONS
            or not isinstance(workspace, str) or not re.fullmatch(r"[A-Za-z0-9-]{1,63}", workspace)
            or workspace.startswith("-") or workspace.endswith("-")):
        raise ValueError("请检查百炼地域和业务空间 ID。新加坡需要填写业务空间 ID。")
    return f"https://{workspace}.{REGIONS[region]}.maas.aliyuncs.com"


def remove_asr_keys(before, after):
    def refs(cfg):
        llm = cfg.get("llm_qwen_ref", "")
        llm_refs = {llm} if re.fullmatch(r"CETOURA_LLM_[0-9A-F]{32}", llm) else set()
        return llm_refs | {p["key_ref"] for p in cfg.get("asr_profiles", [])
                if re.fullmatch(r"CETOURA_ASR_[0-9A-F]{32}", p.get("key_ref", ""))}

    obsolete = refs(before) - refs(after)
    if not obsolete:
        return
    for ref in obsolete:
        os.environ.pop(ref, None)
    target = env_path()
    if target.exists():
        lines = target.read_text(encoding="utf-8").splitlines(keepends=True)
        target.write_text("".join(line for line in lines if line.partition("=")[0].strip()
                                  not in obsolete), encoding="utf-8")
