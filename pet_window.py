# -*- coding: utf-8 -*-
"""Frameless transparent Tk desktop pet window with smooth 120fps duangduang physics and hover card."""
from __future__ import annotations

import logging
import math
import secrets
import time
import tkinter as tk
from tkinter import simpledialog
from typing import TYPE_CHECKING

from PIL import ImageTk

from config_store import (
    ASSETS_DIR,
    CURSOR_PATH,
    IS_WIN,
    POSE_CYCLE_CHOICES,
    POSE_CYCLE_MAX_MINUTES,
    autostart_enabled,
    fmt_minutes,
    pose_cycle_minutes,
    save_config,
)
from gallery_window import GalleryWindow
from providers import SERVICE_ORDER, ServiceQuota, fmt_countdown, fmt_money3, fmt_reset_hm
from renderer import (
    LAYOUT_STYLES,
    POSE_CHOICES,
    POSE_GROUPS,
    TRANSPARENT_HEX,
    load_cutouts,
    render_pet_composite,
    render_service_badge_icon,
    squash_composite_for_tk,
)
from styled_menu import MenuItem, StyledContextMenu
from win_utils import palm_cursor, work_area

if TYPE_CHECKING:
    from ai_quad_pet import App

log = logging.getLogger("ai_quad_pet")

CODEX_CARD_COLORS = {
    "mono": "#E2E8F0",
    "pink": "#F472B6",
    "gold": "#FBBF24",
    "crimson": "#FB7185",
}

SERVICE_COLORS = {
    "claude": "#F97316",
    "antigravity": "#818CF8",
    "deepseek": "#3B82F6",
}


_HIRES_TIMER_ON = False


def set_hires_timer(on: bool) -> bool:
    """Ask Windows for 1 ms timer resolution only while animating.

    The 8 ms (120 fps) squash ticks need it, but holding it permanently keeps the whole
    process (and the system timer) waking far more often than an idle pet needs.
    Returns the new state.
    """
    global _HIRES_TIMER_ON
    on = bool(on)
    if not IS_WIN or on == _HIRES_TIMER_ON:
        return _HIRES_TIMER_ON
    try:
        import ctypes

        winmm = ctypes.WinDLL("winmm")
        (winmm.timeBeginPeriod if on else winmm.timeEndPeriod)(1)
        _HIRES_TIMER_ON = on
    except Exception:  # noqa: BLE001
        pass
    return _HIRES_TIMER_ON


def cubic_bezier(p: float, x1: float = 0.34, y1: float = 1.56, x2: float = 0.64, y2: float = 1.0) -> float:
    """CSS cubic-bezier solved via Newton iteration (allows >1.0 overshoot for jelly rebound)."""
    if p <= 0.0:
        return 0.0
    if p >= 1.0:
        return 1.0
    cx = 3.0 * x1
    bx = 3.0 * (x2 - x1) - cx
    ax = 1.0 - cx - bx
    cy = 3.0 * y1
    by = 3.0 * (y2 - y1) - cy
    ay = 1.0 - cy - by
    t = p
    for _ in range(8):
        x = ((ax * t + bx) * t + cx) * t - p
        dx = (3.0 * ax * t + 2.0 * bx) * t + cx
        if abs(x) < 1e-5 or dx == 0.0:
            break
        t = min(1.0, max(0.0, t - x / dx))
    return ((ay * t + by) * t + cy) * t


def soft_out(p: float) -> float:
    """BrimDeck Soft.Out curve (0.22, 0.80, 0.28, 1.0)."""
    return cubic_bezier(p, 0.22, 0.80, 0.28, 1.0)


def soft_drawer(p: float) -> float:
    """BrimDeck Soft.Drawer curve (0.32, 0.72, 0.0, 1.0) with zero overshoot."""
    return cubic_bezier(p, 0.32, 0.72, 0.0, 1.0)


def soft_bounce(p: float) -> float:
    """BrimDeck-style spring curve with subtle ~3% overshoot on surface open."""
    return cubic_bezier(p, 0.22, 1.32, 0.32, 1.0)


def blend_hex(bg: str, fg: str, alpha: float) -> str:
    """Linearly blend #RRGGBB foreground into #RRGGBB card background (no chromakey fringe)."""
    a = min(1.0, max(0.0, float(alpha)))
    if a <= 0.0:
        return bg
    if a >= 1.0:
        return fg
    br, bg_g, bb = int(bg[1:3], 16), int(bg[3:5], 16), int(bg[5:7], 16)
    fr, fg_g, fb = int(fg[1:3], 16), int(fg[3:5], 16), int(fg[5:7], 16)
    r = round(br + (fr - br) * a)
    g = round(bg_g + (fg_g - bg_g) * a)
    b = round(bb + (fb - bb) * a)
    return f"#{r:02x}{g:02x}{b:02x}"


# Weight = (draws since last shown) ** 3. Cubic growth keeps every draw random but makes a
# pose seen in the last few draws very unlikely, while long-unseen poses dominate.
POSE_WEIGHT_POWER = 3


def next_weighted_pose(
    all_poses: list[str],
    current_pose: str | None = None,
    misses: dict | None = None,
    rng=None,
) -> tuple[str, dict[str, int]]:
    """Draw the next pose, favouring those not shown for longest.

    ``misses`` counts the draws since each pose was last shown. The drawn pose resets
    to 0, every other pose gains 1, and the current pose is never drawn again directly.
    Poses without a count (first run, newly added art) start level with the longest-unseen one.
    """
    poses = list(dict.fromkeys(p for p in all_poses if p))
    if not poses:
        return "chin", {}

    known = {
        p: max(0, int(v))
        for p, v in (misses if isinstance(misses, dict) else {}).items()
        if p in poses and isinstance(v, (int, float)) and math.isfinite(v)
    }
    fresh = max([1, *known.values()])
    counts = {p: known.get(p, fresh) for p in poses}

    pool = [p for p in poses if p != current_pose] or poses
    weights = [max(1, counts[p]) ** POSE_WEIGHT_POWER for p in pool]
    picked = (rng or secrets.SystemRandom()).choices(pool, weights=weights)[0]
    return picked, {p: 0 if p == picked else counts[p] + 1 for p in poses}


