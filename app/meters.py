"""按设置页可见范围短期打开输入流，只留最近一次电平。"""
import threading
import time
import ctypes as ct
from .audio import Recorder
from . import native


class Preview:
    """One callback object per stream. Never free userdata before Pa_CloseStream."""
    def __init__(self, sd, device):
        self.lib = native.lib
        self.ptr = self.lib.meter_new()
        self.seq = 0
        self.stream = None
        try:
            self.stream = sd._StreamBase(
                kind="input", device=device, channels=1, samplerate=16000, blocksize=160,
                latency="low", dtype="float32", userdata=sd._ffi.cast("void *", self.ptr),
                callback=sd._ffi.cast("PaStreamCallback *", ct.cast(self.lib.meter_callback, ct.c_void_p).value))
            self.stream.start()
            self.last = time.monotonic()
        except Exception:
            self.close()
            raise

    def sample(self, now):
        word = self.lib.meter_read(self.ptr)
        if word >> 32 != self.seq:
            self.seq, self.last = word >> 32, now
        if now - self.last > .65:
            raise OSError("preview stalled")
        return ((word & 255), (word >> 8) & 255) if word else (-2, 0)

    def close(self):
        if self.stream is not None:
            self.stream.close(ignore_errors=False)
        self.lib.meter_free(self.ptr)


class Meters:
    def __init__(self):
        self.streams = {}
        self.levels = {}
        self.bands = {}
        self.retry = {}
        self.lock = threading.Lock()
        self.wanted = ()
        self.thread = None

    def request(self, devices):
        self.wanted = tuple(devices)
        self.deadline = time.monotonic() + .9
        if devices and (not self.thread or not self.thread.is_alive()):
            self.thread = threading.Thread(target=self._run, daemon=True)
            self.thread.start()
        return [self.levels.get(d, -2) for d in devices]

    def stop(self):
        self.wanted = ()
        with self.lock:
            for d in list(self.streams):
                self._close(d)

    def _close(self, d):
        stream = self.streams.pop(d, None)
        if stream is not None:
            try:
                stream.close()
            except Exception:
                pass
        self.levels.pop(d, None)
        self.bands.pop(d, None)
        self.retry.pop(d, None)

    def _run(self):
        while True:
            if time.monotonic() > self.deadline:
                self.wanted = ()
            with self.lock:
                for d in list(self.streams):
                    if d not in self.wanted:
                        self._close(d)
                if not self.wanted:
                    return
            for device in self.wanted:
                with self.lock:
                    now = time.monotonic()
                    if device not in self.wanted:
                        continue
                    # System default and its numbered row may refer to one exclusive endpoint.
                    default = self.streams.get(None)
                    if (device is not None and isinstance(default, Preview) and
                            device == getattr(default.stream, "device", None)):
                        if self.streams.get(device) is not None:
                            self._close(device)
                        self.streams[device] = None
                        self.levels[device] = self.levels.get(None, -2)
                        self.bands[device] = self.bands.get(None, -1)
                        continue
                    current = self.streams.get(device)
                    if isinstance(current, Preview):
                        try:
                            self.levels[device], self.bands[device] = current.sample(now)
                        except OSError:
                            self._close(device)
                            self.streams[device] = None
                            self.levels[device] = -1
                            self.retry[device] = now + 2
                        continue
                    if current is not None or now < self.retry.get(device, 0):
                        continue
                    def level(data, frames, timing, status, d=device):
                        self.levels[d] = min(100, int(Recorder.rms(data)*650))
                    try:
                        import sounddevice as sd
                        if native.lib and hasattr(sd, "_StreamBase"):
                            self.streams[device] = Preview(sd, device)
                            continue
                        stream = sd.InputStream(device=device, channels=1, dtype="float32",
                                                samplerate=16000, blocksize=1024, callback=level)
                        self.streams[device] = stream
                        stream.start()
                    except Exception:
                        self._close(device)
                        self.streams[device] = None
                        self.levels[device] = -1
                        self.retry[device] = now + 2
            time.sleep(.012 if native.lib else .08)
