"""No device, global input, system clipboard or production endpoint."""
import ctypes as ct
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from app import hotkeys, native, pasteboard, winutil


class NativeTests(unittest.TestCase):
    def test_missing_and_incomplete_bridge(self):
        with patch.object(ct, "CDLL", side_effect=OSError):
            self.assertIsNone(native.load("."))
        with patch.object(ct, "CDLL", return_value=SimpleNamespace(cetoura_abi=lambda: 7)):
            self.assertIsNone(native.load("."))
        with patch.object(ct, "CDLL", return_value=SimpleNamespace(cetoura_abi=lambda: 8)):
            self.assertIsNone(native.load("."))

    def test_no_replay_and_focus(self):
        dll = Mock()
        dll.emit.return_value = 2
        dll.current_target.return_value = False
        with patch.object(native, "lib", dll):
            self.assertIsNone(winutil.input_target())
            with self.assertRaises(hotkeys.IncompleteInput):
                hotkeys.send_text("合成😀")
            dll.emit.assert_called_once_with("合成😀".encode("utf-16-le"), 4)
            with self.assertRaises(ValueError):
                hotkeys.send_text("换行\n")
            with self.assertRaises(hotkeys.IncompleteInput):
                hotkeys.send_paste()
            self.assertEqual(dll.emit.call_count, 2)

    def test_publish_order_and_status(self):
        dll = Mock()
        result = []
        def publish(items, n):
            result.extend((it.fmt, ct.string_at(ct.c_void_p.from_address(
                ct.addressof(it)+pasteboard._Format.data.offset), it.length)) for it in items)
            return -1
        dll.clip_publish.side_effect = publish
        with patch.object(native, "lib", dll), patch.object(pasteboard, "user"), patch.object(pasteboard, "_exclusion", return_value=99):
            original = pasteboard.Snapshot("甲😀\0".encode("utf-16-le"))
            original.metadata = {16: bytes(4)}
            with self.assertRaises(pasteboard.Unverified):
                pasteboard._write(original)
            self.assertEqual(result, [(99, bytes([1, 0, 0, 0])), (16, bytes(4)), (13, original)])
            for status, error in ((-1, pasteboard.ClipboardChanged), (0, pasteboard.ClipboardBusy)):
                dll.clip_open.return_value = status
                with self.assertRaises(error), pasteboard._locked(None):
                    self.fail("lock failed")
