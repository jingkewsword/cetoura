# -*- coding: utf-8 -*-
"""胶囊浮窗 v2：Windows 分层窗口 + PIL 超采样渲染。

修复 v1 的三个问题：
  1. 弹跳：v1 每帧调用 SetWindowPos 没带 SWP_NOMOVE，把窗口挪到了 (0,0)。
     现在只用 UpdateLayeredWindow 定位，不再单独移动窗口。
  2. 锯齿：v1 直接 1x 画圆角矩形（PIL 不做抗锯齿）。现在按 3 倍超采样绘制后
     用 LANCZOS 缩回，边缘是真正的抗锯齿；另加柔和投影。
  3. 帧率：只重画变化的部分（音量条），基础胶囊按尺寸缓存。
"""

from __future__ import annotations

import ctypes
import threading
import time
from ctypes import wintypes

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32

WS_EX_LAYERED = 0x00080000
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOPMOST = 0x00000008
WS_POPUP = 0x80000000
ULW_ALPHA = 0x00000002
AC_SRC_OVER = 0x00
AC_SRC_ALPHA = 0x01
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010

WM_DESTROY = 0x0002
WM_LBUTTONDOWN = 0x0201

PILL = (28, 28, 34, 255)
BORDER = (66, 66, 78, 255)
TEXT = (243, 244, 247, 255)
DIM = (154, 160, 170, 255)
BTN_BG = (46, 46, 54, 255)
BTN_BG_HOVER = (62, 62, 72, 255)
ACCENT = (82, 142, 255, 255)
OK_GREEN = (52, 211, 126, 255)

H = 54            # 胶囊高度
PAD = 16          # 左右内边距
BTN_R = 13        # 按钮半径
BARS_W = 22
MARGIN = 14       # 投影留白
SS = 3            # 超采样倍数


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT), ("style", wintypes.UINT),
        ("lpfnWndProc", ctypes.c_void_p), ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON), ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH), ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR), ("hIconSm", wintypes.HICON),
    ]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte)]


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class SIZE(ctypes.Structure):
    _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
                ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD)]


WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_longlong, wintypes.HWND, wintypes.UINT,
                             wintypes.WPARAM, wintypes.LPARAM)

user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.DefWindowProcW.restype = ctypes.c_ssize_t
user32.CreateWindowExW.restype = wintypes.HWND
user32.UpdateLayeredWindow.argtypes = [
    wintypes.HWND, wintypes.HDC, ctypes.POINTER(POINT), ctypes.POINTER(SIZE),
    wintypes.HDC, ctypes.POINTER(POINT), wintypes.COLORREF,
    ctypes.POINTER(BLENDFUNCTION), wintypes.DWORD]
user32.UpdateLayeredWindow.restype = wintypes.BOOL


def _font(size: int):
    """微软雅黑优先，其次退到系统里任意可用中文字体。

    不写死盘符：Windows 目录取 ``%WINDIR%``，装系统盘不在 C: 也能用。
    """
    import os
    from pathlib import Path

    fonts = Path(
        os.environ.get("SystemRoot") or os.environ.get("WINDIR") or "."
    ) / "Fonts"
    for name in ("msyh.ttc", "msyh.ttf", "simhei.ttf", "simsun.ttc"):
        candidate = fonts / name
        if not candidate.exists():
            continue
        try:
            return ImageFont.truetype(str(candidate), size)
        except Exception:
            continue
    return ImageFont.load_default()


