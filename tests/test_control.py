"""Only synthetic data and unique, private test pipe names."""
import json
from pathlib import Path
import queue
import secrets
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from app import control
from app.main import Controller


def fixture():
    c = Controller.__new__(Controller)
    c.cfg = {"delivery_mode": "smart"}
    c.game = SimpleNamespace(pending=False, _switching=False)
    c.engine = SimpleNamespace(gpu=None, _standby=None, _retiring=None, loaded=False, game_mode=False)
    c.native_settings = c.workbench = SimpleNamespace(process=None, busy=False, expire_draft=Mock())
    c.stopping = c.capturing_key = c._partial_busy = False
    c.state = "idle"
    c._temporary = None
    c.last_output = "合成样本"
    c._last_output_until = time.monotonic() + 180
    c.quit = Mock()
    return c


class ControlTests(unittest.TestCase):
    def call(self, c, action, deadline=2):
        out, done = queue.Queue(), threading.Event()
        done.set()
        c.handle("cli", (dict(action=action, deadline=time.monotonic()+deadline), b"", out, done))
        return out.get_nowait()

    def test_installation_scope_and_fail_closed_mutex(self):
        from app import main
        with patch.object(sys, "frozen", True, create=True):
            a = Path("甲 目录/鲸尾.exe")
            self.assertNotEqual(control.address(a), control.address(Path("乙/鲸尾.exe")))
            self.assertEqual(control.address(a), control.address(a.absolute()))
        for handle, err in ((0, 5), (123, 183)):
            with patch.object(main.ctypes, "WinDLL") as dll, patch.object(main.ctypes, "get_last_error", return_value=err):
                dll.return_value.CreateMutexW.return_value = handle
                self.assertFalse(main.single_instance())

    def test_forget_and_expiry_never_expose_review_source(self):
        from app import data_store
        c = fixture()
        c.last_dictation, c.overlay, c.tray = "整理原文", Mock(), None
        with patch("app.tray.refresh_menu"):
            deadline = c._last_output_until
            with patch("time.monotonic", return_value=deadline):
                c._expire_last_output(deadline)
                self.assertEqual(c.last_dictation, "整理原文")
                self.assertEqual(self.call(c, "latest")[0], 4)
            c.last_output, c._last_output_until = "新定稿", time.monotonic()+180
            data_store.forget(c)
            self.assertEqual((c.last_output, c.last_dictation), ("", ""))
            self.assertEqual(self.call(c, "latest")[0], 4)

    def test_expiry_preserves_open_review_clear_retires_only_dictation(self):
        from app import data_store
        from app.settings_bridge import NativeSettings
        from app.settings_tools import Review
        c = fixture()
        c.overlay, c.tray = Mock(), None
        c.last_dictation = "旧原稿"
        c.workbench = host = NativeSettings(c)
        c.native_settings = history = NativeSettings(c)
        history.review = Review(c, "历史选择")
        proc = host.process = Mock()
        proc.poll.return_value = None
        first = c._last_output_until
        host.recovery_source, host.recovery_until = "旧原稿", first
        host._tool("review", {}, None, None, None)
        self.assertEqual(host.review.source, "旧原稿")
        c.last_dictation, c.last_output, c._last_output_until = "新原稿", "新定稿", first+10
        with patch("time.monotonic", return_value=first):
            c._expire_last_output(first)
            self.assertIsNone(host.recovery_source)
            self.assertEqual(host.review.source, "旧原稿")
            self.assertEqual(self.call(c, "latest"), (0, "新定稿"))
            self.assertEqual(c.last_dictation, "新原稿")
            data_store.forget(c)
            self.assertIsNone(host.review)
            self.assertIn("expire_review", proc.stdin.write.call_args.args[0])
            with self.assertRaises(ValueError):
                host._tool("copy_preview", {"text":"旧原稿"}, None, None, None)
            host.handle("settings_done", proc, ("generate", dict(ok=True, patch=dict(review_result="迟到"))))
            self.assertNotIn("迟到", proc.stdin.write.call_args.args[0])
            self.assertEqual(self.call(c, "latest")[0], 4)
            self.assertIsNone(host.review)
            self.assertEqual(history.review.source, "历史选择")
            proc.stdin.close.assert_not_called()

    def test_in_memory_only(self):
        c = fixture()
        self.assertEqual(self.call(c, "latest"), (0, "合成样本"))
        c.cfg["delivery_mode"] = "keyboard"
        self.assertEqual(self.call(c, "latest")[0], 4)
        c.cfg["delivery_mode"] = "smart"
        self.assertEqual(self.call(c, "quit")[0], 4)
        c._last_output_until = 0
        c.last_dictation = "旧稿"
        self.assertEqual(self.call(c, "latest")[0], 4)
        self.assertEqual(self.call(c, "quit", -1)[0], 5)
        c.quit.assert_not_called()
        self.assertEqual(self.call(c, "quit")[0], 0)
        c.quit.assert_called_once()

    def test_busy_and_standby(self):
        c = fixture()
        c._last_output_until = 0
        c.engine._standby = SimpleNamespace(state="standby")
        self.assertEqual(self.call(c, "status")[1]["cuda"], "standby")
        for field, value in (("state", "recording"), ("state", "awaiting_confirm"), ("_temporary", object()),
                             ("_retry_audio", object()), ("_cli_job", threading.Event())):
            with patch.object(c, field, value):
                for action in ("release", "quit", "load", "wav"):
                    self.assertEqual(self.call(c, action)[0], 4)
        c.native_settings.process = object()
        self.assertEqual(self.call(c, "quit")[0], 4)
        c.quit.assert_not_called()

    def test_reject_untrusted_messages(self):
        row = dict(v=control.VERSION, action="status", id="a"*32, deadline=time.monotonic()+3)
        for change in (dict(v="old"), dict(action="exec"), dict(path="no"), dict(deadline=0), dict(id=[])):
            conn = Mock()
            conn.recv_bytes.return_value = json.dumps(dict(row, **change)).encode()
            with self.assertRaises(ValueError):
                control.packet(conn)
        with patch.object(control, "identity", side_effect=[("a", Path("one")), ("b", Path("one"))]), \
                patch.object(control.kernel, "GetNamedPipeClientProcessId", return_value=1):
            with self.assertRaises(PermissionError):
                control.peer(Mock(fileno=lambda: 1))

    def test_real_pipe_and_cross_process_client(self):
        name = control.address() + "-test-" + secrets.token_hex(16)
        events = []
        def post(cmd, args):
            row, body, reply, done = args
            events.append(row["action"])
            reply.put((0, "ok"))
        threading.Thread(target=control.serve, args=(post, name), daemon=True).start()
        script = ("from app import control; import sys; "
                  "assert 'app.main' not in sys.modules; "
                  "print(control.request('status', name=sys.argv[1], timeout=3))")
        result = subprocess.run([sys.executable, "-c", script, name], capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"ok", result.stdout)
        with self.assertRaises(PermissionError):
            control.request("quit", name=name, server=Path("wrong.exe"), timeout=1)
        with patch.object(control.secrets, "token_hex", return_value="b"*32):
            self.assertEqual(control.request("status", name=name, timeout=2), (0, "ok"))
            with self.assertRaises((EOFError, OSError)):
                control.request("status", name=name, timeout=2)
        self.assertEqual(events, ["status", "status"])
