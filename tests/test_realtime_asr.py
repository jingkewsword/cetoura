import json
import queue
import threading
import unittest
import uuid
from unittest.mock import Mock, patch

import numpy as np
from websockets.datastructures import Headers
from websockets.http11 import Response
from websockets.sync.client import connect
from websockets.sync.server import serve

from app import online_asr, realtime_asr as api


QWEN = dict(kind="qwen_stream", region="北京", workspace="ws-demo", keep_dialect=True)
FUN = dict(QWEN, kind="funasr", region="新加坡")
FRAME = np.ones(512, dtype=np.float32) * 0.25


class LoopbackTests(unittest.TestCase):
    def test_real_client_rejects_redirect_and_completes_duplex_task(self):
        requests, recordings = [], []

        def handshake(ws, request):
            requests.append((request.path, request.headers.get("Authorization")))
            if request.path == "/redirect":
                response = ws.respond(302, "redirect")
                response.headers["Location"] = url + "/target"
                return response

        def handle(ws):
            task = json.loads(ws.recv(timeout=2))["header"]["task_id"]

            def reply(event, **payload):
                ws.send(json.dumps(dict(header=dict(task_id=task, event=event), payload=payload)))
            reply("task-started")
            recordings.append(ws.recv(timeout=2))
            if json.loads(ws.recv(timeout=2))["header"]["action"] == "finish-task":
                reply("result-generated", output=dict(sentence=dict(
                    text="你好", sentence_id=1, sentence_end=True)))
                reply("task-finished")

        with serve(handle, "127.0.0.1", 0, process_request=handshake) as server:
            url = f"ws://127.0.0.1:{server.socket.getsockname()[1]}"
            threading.Thread(target=server.serve_forever, daemon=True).start()
            with patch.object(api, "connect", lambda *a, **kw: connect(*a, **kw, proxy=None)), \
                    patch.object(api, "endpoint", side_effect=[url + "/redirect", url + "/recognize"]):
                with self.assertRaisesRegex(online_asr.RecognitionError, "重定向"):
                    api.RealtimeSession(FUN, "dummy").finish()
                session = api.RealtimeSession(FUN, "dummy")
                session.feed(FRAME)
                self.assertEqual(session.finish(), "你好")
        self.assertEqual(requests, [("/redirect", "Bearer dummy"), ("/recognize", "Bearer dummy")])
        self.assertEqual(recordings, [(FRAME * 32767).astype("<i2").tobytes()])


class Server:
    """A scripted duplex peer. Produce the last results only after finish-task."""

    def __init__(self):
        self.socket = Mock()
        self.commands = []
        self.audio = []
        self.incoming = queue.Queue()
        self.requested = threading.Event()
        self.closed = threading.Event()
        self.received_audio = threading.Event()
        self.auto_start = True
        self.auto_finish = True
        self.on_finish = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.closed.set()

    def event(self, event, **payload):
        header = dict(event=event, task_id=self.commands[0]["header"]["task_id"])
        self.incoming.put(json.dumps(dict(header=header, payload=payload)))

    def sentence(self, index, text, final=False, **fields):
        sentence = dict(sentence_id=index, text=text, sentence_end=final, **fields)
        self.event("result-generated", output=dict(sentence=sentence))

    def send(self, data):
        if isinstance(data, bytes):
            self.audio.append(data)
            self.received_audio.set()
            return
        self.commands.append(json.loads(data))
        if self.commands[-1]["header"]["action"] == "run-task":
            self.requested.set()
            if self.auto_start:
                self.event("task-started")
        elif self.auto_finish:
            if self.on_finish:
                self.on_finish()
            self.event("task-finished")

    def recv(self, timeout):
        try:
            return self.incoming.get(timeout=timeout)
        except queue.Empty:
            raise TimeoutError from None


