"""Offline checks for the trial package and report. No drivers or weights."""
from contextlib import redirect_stdout
import hashlib
from io import StringIO
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from app import rocm_check
from tools import stage_cuda

# pack_trial also runs directly from the tools directory.
with patch.dict(sys.modules, stage_cuda=stage_cuda):
    from tools import pack_trial


class TrialChecks(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()

    def populate(self, names):
        for name in names:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()

    def test_core_rejects_private_files_and_excludes_neighboring_data(self):
        self.populate(["_internal/base_library.zip", ".env", "config.json", "rocm/runtime/python.exe"])
        files = pack_trial.core_files(self.root)
        self.populate(files)
        names = {name for _, name in pack_trial.entries(self.root, "core")}
        self.assertIn("rocm/probe.wav", names)
        self.assertTrue(names.isdisjoint({".env", "config.json", "rocm/runtime/python.exe"}))
        self.populate(["_internal/.env"])
        with self.assertRaises(ValueError):
            list(pack_trial.entries(self.root, "core"))

    def test_cpu_check_only_does_not_write_zip(self):
        self.populate(pack_trial.CPU)
        output = self.root / "result.zip"
        with patch.object(sys, "argv", ["pack_trial", "cpu", str(self.root), str(output), "--check"]):
            with redirect_stdout(StringIO()):
                pack_trial.main()
        self.assertFalse(output.exists())
        self.assertFalse(output.with_suffix(".zip.partial").exists())

    def test_gpu_manifest_and_corrupt_shard(self):
        for part in ("qwen-fp16", "qwen-17-fp16"):
            with self.subTest(part=part):
                shards = dict.fromkeys(stage_cuda.MODELS[part], hashlib.sha256(b"").hexdigest())
                with patch.dict(stage_cuda.MODELS, {part: shards}):
                    files = stage_cuda.model_files(part)
                    self.populate([f"{part}/{file}" for file in files])
                    names = [name for _, name in pack_trial.entries(self.root, part)]
                    self.assertEqual(names, [f"models/{part}/{file}" for file in files])
                    self.assertEqual("model.safetensors.index.json" in files, part == "qwen-17-fp16")
                    (self.root / part / next(iter(shards))).write_bytes(b"bad")
                    with self.assertRaisesRegex(ValueError, "checksum"):
                        list(pack_trial.entries(self.root, part))

    def test_report_rejects_cpu_fallback_even_with_matching_text(self):
        for fallback in (False, True):
            with self.subTest(fallback=fallback):
                engine = Mock(streaming=True)
                engine.gpu.ready = True
                engine.gpu.failure = None
                engine.gpu.device = "RX 9070 XT / gfx1201 / 0"

                def decode(_):
                    engine.last_backend = "cpu" if fallback else engine.cfg["final_backend"]
                    return rocm_check.REFERENCE

                def create(cfg):
                    engine.cfg = cfg
                    return engine

                engine.decode_segment.side_effect = decode
                with patch.object(rocm_check.paths, "program_dir", return_value=self.root), \
                        patch.object(rocm_check.paths, "base_dir", return_value=self.root), \
                        patch.object(rocm_check.config, "load", return_value={"model_dir": str(self.root)}), \
                        patch.object(rocm_check, "AsrEngine", side_effect=create), \
                        patch.object(sys, "getwindowsversion", return_value=Mock(build=1), create=True):
                    code = rocm_check.run(lambda _: bytes(16000))
                self.assertEqual(code, int(fallback))
                engine.close.assert_called_once()
                self.assertEqual(engine.stop_gpu.call_count, 2)
                report = (self.root / "9070XT-result.txt").read_text(encoding="utf-8")
                self.assertNotIn(rocm_check.REFERENCE, report)
                self.assertIn("有项目未通过" if fallback else "全部通过", report)
