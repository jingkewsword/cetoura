# -*- coding: utf-8 -*-
"""按时间戳保留最近 N 条输入记录。音频和文字独立保存，默认均关闭。"""

from __future__ import annotations

import json
import logging
import re
import sys
import time
import wave
from pathlib import Path

import numpy as np

from . import __version__, paths
from .privacy import FileStamp, ensure_safe, file_stamp, replace_file

log = logging.getLogger("voicetyping")
SAMPLE_RATE = 16000
MANIFEST = "manifest.jsonl"
_TEXT_META = {"asr_kind", "local_retry", "trigger", "hotkey", "mode", "language", "raw",
              "llm", "trim_period", "edit_mode", "clean_pauses", "clean_repeats"}


def _record(path: Path) -> bool:
    return bool(re.fullmatch(r"[0-9]{8}-[0-9]{6}_[0-9]{3}\.(?:wav|json)", path.name))


class Archive:
    @classmethod
    def for_settings(cls, cfg: dict) -> Archive:
        """当前配置决定归档位置，词库位置和程序目录的写权限不参与选择。"""
        return cls(paths.settings_dir(), cfg)

    def __init__(self, base_dir: Path, cfg: dict):
        self.base_dir = base_dir / "debug-sessions"
        self.cfg = cfg
        # 仅识别按版本和提交命名的试用包，不把本机路径或自定义文件名写进导出清单。
        match = re.fullmatch(r"cetoura-[\d.]+-([a-f0-9]{7,40}(?:-dirty)?)", Path(sys.executable).stem)
        self.build = match.group(1) if paths.packaged() and match else None

    def _keep(self) -> int:
        try:
            keep = self.cfg.get("debug_keep", 100)
            return 100 if isinstance(keep, bool) else max(1, min(50000, int(keep)))
        except (TypeError, ValueError, OverflowError):
            return 100

    def managed_files(self) -> dict[Path, FileStamp]:
        """只识别本目录内的标准名称，轮转、统计、清理使用同一范围。"""
        ensure_safe(self.base_dir)
        found = {}
        if self.base_dir.exists():
            for path in self.base_dir.iterdir():
                if path.name == MANIFEST or _record(path):
                    stamp = file_stamp(path)
                    if stamp is not None:
                        found[path] = stamp
        return found

    def _next_stem(self) -> str:
        # 同一毫秒内仍需独立编号，避免覆盖原记录或配上另一条记录的文字。
        ms = int(time.time() * 1000)
        while True:
            ts = time.strftime("%Y%m%d-%H%M%S", time.localtime(ms // 1000))
            stem = f"{ts}_{ms % 1000:03d}"
            if all(file_stamp(self.base_dir / (stem + ext)) is None for ext in (".wav", ".json")):
                return stem
            ms += 1

    def save(self, samples: np.ndarray, text: str, meta: dict | None = None) -> str | None:
        self.warning = None
        legacy = self.cfg.get("debug_capture") is True
        audio = self.cfg.get("save_audio", legacy) is True and samples.size > 0
        transcript = self.cfg.get("save_transcript", legacy) is True and bool(text)
        if not audio and not transcript:
            return
        try:
            # 先确认已有归档安全可轮转，避免在链接异常时持续追加新记录。
            previous = self.managed_files()
            self.base_dir.mkdir(parents=True, exist_ok=True)
            stem = self._next_stem()
            if audio:
                with (self.base_dir / f"{stem}.wav").open("xb") as stream, wave.open(stream, "wb") as fp:
                    fp.setnchannels(1)
                    fp.setsampwidth(2)
                    fp.setframerate(SAMPLE_RATE)
                    pcm = np.clip(samples, -1.0, 1.0)
                    fp.writeframes((pcm * 32767).astype(np.int16).tobytes())
            if transcript:
                payload = dict(record_id=stem, version=__version__, build=self.build, ts=stem[:15],
                               text=text, meta={k: v for k, v in (meta or {}).items()
                                                if k in _TEXT_META and isinstance(v, (str, bool))})
                if audio:
                    payload.update(duration=round(samples.size / SAMPLE_RATE, 2),
                                   rms=round(float(np.sqrt(np.mean(np.square(samples)))), 5))
                with (self.base_dir / f"{stem}.json").open("x", encoding="utf-8") as stream:
                    json.dump(payload, stream, ensure_ascii=False, indent=2)
            self._rotate(previous, stem)
            return stem if transcript else None
        except Exception as exc:
            log.warning("归档写入或轮转失败：%s", type(exc).__name__)

    def outcome(self, stem, status):
        if not stem:
            return
        path = self.base_dir / (stem + ".json")
        try:
            ensure_safe(path)
            stamp = file_stamp(path)
            if stamp:
                row = json.loads(path.read_bytes())
                if row.get("record_id") == stem:
                    row["delivery"] = status
                    replace_file(path, json.dumps(row, ensure_ascii=False).encode(), stamp)
        except (ValueError, OSError, AttributeError):
            log.warning("历史状态更新失败")

    def _rotate(self, files: dict[Path, FileStamp], stem: str) -> None:
        stems = sorted({p.stem for p in files if _record(p)})
        # 本次新增占用一条，即使系统时间回拨也保留刚保存的记录。
        # 未设置容量的老配置沿用原条数。仅新增时轮转，绝不因启动或保存设置而删除。
        sizes = dict.fromkeys(stems, 0)
        for path, stamp in files.items():
            if path.stem in sizes:
                sizes[path.stem] += stamp.size
        total = sum(sizes.values())
        for ext in (".wav", ".json"):
            stamp = file_stamp(self.base_dir / (stem + ext))
            if stamp:
                total += stamp.size
        limit = int(self.cfg.get("history_mb", 4096)) * 1048576
        # 老库已超出新容量时只撤销本次新增。用户可提高限额或手动清理后继续。
        if len(stems) > self._keep() or sum(sizes.values()) > limit or total - sum(sizes.values()) > limit:
            for ext in (".wav", ".json"):
                path = self.base_dir / (stem + ext)
                if stamp := file_stamp(path):
                    self._remove(path, stamp)
            self.warning = "历史已超限，本次未保存。请提高上限或清理历史。"
            raise ValueError("容量不足")
        expired = set()
        for old in stems:
            if len(stems) + 1 - len(expired) <= self._keep() and total <= limit:
                break
            expired.add(old)
            total -= sizes[old]
        # 已导出的清单是单独的快照，只有显式清理记录才删除。
        for path, stamp in files.items():
            if path.stem in expired:
                self._remove(path, stamp)

    def _remove(self, path: Path, stamp: FileStamp) -> None:
        ensure_safe(self.base_dir)
        if file_stamp(path) != stamp:
            raise ValueError("输入记录已变更，请重新确认。")
        path.unlink()

    # -- 统计 / 导出 ---------------------------------------------------
    def stats(self) -> tuple[int, float]:
        files = self.managed_files()
        count = len({p.stem for p in files if _record(p)})
        return count, sum(stamp.size for stamp in files.values()) / 1048576.0

    def export_manifest(self) -> Path | None:
        files = self.managed_files()
        rows = []
        for js in sorted(p for p in files if p.suffix == ".json"):
            try:
                row = json.loads(js.read_text(encoding="utf-8"))
            except (ValueError, RecursionError):
                continue
            if isinstance(row, dict) and isinstance(row.get("text"), str):
                rows.append(json.dumps(row, ensure_ascii=False))
        if not rows:
            return None
        out = self.base_dir / MANIFEST
        replace_file(out, "\n".join(rows).encode("utf-8"), files.get(out))
        return out

    def purge(self, expected=None) -> int:
        files = self.managed_files()
        if expected is not None and expected != files:
            raise ValueError("输入记录已变更，请重新确认。")
        for path, stamp in files.items():
            self._remove(path, stamp)
        return len(files)
