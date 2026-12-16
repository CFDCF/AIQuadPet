"""Render the vertical (9:16) TikTok short for AI Quad Pet.

Usage (from the project root, after `python promo/make_short_voice.py`):
    python promo/make_short.py            # -> promo/out/AIQuadPet_short.mp4
    python promo/make_short.py --stills   # one still per beat -> promo/build/short/still_<id>.png

Layout keeps TikTok's UI safe zones clear: nothing important in the top 180 px, the
bottom 380 px (caption/description area) or the right 150 px (like/comment buttons).
"""
from __future__ import annotations

import dataclasses
import json
import math
import random
import subprocess
import sys
import wave
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import make_promo as mp  # noqa: E402  (reuses the real renderer helpers)
from make_promo import (  # noqa: E402
    BRANDS, CUT, DEMO, back_out, bubble_card, clamp, ease_in_out, ease_out, font, scaled, seg, sprite, with_alpha,
)
from renderer import LAYOUT_STYLES, render_pet_composite  # noqa: E402
from short_script import BEATS  # noqa: E402

W, H, FPS = 1080, 1920, 30
SRC = HERE / "build" / "short"
OUT = HERE / "out"
GAP = 0.12          # silence between beats: keep it tight
LEAD = 0.08         # voice starts right after the cut
SAFE_TOP, SAFE_BOTTOM, SAFE_RIGHT = 180, 380, 150
CX = W / 2   # everything is centred horizontally
CAP_Y = 1400

ACCENT = (255, 214, 64)     # caption highlight
PINK = (255, 110, 170)
RED = (255, 84, 84)
WHITE = (255, 255, 255)


# ------------------------------------------------------------------ background & helpers

# Per-beat colour themes: (gradient top, gradient bottom, glow 1, glow 2)
THEMES = {
    "hook": ((92, 18, 40), (16, 6, 18), (255, 70, 90), (255, 150, 60)),
    "pet": ((60, 30, 120), (10, 8, 30), (160, 110, 255), (255, 110, 190)),
    "brands": ((20, 40, 112), (6, 10, 30), (80, 140, 255), (120, 220, 255)),
    "rings": ((10, 70, 92), (6, 14, 26), (60, 220, 200), (120, 170, 255)),
    "card": ((40, 32, 100), (8, 8, 26), (110, 130, 255), (210, 120, 255)),
    "montage": ((84, 22, 100), (12, 6, 28), (255, 90, 200), (90, 200, 255)),
    "mood": ((96, 46, 76), (16, 10, 24), (255, 170, 90), (120, 170, 255)),
    "cta": ((96, 66, 16), (16, 10, 8), (255, 200, 60), (255, 110, 170)),
}


@lru_cache(maxsize=16)
def gradient(theme: str) -> Image.Image:
    top_, bot_, *_ = THEMES[theme]
    y = np.linspace(0, 1, H)[:, None, None]
    top, bot = np.array(top_, float), np.array(bot_, float)
    arr = (top + (bot - top) * y ** 0.8) * np.ones((1, W, 1))
    return Image.fromarray(arr.astype(np.uint8), "RGB").convert("RGBA")


@lru_cache(maxsize=64)
def blob(color: tuple, r: int, a: int) -> Image.Image:
    im = Image.new("RGBA", (r * 4, r * 4), (0, 0, 0, 0))
    ImageDraw.Draw(im).ellipse((r, r, r * 3, r * 3), fill=color + (a,))
    return im.filter(ImageFilter.GaussianBlur(r * 0.5))


def _rays(n=18, size=1500, alpha=30) -> Image.Image:
    im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    c = size / 2
    for i in range(n):
        a0 = i * 2 * math.pi / n
        a1 = a0 + math.pi / n * 0.55
        d.polygon([(c, c), (c + math.cos(a0) * size, c + math.sin(a0) * size), (c + math.cos(a1) * size, c + math.sin(a1) * size)],
                  fill=(255, 255, 255, alpha))
    # fade the rays out towards the edges
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size, size), fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(size * 0.18))
    im.putalpha(Image.fromarray((np.array(im.getchannel("A"), float) * np.array(mask, float) / 255).astype(np.uint8)))
    return im


RAYS = _rays()


