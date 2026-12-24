# -*- coding: utf-8 -*-
"""系统托盘图标与菜单。"""

from __future__ import annotations

import threading

from . import icon as icon_mod, online_asr, tray_actions, unsent


def _label(profile):
    name = " ".join(str(profile.get("name") or "未命名").split()).replace("&", "&&")
    kind = "本机" if profile["kind"] == "local" else "在线"
    return f"{name}（{kind}）"


def menu_for(c):
    import pystray

    menu, item = pystray.Menu, pystray.MenuItem

    def command(label, action, profile="", checked=None):
        request = tray_actions.choice(c, action, profile)
        allowed = tray_actions.enabled(c, request)

        def select():
            if allowed:
                if action == "open_meeting":
                    c.post("open_meeting")
                else:
                    c.post("tray_action", request)

        return item(label, select, enabled=allowed, default=action in ("start", "stop"),
                    checked=None if checked is None else lambda _: checked, radio=action == "profile")

    rows = []
    cfg = c.cfg
    retry = tray_actions.retry_available(c)
    if retry:
        retry_item = command("重试本机识别（刚才的录音）", "retry_audio")
        if retry_item.enabled:
            rows.append(retry_item)
    review = "整理此前原稿…" if retry else "整理上一段…"
    if c.workbench.process is not None and c.workbench.review:
        review = "返回整理工作台…"
    rows.extend((
        command("复制此前定稿" if retry else "复制上一段定稿", "copy_last"),
        command(review, "review"),
        command("听写历史…", "history"),
        command("会议…", "open_meeting"),
        menu.SEPARATOR,
        command("停止听写", "stop") if c.state == "recording" else command("开始听写", "start"),
    ))
    drafts = unsent.active(c)
    if drafts:
        entries = []
        for draft in drafts:
            key = str(draft.number)
            entries.append(item(draft.label, menu(
                command("复制这段（替换剪贴板）", "draft_copy", key),
                command("仅移出找回列表", "draft_remove", key))))
        entries.extend((menu.SEPARATOR, command("清空找回列表（保留上一段）", "draft_clear")))
        rows.insert(1 if not retry else 2, item(f"找回定稿 · {len(drafts)} 条（3 分钟内）", menu(*entries)))
    active = online_asr.active(cfg)
    choices = [command(_label(p), "profile", ident, ident == active["id"])
               for ident, p in tray_actions.profiles(cfg).items()]
    choices.extend((menu.SEPARATOR, command("管理方案…", "manage")))
    rows.append(item("切换方案 · " + _label(active), menu(*choices)))
    models = menu(
        command("重新加载模型", "reload") if c.engine.loaded else command("加载模型", "load"),
        command("释放本机模型", "release"),
        menu.SEPARATOR,
        command(c.game.menu_label, "game_toggle", checked=c.game.enabled),
        command(c.game.watch.label, "vram_toggle", checked=c.game.watch.enabled),
    )
    rows.extend((item("本机模型", models), menu.SEPARATOR,
                 command("设置…", "settings"), command("退出", "quit")))
    return menu(*rows)


def build(controller) -> object:
    import pystray
    from pystray._util import win32

    # 低完整性环境可能禁止更改消息过滤器，仍允许显示托盘。
    win32.ChangeWindowMessageFilterEx = lambda *a, **k: True

    class TrayIcon(pystray.Icon):
        # pystray 0.19.5 的 Win32 后端缓存 HMENU。只在托盘线程、弹出前
        # 重建它，避免后台状态更新在 TrackPopupMenuEx 中销毁正在使用的句柄。
        _menu_handle = None
        _tracking = False

        def _update_menu(self):
            pass

        def _on_notify(self, wparam, lparam):
            if lparam == win32.WM_LBUTTONUP:
                action = "stop" if controller.state == "recording" else "start"
                controller.post("tray_action", tray_actions.choice(controller, action))
                return
            if lparam != win32.WM_RBUTTONUP:
                return super()._on_notify(wparam, lparam)
            if self._tracking:
                return
            self._tracking = True
            try:
                self.menu = menu_for(controller)
                super()._update_menu()
                return super()._on_notify(wparam, lparam)
            finally:
                self._tracking = False

    tray = TrayIcon("cetoura", icon_mod.make_image(64), "cetoura · 待命")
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
