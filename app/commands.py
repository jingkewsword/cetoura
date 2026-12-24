"""主线程的队列命令。状态、定时器及会话编号仍归 Controller。"""
import logging
import os
import threading
import time

from . import hotkeys, paths, tray as tray_mod, web_focus, winutil
from .gpui_overlay import GpuiOverlay

log = logging.getLogger("cetoura")


class Commands:
    _cli_job = None

    def handle(self, cmd: str, payload) -> None:
        if cmd == "open_meeting":
            from . import tray_actions
            if not tray_actions.enabled(self, tray_actions.choice(self, cmd)):
                return
            from .meeting_panel import open_window
            open_window(self)
            return
        if cmd == "cli":
            from .control_host import dispatch
            dispatch(self, *payload)
            return
        if cmd == "cli_done":
            job, reply, result = payload
            if self._cli_job is job:
                self._cli_job = None
                reply.put(result)
            return
        if cmd == "tray_action":
            from .tray_actions import dispatch
            dispatch(self, payload)
            return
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
            if overlay is self.overlay and overlay.accepts(generation):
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
                        self.workbench.recovery_until = self._last_output_until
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
        if self._cli_job is not None:
            if cmd in ("press", "toggle"):
                self._cli_job.set()  # File work yields between segments.
            elif cmd in ("game_toggle", "reload_model", "settings", "history", "review", "open_dict", "about"):
                self.overlay.flash("本地任务处理中，请稍后再试")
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
