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
                live_language=p.get("live_language", ""), live_silence=p.get("live_silence", ""),
                near_field=p.get("near_field") is True,
                disfluency_removal_enabled=p.get("disfluency_removal_enabled") is True,
                intermediate_result_enabled=p.get("intermediate_result_enabled") is True,
                online_hotwords_enabled=p.get("online_hotwords_enabled") is True,
                online_hotwords=p.get("online_hotwords", ""),
                qwen_hotwords=p.get("qwen_hotwords", cfg.get("qwen_hotwords") or ""),
                **_service_options(p, cfg, snapshot_only=True),
                **cleanup.options(p, cfg))


def _service_options(values, cfg, *, snapshot_only=False):
    provider = values.get("provider", llm.provider_name(cfg))
    if provider not in ("auto", *llm.PROVIDERS):
        if not snapshot_only:
            raise ValueError("请选择整理服务商。")
        provider = "unavailable"
    models = {field: _text(values, field, cfg.get(field) or "") for field in cleanup.MODEL_FIELDS}
    models["llm_qwen_model"] = models["llm_qwen_model"] or llm.PROVIDERS["qwen"]["model"]
    return dict(provider=provider, **models)


def _service_has_key(cfg, provider):
    if provider == "qwen":
        ref = cfg.get("llm_qwen_ref", "")
        if not isinstance(ref, str) or not re.fullmatch(r"CETOURA_LLM_[0-9A-F]{32}", ref):
            return False
    elif provider in ("deepseek", "opencode-go"):
        service = dict(cfg)
        llm.select_provider(service, provider)
        if llm.provider_name(cfg) == provider and cfg.get("dsh_credentials"):
            return llm.PostEditor(dict(service, llm_enabled=True, llm_task="format")).available()
        ref = llm.service_key_ref(service, provider)
    else:
        return False
    return bool(llm.resolve_api_key(ref)[0])


def snapshot(cfg):
    """显式列出设置窗口能读到的字段。密钥与引用都留在主进程。"""
    active = api.active(cfg)
    profiles = [_profile_snapshot(p, cfg) for p in _profiles(cfg).values()]
    service = _service_options(active, cfg, snapshot_only=True)
    ready = [provider for provider in llm.PROVIDERS if _service_has_key(cfg, provider)]
    return dict(asr_active=active["id"], asr_profiles=profiles,
                smart_slots=_slots(cfg.get("smart_slots", [])),
                **service, llm_key="", llm_has_key=service["provider"] in ready,
                configured_services=ready, llm_prompt_custom=cfg.get("llm_prompt_custom") or "",
                llm_local_url=_public_url(cfg.get("llm_local_url") or llm.PROVIDERS["local"]["endpoint"]),
                llm_workspace=cfg.get("llm_workspace") or "",
                llm_region=cfg.get("llm_region") or "北京", llm_timeout=int(cfg.get("llm_timeout") or 8),
                **cleanup.options(active, cfg))


def _slots(slots):
    if not isinstance(slots, list) or len(slots) > 3:
        raise ValueError("请检查智能整理预设。")
    return [cleanup.smart_options(s) if s is not None else None for s in slots]


