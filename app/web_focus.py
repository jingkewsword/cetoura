"""Chromium 多个输入框可能共用 HWND。只取 UIA 焦点标识和状态，不读文本。"""
import ctypes as ct
import queue
import threading
import time
import uuid
from dataclasses import dataclass

from . import native
from .winutil import InputIssue, input_target

_ptr = ct.c_void_p
_ole = ct.oledll.ole32
_arrays = ct.oledll.oleaut32
_requests = queue.Queue(maxsize=1)
_worker = None


def _method(obj, slot, *args):
    # Windows SDK UIAutomationClient.h 的 IUnknown 派生接口。
    table = ct.cast(obj, ct.POINTER(ct.POINTER(_ptr))).contents
    return ct.WINFUNCTYPE(ct.c_long, _ptr, *args)(table[slot])


def _get(obj, slot, kind=ct.c_int):
    value = kind()
    if _method(obj, slot, _ptr)(obj, ct.byref(value)) < 0:
        raise OSError("UIA unavailable")
    return value.value


@dataclass(frozen=True)
class Focus:
    runtime_id: tuple[int, ...]
    writable: bool
    custom: bool = False
    caret: bool = False

    @property
    def uncertain(self):
        return self.custom and not self.writable


@dataclass(frozen=True)
class Pending:
    """Identity obtained at press, but no authority to write or copy."""
    runtime_id: tuple[int, ...]


def category(identity):
    if isinstance(identity, Pending):
        return "pending_identity"
    if isinstance(identity, InputIssue):
        return identity.name
    if identity.caret:
        return "writable_caret"
    if identity.uncertain:
        return "unknown_type"
    return "custom_writable" if identity.custom else "editor"


def _writable(element):
    # IUIAutomationElement::GetCurrentPatternAs(UIA_ValuePatternId, IUIAutomationValuePattern)。
    # 只查询 CurrentIsReadOnly，不读取输入框内容。
    pattern = _ptr()
    iid = uuid.UUID("a94cd8b1-0844-4cd6-9d2d-640537ab39e9").bytes_le
    query = _method(element, 14, ct.c_int, _ptr, _ptr)
    if query(element, 10002, iid, ct.byref(pattern)) < 0 or not pattern:
        return None
    try:
        return not _get(pattern, 5)
    finally:
        _method(pattern, 2)(pattern)


def _selection(element, span):
    # TextPattern v1 providers can expose a single selected range, including a
    # degenerate insertion point. Require explicit writable metadata below.
    pattern, ranges = _ptr(), _ptr()
    iid = uuid.UUID("32eba289-3583-42c9-9c59-3b6d9a1e9b6a").bytes_le
    if _method(element, 14, ct.c_int, _ptr, _ptr)(element, 10014, iid, ct.byref(pattern)) < 0 or not pattern:
        return False
    try:
        if _get(pattern, 8) not in (1, 2):
            return False
        if _method(pattern, 5, _ptr)(pattern, ct.byref(ranges)) < 0 or not ranges or _get(ranges, 3) != 1:
            return False
        return _method(ranges, 4, ct.c_int, _ptr)(ranges, 0, ct.byref(span)) >= 0 and bool(span)
    finally:
        if ranges:
            _method(ranges, 2)(ranges)
        _method(pattern, 2)(pattern)


def _caret_writable(element):
    """TextPattern2.GetCaretRange + IsReadOnly. Never fetch text or coordinates."""
    pattern, span, active = _ptr(), _ptr(), ct.c_int()
    iid = uuid.UUID("506a921a-fcc9-409f-b23b-37eb74106872").bytes_le
    query = _method(element, 14, ct.c_int, _ptr, _ptr)
    supports_caret = query(element, 10024, iid, ct.byref(pattern)) >= 0 and bool(pattern)
    # x64 VARIANT (including the union's two-pointer record member).
    value = (ct.c_uint64 * 3)()
    try:
        if supports_caret:
            if _method(pattern, 10, _ptr, _ptr)(pattern, ct.byref(active), ct.byref(span)) < 0 or not span:
                return None
        elif not _selection(element, span):
            return None
        if _method(span, 9, ct.c_int, _ptr)(span, 40015, ct.byref(value)) < 0:
            return None
        if value[0] & 0xffff != 11:  # VT_BOOL only, reject mixed/unsupported
            return None
        if value[1] & 0xffff:
            return False
        return True if active.value or not supports_caret else None
    finally:
        _arrays.VariantClear(ct.byref(value))
        if span:
            _method(span, 2)(span)
        if pattern:
            _method(pattern, 2)(pattern)


def _editor(element, ids, writable, custom):
    if not writable:
        caret = _caret_writable(element)
        if caret is False:
            return InputIssue.READ_ONLY
        if caret:
            return Focus(ids, True, custom, caret=True)
    return Focus(ids, writable, custom)


