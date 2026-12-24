"""为整段粘贴暂存纯文本。所有权和序号必须在锁内核对。"""
from __future__ import annotations

import ctypes as ct
from . import native, clip_formats
import time
from contextlib import contextmanager
from ctypes import wintypes as wt
from dataclasses import dataclass, field

user = ct.WinDLL("user32", use_last_error=True)
kernel = ct.WinDLL("kernel32", use_last_error=True)
UNICODE = 13
TEXT_FORMATS = {1, 7, UNICODE, 16}  # TEXT, OEMTEXT, UNICODETEXT, LOCALE
user.RegisterClipboardFormatW.argtypes = (wt.LPCWSTR,)
user.RegisterClipboardFormatW.restype = wt.UINT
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
    owner = user.GetClipboardOwner()
    if native.lib:
        result = native.lib.clip_open(hwnd)
        if result < 0:
            raise ClipboardChanged("等待时剪贴板已变")
        if not result:
            raise ClipboardBusy("剪贴板忙")
        try:
            if user.GetClipboardOwner() != owner:
                raise ClipboardChanged("等待时所有者已变")
            yield
        finally:
            user.CloseClipboard()
        return
    sequence = user.GetClipboardSequenceNumber()
    for delay in (0, .015, .035, .07, .12):
        if delay:
            time.sleep(delay)
        if user.OpenClipboard(wt.HWND(hwnd)):
            break
    else:
        raise ClipboardBusy("剪贴板忙")
    try:
        if (delay and not sequence) or sequence != user.GetClipboardSequenceNumber() or user.GetClipboardOwner() != owner:
            raise ClipboardChanged("等待时剪贴板已变")
        yield
    finally:
        user.CloseClipboard()


def _exclusion() -> int:
    fmt = user.RegisterClipboardFormatW("ExcludeClipboardContentFromMonitorProcessing")
    if not fmt:
        raise OSError("无法排除剪贴板历史和同步")
    return fmt


class Snapshot(bytes):
    """Unicode for equality, original bytes in enumeration order for restore."""


def _payload(fmt, limit, category):
    handle = wt.HANDLE(user.GetClipboardData(fmt))
    if not handle:
        raise UnsupportedFormat(category)
    size = kernel.GlobalSize(handle)
    if not size or size > limit:
        raise UnsupportedFormat("size" if size else category)
    ptr = kernel.GlobalLock(handle)
    if not ptr:
        raise UnsupportedFormat(category)
    try:
        return ct.string_at(ptr, size)
    finally:
        kernel.GlobalUnlock(handle)


def _snapshot() -> bytes | None:
    exclusion = _exclusion()
    ct.set_last_error(0)
    count = user.CountClipboardFormats()
    if not count:
        if ct.get_last_error() or user.GetClipboardOwner():
            raise UnsupportedFormat("enumeration")
        return None
    if not 0 < count <= 12:
        raise UnsupportedFormat("count")
    flags = {user.RegisterClipboardFormatW(n) for n in
             ("CanIncludeInClipboardHistory", "CanUploadToCloudClipboard")}
    rich = {user.RegisterClipboardFormatW("HTML Format"): clip_formats.html,
            user.RegisterClipboardFormatW("Rich Text Format"): clip_formats.rtf}
    if 0 in flags or 0 in rich:
        raise UnsupportedFormat("registration")
    formats = []
    fmt = 0
    for _ in range(count):
        fmt = user.EnumClipboardFormats(fmt)
        if not fmt or fmt in formats:
            raise UnsupportedFormat("enumeration")
        if fmt not in TEXT_FORMATS and fmt != exclusion and fmt not in flags and fmt not in rich:
            raise UnsupportedFormat("other")
        formats.append(fmt)
    if UNICODE not in formats or not user.IsClipboardFormatAvailable(UNICODE):
        raise UnsupportedFormat("no_unicode")
    items = {}
    metadata = {}
    for fmt in formats:
        if fmt == exclusion:
            # Presence is the Windows exclusion signal. Preserve its payload too.
            value = _payload(fmt, 64, "metadata")
        elif fmt == 16 or fmt in flags:
            value = _payload(fmt, 64, "metadata")
            if len(value) < 4:
                raise UnsupportedFormat("metadata")
            value = metadata[fmt] = value[:4]
        elif fmt == UNICODE:
            value = _unicode()
        elif fmt in (1, 7):
            raw = _payload(fmt, 8 << 20, "legacy_text")
            end = raw.find(b"\0")
            if end < 0:
                raise UnsupportedFormat("legacy_text")
            value = raw[:end+1]
        else:
            value = _payload(fmt, 512 << 10, "rich_data")
            if not rich[fmt](value):
                raise UnsupportedFormat("rich_invalid")
        items[fmt] = value
    data = Snapshot(items[UNICODE])
    data.metadata = metadata
    data.items = items
    return data


