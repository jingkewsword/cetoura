"""GPUI 草稿与主程序之间的协议，凭据隔离及实际应用路径。"""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import numpy as np

from app import cleanup, config, online_asr, paths, settings_actions
from app.main import Controller
from app.settings_bridge import NativeSettings, prepare, snapshot
from app.archive import Archive


class SettingsBridgeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        for f in ("tokens.txt", "model.int8.onnx"):
            (self.folder / f).touch()
        for attr in ("base_dir", "models_dir"):
            self.enterContext(patch.object(paths, attr, return_value=self.folder))
        self.cfg = dict(config.DEFAULTS, llm_provider="local", llm_local_model="demo",
                        llm_qwen_ref="private", model_dir=str(self.folder), asr_active="local",
                        asr_profiles=[dict(online_asr.LOCAL, clean_pauses=True),
                                      dict(id="test", kind="openai", name="兼容", model="test",
                                           url="http://127.0.0.1:8000/v1")])
        self.devices = [("系统默认", None), ("麦克风", 4)]
        self.data = snapshot(self.cfg, "就绪", self.devices)
        c = self.c = Mock(cfg=self.cfg, state="idle", capturing_key=False,
                          lexicon_path=self.folder/"dict.txt", archive=Archive(self.folder, self.cfg))
        c.engine.final_status = "就绪"
        self.bridge = NativeSettings(c)
        self.bridge.devices = self.devices
        self.proc = self.bridge.process = Mock()
        self.proc.poll.return_value = None

    def submit(self, action="apply", data=None, protocol=3):
        request = dict(protocol=protocol, page="engine", action=action, settings=data or self.data)
        self.bridge.handle("settings_request", self.proc, request)
        return json.loads(self.proc.stdin.write.call_args.args[0])

    def test_delivery_mode_round_trip_and_legacy_settings(self):
        self.assertEqual(self.data["delivery_mode"], "smart")
        for mode in ("smart", "keyboard", "paste", "smart_paste"):
            cfg, _ = prepare(self.cfg, dict(self.data, delivery_mode=mode, paste=False), self.devices)
            self.assertEqual(snapshot(cfg, "就绪")["delivery_mode"], mode)
            self.assertFalse(cfg["paste"])
            old = dict(self.data)
            old.pop("delivery_mode")
            self.assertEqual(prepare(cfg, old, self.devices)[0]["delivery_mode"], mode)
        with self.assertRaises(ValueError):
            prepare(self.cfg, dict(self.data, delivery_mode="unknown"), self.devices)

    def test_copy_on_failure_old_config_and_roundtrip(self):
        with patch.object(paths, "config_path", return_value=self.folder / "config.json"):
            self.assertTrue(config.load()["copy_on_failure"])
            changed, _ = prepare(self.cfg, dict(self.data, copy_on_failure=False), self.devices)
            config.save(changed)
            saved = config.load()
            draft = snapshot(saved, "就绪", self.devices)
            self.assertFalse(draft.pop("copy_on_failure"))
            self.assertFalse(prepare(saved, draft, self.devices)[0]["copy_on_failure"])

    def test_login_and_preload_apply_are_independent(self):
        from app import login_start
        exe = self.folder / "cetoura-0.0.7-123abcd.exe"
        exe.touch()
        folder = self.folder / "Startup"
        folder.mkdir()
        real = login_start.state
        change = login_start.change
        with patch.object(login_start, "state", side_effect=lambda *args: real(exe, folder)), \
                patch.object(login_start,"change", side_effect=lambda before, value: change(before,value,exe,folder)):
            self.assertFalse(self.bridge._snapshot()["login_start"])
            self.assertTrue(self.data["preload_local"])
            values = dict(self.data, login_start=True, preload_local=False)
            cfg, _ = prepare(self.cfg, values, self.devices)
            self.assertNotIn("login_start", cfg)
            self.assertFalse(cfg["preload_local"])
            self.assertFalse((folder / "Cetoura.lnk").exists())
            self.bridge._apply(values)
            self.assertTrue(real(exe,folder)[2])
            self.assertTrue(self.bridge._snapshot()["login_start"])
            self.bridge._apply(dict(values, login_start=False))
            self.assertFalse((folder / "Cetoura.lnk").exists())

    def test_draft_isolated_per_profile(self):
        self.assertNotIn("private", str(self.data))
        self.assertEqual(self.data["cleanup"], "local")
        changed, _ = prepare(self.cfg, dict(self.data, backend="cuda17", repeats=True, pauses=False,
                                             llm_endpoint="untrusted", device=1), self.devices)
        self.assertNotIn("llm_endpoint", changed)
        self.assertEqual(changed["device"], 4)
        self.assertEqual(changed["final_backend"], "cuda17")
        self.assertTrue(changed["qwen_final"])
        p = online_asr.active(changed)
        self.assertTrue(p["clean_repeats"])
        self.assertFalse(p["clean_pauses"])
        self.assertTrue(online_asr.active(self.cfg)["clean_pauses"])
        self.assertEqual(changed["asr_profiles"][1]["url"], self.cfg["asr_profiles"][1]["url"])
        self.assertEqual(cleanup.local_edit("我觉得，嗯，能不能，能不能试试？", p), "我觉得，嗯，能不能试试？")

    def test_cuda_standby_persists_and_can_be_disabled_on_cpu(self):
        self.assertIs(self.data["cuda_standby"], False)
        with patch.object(paths, "config_path", return_value=self.folder / "config.json"):
            values = dict(self.data, backend="cuda06", cuda_standby=True)
            changed, _ = prepare(self.cfg, values, self.devices)
            config.save(changed)
            saved = config.load()
            draft = snapshot(saved, "就绪", self.devices)
            self.assertIs(draft["cuda_standby"], True)
            legacy = dict(draft, backend="cpu")
            del legacy["cuda_standby"]
            changed, _ = prepare(saved, legacy, self.devices)
            self.assertIs(changed["cuda_standby"], True)
            draft = snapshot(changed, "就绪", self.devices)
            changed, _ = prepare(changed, dict(draft, cuda_standby=False), self.devices)
            config.save(changed)
            self.assertIs(config.load()["cuda_standby"], False)
            config.save(dict(changed, cuda_standby="false"))
            self.assertIs(config.load()["cuda_standby"], False)

    def test_no_silent_api_or_invalid_draft(self):
        for bad in (dict(paste="false"), dict(cleanup="local", pauses=False, repeats=False),
                    dict(backend="unknown"), dict(cuda_standby="false"),
                    dict(cleanup="other"), dict(num_threads=0),
                    dict(device=-1), dict(max_seconds=601), dict(language=""), dict(debug_keep=False)):
            with self.assertRaises(ValueError):
                prepare(self.cfg, dict(self.data, **bad), self.devices)
        self.assertFalse(self.submit(data=dict(self.data, cleanup="api", provider="auto"))["ok"])
        self.assertFalse(self.submit(protocol=2)["ok"])
        self.assertFalse(self.submit("advanced")["ok"])
        self.c.apply_settings.assert_not_called()
        result = self.submit(data=dict(self.data, cleanup="api"))
        self.assertTrue(result["ok"], result)
        self.c.apply_settings.assert_called_once()
        self.assertNotIn("private", str(result))

    def test_switch_to_cloud_without_any_local_model(self):
        profile = dict(self.data["asr_profiles"][0], id="new-1", kind="qwen", name="千问",
                       region="北京", workspace="ws-example", key="test-secret")
        values = dict(self.data, asr_profiles=[*self.data["asr_profiles"], profile],
                      asr_active="new-1", model_dir=str(self.folder/"missing"), cleanup="off")
        with patch.object(online_asr, "transcribe") as send:
            reply = self.submit("save", values)
            send.assert_not_called()
        self.assertTrue(reply["ok"], reply)
        self.assertNotIn("test-secret", str(reply))
        cfg = self.c.apply_settings.call_args.args[0]
        self.assertNotIn("test-secret", str(cfg))
        self.assertTrue(online_asr.remote(cfg))
        self.assertIn("test-secret", self.c.apply_settings.call_args.kwargs["asr_keys"].values())

    def test_commands_never_save_or_clear_unrelated_files(self):
        arc = self.c.archive
        arc.base_dir.mkdir()
        keep = arc.base_dir/"notes.json"
        keep.write_text("{}", encoding="utf-8")
        recording = arc.base_dir/"20260101-112233_123.wav"
        recording.touch()
        with patch.object(paths, "user_dir", return_value=self.folder):
            prompt = self.submit("clear_records")
        self.assertIn("question", prompt)
        self.assertIn(str(arc.base_dir), prompt["message"])
        self.assertIn("其他版本", prompt["message"])
        with patch("app.settings_actions.os.startfile") as start:
            self.assertTrue(self.submit("open_archive", dict(archive_path="ignored"))["ok"])
            start.assert_called_once_with(str(arc.base_dir))
        self.assertIn("question", self.submit("clear_records"))
        self.assertFalse(self.submit("dismiss")["ok"])
        self.assertTrue(recording.exists())
        self.assertIn("question", self.submit("clear_records"))
        self.assertTrue(self.submit("accept")["ok"])
        self.assertFalse(recording.exists())
        self.assertTrue(keep.exists())
        self.assertIn("status", self.submit("refresh_status")["patch"])
        self.assertIn("prompt_preview", self.submit("preview_prompt")["patch"])
        self.c.apply_settings.assert_not_called()

    def test_settings_still_open_if_audio_devices_are_unavailable(self):
        import sounddevice
        with patch.object(sounddevice, "query_devices", side_effect=sounddevice.PortAudioError("offline")):
            self.assertEqual(settings_actions.microphones(), [("系统默认", None)])

    def test_test_connection_requires_confirmation(self):
        values = dict(self.data, asr_active="test")
        with patch.object(online_asr, "transcribe") as send:
            self.assertFalse(self.submit("test_asr", values)["ok"])
            send.assert_not_called()
        self.c.apply_settings.assert_not_called()

    def test_capture_released_after_settings_closed(self):
        self.bridge.process = None
        self.c.capturing_key = True
        self.bridge.handle("settings_done", self.proc, ("record_hotkey", {"ok": True}))
        self.assertFalse(self.c.capturing_key)
        self.proc.stdin.write.assert_not_called()

    def test_final_keeps_original(self):
        c = Controller.__new__(Controller)
        c.state, c.session = "decoding", 1
        c.post, c.engine, c.lexicon = Mock(), Mock(), None
        c.cfg, _ = prepare(self.cfg, dict(self.data, repeats=True, trim_period=True), self.devices)
        raw = "我希望。至少，明天也也不需要再改了。"
        c.engine.decode.return_value = raw
        with patch("app.main.PostEditor") as service:
            c._decode_worker(np.ones(16000), None, 1)
            service.assert_not_called()
        c.post.assert_called_once_with("final", (1, (raw, "我希望至少明天也不需要再改了")))

    def test_format_independent(self):
        for sample in ("收到？", "是吧！", "比如 0.6B", "v1.2.", "「去吧。」", "等等。。", "好……", "啊，是么？"):
            self.assertEqual(cleanup.trim_ending(sample), sample)
        for tone in "哦哈啊嘛呢呀呗吧":
            self.assertEqual(cleanup.trim_ending(f"先听。再试{tone}。"), f"先听。再试{tone}")

    def test_guarded_service(self):
        check = cleanup.checked_edit
        for sample, bad in (("嗯，我知道了。", "我知道了。"), ("啊？你再说一次。", "你再说一次。"),
                            ("明天不能去吧。", "明天能去吧。"), ("等一下，等一下。", "等一下。"),
                            ("用 Rust 1.87 吧。", "用 Rust 1.78 吧。"), ("他问“来，嗯，吗”", "他问“来吗”"),
                            ("可以了。我们走吧。", "可以了我们走吧。"), ("行啊，我知道。", "行我知道。"),
                            ("好，啊，是么？", "好是么？"), ("好哦。明天见哈。", "好哦明天见哈。")):
            self.assertEqual(check(sample, bad), sample)
        for sample, good in (("我们，呃，先试一下。", "我们先试一下。"),
                             ("我希望。明天出发。", "我希望明天出发。"),
                             ("能不能，能不能再试试？", "能不能再试试？")):
            self.assertEqual(check(sample, good), good)
