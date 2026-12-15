# -*- coding: utf-8 -*-
"""Pillow-based supersampled renderer for chibi sprites, white-backed 4x2=8 double rings, and tray icons."""
from __future__ import annotations

import math
from pathlib import Path
import re

from PIL import Image, ImageDraw, ImageFont

from providers import SERVICE_ORDER, ServiceQuota

TRANSPARENT_HEX = "#ff00fe"
TRANSPARENT_RGB = (255, 0, 254)
MATTE_RGB = (68, 58, 62)  # matches warm-charcoal outlines with zero pink halo

LAYOUT_STYLES: tuple[tuple[str, str], ...] = (
    ("dock", "方案一：白瓷四联底座"),
    ("dark_dock", "方案二：暗夜玻璃底座"),
    ("brooch", "方案三：星环徽章下弧"),
    ("arc", "方案四：纯净下弧四环"),
    ("wings", "方案五：左右双翼悬浮"),
    ("orbit", "方案六：四角星轨环绕"),
    ("crown", "方案七：头顶星冠拱环"),
    ("sidebar_r", "方案八：右侧竖排挂件"),
)

POSE_CHOICES: tuple[tuple[str, str], ...] = (
    ("chin", "A款 · 托腮卖萌"),
    ("standing", "B款 · 优雅站姿"),
    ("wink", "日常 · 眨眼招手"),
    ("sleepy", "日常 · 犯困打盹"),
    ("tea", "悠闲 · 捧杯喝奶茶"),
    ("coding", "认真 · 敲代码打字"),
    ("heart", "可爱 · 双手比心"),
    ("peace", "元气 · 双手比耶"),
    ("happy", "高额 · 开心撒花"),
    ("worried", "低额 · 委屈含泪"),
    ("pinch", "手工 · 捏脸包子脸"),
    ("bonk", "手工 · 戳头开心"),
    ("ds_bust_smile", "DeepSeek · 托腮笑"),
    ("ds_bust_wink", "DeepSeek · 眨眼比心"),
    ("ds_bust_peace", "DeepSeek · 元气比耶"),
    ("ds_bust_shy", "DeepSeek · 抱鲸乖巧"),
    ("gemini_bust_chin", "Gemini · 托腮星眸"),
    ("gemini_bust_peace", "Gemini · 元气比耶"),
    ("gemini_bust_star", "Gemini · 捧水晶星"),
    ("gemini_bust_wink", "Gemini · 眨眼招手"),
    ("claude_bust_book", "Claude · 抱书微笑"),
    ("claude_bust_think", "Claude · 托腮思考"),
    ("claude_bust_tea", "Claude · 捧茶悠闲"),
    ("claude_bust_wave", "Claude · 温柔挥手"),
    ("gpt_bust_hug", "GPT · 伸手抱抱"),
    ("gpt_bust_wink", "GPT · 眨眼托腮"),
    ("gpt_bust_peace", "GPT · 元气比耶"),
    ("gpt_bust_cheer", "GPT · 开心挥手"),
)

POSE_GROUPS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (
        "classic",
        "经典合体",
        ("chin", "standing", "wink", "sleepy", "tea", "coding", "heart", "peace", "happy", "worried", "pinch", "bonk"),
    ),
    (
        "deepseek",
        "DeepSeek 蓝鲸",
        ("ds_bust_smile", "ds_bust_wink", "ds_bust_peace", "ds_bust_shy"),
    ),
    (
        "gemini",
        "Gemini 双子猫",
        ("gemini_bust_chin", "gemini_bust_peace", "gemini_bust_star", "gemini_bust_wink"),
    ),
    (
        "claude",
        "Claude 克洛德",
        ("claude_bust_book", "claude_bust_think", "claude_bust_tea", "claude_bust_wave"),
    ),
    (
        "gpt",
        "GPT 小吉龙娘",
        ("gpt_bust_hug", "gpt_bust_wink", "gpt_bust_peace", "gpt_bust_cheer"),
    ),
)

CODEX_THEMES = {
    "mono": {
        "outer": (30, 41, 59),
        "inner": (100, 116, 139),
        "emblem": (17, 24, 39),
        "track_outer": (226, 232, 240),
        "track_inner": (241, 245, 249),
    },
    "pink": {
        "outer": (236, 72, 153),
        "inner": (244, 114, 182),
        "emblem": (190, 24, 93),
        "track_outer": (252, 231, 243),
        "track_inner": (253, 242, 248),
    },
    "gold": {
        "outer": (217, 119, 6),
        "inner": (245, 158, 11),
        "emblem": (146, 64, 14),
        "track_outer": (254, 243, 199),
        "track_inner": (255, 251, 235),
    },
    "crimson": {
        "outer": (225, 29, 72),
        "inner": (251, 113, 133),
        "emblem": (159, 18, 57),
        "track_outer": (255, 228, 230),
        "track_inner": (255, 241, 242),
    },
}

# All 4 models share crisp pure-white ring backing (#FFFFFF) with warm-charcoal rim
RING_PALETTES = {
    "codex": CODEX_THEMES["mono"],
    "claude": {
        "outer": (234, 88, 12),
        "inner": (251, 146, 60),
        "emblem": (234, 88, 12),
        "track_outer": (255, 237, 213),
        "track_inner": (255, 247, 237),
    },
    "antigravity": {
        "outer": (99, 102, 241),
        "inner": (167, 139, 250),
        "emblem": (99, 102, 241),
        "track_outer": (237, 233, 254),
        "track_inner": (245, 243, 255),
    },
    "deepseek": {
        "outer": (37, 99, 235),
        "inner": (96, 165, 250),
        "emblem": (77, 107, 254),
        "track_outer": (219, 234, 254),
        "track_inner": (239, 246, 255),
    },
}

