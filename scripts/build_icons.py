"""生成 PWA 图标（纯标准库，不依赖 Pillow）：web/icons/*.png

图形：琥珀铜渐变圆角方底 + 白色 ◈（菱形环 + 中心菱形），与前端 favicon 一致。
用法：python scripts/build_icons.py
"""
from __future__ import annotations

import struct
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "web" / "icons"

# 渐变两端（与前端 --brand-grad 同色系）
C0 = (209, 138, 63)   # 左上亮
C1 = (162, 84, 27)    # 右下暗
WHITE = (252, 249, 243)


def _lerp(a, b, t):
    return a + (b - a) * t


def render(size: int, rounded: bool, glyph_scale: float, ss: int = 2) -> bytes:
    """返回 RGBA 原始像素（逐行），2x 超采样抗锯齿。"""
    n = size * ss
    half = n / 2.0
    rr = n * 0.22 if rounded else 0.0
    R = n * 0.34 * glyph_scale      # 外菱形半对角
    stroke = n * 0.058 * glyph_scale
    core = n * 0.105 * glyph_scale  # 中心实心菱形半对角

    rows = []
    for py in range(size):
        row = bytearray()
        for px in range(size):
            acc = [0.0, 0.0, 0.0, 0.0]
            cover = 0
            for sy in range(ss):
                y = py * ss + sy + 0.5
                for sx in range(ss):
                    x = px * ss + sx + 0.5
                    # 圆角矩形判定
                    if rounded:
                        dx = max(abs(x - half) - (half - rr), 0.0)
                        dy = max(abs(y - half) - (half - rr), 0.0)
                        if dx * dx + dy * dy > rr * rr:
                            continue
                    cover += 1
                    t = (x + y) / (2.0 * n)
                    r, g, b = (_lerp(C0[i], C1[i], t) for i in range(3))
                    # 菱形标志：环带（外-内）+ 中心实心
                    d = abs(x - half) + abs(y - half)
                    if (R - stroke) <= d <= R or d <= core:
                        r, g, b = WHITE
                    acc[0] += r
                    acc[1] += g
                    acc[2] += b
            if cover:
                row += bytes((int(acc[0] / cover), int(acc[1] / cover), int(acc[2] / cover),
                              int(round(255 * cover / (ss * ss)))))
            else:
                row += b"\x00\x00\x00\x00" if rounded else bytes((*C1, 0))
        rows.append(bytes(row))
    return b"".join(rows)


def write_png(path: Path, size: int, pixels: bytes) -> None:
    raw = b"".join(b"\x00" + pixels[i * size * 4:(i + 1) * size * 4] for i in range(size))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(raw, 9))
    png += chunk(b"IEND", b"")
    path.write_bytes(png)


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    jobs = [
        ("icon-512.png", 512, True, 1.0),
        ("icon-192.png", 192, True, 1.0),
        ("icon-512-maskable.png", 512, False, 0.74),  # 满版 + 标志收缩进安全区
        ("apple-touch-icon.png", 180, False, 1.0),    # iOS 自己裁圆角，满版不出透明边
    ]
    for name, size, rounded, gs in jobs:
        write_png(OUT_DIR / name, size, render(size, rounded, gs))
        print(f"wrote web/icons/{name}  {size}x{size}")


if __name__ == "__main__":
    main()
