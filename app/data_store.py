"""主进程管理已知数据类别。界面不能指定路径。"""
import logging
from logging.handlers import RotatingFileHandler
import os
import re
from . import __version__, paths, privacy, dictation_stats
from .settings_tools import Question

_handler = None


def configure_log(cfg):
    global _handler
    logger = logging.getLogger()
    if _handler:
        logger.removeHandler(_handler)
        _handler.close()
        _handler = None
    if cfg.get("runtime_log", True) is not True:
        return
    try:
        path = paths.log_path()
        for suffix in ("", ".1", ".2", ".3"):
            privacy.ensure_safe(path.with_name(path.name + suffix))
        _handler = RotatingFileHandler(path, maxBytes=1048576, backupCount=3, encoding="utf8", delay=True)
        _handler.setFormatter(logging.Formatter(f"%(asctime)s {__version__} %(levelname)s %(message)s"))
        logger.addHandler(_handler)
    except (OSError, ValueError):
        logger.warning("运行日志不可用")


def categories(c):
    base = paths.settings_dir()
    logs = base / "logs"
    return {
        "runtime": ("运行日志", logs, c.cfg.get("runtime_log", True), r"app\.log(?:\.[123])?"),
        "timing": ("分段耗时", logs, c.cfg.get("log_timing"), r"timing\.jsonl(?:\.[123])?"),
        "vram": ("显存观察", logs, bool(getattr(getattr(getattr(c, "game", None), "watch", None), "session", None)), r"vram\.jsonl(?:\.1)?"),
        "diag": ("手动诊断", logs, None, r"diag-\d{8}-\d{6}\.txt"),
        "imported": ("旧版归集日志", logs / "imported", None, None),
        "archive": ("历史与语料", c.archive.base_dir, c.cfg.get("save_audio") or c.cfg.get("save_transcript"), None),
        "stats": ("听写统计", base, c.cfg.get("dictation_stats"), r"dictation-days\.json"),
    }


def files(c, key):
    _, folder, _, pattern = categories(c)[key]
    if key == "archive":
        return c.archive.managed_files()
    privacy.ensure_safe(folder)
    found = {}
    if folder.exists():
        def scan(directory):
            for path in directory.iterdir():
                if pattern and not re.fullmatch(pattern, path.name):
                    continue
                privacy.ensure_safe(path)
                if path.is_dir() and key == "imported":
                    scan(path)
                elif stamp := privacy.file_stamp(path):
                    found[path] = stamp
        scan(folder)
    return found


def inventory(c):
    rows = []
    for key, (name, folder, active, _) in categories(c).items():
        try:
            found = files(c, key)
            size = sum(s.size for s in found.values())
            info = f"{len(found)} 文件 · {size / 1048576:.2f} MiB"
        except (ValueError, OSError):
            info = "不可访问"
        state = "手动保留" if active is None else "记录中" if active else "已停记"
        rows.append(dict(key=key, name=name, path=str(folder), info=f"{state} · {info}"))
    return rows


def manage(c, values, answer):
    key = values.get("key")
    if key == "draft":
        if answer is None:
            raise Question("清除当前及待找回定稿、待重试录音和上一段整理缓存。保留手改预览和已保存的历史，不改剪贴板。", "清除缓存", c.session)
        if answer != c.session:
            raise ValueError("听写已变化，请重新确认。")
        forget(c)
        return
    label, folder, _, _ = categories(c)[key]
    if not values.get("open") and key == "vram" and c.game.watch.enabled:
        raise ValueError("请先停止显存观察。")
    if not values.get("open") and key == "timing" and c.cfg.get("log_timing"):
        raise ValueError("请先关闭记录分段耗时并应用。")
    if values.get("open"):
        privacy.ensure_safe(folder)
        folder.mkdir(parents=True, exist_ok=True)
        os.startfile(str(folder))
        return
    if key == "stats":
        dictation_stats.clear(answer)
        return
    found = files(c, key)
    if not found:
        raise ValueError("没有可清理的记录。")
    if answer is None:
        raise Question(f"清除{label}的 {len(found)} 个文件？共用目录的其他版本也会受影响，无法撤销。\n{folder}", "确认清除", found)
    if answer != found:
        raise ValueError("文件已变化，请重新确认。")
    runtime = key == "runtime"
    if runtime:
        configure_log({"runtime_log": False})
    try:
        for path, stamp in found.items():
            privacy.ensure_safe(path)
            if privacy.file_stamp(path) != stamp:
                raise ValueError("文件已变化，已停止。")
            path.unlink()
    finally:
        if runtime:
            configure_log(c.cfg)


def forget(c):
    c._unsent = ()
    c._receipt = 0
    c._confirm_repeat = None
    c.last_dictation = c.pending_text = c._pending_original = c._last_partial = c.last_output = ""
    for host in (getattr(c, "native_settings", None), getattr(c, "workbench", None)):
        if host:
            host.expire_draft(force=True)
    c._review_raw = c._llm_failure = c._retry_audio = None
    c._last_output_until = c._last_target = c._last_web_id = c._confirm_target = None
    if getattr(c.overlay, "stage", None) in ("audio_retry", "review_failure", "review_keys", "recovery", "copied", "keys", "copy_only", "paste_only"):
        c.overlay.hide_now()
    from . import tray
    tray.refresh_menu(c.tray)
