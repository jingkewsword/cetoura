# -*- coding: utf-8 -*-
"""程序图标：运行时画出来，同时可导出 .ico 给 PyInstaller。

图形是鲸尾：一条短主干向上分出两片尾鳍，鳍根宽、鳍尖收，外侧带弧度。
用几何计算生成多边形，不依赖图片资源，任何尺寸都能重画。
"""

from __future__ import annotations

import math
from pathlib import Path

BACKGROUND = (15, 42, 68)       # 深海军蓝
BACKGROUND_REC = (176, 58, 54)  # 录音中
INK = (232, 244, 255)           # 近白

# 以 64 单位为设计基准
FORK = (32.0, 38.0)             # 分叉点
BASE = (32.0, 53.0)             # 尾根
TIPS = ((12.0, 11.0), (52.0, 11.0))
CTRLS = ((9.0, 29.0), (55.0, 29.0))
ROOT_W = 9.6                    # 鳍根宽度
TIP_W = 3.2                     # 鳍尖宽度


def _bezier(p0, c, p1, t: float) -> tuple[float, float]:
    mt = 1.0 - t
    return (mt * mt * p0[0] + 2 * mt * t * c[0] + t * t * p1[0],
            mt * mt * p0[1] + 2 * mt * t * c[1] + t * t * p1[1])


def _lobe(p0, ctrl, p1, w0: float, w1: float, steps: int = 32) -> list[tuple[float, float]]:
    """沿贝塞尔中心线生成一条根部宽、尖端窄的鳍，返回闭合多边形。"""
    left, right = [], []
    for i in range(steps + 1):
        t = i / steps
        x, y = _bezier(p0, ctrl, p1, t)
        dx = 2 * (1 - t) * (ctrl[0] - p0[0]) + 2 * t * (p1[0] - ctrl[0])
        dy = 2 * (1 - t) * (ctrl[1] - p0[1]) + 2 * t * (p1[1] - ctrl[1])
        length = math.hypot(dx, dy) or 1.0
        nx, ny = -dy / length, dx / length
        half = (w0 * (1 - t) + w1 * t) / 2.0
        left.append((x + nx * half, y + ny * half))
        right.append((x - nx * half, y - ny * half))
    return left + right[::-1]


def make_image(size: int = 64, recording: bool = False):
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    bg = BACKGROUND_REC if recording else BACKGROUND
    d.rounded_rectangle([0, 0, size - 1, size - 1],
                        radius=int(size * 0.24), fill=bg + (255,))

    w = size / 64.0
    ink = INK + (255,)

    def s(pt):
        return (pt[0] * w, pt[1] * w)

    # 主干：尾根到分叉点，末端圆头
    stem_w = ROOT_W * 0.92
    d.line([s(BASE), s(FORK)], fill=ink, width=max(2, int(round(stem_w * w))))
    r = stem_w * w / 2.0
    bx, by = s(BASE)
    d.ellipse([bx - r, by - r, bx + r, by + r], fill=ink)

    # 两片尾鳍
    for tip, ctrl in zip(TIPS, CTRLS):
        poly = _lobe(s(FORK), s(ctrl), s(tip), ROOT_W * w, TIP_W * w)
        d.polygon(poly, fill=ink)
        # 鳍尖补一个圆，避免多边形顶端过尖
        tx, ty = s(tip)
        tr = max(0.6, TIP_W * w / 2.0)
        d.ellipse([tx - tr, ty - tr, tx + tr, ty + tr], fill=ink)
    return img


def write_ico(path: Path) -> None:
    img = make_image(256)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, format="ICO",
             sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])


def write_png(path: Path, size: int = 512) -> None:
    """导出单张 PNG，供 README、仓库头像等使用。"""
    img = make_image(size)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, format="PNG")
