"""由托盘进程执行的设置操作。读取配置不会触发网络请求。"""
from __future__ import annotations

import json
import os
from pathlib import Path
import time
from urllib.parse import urlsplit

import numpy as np

from . import audio, cleanup, download, hotkeys, online_asr, paths, settings_profiles, timing
from .settings_tools import Question
from .llm import PRESETS, PostEditor, light_edit


def microphones():
    entries = [("系统默认", None)]
    try:
        import sounddevice as sd

        for i, item in enumerate(sd.query_devices()):
            if item.get("max_input_channels", 0) > 0:
                entries.append((f"{i} · {item['name']}", i))
    except Exception:
        # PortAudio 可能在系统切换音频设备时暂时不可用。
        return entries[:1]
    return entries


def archive_status(archive):
    try:
        count, mb = archive.stats()
    except OSError:
        return "暂时无法读取归档统计"
    return f"已保存 {count} 条，约 {mb:.1f} MB"


def prompt_preview(values):
    task = values.get("llm_task")
    if task not in PRESETS:
        raise ValueError("请选择手动整理档位。")
    if task == "none":
        return "原样预览，可手动修改或复制。不会调用服务。"
    if task == "light":
        example = "呃，我觉得，我觉得先别改 Rust 1.85 吧。"
        return f"本机处理。去掉明显的停顿、重复起句和明确的日期改口。\n原文　{example}\n预览　{light_edit(example)}"
    editor = PostEditor(dict(llm_task=task, llm_prompt_custom=values.get("llm_prompt_custom", "")))
    return "\n\n".join(editor.preview_prompts())


def prepare_test(cfg, action, values, cancelled):
    """在后台冻结待测地址和凭据。只有设置窗口确认后才调用返回的函数。"""
    if action == "test_asr":
        profile, key = settings_profiles.prepare_probe(cfg, values)
        if profile["kind"] == "local":
            return "本地模型无需网络连接。", None
        endpoint = online_asr.endpoint(profile)
        key = key or online_asr.credential(profile)

        def probe():
            start = time.monotonic()
            online_asr.transcribe(profile, np.zeros(audio.SAMPLE_RATE, dtype=np.float32), key,
                                  probe=True, cancel_event=cancelled)
            return f"转写服务已响应，用时 {time.monotonic() - start:.2f} 秒。静音测试未验证识别准确率。", {}

        return f"将发送 1 秒合成静音，可能计费。不读取录音。\n{endpoint}", probe

    service, keys = settings_profiles.prepare_service(cfg, values)
    editor = PostEditor(dict(service, llm_enabled=True, llm_task="format"))
    key = keys.get(editor.key_ref) or (editor._resolve_key() if editor.provider != "local" else "")
    if not editor.model or (editor.provider != "local" and not key):
        raise ValueError("请检查模型名称和 API Key。")
    if key and (not key.isascii() or not key.isprintable() or " " in key):
        raise ValueError("请检查整理服务 API Key 中是否有空格、换行或非英文字符。")
    editor.timeout = min(editor.timeout, 8)
    # 手写地址的路径或查询参数可能携带凭据，确认时仅显示目标主机。
    target = urlsplit(editor.endpoint)
    if not target.hostname or target.username is not None:
        raise ValueError("请检查整理服务地址。")
    sample = "这是一条连接测试。"

    def probe_service():
        start = time.monotonic()
        body = json.dumps(editor._payload(sample), ensure_ascii=False).encode("utf-8")
        if cancelled.is_set():
            raise ValueError("已取消测试。")
        try:
            raw = editor._request(body, key)
        except ValueError:
            # 底层异常可能带有请求头或地址中的凭据。
            raise ValueError("请检查整理服务的地址和 API Key。") from None
        except RuntimeError as exc:
            # PostEditor._post 仅保留 HTTP 状态码。
            if str(exc).startswith("HTTP ") and str(exc)[5:].isdigit():
                raise ValueError(f"整理服务返回 {exc}，请检查模型、密钥和额度。") from None
            raise
        except OSError as exc:
            if isinstance(getattr(exc, "reason", exc), TimeoutError):
                raise ValueError("整理服务连接超时，请检查网络或服务状态。") from None
            raise ValueError("整理服务连接失败，请检查网络和服务地址。") from None
        if not (editor._extract_text(raw) or "").strip():
            raise ValueError("整理服务没有返回有效的文字结果，请检查模型和接口。")
        return f"整理服务已响应，用时 {time.monotonic() - start:.2f} 秒。", {}

    return (f"将发送固定短句“{sample}”，可能计费。不读取听写内容。\n"
            f"{target.scheme}://{target.netloc} · {editor.model}"), probe_service


