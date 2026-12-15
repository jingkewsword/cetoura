"""百炼千问流式识别和 Fun-ASR 实时转写，使用同一套双工协议。"""
import json
import logging
import queue
import re
import socket
import threading
import time
import uuid

import numpy as np
from websockets.exceptions import InvalidStatus
from websockets.sync.client import connect

from . import envfile
from .audio import SAMPLE_RATE
from .online_asr import RecognitionError
from .postprocess import has_content


MODELS = {"qwen_stream": "qwen-audio-3.1-asr-flash-streaming", "funasr": "fun-asr-realtime"}
PROBE_TIMEOUT = 8
FINISH_TIMEOUT = 15
PACKET_BYTES = SAMPLE_RATE // 10 * 2  # 100ms, mono PCM16
# Protocol debug logs can include the Authorization header and raw audio.
_wire_log = logging.Logger("realtime-asr")
_wire_log.disabled = True


def endpoint(p):
    if p.get("kind") not in MODELS:
        raise ValueError("请选择百炼实时转写模型。")
    host = envfile.bailian_host(p.get("workspace", ""), p.get("region"))
    return host.replace("https://", "wss://", 1) + "/api-ws/v1/inference"


def _command(action, task_id, p):
    payload = {"input": {}}
    if action == "run-task":
        params = {"format": "pcm", "sample_rate": SAMPLE_RATE}
        if p["kind"] == "qwen_stream" and p.get("keep_dialect") is True:
            params["keep_dialect"] = True
        payload.update(task_group="audio", task="asr", function="recognition",
                       model=MODELS[p["kind"]], parameters=params)
    header = {"action": action, "task_id": task_id, "streaming": "duplex"}
    return json.dumps({"header": header, "payload": payload})