class PillWindow:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.on_cancel = lambda: None
        self.on_confirm = lambda: None
        self._lock = threading.Lock()
        self._state = "idle"
        self._text = ""
        self._level = 0.0
        self._phase = 0
        self._visible = False
        self._dirty = True
        self._width = 0
        self._size = (200, H + 2 * MARGIN)
        self._hide_at = 0.0
        self._hwnd = None
        self._thread = None
        self._running = False
        self._font = _font(17)
        self._small = _font(12)
        self._cache: dict = {}
        self._wndproc_ref = WNDPROC(self._wndproc)
        self._class_name = f"cetouraPill_{int(time.time() * 1000) % 100000}"

    # -- 生命周期 ------------------------------------------------------
    def start(self) -> bool:
        if self._thread is not None:
            return self._hwnd is not None
        ready = threading.Event()
        self._running = True
        self._thread = threading.Thread(target=self._run, args=(ready,), daemon=True)
        self._thread.start()
        ready.wait(3.0)
        return self._hwnd is not None

    def _run(self, ready: threading.Event) -> None:
        try:
            hinst = ctypes.windll.kernel32.GetModuleHandleW(None)
            wc = WNDCLASSEXW()
            wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
            wc.lpfnWndProc = ctypes.cast(self._wndproc_ref, ctypes.c_void_p)
            wc.hInstance = hinst
            wc.hCursor = user32.LoadCursorW(None, 32512)
            wc.lpszClassName = self._class_name
            if not user32.RegisterClassExW(ctypes.byref(wc)):
                ready.set()
                return
            w, h = self._size
            x, y = self._position(w, h)
            ex = WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_TOPMOST
            self._hwnd = user32.CreateWindowExW(
                ex, self._class_name, "cetoura", WS_POPUP,
                x, y, w, h, None, None, hinst, None)
            if not self._hwnd:
                ready.set()
                return
            ready.set()
            last = 0.0
            while self._running:
                msg = wintypes.MSG()
                while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                    user32.TranslateMessage(ctypes.byref(msg))
                    user32.DispatchMessageW(ctypes.byref(msg))
                now = time.time()
                if self._state == "listening" and now - last > 0.07:
                    self._phase = (self._phase + 1) % 8
                    last = now
                    with self._lock:
                        self._dirty = True
                if self._hide_at and now >= self._hide_at:
                    self._hide_at = 0.0
                    self._apply_visible(False)
                if self._dirty:
                    self._dirty = False
                    self._render_frame()
                time.sleep(0.008)
        except Exception:
            import logging

            logging.getLogger("cetoura").exception("胶囊窗创建失败")
        finally:
            try:
                if self._hwnd:
                    user32.DestroyWindow(self._hwnd)
            except Exception:
                pass
            self._hwnd = None

    def destroy(self) -> None:
        self._running = False
        if self._thread is not None:
            self._thread.join(1.5)
            self._thread = None

    # -- 窗口过程 ------------------------------------------------------
    def _wndproc(self, hwnd, msg, wparam, lparam):  # noqa: ANN001
        try:
            if msg == WM_LBUTTONDOWN:
                x = ctypes.c_short(lparam & 0xFFFF).value - MARGIN
                w = self._width
                cx_l = PAD + BTN_R
                cx_r = w - PAD - BTN_R
                r = BTN_R + 6
                # 只在按钮圆内响应，避免点到投影/边缘误触发
                if cx_l - r <= x <= cx_l + r:
                    self.on_cancel()
                elif cx_r - r <= x <= cx_r + r:
                    self.on_confirm()
                elif 0 <= x <= w and self._state == "idle":
                    self.hide_now()
                return 0
        except Exception:
            pass
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    # -- 对外状态 ------------------------------------------------------
    def start_listening(self) -> None:
        with self._lock:
            self._state, self._text, self._visible = "listening", "", True
            self._hide_at, self._dirty = 0.0, True
        self._apply_visible(True)

    def set_text(self, text: str, final: bool = False, state: str = "listening") -> None:
        with self._lock:
            self._text, self._state, self._visible = (text or "").strip(), state, True
            self._hide_at, self._dirty = 0.0, True
        self._apply_visible(True)

    def set_level(self, level: float) -> None:
        self._level = max(0.0, min(1.0, float(level)))

    def show_busy(self) -> None:
        with self._lock:
            self._state, self._text, self._visible = "busy", "", True
            self._hide_at, self._dirty = 0.0, True
        self._apply_visible(True)

    def show_confirm(self, text: str) -> None:
        self.set_text(text, state="confirm")

    def flash(self, text: str) -> None:
        with self._lock:
            self._state, self._text, self._visible = "idle", (text or "").strip(), True
            self._dirty = True
        self._apply_visible(True)
        self.hide_after(1.6)

    def hide_after(self, seconds: float | None = None) -> None:
        delay = float(seconds if seconds is not None else self.cfg.get("overlay_hold_seconds", 3.0))
        self._hide_at = time.time() + max(0.2, delay)

    def hide_now(self) -> None:
        self._hide_at = 0.0
        self._apply_visible(False)

    def is_visible(self) -> bool:
        return self._visible

    # -- 几何 ----------------------------------------------------------
    def _apply_visible(self, visible: bool) -> None:
        self._visible = visible
        if self._hwnd:
            user32.ShowWindow(self._hwnd, 8 if visible else 0)

    def _position(self, w: int, h: int) -> tuple[int, int]:
        sw = user32.GetSystemMetrics(0)
        sh = user32.GetSystemMetrics(1)
        return (sw - w) // 2, sh - h - 96

    def _max_text_width(self) -> int:
        return min(620, max(240, user32.GetSystemMetrics(0) - 340))

    def _prepare(self, text: str) -> tuple[str, float]:
        text = (text or "").strip()
        if not text:
            return "", 0.0
        max_w = self._max_text_width()
        width = self._font.getlength(text)
        if width <= max_w:
            return text, width
        s = text
        while s and self._font.getlength("…" + s) > max_w:
            s = s[1:]
        s = "…" + s
        return s, self._font.getlength(s)

    def _width_for(self, text_w: float, state: str) -> int:
        text_x = PAD + 2 * BTN_R + 10
        bars = (10 + BARS_W) if state in ("listening", "busy") else 0
        return int(text_x + text_w + bars + 10 + 2 * BTN_R + PAD)

    # -- 渲染 ----------------------------------------------------------
    def _base(self, w: int, state: str) -> Image.Image:
        """超采样绘制胶囊本体（含投影、按钮），返回 1x 图。"""
        key = (w, state)
        cached = self._cache.get(key)
        if cached is not None:
            return cached

        W, Ht = w + 2 * MARGIN, H + 2 * MARGIN
        big = Image.new("RGBA", (W * SS, Ht * SS), (0, 0, 0, 0))
        d = ImageDraw.Draw(big)

        def box(x1, y1, x2, y2):
            return [(x1 + MARGIN) * SS, (y1 + MARGIN) * SS,
                    (x2 + MARGIN) * SS, (y2 + MARGIN) * SS]

        # 投影
        shadow = Image.new("RGBA", big.size, (0, 0, 0, 0))
        sd = ImageDraw.Draw(shadow)
        sd.rounded_rectangle(box(0, 3, w - 1, H - 1), radius=(H // 2 - 1) * SS,
                             fill=(0, 0, 0, 110))
        shadow = shadow.filter(ImageFilter.GaussianBlur(7 * SS // 2))
        big = Image.alpha_composite(big, shadow)
        d = ImageDraw.Draw(big)

        # 胶囊
        d.rounded_rectangle(box(0, 0, w - 1, H - 1), radius=(H // 2 - 1) * SS,
                            fill=PILL, outline=BORDER, width=max(1, SS // 2))

        cy = H // 2
        cx_l, cx_r = PAD + BTN_R, w - PAD - BTN_R
        # 左：取消
        d.ellipse(box(cx_l - BTN_R, cy - BTN_R, cx_l + BTN_R, cy + BTN_R), fill=BTN_BG)
        lw = max(2, int(1.8 * SS))
        d.line([(cx_l - 4.5 + MARGIN) * SS, (cy - 4.5 + MARGIN) * SS,
                (cx_l + 4.5 + MARGIN) * SS, (cy + 4.5 + MARGIN) * SS], fill=TEXT, width=lw)
        d.line([(cx_l - 4.5 + MARGIN) * SS, (cy + 4.5 + MARGIN) * SS,
                (cx_l + 4.5 + MARGIN) * SS, (cy - 4.5 + MARGIN) * SS], fill=TEXT, width=lw)
        # 右：确认
        ok = state == "confirm"
        d.ellipse(box(cx_r - BTN_R, cy - BTN_R, cx_r + BTN_R, cy + BTN_R),
                  fill=OK_GREEN if ok else BTN_BG)
        d.line([(cx_r - 5 + MARGIN) * SS, (cy + MARGIN) * SS,
                (cx_r - 1 + MARGIN) * SS, (cy + 4 + MARGIN) * SS,
                (cx_r + 6 + MARGIN) * SS, (cy - 4 + MARGIN) * SS],
               fill=(255, 255, 255, 255) if ok else DIM, width=lw, joint="curve")

        img = big.resize((W, Ht), Image.LANCZOS)
        self._cache[key] = img
        if len(self._cache) > 40:
            self._cache.clear()
            self._cache[key] = img
        return img

    def _render_frame(self) -> None:
        with self._lock:
            state, text, phase, level = self._state, self._text, self._phase, self._level
        shown, shown_w = self._prepare(text)
        w = max(176, self._width_for(shown_w, state))
        img = self._base(w, state).copy()
        d = ImageDraw.Draw(img)
        x_text = PAD + 2 * BTN_R + 10 + MARGIN
        cy = H // 2 + MARGIN
        if shown:
            d.text((x_text, cy), shown, font=self._font, fill=TEXT, anchor="lm")
        tx = x_text + (shown_w + 10 if shown else 0)
        if state == "listening":
            wobble = [0.30, 0.65, 1.0, 0.55, 0.30, 0.5, 0.8, 0.4]
            for i in range(4):
                amp = 0.30 + (level * 1.5) * wobble[(phase + i * 2) % 8]
                bh = max(3, min(17, int(12 * amp)))
                bx = tx + i * 6
                d.rounded_rectangle([bx, cy - bh // 2, bx + 3, cy + bh // 2],
                                    radius=1, fill=ACCENT)
        elif state == "busy":
            d.text((tx, cy), "识别中…", font=self._small, fill=DIM, anchor="lm")

        self._width = w
        self._size = (w + 2 * MARGIN, H + 2 * MARGIN)
        self._blit(img)
        return img

    def _blit(self, img: Image.Image) -> None:
        if not self._hwnd:
            return
        arr = np.array(img, dtype=np.uint8, copy=True)
        alpha = arr[:, :, 3:4].astype(np.float32) / 255.0
        arr[:, :, :3] = (arr[:, :, :3].astype(np.float32) * alpha).astype(np.uint8)
        data = arr.tobytes()
        w, h = img.size

        screen = user32.GetDC(0)
        mem = gdi32.CreateCompatibleDC(screen)
        bi = BITMAPINFOHEADER()
        bi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bi.biWidth = w
        bi.biHeight = -h
        bi.biPlanes = 1
        bi.biBitCount = 32
        bits = ctypes.c_void_p()
        hbmp = gdi32.CreateDIBSection(screen, ctypes.byref(bi), 0, ctypes.byref(bits), None, 0)
        if hbmp:
            ctypes.memmove(bits, data, len(data))
            old = gdi32.SelectObject(mem, hbmp)
            pos = POINT(*self._position(w, h))
            size = SIZE(w, h)
            src = POINT(0, 0)
            blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
            # 只更新内容与位置；不要再单独 SetWindowPos（v1 的弹跳就是这么来的）
            user32.UpdateLayeredWindow(self._hwnd, screen, ctypes.byref(pos),
                                       ctypes.byref(size), mem, ctypes.byref(src),
                                       0, ctypes.byref(blend), ULW_ALPHA)
            gdi32.SelectObject(mem, old)
            gdi32.DeleteObject(hbmp)
        gdi32.DeleteDC(mem)
        user32.ReleaseDC(0, screen)
