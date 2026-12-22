"""按设置页可见范围短期打开输入流，只留最近一次电平。"""
import threading
import time
from .audio import Recorder


class Meters:
    def __init__(self):
        self.streams = {}
        self.levels = {}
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
                    if device in self.streams or device not in self.wanted:
                        continue
                    def level(data, frames, timing, status, d=device):
                        self.levels[d] = min(100, int(Recorder.rms(data)*650))
                    try:
                        import sounddevice as sd
                        stream = sd.InputStream(device=device, channels=1, dtype="float32",
                                                samplerate=16000, blocksize=1024, callback=level)
                        self.streams[device] = stream
                        stream.start()
                    except Exception:
                        self._close(device)
                        self.streams[device] = None
                        self.levels[device] = -1
            time.sleep(.08)
