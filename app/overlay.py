# -*- coding: utf-8 -*-
"""屏幕底部听写胶囊（tkinter + Canvas 自绘，圆角、置顶、不抢焦点）。

胶囊样式：左侧 ✕ 取消、中间实时文字 + 音量条、右侧 ✓ 确认。
"""

from __future__ import annotations

import ctypes
import tkinter as tk
from tkinter import font as tkfont

from . import winutil

GWL_EXSTYLE = -20
WS_EX_NOACTIVATE = 0x0800_0000
WS_EX_TOOLWINDOW = 0x0000_0080

KEY = "#ff00fe"          # 透明色键（不会被绘制到屏幕上）
PILL = "#1b1b20"
PILL_BORDER = "#33333a"
TEXT = "#f2f3f5"
DIM = "#9aa0aa"
BTN_BG = "#2c2c33"
BTN_BG_HOVER = "#3a3a44"
ACCENT = "#4f8cff"
REC = "#ff5f57"
OK = "#3ddc84"

FONT_FAMILY = "Microsoft YaHei UI"
H = 56
R = 28
PAD = 18
BTN_R = 14
BARS_W = 24


def _nofocus(win: tk.Toplevel) -> None:
    win.update_idletasks()
    try:
        user32 = ctypes.windll.user32
        hwnd = win.winfo_id()
        parent = user32.GetParent(hwnd)
        hwnd = parent or hwnd
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE,
                              style | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW)
    except Exception:
        pass


def _round_rect(cv: tk.Canvas, x1, y1, x2, y2, r, **kw):
    pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
           x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return cv.create_polygon(pts, smooth=True, **kw)


