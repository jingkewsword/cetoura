"""合成录音、模拟设备、隔离目录，不调用真实服务。"""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import json
import logging
import time
import unittest
from unittest.mock import Mock, patch

import numpy as np

from app import config, data_store, meters, online_asr, paths, segments
from app.archive import Archive
from app.gpui_overlay import GpuiOverlay
from app.llm import PostEditor
from app.main import Controller
from app.settings_bridge import NativeSettings
from app.settings_tools import Question
from tests.test_delivery import controller
from tests.test_edit_modes import configured


class Workbench(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(paths, "settings_dir", return_value=self.folder))
        self.cfg = dict(config.DEFAULTS, save_transcript=True)
        self.a = Archive(self.folder, self.cfg)
        self.c = SimpleNamespace(archive=self.a, cfg=self.cfg, state="idle", session=1, last_dictation="旧")
        self.bridge = NativeSettings(self.c)
        self.frames = np.ones(8000, dtype=np.float32)

    def test_sorted_copy_merge_delivery_and_deletion(self):
        a, b = [self.a.save(self.frames, t, {"raw": "原文"}) for t in ("甲", "乙")]
        self.a.outcome(b, "未输入 · 已复制")
        self.a.export_manifest()
        h = self.bridge.history
        self.assertIn("未输入", h.list(self.c)["history"][0]["state"])

        def op(action, answer=None):
            return h.action(self.bridge, dict(op=action, ids=[b, a]), None, answer)
        with patch("app.pasteboard.copy_final") as copy:
            op("copy")
            copy.assert_called_once_with("甲\n乙")
        op("review")
        self.assertEqual(self.bridge.review.source, "甲\n乙")
        with self.assertRaises(Question) as q:
            op("delete")
        with patch("winsound.PlaySound"):
            op("delete", q.exception.payload)
        self.assertEqual(self.a.managed_files(), {})

    def test_old_audio_only_capacity_and_first_write(self):
        self.cfg.update(save_transcript=False, save_audio=False)
        self.a.save(self.frames, "不可保存")
        self.assertFalse(self.a.base_dir.exists())
        self.cfg.update(save_audio=True, history_mb=16)
        self.a.save(self.frames, "旧权限")
        self.assertEqual({p.suffix for p in self.a.managed_files()}, {".wav"})
        existing = next(iter(self.a.managed_files()))
        with existing.open("ab") as f:
            f.truncate(17*1048576)
        self.a.save(self.frames, "新")
        self.assertEqual(list(self.a.managed_files()), [existing])
        self.cfg["history_mb"] = 18
        self.a.save(np.ones(1000000, dtype=np.float32), "新")
        self.assertFalse(existing.exists())

    def test_logs_off_and_imported_explicit(self):
        self.addCleanup(data_store.configure_log, {"runtime_log": False})
        data_store.configure_log(self.cfg)
        logging.warning("synthetic")
        data_store.configure_log({"runtime_log": False})
        path = paths.log_path()
        self.assertIn("0.0.", path.read_text())
        archived = path.parent / "imported" / "old" / "app.log"
        archived.parent.mkdir(parents=True)
        archived.write_bytes(b"old")
        before = path.read_bytes()
        logging.warning("ignored")
        self.assertEqual(path.read_bytes(), before)
        with self.assertRaises(Question) as q:
            data_store.manage(self.c, {"key": "imported"}, None)
        data_store.manage(self.c, {"key": "imported"}, q.exception.payload)
        self.assertFalse(archived.exists())
        self.assertTrue(path.exists())

    def test_600_seconds_no_lost_samples(self):
        x = np.zeros(600*16000, dtype=np.float32)
        blocks = list(segments.chunks(x))
        self.assertEqual(sum(b.size for b in blocks), x.size)
        self.assertTrue(all(b.size < 13*16000 for b in blocks))

    def test_meters_release_and_unavailable(self):
        live = meters.Meters()
        self.addCleanup(live.stop)
        streams = {}
        def open_input(**opts):
            d = opts["device"]
            if d == 3:
                raise OSError("busy")
            streams[d] = Mock()
            opts["callback"](self.frames * (d-1), None, None, None)
            return streams[d]
        with patch("sounddevice.InputStream", side_effect=open_input):
            live.request([1,2,3])
            for _ in range(50):
                if len(live.levels)==3:
                    break
                time.sleep(.01)
            self.assertEqual(live.request([1,2,3]), [0,100,-1])
            live.request([1])
            time.sleep(.2)
            streams[2].close.assert_called_once()
            live.stop()
            streams[1].close.assert_called_once()

    def test_hotwords_never_silently_sync(self):
        from app.lexicon import Entry
        self.c.lexicon = SimpleNamespace(entries=[Entry("甲"),Entry("乙", wrong="错")])
        profile = dict(kind="qwen_stream", online_hotwords_enabled=True, online_hotwords="丙")
        self.assertEqual(online_asr.stream_vocabulary(profile), {"丙":4})
        with self.assertRaises(Question) as q:
            self.bridge._tool("hotwords_import", {"words":"丙,丙"}, None,None,None)
        self.assertEqual(q.exception.payload,"丙,甲")
        self.assertEqual(profile["online_hotwords"],"丙")

    @patch("app.main.tray_mod.set_state")
    def test_failed_model_has_original_without_delivery_replay(self, _):
        c=controller()
        c.cfg=configured("api")
        c.engine.decode.return_value="我们，嗯，先测一下。"
        c.overlay=GpuiOverlay(c.cfg, c.post)
        c.workbench=Mock(busy=False)
        c.paste=Mock(return_value=None)
        with patch.object(PostEditor,"_complete", return_value=None) as complete:
            c._decode_worker(self.frames,None,c.session)
            self.assertNotIn("嗯", complete.call_args.args[0])
        c.handle(*c.post.call_args.args)
        self.assertEqual(c.overlay.stage,"review_failure")
        c.handle("overlay_click",(c.overlay,c.overlay.generation,"review"))
        self.assertEqual(c.workbench.recovery_source,c.engine.decode.return_value)
        c.paste.assert_called_once()
