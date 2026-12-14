"""离屏回归。只调用绘制和像素转换，不创建窗口或发送输入。"""

import statistics
import time
import unittest
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

from app.overlay import Overlay
from app.pillwin import BTN_R, H, MARGIN, PAD, PillWindow


def make_pill():
    with patch("app.pillwin.winutil.active_work_area", return_value=(0, 0, 1920, 1080)):
        return PillWindow({})


def viewport(frame, width):
    x = PAD + 2 * BTN_R + 10 + MARGIN
    return frame.crop((x, MARGIN, x + width, MARGIN + H))


def settle(p, start=1.):
    for i in range(36):
        frame = p._render_frame(start + i/60)
    return frame


class TestPillMotion(unittest.TestCase):
    def test_scroll_moves_visible_pixels_without_resizing(self):
        for count in (10, 60):  # 第二组追加时需要丢弃字形缓存开头
            p = make_pill()
            text = "窗前明月光" * count
            p.set_text(text)
            before = settle(p)
            p.set_text(text + "新")
            first = p._render_frame(2.)
            self.assertEqual(viewport(before, 600), viewport(first, 600))
            offsets = []
            for i in range(21):
                frame = p._render_frame(2. + i/60)
                self.assertEqual(frame.size, before.size)
                # 从实际图像匹配偏移，避免只断言插值变量、漏掉整字截断。
                # 排除靠近圆角的固定阴影，比较中间不随窗口变化的区域。
                strip = viewport(frame, 400).crop((20, 0, 400, H))
                original = viewport(before, 430)
                shifts = [dx for dx in range(21) if strip == original.crop((20+dx, 0, dx+400, H))]
                self.assertTrue(shifts, (count, i))
                offsets.append(shifts[0])
            self.assertEqual(offsets, sorted(offsets))
            self.assertGreater(len(set(offsets)), 7)
            self.assertLessEqual(max(b-a for a, b in zip(offsets, offsets[1:])), 3)
            self.assertEqual(offsets[-1], round(p._font.getlength("新")))

    def test_same_elapsed_time_at_different_frame_rates(self):
        positions = []
        for intervals in ([.01]*12, [.04]*3, [.013, .024, .041, .042], [.12]):
            p = make_pill()
            p.set_text("测量" * 25)
            settle(p)
            p.set_text(p._text + "速度")
            t = 2.
            p._render_frame(t)
            for seconds in intervals:
                t += seconds
                p._render_frame(t)
            positions.append(p._scroll)
        self.assertLess(max(positions) - min(positions), .001)

    def test_revisions_final_and_cancel(self):
        p = make_pill()
        line = "流式识别" * 15
        p.set_text(line)
        settle(p)
        for i, tail in enumerate(("修正", "修正草稿", "修正草", "修订")):
            p.set_text(line + tail)
            p._render_frame(2 + i*.04)
        final = line + "最终内容"
        p.show_confirm(final)
        frame = settle(p, 3.)
        fresh = make_pill()
        fresh.show_confirm(final)
        self.assertEqual(frame, settle(fresh))
        self.assertEqual(p._text, final)
        self.assertEqual(p._scroll, p._destination)
        p.hide_now()
        settle(p, 4.)
        self.assertFalse(p.is_visible())
        p.set_text("新会话")
        settle(p, 5.)
        self.assertEqual(p._scroll, 0.)
        self.assertLess(p._width, 240)

    def test_notice_preserves_both_reason_and_shortcut(self):
        p = make_pill()
        p._area = (0, 0, 560, 900)
        p.set_text("上一段内容" * 50)
        settle(p)
        message = "只读窗口，已复制，请按 Ctrl+V 粘贴"
        with patch("app.pillwin.time.monotonic", return_value=2.):
            p.flash(message)
            p.hide_after(3.5)
        frame = settle(p, 2.)
        self.assertEqual(p._hide_at, 5.5)
        self.assertLessEqual(frame.width, 560)
        expected = Image.new("L", p._label.size)
        ImageDraw.Draw(expected).text((0, H//2), message, font=p._font, fill=255, anchor="lm")
        self.assertGreaterEqual(p._label.width, p._font.getlength(message))
        self.assertEqual(p._label, expected)
        self.assertEqual(p._scroll, 0.)

    def test_success_deadline_includes_fade_and_can_be_replaced(self):
        p = make_pill()
        p.show_busy()
        settle(p)
        for t in (2., 3.):
            with patch("app.pillwin.time.monotonic", return_value=t):
                p.set_text("识别结果" * 20 + "完成", state="idle")
                p.hide_after(.15)
            first = p._render_frame(t)
            room = p._width - (PAD + 2 * BTN_R + 10) * 2
            # 展开时右端的最后一个字必须与展开后相同。
            last = viewport(first, room).crop((room - 19, 0, room, H))
            final = make_pill()
            final.set_text(p._text, state="idle")
            stable = viewport(settle(final), final._max_text_width() + 2)
            self.assertEqual(last.crop((0, 12, 19, 42)), stable.crop((stable.width-19, 12, stable.width, 42)))
            for i in range(1, 7):
                p._render_frame(t + i/60)
            self.assertTrue(p.is_visible())
            self.assertTrue(0 < p._alpha < 1)
            if t == 3.:
                p.set_text("下一段")
            p._render_frame(t + .15)
            self.assertEqual(p.is_visible(), t == 3.)

    def test_premultiplied_bgra(self):
        img = Image.new("RGBA", (1, 1), (100, 120, 130, 127))
        self.assertEqual(PillWindow._pixels(img), bytes([65, 60, 50, 127]))

    def test_tk_fallback_wraps_notice_and_respects_short_deadline(self):
        with patch("app.overlay.winutil.active_work_area", return_value=(0, 0, 480, 900)):
            overlay = Overlay(Mock(), {})
        overlay.win, overlay.canvas = Mock(), Mock()
        overlay._font, overlay._font_small = Mock(), Mock()
        overlay._font.measure.return_value = 310
        message = "焦点已变，已复制，请按 Ctrl+V 粘贴"
        overlay.flash(message)
        options = overlay.canvas.create_text.call_args.kwargs
        self.assertEqual(options["text"], message)
        self.assertEqual(options["width"], 240)
        self.assertIs(options["font"], overlay._font_small)
        overlay.hide_after(.15)
        overlay.win.after.assert_called_with(150, overlay.hide_now)


def benchmark():
    """python -m tests.test_pill_motion，含每六帧更新文字及每帧转换 BGRA 的开销。"""
    p = make_pill()
    p.set_text("这是连续听写的离屏测试" * 100)
    settle(p)
    samples = []
    for i in range(600):
        start = time.perf_counter()
        if not i % 6:
            p.set_text(p._text + "续")
        p._pixels(p._render_frame(2. + i/60))
        samples.append((time.perf_counter() - start) * 1000)
    print(f"600 frames (ms): median={statistics.median(samples):.3f} "
          f"p95={statistics.quantiles(samples, n=100)[94]:.3f} max={max(samples):.3f}")


if __name__ == "__main__":
    benchmark()
    unittest.main()
