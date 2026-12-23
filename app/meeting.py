"""Local project checkpoints. A completed chunk and its text commit together."""
import json
from pathlib import Path
import sqlite3
import tempfile
import uuid
import wave
from contextlib import closing, contextmanager

import numpy as np

from . import cleanup, online_asr
from .asr import AsrEngine
from .meeting_cloud import Filetrans, MeetingError
from .segments import chunks

CLOUD_SECONDS = 90 * 60
SCENES = {"访谈": "提问，回答，追问", "周会": "进展，风险，下周，待确认", "技术评审": "接口，回滚，兼容，测试"}


def stamp(ms):
    if ms is None:
        return ""
    return f"{ms//3600000:02}:{ms//60000%60:02}:{ms//1000%60:02},{ms%1000:03}"


def signature(path):
    stat = path.stat()
    return [stat.st_size, stat.st_mtime_ns]


def create(root, path):
    path = Path(path).resolve()
    with wave.open(str(path)) as f:
        if (f.getsampwidth() != 2 or f.getnchannels() != 1 or not 8000 <= f.getframerate() <= 48000
                or not f.getnframes() or f.getcomptype() != "NONE"):
            raise MeetingError("请导入 8–48 kHz、16 位单声道 PCM WAV")
        info = dict(path=str(path), signature=signature(path), rate=f.getframerate(), total=f.getnframes())
        f.setpos(f.getnframes() - 1)
        if len(f.readframes(1)) != 2:
            raise MeetingError("WAV 已截断")
    root.mkdir(parents=True, exist_ok=True)
    db = root / (uuid.uuid4().hex + ".sqlite")
    with closing(sqlite3.connect(db)) as con, con:
        con.executescript("""
        CREATE TABLE project(data TEXT);
        CREATE TABLE lines(id INTEGER PRIMARY KEY, start INT, stop INT, speaker TEXT, raw TEXT, edit TEXT, manual TEXT);
        CREATE TABLE names(speaker TEXT PRIMARY KEY, name TEXT);
        """)
        con.execute("INSERT INTO project VALUES (?)", (json.dumps(dict(info, cursor=0, tasks=[])),))
    return db


@contextmanager
def project(db):
    with closing(sqlite3.connect(db.as_uri() + "?mode=rw", uri=True)) as con:
        info = json.loads(con.execute("SELECT data FROM project").fetchone()[0])
        yield con, info


def save(con, info):
    con.execute("UPDATE project SET data=?", (json.dumps(info, ensure_ascii=False),))
    con.commit()


def verify(info):
    if signature(Path(info["path"])) != info["signature"]:
        raise MeetingError("引用的原件已变化，请重新导入")


def read_audio(info, start, count):
    verify(info)
    with wave.open(info["path"]) as f:
        f.setpos(start)
        data = f.readframes(count)
        if len(data) != count * 2:
            raise MeetingError("原件已截断")
        return data


def check_pause(stop, busy):
    while not stop.is_set():
        if not busy():
            return
        stop.wait(.2)
    raise MeetingError("已暂停，已提交的云任务可能继续计费")


