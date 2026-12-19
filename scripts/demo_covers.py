"""Generated cover art for the demo library: abstract square images, no real artwork.

Pure Python (zlib + a tiny PNG writer), so the demo needs no image library. Each cover is built from
the song's mood colours with one of a few simple layouts (sunset, colour fields, rings, split,
overlapping orbs, arches), picked and varied from a seed, so a library page looks like a shelf of
real but invented records.
"""
from __future__ import annotations

import colorsys
import math
import random
import struct
import zlib

MOOD_COLORS = {
    "sadness": "#4d7cff", "heartbreak": "#ec3a6e", "longing": "#9b6bff", "nostalgia": "#d9a441",
    "loneliness": "#7f9db0", "love": "#ff5c8a", "romance": "#ff9fbf", "happiness": "#ffd23f",
    "hope": "#7bd88f", "empowerment": "#ff7a1a", "anger": "#ff4433", "party": "#14d4d4",
    "calm": "#8fd3c1", "spiritual": "#efe2bf", "patriotic": "#2fbf71",
}
STYLES = ("sunset", "fields", "rings", "split", "orbs", "arches")


# ------------------------------------------------------------------ PNG
def png_bytes(rows: list[bytearray], size: int) -> bytes:
    """An 8-bit RGB PNG with only IHDR, IDAT and IEND (no metadata chunks)."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    raw = bytearray()
    prev = bytearray(size * 3)
    for row in rows:  # "Up" filter: gradients and flat fields compress well
        raw.append(2)
        raw += bytes((a - b) & 0xFF for a, b in zip(row, prev))
        prev = row
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b"")


# --------------------------------------------------------------- colours
def hex_rgb(h: str) -> tuple[float, float, float]:
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))


def mix(a, b, t):
    return tuple(x + (y - x) * t for x, y in zip(a, b))


def shift(c, dh=0.0, ds=1.0, dv=1.0):
    h, s, v = colorsys.rgb_to_hsv(*c)
    return colorsys.hsv_to_rgb((h + dh) % 1, max(0, min(1, s * ds)), max(0, min(1, v * dv)))


def b3(c) -> bytes:
    return bytes(max(0, min(255, round(x * 255))) for x in c)


class Canvas:
    def __init__(self, size: int):
        self.n = size
        self.rows = [bytearray(size * 3) for _ in range(size)]

    def gradient(self, c0, c1, direction: str):
        """Two-colour background: 'diag', 'anti', 'down' or 'across'."""
        n = self.n
        steps = 2 * n if direction in ("diag", "anti") else n
        g = b"".join(b3(mix(c0, c1, i / (steps - 1))) for i in range(steps))
        for y in range(n):
            if direction == "diag":
                self.rows[y][:] = g[3 * y:3 * (y + n)]
            elif direction == "anti":
                k = n - 1 - y
                self.rows[y][:] = g[3 * k:3 * (k + n)]
            elif direction == "across":
                self.rows[y][:] = g
            else:
                self.rows[y][:] = g[3 * y:3 * y + 3] * n

    def span(self, y: int, x0: float, x1: float, col, alpha: float = 1.0):
        """Fill row y from x0 to x1 (floats), blending the partly covered end pixels."""
        if y < 0 or y >= self.n or x1 <= x0:
            return
        n, row = self.n, self.rows[y]
        x0c, x1c = max(0.0, x0), min(float(n), x1)
        if x1c <= x0c:
            return
        cb = b3(col)
        a, b = math.ceil(x0c), math.floor(x1c)
        if a > b:  # inside one pixel
            self._blend(row, int(x0c), col, (x1c - x0c) * alpha)
            return
        if alpha >= 1.0:
            row[3 * a:3 * b] = cb * (b - a)
        else:
            for x in range(a, b):
                self._blend(row, x, col, alpha)
        if a - x0c > 0 and a - 1 >= 0:
            self._blend(row, a - 1, col, (a - x0c) * alpha)
        if x1c - b > 0 and b < n:
            self._blend(row, b, col, (x1c - b) * alpha)

    @staticmethod
    def _blend(row, x, col, a):
        if a <= 0:
            return
        a = min(1.0, a)
        i = 3 * x
        for k in range(3):
            row[i + k] = max(0, min(255, round(row[i + k] * (1 - a) + col[k] * 255 * a)))

    def circle(self, cx, cy, r, col, alpha=1.0, clip=None, col_bottom=None):
        """A disc; ``clip(y) -> bool`` skips rows; ``col_bottom`` gives it a vertical gradient."""
        for y in range(max(0, int(cy - r - 1)), min(self.n, int(cy + r + 2))):
            dy = y + 0.5 - cy
            if abs(dy) >= r or (clip and clip(y)):
                continue
            dx = math.sqrt(r * r - dy * dy)
            c = mix(col, col_bottom, (dy + r) / (2 * r)) if col_bottom else col
            edge = min(1.0, r - abs(dy))  # soften the very top and bottom rows
            self.span(y, cx - dx, cx + dx, c, alpha * edge)

    def ring(self, cx, cy, r_out, r_in, col, alpha=1.0, upper_only=False):
        for y in range(max(0, int(cy - r_out - 1)), min(self.n, int(cy + r_out + 2))):
            dy = y + 0.5 - cy
            if abs(dy) >= r_out or (upper_only and dy > 0):
                continue
            dxo = math.sqrt(r_out * r_out - dy * dy)
            if abs(dy) < r_in:
                dxi = math.sqrt(r_in * r_in - dy * dy)
                self.span(y, cx - dxo, cx - dxi, col, alpha)
                self.span(y, cx + dxi, cx + dxo, col, alpha)
            else:
                self.span(y, cx - dxo, cx + dxo, col, alpha)

    def rect(self, x0, y0, x1, y1, col, alpha=1.0):
        for y in range(max(0, int(y0)), min(self.n, math.ceil(y1))):
            cover = min(y + 1, y1) - max(y, y0)
            self.span(y, x0, x1, col, alpha * max(0.0, min(1.0, cover)))

    def grain(self, rng, amount=6):
        """A faint print texture so flat fields don't look digital."""
        n = self.n
        for row in self.rows:
            for x in range(0, n * 3, 3):
                d = rng.randint(-amount, amount)
                for k in range(3):
                    v = row[x + k] + d
                    row[x + k] = 0 if v < 0 else 255 if v > 255 else v


