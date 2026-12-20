"""快速设置试说。独立采集和识别，不进入正式听写队列。"""
from pathlib import Path

from . import asr, audio, download, gpu, online_asr, paths, settings_profiles


def plan(cfg, draft):
    profile, key = settings_profiles.prepare_probe(cfg, draft)
    if profile["kind"] != "local":
        target = online_asr.endpoint(profile)
        return profile, key, None, f"{profile['name']} · {target}（未验证连接）"
    folder = draft.get("model_dir", "").strip() or str(paths.models_dir())
    current = dict(cfg, model_dir=folder, asr_profiles=[profile], asr_active=profile["id"])
    local = online_asr.local_config(current)
    if local.get("_model_blocked"):
        raise ValueError("请先在高级选项授权使用 DSH 模型，或另选目录。")
    root = Path(local["model_dir"])
    if not online_asr.local_files(current):
        raise ValueError(f"缺少 {local['model_file']} 或 {local['tokens_file']}，请选择包含两者的目录。")
    if root == paths.downloaded_models():
        download.verify(root)
    parts = ["基础模型和词表已找到"]
    backend = draft.get("backend")
    if backend in gpu.FOLDERS:
        if gpu.installed(backend, root):
            parts.append("已找到 CUDA 组件和配置，运行时验证权重与驱动")
        else:
            parts.append(f"缺少 CUDA 组件或 {gpu.FOLDERS[backend]} 权重，将尝试 CPU")
    if backend != "fast":
        parts.append("千问 CPU 文件齐全" if asr.qwen_ready(root) else "缺少 qwen3-asr 文件，CPU 使用快速模型")
    if paths.development_models():
        parts.append(f"开发覆盖 {root}")
    return profile, None, local, " · ".join(parts)


def run(prepared, device, cancelled, progress):
    profile, key, local, _ = prepared
    recorder = audio.Recorder(dict(device=device))
    if cancelled.is_set():
        return "已取消试说。", {}
    try:
        recorder.start()
        progress("正在试说，请说一句话。5 秒后自动停止。")
        cancelled.wait(5)
    finally:
        samples = recorder.stop()
    if cancelled.is_set():
        return "已取消试说。", {}
    if samples.size < audio.SAMPLE_RATE // 4 or audio.Recorder.rms(samples) < 0.0015:
        return "没有听清，请检查输入设备和麦克风权限。", {}
    progress("已停止录音，正在识别…")
    if local is not None:
        engine = asr.AsrEngine(dict(local, qwen_final=False, stream_preview=False, partial_enabled=False))
        try:
            text = engine.decode(samples)
        finally:
            engine.close()
    elif profile["kind"] in online_asr.STREAM_KINDS:
        live = online_asr.start_stream(profile, key=key, cancel_event=cancelled)
        try:
            for start in range(0, samples.size, 512):
                if cancelled.is_set():
                    break
                live.feed(samples[start:start + 512])
            text = live.finish()
        finally:
            live.cancel()
    else:
        text = online_asr.transcribe(profile, samples, key, cancel_event=cancelled)
    return ("试说结束。" if text else "没有识别到文字，请重试。"), {"trial_text": text}
