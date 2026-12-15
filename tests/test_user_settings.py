"""模拟多个解压目录，所有设置、凭据、词库和模型均在临时目录中。"""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from app import config, envfile, paths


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
        self.assertFalse(cfg["debug_capture"] or cfg["llm_enabled"])
        self.assertNotIn("llm_endpoint", cfg)
        cfg.update(debug_capture=True, log_transcript=True, debug_keep=37, hotkey="f6")
        config.save(cfg)
        self.assertEqual(Path(cfg["model_dir"]), self.first / "models")
        envfile.upsert({"TEST_CETOURA": "dummy-secret"})
        os.environ.pop("TEST_CETOURA")
        self.assertNotIn("dummy-secret", paths.config_path().read_text(encoding="utf-8"))
        self.assertFalse((self.first / ".env").exists())
        self.assertFalse((self.first / "config.json").exists())

        second = self.start("v2")
        (second / "defaults.json").write_text('{"hotkey":"right alt","final_backend":"cpu"}')
        (second / "config.json").write_text('{"hotkey":"f8","debug_capture":false}')
        (second / ".env").write_text("TEST_CETOURA=other")
        loaded = config.load()
        self.assertTrue(loaded["debug_capture"] and loaded["log_transcript"])
        self.assertEqual(loaded["debug_keep"], 37)
        self.assertEqual(loaded["hotkey"], "f6")
        self.assertEqual(loaded["final_backend"], "cuda06")
        self.assertEqual(envfile.read(), {"TEST_CETOURA": "dummy-secret"})
        self.assertEqual(Path(loaded["model_dir"]), second / "models")
        self.assertEqual(Path(loaded["vad_model"]), second / "models" / "silero_vad.onnx")
        self.assertEqual(paths.base_dir(), second)
        self.assertEqual(paths.log_path(), second / "logs" / "app.log")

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
        self.assertTrue(config.load()["debug_capture"])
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
