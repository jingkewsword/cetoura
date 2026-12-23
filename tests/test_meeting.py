"""Synthetic only. No real audio devices, network, configuration or secrets."""
import json
import os
import tempfile
import threading
import time
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from app import meeting as m, meeting_cloud as cloud, meeting_panel as ui


class Meeting(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.wav = self.root / "模拟 1.wav"
        with wave.open(str(self.wav), "wb") as f:
            f.setparams((1, 2, 16000, 0, "NONE", ""))
            f.writeframes((np.sin(np.arange(16000*31)*.1)*1000).astype("<i2").tobytes())
        self.db = m.create(self.root, self.wav)
        self.stop = threading.Event()
        self.cfg = {"asr_profiles": [], "qwen_final": False, "asr_active": "local"}
        self.p = dict(id="cloud", kind="qwen", region="新加坡", workspace="test", name="模拟")
        self.opts = dict(cloud=True, people=True, words={"评审": 4})

    def run_job(self, cloud_mode=True, progress=lambda msg: None):
        m.transcribe(self.db, self.cfg, self.p if cloud_mode else m.online_asr.LOCAL,
                     self.opts if cloud_mode else dict(cloud=False, words={}), self.stop, lambda: False, progress)

    def test_local_resume(self):
        def report(msg):
            if msg.startswith("00:00:30"):
                self.stop.set()
        with patch.object(m, "AsrEngine") as engine:
            engine.return_value.decode_segment.return_value = "提议不批准"
            with self.assertRaises(m.MeetingError):
                self.run_job(False, report)
            with m.project(self.db) as (con, info):
                self.assertEqual(info["cursor"], 480000)
                count = len(m.lines(con))
            self.stop.clear()
            self.run_job(False)
            self.run_job(False)
            with m.project(self.db) as (con, info):
                rows = m.lines(con)
                self.assertEqual(len(rows), count+1)
                self.assertEqual(rows[-1][1:3], (30000, 31000))
                self.assertEqual(engine.return_value.decode_segment.call_count, count+1)
                self.assertIn("00:00:30,000 --> 00:00:31,000", m.export(rows, "字幕"))

    def test_upload_disconnect_resume_and_quotes(self):
        calls = []
        def request(url, headers=None, data=None, upload=False):
            calls.append(url)
            if "getPolicy" in url:
                self.assertIn("dashscope-intl", url)
                return {"data": dict.fromkeys(("upload_dir", "oss_access_key_id", "signature", "policy",
                                               "x_oss_object_acl", "x_oss_forbid_overwrite", "upload_host"), "fake")}
            if upload:
                body = b"".join(data)
                self.assertEqual(len(body), int(headers["Content-Length"]))
                self.assertIn(b"RIFF", body)
                self.assertNotIn("Authorization", headers)
            elif url.endswith("transcription"):
                self.assertIn("test.ap-southeast-1", url)
                self.assertEqual(json.loads(data)["parameters"]["vocabulary"], {"评审": 4})
                self.assertEqual(headers["X-DashScope-OssResourceResolve"], "enable")
                return {"output": {"task_id": "123"}}
            elif url.endswith("/123"):
                if calls.count(url) == 1:
                    raise TimeoutError()
                return {"output": {"task_status": "SUCCEEDED", "results": [
                    {"subtask_status": "SUCCEEDED", "transcription_url": "result"}]}}
            else:
                self.assertIsNone(headers)
                return {"transcripts": [{"sentences": [dict(begin_time=150, end_time=800,
                                                            speaker_id=0, text="小李没有同意")]}]}
        with patch.object(cloud.online_asr, "credential", return_value="fake"), patch.object(cloud, "request", request):
            with self.assertRaises(TimeoutError):
                self.run_job()
            self.run_job()
        self.assertEqual(sum(u.endswith("transcription") for u in calls), 1)
        with m.project(self.db) as (con, info):
            m.correct(con, 1, "甲", "小李没有同意。")
            rows = m.lines(con)
            self.assertIn("发言人1  小李没有同意", m.export(rows, "原稿"))
            self.assertIn("甲  小李没有同意。", m.export(rows, "纪要", m.select_quotes(rows, "周会", [])))
            editor = Mock()
            editor._complete.return_value = "[999]"
            with self.assertRaises(m.MeetingError):
                m.select_quotes(rows, "周会", [], editor)
            editor._complete.return_value = "[1]"
            self.assertEqual(m.select_quotes(rows, "周会", [], editor), [1])

    def test_unknown_submit_and_cancel(self):
        with patch.object(m, "Filetrans") as service:
            def lost(audio, length, options, check, fence):
                fence()
                raise TimeoutError()
            service.return_value.submit.side_effect = lost
            self.stop.set()
            with self.assertRaises(m.MeetingError):
                self.run_job()
            self.stop.clear()
            with self.assertRaises(TimeoutError):
                self.run_job()
            with self.assertRaisesRegex(m.MeetingError, "禁止自动"):
                self.run_job()
            service.return_value.submit.assert_called_once()

    def test_two_cloud_chunks(self):
        with patch.object(m, "CLOUD_SECONDS", 30), patch.object(m, "Filetrans") as service:
            client = service.return_value
            client.submit.side_effect = ["a", "b"]
            client.result.return_value = ([dict(begin_time=100, end_time=600, speaker_id=0, text="否")], {})
            self.run_job()
            self.run_job()
            self.assertEqual(client.submit.call_count, 2)
            with m.project(self.db) as (con, info):
                rows = m.lines(con)
                self.assertNotEqual(rows[0][3], rows[1][3])
                self.assertEqual(rows[1][1], 30100)
                self.assertEqual(info["cursor"], 31*16000)

    def test_open_command_reuses_host(self):
        from app.commands import Commands
        c = SimpleNamespace()
        with patch.object(ui, "Host") as host, patch("app.tray_actions.enabled", return_value=True), \
                patch("app.tray_actions.choice"):
            Commands.handle(c, "open_meeting", None)
            Commands.handle(c, "open_meeting", None)
            host.assert_called_once_with(c)
            self.assertEqual(host.return_value.show.set.call_count, 2)

    def test_local_rules_stay_inside_one_timed_speaker(self):
        texts = ["复核这些。", "数据，如果通过再发布。", "复核这些。数据，如果通过再发布。", "我觉得。我觉得先等等。"]
        rows = [(i, None, None, str(i), t, t, str(i)) for i,t in enumerate(texts)]
        with patch.object(m.cleanup, "local_edit", side_effect=AssertionError):
            self.assertIs(m.formatted(rows, {}), rows)
        pauses = m.formatted(rows, dict(clean_pauses=True))
        repeats = m.formatted(rows, dict(clean_repeats=True))
        self.assertEqual(pauses[:2], rows[:2])
        self.assertEqual(pauses[2][5], "复核这些数据，如果通过再发布。")
        self.assertEqual(repeats[2], rows[2])
        self.assertEqual(repeats[3][5], "我觉得先等等。")
        self.assertEqual(m.export(pauses, "原稿"), m.export(rows, "原稿"))
        self.assertNotIn("00:00", m.export(pauses, "校对稿"))

    def test_long_local_silence(self):
        # More than one hour without a large in-memory fixture.
        with wave.open(str(self.wav), "wb") as f:
            f.setparams((1, 2, 8000, 0, "NONE", ""))
            for _ in range(121):
                f.writeframesraw(bytes(8000*30*2))
        self.db = m.create(self.root, self.wav)
        with patch.object(m, "AsrEngine") as engine:
            engine.return_value.decode_segment.return_value = ""
            self.run_job(False)
            with m.project(self.db) as (con, info):
                self.assertEqual(info["cursor"], 3630 * 8000)
                self.assertEqual(m.lines(con)[-1][2], 3630000)

    def test_changed_reference(self):
        self.wav.write_bytes(b"changed")
        with self.assertRaises(m.MeetingError):
            self.run_job()

    @unittest.skipUnless(os.getenv("CETOURA_MEETING_UI_TEST"), "explicit isolated Tk test")
    def test_panel(self):
        root = ui.tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        controller = SimpleNamespace(cfg=self.cfg, state="recording")
        panel = ui.Panel(root, controller, self.root)
        self.addCleanup(panel.shutdown)
        with patch.object(m, "AsrEngine") as engine:
            engine.return_value.decode_segment.return_value = "未确认"
            panel.start()
            time.sleep(.25)
            engine.assert_not_called()
            controller.state = "idle"
            for _ in range(100):
                root.update()
                panel.poll()
                if not panel.stops:
                    break
                time.sleep(.02)
            self.assertTrue(panel.rows, panel.label.get())
            panel.table.focus("1")
            with patch.object(ui.simpledialog, "askstring", side_effect=["小李", "未确认。"]):
                panel.edit()
            self.assertIn("小李", panel.render("校对稿"))
            with patch("winsound.PlaySound") as play:
                event = SimpleNamespace(x=1, y=1)
                with patch.object(panel.table, "identify_column", return_value="#1"), \
                        patch.object(panel.table, "identify_row", return_value="1"):
                    panel.play(event)
                for _ in range(50):
                    if play.called:
                        break
                    time.sleep(.01)
                self.assertTrue(play.call_args.args[0].startswith(b"RIFF"))
            panel.table.focus("1")
            with patch.object(ui.filedialog, "asksaveasfilename", return_value=str(self.root / "result.srt")):
                panel.output("字幕")
            self.assertIn("小李", (self.root / "result.srt").read_text(encoding="utf8"))
            controller.cfg["asr_profiles"] = [self.p]
            panel.refresh()
            self.assertEqual(panel.provider.current(), 0)
            controller.cfg["asr_profiles"] = [dict(self.p, kind="qwen_message", online_hotwords="私有",
                                                   disfluency_removal_enabled=True)]
            panel.refresh(m.create(self.root, self.wav))
            panel.provider.current(1)
            panel.words.set("会议")
            with patch.object(ui.messagebox, "askyesno", return_value=False), patch.object(panel, "enqueue") as enqueue:
                panel.start()
                enqueue.assert_not_called()
            with patch.object(ui.messagebox, "askyesno", return_value=True), patch.object(m, "transcribe") as asr:
                panel.start()
                for _ in range(100):
                    panel.poll()
                    if not panel.stops:
                        break
                    time.sleep(.01)
                opts = asr.call_args.args[3]
                self.assertTrue(opts["cloud"])
                self.assertEqual(opts["words"], {})
                self.assertNotIn("disfluency_removal_enabled", opts)
                self.assertEqual(controller.cfg["asr_active"], "local")
            with m.project(panel.current) as (con, info):
                info.update(pending="expired", cursor=480000)
                m.save(con, info)
            with patch.object(ui.messagebox, "askyesno", side_effect=[False, True]):
                panel.recover()
                with m.project(panel.current) as (_, info):
                    self.assertEqual(info["pending"], "expired")
                panel.recover()
                self.assertNotIn("pending", panel.info)
                self.assertEqual(panel.info["cursor"], 480000)
                self.assertFalse(panel.stops)
            panel.refresh(self.db)
            self.assertNotIn("小李", panel.render("原稿"))
            with patch.object(ui.messagebox, "askyesno", return_value=True):
                panel.remove()
            self.assertTrue(self.wav.exists())
            self.assertFalse(self.db.exists())

    @unittest.skipUnless(os.getenv("CETOURA_MEETING_CPU_TEST"), "explicit synthetic CPU test")
    def test_cpu(self):
        self.run_job(False)
        with m.project(self.db) as (con, info):
            self.assertEqual(info["cursor"], info["total"])
            self.assertGreater(len(m.lines(con)), 2)