def _unicode():
    raw = _payload(UNICODE, 8 << 20, "unicode")
    end = raw.find(b"\0\0")
    while end >= 0 and end % 2:
        end = raw.find(b"\0\0", end + 1)
    if end < 0:
        raise UnsupportedFormat("unicode")
    try:
        raw[:end].decode("utf-16-le")
    except UnicodeError:
        raise UnsupportedFormat("unicode") from None
    return raw[:end + 2]


def _allocate(data: bytes):
    handle = wt.HANDLE(kernel.GlobalAlloc(0x42, len(data)))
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
        return handle
    except Exception:
        kernel.GlobalFree(handle)
        raise


class _Format(ct.Structure):
    _fields_ = [("fmt", ct.c_uint), ("data", ct.c_char_p), ("length", ct.c_size_t)]


def _write(data: bytes | None):
    # Restore data in its original preference order. Pin the exclusion marker
    # first even when restoring a snapshot that had no exclusion marker.
    items = []
    if data is not None:
        exclusion = _exclusion()
        original = getattr(data, "items", None)
        if original is None:
            original = {**getattr(data, "metadata", {}), UNICODE: data}
        items.append((exclusion, original.get(exclusion, b"\x01\0\0\0")))
        items.extend((fmt, value) for fmt, value in original.items() if fmt != exclusion)
    if native.lib:
        formats = (_Format * len(items))(*(_Format(fmt, value, len(value)) for fmt, value in items))
        result = native.lib.clip_publish(formats, len(items))
        if result < 0:
            raise Unverified("读回不一致")
        if not result:
            raise OSError("写入失败")
        return
    pending = {}
    try:
        for fmt, value in items:
            pending[fmt] = _allocate(value)
        if not user.EmptyClipboard():
            raise OSError("清空失败")
        for fmt, handle in pending.items():
            if not user.SetClipboardData(fmt, handle):
                raise OSError("写入失败")
            pending[fmt] = None  # 已交给系统
        if isinstance(data, Snapshot):
            for fmt, expected in items:
                if not _matches(fmt, expected):
                    raise Unverified("恢复核实失败")
    finally:
        for handle in pending.values():
            if handle:
                kernel.GlobalFree(handle)


def _matches(fmt, data):
    handle = wt.HANDLE(user.GetClipboardData(fmt))
    if not handle or kernel.GlobalSize(handle) < len(data):
        return False
    ptr = kernel.GlobalLock(handle)
    if not ptr:
        return False
    try:
        return ct.string_at(ptr, len(data)) == data
    finally:
        kernel.GlobalUnlock(handle)


class ClipboardBusy(OSError):
    pass


class ClipboardChanged(OSError):
    pass


class UnsupportedFormat(OSError):
    def __init__(self, reason="other"):
        super().__init__("无法安全暂存原内容")
        self.reason = reason if reason in {
            "enumeration", "count", "registration", "no_unicode", "other",
            "metadata", "unicode", "legacy_text", "rich_data", "rich_invalid", "size",
        } else "other"


class Unverified(OSError):
    """已发布，未能核实。"""


class Replaced(OSError):
    """发布后已被另一所有者替换。"""