def transcribe(db, cfg, profile, options, stop, busy, report):
    check = lambda: check_pause(stop, busy)
    with project(db) as (con, info):
        check()
        verify(info)
        if info["cursor"] == info["total"]:
            return
        if info.setdefault("options", options) != options:
            raise MeetingError("续转请沿用原方案，要更换请另建项目")
        save(con, info)
        rate = info["rate"]
        if options["cloud"]:
            remote = Filetrans(profile)
            span = min(rate * CLOUD_SECONDS, 490000000)
        else:
            local = online_asr.local_config(dict(cfg, asr_active=profile["id"]))
            local.update(final_backend="cpu", num_threads=1, stream_preview=False,
                         qwen_hotwords=",".join(options["words"]))
            engine = AsrEngine(local)
            span = rate * 30
        while (start := info["cursor"]) < info["total"]:
            check()
            size = min(span, info["total"] - start)
            offset = start * 1000 // rate
            report(f"{stamp(offset)} / {stamp(info['total']*1000//rate)}")
            if options["cloud"]:
                if info.get("pending") == "?":
                    raise MeetingError("提交结果未知，禁止自动重发。请核对控制台，填写原任务号")
                if not info.get("pending"):
                    def fence():
                        info["pending"] = "?"
                        save(con, info)

                    with tempfile.TemporaryFile() as audio:
                        with wave.open(audio, "wb") as f:
                            f.setparams((1, 2, rate, size, "NONE", ""))
                            for pos in range(0, size, rate * 10):
                                check()
                                f.writeframesraw(read_audio(info, start + pos, min(rate * 10, size - pos)))
                        length = audio.tell()
                        audio.seek(0)
                        check()
                        task_id = remote.submit(audio, length, options, check, fence)
                        if not isinstance(task_id, str) or not task_id.strip():
                            raise MeetingError("未收到有效任务号，请核对控制台")
                        info["pending"] = task_id
                        save(con, info)
                task = info["pending"]
                report("查询百炼任务 " + task)
                sentences, usage = remote.result(task, check)
                def absolute(value):
                    return offset + value if isinstance(value, int) and value >= 0 else None

                rows = [(absolute(s.get("begin_time")), absolute(s.get("end_time")),
                         f"段{len(info['tasks'])+1} · 发言人{s['speaker_id']+1}" if "speaker_id" in s else "",
                         s["text"]) for s in sentences]
                info["tasks"].append([info.pop("pending"), usage])
            else:
                data = np.frombuffer(read_audio(info, start, size), "<i2").astype("float32") / 32768
                if rate != 16000:
                    data = np.interp(np.arange(max(1, round(size*16000/rate)))*rate/16000,
                                     np.arange(size), data).astype("float32")
                rows = []
                n = 0
                for part in chunks(data):
                    check()
                    text = engine.decode_segment(part)
                    rows.append((offset+n//16, offset+(n+len(part))//16, "", text))
                    n += len(part)
            con.executemany("INSERT INTO lines(start,stop,speaker,raw) VALUES(?,?,?,?)", rows)
            info["cursor"] += size
            info.pop("highlights", None)
            save(con, info)


def lines(con):
    return list(con.execute("""SELECT id,start,stop,coalesce(manual,name,lines.speaker),raw,coalesce(edit,raw),lines.speaker
        FROM lines LEFT JOIN names USING(speaker) ORDER BY id"""))


def correct(con, idx, name, text):
    speaker = con.execute("SELECT speaker FROM lines WHERE id=?", (idx,)).fetchone()[0]
    if speaker:
        con.execute("REPLACE INTO names VALUES(?,?)", (speaker, name or speaker))
    else:
        con.execute("UPDATE lines SET manual=? WHERE id=?", (name, idx))
    con.execute("UPDATE lines SET edit=? WHERE id=?", (text, idx))
    con.commit()


def formatted(rows, profile):
    if not (profile.get("clean_pauses") or profile.get("clean_repeats")):
        return rows
    return [(*row[:5], cleanup.local_edit(row[5], profile), row[6]) for row in rows]


def export(rows, kind, highlights=()):
    out = []
    for idx, start, end, speaker, raw, edited, original in rows:
        if kind == "原稿":
            speaker = original
        if kind == "纪要" and idx not in highlights:
            continue
        text = raw if kind == "原稿" else edited
        if not text.strip():
            continue
        label = (speaker + "  ") if speaker else ""
        if kind == "字幕":
            if start is None or end is None:
                raise MeetingError("缺少起止时间，无法完整导出字幕。请先导出文本。")
            out.append(f"{len(out)+1}\n{stamp(start)} --> {stamp(end)}\n{label}{text}\n")
        else:
            prefix = f"[{stamp(start)}] " if start is not None else ""
            out.append(f"{prefix}{label}{text}")
    return "\n".join(out)


def select_quotes(rows, scene, words, editor=None, check=lambda: None):
    candidates = [r for r in rows if r[5].strip()]
    if editor is None:
        terms = list(words) + SCENES.get(scene, "").split("，") + ["未", "不", "待", "决定", "建议", "确认", "风险", "？", "?"]
        return [r[0] for r in candidates if any(w and w in r[5] for w in terms)] or [r[0] for r in candidates]
    selected = []
    for i in range(0, len(candidates), 20):
        check()
        group = candidates[i:i+20]
        content = {str(r[0]): [stamp(r[1]), r[3], r[5]] for r in group}
        reply = editor._complete(scene + "\n" + json.dumps(content, ensure_ascii=False))
        ids = json.loads(reply or "null")
        if not isinstance(ids, list) or not ids or any(type(n) is not int or str(n) not in content for n in ids):
            raise MeetingError("模型未返回有效引文序号，保留已有稿件")
        selected.extend(ids)
    return sorted(set(selected))
