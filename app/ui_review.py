"""按需整理。一份原稿、独立预览，不写回目标应用。"""
import queue
import threading
import tkinter as tk
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText

from .llm import PostEditor


class ReviewWindow:
    def __init__(self, root, cfg, source):
        self.cfg = dict(cfg)
        self.stale = False
        self.source = source
        self.win = win = tk.Toplevel(root)
        win.title("鲸尾 · 整理上一段")
        win.geometry("760x600")
        win.minsize(550, 440)
        form = ttk.Frame(win, padding=16)
        form.pack(fill="both", expand=True)
        form.columnconfigure(0, weight=1)
        for row, title in ((0, "听写原文"), (3, "整理预览 · 可编辑")):
            ttk.Label(form, text=title).grid(row=row, column=0, sticky="w", pady=4)
            area = ScrolledText(form, wrap="word", height=6, font=("Microsoft YaHei UI", 10),
                                padx=10, pady=8, undo=True, relief="solid", bd=1)
            area.grid(row=row+1, column=0, sticky="nsew")
            form.rowconfigure(row+1, weight=1)
            if row == 0:
                area.insert("1.0", source)
                area.configure(state="disabled")
            else:
                self.preview = area
        bar = ttk.Frame(form)
        bar.grid(row=2, column=0, sticky="ew", pady=(12, 6))
        self.task = tk.StringVar(value="format")
        for label, task in (("只分段，保留原话", "format"), ("提取要点", "points")):
            ttk.Radiobutton(bar, text=label, value=task, variable=self.task).pack(side="left", padx=5)
        self.run = ttk.Button(bar, text="生成预览", command=self.generate)
        self.run.pack(side="right")
        editor = PostEditor(cfg)
        where = "仅发送到本机" if editor.provider == "local" else "发送到在线服务"
        self.status = tk.StringVar(value=f"点击生成后，原文将{where} · {editor.provider} / {editor.model}")
        ttk.Label(form, textvariable=self.status, wraplength=510).grid(row=5, column=0, sticky="w", pady=8)
        bottom = ttk.Frame(form)
        bottom.grid(row=6, column=0, sticky="ew")
        ttk.Button(bottom, text="复制原文", command=lambda: self.copy(source)).pack(side="left")
        ttk.Button(bottom, text="复制预览", command=lambda: self.copy(
            self.preview.get("1.0", "end-1c"))).pack(side="right")

    def invalidate(self):
        """保留已编辑的预览，但不再向旧服务提交请求。"""
        self.stale = True
        self.run.configure(state="disabled")
        self.status.set("整理设置已更改。请复制需要保留的内容，关闭并重新打开此窗口。")

    def copy(self, text):
        if text:
            self.win.clipboard_clear()
            self.win.clipboard_append(text)
            self.status.set("已复制，原输入框的文字未改动。")

    def generate(self):
        if self.stale:
            return
        task = self.task.get()
        editor = PostEditor(dict(self.cfg, llm_task=task))
        if not editor.available():
            self.status.set("请先配置本地模型名称或在线服务的 API Key。")
            return
        self.run.configure(state="disabled")
        self.status.set("正在生成要点…" if task == "points" else "正在分段…")
        done = queue.SimpleQueue()

        def work():
            try:
                done.put(editor.edit(self.source))
            except Exception:
                done.put(self.source)

        def poll():
            if self.stale:
                return
            if done.empty():
                self.win.after(80, poll)
                return
            result = done.get()
            self.run.configure(state="normal")
            self.preview.delete("1.0", "end")
            self.preview.insert("1.0", result)
            if result == self.source:
                self.status.set("未获得可用的改动，保留原文。请检查模型服务或超时设置。")
            else:
                self.status.set("要点仅供核对，请对照原文。" if task == "points" else "已核对，只有分段变化。")

        threading.Thread(target=work, daemon=True).start()
        poll()
