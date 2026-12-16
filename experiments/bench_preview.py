"""Measure the streaming preview alone on Windows. Never print recognized text."""

import argparse
import ctypes as c
import json
import os
from pathlib import Path
from statistics import median
from time import perf_counter, process_time, sleep

import sherpa_onnx as sh

from app.asr import AsrEngine, STREAM_FILES
from .bench_gpu import prepare_work, waveform


class Counters(c.Structure):
    _fields_ = [("cb", c.c_uint32), ("faults", c.c_uint32)] + [
        (name, c.c_size_t) for name in
        ("peak", "working", "pp", "p", "np", "n", "page", "peak_page", "private")
    ]


def memory():
    buf = Counters()
    buf.cb = c.sizeof(buf)
    if not c.windll.psapi.GetProcessMemoryInfo(c.c_void_p(-1), c.byref(buf), buf.cb):
        raise c.WinError()
    return (buf.working / 2**20, buf.private / 2**20)


def cpu(start, before):
    return round(100 * (process_time() - before) / (perf_counter() - start) /
                 (os.cpu_count() or 1), 3)


def idle():
    start, before = perf_counter(), process_time()
    sleep(3)
    return cpu(start, before)


def run(engine, audio, baseline):
    start, before = perf_counter(), process_time()
    accept = engine.new_preview()
    previous = ""
    times = []
    costs = []
    samples = []
    for i in range(0, len(audio), 512):
        frame = audio[i:i+512]
        due = start + (i + len(frame)) / 16000
        sleep(max(0, due - perf_counter()))
        t = perf_counter()
        text = accept(frame)
        now = perf_counter()
        costs.append((now - t) * 1000)
        if text and text != previous:
            previous = text
            times.append(now - start)
        samples.append(memory())
    pct = cpu(start, before)
    if not times:
        raise RuntimeError("No preview")
    gaps = [b - a for a, b in zip(times, times[1:])]
    print(json.dumps(dict(seconds=len(audio)/16000, cpu_pct=pct,
                          first_s=round(times[0], 3), updates=len(times),
                          median_update_gap_s=round(median(gaps), 3) if gaps else None,
                          max_frame_ms=round(max(costs), 2),
                          peak_delta_mib=[round(max(col)-base, 1) for col, base
                                          in zip(zip(*samples), baseline)])), flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    p.add_argument("files", nargs="+", type=Path)
    args = p.parse_args()
    prepare_work([args.folder])
    clips = [waveform(f, segment=False) for f in args.files]
    tokens, enc, dec, join = (str(args.folder / name) for name in STREAM_FILES)
    engine = AsrEngine({})
    baseline = memory()
    print("logical CPUs", os.cpu_count(), "working/private MiB", baseline, flush=True)
    engine._online = sh.OnlineRecognizer.from_transducer(
        tokens=tokens, encoder=enc, decoder=dec, joiner=join, num_threads=2, provider="cpu"
    )
    for phase in ["loaded", "after"]:
        if phase == "after":
            for clip in clips:
                run(engine, clip, baseline)
        print(phase, "idle CPU %", idle(), "delta MiB",
              [round(a-b, 1) for a, b in zip(memory(), baseline)], flush=True)


if __name__ == "__main__":
    main()
