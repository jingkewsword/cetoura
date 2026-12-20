"""Re-decode one explicitly selected WAV into an unannotated, text-only replay case."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import wave


def capture(wav_path, model_dir, *, engine="sensevoice", model_file="model.int8.onnx",
            tokens_file="tokens.txt", language="auto", engine_factory=None):
    """Use the application's actual segment queue; retain text, not audio or paths."""
    import numpy as np
    from app.segments import LiveTranscript

    with wave.open(str(wav_path), "rb") as wav:
        if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate(), wav.getcomptype()) != (1, 2, 16000, "NONE"):
            raise ValueError("Expected PCM16 mono 16000 Hz WAV; convert a copy explicitly first")
        if not wav.getnframes():
            raise ValueError("Empty WAV")
        frames = wav.readframes(wav.getnframes())
        if len(frames) != wav.getnframes() * 2:
            raise ValueError("Truncated WAV")
    samples = np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32768.0
    if engine_factory is None:
        from app.asr import AsrEngine
        engine_factory = AsrEngine
    # Explicit CPU-only configuration: no profile loading, CUDA worker or preview.
    cfg = dict(model_dir=str(model_dir), engine=engine, model_file=model_file,
               tokens_file=tokens_file, language=language, num_threads=2,
               qwen_final=False, stream_preview=False, partial_enabled=False)
    recognizer = engine_factory(cfg)
    try:
        recognizer.load()
        live = LiveTranscript(recognizer.decode_segment)
        live.feed(samples)
        live.finish()
        parts = live.parts
    finally:
        recognizer.close()
    if not parts:
        raise ValueError("No nonempty decoded segments; no replay case written")
    return dict(parts=list(parts), reference=None, source="offline_wav_redecode",
                engine=engine, language=language)


def main(argv=None, *, capture_fn=capture):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wav", type=Path, help="One explicitly selected WAV; no directory scanning")
    parser.add_argument("--model-dir", required=True, type=Path, help="Existing local CPU model directory")
    parser.add_argument("--engine", choices=("sensevoice", "paraformer"), default="sensevoice")
    parser.add_argument("--model-file", default="model.int8.onnx")
    parser.add_argument("--tokens-file", default="tokens.txt")
    parser.add_argument("--language", default="auto")
    parser.add_argument("--output", required=True, type=Path, help="New private JSONL file; never overwritten")
    args = parser.parse_args(argv)
    if args.output.exists():
        parser.error("Output already exists; choose a new private file")
    try:
        case = capture_fn(args.wav, args.model_dir, engine=args.engine,
                          model_file=args.model_file, tokens_file=args.tokens_file,
                          language=args.language)
        with args.output.open("x", encoding="utf-8") as out:
            out.write(json.dumps(case, ensure_ascii=False) + "\n")
    except (OSError, ValueError, wave.Error) as exc:
        parser.error(str(exc))
    print(f"Captured {len(case['parts'])} ordered segments. Add a human reference before replay.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
