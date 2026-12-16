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

import re
from contextlib import contextmanager
from pathlib import Path

from .privacy import FileStamp, ensure_safe, file_stamp, replace_file

_ENV_NAME = ".env"
# 通用键名也可能是用户手填或从旧目录迁入的。新写入的密钥单独命名，
# 以免覆盖原有值，或在清理时误删无法确认来源的字段。
_LOCAL_NAMES = {key: f"CETOURA_{key}" for key in ("DEEPSEEK_API_KEY", "OPENCODE_GO_API_KEY")}
_PROFILE_KEY = re.compile(r"CETOURA_(?:ASR|LLM)_[0-9A-F]{32}")


def env_path() -> Path:
    """凭据与 config.json 使用同一目录。"""
    from . import paths

    return paths.settings_dir() / _ENV_NAME


def parse(text: str) -> dict[str, str]:
    """解析 ``.env`` 文本。看不懂的行直接跳过，不报错。"""
    out: dict[str, str] = {}
    for raw in text.removeprefix("\ufeff").splitlines():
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
    """仅使用安全且可读取的 UTF-8 文件，失败时不暴露凭据内容。"""
    target = Path(path) if path is not None else env_path()
    try:
        ensure_safe(target)
        data = parse(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    for name, local in _LOCAL_NAMES.items():
        if local in data:
            data[name] = data.pop(local)
    return data


def _saved(key: str) -> bool:
    return key in _LOCAL_NAMES.values() or bool(_PROFILE_KEY.fullmatch(key))


def _line_key(line: str) -> str:
    name, sep, _ = line.strip().partition("=")
    return name.removeprefix("export ").strip() if sep else ""


def _edit(target: Path, stamp, updates: dict[str, str], remove) -> tuple[int, FileStamp | None]:
    """保留无关行、BOM 和原换行符。遇到未知编码时中止，不覆盖原文件。"""
    ensure_safe(target)
    if file_stamp(target) != stamp:
        raise ValueError("密钥文件已变更，请重新操作。")
    before = target.read_bytes() if stamp else b""
    encoding = "utf-8-sig" if before.startswith(b"\xef\xbb\xbf") else "utf-8"
    try:
        text = before.decode(encoding)
    except UnicodeError:
        raise ValueError("密钥文件不是有效的 UTF-8，已保留原文件。") from None
    out = []
    removed = set()
    for line in text.splitlines(keepends=True):
        key = _line_key(line)
        if key in updates or remove(key):
            removed.add(key)
        else:
            out.append(line)
    if updates:
        if stamp is None:
            out.append("# cetoura 本地配置（不提交到 git）\n\n")
        if out and not out[-1].endswith(("\r", "\n")):
            out.append("\n")
        out.extend(f"{key}={value}\n" for key, value in updates.items())
    if removed or updates:
        stamp = replace_file(target, "".join(out).encode(encoding), stamp)
    return len(removed), stamp


def clear_saved_keys(target: Path, stamp) -> int:
    if target != env_path():
        raise ValueError("密钥文件位置已变更，请重新确认。")
    return _edit(target, stamp, {}, _saved)[0]


def upsert(updates: dict[str, str], path: Path | None = None) -> Path:
    """写入或更新若干键，**保留原有注释和其他键**。

    本应用的密钥只写入 .env，不改变进程已有的环境变量。
    """
    target = Path(path) if path is not None else env_path()
    ensure_safe(target)
    local = {_LOCAL_NAMES.get(key, key): value for key, value in updates.items()}
    _edit(target, file_stamp(target), local, lambda _: False)
    return target


@contextmanager
def staged_keys(updates):
    """设置写入失败时回滚本次密钥更新，不覆盖并行修改。"""
    if not updates:
        yield
        return
    target = env_path()
    ensure_safe(target)
    before = file_stamp(target)
    original = target.read_bytes() if before else None
    local = {_LOCAL_NAMES.get(key, key): value for key, value in updates.items()}
    _, saved = _edit(target, before, local, lambda _: False)
    try:
        yield
    except Exception:
        try:
            ensure_safe(target)
            if not saved or file_stamp(target) != saved:
                raise ValueError("密钥文件已变更。")
            if original is None:
                target.unlink()
            else:
                replace_file(target, original, saved)
        except (OSError, ValueError):
            raise ValueError("未保存设置，密钥文件未能还原，请检查当前配置目录的 .env。") from None
        raise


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
    target = env_path()
    ensure_safe(target)
    _edit(target, file_stamp(target), {}, obsolete.__contains__)
