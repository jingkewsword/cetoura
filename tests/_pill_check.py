"""离线渲染胶囊各状态（超采样 + 投影版），并验证热键解析。"""

from app import config as C

from pathlib import Path as _P
_P(".local/screenshots").mkdir(parents=True, exist_ok=True)
from app.hotkeys import parse_combo

from app.pillwin import PillWindow


p = PillWindow(C.load())

p.start_listening()
p.set_level(0.9)
p.set_text("其实我是想要一个这样的")
p._render_frame().save(".local/screenshots/pill-listening.png")

p.set_text("项目速记，整理本周的工作要点，记录接下来的安排。把 DSH 的语音输入插件配置成快捷听写工具。")
p._render_frame().save(".local/screenshots/pill-long.png")

p.show_confirm("其实我是想要一个这样的一个服装，要优雅精致一点的哟。")
p._render_frame().save(".local/screenshots/pill-confirm.png")

p.show_busy()
p._render_frame().save(".local/screenshots/pill-busy.png")

print("=== 热键解析 ===")
for spec in ("right ctrl", "f9", "ctrl+alt+space", "left ctrl+z", "right ctrl+shift"):
    print(f"  {spec!r} -> {parse_combo(spec)}")
print("== render ok ==")