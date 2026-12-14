# -*- coding: utf-8 -*-
"""缺少识别模型时选择模型目录。可选的在线服务密钥只写入 .env。"""

from __future__ import annotations

import logging
import webbrowser
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, ttk

from . import config as cfg_mod
from . import envfile, paths

log = logging.getLogger("cetoura.setup")

# provider -> (显示名, 对应的 .env 变量名)
PROVIDERS: list[tuple[str, str, str]] = [
    ("auto", "自动（有 key 就用）", ""),
    ("local", "本机服务", ""),
    ("qwen", "千问（在「文字整理」中配置）", ""),
    ("opencode-go", "OpenCode Go", "OPENCODE_GO_API_KEY"),
    ("deepseek", "DeepSeek 官方", "DEEPSEEK_API_KEY"),
]
DOWNLOAD_PAGE = "https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"


def model_file_of(cfg: dict) -> Path:
    return Path(cfg.get("model_dir") or "") / cfg.get("model_file", "model.int8.onnx")


def missing_requirements(cfg: dict) -> list[str]:
    """缺什么就返回什么；空列表表示可以直接开工。"""
    problems: list[str] = []
    if not model_file_of(cfg).exists():
        problems.append("model")
    return problems


def dsh_model_dir() -> Path | None:
    """DSH 语音插件已经下好的模型目录（省一次 239MB 下载）。"""
    for cand in paths.dsh_model_candidates():
        if (cand / "model.int8.onnx").exists():
            return cand
    return None


