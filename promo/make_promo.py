"""Render the AI Quad Pet promo video.

Usage (from the project root, after `python promo/make_voice.py`):
    python promo/make_promo.py            # full video -> promo/out/AIQuadPet_promo.mp4
    python promo/make_promo.py --stills   # one still per scene -> promo/build/still_<id>.png

Frames are drawn with Pillow from the real renderer + offline demo data and piped to
ffmpeg. Narration comes from promo/build/voice_<id>.wav; background music is synthesized
here with numpy, so every asset in the video is original.
"""
from __future__ import annotations

import dataclasses
import json
import math
import subprocess
import sys
import wave
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))

from providers import make_demo_quotas  # noqa: E402
from renderer import LAYOUT_STYLES, load_cutouts, render_pet_composite  # noqa: E402
from script import SCENES  # noqa: E402

W, H, FPS = 1920, 1080, 30
BUILD, OUT = HERE / "build", HERE / "out"
TAIL = 0.6       # silence after each line of narration
VOICE_LEAD = 0.25  # narration starts this long after the scene cut
FADE = 0.22

BG_TOP, BG_BOTTOM = (24, 28, 44), (10, 12, 20)
TEXT, MUTED, ACCENT = (238, 241, 248), (150, 158, 182), (77, 107, 254)
BRANDS = [
    ("Codex", (210, 214, 224)),
    ("Claude", (217, 119, 87)),
    ("Antigravity", (140, 130, 240)),
    ("DeepSeek", (77, 107, 254)),
]
CUT = load_cutouts(ROOT / "assets")
DEMO = make_demo_quotas()


# ------------------------------------------------------------------ helpers

@lru_cache(maxsize=64)
def font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont:
    for name in (("msyhbd.ttc", "msyh.ttc") if bold else ("msyh.ttc", "msyhbd.ttc")):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def clamp(x, a=0.0, b=1.0):
    return max(a, min(b, x))


def ease_out(t):
    t = clamp(t)
    return 1 - (1 - t) ** 3


def ease_in_out(t):
    t = clamp(t)
    return 3 * t * t - 2 * t * t * t


def back_out(t, s=1.7):
    t = clamp(t) - 1
    return t * t * ((s + 1) * t + s) + 1


def seg(t, a, b):
    """Local 0..1 progress of t inside [a, b]."""
    return clamp((t - a) / max(1e-6, b - a))


def make_bg() -> Image.Image:
    y = np.linspace(0, 1, H)[:, None, None]
    top, bot = np.array(BG_TOP, float), np.array(BG_BOTTOM, float)
    arr = (top + (bot - top) * y) * np.ones((1, W, 1))
    img = Image.fromarray(arr.astype(np.uint8), "RGB").convert("RGBA")
    return img


BG = make_bg()


def glow_layer(cx, cy, r, color, alpha) -> Image.Image:
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(layer).ellipse((cx - r, cy - r, cx + r, cy + r), fill=color + (alpha,))
    return layer.filter(ImageFilter.GaussianBlur(r * 0.45))


GLOWS = Image.alpha_composite(glow_layer(1350, 420, 360, ACCENT, 55), glow_layer(420, 820, 260, (217, 119, 87), 30))


def base() -> Image.Image:
    img = BG.copy()
    img.alpha_composite(GLOWS)
    return img


def fit(img: Image.Image, max_w: float, max_h: float) -> Image.Image:
    s = min(max_w / img.width, max_h / img.height)
    return img.resize((max(1, int(img.width * s)), max(1, int(img.height * s))), Image.LANCZOS)


def scaled(img: Image.Image, s: float) -> Image.Image:
    return img.resize((max(1, int(img.width * s)), max(1, int(img.height * s))), Image.BILINEAR)


def with_alpha(img: Image.Image, a: float) -> Image.Image:
    if a >= 0.999:
        return img
    out = img.copy()
    out.putalpha(out.getchannel("A").point(lambda v: int(v * clamp(a))))
    return out


def paste_center(dst: Image.Image, img: Image.Image, cx: float, cy: float, a: float = 1.0) -> None:
    if a <= 0.01:
        return
    dst.alpha_composite(with_alpha(img, a), (int(cx - img.width / 2), int(cy - img.height / 2)))


