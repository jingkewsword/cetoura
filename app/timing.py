"""本地听写分段统计。每次只给后台写入线程传递白名单字段和单调时钟差值。"""
from __future__ import annotations

from datetime import datetime
import json
import math
import queue
import statistics
import threading
import time
import uuid

from . import cleanup, paths, privacy, __version__


MAX_BYTES = 1024 * 1024
BACKUPS = 3
STAGES = {
    "stop_queue": ("request", "stop"),
    "recorder": ("stop", "stopped"),
    "decode_queue": ("stopped", "decode"),
    "tail": ("decode", "finish_sent"),
    "last_sentence": ("finish_sent", "sentence"),
    "task_end": ("sentence", "task_done"),
    "cloud": ("finish_sent", "task_done"),
    "recognition": ("decode", "attempted"),
    "fallback": ("retry", "retried"),
    "postprocess": ("recognized", "processed"),
    "archive": ("processed", "queued"),
    "main_queue": ("queued", "received"),
    "confirmation": ("waiting", "write"),
    "write": ("write", "end"),
    "total": ("request", "end"),
    "session": ("start", "end"),
}
OUTCOMES = ("sent", "dispatched", "copied", "cancelled", "empty", "silent", "short", "start_error",
            "decode_error", "write_error", "quit")


def path():
    return paths.settings_dir() / "logs" / "timing.jsonl"


def _files():
    current = path()
    return [current, *(current.with_suffix(f".jsonl.{i}") for i in range(1, BACKUPS + 1))]


def _append(row):
    data = (json.dumps(row, separators=(",", ":"), allow_nan=False) + "\n").encode("ascii")
    files = _files()
    for path_item in files:
        privacy.ensure_safe(path_item)
    current = files[0]
    current.parent.mkdir(parents=True, exist_ok=True)
    if current.exists() and current.stat().st_size + len(data) > MAX_BYTES:
        for src, dst in reversed(list(zip(files, files[1:]))):
            if src.exists():
                src.replace(dst)
    with current.open("ab") as stream:
        stream.write(data)


def summary():
    """只汇总已写入的成功发送，跳过中断写入的残行。"""
    totals = []
    count = retries = 0
    for file in _files():
        try:
            with file.open("rb") as stream:
                for line in stream:
                    try:
                        row = json.loads(line)
                        value = row["ms"].get("total")
                        if row["outcome"] not in OUTCOMES:
                            continue
                    except (ValueError, TypeError, AttributeError, KeyError, RecursionError):
                        continue
                    count += 1
                    retries += int(row.get("fallback") is True)
                    if (row["outcome"] == "sent" and type(value) in (float, int)
                            and 0 <= value < 1e12):
                        totals.append(value)
        except FileNotFoundError:
            continue
    result = f"共 {count} 次，回退 {retries} 次，已发送 {len(totals)} 次"
    if totals:
        p95 = sorted(totals)[math.ceil(.95 * len(totals)) - 1]
        result += f" · 发送耗时中位 {statistics.median(totals):.0f} ms，P95 {p95:.0f} ms"
    return result


class TimingLog:
    """一个控制器一个有界队列。切换开关时废弃旧采集期，迟到回调不能重启写入。"""

    def __init__(self):
        self.pending = queue.Queue(128)
        self.worker = None
        self.period = None
        self.failed = False

    def enable(self, enabled):
        if enabled is True:
            if self.period is None:
                self.period = object()
        else:
            self.period = None

    def begin(self, profile):
        if self.period is None:
            return OFF
        return Sample(self, profile)

    def submit(self, sample, row):
        if sample.period is not self.period:
            return
        try:
            if self.worker is None:
                worker = threading.Thread(target=self._write, daemon=True, name="timing-log")
                worker.start()
                self.worker = worker
            self.pending.put_nowait((sample, row))
        except (queue.Full, RuntimeError, OSError):
            self.failed = True

    def report(self):
        result = summary()
        if self.failed:
            result += "。本次运行有记录未写入，请检查日志目录与剩余空间。"
        return result

    def _write(self):
        while True:
            item = self.pending.get()
            try:
                if item is None:
                    return
                sample, row = item
                if sample.connected and sample.closed.wait(1):
                    row["ms"]["close"] = sample.close_ms
                if sample.period is self.period:
                    _append(row)
            except Exception:
                # Keep errors and file paths out of application logs.
                self.failed = True
            finally:
                self.pending.task_done()

    def shutdown(self):
        if self.worker is not None:
            try:
                self.pending.put_nowait(None)
            except queue.Full:
                return
            self.worker.join(1.2)


class Sample:
    """一个样本只绑定一次录音。网络关闭可晚于主线程提交，只有写入线程等它。"""

    def __init__(self, sink, profile):
        self.sink = sink
        self.period = sink.period
        self.lock = threading.Lock()
        self.times = {"start": time.monotonic()}
        self.connected = False
        self.closed = threading.Event()
        self.close_ms = None
        kind, edit = profile.get("kind"), cleanup.mode_for(profile)
        self.kind = kind if kind in ("local", "qwen", "qwen_stream", "qwen_message", "funasr", "openai") else "other"
        self.edit = edit if edit in cleanup.MODES else "other"
        self.at = datetime.now().astimezone().isoformat(timespec="milliseconds")

    def mark(self, name, when=None):
        with self.lock:
            if self.times is not None:
                if name == "attempted" and name in self.times:
                    return
                self.times[name] = time.monotonic() if when is None else when
                if name == "stop":
                    self.times.setdefault("request", self.times[name])

    def disconnected(self, start):
        self.close_ms = round((time.monotonic() - start) * 1000, 2)
        self.closed.set()

    def finish(self, outcome):
        with self.lock:
            if self.times is None:
                return
            times, self.times = self.times, None
            times["end"] = time.monotonic()
        ms = {name: round(1000 * (times[b] - times[a]), 2)
              for name, (a, b) in STAGES.items() if a in times and b in times and times[b] >= times[a]}
        self.sink.submit(self, dict(version=__version__, at=self.at, id=uuid.uuid4().hex, kind=self.kind, edit=self.edit,
                                    outcome=outcome if outcome in OUTCOMES else "other",
                                    fallback="retry" in times, ms=ms))


class _Off:
    def mark(self, name, when=None):
        pass

    def finish(self, outcome):
        pass


OFF = _Off()
