"""Local trial check with a hidden native tray, no input hooks or microphone."""
import ctypes
import logging
import threading
import time

from . import paths, tray
from .gpui_overlay import GpuiOverlay
from .vram import NORMAL

log = logging.getLogger("cetoura")


def run(c):
    ready = threading.Event()
    try:
        if not isinstance(c.overlay, GpuiOverlay):
            raise RuntimeError("GPUI unavailable")
        icon = c.tray = tray.build(c)
        threading.Thread(target=icon.run, args=(lambda _: ready.set(),), daemon=True).start()
        if not ready.wait(5) or not ctypes.windll.user32.IsWindow(ctypes.c_void_p(icon._hwnd)):
            raise RuntimeError("No tray window")
        item = next(x for x in icon.menu.items if x.text == c.game.watch.label)
        if item.checked:
            raise RuntimeError("Unexpected initial state")
        log.info("显存自检：GPUI 就绪，托盘窗口已创建，观察默认关闭")
        c.engine.load()
        worker = c.engine.gpu
        if not worker or not worker.started.wait(95) or not worker.ready:
            raise RuntimeError("CUDA unavailable")
        if c.cfg.get("cuda_standby"):
            device = worker.live_uuid
            stopped, _ = c.engine.set_game_mode(True)
            parked = c.engine._standby
            if not stopped or not parked or c.game.watch.target()[0] is not None:
                raise RuntimeError("Standby transition failed")
            deadline = time.monotonic() + 95
            while parked.live_state == "loading" and time.monotonic() < deadline:
                time.sleep(.05)
            if parked.live_state != "standby":
                raise RuntimeError("Standby unavailable")
            log.info("显存自检：游戏模式轻量待机就绪，观察暂停")
            _, worker = c.engine.set_game_mode(False)
            if worker is not parked or not worker.started.wait(95) or not worker.ready:
                raise RuntimeError("Standby resume failed")
            if not device or worker.live_uuid != device:
                raise RuntimeError("CUDA device changed")
            log.info("显存自检：待机恢复成功，CUDA 设备一致")
        item(icon)
        c.poll()
        end = time.monotonic() + 10
        while not c.game.watch.status and time.monotonic() < end:
            c.timers.run(blocking=False)
            time.sleep(.05)
        c.timers.run(blocking=False)
        if not item.checked or "MiB" not in item.text or "未写入" in item.text:
            raise RuntimeError(item.text)
        log.info("显存自检：已取得设备读数，正在关闭观察")
        item(icon)
        c.poll()
        path = paths.settings_dir() / "logs" / "vram.jsonl"
        stamp = path.stat().st_mtime_ns
        time.sleep(NORMAL + 2)
        if item.checked or path.stat().st_mtime_ns != stamp or not worker.ready:
            raise RuntimeError("Unexpected change after stop")
        log.info("显存自检：关闭后 %s 秒日志未变，CUDA 仍就绪", NORMAL + 2)
        return 0
    except Exception:
        log.exception("显存自检失败")
        return 1
    finally:
        c.quit()
