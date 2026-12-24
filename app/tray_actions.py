"""托盘快照只读内存。主线程收到选择时再检查一次，拒绝过期操作。"""
from __future__ import annotations

import ctypes
from dataclasses import dataclass
import logging
import time
from pathlib import Path

from . import cleanup, online_asr, pasteboard, unsent

log = logging.getLogger("cetoura")


@dataclass(frozen=True)
class Choice:
    action: str
    generation: tuple
    profile: str = ""


def profiles(cfg):
    # 未单独保存过方案的旧配置也有内置本地默认项。
    return {p["id"]: p for p in (online_asr.LOCAL, *cfg.get("asr_profiles", ()))}


def retry_available(c):
    audio = c._retry_audio
    return bool(audio and audio[0] > time.monotonic() and audio[4] is c.cfg
                and not online_asr.remote(c.cfg))


def choice(c, action, profile=""):
    token = (c.session, id(c.cfg))
    if action in ("copy_last", "review", "retry_audio", "start", "quit"):
        token += (c._delivery_id, id(c._retry_audio), retry_available(c))
    if action == "review":
        token += (id(c.workbench.process), id(c.workbench.review))
    if action.startswith("draft_"):
        token += (tuple(d.number for d in unsent.active(c)),)
    if action == "game_toggle":
        token += (c.game.enabled, c.game.pending)
    if action == "vram_toggle":
        token += (c.game.watch.enabled,)
    return Choice(action, token, profile)


def enabled(c, item):
    action = item.action
    if c.stopping or item != choice(c, action, item.profile):
        return False
    if action == "stop":
        return c.state == "recording"
    if action == "vram_toggle":
        return True
    if c._cli_job is not None or c.capturing_key:
        return False
    if action == "game_toggle":
        return c.game.available and (c.game.pending or not (c._loading and c._loading.is_alive()))
    if c.state != "idle":
        return False
    if action == "copy_last":
        return c.can_copy_last()
    if action == "draft_clear":
        return bool(unsent.active(c))
    if action in ("draft_copy", "draft_remove"):
        if not any(str(d.number) == item.profile for d in unsent.active(c)):
            return False
        if action == "draft_remove":
            return True
        # A queued Ctrl+V may still consume the clipboard. The earlier draft
        # must not replace an in-flight paste or retire its restore token.
        return (c.cfg.get("delivery_mode") != "keyboard" and c._temporary is None
                and time.monotonic() >= c._auto_paste_until)
    settings, work = c.native_settings, c.workbench
    if work.busy or settings.busy or settings.trial_cancel or settings.in_quick:
        return False
    if action == "retry_audio":
        return retry_available(c)
    if action == "start":
        return True
    if action in ("history", "review"):
        return (action == "history" or bool(c.last_dictation or work.review)) and not work.question
    if action in ("settings", "manage"):
        return action == "settings" or not settings.question
    if action == "open_meeting":
        return True
    # 两个 GPUI 进程都可能持有主进程看不到的草稿。
    if (settings.process is not None or work.process is not None or c._temporary is not None
            or c._partial_busy or c.game.pending or c.game._switching
            or (c._loading and c._loading.is_alive())):
        return False
    if action == "quit":
        return True
    if retry_available(c):
        return False
    if action == "profile":
        return (item.profile in profiles(c.cfg) and item.profile != online_asr.active(c.cfg)["id"]
                and not c.engine._retiring)
    if action == "release":
        return (not c._has_last_output() and bool(c.engine.loaded or c.engine.gpu
                                                  or c.engine._standby or c.engine._retiring))
    if action in ("load", "reload"):
        return (not online_asr.remote(c.cfg) and not c.engine._retiring
                and c.engine.loaded == (action == "reload"))
    return False


def _confirm(message):
    # MB_YESNO | MB_ICONWARNING | MB_DEFBUTTON2 | MB_SETFOREGROUND
    return ctypes.windll.user32.MessageBoxW(None, message, "鲸尾", 0x10134) == 6


def _switch(c, ident):
    from . import download, paths, settings_profiles

    active = profiles(c.cfg)[ident]
    cfg = cleanup.activate_profile(dict(c.cfg, asr_active=ident))
    if active["kind"] == "local":
        if Path(active.get("folder") or cfg["model_dir"]) == paths.downloaded_models():
            download.verify(paths.downloaded_models())
        if not online_asr.local_files(cfg):
            raise ValueError("本地模型或词表不可用，请检查听写方案。")
    else:
        online_asr.endpoint(active)
        if active["kind"] in online_asr.BAILIAN_KINDS and not active.get("key_ref"):
            raise ValueError("请在设置中补全听写 API Key。")
    settings_profiles.validate_active(cfg, active)
    c.apply_settings(cfg)


def _notice(c, text):
    # 不拿普通提示覆盖可补救浮窗。
    try:
        c.tray.notify(text, "鲸尾")
    except (OSError, RuntimeError):
        log.warning("托盘消息未显示")


def dispatch(c, item):
    action = item.action
    if not enabled(c, item):
        _notice(c, "状态已变化，请重新打开托盘菜单。")
        return
    try:
        if action in ("quit", "start") and (retry_available(c) or
                                            (action == "quit" and c._has_last_output())):
            message = ("退出会清除最近定稿和待重试录音，仍要退出吗？" if action == "quit"
                       else "开始新听写会丢弃待重试录音，仍要开始吗？")
            if not _confirm(message) or not enabled(c, item):
                return
        if action == "draft_clear":
            c._unsent = ()
        elif action == "draft_remove":
            unsent.discard(c, int(item.profile))
        elif action == "draft_copy":
            # An older draft must never authorize a paste for the newest segment.
            draft = next(d for d in unsent.active(c) if str(d.number) == item.profile)
            pasteboard.copy_final(draft.text)
            c._receipt = 0
            _notice(c, f"已复制第 {draft.number} 段定稿")
        elif action == "profile":
            _switch(c, item.profile)
        elif action == "copy_last" and retry_available(c):
            # 复制的是前一段，不覆盖新录音的补救浮窗或重试目标。
            _notice(c, "已复制此前定稿" if c._copy_text(c.last_output) else "复制失败，请重试。")
        elif action == "review" and c.workbench.process is not None and c.workbench.review:
            # 重发 review 会以最新听写替换工作台内尚未复制的内容。
            if not c.workbench.open():
                _notice(c, "无法返回当前整理窗口。")
        elif action == "manage":
            c.open_settings("engine")
        elif action in ("start", "stop"):
            c.handle("toggle", "tray")
        elif action in ("load", "reload"):
            if not online_asr.local_files(c.cfg):
                raise ValueError("本地模型或词表不可用，请检查听写方案。")
            if action == "reload":
                c.reload_model()
            else:
                c._begin_load()
        elif action == "release":
            c.engine.close()
            c.game.watch.refresh()
            _notice(c, "CUDA 仍在退出，请稍后重试。" if c.engine._retiring else "已释放本机模型")
        else:
            c.handle(action, None)
    except Exception as exc:
        log.warning("托盘操作 %s 失败：%s", action, type(exc).__name__)
        _notice(c, "操作失败，请检查听写方案与模型设置。" if action in ("profile", "load", "reload")
                else "操作失败，请稍后重试。")