class Overlay:
    def __init__(self, root: tk.Tk, cfg: dict):
        self.root = root
        self.cfg = cfg
        self._area = winutil.active_work_area()
        self.win: tk.Toplevel | None = None
        self.canvas: tk.Canvas | None = None
        self.state = "idle"       # idle / listening / busy / confirm / flash
        self.text = ""
        self._display_text = ""
        self._display_w = 0
        self.level = 0.0
        self._hide_job = None
        self._anim_job = None
        self._width = 0
        self._phase = 0
        # 由 Controller 注入
        self.on_cancel = lambda: None
        self.on_confirm = lambda: None
        self._font = None

    # -- 构建 ----------------------------------------------------------
    def _build(self) -> None:
        win = tk.Toplevel(self.root)
        win.withdraw()
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg=KEY)
        try:
            win.attributes("-transparentcolor", KEY)
        except Exception:
            win.configure(bg=PILL)

        self.canvas = tk.Canvas(win, bg=KEY, highlightthickness=0, bd=0, height=H)
        self.canvas.pack(fill="both", expand=True)
        self._font = tkfont.Font(family=FONT_FAMILY, size=13)
        self._font_small = tkfont.Font(family=FONT_FAMILY, size=10)

        self.canvas.tag_bind("cancel", "<Button-1>", lambda _e: self.on_cancel())
        self.canvas.tag_bind("confirm", "<Button-1>", lambda _e: self.on_confirm())
        for tag in ("btn_cancel_bg", "btn_confirm_bg"):
            self.canvas.tag_bind(tag, "<Enter>",
                                 lambda _e: self.canvas.itemconfig(tk.CURRENT if False else _e.widget.find_withtag("current")[0], fill=BTN_BG_HOVER))
        self.win = win
        _nofocus(win)

    def _max_text_width(self) -> int:
        sw = self._area[2] - self._area[0]
        return min(640, max(240, sw - 320))

    def _prepare_text(self, text: str) -> tuple[str, int]:
        """超长时保留末尾（用户更关心刚说的话），前面加省略号。"""
        text = (text or "").strip()
        if not text:
            return "", 0
        max_w = self._max_text_width()
        if self._font.measure(text) <= max_w:
            return text, self._font.measure(text)
        s = text
        while s and self._font.measure("…" + s) > max_w:
            s = s[1:]
        s = "…" + s
        return s, self._font.measure(s)

    def _size_for(self, text_w: int) -> int:
        text_x = PAD + 2 * BTN_R + 12
        bars = (12 + BARS_W) if self.state == "listening" else 0
        return int(text_x + text_w + bars + 12 + 2 * BTN_R + PAD)

    # -- 绘制 ----------------------------------------------------------
    def _draw(self) -> None:
        cv = self.canvas
        w = int(self._width or self._size_for(self._display_w))
        cv.delete("all")

        _round_rect(cv, 1, 1, w - 1, H - 1, R - 1, fill=PILL, outline=PILL_BORDER, width=1)

        cx_l = PAD + 14
        cx_r = w - PAD - 14
        cy = H // 2
        # 左：取消
        cv.create_oval(cx_l - 14, cy - 14, cx_l + 14, cy + 14, fill=BTN_BG,
                       outline="", tags=("cancel", "btn_cancel_bg"))
        cv.create_line(cx_l - 5, cy - 5, cx_l + 5, cy + 5, fill=TEXT, width=2, tags=("cancel",))
        cv.create_line(cx_l - 5, cy + 5, cx_l + 5, cy - 5, fill=TEXT, width=2, tags=("cancel",))

        # 右：确认（录音中=结束并识别；等待确认=插入）
        color = OK if self.state == "confirm" else BTN_BG
        cv.create_oval(cx_r - 14, cy - 14, cx_r + 14, cy + 14, fill=color,
                       outline="", tags=("confirm", "btn_confirm_bg"))
        cv.create_line(cx_r - 6, cy, cx_r - 1, cy + 5, cx_r + 7, cy - 5,
                       fill=TEXT if self.state == "confirm" else DIM, width=2, tags=("confirm",))

        # 中间：文字（长文本保留末尾，前面加省略号）
        x_text = PAD + 2 * BTN_R + 12
        shown, shown_w = self._display_text, self._display_w
        if shown:
            wrap = self.state == "flash" and shown_w < self._font.measure(shown)
            cv.create_text(x_text, cy, text=shown, anchor="w", fill=TEXT,
                           font=self._font_small if wrap else self._font,
                           width=shown_w if wrap else 0)

        # 音量条（跟着文字右侧走）
        tx = x_text + (shown_w + 12 if shown else 0)
        if self.state == "listening":
            self._draw_bars(cv, tx, cy)
        elif self.state == "busy":
            cv.create_text(tx, cy, text="识别中…", anchor="w", fill=DIM, font=self._font_small)

    def _draw_bars(self, cv: tk.Canvas, x: int, cy: int) -> None:
        base = min(max(self.level, 0.0), 1.0)
        for i in range(4):
            phase = (self._phase + i * 2) % 8
            wobble = [0.35, 0.7, 1.0, 0.6, 0.35, 0.55, 0.85, 0.45][phase]
            h = 4 + int(14 * base * wobble)
            bx = x + i * 6
            cv.create_rectangle(bx, cy - h // 2, bx + 3, cy + h // 2,
                                fill=ACCENT, outline="")

    def _animate(self) -> None:
        if self.win is None or self.state != "listening":
            self._anim_job = None
            return
        self._phase = (self._phase + 1) % 8
        self._draw()
        self._anim_job = self.win.after(90, self._animate)

    # -- 布局 ----------------------------------------------------------
    def _place(self, width: int) -> None:
        assert self.win is not None
        left, top, right, bottom = self._area
        sw = right - left
        w = max(180, min(width, sw - 120))
        self._width = w
        x = left + (sw - w) // 2
        y = max(top, bottom - H - 70)
        self.win.geometry(f"{w}x{H}+{x}+{y}")
        self.canvas.configure(width=w, height=H)

    def _show_window(self) -> None:
        assert self.win is not None
        self._cancel_hide()
        self._place(self._size_for(self._display_w))
        self.win.deiconify()
        self.win.attributes("-topmost", True)
        self.win.update_idletasks()
        self._draw()

    # -- 对外状态 ------------------------------------------------------
    def start_listening(self) -> None:
        self._area = winutil.active_work_area()
        if not self.cfg.get("overlay_enabled", True):
            return
        if self.win is None:
            self._build()
        self.state = "listening"
        self.text = ""
        self._display_text, self._display_w = "", 0
        self.level = 0.0
        self._show_window()
        if self._anim_job is None:
            self._animate()

    def set_text(self, text: str, final: bool = False, state: str = "listening") -> None:
        self.text = text.strip()
        self.state = state
        if self.win is None:
            return
        self._display_text, self._display_w = self._prepare_text(self.text)
        if self.win.state() == "withdrawn":
            self._show_window()
        else:
            self._place(self._size_for(self._display_w))
        self._draw()

    def set_level(self, level: float) -> None:
        self.level = level

    def show_busy(self) -> None:
        self.state = "busy"
        self.text = ""
        if self.win is None:
            self._build()
        self._show_window()

    def show_confirm(self, text: str) -> None:
        self.state = "confirm"
        self.set_text(text, state="confirm")

    def flash(self, text: str, color: str = TEXT) -> None:
        """提示一句话然后自动消失。"""
        if self.win is None:
            self._build()
        self.state = "flash"
        self.text = text
        self._display_text = " ".join(text.splitlines())
        room = max(120, self._area[2] - self._area[0] - 240)
        self._display_w = min(room, self._font.measure(self._display_text))
        self._show_window()
        self._draw()
        self.hide_after(1.6)

    def hide_after(self, seconds: float | None = None) -> None:
        delay = float(seconds if seconds is not None else self.cfg.get("overlay_hold_seconds", 3.0))
        self._cancel_hide()
        if self.win is None:
            return
        self._hide_job = self.win.after(int(delay * 1000), self.hide_now)

    def hide_now(self) -> None:
        self._cancel_hide()
        self.state = "idle"
        if self.win is not None:
            self.win.withdraw()

    def destroy(self) -> None:
        self._cancel_hide()
        if self.win is not None:
            try:
                self.win.destroy()
            except Exception:
                pass
            self.win = None

    def _cancel_hide(self) -> None:
        if self._hide_job is not None and self.win is not None:
            try:
                self.win.after_cancel(self._hide_job)
            except Exception:
                pass
        self._hide_job = None
