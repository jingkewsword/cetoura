"""Offline check using the selected local model folder and a fixed synthetic sample."""

import re
import sys
import time

from . import config, online_asr, paths
from .asr import AsrEngine
from .gpu import ROCM

REFERENCE = "今天天气很好我们一起去公园散步"


def run(read_wav):
    root = paths.program_dir()
    report = paths.base_dir() / "9070XT-result.txt"
    folder = online_asr.local_config(config.load())["model_dir"]
    cfg = dict(config.DEFAULTS, model_dir=folder, num_threads=4,
               qwen_final=True, stream_preview=True, final_backend="cpu")
    engine = AsrEngine(cfg)
    with report.open("w", encoding="utf-8") as out:
        def note(message):
            print(message, file=out, flush=True)

        def check_audio(name):
            for i in range(2):
                t0 = time.perf_counter()
                result = engine.decode_segment(audio)
                elapsed = (time.perf_counter() - t0) * 1000
                matches = re.sub(r"[\W_]+", "", result) == REFERENCE
                note(f"  第 {i+1} 次  实际引擎 {engine.last_backend}  {elapsed:.0f} ms  "
                     f"参考文字{'一致' if matches else '不一致'}")
                if engine.last_backend != name or not matches:
                    return False
            return True

        try:
            note(f"鲸尾 9070 XT 离线自检   Windows build {sys.getwindowsversion().build}")
            note("目标环境 torch 2.15.0+rocm10.2.0 / FP16 / original / math SDPA")
            note("固定合成样本，未使用麦克风或剪贴板。")
            audio = read_wav(root / "rocm" / "probe.wav")
            if not 0 < len(audio) <= 12 * 16000:
                raise ValueError("Invalid probe length")
            engine.load()
            note(f"CPU 基线   X-ASR 预览加载{'成功' if engine.streaming else '失败'}")
            ok = check_audio("cpu") and engine.streaming
            for backend in ROCM:
                note(f"{backend} 预热中…")
                cfg["final_backend"] = backend
                t0 = time.perf_counter()
                engine.switch_backend()
                worker = engine.gpu
                worker.started.wait(95)
                if worker.ready:
                    note(f"  {worker.device}  预热 {time.perf_counter()-t0:.1f} 秒")
                    passed = check_audio(backend)
                else:
                    passed = False
                if not passed:
                    note(f"  未通过  {worker.failure or '设备未就绪或结果不一致'}")
                    ok = False
                else:
                    note(f"  {backend} 通过")
                engine.stop_gpu()
            note("全部通过" if ok else "有项目未通过，请检查上面各项的实际引擎及错误阶段。")
            return 0 if ok else 1
        except (Exception, SystemExit) as exc:
            note("自检中断  " + type(exc).__name__)
            return 1
        finally:
            engine.close()
