"""仅使用临时目录和虚构的密钥，不调用网络服务。"""
from copy import deepcopy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app import cleanup, config, envfile, llm, online_asr as api
from app.settings_profiles import prepare, prepare_probe, prepare_service, snapshot


class ProfileTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        for mock in (patch.dict(os.environ, {}, clear=True),
                     patch.object(envfile, "env_path", return_value=self.root / ".env"),
                     patch.object(llm, "read_credentials_refs", return_value={})):
            mock.start()
            self.addCleanup(mock.stop)
        self.cfg = dict(config.DEFAULTS)
        self.data = snapshot(self.cfg)
        self.row = dict(self.data["asr_profiles"][0], id="new-one", name="千问听写",
                        kind="qwen", workspace="ws-demo", keep_dialect=True, key="dummy-asr")
        self.data["asr_profiles"].append(self.row)
        self.data.update(asr_active="new-one", cleanup="local", pauses=False, repeats=True)

    def test_fallback_is_scoped_to_each_online_profile(self):
        self.data["asr_profiles"].append(dict(self.row, id="new-two", name="另一方案", fallback=False))
        cfg, keys = prepare(self.cfg, self.data)
        envfile.upsert(keys)
        values = snapshot(cfg)
        saved = deepcopy(cfg["asr_profiles"][2])
        values["asr_profiles"][1]["fallback"] = False
        updated, _ = prepare(cfg, values)
        self.assertFalse(updated["asr_profiles"][1]["fallback"])
        self.assertEqual(updated["asr_profiles"][2], saved)

    def test_message_saved_independently(self):
        self.row.update(kind="qwen_message")
        cfg, keys = prepare(self.cfg, self.data)
        envfile.upsert(keys)
        self.assertEqual(api.live_parameters(api.active(cfg)), dict(
            keep_dialect=True, intermediate_result_enabled=False, disfluency_removal_enabled=False))
        data = snapshot(cfg)
        row = data["asr_profiles"][1]
        row.update(intermediate_result_enabled=True, disfluency_removal_enabled=True,
                   near_field=True, live_language="ja", live_silence="1800")
        changed, updates = prepare(cfg, data)
        self.assertFalse(updates)
        self.assertEqual(snapshot(changed)["asr_profiles"][1], row)
        for field, bad in (("live_language", "secret"), ("live_silence", "-1"),
                           ("disfluency_removal_enabled", 1), ("intermediate_result_enabled", "yes")):
            with self.assertRaises(ValueError):
                prepare(cfg, dict(data, asr_profiles=[data["asr_profiles"][0], dict(row, **{field: bad})]))
        row["kind"] = "qwen_stream"
        other, _ = prepare(cfg, data)
        self.assertNotIn("disfluency_removal_enabled", api.active(other))

    def test_save_reopen_and_delete(self):
        self.data.update(provider="qwen", llm_workspace="ws-text", llm_key="dummy-text", cleanup="api")
        before = deepcopy(self.data)
        cfg, keys = prepare(self.cfg, self.data)
        self.assertEqual(self.data, before)
        self.assertEqual(self.cfg, config.DEFAULTS)
        self.assertFalse(envfile.env_path().exists())
        row = api.active(cfg)
        self.assertFalse(row["id"].startswith("new-"))
        self.assertTrue(row["keep_dialect"])
        self.assertTrue(row["polish"])
        self.assertEqual(keys, {row["key_ref"]: "dummy-asr", cfg["llm_qwen_ref"]: "dummy-text"})
        self.assertNotIn("dummy-", json.dumps(cfg))

        envfile.upsert(keys)
        data = snapshot(cfg)
        self.assertTrue(data["asr_profiles"][1]["has_key"])
        self.assertTrue(data["llm_has_key"])
        for forbidden in ("key_ref", "llm_qwen_ref", *keys, *keys.values()):
            self.assertNotIn(forbidden, json.dumps(data))
        self.assertEqual(prepare(cfg, data), (cfg, {}))
        data["asr_profiles"].pop()
        data.update(asr_active="local", cleanup="off")
        saved, pending = prepare(cfg, data)
        self.assertFalse(pending)
        envfile.remove_asr_keys(cfg, saved)
        self.assertEqual(envfile.read(), {cfg["llm_qwen_ref"]: "dummy-text"})

    def test_online_terms_round_trip_only_in_selected_profile(self):
        self.cfg.update(qwen_hotwords="本地词", model_dir=str(self.root))
        self.data["asr_profiles"][0]["qwen_hotwords"] = "本地词"
        self.row.update(kind="qwen_stream", online_hotwords_enabled=True,
                        online_hotwords="云棉、澜霁,云棉，Demo Service")
        self.data.update(cleanup="raw", qwen_hotwords="当前本地词")
        self.data["asr_profiles"].append(dict(self.row, name="另一个", id="new-two",
                                              online_hotwords="其它方案", online_hotwords_enabled=False,
                                              qwen_hotwords="本地词"))
        cfg, keys = prepare(self.cfg, self.data)
        envfile.upsert(keys)
        with patch("app.paths.base_dir", return_value=self.root), patch(
                "app.paths.dsh_model_candidates", return_value=[self.root] * 2):
            config.save(cfg)
            cfg = config.load()
        self.assertEqual(api.active(cfg)["edit_mode"], "raw")
        self.assertEqual(cfg["qwen_hotwords"], "当前本地词")
        self.assertEqual(api.stream_vocabulary(api.active(cfg)), {"云棉": 4, "澜霁": 4, "Demo Service": 4})
        data = snapshot(cfg)
        data["asr_active"] = data["asr_profiles"][2]["id"]
        other, _ = prepare(cfg, data)
        self.assertEqual(api.stream_vocabulary(api.active(other)), {})
        self.assertEqual(api.active(other)["online_hotwords"], "其它方案")
        self.assertEqual(other["qwen_hotwords"], "本地词")

    def test_switch_reopen_and_cancel_independent_services_and_rules(self):
        local = self.data["asr_profiles"][0]
        local.update(provider="local", llm_local_model="offline", cleanup="local",
                     pauses=True, repeats=False, qwen_hotwords="山泉， 林间", trim_period=True)
        self.data.update(provider="qwen", llm_workspace="ws-text", llm_key="test-text",
                         llm_qwen_model="remote-model", cleanup="preview", qwen_hotwords="另一组")
        self.data["smart"] = dict(self.data["smart"], custom="专用要求")
        with patch.object(llm.PostEditor, "_request", side_effect=AssertionError("offline")):
            cfg, pending = prepare(self.cfg, self.data)
            envfile.upsert(pending)
            saved = deepcopy(cfg)
            draft = snapshot(cfg)
            draft.update(asr_active="local")
            result, keys = prepare(cfg, draft)
            self.assertFalse(keys)
            self.assertEqual(saved, cfg)
            self.assertEqual(result["qwen_hotwords"], "山泉,林间")
            self.assertTrue(result["trim_period"])
            self.assertEqual(api.active(result)["edit_mode"], "local")
            self.assertEqual(api.active(result)["smart"]["custom"], "")
            self.assertEqual(result["llm_qwen_ref"], cfg["llm_qwen_ref"])
            self.assertEqual(result["llm_provider"], "local")
            result.update(model_dir=str(self.root))
            with patch("app.paths.base_dir", return_value=self.root), patch(
                    "app.paths.dsh_model_candidates", return_value=[self.root] * 2):
                config.save(result)
                result = config.load()
            editor = llm.PostEditor(dict(result, llm_enabled=True, llm_task="format"))
            self.assertEqual((editor.provider, editor.model, editor.key_ref), ("local", "offline", ""))
            back, keys = prepare(result, dict(snapshot(result), asr_active=cfg["asr_active"]))
            self.assertFalse(keys)
            self.assertEqual(back["llm_provider"], "qwen")
            self.assertEqual(api.active(back)["smart"]["custom"], "专用要求")
            self.assertEqual(back["qwen_hotwords"], "另一组")
            editor = llm.PostEditor(dict(back, llm_enabled=True, llm_task="format"))
            self.assertEqual((editor.model, editor._resolve_key()), ("remote-model", "test-text"))
            self.assertEqual(envfile.read(), pending)

    def test_service_drafts_are_saved_once_and_never_used_for_other_probes(self):
        self.data.update(provider="deepseek", llm_key="deepseek-text",
                         service_keys={"qwen": "qwen-text", "opencode-go": "opencode-text"},
                         llm_workspace="ws-test", cleanup="api")
        _, selected = prepare_service(self.cfg, self.data)
        self.assertEqual(selected, {"DEEPSEEK_API_KEY": "deepseek-text"})
        cfg, pending = prepare(self.cfg, self.data)
        self.assertEqual(pending[cfg["llm_qwen_ref"]], "qwen-text")
        self.assertEqual(pending["OPENCODE_GO_API_KEY"], "opencode-text")
        self.assertEqual(pending["DEEPSEEK_API_KEY"], "deepseek-text")
        self.assertFalse(envfile.env_path().exists())
        for key in pending.values():
            self.assertNotIn(key, json.dumps(cfg))
        for invalid in ({"unexpected": "secret"}, {"deepseek": "second"}, {"qwen": "bad key"}):
            with self.assertRaises(ValueError):
                prepare(self.cfg, dict(self.data, service_keys=invalid))
        with self.assertRaises(ValueError):
            prepare(self.cfg, dict(self.data, llm_key=""))

    def test_copy_reuses_saved_asr_reference_only_at_the_original_service(self):
        cfg, pending = prepare(self.cfg, self.data)
        envfile.upsert(pending)
        data = snapshot(cfg)
        source = data["asr_profiles"][1]
        copy = dict(source, name="副本", copy_from=source["id"], id="new-copy")
        data["asr_profiles"].append(copy)
        data["asr_active"] = copy["id"]
        updated, keys = prepare(cfg, data)
        self.assertFalse(keys)
        self.assertEqual(api.active(updated)["key_ref"], api.active(cfg)["key_ref"])
        self.assertNotIn("copy_from", json.dumps(updated))
        reopened = snapshot(updated)
        reopened["asr_profiles"].pop(1)
        remaining, _ = prepare(updated, reopened)
        envfile.remove_asr_keys(updated, remaining)
        self.assertEqual(api.credential(api.active(remaining)), "dummy-asr")
        copy.update(workspace="ws-changed")
        with self.assertRaises(ValueError):
            prepare_probe(cfg, data)
        with self.assertRaises(ValueError):
            prepare(cfg, data)
        copy.update(kind="openai", url="http://127.0.0.1:8000/v1", model="example")
        self.assertNotIn("key_ref", prepare_probe(cfg, data)[0])

    def test_legacy_service_defaults_and_custom_route_survive_switch(self):
        cfg = dict(self.cfg, llm_provider="deepseek-api", llm_model="custom",
                   llm_endpoint="https://example.com/v1", llm_key_ref="CUSTOM_REF",
                   qwen_hotwords="原词", asr_active="local",
                   asr_profiles=[dict(api.LOCAL), dict(api.LOCAL, id="second", name="另一个")])
        data = snapshot(cfg)
        for profile in data["asr_profiles"]:
            self.assertEqual(profile["provider"], "deepseek")
            self.assertEqual(profile["llm_model"], "custom")
            self.assertEqual(profile["qwen_hotwords"], "原词")
        data.update(provider="local", llm_local_model="offline")
        saved, _ = prepare(cfg, data)
        self.assertNotIn("llm_endpoint", saved)
        self.assertNotIn("CUSTOM_REF", json.dumps(snapshot(saved)))
        again = cleanup.activate_profile(dict(saved, asr_active="second"))
        self.assertEqual(again["llm_provider"], "deepseek")
        self.assertEqual(again["llm_endpoint"], cfg["llm_endpoint"])
        self.assertEqual(again["llm_key_ref"], cfg["llm_key_ref"])
        with self.assertRaises(ValueError):
            prepare(saved, dict(snapshot(saved), service_keys={"deepseek": "incorrect"}))

    def test_inactive_local_hotwords_are_checked_without_network_access(self):
        self.data["asr_profiles"][0]["qwen_hotwords"] = "词" * 86
        with self.assertRaisesRegex(ValueError, "256"):
            prepare(self.cfg, self.data)

    def test_unknown_provider_is_repairable_without_falling_back_to_network(self):
        for provider in ("uninstalled", "  ", 123):
            with self.subTest(provider=provider), patch.object(llm, "detect_provider", side_effect=AssertionError):
                cfg = dict(self.cfg, llm_provider=provider)
                data = snapshot(cfg)
                self.assertEqual(data["provider"], "unavailable")
                with self.assertRaises(ValueError):
                    prepare(cfg, data)
                with self.assertRaises(ValueError):
                    llm.PostEditor(dict(cfg, llm_enabled=True, llm_task="format"))
                data.update(provider="local", llm_local_model="offline")
                result, _ = prepare(cfg, data)
                self.assertEqual(result["llm_provider"], "local")

    def test_saved_service_remains_visible_after_all_profiles_select_local(self):
        data = dict(snapshot(self.cfg), provider="local", service_keys={"deepseek": "new-key"})
        cfg, keys = prepare(self.cfg, data)
        envfile.upsert(keys)
        reopened = snapshot(cfg)
        self.assertFalse(reopened["llm_has_key"])
        self.assertEqual(reopened["configured_services"], ["deepseek"])
        self.assertNotIn("new-key", json.dumps(reopened))

    def test_auto_custom_endpoint_never_inherits_a_builtin_service_key(self):
        cfg = dict(self.cfg, llm_endpoint="https://example.com/v1", llm_provider="")
        saved, pending = prepare_service(cfg, dict(snapshot(cfg), provider="deepseek", llm_key="official"))
        envfile.upsert(pending)
        restored, _ = prepare_service(saved, dict(snapshot(saved), provider="auto"))
        self.assertEqual(restored["llm_endpoint"], cfg["llm_endpoint"])
        restored.update(llm_enabled=True, llm_task="format")
        for provider in ("", "deepseek", "opencode-go"):
            for ref in ("", "DEEPSEEK_API_KEY", " opencode_go_api_key ", "CETOURA_DEEPSEEK_API_KEY",
                        "CETOURA_LLM_" + "A" * 32, "CETOURA_ASR_" + "B" * 32):
                with self.subTest(provider=provider, ref=ref):
                    data = dict(restored, llm_provider=provider, llm_key_ref=ref)
                    editor = llm.PostEditor(data)
                    self.assertFalse(editor.key_ref)
                    self.assertFalse(editor.available())
                    with patch.object(editor, "_request", side_effect=AssertionError) as request:
                        self.assertIsNone(editor._complete("合成的测试文本"))
                        request.assert_not_called()
        os.environ["INDEPENDENT"] = "isolated-key"
        editor = llm.PostEditor(dict(restored, llm_key_ref="INDEPENDENT"))
        self.assertEqual(editor._resolve_key(), "isolated-key")
        self.assertEqual(editor.endpoint, cfg["llm_endpoint"])
        official = llm.PostEditor(dict(saved, llm_enabled=True, llm_task="format"))
        self.assertEqual(official._resolve_key(), "official")

    def test_online_term_limits_and_safe_errors(self):
        self.row.update(kind="qwen_stream", online_hotwords_enabled=True)
        for value in (None, "", "隐词,,词", "隐词\n词", "隐词" * 8, "a b c d e f g h",
                      ",".join(str(i) for i in range(2001))):
            self.row["online_hotwords"] = value
            with self.assertRaises(ValueError) as error:
                prepare(self.cfg, self.data)
            self.assertNotIn("隐词", str(error.exception))
        self.row.update(online_hotwords="a b c d e f g," + "词" * 15)
        self.assertEqual(len(api.stream_vocabulary(prepare_probe(self.cfg, self.data)[0])), 2)
        self.row["online_hotwords_enabled"] = 1
        with self.assertRaises(ValueError):
            prepare(self.cfg, self.data)

    def test_probe_checks_only_selected_endpoint(self):
        self.data.update(provider="invalid", llm_timeout=0, cleanup="other")
        self.data["asr_profiles"][0]["name"] = ""
        self.row.update(name="", key_ref="DEEPSEEK_API_KEY")
        profile, secret = prepare_probe(self.cfg, self.data)
        self.assertEqual(secret, "dummy-asr")
        self.assertNotEqual(profile["key_ref"], "DEEPSEEK_API_KEY")
        self.assertFalse(envfile.env_path().exists())
        self.row.update(key="", has_key=True)
        with self.assertRaises(ValueError):
            prepare_probe(self.cfg, self.data)

    def test_legacy_secrets_and_urls_never_return_to_window(self):
        cfg = dict(self.cfg, llm_local_url="http://user:private@127.0.0.1:1234/v1",
                   llm_key="private", llm_key_ref="private", llm_qwen_ref="private",
                   asr_profiles=[dict(id="one", kind="openai", name="兼容", model="test",
                                      url="https://example.com/?token=private", key="private")])
        self.assertNotIn("private", json.dumps(snapshot(cfg)))

    def test_replace_only_the_selected_credential(self):
        self.data.update(provider="qwen", llm_workspace="ws-text", llm_key="test-text")
        cfg, keys = prepare(self.cfg, self.data)
        envfile.upsert(keys)
        data = snapshot(cfg)
        data["asr_profiles"][1]["key"] = "replacement"
        saved, pending = prepare(cfg, data)
        self.assertEqual(list(pending.values()), ["replacement"])
        self.assertEqual(saved["llm_qwen_ref"], cfg["llm_qwen_ref"])
        self.assertNotEqual(api.active(saved)["key_ref"], api.active(cfg)["key_ref"])
        self.assertEqual(envfile.read(), keys)
        envfile.upsert(pending)
        envfile.remove_asr_keys(cfg, saved)
        self.assertEqual(api.credential(api.active(saved)), "replacement")
        self.assertNotIn(api.active(cfg)["key_ref"], envfile.read())

    def test_qwen_key_is_bound_to_profile_and_region(self):
        cfg, keys = prepare(self.cfg, self.data)
        envfile.upsert(keys)
        for change in (dict(workspace="ws-next"), dict(region="新加坡"), dict(id="new-copy")):
            with self.subTest(change=change):
                data = snapshot(cfg)
                row = data["asr_profiles"][1]
                row.update(change, key_ref=api.active(cfg)["key_ref"], has_key=True)
                data.update(asr_active=row["id"])
                with self.assertRaises(ValueError):
                    prepare_probe(cfg, data)
                with self.assertRaises(ValueError):
                    prepare(cfg, data)
                draft, pending = prepare(cfg, data, validate=False)
                self.assertNotIn("key_ref", api.active(draft))
                self.assertFalse(pending)
                row["key"] = "new-test-key"
                saved, pending = prepare(cfg, data)
                self.assertNotIn(api.active(saved)["key_ref"], keys)
                self.assertEqual(list(pending.values()), ["new-test-key"])

    def test_beijing_shared_host_and_same_workspace_model_switch(self):
        self.row["workspace"] = ""
        self.data.update(provider="qwen", llm_workspace="", llm_key="dummy-text")
        cfg, keys = prepare(self.cfg, self.data)
        envfile.upsert(keys)
        self.assertTrue(api.endpoint(api.active(cfg)).startswith("https://dashscope.aliyuncs.com/"))
        for kind in ("qwen_stream", "funasr", "qwen"):
            data = snapshot(cfg)
            data["asr_profiles"][1]["kind"] = kind
            cfg, pending = prepare(cfg, data)
            self.assertEqual(pending, {})
            self.assertEqual(api.credential(api.active(cfg)), "dummy-asr")
            self.assertEqual(api.streaming(cfg), kind != "qwen")
            self.assertIn("://dashscope.aliyuncs.com/", api.endpoint(api.active(cfg)))
            for change in (dict(region="新加坡"), dict(workspace="ws-another")):
                data = snapshot(cfg)
                data["asr_profiles"][1].update(change)
                with self.assertRaises(ValueError):
                    prepare_probe(cfg, data)
        with self.assertRaises(ValueError):
            envfile.bailian_host("", "新加坡")

    def test_openai_can_run_without_credentials(self):
        cfg, keys = prepare(self.cfg, self.data)
        envfile.upsert(keys)
        data = snapshot(cfg)
        row = data["asr_profiles"][1]
        row.update(kind="openai", model="whisper", url="http://127.0.0.1:9000/v1")
        profile, secret = prepare_probe(cfg, data)
        self.assertIsNone(secret)
        self.assertNotIn("key_ref", profile)
        row["model"] = ""
        draft, _ = prepare(cfg, data, validate=False)
        self.assertNotIn("key_ref", api.active(draft))
        with self.assertRaises(ValueError):
            prepare(cfg, data)
        row["model"] = "whisper"
        row["key"] = "test-openai"
        cfg, keys = prepare(cfg, data)
        envfile.upsert(keys)
        data = snapshot(cfg)
        row = data["asr_profiles"][1]
        row.update(model="whisper-2", name="兼容服务")
        self.assertEqual(api.credential(prepare_probe(cfg, data)[0]), "test-openai")
        row.update(url="https://example.com/v1", key_ref=api.active(cfg)["key_ref"])
        self.assertNotIn("key_ref", prepare_probe(cfg, data)[0])
        for url in ("http://example.com", "https://example.com/?key=secret", "https://a:b@example.com"):
            row.update(url=url)
            with self.assertRaises(ValueError):
                prepare(cfg, data, validate=False)

    def test_local_folder_and_cleanup_are_per_profile(self):
        self.row.update(kind="local", folder=str(self.root), key="")
        with self.assertRaises(ValueError):
            prepare(self.cfg, self.data)
        for field in ("model_file", "tokens_file"):
            (self.root / self.cfg[field]).touch()
        cfg, pending = prepare(self.cfg, self.data)
        self.assertFalse(pending)
        self.assertEqual(api.local_config(cfg)["model_dir"], str(self.root))
        self.assertTrue(api.active(cfg)["clean_repeats"])
        self.assertFalse(cfg["asr_profiles"][0]["clean_repeats"])
        self.data.update(repeats=False)
        with self.assertRaises(ValueError):
            prepare(self.cfg, self.data)

    def test_reject_bad_profile_data(self):
        for change in (dict(name=" "), dict(name=api.LOCAL["name"]), dict(id="local"),
                       dict(kind="invalid"), dict(keep_dialect=1), dict(fallback="false"),
                       dict(key="test\nBAD=yes"), dict(key="test space"), dict(key=[])):
            with self.subTest(change=change), self.assertRaises(ValueError):
                data = deepcopy(self.data)
                data["asr_profiles"][1].update(change)
                prepare(self.cfg, data)
        self.data["asr_profiles"].pop(0)
        with self.assertRaises(ValueError):
            prepare(self.cfg, self.data)

    def test_service_key_binding_and_custom_overrides(self):
        self.data.update(provider="qwen", llm_key="test-text", llm_workspace="ws-one")
        cfg, keys = prepare_service(self.cfg, self.data)
        self.assertEqual(list(keys.values()), ["test-text"])
        for change in (dict(llm_workspace="ws-other"), dict(llm_region="新加坡")):
            with self.assertRaises(ValueError):
                prepare_service(cfg, dict(snapshot(cfg), **change))
        cfg = dict(self.cfg, llm_provider="deepseek", llm_key_ref="CUSTOM_REF",
                   llm_endpoint="https://example.com/v1")
        with self.assertRaises(ValueError):
            prepare_service(cfg, dict(snapshot(cfg), llm_key="test-custom"))
        data = dict(snapshot(cfg), provider="opencode-go", llm_key="test-other")
        saved, keys = prepare_service(cfg, data)
        self.assertNotIn("llm_key_ref", saved)
        self.assertNotIn("llm_endpoint", saved)
        self.assertEqual(keys, {"OPENCODE_GO_API_KEY": "test-other"})
        self.assertNotIn("test-other", json.dumps(saved))

    def test_service_only_required_when_enabled(self):
        for provider in ("local", "qwen", "deepseek"):
            data = dict(self.data, provider=provider)
            prepare(self.cfg, data)
            with self.assertRaises(ValueError):
                prepare(dict(self.cfg, llm_enabled=True), data)
            with self.assertRaises(ValueError):
                prepare(self.cfg, dict(data, cleanup="api"))
        with self.assertRaises(ValueError):
            prepare(self.cfg, dict(self.data, cleanup="api"))
        data = dict(self.data, provider="local", cleanup="api", llm_local_model="model")
        prepare(self.cfg, data)
        with self.assertRaises(ValueError):
            prepare(self.cfg, dict(data, llm_local_url="https://example.com/v1"))
        with self.assertRaises(ValueError):
            prepare(self.cfg, dict(data, cleanup="off", llm_local_url="https://example.com/v1"))
        for change in (dict(llm_timeout=31), dict(llm_timeout=True), dict(provider="other"),
                       dict(provider="deepseek", llm_key="test\nBAD=yes")):
            with self.assertRaises(ValueError):
                prepare(self.cfg, dict(data, **change))
