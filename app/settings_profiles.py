"""听写方案和文字整理服务的草稿。只有主程序应用设置时才写入凭据。"""
from __future__ import annotations

import re
import uuid
from urllib.parse import urlsplit

from . import cleanup, envfile, llm, online_asr as api


def _text(values, field, default=""):
    value = values.get(field, default)
    if not isinstance(value, str) or "\0" in value:
        raise ValueError("请检查设置中的文字和路径。")
    return value.strip()


def _flag(values, field, default=None):
    value = values.get(field, default)
    if type(value) is not bool:
        raise ValueError("无法读取选项，请重新打开设置。")
    return value


def _secret(values, field):
    key = _text(values, field)
    if key and (not key.isascii() or not key.isprintable() or " " in key):
        raise ValueError("请检查 API Key 中是否有空格或换行。")
    return key


def _profiles(cfg):
    return {p["id"]: p for p in (api.LOCAL, *cfg.get("asr_profiles", []))}


def _public_url(url):
    """手写旧配置中的地址可能夹带登录信息或查询令牌，不回显这类地址。"""
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    if parts.username is not None or parts.query or parts.fragment:
        return ""
    return url


def _profile_snapshot(p, cfg):
    try:
        has_key = bool(api.credential(p)) if p["kind"] != "local" else False
    except ValueError:
        has_key = False
    return dict(id=p["id"], name=p.get("name", ""), kind=p["kind"],
                folder=p.get("folder", ""), region=p.get("region", "北京"),
                workspace=p.get("workspace", ""), url=_public_url(p.get("url", "http://127.0.0.1:8000/v1")),
                model=p.get("model", ""), key="", has_key=has_key,
                fallback=p.get("fallback", True), keep_dialect=p.get("keep_dialect", False),
                online_hotwords_enabled=p.get("online_hotwords_enabled") is True,
                online_hotwords=p.get("online_hotwords", ""),
                **cleanup.options(p, cfg))


def _provider(cfg):
    provider = (cfg.get("llm_provider") or "auto").strip().lower()
    return llm.PROVIDER_ALIASES.get(provider, provider)


def _service_has_key(cfg, provider):
    if provider == "qwen":
        ref = cfg.get("llm_qwen_ref", "")
        if not isinstance(ref, str) or not re.fullmatch(r"CETOURA_LLM_[0-9A-F]{32}", ref):
            return False
    elif provider in ("deepseek", "opencode-go"):
        ref = cfg.get("llm_key_ref") or llm.PROVIDERS[provider]["key_ref"]
    else:
        return False
    return bool(llm.resolve_api_key(ref)[0])


def snapshot(cfg):
    """显式列出设置窗口能读到的字段。密钥与引用都留在主进程。"""
    active = api.active(cfg)
    provider = _provider(cfg)
    return dict(asr_active=active["id"], asr_profiles=[_profile_snapshot(p, cfg) for p in _profiles(cfg).values()],
                smart_slots=_slots(cfg.get("smart_slots", [])),
                provider=provider, llm_key="", llm_has_key=_service_has_key(cfg, provider),
                llm_model=cfg.get("llm_model") or "", llm_prompt_custom=cfg.get("llm_prompt_custom") or "",
                llm_local_url=_public_url(cfg.get("llm_local_url") or llm.PROVIDERS["local"]["endpoint"]),
                llm_local_model=cfg.get("llm_local_model") or "", llm_workspace=cfg.get("llm_workspace") or "",
                llm_region=cfg.get("llm_region") or "北京", llm_timeout=int(cfg.get("llm_timeout") or 8),
                llm_qwen_model=cfg.get("llm_qwen_model") or llm.PROVIDERS["qwen"]["model"],
                **cleanup.options(active, cfg))


def _slots(slots):
    if not isinstance(slots, list) or len(slots) > 3:
        raise ValueError("请检查智能整理预设。")
    return [cleanup.smart_options(s) if s is not None else None for s in slots]


