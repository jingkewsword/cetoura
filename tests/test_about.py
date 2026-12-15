import unittest
from unittest.mock import Mock, patch

from app.main import Controller
from app.settings_bridge import NativeSettings
from app.settings_tools import resource


class AboutTests(unittest.TestCase):
    def test_packaged_resources_are_readable(self):
        self.assertIn("MIT", resource("license")[1]["document"])
        self.assertIn("GPUI", resource("third_party")[1]["document"])
        with self.assertRaises(KeyError):
            resource(".env")

    def test_tray_routes_use_one_gpui_window(self):
        c = Controller.__new__(Controller)
        c.last_dictation = "模拟听写"
        c.native_settings = bridge = NativeSettings(c)
        bridge.process = Mock()
        bridge.process.poll.return_value = None
        with patch("app.settings_bridge._activate") as activate, patch.object(bridge, "_send") as send:
            for event, page in (("open_dict", "manage_words"), ("about", "about"), ("review", "review")):
                c.handle(event, None)
                self.assertEqual(send.call_args.args[1]["navigate"], page)
            self.assertEqual(activate.call_count, 3)
