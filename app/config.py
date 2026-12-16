# -*- coding: utf-8 -*-
"""配置读写 + 模型下载源（与 DSH 语音输入插件 assets.json 完全一致）。"""

from __future__ import annotations

import json
from pathlib import Path

from . import cleanup, paths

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

# 基础套件的内容指纹。镜像与主源使用相同的校验值。
MODEL_SHA256 = {
    "model.int8.onnx": "c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51",
    "tokens.txt": "f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc",
    "silero_vad.onnx": "a35ebf52fd3ce5f1469b2a36158dba761bc47b973ea3382b3186ca15b1f5af28",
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
    "trim_period": False,
    "normalize_cjk_spaces": True,
    "apply_dict": True,
    "paste": True,
    "beep": True,
    "start_minimized": True,
    # 归档内容与分段耗时分别授权。旧版开关仅在加载时读取。
    "save_audio": False,
    "save_transcript": False,
    "debug_keep": 100,
    "log_timing": False,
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
    if paths.packaged() or ((local / "model.int8.onnx").is_file() and (local / "tokens.txt").is_file()):
        return str(local)
    sd, _ = paths.dsh_model_candidates()
    if (sd / "model.int8.onnx").exists():
        return str(sd)
    return str(local)


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (FileNotFoundError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _download_paths(cfg, source, target):
    """只转换本程序管理的套件，便携目录整体搬迁后仍能使用。"""
    cfg = dict(cfg)
    if Path(cfg.get("model_dir") or "") == source:
        cfg["model_dir"] = str(target)
    if Path(cfg.get("vad_model") or "") == source / "silero_vad.onnx":
        cfg["vad_model"] = str(target / "silero_vad.onnx")
    if "asr_profiles" in cfg:
        cfg["asr_profiles"] = [
            dict(p, folder=str(target)) if p.get("kind") == "local" and
            Path(p.get("folder") or "") == source else p for p in cfg["asr_profiles"]
        ]
    return cfg


def _serialize(cfg: dict) -> str:
    if paths.packaged():
        # 空值表示启动时自动定位。保留用户另选的目录，不把旧包路径带到下一版。
        cfg = dict(cfg)
        if paths.settings_dir() == paths.program_dir():
            cfg = _download_paths(cfg, paths.downloaded_models(), paths.DOWNLOAD_FOLDER)
        if cfg.get("model_dir") and Path(cfg["model_dir"]) == paths.program_dir() / "models":
            cfg["model_dir"] = ""
        if cfg.get("vad_model") and Path(cfg["vad_model"]) == paths.program_dir() / "models/silero_vad.onnx":
            cfg["vad_model"] = ""
    return json.dumps(cfg, ensure_ascii=False, indent=2)


def _first_run(path: Path) -> tuple[dict, Path | None]:
    program = paths.program_dir()
    # 只接手原地升级的旧配置。任一共享文件已存在时，都不能混用另一个包的凭据和服务地址。
    if path.parent != program and not path.with_name(".env").exists():
        legacy = _read(program / "config.json")
        if legacy.keys() & (DEFAULTS.keys() | {"debug_capture", "log_transcript"}):
            source_env = program / ".env"
            return legacy, source_env if source_env.is_file() else None

    # 试用包只提供首次启动的快捷键和本机模型选项。
    defaults = _read(program / "defaults.json")
    fields = ("hotkey", "mode", "num_threads", "final_backend", "qwen_final", "stream_preview")
    return {k: defaults[k] for k in fields if k in defaults}, None


def _initialize(path: Path, cfg: dict, source_env: Path | None) -> None:
    files = {path: _serialize(cfg).encode("utf-8")}
    if source_env is not None:
        files[path.with_name(".env")] = source_env.read_bytes()
    path.parent.mkdir(parents=True, exist_ok=True)
    created = []
    try:
        for target, data in files.items():
            with target.open("xb") as out:
                created.append(target)
                out.write(data)
    except OSError:
        # 只撤销本次新建的文件，避免下次把迁移了一半的配置当成已有设置。
        for target in created:
            target.unlink(missing_ok=True)
        raise


def load(*, initialize: bool = False) -> dict:
    cfg = dict(DEFAULTS)
    path = paths.config_path()
    missing = not path.exists()
    source_env = None
    initial = {}
    if not missing:
        initial = _read(path)
    elif paths.packaged():
        initial, source_env = _first_run(path)
    cfg.update(initial)
    if paths.packaged() and path.parent == paths.program_dir():
        cfg = _download_paths(cfg, paths.DOWNLOAD_FOLDER, paths.downloaded_models())
    # 旧日志开关只允许在运行日志写入结果，未授权归档原始识别和元数据。
    legacy = cfg.pop("debug_capture", False) is True
    cfg.pop("log_transcript", None)
    for field in ("save_audio", "save_transcript"):
        cfg[field] = initial.get(field, legacy) is True
    cfg["log_timing"] = cfg.get("log_timing") is True
    cfg = cleanup.activate_profile(cfg)
    # 旧版会把默认值 portable 也写进配置。只有用户主动切换后才固定便携位置。
    if cfg.get("dict_location") != "user" and not (
            cfg.get("dict_location") == "portable" and cfg.get("dict_location_explicit") is True):
        shared = paths.packaged() and path.parent == paths.user_dir()
        cfg["dict_location"] = "user" if shared and paths.dict_path("user").is_file() else "portable"
    if paths.base_dir() != paths.dict_path("portable").parent:
        # 程序目录只读时无法使用便携词库。
        cfg["dict_location"] = "user"
    model_dir = Path(cfg["model_dir"]) if cfg.get("model_dir") else None
    if not model_dir or (not paths.packaged() and model_dir != paths.downloaded_models()
                         and not model_dir.exists()):
        cfg["model_dir"] = default_model_dir()
    if not cfg.get("vad_model") or not Path(cfg["vad_model"]).is_file():
        local = Path(cfg["model_dir"]) / "silero_vad.onnx"
        if not paths.packaged() and not local.is_file():
            candidate = paths.dsh_model_candidates()[1] / "silero_vad.onnx"
            if candidate.is_file():
                local = candidate
        cfg["vad_model"] = str(local)
    if missing and initialize:
        # 只有全新配置才等待首次提示。旧版没有这个字段，升级时不补写。
        # 试用包的 defaults.json 属于发行预设，不代表用户已配置过。
        if not any((directory / name).exists()
                   for directory in {path.parent, paths.program_dir()}
                   for name in ("config.json", ".env")):
            cfg["quick_start_pending"] = True
        _initialize(path, cfg, source_env)
    return cfg


def mark_quick_start_shown() -> None:
    """只消费磁盘上的首次提示标记，保留原配置及其他版本写入的字段。"""
    from . import privacy

    path = paths.config_path()
    privacy.ensure_safe(path)
    stamp = privacy.file_stamp(path)
    saved = _read(path)
    if saved.pop("quick_start_pending", None) is True:
        data = json.dumps(saved, ensure_ascii=False, indent=2).encode("utf-8")
        privacy.replace_file(path, data, stamp)


def reset_defaults(current: dict) -> dict:
    """保留本机资源位置。重置时不合并词库、不迁移旧配置，也不自动下载。"""
    cfg = dict(DEFAULTS)
    for key in ("dict_location", "model_dir", "model_file", "tokens_file", "vad_model"):
        if key in current:
            cfg[key] = current[key]
    cfg["dict_location_explicit"] = True
    return cfg


def save_reset(cfg: dict, scope) -> None:
    from . import privacy

    target, stamp = scope
    if target != paths.config_path():
        raise ValueError("设置目录已改变，请重新确认。")
    privacy.replace_file(target, _serialize(cfg).encode("utf-8"), stamp)


def save(cfg: dict) -> None:
    from . import privacy

    path = paths.config_path()
    privacy.ensure_safe(path)
    privacy.replace_file(path, _serialize(cfg).encode("utf-8"), privacy.file_stamp(path))


def save_default_if_missing() -> None:
    if not paths.config_path().exists():
        load(initialize=True)
