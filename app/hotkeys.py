# -*- coding: utf-8 -*-
"""轮询 Windows 可见的按键状态。启动轮询不代表已经收到物理按键。"""

from __future__ import annotations

import threading
import time

import ctypes
from . import native

user32 = ctypes.windll.user32
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short

DOWN = 0x8000
HOLD_SECONDS = 0.35

VK_NAMES: dict[int, str] = {
    0x08: "backspace", 0x09: "tab", 0x0D: "enter", 0x13: "pause",
    0x14: "caps lock", 0x1B: "esc", 0x20: "space",
    0x21: "page up", 0x22: "page down", 0x23: "end", 0x24: "home",
    0x25: "left", 0x26: "up", 0x27: "right", 0x28: "down",
    0x2C: "print screen", 0x2D: "insert", 0x2E: "delete",
    0x5B: "left windows", 0x5C: "right windows", 0x5D: "menu",
    0xA0: "left shift", 0xA1: "right shift",
    0xA2: "left ctrl", 0xA3: "right ctrl",
    0xA4: "left alt", 0xA5: "right alt",
    0xBA: "semicolon", 0xBB: "equals", 0xBC: "comma", 0xBD: "minus",
    0xBE: "period", 0xBF: "slash", 0xC0: "grave", 0xDB: "left bracket",
    0xDC: "backslash", 0xDD: "right bracket", 0xDE: "apostrophe",
}
for _i in range(1, 25):
    VK_NAMES[0x6F + _i] = f"f{_i}"
for _c in range(ord("A"), ord("Z") + 1):
    VK_NAMES[_c] = chr(_c).lower()
for _d in range(ord("0"), ord("9") + 1):
    VK_NAMES[_d] = chr(_d)

SINGLE_VK: dict[str, list[int]] = {}
for _vk, _name in VK_NAMES.items():
    SINGLE_VK.setdefault(_name, []).append(_vk)
_ALIASES = {
    "ctrl": [0xA2, 0xA3], "control": [0xA2, 0xA3],
    "alt": [0xA4, 0xA5], "shift": [0xA0, 0xA1],
    "win": [0x5B, 0x5C], "windows": [0x5B, 0x5C],
    "esc": [0x1B], "escape": [0x1B],
    "space": [0x20], "spacebar": [0x20],
    "enter": [0x0D], "return": [0x0D],
    "del": [0x2E], "ins": [0x2D],
}


def parse_combo(spec: str) -> list[list[int]]:
    """把 "right ctrl" / "ctrl+alt+space" / "f9" 解析成"每个位置的可接受 VK 列表"。"""
    spec = (spec or "").strip().lower()
    if not spec:
        return []
    if spec in SINGLE_VK:
        return [SINGLE_VK[spec]]
    if spec in _ALIASES:
        return [_ALIASES[spec]]
    parts = [p.strip() for p in spec.split("+") if p.strip()]
    if not parts:
        return []
    combo: list[list[int]] = []
    for part in parts:
        if part in _ALIASES:
            combo.append(_ALIASES[part])
        elif part in SINGLE_VK:
            combo.append(SINGLE_VK[part])
        else:
            return []
    return combo


def name_for_vk(vk: int) -> str:
    return VK_NAMES.get(vk, f"vk{vk}")


def introspect(duration: float = 3.0) -> list[str]:
    """自检：3 秒内按下的键（按先后顺序去重）。"""
    seen: list[str] = []
    end = time.time() + duration
    while time.time() < end:
        for vk, name in VK_NAMES.items():
            if vk in (0x01, 0x02):  # 鼠标左右键不算
                continue
            if user32.GetAsyncKeyState(vk) & DOWN and name not in seen:
                seen.append(name)
        time.sleep(0.02)
    return seen


def capture(duration: float = 4.0) -> str:
    """录制热键：等待第一个按键，等 0.6 秒看是否还有组合键，然后返回规范名。"""
    pressed: list[int] = []
    first_at = None
    end = time.time() + duration
    while time.time() < end:
        for vk in VK_NAMES:
            if user32.GetAsyncKeyState(vk) & DOWN and vk not in pressed:
                pressed.append(vk)
                if first_at is None:
                    first_at = time.time()
        if first_at is not None and time.time() - first_at > 0.6:
            break
        time.sleep(0.02)
    if not pressed:
        return ""
    return "+".join(name_for_vk(vk) for vk in pressed[:4])


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", ctypes.c_ushort), ("wScan", ctypes.c_ushort),
                ("dwFlags", ctypes.c_ulong), ("time", ctypes.c_ulong),
                ("dwExtraInfo", ctypes.c_void_p)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long),
                ("mouseData", ctypes.c_ulong), ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong), ("dwExtraInfo", ctypes.c_void_p)]