def run_action(controller, action, values, background, progress, answer=None):
    """同步操作返回消息与局部更新。耗时操作交给工作线程，完成后回到事件队列。"""
    if action in ("record_hotkey", "selftest"):
        if controller.capturing_key or controller.state != "idle":
            raise ValueError("请先结束听写或按键检测。")

        def read_keys():
            if action == "selftest":
                seen = hotkeys.introspect(3.)
                return ("检测到 " + "、".join(seen) if seen else "未检测到按键，请再试一次。"), {}
            spec = hotkeys.capture(4.)
            if not spec or not hotkeys.parse_combo(spec):
                raise ValueError("未录到可用热键，请再试一次。")
            return "已录制，应用后生效。", {"hotkey": spec}

        controller.capturing_key = True
        return background(read_keys)
    if action == "restart_admin":
        if controller.state != "idle":
            raise ValueError("请先结束听写。")
        if not answer:
            raise Question("将退出当前实例，未应用的更改会丢失。", "以管理员身份重启")
        controller.post("elevate")
        return "正在请求重启。", {}
    if action == "download_models":
        directory = Path(values.get("model_dir", "").strip() or paths.models_dir())
        if not answer:
            raise Question(f"下载约 240 MB 到\n{directory}\n大小不符的同名文件会被替换。", "下载模型")

        def fetch():
            last = None

            def update(name, done, total):
                nonlocal last
                step = int(done * 20 / max(1, total))
                if last != (name, step):
                    last = name, step
                    progress(f"{name}  {step * 5}%")

            download.ensure_models(directory, directory, update)
            return "模型已就绪，点击应用加载。", {"model_dir": str(directory)}

        return background(fetch)
    if action == "check_service":
        cfg, keys = settings_profiles.prepare_service(controller.cfg, values)
        editor = PostEditor(dict(cfg, llm_enabled=True, llm_task="format"))
        if not (keys or editor.available()):
            raise ValueError("请检查模型名称和 API Key。")
        return f"本机参数检查通过，未发送请求。{editor.provider} / {editor.model}", {}
    if action == "smart_prompt":
        smart = cleanup.smart_options(values.get("smart"))
        editor = PostEditor(dict(llm_task=smart["task"], smart=smart))
        sample = "我觉得，嗯，先测一下 Rust 1.85 吧。等结果出来再决定。"
        system, user = editor.preview_prompts(sample)
        example = {
            "format": sample.replace("。等", "。\n\n等"),
            "polish": sample,
            "strict": "1. " + sample.replace("。等", "。\n2. 等"),
            "points": "先测 Rust 1.85，等结果出来再决定。",
        }[smart["task"]]
        if smart["fillers"] and smart["task"] in ("polish", "strict"):
            example = example.replace("，嗯，", "")
        preview = f"系统提示\n{system}\n\n输入示例\n{user}\n\n示意结果（未调用模型）\n{example}"
        return "仅在本机预览，未发送请求。", {"prompt_preview": preview}
    if action == "preview_prompt":
        return "已更新档位说明。", {"prompt_preview": prompt_preview(values)}
    if action == "timing_summary":
        return background(lambda: (controller.timings.report(), {}))
    if action == "open_timing":
        directory = timing.path().parent
        directory.mkdir(parents=True, exist_ok=True)
        os.startfile(str(directory))
        return "已打开日志目录。", {}
    if action == "open_archive":
        directory = controller.archive.base_dir
        directory.mkdir(parents=True, exist_ok=True)
        os.startfile(str(directory))
        return "已打开归档目录。", {}
    if action == "export_archive":
        output = controller.archive.export_manifest()
        return (f"已导出 {output}" if output else "还没有归档。"), {}
    if action == "purge_archive":
        if controller.state != "idle":
            raise ValueError("请先结束听写。")
        if not answer:
            directory = controller.archive.base_dir
            scope = "同一用户下共用此目录的其他版本也会失去这些记录。\n" if directory.parent == paths.user_dir() else ""
            raise Question(f"将删除以下目录中的录音、识别结果和导出清单，无法撤销。\n{scope}{directory}", "确认清空")
        count = controller.archive.purge()
        return f"已清理 {count} 个归档文件。", {"archive_status": archive_status(controller.archive)}
    raise ValueError("未知的设置操作，请检查设置组件版本。")
