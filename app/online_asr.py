"""听写方案路由。HTTP 在录音结束后发送，实时方案直接接收麦克风分帧。"""
import base64
import http.client
import io
import ipaddress
import json
import os
import re
import urllib.error
import urllib.request
import uuid
import wave
from pathlib import Path
from urllib.parse import urlsplit

import numpy as np

from . import dsh, envfile, paths
from .audio import SAMPLE_RATE
from .postprocess import has_content

LOCAL = {"id": "local", "name": "本地默认", "kind": "local"}
FLASH = "qwen-audio-3.1-asr-flash"
FLASH_MAX_SECONDS = 300
MAX_RESPONSE_BYTES = 8_000_000
REGIONS = envfile.REGIONS
QWEN_LIVE = ("qwen_stream", "qwen_message")
STREAM_KINDS = (*QWEN_LIVE, "funasr")
BAILIAN_KINDS = ("qwen", *STREAM_KINDS)


def active(cfg):
    return next((p for p in cfg.get("asr_profiles", []) if p["id"] == cfg.get("asr_active")), LOCAL)


def remote(cfg):
    return active(cfg)["kind"] != "local"


def streaming(cfg):
    return active(cfg)["kind"] in STREAM_KINDS


def live_parameters(p):
    """Whitelist only the speech options exposed in the current profile."""
    if p["kind"] not in QWEN_LIVE:
        return {}
    params = {}
    language = p.get("live_language", "")
    if language not in ("", "zh", "en", "zh,en", "ja", "ko", "pt", "es", "id"):
        raise ValueError("请选择实时识别语种。")
    if language:
        params["language_hints"] = language.split(",")
    silence = p.get("live_silence", "")
    if silence not in ("", "400", "1200", "1800"):
        raise ValueError("请选择断句停顿时长。")
    if silence:
        params["max_sentence_silence"] = int(silence)
    if p.get("near_field") is True:
        params["vad_model"] = "near_meeting_16k"
    if p.get("keep_dialect") is True:
        params["keep_dialect"] = True
    if p["kind"] == "qwen_message":
        for key in ("disfluency_removal_enabled", "intermediate_result_enabled"):
            params[key] = p.get(key) is True
    return params


def stream_vocabulary(profile):
    """千问流式即时热词。仅采纳当前方案明确启用的词，不读取任何词库。"""
    if profile["kind"] not in QWEN_LIVE or profile.get("online_hotwords_enabled") is not True:
        return {}
    value = profile.get("online_hotwords")
    if not isinstance(value, str) or not value.strip():
        raise ValueError("开启在线热词后，请填写本方案的词条。")
    words = {}
    for item in re.split("[,，、]", value):
        word = item.strip()
        if not word or not item.isprintable() or not any(c.isalnum() for c in word):
            raise ValueError("请用逗号分隔在线热词，不能有空词、控制字符或纯符号。")
        if (len(word.split()) > 7 if word.isascii() else len(word) > 15):
            raise ValueError("在线热词含非 ASCII 字符时限 15 字符，纯 ASCII 词组最多 7 段。")
        words[word] = 4
    if len(words) > 2000:
        raise ValueError("每套方案最多 2000 个不同的在线热词。")
    return words


def local_config(cfg):
    """解析本次实际读取的本地模型，不把方案或开发覆盖写回默认值。"""
    profile = active(cfg)
    local = dict(cfg)
    if profile["kind"] != "local":
        local.update(final_backend="cpu", qwen_final=False,
                     stream_preview=cfg.get("stream_preview", False) and not streaming(cfg))
    override = paths.development_models()
    folder = profile.get("folder") if profile["kind"] == "local" else None
    root = Path(override or folder or cfg.get("model_dir") or paths.models_dir())
    local["model_dir"] = str(root)
    if cfg.get("model_dir") and root != Path(cfg["model_dir"]):
        local["_default_model_dir"] = cfg["model_dir"]
    if not all(dsh.readable(cfg, path) for path in (
            root, root / cfg.get("model_file", "model.int8.onnx"), root / cfg.get("tokens_file", "tokens.txt"))):
        local["_model_blocked"] = True
        return local
    local.pop("_model_blocked", None)
    if cfg.get("vad_model") and not dsh.readable(cfg, cfg["vad_model"]):
        local["vad_model"] = str(root / "silero_vad.onnx")
    if override or root == paths.downloaded_models():
        local.update(engine="sensevoice", model_file="model.int8.onnx", tokens_file="tokens.txt",
                     vad_model=str(root / "silero_vad.onnx"))
    elif folder:
        vad = root / "silero_vad.onnx"
        if vad.is_file() or not local.get("vad_model") or not Path(local["vad_model"]).is_file():
            local["vad_model"] = str(vad)
    if dsh.granted(cfg, "dsh_models") and root == paths.dsh_model_candidates()[0]:
        local.update(engine="sensevoice", model_file="model.int8.onnx", tokens_file="tokens.txt",
                     vad_model=str(paths.dsh_model_candidates()[1] / "silero_vad.onnx"))
    if profile["kind"] == "local" and "qwen_hotwords" in profile:
        local["qwen_hotwords"] = profile["qwen_hotwords"]
    return local


