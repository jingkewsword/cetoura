# -*- coding: utf-8 -*-
"""配置读写 + 模型下载源（与 DSH 语音输入插件 assets.json 完全一致）。"""

from __future__ import annotations

import json
from pathlib import Path

from . import paths

HF_REV = "2365baeacb507f821a0c8120fcee3d484dba7a07"
HF_REPO = f"https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/resolve/{HF_REV}"
HF_VAD = "https://huggingface.co/csukuangfj/vad/resolve/fba88cd2e921609e7675c3aaf51e0b9b295da4bc/silero_vad.onnx"
MIRROR = "https://hf-mirror.com/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/resolve/" + HF_REV
MIRROR_VAD = "https://hf-mirror.com/csukuangfj/vad/resolve/fba88cd2e921609e7675c3aaf51e0b9b295da4bc/silero_vad.onnx"

# 文件名 -> (字节数, [主源, 镜像])
MODEL_ASSETS: dict[str, tuple[int, list[str]]] = {
    "model.int8.onnx": (239_233_841, [f"{HF_REPO}/model.int8.onnx", f"{MIRROR}/model.int8.onnx"]),
    "tokens.txt": (315_894, [f"{HF_REPO}/tokens.txt", f"{MIRROR}/tokens.txt"]),
    "silero_vad.onnx": (1_807_522, [HF_VAD, MIRROR_VAD]),
}

DEFAULTS: dict = {
    "hotkey": "right ctrl",
    "mode": "hybrid",
    "dict_location": "portable",
    "device": None,
    "language": "auto",
    "num_threads": 2,
    "use_itn": True,
    "engine": "sensevoice",
    "qwen_final": False,
    "final_backend": "cpu",
    "qwen_hotwords": "",
    "model_dir": "",
    "model_file": "model.int8.onnx",
    "tokens_file": "tokens.txt",
    "vad_model": "",
    "max_seconds": 120,
    "normalize_numbers": False,
    "stream_preview": False,
    "min_rms": 0.0015,
    "partial_enabled": True,
    "partial_interval": 0.7,
    "partial_window": 12.0,
    "overlay_enabled": True,
    "overlay_hold_seconds": 3.0,
    "normalize_cjk_spaces": True,
    "apply_dict": True,
    "paste": True,
    "restore_clipboard": False,
    "beep": True,
    "start_minimized": True,
    # 调试归档与日志原文分别控制，默认均关闭。
    "debug_capture": False,
    "debug_keep": 100,
    "log_transcript": False,
    # LLM 后处理（默认关闭；key 复用 DSH）
    "llm_enabled": False,
    "llm_task": "none",
    "llm_provider": "",      # 空 = 自动探测（deepseek 官方 / opencode-go）
    "llm_model": "",
    "llm_timeout": 8,
    "llm_style": "",         # 可选的行文风格提示
    "llm_prompt_custom": "",  # 用户自定义整理要求（追加到系统提示）
}


def default_model_dir() -> str:
    local = paths.models_dir()
    if (local / "model.int8.onnx").is_file() and (local / "tokens.txt").is_file():
        return str(local)
    sd, silero = paths.dsh_model_candidates()
    if (sd / "model.int8.onnx").exists():
        return str(sd)
    return str(local)


def load() -> dict:
    cfg = dict(DEFAULTS)
    path = paths.config_path()
    if path.exists():
        try:
            cfg.update(json.loads(path.read_text(encoding="utf-8")))
        except Exception:
            pass
    if cfg.get("dict_location") not in ("user", "portable"):
        cfg["dict_location"] = "portable"
    if paths.base_dir() != paths.dict_path("portable").parent:
        # 程序目录只读时，配置和词库都使用当前 Windows 用户的数据目录。
        cfg["dict_location"] = "user"
    if not cfg.get("model_dir") or not Path(cfg["model_dir"]).exists():
        cfg["model_dir"] = default_model_dir()
    if not cfg.get("vad_model") or not Path(cfg["vad_model"]).is_file():
        _, silero = paths.dsh_model_candidates()
        local = Path(cfg["model_dir"]) / "silero_vad.onnx"
        candidate = silero / "silero_vad.onnx"
        cfg["vad_model"] = str(local if local.is_file() or not candidate.is_file() else candidate)
    return cfg


def save(cfg: dict) -> None:
    paths.config_path().write_text(
        json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def save_default_if_missing() -> None:
    path = paths.config_path()
    if not path.exists():
        save(load())
