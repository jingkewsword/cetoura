"""GPU protocol and fallback checks, without a CUDA dependency."""

from io import BytesIO
import os
import struct
import subprocess
import sys
import threading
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

    def test_child_never_loads_weights_without_explicit_resume(self):
        from experiments import cuda_worker
        self.enterContext(patch.object(cuda_worker, "ROOT", self.settings / "cuda"))

        for signal, initialized in ((b"", False), (b"X", False), (b"R", True), (b"R", False)):
            with self.subTest(signal=signal, initialized=initialized):
                torch, native = Mock(), Mock()
                torch.cuda.is_initialized.return_value = initialized
                native.FP16.return_value.last_mode = "graph"
                with patch.dict(sys.modules, torch=torch, native_asr=native), \
                        patch.dict(os.environ), patch.object(sys, "path", sys.path.copy()), \
                        patch.object(sys, "stdin", Mock(buffer=BytesIO(signal))), \
                        patch.object(sys, "argv", ["worker", "--standby", "cuda06", "weights"]), \
                        patch.object(cuda_worker, "send") as reply:
                    if initialized:
                        with self.assertRaises(RuntimeError):
                            cuda_worker.run()
                        reply.assert_not_called()
                    else:
                        cuda_worker.run()
                        reply.assert_any_call(standby="cuda06", protocol=1)
                    native._backend.assert_called_once()
                    if signal == b"R" and not initialized:
                        native.FP16.assert_called_once_with(Path("weights"))
                        reply.assert_called_with(ready="cuda06", protocol=1)
                    else:
                        native.FP16.assert_not_called()

    def test_standby_activation_and_shutdown(self):
        for action in ("wake", "early", "close", "dead"):
            with self.subTest(action=action):
                worker = gpu.CudaWorker("cuda17")
                self.addCleanup(worker.close)
                proc = Mock(stdin=BytesIO(), stdout=BytesIO(
                    b'{"standby":"cuda17","protocol":1}\n{"ready":"cuda17","protocol":1}\n'))
                proc.poll.return_value = None
                waiting = threading.Event()
                original = worker._activate.wait

                def parked():
                    waiting.set()
                    return original()

                with patch.object(gpu, "installed", return_value=True), \
                        patch("subprocess.Popen", return_value=proc) as launch, \
                        patch.object(worker._activate, "wait", side_effect=parked):
                    if action == "early":
                        self.assertTrue(worker.resume())
                    worker.start(standby=True)
                    self.assertTrue(waiting.wait(3))
                    self.assertEqual(launch.call_args.args[0][-3], "--standby")
                    if action != "early":
                        self.assertFalse(worker.ready)
                        self.assertFalse(worker.started.is_set())
                        self.assertIsNone(worker.decode(np.ones(8)))
                        self.assertEqual(proc.stdin.getvalue(), b"")
                        if action == "dead":
                            proc.poll.return_value = 1
                            self.assertEqual(worker.live_state, "failed")
                            self.assertFalse(worker.resume())
                        if action in ("dead", "close"):
                            worker.close()
                            self.assertFalse(worker.resume())
                            self.assertEqual(worker.state, "closed")
                            continue
                        self.assertTrue(worker.resume())
                    self.assertTrue(worker.started.wait(3))
                    self.assertTrue(worker.ready)
                    self.assertEqual(proc.stdin.getvalue(), b"R")
                    launch.assert_called_once()
                    worker.close()

    def test_exit_timeout_retains_process_until_confirmed(self):
        worker = gpu.CudaWorker("cuda17")
        proc = worker._process = Mock()
        proc.poll.return_value = None
        proc.wait.side_effect = [subprocess.TimeoutExpired("worker", 2), 1]
        self.assertFalse(worker.close())
        self.assertIs(worker._process, proc)
        proc.stdout.close.assert_not_called()
        self.assertTrue(worker.close())
        self.assertIsNone(worker._process)
        proc.stdout.close.assert_called_once()

    def test_standby_rejects_wrong_handshake(self):
        proc = Mock(stdin=BytesIO(), stdout=BytesIO(b'{"ready":"cuda17","protocol":1}\n'))
        proc.poll.return_value = None
        with patch.object(gpu, "installed", return_value=True), patch("subprocess.Popen", return_value=proc):
            worker = gpu.CudaWorker("cuda17")
            worker._load(standby=True)
            self.assertEqual(worker.state, "failed")
            self.assertFalse(worker.resume())
            proc.kill.assert_called_once()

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