def copy_final(text: str, *, automatic=False) -> int:
    """Explicit copy replaces the old clipboard. Automatic recovery must be reversible on failure."""
    if automatic:
        token = TemporaryText.install(text)
        try:
            if not token.current():
                raise Replaced("复制后剪贴板已变")
            return token.sequence
        finally:
            token.close()
    if not text or "\0" in text:
        raise ValueError("无效定稿")
    data = (text + "\0").encode("utf-16-le")
    hwnd = user.CreateWindowExW(0, "STATIC", None, 0, 0, 0, 0, 0, None, None, None, None)
    if not hwnd:
        raise OSError("无法创建剪贴板窗口")
    try:
        with _locked(hwnd):
            _write(data)
            try:
                if not native.lib and _unicode() != data:
                    raise Unverified("读回不一致")
            except OSError as exc:
                raise Unverified("未核实定稿") from exc
        # CloseClipboard 可合成格式。记录发布后的序号，不因锁内外序号不同误报。
        sequence = user.GetClipboardSequenceNumber()
        owner = user.GetClipboardOwner()
        if not owner:
            raise Unverified("发布后无法核实所有者")
        if owner != hwnd:
            raise Replaced("复制后剪贴板已变")
        return sequence
    finally:
        user.DestroyWindow(wt.HWND(hwnd))


@dataclass(frozen=True)
class Persistent:
    sequence: int

    def current(self):
        return self.sequence and user.GetClipboardSequenceNumber() == self.sequence


class RestorePending(OSError):
    """临时写入和锁内回滚均失败，交给原有恢复计时器。"""

    def __init__(self, token):
        super().__init__("剪贴板恢复待重试")
        self.token = token


@dataclass
class TemporaryText:
    hwnd: int
    sequence: int
    original: bytes | None = field(repr=False)
    wait_for: int | None = None
    superseded: bool = False

    @classmethod
    def install(cls, text: str, receipt=0):
        if not text or "\0" in text:
            raise OSError("定稿包含空字符")
        data = (text + "\0").encode("utf-16-le")
        if receipt:
            with _locked(None):
                if (receipt != user.GetClipboardSequenceNumber() or _snapshot() != data
                        or receipt != user.GetClipboardSequenceNumber()):
                    raise ClipboardChanged("定稿已变")
            return Persistent(receipt)
        hwnd = user.CreateWindowExW(0, "STATIC", None, 0, 0, 0, 0, 0, None, None, None, None)
        if not hwnd:
            raise OSError("无法创建剪贴板窗口")
        try:
            with _locked(hwnd):
                before = (user.GetClipboardSequenceNumber(), user.GetClipboardOwner())
                if not before[0]:
                    raise ClipboardChanged("无法确认剪贴板序号")
                original = _snapshot()
                if before != (user.GetClipboardSequenceNumber(), user.GetClipboardOwner()):
                    raise ClipboardChanged("暂存时剪贴板已变")
                try:
                    _write(data)
                    if not native.lib and _unicode() != data:
                        raise OSError("临时内容不完整")
                    sequence = user.GetClipboardSequenceNumber()
                    if not sequence or user.GetClipboardOwner() != hwnd:
                        raise ClipboardChanged("无法确认暂存内容")
                except OSError:
                    if user.GetClipboardOwner() == hwnd:
                        try:
                            _write(original)
                        except OSError:
                            sequence = user.GetClipboardSequenceNumber()
                            raise RestorePending(cls(hwnd, sequence, original)) from None
                    raise
            # 只有自有窗口仍为所有者才能接受系统关锁时的格式合成。
            published = user.GetClipboardSequenceNumber()
            if user.GetClipboardOwner() != hwnd:
                raise ClipboardChanged("临时内容已被替换")
            if published:
                sequence = published
            return cls(hwnd, sequence, original)
        except RestorePending:
            raise  # 窗口和快照交给恢复计时器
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
                if not self.sequence and user.GetClipboardOwner() == self.hwnd:
                    return False  # 无法核实序号时不覆盖
                self.superseded = not self.current()
                if not self.superseded:
                    try:
                        _write(self.original)
                    except OSError:
                        # 清空或写标记后失败，锁内记录自己的新序号，以便稍后重试。
                        if user.GetClipboardOwner() == self.hwnd:
                            self.sequence = user.GetClipboardSequenceNumber()
                        raise
        except OSError:
            return False
        self.close()
        return True

    def close(self):
        if self.hwnd:
            user.DestroyWindow(wt.HWND(self.hwnd))
            self.hwnd = 0
            self.original = None
