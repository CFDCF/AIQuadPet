# -*- coding: utf-8 -*-
"""Full 4-tab dark-glass Control Center UI: Live Overview, Ring Gallery, Pose Studio, and Settings."""
from __future__ import annotations

import ctypes
import math
import tkinter as tk
from typing import TYPE_CHECKING

from PIL import Image, ImageTk

from config_store import (
    APP_ICON_PATH,
    IS_WIN,
    POSE_CYCLE_CHOICES,
    autostart_enabled,
    fmt_minutes,
    pose_cycle_minutes,
    save_config,
)
from providers import SERVICE_ORDER, ServiceQuota, fmt_countdown, fmt_reset_hm, fmt_reset_mdhm
from renderer import (
    LAYOUT_STYLES,
    POSE_CHOICES,
    POSE_GROUPS,
    ensure_app_icon,
    render_pet_composite,
    render_service_badge_icon,
)
from styled_menu import get_work_area_for_point

if TYPE_CHECKING:
    from pet_window import PetWindow


def _draw_round_rect(cv: tk.Canvas, x1: float, y1: float, x2: float, y2: float, r: float, steps: int = 10, **kw) -> int:
    r = max(0.0, min(float(r), (x2 - x1) * 0.5, (y2 - y1) * 0.5))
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
    return cv.create_polygon(*pts, **kw)


def _fit_rgba_thumb(img: Image.Image, max_w: int, max_h: int) -> Image.Image:
    scale = min(max_w / max(1, img.width), max_h / max(1, img.height))
    nw = max(1, int(round(img.width * scale)))
    nh = max(1, int(round(img.height * scale)))
    if (nw, nh) == img.size:
        return img
    return img.resize((nw, nh), Image.LANCZOS)


def _enable_win_dark_titlebar(win: tk.Toplevel) -> None:
    if not IS_WIN:
        return
    try:
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
        val = ctypes.c_int(1)
        for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(hwnd),
                ctypes.c_uint(attr),
                ctypes.byref(val),
                ctypes.sizeof(val),
            )
    except Exception:  # noqa: BLE001
        pass


