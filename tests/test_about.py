import sys
import tkinter as tk
import unittest
from unittest.mock import patch

from app import about, ui_setup


@unittest.skipUnless(sys.platform == "win32", "Windows Tk window ownership")
class AboutTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.addCleanup(self.root.destroy)
        self.root.withdraw()
        self.root.update()

    def test_tray_owner_is_hidden(self):
        window = about.open_about(self.root)
        self.root.update()
        self.assertTrue(window.winfo_viewable())
        self.assertFalse(self.root.winfo_viewable())
        window.withdraw()
        self.assertIs(about.open_about(self.root), window)
        self.root.update()
        self.assertTrue(window.winfo_viewable())
        window.destroy()
        self.assertIsNot(about.open_about(self.root), window)

    def test_settings_owner_is_visible(self):
        settings = tk.Toplevel(self.root)
        self.root.update()
        window = about.open_about(settings)
        self.root.update()
        self.assertTrue(window.winfo_viewable())
        self.assertEqual(str(window.transient()), str(settings))
        settings.destroy()
        self.assertFalse(window.winfo_exists())

    def test_first_run_is_visible_and_keeps_local_provider(self):
        with patch.object(ui_setup, "dsh_model_dir", return_value=None):
            dialog = ui_setup.SetupDialog({"llm_provider": "local"}, self.root)
        self.root.update()
        self.assertTrue(dialog.winfo_viewable())
        self.assertEqual(dialog.provider_var.get(), dialog._provider_label("local"))
        dialog.destroy()