_font_cache: dict[int, ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}


def get_ring_palette(model_key: str, codex_theme: str = "mono") -> dict:
    if model_key == "codex":
        return CODEX_THEMES.get(codex_theme, CODEX_THEMES["mono"])
    return RING_PALETTES[model_key]


def load_font(size: int):
    if size in _font_cache:
        return _font_cache[size]
    for name in ("seguisb.ttf", "segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"):
        try:
            f = ImageFont.truetype(name, size)
            _font_cache[size] = f
            return f
        except OSError:
            continue
    f = ImageFont.load_default()
    _font_cache[size] = f
    return f


def load_cutouts(assets_dir: Path) -> dict[str, Image.Image]:
    """Load all transparent RGBA chibi cutouts from assets/."""
    names = {
        "chin": "cutout_chin_idle.png",
        "standing": "cutout_standing_idle.png",
        "wink": "cutout_peek_wink.png",
        "sleepy": "cutout_sleepy_nap.png",
        "tea": "cutout_sip_tea.png",
        "coding": "cutout_laptop_work.png",
        "heart": "cutout_finger_heart.png",
        "peace": "cutout_peace_cheer.png",
        "happy": "cutout_happy_full.png",
        "worried": "cutout_low_quota.png",
        "pinch": "cutout_pinch_squish.png",
        "bonk": "cutout_bonk_duang.png",
        "ds_bust_smile": "cutout_ds_bust_smile.png",
        "ds_bust_wink": "cutout_ds_bust_wink.png",
        "ds_bust_peace": "cutout_ds_bust_peace.png",
        "ds_bust_shy": "cutout_ds_bust_shy.png",
        "gemini_bust_chin": "cutout_gemini_bust_chin.png",
        "gemini_bust_peace": "cutout_gemini_bust_peace.png",
        "gemini_bust_star": "cutout_gemini_bust_star.png",
        "gemini_bust_wink": "cutout_gemini_bust_wink.png",
        "claude_bust_book": "cutout_claude_bust_book.png",
        "claude_bust_think": "cutout_claude_bust_think.png",
        "claude_bust_tea": "cutout_claude_bust_tea.png",
        "claude_bust_wave": "cutout_claude_bust_wave.png",
        "gpt_bust_hug": "cutout_gpt_bust_hug.png",
        "gpt_bust_wink": "cutout_gpt_bust_wink.png",
        "gpt_bust_peace": "cutout_gpt_bust_peace.png",
        "gpt_bust_cheer": "cutout_gpt_bust_cheer.png",
    }
    out: dict[str, Image.Image] = {}
    for key, fname in names.items():
        p = assets_dir / fname
        if p.exists():
            with Image.open(p) as im:
                out[key] = im.convert("RGBA")
    return out


