"""按本地日汇总。用户听写只结算一次，远端请求独立统计，均不接收正文。"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, timedelta
from itertools import combinations
import json
import logging
from threading import Lock

from . import paths, privacy
from .audio import SAMPLE_RATE

# 百炼 model-pricing，2026-12-16。顺序为北京、新加坡。Token 单价按百万。
FLASH = "qwen-audio-3.1-asr-flash"
STREAM = FLASH + "-streaming"
MESSAGE = FLASH + "-message"
OLD = "qwen-audio-3.0-asr-flash"
TOKENS = {FLASH: ((.8, 2.7), (1.094, 3.427)), STREAM: ((6, 4.5), (6.781, 5.104))}
TOKENS[MESSAGE] = TOKENS[STREAM]
SECONDS = {OLD: (.00022, .00026), OLD + "-streaming": (.00033, .00066),
           "fun-asr-realtime": (.00033, .00066)}
LOCAL = {"fast": "SenseVoice", "cpu": "千问 CPU 0.6B", "cuda06": "千问 CUDA 0.6B",
         "cuda17": "千问 CUDA 1.7B", "paraformer": "Paraformer", "none": "未定稿"}
MIXED = {"+".join(keys): " + ".join(LOCAL[k] for k in keys)
         for size in range(2, len(LOCAL)) for keys in combinations(sorted(LOCAL.keys() - {"none"}), size)}
REGIONS = ("北京", "新加坡")
METRICS = {"dispatched", "success", "failed", "cancelled", "samples", "success_samples", "chars",
           "fallback", "calls", "uploaded", "unknown_upload", "input", "output",
           "metered", "seconds", "missing", "call_failed", "call_cancelled"}
REMOTE = {f"{model}/{region}" for model in (*TOKENS, *SECONDS) for region in REGIONS} | {"兼容接口"}
_LOCK = Lock()


def path():
    return paths.settings_dir() / "dictation-days.json"


def _read():
    target = path()
    privacy.ensure_safe(target)
    stamp = privacy.file_stamp(target)
    if stamp is None:
        return {}, None
    data = json.loads(target.read_bytes())
    # 拒绝覆写损坏、未知版本或含额外字段的文件。
    if not isinstance(data, dict):
        raise ValueError("统计文件格式异常。")
    for day, rows in data.items():
        if not isinstance(rows, dict) or date.fromisoformat(day).isoformat() != day:
            raise ValueError("统计日期异常。")
        for label, counts in rows.items():
            if label not in REMOTE and label not in LOCAL and label not in MIXED:
                raise ValueError("统计模型无法识别。")
            if not isinstance(counts, dict) or any(
                    k not in METRICS or type(n) is not int or not 0 <= n < 2**63 for k, n in counts.items()):
                raise ValueError("统计数值异常。")
    return data, stamp


def clear(answer=None):
    from .settings_tools import Question

    with _LOCK:
        target = path()
        privacy.ensure_safe(target)
        scope = (target, privacy.file_stamp(target))
        if answer is None:
            raise Question(f"清空全部日期的听写统计，无法撤销。共用此配置的版本也会受影响。\n{target}\n"
                           "保留语料和分段耗时，不改变统计开关。", "清空统计", scope)
        if scope != answer:
            raise ValueError("统计文件已改变，请重新确认。")
        if scope[1]:
            _read()
            privacy.replace_file(target, b"{}", scope[1])


def _number(n):
    return type(n) is int and 0 <= n < 2**48


class Session:
    """仅属于一次正式听写，持有本次实际发出的一个 ASR 任务的累计读数。"""
    def __init__(self, requested="fast"):
        self.requested = requested
        self.day = date.today().isoformat()
        self.samples = 0
        self.sent = 0
        self.call = None
        self.usage = None
        self.locals = set()
        self.fallback = False
        self.call_success = False
        self.done = False
        self.lock = Lock()

    def begin_call(self, model, region):
        # 兼容服务的地址、用户自定的模型名和方案名都不能成为分组键。
        self.call = f"{model}/{region}" if (model in TOKENS or model in SECONDS) and region in REGIONS else "兼容接口"

    def observe(self, usage):
        if not self.call or not isinstance(usage, dict):
            return
        model = self.call.split("/")[0]
        if model in TOKENS:
            pair = usage.get("input_tokens"), usage.get("output_tokens")
            if all(map(_number, pair)):
                self.usage = dict(input=pair[0], output=pair[1])
        elif model in SECONDS and _number(usage.get("duration")):
            self.usage = dict(seconds=usage["duration"])

    def local(self, backend):
        if backend in LOCAL and backend != "none":
            with self.lock:
                self.locals.add(backend)
                self.fallback |= backend != self.requested

    def finish(self, outcome, chars=0):
        with self.lock:
            if self.done:
                return
            self.done = True
            label = "+".join(sorted(self.locals)) or self.call or "none"
        updates = defaultdict(Counter)
        counts = updates[label]
        counts.update({outcome: 1, "samples": int(self.samples), "fallback": int(self.fallback)})
        if outcome == "success":
            counts.update(success_samples=int(self.samples), chars=chars)
        if self.call:
            call = updates[self.call]
            call.update(calls=1, uploaded=int(self.sent or 0), unknown_upload=int(self.sent is None))
            if not self.call_success:
                call["call_cancelled" if outcome == "cancelled" and not self.fallback else "call_failed"] += 1
            usage = self.usage
            if usage is not None:
                call.update(usage)
                call["metered"] += 1
            else:
                call["missing"] += 1
        try:
            with _LOCK:
                data, stamp = _read()
                rows = data.setdefault(self.day, {})
                for key, delta in updates.items():
                    delta.update(rows.get(key, {}))
                    rows[key] = dict(delta)
                privacy.replace_file(path(), json.dumps(data, separators=(",", ":")).encode("ascii"), stamp)
        except (OSError, ValueError, RecursionError):
            logging.getLogger("cetoura").warning("本次听写统计未保存，请检查统计文件和目录权限。")


def _period(values, today):
    span = values.get("span")
    if span == "custom":
        try:
            start, end = (date.fromisoformat(values[key]) for key in ("start", "end"))
        except (KeyError, TypeError, ValueError):
            raise ValueError("请按 YYYY-MM-DD 填写起止日期。") from None
        if start.isoformat() != values["start"] or end.isoformat() != values["end"]:
            raise ValueError("请按 YYYY-MM-DD 填写起止日期。")
        if start > end:
            raise ValueError("开始日期不能晚于结束日期。")
        return start, end
    starts = {"today": today, "week": today - timedelta(days=today.weekday()),
              "month": today.replace(day=1), "all": date.min}
    if not isinstance(span, str) or span not in starts:
        raise ValueError("请选择统计周期。")
    return starts[span], today


def _time(samples):
    return f"{samples / SAMPLE_RATE:,.2f} 秒"


def _usage(label, row):
    model, _, region = label.partition("/")
    if not region:
        return "自定义服务不估价", None
    slot = REGIONS.index(region)
    if not row["metered"]:
        return f"用量未知（{row['missing']} 次未返回可用读数）", None
    if model in TOKENS:
        a, b = TOKENS[model][slot]
        fee = (a * row["input"] + b * row["output"]) / 1_000_000
        detail = f"输入 {row['input']:,} / 输出 {row['output']:,} Token · 每百万 ¥{a:g} / ¥{b:g}"
    else:
        rate = SECONDS[model][slot]
        fee = row["seconds"] * rate
        detail = f"计费时长 {row['seconds']:,} 秒 · ¥{rate:g}/秒"
    if row["missing"]:
        detail += f" · 另有 {row['missing']} 次用量未知"
    return f"{detail} · 约 ¥{fee:.8f}", fee


def overview():
    today = date.today()
    try:
        data, _ = _read()
    except (ValueError, OSError):
        return ["统计暂不可用"]
    counts = {}
    for day, labels in data.items():
        counts[date.fromisoformat(day)] = sum(r.get("dispatched", 0) + r.get("success", 0) + r.get("failed", 0) + r.get("cancelled", 0)
                                            for r in labels.values())
    lines = []
    for span, title in (("today", "今日"), ("week", "本周"), ("month", "本月"), ("all", "累计")):
        start, end = _period(dict(span=span), today)
        lines.append(f"{title}  {sum(n for d, n in counts.items() if start <= d <= end)} 次")
    lines.append("近七日  " + " → ".join(str(counts.get(today-timedelta(days=i), 0)) for i in reversed(range(7))))
    return lines


def report(values, today=None):
    start, end = _period(values, today or date.today())
    with _LOCK:
        try:
            data, _ = _read()
        except (ValueError, RecursionError, OSError):
            raise ValueError("无法读取听写统计，请检查文件、权限与格式。") from None
    groups = defaultdict(Counter)
    total = Counter()
    for day, rows in data.items():
        if start.isoformat() <= day <= end.isoformat():
            for label, counts in rows.items():
                groups[label].update(counts)
                total.update(counts)
    period = f"累计至 {end}" if start == date.min else f"{start} 至 {end}"
    if not groups:
        return [period, "该范围暂无听写统计。"], []
    def speed(row):
        if not row["success_samples"]:
            return "暂无语速"
        return f"{row['chars'] * 60 * SAMPLE_RATE / row['success_samples']:.1f} 字符/分钟"

    def detail(row):
        count = row["dispatched"] + row["success"] + row["failed"] + row["cancelled"]
        return (f"{count} 次 · 已发出 {row['dispatched']} · 成功 {row['success']} · 失败／未确认 {row['failed']} · 取消 {row['cancelled']} · "
                f"含回退 {row['fallback']} · 录音 {_time(row['samples'])} · {row['chars']:,} 字符")

    summary = [period, detail(total), f"成功录音 {_time(total['success_samples'])} · {speed(total)}"]
    calls, fees = [], []
    for label, row in sorted(groups.items()):
        if row["dispatched"] + row["success"] + row["failed"] + row["cancelled"]:
            name = LOCAL.get(label, MIXED.get(label, label))
            summary.extend([f"{name} · {speed(row)}", detail(row)])
        if row["calls"]:
            usage, fee = _usage(label, row)
            if fee is not None:
                fees.append(fee)
            uploaded = _time(row["uploaded"]) if row["unknown_upload"] < row["calls"] else "未知"
            if row["unknown_upload"]:
                uploaded += f"（{row['unknown_upload']} 次未确认）"
            ok = row["calls"] - row["call_failed"] - row["call_cancelled"]
            calls.extend([f"{label} · {row['calls']} 次请求 · 成功 {ok} · 失败 {row['call_failed']} · "
                          f"取消 {row['call_cancelled']} · 已上传 {uploaded}", usage])
    if calls:
        duration = _time(total["uploaded"]) if total["unknown_upload"] < total["calls"] else "未知"
        if total["unknown_upload"]:
            duration += f"（{total['unknown_upload']} 次未确认）"
        calls.insert(0, f"共 {total['calls']} 次请求 · 已上传 {duration}")
        calls.insert(1, f"已知用量按原价估算 ¥{sum(fees):.8f}" if fees else "无可估价用量")
    return summary, calls or ["该范围没有在线识别请求。"]
