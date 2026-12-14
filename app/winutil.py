# -*- coding: utf-8 -*-
"""Windows 权限相关：判断当前进程/前台窗口是否提权，以及以管理员身份重启。

背景（UIPI）：Windows 的 User Interface Privilege Isolation 规定，低完整性
（普通权限）进程不能向高完整性（管理员）窗口发送输入、也收不到发往这些窗口的
键盘事件。因此：
  - 普通权限下，热键/粘贴对"管理员权限的前台窗口"无效；
  - 同权限运行即可正常。

本模块只做三件事：检测、提示、重启。
"""

from __future__ import annotations

import ctypes
import os
import sys
from ctypes import wintypes

kernel32 = ctypes.windll.kernel32
user32 = ctypes.windll.user32
shell32 = ctypes.windll.shell32

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TOKEN_QUERY = 0x0008
TokenElevation = 20
SW_SHOWNORMAL = 1


def blocked_input(hwnd: int) -> bool:
    """检查已知非编辑控件和只读样式，不读取输入框中的文字。"""
    name = ctypes.create_unicode_buffer(256)
    handle = wintypes.HWND(hwnd)
    if not user32.GetClassNameW(handle, name, len(name)) or not user32.IsWindowEnabled(handle):
        return True
    kind = name.value.lower()
    if kind in {"button", "static", "systreeview32", "syslistview32", "listbox",
                "shell_traywnd", "progman", "workerw", "#32770"}:
        return True
    if kind == "edit" or kind.startswith("richedit"):
        return bool(user32.GetWindowLongW(handle, -16) & 0x800)  # ES_READONLY
    return False


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]


user32.GetForegroundWindow.restype = wintypes.HWND
user32.MonitorFromWindow.argtypes = (wintypes.HWND, wintypes.DWORD)
user32.MonitorFromWindow.restype = wintypes.HANDLE
user32.MonitorFromPoint.argtypes = (wintypes.POINT, wintypes.DWORD)
user32.MonitorFromPoint.restype = wintypes.HANDLE
user32.GetMonitorInfoW.argtypes = (wintypes.HANDLE, ctypes.POINTER(MONITORINFO))


def active_work_area() -> tuple[int, int, int, int]:
    """按听写开始时的前台窗口选屏，没有前台窗口时使用鼠标所在屏。"""
    hwnd = user32.GetForegroundWindow()
    monitor = user32.MonitorFromWindow(hwnd, 2) if hwnd else None
    if not monitor:
        point = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(point))
        monitor = user32.MonitorFromPoint(point, 2)
    info = MONITORINFO(ctypes.sizeof(MONITORINFO))
    if user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
        r = info.rcWork
        return r.left, r.top, r.right, r.bottom
    return 0, 0, user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)


class TOKEN_ELEVATION(ctypes.Structure):
    _fields_ = [("TokenIsElevated", wintypes.DWORD)]


class GUITHREADINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD),
        ("hwndActive", wintypes.HWND), ("hwndFocus", wintypes.HWND),
        ("hwndCapture", wintypes.HWND), ("hwndMenuOwner", wintypes.HWND),
        ("hwndMoveSize", wintypes.HWND), ("hwndCaret", wintypes.HWND),
        ("rcCaret", wintypes.RECT),
    ]


user32.GetForegroundWindow.argtypes = ()
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.GetGUIThreadInfo.argtypes = (wintypes.DWORD, ctypes.POINTER(GUITHREADINFO))
user32.GetGUIThreadInfo.restype = wintypes.BOOL


def input_target() -> tuple[int, int, int, int] | None:
    """返回前台窗口、焦点 HWND、线程和进程；未知时不允许自动回填。"""
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None
    pid = wintypes.DWORD()
    tid = user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    info = GUITHREADINFO(cbSize=ctypes.sizeof(GUITHREADINFO))
    if (not tid or not pid.value or not user32.GetGUIThreadInfo(tid, ctypes.byref(info))
            or info.hwndActive != hwnd or not info.hwndFocus
            or user32.GetForegroundWindow() != hwnd):
        return None
    return hwnd, info.hwndFocus, tid, pid.value


def _process_elevated(pid: int) -> bool | None:
    """True/False=明确；None=查询被拒（通常对方是管理员进程）。"""
    hproc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not hproc:
        return None
    try:
        token = wintypes.HANDLE()
        if not ctypes.windll.advapi32.OpenProcessToken(hproc, TOKEN_QUERY, ctypes.byref(token)):
            return None
        try:
            info = TOKEN_ELEVATION()
            size = wintypes.DWORD(ctypes.sizeof(info))
            ok = ctypes.windll.advapi32.GetTokenInformation(
                token, TokenElevation, ctypes.byref(info), size, ctypes.byref(size))
            if not ok:
                return None
            return bool(info.TokenIsElevated)
        finally:
            kernel32.CloseHandle(token)
    finally:
        kernel32.CloseHandle(hproc)


def self_elevated() -> bool:
    return _process_elevated(os.getpid()) is True


def foreground_elevated() -> bool | None:
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return None
    result = _process_elevated(pid.value)
    if result is None:
        # 打不开句柄通常意味着对方权限更高
        return True
    return result


def needs_admin_for_foreground() -> bool:
    """当前是普通权限、且前台窗口是管理员权限 → 热键/粘贴会失效。"""
    return (not self_elevated()) and (foreground_elevated() is True)


def relaunch_as_admin(args: list[str] | None = None) -> bool:
    """以管理员身份重新启动自身；用户同意返回 True。"""
    if getattr(sys, "frozen", False):
        exe = sys.executable
        params = args or []
    else:
        exe = sys.executable
        params = ["-m", "app.main"] + (args or [])
    cmdline = " ".join(f'"{p}"' if " " in p else p for p in params)
    rc = shell32.ShellExecuteW(None, "runas", exe, cmdline, os.getcwd(), SW_SHOWNORMAL)
    return int(rc) > 32


def describe() -> str:
    me = "管理员" if self_elevated() else "普通用户"
    fg = foreground_elevated()
    fg_text = {True: "管理员", False: "普通权限", None: "未知"}[fg]
    return f"本程序：{me}；当前前台窗口：{fg_text}"