def ensure_app_icon(chibi_path: Path, ico_path: Path) -> None:
    """Create multi-size pet.ico from cutout_chin_idle.png."""
    if ico_path.exists() or not chibi_path.exists():
        return
    try:
        with Image.open(chibi_path) as src:
            im = src.convert("RGBA")
            side = max(im.size)
            sq = Image.new("RGBA", (side, side), (0, 0, 0, 0))
            sq.paste(im, ((side - im.width) // 2, (side - im.height) // 2))
            ico_path.parent.mkdir(parents=True, exist_ok=True)
            sq.save(ico_path, format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    except Exception:  # noqa: BLE001
        pass


def _draw_thick_arc(draw: ImageDraw.ImageDraw, cx: float, cy: float, r: float, start_deg: float, sweep_deg: float, color: tuple, width: float) -> None:
    if sweep_deg <= 0.5:
        return
    box = (cx - r, cy - r, cx + r, cy + r)
    w = max(1, round(width))
    draw.arc(box, start=start_deg, end=start_deg + sweep_deg, fill=color, width=w)
    cap_r = max(1.0, width * 0.48)
    for deg in (start_deg, start_deg + sweep_deg):
        rad = math.radians(deg)
        px = cx + math.cos(rad) * r
        py = cy + math.sin(rad) * r
        draw.ellipse((px - cap_r, py - cap_r, px + cap_r, py + cap_r), fill=color)


def draw_openai_blossom(draw: ImageDraw.ImageDraw, cx: float, cy: float, radius: float, color: tuple, stroke_w: float) -> None:
    """Draw interlocking 6-petal OpenAI blossom."""
    a_hex = 0.22 * radius
    r_loop = 0.30 * radius
    d_rad = 0.58 * radius
    d_tan = a_hex - r_loop
    u_end = -0.57735 * a_hex
    u_start = (0.5 * a_hex + r_loop) / 0.866025
    sw = max(1, round(stroke_w))

    for i in range(6):
        a_deg = i * 60.0
        a = math.radians(a_deg)
        ux, uy = math.cos(a), math.sin(a)
        vx, vy = -math.sin(a), math.cos(a)

        acx = cx + d_rad * ux + d_tan * vx
        acy = cy + d_rad * uy + d_tan * vy

        p_inner_end = (cx + u_end * ux + a_hex * vx, cy + u_end * uy + a_hex * vy)
        p_arc_start = (cx + d_rad * ux + a_hex * vx, cy + d_rad * uy + a_hex * vy)
        p_arc_end = (cx + d_rad * ux + (a_hex - 2 * r_loop) * vx, cy + d_rad * uy + (a_hex - 2 * r_loop) * vy)
        p_inner_start = (cx + u_start * ux + (a_hex - 2 * r_loop) * vx, cy + u_start * uy + (a_hex - 2 * r_loop) * vy)

        draw.line([p_inner_end, p_arc_start], fill=color, width=sw)
        draw.line([p_arc_end, p_inner_start], fill=color, width=sw)
        draw.arc(
            (acx - r_loop, acy - r_loop, acx + r_loop, acy + r_loop),
            start=a_deg - 90.0,
            end=a_deg + 90.0,
            fill=color,
            width=sw,
        )


def _draw_center_emblem(draw: ImageDraw.ImageDraw, model_key: str, cx: float, cy: float, inner_rad: float, size: float, codex_theme: str = "mono") -> None:
    pal = get_ring_palette(model_key, codex_theme)
    em_col = pal["emblem"] + (255,)
    em_r = inner_rad * 0.58

    if model_key == "codex":
        draw_openai_blossom(draw, cx, cy, inner_rad * 0.72, em_col, max(1.4, size * 0.044))
    elif model_key == "claude":
        sw = max(1.4, size * 0.042)
        for i in range(8):
            a = i * math.pi / 4.0
            r1 = em_r * 0.22
            r2 = em_r * (0.94 if i % 2 == 0 else 0.72)
            draw.line(
                [(cx + math.cos(a) * r1, cy + math.sin(a) * r1), (cx + math.cos(a) * r2, cy + math.sin(a) * r2)],
                fill=em_col,
                width=max(1, round(sw)),
            )
    elif model_key == "antigravity":
        s = em_r * 1.02
        pts = [
            (cx, cy - s),
            (cx + s * 0.26, cy - s * 0.26),
            (cx + s, cy),
            (cx + s * 0.26, cy + s * 0.26),
            (cx, cy + s),
            (cx - s * 0.26, cy + s * 0.26),
            (cx - s, cy),
            (cx - s * 0.26, cy - s * 0.26),
        ]
        draw.polygon(pts, fill=em_col)
    else:  # deepseek official vector whale
        wh_sz = inner_rad * 1.54
        sc = wh_sz / 24.0
        ox, oy = cx - 12.0 * sc, cy - 12.0 * sc
        outer_pts, crescent_pts, eye_box = _deepseek_whale_geometry(sc, ox, oy)
        draw.polygon(outer_pts, fill=em_col)
        draw.polygon(crescent_pts, fill=(255, 255, 255, 255))
        draw.ellipse(eye_box, fill=(255, 255, 255, 255))


_SVG_TOKEN_RE = re.compile(r"[MmCcAaZz]|[+-]?(?:\d+\.?\d*|\.\d+)")
_DEEPSEEK_OUTER_D = (
    "M23.748 4.482c-.254-.124-.364.113-.512.234-.051.039-.094.09-.137.136"
    "-.372.397-.806.657-1.373.626-.829-.046-1.537.214-2.163.848-.133-.782"
    "-.575-1.248-1.247-1.548-.352-.156-.708-.311-.955-.65-.172-.241-.219-.51"
    "-.305-.774-.055-.16-.11-.323-.293-.35-.2-.031-.278.136-.356.276-.313.572"
    "-.434 1.202-.422 1.84.027 1.436.633 2.58 1.838 3.393.137.093.172.187.129.323"
    "-.082.28-.18.552-.266.833-.055.179-.137.217-.329.14a5.526 5.526 0 0 1"
    "-1.736-1.18c-.857-.828-1.631-1.742-2.597-2.458a11.365 11.365 0 0 0-.689-.471"
    "c-.985-.957.13-1.743.388-1.836.27-.098.093-.432-.779-.428-.872.004-1.67.295"
    "-2.687.684a3.055 3.055 0 0 1-.465.137 9.597 9.597 0 0 0-2.883-.102"
    "c-1.885.21-3.39 1.102-4.497 2.623C.082 8.606-.231 10.684.152 12.85"
    "c.403 2.284 1.569 4.175 3.36 5.653 1.858 1.533 3.997 2.284 6.438 2.14"
    " 1.482-.085 3.133-.284 4.994-1.86.47.234.962.327 1.78.397.63.059 1.236-.03"
    " 1.705-.128.735-.156.684-.837.419-.961-2.155-1.004-1.682-.595-2.113-.926"
    " 1.096-1.296 2.746-2.642 3.392-7.003.05-.347.007-.565 0-.845-.004-.17"
    ".035-.237.23-.256a4.173 4.173 0 0 0 1.545-.475c1.396-.763 1.96-2.015"
    " 2.093-3.517.02-.23-.004-.467-.247-.588z"
)
_DEEPSEEK_CRESCENT_D = (
    "M11.581 18c-2.089-1.642-3.102-2.183-3.52-2.16-.392.024-.321.471-.235.763"
    ".09.288.207.486.371.739.114.167.192.416-.113.603-.673.416-1.842-.14"
    "-1.897-.167-1.361-.802-2.5-1.86-3.301-3.307-.774-1.393-1.224-2.887"
    "-1.298-4.482-.02-.386.093-.522.477-.592a4.696 4.696 0 0 1 1.529-.039"
    "c2.132.312 3.946 1.265 5.468 2.774.868.86 1.525 1.887 2.202 2.891"
    ".72 1.066 1.494 2.082 2.48 2.914.348.292.625.514.891.677"
    "-.802.09-2.14.11-3.054-.614z"
)


def _svg_arc_points(
    x1: float, y1: float, rx: float, ry: float, phi_deg: float,
    fa: int, fs: int, x2: float, y2: float,
) -> list[tuple[float, float]]:
    if abs(x1 - x2) < 1e-6 and abs(y1 - y2) < 1e-6:
        return []
    rx, ry = abs(rx), abs(ry)
    if rx < 1e-6 or ry < 1e-6:
        return [(x2, y2)]
    phi = math.radians(phi_deg)
    cp, sp = math.cos(phi), math.sin(phi)
    dx2, dy2 = (x1 - x2) * 0.5, (y1 - y2) * 0.5
    x1p = cp * dx2 + sp * dy2
    y1p = -sp * dx2 + cp * dy2
    lam = (x1p * x1p) / (rx * rx) + (y1p * y1p) / (ry * ry)
    if lam > 1.0:
        sl = math.sqrt(lam)
        rx *= sl
        ry *= sl
    rx2, ry2 = rx * rx, ry * ry
    x1p2, y1p2 = x1p * x1p, y1p * y1p
    num = max(0.0, rx2 * ry2 - rx2 * y1p2 - ry2 * x1p2)
    den = rx2 * y1p2 + ry2 * x1p2
    fac = math.sqrt(num / den) if den > 1e-9 else 0.0
    if fa == fs:
        fac = -fac
    cxp = fac * (rx * y1p) / ry
    cyp = fac * (-ry * x1p) / rx
    cx = cp * cxp - sp * cyp + (x1 + x2) * 0.5
    cy = sp * cxp + cp * cyp + (y1 + y2) * 0.5

    def _ang(ux: float, uy: float, vx: float, vy: float) -> float:
        dot = ux * vx + uy * vy
        mag = math.hypot(ux, uy) * math.hypot(vx, vy)
        ang = math.acos(max(-1.0, min(1.0, dot / max(1e-9, mag))))
        return -ang if (ux * vy - uy * vx) < 0 else ang

    vx1, vy1 = (x1p - cxp) / rx, (y1p - cyp) / ry
    vx2, vy2 = (-x1p - cxp) / rx, (-y1p - cyp) / ry
    theta1 = _ang(1.0, 0.0, vx1, vy1)
    dtheta = _ang(vx1, vy1, vx2, vy2)
    if fs == 0 and dtheta > 0:
        dtheta -= 2.0 * math.pi
    elif fs == 1 and dtheta < 0:
        dtheta += 2.0 * math.pi

    steps = max(4, min(24, int(math.ceil(abs(dtheta) / (math.pi / 12.0)))))
    out: list[tuple[float, float]] = []
    for i in range(1, steps + 1):
        a = theta1 + dtheta * (i / steps)
        ex, ey = rx * math.cos(a), ry * math.sin(a)
        out.append((cp * ex - sp * ey + cx, sp * ex + cp * ey + cy))
    return out


def _svg_subpath_to_points(d: str, scale: float, ox: float, oy: float) -> list[tuple[float, float]]:
    tokens = _SVG_TOKEN_RE.findall(d)
    pts: list[tuple[float, float]] = []
    i = 0
    cmd = ""
    cx = cy = sx = sy = 0.0
    while i < len(tokens):
        tok = tokens[i]
        if tok.isalpha():
            cmd = tok
            i += 1
            if cmd in ("Z", "z"):
                cx, cy = sx, sy
            continue
        if cmd in ("M", "m"):
            x, y = float(tok), float(tokens[i + 1])
            i += 2
            if cmd == "m":
                x += cx
                y += cy
            cx, cy = x, y
            sx, sy = x, y
            pts.append((ox + cx * scale, oy + cy * scale))
            cmd = "l" if cmd == "m" else "L"
        elif cmd in ("C", "c"):
            x1, y1, x2, y2, x, y = (float(tokens[i + k]) for k in range(6))
            i += 6
            if cmd == "c":
                x1 += cx; y1 += cy
                x2 += cx; y2 += cy
                x += cx; y += cy
            p0 = (cx, cy)
            for s_idx in range(1, 7):
                t = s_idx / 6.0
                mt = 1.0 - t
                bx = mt**3 * p0[0] + 3 * mt**2 * t * x1 + 3 * mt * t**2 * x2 + t**3 * x
                by = mt**3 * p0[1] + 3 * mt**2 * t * y1 + 3 * mt * t**2 * y2 + t**3 * y
                pts.append((ox + bx * scale, oy + by * scale))
            cx, cy = x, y
        elif cmd in ("A", "a"):
            rx, ry, phi = float(tokens[i]), float(tokens[i + 1]), float(tokens[i + 2])
            fa, fs = int(float(tokens[i + 3])), int(float(tokens[i + 4]))
            x, y = float(tokens[i + 5]), float(tokens[i + 6])
            i += 7
            if cmd == "a":
                x += cx
                y += cy
            for ax, ay in _svg_arc_points(cx, cy, rx, ry, phi, fa, fs, x, y):
                pts.append((ox + ax * scale, oy + ay * scale))
            cx, cy = x, y
        else:
            i += 1
    return pts


def _deepseek_whale_geometry(scale: float, ox: float, oy: float) -> tuple[list[tuple[float, float]], list[tuple[float, float]], tuple[float, float, float, float]]:
    outer_pts = _svg_subpath_to_points(_DEEPSEEK_OUTER_D, scale, ox, oy)
    crescent_pts = _svg_subpath_to_points(_DEEPSEEK_CRESCENT_D, scale, ox, oy)
    # Prominent slanted-oval eye cutout in official DeepSeek whale mark
    ex, ey = ox + 14.55 * scale, oy + 12.25 * scale
    erx, ery = 1.08 * scale, 0.82 * scale
    return outer_pts, crescent_pts, (ex - erx, ey - ery, ex + erx, ey + ery)


BADGE_ICON_COLORS: dict[str, tuple[int, int, int]] = {
    "claude": (249, 115, 22),
    "antigravity": (129, 140, 248),
    "deepseek": (77, 107, 254),
}
BADGE_CODEX_COLORS: dict[str, tuple[int, int, int]] = {
    "mono": (226, 232, 240),
    "pink": (244, 114, 182),
    "gold": (251, 191, 36),
    "crimson": (251, 113, 133),
}


def render_service_badge_icon(
    model_key: str,
    size_px: int = 14,
    bg_rgb: tuple[int, int, int] = (20, 25, 38),
    codex_theme: str = "mono",
    alpha: float = 1.0,
) -> Image.Image:
    """Render 4x-supersampled dark-surface brand icon composited cleanly onto bg_rgb."""
    sz = max(8, int(size_px))
    ss = 4
    hi_sz = sz * ss
    hi = Image.new("RGBA", (hi_sz, hi_sz), (0, 0, 0, 0))
    draw = ImageDraw.Draw(hi)
    c = hi_sz * 0.5

    if model_key == "codex":
        rgb = BADGE_CODEX_COLORS.get(codex_theme, (226, 232, 240))
        draw_openai_blossom(draw, c, c, c * 0.86, rgb + (255,), max(2.0, hi_sz * 0.088))
    elif model_key == "claude":
        rgb = BADGE_ICON_COLORS["claude"]
        col = rgb + (255,)
        sw = max(2.2, round(hi_sz * 0.10))
        r_in = c * 0.18
        for i in range(8):
            a = i * math.pi / 4.0
            r_out = c * (0.90 if i % 2 == 0 else 0.70)
            draw.line(
                [(c + math.cos(a) * r_in, c + math.sin(a) * r_in), (c + math.cos(a) * r_out, c + math.sin(a) * r_out)],
                fill=col,
                width=sw,
            )
        cd = c * 0.22
        draw.ellipse((c - cd, c - cd, c + cd, c + cd), fill=col)
    elif model_key == "antigravity":
        rgb = BADGE_ICON_COLORS["antigravity"]
        s = c * 0.90
        pts = [
            (c, c - s),
            (c + s * 0.27, c - s * 0.27),
            (c + s, c),
            (c + s * 0.27, c + s * 0.27),
            (c, c + s),
            (c - s * 0.27, c + s * 0.27),
            (c - s, c),
            (c - s * 0.27, c - s * 0.27),
        ]
        draw.polygon(pts, fill=rgb + (255,))
    else:  # deepseek official #4D6BFE vector whale with transparent cutouts
        rgb = BADGE_ICON_COLORS["deepseek"]
        mask = Image.new("L", (hi_sz, hi_sz), 0)
        md = ImageDraw.Draw(mask)
        sc = (hi_sz * 0.94) / 24.0
        ox = (hi_sz - 24.0 * sc) * 0.5
        oy = (hi_sz - 24.0 * sc) * 0.5
        outer_pts, crescent_pts, eye_box = _deepseek_whale_geometry(sc, ox, oy)
        md.polygon(outer_pts, fill=255)
        md.polygon(crescent_pts, fill=0)
        md.ellipse(eye_box, fill=0)
        hi.paste(rgb + (255,), (0, 0), mask=mask)

    icon_rgba = hi.resize((sz, sz), Image.LANCZOS)
    a_mul = min(1.0, max(0.0, float(alpha)))
    if a_mul < 0.999:
        ch_a = icon_rgba.getchannel("A").point(lambda v: round(v * a_mul))
    else:
        ch_a = icon_rgba.getchannel("A")
    bg = Image.new("RGB", (sz, sz), bg_rgb)
    bg.paste(icon_rgba.convert("RGB"), mask=ch_a)
    return bg


def draw_double_ring_jewel(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    size: float,
    model_key: str,
    quota: ServiceQuota | None,
    ring_mode: str = "remaining",
    codex_theme: str = "mono",
) -> None:
    """Render one crisp white-backed double-concentric jewel ring (outer = 5h/daily, inner = weekly)."""
    pal = get_ring_palette(model_key, codex_theme)
    r = size * 0.5
    # Subtle drop shadow + pure white enamel backing + anime warm-charcoal outline
    draw.ellipse((cx - r - 1.5, cy - r + 1.5, cx + r + 1.5, cy + r + 2.5), fill=(30, 35, 50, 95))
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(255, 255, 255, 255))
    draw.ellipse(
        (cx - r + 0.5, cy - r + 0.5, cx + r - 0.5, cy + r - 0.5),
        outline=(75, 62, 68, 245),
        width=max(1, round(size * 0.032)),
    )

    outer_stroke = max(2.2, size * 0.095)
    inner_stroke = max(1.8, size * 0.080)
    outer_rad = r - outer_stroke * 0.95 - size * 0.035
    inner_rad = outer_rad - outer_stroke * 0.55 - inner_stroke * 0.55 - size * 0.055

    outer_col = pal["outer"]
    inner_col = pal["inner"]
    outer_pct = quota.outer_pct if (quota and quota.outer_pct is not None) else 0.0
    inner_pct = quota.inner_pct if (quota and quota.inner_pct is not None) else 0.0
    if ring_mode == "used":
        if quota and quota.outer_pct is not None:
            outer_pct = 100.0 - outer_pct
        if quota and quota.inner_pct is not None:
            inner_pct = 100.0 - inner_pct

    is_offline = not quota or not quota.ok
    low_warn = bool(quota and quota.ok and ((quota.outer_pct is not None and quota.outer_pct <= 20.0) or (quota.inner_pct is not None and quota.inner_pct <= 20.0)))

    track_outer = (226, 232, 240, 220) if is_offline else pal["track_outer"] + (255,)
    track_inner = (241, 245, 249, 220) if is_offline else pal["track_inner"] + (255,)
    draw.ellipse(
        (cx - outer_rad, cy - outer_rad, cx + outer_rad, cy + outer_rad),
        outline=track_outer,
        width=max(1, round(outer_stroke)),
    )
    draw.ellipse(
        (cx - inner_rad, cy - inner_rad, cx + inner_rad, cy + inner_rad),
        outline=track_inner,
        width=max(1, round(inner_stroke)),
    )

    if not is_offline:
        if outer_pct > 0:
            _draw_thick_arc(draw, cx, cy, outer_rad, -90.0, 360.0 * (outer_pct / 100.0), outer_col + (255,), outer_stroke)
        if inner_pct > 0:
            _draw_thick_arc(draw, cx, cy, inner_rad, -90.0, 360.0 * (inner_pct / 100.0), inner_col + (255,), inner_stroke)

    _draw_center_emblem(draw, model_key, cx, cy, inner_rad, size, codex_theme=codex_theme)

    if low_warn:
        dr = max(2.8, size * 0.095)
        dx, dy = cx + r * 0.70, cy - r * 0.70
        draw.ellipse((dx - dr - 1, dy - dr - 1, dx + dr + 1, dy + dr + 1), fill=(255, 255, 255, 255))
        draw.ellipse((dx - dr, dy - dr, dx + dr, dy + dr), fill=(239, 68, 68, 255))


def rgba_to_tk_keyed(rgba: Image.Image) -> Image.Image:
    """Composite semi-transparent edges over matte before #ff00fe chromakeying (zero pink halo)."""
    alpha = rgba.getchannel("A")
    base = Image.new("RGB", rgba.size, MATTE_RGB)
    base.paste(rgba.convert("RGB"), mask=alpha)
    keyed = Image.new("RGB", rgba.size, TRANSPARENT_RGB)
    mask = alpha.point(lambda a: 255 if a >= 90 else 0)
    keyed.paste(base, mask=mask)
    return keyed


def squash_composite_for_tk(base_rgba: Image.Image, sx: float, sy: float) -> Image.Image:
    """Fast bottom-anchored BILINEAR squash + chromakey for buttery 120fps bounce animations."""
    if abs(sx - 1.0) < 1e-4 and abs(sy - 1.0) < 1e-4:
        return rgba_to_tk_keyed(base_rgba)
    nw = max(1, round(base_rgba.width * sx))
    nh = max(1, round(base_rgba.height * sy))
    scaled = base_rgba.resize((nw, nh), Image.BILINEAR)
    return rgba_to_tk_keyed(scaled)


def render_pet_composite(
    chibi_rgba: Image.Image,
    quotas: dict[str, ServiceQuota],
    layout_style: str = "dock",
    pet_size: int = 190,
    sx: float = 1.0,
    sy: float = 1.0,
    ring_mode: str = "remaining",
    codex_theme: str = "mono",
    supersample: int = 2,
    key_for_tk: bool = True,
) -> tuple[Image.Image, dict]:
    """Render compact pet + white-backed 4x2=8 double rings across 8 selectable layout styles."""
    ss = max(1, supersample)
    chibi_h = float(pet_size)
    aspect = chibi_rgba.width / max(1, chibi_rgba.height)
    chibi_w = chibi_h * aspect

    if layout_style in ("brooch", "arc"):
        jewel_size = max(38.0, chibi_h * 0.255)
        halo_d = chibi_h * 0.98
        arc_r = halo_d * 0.525
        r_j = jewel_size * 0.5
        pad = 10.0
        max_hx = max(halo_d * 0.5 + 4.0, arc_r * math.cos(math.radians(42.0)) + r_j, chibi_w * 0.5) + pad
        top_ext = halo_d * 0.54 + pad
        bot_ext = arc_r * math.sin(math.radians(73.0)) + r_j + pad
        canvas_w = int(math.ceil(max_hx * 2.0))
        canvas_h = int(math.ceil(top_ext + bot_ext))
    elif layout_style == "wings":
        jewel_size = max(35.0, chibi_h * 0.225)
        r_j = jewel_size * 0.5
        wing_rx = min(92.0, chibi_w * 0.42 + r_j * 0.42)
        max_hx = max(wing_rx + r_j, chibi_w * 0.5) + 8.0
        canvas_w = int(math.ceil(max_hx * 2.0))
        canvas_h = int(math.ceil(chibi_h + 16.0))
    elif layout_style == "orbit":
        jewel_size = max(34.0, chibi_h * 0.215)
        r_j = jewel_size * 0.5
        orbit_rx = min(88.0, chibi_w * 0.44 + r_j * 0.30)
        orbit_ry = chibi_h * 0.33
        max_hx = max(orbit_rx + r_j, chibi_w * 0.5) + 8.0
        canvas_w = int(math.ceil(max_hx * 2.0))
        canvas_h = int(math.ceil(max(chibi_h, (orbit_ry + r_j) * 2.0) + 18.0))
    elif layout_style == "crown":
        jewel_size = max(34.0, chibi_h * 0.215)
        r_j = jewel_size * 0.5
        crown_r = min(92.0, chibi_h * 0.46)
        crown_cy_rel = 8.0 + r_j + crown_r * math.sin(math.radians(74.0))
        chibi_top_rel = 8.0 + jewel_size * 1.05
        max_hx = max(crown_r * math.cos(math.radians(42.0)) + r_j, chibi_w * 0.5) + 10.0
        canvas_w = int(math.ceil(max_hx * 2.0))
        canvas_h = int(math.ceil(chibi_top_rel + chibi_h + 6.0))
    elif layout_style == "sidebar_r":
        jewel_size = max(34.0, chibi_h * 0.215)
        r_j = jewel_size * 0.5
        sb_bow = 5.0
        max_w_limit = max(242.0, float(pet_size) * 1.27)
        raw_span = chibi_w + jewel_size + sb_bow + 14.0
        overlap = max(0.0, raw_span - max_w_limit)
        canvas_w = int(math.ceil(min(max_w_limit, raw_span)))
        canvas_h = int(math.ceil(chibi_h + 16.0))
    else:
        jewel_size = max(34.0, chibi_h * 0.215)
        gap = jewel_size * 0.14
        dock_w = jewel_size * 4.0 + gap * 3.0 + jewel_size * 0.44
        dock_h = jewel_size + jewel_size * 0.28
        canvas_w = max(int(math.ceil(dock_w + 20)), int(math.ceil(chibi_w + 20)))
        canvas_h = int(math.ceil(chibi_h + dock_h - jewel_size * 0.20 + 16))

    hi = Image.new("RGBA", (canvas_w * ss, canvas_h * ss), (0, 0, 0, 0))
    draw = ImageDraw.Draw(hi)
    cx = canvas_w * 0.5 * ss

    dw = max(1, round(chibi_w * sx * ss))
    dh = max(1, round(chibi_h * sy * ss))
    chibi_scaled = chibi_rgba.resize((dw, dh), Image.LANCZOS)

    if layout_style in ("brooch", "arc"):
        js = jewel_size * ss
        hd = halo_d * ss
        halo_cy = top_ext * ss
        if layout_style == "brooch":
            halo_box = (cx - hd * 0.5, halo_cy - hd * 0.5, cx + hd * 0.5, halo_cy + hd * 0.5)
            # Transparent halo interior + crisp pearl-white rim framed in warm charcoal
            halo_w = max(3, round(chibi_h * 0.024 * ss))
            draw.ellipse(halo_box, fill=(0, 0, 0, 0), outline=(75, 62, 68, 240), width=halo_w + max(2, ss * 2))
            draw.ellipse(halo_box, fill=(0, 0, 0, 0), outline=(250, 250, 252, 255), width=halo_w)

        chibi_bottom_y = halo_cy - hd * 0.54 + chibi_h * ss
        chibi_top_y = round(chibi_bottom_y - dh)
        chibi_left_x = round(cx - dw * 0.5)
        hi.alpha_composite(chibi_scaled, (chibi_left_x, chibi_top_y))

        angles_deg = (138.0, 107.0, 73.0, 42.0)
        arc_r = hd * 0.525
        for i, key in enumerate(SERVICE_ORDER):
            rad = math.radians(angles_deg[i])
            jx = cx + math.cos(rad) * arc_r
            jy = halo_cy + math.sin(rad) * arc_r
            draw_double_ring_jewel(
                draw, jx, jy, js, key, quotas.get(key),
                ring_mode=ring_mode, codex_theme=codex_theme,
            )
    elif layout_style == "wings":
        js = jewel_size * ss
        rx = wing_rx * ss
        chibi_bottom_y = (canvas_h - 8.0) * ss
        chibi_top_y = round(chibi_bottom_y - dh)
        chibi_left_x = round(cx - dw * 0.5)
        hi.alpha_composite(chibi_scaled, (chibi_left_x, chibi_top_y))

        y_top = chibi_top_y + dh * 0.42
        y_bot = chibi_top_y + dh * 0.77
        coords = (
            (cx - rx, y_top),
            (cx - rx * 0.92, y_bot),
            (cx + rx, y_top),
            (cx + rx * 0.92, y_bot),
        )
        for key, (jx, jy) in zip(SERVICE_ORDER, coords):
            draw_double_ring_jewel(
                draw, jx, jy, js, key, quotas.get(key),
                ring_mode=ring_mode, codex_theme=codex_theme,
            )
    elif layout_style == "orbit":
        js = jewel_size * ss
        rx = orbit_rx * ss
        ry = orbit_ry * ss
        cy_o = canvas_h * 0.5 * ss
        track_box = (cx - rx, cy_o - ry, cx + rx, cy_o + ry)
        draw.ellipse(track_box, fill=(0, 0, 0, 0), outline=(75, 62, 68, 130), width=max(3, round(3.0 * ss)))
        draw.ellipse(track_box, fill=(0, 0, 0, 0), outline=(241, 245, 249, 210), width=max(1, round(1.5 * ss)))

        chibi_top_y = round(cy_o + chibi_h * 0.5 * ss - dh)
        chibi_left_x = round(cx - dw * 0.5)
        hi.alpha_composite(chibi_scaled, (chibi_left_x, chibi_top_y))

        coords = (
            (cx - rx, cy_o - ry),
            (cx + rx, cy_o - ry),
            (cx - rx, cy_o + ry),
            (cx + rx, cy_o + ry),
        )
        for key, (jx, jy) in zip(SERVICE_ORDER, coords):
            draw_double_ring_jewel(
                draw, jx, jy, js, key, quotas.get(key),
                ring_mode=ring_mode, codex_theme=codex_theme,
            )
    elif layout_style == "crown":
        js = jewel_size * ss
        arc_r_px = crown_r * ss
        crown_cy = crown_cy_rel * ss
        chibi_bottom_y = (chibi_top_rel + chibi_h) * ss
        chibi_top_y = round(chibi_bottom_y - dh)
        chibi_left_x = round(cx - dw * 0.5)
        hi.alpha_composite(chibi_scaled, (chibi_left_x, chibi_top_y))

        angles_deg = (-138.0, -106.0, -74.0, -42.0)
        for i, key in enumerate(SERVICE_ORDER):
            rad = math.radians(angles_deg[i])
            jx = cx + math.cos(rad) * arc_r_px
            jy = crown_cy + math.sin(rad) * arc_r_px
            draw_double_ring_jewel(
                draw, jx, jy, js, key, quotas.get(key),
                ring_mode=ring_mode, codex_theme=codex_theme,
            )
    elif layout_style == "sidebar_r":
        js = jewel_size * ss
        r_j_px = js * 0.5
        chibi_bottom_y = (canvas_h - 8.0) * ss
        chibi_top_y = round(chibi_bottom_y - dh)
        chibi_left_x = round(7.0 * ss)
        hi.alpha_composite(chibi_scaled, (chibi_left_x, chibi_top_y))

        ring_cx = (canvas_w - 7.0 - jewel_size * 0.5 - sb_bow) * ss
        y0 = chibi_top_y + r_j_px + 4.0 * ss
        y1 = chibi_bottom_y - r_j_px
        step_y = (y1 - y0) / 3.0 if y1 > y0 else r_j_px
        offsets = (0.0, sb_bow * ss, sb_bow * ss, 0.0)
        for i, key in enumerate(SERVICE_ORDER):
            draw_double_ring_jewel(
                draw, ring_cx + offsets[i], y0 + i * step_y, js, key, quotas.get(key),
                ring_mode=ring_mode, codex_theme=codex_theme,
            )
    else:
        js = jewel_size * ss
        gp = gap * ss
        dw_dock = dock_w * ss
        dh_dock = dock_h * ss
        dock_y = (canvas_h - 8) * ss - dh_dock
        is_dark_dock = (layout_style == "dark_dock")
        dock_fill = (20, 25, 38, 250) if is_dark_dock else (248, 250, 252, 248)
        dock_outline = (63, 75, 107, 255) if is_dark_dock else (75, 62, 68, 240)
        draw.rounded_rectangle(
            (cx - dw_dock * 0.5, dock_y, cx + dw_dock * 0.5, dock_y + dh_dock),
            radius=dh_dock * 0.48,
            fill=dock_fill,
            outline=dock_outline,
            width=max(2, round(1.8 * ss)),
        )

        chibi_bottom_y = dock_y + js * 0.22
        chibi_top_y = round(chibi_bottom_y - dh)
        chibi_left_x = round(cx - dw * 0.5)
        hi.alpha_composite(chibi_scaled, (chibi_left_x, chibi_top_y))

        start_x = cx - (js * 4.0 + gp * 3.0) * 0.5 + js * 0.5
        jy = dock_y + dh_dock * 0.5
        for i, key in enumerate(SERVICE_ORDER):
            draw_double_ring_jewel(
                draw, start_x + i * (js + gp), jy, js, key, quotas.get(key),
                ring_mode=ring_mode, codex_theme=codex_theme,
            )

    final_rgba = hi.resize((canvas_w, canvas_h), Image.LANCZOS) if ss > 1 else hi
    out_img = rgba_to_tk_keyed(final_rgba) if key_for_tk else final_rgba

    meta = {
        "width": canvas_w,
        "height": canvas_h,
        "cheek_y_min": (chibi_top_y / ss) + (dh / ss) * 0.42,
        "cheek_y_max": (chibi_top_y / ss) + (dh / ss) * 0.74,
    }
    return out_img, meta


def make_tray_image(quotas: dict[str, ServiceQuota], codex_theme: str = "mono") -> Image.Image:
    """64x64 tray icon with 4 colored quadrant arcs + lowest remaining % in center."""
    S, W = 64, 8
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    box = (W // 2, W // 2, S - 1 - W // 2, S - 1 - W // 2)

    quad_starts = (-90, 0, 90, 180)
    vals: list[float] = []
    for key, start in zip(SERVICE_ORDER, quad_starts):
        q = quotas.get(key)
        col = get_ring_palette(key, codex_theme)["outer"]
        d.arc(box, start=start + 4, end=start + 86, fill=col + (75,), width=W)
        pct = q.min_pct() if (q and q.ok) else None
        if pct is not None:
            vals.append(pct)
            span = 82.0 * (pct / 100.0)
            if span > 1:
                d.arc(box, start=start + 4, end=start + 4 + span, fill=col + (255,), width=W)

    inner = W + 2
    d.ellipse((inner, inner, S - 1 - inner, S - 1 - inner), fill=(255, 255, 255, 255), outline=(75, 62, 68, 255), width=2)
    if not vals:
        text, fsz = "?", 28
    else:
        low = int(round(min(vals)))
        text = str(low)
        fsz = 26 if low < 100 else 20
    d.text((S / 2, S / 2 + 1), text, font=load_font(fsz), fill=(30, 41, 59, 255), anchor="mm")
    return img
