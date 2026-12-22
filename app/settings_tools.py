"""GPUI 工具页。词库与手动整理独立于设置草稿，按需读取。"""
from __future__ import annotations

import codecs
from pathlib import Path

from . import about, cleanup, online_asr
from .dict_merge import _replace
from .llm import MODEL_TASKS, PRESETS, PostEditor, preset_key


class Question(Exception):
    """等待 GPUI 明确答复，保留用户看到的那一份数据。"""

    def __init__(self, message, label, payload=True):
        super().__init__(message)
        self.label = label
        self.payload = payload


def import_terms(path: Path, entries):
    if path.suffix.lower() not in (".txt", ".tsv"):
        raise ValueError("请选择 .txt 或 .tsv 文本词库。")
    data = path.read_bytes()
    encoding = "utf-16" if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)) else "utf-8-sig"
    try:
        text = data.decode(encoding)
    except UnicodeError:
        raise ValueError("请使用 UTF-8 或带 BOM 的 UTF-16 文本。") from None
    known = set(entries)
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
        terms.append(word)
        known.add(word)
    return terms, skipped


def normalize_word(value):
    if not isinstance(value, str) or not value.isprintable():
        raise ValueError("请每次输入一行词条。")
    word = value.strip()
    if not word or word.startswith("#"):
        raise ValueError("请输入词条，不能以 # 开头。")
    for sep in ("=>", "|"):
        if sep in word:
            parts = [s.strip() for s in word.split(sep)]
            if len(parts) != 2 or not all(parts):
                raise ValueError("请使用「错写=>正写」或「词条|读音」格式。")
            return sep.join(parts)
    return word


class WordBook:
    PAGE = 12

    def __init__(self, path):
        self.path = path
        self.page = 0
        self._load(path.read_bytes())

    def _load(self, data):
        self.before = data
        self.bom = codecs.BOM_UTF8 if data.startswith(codecs.BOM_UTF8) else b""
        self.lines = data.decode("utf-8-sig").splitlines(keepends=True)
        self.index = [i for i, raw in enumerate(self.lines)
                      if raw.strip() and not raw.strip().startswith("#")]

    def view(self):
        self.page = min(max(self.page, 0), max(0, (len(self.index) - 1) // self.PAGE))
        start = self.page * self.PAGE
        return dict(words=dict(path=str(self.path), page=self.page, total=len(self.index),
                               pages=max(1, (len(self.index) + self.PAGE - 1) // self.PAGE),
                               rows=[self.lines[i].strip() for i in self.index[start:start+self.PAGE]]))

    def change(self, controller, action, values, answer):
        if controller.lexicon_path != self.path:
            raise ValueError("词库位置已切换，请重新打开词库。")
        if action in ("words_prev", "words_next"):
            self.page += 1 if action == "words_next" else -1
            return "", self.view()
        lines = self.lines.copy()
        additions = []
        entries = [lines[i].strip() for i in self.index]
        if action == "words_clear":
            if not entries:
                raise ValueError("当前词库为空。")
            if not answer:
                raise Question(f"将删除当前词库的全部 {len(entries)} 条词条，保留注释。\n{self.path}", "确认清空")
            remove = set(self.index)
            lines = [line for i, line in enumerate(lines) if i not in remove]
        elif action == "words_import":
            if not answer:
                terms, skipped = import_terms(Path(values["file"]), entries)
                if not terms:
                    raise ValueError("没有新的普通词条可导入。")
                preview = "、".join(terms[:10])[:180]
                raise Question(f"首列新增 {len(terms)} 条，跳过 {skipped} 条。\n{preview}\n"
                               "仅追加普通词条。英文词会校正大小写。", "确认导入", terms)
            additions = answer
        elif action in ("words_edit", "words_delete", "words_add"):
            if action != "words_add":
                row = values.get("row")
                if type(row) is not int or not 0 <= row < self.PAGE or self.page*self.PAGE+row >= len(entries):
                    raise ValueError("请重新选择词条。")
                pos = self.page * self.PAGE + row
                i = self.index[pos]
            if action == "words_delete":
                if not answer:
                    raise Question(f"从当前词库删除「{entries[pos]}」？", "确认删除")
                del lines[i]
            else:
                word = normalize_word(values.get("word"))
                if word in entries and (action == "words_add" or entries[pos] != word):
                    raise ValueError("词库中已有此词条。")
                if action == "words_add":
                    additions = [word]
                else:
                    lines[i] = lines[i].replace(entries[pos], word, 1)
        else:
            raise ValueError("未知的词库操作。")
        if additions:
            if lines and not lines[-1].endswith(("\r", "\n")):
                lines.append("\n")
            lines.extend(term + "\n" for term in additions)
        data = self.bom + "".join(lines).encode("utf-8")
        _replace(self.path, self.before, data)
        self._load(data)
        if additions:
            self.page = (len(self.index)-1) // self.PAGE
        controller.reload_dict()
        return "词库已更新，可用于下一次听写。", self.view()


class Review:
    def __init__(self, controller, source=None):
        self.source = source or controller.last_dictation
        if not self.source:
            raise ValueError("请先完成一段听写。")
        self.cfg = controller.cfg
        profile = online_asr.active(self.cfg)
        self.profile = profile
        self.smart = profile.get("smart") if profile.get("edit_mode") in ("preview", "api") else None
        self.task = "smart" if self.smart else preset_key(self.cfg.get("llm_task"))
        self.editor = None

    def select(self, task):
        if task not in PRESETS and not (task == "smart" and self.smart):
            raise ValueError("请选择整理档位。")
        self.task = task
        self.editor = None
        try:
            if task in MODEL_TASKS and not self.cfg.get("llm_enabled"):
                raise ValueError("请先在「文字整理」允许使用模型并应用设置。")
            if task == "smart":
                if self.cfg.get("llm_provider") in ("auto", "", None):
                    raise ValueError("请先明确选择整理服务。")
                editor = PostEditor(dict(self.cfg, llm_task=self.smart["task"], smart=self.smart, llm_enabled=True))
            else:
                editor = PostEditor(dict(self.cfg, llm_task=task))
            if not editor.available():
                raise ValueError("请先配置本机模型名称或服务密钥。")
            if task in MODEL_TASKS or task == "smart":
                where = "本机模型" if editor.provider == "local" else "在线服务"
                route = f"生成时将原文发送到{where} · {editor.provider} / {editor.model[:50]}"
                if task == "smart":
                    route = PRESETS.get(editor.task, "保留原话清理") + " · " + route
            else:
                route = "在本机处理，不调用模型。"
            self.editor = editor
        except ValueError as exc:
            route = str(exc)
        return "", dict(review=dict(source=self.source, task=task, route=route, enabled=bool(self.editor),
                                    smart=bool(self.smart)))

    def generate(self):
        if self.editor is None:
            raise ValueError("请先选择可用的整理档位。")
        from . import cleanup
        source = cleanup.before_model(self.source, self.profile) if self.task == "smart" else self.source
        result = self.editor.edit(source)
        if result == source and self.task == "smart":
            result = self.source
        message = "预览可编辑，原输入框保持不变。"
        if (self.task in MODEL_TASKS or self.task == "smart") and result == self.source:
            message = "没有获得可用的改动，已保留原文。"
        return message, dict(review_result=result)


def resource(action):
    name = {"license": "LICENSE", "third_party": "THIRD_PARTY.md"}[action]
    text = about.read_resource(name)
    if not text:
        raise ValueError(f"未找到 {name}，请检查程序文件。")
    return "", dict(document=text)