class _INPUTunion(ctypes.Union):
    # SendInput 校验整个 INPUT 联合体的大小，即使只发键盘事件。
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong), ("u", _INPUTunion)]


INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004


class IncompleteInput(OSError):
    """事件计数不代表输入框已经显示的字符数。"""

    def __init__(self, sent: int, total: int):
        super().__init__(f"Windows 仅接收 {sent}/{total} 个输入事件")
        self.sent = sent
        self.total = total


def send_text(text: str) -> None:
    """一次提交 UTF-16 按下/释放事件，避免粘贴和输入法重组。"""
    if not text or any(ord(ch) < 32 for ch in text):
        # 聊天框可能把换行当成发送，不能模拟回车或 Tab。
        raise ValueError("含换行或控制字符")
    units = memoryview(text.encode("utf-16-le")).cast("H")
    if native.lib:
        sent = native.lib.emit(units.obj, len(units))
        if sent != 2 * len(units):
            raise IncompleteInput(sent, 2 * len(units))
        return
    events = (INPUT * (2 * len(units)))()
    for i, unit in enumerate(units):
        for index, flag in ((2*i, 0), (2*i+1, KEYEVENTF_KEYUP)):
            event = events[index]
            event.type = INPUT_KEYBOARD
            event.u.ki.wScan = unit
            event.u.ki.dwFlags = KEYEVENTF_UNICODE | flag
    sent = user32.SendInput(len(events), events, ctypes.sizeof(INPUT))
    if sent != len(events):
        raise IncompleteInput(sent, len(events))


def paste_triggers_hotkey(spec):
    # The poller allows additional keys. A generic Ctrl down maps to left Ctrl.
    combo = parse_combo(spec)
    return bool(combo) and all(any(vk in (0xA2, 0x56) for vk in group) for group in combo)


def send_paste() -> None:
    """一次提交 Ctrl+V。部分接收时只释放已按下的键，不能重发粘贴。"""
    if native.lib:
        sent = native.lib.emit(None, 0)
        if sent != 4:
            raise IncompleteInput(sent, 4)
        return
    events = (INPUT * 4)()
    for event, vk, up in zip(events, (0x11, 0x56, 0x56, 0x11), (False, False, True, True)):
        event.type = INPUT_KEYBOARD
        event.u.ki.wVk = vk
        event.u.ki.dwFlags = KEYEVENTF_KEYUP if up else 0
    size = ctypes.sizeof(INPUT)
    sent = user32.SendInput(4, events, size)
    if sent != 4:
        # 单独松键，即使 V 松键失败也要尝试释放 Ctrl。
        try:
            if sent == 2:
                user32.SendInput(1, ctypes.byref(events[2]), size)
        finally:
            if sent:
                user32.SendInput(1, ctypes.byref(events[3]), size)
        raise IncompleteInput(sent, 4)


class HotkeyPoller:
    """轮询式全局热键，支持按住/抬起。"""

    def __init__(self, spec: str, on_press, on_release, interval: float = 0.015):
        self.combo = parse_combo(spec)
        self.spec = spec
        self.on_press = on_press
        self.on_release = on_release
        self.interval = interval
        self._down = False
        self._running = False
        self._thread: threading.Thread | None = None

    @property
    def valid(self) -> bool:
        return bool(self.combo)

    def _is_down(self) -> bool:
        for options in self.combo:
            if not any(user32.GetAsyncKeyState(vk) & DOWN for vk in options):
                return False
        return True

    def start(self) -> None:
        if not self.combo or self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        if self._thread is not None:
            self._thread.join(0.5)
            self._thread = None

    def _loop(self) -> None:
        while self._running:
            down = self._is_down()
            if down and not self._down:
                self._down = True
                try:
                    self.on_press()
                except Exception:
                    pass
            elif not down and self._down:
                self._down = False
                try:
                    self.on_release()
                except Exception:
                    pass
            time.sleep(self.interval)
