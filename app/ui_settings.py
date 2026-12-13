# -*- coding: utf-8 -*-
"""设置窗口（分页：听写 / 识别 / 浮窗与词库 / 调试与语料 / 隐私）。"""

from __future__ import annotations

import os
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from . import paths

LANGUAGES = [("自动识别", "auto"), ("中文", "zh"), ("英文", "en"),
             ("粤语", "yue"), ("日文", "ja"), ("韩文", "ko")]
PAD = {"padx": 10, "pady": 5}


class SettingsWindow:
    def __init__(self, controller):
        self.controller = controller
        self.root = controller.root
        self.win: tk.Toplevel | None = None
        self.progress_text = tk.StringVar(value="")

    # -- 窗口 ----------------------------------------------------------
    def open(self) -> None:
        if self.win is not None and self.win.winfo_exists():
            self.win.deiconify()
            self.win.lift()
            return
        cfg = dict(self.controller.cfg)
        win = tk.Toplevel(self.root)
        win.title("cetoura 设置")
        win.configure(bg="#f5f6f8")
        win.protocol("WM_DELETE_WINDOW", self._close)
        self.win = win

        nb = ttk.Notebook(win)
        nb.pack(fill="both", expand=True, padx=12, pady=(12, 0))
        self._page_dictate(nb, cfg)
        self._page_asr(nb, cfg)
        self._page_overlay(nb, cfg)
        self._page_ai(nb, cfg)
        self._page_debug(nb, cfg)
        self._page_privacy(nb, cfg)

        btns = tk.Frame(win, bg="#f5f6f8")
        btns.pack(fill="x", padx=14, pady=10)
        ttk.Button(btns, text="保存", command=self._save).pack(side="right", padx=6)
        ttk.Button(btns, text="取消", command=self._close).pack(side="right")

        self._refresh_archive_stat()
        win.update_idletasks()
        w, h = max(640, win.winfo_reqwidth()), max(560, win.winfo_reqheight() + 40)
        x = self.root.winfo_screenwidth() // 2 - w // 2
        y = self.root.winfo_screenheight() // 2 - h // 2
        win.geometry(f"{w}x{h}+{x}+{y}")
        win.minsize(w, h)

    @staticmethod
    def _tab(nb: ttk.Notebook, title: str) -> tk.Frame:
        frame = tk.Frame(nb, bg="#f5f6f8")
        nb.add(frame, text=title)
        body = tk.Frame(frame, bg="#f5f6f8")
        body.pack(fill="both", expand=True, padx=16, pady=14)
        return body

    @staticmethod
    def _label(parent, text: str, row: int):
        ttk.Label(parent, text=text).grid(row=row, column=0, sticky="w", **PAD)

    # -- 听写页 --------------------------------------------------------
    def _page_dictate(self, nb, cfg) -> None:
        body = self._tab(nb, "听写")
        self._label(body, "唤醒热键", 0)
        row = tk.Frame(body, bg="#f5f6f8")
        row.grid(row=0, column=1, sticky="w", **PAD)
        self.var_hotkey = tk.StringVar(value=cfg.get("hotkey", "right ctrl"))
        ttk.Entry(row, textvariable=self.var_hotkey, width=20).pack(side="left")
        ttk.Button(row, text="录制热键", width=9, command=self._record_hotkey).pack(side="left", padx=4)
        ttk.Button(row, text="按键自检", width=9, command=self._hotkey_selftest).pack(side="left")

        self.var_hotkey_status = tk.StringVar(value="")
        ttk.Label(body, textvariable=self.var_hotkey_status, foreground="#666",
                  wraplength=560).grid(row=1, column=0, columnspan=2, sticky="w", padx=10)
        ttk.Label(body, text="提示：若热键无反应，先点「自检」——一个键都收不到说明前台窗口是管理员权限"
                             "（UIPI 屏蔽），把本工具也用管理员身份运行。",
                  foreground="#888", wraplength=580, justify="left").grid(
            row=2, column=0, columnspan=2, sticky="w", padx=10, pady=(0, 6))

        self._label(body, "触发方式", 3)
        self.var_mode = tk.StringVar(value=cfg.get("mode", "hold"))
        ttk.Combobox(body, textvariable=self.var_mode, width=24, state="readonly",
                     values=["hold", "toggle"]).grid(row=3, column=1, sticky="w", **PAD)
        ttk.Label(body, text="hold = 按住说话、松开结束；toggle = 按一下开始、再按一下结束",
                  foreground="#666").grid(row=4, column=0, columnspan=2, sticky="w", padx=10)

        self._label(body, "麦克风", 5)
        self._devices = self._list_devices()
        self.var_device = tk.StringVar(value=self._device_label(cfg.get("device")))
        ttk.Combobox(body, textvariable=self.var_device, width=36, state="readonly",
                     values=[d[0] for d in self._devices]).grid(row=5, column=1, sticky="w", **PAD)

        self._label(body, "最长录音（秒）", 6)
        self.var_max = tk.IntVar(value=int(cfg.get("max_seconds", 120)))
        ttk.Spinbox(body, from_=5, to=600, textvariable=self.var_max, width=7).grid(
            row=6, column=1, sticky="w", **PAD)

        self._label(body, "权限", 7)
        perm_row = tk.Frame(body, bg="#f5f6f8")
        perm_row.grid(row=7, column=1, sticky="w", **PAD)
        try:
            from . import winutil

            perm_text = winutil.describe()
        except Exception:
            perm_text = ""
        tk.Label(perm_row, text=perm_text, bg="#f5f6f8", fg="#b45309",
                 font=("Microsoft YaHei UI", 9)).pack(side="left")
        ttk.Button(perm_row, text="以管理员身份重启",
                   command=self.controller.restart_as_admin).pack(side="left", padx=6)
        ttk.Label(body, text="说明：Windows 的 UIPI 规定，普通权限进程无法向「管理员权限的窗口」"
                             "发送键盘输入，也收不到发往那里的按键。若你要在管理员权限的程序里"
                             "（DSH 等）用听写，请以管理员身份运行本工具。",
                  foreground="#888", wraplength=580, justify="left").grid(
            row=8, column=0, columnspan=2, sticky="w", padx=10)

    # -- 识别页 --------------------------------------------------------
    def _page_asr(self, nb, cfg) -> None:
        body = self._tab(nb, "识别")
        self._label(body, "模型目录", 0)
        row = tk.Frame(body, bg="#f5f6f8")
        row.grid(row=0, column=1, sticky="w", **PAD)
        self.var_model = tk.StringVar(value=cfg.get("model_dir", ""))
        ttk.Entry(row, textvariable=self.var_model, width=46).pack(side="left")
        ttk.Button(row, text="浏览…", command=self._browse_model).pack(side="left", padx=4)

        self._label(body, "语言", 1)
        self.var_lang = tk.StringVar(value=cfg.get("language", "auto"))
        ttk.Combobox(body, textvariable=self.var_lang, width=24, state="readonly",
                     values=[f"{n}（{v}）" for n, v in LANGUAGES]).grid(row=1, column=1, sticky="w", **PAD)
        self.var_lang.set(next((f"{n}（{v}）" for n, v in LANGUAGES if v == cfg.get("language")),
                               "自动识别（auto）"))

        self._label(body, "CPU 线程", 2)
        self.var_threads = tk.IntVar(value=int(cfg.get("num_threads", 2)))
        ttk.Spinbox(body, from_=1, to=16, textvariable=self.var_threads, width=7).grid(
            row=2, column=1, sticky="w", **PAD)

        ttk.Button(body, text="下载 / 补齐模型（约 240 MB）", command=self._download_models).grid(
            row=3, column=1, sticky="w", padx=10, pady=(6, 2))
        ttk.Label(body, textvariable=self.progress_text, foreground="#666",
                  wraplength=560).grid(row=4, column=0, columnspan=2, sticky="w", padx=10)

    # -- 浮窗与词库页 --------------------------------------------------
    def _page_overlay(self, nb, cfg) -> None:
        body = self._tab(nb, "浮窗与词库")
        self.var_overlay = tk.BooleanVar(value=bool(cfg.get("overlay_enabled", True)))
        ttk.Checkbutton(body, text="显示屏幕底部听写胶囊", variable=self.var_overlay).grid(
            row=0, column=0, columnspan=2, sticky="w", padx=10)
        self.var_partial = tk.BooleanVar(value=bool(cfg.get("partial_enabled", True)))
        ttk.Checkbutton(body, text="实时显示已听写内容（约 0.7 秒刷新）",
                        variable=self.var_partial).grid(row=1, column=0, columnspan=2, sticky="w", padx=10)
        self.var_paste = tk.BooleanVar(value=bool(cfg.get("paste", True)))
        ttk.Checkbutton(body, text="识别完成后自动粘贴到当前窗口", variable=self.var_paste).grid(
            row=2, column=0, columnspan=2, sticky="w", padx=10)
        self.var_norm = tk.BooleanVar(value=bool(cfg.get("normalize_cjk_spaces", True)))
        ttk.Checkbutton(body, text="规整中文里多余的空格", variable=self.var_norm).grid(
            row=3, column=0, columnspan=2, sticky="w", padx=10)
        ttk.Button(body, text="打开词典管理…", command=self._open_dict).grid(
            row=4, column=1, sticky="w", padx=10, pady=(10, 2))
        ttk.Label(body, text="词条、专名、自定义读音（如 Luna|lu na）都在这里维护",
                  foreground="#666", wraplength=560, justify="left").grid(
            row=5, column=0, columnspan=2, sticky="w", padx=10)

    # -- AI 整理页 ------------------------------------------------------
    def _page_ai(self, nb, cfg) -> None:
        body = self._tab(nb, "AI 整理")
        ttk.Label(body, text="默认关闭。开启后会把识别文本发给你配置的大模型做整理\n"
                             "（去语气词、补标点、按词库修正专名）。失败会自动回退原文。",
                  justify="left", foreground="#444").grid(
            row=0, column=0, columnspan=2, sticky="w", padx=10, pady=(0, 6))
        ttk.Label(body, text="⚠ 隐私提示：开启后你的听写文本会通过 HTTPS 发送给所选模型服务商"
                             "（OpenCode / DeepSeek），请自行评估敏感内容；关闭开关即完全不出网。",
                  justify="left", foreground="#b45309", wraplength=600).grid(
            row=1, column=0, columnspan=2, sticky="w", padx=10, pady=(0, 10))
        self.var_llm = tk.BooleanVar(value=bool(cfg.get("llm_enabled", False)))
        ttk.Checkbutton(body, text="启用 AI 整理（识别文本会发往下面的接口）",
                        variable=self.var_llm).grid(row=2, column=0, columnspan=2,
                                                    sticky="w", padx=10)
        self._label(body, "服务商", 3)
        self.var_llm_provider = tk.StringVar(value=cfg.get("llm_provider") or "auto")
        ttk.Combobox(body, textvariable=self.var_llm_provider, width=22, state="readonly",
                     values=["auto", "opencode-go", "deepseek"]).grid(
            row=3, column=1, sticky="w", **PAD)
        self._label(body, "模型", 4)
        self.var_llm_model = tk.StringVar(value=cfg.get("llm_model") or "")
        ttk.Entry(body, textvariable=self.var_llm_model, width=28).grid(
            row=4, column=1, sticky="w", **PAD)
        ttk.Label(body, text="留空 = 服务商默认（opencode-go: deepseek-v4.1-flash / deepseek: deepseek-v4-flash）",
                  foreground="#888", wraplength=580, justify="left").grid(
            row=5, column=0, columnspan=2, sticky="w", padx=10)
        self._label(body, "超时（秒）", 6)
        self.var_llm_timeout = tk.IntVar(value=int(cfg.get("llm_timeout", 8)))
        ttk.Spinbox(body, from_=3, to=30, textvariable=self.var_llm_timeout, width=6).grid(
            row=6, column=1, sticky="w", **PAD)

        ttk.Label(body, text="自定义整理要求（可选，例如：保留我的口头禅“然后”、数字写成阿拉伯数字、"
                             "每句不超过 40 字）",
                  foreground="#444", wraplength=600, justify="left").grid(
            row=7, column=0, columnspan=2, sticky="w", padx=10, pady=(8, 2))
        self.txt_custom = tk.Text(body, height=3, wrap="word", relief="solid", bd=1,
                                  font=("Microsoft YaHei UI", 9))
        self.txt_custom.grid(row=8, column=0, columnspan=2, sticky="ew", padx=10)
        self.txt_custom.insert("1.0", str(cfg.get("llm_prompt_custom") or ""))
        body.columnconfigure(1, weight=1)

        row = tk.Frame(body, bg="#f5f6f8")
        row.grid(row=9, column=0, columnspan=2, sticky="w", padx=10, pady=(8, 2))
        ttk.Button(row, text="检测可用性", command=self._test_llm).pack(side="left")
        ttk.Button(row, text="刷新提示词预览", command=self._refresh_prompt_preview).pack(
            side="left", padx=6)
        self.var_llm_status = tk.StringVar(value="")
        tk.Label(body, textvariable=self.var_llm_status, bg="#f5f6f8", fg="#666",
                 wraplength=600, justify="left").grid(row=10, column=0, columnspan=2,
                                                      sticky="w", padx=10)

        ttk.Label(body, text="实际发送的提示词（预览，只读）", foreground="#444").grid(
            row=11, column=0, columnspan=2, sticky="w", padx=10, pady=(8, 2))
        self.txt_prompt = tk.Text(body, height=8, wrap="word", relief="solid", bd=1,
                                  font=("Consolas", 9), bg="#fbfbfc")
        self.txt_prompt.grid(row=12, column=0, columnspan=2, sticky="nsew", padx=10)
        body.rowconfigure(12, weight=1)
        self._refresh_prompt_preview()

    def _refresh_prompt_preview(self) -> None:
        if not hasattr(self, "txt_prompt"):
            return
        try:
            from .llm import PostEditor

            cfg = dict(self.controller.cfg)
            cfg.update(
                llm_provider="" if self.var_llm_provider.get() == "auto" else self.var_llm_provider.get(),
                llm_model=self.var_llm_model.get().strip(),
                llm_style=str(cfg.get("llm_style") or ""),
                llm_prompt_custom=self.txt_custom.get("1.0", "end").strip(),
            )
            editor = PostEditor(cfg, glossary="Luna、DSH")
            system_prompt, user_prompt = editor.preview_prompts()
            text = ("【系统提示】\n" + system_prompt
                    + "\n\n【用户提示（示例）】\n" + user_prompt)
        except Exception as exc:  # noqa: BLE001
            text = f"预览生成失败：{exc}"
        self.txt_prompt.configure(state="normal")
        self.txt_prompt.delete("1.0", "end")
        self.txt_prompt.insert("1.0", text)
        self.txt_prompt.configure(state="disabled")

    def _test_llm(self) -> None:
        def work() -> None:
            try:
                from .llm import PostEditor

                cfg = dict(self.controller.cfg)
                cfg.update(llm_provider="" if self.var_llm_provider.get() == "auto"
                           else self.var_llm_provider.get(),
                           llm_model=self.var_llm_model.get().strip())
                ed = PostEditor(cfg, glossary="")
                ok = ed.available()
                self.var_llm_status.set(
                    f"可用：{ok}｜服务商：{ed.provider}｜模型：{ed.model}｜endpoint：{ed.endpoint}")
            except Exception as exc:  # noqa: BLE001
                self.var_llm_status.set(f"检测失败：{exc}")

        self.var_llm_status.set("检测中…")
        threading.Thread(target=work, daemon=True).start()

    # -- 调试与语料页 --------------------------------------------------
    def _page_debug(self, nb, cfg) -> None:
        body = self._tab(nb, "调试与语料")
        ttk.Label(body, text="默认关闭。开启后会把你最近若干条语音和识别结果存到程序目录，\n"
                             "用来给大模型分析、扩充词库或做行文风格匹配。",
                  foreground="#444", justify="left").grid(
            row=0, column=0, columnspan=2, sticky="w", padx=10, pady=(0, 8))
        self.var_debug = tk.BooleanVar(value=bool(cfg.get("debug_capture", False)))
        ttk.Checkbutton(body, text="保存最近录音 + 识别结果（会占磁盘、含语音内容）",
                        variable=self.var_debug, command=self._refresh_archive_stat).grid(
            row=1, column=0, columnspan=2, sticky="w", padx=10)
        row = tk.Frame(body, bg="#f5f6f8")
        row.grid(row=2, column=0, columnspan=2, sticky="w", padx=10, pady=4)
        ttk.Label(row, text="只保留最近").pack(side="left")
        self.var_keep = tk.IntVar(value=int(cfg.get("debug_keep", 100)))
        ttk.Spinbox(row, from_=10, to=500, textvariable=self.var_keep, width=6).pack(side="left", padx=4)
        ttk.Label(row, text="条（超出自动删最旧）").pack(side="left")
        self.var_archive_stat = tk.StringVar(value="")
        tk.Label(body, textvariable=self.var_archive_stat, bg="#f5f6f8", fg="#666").grid(            row=3, column=0, columnspan=2, sticky="w", padx=10)
        row = tk.Frame(body, bg="#f5f6f8")
        row.grid(row=4, column=0, columnspan=2, sticky="w", padx=10, pady=(8, 0))
        ttk.Button(row, text="打开归档目录", command=self._open_archive).pack(side="left")
        ttk.Button(row, text="导出清单 manifest.jsonl", command=self._export_manifest).pack(
            side="left", padx=6)
        ttk.Button(row, text="清空归档", command=self._purge_archive).pack(side="left")

    # -- 隐私页 --------------------------------------------------------
    def _page_privacy(self, nb, cfg) -> None:
        body = self._tab(nb, "隐私")
        text = tk.Text(body, height=18, wrap="word", relief="flat", bg="#ffffff",
                       font=("Microsoft YaHei UI", 9), padx=12, pady=10)
        text.pack(fill="both", expand=True)
        text.insert("1.0", PRIVACY_TEXT)
        text.configure(state="disabled")
        row = tk.Frame(body, bg="#f5f6f8")
        row.pack(fill="x", pady=(8, 0))
        self.var_logtext = tk.BooleanVar(value=bool(cfg.get("log_transcript", False)))
        ttk.Checkbutton(row, text="允许在日志里记录识别文本（排查用，默认关闭）",
                        variable=self.var_logtext).pack(side="left")
        ttk.Button(row, text="立即清空全部归档", command=self._purge_archive).pack(side="right")
        ttk.Button(row, text="关于与开源许可证", command=self._open_about).pack(side="right", padx=(0, 8))

    def _open_about(self) -> None:
        from . import about

        about.open_about(self.win)

    # -- 交互 ----------------------------------------------------------
    def _close(self) -> None:
        if self.win is not None:
            self.win.destroy()
            self.win = None

    @staticmethod
    def _list_devices() -> list[tuple[str, int | None]]:
        result: list[tuple[str, int | None]] = [("系统默认", None)]
        try:
            import sounddevice as sd

            for idx, dev in enumerate(sd.query_devices()):
                if int(dev.get("max_input_channels", 0)) > 0:
                    result.append((f"{idx} · {dev['name']}", idx))
        except Exception:
            pass
        return result

    def _device_label(self, value) -> str:
        for label, idx in self._devices:
            if idx == value:
                return label
        return "系统默认"

    def _browse_model(self) -> None:
        chosen = filedialog.askdirectory(title="选择 SenseVoice 模型目录（含 model.int8.onnx 与 tokens.txt）")
        if chosen:
            self.var_model.set(chosen)

    def _open_dict(self) -> None:
        self.controller.open_dict()

    # -- 保存 ----------------------------------------------------------
    def _save(self) -> None:
        lang_label = self.var_lang.get()
        lang = next((v for n, v in LANGUAGES if lang_label.startswith(n)), "auto")
        device = None
        for label, idx in self._devices:
            if label == self.var_device.get():
                device = idx
        new_cfg = dict(self.controller.cfg)
        new_cfg.update(
            hotkey=self.var_hotkey.get().strip() or "right ctrl",
            mode=self.var_mode.get(),
            device=device,
            model_dir=self.var_model.get().strip(),
            language=lang,
            num_threads=int(self.var_threads.get()),
            overlay_enabled=bool(self.var_overlay.get()),
            partial_enabled=bool(self.var_partial.get()),
            paste=bool(self.var_paste.get()),
            normalize_cjk_spaces=bool(self.var_norm.get()),
            max_seconds=int(self.var_max.get()),
            debug_capture=bool(self.var_debug.get()),
            debug_keep=int(self.var_keep.get()),
            log_transcript=bool(self.var_logtext.get()),
            llm_enabled=bool(self.var_llm.get()),
            llm_provider="" if self.var_llm_provider.get() == "auto" else self.var_llm_provider.get(),
            llm_model=self.var_llm_model.get().strip(),
            llm_timeout=int(self.var_llm_timeout.get()),
            llm_prompt_custom=self.txt_custom.get("1.0", "end").strip(),
        )
        try:
            self.controller.apply_settings(new_cfg)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("保存失败", str(exc), parent=self.win)
            return
        self._close()

    # -- 热键录制 / 自检（轮询方式，不依赖钩子）-------------------------
    def _record_hotkey(self) -> None:
        from . import hotkeys

        self.var_hotkey_status.set("请按下要用的键（组合键请一起按住，最长 4 秒）…")

        def work() -> None:
            name = hotkeys.capture(4.0)
            def apply() -> None:
                if name:
                    self.var_hotkey.set(name)
                    self.var_hotkey_status.set(f"已录制：{name}（保存后生效）")
                else:
                    self.var_hotkey_status.set("没录到按键，请再试一次")
            self.root.after(0, apply)

        threading.Thread(target=work, daemon=True).start()

    def _hotkey_selftest(self) -> None:
        from . import hotkeys

        self.var_hotkey_status.set("自检中：随便按几个键（3 秒）…")

        def work() -> None:
            seen = hotkeys.introspect(3.0)
            def apply() -> None:
                if seen:
                    self.var_hotkey_status.set("收到按键：" + "、".join(seen) + "（轮询热键可正常工作）")
                else:
                    self.var_hotkey_status.set(
                        "一个键都没收到：请确认 App 未被安全软件限制；"
                        "若前台窗口是管理员权限，试着同样以管理员运行本工具")
            self.root.after(0, apply)

        threading.Thread(target=work, daemon=True).start()

    # -- 模型下载 ------------------------------------------------------
    def _download_models(self) -> None:
        from . import download

        model_dir = Path(self.var_model.get().strip() or paths.models_dir())
        vad_dir = paths.models_dir() / "silero"

        def progress(name: str, done: int, total: int) -> None:
            pct = done * 100 // max(total, 1)
            self.progress_text.set(f"{name}  {pct}%  ({done / 1048576:.1f} / {total / 1048576:.1f} MB)")

        def work() -> None:
            try:
                download.ensure_models(model_dir, vad_dir, progress)
                self.progress_text.set("模型已就绪，点保存并重新加载模型")
                self.var_model.set(str(model_dir))
            except Exception as exc:  # noqa: BLE001
                self.progress_text.set(f"下载失败：{exc}")

        self.progress_text.set("开始下载…")
        threading.Thread(target=work, daemon=True).start()

    # -- 归档 ----------------------------------------------------------
    def _refresh_archive_stat(self) -> None:
        try:
            count, mb = self.controller.archive.stats()
            self.var_archive_stat.set(f"当前已存 {count} 条，约 {mb:.1f} MB")
        except Exception:
            self.var_archive_stat.set("")

    def _open_archive(self) -> None:
        try:
            path = self.controller.archive.base_dir
            path.mkdir(parents=True, exist_ok=True)
            os.startfile(str(path))
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("打不开目录", f"{exc}\n\n路径：{self.controller.archive.base_dir}",
                                 parent=self.win)

    def _export_manifest(self) -> None:
        try:
            out = self.controller.archive.export_manifest()
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("导出失败", str(exc), parent=self.win)
            return
        if out is None:
            messagebox.showinfo("没有数据", "归档目录还没有内容。", parent=self.win)
            return
        messagebox.showinfo("已导出", f"清单：{out}\n（纯文本 + 元数据，可直接喂给大模型）",
                            parent=self.win)

    def _purge_archive(self) -> None:
        if not messagebox.askyesno("清空归档", "删除 debug-sessions 下所有录音与结果？", parent=self.win):
            return
        self.controller.archive.purge()
        self._refresh_archive_stat()


