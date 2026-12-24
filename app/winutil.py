# -*- coding: utf-8 -*-
"""Windows 输入目标、编辑控件和进程权限检查。

背景（UIPI）：Windows 的 User Interface Privilege Isolation 规定，低完整性
（普通权限）进程不能向高完整性（管理员）窗口发送输入、也收不到发往这些窗口的
键盘事件。因此：
  - 普通权限下，热键/粘贴对"管理员权限的前台窗口"无效；
  - 同权限运行即可正常。
"""

from __future__ import annotations

import ctypes
from . import native
import os
import sys
import threading
from ctypes import wintypes
from dataclasses import dataclass, field
from enum import StrEnum

kernel32 = ctypes.windll.kernel32
user32 = ctypes.windll.user32
shell32 = ctypes.windll.shell32
kernel32.OpenProcess.restype = wintypes.HANDLE

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TOKEN_QUERY = 0x0008
TokenElevation = 20
SW_SHOWNORMAL = 1


class InputIssue(StrEnum):
    KEYS_SENT = "逐字输入已发出"
    CHOOSE = "选择长文输入方式"
    CANCELLED = "已取消上屏"
    MANUAL = "手动粘贴"
    SHORTCUT = "快捷键粘贴"
    SENT_UNCONFIRMED = "粘贴已发出"
    CHANGED = "焦点已变，未输入"
    MISSING = "找不到输入框"
    MODIFIERS = "组合键未松开"
    HOTKEY = "粘贴与听写热键冲突，未粘贴"
    DENIED = "权限不足"
    REJECTED = "系统未接收输入"
    INVALID = "含空字符，无法上屏或复制"
    CLIPBOARD_FORMAT = "已保留剪贴板，未粘贴"
    CLIPBOARD_CHANGED = "剪贴板已变，未粘贴"
    RESTORE_PENDING = "等候恢复，未粘贴"
    NO_PASTE = "未能临时复制，未粘贴"
    COPY_BUSY = "剪贴板占用，复制失败"
    BLOCKED = "无法编辑"
    UNCLASSIFIED = "请确认输入位置"
    DISABLED = "控件已禁用"
    READ_ONLY = "只读输入框"
    SPECIAL = "包含特殊字符"
    NUMERIC = "输入框仅限数字"
    LIMIT = "超出输入框长度限制"
    PASSWORD = "密码框未输入"
    UNAVAILABLE = "无法核实输入框，未输入"
    PASTE_TIMEOUT = "粘贴未响应，请先核对原框"
    PARTIAL = "部分发送，请先核对原框"
    UNCERTAIN = "输入结果不明，请先核对原框"


WM_GETTEXTLENGTH = 0x000E
EM_GETSEL = 0x00B0
EM_REPLACESEL = 0x00C2
WM_PASTE = 0x0302
EM_GETPASSWORDCHAR = 0x00D2
EM_GETLIMITTEXT = 0x00D5
SMTO_ABORTIFHUNG = 0x0002
SMTO_ERRORONEXIT = 0x0020
ES_MULTILINE = 0x04
ES_PASSWORD = 0x20
ES_READONLY = 0x800
ES_NUMBER = 0x2000
GWL_STYLE = -16
user32.SendMessageTimeoutW.argtypes = (
    wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
    wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t))
user32.SendMessageTimeoutW.restype = wintypes.LPARAM


def _edit_message(hwnd, message, wparam=0, lparam=0) -> int:
    result = ctypes.c_size_t()
    if native.lib:
        if not native.lib.edit_message(hwnd, message, wparam, lparam, ctypes.byref(result)):
            raise OSError("无法确认编辑控件的响应")
        return result.value
    if not user32.SendMessageTimeoutW(hwnd, message, wparam, lparam,
                                      SMTO_ABORTIFHUNG | SMTO_ERRORONEXIT, 60, ctypes.byref(result)):
        raise OSError("无法确认编辑控件的响应")
    return result.value


def _selection(hwnd) -> tuple[int, int]:
    # 不能依赖 EM_GETSEL 的打包返回值，选区位置可能超过 65535。
    start, end = wintypes.DWORD(-1), wintypes.DWORD(-1)
    _edit_message(hwnd, EM_GETSEL, ctypes.addressof(start), ctypes.addressof(end))
    return start.value, end.value


@dataclass
class EditReplacement:
    hwnd: int
    buffer: ctypes.Array = field(repr=False)
    length: int
    caret: int
    selection: tuple[int, int]
    initial_length: int

    def replace(self, *, paste=False) -> InputIssue | None:
        """一次可撤销的替换。超时后仍可能写入，不能改走键盘或重发。"""
        try:
            if paste:
                try:
                    _edit_message(self.hwnd, WM_PASTE)
                except OSError:
                    return InputIssue.PASTE_TIMEOUT
            else:
                _edit_message(self.hwnd, EM_REPLACESEL, 1, ctypes.addressof(self.buffer))
            if (_edit_message(self.hwnd, WM_GETTEXTLENGTH) == self.length
                    and _selection(self.hwnd) == (self.caret, self.caret)):
                return None
        except OSError:
            pass
        return InputIssue.UNCERTAIN


