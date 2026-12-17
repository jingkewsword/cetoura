"""只在用户选择粘贴时暂存纯文本。所有权和序号必须在锁内核对。"""
from __future__ import annotations

import ctypes as ct
from contextlib import contextmanager
from ctypes import wintypes as wt
from dataclasses import dataclass, field

user = ct.WinDLL("user32", use_last_error=True)
kernel = ct.WinDLL("kernel32", use_last_error=True)
UNICODE = 13
TEXT_FORMATS = {1, 7, UNICODE, 16}  # TEXT, OEMTEXT, UNICODETEXT, LOCALE
user.CreateWindowExW.restype = wt.HWND
user.GetClipboardOwner.restype = wt.HWND
user.GetClipboardSequenceNumber.restype = wt.DWORD
user.GetClipboardData.restype = wt.HANDLE
user.SetClipboardData.restype = wt.HANDLE
kernel.GlobalAlloc.argtypes = (wt.UINT, ct.c_size_t)
kernel.GlobalAlloc.restype = wt.HANDLE
kernel.GlobalLock.restype = ct.c_void_p
kernel.GlobalSize.restype = ct.c_size_t


@contextmanager
def _locked(hwnd):
    if not user.OpenClipboard(wt.HWND(hwnd)):
        raise OSError("剪贴板忙")
    try:
        yield
    finally:
        user.CloseClipboard()


def _snapshot() -> bytes | None:
    count = user.CountClipboardFormats()
    if not count:
        if user.GetClipboardOwner():
            raise OSError("无法确认剪贴板为空")
        return None
    fmt = 0
    for _ in range(count):
        fmt = user.EnumClipboardFormats(fmt)
        if fmt not in TEXT_FORMATS:
            raise OSError("剪贴板有非文本内容")
    if not user.IsClipboardFormatAvailable(UNICODE):
        raise OSError("无法保留原格式")
    handle = wt.HANDLE(user.GetClipboardData(UNICODE))
    size = kernel.GlobalSize(handle)
    if not 2 <= size <= 8 * 1024 * 1024:
        raise OSError("原文本过大或不可读")
    ptr = kernel.GlobalLock(handle)
    if not ptr:
        raise OSError("原文本不可读")
    try:
        raw = ct.string_at(ptr, size)
        # GlobalSize 可能包含填充。只保留第一个完整 UTF-16 终止符之前的文本。
        end = raw.find(b"\0\0")
        while end >= 0 and end % 2:
            end = raw.find(b"\0\0", end + 1)
        if end < 0:
            raise OSError("原文本没有终止符")
        return raw[:end + 2]
    finally:
        kernel.GlobalUnlock(handle)


def _write(data: bytes | None):
    if data is None:
        if not user.EmptyClipboard():
            raise OSError("清空失败")
        return
    # 清空之前完成内存分配，SetClipboardData 成功后所有权移交给系统。
    handle = wt.HANDLE(kernel.GlobalAlloc(2, len(data)))
    if not handle:
        raise OSError("分配失败")
    try:
        ptr = kernel.GlobalLock(handle)
        if not ptr:
            raise OSError("锁定失败")
        try:
            ct.memmove(ptr, data, len(data))
        finally:
            kernel.GlobalUnlock(handle)
        if not user.EmptyClipboard() or not user.SetClipboardData(UNICODE, handle):
            raise OSError("写入失败")
        handle = None
    finally:
        if handle:
            kernel.GlobalFree(handle)


@dataclass
class TemporaryText:
    hwnd: int
    sequence: int
    original: bytes | None = field(repr=False)
    wait_for: int | None = None

    @classmethod
    def install(cls, text: str):
        if not text or "\0" in text:
            raise OSError("定稿包含空字符")
        data = (text + "\0").encode("utf-16-le")
        hwnd = user.CreateWindowExW(0, "STATIC", None, 0, 0, 0, 0, 0, None, None, None, None)
        if not hwnd:
            raise OSError("无法创建剪贴板窗口")
        try:
            with _locked(hwnd):
                original = _snapshot()
                if not user.GetClipboardSequenceNumber():
                    raise OSError("无法确认剪贴板序号")
                try:
                    _write(data)
                    sequence = user.GetClipboardSequenceNumber()
                    if not sequence:
                        raise OSError("无法确认剪贴板序号")
                except OSError:
                    if user.GetClipboardOwner() == hwnd:
                        _write(original)
                    raise
                return cls(hwnd, sequence, original)
        except Exception:
            user.DestroyWindow(wt.HWND(hwnd))
            raise

    def current(self):
        return (self.hwnd and user.GetClipboardOwner() == self.hwnd
                and user.GetClipboardSequenceNumber() == self.sequence)

    def restore(self) -> bool:
        """剪贴板已被替换时直接释放快照，打开失败时允许稍后重试。"""
        if not self.hwnd:
            return True
        try:
            with _locked(self.hwnd):
                if self.current():
                    _write(self.original)
        except OSError:
            return False
        self.close()
        return True

    def close(self):
        if self.hwnd:
            user.DestroyWindow(wt.HWND(self.hwnd))
            self.hwnd = 0
            self.original = None
