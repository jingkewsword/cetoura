"""Compare two resident FP16 models, alternating which one goes first."""

import argparse
import json
from pathlib import Path
from statistics import mean, median
from time import perf_counter

import numpy as np

from .bench_gpu import prepare_work, waveform


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("models", nargs=2, type=Path)
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--join", nargs="+", type=int, required=True)
    parser.add_argument("--rounds", type=int, default=4)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    prepare_work(args.models, args.report)
    import torch
    from .native_asr import FP16
    if args.rounds < 2 or args.rounds % 2:
        parser.error("Use a positive even number of timed rounds")
    clips = [waveform(p) for p in args.files]
    if not all(1 <= n <= len(clips) for n in args.join):
        parser.error("Unknown clip number")
    combined = np.concatenate([clips[n-1] for n in args.join])
    if len(combined) > 13 * 16000:
        parser.error("Joined clip exceeds the 13 second segment limit")
    clips.append(combined)
    torch.set_num_threads(4)
    models = [FP16(folder) for folder in args.models]
    rows = []
    reference = {}
    for epoch in range(args.rounds + 1):
        for clip, audio in enumerate(clips, 1):
            order = (0, 1) if (epoch + clip) % 2 else (1, 0)
            for index in order:
                model = models[index]
                torch.cuda.synchronize()
                start = perf_counter()
                result = model.decode(audio)
                torch.cuda.synchronize()
                ms = (perf_counter() - start) * 1000
                if not result or model.last_mode != "graph":
                    raise RuntimeError("No graph output")
                key = (index, clip)
                if reference.setdefault(key, model.tokens) != model.tokens:
                    raise RuntimeError("Output changed on repeated input")
                rows.append(dict(epoch=epoch, clip=clip, model=index, ms=ms,
                                 tokens=len(model.tokens), seconds=len(audio)/16000))
        print("completed round", epoch, flush=True)
    for index in range(2):
        timed = [r for r in rows if r["model"] == index and r["epoch"]]
        short = [r["ms"] for r in timed if r["clip"] < len(clips)]
        long = [r["ms"] for r in timed if r["clip"] == len(clips)]
        print(index, "short median ms", round(median(short)),
              "joined mean ms", round(mean(long)))
    if args.report:
        with args.report.open("x", encoding="utf8") as f:
            json.dump(rows, f, indent=2)


if __name__ == "__main__":
    main()