class GalleryWindow:
    """Single-instance 4-tab dark-glass Control Center (Overview / Layouts / Poses / Settings)."""

    BG_BODY = "#0E131F"
    BG_BAR = "#141926"
    CARD_BG = "#141926"
    CARD_HOVER = "#1D263B"
    CARD_BORDER = "#2A3550"
    CARD_HOVER_BORDER = "#475B88"
    ACTIVE_BORDER = "#60A5FA"
    ACTIVE_BG = "#182338"
    BADGE_BG = "#2563EB"
    PILL_IDLE = "#1A2236"
    PILL_HOVER = "#232E48"
    PILL_ACTIVE = "#2563EB"
    TEXT_PRIMARY = "#F8FAFC"
    TEXT_MUTED = "#94A3B8"
    TEXT_SUB = "#CBD5E1"
    DIVIDER = "#222C42"
    GREEN = "#34D399"
    AMBER = "#FBBF24"
    RED = "#F87171"

    W = 880
    H = 640

    def __init__(self, pet_win: "PetWindow"):
        self.pet = pet_win
        self._win: tk.Toplevel | None = None
        self._cv: tk.Canvas | None = None
        self._tab: str = "overview"  # "overview" | "layouts" | "poses" | "settings"
        self._pose_group: str = "all"
        self._hover_id: str | None = None
        self._regions: list[tuple[str, float, float, float, float, callable]] = []
        self._thumbs: list[ImageTk.PhotoImage] = []
        self._font = "Microsoft YaHei UI" if IS_WIN else "Helvetica"
        self._tick_id: str | None = None

    @property
    def is_open(self) -> bool:
        if self._win is None:
            return False
        try:
            return bool(self._win.winfo_exists())
        except tk.TclError:
            return False

    def show(self, tab: str = "overview"):
        if tab in ("overview", "layouts", "poses", "settings"):
            self._tab = tab
        if self.is_open and self._win is not None:
            self._win.deiconify()
            self._win.lift()
            try:
                self._win.focus_force()
            except tk.TclError:
                pass
            self.refresh()
            self._schedule_tick()
            return

        win = tk.Toplevel(self.pet.root)
        self._win = win
        win.title("AI 四模桌宠 · 控制中心")
        win.configure(bg=self.BG_BODY)
        win.resizable(False, False)
        win.attributes("-topmost", True)
        win.protocol("WM_DELETE_WINDOW", self.close)
        win.bind("<Escape>", lambda _e: self.close())

        try:
            ico = ensure_app_icon(self.pet.app.assets_dir if hasattr(self.pet.app, "assets_dir") else None)
            if ico and ico.is_file():
                win.iconbitmap(str(ico))
        except Exception:  # noqa: BLE001
            try:
                if APP_ICON_PATH.is_file():
                    win.iconbitmap(str(APP_ICON_PATH))
            except Exception:  # noqa: BLE001
                pass

        px = self.pet.root.winfo_rootx() + self.pet.root.winfo_width() // 2
        py = self.pet.root.winfo_rooty() + self.pet.root.winfo_height() // 2
        left, top, right, bottom = get_work_area_for_point(self.pet.root, px, py)
        wx = max(left + 8, min(right - self.W - 8, left + (right - left - self.W) // 2))
        wy = max(top + 8, min(bottom - self.H - 8, top + (bottom - top - self.H) // 2))
        win.geometry(f"{self.W}x{self.H}+{wx}+{wy}")

        cv = tk.Canvas(win, width=self.W, height=self.H, bg=self.BG_BODY, highlightthickness=0, bd=0)
        cv.pack(fill="both", expand=True)
        self._cv = cv

        cv.bind("<Motion>", self._on_motion)
        cv.bind("<Leave>", self._on_leave)
        cv.bind("<ButtonRelease-1>", self._on_click)

        win.update_idletasks()
        _enable_win_dark_titlebar(win)
        self.refresh()
        self._schedule_tick()
        try:
            win.focus_force()
        except tk.TclError:
            pass

    def _schedule_tick(self):
        self._cancel_tick()
        if self.is_open and self._win is not None:
            self._tick_id = self._win.after(2000, self._on_tick)

    def _cancel_tick(self):
        if self._tick_id is not None and self._win is not None:
            try:
                self._win.after_cancel(self._tick_id)
            except tk.TclError:
                pass
        self._tick_id = None

    def _on_tick(self):
        self._tick_id = None
        if not self.is_open:
            return
        if self._tab == "overview":
            self.refresh()
        self._schedule_tick()

    def close(self):
        self._cancel_tick()
        self._hover_id = None
        self._regions.clear()
        self._thumbs.clear()
        if self._win is not None:
            try:
                self._win.destroy()
            except tk.TclError:
                pass
            self._win = None
        self._cv = None

    def _on_motion(self, e):
        hit = None
        for rid, x1, y1, x2, y2, _cb in self._regions:
            if x1 <= e.x <= x2 and y1 <= e.y <= y2:
                hit = rid
                break
        if self._cv is not None:
            self._cv.config(cursor="hand2" if hit else "")
        if hit != self._hover_id:
            self._hover_id = hit
            self.refresh()

    def _on_leave(self, _e):
        if self._cv is not None:
            self._cv.config(cursor="")
        if self._hover_id is not None:
            self._hover_id = None
            self.refresh()

    def _on_click(self, e):
        for _rid, x1, y1, x2, y2, cb in self._regions:
            if x1 <= e.x <= x2 and y1 <= e.y <= y2:
                cb()
                if self.is_open:
                    self.refresh()
                return

    def _switch_tab(self, tab: str):
        if self._tab != tab:
            self._tab = tab
            self._hover_id = None

    def _pill(
        self,
        cv: tk.Canvas,
        rid: str,
        x: float,
        y: float,
        w: float,
        h: float,
        label: str,
        cb,
        active: bool = False,
        font_tuple=None,
        swatch: str | None = None,
        radius: float = 10.0,
    ) -> float:
        hov = self._hover_id == rid
        bg = self.ACTIVE_BG if active else (self.PILL_HOVER if hov else self.PILL_IDLE)
        out = self.ACTIVE_BORDER if active else (self.CARD_HOVER_BORDER if hov else self.CARD_BORDER)
        _draw_round_rect(cv, x, y, x + w, y + h, radius, fill=bg, outline=out, width=1)
        cy = y + h * 0.5
        if swatch:
            cv.create_oval(x + 10, cy - 5, x + 20, cy + 5, fill=swatch, outline="#475569", width=1)
            cv.create_text(x + 25, cy, text=label, anchor="w", fill=self.TEXT_PRIMARY if active else self.TEXT_SUB, font=font_tuple)
        else:
            cv.create_text(
                x + w * 0.5, cy, text=label, anchor="c",
                fill=self.TEXT_PRIMARY if (active or hov) else self.TEXT_SUB,
                font=font_tuple,
            )
        self._regions.append((rid, x, y, x + w, y + h, cb))
        return x + w

    def _toggle_row(
        self,
        cv: tk.Canvas,
        rid: str,
        x1: float,
        y: float,
        x2: float,
        label: str,
        is_on: bool,
        cb,
        f,
    ) -> None:
        hov = self._hover_id == rid
        if hov:
            _draw_round_rect(cv, x1 - 6, y - 14, x2 + 6, y + 14, 8, fill="#1B2438", outline="#2E3C5C", width=1)
        cv.create_text(x1 + 4, y, text=label, anchor="w", fill=self.TEXT_PRIMARY if hov else self.TEXT_SUB, font=f(9))
        tw, th = 32.0, 17.0
        tx1, ty1 = x2 - tw - 4, y - th * 0.5
        tx2, ty2 = x2 - 4, y + th * 0.5
        trk = self.PILL_ACTIVE if is_on else "#2A344B"
        _draw_round_rect(cv, tx1, ty1, tx2, ty2, th * 0.48, fill=trk, outline=self.PILL_ACTIVE if is_on else "#3B496B", width=1)
        kr = 5.5
        kx = (tx2 - 8.5) if is_on else (tx1 + 8.5)
        kcol = "#FFFFFF" if is_on else "#94A3B8"
        cv.create_oval(kx - kr, y - kr, kx + kr, y + kr, fill=kcol, outline="")
        self._regions.append((rid, x1 - 6, y - 14, x2 + 6, y + 14, cb))

    def refresh(self):
        if not self.is_open or self._cv is None:
            return
        cv = self._cv
        cv.delete("all")
        self._regions.clear()
        self._thumbs.clear()

        cfg = self.pet.app.cfg
        f = lambda sz, *w: (self._font, sz, *w)  # noqa: E731

        # Header bar
        cv.create_rectangle(0, 0, self.W, 56, fill=self.BG_BAR, outline="")
        cv.create_line(0, 56, self.W, 56, fill=self.DIVIDER, width=1)

        dx = 22.0
        for col in ("#E2E8F0", "#F97316", "#818CF8", "#3B82F6"):
            cv.create_oval(dx - 3.5, 28 - 3.5, dx + 3.5, 28 + 3.5, fill=col, outline="")
            dx += 11.0
        cv.create_text(dx + 6.0, 28, text="AI 四模桌宠 · 控制中心", anchor="w", fill=self.TEXT_PRIMARY, font=f(12, "bold"))

        tabs = (
            ("tab_overview", "overview", "📊 实时概览", 374, 486),
            ("tab_layouts", "layouts", f"◎ 圆环样式 ({len(LAYOUT_STYLES)})", 494, 616),
            ("tab_poses", "poses", f"✧ 立绘动作 ({len(POSE_CHOICES)})", 624, 746),
            ("tab_settings", "settings", "⚙ 偏好设置", 754, 860),
        )
        for rid, tkey, tlabel, tx1, tx2 in tabs:
            active = self._tab == tkey
            hov = self._hover_id == rid
            bg = self.PILL_ACTIVE if active else (self.PILL_HOVER if hov else self.PILL_IDLE)
            out = "#93C5FD" if active else (self.CARD_HOVER_BORDER if hov else self.CARD_BORDER)
            _draw_round_rect(cv, tx1, 13, tx2, 43, 12, fill=bg, outline=out, width=1)
            cv.create_text(
                (tx1 + tx2) * 0.5, 28, text=tlabel, anchor="c",
                fill=self.TEXT_PRIMARY if (active or hov) else self.TEXT_SUB,
                font=f(9, "bold" if active else "normal"),
            )
            self._regions.append((rid, tx1, 13, tx2, 43, lambda k=tkey: self._switch_tab(k)))

        if self._tab == "overview":
            self._draw_overview_tab(cv, cfg, f)
        elif self._tab == "layouts":
            self._draw_layouts_tab(cv, cfg, f)
        elif self._tab == "poses":
            self._draw_poses_tab(cv, cfg, f)
        else:
            self._draw_settings_tab(cv, cfg, f)

    # ------------------------------------------------------------------ Tab 1: Overview

    def _draw_overview_tab(self, cv: tk.Canvas, cfg: dict, f):
        app = self.pet.app
        upd = app.last_updated.strftime("%H:%M:%S") if getattr(app, "last_updated", None) else "--:--:--"
        mode_tag = "演示数据模式" if getattr(app, "demo_mode", False) else f"后台频率：常规 {int(cfg.get('refresh_seconds') or 30)}s · Claude {int(cfg.get('claude_refresh_seconds') or 120)}s"
        cv.create_text(24, 79, text=f"最近更新 {upd}  ·  {mode_tag}", anchor="w", fill=self.TEXT_MUTED, font=f(9))

        cols = 2
        mx, top_y = 24.0, 102.0
        gx, gy = 16.0, 16.0
        cw = (self.W - mx * 2.0 - gx) / cols
        ch = 216.0
        codex_theme = str(cfg.get("codex_color_theme") or "mono")

        for i, key in enumerate(SERVICE_ORDER):
            r, c = divmod(i, cols)
            x1 = mx + c * (cw + gx)
            y1 = top_y + r * (ch + gy)
            x2, y2 = x1 + cw, y1 + ch
            q: ServiceQuota = app.quotas.get(key) or ServiceQuota(key=key, name=key)

            _draw_round_rect(cv, x1, y1, x2, y2, 16, fill=self.CARD_BG, outline=self.CARD_BORDER, width=1)

            badge_img = render_service_badge_icon(key, size_px=22, bg_rgb=(20, 25, 38), codex_theme=codex_theme)
            badge_ph = ImageTk.PhotoImage(badge_img)
            self._thumbs.append(badge_ph)
            cv.create_image(x1 + 26, y1 + 26, image=badge_ph, anchor="c")
            cv.create_text(x1 + 44, y1 + 26, text=q.name, anchor="w", fill=self.TEXT_PRIMARY, font=f(12, "bold"))

            # Status pill
            if q.status == "live":
                st_txt, st_fg, st_bg = "在线", self.GREEN, "#132E28"
            elif q.status == "demo":
                st_txt, st_fg, st_bg = "演示", "#93C5FD", "#172546"
            elif q.status == "partial":
                st_txt, st_fg, st_bg = "缓存保留", self.AMBER, "#2E2514"
            elif q.status == "unconfigured":
                st_txt, st_fg, st_bg = "未启用/配置", self.TEXT_MUTED, "#1D2436"
            else:
                st_txt, st_fg, st_bg = "异常/离线", self.RED, "#351B24"
            _draw_round_rect(cv, x2 - 144, y1 + 15, x2 - 76, y1 + 37, 9, fill=st_bg, outline=st_fg, width=1)
            cv.create_text(x2 - 110, y1 + 26, text=st_txt, anchor="c", fill=st_fg, font=f(8, "bold"))

            # Per-card Refresh button
            ref_fn = (lambda k=key: app.request_refresh(manual=True, service_key=k)) if hasattr(app, "request_refresh") else (lambda: None)
            self._pill(cv, f"ov_ref_{key}", x2 - 68, y1 + 15, 54, 22, "↻ 刷新", ref_fn, active=False, font_tuple=f(8), radius=9)

            cv.create_line(x1 + 16, y1 + 48, x2 - 16, y1 + 48, fill=self.DIVIDER, width=1)

            if key in ("codex", "claude", "antigravity"):
                if q.ok:
                    c5 = self.RED if (q.outer_pct is not None and q.outer_pct <= 20.0) else self.TEXT_PRIMARY
                    cw_col = self.RED if (q.inner_pct is not None and q.inner_pct <= 20.0) else self.TEXT_PRIMARY
                    t5 = f"{q.outer_pct:.0f}%" if q.outer_pct is not None else "--"
                    tw = f"{q.inner_pct:.0f}%" if q.inner_pct is not None else "--"
                    lx, rx = x1 + cw * 0.28, x1 + cw * 0.72
                    cv.create_text(lx, y1 + 88, text=t5, anchor="c", fill=c5, font=f(24, "bold"))
                    cv.create_text(rx, y1 + 88, text=tw, anchor="c", fill=cw_col, font=f(24, "bold"))
                    cv.create_text(lx, y1 + 118, text=f"5h · 重置 {fmt_reset_hm(q.outer_reset)}", anchor="c", fill=self.TEXT_SUB, font=f(8))
                    if q.inner_reset is not None:
                        # control center only: exact reset date/time, countdown on a second line
                        cv.create_text(rx, y1 + 118, text=f"周 · 重置 {fmt_reset_mdhm(q.inner_reset)}", anchor="c", fill=self.TEXT_SUB, font=f(8))
                        cv.create_text(rx, y1 + 136, text=f"还剩 {fmt_countdown(q.inner_reset, True)}", anchor="c", fill=self.TEXT_MUTED, font=f(8))
                    else:
                        cv.create_text(rx, y1 + 118, text=f"周 · {fmt_countdown(q.inner_reset, True, fallback_days=7)}", anchor="c", fill=self.TEXT_SUB, font=f(8))
                else:
                    cv.create_text(x1 + cw * 0.5, y1 + 86, text=q.headline or "--", anchor="c", fill=self.TEXT_MUTED, font=f(16, "bold"))
                    if q.error:
                        cv.create_text(x1 + cw * 0.5, y1 + 116, text=q.error[:44], anchor="c", fill=self.RED, font=f(8))
            elif q.ok and "today_spent" in q.extra:
                sym = str(q.extra.get("symbol") or "¥")
                total = float(q.extra.get("total") or 0.0)
                c_day = self.RED if (q.outer_pct is not None and q.outer_pct <= 20.0) else self.TEXT_PRIMARY
                c_bal = self.RED if total <= float(cfg.get("deepseek_low_balance") or 0.0) else self.TEXT_PRIMARY
                lx, rx = x1 + cw * 0.28, x1 + cw * 0.72
                cv.create_text(lx, y1 + 88, text=f"{sym}{float(q.extra['today_spent']):.2f}", anchor="c", fill=c_day, font=f(24, "bold"))
                cv.create_text(rx, y1 + 88, text=f"{sym}{total:.2f}", anchor="c", fill=c_bal, font=f(24, "bold"))
                cv.create_text(lx, y1 + 118, text="今日消耗", anchor="c", fill=self.TEXT_SUB, font=f(8))
                cv.create_text(rx, y1 + 118, text="总余额", anchor="c", fill=self.TEXT_SUB, font=f(8))
                if q.details:
                    cv.create_text(x1 + cw * 0.5, y1 + 140, text=q.details[0][:46], anchor="c", fill=self.TEXT_MUTED, font=f(8))
            else:
                val_col = self.RED if (q.ok and q.min_pct() is not None and q.min_pct() <= 20.0) else (self.TEXT_PRIMARY if q.ok else self.TEXT_MUTED)
                cv.create_text(x1 + cw * 0.5, y1 + 86, text=q.headline or "--", anchor="c", fill=val_col, font=f(24, "bold"))
                if q.ok and q.details:
                    cv.create_text(x1 + cw * 0.5, y1 + 118, text=q.details[0][:46], anchor="c", fill=self.TEXT_SUB, font=f(8))
                elif q.error:
                    cv.create_text(x1 + cw * 0.5, y1 + 118, text=q.error[:44], anchor="c", fill=self.RED, font=f(8))

            # Extra details & source footer inside card
            extra_lines = [d for d in q.details[1:3]] if len(q.details) > 1 else []
            footer_txt = "  |  ".join(extra_lines)[:58] if extra_lines else (q.details[0][:58] if q.details else "")
            if footer_txt:
                cv.create_text(x1 + 16, y2 - 40, text=footer_txt, anchor="w", fill=self.TEXT_MUTED, font=f(8))
            src_txt = f"来源：{q.source or '未连接'}"
            if q.updated_at:
                src_txt += f" · {q.updated_at.astimezone().strftime('%H:%M:%S')}"
            cv.create_text(x1 + 16, y2 - 19, text=src_txt[:58], anchor="w", fill="#64748B", font=f(8))

        # Bottom quick action bar (y: 564..616)
        _draw_round_rect(cv, 24, 562, self.W - 24, 616, 14, fill=self.CARD_BG, outline=self.CARD_BORDER, width=1)
        demo_on = bool(getattr(app, "demo_mode", False))
        actions = [
            ("act_refresh", "⟳ 刷新全部", 112.0, lambda: app.request_refresh(manual=True), False),
            ("act_duang", "💫 测试 Q 弹", 112.0, self.pet.trigger_duang_test, False),
            ("act_demo", "🧪 演示模式：开" if demo_on else "🧪 演示模式：关", 136.0, getattr(app, "toggle_demo_mode", lambda: None), demo_on),
            ("act_ds_reset", "↺ 重置 DS 消费", 126.0, getattr(app, "reset_deepseek_stats", lambda: None), False),
            ("act_cfg", "📄 打开 config.json", 136.0, getattr(app, "open_config", lambda: None), False),
            ("act_log", "📋 查看日志", 108.0, getattr(app, "open_log", lambda: None), False),
        ]
        px = 38.0
        for rid, lbl, pw, cb, act in actions:
            px = self._pill(cv, rid, px, 574, pw, 30, lbl, cb, active=act, font_tuple=f(9), radius=10) + 12.0

    # ------------------------------------------------------------------ Tab 2: Layouts

    def _draw_layouts_tab(self, cv: tk.Canvas, cfg: dict, f):
        cur_theme = str(cfg.get("codex_color_theme") or "mono")
        cv.create_text(22, 83, text="GPT配色:", anchor="w", fill=self.TEXT_MUTED, font=f(9))
        themes = (
            ("mono", "黑灰", "#E2E8F0"),
            ("pink", "樱粉", "#F472B6"),
            ("gold", "琥珀", "#FBBF24"),
            ("crimson", "曜红", "#F43F5E"),
        )
        px = 82.0
        for tkey, tname, sw in themes:
            px = self._pill(cv, f"theme_{tkey}", px, 69, 64.0, 28.0, tname, lambda tk_=tkey: self.pet._set_gpt_theme(tk_), active=(cur_theme == tkey), font_tuple=f(8), swatch=sw, radius=10) + 6.0

        # Ring mode
        ring_mode = str(cfg.get("ring_mode") or "remaining")
        cv.create_text(px + 8, 83, text="进度:", anchor="w", fill=self.TEXT_MUTED, font=f(9))
        px += 46.0
        for rm_k, rm_lbl in (("remaining", "剩余%"), ("used", "已用%")):
            px = self._pill(cv, f"rm_{rm_k}", px, 69, 54.0, 28.0, rm_lbl, lambda k=rm_k: self.pet._set_cfg("ring_mode", k), active=(ring_mode == rm_k), font_tuple=f(8), radius=10) + 6.0

        # Pet size
        pet_size = int(cfg.get("pet_size") or 190)
        cv.create_text(px + 8, 83, text="大小:", anchor="w", fill=self.TEXT_MUTED, font=f(9))
        px += 46.0
        for sz_v in (160, 190, 220, 245):
            px = self._pill(cv, f"sz_{sz_v}", px, 69, 44.0, 28.0, str(sz_v), lambda v=sz_v: self.pet._set_cfg("pet_size", v), active=(pet_size == sz_v), font_tuple=f(8), radius=10) + 5.0

        cur_layout = str(cfg.get("layout_style") or "dock")
        ring_mode = str(cfg.get("ring_mode") or "remaining")
        codex_theme = str(cfg.get("codex_color_theme") or "mono")
        sprite_key = self.pet._active_sprite_key()
        chibi = self.pet.cutouts.get(sprite_key) or next(iter(self.pet.cutouts.values()))

        cols = 4
        margin_x, top_y = 22.0, 110.0
        gap_x, gap_y = 14.0, 14.0
        cw = (self.W - margin_x * 2.0 - gap_x * (cols - 1)) / cols
        ch = 248.0

        for i, (style, label) in enumerate(LAYOUT_STYLES):
            r, c = divmod(i, cols)
            x1 = margin_x + c * (cw + gap_x)
            y1 = top_y + r * (ch + gap_y)
            x2, y2 = x1 + cw, y1 + ch
            rid = f"layout_{style}"
            active = cur_layout == style
            hov = self._hover_id == rid

            bg = self.ACTIVE_BG if active else (self.CARD_HOVER if hov else self.CARD_BG)
            out = self.ACTIVE_BORDER if active else (self.CARD_HOVER_BORDER if hov else self.CARD_BORDER)
            _draw_round_rect(cv, x1, y1, x2, y2, 14, fill=bg, outline=out, width=2 if active else 1)

            rgba, _meta = render_pet_composite(
                chibi,
                self.pet.app.quotas,
                layout_style=style,
                pet_size=118,
                ring_mode=ring_mode,
                codex_theme=codex_theme,
                supersample=2,
                key_for_tk=False,
            )
            thumb = _fit_rgba_thumb(rgba, int(cw - 18), 180)
            photo = ImageTk.PhotoImage(thumb)
            self._thumbs.append(photo)
            cv.create_image((x1 + x2) * 0.5, y1 + 100.0, image=photo, anchor="c")

            if active:
                _draw_round_rect(cv, x2 - 44, y1 + 8, x2 - 8, y1 + 26, 8, fill=self.BADGE_BG, outline="")
                cv.create_text(x2 - 26, y1 + 17, text="当前", anchor="c", fill="#FFFFFF", font=f(7, "bold"))

            short_lbl = label.split("：", 1)[-1]
            code_lbl = label.split("：", 1)[0]
            cv.create_text((x1 + x2) * 0.5, y2 - 34, text=code_lbl, anchor="c", fill=self.TEXT_MUTED, font=f(8))
            cv.create_text(
                (x1 + x2) * 0.5, y2 - 16, text=short_lbl, anchor="c",
                fill=self.TEXT_PRIMARY if (active or hov) else self.TEXT_SUB,
                font=f(9, "bold" if active else "normal"),
            )
            self._regions.append((rid, x1, y1, x2, y2, lambda s_key=style: self.pet._set_cfg("layout_style", s_key)))

    # ------------------------------------------------------------------ Tab 3: Poses

    def _set_pose_group(self, grp: str) -> None:
        self._pose_group = grp
        self.refresh()

    def _draw_poses_tab(self, cv: tk.Canvas, cfg: dict, f):
        cycle_on = bool(cfg.get("pose_cycle_enabled", False))
        mood_on = bool(cfg.get("auto_mood", True))
        cycle_min = pose_cycle_minutes(cfg)

        px = 22.0
        px = self._pill(
            cv, "ctrl_cycle", px, 66, 122.0, 26.0,
            "🔁 随机轮换：开" if cycle_on else "🔁 随机轮换：关",
            self.pet._toggle_pose_cycle, active=cycle_on, font_tuple=f(9), radius=10,
        ) + 10.0
        cv.create_text(px, 79, text="每隔", anchor="w", fill=self.TEXT_MUTED, font=f(8))
        px += 30.0
        for mv in POSE_CYCLE_CHOICES:
            px = self._pill(
                cv, f"ctrl_pmin_{mv}", px, 66, 40.0, 26.0, fmt_minutes(mv),
                lambda v=mv: self.pet._set_pose_interval(v),
                active=(cycle_min == mv), font_tuple=f(8), radius=10,
            ) + 5.0
        custom = cycle_min not in POSE_CYCLE_CHOICES
        px = self._pill(
            cv, "ctrl_pmin_custom", px, 66, 62.0, 26.0,
            f"{fmt_minutes(cycle_min)} ✎" if custom else "自定义",
            self.pet._ask_pose_interval, active=custom, font_tuple=f(8), radius=10,
        ) + 10.0
        px = self._pill(cv, "ctrl_rand", px, 66, 104.0, 26.0, "🎲 立即随机", self.pet._pick_random_pose, font_tuple=f(9), radius=10) + 8.0
        px = self._pill(
            cv, "ctrl_mood", px, 66, 134.0, 26.0,
            "✨ 自动切表情：开" if mood_on else "✨ 自动切表情：关",
            self.pet._toggle_auto_mood, active=mood_on, font_tuple=f(9), radius=10,
        )
        cv.create_text(self.W - 22, 79, text="点击固定立绘", anchor="e", fill=self.TEXT_MUTED, font=f(8))

        gx = 22.0
        gx = self._pill(
            cv, "pose_grp_all", gx, 98, 92.0, 24.0,
            f"全部 ({len(POSE_CHOICES)})",
            lambda: self._set_pose_group("all"),
            active=(self._pose_group == "all"), font_tuple=f(8), radius=9,
        ) + 8.0
        pose_map = dict(POSE_CHOICES)
        selected_items = list(POSE_CHOICES)
        for gid, glabel, gkeys in POSE_GROUPS:
            valid_keys = [k for k in gkeys if k in pose_map]
            pill_lbl = f"{glabel} ({len(valid_keys)})"
            pw_est = max(98.0, float(len(pill_lbl) * 9 + 26))
            gx = self._pill(
                cv, f"pose_grp_{gid}", gx, 98, pw_est, 24.0,
                pill_lbl,
                lambda g=gid: self._set_pose_group(g),
                active=(self._pose_group == gid), font_tuple=f(8), radius=9,
            ) + 8.0
            if self._pose_group == gid:
                selected_items = [(k, pose_map[k]) for k in valid_keys]

        cur_pose = self.pet._active_sprite_key()
        total = len(selected_items)
        margin_x, top_y = 20.0, 130.0
        if total <= 4:
            cols = min(4, max(2, total))
            gap_x, gap_y = 14.0, 14.0
            ch = 330.0
            thumb_max = 176
            thumb_dy = 0.44
        elif total <= 12:
            cols = 4
            gap_x, gap_y = 12.0, 12.0
            ch = 152.0
            thumb_max = 90
            thumb_dy = 0.36
        elif total <= 18:
            cols = 6
            gap_x, gap_y = 10.0, 10.0
            ch = 154.0
            thumb_max = 84
            thumb_dy = 0.37
        else:
            cols = 7
            gap_x, gap_y = 8.0, 8.0
            ch = 117.0
            thumb_max = 66
            thumb_dy = 0.36

        cw = (self.W - margin_x * 2.0 - gap_x * (cols - 1)) / cols

        for i, (pkey, label) in enumerate(selected_items):
            r, c = divmod(i, cols)
            x1 = margin_x + c * (cw + gap_x)
            y1 = top_y + r * (ch + gap_y)
            x2, y2 = x1 + cw, y1 + ch
            rid = f"pose_{pkey}"
            active = cur_pose == pkey
            hov = self._hover_id == rid

            bg = self.ACTIVE_BG if active else (self.CARD_HOVER if hov else self.CARD_BG)
            out = self.ACTIVE_BORDER if active else (self.CARD_HOVER_BORDER if hov else self.CARD_BORDER)
            _draw_round_rect(cv, x1, y1, x2, y2, 14, fill=bg, outline=out, width=2 if active else 1)

            raw_img = self.pet.cutouts.get(pkey)
            if raw_img is not None:
                thumb = _fit_rgba_thumb(raw_img, thumb_max, thumb_max)
                photo = ImageTk.PhotoImage(thumb)
                self._thumbs.append(photo)
                cv.create_image((x1 + x2) * 0.5, y1 + ch * thumb_dy, image=photo, anchor="c")

            if active:
                _draw_round_rect(cv, x2 - 40, y1 + 6, x2 - 6, y1 + 24, 8, fill=self.BADGE_BG, outline="")
                cv.create_text(x2 - 23, y1 + 15, text="当前", anchor="c", fill="#FFFFFF", font=f(7, "bold"))

            cat_lbl, name_lbl = label.split(" · ", 1) if " · " in label else ("", label)
            if cat_lbl:
                cv.create_text((x1 + x2) * 0.5, y2 - 31, text=cat_lbl, anchor="c", fill=self.TEXT_MUTED, font=f(7))
            cv.create_text(
                (x1 + x2) * 0.5, y2 - 14, text=name_lbl, anchor="c",
                fill=self.TEXT_PRIMARY if (active or hov) else self.TEXT_SUB,
                font=f(9 if total <= 18 else 8, "bold" if active else "normal"),
            )
            self._regions.append((rid, x1, y1, x2, y2, lambda pk=pkey: self.pet._select_pose(pk)))

    # ------------------------------------------------------------------ Tab 4: Settings

    def _draw_settings_tab(self, cv: tk.Canvas, cfg: dict, f):
        app = self.pet.app
        cv.create_text(24, 79, text="所有修改立即生效并自动写入 config.json", anchor="w", fill=self.TEXT_MUTED, font=f(9))

        mx, top_y = 24.0, 102.0
        gx, gy = 16.0, 16.0
        cw = (self.W - mx * 2.0 - gx) / 2.0
        ch = 250.0

        # Card 1: Polling & Claude Source
        x1, y1, x2, y2 = mx, top_y, mx + cw, top_y + ch
        _draw_round_rect(cv, x1, y1, x2, y2, 16, fill=self.CARD_BG, outline=self.CARD_BORDER, width=1)
        cv.create_text(x1 + 18, y1 + 24, text="刷新频率 & Claude 来源", anchor="w", fill=self.TEXT_PRIMARY, font=f(11, "bold"))
        cv.create_line(x1 + 16, y1 + 44, x2 - 16, y1 + 44, fill=self.DIVIDER, width=1)

        cur_ref = int(cfg.get("refresh_seconds") or 30)
        cv.create_text(x1 + 18, y1 + 68, text="常规刷新 (Codex / Anti / DS)", anchor="w", fill=self.TEXT_SUB, font=f(9))
        px = x1 + 18
        for sec, slbl in ((30, "30s"), (60, "60s"), (120, "120s"), (300, "300s")):
            px = self._pill(cv, f"set_ref_{sec}", px, y1 + 84, 72, 26, slbl, lambda v=sec: self.pet._set_cfg("refresh_seconds", v), active=(cur_ref == sec), font_tuple=f(8), radius=9) + 10

        cur_cref = int(cfg.get("claude_refresh_seconds") or 120)
        cv.create_text(x1 + 18, y1 + 132, text="Claude 刷新频率（防 429 建议 >=120s）", anchor="w", fill=self.TEXT_SUB, font=f(9))
        px = x1 + 18
        for sec, slbl in ((60, "60s"), (120, "120s"), (180, "180s"), (300, "300s"), (600, "600s")):
            px = self._pill(cv, f"set_cref_{sec}", px, y1 + 148, 60, 26, slbl, lambda v=sec: self.pet._set_cfg("claude_refresh_seconds", v), active=(cur_cref == sec), font_tuple=f(8), radius=9) + 8

        cur_csrc = str(cfg.get("claude_source") or "auto").lower()
        if cur_csrc == "web":
            cur_csrc = "auto"
        cv.create_text(x1 + 18, y1 + 194, text="Claude 读取来源", anchor="w", fill=self.TEXT_SUB, font=f(9))
        px = x1 + 18
        for ck, clbl in (("auto", "自动"), ("claude_code", "Code 凭据"), ("claude_desktop", "桌面版"), ("local_only", "仅离线")):
            px = self._pill(cv, f"set_csrc_{ck}", px, y1 + 210, 78, 26, clbl, lambda k=ck: self.pet._set_claude_source(k), active=(cur_csrc == ck), font_tuple=f(8), radius=9) + 8

        # Card 2: Bubble & Alerts
        x1, y1, x2, y2 = mx + cw + gx, top_y, mx + cw * 2 + gx, top_y + ch
        _draw_round_rect(cv, x1, y1, x2, y2, 16, fill=self.CARD_BG, outline=self.CARD_BORDER, width=1)
        cv.create_text(x1 + 18, y1 + 24, text="气泡卡片 & 提醒通知", anchor="w", fill=self.TEXT_PRIMARY, font=f(11, "bold"))
        cv.create_line(x1 + 16, y1 + 44, x2 - 16, y1 + 44, fill=self.DIVIDER, width=1)

        self._toggle_row(cv, "set_always", x1 + 18, y1 + 66, x2 - 18, "常驻显示悬浮详情卡", (cfg.get("bubble_mode") or "hover") == "always", self.pet._toggle_bubble_mode, f)

        cur_delay = float(cfg.get("bubble_hide_delay") or 1.0)
        cv.create_text(x1 + 18, y1 + 98, text="鼠标移开气泡关闭延迟", anchor="w", fill=self.TEXT_SUB, font=f(9))
        px = x1 + 18
        for dv, dlbl in ((0.5, "0.5s"), (1.0, "1s"), (2.0, "2s"), (3.0, "3s")):
            px = self._pill(cv, f"set_delay_{dv}", px, y1 + 114, 72, 26, dlbl, lambda v=dv: self.pet._set_cfg("bubble_hide_delay", v), active=(abs(cur_delay - dv) < 0.05), font_tuple=f(8), radius=9) + 10

        self._toggle_row(cv, "set_nreset", x1 + 18, y1 + 162, x2 - 18, "额度重置恢复时弹出通知", bool(cfg.get("notify_on_reset", True)), lambda: self.pet._toggle_cfg("notify_on_reset"), f)

        cur_ths = list(cfg.get("notify_low_thresholds") if cfg.get("notify_low_thresholds") is not None else [20, 5])
        cv.create_text(x1 + 18, y1 + 194, text="低额预警阈值", anchor="w", fill=self.TEXT_SUB, font=f(9))
        px = x1 + 18
        for th_id, th_lbl, th_val in (("30_10", "30% / 10%", [30, 10]), ("20_5", "20% / 5%", [20, 5]), ("15_5", "15% / 5%", [15, 5]), ("off", "关闭", [])):
            px = self._pill(cv, f"set_th_{th_id}", px, y1 + 210, 78, 26, th_lbl, lambda v=th_val: self.pet._set_cfg("notify_low_thresholds", list(v)), active=(cur_ths == th_val), font_tuple=f(8), radius=9) + 8

        # Card 3: Window & System Behavior
        x1, y1, x2, y2 = mx, top_y + ch + gy, mx + cw, top_y + ch * 2 + gy
        _draw_round_rect(cv, x1, y1, x2, y2, 16, fill=self.CARD_BG, outline=self.CARD_BORDER, width=1)
        cv.create_text(x1 + 18, y1 + 24, text="窗口大小 & 系统行为", anchor="w", fill=self.TEXT_PRIMARY, font=f(11, "bold"))
        cv.create_line(x1 + 16, y1 + 44, x2 - 16, y1 + 44, fill=self.DIVIDER, width=1)

        cur_scale = float(cfg.get("pet_scale") or 1.0)
        cv.create_text(x1 + 18, y1 + 66, text="整体缩放比例", anchor="w", fill=self.TEXT_SUB, font=f(9))
        px = x1 + 18
        scale_fn = self.pet.apply_scale if hasattr(self.pet, "apply_scale") else (lambda v: self.pet._set_cfg("pet_scale", v))
        for sc_v in (0.85, 1.0, 1.15, 1.3):
            px = self._pill(cv, f"set_sc_{sc_v}", px, y1 + 82, 72, 26, f"{sc_v:g}x", lambda v=sc_v: scale_fn(v), active=(abs(cur_scale - sc_v) < 0.03), font_tuple=f(8), radius=9) + 10

        self._toggle_row(cv, "set_fs", x1 + 18, y1 + 130, x2 - 18, "全屏 / PotPlayer 自动隐藏", bool(cfg.get("hide_on_fullscreen", True)), lambda: self.pet._toggle_cfg("hide_on_fullscreen"), f)
        self._toggle_row(cv, "set_snap", x1 + 18, y1 + 162, x2 - 18, "拖到底部自动吸附任务栏", bool(cfg.get("snap_to_taskbar", True)), lambda: self.pet._toggle_cfg("snap_to_taskbar"), f)
        sb_fn = getattr(self.pet, "_toggle_sidebar_card", lambda: self.pet._toggle_cfg("codex_sidebar_card"))
        self._toggle_row(cv, "set_sb", x1 + 18, y1 + 194, x2 - 18, "Codex 桌面端左侧栏内嵌双环", bool(cfg.get("codex_sidebar_card", True)), sb_fn, f)
        if IS_WIN:
            self._toggle_row(cv, "set_auto", x1 + 18, y1 + 226, x2 - 18, "开机自动启动", autostart_enabled(), getattr(app, "toggle_autostart", lambda: None), f)

        # Card 4: DeepSeek Budget & Model Switches
        x1, y1, x2, y2 = mx + cw + gx, top_y + ch + gy, mx + cw * 2 + gx, top_y + ch * 2 + gy
        _draw_round_rect(cv, x1, y1, x2, y2, 16, fill=self.CARD_BG, outline=self.CARD_BORDER, width=1)
        cv.create_text(x1 + 18, y1 + 24, text="DeepSeek 预算 & 模型开关", anchor="w", fill=self.TEXT_PRIMARY, font=f(11, "bold"))
        cv.create_line(x1 + 16, y1 + 44, x2 - 16, y1 + 44, fill=self.DIVIDER, width=1)

        cur_db = float(cfg.get("deepseek_daily_budget") or 2.0)
        cv.create_text(x1 + 18, y1 + 66, text="DeepSeek 日消费目标 (外环)", anchor="w", fill=self.TEXT_SUB, font=f(9))
        px = x1 + 18
        for bv in (1.0, 2.0, 5.0, 10.0):
            px = self._pill(cv, f"set_db_{bv}", px, y1 + 82, 72, 26, f"¥{bv:g}", lambda v=bv: self.pet._set_cfg("deepseek_daily_budget", v), active=(abs(cur_db - bv) < 0.05), font_tuple=f(8), radius=9) + 10

        cur_wb = float(cfg.get("deepseek_weekly_budget") or 14.0)
        cv.create_text(x1 + 18, y1 + 128, text="DeepSeek 周消费目标 (内环)", anchor="w", fill=self.TEXT_SUB, font=f(9))
        px = x1 + 18
        for wv in (7.0, 14.0, 30.0, 50.0):
            px = self._pill(cv, f"set_wb_{wv}", px, y1 + 144, 72, 26, f"¥{wv:g}", lambda v=wv: self.pet._set_cfg("deepseek_weekly_budget", v), active=(abs(cur_wb - wv) < 0.05), font_tuple=f(8), radius=9) + 10

        self._pill(cv, "set_ds_key", x1 + 18, y1 + 180, 152, 26, "🔑 设置 DeepSeek API Key", getattr(app, "ask_deepseek_key", lambda: None), font_tuple=f(8), radius=9)
        self._pill(cv, "set_ds_rst", x1 + 182, y1 + 180, 152, 26, "↺ 重置日/周消费统计", getattr(app, "reset_deepseek_stats", lambda: None), font_tuple=f(8), radius=9)

        px = x1 + 18
        for mkey, mlbl in (("codex", "Codex"), ("claude", "Claude"), ("antigravity", "Antigravity"), ("deepseek", "DeepSeek")):
            en_k = f"{mkey}_enabled"
            on = bool(cfg.get(en_k, True))
            px = self._pill(cv, f"set_en_{mkey}", px, y1 + 214, 84, 24, f"{'✓ ' if on else ''}{mlbl}", lambda k=en_k: self.pet._toggle_cfg(k), active=on, font_tuple=f(8), radius=8) + 8


ControlCenterWindow = GalleryWindow
