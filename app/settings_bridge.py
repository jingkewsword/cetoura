"""GPUI 常用设置。只有主程序校验、保存配置和切换引擎。"""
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

from . import cleanup, gpu, online_asr
from .llm import PRESETS, preset_key
from .ui_engines import validate_cleanup

log = logging.getLogger("cetoura")
FLAGS = ("paste", "trim_period", "llm_enabled", "normalize_numbers", "normalize_cjk_spaces",
         "overlay_enabled", "partial_enabled", "stream_preview")
PAGES = ("dictate", "asr", "engine", "cleanup", "service", "overlay", "debug", "privacy")


def snapshot(cfg, status):
    p = online_asr.active(cfg)
    return dict(hotkey=cfg["hotkey"], mode=cfg["mode"], backend=gpu.selection(cfg),
                profile=p["name"], remote=online_asr.remote(cfg), status=str(status),
                provider=cfg.get("llm_provider") or "未选择",
                llm_task=preset_key(cfg.get("llm_task")), dict_location=cfg["dict_location"],
                **cleanup.options(p), **{k: bool(cfg.get(k)) for k in FLAGS})


def draft(cfg, values):
    if (not isinstance(values, dict) or values.get("mode") not in ("hold", "toggle", "hybrid")
            or values.get("backend") not in tuple(gpu.BACKENDS)
            or values.get("llm_task") not in tuple(PRESETS)
            or values.get("cleanup") not in cleanup.MODES
            or any(type(values.get(k)) is not bool for k in (*FLAGS, "pauses", "repeats"))):
        raise ValueError("无法读取设置，请重新打开窗口。")
    if values["cleanup"] == "local" and not (values["pauses"] or values["repeats"]):
        raise ValueError("请至少选择一项本机规则。")
    profiles = {p["id"]: dict(p) for p in (online_asr.LOCAL, *cfg.get("asr_profiles", []))}
    active = online_asr.active(cfg)["id"]
    cleanup.select(profiles[active], values["cleanup"], values["pauses"], values["repeats"])
    return dict(cfg, asr_profiles=list(profiles.values()), asr_active=active,
                mode=values["mode"], llm_task=values["llm_task"],
                final_backend=values["backend"], qwen_final=values["backend"] != "fast",
                **{k: values[k] for k in FLAGS})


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


class NativeSettings:
    def __init__(self, controller, details):
        self.controller = controller
        self.details = details
        self.process = None

    def _snapshot(self):
        c = self.controller
        status = "服务定稿" if online_asr.remote(c.cfg) else c.engine.final_status
        return snapshot(c.cfg, status)

    @staticmethod
    def _send(proc, data):
        proc.stdin.write(json.dumps(data, ensure_ascii=False) + "\n")
        proc.stdin.flush()

    def open(self):
        if self.process and self.process.poll() is None:
            _activate(self.process.pid)
            return True
        root = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]
        exe = root / "cetoura-settings.exe"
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
            self._send(proc, self._snapshot())
        except OSError:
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

    def handle(self, event, proc, data):
        if proc is not self.process:
            return
        if event == "settings_exit":
            self.close()
            if data:
                self.details.open()
            return
        if proc.poll() is not None:
            return
        try:
            if not isinstance(data, dict) or data.get("page") not in PAGES:
                raise ValueError("未知的设置页。")
            cfg = draft(self.controller.cfg, data.get("settings"))
            if data.get("action") == "advanced":
                self.details.open(data["page"], cfg)
                reply = dict(ok=True, message="")
            elif data.get("action") in ("apply", "save"):
                validate_cleanup(cfg)
                self.controller.apply_settings(cfg)
                reply = dict(ok=True, message="已应用", settings=self._snapshot())
            else:
                raise ValueError("无法识别设置操作。")
        except ValueError as exc:
            reply = dict(ok=False, message=str(exc))
        except Exception:
            log.exception("设置未能应用")
            reply = dict(ok=False, message="操作失败，请检查配置或打开详细设置。")
        try:
            self._send(proc, reply)
        except OSError:
            log.warning("设置窗口已关闭")

    def close(self):
        proc, self.process = self.process, None
        if proc:
            try:
                proc.stdin.close()
            except OSError:
                pass
            if proc.poll() is not None:
                proc.stdout.close()