# ------------------------------------------------------------------ cover
def palette(moods: list[str], rng: random.Random):
    base = hex_rgb(MOOD_COLORS.get(moods[0], "#7f9db0"))
    second = hex_rgb(MOOD_COLORS.get(moods[1] if len(moods) > 1 else moods[0], "#7f9db0"))
    dh = rng.uniform(-0.035, 0.035)
    base, second = shift(base, dh, rng.uniform(0.75, 1.0)), shift(second, -dh, rng.uniform(0.7, 1.0))
    night = (0.05, 0.05, 0.09)
    paper = (0.95, 0.93, 0.88)
    return {
        "base": base, "second": second,
        "deep": mix(base, night, rng.uniform(0.62, 0.8)), "deep2": mix(second, night, rng.uniform(0.55, 0.75)),
        "light": mix(base, paper, rng.uniform(0.4, 0.6)), "paper": mix(paper, second, rng.uniform(0.05, 0.15)),
        "night": mix(night, base, 0.12),
    }


def render(size: int, moods: list[str], seed: int, style: str | None = None) -> bytes:
    """One cover as PNG bytes. The same seed gives the same picture at any size."""
    rng = random.Random(seed)
    p = palette(moods, rng)
    style = style or STYLES[rng.randrange(len(STYLES))]
    light_bg = rng.random() < 0.3
    c = Canvas(size)
    n = size
    if style == "sunset":
        c.gradient(p["deep"], p["deep2"], "down")
        cx, cy, r = n * rng.uniform(0.4, 0.6), n * rng.uniform(0.5, 0.6), n * rng.uniform(0.26, 0.34)
        gaps = [cy + r * k for k in (0.15, 0.38, 0.58, 0.76)]
        widths = [n * w for w in (0.012, 0.022, 0.032, 0.042)]
        clip = lambda y: any(g <= y < g + w for g, w in zip(gaps, widths))
        c.circle(cx, cy, r, p["light"], col_bottom=p["base"], clip=clip)
        c.rect(0, n * 0.82, n, n, p["night"], 0.85)
    elif style == "fields":
        bg = p["paper"] if light_bg else p["night"]
        c.gradient(bg, mix(bg, p["base"], 0.12), "down")
        m = n * 0.1
        cols = [p["base"], p["second"], p["deep"] if light_bg else p["light"]]
        rng.shuffle(cols)
        a = rng.uniform(0.22, 0.45)
        cuts = [a, rng.uniform(a + 0.2, 0.8)]
        ys = [m, m + (n - 2 * m) * cuts[0], m + (n - 2 * m) * cuts[1], n - m]
        for i in range(3):
            c.rect(m, ys[i] + (n * 0.012 if i else 0), n - m, ys[i + 1], cols[i], 0.92)
    elif style == "rings":
        c.gradient(p["night"], p["deep"], rng.choice(["diag", "anti"]))
        cx, cy = n * rng.choice([0.3, 0.7]), n * rng.choice([0.3, 0.72])
        step = n * rng.uniform(0.06, 0.085)
        cols = [p["base"], p["light"], p["second"]]
        for i in range(9, 0, -1):
            c.ring(cx, cy, step * i, step * i - step * 0.5, cols[i % 3], 0.9)
        c.circle(cx, cy, step * 0.5, p["light"])
    elif style == "split":
        c.gradient(p["base"], p["deep"], "anti")
        k = rng.uniform(0.35, 0.65)
        for y in range(n):
            x0 = n * k + (y - n / 2) * 0.9
            c.span(y, x0, n, p["deep2"], 0.95)
        c.circle(n * rng.uniform(0.6, 0.75), n * rng.uniform(0.25, 0.4), n * rng.uniform(0.08, 0.13), p["paper"])
        c.rect(n * 0.1, n * 0.86, n * 0.42, n * 0.875, p["paper"], 0.8)
    elif style == "orbs":
        bg = p["paper"] if light_bg else p["night"]
        c.gradient(bg, mix(bg, p["second"], 0.18), "diag")
        for col in (p["second"], p["base"], p["light"] if not light_bg else p["deep"]):
            c.circle(n * rng.uniform(0.28, 0.72), n * rng.uniform(0.28, 0.72), n * rng.uniform(0.16, 0.3), col, 0.72)
    else:  # arches
        bg = p["paper"] if light_bg else p["deep"]
        c.gradient(bg, mix(bg, p["base"], 0.15), "down")
        cx, cy = n * 0.5, n * 0.88
        band = n * 0.075
        cols = [p["base"], p["second"], p["night"] if light_bg else p["light"], p["deep2"]]
        for i in range(5, 0, -1):
            c.ring(cx, cy, band * (i + 0.6), band * (i - 0.4) if i > 1 else 0, cols[i % 4], 1.0, upper_only=True)
        c.rect(0, cy, n, n, bg)
    c.grain(random.Random(seed ^ 0x5EED), 2 if n <= 64 else 3)
    return png_bytes(c.rows, n)


if __name__ == "__main__":  # quick look: python scripts/demo_covers.py out_dir
    import sys
    from pathlib import Path
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "covers-preview")
    out.mkdir(parents=True, exist_ok=True)
    moods = list(MOOD_COLORS)
    for i, style in enumerate(STYLES * 3):
        (out / f"{i:02d}-{style}.png").write_bytes(render(300, [moods[i % 15], moods[(i * 7 + 3) % 15]], 1000 + i, style))