def prepare_input(target, text: str, *, allow_paste=False) -> EditReplacement | str | None:
    """只查询控件元数据。返回待替换选区、停止原因或 None（常规输入）。"""
    _, hwnd, tid, pid = target
    name = ctypes.create_unicode_buffer(256)
    handle = wintypes.HWND(hwnd)
    if not user32.GetClassNameW(handle, name, len(name)) or not user32.IsWindowEnabled(handle):
        return InputIssue.UNAVAILABLE
    kind = name.value.lower()
    if allow_paste and kind in {"consolewindowclass", "cascadia_hosting_window_class"}:
        return InputIssue.BLOCKED
    if kind in {"button", "static", "systreeview32", "syslistview32", "listbox",
                "shell_traywnd", "progman", "workerw", "#32770"}:
        return InputIssue.BLOCKED
    if kind != "edit" and not kind.startswith("richedit"):
        return None
    style = user32.GetWindowLongW(handle, GWL_STYLE)
    if style & ES_PASSWORD:
        return InputIssue.PASSWORD
    if kind != "edit":
        return InputIssue.READ_ONLY if style & ES_READONLY else None

    owner = wintypes.DWORD()
    if (user32.GetWindowThreadProcessId(handle, ctypes.byref(owner)) != tid or owner.value != pid
            or not user32.IsWindowUnicode(handle)
            # 同进程跨线程消息超时后，接收方可能仍在使用缓冲区。
            or (pid == os.getpid() and tid != threading.get_native_id())):
        return InputIssue.UNAVAILABLE
    try:
        if _edit_message(hwnd, EM_GETPASSWORDCHAR):
            return InputIssue.PASSWORD
        if style & ES_READONLY:
            return InputIssue.READ_ONLY
        if style & ES_NUMBER and not (text.isascii() and text.isdigit()):
            return InputIssue.NUMERIC
        multiline = bool(style & ES_MULTILINE)
        if not text or any(ord(ch) < 32 and not (multiline and ch in "\r\n") for ch in text):
            return InputIssue.SPECIAL
        limit = _edit_message(hwnd, EM_GETLIMITTEXT)
        length = _edit_message(hwnd, WM_GETTEXTLENGTH)
        start, end = _selection(hwnd)
    except OSError:
        return InputIssue.UNAVAILABLE
    if not limit or not 0 <= start <= end <= length or length > 0x7FFFFFFF:
        return InputIssue.UNAVAILABLE
    if multiline:
        text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")
    buffer = ctypes.create_unicode_buffer(text)
    units = len(buffer) - 1  # Windows WCHAR，排除结尾 NUL，表情等可占两个码元。
    final_length = length - (end - start) + units
    if final_length > limit:
        return InputIssue.LIMIT
    if not user32.IsWindowEnabled(handle) or user32.GetWindowLongW(handle, GWL_STYLE) != style:
        return InputIssue.UNAVAILABLE
    return EditReplacement(hwnd, buffer, final_length, start + units, (start, end), length)


def paste_finished(hwnd: int) -> bool:
    """粘贴超时后，不要在控件仍无响应时把旧剪贴板暴露给迟到的粘贴。"""
    if not user32.IsWindow(wintypes.HWND(hwnd)):
        return True
    try:
        _edit_message(hwnd, 0)  # WM_NULL
        return True
    except OSError:
        return False


def chromium(target):
    if not target:
        return False
    name = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(wintypes.HWND(target[1]), name, len(name))
    return name.value.lower().startswith(("chrome_renderwidgethosthwnd", "chrome_widgetwin_"))


def app_name(target):
    """只保留进程文件名，用于本次运行的投递选择。"""
    if not target:
        return None
    process = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, target[3])
    if not process:
        return None
    handle = wintypes.HANDLE(process)
    try:
        name = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(name))
        if kernel32.QueryFullProcessImageNameW(handle, 0, name, ctypes.byref(size)):
            return os.path.basename(name.value).casefold()
    finally:
        kernel32.CloseHandle(handle)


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
    if native.lib:
        out = (ctypes.c_size_t * 4)()
        return tuple(out) if native.lib.current_target(out) else None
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
    hproc = wintypes.HANDLE(kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid))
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
    return result


def needs_admin_for_foreground() -> bool:
    """当前是普通权限、且前台窗口是管理员权限 → 热键/粘贴会失效。"""
    foreground = foreground_elevated()
    own = _process_elevated(os.getpid())
    return foreground is None or own is None or (foreground and not own)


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
