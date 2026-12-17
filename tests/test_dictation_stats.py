"""合成输入和内存传输，统计文件只写临时目录。"""
from datetime import date
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import numpy as np

from app import asr, config, dictation_stats as stats, online_asr, paths, realtime_asr
from app.settings_tools import Question
from tests.test_qwen_http import AUDIO, KEY, PROFILE, reply
from tests.test_realtime_asr import QWEN, Server
from tests import test_timing


class DailyTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(paths, "settings_dir", return_value=self.root))

    def rows(self):
        return json.loads(stats.path().read_bytes())[date.today().isoformat()]

    def test_last_complete_pair_only_and_daily_rollup(self):
        session = stats.Session()
        server = Server()

        def events():
            for usage in (dict(input_tokens=7, output_tokens=1), dict(input_tokens=11, output_tokens=2),
                          dict(input_tokens=-1, output_tokens=2), dict(input_tokens=9), None):
                server.event("result-generated", output=dict(sentence=dict(heartbeat=True),
                             usage=dict(input_tokens=100, output_tokens=100)), usage=usage)
            server.sentence(1, "不保存这段内容", True)
        server.on_finish = events
        with patch.object(realtime_asr, "connect", return_value=server):
            live = online_asr.start_stream(QWEN, key=KEY, stats=session)
            live.feed(np.ones(8000))
            self.assertEqual(live.finish(), "不保存这段内容")
        session.samples = 8000
        session.finish("success", 7)
        session.finish("failed")
        row = self.rows()[stats.STREAM + "/北京"]
        self.assertEqual((row["input"], row["output"], row["calls"], row["uploaded"]), (11, 2, 1, 8000))
        self.assertEqual(row["success"], 1)
        saved = str(self.rows())
        for value in ("ws-demo", KEY, "不保存这段内容", "task_id"):
            self.assertNotIn(value, saved)
        self.assertIn("0.00007500", str(stats.report(dict(span="today"))))
        other = stats.Session()
        other.begin_call(stats.STREAM, "北京")
        other.observe(dict(input_tokens=True, output_tokens=2))
        other.finish("cancelled")
        summary, calls = stats.report(dict(span="week"))
        self.assertIn("另有 1 次用量未知", str(calls))
        self.assertIn("840.0 字符/分钟", str(summary))
        self.assertIn("取消 1", str(summary))

    def test_http_unknown_usage_sanitized_custom_model_and_probe(self):
        with patch("urllib.request.getproxies", return_value={}), patch("urllib.request.HTTPSHandler.https_open") as send:
            send.return_value = reply(dict(output=dict(text="合成"), usage=dict(input_tokens=10, output_tokens=4)))
            session = stats.Session()
            online_asr.transcribe(PROFILE, AUDIO, KEY, stats=session)
            session.finish("success", 2)
            self.assertIn("0.00001880", str(stats.report(dict(span="today"))))
            send.return_value = reply(dict(output=dict(text="合成")))
            probe = stats.Session()
            online_asr.transcribe(PROFILE, AUDIO, KEY, stats=probe, probe=True)
            self.assertIsNone(probe.call)
            send.return_value = reply(dict(text="合成"))
            custom = stats.Session()
            online_asr.transcribe(dict(kind="openai", url="https://custom.invalid/v1", model="private-model"),
                                  AUDIO, KEY, stats=custom)
            custom.finish("success", 2)
            self.assertIn("兼容接口", self.rows())
            self.assertNotIn("private-model", str(self.rows()))
            self.assertNotIn("custom.invalid", str(self.rows()))

    def test_stream_30_uses_duration_and_final_event_can_update_usage(self):
        for model in (stats.OLD + "-streaming", stats.STREAM):
            with self.subTest(model=model):
                session = stats.Session()
                server = Server()
                def events():
                    server.sentence(1, "结果", True)
                    server.event("task-finished", usage=dict(duration=4, input_tokens=8, output_tokens=3))
                server.on_finish = events
                with patch.object(realtime_asr, "connect", return_value=server), \
                        patch.dict(realtime_asr.MODELS, qwen_stream=model):
                    live = online_asr.start_stream(QWEN, key=KEY, stats=session)
                    live.feed(np.ones(512))
                    self.assertEqual(live.finish(), "结果")
                self.assertEqual(session.usage, dict(seconds=4) if model != stats.STREAM else dict(input=8, output=3))

    def test_time_model_price_and_missing_is_unknown(self):
        session = stats.Session()
        session.begin_call(stats.OLD + "-streaming", "新加坡")
        session.observe(dict(duration=2))
        session.observe(dict(duration=5))
        session.observe(dict(duration=None))
        session.finish("failed")
        report = str(stats.report(dict(span="month")))
        self.assertIn("计费时长 5 秒", report)
        self.assertIn("0.00330000", report)
        unknown = stats.Session()
        unknown.begin_call(stats.STREAM, "北京")
        unknown.finish("cancelled")
        self.assertIn("用量未知", str(stats.report(dict(span="today"))))
        self.assertNotIn("input", self.rows()[stats.STREAM + "/北京"])

    def test_periods_clear_and_race(self):
        for day in ("2026-11-30", "2026-12-01", "2026-12-14", "2026-12-16"):
            s = stats.Session()
            s.day = day
            s.local("fast")
            s.finish("success", 3)
        today = date(2026, 12, 16)
        for span, n in (("today", 1), ("week", 2), ("month", 3), ("all", 4), ("custom", 2)):
            rows, _ = stats.report(dict(span=span, start="2026-12-01", end="2026-12-14"), today)
            self.assertIn(f"成功 {n}", rows[1])
        with self.assertRaises(ValueError):
            stats.report(dict(span="custom", start="2026-03-31", end="2026-03-01"))
        with self.assertRaises(Question) as ask:
            stats.clear()
        stats.Session().finish("failed")
        with self.assertRaises(ValueError):
            stats.clear(ask.exception.payload)
        with self.assertRaises(Question) as ask:
            stats.clear()
        stats.clear(ask.exception.payload)
        self.assertEqual(json.loads(stats.path().read_bytes()), {})

    def test_local_actual_backends_and_io_fails_closed(self):
        engine = asr.AsrEngine(dict(engine="sensevoice"))
        engine._ready = True
        engine.gpu = Mock(ready=True, backend="cuda17")
        engine.gpu.decode.side_effect = ["第一段", ""]
        engine._decode_once = Mock(return_value="第二段")
        s = stats.Session("cuda17")
        engine.decode_segment(AUDIO, stats=s)
        engine.decode_segment(AUDIO, stats=s)
        s.finish("success", 6)
        self.assertEqual(self.rows()["cuda17+fast"]["fallback"], 1)
        stats.path().write_bytes(b"bad")
        with self.assertLogs("cetoura"):
            stats.Session().finish("cancelled")
        self.assertEqual(stats.path().read_bytes(), b"bad")
        with self.assertRaises(ValueError):
            stats.report(dict(span="all"))


