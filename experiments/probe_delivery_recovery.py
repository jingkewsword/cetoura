"""Characterize current delivery decisions with no real keyboard, clipboard or UI."""
import sys
import unittest
from unittest.mock import Mock, patch

from app import hotkeys, main, winutil


class Recovery(unittest.TestCase):
    def setUp(self):
        self.c = c = main.Controller.__new__(main.Controller)
        c.state, c.session, c.cfg = "decoding", 1, {}
        c.overlay, c.tray, c.after = Mock(), Mock(), Mock()
        c._pending_delivery_retry = False
        c._rejected_paste = set()
        c.paste_target = (101, 102, 103, 104)
        self.keys = self.enterContext(patch.object(hotkeys, "user32"))
        self.keys.GetAsyncKeyState.return_value = 0
        self.send = self.keys.SendInput
        self.send.return_value = 4
        self.focus = self.enterContext(patch.object(winutil, "input_target", return_value=c.paste_target))
        self.enterContext(patch.object(winutil, "needs_admin_for_foreground", return_value=False))
        self.windows = self.enterContext(patch.object(winutil, "user32"))
        self.windows.GetClassNameW.side_effect = self.render_class
        self.enterContext(patch.object(main.tray_mod, "set_state"))
        self.clip = Mock()
        self.enterContext(patch.dict(sys.modules, pyperclip=self.clip))
        if "--legacy" not in sys.argv:
            self.enterContext(patch.object(main.pasteboard, "copy_final", self.clip.copy))
            self.enterContext(patch.object(main.pasteboard.TemporaryText, "install",
                                           side_effect=AssertionError("unexpected temporary paste")))

    @staticmethod
    def render_class(hwnd, buf, size):
        buf.value = "Chrome_RenderWidgetHostHWND"
        return len(buf.value)

    def test_same_native_identity_and_original_retention(self):
        self.c.handle("final", (1, ("原稿", "定稿")))
        self.assertEqual(self.focus.call_count, 2)
        self.send.assert_called_once()
        self.clip.copy.assert_not_called()
        self.assertEqual(self.c.last_dictation, "原稿")
        self.assertEqual(self.c.last_output, "定稿")
        self.assertEqual(self.c.pending_text, "")

    def test_native_focus_changes_on_second_check(self):
        self.focus.side_effect = [self.c.paste_target, (101, 999, 103, 104)]
        self.c.deliver("定稿")
        self.send.assert_not_called()
        self.clip.copy.assert_called_once_with("定稿")

    def test_zero_still_copies_but_partial_never_suggests_full_paste(self):
        self.send.return_value = 0
        target = self.c.paste_target
        self.c.deliver("定稿")
        self.assertIn("已复制", self.c.overlay.flash.call_args.args[0])
        self.clip.copy.assert_called_once_with("定稿")
        self.clip.copy.reset_mock()
        for count in (1, 2, 3):
            self.send.return_value = count
            self.assertEqual(self.c.paste("定稿", target), winutil.InputIssue.PARTIAL)
        self.clip.copy.assert_not_called()

    def test_partial_then_manual_copy_failure_then_confirm(self):
        self.send.side_effect = [2, 4]
        self.clip.copy.side_effect = OSError()
        self.c.deliver("定稿")
        self.assertEqual(self.c.state, "idle")
        self.assertIn("核对", self.c.overlay.flash.call_args.args[0])
        self.clip.copy.assert_not_called()
        self.c.handle("copy_last", None)
        self.assertIn("复制失败", self.c.overlay.flash.call_args.args[0])
        self.c.confirm_action()
        self.clip.copy.side_effect = None
        self.c.handle("copy_last", None)
        self.clip.copy.assert_called_with("定稿")
        self.assertEqual(self.clip.copy.call_count, 2)
        self.send.assert_called_once()
        self.assertEqual([event.u.ki.wScan for event in self.send.call_args.args[1]], list(map(ord, "定定稿稿")))


if __name__ == "__main__" and sys.argv[1:] == ["--legacy"]:
    # Run explicitly against an isolated export of 7bd52a2, never as a passing
    # expectation on the protected path.
    class LegacyReplay(unittest.TestCase):
        setUp = Recovery.setUp
        render_class = staticmethod(Recovery.render_class)

        def test_partial_then_clipboard_failure_then_confirm(self):
            self.send.side_effect = [2, 4]
            self.clip.copy.side_effect = OSError()
            self.c.deliver("定稿")
            self.clip.copy.assert_called_once_with("定稿")
            self.assertEqual(self.c.state, "awaiting_confirm")
            self.c.confirm_action()
            self.assertEqual([call.args[0] for call in self.send.call_args_list], [4, 4])
            for call in self.send.call_args_list:
                self.assertEqual([e.u.ki.wScan for e in call.args[1]], list(map(ord, "定定稿稿")))

    unittest.main(argv=[sys.argv[0], "LegacyReplay"])
