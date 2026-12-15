"""Drafts stay in the settings window until Apply."""
import queue
import threading
import time
import tkinter as tk
import uuid
from tkinter import filedialog, messagebox, ttk

import numpy as np

from . import cleanup, online_asr as api
from .llm import PostEditor


KINDS = {"local": "本地模型", "qwen": "千问 3.1 Flash", "openai": "OpenAI 兼容转写",
         "qwen_stream": "千问 3.1 流式（可能更贵）", "funasr": "FunASR 流式（可能更贵）"}

CLEANUP = ("关闭", "本机规则", "API 清理")


def validate_cleanup(cfg, pending_llm=None):
    p = api.active(cfg)
    if p.get("polish"):
        if cfg.get("llm_provider") in (None, "", "auto"):
            raise ValueError("请在文字整理的服务设置里明确选择 API。")
        if not pending_llm and not PostEditor(dict(cfg, llm_enabled=True, llm_task="polish")).available():
            raise ValueError("请先在服务设置里填写模型名称或密钥。")


class EnginePage:
    def __init__(self, body, cfg):
        self.body = body
        self.keys = {}
        self.items = {p["id"]: dict(p) for p in [api.LOCAL, *cfg.get("asr_profiles", [])]}
        self.current = api.active(cfg)["id"]
        ttk.Label(body, text="选择一套听写配置，点击「应用」或「保存」后生效。").pack(anchor="w")
        box = ttk.Frame(body)
        box.pack(fill="x", pady=10)
        self.table = t = ttk.Treeview(box, columns=("name", "kind"), show="headings",
                                      selectmode="browse", height=4)
        for col, label, width in (("name", "配置名称", 210), ("kind", "定稿引擎", 180)):
            t.heading(col, text=label, anchor="w")
            t.column(col, width=width)
        scroll = ttk.Scrollbar(box, command=t.yview)
        scroll.pack(side="right", fill="y")
        t.configure(yscrollcommand=scroll.set)
        t.pack(fill="both", expand=True)
        t.bind("<<TreeviewSelect>>", self.select)
        t.bind("<Double-1>", lambda _: self.edit(self.current))
        bar = ttk.Frame(body)
        bar.pack(fill="x")
        ttk.Button(bar, text="添加引擎…", command=self.edit).pack(side="left")
        ttk.Button(bar, text="编辑…", command=lambda: self.edit(self.current)).pack(side="left", padx=6)
        self.remove = ttk.Button(bar, text="删除", command=self.delete)
        self.remove.pack(side="left")
        ttk.Button(bar, text="测试连接", command=self.test).pack(side="right")
        self.cleanup = None
        self.info = ttk.Label(body, wraplength=545, justify="left", foreground="#175b70")
        self.info.pack(fill="x", pady=(12, 5))
        self.status = ttk.Label(body, wraplength=545, foreground="#955000")
        self.status.pack(fill="x")
        self.refresh()

    def build_cleanup(self, body):
        row = ttk.Frame(body)
        row.pack(fill="x", pady=(4, 8))
        self.profile_name = ttk.Label(row)
        self.profile_name.pack(side="left")
        self.cleanup = ttk.Combobox(row, state="readonly", width=18, values=CLEANUP)
        self.cleanup.pack(side="right")
        self.cleanup.bind("<<ComboboxSelected>>", self.change_cleanup)
        self.pauses = tk.BooleanVar(body)
        self.repeats = tk.BooleanVar(body)
        self.checks = []
        for var, title in ((self.pauses, "清理句中填充音和断句　我觉得，嗯，应该 → 我觉得应该"),
                           (self.repeats, "去掉明显口吃和重复　能不能，能不能试试 → 能不能试试")):
            check = ttk.Checkbutton(body, text=title, variable=var, command=self.change_cleanup)
            check.pack(anchor="w", pady=3)
            self.checks.append(check)
        self.detail = ttk.Label(body, wraplength=570, foreground="#175b70")
        self.detail.pack(anchor="w", pady=(6, 4))
        self.select()

    def change_cleanup(self, *_):
        p = self.items[self.current]
        index = self.cleanup.current()
        cleanup.select(p, cleanup.MODES[index], self.pauses.get(), self.repeats.get())
        for widget in self.checks:
            widget.configure(state="normal" if index == 1 else "disabled")
        self.detail.configure(text=(
            "保留听写原话。数字、空格和末尾句号可以单独设置。",
            "仅在本机处理。保留独立答复、语气和强调，无法确定的停顿可能会留下。",
            "把每段文字发给所选 API 清理停顿和重复，可能计费。返回内容改写原话时保留原文。",
        )[index])

    def refresh(self):
        t = self.table
        t.delete(*t.get_children())
        for i, p in self.items.items():
            t.insert("", "end", iid=i, values=(p["name"], KINDS[p["kind"]]))
        t.selection_set(self.current)
        t.see(self.current)
        self.select()

    def select(self, *_):
        if not self.table.selection():
            return
        self.current = self.table.selection()[0]
        self.remove.configure(state="disabled" if self.current == "local" else "normal")
        p = self.items[self.current]
        if self.cleanup is not None:
            selected = cleanup.options(p)
            self.profile_name.configure(text=f"上屏前处理  ·  {p['name'][:28]}")
            self.pauses.set(selected["pauses"])
            self.repeats.set(selected["repeats"])
            self.cleanup.current(cleanup.MODES.index(selected["cleanup"]))
            self.change_cleanup()
        if p["kind"] == "local":
            detail = "音频留在本机  ·  " + (p.get("folder") or "使用「识别」页的模型目录")
        else:
            fallback = "失败后本地重识别" if p.get("fallback") else "失败时提示"
            mode = "录音时实时上传" if p["kind"] in api.STREAM_KINDS else "结束后上传"
            detail = f"{mode}至 {api.endpoint(p)}\n{p.get('model') or KINDS[p['kind']]}  ·  {fallback}"
        self.info.configure(text=detail)
        self.status.configure(text="")

    def delete(self):
        if self.current != "local" and messagebox.askyesno("删除配置", "应用后删除这套配置和对应的本地密钥？",
                                                          parent=self.body):
            del self.items[self.current]
            self.current = "local"
            self.refresh()

    def edit(self, ident=None):
        old = self.items.get(ident, {})
        win = tk.Toplevel(self.body)
        win.title("编辑听写引擎" if ident else "添加听写引擎")
        win.transient(self.body.winfo_toplevel())
        win.grab_set()
        form = ttk.Frame(win, padding=18)
        form.pack(fill="both", expand=True)
        fields = {}

        def field(k, title, default="", choices=None):
            v = tk.StringVar(win, value=old.get(k, default))
            row = ttk.Frame(form)
            row.grid(row=len(fields), column=0, sticky="ew", pady=5)
            ttk.Label(row, text=title, width=14).pack(side="left")
            if choices:
                widget = ttk.Combobox(row, textvariable=v, values=choices, state="readonly", width=36)
            else:
                widget = ttk.Entry(row, textvariable=v, width=38, show="•" if k == "key" else "")
            widget.pack(side="left", expand=True, fill="x")
            fields[k] = (row, v, widget)
            return v

        name = field("name", "配置名称")
        kind = field("type", "引擎类型", KINDS[old.get("kind", "qwen")], list(KINDS.values()))
        folder = field("folder", "本地模型目录")
        def browse():
            path = filedialog.askdirectory(parent=win)
            if path:
                folder.set(path)
        ttk.Button(fields["folder"][0], text="浏览…", command=browse).pack(side="left")
        field("region", "百炼地域", "北京", list(api.REGIONS))
        field("workspace", "业务空间 ID（北京可选）")
        field("url", "Base URL", "http://127.0.0.1:8000/v1")
        field("model", "模型 ID")
        key = field("key", "API Key")
        for k in ("type", "region", "workspace", "url"):
            fields[k][1].trace_add("write", lambda *_: key.set(""))
        if ident == "local":
            fields["type"][2].configure(state="disabled")
            fields["name"][2].configure(state="disabled")
        hint = ttk.Label(form, wraplength=420, foreground="#855100")
        hint.grid(row=9, sticky="w", pady=6)
        fallback = tk.BooleanVar(win, value=old.get("fallback", True))
        check = ttk.Checkbutton(form, text="服务失败时，用本地模型重新识别整段", variable=fallback)
        check.grid(row=10, sticky="w")

        def provider():
            return next(k for k, label in KINDS.items() if label == kind.get())

        def update(*_):
            k = provider()
            visible = {"local": () if ident == "local" else ("folder",),
                       "openai": ("url", "model", "key")}.get(k, ("region", "workspace", "key"))
            for label, (row, _, _) in fields.items():
                if label not in ("name", "type"):
                    row.grid() if label in visible else row.grid_remove()
            if k == "local":
                check.grid_remove()
                hint.configure(text="使用「识别」页的本地识别参数。")
            else:
                check.grid()
                warning = "录音时即上传，取消无法撤回已发音频。" if k in api.STREAM_KINDS else ""
                hint.configure(text=warning + "密钥保存在本机 .env。同一地址下，密钥留空会沿用已存密钥。换地址需重填。"
                               "兼容服务可免密，HTTP 仅限可信本机或内网，传输未经加密。")
        kind.trace_add("write", update)
        update()

        def save():
            i = ident or uuid.uuid4().hex
            p = dict(id=i, name=name.get().strip(), kind=provider())
            cleanup.select(p, **cleanup.options(old))
            if not p["name"] or any(j != i and a["name"] == p["name"] for j, a in self.items.items()):
                return messagebox.showerror("配置名称", "请输入未被使用的名称。", parent=win)
            try:
                if p["kind"] == "local":
                    if i != "local":
                        p["folder"] = folder.get().strip()
                        if not p["folder"]:
                            raise ValueError("请选择本地模型目录。")
                else:
                    attrs = ("region", "workspace") if p["kind"] in api.BAILIAN_KINDS else ("url", "model")
                    if p["kind"] in ("qwen", "qwen_stream"):
                        p["keep_dialect"] = old.get("keep_dialect", False)
                    p.update({a: fields[a][1].get().strip() for a in attrs}, fallback=fallback.get())
                    url = api.endpoint(p)
                    secret = key.get().strip()
                    if secret:
                        if not secret.isascii() or not secret.isprintable() or " " in secret:
                            raise ValueError("请检查密钥中是否有空格或换行。")
                        ref = "CETOURA_ASR_" + uuid.uuid4().hex.upper()
                        self.keys[ref] = secret
                        p["key_ref"] = ref
                    elif old.get("key_ref") and api.endpoint(old) == url:
                        p["key_ref"] = old["key_ref"]
                    elif p["kind"] in api.BAILIAN_KINDS:
                        raise ValueError("请填写该工作空间的 API Key。")
            except ValueError as exc:
                return messagebox.showerror("检查配置", str(exc), parent=win)
            self.items[i] = p
            self.current = i
            win.destroy()
            self.refresh()

        buttons = ttk.Frame(form)
        buttons.grid(row=12, sticky="e", pady=(12, 0))
        ttk.Button(buttons, text="取消", command=win.destroy).pack(side="right")
        ttk.Button(buttons, text="确定", command=save).pack(side="right", padx=6)

    def apply(self, cfg, pending_llm=None):
        p = self.items[self.current]
        cfg.update(asr_profiles=list(self.items.values()), asr_active=self.current)
        if p["kind"] == "local" and p.get("folder") and not api.local_files(cfg):
            raise ValueError("本地目录缺少模型文件或 tokens.txt。")
        if (getattr(self, "cleanup", None) is not None and self.cleanup.current() == 1
                and not (self.pauses.get() or self.repeats.get())):
            raise ValueError("请至少选择一项本机规则，或将上屏前处理设为关闭。")
        validate_cleanup(cfg, pending_llm)
        return {p["key_ref"]: self.keys[p["key_ref"]] for p in self.items.values()
                if p.get("key_ref") in self.keys}

    def test(self):
        p = self.items[self.current]
        if p["kind"] == "local":
            self.status.configure(text="本地引擎无需网络连接。请应用后试说一句。")
            return
        if not messagebox.askokcancel("测试连接", f"向 {api.endpoint(p)} 发送 1 秒合成静音，可能计费。"
                                       "不会读取麦克风。", parent=self.body):
            return
        result = queue.Queue()
        secret = self.keys.get(p.get("key_ref"))
        def worker():
            try:
                start = time.monotonic()
                api.transcribe(p, np.zeros(api.SAMPLE_RATE), secret, probe=True)
                result.put(f"接口响应正常 · {time.monotonic()-start:.2f} 秒（静音测试）")
            except (api.RecognitionError, ValueError) as exc:
                result.put(str(exc))
        status = self.status
        def poll():
            if self.status is not status or self.items.get(self.current) is not p:
                return
            try:
                status.configure(text=result.get_nowait())
            except queue.Empty:
                status.after(100, poll)
        status.configure(text="正在测试…")
        threading.Thread(target=worker, daemon=True).start()
        poll()
