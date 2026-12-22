# -*- coding: utf-8 -*-
"""cetoura —— 本地快捷键听写（托盘 + 浮窗 + 设置）。

入口：python -m app.main [--demo] [--wav FILE] [--list-devices] [--check]
"""

from __future__ import annotations

import argparse
import ctypes
from functools import partial
import logging
import os
import queue
import sys
import threading
import time
import sched
import wave
from pathlib import Path

import numpy as np

from . import audio, cleanup, dictation_stats, gpu, online_asr, envfile, timing
from . import config as cfg_mod
from . import hotkeys
from . import paths, pasteboard, web_focus, recovery_sound
from . import postprocess
from . import tray as tray_mod
from . import winutil
from .archive import Archive
from .asr import AsrEngine, ModelMissing
from .segments import LiveTranscript
from .pauses import join_segments
from .llm import PostEditor
from .gpui_overlay import GpuiOverlay
from .game_mode import GameMode
from .pillwin import PillWindow
from .settings_bridge import NativeSettings

log = logging.getLogger("cetoura")
_MUTEX = None


# --------------------------------------------------------------------------
_logging_started = False


def setup_logging() -> None:
    global _logging_started
    _logging_started = True
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    from .data_store import configure_log
    configure_log(cfg_mod.load())
    logging.getLogger().setLevel(logging.INFO)
    if sys.stdout is None:
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    logging.getLogger().addHandler(handler)


def dpi_aware() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def single_instance() -> bool:
    global _MUTEX
    try:
        kernel32 = ctypes.windll.kernel32
        _MUTEX = kernel32.CreateMutexW(None, False, "Global\\cetoura.SingleInstance")
        return kernel32.GetLastError() != 183  # ERROR_ALREADY_EXISTS
    except Exception:
        return True


