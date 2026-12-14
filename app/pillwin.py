# -*- coding: utf-8 -*-
"""不抢焦点的 Win32 分层浮窗。采集线程只更新目标，窗口线程负责插值和绘制。"""

from __future__ import annotations

import ctypes
import math
import threading
import time
from ctypes import wintypes

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from . import winutil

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
        self._area = winutil.active_work_area()
        self.on_cancel = lambda: None
        self.on_confirm = lambda: None
        self._lock = threading.Lock()
        self._state = "idle"
        self._text = ""
        self._level = 0.0
        self._alpha = 0.0
        self._shown = False
        self._wake = threading.Event()
        self._previous = None
        self._frame_at = 0.0
        self._text_at = 0.0
        self._visual_level = 0.0
        self._animated_width = 148.0
        self._label = None
        self._old_label = None
        self._label_start = 0
        self._old_origin = 0
        self._scroll = self._destination = self._velocity = 0.
        self._last_base = None
        self._visible = False
        self._dirty = True
        self._width = 0
        self._size = (200, H + 2 * MARGIN)
        self._hide_at = 0.0
        self._fade_end = 0.0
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
            while self._running:
                msg = wintypes.MSG()
                while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                    user32.TranslateMessage(ctypes.byref(msg))
                    user32.DispatchMessageW(ctypes.byref(msg))
                now = time.monotonic()
                with self._lock:
                    active = self._visible or self._shown
                    self._wake.clear()
                if not active:
                    self._wake.wait(0.15)
                    continue
                if (self._dirty or self._state == "listening" or not self._visible
                        or (self._hide_at and now >= self._hide_at) or self._animating(now)):
                    self._render_frame(now)
                self._wake.wait(max(0, 1 / 60 - (time.monotonic() - now)))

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
        self._wake.set()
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
                elif 0 <= x <= w and self._state in ("idle", "flash"):
                    self.hide_now()
                return 0
        except Exception:
            pass
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    # -- 对外状态 ------------------------------------------------------
    def start_listening(self) -> None:
        with self._lock:
            self._area = winutil.active_work_area()
            self._level = 0
        self.set_text("")

    def set_text(self, text: str, final: bool = False, state: str = "listening") -> None:
        with self._lock:
            self._text, self._state = (text or "").strip(), state
            self._visible = self.cfg.get("overlay_enabled", True) or state == "confirm"
            self._fade_end = self._hide_at = 0.0
            self._dirty = True
        self._wake.set()

    def set_level(self, level: float) -> None:
        self._level = max(0.0, min(1.0, float(level)))

    def show_busy(self) -> None:
        self.set_text("识别中…", state="busy")

    def show_confirm(self, text: str) -> None:
        self.set_text(text, state="confirm")

    def flash(self, text: str) -> None:
        with self._lock:
            self._state, self._text, self._visible = "flash", text.strip(), True
            self._hide_at = time.monotonic() + 1.6
            self._fade_end = 0.0
            self._dirty = True
        self._wake.set()

    def hide_after(self, seconds: float | None = None) -> None:
        delay = float(seconds if seconds is not None else self.cfg.get("overlay_hold_seconds", 3.0))
        with self._lock:
            self._hide_at = time.monotonic() + max(0., delay)
            # 短提示按总时长计，淡出也必须在截止时间内完成。
            self._fade_end = self._hide_at if delay <= .2 else 0.
            if self._fade_end:
                self._hide_at -= min(.08, max(0., delay) / 2)
        self._wake.set()

    def hide_now(self) -> None:
        with self._lock:
            self._fade_end = self._hide_at = 0.0
            self._visible = False
        self._wake.set()

    def is_visible(self) -> bool:
        return self._shown

    def _animating(self, now: float) -> bool:
        return (self._alpha < 1 or now - self._text_at < .32
                or self._scroll != self._destination
                or abs(self._animated_width - self._target_width) > .5)

    def _position(self, w: int, h: int) -> tuple[int, int]:
        left, top, right, bottom = self._area
        return (left + right - w) // 2, max(top, bottom - h - 56)

    def _max_text_width(self) -> int:
        return min(620, max(240, self._area[2] - self._area[0] - 340))

    def _notice(self, text: str) -> Image.Image:
        # 提示要同时看见原因和操作。窄屏时允许两行，避免按听写内容截尾。
        room = min(800, max(176, self._area[2] - self._area[0] - 160))
        for font in (self._font, self._small):
            if font.getlength(text) <= room:
                lines = [text]
                break
            mid = len(text) // 2
            lines = [text[:mid], text[mid:]]
            if max(map(font.getlength, lines)) <= room:
                break
        width = math.ceil(max(map(font.getlength, lines))) + 2
        label = Image.new("L", (width, H))
        draw = ImageDraw.Draw(label)
        for i, line in enumerate(lines):
            y = H // 2 if len(lines) == 1 else H // 2 - 11 + 22 * i
            draw.text((0, y), line, font=font, fill=255, anchor="lm")
        return label if width <= room else label.resize((room, H), Image.Resampling.LANCZOS)

    def _layout_text(self, state: str, text: str, now: float) -> None:
        previous = self._previous
        self._previous = state, text
        self._text_at = now
        self._old_label = None
        text = " ".join(text.splitlines())
        if state == "flash":
            self._label = self._notice(text)
            self._target_width = max(176, self._width_for(self._label.width, state))
            self._scroll = self._destination = self._velocity = 0.
            return

        # 缓存至少两个视口的字形，长听写不用反复测量、栅格化整篇内容。
        room = self._max_text_width()
        count = math.ceil(2 * room / self._font.size) + 4
        while True:
            tail = text[-count:]
            length = math.ceil(self._font.getlength(tail))
            if length >= room * 2 or count >= len(text):
                break
            count *= 2
        start = len(text) - len(tail)
        self._target_width = max(176, self._width_for(min(room, length), state))
        self._destination = max(0, length - room)
        if previous and previous[0] == state == "listening" and text and previous[1]:
            # 新缓存可能丢掉了左端若干字，也可能因修订而补回。让仍然可见
            # 的字形保持原屏幕坐标，旧图也跟随同一视口移动。
            old = " ".join(previous[1].splitlines())
            shift = (self._font.getlength(old[self._label_start:start])
                     - self._font.getlength(text[start:self._label_start]))
            self._scroll -= shift
            if abs(self._scroll - self._destination) <= room:
                self._old_label = self._label
                self._old_origin = round(shift)
        if self._old_label is None:
            self._scroll, self._velocity = self._destination, 0.
        self._label_start = start
        self._label = Image.new("L", (length + 2, H))
        if tail:
            ImageDraw.Draw(self._label).text((0, H//2), tail, font=self._font, fill=255, anchor="lm")

    def _advance_scroll(self, dt: float) -> None:
        # 临界阻尼的解析解。更新目标时保留速度，避免连续追加时反复从静止起步。
        delta = self._scroll - self._destination
        if abs(delta) < .25:
            self._scroll, self._velocity = self._destination, 0.
            return
        if delta * self._velocity > 0:
            self._velocity = 0.
        rate = 23.
        decay = math.exp(-rate * dt)
        step = (self._velocity + rate * delta) * dt
        if (delta + step) * delta <= 0:
            self._scroll, self._velocity = self._destination, 0.
            return
        self._scroll = self._destination + (delta + step) * decay
        self._velocity = (self._velocity - rate * step) * decay

    def _width_for(self, text_w: float, state: str) -> int:
        text_x = PAD + 2 * BTN_R + 10
        bars = (10 + BARS_W) if state == "listening" else 0
        return math.ceil(text_x + text_w + bars + 10 + 2 * BTN_R + PAD) + 2

    # -- 渲染 ----------------------------------------------------------
    def _base(self, w: int, state: str) -> Image.Image:
        """超采样绘制胶囊本体（含投影、按钮），返回 1x 图。"""
        # 过渡帧只拉伸无文字的中段。圆角、阴影和两边按钮保持原始比例。
        if w != 176:
            template = self._base(176, state)
            edge = MARGIN + 64
            width = w + 2 * MARGIN
            out = Image.new("RGBA", (width, template.height))
            out.paste(template.crop((0, 0, edge, template.height)))
            strip = template.crop((edge, 0, edge + 1, template.height))
            out.paste(strip.resize((width - 2 * edge, template.height)), (edge, 0))
            out.paste(template.crop((template.width - edge, 0, template.width, template.height)),
                      (width - edge, 0))
            return out
        key = (w, state == "confirm")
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

    def _render_frame(self, now=None) -> Image.Image:
        now = time.monotonic() if now is None else now
        with self._lock:
            if self._hide_at and now >= self._hide_at:
                self._visible = False
                self._hide_at = 0.
            fade_end = self._fade_end
            state, text, level = self._state, self._text, self._level
            visible = self._visible
            self._dirty = False
        elapsed = max(0, now - self._frame_at) if self._frame_at else 1/60
        dt = min(.05, elapsed)
        self._frame_at = now
        self._alpha = min(1., self._alpha + dt/.13) if visible else max(0., self._alpha - dt/.14)
        if fade_end and not visible:
            self._alpha = min(self._alpha, max(0., (fade_end - now) / .08))
        self._advance_scroll(elapsed)
        if self._previous != (state, text):
            self._layout_text(state, text, now)
        goal = self._target_width if visible else max(148, self._target_width - 30)
        self._animated_width += (goal - self._animated_width) * (1 - math.exp(-dt / .052))
        w = round(self._animated_width)
        if not self._last_base or self._last_base[:2] != (w, state):
            self._last_base = w, state, self._base(w, state)
        img = self._last_base[2].copy()
        x = PAD + 2 * BTN_R + 10 + MARGIN
        bars = BARS_W + 10 if state == "listening" else 0
        room = max(0, w - 2 * (x - MARGIN) - bars)
        if room:
            left = round(self._scroll)
            if state in ("idle", "confirm"):
                # 定稿可能只显示 150 ms，胶囊展开过程中也应能看到最后几个字。
                left = max(left, self._label.width - room)
            mask = self._label.crop((left, 0, left + room, H))
            ratio = min(1., (now - self._text_at) / .12)
            if ratio < 1 and self._old_label is not None:
                origin = left + self._old_origin
                old = self._old_label.crop((origin, 0, origin + room, H))
                mask = Image.blend(old, mask, ratio)
            else:
                self._old_label = None
            img.paste(TEXT, (x, MARGIN, x+room, MARGIN+H), mask)
        if state == "listening":
            self._visual_level += (level-self._visual_level) * (1-math.exp(-dt/.065))
            d = ImageDraw.Draw(img)
            cy = H // 2 + MARGIN
            for i in range(4):
                amp = .6 + .4 * math.sin(now*12 - i*1.35)
                bh = round(3 + amp * (4 + 13*min(1., self._visual_level*6)))
                bx = w + MARGIN - PAD - 2*BTN_R - 10 - BARS_W + i*6
                d.rounded_rectangle([bx, cy-bh//2, bx+3, cy+bh//2], radius=1.5, fill=ACCENT)
        self._width = w
        self._size = img.size
        if self._alpha > 0:
            self._blit(img)
            if not self._shown and self._hwnd:
                user32.ShowWindow(self._hwnd, 8)
            self._shown = True
        elif self._shown:
            if self._hwnd:
                user32.ShowWindow(self._hwnd, 0)
            self._shown = False
            self._animated_width = 148.
            self._previous = self._label = self._old_label = None
            self._scroll = self._destination = self._velocity = 0.
            self._visual_level = 0.
            self._frame_at = 0.
        return img

    @staticmethod
    def _pixels(img: Image.Image) -> bytes:
        # Pillow 在 C 层完成 alpha 预乘和 BGRA 排列，省去每帧的浮点数组。
        return img.convert("RGBa").tobytes("raw", "BGRa")

    def _blit(self, img: Image.Image) -> None:
        if not self._hwnd:
            return
        data = self._pixels(img)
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
            blend = BLENDFUNCTION(AC_SRC_OVER, 0, round(255*self._alpha), AC_SRC_ALPHA)
            # 同时更新内容和位置，避免单独移动窗口造成跳动。
            user32.UpdateLayeredWindow(self._hwnd, screen, ctypes.byref(pos),
                                       ctypes.byref(size), mem, ctypes.byref(src),
                                       0, ctypes.byref(blend), ULW_ALPHA)
            gdi32.SelectObject(mem, old)
            gdi32.DeleteObject(hbmp)
        gdi32.DeleteDC(mem)
        user32.ReleaseDC(0, screen)