class PetWindow:
    """Compact transparent desktop pet with top hover quota card and smooth duangduang click physics."""

    BW = 208  # narrow tall top hover card width (fits 2-col large % + labels/resets cleanly)
    BH = 410  # taller top hover card area (supports stacked 2-col 5h/周 layout + expanded view)
    CW = 248  # window & bottom pet + rings column width (centered)
    CH = 252  # bottom pet + rings area height
    W = CW
    H = BH + CH
    FONT = "Microsoft YaHei UI" if IS_WIN else "Helvetica"

    # Press/bounce parameters adapted from Codex Maid Widget (MIT License, Copyright (c) 2026 Codex Maid Widget contributors)
    POSE_REST = (1.0, 1.0)
    POSE_PRESS = (1.06, 0.87)
    POSE_DUR = 0.22

    def __init__(self, app: "App", root: tk.Tk):
        self.app = app
        self.root = root
        self.s = float(app.cfg.get("pet_scale") or 1.0)
        self.cutouts = load_cutouts(ASSETS_DIR)

        self.t = 0.0
        self.jump = 0.0
        self.hovering = False
        self.left_at = 0.0
        self.expanded = False
        self.flash_text = ""
        self.flash_until = 0.0

        self._drag = None
        self._drag_start = (0, 0)
        self._moved = False

        self.press_at: float | None = None
        self.bounce_at = 0.0
        self._was_moving = False
        self._tr = (self.POSE_REST, self.POSE_REST, 0.0)

        self._char_item = None
        self._img_ref = None
        self._base_cache: dict = {}     # base_key -> (base_rgba, meta)
        self._squash_cache: dict = {}   # (base_key, sx, sy) -> PhotoImage
        self._badge_cache: dict = {}    # (model_key, codex_theme, size_px, alpha_q) -> PhotoImage
        self._bubble_sig = None
        self._bubble_was_animating = False
        self._card_box = None
        self._bub_open = False
        self._bub_p = 0.0
        self._bub_from = 0.0
        self._bub_to = 0.0
        self._bub_t0 = 0.0
        self._bub_dur = 0.28
        self._bub_dir = "open"
        self._ctx_menu: StyledContextMenu | None = None
        self._gallery_win: GalleryWindow | None = None

        root.overrideredirect(True)
        root.attributes("-topmost", True)
        root.configure(bg=TRANSPARENT_HEX)
        if IS_WIN:
            root.attributes("-transparentcolor", TRANSPARENT_HEX)

        self.cv = tk.Canvas(
            root,
            width=int(self.W * self.s),
            height=int(self.H * self.s),
            bg=TRANSPARENT_HEX,
            highlightthickness=0,
            bd=0,
        )
        self.cv.pack()

        pos = app.cfg.get("pet_position")
        if not pos or len(pos) != 2:
            sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
            pos = [sw - int(self.W * self.s) - 36, sh - int(self.H * self.s) - 70]
        root.geometry(f"{int(self.W * self.s)}x{int(self.H * self.s)}+{int(pos[0])}+{int(pos[1])}")
        root.after(280, self._snap_and_save_startup)

        self.cv.bind("<ButtonPress-1>", self.on_press)
        self.cv.bind("<B1-Motion>", self.on_drag)
        self.cv.bind("<ButtonRelease-1>", self.on_release)
        self.cv.bind("<Double-Button-1>", self.on_double)
        self.cv.bind("<Triple-Button-1>", self.on_triple)
        self.cv.bind("<Button-3>", self.on_menu)
        self.cv.bind("<Enter>", self.on_enter)
        self.cv.bind("<Leave>", self.on_leave)
        self.cv.bind("<Motion>", self.on_motion)

        self._palm = palm_cursor(CURSOR_PATH)
        self._cursor_now = ""
        self.animate()

    def P(self, *xy):
        return [v * self.s for v in xy]

    def invalidate_cache(self) -> None:
        self._base_cache.clear()
        self._squash_cache.clear()
        self._badge_cache.clear()
        self._bubble_sig = None

    def _get_badge_photo(self, model_key: str, codex_theme: str, size_px: int, alpha: float) -> ImageTk.PhotoImage:
        cache = getattr(self, "_badge_cache", None)
        if cache is None:
            cache = {}
            self._badge_cache = cache
        aq = round(min(1.0, max(0.0, float(alpha))), 1)
        bkey = (model_key, codex_theme, int(size_px), aq)
        photo = cache.get(bkey)
        if photo is None:
            img = render_service_badge_icon(
                model_key, size_px=size_px, bg_rgb=(20, 25, 38), codex_theme=codex_theme, alpha=aq,
            )
            photo = ImageTk.PhotoImage(img)
            if len(cache) > 160:
                cache.clear()
            cache[bkey] = photo
        return photo

    # ------------------------------------------------------------------ Interactions

    def on_enter(self, _e):
        self.hovering = True

    def on_leave(self, _e):
        self.hovering = False
        self.left_at = time.time()
        self._set_cursor("")

    def _set_cursor(self, name: str):
        if name != self._cursor_now:
            try:
                self.cv.config(cursor=name)
            except tk.TclError:
                self._palm = "hand2"
                self.cv.config(cursor="hand2" if name else "")
            self._cursor_now = name

    def _on_card(self, e) -> bool:
        if not (self._card_box and self.bubble_visible()):
            return False
        x1, y1, x2, y2 = self._card_box
        return (x1 * self.s <= e.x <= x2 * self.s) and (y1 * self.s <= e.y <= (y2 + 10.0) * self.s)

    def on_motion(self, e):
        if self._drag:
            return
        self._set_cursor("" if self._on_card(e) else self._palm)

    def _pose(self, now: float) -> tuple[float, float]:
        f, to, t0 = self._tr
        e = cubic_bezier(min(1.0, (now - t0) / self.POSE_DUR))
        return f[0] + (to[0] - f[0]) * e, f[1] + (to[1] - f[1]) * e

    def _moving(self, now: float) -> bool:
        return (now - self._tr[2]) < self.POSE_DUR

    def busy(self, now: float) -> bool:
        return self.press_at is not None or self._moving(now)

    def squash(self, now: float) -> tuple[float, float]:
        sx, sy = self._pose(now)
        sx = round(sx / 0.005) * 0.005
        sy = round(sy / 0.005) * 0.005
        if abs(sx - 1.0) < 1e-6 and abs(sy - 1.0) < 1e-6:
            return 1.0, 1.0
        return sx, sy

    def press_interaction(self):
        now = time.time()
        self._was_moving = self._moving(now)
        self._tr = (self._pose(now), self.POSE_PRESS, now)
        self.press_at = now

    def release_interaction(self):
        if self.press_at is None:
            return
        now = time.time()
        start = self.POSE_PRESS if (not self._was_moving and (now - self.press_at) < 0.032) else self._pose(now)
        self._tr = (start, self.POSE_REST, now)
        self.press_at = None
        self.bounce_at = now

    def trigger_duang_test(self):
        """Trigger a pure elastic squash-and-rebound bounce without changing sprite."""
        now = time.time()
        self._tr = (self.POSE_PRESS, self.POSE_REST, now)
        self.bounce_at = now
        self.jump = 0.55

    def on_press(self, e):
        if self._ctx_menu and self._ctx_menu.is_open:
            self._ctx_menu.close()
        self._drag = (e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y())
        self._drag_start = (e.x_root, e.y_root)
        self._moved = False
        if not self._on_card(e):
            self.press_interaction()

    def on_drag(self, e):
        if not self._drag:
            return
        if not self._moved and math.hypot(e.x_root - self._drag_start[0], e.y_root - self._drag_start[1]) <= 4:
            return
        self._moved = True
        self.root.geometry(f"+{e.x_root - self._drag[0]}+{e.y_root - self._drag[1]}")

    def on_release(self, _e):
        self.release_interaction()
        if self._moved:
            self.app.cfg["pet_position"] = list(self.snap_to_taskbar())
            save_config(self.app.cfg)
        self._drag = None

    def on_double(self, e):
        self.on_press(e)
        if self._on_card(e):
            self.expanded = True
            self._bubble_sig = None
        else:
            self.app.request_refresh(manual=True)

    def on_triple(self, e):
        self.on_press(e)

    def _snap_and_save_startup(self) -> None:
        cur_x, cur_y = self.root.winfo_x(), self.root.winfo_y()
        tx, ty = self.snap_to_taskbar(animate=False)
        saved = self.app.cfg.get("pet_position")
        if (tx, ty) != (cur_x, cur_y) or saved != [tx, ty]:
            self.app.cfg["pet_position"] = [tx, ty]
            save_config(self.app.cfg)

    def snap_to_taskbar(self, animate: bool = True) -> tuple[int, int]:
        cfg = self.app.cfg
        x, y = self.root.winfo_x(), self.root.winfo_y()
        w, h = int(self.W * self.s), int(self.H * self.s)
        left, top, right, bottom = work_area(x + w // 2, y + h // 2, self.root)
        tx = min(max(x, left - int(16 * self.s)), right - w + int(16 * self.s))
        ty = min(max(y, top - int(10 * self.s)), bottom - h)
        if cfg.get("snap_to_taskbar", True):
            dist = int(cfg.get("snap_distance") or 80)
            if abs((y + h) - bottom) <= dist or y + h > bottom:
                ty = bottom - h
                self.jump = 0.55
        if (tx, ty) == (x, y):
            return tx, ty
        if not animate:
            self.root.geometry(f"+{tx}+{ty}")
            return tx, ty
        steps = 6
        for i in range(1, steps + 1):
            k = 1.0 - (1.0 - i / steps) ** 2
            nx, ny = round(x + (tx - x) * k), round(y + (ty - y) * k)
            self.root.after(i * 16, lambda nx=nx, ny=ny: self.root.geometry(f"+{nx}+{ny}"))
        return tx, ty

    def flash(self, text: str, seconds: float = 6.0):
        self.flash_text = text
        self.flash_until = time.time() + seconds
        self.jump = 0.9
        self._bubble_sig = None

    def bubble_visible(self) -> bool:
        if (self.app.cfg.get("bubble_mode") or "hover") == "always":
            return True
        if self._ctx_menu and self._ctx_menu.is_open:
            return False
        now = time.time()
        if self.flash_text and now < self.flash_until:
            return True
        if self.hovering or self._drag:
            return True
        delay = float(self.app.cfg.get("bubble_hide_delay") or 1.0)
        vis = (now - self.left_at) < delay
        if not vis:
            self.expanded = False
        return vis

    def bubble_pose(self, now: float) -> tuple[float, float, float]:
        _sx, sy = self._pose(now)
        k = (1.0 - sy) / max(0.01, 1.0 - self.POSE_PRESS[1])
        return 7.0 * k, 1.0 + 0.015 * k, 1.0 - 0.04 * k

    # ------------------------------------------------------------------ Context Menu

    def on_menu(self, e):
        cfg = self.app.cfg
        if self._ctx_menu and self._ctx_menu.is_open:
            self._ctx_menu.close()

        layout_items = [
            MenuItem(
                kind="radio", label=lbl,
                checked=(lambda v=val: cfg.get("layout_style", "dock") == v),
                command=(lambda v=val: self._set_cfg("layout_style", v)),
            )
            for val, lbl in LAYOUT_STYLES
        ]

        gpt_swatches = {"mono": "#E2E8F0", "pink": "#F472B6", "gold": "#FBBF24", "crimson": "#F43F5E"}
        gpt_items = [
            MenuItem(
                kind="radio", label=glabel, swatch=gpt_swatches[gkey],
                checked=(lambda gk=gkey: cfg.get("codex_color_theme", "mono") == gk),
                command=(lambda gk=gkey: self._set_gpt_theme(gk)),
            )
            for gkey, glabel in (("mono", "经典黑灰"), ("pink", "樱花粉"), ("gold", "琥珀金"), ("crimson", "曜石红"))
        ]

        pose_label_map = dict(POSE_CHOICES)
        pose_group_submenus = [
            MenuItem(
                kind="submenu",
                icon="✦",
                label=f"{glabel}（{len(gkeys)}）",
                children=[
                    MenuItem(
                        kind="radio",
                        label=pose_label_map[k],
                        checked=(lambda pk=k: cfg.get("idle_pose", "chin") == pk),
                        command=(lambda pk=k: self._select_pose(pk)),
                    )
                    for k in gkeys
                    if k in pose_label_map
                ],
            )
            for _gid, glabel, gkeys in POSE_GROUPS
        ]

        cycle_min = pose_cycle_minutes(cfg)
        is_custom = cycle_min not in POSE_CYCLE_CHOICES
        interval_items = [
            MenuItem(
                kind="radio", label=f"每 {mv} 分钟" if mv < 60 else f"每 {mv // 60} 小时",
                checked=(lambda v=mv: pose_cycle_minutes(cfg) == v),
                command=(lambda v=mv: self._set_pose_interval(v)),
            )
            for mv in POSE_CYCLE_CHOICES
        ]
        interval_items.append(
            MenuItem(
                kind="radio", label=f"自定义（{cycle_min} 分钟）…" if is_custom else "自定义…",
                checked=(lambda: pose_cycle_minutes(cfg) not in POSE_CYCLE_CHOICES),
                command=self._ask_pose_interval,
            )
        )

        pose_items = [
            MenuItem(
                kind="check", icon="🔁", label="随机循环（优先没看过的）",
                checked=(lambda: bool(cfg.get("pose_cycle_enabled", False))),
                command=self._toggle_pose_cycle,
            ),
            MenuItem(kind="submenu", icon="⏱", label=f"随机切换时间（{fmt_minutes(cycle_min)}）", children=interval_items),
            MenuItem(kind="command", icon="🎲", label="立即随机换个动作", command=self._pick_random_pose),
            MenuItem(kind="separator"),
            *pose_group_submenus,
            MenuItem(kind="separator"),
            MenuItem(
                kind="check", icon="✨", label="低额/满额自动切表情",
                checked=(lambda: bool(cfg.get("auto_mood", True))),
                command=self._toggle_auto_mood,
            ),
        ]

        duang_items = [
            MenuItem(kind="command", icon="💫", label="测试 Q 弹回弹 (Duang)", command=self.trigger_duang_test),
            MenuItem(kind="command", icon="↺", label="重置 DeepSeek 日/周消费统计", command=self.app.reset_deepseek_stats),
            MenuItem(kind="separator"),
            MenuItem(
                kind="check", icon="🧪", label="演示数据模式 (--demo)",
                checked=(lambda: bool(self.app.demo_mode)),
                command=self.app.toggle_demo_mode,
            ),
        ]

        claude_src_items = [
            MenuItem(
                kind="radio", label=cs_label,
                checked=(lambda v=cs_key: (lambda c: "auto" if c == "web" else c)(str(cfg.get("claude_source") or "auto").lower()) == v),
                command=(lambda v=cs_key: self._set_claude_source(v)),
            )
            for cs_key, cs_label in (
                ("auto", "自动（Code + 桌面版 + 本地缓存）"),
                ("claude_code", "仅 Claude Code 凭据"),
                ("claude_desktop", "仅 Claude 桌面版凭据"),
                ("local_only", "仅桌面版离线记录"),
            )
        ]

        behavior_items = [
            MenuItem(kind="submenu", icon="◆", label="Claude 读取方式", children=claude_src_items),
            MenuItem(kind="separator"),
            MenuItem(
                kind="check", icon="📌", label="常驻显示详情卡",
                checked=(lambda: (cfg.get("bubble_mode") or "hover") == "always"),
                command=self._toggle_bubble_mode,
            ),
            MenuItem(
                kind="check", icon="🎬", label="全屏 / PotPlayer 自动隐藏",
                checked=(lambda: bool(cfg.get("hide_on_fullscreen", True))),
                command=(lambda: self._toggle_cfg("hide_on_fullscreen")),
            ),
            MenuItem(
                kind="check", icon="🧲", label="拖到底部吸附任务栏",
                checked=(lambda: bool(cfg.get("snap_to_taskbar", True))),
                command=(lambda: self._toggle_cfg("snap_to_taskbar")),
            ),
            MenuItem(
                kind="check", icon="📎", label="Codex 侧栏内嵌圆环",
                checked=(lambda: bool(cfg.get("codex_sidebar_card", True))),
                command=self._toggle_sidebar_card,
            ),
        ]
        if IS_WIN:
            behavior_items.append(
                MenuItem(
                    kind="check", icon="🚀", label="开机自动启动",
                    checked=autostart_enabled,
                    command=self.app.toggle_autostart,
                )
            )

        items: list[MenuItem] = [
            MenuItem(kind="command", icon="🎛", label="打开控制中心（完整设置界面）", command=lambda: self.open_control_center("overview")),
            MenuItem(kind="command", icon="⟳", label="立即刷新全部额度", command=lambda: self.app.request_refresh(manual=True)),
            MenuItem(kind="command", icon="🎨", label="外观画廊（预览样式 & 立绘）", command=lambda: self.open_gallery("layouts")),
            MenuItem(kind="submenu", icon="◎", label="切换圆环样式", children=layout_items),
            MenuItem(kind="submenu", icon="◐", label="GPT 圆环配色", children=gpt_items),
            MenuItem(kind="submenu", icon="✧", label="切换默认立绘", children=pose_items),
            MenuItem(kind="submenu", icon="🫧", label="Q 弹互动 & 演示", children=duang_items),
            MenuItem(kind="separator"),
            MenuItem(kind="command", icon="🔑", label="设置 DeepSeek API Key…", command=self.app.ask_deepseek_key),
            MenuItem(kind="command", icon="⚙", label="打开配置文件 (config.json)", command=self.app.open_config),
            MenuItem(kind="submenu", icon="☰", label="行为设置", children=behavior_items),
            MenuItem(kind="separator"),
        ]
        if self.app.tray:
            items.append(MenuItem(kind="command", icon="👁", label="隐藏宠物（托盘恢复）", command=self.app.toggle_pet))
        items.append(MenuItem(kind="command", icon="✕", label="退出", danger=True, command=self.app.quit))

        self._ctx_menu = StyledContextMenu(
            self.root, items, scale=self.s, title="AI 四模桌宠", font_family=self.FONT,
        )
        self._bubble_sig = None
        self._ctx_menu.popup(e.x_root, e.y_root)

    def open_control_center(self, tab: str = "overview"):
        if self._gallery_win is None:
            self._gallery_win = GalleryWindow(self)
        self._gallery_win.show(tab=tab)

    def open_gallery(self, tab: str = "layouts"):
        self.open_control_center(tab=tab)

    def apply_scale(self, new_scale: float):
        ns = round(max(0.75, min(1.5, float(new_scale))), 2)
        old_s = self.s
        self.app.cfg["pet_scale"] = ns
        save_config(self.app.cfg)
        if abs(ns - old_s) > 1e-4:
            cur_x, cur_y = self.root.winfo_x(), self.root.winfo_y()
            old_w, old_h = int(self.W * old_s), int(self.H * old_s)
            new_w, new_h = int(self.W * ns), int(self.H * ns)
            nx = cur_x + (old_w - new_w) // 2
            ny = cur_y + (old_h - new_h)
            self.s = ns
            self.cv.config(width=new_w, height=new_h)
            self.root.geometry(f"{new_w}x{new_h}+{nx}+{ny}")
            self._snap_and_save_startup()
        self.invalidate_cache()
        if self._gallery_win and self._gallery_win.is_open:
            self._gallery_win.refresh()

    def _set_cfg(self, key: str, value):
        self.app.cfg[key] = value
        save_config(self.app.cfg)
        self.invalidate_cache()
        if self._gallery_win and self._gallery_win.is_open:
            self._gallery_win.refresh()

    def _set_claude_source(self, source: str):
        self._set_cfg("claude_source", source)
        self.app.request_refresh(manual=False)

    def _select_pose(self, key: str):
        self.app.cfg["idle_pose"] = key
        self.app.cfg["auto_mood"] = False
        self.app.cfg["pose_cycle_enabled"] = False
        misses = self.app.cfg.get("pose_cycle_misses")
        if isinstance(misses, dict) and key in misses:
            misses[key] = 0  # picked by hand counts as seen
        save_config(self.app.cfg)
        self.invalidate_cache()
        if self._gallery_win and self._gallery_win.is_open:
            self._gallery_win.refresh()

    def _advance_pose_cycle(self, now: float | None = None, force: bool = False) -> bool:
        all_poses = list(self.cutouts.keys())
        if not all_poses:
            return False
        cur = self._active_sprite_key()
        misses = self.app.cfg.get("pose_cycle_misses")
        bag = self.app.cfg.pop("pose_cycle_bag", None)
        if bag and not misses:
            # Up to v1.0.3 a shuffle bag held the poses still unseen this round: keep favouring them.
            misses = {p: len(all_poses) if p in bag else 1 for p in all_poses}
        picked, misses = next_weighted_pose(all_poses, cur, misses)
        self.app.cfg["idle_pose"] = picked
        self.app.cfg["pose_cycle_misses"] = misses
        self.app.cfg["pose_cycle_last_at"] = float(now if now is not None else time.time())
        if force:
            self.app.cfg["auto_mood"] = False
        save_config(self.app.cfg)
        self.invalidate_cache()
        if getattr(self.app, "pet_visible", True):
            self.jump = max(self.jump, 0.35)
        if self._gallery_win and self._gallery_win.is_open:
            self._gallery_win.refresh()
        return True

    def _set_pose_interval(self, minutes: int):
        """Set the cycle interval and restart the countdown, so a shorter one never switches at once."""
        self.app.cfg["pose_cycle_last_at"] = time.time()
        self._set_cfg("pose_cycle_minutes", minutes)

    def _ask_pose_interval(self):
        win = self._gallery_win._win if self._gallery_win and self._gallery_win.is_open else None
        val = simpledialog.askinteger(
            "随机切换时间",
            f"每隔多少分钟随机切换一次立绘？（1 - {POSE_CYCLE_MAX_MINUTES}）",
            initialvalue=pose_cycle_minutes(self.app.cfg),
            minvalue=1, maxvalue=POSE_CYCLE_MAX_MINUTES,
            parent=win or self.root,
        )
        if val:
            self._set_pose_interval(val)

    def _toggle_pose_cycle(self):
        cfg = self.app.cfg
        enable = not bool(cfg.get("pose_cycle_enabled", False))
        cfg["pose_cycle_enabled"] = enable
        if enable:
            cfg["auto_mood"] = False
            self._advance_pose_cycle(force=True)
        else:
            save_config(cfg)
            self.invalidate_cache()
            if self._gallery_win and self._gallery_win.is_open:
                self._gallery_win.refresh()

    def _toggle_auto_mood(self):
        cfg = self.app.cfg
        enable = not bool(cfg.get("auto_mood", True))
        cfg["auto_mood"] = enable
        if enable:
            cfg["pose_cycle_enabled"] = False
        save_config(cfg)
        self.invalidate_cache()
        if self._gallery_win and self._gallery_win.is_open:
            self._gallery_win.refresh()

    def _pick_random_pose(self):
        self._advance_pose_cycle(force=True)

    def _set_gpt_theme(self, theme: str):
        self._set_cfg("codex_color_theme", theme)
        self.app.update_tray()

    def _toggle_cfg(self, key: str):
        self.app.cfg[key] = not bool(self.app.cfg.get(key, True))
        save_config(self.app.cfg)
        self.invalidate_cache()

    def _toggle_bubble_mode(self):
        cur = self.app.cfg.get("bubble_mode") or "hover"
        self.app.cfg["bubble_mode"] = "hover" if cur == "always" else "always"
        save_config(self.app.cfg)
        self._bubble_sig = None

    def _toggle_sidebar_card(self):
        self._toggle_cfg("codex_sidebar_card")
        if hasattr(self.app, "codex_card") and self.app.codex_card:
            self.app.codex_card.refresh_now()

    # ------------------------------------------------------------------ Sprite & Draw

    def _active_sprite_key(self) -> str:
        """Select sprite by pose cycle, idle pose, or quota mood — never swap on click so duangduang stays 120fps."""
        if not self.app.cfg.get("pose_cycle_enabled", False) and self.app.cfg.get("auto_mood", True):
            quotas = self.app.quotas
            live = [q for q in quotas.values() if q.ok]
            lows = [q.min_pct() for q in live if q.min_pct() is not None]
            if lows and min(lows) <= 20.0:
                return "worried"
            if lows and len(live) >= 2 and min(lows) >= 80.0:
                return "happy"

        idle = str(self.app.cfg.get("idle_pose") or "chin")
        return idle if idle in self.cutouts else "chin"

    def _quota_signature(self) -> tuple:
        quotas = self.app.quotas
        return tuple(
            (
                k,
                quotas[k].ok if k in quotas else False,
                round(quotas[k].outer_pct, 1) if (k in quotas and quotas[k].outer_pct is not None) else None,
                round(quotas[k].inner_pct, 1) if (k in quotas and quotas[k].inner_pct is not None) else None,
            )
            for k in SERVICE_ORDER
        )

    def draw(self):
        now = time.time()
        sprite_key = self._active_sprite_key()
        chibi = self.cutouts.get(sprite_key) or next(iter(self.cutouts.values()))
        sx, sy = self.squash(now)
        layout = str(self.app.cfg.get("layout_style") or "dock")
        ring_mode = str(self.app.cfg.get("ring_mode") or "remaining")
        codex_theme = str(self.app.cfg.get("codex_color_theme") or "mono")
        pet_size = int(max(120, min(260, int(self.app.cfg.get("pet_size") or 190))) * self.s)

        base_key = (sprite_key, layout, ring_mode, codex_theme, pet_size, self._quota_signature())
        base_entry = self._base_cache.get(base_key)
        if base_entry is None:
            base_rgba, _meta = render_pet_composite(
                chibi,
                self.app.quotas,
                layout_style=layout,
                pet_size=pet_size,
                sx=1.0,
                sy=1.0,
                ring_mode=ring_mode,
                codex_theme=codex_theme,
                supersample=2,
                key_for_tk=False,
            )
            if len(self._base_cache) > 12:
                self._base_cache.clear()
                self._squash_cache.clear()
            self._base_cache[base_key] = base_rgba
        else:
            base_rgba = base_entry

        sq_key = (base_key, round(sx, 3), round(sy, 3))
        photo = self._squash_cache.get(sq_key)
        if photo is None:
            keyed_img = squash_composite_for_tk(base_rgba, sx, sy)
            photo = ImageTk.PhotoImage(keyed_img)
            if len(self._squash_cache) > 240:
                self._squash_cache.clear()
            self._squash_cache[sq_key] = photo

        bob = -self.jump * 12.0 * math.sin(self.jump * math.pi)
        px = (self.W * self.s) * 0.5
        py = (self.H - 6) * self.s + bob * self.s

        if self._char_item is None:
            self._char_item = self.cv.create_image(px, py, image=photo, anchor="s", tags=("pet",))
            self._char_pos = (px, py)
        else:
            # Touch the canvas only when something changed: re-setting the same image makes Tk
            # repaint the whole layered window, which is most of the idle CPU cost.
            if photo is not self._img_ref:
                self.cv.itemconfigure(self._char_item, image=photo)
            if (px, py) != getattr(self, "_char_pos", None):
                self.cv.coords(self._char_item, px, py)
                self._char_pos = (px, py)
        self._img_ref = photo

        # Hover detail card above the pet (BrimDeck Dynamic Island morph + staggered fade)
        vis = self.bubble_visible()
        if self._bub_p != self._bub_to:
            raw_t = min(1.0, max(0.0, (now - self._bub_t0) / max(1e-3, self._bub_dur)))
            self._bub_p = self._bub_to if raw_t >= 1.0 else (self._bub_from + (self._bub_to - self._bub_from) * raw_t)
        if vis != self._bub_open:
            self._bub_open = vis
            self._bub_from = self._bub_p
            self._bub_to = 1.0 if vis else 0.0
            self._bub_dir = "open" if vis else "close"
            dist = abs(self._bub_to - self._bub_from)
            base_dur = 0.28 if vis else 0.20
            self._bub_dur = max(0.08, base_dur * dist)
            self._bub_t0 = now
            if vis and self._bub_p <= 0.001:
                self._bub_p = 0.005

        morph_anim = (self._bub_p != self._bub_to) or (0.0 < self._bub_p < 1.0)
        show_bub = self._bub_p > 0.001 or morph_anim
        bdy, bsx, bsy = self.bubble_pose(now) if show_bub else (0.0, 1.0, 1.0)
        pose_anim = show_bub and (abs(bdy) > 0.05 or abs(bsx - 1.0) > 0.002 or abs(bsy - 1.0) > 0.002)
        animating = morph_anim or pose_anim
        sig = (
            show_bub,
            self.expanded,
            codex_theme,
            self.flash_text if now < self.flash_until else "",
            self._quota_signature(),
            tuple((k, self.app.quotas[k].headline) for k in SERVICE_ORDER if k in self.app.quotas),
            int(now // 60),
        ) if show_bub else (False,)

        if sig != self._bubble_sig or animating or self._bubble_was_animating:
            self.cv.delete("bubble")
            if show_bub and self._bub_p > 0.001:
                before = set(self.cv.find_all())
                self._draw_card(now, anim_p=self._bub_p, anim_dir=self._bub_dir)
                for item in set(self.cv.find_all()) - before:
                    self.cv.addtag_withtag("bubble", item)
                if pose_anim and self._card_box:
                    x1, y1, x2, y2 = self._card_box
                    ox0, oy0 = (x1 + x2) * 0.5 * self.s, y2 * self.s
                    self.cv.scale("bubble", ox0, oy0, bsx, bsy)
                    self.cv.move("bubble", 0, bdy * self.s)
            else:
                self._card_box = None
            self._bubble_sig = sig
            self._bubble_was_animating = animating

    def _round_rect(self, x1, y1, x2, y2, r, **kw):
        r = max(0.0, min(float(r), (x2 - x1) * 0.5, (y2 - y1) * 0.5))
        steps = 12
        pts: list[float] = []
        corners = (
            (x2 - r, y1 + r, -math.pi * 0.5, 0.0),
            (x2 - r, y2 - r, 0.0, math.pi * 0.5),
            (x1 + r, y2 - r, math.pi * 0.5, math.pi),
            (x1 + r, y1 + r, math.pi, math.pi * 1.5),
        )
        for cx_c, cy_c, a0, a1 in corners:
            for i in range(steps + 1):
                ang = a0 + (a1 - a0) * (i / steps)
                pts.extend((cx_c + r * math.cos(ang), cy_c + r * math.sin(ang)))
        return self.cv.create_polygon(*self.P(*pts), **kw)

    def _draw_card(self, now: float, anim_p: float = 1.0, anim_dir: str = "open"):
        cv, s = self.cv, self.s
        x1_t = (self.W - self.BW) * 0.5
        x2_t = x1_t + self.BW
        pad = 10.0
        msg = self.flash_text if (self.flash_text and now < self.flash_until) else ""

        if msg:
            ch_t = 76.0
        elif not self.expanded:
            ch_t = pad * 2 + 20.0 + 74.0 * 3 + 66.0
        else:
            ch_t = pad * 2 + 20.0 + 84.0 * 3 + 84.0 + 16.0

        y2_t = self.BH - 2.0
        y1_t = max(6.0, y2_t - ch_t)
        ch_t = y2_t - y1_t
        cx = (x1_t + x2_t) * 0.5

        bg_hex = "#141926"
        border_hex = "#3F4B6B"
        target_r = 24.0
        seed_w, seed_h, seed_r = 40.0, 16.0, 8.0

        if anim_p >= 0.999:
            cur_x1, cur_y1, cur_x2, cur_y2 = x1_t, y1_t, x2_t, y2_t
            cur_r = target_r
            border_alpha = 1.0
        else:
            tail = min(1.0, max(0.0, anim_p / 0.12))
            if anim_dir == "open":
                w_e = soft_out(min(1.0, anim_p / 0.78))
                h_e = soft_bounce(anim_p)
                r_e = soft_out(anim_p)
                border_alpha = soft_out(min(1.0, anim_p / 0.45))
            else:
                # Non-bouncing BrimDeck drawer collapse after content dissolves
                box_e = soft_drawer(max(0.0, min(1.0, anim_p / 0.85)))
                w_e = h_e = r_e = box_e
                border_alpha = soft_out(min(1.0, anim_p / 0.45))
            cur_w = (10.0 + (seed_w - 10.0) * tail) if anim_p < 0.12 else (seed_w + (self.BW - seed_w) * w_e)
            cur_h = (4.0 + (seed_h - 4.0) * tail) if anim_p < 0.12 else (seed_h + (ch_t - seed_h) * h_e)
            cur_r = seed_r + (target_r - seed_r) * r_e
            cur_x1 = cx - cur_w * 0.5
            cur_x2 = cx + cur_w * 0.5
            cur_y2 = y2_t
            cur_y1 = max(2.0, cur_y2 - cur_h)

        cur_w_now = cur_x2 - cur_x1
        cur_h_now = cur_y2 - cur_y1
        safe_r = max(1.0, min(cur_r, cur_w_now * 0.48, cur_h_now * 0.48))
        self._card_box = (cur_x1, cur_y1, cur_x2, cur_y2)

        cur_outline = blend_hex(bg_hex, border_hex, border_alpha)
        self._round_rect(
            cur_x1, cur_y1, cur_x2, cur_y2, safe_r,
            fill=bg_hex, outline=cur_outline, width=max(1, round(1.5 * s)),
        )
        tip_s = min(1.0, cur_w_now / 52.0)
        if tip_s > 0.2:
            tw_h = 7.0 * tip_s
            th_v = 10.0 * tip_s
            cv.create_polygon(
                *self.P(cx - tw_h, cur_y2 - 1, cx, cur_y2 + th_v, cx + tw_h, cur_y2 - 1),
                fill=bg_hex, outline=cur_outline, width=max(1, round(1.2 * s)),
            )
            cv.create_line(
                *self.P(cx - max(1.0, tw_h - 1.0), cur_y2 - 1, cx + max(1.0, tw_h - 1.0), cur_y2 - 1),
                fill=bg_hex, width=max(2, round(2.5 * s)),
            )

        def _row_motion(row_idx: int) -> tuple[float, float]:
            if anim_p >= 0.999:
                return 1.0, 0.0
            if anim_dir == "open":
                start = min(0.54, 0.22 + row_idx * 0.055)
                local = max(0.0, min(1.0, (anim_p - start) / 0.42))
                e = soft_out(local)
                return e, (1.0 - e) * 7.0
            local = max(0.0, min(1.0, (anim_p - 0.55) / 0.45))
            e = soft_out(local)
            return e, (1.0 - e) * -4.0

        def _fits_y(top_y: float, est_h: float = 14.0) -> bool:
            return (cur_y1 + 4.0) <= top_y and (top_y + est_h) <= (cur_y2 - 3.0)

        f = lambda sz, *w: (self.FONT, max(6, int(sz * s)), *w)  # noqa: E731
        wrap_w = (x2_t - x1_t - pad * 2) * s

        if msg:
            alpha, dy = _row_motion(0)
            cy = (cur_y1 + cur_y2) * 0.5 + dy
            if alpha > 0.04 and cur_w_now >= 96.0 and cur_h_now >= 36.0:
                cv.create_text(
                    *self.P(cx, cy),
                    text=msg, fill=blend_hex(bg_hex, "#F1F5F9", alpha), font=f(10, "bold"),
                    width=wrap_w, justify="center",
                )
            return

        codex_theme = str(self.app.cfg.get("codex_color_theme") or "mono")
        lx, rx = cx - 47.0, cx + 47.0
        title = "AI额度" + ("（演示）" if self.app.demo_mode else "")

        t_alpha, t_dy = _row_motion(0)
        t_y = y1_t + pad + t_dy
        if t_alpha > 0.04 and cur_w_now >= 76.0 and _fits_y(t_y, 16.0):
            cv.create_text(
                *self.P(cx, t_y), text=title, anchor="n",
                fill=blend_hex(bg_hex, "#CBD5E1", t_alpha), font=f(10, "bold"),
            )

        y = y1_t + pad + 20.0
        for idx, key in enumerate(SERVICE_ORDER):
            r_alpha, r_dy = _row_motion(idx + 1)
            ry = y + r_dy
            q = self.app.quotas.get(key) or ServiceQuota(key=key, name=key)

            if r_alpha > 0.04 and cur_w_now >= 96.0 and _fits_y(ry, 14.0):
                badge_sz = max(11, round(13.5 * s))
                name_id = cv.create_text(
                    *self.P(cx + 8.5, ry), text=q.name, anchor="n",
                    fill=blend_hex(bg_hex, "#F8FAFC", r_alpha), font=f(9, "bold"),
                )
                nb = cv.bbox(name_id)
                icon_cx = (nb[0] - 4.0 * s - badge_sz * 0.5) if nb else (cx - 18.0 * s)
                icon_cy = ((nb[1] + nb[3]) * 0.5) if nb else ((ry + 8.0) * s)
                badge_photo = PetWindow._get_badge_photo(self, key, codex_theme, badge_sz, r_alpha)
                cv.create_image(icon_cx, icon_cy, image=badge_photo, anchor="c")

            if key in ("codex", "claude", "antigravity"):
                if r_alpha > 0.04 and cur_w_now >= 132.0:
                    if q.ok:
                        five_pct, week_pct = q.outer_pct, q.inner_pct
                        five_reset, week_reset = q.outer_reset, q.inner_reset
                        c5 = "#F87171" if (five_pct is not None and five_pct <= 20.0) else "#F8FAFC"
                        cw = "#F87171" if (week_pct is not None and week_pct <= 20.0) else "#F8FAFC"
                        t5 = f"{five_pct:.0f}%" if five_pct is not None else "--"
                        tw = f"{week_pct:.0f}%" if week_pct is not None else "--"
                        if _fits_y(ry + 14.0, 32.0):
                            cv.create_text(*self.P(lx, ry + 14), text=t5, anchor="n", fill=blend_hex(bg_hex, c5, r_alpha), font=f(20, "bold"))
                            cv.create_text(*self.P(rx, ry + 14), text=tw, anchor="n", fill=blend_hex(bg_hex, cw, r_alpha), font=f(20, "bold"))
                        if _fits_y(ry + 50.0, 14.0):
                            cv.create_text(*self.P(lx, ry + 50), text=f"5h {fmt_reset_hm(five_reset)}", anchor="n", fill=blend_hex(bg_hex, "#CBD5E1", r_alpha), font=f(8))
                            cv.create_text(*self.P(rx, ry + 50), text=f"周 {fmt_countdown(week_reset, with_days=True, fallback_days=7)}", anchor="n", fill=blend_hex(bg_hex, "#CBD5E1", r_alpha), font=f(8))
                        if self.expanded and _fits_y(ry + 67.0, 11.0):
                            extra_detail = q.details[2] if len(q.details) >= 3 else (q.details[0] if q.details else (q.source or ""))
                            sub = str(extra_detail)[:36]
                            cv.create_text(*self.P(cx, ry + 67), text=sub, anchor="n", fill=blend_hex(bg_hex, "#64748B", r_alpha), font=f(7), width=wrap_w, justify="center")
                    else:
                        if _fits_y(ry + 17.0, 20.0):
                            cv.create_text(*self.P(cx, ry + 17), text="--", anchor="n", fill=blend_hex(bg_hex, "#94A3B8", r_alpha), font=f(14, "bold"))
                        if _fits_y(ry + 43.0, 11.0):
                            err = q.error[:26] if q.error else "待连接"
                            cv.create_text(*self.P(cx, ry + 43), text=err, anchor="n", fill=blend_hex(bg_hex, "#94A3B8", r_alpha), font=f(8), width=wrap_w, justify="center")
                step = 74.0 if not self.expanded else 84.0
            elif q.ok and "today_spent" in q.extra:
                if r_alpha > 0.04 and cur_w_now >= 132.0:
                    sym = str(q.extra.get("symbol") or "¥")
                    total = float(q.extra.get("total") or 0.0)
                    low = float(self.app.cfg.get("deepseek_low_balance") or 0.0)
                    c_day = "#F87171" if (q.outer_pct is not None and q.outer_pct <= 20.0) else "#F8FAFC"
                    c_bal = "#F87171" if total <= low else "#F8FAFC"
                    if _fits_y(ry + 14.0, 32.0):
                        cv.create_text(*self.P(lx, ry + 14), text=fmt_money3(q.extra["today_spent"], sym), anchor="n", fill=blend_hex(bg_hex, c_day, r_alpha), font=f(20, "bold"))
                        cv.create_text(*self.P(rx, ry + 14), text=fmt_money3(total, sym), anchor="n", fill=blend_hex(bg_hex, c_bal, r_alpha), font=f(20, "bold"))
                    if _fits_y(ry + 50.0, 14.0):
                        cv.create_text(*self.P(lx, ry + 50), text="今日消耗", anchor="n", fill=blend_hex(bg_hex, "#CBD5E1", r_alpha), font=f(8))
                        cv.create_text(*self.P(rx, ry + 50), text="总余额", anchor="n", fill=blend_hex(bg_hex, "#CBD5E1", r_alpha), font=f(8))
                    if self.expanded and _fits_y(ry + 67.0, 11.0):
                        sub = f"本周已花 {sym}{float(q.extra.get('week_spent') or 0.0):.2f} · 余额 {sym}{total:.2f}"
                        cv.create_text(*self.P(cx, ry + 67), text=sub, anchor="n", fill=blend_hex(bg_hex, "#64748B", r_alpha), font=f(7), width=wrap_w, justify="center")
                step = 66.0 if not self.expanded else 84.0
            else:
                if r_alpha > 0.04 and cur_w_now >= 110.0:
                    val_col = "#F87171" if (q.ok and q.min_pct() is not None and q.min_pct() <= 20.0) else ("#F8FAFC" if q.ok else "#94A3B8")
                    if _fits_y(ry + 15.0, 30.0):
                        cv.create_text(*self.P(cx, ry + 15), text=q.headline, anchor="n", fill=blend_hex(bg_hex, val_col, r_alpha), font=f(19, "bold"), width=wrap_w, justify="center")
                    if self.expanded and q.ok and _fits_y(ry + 45.0, 11.0):
                        spend_txt = q.details[1] if len(q.details) >= 2 else (q.details[0] if q.details else "")
                        if spend_txt:
                            cv.create_text(*self.P(cx, ry + 45), text=str(spend_txt)[:34], anchor="n", fill=blend_hex(bg_hex, "#94A3B8", r_alpha), font=f(7), width=wrap_w, justify="center")
                    elif not q.ok and _fits_y(ry + 44.0, 11.0):
                        err_txt = q.error[:26] if q.error else "待连接"
                        cv.create_text(*self.P(cx, ry + 44), text=err_txt, anchor="n", fill=blend_hex(bg_hex, "#94A3B8", r_alpha), font=f(8), width=wrap_w, justify="center")
                step = 66.0 if not self.expanded else 84.0

            if idx < len(SERVICE_ORDER) - 1:
                sep_y = ry + step - 4.0
                if r_alpha > 0.04 and cur_w_now >= 60.0 and _fits_y(sep_y, 2.0):
                    sx1 = max(cur_x1 + pad, x1_t + pad)
                    sx2 = min(cur_x2 - pad, x2_t - pad)
                    if sx2 > sx1:
                        cv.create_line(
                            *self.P(sx1, sep_y, sx2, sep_y),
                            fill=blend_hex(bg_hex, "#242D42", r_alpha), width=max(1, round(1.0 * s)),
                        )
            y += step

        if self.expanded:
            f_alpha, f_dy = _row_motion(len(SERVICE_ORDER) + 1)
            fy = y2_t - pad - 2 + f_dy
            if f_alpha > 0.04 and cur_w_now >= 120.0 and _fits_y(fy - 11.0, 11.0):
                upd = self.app.last_updated.strftime("%H:%M") if self.app.last_updated else "--:--"
                cv.create_text(
                    *self.P(cx, fy), text=f"更新 {upd} · 双击刷新",
                    anchor="s", fill=blend_hex(bg_hex, "#64748B", f_alpha), font=f(8),
                )

    def animate(self):
        now = time.time()
        dt_step = min(3.0, (now - getattr(self, "_last_tick", now - 0.04)) / 0.04)
        self._last_tick = now
        self.t += 0.09 * dt_step
        self.jump = max(0.0, self.jump - 0.045 * dt_step)
        if self.app.cfg.get("pose_cycle_enabled", False):
            interval_s = pose_cycle_minutes(self.app.cfg) * 60.0
            last_at = float(self.app.cfg.get("pose_cycle_last_at") or 0.0)
            if (now - last_at) >= interval_s:
                self._advance_pose_cycle(now=now)
        try:
            self.draw()
        except Exception as exc:  # noqa: BLE001
            if not getattr(self, "_draw_err_logged", False):
                log.error("draw error: %s", exc, exc_info=True)
                self._draw_err_logged = True

        bub_anim = (self._bub_p != self._bub_to) or (0.0 < self._bub_p < 1.0)
        busy = self.busy(now) or self.jump > 0.0 or self._drag is not None or bub_anim
        set_hires_timer(busy)
        nxt = 8 if busy else 100
        spent = int((time.time() - now) * 1000)
        self.root.after(max(1, nxt - spent), self.animate)
