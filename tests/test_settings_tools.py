import json
import queue
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from app import config, paths
from app.main import Controller
from app.settings_bridge import NativeSettings


class ToolTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name in ("base_dir", "models_dir"):
            self.enterContext(patch.object(paths, name, return_value=root))
        self.enterContext(patch.object(paths, "user_dir", return_value=root / "user"))
        for name in ("model.int8.onnx", "tokens.txt"):
            (root / name).touch()
        self.path = root / "dict.txt"
        self.path.write_bytes("# 私人注释\r\nAcme\r\n".encode("utf-8-sig"))
        self.events = queue.Queue()
        c = self.c = Mock(state="idle", capturing_key=False, lexicon_path=self.path, last_dictation="原文")
        c.cfg = dict(config.DEFAULTS, model_dir=str(root))
        c.post = lambda event, data: self.events.put((event, data))
        c.reload_dict = lambda: Controller.reload_dict(c)
        c.archive.stats.return_value = (0, 0)
        self.bridge = NativeSettings(c)
        self.bridge.devices = [("默认", None)]
        self.proc = self.bridge.process = Mock()
        self.proc.poll.return_value = None
        self.addCleanup(self.bridge.close)
        self.assertTrue(self.send("manage_words", dict_location="portable")["ok"])

    def send(self, action, **values):
        self.proc.stdin.reset_mock()
        request = dict(protocol=3, action=action, settings=values)
        self.bridge.handle("settings_request", self.proc, request)
        if self.bridge.busy:
            event, payload = self.events.get(timeout=3)
            self.bridge.handle(event, *payload)
        return json.loads(self.proc.stdin.write.call_args.args[0])

    def test_add_edit_delete_and_clear(self):
        original = self.path.read_bytes()
        for word in ("", " #忽略", "两个\n词条", "空=>", "Acme", "|abc"):
            self.assertFalse(self.send("words_add", word=word)["ok"])
        self.assertEqual(original, self.path.read_bytes())
        self.send("words_add", word="鲸围 => 鲸尾")
        self.assertEqual(self.c.lexicon.apply("鲸围"), "鲸尾")
        self.send("words_edit", row=1, word="Luna|lu na")
        self.assertEqual(self.c.lexicon.apply("露娜"), "Luna")
        self.assertIn("question", self.send("words_delete", row=1))
        self.send("dismiss")
        self.assertFalse(self.send("accept")["ok"])
        self.assertEqual(len(self.c.lexicon.entries), 2)
        self.send("words_delete", row=1)
        self.send("accept")
        self.assertEqual(original, self.path.read_bytes())
        self.assertIn("question", self.send("words_clear"))
        self.send("accept")
        self.assertEqual(self.path.read_bytes(), "# 私人注释\r\n".encode("utf-8-sig"))
        self.c.apply_settings.assert_not_called()

    def test_import_preview_pagination_and_stale_file(self):
        original = self.path.read_bytes()
        source = self.path.with_name("terms.tsv")
        source.write_text("Acme\n错=>正\n读|du\n" + "".join(f"词{i}\t100\n" for i in range(12)), encoding="utf-16")
        preview = self.send("words_import", file=str(source))
        self.assertIn("新增 12 条，跳过 3 条", preview["message"])
        self.assertEqual(original, self.path.read_bytes())
        source.write_text("变更后", encoding="utf-8")
        page = self.send("accept")["patch"]["words"]
        self.assertEqual(page["rows"], ["词11"])
        self.assertEqual(self.send("words_prev")["patch"]["words"]["page"], 0)
        self.assertIn("question", self.send("words_clear"))
        self.path.write_bytes(b"External")
        self.assertFalse(self.send("accept")["ok"])
        self.assertEqual(self.path.read_bytes(), b"External")

    def test_switch_and_merge_require_explicit_decision(self):
        target = paths.dict_path("user")
        values = dict(self.bridge._snapshot(), dict_location="user")
        self.assertFalse(self.send("manage_words", **values)["ok"])
        for action in ("dismiss", "switch_only", "accept"):
            self.assertTrue(self.send("apply", **values)["merge"])
            self.assertFalse(target.exists())
            reply = self.send(action)
            if action == "dismiss":
                self.c.apply_settings.assert_not_called()
                continue
            self.assertTrue(reply["ok"])
            call = self.c.apply_settings.call_args
            self.assertTrue(call.args[0]["dict_location_explicit"])
            if action == "switch_only":
                self.assertIsNone(call.kwargs["merge"])
            else:
                call.kwargs["merge"].apply()
                self.assertEqual(target.read_text(encoding="utf-8"), "Acme\n")

    def test_review_uses_snapshot_and_invalidates_after_apply(self):
        self.assertNotIn("原文", str(self.bridge._snapshot()))
        self.assertEqual(self.send("review")["patch"]["review"]["source"], "原文")
        self.c.last_dictation = "新的听写"
        self.assertEqual(self.send("generate", task="none")["patch"]["review_result"], "原文")
        self.assertFalse(self.send("review_task", task="strict")["patch"]["review"]["enabled"])
        self.assertFalse(self.send("generate", task="strict")["ok"])
        self.assertTrue(self.send("apply", **self.bridge._snapshot())["ok"])
        self.assertFalse(self.send("generate", task="none")["ok"])
