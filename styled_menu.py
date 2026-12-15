# -*- coding: utf-8 -*-
"""Custom BrimDeck-inspired dark-glass rounded context menu with submenus and toggle pills."""
from __future__ import annotations

from dataclasses import dataclass, field
import math
import sys
import time
import tkinter as tk
from tkinter import font as tkfont
from typing import Callable

IS_WIN = sys.platform.startswith("win")
TRANSPARENT_HEX = "#ff00fe"


def _cubic_bezier(p: float, x1: float, y1: float, x2: float, y2: float) -> float:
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


def _soft_out(p: float) -> float:
    return _cubic_bezier(p, 0.22, 0.80, 0.28, 1.0)


def _draw_round_poly(cv: tk.Canvas, x1: float, y1: float, x2: float, y2: float, r: float, steps: int = 12, **kw) -> int:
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


@dataclass
class MenuItem:
    """Declarative menu item entry for StyledContextMenu."""

    kind: str = "command"  # "command" | "radio" | "check" | "submenu" | "separator"
    label: str = ""
    icon: str = ""
    command: Callable[[], None] | None = None
    checked: bool | Callable[[], bool] = False
    swatch: str | None = None
    danger: bool = False
    children: list["MenuItem"] = field(default_factory=list)


def get_work_area_for_point(root: tk.Misc, x: int, y: int) -> tuple[int, int, int, int]:
    """Return usable screen work area (left, top, right, bottom) for monitor containing (x, y)."""
    try:
        from win_utils import work_area

        return work_area(x, y, root)
    except Exception:  # noqa: BLE001
        pass

    try:
        return 0, 0, int(root.winfo_screenwidth()), int(root.winfo_screenheight())
    except Exception:  # noqa: BLE001
        return 0, 0, 1920, 1080


def clamp_menu_position(
    x: int,
    y: int,
    w: int,
    h: int,
    work_area: tuple[int, int, int, int],
    prefer_flip: bool = True,
    anchor_rect: tuple[int, int, int, int] | None = None,
) -> tuple[int, int]:
    """Keep menu and cascading submenus inside the monitor work area with smart edge flipping."""
    left, top, right, bottom = work_area
    margin = 6

    if anchor_rect is not None:
        ax1, ay1, ax2, _ay2 = anchor_rect
        px = ax2 - 4
        if prefer_flip and (px + w > right - margin):
            flipped_x = ax1 - w + 4
            if flipped_x >= left + margin or (ax1 - left) > (right - ax2):
                px = flipped_x
        py = ay1 - 4
        if prefer_flip and (py + h > bottom - margin):
            py = bottom - margin - h
    else:
        px = int(x)
        py = int(y)
        if prefer_flip and (px + w > right - margin) and (px - w >= left + margin):
            px -= w
        if prefer_flip and (py + h > bottom - margin) and (py - h >= top + margin):
            py -= h

    max_x = max(left + margin, right - margin - w)
    max_y = max(top + margin, bottom - margin - h)
    px = max(left + margin, min(px, max_x))
    py = max(top + margin, min(py, max_y))
    return int(px), int(py)


