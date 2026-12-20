"""Offline FP16 process. Only the parent receives recognized text over stdout."""
import json
import os
from pathlib import Path
import struct
import sys

ROOT = Path(__file__).resolve().parent


def send(**fields):
    print(json.dumps(fields, ensure_ascii=False), flush=True)


def run():
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    sys.path.insert(0, str(ROOT))
    args = sys.argv[1:]
    standby = args[:1] == ["--standby"]
    if standby:
        args = args[1:]
    backend = args[0]
    name = {"cuda06": "qwen-fp16", "cuda17": "qwen-17-fp16"}[backend]
    folder = Path(args[1]) if len(args) > 1 else ROOT / name
    # 源码实验可单独启动 worker。打包组件由托盘在创建子进程时隔离缓存。
    if ROOT.name == "experiments":
        from bench_gpu import prepare_work
        prepare_work([folder])
    import numpy as np
    import torch
    from native_asr import FP16, _backend

    torch.set_num_threads(4)
    pipe = sys.stdin.buffer
    if standby:
        _backend()
        if torch.cuda.is_initialized():
            raise RuntimeError("Unexpected CUDA initialization in standby")
        send(standby=backend, protocol=1)
        # EOF (including a parent crash) must never start model loading.
        if pipe.read(1) != b"R":
            return
    model = FP16(folder)
    model.decode(np.zeros(16000, dtype=np.float32))
    if model.last_mode != "graph":
        raise RuntimeError("Graph warmup failed")
    details = {}
    if os.environ.get("CETOURA_REPORT_DEVICE") == "1":
        # Capture the actual CUDA tensor's device, including visibility remapping.
        # Older torch builds can still transcribe without device identification.
        try:
            details["device"] = str(torch.cuda.get_device_properties(model.pos.device).uuid)
        except Exception:
            pass
    send(ready=backend, protocol=1, **details)
    while header := pipe.read(8):
        seq, count = struct.unpack("<II", header)
        if not 0 < count <= 13 * 16000:
            raise ValueError("Invalid audio length")
        data = pipe.read(count * 4)
        if len(data) != count * 4:
            raise EOFError
        result = model.decode(np.frombuffer(data, dtype="<f4").copy())
        if model.last_mode != "graph":
            raise RuntimeError("Graph unavailable")
        send(seq=seq, text=result)


if __name__ == "__main__":
    try:
        run()
    except Exception:
        # Parent logs a generic failure and retries the original segment locally.
        sys.exit(1)
