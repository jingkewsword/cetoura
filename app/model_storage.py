"""模型是输入。仅向与输入分离的新文件、目录写入。"""
from __future__ import annotations

import os
from pathlib import Path
import stat
import uuid


def plain(path: Path):
    """不跟随链接；Windows junction 及其他重解析点同样拒绝。"""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if (stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 1024
            or (not stat.S_ISDIR(info.st_mode) and
                (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1))):
        raise ValueError(f"模型工作路径包含链接或特殊文件：{path}")
    return info


def _contains(parent: Path, path: Path) -> bool:
    if path.is_relative_to(parent):
        return True
    # SUBST、卷别名及扩展长度路径可能有不同前缀。
    if os.name == "nt" and parent.drive != path.drive and parent.exists():
        return any(p.exists() and p.samefile(parent) for p in (path, *path.parents))
    return False


def check_output(output: Path, inputs) -> None:
    output = output.absolute()
    if __package__:
        from . import dsh
        if dsh.restricted(output):
            raise ValueError("不能向 DSH 目录写入模型或缓存。")
    for part in (*reversed(output.parents), output):
        if part.name == "..":
            raise ValueError("请为模型工作目录使用规范路径。")
        plain(part)
    dest = output.resolve()
    for source in inputs:
        root = Path(source).resolve()
        if _contains(root, dest) or _contains(dest, root):
            raise ValueError(f"写入位置与模型目录重叠：{output} 与 {source}")


def read_roots(*configs):
    """包括未启用的方案、草稿和旧配置中单独指定的 VAD。"""
    roots = set()
    for cfg in configs:
        if cfg.get("_default_model_dir"):
            roots.add(Path(cfg["_default_model_dir"]))
        if cfg.get("model_dir"):
            root = Path(cfg["model_dir"])
            roots.add(root)
            for key in ("model_file", "tokens_file"):
                if cfg.get(key):
                    roots.add((root / cfg[key]).parent)
        if cfg.get("vad_model"):
            roots.add(Path(cfg["vad_model"]).parent)
        for row in cfg.get("asr_profiles", []):
            if row.get("kind") == "local" and row.get("folder"):
                roots.add(Path(row["folder"]))
    # 未授权的旧路径只做字面比较，避免 resolve / samefile 探测外部目录。
    from . import dsh
    return {path for path in roots if dsh.readable(configs[0], path)}


def cache_environment(parent: Path, inputs) -> dict[str, str]:
    """每个推理进程独占新目录，避免复用已有缓存内的链接。"""
    check_output(parent, inputs)
    cache = parent.absolute() / uuid.uuid4().hex
    cache.mkdir(parents=True)
    check_output(cache, inputs)
    env = {key: str(cache / key) for key in (
        "HF_HOME", "HF_HUB_CACHE", "HUGGINGFACE_HUB_CACHE", "TRANSFORMERS_CACHE",
        "HF_MODULES_CACHE", "HF_ASSETS_CACHE", "TORCH_HOME", "TORCH_EXTENSIONS_DIR",
        "TORCHINDUCTOR_CACHE_DIR",
        "TRITON_CACHE_DIR", "CUDA_CACHE_PATH", "XDG_CACHE_HOME", "NUMBA_CACHE_DIR",
    )}
    env.update(TEMP=str(cache), TMP=str(cache), TMPDIR=str(cache),
               HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    return env


if __name__ == "__main__":
    # build.ps1 在 PyInstaller 和复制前检查输入与两处输出。
    import sys

    for output in ("build", "dist"):
        check_output(Path(output), sys.argv[1:])