class StyledContextMenu:
    """Frameless dark-glass rounded context menu matching AIQuadPet's BrimDeck aesthetic."""

    BG = "#141926"
    BORDER = "#3F4B6B"
    INNER_BORDER = "#1F2940"
    HEADER_TEXT = "#CBD5E1"
    TEXT = "#E2E8F0"
    TEXT_HOVER = "#F8FAFC"
    ICON_IDLE = "#94A3B8"
    ICON_HOVER = "#93C5FD"
    CHEVRON = "#64748B"
    SEP = "#242E45"
    HOVER_FILL = "#222D45"
    HOVER_BORDER = "#334466"
    DANGER_TEXT = "#FCA5A5"
    DANGER_HOVER_TEXT = "#FECACA"
    DANGER_HOVER_FILL = "#381D29"
    DANGER_HOVER_BORDER = "#7F1D1D"
    ACCENT = "#3B82F6"
    ACCENT_LIGHT = "#60A5FA"
    TOGGLE_OFF = "#2A344B"
    TOGGLE_KNOB_OFF = "#94A3B8"

    def __init__(
        self,
        root: tk.Misc,
        items: list[MenuItem],
        scale: float = 1.0,
        title: str = "",
        font_family: str | None = None,
        _parent: "StyledContextMenu | None" = None,
    ):
        self.root = root
        self.items = items
        self.s = max(0.75, min(2.0, float(scale)))
        self.title = title
        self.font_family = font_family or ("Microsoft YaHei UI" if IS_WIN else "Helvetica")
        self._parent = _parent
        self._root_menu: "StyledContextMenu" = _parent._root_menu if _parent else self

        self._win: tk.Toplevel | None = None
        self._cv: tk.Canvas | None = None
        self._child: StyledContextMenu | None = None
        self._child_owner_idx: int | None = None
        self._hover_idx: int | None = None
        self._row_boxes: list[tuple[int, float, float, float, float]] = []
        self._w_px = 220
        self._h_px = 120
        self._pad_x = 6.0 * self.s
        self._pad_y = 7.0 * self.s
        self._header_h = (30.0 * self.s) if self.title else 0.0
        self._row_h = (24.5 if len(self.items) > 15 else (28.0 if len(self.items) > 8 else 32.0)) * self.s
        self._sep_h = 10.0 * self.s

        self._sub_timer: str | None = None
        self._fade_timer: str | None = None
        self._watch_timer: str | None = None
        self._focus_timer: str | None = None
        self._opened_at = 0.0
        self._closed = False
        self._mouse_down_prev = False

    @property
    def is_open(self) -> bool:
        if self._closed or self._win is None:
            return False
        try:
            return bool(self._win.winfo_exists())
        except tk.TclError:
            return False

    def _collect_open_menus(self) -> list["StyledContextMenu"]:
        out: list[StyledContextMenu] = []
        cur: StyledContextMenu | None = self._root_menu
        while cur is not None and cur.is_open:
            out.append(cur)
            cur = cur._child
        return out

    def _compute_geometry(self) -> tuple[int, int, list[tuple[int, float, float, float, float]]]:
        s = self.s
        f_sz = max(7, int(9.5 * s))
        measurer = tkfont.Font(root=self.root, family=self.font_family, size=f_sz)
        max_tw = 0
        if self.title:
            max_tw = max(max_tw, measurer.measure(self.title) + int(28 * s))
        for it in self.items:
            if it.kind != "separator" and it.label:
                max_tw = max(max_tw, measurer.measure(it.label))

        left_pad = 38.0 * s
        right_pad = 46.0 * s
        min_w = 208.0 * s
        max_w = 328.0 * s
        w_px = int(round(max(min_w, min(max_w, left_pad + max_tw + right_pad))))

        y = self._pad_y + self._header_h
        boxes: list[tuple[int, float, float, float, float]] = []
        for idx, it in enumerate(self.items):
            rh = self._sep_h if it.kind == "separator" else self._row_h
            boxes.append((idx, self._pad_x, y, float(w_px) - self._pad_x, y + rh))
            y += rh
        h_px = int(round(y + self._pad_y))
        return w_px, h_px, boxes

    def _eval_checked(self, it: MenuItem) -> bool:
        val = it.checked() if callable(it.checked) else it.checked
        return bool(val)

    def _redraw(self):
        if not self.is_open or self._cv is None:
            return
        cv, s = self._cv, self.s
        cv.delete("all")
        w, h = float(self._w_px), float(self._h_px)

        # Outer card shell matching hover bubble
        bw = max(1, round(1.5 * s))
        _draw_round_poly(cv, 1.0, 1.0, w - 1.0, h - 1.0, 16.0 * s, fill=self.BG, outline=self.BORDER, width=bw)
        _draw_round_poly(cv, 2.5, 2.5, w - 2.5, h - 2.5, 14.5 * s, fill="", outline=self.INNER_BORDER, width=1)

        f_hdr = (self.font_family, max(7, int(9 * s)), "bold")
        f_lbl = (self.font_family, max(7, int(9.5 * s)))
        f_ico = (self.font_family, max(7, int(9.5 * s)))
        f_chv = (self.font_family, max(8, int(11 * s)), "bold")

        if self.title:
            hy = self._pad_y + self._header_h * 0.45
            dx = 18.0 * s
            dot_r = 2.6 * s
            for col in ("#E2E8F0", "#F97316", "#818CF8", "#3B82F6"):
                cv.create_oval(dx - dot_r, hy - dot_r, dx + dot_r, hy + dot_r, fill=col, outline="")
                dx += 7.5 * s
            cv.create_text(dx + 4.0 * s, hy, text=self.title, anchor="w", fill=self.HEADER_TEXT, font=f_hdr)
            sep_y = self._pad_y + self._header_h - 4.0 * s
            cv.create_line(12.0 * s, sep_y, w - 12.0 * s, sep_y, fill=self.SEP, width=max(1, round(1.0 * s)))

        for idx, rx1, ry1, rx2, ry2 in self._row_boxes:
            it = self.items[idx]
            if it.kind == "separator":
                sy = (ry1 + ry2) * 0.5
                cv.create_line(14.0 * s, sy, w - 14.0 * s, sy, fill=self.SEP, width=max(1, round(1.0 * s)))
                continue

            is_active = (self._hover_idx == idx) or (self._child is not None and self._child.is_open and self._child_owner_idx == idx)
            if is_active:
                hf = self.DANGER_HOVER_FILL if it.danger else self.HOVER_FILL
                hb = self.DANGER_HOVER_BORDER if it.danger else self.HOVER_BORDER
                _draw_round_poly(cv, rx1, ry1 + 1.0, rx2, ry2 - 1.0, 9.0 * s, fill=hf, outline=hb, width=1)

            cy = (ry1 + ry2) * 0.5
            lx_slot = rx1 + 16.0 * s
            is_checked = self._eval_checked(it) if it.kind in ("radio", "check") else False

            if it.swatch:
                sr = 4.5 * s
                if is_checked:
                    cv.create_oval(lx_slot - sr - 2.0 * s, cy - sr - 2.0 * s, lx_slot + sr + 2.0 * s, cy + sr + 2.0 * s, fill="", outline=self.ACCENT_LIGHT, width=max(1, round(1.5 * s)))
                cv.create_oval(lx_slot - sr, cy - sr, lx_slot + sr, cy + sr, fill=it.swatch, outline="#475569", width=1)
            elif it.kind == "radio":
                rr = 5.2 * s
                ring_col = self.ACCENT_LIGHT if is_checked else "#475569"
                cv.create_oval(lx_slot - rr, cy - rr, lx_slot + rr, cy + rr, fill="", outline=ring_col, width=max(1, round(1.4 * s)))
                if is_checked:
                    ir = 2.6 * s
                    cv.create_oval(lx_slot - ir, cy - ir, lx_slot + ir, cy + ir, fill=self.ACCENT_LIGHT, outline="")
            elif it.icon:
                ic = (self.DANGER_HOVER_TEXT if is_active else self.DANGER_TEXT) if it.danger else (self.ICON_HOVER if is_active else self.ICON_IDLE)
                cv.create_text(lx_slot, cy, text=it.icon, anchor="c", fill=ic, font=f_ico)

            txt_x = rx1 + 31.0 * s
            tc = (self.DANGER_HOVER_TEXT if is_active else self.DANGER_TEXT) if it.danger else (self.TEXT_HOVER if is_active else self.TEXT)
            cv.create_text(txt_x, cy, text=it.label, anchor="w", fill=tc, font=f_lbl)

            right_x = rx2 - 10.0 * s
            if it.kind == "check":
                tw, th = 26.0 * s, 14.0 * s
                tx1, ty1 = right_x - tw, cy - th * 0.5
                tx2, ty2 = right_x, cy + th * 0.5
                trk_col = self.ACCENT if is_checked else self.TOGGLE_OFF
                _draw_round_poly(cv, tx1, ty1, tx2, ty2, th * 0.48, fill=trk_col, outline="#3B496B" if not is_checked else self.ACCENT, width=1)
                kr = 4.6 * s
                kx = (tx2 - 7.0 * s) if is_checked else (tx1 + 7.0 * s)
                kcol = "#FFFFFF" if is_checked else self.TOGGLE_KNOB_OFF
                cv.create_oval(kx - kr, cy - kr, kx + kr, cy + kr, fill=kcol, outline="")
            elif it.kind == "submenu":
                cc = self.ICON_HOVER if is_active else self.CHEVRON
                cv.create_text(right_x - 3.0 * s, cy - 0.5 * s, text="›", anchor="e", fill=cc, font=f_chv)

    def _hit_row(self, x: float, y: float) -> int | None:
        for idx, rx1, ry1, rx2, ry2 in self._row_boxes:
            if rx1 <= x <= rx2 and ry1 <= y <= ry2:
                return None if self.items[idx].kind == "separator" else idx
        return None

    def _cancel_sub_timer(self):
        if self._sub_timer is not None and self._win is not None:
            try:
                self._win.after_cancel(self._sub_timer)
            except tk.TclError:
                pass
            self._sub_timer = None

    def _close_child(self):
        if self._child is not None:
            self._child._destroy_self_and_children()
            self._child = None
            self._child_owner_idx = None

    def _on_motion(self, e):
        idx = self._hit_row(e.x, e.y)
        if idx == self._hover_idx:
            return
        self._hover_idx = idx
        self._redraw()
        self._cancel_sub_timer()

        if idx is not None and self.items[idx].kind == "submenu":
            if self._child is not None and self._child.is_open and self._child_owner_idx == idx:
                return
            self._sub_timer = self._win.after(75, lambda i=idx: self._open_submenu(i))
        else:
            if self._child is not None and self._child.is_open:
                self._sub_timer = self._win.after(95, self._sync_close_child_if_unhovered)

    def _on_leave(self, _e):
        self._cancel_sub_timer()
        if self._child is not None and self._child.is_open and self._child_owner_idx is not None:
            if self._hover_idx != self._child_owner_idx:
                self._hover_idx = self._child_owner_idx
                self._redraw()
        elif self._hover_idx is not None:
            self._hover_idx = None
            self._redraw()

    def _sync_close_child_if_unhovered(self):
        self._sub_timer = None
        if not self.is_open:
            return
        if self._child is not None and self._child.is_open and self._child._pointer_inside_tree():
            return
        if self._hover_idx is None or self.items[self._hover_idx].kind != "submenu":
            self._close_child()
            self._redraw()

    def _pointer_inside_tree(self) -> bool:
        try:
            px, py = self.root.winfo_pointerxy()
        except tk.TclError:
            return False
        cur: StyledContextMenu | None = self
        while cur is not None and cur.is_open and cur._win is not None:
            try:
                wx = cur._win.winfo_rootx()
                wy = cur._win.winfo_rooty()
                ww = cur._win.winfo_width()
                wh = cur._win.winfo_height()
                if wx <= px <= wx + ww and wy <= py <= wy + wh:
                    return True
            except tk.TclError:
                pass
            cur = cur._child
        return False

    def _open_submenu(self, idx: int):
        self._sub_timer = None
        if not self.is_open or self._win is None or idx >= len(self.items):
            return
        it = self.items[idx]
        if it.kind != "submenu":
            return
        if self._child is not None and self._child.is_open and self._child_owner_idx == idx:
            return
        self._close_child()

        row_box = next((b for b in self._row_boxes if b[0] == idx), None)
        if not row_box:
            return
        _, rx1, ry1, rx2, ry2 = row_box
        wx, wy = self._win.winfo_rootx(), self._win.winfo_rooty()
        anchor_rect = (int(wx + rx1), int(wy + ry1), int(wx + rx2), int(wy + ry2))

        child = StyledContextMenu(
            self.root,
            it.children,
            scale=self.s,
            title="",
            font_family=self.font_family,
            _parent=self,
        )
        self._child = child
        self._child_owner_idx = idx
        child._popup_at(anchor_rect[2], anchor_rect[1], anchor_rect=anchor_rect)
        self._redraw()

    def _on_click(self, e):
        idx = self._hit_row(e.x, e.y)
        if idx is None:
            return
        it = self.items[idx]
        if it.kind == "submenu":
            self._cancel_sub_timer()
            self._open_submenu(idx)
            return
        if it.kind == "check":
            if it.command:
                it.command()
            self._redraw()
            return
        cmd = it.command
        self._root_menu.close()
        if cmd:
            self.root.after(1, cmd)

    def _on_focus_out(self, _e):
        if self._focus_timer is not None and self._win is not None:
            try:
                self._win.after_cancel(self._focus_timer)
            except tk.TclError:
                pass
        if self._win is not None:
            self._focus_timer = self._win.after(60, self._root_menu._check_focus_tree)

    def _check_focus_tree(self):
        self._focus_timer = None
        if not self.is_open:
            return
        if (time.monotonic() - self._opened_at) < 0.08:
            return
        try:
            fw = self.root.focus_get()
        except tk.TclError:
            fw = None
        open_wins = {m._win for m in self._collect_open_menus() if m._win is not None}
        if fw is None:
            self.close()
            return
        top = fw.winfo_toplevel()
        if top not in open_wins:
            self.close()

    def _start_click_outside_watcher(self):
        if not IS_WIN or not self.is_open or self._win is None:
            return
        try:
            import ctypes
            u = ctypes.windll.user32
            l_down = bool(u.GetAsyncKeyState(0x01) & 0x8000)
            r_down = bool(u.GetAsyncKeyState(0x02) & 0x8000)
            down_now = l_down or r_down
            if (time.monotonic() - self._opened_at) >= 0.08 and down_now and not self._mouse_down_prev:
                if not self._pointer_inside_tree():
                    self.close()
                    return
            self._mouse_down_prev = down_now
        except Exception:  # noqa: BLE001
            pass
        if self.is_open and self._win is not None:
            self._watch_timer = self._win.after(40, self._start_click_outside_watcher)

    def _animate_fade(self, t0: float):
        if not self.is_open or self._win is None:
            return
        dur = 0.14
        p = min(1.0, max(0.0, (time.monotonic() - t0) / dur))
        alpha = 0.08 + 0.90 * _soft_out(p)
        try:
            self._win.wm_attributes("-alpha", alpha)
        except tk.TclError:
            return
        if p < 1.0:
            self._fade_timer = self._win.after(8, lambda: self._animate_fade(t0))
        else:
            self._fade_timer = None

    def popup(self, x_root: int, y_root: int):
        """Show the styled context menu anchored cleanly inside the active monitor work area."""
        self._popup_at(x_root, y_root, anchor_rect=None)

    def _popup_at(self, x_root: int, y_root: int, anchor_rect: tuple[int, int, int, int] | None):
        self._w_px, self._h_px, self._row_boxes = self._compute_geometry()
        wa = get_work_area_for_point(self.root, x_root, y_root)
        px, py = clamp_menu_position(x_root, y_root, self._w_px, self._h_px, wa, prefer_flip=True, anchor_rect=anchor_rect)

        win = tk.Toplevel(self.root)
        self._win = win
        self._closed = False
        self._opened_at = time.monotonic()

        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg=TRANSPARENT_HEX)
        if IS_WIN:
            try:
                win.attributes("-transparentcolor", TRANSPARENT_HEX)
            except tk.TclError:
                pass
        try:
            win.wm_attributes("-alpha", 0.08)
        except tk.TclError:
            pass

        cv = tk.Canvas(win, width=self._w_px, height=self._h_px, bg=TRANSPARENT_HEX, highlightthickness=0, bd=0)
        cv.pack(fill="both", expand=True)
        self._cv = cv

        cv.bind("<Motion>", self._on_motion)
        cv.bind("<Leave>", self._on_leave)
        cv.bind("<ButtonRelease-1>", self._on_click)
        win.bind("<Escape>", lambda _e: self._root_menu.close())
        win.bind("<FocusOut>", self._on_focus_out)

        win.geometry(f"{self._w_px}x{self._h_px}+{px}+{py}")
        self._redraw()
        win.update_idletasks()
        try:
            win.focus_force()
        except tk.TclError:
            pass

        self._animate_fade(time.monotonic())
        if self._parent is None:
            self._start_click_outside_watcher()

    def _destroy_self_and_children(self):
        self._closed = True
        self._close_child()
        for tattr in ("_sub_timer", "_fade_timer", "_watch_timer", "_focus_timer"):
            tid = getattr(self, tattr, None)
            if tid is not None and self._win is not None:
                try:
                    self._win.after_cancel(tid)
                except tk.TclError:
                    pass
                setattr(self, tattr, None)
        if self._win is not None:
            try:
                self._win.destroy()
            except tk.TclError:
                pass
            self._win = None
        self._cv = None

    def close(self):
        """Close the entire open menu tree cleanly."""
        self._root_menu._destroy_self_and_children()