class RealtimeSession:
    """录音线程只入队。网络线程收发消息，finish 在解码线程等待服务端定稿。"""

    def __init__(self, p, key, on_preview=None, *, probe=False, cancel_event=None):
        self._probe = probe
        self._on_preview = None if probe else on_preview
        self._cancelled = cancel_event if cancel_event is not None else threading.Event()
        self._done = threading.Event()
        self._frames = queue.Queue(maxsize=512)  # ~16s at Recorder's 512 samples/callback
        self._socket = None
        self._error = None
        self._text = ""
        if probe:
            self._frames.put_nowait(np.zeros(SAMPLE_RATE, dtype=np.float32))
        threading.Thread(target=self._run, args=(dict(p), key),
                         name="bailian-realtime", daemon=True).start()

    def feed(self, samples):
        if not self._probe and not self._stopped():
            self._enqueue(samples)

    def _enqueue(self, frame):
        try:
            self._frames.put_nowait(frame)
        except queue.Full:
            # Never silently skip audio or return a partial draft as complete.
            self._error = "实时转写上传积压，请检查网络"
            self._done.set()

    def cancel(self):
        self._cancelled.set()
        self._interrupt()

    def _interrupt(self):
        # A blocked sendall cannot poll the event. Interrupt it locally and
        # let the worker close the WebSocket without waiting on the UI thread.
        sock = self._socket
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass  # already closed

    def _stopped(self):
        return self._done.is_set() or self._cancelled.is_set()

    def finish(self):
        deadline = time.monotonic() + (PROBE_TIMEOUT if self._probe else FINISH_TIMEOUT)
        if not self._stopped():
            self._enqueue(None)
        while not self._stopped():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self._error = "实时转写超时，请检查网络"
                self._done.set()
                self._interrupt()
                raise RecognitionError("实时转写超时，请检查网络")
            self._done.wait(min(remaining, 0.05))
        if self._cancelled.is_set():
            self._interrupt()
            raise RecognitionError("已取消实时转写")
        if self._error:
            self._interrupt()
            raise RecognitionError(self._error)
        if not self._probe and not has_content(self._text):
            raise RecognitionError("服务未识别出文字")
        return self._text

    def _run(self, p, key):
        try:
            if self._stopped():
                return
            if not isinstance(key, str) or not re.fullmatch(r"[!-~]+", key):
                raise RecognitionError("请检查百炼 API Key 是否已填写且不含空格和换行")
            try:
                url = endpoint(p)
            except (TypeError, ValueError):
                raise RecognitionError("请检查百炼业务空间和地域") from None
            # websockets 15 sync rejects non-101 responses, including redirects.
            with connect(url, additional_headers={"Authorization": "Bearer " + key},
                         open_timeout=5, close_timeout=0.5, compression=None,
                         logger=_wire_log) as ws:
                self._socket = ws.socket
                if not self._stopped():
                    self._stream(ws, p)
        except RecognitionError as exc:
            self._error = str(exc)
        except InvalidStatus as exc:
            status = exc.response.status_code
            self._error = ("百炼地址发生重定向，已停止请求" if 300 <= status < 400 else
                           f"实时转写返回 HTTP {status}，请检查密钥、业务空间、地域和权限")
        except TimeoutError:
            self._error = "实时转写超时，请检查网络"
        except (KeyError, ValueError, TypeError, RecursionError):
            self._error = "实时转写服务返回格式不符合预期"
        except Exception:
            # Transport exceptions can contain proxy credentials and server text.
            self._error = "实时转写连接失败或中断，请检查网络和代理设置"
        finally:
            self._socket = None
            self._done.set()

    def _send_packet(self, ws, pending):
        """Send at most 100 ms before checking incoming events. Flush on EOF."""
        eof = False
        while len(pending) < PACKET_BYTES and not self._stopped():
            try:
                frame = self._frames.get_nowait()
            except queue.Empty:
                return False
            if frame is None:
                eof = True
                break
            if frame.ndim != 1 or not np.isfinite(frame).all():
                raise RecognitionError("录音数据无效，请重新录音")
            pending.extend((np.clip(frame, -1, 1) * 32767).astype("<i2").tobytes())
        if pending and not self._stopped():
            ws.send(bytes(pending[:PACKET_BYTES]))
            del pending[:PACKET_BYTES]
        return eof

    def _stream(self, ws, p):
        task_id = str(uuid.uuid4())
        ws.send(_command("run-task", task_id, p))
        start_deadline = time.monotonic() + 5
        started = finishing = False
        pending = bytearray()
        final, draft = {}, {}
        while not self._stopped():
            if not started and time.monotonic() > start_deadline:
                raise TimeoutError
            if started and not finishing:
                finishing = self._send_packet(ws, pending)
                if finishing and not self._stopped():
                    ws.send(_command("finish-task", task_id, p))

            # recv() uses the library's buffered reader. Poll also when idle so
            # cancellation and new audio don't depend on incoming speech events.
            try:
                message = json.loads(ws.recv(timeout=0.02))
            except TimeoutError:
                continue
            if self._stopped():
                return
            header = message["header"]
            event = header["event"]
            if event == "task-failed":
                raise RecognitionError("百炼实时转写失败，请检查密钥、业务空间、地域和额度")
            if header["task_id"] != task_id:
                raise ValueError
            if event == "task-started":
                started = True
            elif event == "result-generated" and started:
                sentence = message["payload"]["output"]["sentence"]
                if sentence.get("heartbeat"):
                    continue
                index, text = sentence["sentence_id"], sentence["text"]
                if type(index) is not int or not isinstance(text, str):
                    raise ValueError
                if sentence["sentence_end"] is True:
                    final[index] = text
                    draft.pop(index, None)
                elif index not in final:
                    draft[index] = text
                if self._on_preview and text:
                    results = {**final, **draft}
                    try:
                        self._on_preview("".join(results[i] for i in sorted(results)).strip())
                    except Exception:
                        self._on_preview = None  # keep processing the final transcript
            elif event == "task-finished" and finishing:
                if any(has_content(t) for t in draft.values()):
                    raise RecognitionError("实时转写未返回完整定稿")
                self._text = "".join(final[i] for i in sorted(final)).strip()
                return
            else:
                raise ValueError
