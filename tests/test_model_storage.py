"""临时安装、合成文件和模拟网络。通过真实设置事件队列、应用和重启验证。"""
import hashlib
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import numpy as np

from app import asr, config, download, gpu, main, model_storage, online_asr, paths


class ModelStorageTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.program = self.root / "程序"
        self.program.mkdir()
        self.enterContext(patch.dict(os.environ, APPDATA=str(self.root / "roaming"),
                                     USERPROFILE=str(self.root), DSH_HOME=str(self.root / ".dsh"), CETOURA_MODEL_ROOT=""))
        self.enterContext(patch.object(sys, "frozen", True, create=True))
        self.enterContext(patch.object(sys, "executable", str(self.program / "app.exe")))
        self.addCleanup(paths.base_dir.cache_clear)
        self.addCleanup(paths._settings_dir.cache_clear)
        paths.base_dir.cache_clear()
        paths._settings_dir.cache_clear()
        self.data = {name: name.encode() for name in config.MODEL_ASSETS}
        self.enterContext(patch.object(config, "MODEL_ASSETS", {
            name: (len(data), ["https://primary.invalid/" + name, "https://mirror.invalid/" + name])
            for name, data in self.data.items()
        }))
        self.enterContext(patch.object(config, "MODEL_SHA256", {
            name: hashlib.sha256(data).hexdigest() for name, data in self.data.items()
        }))
        self.fetch = self.enterContext(patch("urllib.request.urlopen", side_effect=self.response))
        self.enterContext(patch.object(main.Controller, "_make_overlay", return_value=Mock()))
        self.enterContext(patch.object(main.Controller, "register_hotkeys"))
        self.enterContext(patch.object(main.Controller, "reload_model"))

    def response(self, request, timeout):
        return BytesIO(self.data[request.full_url.rsplit("/", 1)[1]])

    def controller(self):
        self.c = main.Controller()
        self.bridge = self.c.native_settings
        self.bridge.devices = [("默认", None)]
        self.proc = self.bridge.process = Mock()
        self.proc.poll.return_value = None
        self.values = self.bridge._snapshot()

    def request(self, action, *, wait=True):
        self.proc.stdin.reset_mock()
        self.c.handle("settings_request", (self.proc, dict(protocol=3, action=action,
                                                          settings=self.values)))
        if not wait:
            return
        while self.bridge.busy:
            self.c.handle(*self.c.q.get(timeout=3))
        return json.loads(self.proc.stdin.write.call_args.args[0])

    def select(self, key):
        before = paths.config_path().read_bytes()
        self.assertIn("question", self.request("download_models"))
        self.fetch.assert_not_called()
        reply = self.request("accept")
        self.assertEqual(reply.get("question"), "填入草稿", reply)
        self.assertNotIn("patch", reply)
        result = self.request("accept")
        self.assertEqual(result["patch"], {key: str(paths.downloaded_models())})
        self.assertEqual(before, paths.config_path().read_bytes())
        self.assertTrue(self.c.needs_setup)
        return result["patch"][key]

    def test_dsh_legacy_path_is_inert_until_confirmed_and_revocable(self):
        from app import dsh, llm
        folder = dsh.models() / "sensevoice-onnx"
        folder.mkdir(parents=True)
        for name, data in self.data.items():
            (folder / name).write_bytes(data)
        dsh.credentials().write_text("refs:\n  DEEPSEEK_API_KEY: synthetic-only\n")
        config.save(dict(model_dir=str(folder), llm_provider="deepseek", llm_task="format"))
        original = Path.stat
        def guard(path, *a, **kw):
            self.assertFalse(path.is_relative_to(dsh.home()), path)
            return original(path, *a, **kw)
        with patch.object(Path, "stat", guard), patch.object(llm, "read_credentials_refs", side_effect=AssertionError):
            self.controller()
            self.assertTrue(self.c.needs_setup)
            self.assertFalse(self.values["local_available"])
            self.assertIn("question", self.request("dsh_models"))
            self.request("dismiss")
            self.assertFalse(llm.PostEditor(dict(self.c.cfg, llm_enabled=True)).available())
        self.request("dsh_models")
        self.assertTrue(self.request("accept")["settings"]["local_available"])
        self.assertEqual(self.request("dsh_folder")["patch"]["model_dir"], str(folder))
        self.assertFalse(llm.PostEditor(dict(self.c.cfg, llm_enabled=True)).available())
        self.request("dsh_credentials")
        reply = self.request("accept")
        self.assertNotIn("synthetic-only", str(reply))
        self.assertNotIn("synthetic-only", paths.config_path().read_text("utf8"))
        self.assertFalse(paths.config_path().with_name(".env").exists())
        cfg = dict(config.load(), llm_enabled=True)
        self.assertEqual(llm.PostEditor(cfg)._resolve_key(), "synthetic-only")
        with patch.object(llm, "read_credentials_refs", side_effect=AssertionError):
            for changes in (dict(llm_provider="auto"), dict(llm_endpoint="https://example.invalid"),
                            dict(llm_key_ref="ANOTHER"), dict(llm_provider="opencode-go", llm_key_ref="DEEPSEEK_API_KEY")):
                self.assertFalse(llm.PostEditor(dict(cfg, **changes)).available())
            self.request("dsh_credentials")
            self.assertTrue(self.request("accept")["ok"])
            self.assertFalse(llm.PostEditor(dict(config.load(), llm_enabled=True)).available())
        self.request("dsh_models")
        self.assertFalse(self.request("accept")["settings"]["local_available"])
        self.assertTrue(self.c.needs_setup)
        self.assertTrue(dsh.credentials().exists())
        self.assertEqual((folder / "tokens.txt").read_bytes(), self.data["tokens.txt"])

    def test_try_voice_uses_draft_without_archiving_and_releases_on_exit(self):
        from app import try_voice
        self.controller()
        before = paths.config_path().read_bytes()
        row = dict(self.values["asr_profiles"][0], id="new-cloud", kind="qwen", name="在线",
                   key="synthetic-key", workspace="", region="北京")
        self.values["asr_profiles"].append(row)
        self.values.update(asr_active=row["id"], save_audio=True, save_transcript=True)
        self.c.archive.save = Mock()
        self.c.paste = Mock()
        with patch.object(try_voice.audio, "Recorder") as recorder, patch.object(online_asr, "transcribe") as send:
            self.assertTrue(self.request("quick_check")["ok"])
            self.assertIn("question", self.request("try_voice"))
            self.request("dismiss")
            recorder.assert_not_called()
            send.assert_not_called()
            self.request("try_voice")
            started, stopped = threading.Event(), threading.Event()
            recorder.return_value.start.side_effect = started.set
            recorder.return_value.stop.side_effect = stopped.set
            self.request("accept", wait=False)
            self.assertTrue(started.wait(2))
            self.bridge.close()
            self.assertTrue(stopped.wait(2))
            send.assert_not_called()
            recorder.return_value.stop.side_effect = None
            recorder.return_value.stop.return_value = np.ones(16000)
            recorder.rms.return_value = 1
            send.return_value = "一次试说"
            event = Mock()
            event.is_set.return_value = False
            result = try_voice.run(try_voice.plan(self.c.cfg, self.values), None, event, Mock())
            self.assertEqual(result[1]["trial_text"], "一次试说")
            self.assertEqual(send.call_args.args[2], "synthetic-key")
        self.c.archive.save.assert_not_called()
        self.c.paste.assert_not_called()
        self.assertFalse(self.c.last_dictation)
        self.assertEqual(paths.config_path().read_bytes(), before)

    def test_local_trial_uses_only_fast_engine_and_closes(self):
        from app import try_voice
        self.controller()
        self.assertFalse(self.request("quick_check")["ok"])
        root = self.root / "input"
        root.mkdir()
        for name in self.data:
            (root / name).touch()
        self.values.update(model_dir=str(root), backend="cuda17")
        plan = try_voice.plan(self.c.cfg, self.values)
        self.assertIn("缺少", plan[3])
        with patch.object(try_voice.audio, "Recorder") as recorder, patch.object(asr, "AsrEngine") as engine:
            recorder.return_value.stop.return_value = np.ones(16000)
            recorder.rms.return_value = 1
            engine.return_value.decode.return_value = "测试"
            event = Mock()
            event.is_set.return_value = False
            self.assertEqual(try_voice.run(plan, 1, event, Mock())[1]["trial_text"], "测试")
            self.assertFalse(engine.call_args.args[0]["qwen_final"])
            recorder.return_value.stop.assert_called_once()
            engine.return_value.close.assert_called_once()

    def test_shared_model_priority_and_offline_choice(self):
        for folder in (paths.user_dir() / "models", self.program / "models"):
            folder.mkdir(parents=True)
            for name, data in self.data.items():
                (folder / name).write_bytes(data)
        self.assertEqual(paths.models_dir(), paths.user_dir() / "models")
        missing = self.root / "offline"
        config.save(dict(model_dir=str(missing)))
        self.assertEqual(config.load()["model_dir"], str(missing))
        sys.frozen = False
        with patch.object(paths, "base_dir", return_value=paths.user_dir()):
            self.assertEqual(config.load()["model_dir"], str(missing))

    def test_first_install_apply_restart_and_reuse(self):
        self.controller()
        self.assertTrue(self.c.needs_setup)
        self.assertEqual(paths.settings_dir(), paths.user_dir())
        self.values["model_dir"] = self.select("model_dir")
        self.assertFalse(paths.models_dir().exists())
        self.assertTrue(self.request("apply")["ok"])
        self.c.reload_model.assert_called_once()
        saved = json.loads(paths.config_path().read_text(encoding="utf8"))
        self.assertEqual(Path(saved["model_dir"]), paths.downloaded_models())
        self.controller()
        self.assertFalse(self.c.needs_setup)
        self.assertEqual(Path(self.c.engine.cfg["model_dir"]), paths.downloaded_models())
        self.assertEqual(Path(self.c.engine.cfg["vad_model"]), paths.downloaded_models() / "silero_vad.onnx")
        self.fetch.reset_mock()
        self.request("download_models")
        self.assertIn("question", self.request("accept"))
        self.request("dismiss")
        self.fetch.assert_not_called()

    def test_portable_profile_keeps_default_and_survives_move(self):
        (self.program / "portable.flag").touch()
        self.controller()
        self.assertEqual(paths.settings_dir(), self.program)
        row = dict(self.values["asr_profiles"][0], id="new-test", name="本地副本", folder="")
        self.values["asr_profiles"].append(row)
        self.values["asr_active"] = row["id"]
        row["folder"] = self.select("profile_folder")
        self.assertTrue(self.request("apply")["ok"])
        self.assertEqual(Path(self.c.cfg["model_dir"]), self.program / "models")
        other = self.root / "另一份便携目录"
        shutil.copytree(self.program, other)
        sys.executable = str(other / "app.exe")
        paths.base_dir.cache_clear()
        self.controller()
        self.assertEqual(Path(self.c.engine.cfg["model_dir"]), other / paths.DOWNLOAD_FOLDER)
        self.assertEqual(Path(self.c.engine.cfg["vad_model"]), other / paths.DOWNLOAD_FOLDER / "silero_vad.onnx")
        self.assertFalse(paths.user_dir().exists())

    def test_cancel_before_during_and_after_download(self):
        self.controller()
        before = paths.config_path().read_bytes()
        self.request("download_models")
        self.request("dismiss")
        self.fetch.assert_not_called()
        entered, release = threading.Event(), threading.Event()

        def wait(*args, **kwargs):
            entered.set()
            release.wait(3)
            return self.response(*args, **kwargs)

        self.fetch.side_effect = wait
        self.request("download_models")
        self.request("accept", wait=False)
        self.assertTrue(entered.wait(3))
        self.request("cancel_download", wait=False)
        release.set()
        while self.bridge.busy:
            self.c.handle(*self.c.q.get(timeout=3))
        self.assertEqual(self.fetch.call_count, 1)
        self.assertFalse(paths.downloaded_models().exists())
        self.assertIsNone(self.bridge.question)
        self.request("download_models")
        self.assertIn("question", self.request("accept"))
        self.request("dismiss")
        self.assertTrue(paths.downloaded_models().is_dir())
        self.assertEqual(paths.config_path().read_bytes(), before)
        self.assertTrue(self.c.needs_setup)

    def test_bad_same_size_mirror_and_tamper_before_apply(self):
        self.controller()
        before = paths.config_path().read_bytes()
        self.fetch.side_effect = [BytesIO(data) for data in list(self.data.values())[:2]] + [
            BytesIO(b"x" * len(self.data["silero_vad.onnx"])), OSError("offline")]
        self.request("download_models")
        reply = self.request("accept")
        self.assertFalse(reply["ok"])
        self.assertNotIn("patch", reply)
        self.assertFalse(paths.downloaded_models().exists())
        self.assertEqual(list(paths.downloaded_models().parent.iterdir()), [])
        self.fetch.reset_mock()
        self.fetch.side_effect = [BytesIO(b"short")] + [BytesIO(data) for data in self.data.values()]
        self.values["model_dir"] = self.select("model_dir")
        self.assertEqual(self.fetch.call_count, 4)
        target = paths.downloaded_models() / "tokens.txt"
        target.write_bytes(b"0" * target.stat().st_size)
        self.assertFalse(self.request("apply")["ok"])
        with self.assertRaises(ValueError):
            download.ensure_models(self.c.cfg, self.values)
        self.assertEqual(target.read_bytes(), b"0" * len(self.data["tokens.txt"]))
        self.assertEqual(paths.config_path().read_bytes(), before)

    def test_read_only_inputs_and_overlapping_paths(self):
        protected = self.root / "旧模型"
        protected.mkdir()
        file = protected / "model.int8.onnx"
        file.write_bytes(b"original")
        identity = file.stat()
        cfg = dict(model_dir=str(protected))
        dest = paths.downloaded_models()
        for draft in (dict(model_dir=str(dest.parent.parent)),
                      dict(vad_model=str(dest.parent / "silero_vad.onnx")),
                      dict(asr_profiles=[dict(kind="local", folder=str(dest / "nested"))])):
            with self.assertRaisesRegex(ValueError, "重叠"):
                download.ensure_models(cfg, draft)
        self.fetch.assert_not_called()
        self.assertFalse(dest.parent.exists())
        with self.assertRaisesRegex(ValueError, "重叠"):
            model_storage.cache_environment(protected / "cache", [protected])
        download.ensure_models(cfg, {})
        self.assertEqual(file.read_bytes(), b"original")
        self.assertEqual(list(protected.iterdir()), [file])
        self.assertEqual((file.stat().st_ino, file.stat().st_mtime_ns),
                         (identity.st_ino, identity.st_mtime_ns))

    def test_hardlink_in_existing_set(self):
        dest = paths.downloaded_models()
        dest.mkdir(parents=True)
        original = self.root / "protected"
        original.write_bytes(self.data["tokens.txt"])
        for name, data in self.data.items():
            if name == "tokens.txt":
                (dest / name).hardlink_to(original)
            else:
                (dest / name).write_bytes(data)
        with self.assertRaisesRegex(ValueError, "链接"):
            download.ensure_models({}, {})
        self.fetch.assert_not_called()
        self.assertEqual(original.read_bytes(), self.data["tokens.txt"])

    def test_symlink_or_junction_parent(self):
        dest = paths.downloaded_models()
        protected = self.root / "external"
        protected.mkdir()
        dest.parent.parent.mkdir(parents=True)
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(protected), str(dest.parent))
        else:
            dest.parent.symlink_to(protected, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "链接"):
            download.ensure_models({}, {})
        self.fetch.assert_not_called()
        self.assertFalse(list(protected.iterdir()))

    def test_reject_symlink_mode_even_without_windows_symlink_privilege(self):
        with patch.object(Path, "lstat", return_value=Mock(st_mode=stat.S_IFLNK)):
            with self.assertRaisesRegex(ValueError, "链接"):
                model_storage.plain(self.root / "simulated-link")

    def test_file_symlink_does_not_replace_or_reuse_input(self):
        dest = paths.downloaded_models()
        dest.mkdir(parents=True)
        original = self.root / "original"
        original.write_bytes(self.data["tokens.txt"])
        try:
            (dest / "tokens.txt").symlink_to(original)
        except OSError as exc:
            self.skipTest(f"Cannot create symlinks: {exc}")
        for name in ("model.int8.onnx", "silero_vad.onnx"):
            (dest / name).write_bytes(self.data[name])
        with self.assertRaisesRegex(ValueError, "链接"):
            download.ensure_models({}, {})
        self.fetch.assert_not_called()
        self.assertEqual(original.read_bytes(), self.data["tokens.txt"])

    def test_report_and_worker_cache_cannot_target_models(self):
        from experiments.bench_gpu import prepare_work

        model = self.root / "models" / "qwen-fp16"
        model.mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "重叠"):
            prepare_work([model], model.parent / "result.json")
        with patch.object(gpu, "installed", return_value=True), patch("subprocess.Popen") as launch:
            worker = gpu.CudaWorker("cuda06")
            worker.model_dir = str(paths.settings_dir() / "model-cache")
            worker._load()
            launch.assert_not_called()
            self.assertEqual(worker.state, "failed")
            self.assertFalse(Path(worker.model_dir).exists())

    def test_target_created_during_download_is_not_replaced(self):
        dest = paths.downloaded_models()
        marker = dest / "other"

        def changed(*args):
            if not dest.exists():
                dest.mkdir()
                marker.write_bytes(b"concurrent")

        with self.assertRaisesRegex(ValueError, "未覆盖"):
            download.ensure_models({}, {}, changed)
        self.assertEqual(list(dest.iterdir()), [marker])
        self.assertEqual(marker.read_bytes(), b"concurrent")

    def test_existing_vad_and_folder_override_are_distinct(self):
        default = self.root / "default"
        folder = self.root / "profile"
        separate = self.root / "old-vad.onnx"
        separate.touch()
        for base in (default, folder):
            base.mkdir()
            for name in self.data:
                (base / name).touch()
        config.save(dict(model_dir=str(default), vad_model=str(separate),
                         asr_active="other", asr_profiles=[dict(online_asr.LOCAL),
                         dict(id="other", kind="local", name="独立目录", folder=str(folder))]))
        self.controller()
        self.assertEqual(Path(self.c.engine.cfg["vad_model"]), folder / "silero_vad.onnx")
        self.assertTrue(self.request("apply")["ok"])
        self.assertEqual(Path(config.load()["vad_model"]), separate)
        with patch.object(main, "setup_logging"), patch.object(main, "AsrEngine") as engine, \
                patch.object(main, "read_wav", return_value=np.zeros(16000)), patch("sys.stdout", new_callable=StringIO):
            engine.return_value.gpu = None
            engine.return_value.decode.return_value = "模拟"
            main.main(["--wav", "synthetic.wav"])
            self.assertEqual(Path(engine.call_args.args[0]["model_dir"]), folder)

    def test_source_override_and_recognizer_inputs(self):
        self.controller()
        root = self.root / "explicit"
        self.assertEqual(Path(online_asr.local_config(self.c.cfg)["model_dir"]), paths.models_dir())
        cfg = dict(self.c.cfg, asr_active="other", qwen_final=True, final_backend="cuda17",
                   stream_preview=True, asr_profiles=[dict(id="other", name="另一个", kind="local", folder="missing")])
        os.environ["CETOURA_MODEL_ROOT"] = str(root)
        self.assertEqual(online_asr.local_config(cfg)["model_dir"], "missing")
        sys.frozen = False
        self.enterContext(patch.object(paths, "base_dir", return_value=self.program))
        for name in [*self.data, *("x-asr/" + f for f in asr.STREAM_FILES),
                     *("qwen3-asr/" + f for f in ("conv_frontend.onnx", "encoder.int8.onnx",
                        "decoder.int8.onnx", "tokenizer/vocab.json", "tokenizer/merges.txt",
                        "tokenizer/tokenizer_config.json"))]:
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        for folder in gpu.FOLDERS.values():
            (root / folder).mkdir()
        config.save(cfg)
        self.controller()
        effective = self.c.engine.cfg
        self.assertEqual(Path(effective["vad_model"]), root / "silero_vad.onnx")
        self.assertEqual(online_asr.active(self.c.cfg)["folder"], "missing")
        self.assertNotIn("explicit", paths.config_path().read_text(encoding="utf8"))
        with patch.dict(sys.modules, sherpa_onnx=Mock()), patch("app.asr.CudaWorker") as worker:
            sh = sys.modules["sherpa_onnx"]
            self.c.engine.load()
            self.assertEqual(sh.OfflineRecognizer.from_sense_voice.call_args.kwargs["model"],
                             str(root / "model.int8.onnx"))
            self.assertEqual(sh.OfflineRecognizer.from_qwen3_asr.call_args.kwargs["tokenizer"],
                             str(root / "qwen3-asr/tokenizer"))
            self.assertEqual(sh.OnlineRecognizer.from_transducer.call_args.kwargs["tokens"],
                             str(root / "x-asr/tokens.txt"))
            for backend, folder in gpu.FOLDERS.items():
                self.assertEqual(gpu.weights(backend, worker.return_value.model_dir), root / folder)
        with patch.object(main, "setup_logging"), patch("sys.stdout", new_callable=StringIO) as out:
            self.assertEqual(main.main(["--check"]), 0)
            self.assertIn(str(root / "silero_vad.onnx"), out.getvalue())

    def test_remote_failure_retries_default_cpu_not_inactive_profile(self):
        default = self.root / "defaults"
        default.mkdir()
        for name in self.data:
            (default / name).touch()
        config.save(dict(model_dir=str(default), final_backend="cuda17", qwen_final=True,
                         asr_active="cloud", asr_profiles=[
                             dict(id="other", kind="local", folder="missing"),
                             dict(id="cloud", name="模拟", kind="qwen_stream", fallback=True)]))
        self.controller()
        self.c.state = "decoding"
        self.c.post = Mock()
        live = Mock()
        live.finish.side_effect = online_asr.RecognitionError("offline")
        sh = Mock()
        sh.OfflineRecognizer.from_sense_voice.return_value.create_stream.return_value.result.text = "备用"
        with patch.dict(sys.modules, sherpa_onnx=sh), patch("app.asr.CudaWorker") as worker:
            self.c._decode_worker(np.ones(16000, dtype=np.float32), live, 0)
            worker.assert_not_called()
            sh.OfflineRecognizer.from_qwen3_asr.assert_not_called()
            self.assertEqual(sh.OfflineRecognizer.from_sense_voice.call_args.kwargs["model"],
                             str(default / "model.int8.onnx"))
        self.c.post.assert_called_with("final", (0, ("备用", "备用")))
        self.assertEqual(config.load()["final_backend"], "cuda17")
