"""渲染设置各分页（含 AI 整理页提示词预览）用于检查布局。"""

import ctypes
import tkinter as tk
from ctypes import wintypes

from PIL import Image

from app import config as C

from pathlib import Path as _P
_P(".local/screenshots").mkdir(parents=True, exist_ok=True)
from app.ui_settings import SettingsWindow



class Dummy:
    def __init__(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.cfg = C.load()

        class Arc:
            class _P:
                def mkdir(self, **k):
                    pass

            base_dir = _P()

            def stats(self):
                return 0, 0.0

            def purge(self):
                return 0

            def export_manifest(self):
                return None

        self.archive = Arc()

    def open_dict(self):
        pass

    def apply_settings(self, cfg):
        pass

    def restart_as_admin(self):
        pass


d = Dummy()
sw = SettingsWindow(d)
sw.open()
d.root.update()
d.root.update_idletasks()
win = sw.win

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32


class BIH(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD),
                ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


def shot(widget, path):
    widget.update_idletasks()
    hwnd = widget.winfo_id()
    parent = user32.GetParent(hwnd)
    hwnd = parent or hwnd
    w, h = widget.winfo_width(), widget.winfo_height()
    screen = user32.GetDC(0)
    mem = gdi32.CreateCompatibleDC(screen)
    bmp = gdi32.CreateCompatibleBitmap(screen, w, h)
    gdi32.SelectObject(mem, bmp)
    user32.PrintWindow(hwnd, mem, 2)
    bi = BIH()
    bi.biSize = ctypes.sizeof(BIH)
    bi.biWidth = w
    bi.biHeight = -h
    bi.biPlanes = 1
    bi.biBitCount = 32
    buf = ctypes.create_string_buffer(w * h * 4)
    gdi32.GetDIBits(mem, bmp, 0, h, buf, ctypes.byref(bi), 0)
    Image.frombuffer("RGBA", (w, h), buf, "raw", "BGRA", 0, 1).save(path)
    print("saved", path, w, h)


nb = None
for child in win.winfo_children():
    if child.winfo_class() == "TNotebook":
        nb = child
        break
if nb is not None:
    for idx in range(nb.index("end")):
        nb.select(idx)
        win.update()
        shot(win, f".local/screenshots/settings-tab{idx}.png")
print("done")