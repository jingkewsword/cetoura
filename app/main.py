# -*- coding: utf-8 -*-
"""cetoura —— 本地快捷键听写（托盘 + 浮窗 + 设置）。

入口：python -m app.main [--demo] [--wav FILE] [--list-devices] [--check]
"""

from __future__ import annotations

import argparse
import ctypes
import logging
import os
import queue
import sys
import threading
import time
import tkinter as tk
import wave
from pathlib import Path

import numpy as np

from . import audio
from . import config as cfg_mod
from . import hotkeys
from . import paths
from . import postprocess
from . import tray as tray_mod
from . import winutil
from .archive import Archive
from .asr import AsrEngine, ModelMissing
from .lexicon import Lexicon
from .llm import PostEditor
from .overlay import Overlay
from .pillwin import PillWindow
from .ui_settings import SettingsWindow
from .ui_words import WordListWindow

log = logging.getLogger("cetoura")
_MUTEX = None


# --------------------------------------------------------------------------
def setup_logging() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    logging.basicConfig(
        filename=str(paths.log_path()),
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        encoding="utf-8",
    )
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
    def __init__(self, demo: bool = False):
        self.demo = demo
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.title("cetoura")
        self.cfg = cfg_mod.load()
        cfg_mod.save_default_if_missing()
        if not demo:
            # 模型真的缺了才弹一次向导；填好之后不再打扰。
            try:
                from . import ui_setup

                if ui_setup.missing_requirements(self.cfg):
                    log.info("语音模型缺失，打开首次设置向导")
                    ui_setup.open_setup(self.cfg, parent=self.root)
                    self.cfg = cfg_mod.load()
            except Exception:  # noqa: BLE001
                log.exception("首次设置向导打开失败，按当前配置继续")
        self.engine = AsrEngine(self.cfg)
        self.recorder = audio.Recorder(self.cfg)
        self.overlay = self._make_overlay()
        self.settings_win: SettingsWindow | None = None
        self.words_win: WordListWindow | None = None
        self._lexicon_path = paths.dict_path()
        self.lexicon = postprocess.load_lexicon(self._lexicon_path)
        self.archive = Archive(paths.base_dir(), self.cfg)
        self._editor: PostEditor | None = None
        self.q: queue.Queue = queue.Queue()
        self.state = "idle"
        self.tray = None
        self._partial_busy = False
        self._capture_id = 0
        self._target = None
        self._mutex_hooks: list = []
        self.pending_text = ""
        self._last_partial = ""
        self.last_trigger = ""
        self.set_overlay_callbacks()

    def _make_overlay(self):
        """优先用分层窗口（逐像素抗锯齿、高帧率）；失败回退 Tk 版本。"""
        pill = PillWindow(self.cfg)
        try:
            if pill.start():
                log.info("胶囊浮窗：分层窗口模式")
                return pill
        except Exception:  # noqa: BLE001
            log.exception("分层窗口不可用，回退 Tk 浮窗")
        log.info("胶囊浮窗：Tk 回退模式")
        return Overlay(self.root, self.cfg)

    def set_overlay_callbacks(self) -> None:
        self.overlay.on_cancel = lambda: self.post("cancel")
        self.overlay.on_confirm = lambda: self.post("confirm")

    # -- 事件总线 ------------------------------------------------------
    def post(self, cmd: str, payload=None) -> None:
        self.q.put((cmd, payload))

    def post_trigger(self, cmd: str) -> None:
        # Capture the actual target on the hotkey thread, before the UI queue.
        self.post(cmd, ("hotkey", winutil.input_target()))

    def poll(self) -> None:
        try:
            while True:
                cmd, payload = self.q.get_nowait()
                try:
                    self.handle(cmd, payload)
                except Exception as exc:  # noqa: BLE001
                    log.exception("处理 %s 失败", cmd)
                    print(f"[error] {cmd}: {exc}")
        except queue.Empty:
            pass
        self.root.after(40, self.poll)

    def handle(self, cmd: str, payload) -> None:
        if cmd in ("press", "release", "toggle"):
            self.last_trigger, target = payload if isinstance(payload, tuple) else (payload or "unknown", None)
            log.info("事件 %s（来源：%s）", cmd, self.last_trigger)
        if cmd == "press":
            self.start_recording(target)
        elif cmd == "release":
            self.stop_recording()
        elif cmd == "toggle":
            (self.stop_recording() if self.state == "recording" else self.start_recording(target))
        elif cmd == "cancel":
            self.cancel_recording()
        elif cmd == "confirm":
            self.confirm_action()
        elif cmd in ("partial", "final", "decode_error"):
            capture_id, value = payload
            if capture_id != self._capture_id:
                return
            if cmd == "partial" and self.state == "recording":
                self._last_partial = value or ""
                self.overlay.set_text(self._last_partial)
            elif cmd == "final" and self.state == "decoding":
                self.on_final(value or "")
            elif cmd == "decode_error" and self.state == "decoding":
                self._clear_capture()
                self.overlay.flash(value)
        elif cmd == "error":
            self.overlay.flash(payload or "出错了")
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
            self.reload_model()
        elif cmd == "about":
            from . import about

            about.open_about(self.root)
        elif cmd == "quit":
            self.quit()
        elif cmd == "diag":
            self.write_diagnostics()
        elif cmd == "elevate":
            self.restart_as_admin()
        elif cmd == "diag_done":
            self.overlay.flash(f"诊断报告：{payload}")

    # -- 录音流程 ------------------------------------------------------
    def start_recording(self, target=None) -> None:
        if self.state != "idle":
            return
        try:
            if not self.engine.loaded:
                self.engine.load()
            self.recorder.cfg = self.cfg
            self.recorder.start()
        except ModelMissing as exc:
            self.post("error", str(exc))
            return
        except Exception as exc:  # noqa: BLE001
            log.exception("启动录音失败")
            self.post("error", f"麦克风启动失败：{exc}")
            return
        self._capture_id += 1
        capture_id = self._capture_id
        self._target = target
        self.state = "recording"
        self.pending_text = ""
        self._last_partial = ""
        self.overlay.start_listening()
        tray_mod.set_state(self.tray, True)
        self.root.after(120, self.partial_tick, capture_id)
        self.root.after(120, self.level_tick, capture_id)
        log.info("开始录音（来源：%s）", self.last_trigger or "unknown")

    def stop_recording(self) -> None:
        if self.state != "recording":
            return
        samples = self.recorder.stop()
        self.state = "decoding"
        tray_mod.set_state(self.tray, False)
        if samples.size < audio.SAMPLE_RATE * 0.25 and not self._last_partial:
            log.info("录音太短（%.2fs），忽略", samples.size / audio.SAMPLE_RATE)
            self.overlay.flash("（录音太短）")
            self._clear_capture()
            return
        rms = self.recorder.rms(samples)
        peak = float(np.max(np.abs(samples))) if samples.size else 0.0
        log.info("录音 %.1fs，rms=%.5f，peak=%.3f，已有实时文本=%s",
                 samples.size / audio.SAMPLE_RATE, rms, peak, bool(self._last_partial))
        # 静音判定：默认门限很低；只要「实时结果出现过」或「有明显峰值」就不拦
        if not self._last_partial and rms < float(self.cfg.get("min_rms", 0.0015)) and peak < 0.02:
            log.info("低于静音门限（rms=%.5f），忽略", rms)
            self.overlay.flash("（没听到声音）")
            self._clear_capture()
            return
        self.overlay.show_busy()
        threading.Thread(target=self._decode_worker,
                         args=(self._capture_id, samples, self._last_partial, self.last_trigger),
                         daemon=True).start()
        log.info("结束录音，%.1fs", samples.size / audio.SAMPLE_RATE)

    def _clear_capture(self) -> None:
        self._capture_id += 1
        self._target = None
        self.pending_text = ""
        self.state = "idle"
        tray_mod.set_state(self.tray, False)

    def cancel_recording(self) -> None:
        if self.state not in ("recording", "decoding", "awaiting_confirm"):
            return
        if self.state == "recording":
            self.recorder.stop()
        self._clear_capture()
        self.overlay.flash("已取消")
        log.info("用户取消")

    def _decode_worker(self, capture_id: int, samples: np.ndarray,
                       last_partial: str, trigger: str) -> None:
        try:
            raw = self.engine.decode(samples)
            if capture_id != self._capture_id:
                return
            text = postprocess.normalize(raw, self.cfg, self.lexicon)
            if not postprocess.has_content(text) and last_partial:
                # 整段解码失败但实时结果有内容 → 用实时结果兜底，绝不丢字
                text = postprocess.normalize(last_partial, self.cfg, self.lexicon)
                log.info("整段解码为空，回退到实时结果")
            if not postprocess.has_content(text):
                text = ""
            # 可选：AI 整理（默认关闭；失败自动回退原文）
            if text and self.cfg.get("llm_enabled", False):
                text = self._ai_edit(text)
            if capture_id != self._capture_id:
                return
            if text and self.cfg.get("debug_capture", False):
                self.archive.save(samples, text, {
                    "trigger": trigger,
                    "hotkey": self.cfg.get("hotkey"),
                    "mode": self.cfg.get("mode"),
                    "language": self.cfg.get("language"),
                    "raw": raw,
                    "llm": bool(self.cfg.get("llm_enabled", False)),
                })
            self.post("final", (capture_id, text))
        except Exception as exc:  # noqa: BLE001
            log.exception("识别失败")
            self.post("decode_error", (capture_id, f"识别失败：{exc}"))

    def _get_editor(self) -> PostEditor:
        if self._editor is None:
            self._editor = PostEditor(self.cfg, glossary="、".join(self.lexicon.glossary))
        return self._editor

    def _ai_edit(self, text: str) -> str:
        try:
            editor = self._get_editor()
            if not editor.available():
                log.info("AI 整理已开启但没找到可用 key，跳过")
                return text
            t0 = time.time()
            edited = editor.edit(text) or text
            if not postprocess.has_content(edited):
                return text
            log.info("AI 整理 %.1fs，%d 字 → %d 字", time.time() - t0, len(text), len(edited))
            return edited
        except Exception:  # noqa: BLE001
            log.exception("AI 整理失败，使用原文")
            return text

    def on_final(self, text: str) -> None:
        if not text:
            self._clear_capture()
            self.overlay.flash("（没识别出内容）")
            return
        if self.cfg.get("paste", True):
            self.deliver(text)
        else:
            self.pending_text = text
            self.state = "awaiting_confirm"
            self.overlay.show_confirm(text)
            self._log_result("待确认", text)

    def deliver(self, text: str) -> None:
        reason = self.paste(text)
        if reason == "clipboard":
            self.pending_text = text
            self.state = "awaiting_confirm"
            self.overlay.show_confirm(text)
            log.warning("剪贴板不可用，保留识别结果待重试")
            return
        self._clear_capture()
        if reason:
            self.overlay.flash(reason)
            self._log_result("仅复制", text)
        else:
            self.overlay.set_text(text, state="idle")
            self.overlay.hide_after(float(self.cfg.get("overlay_hold_seconds", 3.0)))
            self._log_result("已发送粘贴按键", text)

    def _log_result(self, stage: str, text: str) -> None:
        """隐私：默认只记字数，不把识别文本写进日志。"""
        if self.cfg.get("log_transcript", False):
            log.info("结果（%s）：%s", stage, text)
        else:
            log.info("结果（%s）：%d 字（文本未记录，见设置→隐私）", stage, len(text))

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

    def level_tick(self, capture_id: int) -> None:
        if capture_id != self._capture_id or self.state != "recording":
            return
        snap = self.recorder.snapshot()
        if snap.size:
            tail = snap[-4800:]
            self.overlay.set_level(min(1.0, self.recorder.rms(tail) * 6.0))
        self.root.after(110, self.level_tick, capture_id)

    def partial_tick(self, capture_id: int) -> None:
        if capture_id != self._capture_id or self.state != "recording":
            return
        if self.cfg.get("partial_enabled", True) and not self._partial_busy:
            snap = self.recorder.snapshot()
            if snap.size > audio.SAMPLE_RATE * 0.6:
                self._partial_busy = True
                threading.Thread(target=self._partial_worker, args=(capture_id, snap), daemon=True).start()
        interval = int(float(self.cfg.get("partial_interval", 0.7)) * 1000)
        self.root.after(max(200, interval), self.partial_tick, capture_id)

    def _partial_worker(self, capture_id: int, snap: np.ndarray) -> None:
        try:
            text = self.engine.decode_partial(snap)
            self.post("partial", (capture_id, text))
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
            lines.append(f"数据目录：{paths.base_dir()}")
            lines.append(f"权限：{winutil.describe()}")
            lines.append(f"热键：{self.cfg.get('hotkey')} ({self.cfg.get('mode')})"
                         f" → {getattr(self, 'hotkey_status', '?')}")
            lines.append(f"模型：{self.cfg.get('model_dir')}")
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
                import sounddevice as sd

                rec = sd.rec(int(2.0 * audio.SAMPLE_RATE), samplerate=audio.SAMPLE_RATE,
                             channels=1, dtype="float32")
                sd.wait()
                samples = rec[:, 0] if hasattr(rec, "ndim") else rec
                rms = float(np.sqrt(np.mean(np.square(samples))))
                peak = float(np.max(np.abs(samples)))
                lines.append(f"2 秒麦克风采样：rms={rms:.5f} peak={peak:.3f}"
                             f"{'（几乎无声，检查麦克风/权限/默认设备）' if peak < 0.02 else ''}")
            except Exception as exc:  # noqa: BLE001
                lines.append(f"麦克风测试失败：{exc}")
            try:
                available = self._get_editor().available() if self.cfg.get("llm_enabled") else False
                lines.append(f"AI 整理：开关={self.cfg.get('llm_enabled')} key可用={available}")
            except Exception as exc:  # noqa: BLE001
                lines.append(f"AI 整理检查失败：{exc}")
            try:
                count, mb = self.archive.stats()
                lines.append(f"调试归档：{count} 条 / {mb:.1f} MB")
            except Exception:
                pass
            out = paths.base_dir() / f"diag-{time.strftime('%Y%m%d-%H%M%S')}.txt"
            out.write_text("\n".join(lines) + "\n", encoding="utf-8")
            log.info("诊断报告已写入 %s", out)
            try:
                os.startfile(str(out))
            except Exception:
                pass
            self.post("diag_done", str(out))

        threading.Thread(target=work, daemon=True).start()

    # -- 粘贴 ----------------------------------------------------------
    def paste(self, text: str) -> str | None:
        """先复制，再仅向仍匹配的原输入目标发送 Ctrl+V。"""
        import pyperclip

        old = None
        if self.cfg.get("restore_clipboard", False):
            try:
                old = pyperclip.paste()
            except Exception:  # noqa: BLE001
                pass
        try:
            pyperclip.copy(text)
        except Exception as exc:  # noqa: BLE001
            log.warning("剪贴板不可用：%s", exc)
            return "clipboard"

        target = self._target
        fallback = "已复制：输入目标已变化或无法确认，请手动粘贴"
        if target is None or winutil.input_target() != target:
            return fallback
        if winutil.needs_admin_for_foreground():
            return "已复制：目标窗口是管理员权限，请手动粘贴"
        # 权限查询后再核对一次，不抢回原窗口的焦点。
        if winutil.input_target() != target:
            return fallback
        try:
            sent = hotkeys.send_paste()
        except Exception as exc:  # noqa: BLE001
            log.warning("发送粘贴按键失败：%s", exc)
            sent = False
        if not sent:
            return "已复制：未能发送全部粘贴按键，请手动粘贴"
        if old is not None:
            def restore() -> None:
                try:
                    if pyperclip.paste() == text:
                        pyperclip.copy(old)
                except Exception:  # noqa: BLE001
                    pass
            self.root.after(300, restore)
        return None

    # -- 设置 ----------------------------------------------------------
    def open_settings(self) -> None:
        if self.settings_win is None:
            self.settings_win = SettingsWindow(self)
        self.settings_win.open()

    def apply_settings(self, new_cfg: dict) -> None:
        self.cfg = new_cfg
        cfg_mod.save(self.cfg)
        self.recorder.cfg = self.cfg
        self.overlay.cfg = self.cfg
        self.archive.cfg = self.cfg
        self.reload_dict()
        self.register_hotkeys()
        self.engine.close()
        threading.Thread(target=self._safe_load, daemon=True).start()
        log.info("设置已保存")

    def reload_dict(self) -> None:
        self.lexicon = postprocess.load_lexicon(paths.dict_path())
        self._editor = None  # 词表变了，重建 AI 整理器
        log.info("词库已重载：%d 条", len(self.lexicon.entries))

    def _safe_load(self) -> None:
        try:
            self.engine.load()
            log.info("模型已重新加载")
        except Exception as exc:  # noqa: BLE001
            log.exception("重新加载模型失败")
            self.post("error", str(exc))

    def reload_model(self) -> None:
        self.engine.close()
        self.overlay.flash("重新加载模型…")
        threading.Thread(target=self._safe_load, daemon=True).start()

    def open_dict(self) -> None:
        """打开内置词典管理窗口（不再依赖 os.startfile）。"""
        if self.words_win is None:
            self.words_win = WordListWindow(self)
        self.words_win.open()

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
        toggle = mode == "toggle"
        poller = hotkeys.HotkeyPoller(
            key,
            on_press=(lambda: self.post_trigger("toggle")) if toggle
            else (lambda: self.post_trigger("press")),
            on_release=(lambda: None) if toggle
            else (lambda: self.post("release", "hotkey")),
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
        try:
            self.root.quit()
            self.root.destroy()
        except Exception:
            pass

    # -- 演示（用于截图/自检）------------------------------------------
    def _demo(self) -> None:
        samples = [
            "项目速记，整理本周的工作要点",
            "项目速记，整理本周的工作要点，记录接下来的安排",
            "项目速记，整理本周的工作要点，记录接下来的安排。把 DSH 的语音输入插件配置成快捷听写工具。",
        ]
        self.overlay.start_listening()
        for idx, text in enumerate(samples):
            self.root.after(900 * (idx + 1), lambda t=text: (
                self.overlay.set_level(0.8), self.overlay.set_text(t)))
        self.root.after(3600, lambda: self.overlay.set_text(samples[-1], state="confirm"))
        self.root.after(7500, self.quit)

    # -- 主循环 --------------------------------------------------------
    def run(self) -> None:
        self.tray = tray_mod.build(self)
        tray_mod.start(self.tray)
        self.register_hotkeys()
        threading.Thread(target=self._safe_load, daemon=True).start()
        self.root.after(40, self.poll)
        log.info("启动完成，数据目录 %s", paths.base_dir())
        log.info("权限：%s", winutil.describe())
        if self.demo:
            self.root.after(600, self._demo)
        self.root.mainloop()


# --------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cetoura", description="本地快捷键听写")
    parser.add_argument("--demo", action="store_true", help="显示浮窗演示后退出（自检用）")
    parser.add_argument("--wav", type=Path, help="离线识别一个 16k 单声道 wav")
    parser.add_argument("--list-devices", action="store_true", help="列出麦克风")
    parser.add_argument("--check", action="store_true", help="打印路径与配置检查")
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
        cfg = cfg_mod.load()
        print(f"数据目录 : {paths.base_dir()}")
        print(f"配置文件 : {paths.config_path()}")
        print(f"日志     : {paths.log_path()}")
        print(f"模型目录 : {cfg['model_dir']}")
        model = Path(cfg["model_dir"]) / cfg.get("model_file", "model.int8.onnx")
        print(f"模型文件 : {model} -> {'OK' if model.exists() else '缺失'}")
        print(f"VAD      : {cfg.get('vad_model')} -> {'OK' if Path(cfg['vad_model']).exists() else '缺失'}")
        print(f"热键     : {cfg['hotkey']} ({cfg['mode']})")
        return 0

    if args.wav:
        cfg = cfg_mod.load()
        engine = AsrEngine(cfg)
        engine.load()
        samples = read_wav(args.wav)
        t0 = time.time()
        raw = engine.decode(samples)
        cost = time.time() - t0
        rules = postprocess.load_dict(paths.dict_path())
        print(f"[{samples.size / audio.SAMPLE_RATE:.1f}s 音频 / {cost:.2f}s]")
        print("原始：", raw)
        print("后处理：", postprocess.normalize(raw, cfg, rules))
        return 0

    if not single_instance():
        print("cetoura 已在运行（托盘里看看）。")
        return 0

    dpi_aware()
    Controller(demo=args.demo).run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
