# -*- coding: utf-8 -*-
"""词库管理窗口：列表、增删改、保存即生效。

- 输入框回车 / 点「+ 添加」即加入
- 词条以胶囊块展示，每块可单独删除
- 「清空」二次确认
- 数据仍是同一个 dict.txt：一行一个词条；支持两种写法
      Acme            纯词条（用于 LLM 纠错词表 + 同音纠错）
      迪艾斯艾区=>DSH  错写=>正写（解码后直接替换）
"""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from . import paths

BG = "#f7f8fa"
CARD = "#ffffff"
BORDER = "#e3e5ea"
TEXT = "#1f2329"
DIM = "#8a9099"
ACCENT = "#2f6bff"


class WordListWindow:
    def __init__(self, controller):
        self.controller = controller
        self.root = controller.root
        self.win: tk.Toplevel | None = None
        self.entries: list[str] = []
        self._chips_frame = None

    # -- 数据 ----------------------------------------------------------
    def _dict_path(self) -> Path:
        return paths.dict_path()

    def _load(self) -> None:
        self.entries = []
        path = self._dict_path()
        if not path.exists():
            return
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            self.entries.append(line)

    def _save(self) -> None:
        path = self._dict_path()
        header = ("# cetoura 词库\n"
                  "# 一行一个词条：\n"
                  "#   Acme              纯词条（交给 AI 整理时作为专名表，也会做同音纠错）\n"
                  "#   迪艾斯艾区=>DSH   错写=>正写（识别后直接替换）\n")
        body = "\n".join(self.entries)
        path.write_text(header + body + ("\n" if body else ""), encoding="utf-8")
        self.controller.reload_dict()

    # -- 窗口 ----------------------------------------------------------
    def open(self) -> None:
        if self.win is not None and self.win.winfo_exists():
            self.win.deiconify()
            self.win.lift()
            return
        self._load()
        win = tk.Toplevel(self.root)
        win.title("词典")
        win.configure(bg=BG)
        win.minsize(560, 420)
        win.protocol("WM_DELETE_WINDOW", self._close)
        self.win = win

        head = tk.Frame(win, bg=BG)
        head.pack(fill="x", padx=24, pady=(20, 6))
        tk.Label(head, text="添加常用词典", bg=BG, fg=TEXT,
                 font=("Microsoft YaHei UI", 13, "bold")).pack(anchor="w")
        tk.Label(head, text="添加常用的人名、产品名，用于提高语音输入准确率",
                 bg=BG, fg=DIM, font=("Microsoft YaHei UI", 9)).pack(anchor="w", pady=(2, 0))

        row = tk.Frame(win, bg=BG)
        row.pack(fill="x", padx=24, pady=(10, 4))
        self.var_input = tk.StringVar()
        entry = ttk.Entry(row, textvariable=self.var_input, font=("Microsoft YaHei UI", 10))
        entry.pack(side="left", fill="x", expand=True, ipady=5)
        entry.bind("<Return>", lambda _e: self._add())
        ttk.Button(row, text="+ 添加", command=self._add, width=8).pack(side="left", padx=(8, 0))

        bar = tk.Frame(win, bg=BG)
        bar.pack(fill="x", padx=24, pady=(12, 4))
        self.var_count = tk.StringVar(value="已添加：0")
        tk.Label(bar, textvariable=self.var_count, bg=BG, fg=DIM,
                 font=("Microsoft YaHei UI", 9)).pack(side="left")
        clear = tk.Label(bar, text="清空", bg=BG, fg=DIM, cursor="hand2",
                         font=("Microsoft YaHei UI", 9))
        clear.pack(side="right")
        clear.bind("<Button-1>", lambda _e: self._clear())

        self._chips_frame = tk.Frame(win, bg=BG)
        self._chips_frame.pack(fill="both", expand=True, padx=24, pady=(4, 16))

        self._render_chips()
        win.update_idletasks()
        w, h = max(560, win.winfo_reqwidth()), max(420, win.winfo_reqheight())
        x = self.root.winfo_screenwidth() // 2 - w // 2
        y = self.root.winfo_screenheight() // 2 - h // 2
        win.geometry(f"{w}x{h}+{x}+{y}")

    def _close(self) -> None:
        if self.win is not None:
            self.win.destroy()
            self.win = None

    # -- 交互 ----------------------------------------------------------
    def _add(self) -> None:
        text = self.var_input.get().strip()
        if not text:
            return
        if "=>" in text:
            wrong, right = (p.strip() for p in text.split("=>", 1))
            if not wrong or not right:
                messagebox.showwarning("格式不对", "替换规则要写成：错写=>正写", parent=self.win)
                return
            text = f"{wrong}=>{right}"
        if text in self.entries:
            self.var_input.set("")
            return
        self.entries.append(text)
        self.var_input.set("")
        self._save()
        self._render_chips()

    def _remove(self, item: str) -> None:
        if item in self.entries:
            self.entries.remove(item)
            self._save()
            self._render_chips()

    def _clear(self) -> None:
        if not self.entries:
            return
        if not messagebox.askyesno("清空词典", f"确定清空全部 {len(self.entries)} 个词条？", parent=self.win):
            return
        self.entries = []
        self._save()
        self._render_chips()

    # -- 绘制词条 ------------------------------------------------------
    def _render_chips(self) -> None:
        frame = self._chips_frame
        if frame is None:
            return
        for child in frame.winfo_children():
            child.destroy()
        self.var_count.set(f"已添加：{len(self.entries)}")
        if not self.entries:
            tk.Label(frame, text="还没有词条。在上面输入后按回车即可添加。", bg=BG, fg=DIM,
                     font=("Microsoft YaHei UI", 9)).pack(anchor="w", pady=12)
            return
        grid = tk.Frame(frame, bg=BG)
        grid.pack(fill="both", expand=True)
        per_row = 3
        for idx, item in enumerate(self.entries):
            r, c = divmod(idx, per_row)
            cell = tk.Frame(grid, bg=CARD, highlightthickness=1,
                            highlightbackground=BORDER)
            cell.grid(row=r, column=c, sticky="ew", padx=(0, 10), pady=(0, 10), ipady=4)
            tk.Label(cell, text=item, bg=CARD, fg=TEXT, anchor="w",
                     font=("Microsoft YaHei UI", 10)).pack(side="left", padx=(12, 6), pady=6)
            close = tk.Label(cell, text="×", bg=CARD, fg=DIM, cursor="hand2",
                             font=("Microsoft YaHei UI", 11))
            close.pack(side="right", padx=(4, 10))
            close.bind("<Button-1>", lambda _e, it=item: self._remove(it))
        for c in range(per_row):
            grid.columnconfigure(c, weight=1, uniform="chip")
