"""Named dictation profiles. Only completed recordings enter the HTTP adapters."""
import base64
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

from . import envfile
from .audio import SAMPLE_RATE
from .postprocess import has_content

LOCAL = {"id": "local", "name": "本地默认", "kind": "local"}
FLASH = "qwen-audio-3.1-asr-flash"
REGIONS = envfile.REGIONS


def active(cfg):
    return next((p for p in cfg.get("asr_profiles", []) if p["id"] == cfg.get("asr_active")), LOCAL)


def remote(cfg):
    return active(cfg)["kind"] != "local"


def local_config(cfg):
    if remote(cfg):
        return dict(cfg, final_backend="cpu", qwen_final=False)
    folder = active(cfg).get("folder")
    return dict(cfg, model_dir=folder) if folder else cfg


def local_files(cfg):
    c = local_config(cfg)
    return all((Path(c["model_dir"]) / c[k]).is_file() for k in ("model_file", "tokens_file"))


def endpoint(p):
    if p["kind"] == "qwen":
        return envfile.bailian_host(p["workspace"], p["region"]) + "/api/v1/services/aigc/multimodal-generation/generation"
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


def credential(p):
    ref = p.get("key_ref", "")
    if not ref:
        return ""
    if not re.fullmatch(r"CETOURA_ASR_[0-9A-F]{32}", ref):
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


def transcribe(p, samples, key=None, *, probe=False):
    url = endpoint(p)
    if key is None:
        key = credential(p)
    if not key and (p.get("key_ref") or p["kind"] == "qwen"):
        raise RecognitionError("请在听写引擎里重新填写 API Key")
    body, mime = payload(p, wav_bytes(samples))
    headers = {"Content-Type": mime}
    if key:
        headers["Authorization"] = "Bearer " + key
    if p["kind"] == "qwen":
        headers["X-DashScope-SSE"] = "disable"
    handlers = [NoRedirect()]
    if urlsplit(url).hostname in ("localhost", "127.0.0.1", "::1") or url.startswith("http://"):
        handlers.append(urllib.request.ProxyHandler({}))
    try:
        req = urllib.request.Request(url, data=body, headers=headers)
        with urllib.request.build_opener(*handlers).open(req, timeout=25) as response:
            data = json.loads(response.read(8_000_000))
        result = data["output"] if p["kind"] == "qwen" else data
        text = result["text"]
        if not isinstance(text, str):
            raise TypeError
    except urllib.error.HTTPError as exc:
        raise RecognitionError(f"转写服务返回 HTTP {exc.code}") from None
    except OSError:
        raise RecognitionError("转写连接失败或超时") from None
    except (KeyError, ValueError, TypeError):
        raise RecognitionError("转写服务返回格式不符合预期") from None
    if not probe and not has_content(text):
        raise RecognitionError("服务未识别出文字")
    return text.strip()
