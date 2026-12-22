"""模拟多个解压目录，所有设置、凭据、词库和模型均在临时目录中。"""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import numpy as np

from app import __version__, config, envfile, paths
from app.main import Controller


class UserSettingsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.user = self.root / "Roaming" / "jksword" / "cetoura"
        self.enterContext(patch.dict(os.environ, APPDATA=str(self.root / "Roaming"),
                                     USERPROFILE=str(self.root)))
        self.enterContext(patch.object(sys, "frozen", True, create=True))
        self.enterContext(patch.object(sys, "executable"))
        self.addCleanup(paths.base_dir.cache_clear)
        self.addCleanup(paths._settings_dir.cache_clear)
        self.first = self.start("v1")

    def start(self, name):
        program = self.root / name
        models = program / "models"
        models.mkdir(parents=True, exist_ok=True)
        for filename in config.MODEL_ASSETS:
            (models / filename).touch()
        sys.executable = str(program / "cetoura.exe")
        paths.base_dir.cache_clear()
        paths._settings_dir.cache_clear()
        return program

    def controller(self):
        # 走真实配置、归档、设置桥和定稿流程，不打开麦克风、浮窗或在线服务。
        with patch.object(Controller, "_make_overlay", return_value=Mock()), \
                patch("app.main.AsrEngine") as engine, patch("app.main.audio.Recorder"):
            engine.return_value.final_status = "就绪"
            engine.return_value.decode.return_value = "模拟听写。"
            c = Controller()
        c.native_settings.devices = [("系统默认", None)]
        return c

    def test_timing_settings_survive_restart_without_recordings_or_transcripts(self):
        for legacy in ({}, {"log_timing": "true"}):
            config.save(legacy)
            c = self.controller()
            self.assertFalse(c.native_settings._snapshot()["log_timing"])
        for enabled in (True, False):
            c.register_hotkeys = c.reload_model = Mock()
            values = c.native_settings._snapshot()
            c.native_settings._apply(dict(values, log_timing=enabled))
            self.assertEqual(c.timings.period is not None, enabled)
            c = self.controller()
            self.assertEqual(c.timings.period is not None, enabled)
            self.assertEqual(c.cfg["log_timing"], enabled)
            self.assertFalse(c.cfg["save_audio"] or c.cfg["save_transcript"])
            self.assertFalse((self.first / "logs/timing.jsonl").exists())

    def test_legacy_flags_do_not_expand_consent_or_log_text(self):
        # A v1 file containing only deprecated fields still participates in in-place migration.
        old = self.first / "config.json"
        old.write_text('{"debug_capture":true}')
        self.assertTrue(config.load()["save_audio"])
        self.assertTrue(config.load()["save_transcript"])
        old.write_text('{"log_transcript":true}')
        c = self.controller()
        self.assertFalse(c.cfg["save_audio"] or c.cfg["save_transcript"])
        c.cfg["log_transcript"] = True
        with self.assertLogs(level="INFO") as logs:
            c._log_result("已发送文字", "不得出现在运行日志")
        self.assertNotIn("不得出现", str(logs.output))
        for flags, expected in [
            (dict(debug_capture="false", log_transcript=1), (False, False)),
            (dict(debug_capture=True, save_audio=False), (False, True)),
            (dict(save_audio=1, save_transcript="true"), (False, False)),
        ]:
            config.save(flags)
            cfg = config.load()
            self.assertEqual((cfg["save_audio"], cfg["save_transcript"]), expected)

    def test_independent_content_after_apply_and_restart(self):
        for audio, text in ((True, False), (False, True), (True, True), (False, False)):
            c = self.controller()
            c.register_hotkeys = c.reload_model = Mock()
            values = c.native_settings._snapshot()
            c.native_settings._apply(dict(values, save_audio=audio, save_transcript=text))
            c = self.controller()
            self.assertEqual((c.cfg["save_audio"], c.cfg["save_transcript"]), (audio, text))
            self.assertNotIn("debug_capture", c.cfg)
            self.assertNotIn("log_transcript", c.cfg)
            before = c.archive.managed_files()
            c.state = "decoding"
            c._decode_worker(np.ones(1600, dtype=np.float32), None, c.session)
            added = c.archive.managed_files().keys() - before.keys()
            self.assertEqual(sorted(p.suffix for p in added), [".json"] * text + [".wav"] * audio)
            self.assertTrue(all(p.exists() for p in before))

    def test_failed_apply_restores_credentials_and_keeps_the_active_profile(self):
        c = self.controller()
        values = dict(c.native_settings._snapshot(), provider="deepseek", llm_key="synthetic-key")
        for original in (None, b"OTHER=keep\r\nCETOURA_DEEPSEEK_API_KEY=old\r\n"):
            if original is not None:
                envfile.env_path().write_bytes(original)
            with patch.object(config, "save", side_effect=PermissionError), self.assertRaises(PermissionError):
                c.native_settings._apply(values)
            self.assertFalse(c.cfg.get("llm_provider"))
            if original is None:
                self.assertFalse(envfile.env_path().exists())
            else:
                self.assertEqual(envfile.env_path().read_bytes(), original)

    def test_failed_apply_does_not_rollback_over_external_change(self):
        with self.assertRaisesRegex(ValueError, "未能还原"):
            with envfile.staged_keys({"DEEPSEEK_API_KEY": "test"}):
                envfile.env_path().write_bytes(b"OTHER=external")
                raise PermissionError
        self.assertEqual(envfile.env_path().read_bytes(), b"OTHER=external")

    def test_reset_and_clean_commands_are_independent_and_confirmed(self):
        key_ref = "CETOURA_ASR_" + "A" * 32
        config.save(dict(hotkey="f9", save_audio=True, save_transcript=True, log_timing=True,
                         dict_location="user", asr_active="online",
                         asr_profiles=[dict(id="online", name="测试", kind="qwen", key_ref=key_ref)]))
        envfile.upsert({key_ref: "synthetic-key"})
        c = self.controller()
        c.reload_model = c.register_hotkeys = Mock()
        c.lexicon_path.write_bytes(b"Keep")
        c.archive.save(np.ones(100), "保留")
        c.last_dictation = "上一段"
        log = paths.log_path()
        log.write_bytes(b"legacy")
        files = [c.lexicon_path, envfile.env_path(), log, *c.archive.managed_files()]
        before = {p: p.read_bytes() for p in files}
        bridge = c.native_settings
        proc = bridge.process = Mock()
        proc.poll.return_value = None

        def send(action):
            c.handle("settings_request", (proc, dict(protocol=3, action=action, settings={})))
            result = json.loads(proc.stdin.write.call_args.args[0])
            self.assertNotIn("synthetic-key", str(result))
            return result

        for action in ("clear_records", "clear_keys", "reset_settings"):
            self.assertIn("question", send(action))
            self.assertFalse(send("dismiss")["ok"])
            self.assertFalse(send("accept")["ok"])
        self.assertEqual(c.cfg["hotkey"], "f9")
        self.assertIn(str(paths.config_path()), send("reset_settings")["message"])
        config.save(dict(hotkey="f10"))
        self.assertFalse(send("accept")["ok"])
        self.assertEqual(config.load()["hotkey"], "f10")
        self.assertIn("question", send("reset_settings"))
        c.state = "recording"
        self.assertFalse(send("accept")["ok"])
        c.state = "idle"
        self.assertIn("question", send("reset_settings"))
        with patch.object(paths, "prepare_dict", side_effect=AssertionError("must not touch dictionary")):
            result = send("accept")
        self.assertEqual(result["settings"]["asr_active"], "local")
        self.assertEqual(config.load()["hotkey"], config.DEFAULTS["hotkey"])
        self.assertEqual(config.load()["dict_location"], "user")
        self.assertFalse(c.cfg["save_audio"] or c.cfg["save_transcript"] or c.cfg["log_timing"])
        self.assertEqual(before, {p: p.read_bytes() for p in files})
        self.assertIn("question", send("clear_keys"))
        self.assertTrue(send("accept")["ok"])
        self.assertNotIn(key_ref, envfile.read())
        self.assertEqual(c.archive.stats()[0], 1)
        self.assertIn("question", send("clear_records"))
        self.assertTrue(send("accept")["ok"])
        self.assertFalse(c.last_dictation)
        self.assertEqual(log.read_bytes(), b"")
        self.assertEqual(c.archive.stats()[0], 0)
        self.assertEqual(c.lexicon_path.read_bytes(), b"Keep")

    def test_shared_archive_survives_new_program_and_capture_toggle(self):
        sys.executable = str(self.first / "cetoura-0.0.3-abcdef1.exe")
        config.save(dict(debug_capture=True, debug_keep=17, trim_period=True,
                         dict_location="portable", dict_location_explicit=True, overlay_enabled=False,
                         mode="hold", hotkey="f7", llm_task="light", language="yue"))
        first = self.controller()
        folder = self.user / "debug-sessions"
        self.assertEqual(first.archive.base_dir, folder)
        self.assertFalse(folder.exists())
        first.state = "decoding"
        first._decode_worker(np.ones(1600, dtype=np.float32), None, first.session)
        self.assertEqual(first.archive.stats()[0], 1)
        self.assertFalse((self.first / "debug-sessions").exists())
        second = self.start("v2")
        (second / "config.json").write_text('{"debug_capture":false,"debug_keep":10,"mode":"toggle"}')
        (second / "defaults.json").write_text('{"hotkey":"f9"}')
        current = self.controller()
        snapshot = current.native_settings._snapshot()
        self.assertEqual(snapshot["archive_path"], str(folder))
        self.assertTrue(snapshot["archive_shared"] and snapshot["save_audio"])
        self.assertIn("1 条", snapshot["archive_status"])
        for field in ("mode", "debug_keep", "hotkey", "llm_task", "overlay_enabled", "language",
                      "trim_period", "dict_location"):
            self.assertEqual(snapshot[field], first.cfg[field])
        self.assertEqual(current.lexicon_path, second / "dict.txt")
        current.register_hotkeys = Mock()
        current.reload_model = Mock()
        current.native_settings._apply(dict(snapshot, save_audio=False, save_transcript=False))
        third = self.controller()
        self.assertFalse(third.cfg["save_audio"])
        third.state = "decoding"
        third._decode_worker(np.ones(1600, dtype=np.float32), None, third.session)
        self.assertEqual(third.archive.stats()[0], 1)
        manifest = third.archive.export_manifest()
        self.assertEqual(manifest, folder / "manifest.jsonl")
        item = json.loads(manifest.read_text(encoding="utf-8"))
        self.assertEqual((item["version"], item["build"]), (__version__, "abcdef1"))
        self.assertTrue((folder / (item["record_id"] + ".wav")).is_file())
        self.assertEqual((item["meta"]["raw"], item["text"]), ("模拟听写。", "模拟听写"))
        self.assertEqual(item["meta"]["asr_kind"], "local")
        self.assertFalse(item["meta"]["local_retry"])

    def test_portable_archive_cannot_rotate_or_purge_personal_history(self):
        config.save(dict(debug_capture=True, debug_keep=10))
        shared = self.controller().archive
        shared.save(np.ones(50), "个人记录")
        portable = self.start("standalone")
        (portable / "portable.flag").touch()
        config.save(dict(dict_location="user", debug_capture=True, debug_keep=10))
        c = self.controller()
        self.assertFalse(c.native_settings._snapshot()["archive_shared"])
        self.assertEqual(c.archive.base_dir, portable / "debug-sessions")
        self.assertEqual(c.archive.stats()[0], 0)
        c.archive.save(np.ones(50), "便携记录")
        self.assertEqual(c.archive.purge(), 2)
        self.assertEqual(shared.stats()[0], 1)
        self.assertFalse(c.archive.stats()[0])

    def test_shared_retention_counts_prior_versions_and_reads_legacy_json(self):
        config.save(dict(debug_capture=True, debug_keep=10))
        folder = self.controller().archive.base_dir
        folder.mkdir()
        for i in range(10):
            name = f"20250101-110000_{i:03d}"
            (folder / (name + ".wav")).touch()
            (folder / (name + ".json")).write_text(json.dumps({"text": f"old-{i}"}))
        self.start("new")
        archive = self.controller().archive
        archive.save(np.ones(50), "new")
        self.assertEqual(archive.stats()[0], 10)
        self.assertFalse(list(folder.glob("20250101-110000_000.*")))
        rows = archive.export_manifest().read_text(encoding="utf-8").splitlines()
        self.assertEqual([json.loads(row)["text"] for row in rows],
                         [f"old-{i}" for i in range(1, 10)] + ["new"])

    def test_trial_then_upgrade_uses_shared_settings_and_current_models(self):
        (self.first / "defaults.json").write_text(json.dumps(dict(
            hotkey="right alt", qwen_final=True, final_backend="cuda06", num_threads=4,
            stream_preview=True, debug_capture=True, llm_enabled=True, llm_endpoint="ignored")))
        cfg = config.load()
        config.save_default_if_missing()
        self.assertEqual(paths.config_path(), self.user / "config.json")
        self.assertEqual(envfile.env_path(), self.user / ".env")
        self.assertTrue(paths.config_path().is_file())
        self.assertEqual(cfg["final_backend"], "cuda06")
        self.assertTrue(cfg["qwen_final"] and cfg["stream_preview"])
        self.assertEqual(cfg["hotkey"], "right alt")
        self.assertFalse(cfg["save_audio"] or cfg["llm_enabled"])
        self.assertNotIn("llm_endpoint", cfg)
        cfg.update(save_audio=True, save_transcript=True, debug_keep=37, hotkey="f6")
        config.save(cfg)
        self.assertEqual(Path(cfg["model_dir"]), self.first / "models")
        envfile.upsert({"TEST_CETOURA": "dummy-secret"})
        self.assertNotIn("TEST_CETOURA", os.environ)
        self.assertNotIn("dummy-secret", paths.config_path().read_text(encoding="utf-8"))
        self.assertFalse((self.first / ".env").exists())
        self.assertFalse((self.first / "config.json").exists())

        second = self.start("v2")
        (second / "defaults.json").write_text('{"hotkey":"right alt","final_backend":"cpu"}')
        (second / "config.json").write_text('{"hotkey":"f8","debug_capture":false}')
        (second / ".env").write_text("TEST_CETOURA=other")
        loaded = config.load()
        self.assertTrue(loaded["save_audio"] and loaded["save_transcript"])
        self.assertEqual(loaded["debug_keep"], 37)
        self.assertEqual(loaded["hotkey"], "f6")
        self.assertEqual(loaded["final_backend"], "cuda06")
        self.assertEqual(envfile.read(), {"TEST_CETOURA": "dummy-secret"})
        self.assertEqual(Path(loaded["model_dir"]), second / "models")
        self.assertEqual(Path(loaded["vad_model"]), second / "models" / "silero_vad.onnx")
        self.assertEqual(paths.base_dir(), second)
        self.assertEqual(paths.log_path(), self.user / "logs" / "app.log")

    def test_in_place_upgrade_copies_legacy_pair_once_without_moving_dictionary(self):
        old = dict(debug_capture=True, dict_location="portable", hotkey="f9",
                   model_dir=str(self.first / "models"),
                   vad_model=str(self.first / "models" / "silero_vad.onnx"))
        data = json.dumps(old).encode("utf-8-sig")
        (self.first / "config.json").write_bytes(data)
        (self.first / "defaults.json").write_text('{"hotkey":"right alt"}')
        key = b"# comment\r\nTEST_CETOURA=private\r\n"
        (self.first / ".env").write_bytes(key)
        (self.first / "dict.txt").write_bytes(b"Cetoura")
        self.assertEqual(config.load()["hotkey"], "f9")
        self.assertFalse(paths.config_path().exists())
        self.assertEqual(config.load(initialize=True)["hotkey"], "f9")
        self.assertEqual(envfile.env_path().read_bytes(), key)
        self.assertFalse(paths.dict_path("user").exists())
        self.assertEqual(paths.dict_path("portable").read_bytes(), b"Cetoura")
        envfile.env_path().unlink()
        self.assertTrue(config.load()["save_audio"])
        self.assertFalse(envfile.env_path().exists())
        self.assertEqual((self.first / "config.json").read_bytes(), data)
        self.assertEqual((self.first / ".env").read_bytes(), key)
        second = self.start("v2")
        self.assertEqual(Path(config.load()["model_dir"]), second / "models")

    def test_failed_credential_copy_allows_retry(self):
        (self.first / "config.json").write_text('{"hotkey":"f9"}')
        (self.first / ".env").write_text("TEST_CETOURA=test")
        original = Path.open
        target = envfile.env_path()

        def fail_copy(path, *args, **kwargs):
            if path == target:
                raise PermissionError
            return original(path, *args, **kwargs)

        with patch.object(Path, "open", fail_copy), self.assertRaises(PermissionError):
            config.load(initialize=True)
        self.assertFalse(paths.config_path().exists())
        self.assertFalse(target.exists())
        self.assertEqual(config.load(initialize=True)["hotkey"], "f9")
        self.assertEqual(envfile.read(), {"TEST_CETOURA": "test"})

    def test_credential_alone_cannot_be_combined_with_another_packages_settings(self):
        (self.first / ".env").write_text("TEST_CETOURA=other")
        config.load()
        self.assertFalse(envfile.env_path().exists())
        envfile.upsert({"TEST_CETOURA": "mine"})
        (self.first / "config.json").write_text('{"llm_enabled":true,"llm_endpoint":"other"}')
        self.assertFalse(config.load()["llm_enabled"])
        self.assertEqual(envfile.read(), {"TEST_CETOURA": "mine"})

    def test_portable_flag_and_source_checkout_are_isolated(self):
        config.save(dict(hotkey="f8"))
        envfile.upsert({"TEST_CETOURA": "mine"})
        portable = self.start("portable")
        (portable / "portable.flag").touch()
        self.assertEqual(paths.config_path(), portable / "config.json")
        self.assertEqual(envfile.read(), {})
        (portable / "portable.flag").unlink()
        config.save(dict(hotkey="f10"))
        envfile.upsert({"TEST_CETOURA": "portable"})
        self.assertEqual(envfile.env_path(), portable / ".env")
        source = self.root / "source"
        with patch.object(sys, "frozen", False), patch.object(paths, "base_dir", return_value=source):
            self.assertEqual(paths.config_path(), source / "config.json")
            self.assertEqual(envfile.env_path(), source / ".env")
            config.save(dict(hotkey="f11"))
        self.start("portable")
        self.assertEqual(config.load()["hotkey"], "f8")
        self.assertEqual(envfile.read(), {"TEST_CETOURA": "mine"})

    def test_personal_dictionary_precedes_legacy_default_but_respects_manual_switch(self):
        portable = self.first / "dict.txt"
        personal = self.user / "dict.txt"
        portable.write_bytes(b"Portable")
        config.save(dict(hotkey="f8", dict_location="portable"))
        self.assertEqual(config.load()["dict_location"], "portable")
        personal.write_bytes(b"Personal")
        self.assertEqual(config.load()["dict_location"], "user")
        config.save(dict(dict_location="portable", dict_location_explicit=True))
        self.start("v1")
        self.assertEqual(config.load()["dict_location"], "portable")
        self.assertEqual((personal.read_bytes(), portable.read_bytes()), (b"Personal", b"Portable"))

    def test_legacy_settings_fallback_does_not_override_existing_user_dictionary(self):
        self.user.mkdir(parents=True)
        (self.user / "dict.txt").touch()
        (self.first / "config.json").write_text('{"hotkey":"f9","dict_location":"portable"}')
        cfg = config.load(initialize=True)
        self.assertEqual((cfg["hotkey"], cfg["dict_location"]), ("f9", "user"))
        self.assertFalse((self.first / "dict.txt").exists())
        other = self.start("isolated")
        (other / "portable.flag").touch()
        self.assertEqual(config.load()["dict_location"], "portable")

    def test_custom_paths_stay_explicit_and_program_may_be_readonly(self):
        folder = self.root / "custom"
        folder.mkdir()
        vad = folder / "other.onnx"
        vad.touch()
        config.save(dict(model_dir=str(folder), vad_model=str(vad), dict_location="user"))
        second = self.start("v2")
        with patch.object(paths.tempfile, "TemporaryFile", side_effect=PermissionError):
            loaded = config.load()
        self.assertEqual(loaded["dict_location"], "user")
        self.assertEqual(paths.dict_path("portable"), second / "dict.txt")
        self.assertEqual(paths.dict_path("user"), self.user / "dict.txt")
        self.assertEqual(paths.models_dir(), second / "models")
        self.assertEqual(loaded["model_dir"], str(folder))
        self.assertEqual(loaded["vad_model"], str(vad))

    def test_unbundled_versions_reuse_configured_models_without_discovery(self):
        from app import asr, gpu
        with patch.object(paths, "dsh_model_candidates", side_effect=AssertionError("unrelated path")):
            (self.first / "models/model.int8.onnx").unlink()
            cfg = config.load(initialize=True)
            self.assertEqual(Path(cfg["model_dir"]), self.user / "models")
            root = self.root / "shared"
            for name in (*config.MODEL_ASSETS, *("x-asr/" + f for f in asr.STREAM_FILES),
                         "qwen3-asr/conv_frontend.onnx", "qwen3-asr/encoder.int8.onnx",
                         "qwen3-asr/decoder.int8.onnx", "qwen3-asr/tokenizer/vocab.json",
                         "qwen3-asr/tokenizer/merges.txt", "qwen3-asr/tokenizer/tokenizer_config.json",
                         "qwen-17-fp16/config.json", "qwen-fp16/config.json"):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
            config.save(dict(cfg, model_dir=str(root)))
            second = self.start("v2")
            c = config.load()
            self.assertEqual(Path(c["model_dir"]), root)
            self.assertTrue(asr.streaming_ready(c["model_dir"]))
            self.assertTrue(asr.qwen_ready(c["model_dir"]))
            for backend, folder in gpu.FOLDERS.items():
                self.assertEqual(gpu.weights(backend, c["model_dir"]), root / folder)
            self.assertEqual(gpu.component(), second / "cuda")
            other = self.start("portable")
            (other / "portable.flag").touch()
            (other / "models/model.int8.onnx").unlink()
            self.assertEqual(Path(config.load()["model_dir"]), other / "models")

    def test_disconnected_custom_directory_is_not_replaced(self):
        missing = self.root / "disconnected"
        config.save(dict(config.DEFAULTS, model_dir=str(missing)))
        self.assertEqual(Path(config.load()["model_dir"]), missing)
        self.assertFalse(missing.exists())