class RealtimeTests(unittest.TestCase):
    def setUp(self):
        self.server = Server()
        mocked = patch.object(api, "connect", return_value=self.server)
        self.connect = mocked.start()
        self.addCleanup(mocked.stop)

    def test_message_wire_and_revision(self):
        from app import dictation_stats
        for preview, polish in ((False, True), (True, False), (False, False), (True, True)):
            peer = self.connect.return_value = Server()
            p = dict(QWEN, kind="qwen_message", intermediate_result_enabled=preview,
                     disfluency_removal_enabled=polish, near_field=True, live_language="zh,en",
                     live_silence="1200", online_hotwords_enabled=True, online_hotwords="合成词",
                     context=True, qwen_hotwords="不可发送")
            def events():
                peer.sentence(1, "长" * 100)
                peer.sentence(1, "短")
                peer.sentence(1, "短尾", True)
                peer.event("task-finished", usage=dict(input_tokens=11, output_tokens=2))
            peer.on_finish = events
            seen = []
            stats = dictation_stats.Session()
            session = online_asr.start_stream(p, seen.append, key="dummy", stats=stats)
            session.feed(FRAME)
            self.assertEqual(session.finish(), "短尾")
            self.assertEqual(seen, ["长" * 100, "短", "短尾"] if preview else ["短尾"])
            self.assertEqual(stats.usage, dict(input=11, output=2))
            self.assertEqual(stats.call, dictation_stats.MESSAGE + "/北京")
            self.assertEqual(peer.commands[0]["payload"], dict(
                input={}, model="qwen-audio-3.1-asr-flash-message", task_group="audio",
                task="asr", function="recognition", parameters=dict(
                    format="pcm", sample_rate=16000, keep_dialect=True, vocabulary={"合成词": 4},
                    language_hints=["zh", "en"], max_sentence_silence=1200, vad_model="near_meeting_16k",
                    intermediate_result_enabled=preview, disfluency_removal_enabled=polish)))
            self.assertEqual(len(peer.commands), 2)

    def test_message_final_only_never_mixes_another_draft(self):
        peer = self.server
        def events():
            peer.sentence(2, "未定")
            peer.sentence(1, "首", True)
            peer.sentence(2, "尾", True)
        peer.on_finish = events
        seen = []
        session = api.RealtimeSession(dict(QWEN, kind="qwen_message"), "dummy", seen.append)
        self.assertEqual(session.finish(), "首尾")
        self.assertEqual(seen, ["首", "首尾"])

    def test_message_rejects_missing_final(self):
        self.server.on_finish = lambda: self.server.sentence(1, "未完")
        with self.assertRaisesRegex(online_asr.RecognitionError, "完整定稿"):
            api.RealtimeSession(dict(QWEN, kind="qwen_message"), "dummy").finish()

    def test_endpoints(self):
        self.assertEqual(api.endpoint(QWEN), "wss://ws-demo.cn-beijing.maas.aliyuncs.com/api-ws/v1/inference")
        self.assertEqual(api.endpoint(FUN), "wss://ws-demo.ap-southeast-1.maas.aliyuncs.com/api-ws/v1/inference")
        self.assertEqual(api.endpoint(dict(FUN, region="北京", workspace="")),
                         "wss://dashscope.aliyuncs.com/api-ws/v1/inference")
        for invalid in ("", "bad.host", "x@evil", "x/evil", "a" * 64):
            with self.assertRaises(ValueError):
                api.endpoint(dict(FUN, workspace=invalid))

    def test_duplex_preview_and_final_revisions(self):
        server = self.server
        server.auto_start = False
        preview = queue.Queue()
        session = api.RealtimeSession(QWEN, "dummy", preview.put)
        self.addCleanup(session.cancel)
        for _ in range(4):
            session.feed(FRAME)
        self.assertTrue(server.requested.wait(1))
        self.assertFalse(server.received_audio.wait(0.06))
        server.event("task-started")
        self.assertTrue(server.received_audio.wait(1))
        server.sentence(0, "", heartbeat=True)
        server.sentence(1, "在")
        self.assertEqual(preview.get(timeout=1), "在")
        server.sentence(1, "再见。", True, stash={"text": "错误的暂存文字"})
        server.sentence(2, "在")
        self.assertEqual(preview.get(timeout=1), "再见。")
        self.assertEqual(preview.get(timeout=1), "再见。在")
        server.on_finish = lambda: server.sentence(2, "再见。", True)
        self.assertEqual(session.finish(), "再见。再见。")
        self.assertTrue(server.closed.wait(1))
        self.assertEqual(b"".join(server.audio), (FRAME * 32767).astype("<i2").tobytes() * 4)
        self.assertEqual(list(map(len, server.audio)), [3200, 896])
        start, stop = server.commands
        task_id = str(uuid.UUID(start["header"]["task_id"]))
        self.assertEqual(start["header"], dict(action="run-task", task_id=task_id, streaming="duplex"))
        self.assertEqual(start["payload"], dict(task_group="audio", task="asr", function="recognition",
                         model="qwen-audio-3.1-asr-flash-streaming", input={},
                         parameters=dict(format="pcm", sample_rate=16000, keep_dialect=True)))
        self.assertEqual(stop, dict(header=dict(action="finish-task", task_id=task_id, streaming="duplex"),
                                    payload={"input": {}}))
        kwargs = self.connect.call_args.kwargs
        self.assertEqual(kwargs["additional_headers"], {"Authorization": "Bearer dummy"})
        self.assertTrue(kwargs["logger"].disabled)

    def test_concurrent_finish_returns_before_slow_broken_close(self):
        closing, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        class Slow(Server):
            def __exit__(self, *_):
                closing.set()
                release.wait(3)
                self.closed.set()
                raise OSError("private")

        peer = self.connect.return_value = Slow()
        peer.on_finish = lambda: peer.sentence(1, "完整句尾", True)
        old = api.RealtimeSession(QWEN, "dummy")
        old.feed(FRAME)
        results = queue.Queue()
        for _ in range(2):
            threading.Thread(target=lambda: results.put(old.finish())).start()
        self.assertTrue(closing.wait(1))
        self.assertEqual([results.get(timeout=1) for _ in range(2)], ["完整句尾"] * 2)
        self.assertFalse(peer.closed.is_set())
        self.assertEqual(len(peer.commands), 2)
        old.cancel()
        self.connect.return_value = self.server
        self.server.on_finish = lambda: self.server.sentence(1, "新会话", True)
        self.assertEqual(api.RealtimeSession(QWEN, "dummy").finish(), "新会话")
        release.set()
        self.assertTrue(peer.closed.wait(1))
        self.assertEqual(old.finish(), "完整句尾")

    def test_cancellation_or_timeout_wins_over_late_final(self):
        for cancel in (True, False):
            peer = self.connect.return_value = Server()
            ready, release = threading.Event(), threading.Event()

            def delay():
                peer.sentence(1, "迟到", True)
                ready.set()
                release.wait(2)

            peer.on_finish = delay
            session = api.RealtimeSession(QWEN, "dummy")
            if cancel:
                threading.Thread(target=lambda: ready.wait(1) and session.cancel()).start()
            expected = "取消" if cancel else "超时"
            with patch.object(api, "FINISH_TIMEOUT", 0.2), self.assertRaisesRegex(
                    online_asr.RecognitionError, expected):
                session.finish()
            release.set()
            self.assertTrue(peer.closed.wait(1))
            with self.assertRaisesRegex(online_asr.RecognitionError, expected):
                session.finish()

    def test_gap_and_foreign_task_are_rejected(self):
        for foreign in (True, False):
            peer = self.connect.return_value = Server()

            def invalid():
                peer.sentence(1, "第一句", True)
                if foreign:
                    peer.incoming.put(json.dumps(dict(header=dict(task_id="old", event="task-finished"))))
                else:
                    peer.sentence(3, "末句", True)

            peer.on_finish = invalid
            with self.assertRaises(online_asr.RecognitionError):
                api.RealtimeSession(QWEN, "dummy").finish()

    def test_online_terms_only_in_opted_in_first_packet(self):
        for kind, enabled, probe in [("qwen_stream", True, False), ("qwen_stream", False, False),
                                     ("funasr", True, False), ("qwen_stream", True, True)]:
            peer = self.connect.return_value = Server()
            peer.on_finish = lambda: peer.sentence(1, "原文", True)
            p = dict(QWEN, kind=kind, online_hotwords="云棉、澜霁", online_hotwords_enabled=enabled)
            self.assertEqual(api.RealtimeSession(p, "dummy", probe=probe).finish(), "原文")
            first, last = peer.commands
            params = first["payload"]["parameters"]
            if kind == "qwen_stream" and enabled and not probe:
                self.assertEqual(params["vocabulary"], {"云棉": 4, "澜霁": 4})
            else:
                self.assertNotIn("vocabulary", params)
            self.assertEqual(last["payload"], {"input": {}})

    def test_fun_probe_only_uploads_synthetic_silence(self):
        session = api.RealtimeSession(FUN, "dummy", probe=True)
        session.feed(FRAME)
        self.assertEqual(session.finish(), "")
        self.assertEqual(b"".join(self.server.audio), bytes(32000))
        request = self.server.commands[0]["payload"]
        self.assertEqual(request["model"], "fun-asr-realtime")
        self.assertNotIn("keep_dialect", request["parameters"])

    def test_empty_speech_is_not_success(self):
        session = api.RealtimeSession(FUN, "dummy")
        session.feed(FRAME)
        self.server.on_finish = lambda: self.server.sentence(1, "？！", True)
        with self.assertRaisesRegex(online_asr.RecognitionError, "未识别"):
            session.finish()

    def test_partial_only_tail_is_not_silently_dropped(self):
        def results():
            self.server.sentence(1, "第一句", True)
            self.server.sentence(2, "未完成")
        self.server.on_finish = results
        session = api.RealtimeSession(QWEN, "dummy")
        session.feed(FRAME)
        with self.assertRaisesRegex(online_asr.RecognitionError, "完整定稿"):
            session.finish()

    def test_cancel_before_task_started_discards_buffer(self):
        self.server.auto_start = False
        session = api.RealtimeSession(QWEN, "dummy")
        session.feed(FRAME)
        self.assertTrue(self.server.requested.wait(1))
        session.cancel()
        self.server.event("task-started")
        with self.assertRaisesRegex(online_asr.RecognitionError, "取消"):
            session.finish()
        self.assertTrue(self.server.closed.wait(1))
        self.assertFalse(self.server.audio)
        self.assertEqual(len(self.server.commands), 1)

    def test_probe_cancel_event(self):
        cancelled = threading.Event()
        self.server.auto_start = False
        session = api.RealtimeSession(FUN, "dummy", probe=True, cancel_event=cancelled)
        self.assertTrue(self.server.requested.wait(1))
        cancelled.set()
        with self.assertRaisesRegex(online_asr.RecognitionError, "取消"):
            session.finish()
        self.assertTrue(self.server.closed.wait(1))
        self.assertFalse(self.server.audio)

    def test_cancel_interrupts_stalled_write(self):
        writing = threading.Event()
        interrupted = threading.Event()
        self.server.socket.shutdown.side_effect = lambda _: interrupted.set()
        send = self.server.send

        def stall(data):
            if isinstance(data, bytes):
                writing.set()
                interrupted.wait(2)
            send(data)
        self.server.send = stall
        session = api.RealtimeSession(FUN, "dummy")
        for _ in range(10):
            session.feed(FRAME)
        self.assertTrue(writing.wait(1))
        session.cancel()
        self.assertTrue(interrupted.is_set())
        self.assertTrue(self.server.closed.wait(1))
        self.assertEqual(len(self.server.audio), 1)

    def test_preview_failure_does_not_discard_final(self):
        self.server.on_finish = lambda: self.server.sentence(1, "你好", True)
        session = api.RealtimeSession(FUN, "dummy", Mock(side_effect=RuntimeError()))
        session.feed(FRAME)
        self.assertEqual(session.finish(), "你好")

    def test_finish_timeout_abandons_session(self):
        self.server.auto_finish = False
        session = api.RealtimeSession(FUN, "dummy")
        session.feed(FRAME)
        self.assertTrue(self.server.requested.wait(1))
        with patch.object(api, "FINISH_TIMEOUT", 0.15), self.assertRaisesRegex(
                online_asr.RecognitionError, "超时"):
            session.finish()
        self.assertTrue(self.server.closed.wait(1))

    def test_no_echo_from_failed_task(self):
        self.server.auto_start = False
        session = api.RealtimeSession(QWEN, "secret")
        self.assertTrue(self.server.requested.wait(1))
        self.server.event("task-failed", error_message="secret")
        with self.assertRaisesRegex(online_asr.RecognitionError, "失败") as error:
            session.finish()
        self.assertNotIn("secret", str(error.exception))

    def test_handshake_errors_are_sanitized(self):
        errors = [(api.InvalidStatus(Response(302, "secret", Headers())), "重定向"),
                  (OSError("secret"), "连接失败"), (TimeoutError("secret"), "超时")]
        for exc, expected in errors:
            self.connect.side_effect = exc
            with self.assertRaisesRegex(online_asr.RecognitionError, expected) as error:
                api.RealtimeSession(QWEN, "secret").finish()
            self.assertNotIn("secret", str(error.exception))
        self.assertEqual(self.connect.call_count, len(errors))
