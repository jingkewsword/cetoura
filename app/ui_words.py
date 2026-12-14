# -*- coding: utf-8 -*-
"""词库管理窗口：列表、增删改、保存即生效。

- 输入框回车 / 点「+ 添加」即加入
- 词条以胶囊块展示，每块可单独删除
- 「清空」二次确认
- 在当前选中的 dict.txt 中每行保存一个词条
      Acme            英文大小写校正
      Luna|lu na      自定义读音
      迪艾斯艾区=>DSH  错写=>正写（解码后直接替换）
"""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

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
        return self.controller.lexicon_path

    def _load(self) -> None:
        self.entries = []
        path = self._dict_path()
        if not path.exists():
            return
        for raw in path.read_text(encoding="utf-8-sig").splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            self.entries.append(line)

    def _save(self) -> None:
        path = self._dict_path()
        header = ("# cetoura 词库\n"
                  "# 一行一个词条：\n"
                  "#   Acme              统一英文大小写，普通中文词同音匹配需单独启用\n"
                  "#   Luna|lu na        自定义读音\n"
                  "#   迪艾斯艾区=>DSH   错写=>正写（识别后直接替换）\n")
        body = "\n".join(self.entries)
        temp = path.with_suffix(".txt.tmp")
        try:
            temp.write_text(header + body + ("\n" if body else ""), encoding="utf-8")
            temp.replace(path)
        except OSError as exc:
            self._load()
            self._render_chips()
            messagebox.showerror("词库保存失败", str(exc), parent=self.win)
            return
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
        tk.Label(head, text=str(self._dict_path()), wraplength=500, justify="left",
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

        ttk.Button(bar, text="导入文本词典…", command=self._import).pack(side="right", padx=12)
        self.page = 0
        ttk.Button(bar, text="下一页", command=lambda: self._page(1)).pack(side="right")
        ttk.Button(bar, text="上一页", command=lambda: self._page(-1)).pack(side="right")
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
    def _page(self, delta):
        self.page = max(0, min(self.page + delta, (len(self.entries) - 1) // 15))
        self._render_chips()

    def _import(self):
        filename = filedialog.askopenfilename(parent=self.win, title="选择导出的纯文本词典",
                                              filetypes=[("文本词典", "*.txt *.tsv")])
        if not filename:
            return
        try:
            data = Path(filename).read_bytes()
            text = data.decode("utf-16" if data.startswith((b"\\xff\\xfe", b"\\xfe\\xff")) else "utf-8-sig")
        except (OSError, UnicodeError) as exc:
            messagebox.showerror("请使用 UTF-8 或 UTF-16 文本", str(exc), parent=self.win)
            return
        # 只读首列词条。拼音、权重、自动替换规则都不从第三方文件隐式启用。
        known = set(self.entries)
        terms = []
        skipped = 0
        for raw in text.splitlines():
            word = raw.split("\t", 1)[0].strip()
            if not word or word.startswith("#"):
                continue
            if (len(word) > 64 or "|" in word or "=>" in word or not word.isprintable()
                    or word in known):
                skipped += 1
                continue
            known.add(word)
            terms.append(word)
        if not terms:
            messagebox.showinfo("导入词典", "没有新的可导入词条。请使用每行一词的文本。", parent=self.win)
            return
        preview = "、".join(terms[:10])[:180]
        if not messagebox.askyesno("预览导入", f"首列新增 {len(terms)} 条，跳过 {skipped} 条。\n"
                                    f"{preview}\n\n普通中文词默认不做同音替换。英文词会校正大小写。\n"
                                    "确认追加到当前词库？", parent=self.win):
            return
        self.entries.extend(terms)
        self._save()
        self._page(len(self.entries))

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
        self.page = (len(self.entries) - 1) // 15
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
        pages = max(1, (len(self.entries) + 14) // 15)
        self.page = min(self.page, pages - 1)
        self.var_count.set(f"{len(self.entries)} 条 · {self.page + 1}/{pages} 页")
        if not self.entries:
            tk.Label(frame, text="还没有词条。在上面输入后按回车即可添加。", bg=BG, fg=DIM,
                     font=("Microsoft YaHei UI", 9)).pack(anchor="w", pady=12)
            return
        grid = tk.Frame(frame, bg=BG)
        grid.pack(fill="both", expand=True)
        per_row = 3
        for idx, item in enumerate(self.entries[self.page*15:self.page*15+15]):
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
