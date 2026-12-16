"""Isolate every clipboard API. Exercise the real global memory allocations."""
from ctypes import wintypes as wt
import unittest
from unittest.mock import patch

from app import pasteboard as board


class PasteboardTests(unittest.TestCase):
    def setUp(self):
        user = self.user = self.enterContext(patch.object(board, "user"))
        self.locked = False
        self.handle = None
        self.owner = 7
        self.sequence = 20
        self.busy = False
        user.CreateWindowExW.return_value = 8
        user.OpenClipboard.side_effect = self.open
        user.CloseClipboard.side_effect = self.close
        user.GetClipboardOwner.side_effect = lambda: self.owner
        user.GetClipboardSequenceNumber.side_effect = lambda: self.sequence
        user.CountClipboardFormats.side_effect = lambda: int(bool(self.handle))
        user.EnumClipboardFormats.return_value = board.UNICODE
        user.IsClipboardFormatAvailable.return_value = True
        user.GetClipboardData.side_effect = lambda fmt: self.handle.value
        user.EmptyClipboard.side_effect = self.empty
        user.SetClipboardData.side_effect = self.set_data
        self.addCleanup(self.free)

    def open(self, hwnd):
        self.assertFalse(self.locked)
        if self.busy:
            return False
        self.locked = hwnd.value
        return True

    def close(self):
        self.assertTrue(self.locked)
        self.locked = False
        return True

    def free(self):
        if self.handle:
            board.kernel.GlobalFree(self.handle)
            self.handle = None

    def empty(self):
        self.assertTrue(self.locked)
        self.free()
        self.owner = self.locked
        self.sequence += 1
        return True

    def set_data(self, fmt, handle):
        self.assertTrue(self.locked)
        self.assertEqual(fmt, board.UNICODE)
        self.handle = wt.HANDLE(handle.value)
        self.sequence += 1
        return handle

    def write(self, text):
        with board._locked(7):
            board._write((text + "\0").encode("utf-16-le"))

    def read(self):
        with board._locked(7):
            return board._snapshot().decode("utf-16-le").split("\0")[0]

    def test_restores_original_and_releases_it(self):
        self.write("原稿🐋")
        token = board.TemporaryText.install("替换")
        self.assertEqual(self.read(), "替换")
        self.busy = True
        self.assertFalse(token.restore())
        self.busy = False
        self.assertTrue(token.restore())
        self.assertEqual(self.read(), "原稿🐋")
        self.assertIsNone(token.original)
        self.assertFalse(self.locked)

    def test_new_copy_even_of_same_text_wins(self):
        self.write("原稿")
        for external in ("新内容", "临时内容"):
            token = board.TemporaryText.install("临时内容")
            self.write(external)
            self.owner = token.hwnd  # 即使所有者相同，序号变化也不能覆盖。
            self.assertTrue(token.restore())
            self.assertEqual(self.read(), external)

    def test_new_owner_or_non_text_prevents_overwrite(self):
        self.write("原稿")
        token = board.TemporaryText.install("内容")
        self.owner = 22
        self.assertTrue(token.restore())
        self.assertEqual(self.read(), "内容")
        self.user.EnumClipboardFormats.return_value = 15  # CF_HDROP
        with self.assertRaises(OSError):
            board.TemporaryText.install("替换")
        self.user.EnumClipboardFormats.return_value = board.UNICODE
        self.assertEqual(self.read(), "内容")

    def test_set_failure_rolls_back_before_unlock(self):
        self.write("原文")
        calls = []

        def fail_once(fmt, handle):
            calls.append(fmt)
            return False if len(calls) == 1 else self.set_data(fmt, handle)

        self.user.SetClipboardData.side_effect = fail_once
        with self.assertRaises(OSError):
            board.TemporaryText.install("定稿")
        self.assertEqual(self.read(), "原文")

    def test_empty_clipboard_is_restored(self):
        self.owner = None
        token = board.TemporaryText.install("临时内容")
        self.assertTrue(token.restore())
        self.assertIsNone(self.handle)
