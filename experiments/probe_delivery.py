"""Compare UTF-16 events and whole edits in a hidden local Windows EDIT."""
import ctypes
from ctypes import wintypes as w
import os
import threading
import unittest
from unittest.mock import patch

from app import hotkeys, winutil
from app.main import Controller


class DeliveryProbe(unittest.TestCase):
    def setUp(self):
        user = self.user = ctypes.WinDLL("user32", use_last_error=True)
        user.CreateWindowExW.restype = w.HWND
        user.SendMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
        user.SendMessageW.restype = w.LPARAM
        hwnd = user.CreateWindowExW(0, "EDIT", "", 0x80, 0, 0, 440, 80, 0, 0, 0, None)
        if not hwnd:
            raise ctypes.WinError(ctypes.get_last_error())
        self.handle = w.HWND(hwnd)
        self.addCleanup(user.DestroyWindow, self.handle)
        self.target = (hwnd, hwnd, threading.get_native_id(), os.getpid())
        self.enterContext(patch.object(winutil, "input_target", return_value=self.target))
        self.enterContext(patch.object(winutil, "needs_admin_for_foreground", return_value=False))
        self.keys = self.enterContext(patch.object(hotkeys, "user32"))
        self.keys.GetAsyncKeyState.return_value = 0

    def read(self):
        buf = ctypes.create_unicode_buffer(8192)
        self.user.GetWindowTextW(self.handle, buf, len(buf))
        return buf.value

    def reset_edit(self, limit):
        self.user.SetWindowTextW(self.handle, "")
        self.user.SendMessageW(self.handle, 0xC5, limit, 0)  # EM_SETLIMITTEXT

    def test_units_and_replacement(self):
        for sample, limit in (("中文 Rust 1.7B 🐋", 100), ("鲸尾abc" * 100, 1000),
                              ("0123456789abcdef", 8)):
            units = list(memoryview(sample.encode("utf-16-le")).cast("H"))
            with self.subTest(units=len(units), limit=limit):
                self.reset_edit(limit)
                send = self.keys.SendInput
                send.reset_mock()
                send.return_value = 2 * len(units)
                hotkeys.send_text(sample)
                send.assert_called_once()
                count, events, _ = send.call_args.args
                self.assertEqual(count, 2 * len(units))
                self.assertEqual(self.read(), "")
                # Replay only key-down units as WM_CHAR. No OS input injection.
                for i, unit in enumerate(units):
                    down, up = events[2*i].u.ki, events[2*i+1].u.ki
                    self.assertEqual((down.wScan, up.wScan), (unit, unit))
                    self.assertEqual((down.dwFlags, up.dwFlags), (4, 6))
                    self.user.SendMessageW(self.handle, 0x102, unit, 1)
                self.assertEqual(self.read(), sample[:limit])

                self.reset_edit(limit)
                buf = ctypes.create_unicode_buffer(sample)
                self.user.SendMessageW(self.handle, winutil.EM_REPLACESEL, 1, ctypes.addressof(buf))
                self.assertEqual(self.read(), sample[:limit])

                self.reset_edit(limit)
                send.reset_mock()
                issue = Controller._type_text(sample, self.target)
                send.assert_not_called()
                if len(units) > limit:
                    self.assertEqual(issue, winutil.InputIssue.LIMIT)
                    self.assertEqual(self.read(), "")
                else:
                    self.assertIsNone(issue)
                    self.assertEqual(self.read(), sample)
                    self.user.SendMessageW(self.handle, 0xC7, 0, 0)  # EM_UNDO
                    self.assertEqual(self.read(), "")

    def test_limit_cannot_split_surrogate_pair(self):
        self.reset_edit(2)
        self.assertEqual(Controller._type_text("甲🐋乙", self.target), winutil.InputIssue.LIMIT)
        self.keys.SendInput.assert_not_called()
        self.assertEqual(self.read(), "")

    def test_single_line_never_types_newline(self):
        self.assertEqual(Controller._type_text("abc\ndef", self.target), winutil.InputIssue.SPECIAL)
        self.assertEqual(Controller._type_text("abc\ndef", self.target, "keyboard"), winutil.InputIssue.SPECIAL)
        self.keys.SendInput.assert_not_called()
        self.assertEqual(self.read(), "")


if __name__ == "__main__":
    unittest.main()
