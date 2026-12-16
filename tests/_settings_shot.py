"""Windows GPUI 截图自检。只向本次启动的子进程发送合成数据。"""
import argparse
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import queue
import subprocess
import tempfile
import time
from unittest.mock import Mock, patch

from PIL import Image

from app import config, paths, settings_bridge
from app.archive import Archive


def window_for(pid):
    user = ctypes.windll.user32
    handles = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _):
        handle = wintypes.HWND(hwnd)
        owner = wintypes.DWORD()
        user.GetWindowThreadProcessId(handle, ctypes.byref(owner))
        if owner.value == pid and user.IsWindowVisible(handle):
            title = ctypes.create_unicode_buffer(128)
            user.GetWindowTextW(handle, title, 128)
            if title.value == "Cetoura 设置":
                handles.append(hwnd)
        return True

    user.EnumWindows(visit, 0)
    return handles[0] if handles else None


def client_image(hwnd):
    """Capture this DirectComposition client, including on a mixed-DPI desktop."""
    user, gdi = ctypes.windll.user32, ctypes.windll.gdi32
    user.GetDC.restype = gdi.CreateCompatibleDC.restype = wintypes.HDC
    gdi.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    gdi.SelectObject.restype = wintypes.HANDLE
    handle = wintypes.HWND(hwnd)
    rect = wintypes.RECT()
    user.GetClientRect(handle, ctypes.byref(rect))
    w, h = rect.right, rect.bottom
    dc = wintypes.HDC(user.GetDC(handle))
    temp = wintypes.HDC(gdi.CreateCompatibleDC(dc))
    bitmap = wintypes.HBITMAP(gdi.CreateCompatibleBitmap(dc, w, h))
    old = gdi.SelectObject(temp, bitmap)
    try:
        buf = ctypes.create_string_buffer(w * h * 4)
        # PW_CLIENTONLY | PW_RENDERFULLCONTENT
        if not user.PrintWindow(handle, temp, 3) or gdi.GetBitmapBits(bitmap, len(buf), buf) != len(buf):
            raise RuntimeError("cannot capture settings window")
        return Image.frombytes("RGB", (w, h), buf.raw, "raw", "BGRX", 0, 1)
    finally:
        gdi.SelectObject(temp, wintypes.HANDLE(old))
        gdi.DeleteObject(bitmap)
        gdi.DeleteDC(temp)
        user.ReleaseDC(handle, dc)


def capture(exe, output, folder, pages):
    c = Mock(state="idle", capturing_key=False, last_dictation="我觉得，我觉得先把听写结果保存下来。")
    c.cfg = dict(config.DEFAULTS, model_dir=str(folder), dict_location="user", llm_task="light")
    c.archive = Archive.for_settings(c.cfg)
    c.engine.final_status = "本地模型就绪"
    c.lexicon_path = paths.prepare_dict("user")
    c.lexicon_path.write_text("鲸尾\nCetoura\nLuna|lu na\n鲸围=>鲸尾\n", encoding="utf-8")
    events = queue.Queue()
    c.post = lambda event, data: events.put((event, data))
    bridge = settings_bridge.NativeSettings(c)
    launch = subprocess.Popen

    def debug_launch(*args, **kwargs):
        kwargs["stderr"] = None
        kwargs["env"]["RUST_BACKTRACE"] = "1"
        return launch(*args, **kwargs)

    with patch.object(subprocess, "Popen", debug_launch), \
            patch.object(settings_bridge, "executable", return_value=exe), \
            patch.object(settings_bridge.settings_actions, "microphones", return_value=[("系统默认", None)]):
        if not bridge.open(pages[0]):
            raise RuntimeError("settings launch failed")
        proc = bridge.process

        def pump(seconds):
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                try:
                    event, payload = events.get(timeout=.04)
                except queue.Empty:
                    continue
                if event == "settings_exit":
                    raise RuntimeError(f"settings quit: {payload[1]}")
                bridge.handle(event, *payload)

        try:
            for _ in range(80):
                pump(.1)
                hwnd = window_for(proc.pid)
                if hwnd:
                    break
            if not hwnd:
                raise RuntimeError("no GPUI window")
            user = ctypes.windll.user32
            # GPUI registers its window class with the executable's icon group 1.
            get_class = user.GetClassLongPtrW
            get_class.restype = ctypes.c_size_t
            if not get_class(wintypes.HWND(hwnd), -14):  # GCLP_HICON
                raise RuntimeError("missing GPUI window class icon")
            user.SetWindowPos(wintypes.HWND(hwnd), wintypes.HWND(-1), 0, 0, 0, 0, 0x13)
            for i, page in enumerate(pages):
                if i:
                    bridge._send(proc, dict(ok=True, message="", navigate=page))
                pump(.9)
                # Target only this process, even across monitors with different DPIs.
                image = client_image(hwnd)
                if image.getbbox() is None:
                    raise RuntimeError("empty frame")
                image.save(output / f"{page}.png")
                print(page, image.size)
        finally:
            bridge.close()
            proc.wait(timeout=5)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("exe", type=Path)
    parser.add_argument("pages", nargs="*", default=["overlay", "manage_words", "review", "about"])
    args = parser.parse_args()
    ctypes.windll.user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
    out = Path(".local/screenshots")
    out.mkdir(parents=True, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if k.upper() in {
        "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "SYSTEMDRIVE", "PROGRAMDATA", "PATH",
        "PROGRAMFILES", "PROGRAMFILES(X86)",
    }}
    with tempfile.TemporaryDirectory() as tmp, \
            patch.dict(os.environ, dict(env, APPDATA=tmp, USERPROFILE=tmp, DSH_HOME=str(Path(tmp) / ".dsh")), clear=True), \
            patch.object(paths, "base_dir", return_value=Path(tmp)), \
            patch.object(paths, "settings_dir", side_effect=paths.user_dir):
        capture(args.exe.resolve(), out, Path(tmp), args.pages)