def local_files(cfg):
    c = local_config(cfg)
    return not c.get("_model_blocked") and all((Path(c["model_dir"]) / c[k]).is_file() for k in ("model_file", "tokens_file"))


def endpoint(p):
    if p["kind"] in STREAM_KINDS:
        from . import realtime_asr
        return realtime_asr.endpoint(p)
    if p["kind"] == "qwen":
        host = envfile.bailian_host(p.get("workspace", ""), p.get("region"))
        return host + "/api/v1/services/aigc/multimodal-generation/generation"
    if p["kind"] != "openai" or not p["model"]:
        raise ValueError("请填写转写模型 ID。")
    base = p["url"].rstrip("/")
    u = urlsplit(base)
    if (not u.hostname or u.username is not None or u.query or u.fragment
            or re.search(r"[\s\\]", base) or u.scheme not in ("http", "https") or u.port == 0):
        raise ValueError("请填写服务基础地址，例如 https://example.com/v1。")
    if u.scheme == "http" and u.hostname != "localhost":
        try:
            addr = ipaddress.ip_address(u.hostname)
        except ValueError:
            addr = None
        if addr is None or not addr.is_private:
            raise ValueError("公网服务请使用 HTTPS。")
    return base if base.endswith("/audio/transcriptions") else base + "/audio/transcriptions"


def same_service(profile, previous):
    """只有相同的转写服务可以共用已保存的凭据。"""
    if profile["kind"] in BAILIAN_KINDS:
        return (previous.get("kind") in BAILIAN_KINDS
                and profile["region"] == previous.get("region", "北京")
                and profile["workspace"] == previous.get("workspace", ""))
    return (profile["kind"] == previous.get("kind") == "openai"
            and bool(profile["url"]) and profile["url"] == previous.get("url"))


def credential(p):
    ref = p.get("key_ref", "")
    if not ref:
        return ""
    if not isinstance(ref, str) or not re.fullmatch(r"CETOURA_ASR_[0-9A-F]{32}", ref):
        raise ValueError("请重新填写密钥。")
    return os.getenv(ref) or envfile.read().get(ref, "")


def wav_bytes(samples):
    data = io.BytesIO()
    with wave.open(data, "wb") as f:
        f.setparams((1, 2, SAMPLE_RATE, 0, "NONE", ""))
        f.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
    return data.getvalue()


def payload(p, wav):
    if p["kind"] == "qwen":
        audio = "data:audio/wav;base64," + base64.b64encode(wav).decode("ascii")
        content = [{"type": "input_audio", "input_audio": {"data": audio}}]
        body = {"model": FLASH, "input": {"messages": [{"role": "user", "content": content}]},
                "parameters": {"format": "wav", "sample_rate": str(SAMPLE_RATE)}}
        if p.get("keep_dialect") is True:
            body["parameters"]["keep_dialect"] = True
        return json.dumps(body).encode(), "application/json"
    boundary = uuid.uuid4().hex
    head = (f'--{boundary}\r\nContent-Disposition: form-data; name="model"\r\n\r\n'
            f'{p["model"]}\r\n--{boundary}\r\n'
            'Content-Disposition: form-data; name="file"; filename="speech.wav"\r\n'
            'Content-Type: audio/wav\r\n\r\n')
    return (head.encode() + wav + f"\r\n--{boundary}--\r\n".encode(),
            f"multipart/form-data; boundary={boundary}")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class RecognitionError(RuntimeError):
    pass


def _flash_error(status, probe):
    # Only display local messages. A server or proxy can echo credentials and audio.
    hints = {
        400: "请检查工作空间和音频参数" if not probe else "服务未接受静音测试，请检查工作空间和地域",
        401: "请核对 API Key、工作空间和地域",
        403: "请检查百炼模型权限和账户状态",
        404: "请核对工作空间、地域和模型可用性",
        413: "音频过大，请缩短录音",
        429: "请检查百炼额度或稍后再试",
    }
    if 300 <= status < 400:
        return "百炼地址发生重定向，已停止请求"
    if 500 <= status < 600:
        return "百炼服务暂时不可用，请稍后再试"
    return hints.get(status, "请检查百炼配置")