def _profile(row, old, *, validate):
    ident, kind = _text(row, "id"), _text(row, "kind")
    if not old:
        if not ident.startswith("new-") or not ident[4:]:
            raise ValueError("无法识别听写方案，请重新打开设置。")
        ident = uuid.uuid4().hex
    p = dict(id=ident, kind=kind, name=_text(row, "name"))
    key = _secret(row, "key")
    if ident == "local" and p != api.LOCAL:
        raise ValueError("不能更改默认方案的名称和引擎。")
    if kind == "local":
        if key:
            raise ValueError("本地听写无需 API Key。")
        if ident != "local":
            p["folder"] = _text(row, "folder")
            if validate and not p["folder"]:
                raise ValueError("请选择本地模型目录。")
        return p, {}

    p["fallback"] = _flag(row, "fallback", True)
    if kind in api.BAILIAN_KINDS:
        p.update(region=_text(row, "region", "北京"), workspace=_text(row, "workspace"),
                 keep_dialect=kind != "funasr" and _flag(row, "keep_dialect", False))
        address = ("region", "workspace")
        if kind == "qwen_stream":
            p.update(online_hotwords_enabled=_flag(row, "online_hotwords_enabled", False),
                     online_hotwords=_text(row, "online_hotwords"))
            if validate:
                api.stream_vocabulary(p)
        if validate or key or p["workspace"]:
            api.endpoint(p)
    elif kind == "openai":
        p.update(url=_text(row, "url"), model=_text(row, "model"))
        address = ("url",)
        if not p["model"].isprintable():
            raise ValueError("请检查转写模型 ID。")
        if validate or key:
            api.endpoint(p)
        elif p["url"]:
            # 未完成的草稿可暂缺模型名，仍用实际转写接口的规则检查地址。
            api.endpoint(dict(p, model=p["model"] or "_"))
    else:
        raise ValueError("请选择听写引擎。")
    if key:
        p["key_ref"] = "CETOURA_ASR_" + uuid.uuid4().hex.upper()
        return p, {p["key_ref"]: key}
    # 只有同一方案、同一服务和同一地址能沿用主程序保存的引用。
    same_service = (kind == old.get("kind") or
                    kind in api.BAILIAN_KINDS and old.get("kind") in api.BAILIAN_KINDS)
    if (same_service and all(p[k] == old.get(k) for k in address)
            and (kind != "openai" or p["url"])
            and isinstance(old.get("key_ref"), str) and re.fullmatch(r"CETOURA_ASR_[0-9A-F]{32}", old["key_ref"])):
        p["key_ref"] = old["key_ref"]
    if validate and kind in api.BAILIAN_KINDS and not p.get("key_ref"):
        raise ValueError("请填写当前地域和业务空间的听写 API Key。")
    return p, {}


def _rows(values):
    rows = values.get("asr_profiles")
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError("无法读取听写方案。")
    return rows


def prepare_probe(cfg, values):
    """只检查待测方案，不要求其它方案和文字整理服务已填好。"""
    ident = _text(values, "asr_active")
    rows = [row for row in _rows(values) if row.get("id") == ident]
    if len(rows) != 1:
        raise ValueError("请选择要测试的听写方案。")
    p, keys = _profile(rows[0], _profiles(cfg).get(ident, {}), validate=True)
    return p, keys.get(p.get("key_ref"))


