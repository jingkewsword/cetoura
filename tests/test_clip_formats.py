"""Synthetic HGLOBAL blocks, no system clipboard, windows, or input."""
import ctypes as ct
from ctypes import wintypes as wt
import unittest
from unittest.mock import patch

from app import clip_formats, pasteboard as b


def html(fragment):
    head = (b"Version:1.0\r\nStartHTML:%010d\r\nEndHTML:%010d\r\n"
            b"StartFragment:%010d\r\nEndFragment:%010d\r\n")
    pre, post = b"<html><!--StartFragment-->", b"<!--EndFragment--></html>"
    start = len(head % (0, 0, 0, 0))
    left = start + len(pre)
    right = left + len(fragment)
    return head % (start, right + len(post), left, right) + pre + fragment + post + b"\0"


class RichClipboard(unittest.TestCase):
    def setUp(self):
        self.owner, self.seq, self.locked = 7, 80, False
        self.blocks = {}
        self.addCleanup(self.free)
        self.u = u = self.enterContext(patch.object(b, "user"))
        self.enterContext(patch.object(b.native, "lib", None))
        u.CreateWindowExW.return_value = 8
        u.RegisterClipboardFormatW.side_effect = {
            "ExcludeClipboardContentFromMonitorProcessing": 50000,
            "CanIncludeInClipboardHistory": 50001, "CanUploadToCloudClipboard": 50002,
            "HTML Format": 50003, "Rich Text Format": 50004,
        }.__getitem__
        u.OpenClipboard.side_effect = self.open
        u.CloseClipboard.side_effect = self.close
        u.GetClipboardOwner.side_effect = lambda: self.owner
        u.GetClipboardSequenceNumber.side_effect = lambda: self.seq
        u.CountClipboardFormats.side_effect = lambda: len(self.blocks)
        u.EnumClipboardFormats.side_effect = lambda f: list(self.blocks)[list(self.blocks).index(f)+1 if f else 0]
        u.IsClipboardFormatAvailable.side_effect = lambda f: f in self.blocks
        u.GetClipboardData.side_effect = lambda f: self.blocks[f].value
        u.EmptyClipboard.side_effect = self.empty
        u.SetClipboardData.side_effect = self.publish
        self.original = {50000: b"\x01\0\0\0", 50004: b"{\\rtf1\\ansi hi\\{x\\}}\0",
                         50003: html("鲸🐋".encode()), 13: "鲸🐋\0".encode("utf-16-le"),
                         16: b"\x04\x08\0\0", 50001: bytes(4), 50002: bytes(4),
                         1: b"abc\0", 7: b"xyz\0"}
        for k, v in self.original.items():
            self.blocks[k] = b._allocate(v)

    def open(self, hwnd):
        self.assertFalse(self.locked)
        self.locked = hwnd.value
        return True

    def close(self):
        self.locked = False
        return True

    def free(self):
        for value in self.blocks.values():
            b.kernel.GlobalFree(value)
        self.blocks.clear()

    def empty(self):
        self.assertTrue(self.locked)
        self.free()
        self.owner = self.locked
        self.seq += 1
        return True

    def publish(self, fmt, handle):
        self.assertTrue(self.locked)
        self.blocks[fmt] = wt.HANDLE(handle.value)
        self.seq += 1
        return handle

    def check_original(self):
        self.assertEqual(list(self.blocks), list(self.original))
        for k, expected in self.original.items():
            self.assertTrue(b._matches(k, expected))

    def test_rich_roundtrip_with_and_without_native_publisher(self):
        for native in (False, True):
            with self.subTest(native=native):
                if native:
                    dll = self.enterContext(patch.object(b.native, "lib"))
                    dll.clip_open.side_effect = lambda hwnd: self.open(wt.HWND(hwnd))
                    def publish(items, n):
                        self.empty()
                        for item in items:
                            ptr = ct.c_void_p.from_address(ct.addressof(item)+b._Format.data.offset)
                            self.publish(item.fmt, b._allocate(ct.string_at(ptr, item.length)))
                        return 1
                    dll.clip_publish.side_effect = publish
                token = b.TemporaryText.install("临时")
                self.assertEqual(list(self.blocks), [50000, 13])
                self.assertTrue(token.restore())
                self.check_original()

    def test_unsafe_data_never_empties_clipboard(self):
        for fmt in (2, 15, 60000):
            self.blocks[fmt] = b._allocate(b"fake")
            for fn in (b.TemporaryText.install, lambda s: b.copy_final(s, automatic=True)):
                with self.assertRaises(b.UnsupportedFormat) as raised:
                    fn("合成")
                self.assertEqual(raised.exception.reason, "other")
            b.kernel.GlobalFree(self.blocks.pop(fmt))
        for invalid in (b"bad", b"a" * (512*1024 + 1)):
            b.kernel.GlobalFree(self.blocks.pop(50003))
            self.blocks[50003] = b._allocate(invalid)
            with self.assertRaises(b.UnsupportedFormat):
                b.TemporaryText.install("合成")
        self.u.EmptyClipboard.assert_not_called()

    def test_auto_copy_write_failure_rolls_back(self):
        def fail(fmt, handle):
            if fmt == 13 and len(self.blocks) == 1:
                return None
            return self.publish(fmt, handle)
        self.u.SetClipboardData.side_effect = fail
        with self.assertRaises(OSError):
            b.copy_final("合成", automatic=True)
        self.check_original()

    def test_delayed_render_changes_owner_or_sequence(self):
        for name in ("seq", "owner"):
            with patch.object(b, "_snapshot", side_effect=lambda: setattr(self, name, 900)):
                with self.assertRaises(b.ClipboardChanged):
                    b.TemporaryText.install("合成")
        self.u.EmptyClipboard.assert_not_called()

    def test_malformed_envelopes(self):
        for payload in (b"", html(b"\xff"), html(b"x").replace(b"EndFragment:", b"StartFragment:"),
                        html(b"x") + b"secret", html(b"x").replace(b"StartHTML:", b"StartHTML:-")):
            self.assertFalse(clip_formats.html(payload))
        for payload in (b"{\\rtf1", b"{\\rtf1\\bin1 x}", b"{\\rtf1{\\pict x}}", b"{\\rtf1}\0other"):
            self.assertFalse(clip_formats.rtf(payload))