class SetupDialog(tk.Toplevel):
    """极简向导：一个模型路径 + 一个可选 key。"""

    def __init__(self, cfg: dict, parent: tk.Misc | None = None):
        super().__init__(parent)
        self.cfg = cfg
        self.saved = False
        self.title("cetoura 首次设置")
        self.resizable(False, False)
        if parent is not None and parent.winfo_viewable():
            self.transient(parent)
        self.grab_set()

        pad = {"padx": 12, "pady": 6}
        row = 0

        ttk.Label(
            self,
            text="设置本地语音模型",
            font=("Microsoft YaHei UI", 11, "bold"),
        ).grid(row=row, column=0, columnspan=3, sticky="w", padx=12, pady=(12, 2))
        row += 1
        ttk.Label(
            self,
            text="可复用 DSH 的本地模型。只使用在线听写时，选「稍后再说」，从托盘设置进入「听写引擎」。",
            wraplength=440,
            justify="left",
        ).grid(row=row, column=0, columnspan=3, sticky="w", **pad)
        row += 1

        self.model_var = tk.StringVar(value=str(cfg.get("model_dir") or ""))
        ttk.Label(self, text="模型目录").grid(row=row, column=0, sticky="w", **pad)
        entry = ttk.Entry(self, textvariable=self.model_var, width=46)
        entry.grid(row=row, column=0, columnspan=2, sticky="we", padx=(90, 0), pady=6)
        row += 1

        btns = ttk.Frame(self)
        btns.grid(row=row, column=0, columnspan=3, sticky="w", **pad)
        ttk.Button(btns, text="选择已有目录…", command=self._pick_dir).pack(side="left")
        dsh = dsh_model_dir()
        ttk.Button(
            btns,
            text="用 DSH 的模型" if dsh else "DSH 模型未找到",
            command=self._use_dsh,
            state="normal" if dsh else "disabled",
        ).pack(side="left", padx=(8, 0))
        ttk.Button(btns, text="打开下载页", command=lambda: webbrowser.open(DOWNLOAD_PAGE)).pack(
            side="left", padx=(8, 0)
        )
        row += 1

        ttk.Separator(self, orient="horizontal").grid(
            row=row, column=0, columnspan=3, sticky="we", padx=12, pady=10
        )
        row += 1

        ttk.Label(
            self,
            text="AI 整理可选。填写密钥不会自动启用。手动生成预览或单独开启API 清理后，文字会发给所选服务。",
            wraplength=440,
            justify="left",
        ).grid(row=row, column=0, columnspan=3, sticky="w", **pad)
        row += 1

        self.provider_var = tk.StringVar(value=self._provider_label(cfg.get("llm_provider") or "auto"))
        ttk.Label(self, text="服务").grid(row=row, column=0, sticky="w", **pad)
        combo = ttk.Combobox(
            self,
            textvariable=self.provider_var,
            values=[label for _, label, _ in PROVIDERS],
            state="readonly",
            width=28,
        )
        combo.grid(row=row, column=0, columnspan=2, sticky="w", padx=(90, 0), pady=6)
        combo.bind("<<ComboboxSelected>>", lambda _e: self._sync_key_hint())
        row += 1

        self.key_var = tk.StringVar()
        ttk.Label(self, text="API Key").grid(row=row, column=0, sticky="w", **pad)
        ttk.Entry(self, textvariable=self.key_var, show="•", width=46).grid(
            row=row, column=0, columnspan=2, sticky="we", padx=(90, 0), pady=6
        )
        row += 1

        self.hint = ttk.Label(self, text="", foreground="#666")
        self.hint.grid(row=row, column=0, columnspan=3, sticky="w", padx=12)
        row += 1

        actions = ttk.Frame(self)
        actions.grid(row=row, column=0, columnspan=3, sticky="e", padx=12, pady=(14, 12))
        ttk.Button(actions, text="稍后再说", command=self._cancel).pack(side="right")
        ttk.Button(actions, text="保存", command=self._save).pack(side="right", padx=(0, 8))

        self._sync_key_hint()
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.update_idletasks()
        self._center(parent)

    # -- 交互 ---------------------------------------------------------
    def _provider_key(self) -> str:
        label = self.provider_var.get()
        for pid, name, key in PROVIDERS:
            if name == label:
                return key
        return ""

    def _provider_label(self, pid: str) -> str:
        for p, name, _ in PROVIDERS:
            if p == pid:
                return name
        return PROVIDERS[0][1]

    def _sync_key_hint(self) -> None:
        if self.provider_var.get() == self._provider_label("qwen"):
            self.hint.configure(text="此处密钥留空。请在「文字整理 → 服务设置」中填写千问工作空间和密钥。")
            return
        if self.provider_var.get() == self._provider_label("local"):
            self.hint.configure(text="本机服务无需密钥。请在设置中填写本机接口和模型名称。")
            return
        key = self._provider_key()
        existing = envfile.read()
        if not key:
            self.hint.configure(text="自动模式：.env 里哪个 key 有就用哪个。")
        elif key in existing:
            self.hint.configure(text=f"{key} 已在 .env 里，留空则保持不变。")
        else:
            self.hint.configure(text=f"会写入 .env 的 {key}，不会提交到 git。")

    def _pick_dir(self) -> None:
        chosen = filedialog.askdirectory(title="选择包含 model.int8.onnx 的目录")
        if chosen:
            self.model_var.set(chosen)

    def _use_dsh(self) -> None:
        dsh = dsh_model_dir()
        if dsh:
            self.model_var.set(str(dsh))

    def _center(self, parent: tk.Misc | None) -> None:
        try:
            if parent is not None:
                self.geometry(f"+{parent.winfo_rootx() + 120}+{parent.winfo_rooty() + 120}")
        except tk.TclError:
            pass

    # -- 动作 ---------------------------------------------------------
    def _save(self) -> None:
        model_dir = Path(self.model_var.get().strip() or "")
        if not (model_dir / self.cfg.get("model_file", "model.int8.onnx")).exists():
            self.hint.configure(text=f"这个目录下没有 {self.cfg.get('model_file')}，换一个或先下载。")
            return

        self.cfg["model_dir"] = str(model_dir)
        vad = model_dir / "silero_vad.onnx"
        if vad.exists():
            self.cfg["vad_model"] = str(vad)
        elif model_dir.parent.name == "models":
            alt = model_dir.parent / "silero" / "silero_vad.onnx"
            if alt.exists():
                self.cfg["vad_model"] = str(alt)

        provider = ""
        for pid, name, _ in PROVIDERS:
            if name == self.provider_var.get():
                provider = "" if pid == "auto" else pid
        self.cfg["llm_provider"] = provider

        key = self.key_var.get().strip()
        if key:
            env_key = self._provider_key()
            if not env_key:
                self.hint.configure(text="请清空密钥，或选择对应的在线服务。")
                return
            envfile.upsert({env_key: key})
            log.info("API key 已写入 .env（%s）", env_key)

        cfg_mod.save(self.cfg)
        self.saved = True
        self.destroy()

    def _cancel(self) -> None:
        self.saved = False
        self.destroy()


def open_setup(cfg: dict, parent: tk.Misc | None = None) -> bool:
    """弹向导并等它关闭；返回是否保存了配置。"""
    dialog = SetupDialog(cfg, parent)
    dialog.wait_window()
    return dialog.saved
