"""自检：词库匹配、归档写入/轮转、胶囊窗创建。"""

import tempfile
import time
from pathlib import Path

import numpy as np

print("=== 1. 词库匹配 ===")
tmp = Path("_tmp_selftest"); tmp.mkdir(exist_ok=True)
dict_file = tmp / "dict.txt"
dict_file.write_text(
    "迪艾斯艾区=>DSH\n"
    "Luna|lu na\n"
    "魔芋\n"
    "Acme\n"
    "obsidian\n",
    encoding="utf-8",
)
from app.lexicon import Lexicon  # noqa: E402

from pathlib import Path as _P
_P(".local/screenshots").mkdir(parents=True, exist_ok=True)

lex = Lexicon.load(dict_file)
cases = [
    "这个迪艾斯艾区挺好用的",       # 显式替换
    "我觉得露娜这个人不错",         # Luna 的自定义读音 lu na
    "卢娜和露那都来了",             # 读音变体
    "魔宇很好吃",                   # 魔芋 同音
    "打开 Acme 看看",               # 英文词条
    "用 Obsidian 记笔记",           # 英文大小写
    "这句话没有词条",               # 不误伤
]
for c in cases:
    print(f"  {c!r} -> {lex.apply(c)!r}")
print("  glossary:", lex.glossary)

print("=== 2. 归档 ===")
from app.archive import Archive  # noqa: E402


cfg = {"debug_capture": True, "debug_keep": 3}
arc = Archive(tmp, cfg)
for i in range(5):
    samples = (np.random.rand(16000) * 0.1).astype(np.float32)
    arc.save(samples, f"第{i}条测试文本")
    time.sleep(0.02)
count, mb = arc.stats()
print(f"  条数={count}（keep=3 应被轮转为 3），大小={mb:.3f} MB")
manifest = arc.export_manifest()
print("  manifest:", manifest.name if manifest else None,
      "行数=", len(manifest.read_text(encoding="utf-8").splitlines()) if manifest else 0)
print("  清空:", arc.purge(), "条后 stats=", arc.stats())

print("=== 3. 胶囊窗创建（分层窗口）===")
from app.pillwin import PillWindow  # noqa: E402


pill = PillWindow({})
ok = pill.start()
print("  start():", ok, "hwnd:", pill._hwnd)
if ok:
    pill.start_listening()
    pill.set_level(0.8)
    pill.set_text("分层窗口测试")
    time.sleep(0.6)
    img = pill._render_frame()
    img.save(".local/screenshots/pill-live.png")
    print("  帧已渲染:", img.size)
    pill.hide_now()
    time.sleep(0.2)
    pill.destroy()
print("DONE")