def _profile(row, previous, *, validate):
    ident, kind = _text(row, "id"), _text(row, "kind")
    old = previous.get(ident)
    if not old:
        if not ident.startswith("new-") or not ident[4:]:
            raise ValueError("无法识别听写方案，请重新打开设置。")
        # 复制仅能指定已保存的来源方案，不能从设置进程接收凭据引用。
        old = previous.get(_text(row, "copy_from"), {})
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
        return p, {}

    p["fallback"] = _flag(row, "fallback", True)
    if kind in api.BAILIAN_KINDS:
        p.update(region=_text(row, "region", "北京"), workspace=_text(row, "workspace"),
                 keep_dialect=kind != "funasr" and _flag(row, "keep_dialect", False))
        if kind in api.QWEN_LIVE:
            if kind == "qwen_message":
                for option in ("disfluency_removal_enabled", "intermediate_result_enabled"):
                    p[option] = _flag(row, option, False)
            for field in ("live_language", "live_silence"):
                if value := _text(row, field):
                    p[field] = value
            if _flag(row, "near_field", False):
                p["near_field"] = True
            api.live_parameters(p)
            p.update(online_hotwords_enabled=_flag(row, "online_hotwords_enabled", False),
                     online_hotwords=_text(row, "online_hotwords"))
            if validate:
                api.stream_vocabulary(p)
        if validate or key or p["workspace"]:
            api.endpoint(p)
    elif kind == "openai":
        p.update(url=_text(row, "url"), model=_text(row, "model"))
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
    if (api.same_service(p, old)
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
    p, keys = _profile(rows[0], _profiles(cfg), validate=True)
    return p, keys.get(p.get("key_ref"))


def prepare_service(cfg, values, *, validate=True, apply_all=False):
    """连接测试只使用选中的服务。应用时合并按服务暂存的密钥。"""
    selection = _service_options(values, cfg)
    provider = selection.pop("provider")
    timeout = values.get("llm_timeout")
    if type(timeout) is not int or not 3 <= timeout <= 30:
        raise ValueError("整理超时应为 3 到 30 秒。")
    result = dict(cfg, **selection, llm_timeout=timeout, llm_prompt_custom=_text(values, "llm_prompt_custom"),
                  llm_local_url=_text(values, "llm_local_url"))
    llm.select_provider(result, provider)
    if (apply_all or provider == "local") and result["llm_local_url"]:
        # 非当前方案的本机服务也只能指向本机。
        llm.PostEditor(dict(result, llm_enabled=False, llm_task="format", llm_provider="local"))

    drafts = values.get("service_keys", {}) if apply_all else {}
    if not isinstance(drafts, dict) or provider in drafts:
        raise ValueError("请重新检查整理服务密钥。")
    keys = {name: _secret(drafts, name) for name in drafts}
    if key := _secret(values, "llm_key"):
        keys[provider] = key
    if keys.keys() - {"qwen", "deepseek", "opencode-go"}:
        raise ValueError("请先选择要保存 API Key 的服务商。")
    pending = {}
    if provider == "qwen" or apply_all:
        region = _text(values, "llm_region", cfg.get("llm_region", "北京"))
        workspace = _text(values, "llm_workspace", cfg.get("llm_workspace", ""))
        result.update(llm_region=region, llm_workspace=workspace)
        require_key = validate and provider == "qwen"
        if require_key or keys.get("qwen") or workspace:
            envfile.bailian_host(workspace, region)
        if workspace != cfg.get("llm_workspace", "") or region != cfg.get("llm_region", "北京"):
            result.pop("llm_qwen_ref", None)
        if key := keys.get("qwen"):
            result["llm_qwen_ref"] = "CETOURA_LLM_" + uuid.uuid4().hex.upper()
            pending[result["llm_qwen_ref"]] = key
        ref = result.get("llm_qwen_ref")
        if require_key and (not isinstance(ref, str) or not re.fullmatch(r"CETOURA_LLM_[0-9A-F]{32}", ref)):
            raise ValueError("请填写该工作空间的文字整理 API Key。")
    for name in ("deepseek", "opencode-go"):
        if key := keys.get(name):
            service = dict(cfg)
            llm.select_provider(service, name)
            if service.get("llm_key_ref") or service.get("llm_endpoint"):
                raise ValueError("使用自定义服务时，请直接在 .env 中配置密钥。")
            pending[llm.PROVIDERS[name]["key_ref"]] = key
    return result, pending


def _local_hotwords(values, cfg):
    words = _text(values, "qwen_hotwords", cfg.get("qwen_hotwords") or "")
    terms = words.replace("，", ",").replace("、", ",").split(",")
    words = ",".join(term.strip() for term in terms if term.strip())
    if len(words.encode("utf-8")) > 256:
        raise ValueError("本地热词过多，请精选少量词条（合计不超过 256 字节）。")
    return words


def prepare(cfg, values, *, validate=True):
    previous = _profiles(cfg)
    profiles, keys = [], {}
    seen, names = set(), set()
    active = None
    for row in _rows(values):
        ident = _text(row, "id")
        p, pending = _profile(row, previous, validate=validate)
        if ident in seen or not p["name"] or p["name"] in names:
            raise ValueError("请输入未被使用的听写方案名称。")
        seen.add(ident)
        names.add(p["name"])
        options = row
        if ident == values.get("asr_active"):
            active = p
            # GPUI 在切换前已把当前编辑项同步回行。仅切换活动 ID 时，
            # 不能把上一个方案的服务、热词和清理方式覆盖到目标方案。
            if ident == cfg.get("asr_active", "local") or "provider" not in previous.get(ident, {}):
                options = values
        p.update(_service_options(options, cfg))
        p["qwen_hotwords"] = _local_hotwords(options, cfg)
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
    selection = {k: active[k] for k in ("provider", *cleanup.MODEL_FIELDS)}
    if values.get("llm_key") and active["provider"] != values.get("provider"):
        raise ValueError("请重新检查当前方案的整理服务密钥。")
    result, pending = prepare_service(cfg, dict(values, **selection), validate=check, apply_all=True)
    result.update(asr_profiles=profiles, asr_active=active["id"], smart_slots=_slots(values.get("smart_slots", [])))
    result = cleanup.activate_profile(result)
    if validate:
        validate_active(result, active, keys, pending)
    return result, keys | pending


def validate_active(result, active, keys=(), pending=()):
    """设置应用和托盘选择已保存方案共用。"""
    smart = cleanup.mode_for(active) in ("api", "preview")
    check = result.get("llm_enabled") or smart
    if active.get("folder") and not api.local_files(result):
        raise ValueError("本地目录缺少模型文件或 tokens.txt。")
    if active.get("key_ref") and active["key_ref"] not in keys and not api.credential(active):
        raise ValueError("请重新填写听写 API Key。")
    if smart and not result["llm_provider"]:
        raise ValueError("请在「文字整理 → 配置服务」明确选择本机模型或在线服务。")
    if check:
        editor = llm.PostEditor(dict(result, llm_enabled=True, llm_task="format"))
        if not editor.model or (editor.key_ref not in pending and not editor.available()):
            raise ValueError("请检查整理服务的模型名称和 API Key。")
