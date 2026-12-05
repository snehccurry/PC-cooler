"""Render PC Cooler's app icon into ``pc_cooler/assets``.

The mark is the snowflake glyph of ``pc_cooler/ui/icons.py`` (read straight from its SVG markup),
drawn white-to-ice on a deep-blue rounded square with a soft cold glow. Every size is painted
natively (not scaled down from the largest), and small sizes use a thicker stroke and skip the
glow so the flake stays readable in a 16 px title bar::

    python tools/make_assets.py                  # icon.png (512) + icon.ico (16–256)
    python tools/make_assets.py --out DIR        # write somewhere else
    python tools/make_assets.py --preview a.png  # also a contact sheet of every size

The ICO holds PNG-compressed frames (supported by Windows Vista and later). Output is
deterministic; re-run after changing the snowflake or the colours.
"""

from __future__ import annotations

import argparse
import os
import struct
import sys
from collections.abc import Sequence
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
DEFAULT_OUT = REPO_ROOT / "pc_cooler" / "assets"

PNG_SIZE = 512
ICO_SIZES: tuple[int, ...] = (16, 20, 24, 32, 40, 48, 64, 128, 256)

BG_TOP = "#1B4C7A"
BG_BOTTOM = "#0A1622"
GLOW = "#5CC8FF"
FLAKE_TOP = "#FFFFFF"
FLAKE_BOTTOM = "#9EE0FF"


def _ensure_app() -> object:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtGui import QGuiApplication

    return QGuiApplication.instance() or QGuiApplication(["make_assets"])


def render(size: int) -> object:
    """The icon at *size* px as a QImage (ARGB32, premultiplied)."""
    from PySide6.QtCore import QByteArray, QPointF, QRectF, Qt
    from PySide6.QtGui import QBrush, QColor, QImage, QLinearGradient, QPainter, QPainterPath, QRadialGradient
    from PySide6.QtSvg import QSvgRenderer

    from pc_cooler.ui import icons

    img = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    small = size <= 24
    inset = 0.0 if small else size * 0.04
    tile = QRectF(inset, inset, size - 2 * inset, size - 2 * inset)
    radius = tile.width() * (0.2 if small else 0.225)
    path = QPainterPath()
    path.addRoundedRect(tile, radius, radius)
    grad = QLinearGradient(tile.topLeft(), tile.bottomLeft())
    grad.setColorAt(0.0, QColor(BG_TOP))
    grad.setColorAt(1.0, QColor(BG_BOTTOM))
    p.fillPath(path, QBrush(grad))
    if not small:
        glow = QRadialGradient(QPointF(tile.center().x(), tile.top() + tile.height() * 0.42), tile.width() * 0.55)
        c0 = QColor(GLOW)
        c0.setAlphaF(0.38)
        c1 = QColor(GLOW)
        c1.setAlphaF(0.0)
        glow.setColorAt(0.0, c0)
        glow.setColorAt(1.0, c1)
        p.save()
        p.setClipPath(path)
        p.fillRect(tile, QBrush(glow))
        p.restore()
        rim = QColor("#FFFFFF")
        rim.setAlphaF(0.10)
        p.setPen(rim)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(tile.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)

    # The snowflake: render the SVG as a mask with a size-dependent stroke, then fill a gradient.
    stroke = 2.6 if size <= 20 else 2.3 if size <= 32 else 2.0 if size <= 64 else 1.8
    doc = icons.svg("snowflake", "#000000").replace('stroke-width="1.8"', f'stroke-width="{stroke}"')
    renderer = QSvgRenderer(QByteArray(doc.encode("utf-8")))
    glyph = tile.width() * (0.80 if small else 0.68)
    mask = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    mask.fill(Qt.GlobalColor.transparent)
    mp = QPainter(mask)
    mp.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    renderer.render(mp, QRectF(tile.center().x() - glyph / 2, tile.center().y() - glyph / 2, glyph, glyph))
    mp.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    fg = QLinearGradient(QPointF(0, tile.top()), QPointF(0, tile.bottom()))
    fg.setColorAt(0.0, QColor(FLAKE_TOP))
    fg.setColorAt(1.0, QColor(FLAKE_BOTTOM))
    mp.fillRect(mask.rect(), QBrush(fg))
    mp.end()
    p.drawImage(0, 0, mask)
    p.end()
    return img


def _png_bytes(img: object) -> bytes:
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice

    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")  # type: ignore[attr-defined]
    buf.close()
    return bytes(data.data())


def build_ico(frames: Sequence[tuple[int, bytes]]) -> bytes:
    """An ICO file from ``(size, png_bytes)`` frames."""
    out = bytearray(struct.pack("<HHH", 0, 1, len(frames)))
    offset = 6 + 16 * len(frames)
    payload = bytearray()
    for size, data in frames:
        dim = 0 if size >= 256 else size
        out += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset + len(payload))
        payload += data
    return bytes(out + payload)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--preview", type=Path, default=None)
    args = parser.parse_args(argv)
    _ensure_app()
    args.out.mkdir(parents=True, exist_ok=True)
    png = render(PNG_SIZE)
    png.save(str(args.out / "icon.png"), "PNG")  # type: ignore[attr-defined]
    frames = [(s, _png_bytes(render(s))) for s in ICO_SIZES]
    (args.out / "icon.ico").write_bytes(build_ico(frames))
    print(f"wrote {args.out / 'icon.png'} and {args.out / 'icon.ico'} ({', '.join(map(str, ICO_SIZES))})")
    if args.preview:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QColor, QImage, QPainter

        width = sum(ICO_SIZES) + 20 * (len(ICO_SIZES) + 1) + 512 // 2 + 20
        sheet = QImage(width, 300, QImage.Format.Format_ARGB32_Premultiplied)
        sheet.fill(QColor("#2B2F36"))
        p = QPainter(sheet)
        x = 20
        for s in ICO_SIZES:
            p.drawImage(x, 150 - s // 2, render(s))  # type: ignore[arg-type]
            x += s + 20
        p.drawImage(x, 22, png.scaled(256, 256, Qt.AspectRatioMode.KeepAspectRatio,  # type: ignore[attr-defined]
                                      Qt.TransformationMode.SmoothTransformation))
        p.end()
        sheet.save(str(args.preview), "PNG")
        print(f"preview: {args.preview}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
