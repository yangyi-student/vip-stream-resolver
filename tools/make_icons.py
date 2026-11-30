# Copyright (c) 2026 yangyi-student
# SPDX-License-Identifier: MIT
"""Regenerate app.ico and app.png from assets/icon-source.jpg.

Development-only helper; the runtime does not need Pillow.

    python tools/make_icons.py

Input : assets/icon-source.jpg (square, >=256 px recommended)
Output: app.ico  (16, 24, 32, 48, 64, 128, 256 px, RGBA, rounded corners)
        app.png  (256 x 256 px, RGBA, rounded corners, used by the window icon)
"""
import pathlib
import sys

from PIL import Image, ImageDraw

ROOT = pathlib.Path(__file__).resolve().parents[1]
SOURCE = ROOT / "assets" / "icon-source.jpg"
ICO = ROOT / "app.ico"
PNG = ROOT / "app.png"
SIZES = (16, 24, 32, 48, 64, 128, 256)
CORNER_RATIO = 0.16


def rounded(image, size):
    """Resize with high-quality filtering and apply a rounded-corner alpha mask."""
    scaled = image.resize((size, size), Image.LANCZOS)
    radius = max(1, int(round(size * CORNER_RATIO)))
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size - 1, size - 1), radius=radius, fill=255)
    scaled.putalpha(mask)
    return scaled


def main():
    if not SOURCE.is_file():
        raise SystemExit("missing source artwork: %s" % SOURCE)
    source = Image.open(SOURCE).convert("RGB")
    width, height = source.size
    if width != height:
        side = min(width, height)
        left = (width - side) // 2
        top = (height - side) // 2
        source = source.crop((left, top, left + side, top + side))
    if min(source.size) < 256:
        print("warning: source is %dx%d; upscaling may look soft" % source.size, file=sys.stderr)

    frames = [rounded(source, size) for size in SIZES]
    frames[-1].save(ICO, format="ICO", sizes=[(s, s) for s in SIZES], append_images=frames[:-1])
    frames[-1].save(PNG, format="PNG", optimize=True)
    print("wrote %s (%d bytes, sizes %s)" % (ICO.name, ICO.stat().st_size, ", ".join(map(str, SIZES))))
    print("wrote %s (%d bytes, 256x256)" % (PNG.name, PNG.stat().st_size))


if __name__ == "__main__":
    main()