def text_center(d: ImageDraw.ImageDraw, cx, y, s, f, fill, alpha=1.0):
    w = d.textlength(s, font=f)
    d.text((cx - w / 2, y), s, font=f, fill=fill + (int(255 * clamp(alpha)),))


def text_layer() -> tuple[Image.Image, ImageDraw.ImageDraw]:
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    return layer, ImageDraw.Draw(layer)


def shadowed(img: Image.Image, radius=28, offset=(0, 18), alpha=150) -> Image.Image:
    pad = radius * 2
    sh = Image.new("RGBA", (img.width + pad * 2, img.height + pad * 2), (0, 0, 0, 0))
    mask = img.getchannel("A").point(lambda v: alpha if v > 10 else 0)
    sh.paste((0, 0, 0, 255), (pad + offset[0], pad + offset[1]), mask)
    sh = sh.filter(ImageFilter.GaussianBlur(radius))
    sh.alpha_composite(img, (pad, pad))
    return sh


def rounded(img: Image.Image, r: int) -> Image.Image:
    mask = Image.new("L", img.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, img.width - 1, img.height - 1), r, fill=255)
    out = img.convert("RGBA")
    out.putalpha(mask)
    return out


@lru_cache(maxsize=256)
def pet_img(pose: str = "chin", layout: str = "dock", size: int = 300, fill_q: int = 100) -> Image.Image:
    """Real pet composite; fill_q (0..100) scales every ring for fill animations."""
    k = fill_q / 100.0
    quotas = {
        key: dataclasses.replace(
            q,
            outer_pct=None if q.outer_pct is None else q.outer_pct * k,
            inner_pct=None if q.inner_pct is None else q.inner_pct * k,
        )
        for key, q in DEMO.items()
    }
    img, _ = render_pet_composite(CUT[pose], quotas, layout_style=layout, pet_size=size, supersample=2, key_for_tk=False)
    return img.convert("RGBA")


@lru_cache(maxsize=64)
def sprite(pose: str, h: int) -> Image.Image:
    im = CUT[pose]
    bb = im.getbbox()
    if bb:
        im = im.crop(bb)
    return fit(im, h * 2, h)


def doc_image(name: str) -> Image.Image:
    return Image.open(ROOT / "docs" / "images" / name).convert("RGBA")


def draw_subtitle(img: Image.Image, sub: str, a: float) -> None:
    if a <= 0.01:
        return
    lines = sub.split("\n")
    f = font(40)
    layer, d = text_layer()
    lh = 58
    widths = [d.textlength(s, font=f) for s in lines]
    bw = max(widths) + 80
    bh = lh * len(lines) + 34
    x0, y0 = (W - bw) / 2, H - 60 - bh
    d.rounded_rectangle((x0, y0, x0 + bw, y0 + bh), 22, fill=(8, 10, 18, int(175 * a)))
    for i, s in enumerate(lines):
        text_center(d, W / 2, y0 + 14 + i * lh, s, f, (245, 247, 252), a)
    img.alpha_composite(layer)


