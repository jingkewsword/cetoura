"""Drafts stay in the settings window until Apply."""
import queue
import threading
import time
import tkinter as tk
import uuid
from tkinter import filedialog, messagebox, ttk

import numpy as np

from . import online_asr as api
from .llm import PostEditor

KINDS = {"local": "本地模型", "qwen": "千问 3.1 Flash", "openai": "OpenAI 兼容转写"}


CLEANUP = ("不处理", "只清理句中停顿（本机）", "模型润色（向所选服务发送文字）")


def cleanup_index(profile):
    return 1 if profile.get("clean_pauses") else (2 if profile.get("polish") else 0)


class EnginePage:
    def __init__(self, body, cfg):
        self.body = body
        self.keys = {}
        self.items = {p["id"]: dict(p) for p in [api.LOCAL, *cfg.get("asr_profiles", [])]}
        self.current = api.active(cfg)["id"]
        ttk.Label(body, text="选择一套听写配置，点击「应用」或「保存」后生效。").pack(anchor="w")
        box = ttk.Frame(body)
        box.pack(fill="both", expand=True, pady=10)
        self.table = t = ttk.Treeview(box, columns=("name", "kind", "edit"), show="headings",
                                      selectmode="browse", height=6)
        for col, label, width in (("name", "配置名称", 210), ("kind", "定稿引擎", 180),
                                  ("edit", "上屏前", 95)):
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
        row = ttk.Frame(body)
        row.pack(fill="x", pady=(12, 0))
        ttk.Label(row, text="上屏前处理").pack(side="left", padx=(0, 8))
        self.cleanup = ttk.Combobox(row, state="readonly", width=36, values=CLEANUP)
        self.cleanup.pack(side="left")
        self.cleanup.bind("<<ComboboxSelected>>", self.change_cleanup)
        self.info = ttk.Label(body, wraplength=545, justify="left", foreground="#175b70")
        self.info.pack(fill="x", pady=(12, 5))
        self.status = ttk.Label(body, wraplength=545, foreground="#955000")
        self.status.pack(fill="x")
        ttk.Label(body, wraplength=550, text="实时预览使用「识别」页的本地模型。服务定稿只在录音结束后发送整段音频。"
                  "停顿清理不调用模型。模型润色会把文字发给「AI 整理」所选服务，可能产生费用。").pack(side="bottom", anchor="w", pady=8)
        self.refresh()

    def change_cleanup(self, *_):
        p = self.items[self.current]
        p.update(clean_pauses=self.cleanup.current() == 1, polish=self.cleanup.current() == 2)
        self.table.set(self.current, "edit", self._summary(p))

    @staticmethod
    def _summary(p):
        return ("关闭", "本机停顿清理", "模型润色")[cleanup_index(p)]

    def refresh(self):
        t = self.table
        t.delete(*t.get_children())
        for i, p in self.items.items():
            t.insert("", "end", iid=i, values=(p["name"], KINDS[p["kind"]], self._summary(p)))
        t.selection_set(self.current)
        t.see(self.current)
        self.select()

    def select(self, *_):
        if not self.table.selection():
            return
        self.current = self.table.selection()[0]
        self.remove.configure(state="disabled" if self.current == "local" else "normal")
        p = self.items[self.current]
        self.cleanup.current(cleanup_index(p))
        if p["kind"] == "local":
            detail = "音频留在本机  ·  " + (p.get("folder") or "使用「识别」页的模型目录")
        else:
            fallback = "失败后本地重识别" if p.get("fallback") else "失败时提示"
            detail = f"发送至 {api.endpoint(p)}\n{p.get('model') or api.FLASH}  ·  {fallback}"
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
        field("workspace", "工作空间 ID")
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
        ttk.Label(form, text="上屏前处理可在听写引擎列表下方单独设置。").grid(row=11, sticky="w", pady=6)

        def provider():
            return next(k for k, label in KINDS.items() if label == kind.get())

        def update(*_):
            k = provider()
            visible = {"local": () if ident == "local" else ("folder",),
                       "openai": ("url", "model", "key"), "qwen": ("region", "workspace", "key")}[k]
            for label, (row, _, _) in fields.items():
                if label not in ("name", "type"):
                    row.grid() if label in visible else row.grid_remove()
            if k == "local":
                check.grid_remove()
                hint.configure(text="使用「识别」页的本地识别参数。")
            else:
                check.grid()
                hint.configure(text="密钥保存在本机 .env。同一地址下，密钥留空会沿用已存密钥。换地址需重填。"
                               "兼容服务可免密，HTTP 仅限可信本机或内网，传输未经加密。")
        kind.trace_add("write", update)
        update()

        def save():
            i = ident or uuid.uuid4().hex
            p = dict(id=i, name=name.get().strip(), kind=provider(),
                     polish=cleanup_index(old) == 2, clean_pauses=cleanup_index(old) == 1)
            if not p["name"] or any(j != i and a["name"] == p["name"] for j, a in self.items.items()):
                return messagebox.showerror("配置名称", "请输入未被使用的名称。", parent=win)
            try:
                if p["kind"] == "local":
                    if i != "local":
                        p["folder"] = folder.get().strip()
                        if not p["folder"]:
                            raise ValueError("请选择本地模型目录。")
                else:
                    attrs = ("region", "workspace") if p["kind"] == "qwen" else ("url", "model")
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
                    elif p["kind"] == "qwen":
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
        if p.get("polish") and cfg.get("llm_provider") in (None, "", "auto"):
            raise ValueError("请先在「AI 整理」中明确选择自动润色要使用的服务。")
        if p.get("polish") and not pending_llm and not PostEditor(dict(cfg, llm_enabled=True, llm_task="polish")).available():
            raise ValueError("自动润色需要先在「AI 整理」配置可用的服务和凭据。")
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
