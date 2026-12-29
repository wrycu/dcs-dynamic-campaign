"""The pencil circles the client script's debrief draws round an answer: prints them as the base64 PNGs in
lua/client/campaign_client.lua (HOME.CIRCLES).

    uv run --with pillow python -m tools.pencil_circles
"""
from __future__ import annotations

import base64
import io
import math
import random

from PIL import Image, ImageDraw, ImageFilter

W, H, SCALE = 160, 48, 4
INK = (52, 52, 58)


def circle(seed: int, start: float, turn: float, drift: float) -> Image.Image:
    """One stroke round, a little past where it began, drifting in or out: ``start`` and ``turn`` in degrees."""
    rng = random.Random(seed)
    big = Image.new("L", (W * SCALE, H * SCALE), 0)
    d = ImageDraw.Draw(big)
    wob = [(rng.uniform(-0.02, 0.02), rng.uniform(0, 6.3)) for _ in range(3)]
    steps = 900
    for i in range(steps):
        t = i / steps
        a = math.radians(start + turn * t)
        r = 0.90 + drift * (t - 0.5) + sum(k * math.sin((n + 1) * a + p) for n, (k, p) in enumerate(wob))
        x = W * SCALE / 2 * (1 + r * math.cos(a))
        y = H * SCALE / 2 * (1 + r * math.sin(a))
        w = SCALE * (0.85 + 0.35 * math.sin(a * 1.5 + seed)) * min(1.0, 0.4 + 12 * t, 0.4 + 8 * (1 - t))
        d.ellipse((x - w, y - w, x + w, y + w), fill=int(rng.uniform(170, 235)))
    big = big.filter(ImageFilter.GaussianBlur(1.0)).resize((W, H), Image.Resampling.LANCZOS)
    big = big.point(lambda v: min(255, int(v / 16) * 17))      # few levels: a small file
    out = Image.new("RGBA", (W, H), (*INK, 0))
    out.putalpha(big)
    return out


def png(img: Image.Image) -> bytes:
    f = io.BytesIO()
    img.save(f, "PNG", optimize=True)
    return f.getvalue()


def circles() -> list[bytes]:
    return [png(circle(3, -120, 395, -0.07)), png(circle(11, -60, -385, 0.06))]


if __name__ == "__main__":
    for c in circles():
        print(base64.b64encode(c).decode())
