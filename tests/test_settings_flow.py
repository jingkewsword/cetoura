"""Exercise native settings without a microphone or service credentials."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

from app import __version__, config, envfile, online_asr, paths
from app.archive import Archive
from app.main import Controller
from app.settings_bridge import NativeSettings


class SettingsFlow(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ))
        for method in ("base_dir", "models_dir"):
            self.enterContext(patch.object(paths, method, return_value=self.folder))
        self.enterContext(patch.object(paths, "dsh_model_candidates", return_value=(self.folder, self.folder)))
        self.enterContext(patch("socket.create_connection", side_effect=AssertionError("offline test")))
        self.enterContext(patch("urllib.request.getproxies", return_value={}))
        self.http = self.enterContext(patch("urllib.request.build_opener"))
        self.http.return_value.open.return_value.__enter__.return_value.read.return_value = (
            json.dumps({"output": {"text": "今天试一下吧。"}}).encode())
        c = self.c = Controller.__new__(Controller)
        c.cfg = dict(config.DEFAULTS, model_dir=str(self.folder), qwen_final=True, final_backend="cuda17")
        c.lexicon_path = paths.prepare_dict("portable")
        c.state, c.session, c.capturing_key = "idle", 1, False
        c.register_hotkeys, c.reload_model, c.post = Mock(), Mock(), Mock()
        c.tray = c.lexicon = None
        c.engine, c.overlay, c.recorder = Mock(), Mock(), Mock()
        c.engine.final_status = "就绪"
        c.archive = Archive(self.folder, c.cfg)
        c.native_settings = NativeSettings(c)
        c.native_settings.devices = [("系统默认", None)]
        self.proc = c.native_settings.process = Mock()
        self.proc.poll.return_value = None

    def apply(self, values):
        self.c.handle("settings_request", (self.proc, dict(
            protocol=3, action="apply", page="engine", settings=values)))
        response = json.loads(self.proc.stdin.write.call_args.args[0])
        self.assertTrue(response["ok"], response.get("message"))
        return response["settings"]

    def test_version_matches_in_settings_and_protocol_error(self):
        self.assertEqual(self.c.native_settings._snapshot()["version"], __version__)
        self.c.handle("settings_request", (self.proc, {"protocol": -1}))
        reply = json.loads(self.proc.stdin.write.call_args.args[0])
        self.assertFalse(reply["ok"])
        self.assertIn(__version__, reply["message"])

    def test_rocm_and_cpu_choices_keep_loaded_cpu_and_preview(self):
        for name in ("model.int8.onnx", "tokens.txt"):
            (self.folder / name).touch()
        for backend in ("rocm06", "rocm17", "cpu"):
            reply = self.apply(dict(self.c.native_settings._snapshot(), backend=backend))
            self.assertEqual(reply["backend"], backend)
            self.assertEqual(config.load()["final_backend"], backend)
            self.assertTrue(self.c.engine.cfg["qwen_final"])
        self.c.reload_model.assert_not_called()
        self.assertEqual(self.c.engine.switch_backend.call_count, 3)
        self.http.assert_not_called()

    def test_add_reload_dictate_switch_and_delete(self):
        c = self.c
        values = c.native_settings._snapshot()
        row = dict(values["asr_profiles"][0], id="new-001", name="测试空间", kind="qwen",
                   workspace="ws-example", key="example-test-key", keep_dialect=True)
        values["asr_profiles"].append(row)
        response = self.apply(dict(values, asr_active=row["id"], trim_period=True))
        self.http.assert_not_called()
        self.assertTrue(response["remote"])
        self.assertTrue(response["asr_profiles"][1]["has_key"])
        self.assertNotIn("example-test-key", str(response))
        self.assertNotIn("example-test-key", paths.config_path().read_text(encoding="utf-8"))
        self.assertFalse(c.engine.cfg["qwen_final"])
        saved = config.load()
        profile = online_asr.active(saved)
        os.environ.pop(profile["key_ref"], None)
        self.assertEqual(online_asr.credential(profile), "example-test-key")
        c.cfg = saved
        c.state = "decoding"
        c._decode_worker(np.ones(16000, dtype=np.float32), None, c.session)
        self.http.return_value.open.assert_called_once()
        request = self.http.return_value.open.call_args.args[0]
        self.assertEqual(request.get_header("Authorization"), "Bearer example-test-key")
        self.assertTrue(json.loads(request.data)["parameters"]["keep_dialect"])
        c.post.assert_called_with("final", (1, ("今天试一下吧。", "今天试一下吧")))
        c.state = "idle"
        (self.folder / "model.int8.onnx").touch()
        (self.folder / "tokens.txt").touch()
        back = self.apply(dict(c.native_settings._snapshot(), asr_active="local"))
        self.assertFalse(back["remote"])
        self.assertEqual(c.engine.cfg["final_backend"], "cuda17")
        self.assertTrue(c.engine.cfg["qwen_final"])
        self.apply(dict(back, asr_profiles=back["asr_profiles"][:1]))
        self.assertFalse(envfile.read())
        self.assertEqual([p["id"] for p in config.load()["asr_profiles"]], ["local"])
        self.http.return_value.open.assert_called_once()

    def test_apply_while_recording_has_no_side_effect(self):
        self.c.state = "recording"
        self.c.handle("settings_request", (self.proc, dict(
            protocol=3, action="save", page="engine", settings=self.c.native_settings._snapshot())))
        self.assertFalse(json.loads(self.proc.stdin.write.call_args.args[0])["ok"])
        self.assertFalse(paths.config_path().exists())
        self.assertFalse(envfile.env_path().exists())
        self.http.assert_not_called()