PRIVACY_TEXT = """cetoura 的隐私行为（默认配置）

【录音】
· 录音只存在于内存里，识别完立即丢弃。
· 默认不写任何音频文件；只有你在「调试与语料」页手动开启后会存到程序目录的 debug-sessions\\ 下。
· 不经过任何服务器，识别在本机 CPU 上完成（sherpa-onnx + SenseVoice 模型）。

【识别结果】
· 默认只在日志里记录时长、字数，不记录文本内容（可在本页打开"日志记录识别文本"）。
· 回填会先复制文本。目标无法确认时只复制，不自动粘贴。默认不恢复旧剪贴板。
· 开启「调试与语料」后，有文本结果的录音才会和文本一起存到 debug-sessions\\。

【落盘清单（默认）】
· config.json   设置项（不含语音、不含识别文本）
· dict.txt      你自己维护的词库
· logs\\app.log  运行日志（时长、错误；不含识别文本）

【网络】
· 默认零网络请求：不遥测、不上传、不需要账号。
· 只有你想换机器时点「下载模型」才会访问 HuggingFace / hf-mirror。
· 「AI 整理」默认关闭：开启后识别文本会发往你配置的大模型接口
  （key 复用 DSH 已注册的，不额外保存明文）。关闭后完全不出网。

【清理】
· 关掉调试开关后，已存的历史不会自动删除；请点「立即清空全部归档」。
· 直接删除整个程序文件夹即可完全清除（不写注册表、不写用户目录）。
"""
