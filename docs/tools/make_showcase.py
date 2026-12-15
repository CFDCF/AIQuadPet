"""Render the README showcase images from the real renderer + demo quotas.

Usage (from the project root):
    python docs/tools/make_showcase.py

Writes docs/images/hero.png, layouts.png and poses.png. Everything is drawn
from offline demo data, so no account or API key is needed.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from PIL import Image, ImageDraw, ImageFilter, ImageFont  # noqa: E402

from providers import make_demo_quotas  # noqa: E402
from renderer import LAYOUT_STYLES, POSE_CHOICES, POSE_GROUPS, load_cutouts, render_pet_composite  # noqa: E402

OUT = ROOT / "docs" / "images"
BG_TOP = (24, 28, 44)
BG_BOTTOM = (12, 14, 24)
CARD = (30, 35, 52)
CARD_EDGE = (52, 60, 86)
TEXT = (236, 239, 247)
MUTED = (150, 158, 182)
ACCENT = (77, 107, 254)


def font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont:
    names = ("msyhbd.ttc", "msyh.ttc") if bold else ("msyh.ttc", "msyhbd.ttc")
    for name in names + ("seguisb.ttf", "arialbd.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def gradient(w: int, h: int, top=BG_TOP, bottom=BG_BOTTOM) -> Image.Image:
    img = Image.new("RGB", (w, h))
    px = img.load()
    for y in range(h):
        t = y / max(1, h - 1)
        c = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3))
        for x in range(w):
            px[x, y] = c
    return img.convert("RGBA")


def glow(base: Image.Image, cx: int, cy: int, r: int, color, alpha: int) -> None:
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).ellipse((cx - r, cy - r, cx + r, cy + r), fill=color + (alpha,))
    layer = layer.filter(ImageFilter.GaussianBlur(r * 0.45))
    base.alpha_composite(layer)


def pet(cutouts, pose: str, layout: str, size: int = 190, ss: int = 4) -> Image.Image:
    img, _ = render_pet_composite(
        cutouts[pose], make_demo_quotas(), layout_style=layout, pet_size=size,
        supersample=ss, key_for_tk=False,
    )
    return img.convert("RGBA")


def fit(img: Image.Image, max_w: int, max_h: int) -> Image.Image:
    s = min(max_w / img.width, max_h / img.height)
    return img.resize((max(1, int(img.width * s)), max(1, int(img.height * s))), Image.LANCZOS)


def card(draw: ImageDraw.ImageDraw, box, radius: int = 18) -> None:
    draw.rounded_rectangle(box, radius=radius, fill=CARD, outline=CARD_EDGE, width=2)


def center_text(draw, cx, y, text, f, fill):
    w = draw.textlength(text, font=f)
    draw.text((cx - w / 2, y), text, font=f, fill=fill)


def make_hero(cutouts) -> None:
    W, H = 1280, 560
    img = gradient(W, H)
    glow(img, 930, 250, 260, ACCENT, 70)
    glow(img, 1120, 420, 160, (217, 119, 87), 45)
    d = ImageDraw.Draw(img)

    d.text((80, 120), "AI Quad Pet", font=font(64), fill=TEXT)
    d.text((82, 210), "AI 四模额度桌宠", font=font(34), fill=(190, 200, 255))
    lines = [
        "一只坐在任务栏上的 Q 版桌宠，",
        "实时显示 Codex · Claude · Antigravity · DeepSeek",
        "四个平台的剩余额度与余额。",
    ]
    for i, line in enumerate(lines):
        d.text((82, 285 + i * 38), line, font=font(22, bold=False), fill=MUTED)

    chips = [("Codex", (200, 205, 215)), ("Claude", (217, 119, 87)), ("Antigravity", (140, 130, 240)), ("DeepSeek", ACCENT)]
    x = 82
    for name, col in chips:
        f = font(18)
        w = int(d.textlength(name, font=f)) + 34
        d.rounded_rectangle((x, 420, x + w, 456), radius=18, fill=(36, 42, 62), outline=col, width=2)
        d.ellipse((x + 12, 433, x + 22, 443), fill=col)
        d.text((x + 26, 426), name, font=f, fill=TEXT)
        x += w + 12

    # Fake taskbar so the pet reads as "sitting on the desktop".
    d.rectangle((640, H - 44, W, H), fill=(18, 20, 30))
    d.line((640, H - 44, W, H - 44), fill=(48, 54, 76), width=1)
    p = fit(pet(cutouts, "chin", "dock", size=260), 460, 470)
    img.alpha_composite(p, (920 - p.width // 2, H - 44 - p.height + 6))

    img.convert("RGB").save(OUT / "hero.png", optimize=True)


def make_layouts(cutouts) -> None:
    cols, rows = 4, 2
    cw, ch, gap, pad, head = 300, 330, 20, 40, 90
    W = pad * 2 + cols * cw + (cols - 1) * gap
    H = head + pad + rows * ch + (rows - 1) * gap
    img = gradient(W, H)
    d = ImageDraw.Draw(img)
    d.text((pad, 30), "8 种圆环布局", font=font(34), fill=TEXT)
    d.text((pad + 250, 44), "外环 = 5 小时额度 · 内环 = 周额度（DeepSeek 为日 / 周预算）", font=font(18, bold=False), fill=MUTED)
    for i, (key, label) in enumerate(LAYOUT_STYLES):
        r, c = divmod(i, cols)
        x0, y0 = pad + c * (cw + gap), head + r * (ch + gap)
        card(d, (x0, y0, x0 + cw, y0 + ch))
        p = fit(pet(cutouts, "chin", key), cw - 30, ch - 70)
        img.alpha_composite(p, (x0 + (cw - p.width) // 2, y0 + 12 + (ch - 70 - p.height) // 2))
        short = label.split("：", 1)[-1]
        center_text(d, x0 + cw / 2, y0 + ch - 50, short, font(20), TEXT)
        center_text(d, x0 + cw / 2, y0 + ch - 24, key, font(14, bold=False), MUTED)
    img.convert("RGB").save(OUT / "layouts.png", optimize=True)


def make_poses(cutouts) -> None:
    labels = dict(POSE_CHOICES)
    cell, gap, pad, head, row_head = 150, 12, 40, 90, 44
    max_cols = 6
    rows_layout = []
    for gkey, gname, keys in POSE_GROUPS:
        chunks = [keys[i:i + max_cols] for i in range(0, len(keys), max_cols)]
        rows_layout.append((gname, len(keys), chunks))
    W = pad * 2 + max_cols * cell + (max_cols - 1) * gap
    H = head + pad + sum(row_head + len(ch) * (cell + 34 + gap) for _, _, ch in rows_layout)
    img = gradient(W, H)
    d = ImageDraw.Draw(img)
    d.text((pad, 30), "28 款立绘动作", font=font(34), fill=TEXT)
    d.text((pad + 250, 44), "5 组角色 · 可每 30 分钟随机轮换", font=font(18, bold=False), fill=MUTED)
    y = head
    for gname, n, chunks in rows_layout:
        d.text((pad, y + 6), f"{gname}  ·  {n}", font=font(22), fill=(190, 200, 255))
        y += row_head
        for chunk in chunks:
            for j, key in enumerate(chunk):
                x0 = pad + j * (cell + gap)
                card(d, (x0, y, x0 + cell, y + cell + 34), radius=14)
                sprite = cutouts[key]
                bbox = sprite.getbbox()
                if bbox:
                    sprite = sprite.crop(bbox)
                s = fit(sprite, cell - 18, cell - 14)
                img.alpha_composite(s, (x0 + (cell - s.width) // 2, y + cell - 4 - s.height))
                name = labels.get(key, key).split("·", 1)[-1].strip()
                center_text(d, x0 + cell / 2, y + cell + 4, name, font(15, bold=False), TEXT)
            y += cell + 34 + gap
    img.convert("RGB").save(OUT / "poses.png", optimize=True)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    cutouts = load_cutouts(ROOT / "assets")
    make_hero(cutouts)
    make_layouts(cutouts)
    make_poses(cutouts)
    for p in sorted(OUT.glob("*.png")):
        print(p.relative_to(ROOT), p.stat().st_size)


if __name__ == "__main__":
    main()