def _read_text(response, qwen, stats=None):
    raw = response.read(MAX_RESPONSE_BYTES + 1)
    if len(raw) > MAX_RESPONSE_BYTES:
        raise RecognitionError("转写服务返回的数据过大")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise TypeError
    if qwen and stats:
        stats.observe(data.get("usage"))
    if qwen and (data.get("code") or data.get("error")):
        raise RecognitionError("百炼未完成转写，请检查工作空间、地域、密钥和额度")
    text = data["output"]["text"] if qwen else data["text"]
    if not isinstance(text, str):
        raise TypeError
    return text.strip()


def start_stream(p, on_preview=None, *, key=None, probe=False, cancel_event=None, timing=None, stats=None):
    from .realtime_asr import RealtimeSession
    try:
        endpoint(p)
        if key is None:
            key = credential(p)
    except ValueError:
        raise RecognitionError("请检查听写方案的地域、业务空间和密钥") from None
    if not isinstance(key, str) or not re.fullmatch(r"[!-~]+", key):
        raise RecognitionError("请在听写方案里重新填写 API Key")
    return RealtimeSession(p, key, on_preview, probe=probe, cancel_event=cancel_event, timing=timing, stats=stats)


def transcribe(p, samples, key=None, *, probe=False, cancel_event=None, stats=None):
    if probe:
        stats = None
    if p["kind"] in STREAM_KINDS:
        if not probe:
            raise RecognitionError("实时方案需要从录音开始时连接")
        return start_stream(p, key=key, probe=True, cancel_event=cancel_event).finish()
    try:
        url = endpoint(p)
        if key is None:
            key = credential(p)
    except ValueError:
        raise RecognitionError("请检查听写方案的地址和密钥配置") from None
    qwen = p["kind"] == "qwen"
    if not key and (p.get("key_ref") or qwen):
        raise RecognitionError("请在听写方案里重新填写 API Key")
    if key and (not isinstance(key, str) or not re.fullmatch(r"[!-~]+", key)):
        raise RecognitionError("请检查 API Key 中是否有空格、换行或非英文字符")
    if probe:
        # Test connections never upload caller-provided samples.
        samples = np.zeros(SAMPLE_RATE, dtype=np.float32)
    elif qwen:
        samples = np.asarray(samples)
        if samples.ndim != 1 or not samples.size:
            raise RecognitionError("请提供非空的单声道录音")
        if samples.size > FLASH_MAX_SECONDS * SAMPLE_RATE:
            raise RecognitionError("千问 Flash 单次最多识别 5 分钟，请分段录音")
        if samples.dtype.kind not in "fiu" or not np.isfinite(samples).all():
            raise RecognitionError("录音数据无效，请重新录音")
    body, mime = payload(p, wav_bytes(samples))
    headers = {"Content-Type": mime}
    if key:
        headers["Authorization"] = "Bearer " + key
    if qwen:
        headers["X-DashScope-SSE"] = "disable"
    handlers = [NoRedirect()]
    if urlsplit(url).hostname in ("localhost", "127.0.0.1", "::1") or url.startswith("http://"):
        handlers.append(urllib.request.ProxyHandler({}))
    try:
        req = urllib.request.Request(url, data=body, headers=headers)
        if cancel_event is not None and cancel_event.is_set():
            raise RecognitionError("已取消测试")
        if stats:
            stats.begin_call(FLASH if qwen else "", p.get("region"))
            stats.sent = None  # 请求失败时无法确认送达长度。
        with urllib.request.build_opener(*handlers).open(req, timeout=8 if probe else 25) as response:
            if stats:
                stats.sent = samples.size
            text = _read_text(response, qwen, stats)
    except urllib.error.HTTPError as exc:
        exc.close()
        hint = "，" + _flash_error(exc.code, probe) if qwen else ""
        raise RecognitionError(f"转写服务返回 HTTP {exc.code}{hint}") from None
    except (OSError, http.client.HTTPException) as exc:
        if isinstance(getattr(exc, "reason", exc), TimeoutError):
            raise RecognitionError("转写请求超时，请检查网络或缩短录音") from None
        raise RecognitionError("转写连接失败，请检查网络和代理设置") from None
    except (KeyError, ValueError, TypeError, RecursionError):
        raise RecognitionError("转写服务返回格式不符合预期") from None
    if not probe and not has_content(text):
        raise RecognitionError("服务未识别出文字")
    if stats:
        stats.call_success = True
    return text