def prepare_service(cfg, values, *, validate=True):
    """仅准备整理服务设置，供主程序在本地检查。"""
    provider = _text(values, "provider")
    if provider not in ("auto", *llm.PROVIDERS):
        raise ValueError("请选择整理服务商。")
    timeout = values.get("llm_timeout")
    if type(timeout) is not int or not 3 <= timeout <= 30:
        raise ValueError("整理超时应为 3 到 30 秒。")
    result = dict(cfg, llm_provider="" if provider == "auto" else provider,
                  llm_timeout=timeout, llm_prompt_custom=_text(values, "llm_prompt_custom"),
                  llm_model=_text(values, "llm_model"), llm_local_model=_text(values, "llm_local_model"),
                  llm_local_url=_text(values, "llm_local_url"))
    if provider != _provider(cfg):
        # 手写配置中的覆盖项只属于原来的服务商。
        result.pop("llm_key_ref", None)
        result.pop("llm_endpoint", None)
    if provider == "local" and not validate and result["llm_local_url"]:
        # 手动整理关闭时也只接受本机地址。允许先留空模型名。
        llm.PostEditor(dict(result, llm_enabled=False, llm_task="format"))
    key = _secret(values, "llm_key")
    if provider == "qwen":
        result.update(llm_region=_text(values, "llm_region", "北京"),
                      llm_workspace=_text(values, "llm_workspace"),
                      llm_qwen_model=_text(values, "llm_qwen_model"))
        if validate or key or result["llm_workspace"]:
            envfile.bailian_host(result["llm_workspace"], result["llm_region"])
        if key:
            result["llm_qwen_ref"] = "CETOURA_LLM_" + uuid.uuid4().hex.upper()
            return result, {result["llm_qwen_ref"]: key}
        if (_provider(cfg) != "qwen" or result["llm_workspace"] != cfg.get("llm_workspace")
                or result["llm_region"] != cfg.get("llm_region", "北京")):
            result.pop("llm_qwen_ref", None)
        ref = result.get("llm_qwen_ref")
        if validate and (not isinstance(ref, str) or not re.fullmatch(r"CETOURA_LLM_[0-9A-F]{32}", ref)):
            raise ValueError("请填写该工作空间的文字整理 API Key。")
    elif key:
        if provider not in ("deepseek", "opencode-go"):
            raise ValueError("请先选择要保存 API Key 的服务商。")
        if result.get("llm_key_ref") or result.get("llm_endpoint"):
            raise ValueError("使用自定义服务时，请直接在 .env 中配置密钥。")
        return result, {llm.PROVIDERS[provider]["key_ref"]: key}
    return result, {}


def prepare(cfg, values, *, validate=True):
    previous = _profiles(cfg)
    profiles, keys = [], {}
    seen, names = set(), set()
    active = None
    for row in _rows(values):
        ident = _text(row, "id")
        p, pending = _profile(row, previous.get(ident, {}), validate=validate)
        if ident in seen or not p["name"] or p["name"] in names:
            raise ValueError("请输入未被使用的听写方案名称。")
        seen.add(ident)
        names.add(p["name"])
        options = row
        if ident == values.get("asr_active"):
            active = p
            options = values
        mode = options.get("cleanup")
        pauses, repeats = _flag(options, "pauses"), _flag(options, "repeats")
        if validate and mode == "local" and not (pauses or repeats):
            raise ValueError("自然听写请至少保留一项清理规则，或切换到原文。")
        cleanup.select(p, mode, pauses, repeats)
        p["context"] = _flag(options, "context", True)
        p["smart"] = cleanup.smart_options(options.get("smart", {}))
        if mode == "api" and p["smart"]["task"] == "points":
            raise ValueError("提取要点可能省略细节，请改用手动预览。")
        for field in cleanup.FORMAT_KEYS:
            p[field] = _flag(options, field, cfg.get(field, field == "normalize_cjk_spaces"))
        profiles.append(p)
        keys.update(pending)
    if not active or "local" not in seen:
        raise ValueError("请保留本地默认方案，并选择听写方案。")
    smart = active["edit_mode"] in ("api", "preview")
    check = validate and (cfg.get("llm_enabled") or smart)
    result, pending = prepare_service(cfg, values, validate=check)
    result.update(asr_profiles=profiles, asr_active=active["id"], smart_slots=_slots(values.get("smart_slots", [])))
    if validate:
        if active.get("folder") and not api.local_files(result):
            raise ValueError("本地目录缺少模型文件或 tokens.txt。")
        if active.get("key_ref") and active["key_ref"] not in keys and not api.credential(active):
            raise ValueError("请重新填写听写 API Key。")
        if smart and not result["llm_provider"]:
            raise ValueError("请在「整理服务」明确选择本机模型或在线服务。")
        if check and not pending and not llm.PostEditor(dict(result, llm_enabled=True, llm_task="format")).available():
            raise ValueError("请检查整理服务的模型名称和 API Key。")
    return result, keys | pending
