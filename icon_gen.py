"""Pure-Python multi-size Windows .ico generator for the RF Gate Phone app."""

from __future__ import annotations

import math
import struct
import zlib
from pathlib import Path


def _encode_png(width: int, height: int, rgba_pixels: bytearray) -> bytes:
    """Encode an RGBA pixel buffer as a PNG byte stream."""
    raw = bytearray()
    stride = width * 4
    for y in range(height):
        raw.append(0)  # filter type 0
        start = y * stride
        raw.extend(rgba_pixels[start : start + stride])

    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(raw), level=9)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def _blend(buf: bytearray, w: int, h: int, x: int, y: int, r: int, g: int, b: int, a: int) -> None:
    if not (0 <= x < w and 0 <= y < h) or a <= 0:
        return
    idx = (y * w + x) * 4
    sa = a / 255.0
    da = buf[idx + 3] / 255.0
    out_a = sa + da * (1.0 - sa)
    if out_a <= 0:
        return
    buf[idx] = int((r * sa + buf[idx] * da * (1.0 - sa)) / out_a)
    buf[idx + 1] = int((g * sa + buf[idx + 1] * da * (1.0 - sa)) / out_a)
    buf[idx + 2] = int((b * sa + buf[idx + 2] * da * (1.0 - sa)) / out_a)
    buf[idx + 3] = int(out_a * 255)


def _draw_rounded_rect(
    buf: bytearray,
    w: int,
    h: int,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    radius: float,
    color: tuple[int, int, int, int],
) -> None:
    r, g, b, a = color
    for y in range(max(0, int(y0) - 1), min(h, int(y1) + 2)):
        for x in range(max(0, int(x0) - 1), min(w, int(x1) + 2)):
            cx = min(max(x + 0.5, x0 + radius), x1 - radius)
            cy = min(max(y + 0.5, y0 + radius), y1 - radius)
            dx = (x + 0.5) - cx
            dy = (y + 0.5) - cy
            dist = math.hypot(dx, dy) - radius
            if dist <= 0.5:
                cov = max(0.0, min(1.0, 0.5 - dist))
                _blend(buf, w, h, x, y, r, g, b, int(a * cov))


def render_icon_png(size: int) -> bytes:
    """Render a crisp smartphone + RF wave + gate emblem at the given square size."""
    buf = bytearray(size * size * 4)
    s = float(size)

    # Phone outer titanium body
    _draw_rounded_rect(buf, size, size, s * 0.20, s * 0.06, s * 0.80, s * 0.94, s * 0.11, (38, 49, 71, 255))
    # Phone inner OLED screen
    _draw_rounded_rect(buf, size, size, s * 0.25, s * 0.11, s * 0.75, s * 0.89, s * 0.08, (11, 18, 32, 255))
    # Dynamic Island notch
    _draw_rounded_rect(buf, size, size, s * 0.41, s * 0.14, s * 0.59, s * 0.18, s * 0.02, (3, 7, 18, 255))

    # Gate pillars + sliding gate inside screen
    _draw_rounded_rect(buf, size, size, s * 0.30, s * 0.52, s * 0.35, s * 0.76, s * 0.01, (100, 116, 139, 255))
    _draw_rounded_rect(buf, size, size, s * 0.65, s * 0.52, s * 0.70, s * 0.76, s * 0.01, (100, 116, 139, 255))
    _draw_rounded_rect(buf, size, size, s * 0.35, s * 0.58, s * 0.65, s * 0.75, s * 0.01, (16, 185, 129, 255))

    # Glowing RF signal arcs above gate
    cx, cy = s * 0.50, s * 0.44
    for y in range(size):
        for x in range(size):
            dx = (x + 0.5) - cx
            dy = (y + 0.5) - cy
            dist = math.hypot(dx, dy)
            angle = math.atan2(dy, dx)
            # Center emitter dot
            if dist <= s * 0.032:
                _blend(buf, size, size, x, y, 56, 189, 248, 255)
            # Upward arcs
            elif -2.45 <= angle <= -0.69:
                for arc_r in (s * 0.085, s * 0.145, s * 0.205):
                    thickness = max(1.0, s * 0.018)
                    delta = abs(dist - arc_r)
                    if delta < thickness:
                        alpha = int(255 * (1.0 - delta / thickness))
                        _blend(buf, size, size, x, y, 56, 189, 248, alpha)

    return _encode_png(size, size, buf)


def write_ico(output_path: Path, sizes: tuple[int, ...] = (16, 32, 48, 64, 128, 256)) -> Path:
    """Generate a multi-resolution Windows .ico file using PNG-encoded frames."""
    images = [(sz, render_icon_png(sz)) for sz in sizes]
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries = bytearray()
    payload = bytearray()

    for sz, png_bytes in images:
        dim = 0 if sz >= 256 else sz
        entries.extend(struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(png_bytes), offset))
        payload.extend(png_bytes)
        offset += len(png_bytes)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(header + bytes(entries) + bytes(payload))
    return output_path


if __name__ == "__main__":
    target = Path(__file__).with_name("app.ico")
    write_ico(target)
    print(f"Generated {target}")