def arrow_cursor(scale=1.0) -> Image.Image:
    pts = [(0, 0), (0, 34), (9, 26), (15, 40), (21, 37), (15, 24), (27, 24)]
    im = Image.new("RGBA", (40, 46), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.polygon([(x + 4, y + 2) for x, y in pts], fill=(255, 255, 255, 255), outline=(20, 20, 20, 255))
    return scaled(im, scale)


CURSOR = arrow_cursor(1.6)


# ------------------------------------------------------------------ scenes
# Each scene function draws onto a fresh background: f(img, t, d) with t in seconds, d = duration.

def scene_hook(img, t, d):
    layer, dr = text_layer()
    cx0, cy0 = W / 2, 400
    for i, (name, col) in enumerate(BRANDS):
        p = back_out(seg(t, 0.25 + i * 0.55, 0.75 + i * 0.55))
        if p <= 0:
            continue
        x = cx0 + (i - 1.5) * 380
        r = 120 * p
        dr.ellipse((x - r, cy0 - r, x + r, cy0 + r), fill=(32, 37, 56, 255), outline=col + (255,), width=6)
        f = font(int(34 * clamp(p, 0.3, 1.2)))
        text_center(dr, x, cy0 - 22, name, f, TEXT)
    # From ~55%: every meter drains to red.
    drain = ease_in_out(seg(t, d * 0.5, d * 0.82))
    if drain > 0:
        for i, (_, col) in enumerate(BRANDS):
            x = cx0 + (i - 1.5) * 380
            r = 136
            pct = 1.0 - 0.95 * drain
            c = tuple(int(col[j] + ((235, 72, 72)[j] - col[j]) * drain) for j in range(3))
            dr.arc((x - r, cy0 - r, x + r, cy0 + r), -90, -90 + 360 * pct, fill=c + (255,), width=12)
    warn = seg(t, d * 0.62, d * 0.75)
    if warn > 0:
        blink = 0.75 + 0.25 * math.sin(t * 14)
        f = font(76)
        text_center(dr, W / 2, 610, "额度没了？", f, (255, 96, 96), warn * blink)
    img.alpha_composite(layer)


def taskbar(img):
    d = ImageDraw.Draw(img)
    d.rectangle((0, H - 64, W, H), fill=(16, 18, 28, 255))
    d.line((0, H - 64, W, H - 64), fill=(50, 56, 80, 255), width=2)
    for i in range(6):
        x = 860 + i * 64
        d.rounded_rectangle((x, H - 52, x + 40, H - 12), 8, fill=(44, 50, 72, 255))


def scene_intro(img, t, d):
    taskbar(img)
    pet = pet_img("chin", "dock", 300)
    floor = H - 64
    # Fall + squash landing
    p = seg(t, 0.15, 0.95)
    y_bottom = -60 + (floor + 60) * ease_in_out(p) if p < 1 else floor
    sq = 0.0
    if t > 0.95:
        k = t - 0.95
        sq = math.exp(-k * 6) * math.sin(k * 22) * 0.18
    sx, sy = 1 + sq, 1 - sq
    im = pet.resize((int(pet.width * 1.12 * sx), int(pet.height * 1.12 * sy)), Image.BILINEAR)
    img.alpha_composite(im, (int(1715 - im.width / 2), int(y_bottom - im.height + 8)))
    layer, dr = text_layer()
    a = ease_out(seg(t, 1.0, 1.8))
    dr.text((170, 300 - 30 * (1 - a)), "AI Quad Pet", font=font(120), fill=TEXT + (int(255 * a),))
    a2 = ease_out(seg(t, 1.6, 2.4))
    dr.text((176, 450), "AI 四模额度桌宠", font=font(52), fill=(190, 200, 255, int(255 * a2)))
    a3 = ease_out(seg(t, 2.6, 3.4))
    x = 176
    for name, col in BRANDS:
        f = font(30)
        w = int(dr.textlength(name, font=f)) + 50
        dr.rounded_rectangle((x, 560, x + w, 612), 26, fill=(36, 42, 62, int(255 * a3)), outline=col + (int(255 * a3),), width=3)
        dr.ellipse((x + 18, 579, x + 32, 593), fill=col + (int(255 * a3),))
        dr.text((x + 40, 565), name, font=f, fill=TEXT + (int(255 * a3),))
        x += w + 16
    img.alpha_composite(layer)


def scene_rings(img, t, d):
    fill = ease_in_out(seg(t, 0.6, 3.2))
    zoom = 1.0 + 0.25 * ease_in_out(seg(t, 0.0, d))
    pet = pet_img("chin", "dock", 300, int(round(fill * 50)) * 2)
    im = scaled(pet, 1.55 * zoom)
    img.alpha_composite(im, (int(620 - im.width / 2), int(H - 150 - im.height)))
    layer, dr = text_layer()
    x0, y0 = 1080, 230
    a = ease_out(seg(t, 0.3, 1.0))
    dr.text((x0, y0 - 90), "外圈 5h　·　内圈 本周", font=font(46), fill=TEXT + (int(255 * a),))
    for i, (key, (name, col)) in enumerate(zip(("codex", "claude", "antigravity", "deepseek"), BRANDS)):
        q = DEMO[key]
        ra = ease_out(seg(t, 0.6 + i * 0.25, 1.2 + i * 0.25))
        y = y0 + i * 130
        dr.rounded_rectangle((x0, y, x0 + 700, y + 108), 20, fill=(30, 35, 52, int(235 * ra)), outline=col + (int(255 * ra),), width=3)
        dr.text((x0 + 30, y + 30), name, font=font(38), fill=TEXT + (int(255 * ra),))
        o, n = q.outer_pct * fill, q.inner_pct * fill
        lab = ("今日", "本周") if key == "deepseek" else ("5h", "周")
        dr.text((x0 + 330, y + 18), f"{lab[0]} {o:3.0f}%", font=font(36), fill=col + (int(255 * ra),))
        dr.text((x0 + 330, y + 60), f"{lab[1]} {n:3.0f}%", font=font(28, False), fill=MUTED + (int(255 * ra),))
        bar = 230 * (o / 100)
        dr.rounded_rectangle((x0 + 520, y + 36, x0 + 520 + 150, y + 50), 7, fill=(50, 56, 80, int(255 * ra)))
        dr.rounded_rectangle((x0 + 520, y + 36, x0 + 520 + max(14, bar * 150 / 230), y + 50), 7, fill=col + (int(255 * ra),))
    img.alpha_composite(layer)


def bubble_card(p: float) -> Image.Image:
    """Hover detail card in the app's #141926 style, revealed with progress p."""
    cw, ch = 520, 560
    card = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    d = ImageDraw.Draw(card)
    d.rounded_rectangle((0, 0, cw - 1, ch - 1), 28, fill=(20, 25, 38, 245), outline=(60, 70, 100, 255), width=3)
    text_center(d, cw / 2, 22, "AI额度", font(30), (203, 213, 225))
    y = 78
    rows = [("codex", "Codex", "5h 剩余 · 重置 02:40", "周 · 3天06时"),
            ("claude", "Claude", "5h 剩余 · 重置 03:15", "周 · 4天17时"),
            ("antigravity", "Antigravity", "5h 剩余 · 重置 04:05", "周 · 2天11时")]
    for i, (key, name, l5, lw) in enumerate(rows):
        a = ease_out(seg(p, 0.2 + i * 0.12, 0.6 + i * 0.12))
        q = DEMO[key]
        col = BRANDS[i][1]
        d.text((40, y), name, font=font(28), fill=col + (int(255 * a),))
        d.text((40, y + 38), f"{q.outer_pct:.0f}%", font=font(52), fill=(248, 250, 252, int(255 * a)))
        d.text((280, y + 38), f"{q.inner_pct:.0f}%", font=font(52), fill=(248, 250, 252, int(255 * a)))
        d.text((40, y + 102), l5, font=font(20, False), fill=(203, 213, 225, int(255 * a)))
        d.text((280, y + 102), lw, font=font(20, False), fill=(203, 213, 225, int(255 * a)))
        y += 140
    a = ease_out(seg(p, 0.6, 1.0))
    d.text((40, y), "DeepSeek", font=font(28), fill=BRANDS[3][1] + (int(255 * a),))
    d.text((240, y - 8), "¥40.09", font=font(46), fill=(248, 250, 252, int(255 * a)))
    s = 0.35 + 0.65 * back_out(p, 1.2)
    out = scaled(card, s)
    return with_alpha(out, ease_out(p * 1.6))


def scene_card(img, t, d):
    taskbar(img)
    pet = scaled(pet_img("chin", "dock", 300), 1.1)
    px, pbottom = 1715, H - 58
    img.alpha_composite(pet, (int(px - pet.width / 2), int(pbottom - pet.height)))
    # Cursor glides onto the pet, then the card pops above it.
    p = ease_in_out(seg(t, 0.2, 1.3))
    cx, cy = 400 + (px + 30 - 400) * p, 260 + (pbottom - 240 - 260) * p
    open_p = seg(t, 1.3, 2.1)
    if open_p > 0:
        card = shadowed(scaled(bubble_card(open_p), 0.88), 24, (0, 14), 140)
        cx_card = min(W - card.width / 2 + 20, px - 60)
        top = pbottom - pet.height + 40 - card.height  # card bottom just above the pet's head
        img.alpha_composite(card, (int(cx_card - card.width / 2), int(max(-30, top))))
    img.alpha_composite(CURSOR, (int(cx), int(cy)))
    layer, dr = text_layer()
    a = ease_out(seg(t, 1.6, 2.4))
    dr.text((150, 330), "悬停查看详情", font=font(72), fill=TEXT + (int(255 * a),))
    dr.text((154, 440), "精确百分比 · 重置倒计时", font=font(40, False), fill=MUTED + (int(255 * a),))
    img.alpha_composite(layer)


def scene_layouts(img, t, d):
    n = len(LAYOUT_STYLES)
    per = (d - 0.5) / n
    i = min(n - 1, int(t / per))
    key, label = LAYOUT_STYLES[i]
    local = seg(t, i * per, (i + 1) * per)
    pet = scaled(pet_img("chin", key, 300), 1.45 * (0.92 + 0.08 * back_out(seg(local, 0, 0.5))))
    paste_center(img, pet, W / 2, 470, ease_out(local * 4))
    layer, dr = text_layer()
    text_center(dr, W / 2, 80, f"{i + 1} / {n}　{label.split('：', 1)[-1]}", font(48), TEXT)
    # progress dots
    for j in range(n):
        x = W / 2 + (j - (n - 1) / 2) * 34
        c = ACCENT if j == i else (70, 78, 104)
        dr.ellipse((x - 8, 160 - 8, x + 8, 160 + 8), fill=c + (255,))
    img.alpha_composite(layer)


POSE_KEYS = [k for k in CUT if k not in ("happy", "worried")]


def scene_poses(img, t, d):
    split = d * 0.55
    layer, dr = text_layer()
    if t < split:
        per = split / len(POSE_KEYS)
        i = min(len(POSE_KEYS) - 1, int(t / per))
        local = seg(t, i * per, (i + 1) * per)
        sq = 1 + 0.06 * math.sin(local * math.pi)
        sp = sprite(POSE_KEYS[i], 560)
        sp = sp.resize((int(sp.width / sq), int(sp.height * sq)), Image.BILINEAR)
        img.alpha_composite(sp, (int(W / 2 - sp.width / 2), int(720 - sp.height)))
        # filmstrip of neighbours
        for k in (-2, -1, 1, 2):
            j = (i + k) % len(POSE_KEYS)
            s = sprite(POSE_KEYS[j], 260)
            paste_center(img, s, W / 2 + k * 380, 560, 0.35 if abs(k) == 1 else 0.15)
        text_center(dr, W / 2, 90, f"28 款立绘 · 5 组角色", font(52), TEXT)
    else:
        p = ease_out(seg(t, split, split + 0.6))
        for k, (pose, title, col) in enumerate((("happy", "额度充足", (110, 220, 150)), ("worried", "快见底了", (255, 110, 110)))):
            x = W / 2 + (k - 0.5) * 640
            bob = math.sin(t * 6 + k) * 8
            paste_center(img, sprite(pose, 520), x, 450 + bob, p)
            text_center(dr, x, 760, title, font(54), col, p)
    img.alpha_composite(layer)


CENTER_SHOTS = [rounded(fit(doc_image(f"control_{n}.png"), 1300, 820), 26) for n in ("overview", "poses", "settings")]
CENTER_SHOTS = [shadowed(s, 30, (0, 20), 170) for s in CENTER_SHOTS]


def scene_center(img, t, d):
    n = len(CENTER_SHOTS)
    per = d / n
    i = min(n - 1, int(t / per))
    local = seg(t, i * per, (i + 1) * per)
    shot = scaled(CENTER_SHOTS[i], 0.94 + 0.05 * local)
    slide = (1 - ease_out(seg(local, 0, 0.3))) * 120
    paste_center(img, shot, W / 2 + slide, 455, ease_out(seg(local, 0, 0.25)))


def shield(size=360) -> Image.Image:
    im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    s = size
    pts = [(s * 0.5, s * 0.05), (s * 0.88, s * 0.2), (s * 0.84, s * 0.58), (s * 0.5, s * 0.95), (s * 0.16, s * 0.58), (s * 0.12, s * 0.2)]
    d.polygon(pts, fill=(36, 48, 96, 255), outline=ACCENT + (255,))
    d.line(pts + [pts[0]], fill=ACCENT + (255,), width=10, joint="curve")
    d.line([(s * 0.32, s * 0.5), (s * 0.46, s * 0.64), (s * 0.7, s * 0.36)], fill=(120, 230, 160, 255), width=26, joint="curve")
    return im


SHIELD = shield()


def scene_privacy(img, t, d):
    p = back_out(seg(t, 0.1, 0.8))
    paste_center(img, scaled(SHIELD, 0.6 + 0.4 * p), 560, 470, ease_out(seg(t, 0.1, 0.5)))
    layer, dr = text_layer()
    items = ["不用复制 Cookie", "没有任何遥测", "数据只在本机处理"]
    for i, s in enumerate(items):
        a = ease_out(seg(t, 0.8 + i * 0.6, 1.4 + i * 0.6))
        y = 300 + i * 120
        x = 900 + 40 * (1 - a)
        dr.ellipse((x, y + 18, x + 36, y + 54), fill=(120, 230, 160, int(255 * a)))
        dr.text((x + 60, y), s, font=font(60), fill=TEXT + (int(255 * a),))
    img.alpha_composite(layer)


def scene_cta(img, t, d):
    pet = scaled(pet_img("chin", "dock", 300), 1.35)
    bob = math.sin(t * 3) * 6
    paste_center(img, pet, 1420, 470 + bob, ease_out(seg(t, 0, 0.5)))
    layer, dr = text_layer()
    a = ease_out(seg(t, 0.2, 0.9))
    dr.text((170, 210), "AI Quad Pet", font=font(120), fill=TEXT + (int(255 * a),))
    dr.text((176, 360), "开源 · 免费 · Windows 10 / 11", font=font(44, False), fill=(190, 200, 255, int(255 * a)))
    a2 = ease_out(seg(t, 1.2, 1.9))
    dr.rounded_rectangle((170, 470, 930, 560), 45, fill=(36, 42, 62, int(255 * a2)), outline=ACCENT + (int(255 * a2),), width=4)
    dr.text((214, 488), "github.com/CFDCF/AIQuadPet", font=font(42), fill=TEXT + (int(255 * a2),))
    a3 = ease_out(seg(t, 2.6, 3.3))
    dr.rounded_rectangle((170, 600, 620, 684), 42, fill=ACCENT + (int(255 * a3),))
    dr.text((214, 614), "下载 exe，双击运行", font=font(40), fill=(255, 255, 255, int(255 * a3)))
    img.alpha_composite(layer)


SCENE_FUNCS = {
    "hook": scene_hook, "intro": scene_intro, "rings": scene_rings, "card": scene_card,
    "layouts": scene_layouts, "poses": scene_poses, "center": scene_center,
    "privacy": scene_privacy, "cta": scene_cta,
}


# ------------------------------------------------------------------ timeline, audio, encode

def timeline() -> list[tuple[dict, float, float]]:
    durs = json.loads((BUILD / "durations.json").read_text(encoding="utf-8"))
    out, start = [], 0.0
    for sc in SCENES:
        d = VOICE_LEAD + durs[sc["id"]] + TAIL
        if sc["id"] == "cta":
            d += 1.2  # hold the end card
        out.append((sc, start, d))
        start += d
    return out


def frame(sc: dict, t: float, d: float) -> Image.Image:
    img = base()
    SCENE_FUNCS[sc["id"]](img, t, d)
    draw_subtitle(img, sc["sub"], ease_out(seg(t, 0.15, 0.45)) * (1 - seg(t, d - 0.25, d)))
    fade = min(seg(t, 0, FADE), 1 - seg(t, d - FADE, d)) if sc["id"] != "cta" else seg(t, 0, FADE) * (1 - seg(t, d - 0.6, d))
    if fade < 1:
        black = Image.new("RGBA", (W, H), (0, 0, 0, int(255 * (1 - fade))))
        img.alpha_composite(black)
    return img.convert("RGB")


SR = 48000


def read_voice(path: Path) -> np.ndarray:
    with wave.open(str(path)) as w:
        sr, n = w.getframerate(), w.getnframes()
        data = np.frombuffer(w.readframes(n), dtype=np.int16).astype(np.float32) / 32768.0
        if w.getnchannels() == 2:
            data = data.reshape(-1, 2).mean(axis=1)
    x_new = np.arange(int(len(data) * SR / sr)) * (sr / SR)
    return np.interp(x_new, np.arange(len(data)), data).astype(np.float32)


def synth_bgm(seconds: float) -> np.ndarray:
    """Soft original pad + pluck arpeggio, C - Am - F - G, 96 bpm."""
    n = int(seconds * SR)
    t = np.arange(n) / SR
    out = np.zeros(n, np.float32)
    chords = [(261.63, 329.63, 392.00), (220.00, 261.63, 329.63), (174.61, 220.00, 261.63), (196.00, 246.94, 293.66)]
    bar = 60 / 96 * 4
    for ci in range(int(seconds / bar) + 1):
        c = chords[ci % 4]
        s0 = int(ci * bar * SR)
        s1 = min(n, int((ci + 1) * bar * SR + 0.5 * SR))
        if s0 >= n:
            break
        tt = t[s0:s1] - ci * bar
        env = np.minimum(1, tt / 0.6) * np.exp(-np.maximum(0, tt - bar) * 3)
        pad = sum(np.sin(2 * np.pi * f * tt) + 0.5 * np.sin(2 * np.pi * f * 1.003 * tt) for f in c) / 9
        out[s0:s1] += (pad * env * 0.5).astype(np.float32)
        for k in range(8):  # eighth-note arpeggio, an octave up
            a0 = s0 + int(k * bar / 8 * SR)
            if a0 >= n:
                break
            f = c[k % 3] * 2
            ln = min(n - a0, int(0.45 * SR))
            ta = np.arange(ln) / SR
            out[a0:a0 + ln] += (np.sin(2 * np.pi * f * ta) * np.exp(-ta * 7) * 0.12).astype(np.float32)
    return out


def build_audio(tl, total: float) -> Path:
    n = int(total * SR) + SR
    voice = np.zeros(n, np.float32)
    for sc, start, _d in tl:
        v = read_voice(BUILD / f"voice_{sc['id']}.wav")
        s = int((start + VOICE_LEAD) * SR)
        voice[s:s + len(v)] += v[: n - s]
    # Ducking: music dips while the narrator speaks.
    env = np.convolve(np.abs(voice), np.ones(4800) / 4800, mode="same")
    duck = 1.0 - 0.55 * np.clip(env / (env.max() * 0.25 + 1e-9), 0, 1)
    bgm = synth_bgm(n / SR)[:n] * 0.22 * duck
    fade_out = np.clip((total - np.arange(n) / SR) / 2.0, 0, 1)
    fade_in = np.clip(np.arange(n) / SR / 1.0, 0, 1)
    mix = voice * 1.25 + bgm * fade_out * fade_in
    mix /= max(1.0, float(np.abs(mix).max()) / 0.95)
    stereo = np.repeat((mix * 32767).astype(np.int16)[:, None], 2, axis=1)
    path = BUILD / "mix.wav"
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(stereo.tobytes())
    return path


def main() -> None:
    BUILD.mkdir(exist_ok=True)
    OUT.mkdir(exist_ok=True)
    tl = timeline()
    if "--stills" in sys.argv:
        for sc, _s, d in tl:
            frame(sc, d * 0.7, d).save(BUILD / f"still_{sc['id']}.png")
            print("still", sc["id"])
        return
    total = tl[-1][1] + tl[-1][2]
    audio = build_audio(tl, total)
    video = BUILD / "video.mp4"
    proc = subprocess.Popen(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
         "-i", "-", "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p", str(video)],
        stdin=subprocess.PIPE,
    )
    nframes = int(round(total * FPS))
    k = 0
    for sc, start, d in tl:
        while k < nframes and k / FPS < start + d:
            proc.stdin.write(frame(sc, k / FPS - start, d).tobytes())
            k += 1
        print(f"{sc['id']:8s} done ({k}/{nframes} frames)", flush=True)
    proc.stdin.close()
    proc.wait()
    final = OUT / "AIQuadPet_promo.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-i", str(video), "-i", str(audio), "-c:v", "copy", "-c:a", "aac",
         "-b:a", "192k", "-shortest", "-movflags", "+faststart", str(final)],
        check=True,
    )
    print("wrote", final, round(total, 2), "s")


if __name__ == "__main__":
    main()
