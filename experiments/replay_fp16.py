"""Replay only the WAVs specified by the caller, with live CPU preview."""

import argparse
from pathlib import Path
from time import perf_counter, sleep

import sherpa_onnx as sh

from app.asr import AsrEngine, STREAM_FILES
from app.segments import LiveTranscript
from .bench_gpu import prepare_work, waveform


def replay(samples, decoder, preview):
    counts = []
    updates = []

    def decode(block):
        counts.append(block.size)
        result = decoder.decode(block)
        if decoder.last_mode != "graph" or not result:
            raise RuntimeError("Invalid segment for GPU timing")
        return result

    session = LiveTranscript(decode, preview, lambda _: updates.append(perf_counter()))
    start = perf_counter()
    try:
        for pos in range(0, len(samples), 512):
            block = samples[pos:pos+512]
            due = start + (pos + len(block))/16000
            sleep(max(0, due - perf_counter()))
            session.feed(block)
        release = perf_counter()
        result = session.finish()
    except BaseException:
        session.cancel()
        raise
    delay = perf_counter() - release
    if not updates or sum(counts) != len(samples):
        raise RuntimeError("Preview or frame coverage check failed")
    print(f"audio={len(samples)/16000:.3f}s parts={len(counts)} "
          f"first={updates[0]-start:.3f}s updates={len(updates)} "
          f"wait={delay:.3f}s chars={len(result)}", flush=True)
    return result


def load_preview(folder):
    tokens, encoder, decoder, joiner = (str(folder / name) for name in STREAM_FILES)
    engine = AsrEngine({})
    engine._online = sh.OnlineRecognizer.from_transducer(
        tokens=tokens, encoder=encoder, decoder=decoder, joiner=joiner,
        num_threads=2, provider="cpu"
    )
    return engine


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("model", type=Path)
    p.add_argument("preview", type=Path)
    p.add_argument("warmup", type=Path)
    p.add_argument("files", nargs="+", type=Path)
    args = p.parse_args()
    prepare_work([args.model, args.preview])
    import torch
    from .native_asr import FP16
    torch.set_num_threads(4)
    engine = load_preview(args.preview)
    decoder = FP16(args.model)
    decoder.decode(waveform(args.warmup))
    for path in args.files:
        replay(waveform(path, segment=False), decoder, engine.new_preview())


if __name__ == "__main__":
    main()
