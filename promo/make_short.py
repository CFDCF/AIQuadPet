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
CX = (W - SAFE_RIGHT + 40) / 2   # visual centre, nudged left of the TikTok button column
CAP_Y = 1400

ACCENT = (255, 214, 64)     # caption highlight
PINK = (255, 110, 170)
RED = (255, 84, 84)
WHITE = (255, 255, 255)


# ------------------------------------------------------------------ background & helpers

def _bg() -> Image.Image:
    y = np.linspace(0, 1, H)[:, None, None]
    top, bot = np.array((30, 26, 64), float), np.array((8, 10, 22), float)
    arr = (top + (bot - top) * y) * np.ones((1, W, 1))
    return Image.fromarray(arr.astype(np.uint8), "RGB").convert("RGBA")


BG = _bg()


@lru_cache(maxsize=8)
def blob(color: tuple, r: int, a: int) -> Image.Image:
    im = Image.new("RGBA", (r * 4, r * 4), (0, 0, 0, 0))
    ImageDraw.Draw(im).ellipse((r, r, r * 3, r * 3), fill=color + (a,))
    return im.filter(ImageFilter.GaussianBlur(r * 0.5))


def background(T: float) -> Image.Image:
    img = BG.copy()
    # Two slow drifting glows keep the frame alive even on still beats.
    b1, b2 = blob((90, 110, 255), 300, 70), blob((255, 100, 170), 240, 45)
    img.alpha_composite(b1, (int(-200 + 120 * math.sin(T * 0.6)), int(300 + 80 * math.cos(T * 0.5))))
    img.alpha_composite(b2, (int(500 + 100 * math.cos(T * 0.7)), int(900 + 120 * math.sin(T * 0.4))))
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
    maxw = W - SAFE_RIGHT - 120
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
    im = im.resize((int(im.width * k * (1 + sq)), int(im.height * k * (1 - sq))), Image.BILINEAR)
    img.alpha_composite(im, (int(CX - im.width / 2), int(y - im.height)))
    burst(img, CX, floor - 60, seg(t, 0.55, 1.4), n=26, seed=3, spread=420)
    layer, dr = tl(img)
    a = back_out(seg(t, 0.7, 1.1))
    if a > 0:
        big_text(dr, CX, 250, "AI Quad Pet", int(130 * clamp(a, 0.2, 1.2)), WHITE)
    img.alpha_composite(layer)


BRAND_WORDS = ["Codex", "Claude", "Gemini", "DeepSeek"]


def b_brands(img, t, d, words, T):
    keys = ("codex", "claude", "antigravity", "deepseek")
    names = ("Codex", "Claude", "Gemini", "DeepSeek")
    layer, dr = tl(img)
    for i, (key, name) in enumerate(zip(keys, names)):
        t0 = word_time(words, BRAND_WORDS[i], 0.3 + i * 0.5) - 0.05
        p = seg(t, t0, t0 + 0.35)
        if p <= 0:
            continue
        s = back_out(p, 2.4)
        col = BRANDS[i][1]
        gx, gy = (i % 2), (i // 2)
        cx, cy = CX + (gx - 0.5) * 430, 520 + gy * 430
        w2, h2 = 190 * s, 190 * s
        dr.rounded_rectangle((cx - w2, cy - h2, cx + w2, cy + h2), int(40 * s), fill=(28, 30, 58, 240), outline=col + (255,), width=6)
        q = DEMO[key]
        fill = ease_out(seg(t, t0 + 0.2, t0 + 1.0))
        r = 95 * s
        rc = cy - 30 * s
        dr.ellipse((cx - r, rc - r, cx + r, rc + r), outline=(60, 64, 96, 255), width=int(18 * s) or 1)
        dr.arc((cx - r, rc - r, cx + r, rc + r), -90, -90 + 360 * q.outer_pct / 100 * fill, fill=col + (255,), width=int(18 * s) or 1)
        f = font(max(10, int(50 * s)))
        pct = f"{q.outer_pct * fill:.0f}%"
        dr.text((cx - dr.textlength(pct, font=f) / 2, rc - 32 * s), pct, font=f, fill=WHITE + (255,))
        f2 = font(max(10, int(44 * s)))
        dr.text((cx - dr.textlength(name, font=f2) / 2, cy + 90 * s), name, font=f2, fill=col + (255,))
    img.alpha_composite(layer)
    for i in range(4):
        t0 = word_time(words, BRAND_WORDS[i], 0.3 + i * 0.5)
        gx, gy = (i % 2), (i // 2)
        burst(img, CX + (gx - 0.5) * 430, 520 + gy * 430, seg(t, t0, t0 + 0.6), n=12, color=BRANDS[i][1], seed=10 + i, spread=260)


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
    img.alpha_composite(p_im, (int(px - p_im.width / 2), int(pbottom - p_im.height)))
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
        im = scaled(sprite(key, 780), punch)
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


def b_cta(img, t, d, words, T):
    im = scaled(pet("chin", "dock", 300), 1.55)
    bob = math.sin(t * 4) * 10
    paste_c(img, im, CX, 690 + bob, ease_out(seg(t, 0, 0.3)))
    layer, dr = tl(img)
    big_text(dr, CX, 230, "开源 · 免费", 110, ACCENT, back_out(seg(t, 0.0, 0.4)))
    # GitHub search bar with typing
    t_gh = word_time(words, "GitHub", 1.0)
    a = ease_out(seg(t, t_gh, t_gh + 0.3))
    if a > 0:
        x0, y0, x1, y1 = 110, 1110 - 60, W - SAFE_RIGHT - 20, 1110 + 60
        dr.rounded_rectangle((x0, y0, x1, y1), 60, fill=(255, 255, 255, int(240 * a)))
        dr.ellipse((x0 + 34, y0 + 36, x0 + 80, y0 + 82), outline=(80, 80, 100, int(255 * a)), width=7)
        dr.line((x0 + 76, y0 + 78, x0 + 96, y0 + 98), fill=(80, 80, 100, int(255 * a)), width=8)
        typed = "AIQuadPet"[: int(clamp(seg(t, t_gh + 0.2, t_gh + 1.2)) * 9)]
        caret = "|" if int(t * 3) % 2 == 0 else ""
        dr.text((x0 + 120, y0 + 22), typed + caret, font=font(66), fill=(20, 20, 30, int(255 * a)))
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
            d += 1.0
        out.append((b, start, d, info["words"]))
        start += d
    return out


def frame(b, t, d, words, T) -> Image.Image:
    img = background(T)
    sparkle_field(img, T)
    BEAT_FUNCS[b["id"]](img, t, d, words, T)
    draw_caption(img, b, words, t - LEAD)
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
    music = bgm(n / SR)[:n] * 0.32 * duck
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