def _marquee() -> Image.Image:
    f = font(210)
    text = "AI QUAD PET  ·  AI QUAD PET  ·  "
    d0 = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    w = int(d0.textlength(text, font=f))
    im = Image.new("RGBA", (w * 2, 280), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    for k in range(2):
        d.text((k * w, 10), text, font=f, fill=(255, 255, 255, 0), stroke_width=3, stroke_fill=(255, 255, 255, 34))
    return im, w


MARQUEE, MARQUEE_W = _marquee()
BOKEH = [(random.Random(100 + i).random(), random.Random(200 + i).random(), random.Random(300 + i).choice((40, 60, 80, 110)),
          random.Random(400 + i).random()) for i in range(14)]
HORIZON = 1240


def grid_floor(img, T, color):
    """Synthwave-style perspective grid scrolling towards the viewer."""
    layer, d = tl(img)
    vx = CX
    for k in range(-9, 10):
        x_bottom = vx + k * 260
        d.line((vx + k * 18, HORIZON, x_bottom, H), fill=color + (55,), width=2)
    phase = (T * 0.9) % 1.0
    for k in range(12):
        z = (k + phase) / 12
        y = HORIZON + (H - HORIZON) * z ** 2.2
        a = int(90 * z)
        d.line((0, y, W, y), fill=color + (a,), width=2)
    # horizon glow line
    d.line((0, HORIZON, W, HORIZON), fill=color + (120,), width=3)
    img.alpha_composite(layer)


def background(T: float, theme: str = "pet") -> Image.Image:
    _, _, g1, g2 = THEMES[theme]
    img = gradient(theme).copy()
    # rotating light rays behind the subject
    rays = RAYS.rotate(T * 9 % 360, resample=Image.BILINEAR)
    img.alpha_composite(rays, (int(CX - rays.width / 2), int(760 - rays.height / 2)))
    # drifting glows
    img.alpha_composite(blob(g1, 300, 80), (int(-260 + 140 * math.sin(T * 0.6)), int(220 + 90 * math.cos(T * 0.5))))
    img.alpha_composite(blob(g2, 260, 60), (int(480 + 120 * math.cos(T * 0.7)), int(760 + 140 * math.sin(T * 0.4))))
    # giant outlined marquee text, two rows scrolling in opposite directions
    off = int(T * 140) % MARQUEE_W
    img.alpha_composite(MARQUEE, (-off, 360))
    img.alpha_composite(MARQUEE, (off - MARQUEE_W, 1560))
    # bokeh circles with parallax
    for x, y, r, sp in BOKEH:
        col = g1 if sp > 0.5 else g2
        px = x * W + 40 * math.sin(T * (0.3 + sp))
        py = (y * H - T * (25 + 60 * sp)) % (H + 300) - 150
        img.alpha_composite(blob(col, r, 50), (int(px - r * 2), int(py - r * 2)))
    grid_floor(img, T, g2)
    return img


STARS = [(random.Random(i).random(), random.Random(i * 7 + 1).random(), random.Random(i * 13 + 2).random()) for i in range(60)]


def sparkle_field(img, T, alpha=1.0):
    d = ImageDraw.Draw(img)
    for x, y, p in STARS:
        tw = 0.5 + 0.5 * math.sin(T * (1.5 + p * 3) + p * 20)
        a = int(110 * tw * alpha)
        px, py = x * W, (y * H - T * (20 + 40 * p)) % H
        r = 1.5 + 2.5 * p
        d.ellipse((px - r, py - r, px + r, py + r), fill=(255, 255, 255, a))


def star_shape(d, cx, cy, r, color, a):
    pts = []
    for k in range(8):
        ang = k * math.pi / 4 - math.pi / 2
        rr = r if k % 2 == 0 else r * 0.32
        pts.append((cx + math.cos(ang) * rr, cy + math.sin(ang) * rr))
    d.polygon(pts, fill=color + (int(a),))


def twinkles(img, cx, cy, T, n=10, rad=340, seed=7, color=ACCENT):
    """Stars orbiting and twinkling around a subject."""
    layer, d = tl(img)
    rnd = random.Random(seed)
    for k in range(n):
        ang = rnd.uniform(0, math.tau) + T * rnd.uniform(0.2, 0.6)
        rr = rad * rnd.uniform(0.75, 1.1)
        tw = 0.5 + 0.5 * math.sin(T * rnd.uniform(3, 6) + k)
        star_shape(d, cx + math.cos(ang) * rr, cy + math.sin(ang) * rr * 0.8, 10 + 18 * tw, rnd.choice([color, WHITE, PINK]), 230 * tw)
    img.alpha_composite(layer)


def heart_shape(d, cx, cy, r, color, a):
    d.ellipse((cx - r, cy - r * 0.6, cx, cy + r * 0.3), fill=color + (int(a),))
    d.ellipse((cx, cy - r * 0.6, cx + r, cy + r * 0.3), fill=color + (int(a),))
    d.polygon([(cx - r * 0.98, cy - r * 0.05), (cx + r * 0.98, cy - r * 0.05), (cx, cy + r)], fill=color + (int(a),))


def rising_hearts(img, T, t, n=12, seed=41):
    layer, d = tl(img)
    rnd = random.Random(seed)
    for k in range(n):
        x0 = rnd.uniform(140, W - 140)
        sp = rnd.uniform(220, 380)
        phase = rnd.uniform(0, 3)
        y = H - 300 - ((t + phase) * sp) % 1500
        a = 200 * clamp((t * 3)) * clamp((y - 200) / 300)
        heart_shape(d, x0 + 30 * math.sin(T * 2 + k), y, rnd.uniform(20, 36), rnd.choice([PINK, RED, (255, 170, 200)]), a)
    img.alpha_composite(layer)


def wipe(img, t, theme):
    """Two slanted colour bars sweep across on every cut."""
    p = seg(t, 0, 0.32)
    if p >= 1:
        return
    _, _, g1, g2 = THEMES[theme]
    layer, d = tl(img)
    for k, col in enumerate((g1, g2)):
        x = -700 + (W + 1400) * ease_in_out(clamp(p * 1.25 - k * 0.18))
        d.polygon([(x - 260, 0), (x + 140, 0), (x - 260 + 140 - 400 + 400, H), (x - 660, H)], fill=col + (230,))
    img.alpha_composite(layer)


def paste_c(dst, im, cx, cy, a=1.0):
    if a > 0.01:
        dst.alpha_composite(with_alpha(im, a), (int(cx - im.width / 2), int(cy - im.height / 2)))


def tl(img):
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    return layer, ImageDraw.Draw(layer)


def big_text(d, cx, y, s, size, fill, a=1.0, stroke=8):
    f = font(size)
    w = d.textlength(s, font=f)
    d.text((cx - w / 2, y), s, font=f, fill=fill + (int(255 * clamp(a)),),
           stroke_width=stroke, stroke_fill=(10, 10, 20, int(255 * clamp(a))))


def burst(img, cx, cy, p, n=18, color=ACCENT, seed=1, spread=320):
    """Radial particle burst, p in 0..1."""
    if p <= 0 or p >= 1:
        return
    rnd = random.Random(seed)
    d = ImageDraw.Draw(img)
    for _ in range(n):
        ang = rnd.uniform(0, math.tau)
        dist = spread * ease_out(p) * rnd.uniform(0.5, 1.0)
        x, y = cx + math.cos(ang) * dist, cy + math.sin(ang) * dist + 160 * p * p
        r = (1 - p) * rnd.uniform(6, 14)
        c = rnd.choice([color, WHITE, PINK, (120, 200, 255)])
        d.ellipse((x - r, y - r, x + r, y + r), fill=c + (int(255 * (1 - p)),))


@lru_cache(maxsize=128)
def pet(pose="chin", layout="dock", size=300, mode: str = "demo") -> Image.Image:
    quotas = DEMO
    if mode == "low":  # Claude almost out: ring goes red
        quotas = dict(DEMO)
        quotas["claude"] = dataclasses.replace(DEMO["claude"], outer_pct=9.0, inner_pct=34.0)
    elif mode.startswith("fill"):
        k = int(mode[4:]) / 100
        quotas = {key: dataclasses.replace(q, outer_pct=q.outer_pct * k, inner_pct=q.inner_pct * k) for key, q in DEMO.items()}
    im, _ = render_pet_composite(CUT[pose], quotas, layout_style=layout, pet_size=size, supersample=2, key_for_tk=False)
    return im.convert("RGBA")


# ------------------------------------------------------------------ captions (word-by-word)

def caption_chars(beat: dict, words: list[dict]) -> list[tuple[str, float]]:
    """Each caption character with the time it is spoken (punctuation inherits the previous time)."""
    text = beat.get("sub") or beat["voice"]
    out, cur, wi = [], 0.0, 0
    i = 0
    while i < len(text):
        if wi < len(words):
            wt = words[wi]["text"].replace(" ", "")
            j = text.find(wt, i)
            if j == i or (j > i and j - i <= 2):
                for k in range(i, j):
                    out.append((text[k], cur))
                cur = words[wi]["start"]
                for ch in text[j:j + len(wt)]:
                    out.append((ch, cur))
                i = j + len(wt)
                wi += 1
                continue
        out.append((text[i], cur))
        i += 1
    return out


PUNCT = "，。！？、,.!?\n"


def _phrases(chars):
    """Split caption chars into short phrases at punctuation; punctuation stays with its phrase."""
    out, cur = [], []
    for idx, (c, ts) in enumerate(chars):
        if c == "\n":
            if cur:
                out.append(cur)
            cur = []
            continue
        cur.append((c, ts, idx))
        if c in PUNCT:
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return [ph for ph in out if "".join(c for c, *_ in ph).strip("，。！？、 ")]


def _units(phrase):
    """Group ASCII words so wrapping never splits them."""
    units, buf = [], []
    for item in phrase:
        if item[0].isascii() and item[0].isalnum():
            buf.append(item)
            continue
        if buf:
            units.append(buf)
            buf = []
        units.append([item])
    if buf:
        units.append(buf)
    return units


def draw_caption(img, beat, words, t):
    chars = caption_chars(beat, words)
    text = "".join(c for c, _ in chars)
    emph_spans = set()
    for e in beat.get("emph", []):
        j = text.find(e)
        if j >= 0:
            emph_spans.update(range(j, j + len(e)))
    phrases = _phrases(chars)
    if not phrases:
        return
    cur = phrases[0]
    for ph in phrases:
        if t >= ph[0][1] - 0.05:
            cur = ph
    # strip trailing light punctuation for display (keep ！？)
    disp = [x for x in cur if x[0] not in "，。、,."] or cur
    f = font(92)
    d0 = ImageDraw.Draw(img)
    maxw = W - 2 * 120
    lines, line, lw = [], [], 0.0
    for u in _units(disp):
        uw = d0.textlength("".join(c for c, *_ in u), font=f)
        if line and lw + uw > maxw:
            lines.append(line)
            line, lw = [], 0.0
        line.extend(u)
        lw += uw
    if line:
        lines.append(line)
    layer, d = tl(img)
    lh = 118
    y0 = CAP_Y - (len(lines) * lh) / 2
    appear = ease_out(seg(t, cur[0][1] - 0.05, cur[0][1] + 0.12))
    for li, ln in enumerate(lines):
        s_ = "".join(c for c, *_ in ln)
        x = CX - d.textlength(s_, font=f) / 2
        y = y0 + li * lh + 24 * (1 - appear)
        for c, ts, idx in ln:
            spoken = t >= ts - 0.02
            current = spoken and t < ts + 0.25
            col = ACCENT if (idx in emph_spans and spoken) else WHITE
            a = int(255 * appear) if spoken else int(150 * appear)
            dy = -12 * (1 - (t - ts) / 0.25) if current else 0
            d.text((x, y + dy), c, font=f, fill=col + (a,), stroke_width=10, stroke_fill=(12, 10, 24, a))
            x += d.textlength(c, font=f)
    img.alpha_composite(layer)


# ------------------------------------------------------------------ beats: f(img, t, d, words, T)

def word_time(words, needle, default):
    for w in words:
        if needle in w["text"] or w["text"] in needle and len(w["text"]) > 1:
            return w["start"]
    return default


def b_hook(img, t, d, words, T):
    # Red meter crashing to 0 % with an alarm flash.
    p = ease_in_out(seg(t, 0.0, 1.6))
    pct = 100 * (1 - p)
    r = 260
    cx, cy = CX, 720
    layer, dr = tl(img)
    col = tuple(int(a + (b - a) * p) for a, b in zip((110, 220, 150), RED))
    dr.ellipse((cx - r, cy - r, cx + r, cy + r), outline=(60, 60, 90, 255), width=34)
    if pct > 0.5:
        dr.arc((cx - r, cy - r, cx + r, cy + r), -90, -90 + 360 * pct / 100, fill=col + (255,), width=34)
    big_text(dr, cx, cy - 95, f"{pct:.0f}%", 170, col)
    img.alpha_composite(layer)
    if t > 1.5:
        flash = 0.5 + 0.5 * math.sin((t - 1.5) * 18)
        red = Image.new("RGBA", img.size, RED + (int(60 * flash),))
        img.alpha_composite(red)
        layer, dr = tl(img)
        big_text(dr, cx, 330, "额度不足！", 120, RED, ease_out(seg(t, 1.5, 1.8)))
        img.alpha_composite(layer)


def b_pet(img, t, d, words, T):
    floor = 1120
    p = seg(t, 0.0, 0.55)
    im = pet("chin", "dock", 300)
    k = 1.7
    sq = 0.0
    if p >= 1:
        dt = t - 0.55
        sq = math.exp(-dt * 6) * math.sin(dt * 24) * 0.2
    y = -400 + (floor + 400) * (p * p) if p < 1 else floor
    if p >= 1:
        sq += 0.02 * math.sin(T * 5)  # idle breathing
        twinkles(img, CX, floor - 300, T, n=12, rad=380, seed=8)
    im = im.resize((int(im.width * k * (1 + sq)), int(im.height * k * (1 - sq))), Image.BILINEAR)
    img.alpha_composite(im, (int(CX - im.width / 2), int(y - im.height)))
    burst(img, CX, floor - 60, seg(t, 0.55, 1.4), n=26, seed=3, spread=420)
    layer, dr = tl(img)
    a = back_out(seg(t, 0.7, 1.1))
    if a > 0:
        big_text(dr, CX, 250, "AI Quad Pet", int(130 * clamp(a, 0.2, 1.2)), WHITE)
    img.alpha_composite(layer)


BRAND_WORDS = ["Codex", "Claude", "Gemini", "DeepSeek"]


def _tile(key, name, col, fill, s_pct):
    sz = 400
    im = Image.new("RGBA", (sz, sz), (0, 0, 0, 0))
    dr = ImageDraw.Draw(im)
    dr.rounded_rectangle((10, 10, sz - 10, sz - 10), 44, fill=(26, 28, 58, 245), outline=col + (255,), width=7)
    q = DEMO[key]
    r, cx, rc = 96, sz / 2, sz / 2 - 30
    dr.ellipse((cx - r, rc - r, cx + r, rc + r), outline=(60, 64, 96, 255), width=18)
    dr.arc((cx - r, rc - r, cx + r, rc + r), -90, -90 + 360 * q.outer_pct / 100 * fill, fill=col + (255,), width=18)
    f = font(52)
    pct = f"{q.outer_pct * fill:.0f}%"
    dr.text((cx - dr.textlength(pct, font=f) / 2, rc - 34), pct, font=f, fill=WHITE + (255,))
    f2 = font(46)
    dr.text((cx - dr.textlength(name, font=f2) / 2, sz - 112), name, font=f2, fill=col + (255,))
    return im


def b_brands(img, t, d, words, T):
    keys = ("codex", "claude", "antigravity", "deepseek")
    names = ("Codex", "Claude", "Gemini", "DeepSeek")
    for i, (key, name) in enumerate(zip(keys, names)):
        t0 = word_time(words, BRAND_WORDS[i], 0.3 + i * 0.5) - 0.05
        p = seg(t, t0, t0 + 0.4)
        if p <= 0:
            continue
        col = BRANDS[i][1]
        gx, gy = (i % 2), (i // 2)
        cx, cy = CX + (gx - 0.5) * 430, 540 + gy * 430
        fill = ease_out(seg(t, t0 + 0.2, t0 + 1.0))
        tile = _tile(key, name, col, fill, 1)
        s_ = back_out(p, 2.4) * (1 + 0.025 * math.sin(T * 6 + i))  # pop in, then gently pulse
        ang = (1 - ease_out(p)) * (-35 if gx == 0 else 35) + 2.5 * math.sin(T * 2 + i)
        tile = tile.resize((max(1, int(tile.width * s_)), max(1, int(tile.height * s_))), Image.BILINEAR).rotate(ang, resample=Image.BILINEAR, expand=True)
        paste_c(img, tile, cx, cy + 8 * math.sin(T * 3 + i * 1.3))
        burst(img, cx, cy, seg(t, t0 + 0.05, t0 + 0.65), n=14, color=col, seed=10 + i, spread=280)


def b_rings(img, t, d, words, T):
    red_t = word_time(words, "变红", d * 0.7)
    mode = "low" if t > red_t else ("fill" + str(int(round(ease_out(seg(t, 0, 0.9)) * 20)) * 5))
    im = pet("chin", "dock", 300, mode)
    zoom = 2.35 + 0.2 * ease_in_out(seg(t, 0, d))
    big = scaled(im, zoom)
    # Frame the ring dock: bottom part of the composite.
    ox = int(CX - big.width / 2)
    oy = int(980 - big.height)
    shake = 10 * math.sin(t * 60) * (1 - seg(t, red_t, red_t + 0.4)) if t > red_t else 0
    if t > red_t:
        pulse = 0.5 + 0.5 * math.sin((t - red_t) * 12)
        g = with_alpha(blob(RED, 260, 150), 0.4 + 0.6 * pulse)
        paste_c(img, g, CX - 120, 880)
    img.alpha_composite(big, (ox + int(shake), oy))
    layer, dr = tl(img)
    a1 = ease_out(seg(t, word_time(words, "外圈", 0.2), word_time(words, "外圈", 0.2) + 0.3))
    a2 = ease_out(seg(t, word_time(words, "内圈", 1.6), word_time(words, "内圈", 1.6) + 0.3))
    if t <= red_t:
        big_text(dr, CX - 200, 1050, "外圈 = 5 小时", 64, (140, 200, 255), a1, 7)
        big_text(dr, CX + 200, 1050, "内圈 = 1 周", 64, (190, 160, 255), a2, 7)
    else:
        big_text(dr, CX, 1040, "Claude 快没了！", 88, RED, back_out(seg(t, red_t, red_t + 0.25)))
    img.alpha_composite(layer)


def b_card(img, t, d, words, T):
    p_im = scaled(pet("chin", "dock", 300), 1.2)
    px, pbottom = CX, 1230
    bob = 8 * math.sin(T * 4)
    img.alpha_composite(p_im, (int(px - p_im.width / 2), int(pbottom - p_im.height + bob)))
    twinkles(img, px, pbottom - 200, T, n=8, rad=300, seed=12, color=(160, 190, 255))
    cur = mp.CURSOR
    p = ease_in_out(seg(t, 0.0, 0.7))
    cx, cy = 900 + (px + 40 - 900) * p, 1500 + (pbottom - 260 - 1500) * p
    open_p = seg(t, 0.7, 1.4)
    if open_p > 0:
        card = mp.shadowed(scaled(bubble_card(open_p), 1.0), 26, (0, 16), 150)
        top = pbottom - p_im.height + 50 - card.height  # card bottom just above the pet's head
        img.alpha_composite(card, (int(px - card.width / 2), int(max(SAFE_TOP - 50, top))))
    img.alpha_composite(scaled(cur, 1.3), (int(cx), int(cy)))


MONTAGE = [("layout", k) for k, _ in LAYOUT_STYLES] + [("pose", k) for k in
           ("wink", "heart", "peace", "tea", "coding", "ds_bust_wink", "gemini_bust_star", "claude_bust_tea", "gpt_bust_peace", "gpt_bust_cheer")]


def b_montage(img, t, d, words, T):
    per = d / len(MONTAGE)
    i = min(len(MONTAGE) - 1, int(t / per))
    local = seg(t, i * per, (i + 1) * per)
    kind, key = MONTAGE[i]
    punch = 1.12 - 0.12 * ease_out(local * 2)
    if kind == "layout":
        im = scaled(pet("chin", key, 300), 2.0 * punch)
        paste_c(img, im, CX, 760)
        label = f"{LAYOUT_STYLES.index(next(x for x in LAYOUT_STYLES if x[0] == key)) + 1}/8 布局"
    else:
        im = scaled(sprite(key, 780), punch).rotate(4 * math.sin(i * 1.7) * (1 - ease_out(local * 2)), resample=Image.BILINEAR, expand=True)
        paste_c(img, im, CX, 760)
        label = "28 套立绘"
    if local < 0.18:  # white flash on every cut
        img.alpha_composite(Image.new("RGBA", img.size, (255, 255, 255, int(120 * (1 - local / 0.18)))))
    layer, dr = tl(img)
    big_text(dr, CX, 250, label, 96, ACCENT)
    img.alpha_composite(layer)


def b_mood(img, t, d, words, T):
    t_happy = word_time(words, "开心", 0.6)
    t_sad = word_time(words, "委屈", d * 0.6)
    lx, rx, cy = CX - 225, CX + 225, 760
    a1 = ease_out(seg(t, 0.0, 0.3))
    bob = abs(math.sin(t * 7)) * -26
    paste_c(img, sprite("happy", 520), lx, cy + bob, a1)
    burst(img, lx, cy - 120, seg(t, t_happy, t_happy + 1.1), n=30, seed=21, spread=360)
    layer, dr = tl(img)
    big_text(dr, lx, 1080, "额度充足", 66, (120, 230, 150), a1, 7)
    a2 = ease_out(seg(t, t_sad - 0.25, t_sad + 0.05))
    if a2 > 0:
        paste_c(img, sprite("worried", 520), rx, cy - 14 * math.sin(t * 2), a2)
        rnd = random.Random(5)
        for _ in range(26):
            x = rnd.uniform(rx - 220, rx + 200)
            y = (rnd.uniform(0, 560) + t * 900) % 560 + 480
            dr.line((x, y, x - 6, y + 34), fill=(140, 180, 255, int(170 * a2)), width=4)
        big_text(dr, rx, 1080, "快见底了", 66, RED, a2, 7)
    img.alpha_composite(layer)


REPO_URL = "github.com/CFDCF/AIQuadPet"


def b_cta(img, t, d, words, T):
    rising_hearts(img, T, t)
    im = scaled(pet("chin", "dock", 300), 1.55)
    bob = math.sin(t * 4) * 10
    paste_c(img, im, CX, 690 + bob, ease_out(seg(t, 0, 0.3)))
    twinkles(img, CX, 640, T, n=10, rad=360, seed=33)
    layer, dr = tl(img)
    big_text(dr, CX, 230, "开源 · 免费", 110, ACCENT, back_out(seg(t, 0.0, 0.4)))
    # GitHub search bar with typing
    t_gh = word_time(words, "GitHub", 1.0)
    a = ease_out(seg(t, t_gh, t_gh + 0.3))
    if a > 0:
        x0, y0, x1, y1 = 130, 1110 - 60, W - 130, 1110 + 60
        dr.rounded_rectangle((x0, y0, x1, y1), 60, fill=(255, 255, 255, int(240 * a)))
        dr.ellipse((x0 + 34, y0 + 36, x0 + 80, y0 + 82), outline=(80, 80, 100, int(255 * a)), width=7)
        dr.line((x0 + 76, y0 + 78, x0 + 96, y0 + 98), fill=(80, 80, 100, int(255 * a)), width=8)
        typed = "AIQuadPet"[: int(clamp(seg(t, t_gh + 0.2, t_gh + 1.2)) * 9)]
        caret = "|" if int(t * 3) % 2 == 0 else ""
        dr.text((x0 + 120, y0 + 22), typed + caret, font=font(66), fill=(20, 20, 30, int(255 * a)))
        # bouncing arrow pointing down at the search bar
        ax, ay = W - 250, y0 - 40 + 14 * math.sin(t * 9)
        dr.rectangle((ax - 12, ay - 110, ax + 12, ay - 40), fill=ACCENT + (int(255 * a),))
        dr.polygon([(ax - 44, ay - 46), (ax + 44, ay - 46), (ax, ay + 6)], fill=ACCENT + (int(255 * a),))
    # repo link pill: appears with the search bar and stays to the end, so viewers can screenshot it
    a2 = ease_out(seg(t, t_gh + 1.2, t_gh + 1.6))
    if a2 > 0:
        f = font(52)
        tw = dr.textlength(REPO_URL, font=f)
        y = 1222 + (1 - a2) * 30
        x0, x1 = CX - tw / 2 - 40 - 34, CX + tw / 2 + 40 - 34 + 68
        dr.rounded_rectangle((x0, y - 44, x1, y + 44), 44, fill=(14, 16, 26, int(225 * a2)),
                             outline=ACCENT + (int(255 * a2),), width=4)
        gx = x0 + 52  # simple link glyph: two interlocked rings
        for dx in (-11, 11):
            dr.ellipse((gx + dx - 16, y - 11, gx + dx + 16, y + 11), outline=(255, 255, 255, int(255 * a2)), width=5)
        dr.text((gx + 46, y), REPO_URL, font=f, fill=(255, 255, 255, int(255 * a2)), anchor="lm")
    img.alpha_composite(layer)
    t_q = word_time(words, "评论", d - 2.0)
    if t > t_q - 0.3:
        burst(img, CX, 1120, seg(t, t_q - 0.3, t_q + 0.8), n=24, seed=31, spread=380)


BEAT_FUNCS = {"hook": b_hook, "pet": b_pet, "brands": b_brands, "rings": b_rings, "card": b_card,
              "montage": b_montage, "mood": b_mood, "cta": b_cta}


# ------------------------------------------------------------------ timeline / frames

def load_beats():
    out, start = [], 0.0
    for b in BEATS:
        info = json.loads((SRC / f"words_{b['id']}.json").read_text(encoding="utf-8"))
        d = LEAD + info["duration"] + GAP
        if b["id"] == "cta":
            d += 1.8  # hold the end card (repo link) a little longer
        out.append((b, start, d, info["words"]))
        start += d
    return out


def frame(b, t, d, words, T) -> Image.Image:
    img = background(T, b["id"])
    sparkle_field(img, T)
    BEAT_FUNCS[b["id"]](img, t, d, words, T)
    draw_caption(img, b, words, t - LEAD)
    if b["id"] != "hook":
        wipe(img, t, b["id"])
    # Zoom punch on every cut: the frame lands slightly big and settles.
    p = seg(t, 0, 0.18)
    if p < 1 and b["id"] != "hook":
        k = 1.06 - 0.06 * ease_out(p)
        big = img.resize((int(W * k), int(H * k)), Image.BILINEAR)
        img = big.crop(((big.width - W) // 2, (big.height - H) // 2, (big.width - W) // 2 + W, (big.height - H) // 2 + H))
    if b["id"] == "cta" and t > d - 0.5:
        img.alpha_composite(Image.new("RGBA", img.size, (0, 0, 0, int(255 * seg(t, d - 0.5, d)))))
    return img.convert("RGB")


# ------------------------------------------------------------------ audio: voice + BGM + SFX

SR = 48000


def wav_mono(path: Path) -> np.ndarray:
    with wave.open(str(path)) as w:
        a = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
    return a


def env_exp(n, k):
    return np.exp(-np.arange(n) / SR * k).astype(np.float32)


def sfx_whoosh(n=int(0.35 * SR)):
    rnd = np.random.default_rng(1)
    noise = rnd.standard_normal(n).astype(np.float32)
    # crude band sweep: moving average with shrinking window
    out = np.zeros(n, np.float32)
    for i in range(0, n, 256):
        w = int(40 - 34 * i / n)
        seg_ = noise[i:i + 256]
        out[i:i + 256] = np.convolve(seg_, np.ones(w) / w, mode="same")
    shape = np.sin(np.linspace(0, math.pi, n)) ** 2
    return out * shape * 0.5


def sfx_pop(f=880, n=int(0.12 * SR)):
    t = np.arange(n) / SR
    return (np.sin(2 * np.pi * f * t * (1 + 2 * np.exp(-t * 40))) * env_exp(n, 30)).astype(np.float32) * 0.45


def sfx_ding(n=int(0.6 * SR)):
    t = np.arange(n) / SR
    return ((np.sin(2 * np.pi * 1318.5 * t) + 0.5 * np.sin(2 * np.pi * 1975.5 * t)) * env_exp(n, 6)).astype(np.float32) * 0.3


def sfx_boom(n=int(0.5 * SR)):
    t = np.arange(n) / SR
    return (np.sin(2 * np.pi * (90 * np.exp(-t * 6) + 40) * t) * env_exp(n, 7)).astype(np.float32) * 0.9


def bgm(seconds: float) -> np.ndarray:
    """Upbeat original loop: 124 bpm four-on-the-floor kick, offbeat hats, bass, plucked chords."""
    n = int(seconds * SR)
    out = np.zeros(n, np.float32)
    beat = 60 / 124
    chords = [(261.63, 329.63, 392.0), (220.0, 261.63, 329.63), (174.61, 220.0, 261.63), (196.0, 246.94, 293.66)]
    rnd = np.random.default_rng(7)
    k_n = int(0.25 * SR)
    kt = np.arange(k_n) / SR
    kick = (np.sin(2 * np.pi * (150 * np.exp(-kt * 30) + 45) * kt) * env_exp(k_n, 14)).astype(np.float32)
    h_n = int(0.05 * SR)
    hat = (np.diff(rnd.standard_normal(h_n + 1)).astype(np.float32) * env_exp(h_n, 80)) * 0.18
    i = 0
    while i * beat < seconds:
        s = int(i * beat * SR)
        e = min(n, s + k_n)
        out[s:e] += kick[: e - s] * 0.55
        hs = int((i + 0.5) * beat * SR)
        if hs < n:
            he = min(n, hs + h_n)
            out[hs:he] += hat[: he - hs]
        c = chords[(i // 4) % 4]
        # bass on every beat
        b_n = min(n - s, int(beat * SR))
        bt = np.arange(b_n) / SR
        out[s:s + b_n] += (np.sin(2 * np.pi * c[0] / 2 * bt) * env_exp(b_n, 5) * 0.22).astype(np.float32)
        # plucked chord tones on 8ths
        for k in range(2):
            ps = int((i + k * 0.5) * beat * SR)
            if ps >= n:
                break
            p_n = min(n - ps, int(0.3 * SR))
            pt = np.arange(p_n) / SR
            f = c[(i * 2 + k) % 3] * 2
            out[ps:ps + p_n] += (np.sin(2 * np.pi * f * pt) * env_exp(p_n, 10) * 0.1).astype(np.float32)
        i += 1
    return out


def build_audio(beats, total) -> Path:
    n = int((total + 0.5) * SR)
    voice = np.zeros(n, np.float32)
    sfx = np.zeros(n, np.float32)

    def put(buf, clip, at):
        s = int(at * SR)
        if s < n:
            buf[s:s + len(clip)] += clip[: n - s]

    for b, start, d, words in beats:
        v = wav_mono(SRC / f"voice_{b['id']}.wav")
        put(voice, v, start + LEAD)
        if b["id"] != "hook":
            put(sfx, sfx_whoosh(), max(0, start - 0.15))
        if b["id"] == "hook":
            put(sfx, sfx_boom(), start + 1.5)
        if b["id"] == "pet":
            put(sfx, sfx_boom() * 0.6, start + 0.55)
            put(sfx, sfx_ding(), start + 0.7)
        if b["id"] == "brands":
            for i, name in enumerate(BRAND_WORDS):
                put(sfx, sfx_pop(660 + i * 110), start + word_time(words, name, 0.3 + i * 0.5) - 0.05)
        if b["id"] == "card":
            put(sfx, sfx_pop(990), start + 0.7)
        if b["id"] == "montage":
            per = d / len(MONTAGE)
            for i in range(len(MONTAGE)):
                put(sfx, sfx_pop(520 + (i % 4) * 120) * 0.5, start + i * per)
        if b["id"] == "mood":
            put(sfx, sfx_ding(), start + word_time(words, "开心", 0.6))
        if b["id"] == "cta":
            put(sfx, sfx_ding(), start + word_time(words, "评论", d - 2) - 0.3)
    env = np.convolve(np.abs(voice), np.ones(2400) / 2400, mode="same")
    duck = 1 - 0.5 * np.clip(env / (env.max() * 0.2 + 1e-9), 0, 1)
    music = np.pad(bgm(n / SR + 0.01), (0, 1))[:n] * 0.32 * duck
    fade = np.clip((total - np.arange(n) / SR) / 1.0, 0, 1)
    mix = (voice * 1.35 + sfx * 0.55 + music) * fade
    mix /= max(1.0, float(np.abs(mix).max()) / 0.95)
    st = np.repeat((mix * 32767).astype(np.int16)[:, None], 2, axis=1)
    path = SRC / "short_mix.wav"
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(st.tobytes())
    return path


def main():
    OUT.mkdir(exist_ok=True)
    beats = load_beats()
    if "--stills" in sys.argv:
        for b, start, d, words in beats:
            frame(b, d * 0.75, d, words, start + d * 0.75).save(SRC / f"still_{b['id']}.png")
            print("still", b["id"])
        return
    total = beats[-1][1] + beats[-1][2]
    audio = build_audio(beats, total)
    video = SRC / "short_video.mp4"
    proc = subprocess.Popen(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
         "-i", "-", "-c:v", "libx264", "-preset", "medium", "-crf", "19", "-pix_fmt", "yuv420p", str(video)],
        stdin=subprocess.PIPE,
    )
    nf = int(round(total * FPS))
    k = 0
    for b, start, d, words in beats:
        while k < nf and k / FPS < start + d:
            T = k / FPS
            proc.stdin.write(frame(b, T - start, d, words, T).tobytes())
            k += 1
        print(f"{b['id']:8s} {k}/{nf}", flush=True)
    proc.stdin.close()
    proc.wait()
    final = OUT / "AIQuadPet_short.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(video), "-i", str(audio), "-c:v", "copy", "-c:a", "aac",
                    "-b:a", "192k", "-shortest", "-movflags", "+faststart", str(final)], check=True)
    print("wrote", final, round(total, 2), "s")


if __name__ == "__main__":
    main()
