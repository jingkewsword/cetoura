"""Batch-one replay benchmark. Prints timings and agreement, never transcripts."""

import argparse
import hashlib
import json
import os
import statistics
import time
import wave
from pathlib import Path

import numpy as np


def prepare_work(folders, report=None):
    # Also support running bench_gpu.py directly from the checkout.
    if not __package__:
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from app.model_storage import cache_environment, check_output

    roots = list(folders)
    for folder in folders:
        for path in (folder, folder.resolve()):
            if path.name.lower() in {"qwen-fp16", "qwen-17-fp16", "qwen3-asr", "x-asr"}:
                roots.append(path.parent)
    if os.environ.get("CETOURA_MODEL_ROOT"):
        roots.append(Path(os.environ["CETOURA_MODEL_ROOT"]))
    if report:
        check_output(report, roots)
    parent = Path(__file__).resolve().parents[1] / ".tmp-run" / "model-cache"
    os.environ.update(cache_environment(parent, roots))


def waveform(path, *, segment=True):
    with wave.open(str(path)) as reader:
        if reader.getnchannels() != 1 or reader.getsampwidth() != 2:
            raise ValueError("Expected mono PCM16 WAV")
        data = np.frombuffer(reader.readframes(reader.getnframes()), dtype="<i2")
        data = data.astype(np.float32) / 32768
        hz = reader.getframerate()
    if hz != 16000:
        data = np.interp(np.linspace(0, len(data)-1, int(len(data)*16000/hz)),
                         np.arange(len(data)), data).astype(np.float32)
    if not len(data) or (segment and len(data) > 16000 * 13):
        raise ValueError("Use non-empty dictation segments of at most 13 seconds")
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path)
    parser.add_argument("files", type=Path, nargs="+")
    parser.add_argument("--join", type=int, nargs="+", help="One-based file numbers for a long case")
    parser.add_argument("--rounds", type=int, default=2)
    parser.add_argument("--modes", nargs="+", default=["original", "static", "graph"],
                        choices=["original", "static", "graph", "cpu"])
    parser.add_argument("--capacity", type=int, default=640)
    parser.add_argument("--math-sdpa", action="store_true",
                        help="Force PyTorch's math attention backend for comparison")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    prepare_work([args.model], args.report)
    if args.rounds < 1 or len(set(args.modes)) != len(args.modes):
        parser.error("Use positive rounds and unique modes")
    clips = [waveform(path) for path in args.files]
    if args.join:
        if not all(1 <= i <= len(clips) for i in args.join):
            parser.error("Unknown file number")
        combined = np.concatenate([clips[i-1] for i in args.join])
        if len(combined) > 13 * 16000:
            parser.error("Combined segment is longer than 13 seconds")
        clips.append(combined)
    root = args.model
    if args.modes == ["cpu"]:
        if args.math_sdpa:
            parser.error("--math-sdpa is CUDA-only")
        import sherpa_onnx as sh
        start = time.perf_counter()
        model = sh.OfflineRecognizer.from_qwen3_asr(
            conv_frontend=str(root/"conv_frontend.onnx"),
            encoder=str(root/"encoder.int8.onnx"), decoder=str(root/"decoder.int8.onnx"),
            tokenizer=str(root/"tokenizer"), provider="cpu", num_threads=4,
            hotwords="", max_total_len=1024, max_new_tokens=384
        )

        def decode(samples, mode):
            stream = model.create_stream()
            stream.accept_waveform(16000, samples)
            model.decode_stream(stream)
            return stream.result.text.strip(), [], 0
    else:
        if "cpu" in args.modes:
            parser.error("Run the CPU baseline separately in the app environment")
        if __package__:
            from .native_asr import FP16
        else:
            from native_asr import FP16
        import torch
        torch.set_num_threads(4)
        if args.math_sdpa:
            torch.backends.cuda.enable_flash_sdp(False)
            torch.backends.cuda.enable_mem_efficient_sdp(False)
            torch.backends.cuda.enable_cudnn_sdp(False)
            torch.backends.cuda.enable_math_sdp(True)
        print("torch", torch.__version__, "device", torch.cuda.get_device_name())
        start = time.perf_counter()
        model = FP16(root, capacity=args.capacity)
        torch.cuda.synchronize()

        def decode(samples, mode):
            text = model.decode(samples, mode)
            torch.cuda.synchronize()
            if model.last_mode != mode:
                raise RuntimeError("Clip too large for the requested cache")
            return text, model.tokens, round(torch.cuda.max_memory_reserved()/2**20)
    print("model load (s)", round(time.perf_counter()-start, 3), flush=True)
    rows = []
    reference = {}
    for epoch in range(args.rounds + 1):
        for i, audio in enumerate(clips):
            order = args.modes if (epoch+i) % 2 == 0 else args.modes[::-1]
            for mode in order:
                start = time.perf_counter()
                text, tokens, mib = decode(audio, mode)
                seconds = time.perf_counter() - start
                key = hashlib.sha256(text.encode()).hexdigest()
                agree = reference.setdefault(i, (key, tokens)) == (key, tokens)
                row = dict(epoch=epoch, clip=i+1, duration=len(audio)/16000, mode=mode,
                           elapsed=seconds, characters=len(text), tokens=len(tokens),
                           agrees=agree, torch_reserved_mib=mib)
                rows.append(row)
                print(json.dumps(row), flush=True)
    for mode in args.modes:
        selected = [r for r in rows if r["mode"] == mode and r["epoch"] > 0]
        elapsed = [r["elapsed"] for r in selected]
        print(mode, len(elapsed), "median", statistics.median(elapsed),
              "total", sum(elapsed), "disagreements", sum(not r["agrees"] for r in selected))
    if args.report:
        with args.report.open("x", encoding="utf-8") as out:
            json.dump(rows, out, indent=2)
    if any(not row["agrees"] for row in rows):
        raise SystemExit("Output differed between modes or repeats. Check before using timings.")


if __name__ == "__main__":
    main()
