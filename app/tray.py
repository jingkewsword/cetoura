# -*- coding: utf-8 -*-
"""系统托盘图标与菜单。"""

from __future__ import annotations

import threading

from . import icon as icon_mod


def build(controller) -> object:
    import pystray

    # 某些受限环境（沙箱 / 低完整性进程）里 ChangeWindowMessageFilterEx 会抛
    # WinError 5，导致托盘创建失败；它只影响 explorer 重启后重新登记托盘，
    # 屏蔽掉不影响正常显示。
    try:
        from pystray._util import win32 as _w32

        _w32.ChangeWindowMessageFilterEx = lambda *a, **k: True
    except Exception:
        pass

    image = icon_mod.make_image(64)
    menu = pystray.Menu(
        pystray.MenuItem("开始 / 停止听写", lambda: controller.post("toggle", "tray"), default=True),
        pystray.MenuItem("复制上一段定稿", lambda: controller.post("copy_last"),
                         enabled=lambda _: controller.can_copy_last()),
        pystray.MenuItem("重试本机识别", lambda: controller.post("retry_audio"),
                         enabled=lambda _: bool(controller.state == "idle" and getattr(controller, "_retry_audio", None))),
        pystray.MenuItem("听写历史…", lambda: controller.post("history")),
        pystray.MenuItem("整理上一段…", lambda: controller.post("review")),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("管理个人词库", lambda: controller.post("open_dict")),
        pystray.MenuItem("打开日志", lambda: controller.post("open_log")),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("生成诊断报告", lambda: controller.post("diag")),
        pystray.MenuItem("以管理员身份重启", lambda: controller.post("elevate")),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("重新加载模型", lambda: controller.post("reload_model")),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem(lambda _: controller.game.watch.label, lambda: controller.post("vram_toggle"),
                         checked=lambda _: controller.game.watch.enabled),
        pystray.MenuItem(lambda _: controller.game.menu_label, lambda: controller.post("game_toggle"),
                         checked=lambda _: controller.game.enabled,
                         enabled=lambda _: controller.game.available),
        pystray.MenuItem("设置…", lambda: controller.post("settings")),
        pystray.MenuItem("关于鲸尾", lambda: controller.post("about")),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("退出", lambda: controller.post("quit")),
    )
    tray = pystray.Icon("cetoura", image, "cetoura · 待命", menu)
    controller.tray = tray
    return tray


def start(tray: object) -> None:
    threading.Thread(target=tray.run, daemon=True).start()


def refresh_menu(tray) -> None:
    if tray is not None:
        try:
            tray.update_menu()
        except (OSError, RuntimeError):
            # Explorer 或托盘退出不应影响听写；执行复制时仍会重新验证。
            pass


def set_state(tray, recording: bool, text: str | None = None) -> None:
    try:
        tray.icon = icon_mod.make_image(64, recording=recording)
        tray.title = "cetoura · " + ("录音中" if recording else "待命")
        if text:
            tray.title = f"cetoura · {text[:40]}"
    except Exception:
        pass
    refresh_menu(tray)
