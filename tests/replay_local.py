"""以采样时钟重放用户明确指定的 WAV，不开麦克风、不触发粘贴、不写识别文本。

在项目目录运行 python -m tests.replay_local FILE.wav [OTHER.wav]。
测量边界为送完音频至模型定稿，不含设备、界面、剪贴板及目标应用。
"""
import argparse
from pathlib import Path
from time import perf_counter, sleep

from app import config, online_asr
from app.asr import AsrEngine
from app.audio import SAMPLE_RATE
from app.main import read_wav
from app.segments import LiveTranscript


def replay(engine, samples):
    costs = []
    previews = []
    t0 = perf_counter()

    def decode(audio):
        start = perf_counter()
        text = engine.decode_segment(audio)
        costs.append((audio.size, start-t0, perf_counter()-start))
        return text

    def display(_text):
        previews.append(perf_counter() - t0)

    live = LiveTranscript(decode, engine.new_preview(), display)
    t0 = perf_counter()
    max_delay = 0
    for i in range(0, len(samples), 512):
        frame = samples[i:i+512]
        due = t0 + (i + len(frame)) / SAMPLE_RATE
        sleep(max(0, due - perf_counter()))
        max_delay = max(max_delay, perf_counter() - due)
        live.feed(frame)
    released = perf_counter()
    result = live.finish()
    elapsed = perf_counter() - released
    assert sum(size for size, _, _ in costs) == len(samples)
    preview = f"{previews[0]:.2f}s" if previews else "-"
    print(f"{len(samples)/SAMPLE_RATE:.3f}s, {len(costs)} segments, "
          f"first preview {preview}, {len(previews)} changes, "
          f"max feed delay {max_delay*1000:.0f}ms, final wait {elapsed:.3f}s, "
          f"{len(result)} chars", flush=True)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("wav", nargs="+", type=Path)
    args = parser.parse_args()
    cfg = dict(online_asr.local_config(config.load()), stream_preview=True, partial_enabled=True,
               qwen_final=True, final_backend="cpu", num_threads=4, qwen_hotwords="")
    engine = AsrEngine(cfg)
    engine.load()
    if not engine.streaming or engine._final is None:
        raise RuntimeError("本次对照需要 X-ASR 和 Qwen3-ASR")
    for path in args.wav:
        replay(engine, read_wav(path))


if __name__ == "__main__":
    main()
