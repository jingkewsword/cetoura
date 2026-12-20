"""GPU protocol and fallback checks, without a CUDA dependency."""

from io import BytesIO
import struct
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import numpy as np

from app import gpu
from app.asr import AsrEngine


class CudaTests(unittest.TestCase):
    def setUp(self):
        self.settings = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("app.paths.settings_dir", return_value=self.settings))

    def test_runtime_and_scripts_stay_with_program_when_weights_are_elsewhere(self):
        with TemporaryDirectory() as temp:
            root = Path(temp) / "program" / "cuda"
            models = Path(temp) / "ASR 语音听写"
            weights = models / "qwen-17-fp16"
            for path in (root / "runtime/python.exe", root / "cuda_worker.py",
                         root / "native_asr.py", weights / "config.json"):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
            reply = b'{"ready":"cuda17","protocol":1,"device":"12345678-abcd-1234-5678-000000000001"}\n'
            proc = Mock(stdout=BytesIO(reply), stdin=BytesIO())
            proc.poll.return_value = None
            with patch.object(gpu, "component", return_value=root), patch("subprocess.Popen", return_value=proc) as launch:
                worker = gpu.CudaWorker("cuda17")
                worker.model_dir = str(models)
                worker._load()
                self.assertTrue(worker.ready)
                self.assertEqual(worker.live_uuid, b"GPU-12345678-abcd-1234-5678-000000000001")
                proc.poll.return_value = 1
                self.assertIsNone(worker.live_uuid)
                self.assertEqual(worker.state, "ready")  # Observation never closes the worker.
                proc.poll.return_value = None
                args = launch.call_args.args[0]
                self.assertEqual(Path(args[0]), root / "runtime/python.exe")
                self.assertEqual(Path(args[-3]), root / "cuda_worker.py")
                self.assertEqual(Path(args[-1]), weights.resolve())
                env = launch.call_args.kwargs["env"]
                for key in ("HF_HOME", "HF_HUB_CACHE", "TORCH_HOME", "CUDA_CACHE_PATH", "TMP"):
                    self.assertTrue(Path(env[key]).is_relative_to(self.settings / "model-cache"))
                self.assertEqual(env["HF_HUB_OFFLINE"], "1")
                worker.close()
                self.assertFalse(gpu.installed("cuda06", models))

    def test_existing_config_and_choices(self):
        self.assertEqual(gpu.selection({}), "fast")
        self.assertEqual(gpu.selection({"qwen_final": True}), "cpu")
        self.assertEqual(gpu.selection(dict(qwen_final=True, final_backend="custom.exe")), "cpu")
        self.assertEqual(gpu.selection(dict(qwen_final=False, final_backend="cuda06")), "fast")
        for key in gpu.FOLDERS:
            self.assertEqual(gpu.selection(dict(qwen_final=True, final_backend=key)), key)

    def test_missing_component(self):
        with patch.object(gpu, "installed", return_value=False), patch("subprocess.Popen") as popen:
            w = gpu.CudaWorker("cuda06")
            w.start()
            self.assertTrue(w.started.wait(2))
            self.assertEqual(w.state, "failed")
            popen.assert_not_called()
            w.close()

    def test_requests_and_late_reply(self):
        w = gpu.CudaWorker("cuda06")
        proc = Mock(stdin=BytesIO(), stdout=BytesIO(
            b'{"ready":"cuda06","protocol":1}\n{"seq":1,"text":"Rust"}\n'
            b'{"seq":1,"text":"stale"}\n'))
        proc.poll.return_value = None
        with patch.object(gpu, "installed", return_value=True), patch("subprocess.Popen", return_value=proc):
            w._load()
            self.assertTrue(w.ready)
            self.assertIsNone(w.live_uuid)
            samples = np.array([0, .25], dtype=np.float32)
            self.assertEqual(w.decode(samples), "Rust")
            self.assertEqual(proc.stdin.getvalue(), struct.pack("<IIff", 1, 2, 0, .25))
            self.assertIsNone(w.decode(samples))
            self.assertEqual(w.state, "failed")
            proc.kill.assert_called_once()
            w.close()
            proc.kill.assert_called_once()

    def test_broken_or_unbounded_messages(self):
        for reply in (b"", b"{}\n"[:-1], b"[]\n", b"0"*65536+b"\n"):
            with self.assertRaises(ValueError):
                gpu._response(BytesIO(reply))

    def test_while_warming_and_failed_gpu_same_segment_reaches_cpu(self):
        e = AsrEngine({})
        e._ready = True
        e._final = object()
        audio = np.ones(16001, dtype=np.float32)
        for ready, output in ((False, None), (True, None), (True, "。"), (True, "完整定稿")):
            e.gpu = Mock(ready=ready, backend="cuda17")
            e.gpu.decode.return_value = output
            with patch.object(e, "_decode_once", return_value="备用定稿") as cpu:
                if output == "完整定稿":
                    self.assertEqual(e.decode_segment(audio), output)
                    self.assertEqual(e.last_backend, "cuda17")
                    cpu.assert_not_called()
                else:
                    self.assertEqual(e.decode_segment(audio), "备用定稿")
                    self.assertEqual(e.last_backend, "cpu")
                    cpu.assert_called_once_with(audio)
            self.assertEqual(e.gpu.decode.called, ready)

    def test_switch_releases_previous_worker_without_reloading_preview(self):
        e = AsrEngine(dict(qwen_final=True, final_backend="cuda06"))
        preview = e._online = object()
        with patch("app.asr.CudaWorker", side_effect=lambda name: Mock(backend=name)) as factory:
            e.switch_backend()
            first = e.gpu
            first.start.assert_called_once()
            e.switch_backend()
            self.assertEqual(factory.call_count, 1)
            e.cfg["final_backend"] = "cuda17"
            e.switch_backend()
            first.close.assert_called_once()
            second = e.gpu
            self.assertEqual(second.backend, "cuda17")
            e.cfg["final_backend"] = "cpu"
            e.switch_backend()
            second.close.assert_called_once()
            self.assertIsNone(e.gpu)
            self.assertIs(preview, e._online)
