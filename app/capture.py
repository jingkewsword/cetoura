"""One native PortAudio take. Only the non-realtime consumer calls business code."""
import ctypes as ct
import threading

import numpy as np

BLOCK = 512
RATE = 16000


class CaptureError(RuntimeError):
    pass


class Take:
    def __init__(self, lib, sd, device, seconds, feed):
        self.lib = lib
        self.feed = feed
        self.end = threading.Event()
        self.discard = threading.Event()
        self.error = None
        self.worker = None
        self.stream = None
        # Two seconds of device/stop slack above the controller limit.
        self.ptr = lib.capture_new((min(600, max(5, int(seconds))) + 2) * RATE)
        if not self.ptr:
            raise MemoryError("录音缓冲区分配失败")
        self.token = lib.capture_register(self.ptr)
        try:
            self.stream = sd._StreamBase(
                kind="input", device=device, channels=1, samplerate=RATE, blocksize=BLOCK,
                dtype="float32", userdata=sd._ffi.cast("void *", self.token),
                callback=sd._ffi.cast("PaStreamCallback *", ct.cast(lib.capture_callback, ct.c_void_p).value))
        except Exception:
            lib.capture_detach(self.token, True)
            lib.capture_free(self.ptr)
            raise

    def start(self):
        self.stream.start()
        if self.feed is not None:
            self.worker = threading.Thread(target=self._drain, name="audio-feed", daemon=True)
            self.worker.start()

    def copy(self, start, size):
        samples = np.empty(size, dtype=np.float32)
        if size and not self.lib.capture_copy(self.ptr, start, size, samples.ctypes.data):
            raise CaptureError("无法读取完整录音")
        return samples

    def snapshot(self, limit):
        end = self.lib.capture_len(self.ptr)
        size = min(limit, end)
        return self.copy(end - size, size)

    def check_active(self):
        try:
            if not self.stream.active:
                self.error = "麦克风已断开，请检查设备"
        except Exception:
            self.error = "无法确认麦克风状态"
        return self.failure()

    def failure(self):
        status = self.lib.capture_failed(self.ptr)
        if status == 2:
            return "录音缓冲已满，请分段重试"
        if status:
            return "麦克风输入中断，请检查设备后重试"
        return self.error

    def _drain(self):
        offset = 0
        try:
            while not self.discard.is_set():
                # Read end first. A concurrent stop always wakes us for one final drain.
                final = self.end.is_set()
                count = self.lib.capture_len(self.ptr)
                if self.failure():
                    return
                while offset < count and (final or count - offset >= BLOCK):
                    if self.discard.is_set():
                        return
                    size = min(BLOCK, count - offset)
                    self.feed(self.copy(offset, size))
                    offset += size
                if final:
                    return
                self.lib.capture_wait(self.ptr)
        except Exception:
            self.error = "录音处理失败，请重试"

    def stop(self, discard):
        if discard:
            self.discard.set()
        closed = False
        try:
            try:
                self.stream.stop(ignore_errors=False)
            finally:
                self.stream.close(ignore_errors=False)
                closed = True
        except Exception:
            self.error = "停止麦克风失败，请检查设备"
        finally:
            self.lib.capture_detach(self.token, closed)
            self.end.set()
            self.lib.capture_wake(self.ptr)
            if self.worker and self.worker.ident is not None:
                self.worker.join()
        try:
            failure = self.failure()
            if failure and not discard:
                raise CaptureError(failure)
            if not closed:
                return np.empty(0, dtype=np.float32), None
            metrics = (ct.c_float * 2)()
            self.lib.capture_final(self.ptr, metrics)
            return self.copy(0, self.lib.capture_len(self.ptr)), tuple(metrics)
        finally:
            self.lib.capture_free(self.ptr)
            self.ptr = None