def read_wav(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as fp:
        if fp.getnchannels() != 1 or fp.getsampwidth() != 2:
            raise SystemExit("只支持 16-bit 单声道 wav")
        rate = fp.getframerate()
        data = np.frombuffer(fp.readframes(fp.getnframes()), dtype=np.int16)
    samples = data.astype(np.float32) / 32768.0
    if rate != audio.SAMPLE_RATE:
        n = int(len(samples) * audio.SAMPLE_RATE / rate)
        idx = np.linspace(0, len(samples) - 1, n)
        samples = np.interp(idx, np.arange(len(samples)), samples).astype(np.float32)
    return samples


# --------------------------------------------------------------------------
class Controller:
    _sample = timing.OFF
    _stats = None
    _auto_paste_until = 0.0
    _focus_request = None
    _web_id = None
    _protect_clipboard = False
    _last_target = None
    _last_web_id = None
    _confirm_target = None
    _authorized_id = None
    _needs_confirmation = False
    _receipt = 0
    _copy_status = ""
    _risk = False
    _confirm_repeat = None
    _delivery_id = 0
    _preparing = False
    _loading = None
    _retry_audio = None
    _llm_failure = None
    _review_raw = None
    LAST_OUTPUT_SECONDS = 180

    def _settle(self, outcome, chars=0):
        stats, self._stats = self._stats, None
        if stats:
            stats.finish(outcome, chars)

    def __init__(self, demo: bool = False):
        self.demo = demo
        self.timers = sched.scheduler()
        self.stopping = False
        self.cfg = cfg_mod.load(initialize=not demo)
        self.timings = timing.TimingLog()
        self.timings.enable(self.cfg.get("log_timing"))
        self.needs_setup = not demo and not online_asr.remote(self.cfg) and not online_asr.local_files(self.cfg)
        self.engine = AsrEngine(online_asr.local_config(self.cfg))
        self.recorder = audio.Recorder(self.cfg)
        self.q: queue.Queue = queue.Queue()
        self.overlay = self._make_overlay()
        self.native_settings = NativeSettings(self)
        self.workbench = NativeSettings(self)
        self.lexicon_path = paths.prepare_dict(self.cfg["dict_location"])
        self.lexicon = postprocess.load_lexicon(self.lexicon_path)
        self.archive = Archive.for_settings(self.cfg)
        self.last_dictation = ""
        self.last_output = ""
        self._last_output_until = None
        self._rejected_paste = set()
        self._temporary = None
        self.capturing_key = False
        self._press_time = None
        self.state = "idle"
        self.tray = None
        self.game = GameMode(self)
        self.session = 0
        self._live = None
        self._finishing = None
        self._partial_busy = False
        self._mutex_hooks: list = []
        self.paste_target = None
        self.pending_text = ""
        self._last_partial = ""
        self.last_trigger = ""
        self.set_overlay_callbacks()

    def _make_overlay(self):
        native = GpuiOverlay(self.cfg, self.post)
        try:
            if native.start():
                log.info("胶囊浮窗：GPUI")
                return native
        except OSError as exc:
            log.warning("GPUI 浮窗启动失败：%s", type(exc).__name__)
            native.destroy()
        return self._fallback_overlay()

    def _fallback_overlay(self):
        pill = PillWindow(self.cfg)
        try:
            if pill.start():
                log.info("胶囊浮窗：分层窗口模式")
                return pill
        except Exception:
            log.exception("无法启动应急浮窗")
        raise RuntimeError("无法打开听写浮窗，请检查程序文件和显示驱动。")

    def set_overlay_callbacks(self) -> None:
        self.overlay.on_cancel = lambda: self.post("cancel")
        self.overlay.on_confirm = lambda: self.post("confirm")

    # -- 事件总线 ------------------------------------------------------
    def post(self, cmd: str, payload=None) -> None:
        self.q.put((cmd, payload))

    def poll(self) -> None:
        try:
            while True:
                cmd, payload = self.q.get_nowait()
                try:
                    self.handle(cmd, payload)
                    if self.game.pending and not self.stopping:
                        self.game.apply_if_idle()
                except Exception as exc:  # noqa: BLE001
                    log.exception("处理 %s 失败", cmd)
                    print(f"[error] {cmd}: {exc}")
        except queue.Empty:
            pass
        self.after(40, self.poll)

    def handle(self, cmd: str, payload) -> None:
        if cmd == "overlay_exit":
            if payload is self.overlay:
                log.warning("GPUI 浮窗已断开，切换到兼容浮窗")
                payload.destroy()
                self.overlay = self._fallback_overlay()
                self.set_overlay_callbacks()
                if self.state == "recording":
                    self.overlay.start_listening()
                    self.overlay.set_text(self._last_partial)
                elif self.state == "decoding":
                    self.overlay.show_busy()
                elif self.state == "awaiting_confirm":
                    self.overlay.show_confirm(self.pending_text)
            return
        if cmd == "overlay_click":
            overlay, generation, action = payload
            if overlay is self.overlay and generation == overlay.generation:
                if overlay.stage == "audio_retry":
                    if action == "retry_audio":
                        self.retry_local()
                    elif action == "cancel":
                        self.drop_retry()
                        overlay.hide_now()
                    return
                if overlay.stage in ("review_failure", "review_keys") and action == "review":
                    if self.state == "idle" and self._review_raw and self._has_last_output():
                        if self.workbench.busy:
                            self.overlay.review_failure("工作台忙，请稍后重试", self.can_copy_last())
                            return
                        self.workbench.recovery_source = self._review_raw
                        if self.workbench.open("retry_review"):
                            overlay.hide_now()
                        else:
                            overlay.flash("工作台未打开，原稿仍可找回")
                    return
                if overlay.stage in ("review_failure", "review_keys", "recovery", "copied", "keys", "copy_only", "paste_only"):
                    if action != "cancel" and isinstance(overlay, GpuiOverlay):
                        self._event(action, "click", "accepted", time.monotonic())
                        overlay.working(action)
                    self._recover(action)
                elif overlay.stage in ("flash", "final"):
                    overlay.hide_now()
                elif action == "cancel":
                    self.cancel_recording()
                elif action == "confirm" and overlay.stage in ("listening", "confirm"):
                    self.confirm_action()
            return
        if cmd == "retry_audio":
            self.retry_local()
            return
        if cmd == "local_failed":
            session, samples = payload
            if self.state == "decoding" and session == self.session:
                self._sample.finish("decode_error")
                self._settle("failed")
                self._finishing = None
                target, focus = self.paste_target, self._focus_request
                self._clear_capture()
                deadline = time.monotonic() + 180
                self._retry_audio = (deadline, samples, target, focus, self.cfg)
                self.after(180000, self.drop_retry, deadline)
                tray_mod.refresh_menu(self.tray)
                if isinstance(self.overlay, GpuiOverlay):
                    self.overlay.audio_retry()
                else:
                    self.overlay.flash("本地识别失败，3 分钟内可从托盘重试")
            return
        if cmd in ("settings_request", "settings_exit", "settings_done", "settings_progress"):
            other = getattr(self, "workbench", None)
            host = other if other and other.process is payload[0] else self.native_settings
            host.handle(cmd, *payload)
            return
        if cmd in ("press", "toggle") and self.state == "idle":
            if getattr(getattr(self, "workbench", None), "busy", False):
                self.overlay.flash("正在处理历史录音")
                return
            settings = getattr(self, "native_settings", None)
            if settings and (settings.in_quick is True or isinstance(settings.trial_cancel, threading.Event)):
                return
        if cmd in ("press", "release"):
            if self.capturing_key:
                return
            if cmd == "press":
                when, target = payload
                if self.state == "idle":
                    self.paste_target = target
                    self._focus_request = web_focus.request(target, initial=True) if winutil.chromium(target) else None
                    self._web_id = None
                payload = when
            self._handle_key(cmd, payload)
            return
        if cmd == "vram_toggle" and not self.stopping:
            self.game.watch.toggle()
        elif cmd == "vram_status":
            if payload is self.game.watch.session:
                self.tray.update_menu()
        elif cmd == "game_toggle":
            self.game.toggle()
        elif cmd == "game_changed":
            self.game.changed(*payload)
        elif cmd == "game_ready":
            self.game.ready(payload)
        elif cmd == "toggle":
            if self.state == "idle":
                self.last_trigger = payload or "unknown"
                self.paste_target = None
                self._focus_request = self._web_id = None
            log.info("事件 %s（来源：%s）", cmd, self.last_trigger)
            (self.stop_recording() if self.state == "recording" else self.start_recording())
        elif cmd == "cancel":
            self.cancel_recording()
        elif cmd == "confirm":
            self.confirm_action()
        elif cmd == "partial":
            session, text = payload
            if self.state == "recording" and session == self.session:
                self._last_partial = text
                self.overlay.set_text(text)
        elif cmd in ("final", "decode_error", "decode_notice"):
            session, value = payload
            if session != self.session or self.state != "decoding":
                return
            if cmd == "decode_notice":
                self.overlay.flash(value)
                return
            self._finishing = None
            if cmd == "decode_error":
                self._settle("failed")
                self._sample.finish("decode_error")
                self._clear_capture()
                self.overlay.flash(value)
            else:
                original, text, *ids = value
                self._record = ids[0] if ids else None
                failed, self._llm_failure = self._llm_failure, None
                self._review_raw = failed[1] if failed and failed[0] == self.session else None
                self._sample.mark("received")
                self.on_final(text)
                if text:
                    self.last_dictation = original
        elif cmd == "error":
            self.overlay.flash(payload or "出错了")
        elif cmd == "history":
            self.workbench.open("history")
        elif cmd == "review":
            self.open_review()
        elif cmd == "copy_last" and self.state == "idle":
            if self.cfg.get("delivery_mode") == "keyboard":
                self.overlay.flash("逐字输入模式不使用剪贴板")
            elif not self.can_copy_last():
                self._expire_last_output(self._last_output_until)
                self.overlay.flash("没有可复制的定稿（仅保留 3 分钟）")
            else:
                self._recover("copy")
        elif cmd == "notice":
            self.overlay.flash(payload)
        elif cmd == "settings":
            self.open_settings()
        elif cmd == "open_dict":
            self.open_dict()
        elif cmd == "open_log":
            try:
                os.startfile(str(paths.log_path()))
            except Exception:  # noqa: BLE001
                self.overlay.flash("打开日志失败，路径见设置页")
        elif cmd == "reload_model":
            if self.state == "idle":
                self.reload_model()
        elif cmd == "about":
            self.open_settings("about")
        elif cmd == "quit":
            self.quit()
        elif cmd == "diag":
            self.write_diagnostics()
        elif cmd == "elevate":
            self.restart_as_admin()
        elif cmd == "diag_done":
            self.overlay.flash(f"诊断报告：{payload}")

    def _handle_key(self, cmd: str, when: float) -> None:
        # 使用轮询线程的时间戳，声卡启动、UI 阻塞不计入按键时长。
        mode = self.cfg["mode"]
        if cmd == "press":
            self._press_time = None
            if self.state == "idle":
                self.last_trigger = "hotkey"
                self.start_recording()
                if self.state == "recording":
                    self._press_time = when
            elif self.state == "recording" and mode in ("toggle", "hybrid"):
                self._sample.mark("request", when)
                self.stop_recording()
        elif self._press_time is not None:
            duration = when - self._press_time
            self._press_time = None
            if mode == "hold" or (mode == "hybrid" and duration >= hotkeys.HOLD_SECONDS):
                self._sample.mark("request", when)
                self.stop_recording()

    # -- 录音流程 ------------------------------------------------------
    def drop_retry(self, deadline=None):
        if self._retry_audio and (deadline is None or deadline == self._retry_audio[0]):
            self._retry_audio = None
            tray_mod.refresh_menu(self.tray)

    def retry_local(self):
        if self.state != "idle" or not self._retry_audio:
            return
        deadline, samples, target, focus, cfg = self._retry_audio
        self.drop_retry()
        if time.monotonic() >= deadline or cfg is not self.cfg or online_asr.remote(self.cfg):
            self.overlay.flash("录音已过期或方案已变化")
            return
        self.session += 1
        self.state = "decoding"
        self.paste_target, self._focus_request = target, focus
        self.overlay.show_busy()
        session = self.session
        live = LiveTranscript(partial(self._ready_segment, session))
        self._finishing = live
        self._begin_load()
        live.feed(samples)
        threading.Thread(target=self._decode_worker, args=(samples, live, session), daemon=True).start()

    def _model_pending(self):
        if online_asr.remote(self.cfg):
            return False
        worker = self.engine.gpu
        return not self.engine.loaded or (worker is not None and worker.state == "loading")

    def _ready_segment(self, session, samples, stats=None):
        # 只在分段工作线程等待。GPU 自带启动超时；取消后不再提交片段。
        while self._loading and self._loading.is_alive():
            if session != self.session:
                return ""
            self._loading.join(.1)
        if not self.engine.loaded:
            raise ModelMissing("本地模型加载失败，录音尚可重试")
        worker = self.engine.gpu
        while worker is not None and worker.state == "loading":
            if session != self.session or worker.started.wait(.1):
                break
        if session != self.session:
            return ""
        return self.engine.decode_segment(samples, **({"stats": stats} if stats else {}))

    def start_recording(self) -> None:
        if self.state != "idle":
            return
        try:
            # 冷启动也先收音。加载与推理在后台进行，不能让第一次按键等模型。
            if getattr(self, "native_settings", None):
                self.native_settings.meters.stop()
            self.recorder.cfg = self.cfg
            self.session += 1
            session = self.session
            self._live = None
            if self.cfg.get("dictation_stats") is True:
                requested = gpu.selection(self.engine.cfg)
                if requested == "fast" and self.engine.cfg.get("engine") == "paraformer":
                    requested = "paraformer"
                self._stats = dictation_stats.Session(requested)
            stats = self._stats
            if self.cfg.get("log_timing") is True:
                self._sample = self.timings.begin(online_asr.active(self.cfg))

            def preview_text(text):
                self.post("partial", (session, text))

            show_partial = self.cfg.get("partial_enabled")
            if online_asr.streaming(self.cfg):
                self._live = online_asr.start_stream(
                    online_asr.active(self.cfg), preview_text if show_partial else None,
                    timing=None if self._sample is timing.OFF else self._sample,
                    **({"stats": stats} if stats else {}))
                poll_local = False
            else:
                preview = self.engine.new_preview() if show_partial else None
                decode = None
                if not online_asr.remote(self.cfg):
                    decode = partial(self._ready_segment, session, stats=stats)
                self._live = LiveTranscript(decode, preview, preview_text)
                poll_local = show_partial and preview is None
            self.recorder.start(self._live.feed)
            self.drop_retry()
        except (ModelMissing, online_asr.RecognitionError) as exc:
            self._sample.finish("start_error")
            if self._live:
                self._live.cancel()
                self._live = None
            self._settle("failed")
            self.post("error", str(exc))
            return
        except Exception as exc:  # noqa: BLE001
            self._sample.finish("start_error")
            if self._live:
                self._live.cancel()
                self._live = None
            self._settle("failed")
            log.exception("启动录音失败")
            self.post("error", f"麦克风启动失败：{exc}")
            return
        self.state = "recording"
        self.pending_text = ""
        self._last_partial = ""
        self.overlay.start_listening()
        self._preparing = self._model_pending()
        if self._preparing:
            self.overlay.set_text("正在录音 · 模型加载中")
            if not self.engine.loaded:
                self._begin_load()
        tray_mod.set_state(self.tray, True)
        if poll_local:
            self.after(120, self.partial_tick, self.session)
        self.after(120, self.level_tick, self.session)
        log.info("开始录音（来源：%s）", self.last_trigger or "unknown")

    def stop_recording(self) -> None:
        if self.state != "recording":
            return
        self._press_time = None
        self._sample.mark("stop")
        samples = self.recorder.stop()
        if self._stats:
            self._stats.samples = samples.size
        self._sample.mark("stopped")
        live, self._live = self._live, None
        self.state = "decoding"
        tray_mod.set_state(self.tray, False)
        if samples.size < audio.SAMPLE_RATE * 0.25 and not self._last_partial:
            self._sample.finish("short")
            live.cancel()
            self._settle("failed")
            log.info("录音太短（%.2fs），忽略", samples.size / audio.SAMPLE_RATE)
            self.overlay.flash("（录音太短）")
            self.state = "idle"
            tray_mod.refresh_menu(self.tray)
            return
        rms = self.recorder.rms(samples)
        peak = float(np.max(np.abs(samples))) if samples.size else 0.0
        log.info("录音 %.1fs，rms=%.5f，peak=%.3f，已有实时文本=%s",
                 samples.size / audio.SAMPLE_RATE, rms, peak, bool(self._last_partial))
        # 静音判定：默认门限很低；只要「实时结果出现过」或「有明显峰值」就不拦
        if not self._last_partial and rms < float(self.cfg.get("min_rms", 0.0015)) and peak < 0.02:
            self._sample.finish("silent")
            live.cancel()
            self._settle("failed")
            log.info("低于静音门限（rms=%.5f），忽略", rms)
            self.overlay.flash("（没听到声音）")
            self.state = "idle"
            tray_mod.refresh_menu(self.tray)
            return
        self.overlay.show_busy()
        if self._model_pending():
            self.overlay.set_text("已录完 · 正在准备识别", state="busy")
        self._finishing = live
        threading.Thread(target=self._decode_worker, args=(samples, live, self.session, self._sample),
                         daemon=True).start()
        log.info("结束录音，%.1fs", samples.size / audio.SAMPLE_RATE)

    def _clear_capture(self):
        self._sample = timing.OFF
        self.session += 1
        self.paste_target = None
        self.pending_text = ""
        self._focus_request = self._web_id = None
        self._press_time = None
        self.state = "idle"
        tray_mod.set_state(self.tray, False)

    def cancel_recording(self) -> None:
        if self.state not in ("recording", "decoding", "awaiting_confirm"):
            return
        recording = self.state == "recording"
        self._sample.finish("cancelled")
        self._clear_capture()
        if recording:
            samples = self.recorder.stop()
            if self._stats:
                self._stats.samples = samples.size
            self._live.cancel()
            self._live = None
        if getattr(self, "_finishing", None):
            self._finishing.cancel()
            self._finishing = None
        self._settle("cancelled")
        self.overlay.flash("已取消")
        log.info("用户取消")

    def _decode_worker(self, samples: np.ndarray, live, session: int, sample=timing.OFF) -> None:
        def current():
            return session == self.session and self.state == "decoding"

        stats = self._stats
        if not current():
            return
        options = {"stats": stats} if stats else {}
        sample.mark("decode")

        def retry():
            sample.mark("attempted")
            sample.mark("retry")
            try:
                return self.engine.decode(samples, **options)
            finally:
                sample.mark("retried")

        try:
            profile = online_asr.active(self.cfg)
            local_retry = False
            if online_asr.remote(self.cfg):
                try:
                    if not current():
                        return
                    if online_asr.streaming(self.cfg):
                        raw = live.finish()
                    else:
                        if live is not None:
                            live.cancel()
                        raw = online_asr.transcribe(profile, samples, **options)
                except online_asr.RecognitionError as exc:
                    if not profile.get("fallback") or not online_asr.local_files(self.cfg):
                        raise
                    if not current():
                        return
                    self.post("decode_notice", (session, f"{exc}，改用本地识别"))
                    local_retry = True
                    if stats:
                        stats.fallback = True
                    raw = retry()
            elif live is not None:
                try:
                    raw = live.finish()
                except Exception:
                    if not current():
                        return
                    if not self.engine.loaded:
                        raise
                    log.exception("后台定稿出错，使用完整录音重新分段")
                    raw = retry()
            else:
                raw = self.engine.decode(samples, **options)
            sample.mark("attempted")
            sample.mark("recognized")
            if not current():
                return
            mode = cleanup.mode_for(profile)
            fmt = dict(self.cfg, **{k: profile[k] for k in cleanup.FORMAT_KEYS if k in profile})
            # 原文和手动预览均不改动本次上屏。旧版关闭清理时仍沿用单独的格式开关。
            untouched = mode in ("raw", "preview") or (
                mode == "api" and profile.get("smart", {}).get("task") == "format")
            text = raw if untouched else postprocess.normalize(raw, fmt, self.lexicon)
            if not postprocess.has_content(text):
                text = ""
            original = text
            if not current():
                return
            model_failed = False
            if text and mode == "local":
                if (profile.get("clean_pauses") and profile.get("context", True)
                        and isinstance(live, LiveTranscript) and not online_asr.remote(self.cfg)):
                    parts = live.parts
                    if len(parts) > 1 and " ".join(parts) == raw:
                        joined = join_segments(parts)
                        if joined != raw:
                            text = postprocess.normalize(joined, fmt, self.lexicon)
                text = cleanup.local_edit(text, profile)
            elif text and mode == "api" and self.cfg.get("llm_provider") not in (None, "", "auto"):
                try:
                    smart = cleanup.smart_options(profile.get("smart", {}))
                    if smart["task"] != "points" and current():
                        text = cleanup.before_model(text, profile)
                        editor = PostEditor(dict(self.cfg, llm_enabled=True, llm_task=smart["task"], smart=smart))
                        proposal = editor.edit(text)
                        model_failed = editor.failed is True or not proposal
                        text = original if model_failed else proposal
                except Exception:
                    model_failed = True
                    text = original
                    log.warning("接口清理失败，使用原文")
            service_changed = mode == "api" and text != original
            trim = not untouched and fmt.get("trim_period", False)
            if trim:
                text = cleanup.trim_ending(text)
            if not current():
                return
            sample.mark("processed")
            record = None
            if text and (self.cfg.get("save_audio") or self.cfg.get("save_transcript")):
                record = self.archive.save(samples, text, {
                    "asr_kind": profile["kind"],
                    "local_retry": local_retry,
                    "trigger": self.last_trigger,
                    "hotkey": self.cfg.get("hotkey"),
                    "mode": self.cfg.get("mode"),
                    "language": self.cfg.get("language"),
                    "raw": raw,
                    "llm": service_changed,
                    "trim_period": trim,
                    "edit_mode": mode,
                    "clean_pauses": bool(profile.get("clean_pauses")),
                    "clean_repeats": bool(profile.get("clean_repeats")),
                })
            if current():
                if model_failed:
                    self._llm_failure = (session, raw)
                sample.mark("queued")
                if (self.cfg.get("save_audio") or self.cfg.get("save_transcript")) and isinstance(getattr(getattr(self, "archive", None), "warning", None), str):
                    self.post("notice", self.archive.warning)
                self.post("final", (session, (original, text, record) if isinstance(record, str) else (original, text)))
        except Exception as exc:
            if current():
                if not online_asr.remote(self.cfg) and not self.engine.loaded:
                    log.warning("本机模型准备未完成：%s", type(exc).__name__)
                    self.post("local_failed", (session, samples))
                    return
                sample.mark("attempted")
                log.warning("识别失败：%s", type(exc).__name__)
                detail = str(exc) if isinstance(exc, (online_asr.RecognitionError, ModelMissing)) else "请检查模型或服务配置"
                self.post("decode_error", (session, f"识别失败：{detail}"))

    def open_review(self) -> None:
        if not self.last_dictation:
            self.overlay.flash("请先完成一段听写")
            return
        self.workbench.open("review")

    def on_final(self, text: str) -> None:
        if not text:
            self._settle("failed")
            self._sample.finish("empty")
            self._clear_capture()
            self.overlay.flash("（没识别出内容）")
            return
        if self.cfg.get("paste", True):
            self.deliver(text)
        else:
            self._sample.mark("waiting")
            self.pending_text = text
            self.state = "awaiting_confirm"
            self.overlay.show_confirm(text)
            self._log_result("待确认", text)

    def _has_last_output(self) -> bool:
        deadline = self._last_output_until
        return bool(self.last_output and deadline is not None and time.monotonic() < deadline)

    def can_copy_last(self) -> bool:
        return (self.state == "idle" and self.cfg.get("delivery_mode") != "keyboard"
                and self._has_last_output())

    def _expire_last_output(self, deadline) -> None:
        if deadline is not None and self._last_output_until == deadline and time.monotonic() >= deadline:
            self.last_output = ""
            self._review_raw = None
            if getattr(self, "workbench", None):
                self.workbench.recovery_source = None
            self._last_target = self._last_web_id = self._confirm_target = None
            self._last_output_until = None
            tray_mod.refresh_menu(self.tray)

    def deliver(self, text: str) -> None:
        capture_start = time.monotonic()
        if self._focus_request is not None:
            self._web_id = web_focus.read(self._focus_request)
            self._focus_request = None
        if text:
            self._delivery_id += 1
            self._needs_confirmation = False
            if self._web_id is not None:
                self._event("focus", "capture", web_focus.category(self._web_id), capture_start)
            self._risk = False
            self._confirm_repeat = None
            self._receipt = 0
            self._confirm_target = None
            self._last_target, self._last_web_id = self.paste_target, self._web_id
            self.last_output = text
            self._last_output_until = time.monotonic() + self.LAST_OUTPUT_SECONDS
            self.after(self.LAST_OUTPUT_SECONDS * 1000, self._expire_last_output, self._last_output_until)
        self._protect_clipboard = False
        self._blocked_retry = False
        self._sample.mark("write")
        try:
            reason = self.paste(text, self.paste_target)
        except Exception:
            self._settle("failed")
            self._sample.finish("write_error")
            raise
        self._risk = reason in (winutil.InputIssue.KEYS_SENT, winutil.InputIssue.SENT_UNCONFIRMED,
                                winutil.InputIssue.PARTIAL, winutil.InputIssue.UNCERTAIN,
                                winutil.InputIssue.PASTE_TIMEOUT)
        self._needs_confirmation = reason == winutil.InputIssue.UNCLASSIFIED
        copied = self._auto_copy(reason, text)
        if getattr(self, "_record", None):
            status = ("已核实输入" if not reason else str(reason))
            if copied is not None:
                status += " · 已复制" if copied else " · " + (self._copy_status or "复制失败")
            self.archive.outcome(self._record, status)
            self._record = None
        if reason in (winutil.InputIssue.KEYS_SENT, winutil.InputIssue.SENT_UNCONFIRMED):
            self._sample.finish("dispatched")
            self._settle("dispatched")
        elif isinstance(reason, winutil.InputIssue) and copied is not True:
            self._sample.finish("write_error")
            self._settle("failed")
        else:
            self._sample.finish("copied" if reason else "sent")
            self._settle("success", len(text))
        self._clear_capture()
        if self._review_raw and isinstance(self.overlay, GpuiOverlay):
            status = ("原稿已输入" if not reason else "原稿已复制" if copied else
                      "原稿已发出" if reason in (winutil.InputIssue.KEYS_SENT, winutil.InputIssue.SENT_UNCONFIRMED) else
                      "请核对原框" if reason in (winutil.InputIssue.PARTIAL,
                         winutil.InputIssue.UNCERTAIN,
                         winutil.InputIssue.PASTE_TIMEOUT) else "原稿未输入")
            self.overlay.review_failure("整理失败，" + status, self.can_copy_last())
            self._log_result("整理失败 · " + str(reason or "已输入"), text)
        elif reason:
            self._feedback(reason, copied)
            self._log_result(str(reason), text)
        else:
            self.overlay.set_text(text, state="idle")
            self.overlay.hide_after(0.15)
            self._log_result("已提交输入", text)

    def _auto_copy(self, reason, text):
        # 占用、不可保留的富内容、敏感目标和未知发送结果都不能触发覆盖。
        if (self.cfg.get("delivery_mode") != "keyboard"
                and not self._protect_clipboard
                and self.cfg.get("copy_on_failure", True) is True
                and reason in (winutil.InputIssue.CHANGED, winutil.InputIssue.MISSING,
                               winutil.InputIssue.BLOCKED, winutil.InputIssue.DENIED,
                               winutil.InputIssue.UNCLASSIFIED,
                               winutil.InputIssue.MODIFIERS, winutil.InputIssue.REJECTED,
                               winutil.InputIssue.READ_ONLY, winutil.InputIssue.LIMIT,
                               winutil.InputIssue.NUMERIC, winutil.InputIssue.SPECIAL)
                and not isinstance(self._last_web_id, winutil.InputIssue)):
            return self._copy_text(text, automatic=True)
        return None

    def _feedback(self, reason, copied=None):
        message = str(reason)
        if reason in (winutil.InputIssue.KEYS_SENT, winutil.InputIssue.SENT_UNCONFIRMED):
            self._risk = True
            self.overlay.hide_now()
            return
        if reason in (winutil.InputIssue.PARTIAL, winutil.InputIssue.UNCERTAIN, winutil.InputIssue.PASTE_TIMEOUT):
            self._risk = True
        if copied is not None:
            status = "已复制定稿" if copied else self._copy_status or "复制失败，请重试"
            message = f"未输入，{status}" if reason else status
        if isinstance(self.overlay, GpuiOverlay):
            if reason == "已临时复制，请在 30 秒内粘贴":
                message = "临时复制，30 秒内粘贴"
            if (reason or not copied) and self.cfg.get("beep", True):
                recovery_sound.play()
            if reason == winutil.InputIssue.INVALID:
                self.overlay.flash(message)
                return
            blocked = (getattr(self, "_blocked_retry", False) or not self._last_target or self._last_web_id in (
                winutil.InputIssue.PASSWORD, winutil.InputIssue.BLOCKED, winutil.InputIssue.READ_ONLY,
                winutil.InputIssue.DISABLED, winutil.InputIssue.CHANGED)
                or reason in (winutil.InputIssue.PASSWORD, winutil.InputIssue.INVALID,
                              winutil.InputIssue.DENIED, winutil.InputIssue.READ_ONLY, winutil.InputIssue.DISABLED))
            self._blocked_retry = blocked
            self.overlay.recovery(message, copied=bool(copied), blocked=blocked,
                                  multiline=any(ord(ch) < 32 for ch in self.last_output),
                                  keyboard=self.cfg.get("delivery_mode") == "keyboard")
        else:
            if reason == winutil.InputIssue.CHOOSE:
                message = "请从托盘复制定稿后粘贴"
            if reason and copied is not None:
                message = f"{reason}，{message}"
            self.overlay.flash(message)
            self.overlay.hide_after(3.5 if copied else 4.5)

    def _recover(self, action):
        if action == "cancel":
            self._confirm_target = None
            self.overlay.hide_now()
            return
        if self.state != "idle" or not self._has_last_output():
            self.overlay.flash("定稿已过期")
            return
        if action in ("copy", "paste") and self.cfg.get("delivery_mode") == "keyboard":
            self.overlay.flash("逐字输入模式不使用剪贴板")
            return
        if action == "copy" and self.can_copy_last():
            self._confirm_target = None
            self._confirm_repeat = None
            self._feedback("", self._copy_text(self.last_output))
        elif action in ("keyboard", "paste"):
            if action == "paste" and self.cfg.get("delivery_mode") == "keyboard":
                return
            now = time.monotonic()
            if self._risk and not self._confirm_target:
                pending, self._confirm_repeat = self._confirm_repeat, None
                if not pending or pending[0] != action or not .5 <= now - pending[1] <= 14:
                    self._confirm_repeat = (action, now)
                    label = "逐字输入" if action == "keyboard" else "整段粘贴"
                    self._feedback(f"可能重复，再点{label}")
                    return
            if self._needs_confirmation or self._last_web_id == winutil.InputIssue.UNAVAILABLE:
                if not self._confirm_web_retry(action, now):
                    return
            self._web_id = self._last_web_id
            try:
                result = self.paste(self.last_output, self._last_target,
                                    "retry_paste" if action == "paste" else "keyboard")
            finally:
                self._web_id = self._authorized_id = None
            if result == winutil.InputIssue.UNCLASSIFIED:
                self._needs_confirmation = True
            if result:
                self._feedback(result)
            else:
                self.overlay.flash("已输入")

    def _confirm_web_retry(self, action, now):
        # 无起录标识时只接受显式选定；已有标识绝不改投。
        pending, self._confirm_target = self._confirm_target, None
        target = self._last_target
        if not target or winutil.input_target() != target:
            self._feedback(winutil.InputIssue.CHANGED)
            return False
        if winutil.needs_admin_for_foreground():
            self._feedback(winutil.InputIssue.DENIED)
            return False
        current = self._read_focus(target)
        if isinstance(current, winutil.InputIssue):
            self._feedback(current)
            return False
        if winutil.input_target() != target:
            self._feedback(winutil.InputIssue.CHANGED)
            return False
        if isinstance(self._last_web_id, web_focus.Focus) and current.runtime_id != self._last_web_id.runtime_id:
            self._feedback(winutil.InputIssue.CHANGED)
            return False
        if pending and pending[0] == action and now < pending[2]:
            if current.runtime_id != pending[1]:
                self._feedback(winutil.InputIssue.CHANGED)
                return False
            self._last_web_id = current
            self._authorized_id = current.runtime_id if current.uncertain else None
            self._needs_confirmation = current.uncertain
            return True
        label = "逐字输入" if action == "keyboard" else "整段粘贴"
        self._confirm_target = (action, current.runtime_id, now + 14)
        self.overlay.recovery(f"核对当前框，再点{label}", multiline=any(ord(ch)<32 for ch in self.last_output),
                              keyboard=self.cfg.get("delivery_mode") == "keyboard")
        return False

    def _log_result(self, stage: str, text: str) -> None:
        log.info("结果（%s）：%d 字", stage, len(text))

    def confirm_action(self) -> None:
        """✓：录音中=结束并识别；等待确认=插入文本。"""
        if self.state == "recording":
            self.stop_recording()
        elif self.state == "awaiting_confirm":
            if self.pending_text:
                self.deliver(self.pending_text)
            else:
                self._clear_capture()
                self.overlay.hide_now()
        else:
            self.overlay.hide_now()

    def level_tick(self, session) -> None:
        if self.state != "recording" or session != self.session:
            return
        if self._preparing and not self._model_pending():
            self._preparing = False
            if not self._last_partial:
                self.overlay.set_text("正在听…")
        maximum = max(5, min(self.cfg["max_seconds"], 600))
        # 给设备停止和计时器留出余量，完整提交最后一帧。
        if online_asr.active(self.cfg)["kind"] == "qwen":
            maximum = min(maximum, online_asr.FLASH_MAX_SECONDS - 1)
        if self.recorder.seconds() >= maximum:
            self.stop_recording()
            if self.state == "decoding" and not self._preparing:
                self.overlay.set_text(f"已到 {maximum} 秒，正在识别…", state="busy")
            return
        snap = self.recorder.snapshot(4800)
        if snap.size:
            tail = snap[-4800:]
            self.overlay.set_level(min(1.0, self.recorder.rms(tail) * 6.0))
        self.after(110, self.level_tick, session)

    def partial_tick(self, session) -> None:
        if self.state != "recording" or session != self.session:
            return
        if self.engine.loaded and self.cfg.get("partial_enabled", True) and not self._partial_busy:
            snap = self.recorder.snapshot(int(self.cfg["partial_window"] * audio.SAMPLE_RATE))
            if snap.size > audio.SAMPLE_RATE * 0.6:
                self._partial_busy = True
                threading.Thread(target=self._partial_worker, args=(snap, session), daemon=True).start()
        interval = int(float(self.cfg.get("partial_interval", 0.7)) * 1000)
        self.after(max(200, interval), self.partial_tick, session)

    def _partial_worker(self, snap: np.ndarray, session) -> None:
        try:
            text = self.engine.decode_partial(snap)
            self.post("partial", (session, text))
        except Exception:
            pass
        finally:
            self._partial_busy = False

    # -- 权限 / 诊断 ----------------------------------------------------
    def restart_as_admin(self) -> None:
        if winutil.self_elevated():
            self.overlay.flash("已经是管理员权限")
            return
        try:
            if winutil.relaunch_as_admin([]):
                log.info("已请求以管理员身份重启")
                self.quit()
            else:
                self.overlay.flash("已取消提权")
        except Exception as exc:  # noqa: BLE001
            log.exception("提权重启失败")
            self.overlay.flash(f"提权失败：{exc}")

    def write_diagnostics(self) -> None:
        def work() -> None:
            lines: list[str] = []
            try:
                from . import __version__

                lines.append(f"cetoura {__version__}")
            except Exception:
                pass
            lines.append(f"时间：{time.strftime('%Y-%m-%d %H:%M:%S')}")
            lines.append(f"设置目录：{paths.settings_dir()}")
            lines.append(f"录音归档：{self.archive.base_dir}")
            lines.append(f"日志与诊断目录：{paths.log_path().parent}")
            lines.append(f"权限：{winutil.describe()}")
            lines.append(f"热键：{self.cfg.get('hotkey')} ({self.cfg.get('mode')})"
                         f" → {getattr(self, 'hotkey_status', '?')}")
            lines.append(f"模型：{self.engine.cfg.get('model_dir')}")
            lines.append(f"定稿：{self.engine.final_status}")
            lines.append(f"浮窗：{type(self.overlay).__name__} 可见={getattr(self.overlay, 'is_visible', lambda: '?')()}")
            try:
                import sounddevice as sd

                lines.append("输入设备：")
                for idx, dev in enumerate(sd.query_devices()):
                    if int(dev.get("max_input_channels", 0)) > 0:
                        mark = " <- 默认" if idx == sd.default.device[0] else ""
                        lines.append(f"  [{idx}] {dev['name']}  ch={dev['max_input_channels']}{mark}")
            except Exception as exc:  # noqa: BLE001
                lines.append(f"输入设备枚举失败：{exc}")
            try:
                mode = cleanup.mode_for(online_asr.active(self.cfg))
                enabled = self.cfg.get("llm_enabled") or mode in ("api", "preview")
                available = enabled and PostEditor(dict(self.cfg, llm_enabled=True, llm_task="format")).available()
                lines.append(f"听写整理={mode} 其他手动任务={self.cfg.get('llm_enabled')} 模型配置可用={available}")
            except Exception as exc:  # noqa: BLE001
                lines.append(f"AI 整理检查失败：{exc}")
            try:
                count, mb = self.archive.stats()
                lines.append(f"调试归档：{count} 条 / {mb:.1f} MB")
            except Exception:
                pass
            out = paths.log_path().parent / f"diag-{time.strftime('%Y%m%d-%H%M%S')}.txt"
            out.write_text("\n".join(lines) + "\n", encoding="utf-8")
            log.info("诊断报告已写入 %s", out)
            try:
                os.startfile(str(out))
            except Exception:
                pass
            self.post("diag_done", str(out))

        threading.Thread(target=work, daemon=True).start()

    # -- 上屏 ----------------------------------------------------------
    def _read_focus(self, target):
        start = time.monotonic()
        current = web_focus.read(web_focus.request(target))
        self._event("focus", "recheck", web_focus.category(current), start)
        return current

    def _check_web(self, target, *, require_writable=False):
        if self._web_id is None:
            return None
        if isinstance(self._web_id, winutil.InputIssue):
            return self._web_id
        if winutil.input_target() != target:
            return winutil.InputIssue.CHANGED
        current = self._read_focus(target)
        if current == winutil.InputIssue.UNAVAILABLE and winutil.input_target() == target:
            # 已有原始标识时允许一次短暂重查，不接受另一个控件。
            current = self._read_focus(target)
        if isinstance(current, winutil.InputIssue):
            return current
        if current.runtime_id != self._web_id.runtime_id or winutil.input_target() != target:
            self._protect_clipboard = True
            return winutil.InputIssue.CHANGED
        if current.uncertain and self._authorized_id != current.runtime_id:
            return winutil.InputIssue.UNCLASSIFIED
        if require_writable and not current.writable:
            return winutil.InputIssue.UNAVAILABLE
        if current.writable:
            self._web_id = current
        return None

    def _event(self, path, stage, status, start):
        if self.cfg.get("runtime_log", True) and self.cfg.get("log_timing") is True:
            log.info("delivery id=%d path=%s stage=%s status=%s ms=%d",
                     self._delivery_id, path, stage, status, round((time.monotonic() - start) * 1000))

    def paste(self, text: str, target, mode=None) -> str | None:
        start = time.monotonic()
        result = self._route(text, target, mode)
        self._event("auto" if mode is None else mode, "result",
                    result.name if isinstance(result, winutil.InputIssue) else "manual" if result else "verified", start)
        return result

    def _route(self, text, target, mode):
        if "\0" in text:
            return winutil.InputIssue.INVALID
        mode = mode or self.cfg.get("delivery_mode", "smart")
        smart = mode in ("smart", "smart_paste")
        browser = smart and winutil.chromium(target)
        app = winutil.app_name(target) if browser else None
        start = time.monotonic()
        reason = self._type_text(text, target, "smart_paste" if browser else mode, self._check_web)
        if reason in (winutil.InputIssue.KEYS_SENT, winutil.InputIssue.REJECTED,
                      winutil.InputIssue.PARTIAL, winutil.InputIssue.UNCERTAIN):
            self._event("keyboard" if mode == "keyboard" else "auto_input", "send", reason.name, start)
        # 双向回退都要求 UIA 确认可写。重新走预检，且不递归进入路由。
        can_switch = browser and isinstance(self._web_id, web_focus.Focus) and self._web_id.writable
        verify_switch = partial(self._check_web, require_writable=True)
        if (can_switch and reason == winutil.InputIssue.REJECTED and not self._long_text(text)
                and app not in self._rejected_paste):
            reason = self._type_text(text, target, "retry_paste", verify_switch)
        if (isinstance(reason, winutil.EditReplacement)
                or reason in (winutil.InputIssue.MANUAL, winutil.InputIssue.SHORTCUT)):
            start = time.monotonic()
            result = self._paste_once(text, target, reason, require_writable=(
                can_switch and not self._long_text(text)))
            self._event("retry_paste" if mode == "retry_paste" else "paste", "clipboard",
                        result.name if isinstance(result, winutil.InputIssue) else "manual" if result else "verified", start)
            if result in (winutil.InputIssue.COPY_BUSY, winutil.InputIssue.CLIPBOARD_FORMAT,
                          winutil.InputIssue.CLIPBOARD_CHANGED, winutil.InputIssue.NO_PASTE,
                          winutil.InputIssue.RESTORE_PENDING):
                log.info("临时粘贴未执行：%s", result.name)
            if app and result == winutil.InputIssue.REJECTED:
                self._rejected_paste.add(app)
            if (can_switch and reason == winutil.InputIssue.SHORTCUT and self._long_text(text)
                    and result in (winutil.InputIssue.REJECTED, winutil.InputIssue.COPY_BUSY,
                                   winutil.InputIssue.CLIPBOARD_FORMAT, winutil.InputIssue.NO_PASTE)
                    and not self._protect_clipboard and getattr(self, "_temporary", None) is None
                    and not any(ord(ch) < 32 for ch in text)):
                # 原剪贴板无法安全借用时，键盘失败也不得自动覆盖。
                self._protect_clipboard = result != winutil.InputIssue.REJECTED
                start = time.monotonic()
                fallback = self._type_text(text, target, "keyboard", verify_switch)
                self._event("keyboard", "fallback", fallback.name if isinstance(fallback, winutil.InputIssue)
                            else "verified", start)
                return fallback
            return result
        return reason

    def _paste_once(self, text, target, edit, *, require_writable=False):
        if not self._restore_clipboard():
            return winutil.InputIssue.RESTORE_PENDING
        try:
            content = edit.buffer.value if isinstance(edit, winutil.EditReplacement) else text
            if self._receipt and edit == winutil.InputIssue.SHORTCUT:
                token = pasteboard.TemporaryText.install(content, self._receipt)
            else:
                token = pasteboard.TemporaryText.install(content)
        except pasteboard.RestorePending as exc:
            self._temporary = exc.token
            self._expire_clipboard(exc.token)
            return winutil.InputIssue.RESTORE_PENDING
        except pasteboard.UnsupportedFormat:
            return winutil.InputIssue.CLIPBOARD_FORMAT
        except pasteboard.ClipboardChanged:
            return winutil.InputIssue.CLIPBOARD_CHANGED
        except pasteboard.ClipboardBusy:
            return winutil.InputIssue.COPY_BUSY
        except (OSError, UnicodeError):
            return winutil.InputIssue.NO_PASTE
        direct = isinstance(token, pasteboard.Persistent)
        self._event("paste", "source", "persistent" if direct else "temporary", time.monotonic())
        if not direct:
            self._temporary = token
        manual = False
        auto_delay = 0
        try:
            # 快照可能等待其他应用。再次核实目标、权限及控件状态。
            if winutil.input_target() != target:
                return winutil.InputIssue.CHANGED
            if winutil.needs_admin_for_foreground():
                return winutil.InputIssue.DENIED
            issue = self._check_web(target, require_writable=require_writable)
            if issue:
                return issue
            fresh = winutil.prepare_input(target, text, allow_paste=True)
            if self._modifiers_down():
                return winutil.InputIssue.MODIFIERS
            if winutil.input_target() != target:
                return winutil.InputIssue.CHANGED
            if not token.current():
                return winutil.InputIssue.CLIPBOARD_CHANGED
            if edit == winutil.InputIssue.MANUAL:
                if fresh is not None:
                    return fresh if isinstance(fresh, str) else winutil.InputIssue.CHANGED
                # 只安排兜底恢复，下一段上屏或退出仍可提前安全恢复。
                self.after(30000, self._expire_clipboard, token)
                manual = True
                return "已临时复制，请在 30 秒内粘贴"
            if edit == winutil.InputIssue.SHORTCUT:
                if fresh is not None:
                    return fresh if isinstance(fresh, str) else winutil.InputIssue.CHANGED
                if hotkeys.user32.GetAsyncKeyState(0x56) & hotkeys.DOWN:
                    return winutil.InputIssue.MODIFIERS
                # SendInput 只确认事件入队，浏览器可能稍后才读取剪贴板。
                auto_delay = 300
                try:
                    hotkeys.send_paste()
                except hotkeys.IncompleteInput as exc:
                    if not exc.sent:
                        auto_delay = 0
                        return winutil.InputIssue.REJECTED
                    return winutil.InputIssue.PARTIAL
                except OSError:
                    return winutil.InputIssue.UNCERTAIN
                # 入队只证明发送动作；网站可能拦截、截断或延迟消费。
                return winutil.InputIssue.SENT_UNCONFIRMED
            if (not isinstance(fresh, winutil.EditReplacement)
                    or edit.selection != fresh.selection or edit.initial_length != fresh.initial_length
                    or edit.buffer.value != fresh.buffer.value):
                return winutil.InputIssue.CHANGED
            result = fresh.replace(paste=True)
            if result == winutil.InputIssue.PASTE_TIMEOUT:
                token.wait_for = fresh.hwnd
            return result
        finally:
            if not direct and auto_delay:
                self._auto_paste_until = time.monotonic() + auto_delay / 1000
                self.after(auto_delay, self._expire_clipboard, token)
            elif not direct and not manual:
                self._expire_clipboard(token)
                # 恢复加锁期间也可能发生外部复制。不能让自动补救再覆盖新内容或待恢复的快照。
                self._protect_clipboard = self._temporary is token or token.superseded is True

    def _restore_clipboard(self):
        token = getattr(self, "_temporary", None)
        if token is not None:
            if time.monotonic() < self._auto_paste_until:
                return False
            if token.wait_for and token.current() and not winutil.paste_finished(token.wait_for):
                return False
            start = time.monotonic()
            if not token.restore():
                self._event("paste", "restore", "pending", start)
                return False
            self._event("paste", "restore", "superseded" if token.superseded is True else "restored", start)
        self._temporary = None
        return True

    def _expire_clipboard(self, token, attempts=4):
        if token is not self._temporary or self._restore_clipboard():
            return
        if attempts:
            self.after(150, self._expire_clipboard, token, attempts - 1)
        else:
            token.close()
            self._temporary = None
            self.post("notice", "未能恢复剪贴板，请检查内容")

    def _copy_text(self, text: str, *, automatic=False) -> bool:
        start = time.monotonic()
        self._receipt = 0
        self._copy_status = ""
        path = "auto_copy" if automatic else "copy"
        if "\0" in text:  # 剪贴板在 NUL 处提前终止，不能将前缀当成全文。
            return False
        try:
            self._receipt = pasteboard.copy_final(text)
            self._event(path, "publish", "verified", start)
            # 新写入已验证，旧恢复任务不再拥有剪贴板。
            if getattr(self, "_temporary", None) is not None:
                self._temporary.close()
                self._temporary = None
            return True
        except Exception as exc:
            if isinstance(exc, pasteboard.Replaced):
                self._copy_status = "已复制，随后被替换"
            elif isinstance(exc, pasteboard.Unverified):
                self._copy_status = "已写入，未能核实"
            elif isinstance(exc, pasteboard.ClipboardBusy):
                self._copy_status = "剪贴板忙，请再复制"
            elif isinstance(exc, pasteboard.ClipboardChanged):
                self._copy_status = "剪贴板已变，未复制"
            self._event(path, "publish", type(exc).__name__, start)
            log.warning("无法复制听写结果：%s", type(exc).__name__)
            return False

    @staticmethod
    def _long_text(text):
        return len(text) >= 80 or "\n" in text or "\r" in text

    @staticmethod
    def _modifiers_down():
        return any(hotkeys.user32.GetAsyncKeyState(vk) & hotkeys.DOWN
                   for vk in (0x12, 0x10, 0x11, 0x5B, 0x5C))

    @staticmethod
    def _type_text(text, target, mode="smart", check_web=None):
        if not target:
            return winutil.InputIssue.MISSING
        for _ in range(30):
            if not Controller._modifiers_down():
                break
            time.sleep(0.01)
        else:
            return winutil.InputIssue.MODIFIERS
        if winutil.input_target() != target:
            return winutil.InputIssue.CHANGED
        if winutil.needs_admin_for_foreground():
            return winutil.InputIssue.DENIED
        issue = check_web(target) if check_web else None
        if issue:
            return issue
        use_paste = (mode in ("paste", "retry_paste")
                     or (mode == "smart_paste" and Controller._long_text(text))
                     or (mode == "smart" and ("\n" in text or "\r" in text)))
        # 对控制台保留原有长文保护，即使普通单行长文现在直接走键盘。
        guard_console = use_paste or (mode == "smart" and Controller._long_text(text))
        edit = winutil.prepare_input(target, text, allow_paste=guard_console)
        if isinstance(edit, str):
            return edit
        if Controller._modifiers_down():
            return winutil.InputIssue.MODIFIERS
        if winutil.input_target() != target:
            return winutil.InputIssue.CHANGED
        if isinstance(edit, winutil.EditReplacement):
            if mode in ("smart", "smart_paste"):
                return edit.replace()
            if mode in ("paste", "retry_paste"):
                return edit
        if use_paste:
            if mode == "smart":
                return winutil.InputIssue.CHOOSE
            return winutil.InputIssue.SHORTCUT if mode in ("smart_paste", "retry_paste") else winutil.InputIssue.MANUAL
        try:
            hotkeys.send_text(text)
        except ValueError:
            return winutil.InputIssue.SPECIAL
        except hotkeys.IncompleteInput as exc:
            if exc.sent:
                return winutil.InputIssue.PARTIAL
            return winutil.InputIssue.REJECTED
        except OSError:
            return winutil.InputIssue.UNCERTAIN
        return winutil.InputIssue.KEYS_SENT

    # -- 设置 ----------------------------------------------------------
    def open_settings(self, page="") -> None:
        if not self.native_settings.open(page):
            self.settings_unavailable()
        elif page == "quick_first" and self.cfg.pop("quick_start_pending", None) is True:
            # 窗口已接收首次设置请求。关闭和跳过都不需要提交草稿。
            try:
                cfg_mod.mark_quick_start_shown()
            except (OSError, ValueError) as exc:
                log.warning("无法记录首次提示，下次启动可能再次显示：%s", type(exc).__name__)

    def settings_unavailable(self) -> None:
        ctypes.windll.user32.MessageBoxW(
            None, "无法打开设置。请检查程序目录中的 cetoura-settings.exe 是否完整且版本匹配。", "鲸尾设置", 0x10)

    def apply_settings(self, new_cfg: dict, merge=None, asr_keys=None, *, reset_scope=None) -> None:
        if self.state != "idle" or self.capturing_key:
            raise ValueError("请先结束听写或按键检测，再应用设置。")
        if not hotkeys.parse_combo(new_cfg["hotkey"]):
            raise ValueError("热键无法识别，请重新录制。")
        if new_cfg.get("delivery_mode") == "keyboard" and not self._restore_clipboard():
            raise ValueError("剪贴板正在使用中，请稍后再切换。")
        if merge is not None:
            if merge.paths != (self.lexicon_path, paths.dict_path(new_cfg["dict_location"])):
                raise ValueError("词库位置已改变，请重新应用设置。")
            merge.apply()
        if reset_scope is not None:
            target, lexicon = self.lexicon_path, self.lexicon
        else:
            target = paths.prepare_dict(new_cfg["dict_location"])
            lexicon = postprocess.load_lexicon(target)
        effective = online_asr.local_config(new_cfg)
        previous = online_asr.local_config(self.cfg)
        reload_model = any(previous.get(k) != effective.get(k) for k in
                           ("_model_blocked", "model_dir", "model_file", "tokens_file", "language", "num_threads", "vad_model", "engine",
                            "qwen_final", "qwen_hotwords", "stream_preview", "partial_enabled"))
        reload_model |= (not online_asr.remote(new_cfg) and self.cfg.get("preload_local", True) != new_cfg.get("preload_local", True))
        switch_backend = any(self.cfg.get(k) != new_cfg.get(k)
                             for k in ("final_backend", "cuda_standby"))
        # Changing only text cleanup must not unload the resident speech model.
        reload_model |= (online_asr.remote(self.cfg) != online_asr.remote(new_cfg) or
                         online_asr.streaming(self.cfg) != online_asr.streaming(new_cfg))
        if reset_scope is not None:
            cfg_mod.save_reset(new_cfg, reset_scope)
        else:
            with envfile.staged_keys(asr_keys):
                cfg_mod.save(new_cfg)
            try:
                envfile.remove_asr_keys(self.cfg, new_cfg)
            except (OSError, ValueError):
                self.post("notice", "配置已保存，旧密钥未能从 .env 清除")
        self.lexicon_path, self.lexicon = target, lexicon
        self.drop_retry()
        self.cfg = new_cfg
        from .data_store import configure_log
        if _logging_started:
            configure_log(new_cfg)
        self.timings.enable(new_cfg.get("log_timing"))
        self._sample = timing.OFF
        self.engine.cfg = effective
        self.recorder.cfg = self.cfg
        self.overlay.cfg = self.cfg
        self.archive.cfg = self.cfg
        self.register_hotkeys()
        if self.tray:
            self.tray.update_menu()
        self.needs_setup = not online_asr.remote(new_cfg) and not online_asr.local_files(new_cfg)
        if self.needs_setup:
            self.engine.close()
        elif reload_model or (not online_asr.remote(self.cfg) and not self.engine.loaded):
            if self._should_preload():
                self.reload_model()
            elif reload_model:
                self.engine.close()
        elif switch_backend and self.engine.loaded:
            self.engine.switch_backend()
        if self.tray and (reload_model or switch_backend):
            self.game.watch.refresh()
        log.info("设置已保存")

    def reload_dict(self) -> None:
        self.lexicon = postprocess.load_lexicon(self.lexicon_path)
        log.info("词库已重载：%d 条", len(self.lexicon.entries))

    def _should_preload(self):
        if online_asr.remote(self.cfg):
            return (not online_asr.streaming(self.cfg) and self.cfg.get("partial_enabled")
                    and self.cfg.get("overlay_enabled", True) and online_asr.local_files(self.cfg))
        return self.cfg.get("preload_local", True) is True

    def _begin_load(self):
        if self._loading is not None and self._loading.is_alive():
            return
        self._loading = threading.Thread(target=self._safe_load, daemon=True)
        self._loading.start()

    def _safe_load(self) -> None:
        if online_asr.streaming(self.cfg):
            # 实时方案由服务端生成预览和定稿。只有回退时才需要加载本地模型。
            return
        if online_asr.remote(self.cfg) and (not self.cfg.get("partial_enabled") or
                                            not online_asr.local_files(self.cfg)):
            return
        try:
            self.engine.load()
            if self.state != "idle":
                return
            if self.engine.cfg.get("qwen_final") and self.engine._final is None and self.engine.gpu is None:
                self.post("notice", "千问模型加载失败，暂用快速模型")
            if self.cfg.get("partial_enabled") and self.cfg.get("stream_preview") and not self.engine.streaming:
                self.post("notice", "流式预览加载失败，暂用快速模型")
            log.info("模型已重新加载，定稿 %s，流式预览 %s",
                     "Qwen3-ASR" if self.engine._final else self.cfg["engine"], self.engine.streaming)
        except Exception as exc:  # noqa: BLE001
            log.exception("重新加载模型失败")
            if self.state == "idle":
                self.post("notice", str(exc))

    def reload_model(self) -> None:
        self.engine.close()
        self.game.watch.refresh()
        if not online_asr.streaming(self.cfg):
            self.overlay.flash("重新加载模型…")
        self._begin_load()

    def open_dict(self) -> None:
        self.open_settings("manage_words")

    # -- 热键 ----------------------------------------------------------
    def register_hotkeys(self) -> None:
        """用轮询式全局热键（GetAsyncKeyState），不依赖键盘钩子链。"""
        try:
            if getattr(self, "_hotkey_poller", None) is not None:
                self._hotkey_poller.stop()
            if getattr(self, "_esc_poller", None) is not None:
                self._esc_poller.stop()
        except Exception:
            pass
        self._hotkey_poller = None
        self._esc_poller = None

        key = str(self.cfg.get("hotkey", "right ctrl"))
        mode = str(self.cfg.get("mode", "hold"))
        self._press_time = None
        poller = hotkeys.HotkeyPoller(
            key,
            on_press=lambda: self.post("press", (time.monotonic(), winutil.input_target())),
            on_release=lambda: self.post("release", time.monotonic()),
        )
        if not poller.valid:
            self.hotkey_status = f"热键无法解析：{key}（请在设置里点「录制…」重录）"
            log.warning(self.hotkey_status)
            self.post("error", self.hotkey_status)
            return
        try:
            poller.start()
            self._hotkey_poller = poller
            esc = hotkeys.HotkeyPoller(
                "esc",
                on_press=lambda: self.post("cancel", "hotkey"),
                on_release=lambda: None,
            )
            esc.start()
            self._esc_poller = esc
            self.hotkey_status = f"已注册：{key}（{mode}，轮询方式）"
            log.info("热键已注册：%s (%s)，轮询组合=%s", key, mode, poller.combo)
        except Exception as exc:  # noqa: BLE001
            log.exception("热键注册失败")
            self.hotkey_status = f"注册失败：{exc}"
            self.post("error", f"热键注册失败（{key}）：{exc}")

    # -- 退出 ----------------------------------------------------------
    def quit(self) -> None:
        self.drop_retry()
        self.game.watch.stop()
        self._sample.finish("quit")
        remaining = self._auto_paste_until - time.monotonic()
        if remaining > 0:
            time.sleep(remaining)
        if not self._restore_clipboard():
            self._temporary.close()
        if getattr(self, "workbench", None):
            self.workbench.close()
        if self.native_settings:
            self.native_settings.close()
        self.session += 1
        if self._finishing:
            self._finishing.cancel()
        self.engine.shutdown_gpu()
        if self._live:
            samples = self.recorder.stop()
            if self._stats:
                self._stats.samples = samples.size
            self._live.cancel()
        self._settle("cancelled")
        try:
            if getattr(self, "_hotkey_poller", None) is not None:
                self._hotkey_poller.stop()
            if getattr(self, "_esc_poller", None) is not None:
                self._esc_poller.stop()
        except Exception:
            pass
        try:
            self.overlay.destroy()
        except Exception:
            pass
        try:
            if self.tray is not None:
                self.tray.stop()
        except Exception:
            pass
        log.info("退出")
        self.timings.shutdown()
        self.stopping = True
        for event in self.timers.queue:
            self.timers.cancel(event)

    def after(self, ms, callback, *args):
        if not self.stopping:
            self.timers.enter(ms / 1000, 0, callback, args)  # 与托盘事件在同一线程处理。

    # -- 演示（用于截图/自检）------------------------------------------
    def _demo(self) -> None:
        samples = [
            "项目速记，整理本周的工作要点",
            "项目速记，整理本周的工作要点，记录接下来的安排",
            "项目速记，整理本周的工作要点，记录接下来的安排。用快捷键开始下一段听写。",
        ]
        self.overlay.start_listening()
        for idx, text in enumerate(samples):
            self.after(900 * (idx + 1), lambda t=text: (
                self.overlay.set_level(0.8), self.overlay.set_text(t)))
        self.after(3600, lambda: self.overlay.set_text(samples[-1], state="confirm"))
        self.after(7500, self.quit)

    # -- 主循环 --------------------------------------------------------
    def run(self) -> None:
        self.tray = tray_mod.build(self)
        tray_mod.start(self.tray)
        if not self.demo:
            self.register_hotkeys()
        if not self.demo and self.cfg.get("quick_start_pending") is True:
            self.after(60, self.open_settings, "quick_first")
        elif self.needs_setup:
            self.after(60, self.open_settings, "engine")
        if not self.needs_setup and self._should_preload():
            self._begin_load()
        self.after(40, self.poll)
        log.info("启动完成，设置目录 %s，录音归档 %s", paths.settings_dir(), self.archive.base_dir)
        log.info("权限：%s", winutil.describe())
        if self.demo:
            self.after(600, self._demo)
        while not self.stopping:
            try:
                self.timers.run()
                break
            except Exception:
                log.exception("定时任务失败")


# --------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cetoura", description="本地快捷键听写")
    parser.add_argument("--demo", action="store_true", help="显示浮窗演示后退出（自检用）")
    parser.add_argument("--wav", type=Path, help="离线识别一个 16k 单声道 wav")
    parser.add_argument("--list-devices", action="store_true", help="列出麦克风")
    parser.add_argument("--check", action="store_true", help="打印路径与配置检查")
    parser.add_argument("--check-vram", action="store_true", help="隔离自检本地 CUDA 显存观察与停止")
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args(argv)

    setup_logging()
    logging.getLogger().setLevel(args.log_level)

    if args.list_devices:
        import sounddevice as sd

        for idx, dev in enumerate(sd.query_devices()):
            if int(dev.get("max_input_channels", 0)) > 0:
                print(f"{idx:3d}  {dev['name']}")
        return 0

    if args.check:
        cfg = online_asr.local_config(cfg_mod.load())
        print(f"日志与诊断目录 : {paths.log_path().parent}")
        print(f"配置文件 : {paths.config_path()}")
        print(f"个人词库 : {paths.dict_path(cfg['dict_location'])}")
        print(f"录音归档 : {Archive.for_settings(cfg).base_dir}")
        print(f"日志     : {paths.log_path()}")
        print(f"模型目录 : {cfg['model_dir']}")
        if cfg.get("_model_blocked"):
            print("未授权读取 DSH 模型，请在设置中授权或选择其他目录。")
            return 0
        model = Path(cfg["model_dir"]) / cfg.get("model_file", "model.int8.onnx")
        print(f"模型文件 : {model} -> {'OK' if model.exists() else '缺失'}")
        print(f"基础模型与词表 : {'OK' if online_asr.local_files(cfg) else '缺失'}")
        print(f"VAD      : {cfg.get('vad_model')} -> {'OK' if Path(cfg['vad_model']).exists() else '缺失'}")
        print(f"热键     : {cfg['hotkey']} ({cfg['mode']})")
        return 0

    if args.wav:
        cfg = online_asr.local_config(cfg_mod.load())
        engine = AsrEngine(cfg)
        engine.load()
        try:
            if engine.gpu:
                engine.gpu.started.wait(95)
            samples = read_wav(args.wav)
            t0 = time.perf_counter()
            raw = engine.decode(samples)
            cost = time.perf_counter() - t0
            log.info("离线验证完成，末段引擎=%s，流式预览已加载=%s，耗时 %.2fs，%d 字",
                     engine.last_backend, engine.streaming, cost, len(raw))
        finally:
            engine.close()
        rules = postprocess.load_lexicon(paths.dict_path(cfg["dict_location"]))
        print(f"[{samples.size / audio.SAMPLE_RATE:.1f}s 音频 / {cost:.2f}s]")
        print("原始：", raw)
        print("后处理：", postprocess.normalize(raw, cfg, rules))
        return 0

    if args.check_vram:
        from . import vram_check
        if paths.settings_dir() != paths.program_dir():
            log.error("显存自检仅用于独立便携试用目录")
            return 1
        dpi_aware()
        return vram_check.run(Controller(demo=True))

    if not single_instance():
        print("cetoura 已在运行（托盘里看看）。")
        return 0

    dpi_aware()
    Controller(demo=args.demo).run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