def _runtime_id(element):
    array = _ptr(_get(element, 4, _ptr))
    if not array:
        return ()
    try:
        if _arrays.SafeArrayGetDim(array) != 1 or _arrays.SafeArrayGetElemsize(array) != 4:
            return ()
        lo, hi = ct.c_long(), ct.c_long()
        _arrays.SafeArrayGetLBound(array, 1, ct.byref(lo))
        _arrays.SafeArrayGetUBound(array, 1, ct.byref(hi))
        if not 0 <= hi.value - lo.value < 64:
            return ()
        result = []
        for i in range(lo.value, hi.value + 1):
            value = ct.c_int()
            _arrays.SafeArrayGetElement(array, ct.byref(ct.c_long(i)), ct.byref(value))
            result.append(value.value)
        return tuple(result)
    finally:
        _arrays.SafeArrayDestroy(array)


def _identity(client, initial_deadline=None):
    element = _ptr(_get(client, 8, _ptr))  # GetFocusedElement
    if not element:
        return InputIssue.UNAVAILABLE

    # Never anchor to a later GetFocusedElement result or just to the same HWND.
    def pending():
        if initial_deadline is not None and time.monotonic() <= initial_deadline:
            ids = _runtime_id(element)
            if ids:
                return Pending(ids)
        return InputIssue.UNAVAILABLE

    try:
        if initial_deadline is not None and time.monotonic() > initial_deadline:
            return InputIssue.UNAVAILABLE
        if _get(element, 35):  # CurrentIsPassword
            return InputIssue.PASSWORD
        if not _get(element, 28):
            return InputIssue.DISABLED
        if not _get(element, 26):
            return pending()
        kind = _get(element, 21)
        # 自绘编辑区可能暴露为 Text、Custom、Group 或 Pane。其他已知控件
        # （例如按钮、滑块）即使有 ValuePattern 也不是文本输入目标。
        custom = kind not in (50004, 50030)
        if custom and kind not in (50020, 50025, 50026, 50033):
            return InputIssue.BLOCKED
        if native.lib:
            ids, writable = (ct.c_int * 64)(), ct.c_bool()
            count = native.lib.editor_identity(element, ids, ct.byref(writable))
            if count < 0:
                return InputIssue.READ_ONLY
            if not 0 < count <= len(ids):
                return pending()
            return _editor(element, tuple(ids[:count]), writable.value, custom)
        writable = _writable(element)
        if writable is False:
            return InputIssue.READ_ONLY
        ids = _runtime_id(element)
        return _editor(element, ids, writable is True, custom) if ids else pending()
    except (OSError, ValueError):
        return pending()
    finally:
        _method(element, 2)(element)


def _capture(client, target, deadline):
    first = _identity(client, deadline)
    # 仅在起录工作线程短查一次。没有第一份身份时不能把后来的焦点当作原框。
    if (isinstance(first, Pending) or isinstance(first, Focus) and first.uncertain) and time.monotonic() + .04 < deadline:
        time.sleep(.04)
        if input_target() != target:
            return InputIssue.CHANGED
        try:
            second = _identity(client)
        except (OSError, ValueError):
            return first
        if isinstance(second, Focus):
            if second.runtime_id != first.runtime_id:
                return InputIssue.CHANGED
            return first if isinstance(first, Pending) else second
        if second != InputIssue.UNAVAILABLE:
            return second
    return first


def _run():
    # 独立 MTA。卡住的无障碍提供程序不阻塞录音或生成无限个线程。
    _ole.CoInitializeEx(None, 0)
    client = _ptr()
    try:
        while True:
            reply, target, deadline, initial = _requests.get()
            try:
                if input_target() != target:
                    reply.put(InputIssue.CHANGED)
                    continue
                if time.monotonic() > deadline:
                    reply.put(InputIssue.UNAVAILABLE)
                    continue
                if not client:
                    cls = uuid.UUID("ff48dba4-60ef-4201-aa87-54103eef594e").bytes_le
                    iid = uuid.UUID("30cbe57d-d9d0-452a-ab13-7ac5ac4825ee").bytes_le
                    _ole.CoCreateInstance(cls, None, 1, iid, ct.byref(client))
                identity = _capture(client, target, deadline) if initial else _identity(client)
                if input_target() != target:
                    identity = InputIssue.CHANGED
                elif time.monotonic() > deadline and isinstance(identity, (Focus, Pending)):
                    identity = Pending(identity.runtime_id) if initial else InputIssue.UNAVAILABLE
                reply.put(identity)
            except (OSError, ValueError):
                reply.put(InputIssue.UNAVAILABLE)
    finally:
        if client:
            _method(client, 2)(client)
        _ole.CoUninitialize()


def request(target, *, initial=False):
    global _worker
    if _worker is None:
        _worker = threading.Thread(target=_run, daemon=True)
        _worker.start()
    reply = queue.Queue()
    try:
        _requests.put_nowait((reply, target, time.monotonic() + .5, initial))
    except queue.Full:
        reply.put(InputIssue.UNAVAILABLE)
    return reply


def read(reply, *, initial=False):
    try:
        return reply.get(timeout=.25)
    except queue.Empty:
        if initial:
            # Only this utterance's original request can provide the identity.
            try:
                late = reply.get(timeout=.06)
                return Pending(late.runtime_id) if isinstance(late, Focus) else late
            except queue.Empty:
                pass
        return InputIssue.UNAVAILABLE
