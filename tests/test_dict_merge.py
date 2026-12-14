import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app import dict_merge, ui_settings
from app.dict_merge import DictionaryMerge


class MergeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.a = Path(temp.name) / "portable" / "dict.txt"
        self.b = Path(temp.name) / "user" / "dict.txt"
        self.a.parent.mkdir()
        self.a.write_bytes("# 注释\r\nRust\r\n错=>甲\r\nLuna|lu na\r\nABC".encode("utf-8-sig"))
        self.settings = SimpleNamespace(controller=SimpleNamespace(lexicon_path=self.a), win=None)

    def test_missing_target_requires_consent(self):
        for answer in (False, None, True):
            with patch.object(ui_settings.messagebox, "askyesnocancel", return_value=answer) as ask:
                result = ui_settings.SettingsWindow._confirm_merge(self.settings, self.b)
                self.assertEqual(ask.call_args.kwargs["default"], "no")
                self.assertFalse(self.b.exists())
                if answer:
                    result.apply()
                    self.assertEqual(self.b.read_text(encoding="utf-8").splitlines(),
                                     ["Rust", "错=>甲", "Luna|lu na", "ABC"])
                else:
                    self.assertIs(result, None if answer is False else False)

    def test_union_conflict_and_repeat(self):
        self.b.parent.mkdir()
        self.b.write_bytes("GitHub\n错 => 乙\n露娜|lu,na\nabc\nGitHub\n".encode())
        original = self.a.read_bytes()
        plan = DictionaryMerge(self.a, self.b)
        self.assertEqual(plan.conflicts, 3)
        self.assertEqual(plan.additions, (["GitHub"], ["Rust"]))
        plan.apply()
        self.assertEqual(self.a.read_bytes(), original + b"\nGitHub\n")
        self.assertTrue(self.b.read_bytes().endswith(b"\nRust\n"))
        self.assertEqual(DictionaryMerge(self.b, self.a).additions, ([], []))

    def test_external_write_aborts(self):
        plan = DictionaryMerge(self.a, self.b)
        self.b.parent.mkdir()
        self.b.write_bytes(b"New")
        with self.assertRaises(ValueError):
            plan.apply()
        self.assertEqual(self.b.read_bytes(), b"New")

    def test_second_write_failure_rolls_back_first(self):
        self.b.parent.mkdir()
        self.b.write_bytes(b"GitHub")
        original = self.a.read_bytes()
        replace = dict_merge._replace

        def fail_second(path, before, after):
            if path == self.b:
                raise PermissionError
            replace(path, before, after)

        with patch.object(dict_merge, "_replace", side_effect=fail_second):
            with self.assertRaises(PermissionError):
                DictionaryMerge(self.a, self.b).apply()
        self.assertEqual(self.a.read_bytes(), original)
        self.assertEqual(self.b.read_bytes(), b"GitHub")
