"""只按主进程列出的记录标识操作，音频和文字权限独立。"""
import json
import wave
import winsound
import numpy as np
from . import privacy, online_asr, pasteboard
from .archive import MANIFEST, SAMPLE_RATE
from .settings_tools import Question, Review


class History:
    def __init__(self):
        self.index = {}
        self.page = 0

    def list(self, c, page=0):
        files = c.archive.managed_files()
        self.index = {p: stamp for p, stamp in files.items() if p.name != MANIFEST}
        ids = sorted({p.stem for p in self.index}, reverse=True)
        self.page = min(max(0, int(page)), max(0, (len(ids)-1)//20))
        rows = []
        for stem in ids[self.page*20:self.page*20+20]:
            try:
                row = self.record(c, stem)
                if not isinstance(row.get("text", ""), str) or not isinstance(row.get("delivery", ""), str):
                    raise ValueError()
            except (ValueError, OSError, AttributeError):
                row = {"delivery": "文字文件损坏"}
            rows.append(dict(id=stem, text=row.get("text", "")[:140],
                             state=row.get("delivery", "未记录上屏状态"),
                             audio=(c.archive.base_dir / (stem+".wav")) in self.index))
        return dict(history=rows, history_page=self.page, history_total=len(ids))

    def record(self, c, stem):
        path = c.archive.base_dir / (stem + ".json")
        if path not in self.index:
            return {}
        self.check(path)
        return json.loads(path.read_bytes())

    def check(self, path):
        privacy.ensure_safe(path)
        if path not in self.index or privacy.file_stamp(path) != self.index[path]:
            raise ValueError("记录已改变，请刷新历史。")

    def action(self, bridge, values, background, answer):
        c = bridge.controller
        op = values.get("op")
        if op == "copy_text":
            pasteboard.copy_final(values["text"])
            return "已复制预览", {}
        if op == "list":
            return "", self.list(c, values.get("page", 0))
        ids = sorted(set(values["ids"]))
        if not ids or not set(ids) <= {p.stem for p in self.index}:
            raise ValueError("请选择当前历史中的记录。")
        selected = [p for p in self.index if p.stem in ids]
        for path in selected:
            self.check(path)
        if op == "delete":
            manifest = c.archive.base_dir / MANIFEST
            if privacy.file_stamp(manifest):
                selected.append(manifest)
            scope = {p: privacy.file_stamp(p) for p in selected}
            if answer is None:
                note = "同时删除含旧副本的整份导出清单，其他记录仍保留。" if manifest in scope else ""
                raise Question(f"永久删除所选 {len(ids)} 条的文字和录音？{note}", "删除记录", scope)
            if answer != scope:
                raise ValueError("记录已变化，请刷新。")
            winsound.PlaySound(None, 0)
            for path, stamp in scope.items():
                c.archive._remove(path, stamp)
            bridge.review = None
            return "已删除", dict(self.list(c, self.page), deleted=True)
        if op in ("play", "decode"):
            if len(ids) != 1:
                raise ValueError("请选择一条录音。")
            path = c.archive.base_dir / (ids[0] + ".wav")
            self.check(path)
            if op == "play":
                winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
                return "正在本机播放", {}
            profile = online_asr.active(c.cfg)
            remote = online_asr.remote(c.cfg)
            if profile["kind"] == "qwen":
                with wave.open(str(path)) as audio:
                    if audio.getnframes() > SAMPLE_RATE * online_asr.FLASH_MAX_SECONDS:
                        raise ValueError("录音超过 Flash 五分钟限制，请改用本机方案。")
            scope = (self.index[path], id(c.cfg))
            if answer is None:
                route = ("会将录音和启用的热词发往 " + online_asr.endpoint(profile) + "，可能计费。") if remote else "仅用本机识别。"
                raise Question(route+"结果只显示在预览，不覆盖历史。", "开始重识别", scope)
            if answer != scope:
                raise ValueError("方案或录音已变化。")
            proc = bridge.process
            def decode():
                self.check(path)
                with wave.open(str(path)) as audio:
                    if (audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) != (1, 2, SAMPLE_RATE):
                        raise ValueError("不支持此录音格式。")
                    samples = np.frombuffer(audio.readframes(audio.getnframes()), "<i2").astype("float32")/32768
                if bridge.process is not proc:
                    raise ValueError("工作台已关闭")
                if online_asr.streaming(c.cfg):
                    import time
                    live = online_asr.start_stream(profile)
                    try:
                        for i in range(0, len(samples), 512):
                            if bridge.process is not proc:
                                raise ValueError("工作台已关闭")
                            live.feed(samples[i:i+512])
                            time.sleep(512/SAMPLE_RATE)
                        result = live.finish()
                    finally:
                        live.cancel()
                else:
                    result = online_asr.transcribe(profile, samples) if remote else c.engine.decode(samples)
                return "重识别完成，原记录不变", dict(history_text=result)
            return background(decode)
        rows = [self.record(c, i) for i in ids]
        if any(not r.get("text") for r in rows):
            raise ValueError("所选记录含仅录音条目，请先单独重识别。")
        text = "\n".join(r["text"] for r in rows)
        if op == "copy":
            try:
                pasteboard.copy_final(text)
            except (OSError, ValueError):
                raise ValueError("未能核实复制，请重试。") from None
            return f"已按时间顺序复制 {len(ids)} 条", {}
        if op == "review":
            bridge.review = Review(c, text)
            bridge.dictation_review = False
            return bridge.review.select(bridge.review.task)
        return "", dict(history_text="\n\n".join("原文\n"+r.get("meta",{}).get("raw", "未保存")+"\n定稿\n"+r["text"] for r in rows))
