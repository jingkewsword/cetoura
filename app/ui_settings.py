# -*- coding: utf-8 -*-
"""设置窗口（分页：听写 / 识别 / 浮窗与词库 / 调试与语料 / 隐私）。"""

from __future__ import annotations

import os
import threading
import uuid
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from . import paths, envfile
from .dict_merge import DictionaryMerge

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
    def open(self, page='dictate', draft=None) -> None:
        if self.win is not None and self.win.winfo_exists():
            self.win.deiconify()
            self.win.lift()
            return
        cfg = dict(self.controller.cfg if draft is None else draft)
        win = tk.Toplevel(self.root)
        win.title("cetoura 设置")
        win.configure(bg="#f5f6f8")
        win.protocol("WM_DELETE_WINDOW", self._close)
        self.win = win

        nb = ttk.Notebook(win)
        nb.pack(fill="both", expand=True, padx=12, pady=(12, 0))
        self._page_dictate(nb, cfg)
        from .ui_engines import EnginePage
        self.engines = EnginePage(self._tab(nb, "听写引擎"), cfg)
        self._page_asr(nb, cfg)
        self._page_ai(nb, cfg)
        self._page_overlay(nb, cfg)
        self._page_debug(nb, cfg)
        self._page_privacy(nb, cfg)
        pages = ("dictate", "engine", "asr", "cleanup", "overlay", "debug", "privacy")
        nb.select(pages.index("cleanup" if page == "service" else page))
        if page == "service":
            self.edit_tabs.select(1)

        btns = tk.Frame(win, bg="#f5f6f8")
        btns.pack(fill="x", padx=14, pady=10)
        ttk.Button(btns, text="保存", command=self._save).pack(side="right", padx=6)
        ttk.Button(btns, text="应用", command=lambda: self._save(False)).pack(side="right", padx=6)
        self.apply_status = tk.StringVar(value="")
        ttk.Label(btns, textvariable=self.apply_status).pack(side="left")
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
        ttk.Label(body, text="按键自检可检查左右键。输入法或其他快捷键也可能占用按键。",
                  foreground="#888", wraplength=580, justify="left").grid(
            row=2, column=0, columnspan=2, sticky="w", padx=10, pady=(0, 6))

        self._label(body, "触发方式", 3)
        self.var_mode = tk.StringVar(value=cfg.get("mode", "hybrid"))
        modes = ttk.Frame(body)
        modes.grid(row=3, column=1, sticky="w", **PAD)
        for value, label in (("hybrid", "短按与长按并用"), ("hold", "仅按住"), ("toggle", "仅切换")):
            ttk.Radiobutton(modes, text=label, value=value, variable=self.var_mode).pack(side="left", padx=3)
        ttk.Label(body, text="并用时，点一下开始，再点一下结束。按住 0.35 秒以上，松开即结束。",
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
        ttk.Label(body, text="普通权限下，向管理员窗口自动上屏可能受限。此时可手动按 Ctrl+V。",
                  foreground="#888", wraplength=580, justify="left").grid(
            row=8, column=0, columnspan=2, sticky="w", padx=10)

        self.var_paste = tk.BooleanVar(value=bool(cfg.get("paste", True)))
        ttk.Checkbutton(body, text="识别完成后自动上屏，关闭后需点浮窗确认", variable=self.var_paste).grid(
            row=9, column=0, columnspan=2, sticky="w", padx=10, pady=(16, 4))
        ttk.Label(body, text="直接输入文字，不占用剪贴板。无法输入时自动复制并提示。").grid(
            row=10, column=0, columnspan=2, sticky="w", padx=10)

    # -- 识别页 --------------------------------------------------------
    def _page_asr(self, nb, cfg) -> None:
        body = self._tab(nb, "识别")
        self._label(body, "模型目录", 0)
        row = tk.Frame(body, bg="#f5f6f8")
        row.grid(row=0, column=1, sticky="w", **PAD)
        self.var_model = tk.StringVar(value=cfg.get("model_dir", ""))
        ttk.Entry(row, textvariable=self.var_model, width=46).pack(side="left")
        ttk.Button(row, text="浏览…", command=self._browse_model).pack(side="left", padx=4)

        self._label(body, "本地识别语言", 1)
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
        from .asr import qwen_ready, streaming_ready
        from .gpu import BACKENDS, FOLDERS, installed, selection
        self._label(body, "定稿引擎", 5)
        self.backends = {name: key for key, name in BACKENDS.items()}
        self.backend = tk.StringVar(value=BACKENDS[selection(cfg)])
        ttk.Combobox(body, textvariable=self.backend, state="readonly", width=45,
                     values=list(self.backends)).grid(row=5, column=1, sticky="w", **PAD)
        self._label(body, "千问热词", 6)
        self.hotwords = tk.StringVar(value=cfg.get("qwen_hotwords", ""))
        hotwords = ttk.Entry(body, textvariable=self.hotwords, width=48)
        hotwords.grid(row=6, column=1, sticky="w", **PAD)
        hint = ttk.Label(body, wraplength=565, foreground="#666")
        hint.grid(row=7, column=0, columnspan=2, sticky="w", padx=10)

        def explain(*_):
            choice = self.backends[self.backend.get()]
            hotwords.configure(state="normal" if choice == "cpu" else "disabled")
            if choice in FOLDERS:
                note = ("CUDA 使用原始模型，热词仅用于 CPU 千问回退。"
                        if installed(choice) else "未安装该 CUDA 组件，应用后将使用 CPU。")
            elif choice == "cpu":
                note = ("用逗号分隔少量专名，如 Rust、GitHub。默认留空。"
                        if qwen_ready() else "未检测到 CPU 千问，应用后将使用快速模型。")
            else:
                note = "快速模型不使用千问热词。"
            hint.configure(text=note)

        self.backend.trace_add("write", explain)
        explain()
        status = ttk.Label(body, foreground="#186451")
        status.grid(row=11, column=0, columnspan=2, sticky="w", padx=10, pady=5)

        def refresh():
            from .online_asr import active, remote
            current = self.controller.cfg
            label = ("当前为服务定稿  " + active(current)["name"][:30]
                     if remote(current) else self.controller.engine.final_status)
            status.configure(text=label)
            self._status_timer = self.root.after(500, refresh)

        refresh()

        self.stream_preview = tk.BooleanVar(value=cfg.get("stream_preview", False) and streaming_ready())
        ttk.Checkbutton(body, text="使用 X-ASR 流式预览（480 毫秒分块，关闭后用 SenseVoice）",
                        variable=self.stream_preview, state="normal" if streaming_ready() else "disabled").grid(
            row=9, column=0, columnspan=2, sticky="w", padx=10)
        ttk.Label(body, text="长句在录音时按停顿分段定稿。松键后只需完成剩余部分。"
                             if streaming_ready() else "未检测到 models/x-asr，使用 SenseVoice 预览。",
                  foreground="#666").grid(row=10, column=0, columnspan=2, sticky="w", padx=10, pady=4)

    # -- 浮窗与词库页 --------------------------------------------------
    def _page_overlay(self, nb, cfg) -> None:
        body = self._tab(nb, "浮窗与词库")
        self.var_overlay = tk.BooleanVar(value=bool(cfg.get("overlay_enabled", True)))
        ttk.Checkbutton(body, text="显示屏幕底部听写胶囊", variable=self.var_overlay).grid(
            row=0, column=0, columnspan=2, sticky="w", padx=10)
        self.var_partial = tk.BooleanVar(value=bool(cfg.get("partial_enabled", True)))
        ttk.Checkbutton(body, text="实时显示已听写内容（预览模型可在识别页切换）",
                        variable=self.var_partial).grid(row=1, column=0, columnspan=2, sticky="w", padx=10)
        self.var_location = tk.StringVar(value=cfg.get("dict_location", "portable"))
        ttk.Label(body, text="个人词库位置").grid(row=4, column=0, sticky="w", padx=10, pady=(16, 4))
        for i, (value, label) in enumerate((("portable", "随程序携带"), ("user", "当前 Windows 用户"))):
            readonly = value == "portable" and paths.dict_path(value).parent != paths.base_dir()
            ttk.Radiobutton(body, text=label, variable=self.var_location, value=value,
                            state="disabled" if readonly else "normal").grid(
                row=5+2*i, column=0, columnspan=2, sticky="w", padx=10)
            ttk.Label(body, text=str(paths.dict_path(value)), foreground="#666", wraplength=545).grid(
                row=6+2*i, column=0, columnspan=2, sticky="w", padx=32, pady=(0, 6))
        ttk.Label(body, text="点击应用切换。有不同词条时可选择一次性双向合并，之后仍各自保存。",
                  wraplength=560).grid(row=9, column=0, columnspan=2, sticky="w", padx=10)
        ttk.Button(body, text="管理当前词库…", command=self._open_dict).grid(row=10, column=0, sticky="w", **PAD)

        self.homophones = tk.BooleanVar(value=cfg.get("homophones", False))
        ttk.Checkbutton(body, text="普通中文词也按同音替换（可能误改常用词）", variable=self.homophones).grid(
            row=11, column=0, columnspan=2, sticky="w", padx=10, pady=6)

    # -- 文字整理页 ------------------------------------------------------
    def _page_ai(self, nb, cfg) -> None:
        from .llm import PRESETS, preset_key
        from tkinter.scrolledtext import ScrolledText

        outer = self._tab(nb, "文字整理")
        self.edit_tabs = tabs = ttk.Notebook(outer)
        tabs.pack(fill="both", expand=True)
        page = self._tab(tabs, "上屏与手动整理")
        auto = ttk.LabelFrame(page, text="每次听写", padding=10)
        auto.pack(fill="x")
        if hasattr(self, "engines"):
            self.engines.build_cleanup(auto)
        self.trim_period = tk.BooleanVar(value=cfg.get("trim_period", False))
        self.numbers = tk.BooleanVar(value=cfg.get("normalize_numbers", False))
        self.var_norm = tk.BooleanVar(value=cfg.get("normalize_cjk_spaces", True))
        for title, var in (("去掉整段末尾的中文句号，保留问号和感叹号", self.trim_period),
                           ("转换数字、单位和编号　零点六B → 0.6B", self.numbers),
                           ("规整中文里多余的空格", self.var_norm)):
            ttk.Checkbutton(page, text=title, variable=var).pack(anchor="w", pady=3)
        body = ttk.LabelFrame(page, text="托盘 · 整理上一段", padding=8)
        body.pack(fill="x", pady=10)
        self._label(body, "默认档位", 1)
        self.preset = ttk.Combobox(body, width=22, state="readonly", values=list(PRESETS.values()))
        self.preset.set(PRESETS[preset_key(cfg.get("llm_task"))])
        self.preset.grid(row=1, column=1, sticky="w", **PAD)
        self.preset.bind("<<ComboboxSelected>>", lambda _: self._refresh_prompt_preview())
        self.var_llm = tk.BooleanVar(value=bool(cfg.get("llm_enabled", False)))
        ttk.Checkbutton(body, text="手动整理允许模型服务（只分段、严格分条、提取要点）",
                        variable=self.var_llm).grid(row=2, column=0, columnspan=2,
                                                    sticky="w", padx=10)
        ttk.Button(page, text="配置 API 和查看档位说明…", command=lambda: tabs.select(1)).pack(anchor="w")
        body = self._tab(tabs, "服务设置与档位说明")
        ttk.Label(body, text="上屏前的 API 清理和手动整理共用这个服务。local 只连接本机。", wraplength=550).grid(
            row=0, column=0, columnspan=2, sticky="w", padx=10, pady=6)
        self._label(body, "服务商", 3)
        self.var_llm_provider = tk.StringVar(value=cfg.get("llm_provider") or "auto")
        ttk.Combobox(body, textvariable=self.var_llm_provider, width=22, state="readonly",
                     values=["local", "qwen", "deepseek", "opencode-go", "auto"]).grid(
            row=3, column=1, sticky="w", **PAD)
        model_label = ttk.Label(body)
        model_label.grid(row=4, column=0, sticky="w", **PAD)
        self.var_llm_model = tk.StringVar(value=cfg.get("llm_model") or "")
        self.local_model = tk.StringVar(value=cfg.get("llm_local_model", ""))
        model = ttk.Entry(body, width=34)
        model.grid(row=4, column=1, sticky="w", **PAD)
        self.local_url = tk.StringVar(value=cfg.get("llm_local_url") or "http://127.0.0.1:1234/v1")
        self.qwen_model = tk.StringVar(value=cfg.get("llm_qwen_model") or "qwen3.7-flash")
        self.workspace = tk.StringVar(value=cfg.get("llm_workspace", ""))
        self.region = tk.StringVar(value=cfg.get("llm_region", "北京"))
        self.qwen_key = tk.StringVar()
        for field in (self.workspace, self.region):
            field.trace_add("write", lambda *_: self.qwen_key.set(""))
        label = ttk.Label(body)
        label.grid(row=5, column=0, sticky="w", **PAD)
        cloud = ttk.Frame(body)
        cloud.grid(row=5, column=1, sticky="w", **PAD)
        ttk.Combobox(cloud, textvariable=self.region, values=list(envfile.REGIONS),
                     state="readonly", width=7).pack(side="left")
        ttk.Entry(cloud, textvariable=self.workspace, width=20).pack(side="left", padx=4)
        ttk.Label(cloud, text="API Key").pack(side="left")
        ttk.Entry(cloud, textvariable=self.qwen_key, width=18, show="•").pack(side="left", padx=4)
        url = ttk.Entry(body, textvariable=self.local_url, width=42)
        url.grid(row=5, column=1, sticky="w", **PAD)

        self.service_key = tk.StringVar()
        secret = ttk.Entry(body, textvariable=self.service_key, width=42, show="•")
        secret.grid(row=5, column=1, sticky="w", **PAD)
        key_note = ttk.Label(body, text="留空沿用现有密钥。填写后保存在本机 .env，分享目录前请移除。",
                             foreground="#666")
        key_note.grid(row=2, column=0, columnspan=2, sticky="w", padx=10)

        def show_provider(*_):
            self.service_key.set("")
            self.qwen_key.set("")
            local = self.var_llm_provider.get() == "local"
            model_label.configure(text="模型（必填）" if local else "模型（可选）")
            qwen = self.var_llm_provider.get() == "qwen"
            model.configure(textvariable=self.qwen_model if qwen else self.local_model if local else self.var_llm_model)
            keyed = self.var_llm_provider.get() in ("deepseek", "opencode-go")
            label.configure(text="地域 / 工作空间 ID" if qwen else "本机接口" if local else "API Key")
            for widget, visible in ((url, local), (cloud, qwen), (secret, keyed),
                                    (label, keyed or local or qwen), (key_note, keyed or qwen)):
                widget.grid() if visible else widget.grid_remove()

        self.var_llm_provider.trace_add("write", show_provider)
        show_provider()
        self._label(body, "超时（秒）", 6)
        self.var_llm_timeout = tk.IntVar(value=int(cfg.get("llm_timeout", 8)))
        ttk.Spinbox(body, from_=3, to=30, textvariable=self.var_llm_timeout, width=6).grid(
            row=6, column=1, sticky="w", **PAD)

        ttk.Label(body, text="提取要点的附加要求（可选）",
                  foreground="#444", wraplength=565, justify="left").grid(
            row=7, column=0, columnspan=2, sticky="w", padx=10, pady=(8, 2))
        self.txt_custom = tk.Text(body, height=2, width=20, wrap="word", relief="solid", bd=1,
                                  font=("Microsoft YaHei UI", 9))
        self.txt_custom.grid(row=8, column=0, columnspan=2, sticky="ew", padx=10)
        self.txt_custom.insert("1.0", str(cfg.get("llm_prompt_custom") or ""))
        body.columnconfigure(1, weight=1)

        row = tk.Frame(body, bg="#f5f6f8")
        row.grid(row=9, column=0, columnspan=2, sticky="w", padx=10, pady=(8, 2))
        ttk.Button(row, text="检查模型配置", command=self._test_llm).pack(side="left")
        ttk.Button(row, text="刷新档位说明", command=self._refresh_prompt_preview).pack(
            side="left", padx=6)
        self.var_llm_status = tk.StringVar(value="")
        tk.Label(body, textvariable=self.var_llm_status, bg="#f5f6f8", fg="#666",
                 wraplength=600, justify="left").grid(row=10, column=0, columnspan=2,
                                                      sticky="w", padx=10)

        self.txt_prompt = ScrolledText(body, height=4, width=20, wrap="word", relief="solid", bd=1,
                                      font=("Microsoft YaHei UI", 9), bg="#fbfbfc")
        self.txt_prompt.grid(row=11, column=0, columnspan=2, sticky="nsew", padx=10)
        body.rowconfigure(11, weight=1)
        self._refresh_prompt_preview()

    def _refresh_prompt_preview(self) -> None:
        if not hasattr(self, "txt_prompt"):
            return
        try:
            from .llm import PRESETS, PostEditor, light_edit

            task = tuple(PRESETS)[self.preset.current()]
            if task == "none":
                text = "不整理 · 原样预览，可手动修改或复制。打开预览后可以临时换档。"
            elif task == "light":
                sample = "呃，我觉得，我觉得先别动 Rust 1.85 吧。"
                text = ("轻度整理 · 只去掉明显的停顿、重复起句和改口。拿不准的地方保留原话。"
                        f"\n原文　{sample}\n预览　{light_edit(sample)}")
            else:
                editor = PostEditor(dict(llm_task=task, llm_style=self.controller.cfg.get("llm_style"),
                                         llm_prompt_custom=self.txt_custom.get("1.0", "end")))
                system_prompt, user_prompt = editor.preview_prompts()
                note = "先在本机轻度整理，模型分条后逐字核对并编号。\n" if task == "strict" else ""
                text = f"{note}【系统提示】\n{system_prompt}\n\n【用户提示（示例）】\n{user_prompt}"
        except Exception as exc:  # noqa: BLE001
            text = f"预览生成失败：{exc}"
        self.txt_prompt.configure(state="normal")
        self.txt_prompt.delete("1.0", "end")
        self.txt_prompt.insert("1.0", text)
        self.txt_prompt.configure(state="disabled")

    def _test_llm(self) -> None:
        from .llm import PostEditor
        try:
            cfg = dict(self.controller.cfg, **self._ai_config())
            pending = self._service_credentials(cfg)
            cfg["llm_enabled"] = True
            ed = PostEditor(dict(cfg, llm_task="format"))
            status = "参数已配置，未发请求" if pending or ed.available() else "检查模型名称或 API Key"
            self.var_llm_status.set(f"{status} · {ed.provider} / {ed.model}")
        except (ValueError, tk.TclError) as exc:
            self.var_llm_status.set(str(exc))

    def _service_credentials(self, cfg):
        from .llm import PROVIDERS
        provider = cfg.get("llm_provider")
        key = self.service_key.get().strip()
        if provider in ("deepseek", "opencode-go") and key:
            if cfg.get("llm_key_ref") or cfg.get("llm_endpoint"):
                raise ValueError("使用自定义服务时，请直接在 .env 中配置密钥。")
            if not key.isascii() or not key.isprintable() or " " in key:
                raise ValueError("请检查服务密钥。")
            return {PROVIDERS[provider]["key_ref"]: key}
        return self._qwen_credentials(cfg)

    def _qwen_credentials(self, cfg):
        if cfg.get("llm_provider") != "qwen":
            return {}
        old = self.controller.cfg
        host = envfile.bailian_host(cfg["llm_workspace"], cfg["llm_region"])
        key = self.qwen_key.get().strip()
        if key:
            if not key.isascii() or not key.isprintable() or " " in key:
                raise ValueError("请检查 AI 整理密钥。")
            ref = "CETOURA_LLM_" + uuid.uuid4().hex.upper()
            cfg["llm_qwen_ref"] = ref
            return {ref: key}
        if not old.get("llm_qwen_ref") or host != envfile.bailian_host(old.get("llm_workspace", ""), old.get("llm_region")):
            raise ValueError("请填写该工作空间的 AI 整理密钥，凭据将单独保存到 .env。")
        return {}

    def _ai_config(self):
        from .llm import PRESETS
        return dict(
            llm_task=tuple(PRESETS)[self.preset.current()],
            llm_enabled=self.var_llm.get(),
            **(dict(llm_region=self.region.get(), llm_workspace=self.workspace.get().strip(),
                    llm_qwen_model=self.qwen_model.get().strip()) if self.var_llm_provider.get() == "qwen" else {}),
            llm_provider="" if self.var_llm_provider.get() == "auto" else self.var_llm_provider.get(),
            llm_model=self.var_llm_model.get().strip(),
            llm_local_url=self.local_url.get().strip(),
            llm_local_model=self.local_model.get().strip(),
            llm_timeout=int(self.var_llm_timeout.get()),
            llm_prompt_custom=self.txt_custom.get("1.0", "end").strip(),
        )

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
            if getattr(self, "_status_timer", None):
                self.root.after_cancel(self._status_timer)
                self._status_timer = None
            self.engines.keys.clear()
            self.service_key.set("")
            self.qwen_key.set("")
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
    def _save(self, close: bool = True) -> None:
        try:
            if not self._apply():
                return
        except (ValueError, OSError, tk.TclError) as exc:
            messagebox.showerror("保存失败", str(exc), parent=self.win)
            return
        if close:
            self._close()
        else:
            self.apply_status.set("已应用")
            self.win.after(1800, lambda: self.apply_status.set(""))

    def _confirm_merge(self, target: Path):
        plan = DictionaryMerge(self.controller.lexicon_path, target)
        current_count, target_count = map(len, plan.additions)
        if not (current_count or target_count):
            if plan.conflicts:
                messagebox.showinfo("切换词库", f"有 {plan.conflicts} 组冲突规则，各自保留。", parent=self.win)
            return None
        answer = messagebox.askyesnocancel(
            "切换个人词库",
            f"是否将两份词库合并一次？\n\n"
            f"当前词库将新增 {current_count} 条\n{self.controller.lexicon_path}\n\n"
            f"目标词库将新增 {target_count} 条\n{target}\n\n"
            f"跳过 {plan.conflicts} 组冲突，各自保留原规则。\n"
            "是：双方补齐缺少的词条，便携词库会随目录一起带走。\n"
            "否：只切换，不复制词条。\n取消：不应用本次设置。",
            default=messagebox.NO, parent=self.win)
        if answer is None:
            return False
        return plan if answer else None

    def _apply(self) -> bool:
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
            stream_preview=self.stream_preview.get(),
            normalize_numbers=self.numbers.get(),
            trim_period=self.trim_period.get(),
            qwen_final=self.backends[self.backend.get()] != "fast",
            final_backend=self.backends[self.backend.get()],
            qwen_hotwords=",".join(t.strip() for t in self.hotwords.get().replace("，", ",").replace("、", ",").split(",") if t.strip()),
            dict_location=self.var_location.get(),
            homophones=self.homophones.get(),
            **self._ai_config(),
        )
        if len(new_cfg["qwen_hotwords"].encode("utf-8")) > 256:
            raise ValueError("热词过多，请精选少量词条（合计不超过 256 字节）。")
        if new_cfg["llm_enabled"] and new_cfg["llm_provider"] == "local":
            from .llm import PostEditor
            if not PostEditor(dict(new_cfg, llm_task="format")).available():
                raise ValueError("请填写本地模型名称。")
        target = paths.dict_path(new_cfg["dict_location"])
        plan = None
        if target != self.controller.lexicon_path:
            plan = self._confirm_merge(target)
            if plan is False:
                return False
        pending = self._service_credentials(new_cfg)
        keys = self.engines.apply(new_cfg, pending) | pending
        self.controller.apply_settings(new_cfg, merge=plan, asr_keys=keys)
        self.engines.keys.clear()
        self.service_key.set("")
        self.qwen_key.set("")
        return True

    # -- 热键录制 / 自检（轮询方式，不依赖钩子）-------------------------
    def _record_hotkey(self) -> None:
        from . import hotkeys
        if self.controller.capturing_key or self.controller.state != "idle":
            return
        self.controller.capturing_key = True

        self.var_hotkey_status.set("请按下要用的键（组合键请一起按住，最长 4 秒）…")

        def work() -> None:
            name = hotkeys.capture(4.0)
            def apply() -> None:
                self.controller.capturing_key = False
                if not self.win:
                    return
                if name:
                    self.var_hotkey.set(name)
                    self.var_hotkey_status.set(f"已录制：{name}（应用后生效）")
                else:
                    self.var_hotkey_status.set("没录到按键，请再试一次")
            self.root.after(0, apply)

        threading.Thread(target=work, daemon=True).start()

    def _hotkey_selftest(self) -> None:
        from . import hotkeys
        if self.controller.capturing_key or self.controller.state != "idle":
            return
        self.controller.capturing_key = True

        self.var_hotkey_status.set("自检中：随便按几个键（3 秒）…")

        def work() -> None:
            seen = hotkeys.introspect(3.0)
            def apply() -> None:
                self.controller.capturing_key = False
                if not self.win:
                    return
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
· 默认在本机识别。选用服务定稿后，结束录音会将整段音频发往所选地址。

