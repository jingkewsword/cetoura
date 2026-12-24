"""GPUI 设置进程仅编辑草稿。验证、密钥、设备和文件操作由主程序负责。"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

from . import login_start, data_store, history, __version__, asr, cleanup, gpu, hotkeys, online_asr, paths, settings_actions, settings_profiles, winutil
from .dict_merge import DictionaryMerge
from . import config, dictation_stats, download, dsh, envfile, privacy, timing, try_voice
from .settings_tools import Question, Review, WordBook, resource
from .llm import PRESETS, preset_key

log = logging.getLogger("cetoura")
FLAGS = ("preload_local", "runtime_log", "paste", "copy_on_failure", "trim_period", "llm_enabled", "normalize_numbers", "normalize_cjk_spaces",
         "overlay_enabled", "partial_enabled", "stream_preview", "cuda_standby", "homophones",
         "save_audio", "save_transcript", "log_timing", "dictation_stats")
LIMITS = {"max_seconds": (5, 600), "num_threads": (1, 16), "debug_keep": (10, 50000), "history_mb": (16, 102400)}
PROBE_TIMEOUT = 10
DELIVERY_MODES = ("smart", "keyboard", "paste", "smart_paste")


def snapshot(cfg, status, devices=None, archive_status=""):
    devices = devices or [("系统默认", None)]
    index = next((i for i, (_, device) in enumerate(devices) if device == cfg.get("device")), 0)
    delivery = cfg.get("delivery_mode")
    portable = paths.dict_path("portable")
    profiles = settings_profiles.snapshot(cfg)
    base = dict(cfg, asr_active="local", asr_profiles=[], model_dir=cfg.get("model_dir") or str(paths.models_dir()))
    for row in profiles["asr_profiles"]:
        folder = row.get("folder")
        row["folder_available"] = bool(row["kind"] == "local" and folder
                                       and online_asr.local_files(dict(base, model_dir=folder)))
    effective = online_asr.local_config(cfg)
    return dict(download_path=str(paths.downloaded_models()),
                dsh_models=dsh.granted(cfg, "dsh_models"),
                dsh_credentials=dsh.granted(cfg, "dsh_credentials"),
                dsh_model_path=str(dsh.models()), dsh_key_path=str(dsh.credentials()),
                local_available=online_asr.local_files(base), version=__version__, hotkey=cfg["hotkey"],
                mode=cfg["mode"], backend=gpu.selection(cfg),
                delivery_mode=delivery if delivery in DELIVERY_MODES else "smart",
                profile=online_asr.active(cfg)["name"], remote=online_asr.remote(cfg), status=str(status),
                llm_task=preset_key(cfg.get("llm_task")), dict_location=cfg["dict_location"],
                admin_status=winutil.describe(), device=index, devices=[name for name, _ in devices],
                dict_portable_path=str(portable), dict_user_path=str(paths.dict_path("user")),
                portable_available=portable.parent == paths.base_dir(), archive_status=archive_status,
                timing_path=str(timing.path()), log_path=str(timing.path().with_name("app.log")),
                config_path=str(paths.config_path()), env_path=str(envfile.env_path()),
                model_dir=cfg.get("model_dir") or str(paths.models_dir()), language=cfg["language"],
                stream_available=not effective.get("_model_blocked") and asr.streaming_ready(effective["model_dir"]),
                qwen_hotwords=cfg.get("qwen_hotwords") or "",
                initial_page="", **profiles,
                **{k: bool(cfg.get(k, k in ("preload_local", "runtime_log", "copy_on_failure"))) for k in FLAGS if k not in cleanup.FORMAT_KEYS},
                **{k: cfg.get(k, config.DEFAULTS[k]) for k in LIMITS})


def prepare(cfg, values, devices):
    if isinstance(values, dict):
        values = dict(values)
        for key in ("preload_local", "history_mb", "runtime_log"):
            values.setdefault(key, cfg.get(key, config.DEFAULTS[key]))
    if isinstance(values, dict) and "copy_on_failure" not in values:
        values = dict(values, copy_on_failure=cfg.get("copy_on_failure", True))
    # 旧版设置窗口仍用协议 3，但回传的草稿不含待机开关。
    if isinstance(values, dict) and "cuda_standby" not in values:
        values = dict(values, cuda_standby=cfg.get("cuda_standby", False))
    if (not isinstance(values, dict) or values.get("mode") not in ("hold", "toggle", "hybrid")
            or values.get("delivery_mode", cfg.get("delivery_mode", "smart")) not in DELIVERY_MODES
            or values.get("backend") not in tuple(gpu.BACKENDS)
            or values.get("language") not in ("auto", "zh", "en", "yue", "ja", "ko")
            or values.get("dict_location") not in ("portable", "user")
            or values.get("llm_task") not in tuple(PRESETS)
            or any(type(values.get(k)) is not bool for k in FLAGS)
            or any(not isinstance(values.get(k), str) for k in ("hotkey", "model_dir", "qwen_hotwords"))):
        raise ValueError("无法读取设置，请重新打开窗口。")
    for key, (low, high) in LIMITS.items():
        if type(values.get(key)) is not int or not low <= values[key] <= high:
            raise ValueError(f"请填写 {low} 到 {high} 之间的整数。")
    if type(values.get("device")) is not int or not 0 <= values["device"] < len(devices):
        raise ValueError("请重新选择一个可用麦克风。")
    if not hotkeys.parse_combo(values["hotkey"]):
        raise ValueError("热键无法识别，请重新录制。")
    if values["dict_location"] == "portable" and paths.dict_path("portable").parent != paths.base_dir():
        raise ValueError("程序目录不可写，请选择当前用户词库。")
    folder = Path(values["model_dir"].strip() or paths.models_dir())
    new = dict(cfg, mode=values["mode"], hotkey=values["hotkey"].strip(), llm_task=values["llm_task"],
               dict_location=values["dict_location"], language=values["language"], model_dir=str(folder),
               device=devices[values["device"]][1],
               delivery_mode=values.get("delivery_mode", cfg.get("delivery_mode", "smart")),
               final_backend=values["backend"], qwen_final=values["backend"] != "fast",
               **{k: values[k] for k in (*FLAGS, *LIMITS)})
    if new["dict_location"] != cfg["dict_location"]:
        new["dict_location_explicit"] = True
    if folder != Path(cfg["model_dir"] or paths.models_dir()):
        new["vad_model"] = str(folder / "silero_vad.onnx")
    new, pending = settings_profiles.prepare(new, values)
    managed = paths.downloaded_models()
    active_folder = Path(online_asr.active(new).get("folder") or "")
    if (folder == managed and folder != Path(cfg["model_dir"] or "")) or active_folder == managed:
        download.verify(managed)
    if not online_asr.remote(new) and online_asr.local_config(new).get("_model_blocked"):
        raise ValueError("未授权使用 DSH 模型，请在高级选项中授权或选择其他目录。")
    if not online_asr.remote(new) and not online_asr.local_files(new):
        raise ValueError("本地模型目录缺少模型或词表。请补齐模型，或选择在线方案。")
    return new, pending


def executable():
    root = paths.program_dir()
    return root / "cetoura-settings.exe"


def _activate(pid):
    user = ctypes.windll.user32

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _):
        owner = wintypes.DWORD()
        handle = wintypes.HWND(hwnd)
        user.GetWindowThreadProcessId(handle, ctypes.byref(owner))
        if owner.value == pid and user.IsWindowVisible(handle):
            if user.IsIconic(handle):
                user.ShowWindowAsync(handle, 9)
            user.SetForegroundWindow(handle)
            return False
        return True

    user.EnumWindows(visit, 0)


class _Probe:
    def __init__(self, ident):
        self.ident = ident
        self.cancelled = threading.Event()
        self.confirm = None
        self.timer = None
        self.deadline = 0

    def cancel(self):
        self.cancelled.set()
        if self.timer:
            self.timer.cancel()


class NativeSettings:
    def __init__(self, controller):
        self.controller = controller
        self.history = history.History()
        self.login = None
        from .meters import Meters
        self.meters = Meters()
        self.process = None
        self.devices = []
        self.busy = False
        self.probe = None
        self.download_cancel = None
        self.trial_cancel = None
        self.in_quick = False
        self.question = self.words = self.review = None
        self.review_until = self.recovery_source = self.recovery_until = None

    def expire_draft(self, *, force=False):
        """Expire only a transient source. History and edited previews are independent."""
        now = time.monotonic()
        if force or (self.recovery_until is not None and self.recovery_until <= now):
            self.recovery_source = self.recovery_until = None
        if self.review_until is None or (not force and now < self.review_until):
            return
        self.review = self.review_until = None
        if self.process:
            try:
                self._send(self.process, dict(ok=True, message="", navigate="expire_review"))
            except (OSError, ValueError):
                log.warning("整理窗口已断开")

    def _status(self):
        c = self.controller
        if online_asr.remote(c.cfg):
            mode = "实时在线听写" if online_asr.streaming(c.cfg) else "松键后在线定稿"
            status = mode + " · " + online_asr.active(c.cfg)["name"]
            if not online_asr.local_files(c.cfg):
                status += " · 无本地预览或回退"
        elif online_asr.local_config(c.cfg).get("_model_blocked"):
            status = "尚未授权使用 DSH 模型，请在高级选项授权或另选目录。"
        elif getattr(c, "needs_setup", False) is True:
            status = "缺少本地模型，请选择目录或配置在线听写。"
        else:
            loading = getattr(c, "_loading", None)
            if not c.engine.loaded and loading and loading.is_alive():
                status = "正在准备本地模型"
            else:
                status = c.engine.final_status
        if override := paths.development_models():
            status += f" · 开发读取 {override}"
        return dict(status=status, archive_status=settings_actions.archive_status(c.archive))

    def _snapshot(self):
        c = self.controller
        self.login = login_start.state()
        return dict(snapshot(c.cfg, devices=self.devices, **self._status()),
                    login_start=bool(self.login[2]), login_available=self.login[2] is not None,
                    login_note=self.login[3],
                    overview=dictation_stats.overview(),
                    archive_path=str(c.archive.base_dir),
                    archive_shared=c.archive.base_dir.parent == paths.user_dir())

    @staticmethod
    def _send(proc, data):
        proc.stdin.write(json.dumps(data, ensure_ascii=False) + "\n")
        proc.stdin.flush()

    def open(self, initial_page=""):
        if self.process and self.process.poll() is None:
            if initial_page:
                try:
                    self._send(self.process, dict(ok=True, message="", navigate=initial_page))
                except OSError:
                    return False
            _activate(self.process.pid)
            return True
        if self.process:
            self.close()
        exe = executable()
        root = exe.parent
        if not exe.is_file():
            return False
        env = {k: v for k, v in os.environ.items() if k.upper() in {
            "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "APPDATA", "LOCALAPPDATA", "USERPROFILE",
            "SYSTEMDRIVE", "PROGRAMDATA", "PATH", "PROGRAMFILES", "PROGRAMFILES(X86)",
        }}
        try:
            self.process = proc = subprocess.Popen(
                [str(exe)], cwd=root, env=env, creationflags=subprocess.CREATE_NO_WINDOW,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, encoding="utf-8",
            )
            self.in_quick = initial_page == "quick_first"
            self.devices = settings_actions.microphones()
            device = self.controller.cfg.get("device")
            if device is not None and not any(i == device for _, i in self.devices):
                self.devices.append((f"{device} · 当前不可用", device))
            self.busy = False
            self._stop_probe()
            self._send(proc, dict(self._snapshot(), initial_page=initial_page))
        except Exception as exc:
            log.warning("设置组件启动失败：%s", type(exc).__name__)
            self.close()
            return False

        def read():
            try:
                for line in proc.stdout:
                    self.controller.post("settings_request", (proc, json.loads(line)))
            except (OSError, ValueError):
                log.warning("设置窗口连接中断")
                if proc.poll() is None:
                    proc.terminate()
            finally:
                self.controller.post("settings_exit", (proc, proc.wait()))

        threading.Thread(target=read, daemon=True).start()
        return True

    def _apply(self, values, answer=None):
        c = self.controller
        if c.state != "idle" or c.capturing_key or getattr(getattr(c,"workbench",None),"busy",False) is True:
            raise ValueError("请先结束听写或按键检测。")
        cfg, keys = prepare(c.cfg, values, self.devices)
        plan = None
        target = paths.dict_path(cfg["dict_location"])
        if target != c.lexicon_path:
            if answer is None:
                plan = DictionaryMerge(c.lexicon_path, target)
                left, right = map(len, plan.additions)
                if left or right or plan.conflicts:
                    raise Question(
                        f"当前词库将新增 {left} 条\n{c.lexicon_path}\n目标词库将新增 {right} 条\n{target}\n"
                        f"跳过 {plan.conflicts} 组冲突。合并后，便携词库中的词条可随程序带走。"
                        "只切换位置不会复制词条。", "合并并切换", plan)
                plan = None
            elif isinstance(answer, DictionaryMerge):
                plan = answer
        desired = values.get("login_start", bool(self.login and self.login[2]))
        with login_start.change(self.login if self.login and self.login[2] is not None else None, desired):
            c.apply_settings(cfg, merge=plan, asr_keys=keys)
        self.words = self.review = None
        return dict(ok=True, message="已应用", settings=self._snapshot())

    def _manage_data(self, action, answer):
        c = self.controller
        if c.state != "idle" or c.capturing_key or getattr(getattr(c,"workbench",None),"busy",False) is True:
            raise ValueError("请先结束听写或按键检测。")
        self._stop_probe()
        if action in ("dsh_models", "dsh_credentials"):
            models = action == "dsh_models"
            target = dsh.models() if models else dsh.credentials()
            revoke = dsh.granted(c.cfg, action)
            if answer is None:
                detail = ("允许只读使用该目录中的模型和 Silero VAD。选择目录后应用才会更改默认模型。"
                          if models else
                          "只供明确选择的 DeepSeek 和 OpenCode Go 官方整理接口使用。"
                          "本机没有对应密钥时，允许读取此文件的对应凭据并发送到官方接口，可能计费。"
                          "不复制到鲸尾配置，不供自定义地址、自动选路或听写使用。")
                if revoke:
                    detail = "立即停止复用。依赖此授权的功能可能不可用。不会删除原件或撤回已发出的请求。"
                raise Question(f"{detail}\n{target}\n确认后立即生效，关闭设置不会撤销。",
                               "撤销授权" if revoke else "允许读取", (target, revoke))
            if answer != (target, revoke):
                raise ValueError("授权位置已变化，请重新确认。")
            changed = c.cfg.copy()
            if revoke:
                changed.pop(action)
            else:
                changed[action] = str(target)
            c.apply_settings(changed)
            self.review = None
            message = "已撤销，原件保留。" if revoke else "已授权。"
            if models and not revoke:
                message += "可点「填入默认目录」后应用。"
            return dict(ok=True, message=message, settings=self._snapshot())
        if action == "clear_records":
            message = privacy.clear_records(c.archive, answer)
            data_store.forget(c)
            if getattr(c, "workbench", None):
                c.workbench.close()
            self.review = None
            return dict(ok=True, message=message, patch=self._status())
        if action == "clear_keys":
            message = privacy.clear_keys(answer)
        else:
            target = paths.config_path()
            privacy.ensure_safe(target)
            if answer is None:
                raise Question(
                    f"将覆盖设置文件，无法撤销。\n{target}\n"
                    "共用此文件的版本也会受影响。自建方案、整理规则、热词、服务配置和未应用的更改将丢失。"
                    "恢复默认热键和本地听写，停止保存语料与耗时。\n"
                    "保留录音、文字、日志、个人词库、密钥文件和本地模型。保留词库及默认模型目录。"
                    "重新添加在线方案时可能需要重新填写密钥。",
                    "还原默认设置", (target, privacy.file_stamp(target)))
            c.apply_settings(config.reset_defaults(c.cfg), reset_scope=answer)
            message = "已还原默认设置。" + ("请先选择本地模型或配置在线听写。" if c.needs_setup else "")
        self.words = self.review = None
        return dict(ok=True, message=message, settings=self._snapshot())

    def _tool(self, action, values, background, progress, answer):
        c = self.controller
        self.expire_draft()
        if action == "copy_preview":
            from .pasteboard import copy_final
            if not self.review or self.review.cfg is not c.cfg:
                raise ValueError("请重新载入预览。")
            try:
                copy_final(values["text"])
            except (OSError, ValueError):
                raise ValueError("未能核实复制，请重试。") from None
            return "已复制", {}
        if action == "history":
            if c.state != "idle":
                raise ValueError("请先结束听写。")
            return self.history.action(self, values, background, answer)
        if action == "data":
            if values.get("key"):
                if c.state != "idle" or getattr(getattr(c,"workbench",None),"busy",False) is True:
                    raise ValueError("请先结束听写或历史处理。")
                data_store.manage(c, values, answer)
                if values.get("key") == "archive" and not values.get("open"):
                    self.review = None
                    if getattr(c, "workbench", None):
                        c.workbench.close()
            return "已刷新", dict(inventory=data_store.inventory(c), overview=dictation_stats.overview())
        if action == "hotwords_import":
            words = values.get("words", "")
            import re
            merged = list(dict.fromkeys(w.strip() for w in re.split("[,，、]", words) if w.strip()))
            skipped = 0
            for entry in c.lexicon.entries:
                term = entry.term
                if entry.wrong or re.search("[,，、]", term):
                    skipped += 1
                    continue
                try:
                    online_asr.stream_vocabulary(dict(kind="qwen_stream", online_hotwords_enabled=True,
                                                      online_hotwords=term))
                except ValueError:
                    skipped += 1
                    continue
                if term not in merged:
                    merged.append(term)
            combined = ",".join(merged)
            online_asr.stream_vocabulary(dict(kind="qwen_stream", online_hotwords_enabled=True,
                                              online_hotwords=combined))
            if answer is None:
                raise Question(f"合并去重后 {len(merged)} 词，跳过纠错规则或超限词 {skipped} 条。仅填入草稿，应用并启用后随音频发送给百炼。\n{combined[:300]}",
                               "填入草稿", combined)
            if answer != combined:
                raise ValueError("词库已变，请重新确认。")
            return "请核对完整热词后应用", dict(imported_words=combined)
        if action == "diagnose":
            c.post("diag")
            return "正在生成诊断", {}
        if action == "stats_report":
            summary, calls = dictation_stats.report(values)
            return "", {"stats_summary": summary, "stats_calls": calls}
        if action == "stats_clear":
            if c.state != "idle":
                raise ValueError("请先结束当前听写。")
            dictation_stats.clear(answer)
            return "已清空听写统计。", {"stats_summary": [], "stats_calls": [], "overview":dictation_stats.overview()}
        if action == "quick_check":
            def check():
                *_, status = try_voice.plan(c.cfg, values)
                return "", {"trial_status": status}
            return background(check)
        if action == "try_voice":
            if c.state != "idle" or c.capturing_key or getattr(getattr(c,"workbench",None),"busy",False) is True:
                raise ValueError("请先结束听写或按键检测。")
            if not answer:
                prepared = try_voice.plan(c.cfg, values)
                index = values.get("device")
                if type(index) is not int or not 0 <= index < len(self.devices):
                    raise ValueError("请重新选择麦克风。")
                name, device = self.devices[index]
                notice = ("仅用本机基础模型识别。" if prepared[2] is not None else
                          "录完后向以下服务发送试音和已启用的在线热词，可能计费。已上传部分无法撤回。\n"
                          + online_asr.endpoint(prepared[0]))
                raise Question(f"确认后用「{name}」录音 5 秒。不上屏、不归档、不调用文字整理。\n{notice}",
                               "开始试说", (prepared, device))
            self.meters.stop()
            prepared, device = answer
            cancel = self.trial_cancel = threading.Event()
            return background(lambda: try_voice.run(prepared, device, cancel, progress))
        if action == "dsh_folder":
            if not dsh.granted(c.cfg, "dsh_models"):
                raise ValueError("请先授权读取 DSH 模型。")
            folder = paths.dsh_model_candidates()[0]
            if not all((folder / name).is_file() for name in ("model.int8.onnx", "tokens.txt")):
                raise ValueError("DSH 快速模型或词表不完整，未更改目录。")
            return "已填入默认模型目录，应用后生效。方案单独指定的目录仍优先。", {"model_dir": str(folder)}
        if action == "manage_words":
            if values.get("dict_location") != c.cfg["dict_location"]:
                raise ValueError("请先应用词库位置变更，再管理词条。")
            self.words = WordBook(c.lexicon_path)
            return "", self.words.view()
        if action.startswith("words_"):
            if not self.words:
                raise ValueError("请先打开当前词库。")
            return self.words.change(c, action, values, answer)
        if action == "retry_review":
            source = getattr(self, "recovery_source", None)
            until = self.recovery_until
            self.recovery_source = self.recovery_until = None
            if (not source or source != c._review_raw or until != c._last_output_until
                    or not c._has_last_output()):
                raise ValueError("该段已过期，请从历史选择。")
            self.review = Review(c, source)
            self.review_until = until
            return "整理失败的原始识别，仅生成预览", self.review.select(self.review.task)
        if action == "refresh_rules":
            if not self.review:
                raise ValueError("请先载入原文。")
            self.review = Review(c, self.review.source)
            return "已切换到最新设置，生成前请核对服务", self.review.select(self.review.task)
        if action == "edit_rules":
            c.open_settings("service")
            return "应用后点「更新规则」保留本段原稿", {}
        if action == "review":
            until = getattr(c, "_last_output_until", None)
            if isinstance(until, (int, float)) and time.monotonic() >= until:
                raise ValueError("上一段已过期。")
            self.review = Review(c)
            self.review_until = until if isinstance(until, (int, float)) else None
            return self.review.select(self.review.task)
        if action in ("review_task", "generate"):
            if not self.review or self.review.cfg is not c.cfg:
                raise ValueError("设置已改变，请重新载入听写原文。")
            if action == "review_task":
                return self.review.select(values.get("task"))
            if values.get("task") != self.review.task:
                raise ValueError("请重新选择整理档位。")
            return background(self.review.generate)
        if action in ("license", "third_party"):
            return resource(action)
        if action == "select_download" and isinstance(answer, dict):
            return "已填入草稿，点击应用后生效。", answer
        if action == "download_models" and answer:
            self.download_cancel = threading.Event()
        return settings_actions.run_action(c, action, values, background, progress, answer,
                                           self.download_cancel)

    @staticmethod
    def _result(command):
        try:
            message, changes = command()
            return dict(ok=True, message=message, patch=changes)
        except (online_asr.RecognitionError, ValueError) as exc:
            return dict(ok=False, message=str(exc))
        except Exception as exc:
            log.warning("后台设置操作失败：%s", type(exc).__name__)
            return dict(ok=False, message="操作未完成，请检查网络和文件访问权限。")

    def _stop_probe(self):
        if self.probe:
            self.probe.cancel()
            self.probe = None

    def _start_probe(self, proc, action, ident, values):
        if action == "confirm_probe":
            probe = self.probe
            if not probe or probe.ident != ident or not probe.confirm:
                return
            command, probe.confirm = probe.confirm, None
        else:
            self._stop_probe()
            probe = self.probe = _Probe(ident)
            cfg = self.controller.cfg.copy()

            def command():
                return settings_actions.prepare_test(cfg, action, values, probe.cancelled)

        def done(result=None):
            self.controller.post("settings_done", (proc, ("probe", (timer, result))))

        def worker():
            if not probe.cancelled.is_set():
                result = self._result(command)
                if not probe.cancelled.is_set():
                    done(result)

        # 准备和联网各自计时。等待用户确认期间不计时，也不占用普通设置操作。
        probe.deadline = time.monotonic() + PROBE_TIMEOUT
        timer = probe.timer = threading.Timer(PROBE_TIMEOUT, done)
        timer.daemon = True
        timer.start()
        threading.Thread(target=worker, daemon=True).start()

    def _probe_done(self, timer, result):
        probe = self.probe
        if not probe or probe.timer is not timer:
            return None
        timer.cancel()
        probe.timer = None
        if result is None or time.monotonic() >= probe.deadline:
            result = dict(ok=False, message=f"测试连接超时（{PROBE_TIMEOUT} 秒），请检查网络或服务状态。")
        # 准备阶段返回的可调用对象仅保存在主进程，绝不通过管道发送。
        command = result.pop("patch", None)
        if callable(command):
            probe.confirm = command
            result["confirm"] = True
        else:
            self._stop_probe()
        return dict(result, probe_id=probe.ident)

    def handle(self, event, proc, data):
        if event == "settings_done":
            action, reply = data
            if action in ("record_hotkey", "selftest"):
                self.controller.capturing_key = False
        if proc is not self.process:
            return
        if event == "settings_exit":
            self.close()
            if data:
                self.controller.settings_unavailable()
            return
        if proc.poll() is not None:
            return
        if event == "settings_done" and action == "generate":
            self.expire_draft()
            if not self.review:
                reply = dict(ok=False, message="整理原文已过期。")
        if event == "settings_done" and action == "probe":
            reply = self._probe_done(*reply)
            if reply:
                try:
                    self._send(proc, reply)
                except OSError:
                    self._stop_probe()
            return
        if event == "settings_progress":
            try:
                self._send(proc, dict(ok=True, progress=True, message=data))
            except OSError:
                pass
            return
        if event == "settings_done" and action == "try_voice":
            cancel, self.trial_cancel = self.trial_cancel, None
            if cancel and cancel.is_set():
                reply = dict(ok=True, message="试说已取消。", patch={})
            elif not reply["ok"] and "操作未完成" in reply["message"]:
                reply["message"] = "试说失败，请检查麦克风权限、模型文件或服务连接。"
        if event == "settings_done" and action == "download_models":
            cancelled, self.download_cancel = self.download_cancel, None
            if cancelled and cancelled.is_set():
                reply = dict(ok=False, message="已取消，未更改模型选择。")
            elif reply["ok"]:
                self.question = ("select_download", {}, reply.pop("patch"))
                reply.update(ok=False, question="填入草稿")
        if event != "settings_done":
            if isinstance(data, dict) and data.get("protocol") == 3:
                if data.get("action") == "levels":
                    indices = data.get("settings", {}).get("indices", [])
                    if self.controller.state != "idle" or self.busy or self.trial_cancel:
                        indices = []
                    ids = [self.devices[i][1] for i in indices if type(i) is int and 0 <= i < len(self.devices)]
                    levels = self.meters.request(ids)
                    try:
                        self._send(proc, dict(ok=True, message="", patch=dict(levels=levels, indices=indices,
                            bands=[self.meters.bands.get(d, -1) for d in ids])))
                    except (OSError, ValueError):
                        self.meters.stop()
                    return
                if data.get("action") in ("quick_open", "quick_close"):
                    self.in_quick = data["action"] == "quick_open"
                    return
                if data.get("action") == "cancel_trial" and self.trial_cancel:
                    self.trial_cancel.set()
                    return
            if self.busy:
                if (self.download_cancel and isinstance(data, dict) and data.get("protocol") == 3
                        and data.get("action") == "cancel_download"):
                    self.download_cancel.set()
                return
            try:
                if not isinstance(data, dict) or data.get("protocol") != 3:
                    raise ValueError(f"设置组件版本不匹配，请使用 {__version__} 随附的组件。")
                action = data.get("action")
                values = data.get("settings")
                if action in ("test_asr", "test_service", "confirm_probe", "cancel_probe"):
                    ident = data.get("probe_id")
                    if type(ident) is not int or ident <= 0:
                        raise ValueError("请使用配套版本的设置组件测试连接。")
                    if action == "cancel_probe":
                        if self.probe and self.probe.ident == ident:
                            self._stop_probe()
                        return
                    if action != "confirm_probe" and not isinstance(values, dict):
                        raise ValueError("设置请求无效。")
                    try:
                        self._start_probe(proc, action, ident, values)
                    except Exception as exc:
                        self._stop_probe()
                        log.warning("无法启动连接测试：%s", type(exc).__name__)
                        self._send(proc, dict(ok=False, probe_id=ident, message="无法启动测试，请稍后重试。"))
                    return
                if not isinstance(action, str) or not isinstance(values, dict):
                    raise ValueError("设置请求无效。")
                question, self.question = self.question, None
                answer = None
                if action in ("accept", "switch_only", "dismiss"):
                    if question is None or action == "dismiss":
                        raise ValueError("操作已取消。")
                    decision = action
                    action, values, answer = question
                    if decision == "switch_only":
                        if not isinstance(answer, DictionaryMerge):
                            raise ValueError("操作无效。")
                        answer = False
                if action in ("apply", "save"):
                    reply = self._apply(values, answer)
                elif action in ("clear_records", "clear_keys", "reset_settings", "dsh_models", "dsh_credentials"):
                    reply = self._manage_data(action, answer)
                elif action == "refresh_status":
                    reply = dict(ok=True, message="已刷新", patch=self._status())
                else:
                    def background(command):
                        def worker():
                            result = self._result(command)
                            self.controller.post("settings_done", (proc, (action, result)))

                        self.busy = True
                        threading.Thread(target=worker, daemon=True).start()

                    def progress(message):
                        self.controller.post("settings_progress", (proc, message))

                    result = self._tool(action, values, background, progress, answer)
                    if result is None:
                        return
                    message, changes = result
                    reply = dict(ok=True, message=message, patch=changes)
            except Question as question:
                self.question = (action, values, question.payload)
                reply = dict(ok=False, message=str(question), question=question.label,
                             merge=isinstance(question.payload, DictionaryMerge))
            except (ValueError, online_asr.RecognitionError) as exc:
                reply = dict(ok=False, message=str(exc))
            except Exception as exc:
                log.warning("设置操作失败：%s", type(exc).__name__)
                reply = dict(ok=False, message="操作失败，请检查设置和文件权限。")
        self.busy = False
        try:
            self._send(proc, reply)
        except OSError:
            log.warning("设置窗口已关闭")

    def close(self):
        self.meters.stop()
        self.busy = False
        self.in_quick = False
        if self.trial_cancel:
            self.trial_cancel.set()
            self.trial_cancel = None
        if self.download_cancel:
            self.download_cancel.set()
            self.download_cancel = None
        self.question = self.words = self.review = None
        self.review_until = self.recovery_source = self.recovery_until = None
        self._stop_probe()
        proc, self.process = self.process, None
        if proc:
            try:
                proc.stdin.close()
            except OSError:
                pass
            if proc.poll() is not None:
                proc.stdout.close()
