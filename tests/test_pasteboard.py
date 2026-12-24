"""Isolate every clipboard API. Exercise the real global memory allocations."""
from ctypes import wintypes as wt
import unittest
from unittest.mock import patch

from app import pasteboard as board


class PasteboardTests(unittest.TestCase):
    def setUp(self):
        user = self.user = self.enterContext(patch.object(board, "user"))
        self.locked = False
        self.handle = self.marker = None
        self.formats = []
        self.owner = 7
        self.sequence = 20
        self.busy = False
        user.CreateWindowExW.return_value = 8
        user.OpenClipboard.side_effect = self.open
        user.CloseClipboard.side_effect = self.close
        user.GetClipboardOwner.side_effect = lambda: self.owner
        user.GetClipboardSequenceNumber.side_effect = lambda: self.sequence
        user.RegisterClipboardFormatW.return_value = 0xC000
        user.CountClipboardFormats.side_effect = lambda: len(self.formats)
        user.EnumClipboardFormats.side_effect = lambda prev: self.formats[self.formats.index(prev) + 1 if prev else 0]
        user.IsClipboardFormatAvailable.return_value = True
        user.GetClipboardData.side_effect = lambda fmt: (self.marker if fmt == 0xC000 else self.handle).value
        user.EmptyClipboard.side_effect = self.empty
        user.SetClipboardData.side_effect = self.set_data
        self.addCleanup(self.free)

    def open(self, hwnd):
        self.assertFalse(self.locked)
        if self.busy:
            return False
        self.locked = hwnd.value or -1
        return True

    def close(self):
        self.assertTrue(self.locked)
        self.locked = False
        return True

    def free(self):
        self.formats.clear()
        if self.marker:
            board.kernel.GlobalFree(self.marker)
            self.marker = None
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
        self.formats.append(fmt)
        if fmt == 0xC000:
            self.marker = wt.HANDLE(handle.value)
        else:
            self.assertEqual(fmt, board.UNICODE)
            if self.locked == 8:
                self.assertEqual(self.formats, [0xC000, board.UNICODE])
            self.handle = wt.HANDLE(handle.value)
        self.sequence += 1
        return handle

    def write(self, text):
        with board._locked(7):
            self.empty()
            self.set_data(board.UNICODE, board._allocate((text + "\0").encode("utf-16-le")))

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
            self.assertTrue(token.superseded)
            self.assertEqual(self.read(), external)

    def test_new_owner_or_non_text_prevents_overwrite(self):
        self.write("原稿")
        token = board.TemporaryText.install("内容")
        self.owner = 22
        self.assertTrue(token.restore())
        self.assertEqual(self.read(), "内容")
        self.formats.append(15)  # CF_HDROP
        with self.assertRaises(OSError):
            board.TemporaryText.install("替换")
        self.formats.pop()
        self.assertEqual(self.read(), "内容")

    def test_registration_failure_or_busy_never_empties(self):
        self.write("原文")
        self.busy = True
        with self.assertRaises(OSError):
            board.TemporaryText.install("定稿")
        self.busy = False
        self.user.RegisterClipboardFormatW.return_value = 0
        with self.assertRaises(OSError):
            board.TemporaryText.install("定稿")
        self.user.EmptyClipboard.assert_not_called()
        self.user.SetClipboardData.assert_not_called()

    def test_marker_failure_rolls_back_before_unlock(self):
        self.write("原文")
        calls = []

        def fail_once(fmt, handle):
            calls.append(fmt)
            return False if len(calls) == 1 else self.set_data(fmt, handle)

        self.user.SetClipboardData.side_effect = fail_once
        with self.assertRaises(OSError):
            board.TemporaryText.install("定稿")
        self.assertEqual(self.read(), "原文")
        self.assertEqual(calls, [0xC000, 0xC000, board.UNICODE])

    def test_failed_rollback_keeps_snapshot_but_respects_new_copy(self):
        for new_copy in (False, True):
            self.write("原文")
            self.user.SetClipboardData.side_effect = [False, False]
            with self.assertRaises(board.RestorePending) as error:
                board.TemporaryText.install("定稿")
            self.assertIsNone(self.handle)
            self.user.SetClipboardData.side_effect = self.set_data
            if new_copy:
                self.write("新内容")
            self.assertTrue(error.exception.token.restore())
            self.assertEqual(self.read(), "新内容" if new_copy else "原文")

    def test_restore_marker_failure_never_publishes_plain_original(self):
        self.write("原文")
        token = board.TemporaryText.install("定稿")
        self.user.RegisterClipboardFormatW.assert_called_with("ExcludeClipboardContentFromMonitorProcessing")
        self.user.SetClipboardData.side_effect = [False]
        self.assertFalse(token.restore())
        self.assertIsNone(self.handle)
        self.user.SetClipboardData.side_effect = self.set_data
        self.assertTrue(token.restore())
        self.assertEqual(self.read(), "原文")
        self.assertTrue(board.TemporaryText.install("第二次").restore())
        self.assertEqual(self.read(), "原文")

    def test_final_survives_old_restore_and_is_verified(self):
        self.write("旧内容")
        token = board.TemporaryText.install("临时")
        board.copy_final("定稿🐋")
        self.assertTrue(token.restore())
        self.assertEqual(self.read(), "定稿🐋")
        with patch.object(board, "_unicode", return_value=b"wrong"):
            with self.assertRaises(OSError):
                board.copy_final("不可确认")

    @patch("app.pasteboard.time.sleep")
    def test_copy_busy_then_retry(self, sleep):
        self.write("旧内容")
        self.busy = True
        with self.assertRaises(board.ClipboardBusy):
            board.copy_final("忙")
        self.user.EmptyClipboard.assert_not_called()
        sleep.side_effect = lambda _: setattr(self, "busy", False)
        board.copy_final("重试")
        self.assertEqual(self.read(), "重试")

    def test_sequence_change_after_locked_readback(self):
        def changed():
            self.close()
            self.sequence += 1
            return True

        self.user.CloseClipboard.side_effect = changed
        with patch.object(board, "_snapshot") as snapshot:
            self.assertEqual(board.copy_final("定稿"), self.sequence)
            snapshot.assert_not_called()
        self.user.EmptyClipboard.assert_called_once()

    @patch("app.pasteboard.time.sleep")
    def test_change_during_wait_and_format_are_distinct(self, sleep):
        self.write("旧内容")
        self.formats.append(15)
        with self.assertRaises(board.UnsupportedFormat):
            board.TemporaryText.install("定稿")
        self.busy = True

        def release(_):
            self.sequence += 1
            self.busy = False

        sleep.side_effect = release
        with self.assertRaises(board.ClipboardChanged):
            board.copy_final("定稿")
        self.user.EmptyClipboard.assert_not_called()

    def test_empty_clipboard_is_restored(self):
        self.owner = None
        token = board.TemporaryText.install("临时内容")
        self.assertTrue(token.restore())
        self.assertIsNone(self.handle)


    def test_receipt_does_not_overwrite_or_trust_rich_formats(self):
        receipt = board.copy_final("合成🐋")
        self.formats.extend([1, 7])
        token = board.TemporaryText.install("合成🐋", receipt)
        self.assertIsInstance(token, board.Persistent)
        self.assertTrue(token.current())
        self.formats.append(0xC123)
        with self.assertRaises(board.UnsupportedFormat):
            board.TemporaryText.install("合成🐋", receipt)
        self.user.EmptyClipboard.assert_called_once()
        self.write("external")
        self.assertFalse(token.current())

    def test_copy_owner_replaced_does_not_read_other_text(self):
        def replace():
            self.close()
            self.owner = 77
        self.user.CloseClipboard.side_effect = replace
        with self.assertRaises(board.Replaced):
            board.copy_final("合成")
        self.user.GetClipboardData.assert_called_once_with(board.UNICODE)


    def test_close_synthesis_does_not_cancel_temporary_restore(self):
        self.write("旧内容")
        def synthesize():
            self.close()
            self.sequence += 1
        self.user.CloseClipboard.side_effect = synthesize
        token = board.TemporaryText.install("新内容")
        self.assertTrue(token.current())
        self.assertTrue(token.restore())
        self.assertEqual(self.read(), "旧内容")

    def test_metadata_snapshot_preserves_dwords(self):
        self.write("旧内容")
        self.formats.extend([16, 0xc001, 0xc002])
        self.user.RegisterClipboardFormatW.side_effect = {
            "ExcludeClipboardContentFromMonitorProcessing": 0xc000,
            "CanIncludeInClipboardHistory": 0xc001, "CanUploadToCloudClipboard": 0xc002,
            "HTML Format": 0xc003, "Rich Text Format": 0xc004,
        }.__getitem__
        meta = board._allocate(b"\0" * 4)
        self.addCleanup(board.kernel.GlobalFree, meta)
        self.user.GetClipboardData.side_effect = lambda fmt: self.handle.value if fmt == 13 else meta.value
        with board._locked(7):
            data = board._snapshot()
        self.assertEqual(data.metadata, {n: b"\0" * 4 for n in (16, 0xc001, 0xc002)})
