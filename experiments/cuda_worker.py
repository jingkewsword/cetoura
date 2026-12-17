"""Offline FP16 process. Only the parent receives recognized text over stdout."""
import json
import os
from pathlib import Path
import re
import struct
import sys

ROOT = Path(__file__).resolve().parent
STAGE = "startup"
OUTPUT = sys.stdout


def send(**fields):
    print(json.dumps(fields, ensure_ascii=False), file=OUTPUT, flush=True)


class No9070XT(RuntimeError):
    pass


def select_amd(torch):
    if not torch.version.hip or not torch.cuda.is_available():
        raise No9070XT()
    for index in range(torch.cuda.device_count()):
        props = torch.cuda.get_device_properties(index)
        arch = getattr(props, "gcnArchName", "").split(":")[0]
        if arch == "gfx1201" and re.search(r"\bRX\s+9070\s*XT\b", props.name, re.I):
            torch.cuda.set_device(index)
            return index
    raise No9070XT()


def run():
    global STAGE
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    sys.path.insert(0, str(ROOT))
    STAGE = "imports"
    import numpy as np
    import torch

    backend = sys.argv[1]
    name = {"cuda06": "qwen-fp16", "cuda17": "qwen-17-fp16",
            "rocm06": "qwen-fp16", "rocm17": "qwen-17-fp16"}[backend]
    mode = "graph"
    details = {}
    torch.set_num_threads(4)
    if backend.startswith("rocm"):
        STAGE = "device"
        index = select_amd(torch)
        STAGE = "fp_check"
        x = torch.tensor([[1, 2], [3, 4]], dtype=torch.float16, device="cuda")
        if (x @ x).cpu().tolist() != [[7, 10], [15, 22]]:
            raise ArithmeticError()
        # Use the portable attention path for the first Radeon trial.
        torch.backends.cuda.enable_flash_sdp(False)
        torch.backends.cuda.enable_mem_efficient_sdp(False)
        torch.backends.cuda.enable_cudnn_sdp(False)
        torch.backends.cuda.enable_math_sdp(True)
        mode = "original"
        details = dict(mode="original-math", device=f"RX 9070 XT / gfx1201 / {index}")
    STAGE = "model"
    from native_asr import FP16
    model = FP16(Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / name)
    STAGE = "warmup"
    model.decode(np.zeros(16000, dtype=np.float32), mode=mode)
    if model.last_mode != mode:
        raise RuntimeError("Unexpected warmup mode")
    send(ready=backend, protocol=1, **details)
    STAGE = "decode"
    pipe = sys.stdin.buffer
    while header := pipe.read(8):
        seq, count = struct.unpack("<II", header)
        if not 0 < count <= 13 * 16000:
            raise ValueError("Invalid audio length")
        data = pipe.read(count * 4)
        if len(data) != count * 4:
            raise EOFError
        result = model.decode(np.frombuffer(data, dtype="<f4").copy(), mode=mode)
        if model.last_mode != mode:
            raise RuntimeError("Unexpected decode mode")
        send(seq=seq, text=result)


if __name__ == "__main__":
    # Keep runtime banners, including native DLL output, out of the JSON pipe.
    OUTPUT = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8")
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    try:
        run()
    except Exception as exc:
        send(error=f"{STAGE}:{type(exc).__name__}")
        sys.exit(1)
