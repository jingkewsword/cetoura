# -*- coding: utf-8 -*-
"""关于窗口：版本与许可证入口。

许可证文本随程序一起分发：打包时由 build.ps1 用 ``--add-data`` 塞进 exe，
运行时从 ``sys._MEIPASS`` 读取；开发态则读项目根目录的同名文件。
这样即使分发的是单文件 exe，接收方也能在程序内读到许可证。

组件清单只有一处来源：``THIRD_PARTY.md``。这里不再复述，避免两份数据各自漂移。
"""

from __future__ import annotations

import sys
import tkinter as tk
from pathlib import Path
from tkinter import ttk

from . import __version__

RESOURCE_FILES = ("LICENSE", "THIRD_PARTY.md")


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


def _text_window(parent: tk.Misc, title: str, body: str) -> tk.Toplevel:
    win = tk.Toplevel(parent)
    win.title(title)
    win.geometry("760x560")
    frame = ttk.Frame(win, padding=8)
    frame.pack(fill="both", expand=True)

    text = tk.Text(frame, wrap="word", font=("Consolas", 9))
    scroll = ttk.Scrollbar(frame, orient="vertical", command=text.yview)
    text.configure(yscrollcommand=scroll.set)
    text.pack(side="left", fill="both", expand=True)
    scroll.pack(side="right", fill="y")

    text.insert("1.0", body or "（未找到该文件）")
    text.configure(state="disabled")
    return win


class AboutWindow(tk.Toplevel):
    def __init__(self, parent: tk.Misc | None = None):
        super().__init__(parent)
        self.title("关于 cetoura")
        self.resizable(False, False)
        # Windows 下 transient 会跟随宿主隐藏。托盘使用的 Tk 根窗口始终隐藏。
        if parent is not None and parent.winfo_viewable():
            self.transient(parent)

        body = ttk.Frame(self, padding=16)
        body.pack(fill="both", expand=True)

        ttk.Label(
            body,
            text=f"cetoura {__version__}",
            font=("Microsoft YaHei UI", 13, "bold"),
        ).pack(anchor="w")
        ttk.Label(
            body,
            text="本地快捷键听写 · 识别在本机 CPU 完成，不上传音频",
            foreground="#555",
        ).pack(anchor="w", pady=(2, 12))
        ttk.Label(
            body,
            text="以 MIT 许可发布。第三方组件的许可证与源码获取方式见「第三方说明」。",
            foreground="#555",
            wraplength=420,
            justify="left",
        ).pack(anchor="w", pady=(0, 12))

        actions = ttk.Frame(body)
        actions.pack(fill="x")
        ttk.Button(
            actions, text="查看 LICENSE", command=lambda: self._show("LICENSE")
        ).pack(side="left")
        ttk.Button(
            actions, text="查看第三方说明", command=lambda: self._show("THIRD_PARTY.md")
        ).pack(side="left", padx=(8, 0))
        ttk.Button(actions, text="关闭", command=self.destroy).pack(side="right")

    def _show(self, name: str) -> None:
        _text_window(self, name, read_resource(name))


def open_about(parent: tk.Misc | None = None) -> AboutWindow:
    if parent is not None:
        for child in parent.winfo_children():
            if isinstance(child, AboutWindow):
                child.deiconify()
                child.lift()
                return child
    window = AboutWindow(parent)
    window.lift()
    return window
