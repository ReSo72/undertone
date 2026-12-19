"""Draw the app icons (two crossed spike-tape strips on stage black). Dev-only; needs Pillow."""
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parents[1] / "src" / "undertone" / "web" / "static" / "icons"
BG, YELLOW, PINK = (19, 19, 22), (255, 210, 63), (255, 92, 138)


def strip(size, color, angle, scale, dx=0.0, dy=0.0):
    # Off-centre and at unequal angles, so the mark reads as two pieces of tape, not an X.
    s = size * 4
    layer = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    w, h = s * 0.8 * scale, s * 0.2 * scale
    x0, y0 = (s - w) / 2, (s - h) / 2
    d.rounded_rectangle([x0, y0, x0 + w, y0 + h], radius=s * 0.012, fill=color + (255,))
    layer = layer.rotate(angle, resample=Image.BICUBIC, center=(s / 2, s / 2), translate=(dx * s * scale, dy * s * scale))
    return layer.resize((size, size), Image.LANCZOS)


def icon(size, scale=1.0, rounded=True):
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    bg = Image.new("RGBA", (size * 4, size * 4), (0, 0, 0, 0))
    ImageDraw.Draw(bg).rounded_rectangle([0, 0, size * 4 - 1, size * 4 - 1], radius=size * 4 * (0.22 if rounded else 0), fill=BG + (255,))
    img.alpha_composite(bg.resize((size, size), Image.LANCZOS))
    img.alpha_composite(strip(size, YELLOW, 18, scale, dx=0.0, dy=-0.1))
    img.alpha_composite(strip(size, PINK, -42, scale, dx=0.0, dy=0.1))
    return img


OUT.mkdir(parents=True, exist_ok=True)
icon(192).save(OUT / "icon-192.png")
icon(512).save(OUT / "icon-512.png")
icon(512, scale=0.72, rounded=False).save(OUT / "icon-maskable-512.png")
icon(180, rounded=False).convert("RGB").save(OUT / "apple-touch-icon.png")
(OUT / "icon.svg").write_text(
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" rx="7" fill="#131316"/>'
    '<rect x="3.2" y="9.6" width="25.6" height="6.4" rx=".6" fill="#ffd23f" transform="rotate(-18 16 12.8)"/>'
    '<rect x="3.2" y="16" width="25.6" height="6.4" rx=".6" fill="#ff5c8a" transform="rotate(42 16 19.2)"/></svg>\n',
    encoding="utf-8")
print("icons written to", OUT)
