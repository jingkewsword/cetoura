"""Cross-process Windows EDIT checks. No desktop focus, clipboard or keystrokes."""
import ctypes
from ctypes import wintypes
import multiprocessing
import os
import sys
import threading
import unittest
from unittest.mock import patch


def _edit_host(channel):
    user = ctypes.WinDLL("user32", use_last_error=True)
    user.CreateWindowExW.restype = wintypes.HWND
    user.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user.SendMessageW.restype = wintypes.LPARAM
    handles = []
    msg = wintypes.MSG()
    try:
        while True:
            while user.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                user.TranslateMessage(ctypes.byref(msg))
                user.DispatchMessageW(ctypes.byref(msg))
            if not channel.poll(.002):
                continue
            command, *args = channel.recv()
            if command == "quit":
                return
            if command == "create":
                initial, start, end, limit, style = args
                hwnd = user.CreateWindowExW(0, "EDIT", initial, 0x80 | style,
                                            0, 0, 240, 80, 0, 0, 0, None)
                if not hwnd:
                    raise ctypes.WinError(ctypes.get_last_error())
                handles.append(wintypes.HWND(hwnd))
                user.SendMessageW(hwnd, 0xC5, limit, 0)  # EM_SETLIMITTEXT
                user.SendMessageW(hwnd, 0xB1, start, end)  # EM_SETSEL
                channel.send((hwnd, hwnd, threading.get_native_id(), os.getpid()))
            else:
                if command == "limit":
                    user.SendMessageW(hwnd, 0xC5, args[0], 0)
                if command == "undo":
                    user.SendMessageW(hwnd, 0xC7, 0, 0)  # EM_UNDO
                buffer = ctypes.create_unicode_buffer(8192)
                user.GetWindowTextW(handles[-1], buffer, len(buffer))
                channel.send(buffer.value)
    finally:
        for handle in handles:
            user.DestroyWindow(handle)


@unittest.skipUnless(sys.platform == "win32", "Windows EDIT")
class NativeEditTests(unittest.TestCase):
    def test_hidden_edit_in_another_process(self):
        from app.main import Controller
        from app import winutil
        from app.winutil import InputIssue
        channel, child = multiprocessing.Pipe()
        process = multiprocessing.get_context("spawn").Process(target=_edit_host, args=(child,))
        process.start()
        child.close()

        def send(*args):
            channel.send(args)
            self.assertTrue(channel.poll(5), "EDIT host did not reply")
            return channel.recv()

        def insert(text, initial="", start=0, end=0, limit=1024, style=0):
            target = send("create", initial, start, end, limit, style)
            self.assertEqual(target[3], process.pid)
            with patch("app.winutil.input_target", return_value=target), \
                    patch("app.winutil.needs_admin_for_foreground", return_value=False), \
                    patch("app.hotkeys.user32.GetAsyncKeyState", return_value=0), \
                    patch("app.hotkeys.send_text", side_effect=AssertionError("keyboard fallback")):
                return Controller._type_text(text, target)

        try:
            self.assertIsNone(insert("鲸🐋", "首old尾", 1, 4, 5))
            self.assertEqual(send("read"), "首鲸🐋尾")
            self.assertEqual(send("undo"), "首old尾")
            sample = "鲸尾abc" * 100
            self.assertIsNone(insert(sample))
            self.assertEqual(send("read"), sample)
            self.assertEqual(send("undo"), "")
            self.assertIsNone(insert("甲\n乙", style=winutil.ES_MULTILINE, limit=4))
            self.assertEqual(send("read"), "甲\r\n乙")
            self.assertEqual(insert("0123456789abcdef", limit=8), InputIssue.LIMIT)
            self.assertEqual(send("read"), "")
            self.assertEqual(insert("🐋", "首尾", 1, 1, 3), InputIssue.LIMIT)
            self.assertEqual(send("read"), "首尾")
            # 容量在预检之后减小，控件可能只接受前缀。不得再补发整段。
            original = winutil._edit_message

            def shrink_before_write(hwnd, message, *args):
                if message == winutil.EM_REPLACESEL:
                    send("limit", 3)
                return original(hwnd, message, *args)

            with patch.object(winutil, "_edit_message", side_effect=shrink_before_write):
                self.assertEqual(insert("abcdef"), InputIssue.UNCERTAIN)
            self.assertEqual(send("read"), "abc")
            self.assertEqual(insert("masked", style=0x20), InputIssue.PASSWORD)
            self.assertEqual(send("read"), "")
            self.assertTrue(insert("blocked", style=0x800))
            self.assertEqual(send("read"), "")
        finally:
            if process.is_alive():
                channel.send(("quit",))
                process.join(2)
            if process.is_alive():
                process.terminate()
                process.join(2)
            channel.close()
            process.close()
