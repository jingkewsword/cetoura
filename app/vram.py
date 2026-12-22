"""Session-only advice. No access to audio, text or switching commands."""
from __future__ import annotations

import ctypes
from datetime import datetime
import json
import threading
import time

from . import paths, privacy
from .gpu import FOLDERS, selection

MIB = 1024 * 1024
LIMIT = 1024 * 1024
NORMAL, CONFIRM = 30, 5


class _Memory(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint64) for name in ("total", "free", "used")]


class Nvml:
    """Resolve the warmed-up model's UUID, never an ordinal or a partial UUID."""
    def __init__(self):
        dll = ctypes.WinDLL("nvml.dll", winmode=0x800)  # LOAD_LIBRARY_SEARCH_SYSTEM32
        self.dll = dll
        # Resolve even the shutdown symbol before acquiring a reference.
        self.shutdown = dll.nvmlShutdown
        if dll.nvmlInit_v2():
            raise OSError
        self.uuid = None

    def read(self, uuid):
        if uuid != self.uuid:
            handle = ctypes.c_void_p()
            found = ctypes.create_string_buffer(96)
            if (self.dll.nvmlDeviceGetHandleByUUID(uuid, ctypes.byref(handle))
                    or not handle.value
                    or self.dll.nvmlDeviceGetUUID(handle, found, len(found))
                    or found.value != uuid):
                raise OSError
            self.uuid, self.handle = uuid, handle
        m = _Memory()
        if (self.dll.nvmlDeviceGetMemoryInfo(self.handle, ctypes.byref(m))
                or m.total < MIB or m.total >= 2**63
                or m.free > m.total or m.used > m.total - m.free):
            raise OSError
        return m.free, m.total


class Pressure:
    def __init__(self):
        self.reset()

    def reset(self):
        self.since = self.last = None
        self.low = False

    def observe(self, free, now):
        # A sleep/resume gap cannot count as sustained pressure.
        if self.last is not None and now - self.last > 2 * CONFIRM:
            self.reset()
        self.last = now
        if free <= 1024 * MIB:
            if self.since is None:
                self.since = now
            if now - self.since >= 10:
                self.low = True
        else:
            self.since = None
            if free >= 1536 * MIB:
                self.low = False
        if self.low:
            return "持续紧张，建议开启游戏模式", CONFIRM
        if self.since is not None:
            return "余量低，复核中", CONFIRM
        return "无需避让", NORMAL


def _record(memory, reason):
    path = paths.settings_dir() / "logs" / "vram.jsonl"
    from . import __version__
    row = dict(version=__version__, time=datetime.now().astimezone().isoformat(timespec="seconds"),
               free_mib=memory[0] // MIB if memory else None,
               total_mib=memory[1] // MIB if memory else None, reason=reason)
    data = (json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8")
    privacy.ensure_safe(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.stat().st_size + len(data) > LIMIT:
        backup = path.with_suffix(".jsonl.1")
        privacy.ensure_safe(backup)
        path.replace(backup)
    with path.open("ab") as stream:
        stream.write(data)


class VramWatch:
    def __init__(self, controller):
        self.c = controller
        self.session = None
        self.status = ""
        self._source = None
        self._lock = threading.Lock()

    @property
    def enabled(self):
        return self.session is not None

    def target(self):
        c = self.c
        if c.game.pending or c.game.enabled or c.engine.game_mode:
            return None, "手动切换优先，暂停观察"
        if selection(c.engine.cfg) not in FOLDERS:
            return None, "当前方案不用 CUDA"
        w = c.engine.gpu
        if w is None or w.state == "loading":
            return None, "等待 CUDA 就绪"
        if w.backend != selection(c.engine.cfg) or not w.live_uuid:
            return None, "CUDA 设备未确认，不作建议"
        return w, ""

    @property
    def label(self):
        if not self.enabled:
            return "开启显存观察（仅本次，记录本机日志）"
        worker, reason = self.target()
        if worker is None:
            return "显存观察 · " + reason
        return "显存观察 · " + (self.status if self._source is worker else "正在读取")

    def toggle(self):
        if self.enabled:
            self.stop()
        else:
            self.session = threading.Event()
            threading.Thread(target=self._run, args=(self.session,), daemon=True,
                             name="vram-watch").start()
        self.c.tray.update_menu()

    def stop(self):
        with self._lock:
            if self.session:
                self.session.set()
                self.session = None
                self.status = ""
                self._source = None

    def refresh(self):
        if self.session:
            self._source = None
            self.session.set()

    def _run(self, session):
        reader = previous = None
        pressure = Pressure()
        try:
            while session is self.session:
                session.clear()
                if session is not self.session:
                    return
                worker, reason = self.target()
                if previous is not worker:
                    pressure.reset()
                    previous = worker
                memory, delay = None, NORMAL
                if worker is not None:
                    try:
                        reader = reader or Nvml()
                        uuid = worker.live_uuid
                        if not uuid:
                            raise OSError
                        memory = reader.read(uuid)
                    except (AttributeError, OSError):
                        reason = "读数不可用，不作建议"
                        if reader:
                            reader.shutdown()
                            reader = None
                    else:
                        reason, delay = pressure.observe(memory[0], time.monotonic())
                        if pressure.low and self.c.state != "idle":
                            reason = "持续紧张，听写结束后再考虑游戏模式"
                if memory is None:
                    pressure.reset()
                with self._lock:
                    if session is not self.session:
                        return
                    if session.is_set() or self.target()[0] is not worker:
                        pressure.reset()
                        continue
                    status = reason
                    if memory:
                        status = f"可用 {memory[0] // MIB}/{memory[1] // MIB} MiB · {reason}"
                    try:
                        _record(memory, reason)
                    except (OSError, ValueError):
                        status += "（日志未写入）"
                    if self.status != status or self._source is not worker:
                        self.status, self._source = status, worker
                        self.c.post("vram_status", session)
                session.wait(delay)
        finally:
            if reader:
                reader.shutdown()
