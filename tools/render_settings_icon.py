"""Generate the settings artwork from app/icon.py. Run with Python and Pillow."""

from pathlib import Path
import sys

from PIL import Image, ImageChops

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app import icon


OUTPUT = ROOT / "assets" / "settings"
SCALES = (100, 125, 150, 175, 200, 225, 250, 275, 300, 350, 400)


def pixels(*dips):
    # Round positive physical sizes like Rust f32::round (34 × 1.25 = 43).
    return sorted({(dip * scale + 50) // 100 for dip in dips for scale in SCALES})


def svg():
    """Preserve the original variable-width fin outlines, including the round tips."""
    bg = bytes(icon.BACKGROUND).hex()
    ink = bytes(icon.INK).hex()
    x, y = icon.BASE
    r = icon.ROOT_W * 0.92 / 2
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="64" height="64">',
        f'  <rect width="64" height="64" rx="{64 * 0.24:g}" fill="#{bg}"/>',
        f'  <g fill="#{ink}">',
        f'    <path d="M{x-r:g} {icon.FORK[1]:g} H{x+r:g} V{y:g} A{r:g} {r:g} 0 0 1 {x-r:g} {y:g} Z"/>',
    ]
    for tip, ctrl in zip(icon.TIPS, icon.CTRLS):
        outline = icon._lobe(icon.FORK, ctrl, tip, icon.ROOT_W, icon.TIP_W)
        points = " L".join(f"{x:.5f} {y:.5f}" for x, y in outline)
        parts.append(f'    <path d="M{points} Z"/>')
        parts.append(f'    <circle cx="{tip[0]:g}" cy="{tip[1]:g}" r="{icon.TIP_W / 2:g}"/>')
    return "\n".join([*parts, "  </g>", "</svg>", ""])


def render(sizes):
    # Supersample once. Filtering the two coverage masks separately keeps the
    # original ink and background colors, even at translucent corners.
    source = icon.make_image(4096)
    alpha = source.getchannel("A")
    tail = source.getchannel("R").point(lambda red: 255 if red == icon.INK[0] else 0)
    del source
    # Eliminate the half-pixel raster bias of ImageDraw's inclusive coordinates.
    tail = ImageChops.add(tail, tail.transpose(Image.Transpose.FLIP_LEFT_RIGHT), scale=2)
    frames = {}
    for side in sizes:
        size = (side, side)
        image = Image.new("RGB", size, icon.BACKGROUND)
        # A nonnegative kernel avoids bright rings around the thin, high-contrast fins.
        image.paste(icon.INK, (0, 0, side, side), tail.resize(size, Image.Resampling.HAMMING))
        image.putalpha(alpha.resize(size, Image.Resampling.HAMMING))
        frames[side] = image
    return frames


def main():
    png = pixels(34, 80)
    ico = [*pixels(16, 32), 192, 256]
    frames = render(sorted(set(png + ico)))
    OUTPUT.mkdir(parents=True, exist_ok=True)
    (OUTPUT / "whale.svg").write_text(svg(), encoding="utf-8", newline="\n")
    for side in png:
        frames[side].save(OUTPUT / f"whale-{side}.png")
    frames[256].save(
        OUTPUT / "whale.ico",
        sizes=[frames[n].size for n in ico],
        append_images=[frames[n] for n in ico if n != 256],
    )


if __name__ == "__main__":
    main()
