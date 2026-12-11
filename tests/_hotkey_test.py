"""验证：低级键盘钩子能否收到"右 Ctrl"（用 SendInput 注入，不依赖真人按键）。"""

import ctypes
import time
from ctypes import wintypes

import keyboard

user32 = ctypes.windll.user32

# --- 注入右 Ctrl 的按下/抬起 -------------------------------------------------
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
VK_RCONTROL = 0xA3


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class _INPUTunion(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTunion)]


def send(vk: int, up: bool) -> None:
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.u.ki.wVk = vk
    inp.u.ki.dwFlags = KEYEVENTF_KEYUP if up else 0
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


events = []


def on_press(e):
    events.append(("press", e.name))


def on_release(e):
    events.append(("release", e.name))


keyboard.on_press_key("right ctrl", on_press, suppress=False)
keyboard.on_release_key("right ctrl", on_release, suppress=False)
time.sleep(0.4)

print("注入右 Ctrl ...")
send(VK_RCONTROL, False)
time.sleep(0.15)
send(VK_RCONTROL, True)
time.sleep(0.5)

print("捕获到的事件：", events)
if events:
    print("RESULT: 钩子工作正常（收到 right ctrl）")
else:
    print("RESULT: 钩子没收到注入事件 —— 可能是权限/UIPI 或 hook 安装失败")

# 顺便看看键盘库里有哪些带 ctrl 的名字
keyboard.unhook_all()
