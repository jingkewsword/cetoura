"""登录项只使用当前用户启动目录。开关读取文件实际状态，不从配置恢复。"""
from contextlib import contextmanager
import ctypes as ct
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
import uuid

from . import privacy

_MARKER = "Cetoura | 当前用户登录启动 v1"
_P = ct.c_void_p


def _guid(value):
    return uuid.UUID(value).bytes_le


def startup_folder():
    out = _P()
    folder = _guid("B97D20BB-F46A-4C97-BA10-5E3608430854")
    ct.oledll.shell32.SHGetKnownFolderPath(folder, 0, None, ct.byref(out))
    try:
        return Path(ct.wstring_at(out))
    finally:
        ct.windll.ole32.CoTaskMemFree(out)


def _call(obj, index, *args):
    table = ct.cast(obj, ct.POINTER(ct.POINTER(_P))).contents
    fn = ct.WINFUNCTYPE(ct.c_long, _P, *[_P]*len(args))(table[index])
    if fn(obj, *args) < 0:
        raise OSError("快捷方式读写失败")


def _link(path, target=None):
    # Windows SDK IShellLinkW / IPersistFile。仅读取原路径，不尝试解析失效目标。
    ole = ct.windll.ole32
    hr = ole.CoInitializeEx(None, 2)
    if hr < 0 and hr != -2147417850:  # RPC_E_CHANGED_MODE 表示当前线程已经初始化 COM
        raise OSError("无法初始化快捷方式组件")
    link, file = _P(), _P()
    try:
        ct.oledll.ole32.CoCreateInstance(_guid("00021401-0000-0000-c000-000000000046"), None, 1,
                                       _guid("000214f9-0000-0000-c000-000000000046"), ct.byref(link))
        _call(link, 0, _guid("0000010b-0000-0000-c000-000000000046"), ct.byref(file))
        if target is not None:
            _call(link, 20, ct.c_wchar_p(str(target)))
            _call(link, 7, ct.c_wchar_p(_MARKER))
            _call(link, 9, ct.c_wchar_p(str(target.parent)))
            _call(file, 6, ct.c_wchar_p(str(path)), 1)
            return
        _call(file, 5, ct.c_wchar_p(str(path)), None)
        text = ct.create_unicode_buffer(32768)
        _call(link, 6, text, len(text))
        if text.value != _MARKER:
            return None
        _call(link, 10, text, len(text))
        if text.value:
            return None
        _call(link, 3, text, len(text), None, 4)
        return Path(text.value) if text.value else None
    finally:
        for obj in (file, link):
            if obj:
                _call(obj, 2)
        if hr >= 0:
            ole.CoUninitialize()


def state(exe=None, folder=None):
    if exe is None and not (getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS")):
        return None, None, None, "仅打包版可设置登录启动"
    exe = exe or Path(sys.executable)
    try:
        path = (folder or startup_folder()) / "Cetoura.lnk"
        privacy.ensure_safe(path)
        stamp = privacy.file_stamp(path)
        if not stamp:
            return path, stamp, False, "登录后以普通权限启动当前版本"
        owner = _link(path)
        if owner == exe:
            return path, stamp, True, "已指向本版本 · " + str(exe)
        if owner and owner.is_absolute() and re.fullmatch(r"cetoura(?:-[\w.-]+)?\.exe", owner.name, re.I):
            return path, stamp, False, f"当前指向 {owner}。开启并应用后改为本版本"
    except (OSError, ValueError):
        pass
    return None, None, None, "启动目录不可用或同名文件不属于鲸尾，已保留"


@contextmanager
def change(before, enabled, exe=None, folder=None):
    if before is None or enabled == before[2]:
        yield
        return
    if before[2] is None or type(enabled) is not bool or state(exe, folder) != before:
        raise ValueError("登录项已变化，请重新打开设置核对。")
    path, stamp = before[:2]
    original = path.read_bytes() if stamp else None
    if enabled:
        with TemporaryDirectory() as tmp:
            staged = Path(tmp) / "Cetoura.lnk"
            target = exe or Path(sys.executable)
            _link(staged, target)
            if _link(staged) != target:
                raise ValueError("无法核实登录项目标。")
            written = privacy.replace_file(path, staged.read_bytes(), stamp)
    else:
        privacy.ensure_safe(path)
        if privacy.file_stamp(path) != stamp:
            raise ValueError("登录项已变化。")
        path.unlink()
        written = None
    try:
        yield
    except BaseException:
        if privacy.file_stamp(path) == written:
            if original is None:
                path.unlink()
            else:
                privacy.replace_file(path, original, written)
        raise
