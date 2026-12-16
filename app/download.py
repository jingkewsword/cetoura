"""只下载完整的基础套件。配置和模型选择由设置窗口单独处理。"""
from __future__ import annotations

import hashlib
import http.client
import os
from pathlib import Path
import stat
import urllib.request
import uuid

from . import config, dsh, paths
from .model_storage import check_output, plain, read_roots


def _cancelled(event):
    if event is not None and event.is_set():
        raise ValueError("已取消下载，未更改模型选择。")


def verify(directory, cancelled=None):
    check_output(directory, ())
    if not directory.is_dir() or {p.name for p in directory.iterdir()} != set(config.MODEL_ASSETS):
        raise ValueError(f"基础套件目录冲突或不完整，未覆盖：{directory}")
    for name, (size, _) in config.MODEL_ASSETS.items():
        _cancelled(cancelled)
        path = directory / name
        info = plain(path)
        if not info or not stat.S_ISREG(info.st_mode) or info.st_size != size:
            raise ValueError(f"模型文件大小不符：{path}")
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if digest != config.MODEL_SHA256[name]:
            raise ValueError(f"模型文件校验失败：{path}")
    _cancelled(cancelled)


def _discard(path, info, roots):
    check_output(path, roots)
    current = plain(path)
    if current and os.path.samestat(current, info):
        path.unlink()


def _fetch(directory, name, size, urls, progress, cancelled, roots, owned):
    for url in urls:
        _cancelled(cancelled)
        req = urllib.request.Request(url, headers={"User-Agent": "cetoura/1.0"})
        part = directory / (uuid.uuid4().hex + ".part")
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                _cancelled(cancelled)
                check_output(directory, roots)
                digest = hashlib.sha256()
                done = 0
                with part.open("xb") as fp:
                    owned[part] = os.fstat(fp.fileno())
                    while True:
                        _cancelled(cancelled)
                        chunk = resp.read(256 * 1024)
                        if not chunk:
                            break
                        done += len(chunk)
                        if done > size:
                            break
                        fp.write(chunk)
                        digest.update(chunk)
                        if progress:
                            progress(name, done, size)
                _cancelled(cancelled)
                if done != size or digest.hexdigest() != config.MODEL_SHA256[name]:
                    raise IOError("内容校验失败")
        except FileExistsError:
            raise ValueError("暂存文件冲突，未覆盖。") from None
        except (OSError, http.client.HTTPException):
            _cancelled(cancelled)
            if part in owned:
                _discard(part, owned.pop(part), roots)
            continue
        check_output(directory, roots)
        current = plain(part)
        if not current or not os.path.samestat(current, owned[part]):
            raise ValueError("暂存文件已改变。")
        target = directory / name
        if plain(target):
            raise ValueError(f"暂存文件冲突：{target}")
        part.rename(target)
        owned[target] = owned.pop(part)
        return
    raise ValueError(f"{name} 下载或校验失败，请检查网络和文件权限。")


def ensure_models(cfg, draft, progress=None, cancelled=None) -> Path:
    """目标不可由设置草稿指定。已有套件只验证，不修补或覆盖。"""
    target = paths.downloaded_models()
    roots = read_roots(cfg, draft)
    roots.add(paths.models_dir())
    override = paths.development_models()
    if override and dsh.readable(cfg, override):
        roots.add(override)
    _cancelled(cancelled)
    check_output(target, ())
    if plain(target):
        verify(target, cancelled)
        return target

    check_output(target.parent, roots)
    staging = target.with_name(uuid.uuid4().hex + ".partial")
    staging.mkdir(parents=True)
    identity = staging.stat()
    owned = {}
    try:
        for name, (size, urls) in config.MODEL_ASSETS.items():
            _fetch(staging, name, size, urls, progress, cancelled, roots, owned)
        verify(staging, cancelled)
        check_output(target.parent, roots)
        if plain(target):
            raise ValueError("下载期间目标目录已出现，未覆盖。")
        _cancelled(cancelled)
        staging.rename(target)
        return target
    finally:
        # 只回收本次临时文件。不递归，不跟随链接，也不修改文件属性。
        current = plain(staging)
        if current and os.path.samestat(current, identity):
            check_output(staging, roots)
            for path, info in owned.items():
                _discard(path, info, roots)
            if not any(staging.iterdir()):
                staging.rmdir()
