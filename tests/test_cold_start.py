"""本机快捷方式只写临时文件夹。录音、等待和目标仅使用合成对象。"""
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import Mock, patch

import numpy as np

from app import login_start
from app.gpui_overlay import GpuiOverlay
from tests.test_delivery import controller


class LoginTests(unittest.TestCase):
    def test_roundtrip_move_rollback_and_foreign_file(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        first, second = (root / f"cetoura-0.0.7-{n}.exe" for n in ("abc1234", "def5678"))
        for exe in (first, second):
            exe.touch()
        def state(exe):
            return login_start.state(exe, root)
        def change(exe, value):
            return login_start.change(state(exe), value, exe, root)
        self.assertFalse(state(first)[2])
        with change(first, True):
            self.assertTrue(state(first)[2])
        path = root / "Cetoura.lnk"
        original = path.read_bytes()
        with change(second, False):
            self.assertEqual(path.read_bytes(), original)
        with self.assertRaises(RuntimeError):
            with change(second, True):
                self.assertTrue(state(second)[2])
                raise RuntimeError()
        self.assertEqual(path.read_bytes(), original)
        with change(second, True):
            self.assertFalse(state(first)[2])
            self.assertTrue(state(second)[2])
        with change(second, False):
            self.assertFalse(path.exists())
        with change(first, True):
            pass
        opened = state(first)
        path.unlink()
        with login_start.change(opened, True, first, root):
            self.assertFalse(path.exists())
        path.write_bytes(b"foreign file")
        self.assertIsNone(state(first)[2])
        with self.assertRaises(ValueError):
            with login_start.change(opened, False, first, root):
                self.fail()
        self.assertEqual(path.read_bytes(), b"foreign file")


class ColdTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("app.main.tray_mod.set_state"))
        self.c = c = controller()
        c.cfg.update(preload_local=False, partial_enabled=False)
        c.state, c.tray, c.last_trigger = "idle", None, "test"
        c.recorder = Mock()
        c.recorder.rms.return_value = .25
        c.engine.loaded = False
        c.engine.gpu = None
        c.paste = Mock(return_value=None)
        self.events = Queue()
        c.post = lambda cmd, value: self.events.put((cmd,value))
        c.overlay = GpuiOverlay(c.cfg,c.post)
        self.entered = Event()
        self.ready = Event()
        self.addCleanup(self.ready.set)
        self.frames = []
        def load():
            self.entered.set()
            self.ready.wait(4)
            c.engine.loaded = True
        def decode(samples):
            self.frames.append(samples.copy())
            return "合成"
        c.engine.load.side_effect = load
        c.engine.decode_segment.side_effect = decode

    def record(self, seconds):
        c = self.c
        data = np.linspace(.1,.8,16000*seconds,dtype=np.float32)
        c.recorder.stop.return_value = data
        c.start_recording()
        c.recorder.start.assert_called_once()
        self.assertTrue(self.entered.wait(1))
        c.recorder.start.call_args.args[0](data)
        c.stop_recording()
        return data

    def test_short_cold_start_and_one_delivery(self):
        c = self.c
        self.assertFalse(c._should_preload())
        data = self.record(1)
        shown = [m.get("text") for m in c.overlay.commands.queue]
        self.assertIn("正在录音 · 模型加载中", shown)
        self.assertIn("已录完 · 正在准备识别", shown)
        c.paste.assert_not_called()
        self.ready.set()
        event = self.events.get(timeout=2)
        c.handle(*event)
        c.handle(*event)
        c.paste.assert_called_once()
        np.testing.assert_array_equal(self.frames[0],data)

    def test_inflight_and_long_recording(self):
        self.c._begin_load()
        data = self.record(31)
        self.ready.set()
        self.c.handle(*self.events.get(timeout=3))
        self.c.engine.load.assert_called_once()
        np.testing.assert_array_equal(np.concatenate(self.frames),data)
        self.c.paste.assert_called_once()

    def test_cancel_discards_late_result(self):
        self.record(2)
        session = self.c.session
        self.c.cancel_recording()
        self.ready.set()
        self.c.handle("final",(session,("旧","旧")))
        self.c.paste.assert_not_called()

    def test_local_only_policy_and_stale_retry(self):
        c = self.c
        c.cfg.pop("preload_local")
        self.assertTrue(c._should_preload())
        c.cfg.update(asr_active="remote",asr_profiles=[dict(id="remote",kind="qwen_stream")])
        self.assertFalse(c._should_preload())
        c._retry_audio=(float("inf"),np.ones(16000),None,None,c.cfg.copy())
        c.retry_local()
        self.assertIsNone(c._retry_audio)
        c.engine.load.assert_not_called()
        c.paste.assert_not_called()

    def test_memory_retry_does_not_persist(self):
        c = self.c
        c.engine.load.side_effect = RuntimeError()
        c.engine.decode_segment.side_effect = RuntimeError()
        self.entered.set()
        data = self.record(1)
        c.handle(*self.events.get(timeout=2))
        self.assertEqual(c.overlay.stage,"audio_retry")
        np.testing.assert_array_equal(c._retry_audio[1],data)
        c.engine.load.side_effect = lambda:setattr(c.engine,"loaded",True)
        c.engine.decode_segment.side_effect = lambda audio:"重试"
        c.retry_local()
        c.handle(*self.events.get(timeout=2))
        c.paste.assert_called_once()
        c.archive.save.assert_not_called()
        self.assertIsNone(c._retry_audio)
