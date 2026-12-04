#!/usr/bin/env python3
"""Draw the dashboard's app icons (the PNG versions of nijasc_tpm/web/favicon.svg).

    python3 tools/make_icons.py

Phones want PNG icons for "Add to home screen"; the project has no image tools, so
this draws them with nothing but the standard library. The picture is the one in
favicon.svg: a dark tile, the white "N" stroke and the green dot.

Run it again only when the icon changes; the PNG files are committed.
"""

import math
import struct
import zlib
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "nijasc_tpm" / "web"
DARK = (24, 24, 27)
WHITE = (250, 250, 250)
GREEN = (74, 222, 128)
STROKE = [(9.0, 21.0), (9.0, 11.0), (16.0, 21.0), (16.0, 11.0)]      # the "N", in the SVG's 32-unit grid
DOT = (23.0, 11.5, 2.2)
SAMPLES = 3                                                          # per pixel and axis, for smooth edges


def _distance(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    length = dx * dx + dy * dy
    t = 0.0 if length == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _colour(u, v, corner, zoom):
    """The colour at (u, v) of the 32-unit grid, or None outside the tile."""
    if corner:
        # a rounded square: outside the corner circles is transparent
        cx = min(max(u, corner), 32 - corner)
        cy = min(max(v, corner), 32 - corner)
        if math.hypot(u - cx, v - cy) > corner:
            return None
    # the drawing, shrunk towards the middle when the icon may be cropped to a circle
    x, y = (u - 16) / zoom + 16, (v - 16) / zoom + 16
    if math.hypot(x - DOT[0], y - DOT[1]) <= DOT[2]:
        return GREEN
    for (ax, ay), (bx, by) in zip(STROKE, STROKE[1:]):
        if _distance(x, y, ax, ay, bx, by) <= 1.3:
            return WHITE
    return DARK


def render(size, corner=8.0, zoom=1.0):
    rows = []
    step = 32.0 / size
    for py in range(size):
        row = bytearray([0])                                         # PNG filter type: none
        for px in range(size):
            red = green = blue = alpha = 0
            for sy in range(SAMPLES):
                for sx in range(SAMPLES):
                    colour = _colour((px + (sx + 0.5) / SAMPLES) * step, (py + (sy + 0.5) / SAMPLES) * step, corner, zoom)
                    if colour is not None:
                        red, green, blue, alpha = red + colour[0], green + colour[1], blue + colour[2], alpha + 1
            if alpha:
                row += bytes((round(red / alpha), round(green / alpha), round(blue / alpha), round(255 * alpha / SAMPLES ** 2)))
            else:
                row += b"\x00\x00\x00\x00"
        rows.append(bytes(row))
    return png(size, b"".join(rows))


def png(size, raw):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)       # 8 bits per channel, RGBA
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")


ICONS = {
    "icon-192.png": dict(size=192),
    "icon-512.png": dict(size=512),
    # may be cropped to any shape by the phone: no corners of its own, drawing kept in the middle
    "icon-maskable-512.png": dict(size=512, corner=0.0, zoom=0.72),
    # iOS rounds the corners itself and shows transparency as black
    "apple-touch-icon.png": dict(size=180, corner=0.0, zoom=0.86),
}


def main():
    for name, options in ICONS.items():
        data = render(**options)
        (WEB / name).write_bytes(data)
        print("%-24s %6d bytes" % (name, len(data)))


if __name__ == "__main__":
    main()
