"""按需整理。一份原稿、独立预览，不写回目标应用。"""
import queue
import threading
import tkinter as tk
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText

from .llm import MODEL_TASKS, PRESETS, PostEditor, preset_key


class ReviewWindow:
    def __init__(self, root, cfg, source):
        self.cfg = dict(cfg)
        self.stale = False
        self.busy = False
        self.source = source
        self.win = win = tk.Toplevel(root)
        win.title("鲸尾 · 整理上一段")
        win.geometry("760x600")
        win.minsize(550, 440)
        form = ttk.Frame(win, padding=16)
        form.pack(fill="both", expand=True)
        form.columnconfigure(0, weight=1)
        self.preview_title = tk.StringVar(value="整理预览 · 可编辑")
        for row in (0, 4):
            title = ttk.Label(form, text="听写原文") if row == 0 else ttk.Label(
                form, textvariable=self.preview_title)
            title.grid(row=row, column=0, sticky="w", pady=4)
            area = ScrolledText(form, wrap="word", height=3, width=20, font=("Microsoft YaHei UI", 10),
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
        ttk.Label(bar, text="本次整理").pack(side="left", padx=(0, 8))
        self.task = ttk.Combobox(bar, state="readonly", width=22, values=list(PRESETS.values()))
        self.task.set(PRESETS[preset_key(cfg.get("llm_task"))])
        self.task.pack(side="left")
        self.task.bind("<<ComboboxSelected>>", self._select)
        self.run = ttk.Button(bar, text="生成预览", command=self.generate)
        self.run.pack(side="right")
        self.route = tk.StringVar()
        self.status = tk.StringVar()
        for row, var in ((3, self.route), (6, self.status)):
            label = ttk.Label(form, textvariable=var, wraplength=500, foreground="#555")
            label.grid(row=row, column=0, sticky="ew", pady=4)
            label.bind("<Configure>", lambda e: e.widget.configure(wraplength=e.width))
        bottom = ttk.Frame(form)
        bottom.grid(row=7, column=0, sticky="ew")
        ttk.Button(bottom, text="复制原文", command=lambda: self.copy(source)).pack(side="left")
        ttk.Button(bottom, text="复制预览", command=lambda: self.copy(
            self.preview.get("1.0", "end-1c"))).pack(side="right")
        self._select()

    def _select(self, event=None):
        if self.stale or self.busy:
            return
        task = tuple(PRESETS)[self.task.current()]
        self.editor = None
        self.run.configure(state="disabled")
        self.status.set("生成会替换下方预览，原输入框保持不变。")
        if task in MODEL_TASKS and not self.cfg.get("llm_enabled"):
            self.route.set("此档需要模型。请在设置 → AI 整理中允许使用模型服务。")
            return
        try:
            editor = PostEditor(dict(self.cfg, llm_task=task))
        except ValueError as exc:
            self.route.set(str(exc))
            return
        if task == "none":
            self.route.set("原样预览，不调用模型。")
        elif task == "light":
            self.route.set("仅在本机去掉明显的停顿、重复起句和改口，不调用模型。")
        else:
            where = "本机模型" if editor.provider == "local" else "在线服务"
            self.route.set(f"点击生成后，将听写文字发送到{where} · {editor.provider} / {editor.model[:50]}")
        self.editor = editor
        self.run.configure(state="normal")

    def invalidate(self):
        """保留已编辑的预览，但不再向旧服务提交请求。"""
        self.stale = True
        self.task.configure(state="disabled")
        self.preview.configure(state="normal")
        self.route.set("此窗口不再接受新的整理请求。")
        self.run.configure(state="disabled")
        self.status.set("整理设置已更改。请复制需要保留的内容，关闭并重新打开此窗口。")

    def copy(self, text):
        if text:
            self.win.clipboard_clear()
            self.win.clipboard_append(text)
            self.status.set("已复制，原输入框的文字未改动。")

    def generate(self):
        editor = self.editor
        if self.stale or self.busy or editor is None:
            return
        task = editor.task
        if PRESETS[task] != self.task.get():
            self._select()
            return
        if not editor.available():
            self.status.set("请先配置本地模型名称或在线服务的 API Key。")
            return
        self.busy = True
        self.run.configure(state="disabled")
        self.task.configure(state="disabled")
        self.preview.configure(state="disabled")
        self.status.set("正在生成预览…")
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
            self.busy = False
            self.run.configure(state="normal")
            self.task.configure(state="readonly")
            self.preview.configure(state="normal")
            self.preview.delete("1.0", "end")
            self.preview.insert("1.0", result)
            self.preview.edit_reset()
            self.preview_title.set(f"整理预览 · {PRESETS[task]} · 可编辑")
            if task == "none":
                self.status.set("已载入原文，可直接编辑。")
            elif task == "light":
                self.status.set("未发现明确的停顿、重复起句或改口。" if result == self.source
                                else "已在本机轻度整理，请对照原文核对。")
            elif result == self.source:
                self.status.set("未获得可用的改动，保留原文。请检查模型服务或超时设置。")
            elif task == "strict":
                self.status.set("已按轻度整理后的文字核对并编号，请检查分条位置。")
            else:
                self.status.set("要点仅供核对，请对照原文。" if task == "points" else "已核对，只有分段变化。")

        threading.Thread(target=work, daemon=True).start()
        poll()