【识别结果】
· 最近一次成功听写的文字保留在内存中，供手动整理，退出时释放。
· 默认只在日志里记录时长、字数，不记录文本内容（可在本页打开"日志记录识别文本"）。
· 直接上屏不会改剪贴板。无法安全输入时复制全文并提示。
· 开启「调试与语料」后，有文字结果的录音才会和文本一起存到 debug-sessions\\。

【落盘清单（默认）】
· config.json   设置项（不含语音、不含识别文本）
· dict.txt      你自己维护的词库
· logs\\app.log  运行日志（时长、错误；不含识别文本）

【网络】
· 默认本机听写不联网，不需要账号。
· 下载模型时会访问 Hugging Face 或 hf-mirror。
· 手动轻度整理和句中停顿清理完全离线。上屏前的 API 清理会将每段文字发给所选服务，默认关闭。
· 手动整理中的模型档位需单独开启模型服务，
  点击生成预览后，才会把本段文字发送给所选服务。
  本机模式只连接本机地址。在线模式可从环境变量、.env 或 DSH 读取凭据。
· 诊断报告仅在本机生成，含设备名和本地路径，分享前请检查。

【清理】
· 关掉调试开关后，已存的历史不会自动删除；请点「立即清空全部归档」。
· 删除程序不会删除 %APPDATA%\\jksword\\cetoura 下的用户词库。
"""