class IntegrationTests(unittest.TestCase):
    setUp = test_timing.TimingTests.setUp
    controller = test_timing.TimingTests.controller
    dictate = test_timing.TimingTests.dictate

    def test_cancelled_stream_counts_only_sent_frames_without_text(self):
        c = self.controller(False)
        c.engine.cfg = dict(config.DEFAULTS)
        c.cfg["dictation_stats"] = True
        self.connect.return_value = server = Server()
        c.handle("press", (1.0, (1, 2, 3, 4)))
        c._live.feed(np.ones(1600))
        self.assertTrue(server.received_audio.wait(2))
        c.cancel_recording()
        c.cancel_recording()
        row = json.loads(stats.path().read_bytes())[date.today().isoformat()][stats.STREAM + "/北京"]
        self.assertEqual((row["cancelled"], row["call_cancelled"], row["uploaded"], row["samples"]),
                         (1, 1, 1600, 8000))
        self.assertNotIn("chars", row)
        self.assertEqual(row["missing"], 1)

    def test_disabled_default_then_fallback_then_disabled(self):
        self.assertFalse(config.DEFAULTS["dictation_stats"])
        c = self.controller(False, True)
        c.engine.cfg = dict(config.DEFAULTS)
        c.engine.decode.side_effect = lambda _, **kw: (kw["stats"].local("fast") if kw else None) or "本地"
        self.dictate(c, Server())
        self.assertFalse(stats.path().exists())
        c.cfg["dictation_stats"] = True
        self.dictate(c, Server())
        saved = stats.path().read_bytes()
        rows = json.loads(saved)[date.today().isoformat()]
        self.assertEqual(rows["fast"]["success"], 1)
        self.assertEqual(rows["fast"]["fallback"], 1)
        self.assertEqual(rows[stats.STREAM + "/北京"]["call_failed"], 1)
        self.assertNotIn("success", rows[stats.STREAM + "/北京"])
        c.cfg["dictation_stats"] = False
        self.dictate(c, Server())
        self.assertEqual(stats.path().read_bytes(), saved)
