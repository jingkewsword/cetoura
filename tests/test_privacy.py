"""归档、日志、凭据和链接目标均为临时目录里的合成数据。"""
import json
import logging
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from app import envfile, paths, privacy
from app.archive import Archive
from app.settings_tools import Question


class PrivacyTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.user = self.root / "settings"
        self.program = self.root / "program"
        self.log = self.program / "logs" / "app.log"
        self.key = "CETOURA_ASR_" + "A" * 32
        self.llm = "CETOURA_LLM_" + "1" * 32
        self.enterContext(patch.object(paths, "base_dir", return_value=self.program))
        self.enterContext(patch.object(paths, "settings_dir", return_value=self.user))
        self.enterContext(patch.object(paths, "user_dir", return_value=self.user))
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.env = self.user / ".env"
        self.archive = Archive.for_settings({})
        self.directory = self.archive.base_dir
        self.samples = np.ones(80, dtype=np.float32)

    def question(self, callback, *args):
        with self.assertRaises(Question) as raised:
            callback(*args)
        return raised.exception

    def test_switches_independent_and_legacy_defaults(self):
        archive = self.archive
        archive.save(self.samples, "默认关闭")
        archive.cfg.update(debug_capture=True, save_audio=False, save_transcript=False)
        archive.save(self.samples, "显式关闭")
        self.assertFalse(self.directory.exists())
        archive.cfg.pop("save_audio")
        archive.save(self.samples, "不可写", dict(raw="不可写"))
        self.assertEqual([p.suffix for p in self.directory.iterdir()], [".wav"])
        self.assertIsNone(archive.export_manifest())
        archive.cfg = dict(save_transcript=True)
        archive.save(np.array([]), "整理文字", dict(raw="原文", audio="敏感", rms=0.7))
        export = archive.export_manifest()
        row = json.loads(export.read_text(encoding="utf-8"))
        self.assertEqual(row["text"], "整理文字")
        self.assertEqual(row["meta"], {"raw": "原文"})
        self.assertNotIn("duration", row)
        self.assertNotIn("rms", row)
        self.assertFalse((self.directory / (row["record_id"] + ".wav")).exists())
        archive.cfg = dict(debug_capture=True)
        archive.save(self.samples, "兼容")
        self.assertEqual(archive.stats(), (3, sum(p.stat().st_size for p in self.directory.iterdir()) / 2**20))
        archive.cfg = {}
        self.assertEqual(len(archive.export_manifest().read_text(encoding="utf-8").splitlines()), 2)

    def test_rotate_mixed_history_without_removing_exports(self):
        archive = self.archive
        archive.cfg = dict(debug_capture=True, debug_keep=2)
        with patch("app.archive.time.time", return_value=1765000000.5):
            archive.save(self.samples, "同一毫秒第一条")
            first = list(self.directory.iterdir())
            export = archive.export_manifest()
            snapshot = export.read_bytes()
            archive.cfg["save_audio"] = False
            archive.save(self.samples, "仅文字")
            archive.cfg.update(save_audio=True, save_transcript=False)
            archive.save(self.samples, "")
        self.assertFalse(any(p.exists() for p in first))
        self.assertEqual(archive.stats()[0], 2)
        self.assertEqual(export.read_bytes(), snapshot)
        self.assertEqual(json.loads(archive.export_manifest().read_text(encoding="utf-8"))["text"], "仅文字")
        self.assertEqual(len(list(self.directory.glob("*.wav"))), 1)
        archive.cfg["debug_keep"] = 99999
        self.assertEqual(archive._keep(), 500)

    def test_clear_only_confirmed_records_and_current_log(self):
        self.archive.cfg = dict(debug_capture=True)
        self.archive.save(self.samples, "合成")
        self.archive.export_manifest()
        self.log.parent.mkdir(parents=True)
        self.log.write_text("旧诊断和合成文字", encoding="utf-8")
        untouched = [self.directory / "notes.json", self.directory / "demo.wav",
                     self.log.with_name("timing.jsonl"), self.root / "app.log", self.env]
        for path in untouched:
            path.write_bytes(b"keep")
        question = self.question(privacy.clear_records, self.archive)
        for expected in (str(self.directory), str(self.log), "其他版本", "无法撤销"):
            self.assertIn(expected, str(question))
        self.assertTrue(self.log.stat().st_size)
        self.assertEqual(self.archive.stats()[0], 1)
        handler = logging.FileHandler(self.log, encoding="utf-8")
        try:
            privacy.clear_records(self.archive, question.payload)
            self.assertEqual(self.log.read_bytes(), b"")
            handler.emit(logging.makeLogRecord(dict(msg="new")))
            self.assertEqual(self.log.read_bytes().strip(), b"new")
        finally:
            handler.close()
        self.assertEqual(self.archive.managed_files(), {})
        for path in untouched:
            self.assertEqual(path.read_bytes(), b"keep")

    def test_abort_changed_or_different_scope(self):
        with self.assertRaises(ValueError):
            privacy.clear_records(Archive(self.root, {}))
        self.archive.cfg = dict(save_transcript=True)
        question = self.question(privacy.clear_records, self.archive)
        self.archive.save(self.samples, "新增")
        with self.assertRaises(ValueError):
            privacy.clear_records(self.archive, question.payload)
        self.assertEqual(self.archive.stats()[0], 1)
        question = self.question(privacy.clear_keys)
        envfile.upsert({self.key: "new"})
        with self.assertRaises(ValueError):
            privacy.clear_keys(question.payload)
        self.assertEqual(envfile.read()[self.key], "new")

    def test_partial_clear_reports_possible_data_loss(self):
        self.log.parent.mkdir(parents=True)
        self.log.write_bytes(b"test")
        self.archive.cfg = dict(save_transcript=True)
        self.archive.save(self.samples, "合成文字")
        question = self.question(privacy.clear_records, self.archive)
        with patch.object(Path, "unlink", side_effect=PermissionError), self.assertRaisesRegex(
                ValueError, "部分.*占用"):
            privacy.clear_records(self.archive, question.payload)
        self.assertEqual(self.log.read_bytes(), b"")
        self.assertEqual(self.archive.stats()[0], 1)

    def test_unreadable_env_does_not_leak_or_get_overwritten(self):
        self.user.mkdir()
        raw = f"{self.key}=example".encode() + b"\xff"
        self.env.write_bytes(raw)
        self.assertEqual(envfile.read(), {})
        question = self.question(privacy.clear_keys)
        with self.assertRaisesRegex(ValueError, "UTF-8"):
            privacy.clear_keys(question.payload)
        self.assertEqual(self.env.read_bytes(), raw)
        self.env.write_bytes(f"{self.key}=example".encode())
        (self.root / "external").hardlink_to(self.env)
        self.assertEqual(envfile.read(), {})

    def test_clear_only_managed_keys_and_preserve_other_bytes_and_environment(self):
        self.user.mkdir()
        preserved = (b"\xef\xbb\xbf# comment\r\nDEEPSEEK_API_KEY=user\r\n"
                     b"export OPENCODE_GO_API_KEY=old\nCETOURA_LLM_other=user\nOTHER=value\r\n")
        self.env.write_bytes(preserved + f"export {self.llm} = example\n{self.llm}=duplicate".encode())
        external = {self.key: "external", "DEEPSEEK_API_KEY": "external"}
        os.environ.update(external)
        envfile.upsert({self.key: "example", "DEEPSEEK_API_KEY": "example",
                        "OPENCODE_GO_API_KEY": "example"})
        self.assertEqual(envfile.read()["DEEPSEEK_API_KEY"], "example")
        question = self.question(privacy.clear_keys)
        self.assertNotIn("example", str(question))
        for expected in (str(self.env), "其他版本", "环境变量", "DSH", "通用密钥"):
            self.assertIn(expected, str(question))
        self.assertIn("4 个", privacy.clear_keys(question.payload))
        self.assertEqual(self.env.read_bytes(), preserved)
        self.assertEqual(envfile.read()["DEEPSEEK_API_KEY"], "user")
        self.assertEqual(dict(os.environ), external)
        envfile.remove_asr_keys(dict(asr_profiles=[dict(key_ref=self.key)]), {})
        self.assertEqual(dict(os.environ), external)

    def test_hardlinks_are_never_followed_or_truncated(self):
        self.directory.mkdir(parents=True)
        self.log.parent.mkdir(parents=True)
        outside = self.root / "original"
        outside.write_bytes(b"keep")
        for target, callback in ((self.env, privacy.clear_keys),
                                 (self.log, lambda: privacy.clear_records(self.archive)),
                                 (self.directory / "manifest.jsonl", self.archive.purge)):
            target.hardlink_to(outside)
            with self.assertRaises(ValueError):
                callback()
            self.assertEqual(outside.read_bytes(), b"keep")
            target.unlink()

    def test_rejects_linked_parent_for_archives_settings_and_keys(self):
        outside = self.root / "outside"
        outside.mkdir()
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(outside), str(self.user))
        else:
            self.user.symlink_to(outside, target_is_directory=True)
        self.archive.cfg = dict(debug_capture=True)
        with self.assertLogs("voicetyping", "WARNING"):
            self.archive.save(self.samples, "合成")
        for callback in (self.archive.purge, self.archive.export_manifest, privacy.clear_keys,
                         lambda: privacy.ensure_safe(self.user / "config.json"),
                         lambda: envfile.upsert({self.key: "example"})):
            with self.assertRaises(ValueError):
                callback()
        self.assertFalse(list(outside.iterdir()))
