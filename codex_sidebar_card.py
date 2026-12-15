# -*- coding: utf-8 -*-
"""Exact port of Codex Maid Widget's native Codex sidebar usage card (34x133 DIPs).

Visual spec & placement ported verbatim from Codex Maid Widget (MIT License):
- 34x133 logical pixels, transparent per-pixel RGBA (UpdateLayeredWindow), click-through, non-focusable.
- Two stacked 27x27 SVG-style rings (top = 5h, bottom = 周), labels '5h' & '周', bold 11px %.
- Colors: >50% #48b78b, 20%~50% #e6b642, <=20% #e46c64.
- Bound to Codex via OS owner (GWLP_HWNDPARENT) + SetWinEventHook (matches BindLayer for DirectComposition hosts).
"""
from __future__ import annotations

import logging
import math
import os
import sys
import time
import tkinter as tk
from typing import TYPE_CHECKING

from PIL import Image, ImageChops, ImageDraw, ImageFont

from providers import ServiceQuota
from renderer import TRANSPARENT_RGB

if TYPE_CHECKING:
    from ai_quad_pet import App

IS_WIN = sys.platform.startswith("win")
log = logging.getLogger("ai_quad_pet")

CARD_W_DIP = 34
CARD_H_DIP = 133
SIDEBAR_MATTE = (24, 24, 24)
TRACK_RGB = (48, 58, 55)       # #303a37
VALUE_RGB = (237, 240, 237)    # #edf0ed
LABEL_RGB = (154, 166, 159)    # #9aa69f
_WIN_CLASS_NAME = "AIQuadCodexSidebarCard"

_font_cache: dict[tuple[str, int], ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}


def _load_ui_font(size: int, bold: bool = False):
    key = ("b" if bold else "r", size)
    if key in _font_cache:
        return _font_cache[key]
    names = ("msyhbd.ttc", "segoeuib.ttf", "arialbd.ttf") if bold else ("msyh.ttc", "segoeui.ttf", "arial.ttf")
    for name in names:
        try:
            f = ImageFont.truetype(name, size)
            _font_cache[key] = f
            return f
        except OSError:
            continue
    f = ImageFont.load_default()
    _font_cache[key] = f
    return f


def sidebar_ring_color(pct: float | None) -> tuple[int, int, int]:
    """Exact threshold colors from Codex Maid Widget `usage-card.cjs`."""
    if pct is None:
        return (72, 183, 139)  # #48b78b
    if pct <= 20.0:
        return (228, 108, 100)  # #e46c64
    if pct <= 50.0:
        return (230, 182, 66)   # #e6b642
    return (72, 183, 139)       # #48b78b


def compute_sidebar_rect(client_w_phys: int, client_h_phys: int, dpi: int = 96) -> tuple[int, int, int, int] | None:
    """Exact placement matching `usage-card.cjs` (`b.x+7, b.y+b.height-253` + 2px inset -> x=9, y=H-255)."""
    scale = max(0.5, dpi / 96.0)
    if (client_w_phys / scale) < 340.0 or (client_h_phys / scale) < 240.0:
        return None
    w = max(1, round(CARD_W_DIP * scale))
    h = max(1, round(CARD_H_DIP * scale))
    if client_w_phys < w or client_h_phys < h:
        return None
    rel_x = max(0, min(client_w_phys - w, round(9.0 * scale)))
    rel_y = max(0, min(client_h_phys - h, client_h_phys - round(255.0 * scale)))
    return rel_x, rel_y, w, h


def _draw_arc_round(draw: ImageDraw.ImageDraw, cx: float, cy: float, r: float, pct: float, color: tuple, width: float) -> None:
    if pct <= 0.2:
        return
    sweep = 360.0 * (min(100.0, max(0.0, pct)) / 100.0)
    sw = max(1, round(width))
    r_outer = r + sw * 0.5
    box = (cx - r_outer, cy - r_outer, cx + r_outer, cy + r_outer)
    draw.arc(box, start=-90.0, end=-90.0 + sweep, fill=color, width=sw)
    cap_r = max(0.8, sw * 0.46)
    for deg in (-90.0, -90.0 + sweep):
        rad = math.radians(deg)
        px = cx + math.cos(rad) * r
        py = cy + math.sin(rad) * r
        draw.ellipse((px - cap_r, py - cap_r, px + cap_r, py + cap_r), fill=color)


def render_codex_sidebar_card(
    five_pct: float | None,
    week_pct: float | None,
    stale: bool = False,
    dpi_scale: float = 1.0,
    key_for_tk: bool = True,
) -> Image.Image:
    """Render the exact 34x133 DIP Codex sidebar card (2x supersampled)."""
    w_px = max(1, round(CARD_W_DIP * dpi_scale))
    h_px = max(1, round(CARD_H_DIP * dpi_scale))
    ss = 2
    hi = Image.new("RGBA", (w_px * ss, h_px * ss), (0, 0, 0, 0))
    d = ImageDraw.Draw(hi)

    u = dpi_scale * ss
    items = [
        ("5h", five_pct, 7.0 * u),
        ("\u5468", week_pct, (7.0 + 53.0 + 7.0) * u),
    ]
    alpha_mul = 0.55 if stale else 1.0

    for label, pct, top_y in items:
        cx = (CARD_W_DIP * 0.5) * u
        ring_sz = 27.0 * u
        ring_cy = top_y + ring_sz * 0.5
        r = (16.0 / 40.0) * ring_sz
        track_w = (4.4 / 40.0) * ring_sz
        fill_w = (4.8 / 40.0) * ring_sz

        tr_col = TRACK_RGB + (round(255 * alpha_mul),)
        tr_sw = max(1, round(track_w))
        tr_outer = r + tr_sw * 0.5
        d.ellipse((cx - tr_outer, ring_cy - tr_outer, cx + tr_outer, ring_cy + tr_outer), outline=tr_col, width=tr_sw)

        if pct is not None:
            fill_col = sidebar_ring_color(pct) + (round(255 * alpha_mul),)
            _draw_arc_round(d, cx, ring_cy, r, pct, fill_col, fill_w)

        val_text = "--" if pct is None else f"{round(pct)}%"
        val_y = top_y + ring_sz + 2.0 * u + 7.0 * u
        val_col = VALUE_RGB + (round(255 * alpha_mul),)
        d.text((cx, val_y), val_text, font=_load_ui_font(max(8, round(10.5 * u)), bold=True), fill=val_col, anchor="mm")

        lbl_y = top_y + ring_sz + 2.0 * u + 14.5 * u + 4.5 * u
        lbl_col = LABEL_RGB + (round(255 * alpha_mul),)
        d.text((cx, lbl_y), label, font=_load_ui_font(max(7, round(7.5 * u)), bold=False), fill=lbl_col, anchor="mm")

    out_rgba = hi.resize((w_px, h_px), Image.LANCZOS)
    if not key_for_tk:
        return out_rgba

    alpha = out_rgba.getchannel("A")
    base = Image.new("RGB", out_rgba.size, SIDEBAR_MATTE)
    base.paste(out_rgba.convert("RGB"), mask=alpha)
    keyed = Image.new("RGB", out_rgba.size, TRANSPARENT_RGB)
    mask = alpha.point(lambda a: 255 if a >= 80 else 0)
    keyed.paste(base, mask=mask)
    return keyed


class CodexSidebarCardController:
    """Native OS-owned layered Codex sidebar usage card rendered with Win32 UpdateLayeredWindow (AC_SRC_ALPHA)."""

    PID_CACHE_TTL = 30.0
    IDLE_INTERVAL_MS = 1500

    def __init__(self, app: "App", root: tk.Tk, interval_ms: int = 250):
        self.app = app
        self.root = root
        self.interval_ms = interval_ms
        self.closed = False
        self._child_hwnd = 0
        self._host_hwnd = 0
        self._host_pid = 0
        self._orig_style = None
        self._render_key = None
        self._layout_key = None
        self._last_rgba: Image.Image | None = None
        self._timer_id = None
        self._last_state = ""
        self._wndproc_ref = None
        self._winevent_cb_ref = None
        self._hooks: list[int] = []
        # pid -> lowercase exe path, kept across ticks (cleared every PID_CACHE_TTL s to survive pid reuse)
        self._pid_exe_cache: dict[int, str] = {}
        self._pid_cache_at = 0.0

        if IS_WIN:
            self._init_win32()
            self._timer_id = self.root.after(600, self._tick)

    def _init_win32(self):
        import ctypes
        from ctypes import wintypes

        u = ctypes.WinDLL("user32", use_last_error=True)
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        gdi = ctypes.WinDLL("gdi32", use_last_error=True)
        dwm = ctypes.WinDLL("dwmapi", use_last_error=True)

        u.GetForegroundWindow.restype = wintypes.HWND
        u.GetAncestor.restype = wintypes.HWND
        u.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        u.GetParent.restype = wintypes.HWND
        u.GetParent.argtypes = [wintypes.HWND]
        u.SetParent.restype = wintypes.HWND
        u.SetParent.argtypes = [wintypes.HWND, wintypes.HWND]
        u.GetWindow.restype = wintypes.HWND
        u.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
        u.GetDpiForWindow.restype = wintypes.UINT
        u.GetDpiForWindow.argtypes = [wintypes.HWND]
        u.GetWindowDpiAwarenessContext.restype = wintypes.HANDLE
        u.GetWindowDpiAwarenessContext.argtypes = [wintypes.HWND]
        u.AreDpiAwarenessContextsEqual.restype = wintypes.BOOL
        u.AreDpiAwarenessContextsEqual.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        u.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        u.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
        u.GetWindowRect.restype = wintypes.BOOL
        u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        u.SetWinEventHook.restype = wintypes.HANDLE
        u.SetWinEventHook.argtypes = [
            wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE, ctypes.c_void_p,
            wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
        ]
        u.UnhookWinEvent.restype = wintypes.BOOL
        u.UnhookWinEvent.argtypes = [wintypes.HANDLE]
        u.EnumWindows.restype = wintypes.BOOL
        u.EnumWindows.argtypes = [ctypes.c_void_p, wintypes.LPARAM]
        u.GetClassNameW.restype = ctypes.c_int
        u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u.GetDC.restype = wintypes.HDC
        u.GetDC.argtypes = [wintypes.HWND]
        u.ReleaseDC.restype = ctypes.c_int
        u.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
        u.IsWindow.argtypes = [wintypes.HWND]
        u.IsWindowVisible.argtypes = [wintypes.HWND]
        u.IsWindowEnabled.argtypes = [wintypes.HWND]
        u.IsIconic.argtypes = [wintypes.HWND]
        u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        u.SetWindowPos.argtypes = [
            wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT
        ]
        u.RegisterClassExW.restype = wintypes.ATOM
        u.RegisterClassExW.argtypes = [ctypes.c_void_p]
        u.CreateWindowExW.restype = wintypes.HWND
        u.CreateWindowExW.argtypes = [
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
        ]
        u.DestroyWindow.argtypes = [wintypes.HWND]
        u.DefWindowProcW.restype = ctypes.c_ssize_t
        u.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.GetThreadDesktop.restype = wintypes.HANDLE
        u.GetThreadDesktop.argtypes = [wintypes.DWORD]
        u.GetUserObjectInformationW.restype = wintypes.BOOL
        u.GetUserObjectInformationW.argtypes = [
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)
        ]

        ptr_t = ctypes.c_ssize_t
        if hasattr(u, "GetWindowLongPtrW"):
            u.GetWindowLongPtrW.restype = ptr_t
            u.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
            u.SetWindowLongPtrW.restype = ptr_t
            u.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ptr_t]
            self._get_long = u.GetWindowLongPtrW
            self._set_long = u.SetWindowLongPtrW
        else:
            u.GetWindowLongW.restype = ctypes.c_long
            u.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
            u.SetWindowLongW.restype = ctypes.c_long
            u.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
            self._get_long = u.GetWindowLongW
            self._set_long = u.SetWindowLongW

        k.GetCurrentThreadId.restype = wintypes.DWORD
        k.GetCurrentThreadId.argtypes = []
        k.GetModuleHandleW.restype = wintypes.HINSTANCE
        k.OpenProcess.restype = wintypes.HANDLE
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)
        ]
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        gdi.CreateCompatibleDC.restype = wintypes.HDC
        gdi.CreateCompatibleDC.argtypes = [wintypes.HDC]
        gdi.CreateDIBSection.restype = wintypes.HBITMAP
        gdi.CreateDIBSection.argtypes = [
            wintypes.HDC, ctypes.c_void_p, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p),
            wintypes.HANDLE, wintypes.DWORD,
        ]
        gdi.SelectObject.restype = wintypes.HGDIOBJ
        gdi.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
        gdi.DeleteObject.restype = wintypes.BOOL
        gdi.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        gdi.DeleteDC.restype = wintypes.BOOL
        gdi.DeleteDC.argtypes = [wintypes.HDC]
        dwm.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]

        WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

        class WNDCLASSEXW(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.UINT), ("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE),
                ("hIcon", wintypes.HANDLE), ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HANDLE),
                ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR), ("hIconSm", wintypes.HANDLE),
            ]

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [
                ("biSize", wintypes.DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", ctypes.c_long), ("biYPelsPerMeter", ctypes.c_long),
                ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD),
            ]

        class BLENDFUNCTION(ctypes.Structure):
            _fields_ = [
                ("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte),
            ]

        u.UpdateLayeredWindow.restype = wintypes.BOOL
        u.UpdateLayeredWindow.argtypes = [
            wintypes.HWND, wintypes.HDC, ctypes.POINTER(wintypes.POINT), ctypes.POINTER(wintypes.SIZE),
            wintypes.HDC, ctypes.POINTER(wintypes.POINT), wintypes.COLORREF, ctypes.POINTER(BLENDFUNCTION), wintypes.DWORD,
        ]

        def _wndproc(hwnd, msg, wparam, lparam):
            if msg == 0x0084:  # WM_NCHITTEST -> HTTRANSPARENT (-1)
                return -1
            return u.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._wndproc_ref = WNDPROC(_wndproc)
        self._hinst = k.GetModuleHandleW(None)
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = self._hinst
        wc.lpszClassName = _WIN_CLASS_NAME
        u.RegisterClassExW(ctypes.byref(wc))

        self._ct = ctypes
        self._wt = wintypes
        self._u = u
        self._k = k
        self._gdi = gdi
        self._dwm = dwm
        self._BITMAPINFOHEADER = BITMAPINFOHEADER
        self._BLENDFUNCTION = BLENDFUNCTION
        self._WINEVENTPROC = ctypes.WINFUNCTYPE(
            None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND,
            wintypes.LONG, wintypes.LONG, wintypes.DWORD, wintypes.DWORD,
        )

    def _pid_exe_lower(self, pid: int, cache: dict[int, str]) -> str:
        if pid in cache:
            return cache[pid]
        h = self._k.OpenProcess(0x1000, False, pid)
        path = ""
        if h:
            try:
                buf = self._ct.create_unicode_buffer(1024)
                sz = self._wt.DWORD(1024)
                if self._k.QueryFullProcessImageNameW(h, 0, buf, self._ct.byref(sz)):
                    path = buf.value.lower()
            finally:
                self._k.CloseHandle(h)
        cache[pid] = path
        return path

    @staticmethod
    def _is_codex_desktop_exe(exe_path: str) -> bool:
        if not exe_path:
            return False
        low = exe_path.lower()
        base = low.rsplit("\\", 1)[-1]
        if "openai.codex" in low and base in ("chatgpt.exe", "codex.exe", "chatgpt-desktop.exe"):
            return True
        return base in ("chatgpt.exe", "codex.exe", "chatgpt-desktop.exe") and "\\programs\\codex" in low

    def _is_main_window(self, hwnd: int) -> bool:
        u = self._u
        if not hwnd or not u.IsWindow(hwnd) or not u.IsWindowVisible(hwnd) or u.IsIconic(hwnd) or not u.IsWindowEnabled(hwnd):
            return False
        if u.GetAncestor(hwnd, 2) != hwnd:
            return False
        if (self._get_long(hwnd, -16) & 0x40000000) != 0:  # WS_CHILD
            return False
        if u.GetWindow(hwnd, 4):  # GW_OWNER
            return False
        if (self._get_long(hwnd, -20) & 0x80) != 0:  # WS_EX_TOOLWINDOW
            return False
        buf = self._ct.create_unicode_buffer(128)
        u.GetClassNameW(hwnd, buf, 128)
        if buf.value == "#32770":
            return False
        cloaked = self._ct.c_int(0)
        if self._dwm.DwmGetWindowAttribute(hwnd, 14, self._ct.byref(cloaked), 4) != 0 or cloaked.value != 0:
            return False
        return True

    def _belongs_to_window(self, hwnd: int, host: int) -> bool:
        if not hwnd or not host:
            return False
        if hwnd == host:
            return True
        u = self._u
        seen = set()
        queue = [hwnd]
        for _ in range(16):
            if not queue:
                break
            cur = queue.pop(0)
            if not cur or cur in seen:
                continue
            seen.add(cur)
            if cur == host:
                return True
            for nxt in (u.GetParent(cur), u.GetWindow(cur, 4), u.GetAncestor(cur, 2), u.GetAncestor(cur, 3)):
                if nxt and nxt not in seen:
                    queue.append(nxt)
        return False

    def _desktop_name(self) -> str:
        buf = self._ct.create_unicode_buffer(256)
        need = self._wt.DWORD()
        hdesk = self._u.GetThreadDesktop(self._k.GetCurrentThreadId())
        if hdesk and self._u.GetUserObjectInformationW(hdesk, 2, buf, 512, self._ct.byref(need)):
            return buf.value
        return "unknown"

    def _host_screen_rect(self, host: int) -> tuple[int, int, int, int, int] | None:
        u = self._u
        cr = self._wt.RECT()
        if not u.GetClientRect(host, self._ct.byref(cr)):
            return None
        origin = self._wt.POINT(0, 0)
        if not u.ClientToScreen(host, self._ct.byref(origin)):
            return None
        dpi = int(u.GetDpiForWindow(host) or 96)
        rect = compute_sidebar_rect(cr.right - cr.left, cr.bottom - cr.top, dpi)
        if not rect:
            return None
        rel_x, rel_y, w_px, h_px = rect
        return int(origin.x) + rel_x, int(origin.y) + rel_y, w_px, h_px, dpi

    def _find_codex_host(self, diag: bool = False) -> tuple[int, tuple[int, int, int, int, int]] | None:
        u = self._u
        me_pid = os.getpid()
        now_m = time.monotonic()
        if now_m - self._pid_cache_at > self.PID_CACHE_TTL:
            self._pid_exe_cache.clear()
            self._pid_cache_at = now_m
        pid_cache = self._pid_exe_cache
        candidates: list[int] = []
        skipped_diag: list[tuple] = []
        total_w = 0

        WNDENUMPROC = self._ct.WINFUNCTYPE(self._wt.BOOL, self._wt.HWND, self._wt.LPARAM)

        def cb(hwnd, _lp):
            nonlocal total_w
            total_w += 1
            pid = self._wt.DWORD()
            u.GetWindowThreadProcessId(hwnd, self._ct.byref(pid))
            if pid.value == me_pid or not pid.value:
                return True
            exe = self._pid_exe_lower(pid.value, pid_cache)
            if self._is_codex_desktop_exe(exe):
                if self._is_main_window(hwnd):
                    candidates.append(int(hwnd))
                elif diag and len(skipped_diag) < 8:
                    cbuf = self._ct.create_unicode_buffer(64)
                    u.GetClassNameW(hwnd, cbuf, 64)
                    cl = self._ct.c_int(-1)
                    self._dwm.DwmGetWindowAttribute(hwnd, 14, self._ct.byref(cl), 4)
                    cr = self._wt.RECT()
                    u.GetClientRect(hwnd, self._ct.byref(cr))
                    skipped_diag.append((
                        pid.value, int(hwnd), cbuf.value,
                        bool(u.IsWindowVisible(hwnd)), bool(u.IsIconic(hwnd)), bool(u.IsWindowEnabled(hwnd)),
                        int(u.GetWindow(hwnd, 4) or 0), hex(self._get_long(hwnd, -20) & 0xFFFFFFFF),
                        cl.value, (cr.right - cr.left, cr.bottom - cr.top),
                    ))
            elif diag and ("chatgpt" in exe or "codex" in exe) and len(skipped_diag) < 8:
                skipped_diag.append((pid.value, int(hwnd), exe.rsplit("\\", 1)[-1], "exe-mismatch"))
            return True

        u.EnumWindows(WNDENUMPROC(cb), 0)
        if not candidates:
            if diag:
                log.info(
                    "codex sidebar card: waiting for Codex main window (desktop=%s total_top_windows=%d skipped=%s)",
                    self._desktop_name(), total_w, skipped_diag,
                )
            return None

        fg = int(u.GetForegroundWindow() or 0)
        host = next((h for h in candidates if self._belongs_to_window(fg, h)), candidates[0])

        srect = self._host_screen_rect(host)
        if not srect:
            if diag:
                cr = self._wt.RECT()
                u.GetClientRect(host, self._ct.byref(cr))
                dpi = int(u.GetDpiForWindow(host) or 96)
                log.info(
                    "codex sidebar card: Codex host=%s too small rect=(%d,%d) dpi=%d",
                    host, cr.right - cr.left, cr.bottom - cr.top, dpi,
                )
            return None
        return host, srect

    def _top_level_above(self, widget: int, host: int) -> bool:
        if not widget or not host or widget == host:
            return False
        u = self._u
        if u.GetAncestor(widget, 2) != widget or u.GetAncestor(host, 2) != host:
            return False
        seen: set[int] = set()
        cur = int(u.GetWindow(host, 3) or 0)  # GW_HWNDPREV
        for _ in range(4096):
            if not cur or cur in seen:
                return False
            seen.add(cur)
            if cur == widget:
                return True
            cur = int(u.GetWindow(cur, 3) or 0)
        return False

    def _bind_owner(self, host_hwnd: int) -> bool:
        if not self._child_hwnd or not host_hwnd:
            return False
        self._set_long(self._child_hwnd, -8, host_hwnd)  # GWLP_HWNDPARENT
        self._u.SetWindowPos(
            self._child_hwnd, 0, 0, 0, 0, 0,
            0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0200,  # NOSIZE|NOMOVE|NOZORDER|NOACTIVATE|NOOWNERZORDER
        )
        return int(self._u.GetWindow(self._child_hwnd, 4) or 0) == host_hwnd

    def _place_above_host(self, host_hwnd: int, sx: int, sy: int, w_px: int, h_px: int) -> bool:
        u = self._u
        card = self._child_hwnd
        if not card or not host_hwnd:
            return False
        if (self._get_long(host_hwnd, -20) & 0x8) != 0:  # never promote over a topmost host
            return False
        after = int(u.GetWindow(host_hwnd, 3) or 0)  # GW_HWNDPREV
        if after == card:
            u.SetWindowPos(card, 0, sx, sy, w_px, h_px, 0x0004 | 0x0010 | 0x0200)
            return True
        if after and (self._get_long(after, -20) & 0x8) != 0:
            after = 0  # HWND_TOP within non-topmost band
        moved = bool(u.SetWindowPos(card, after, sx, sy, w_px, h_px, 0x0010 | 0x0200))
        if (self._get_long(card, -20) & 0x8) != 0:
            u.SetWindowPos(card, -2, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010 | 0x0200)
            return False
        return moved

    def _unhook_events(self):
        for hh in self._hooks:
            try:
                self._u.UnhookWinEvent(hh)
            except Exception:  # noqa: BLE001
                pass
        self._hooks.clear()
        self._host_pid = 0

    def _sync_position_fast(self):
        if self.closed or not self._host_hwnd or not self._child_hwnd:
            return
        if not self._is_main_window(self._host_hwnd):
            self._hide_card()
            return
        srect = self._host_screen_rect(self._host_hwnd)
        if not srect:
            self._hide_card()
            return
        sx, sy, w_px, h_px, _dpi = srect
        if self._layout_key and (self._layout_key[3], self._layout_key[4]) != (w_px, h_px):
            self._render_key = None
            self.root.after_idle(self._tick_once)
            return
        self._u.SetWindowPos(
            self._child_hwnd, 0, sx, sy, w_px, h_px,
            0x0004 | 0x0010 | 0x0200,  # NOZORDER | NOACTIVATE | NOOWNERZORDER
        )
        self._layout_key = (self._host_hwnd, sx, sy, w_px, h_px)

    def _hook_host(self, host_hwnd: int):
        pid = self._wt.DWORD()
        self._u.GetWindowThreadProcessId(host_hwnd, self._ct.byref(pid))
        host_pid = int(pid.value or 0)
        if not host_pid or host_pid == self._host_pid:
            return
        self._unhook_events()
        if self._winevent_cb_ref is None:
            def _on_win_event(_hook, event, hwnd, id_obj, id_child, _thread, _time):
                try:
                    if self.closed or int(hwnd or 0) != self._host_hwnd or id_obj != 0 or id_child != 0:
                        return
                    if event in (0x8001, 0x8003, 0x0016):  # DESTROY, HIDE, MINIMIZESTART
                        self._hide_card()
                    else:  # LOCATIONCHANGE, SHOW, MINIMIZEEND
                        self._sync_position_fast()
                except Exception:  # noqa: BLE001
                    pass

            self._winevent_cb_ref = self._WINEVENTPROC(_on_win_event)

        for ev_min, ev_max in ((0x800B, 0x800B), (0x0016, 0x0017), (0x8001, 0x8003)):
            hh = self._u.SetWinEventHook(ev_min, ev_max, None, self._winevent_cb_ref, host_pid, 0, 0)
            if hh:
                self._hooks.append(int(hh))
        self._host_pid = host_pid

    def _ensure_window(self):
        if self._child_hwnd and self._u.IsWindow(self._child_hwnd):
            return
        # Reset cached state whenever creating a fresh HWND (e.g. after Codex closed/reopened).
        self._child_hwnd = 0
        self._host_hwnd = 0
        self._render_key = None
        self._layout_key = None
        self._last_rgba = None
        # WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW (never WS_EX_TOPMOST)
        ex = 0x00080000 | 0x00000020 | 0x08000000 | 0x00000080
        st = 0x80000000  # WS_POPUP (hidden initially)
        hwnd = self._u.CreateWindowExW(
            ex, _WIN_CLASS_NAME, "", st, -32000, -32000, CARD_W_DIP, CARD_H_DIP, 0, None, self._hinst, None
        )
        if hwnd:
            self._child_hwnd = int(hwnd)
            self._orig_style = self._get_long(self._child_hwnd, -16)

    def _update_layered_surface(self, rgba: Image.Image, screen_xy: tuple[int, int] | None = None) -> bool:
        if not self._child_hwnd:
            return False
        r, g, b, a = rgba.split()
        bgra = Image.merge(
            "RGBA",
            (ImageChops.multiply(b, a), ImageChops.multiply(g, a), ImageChops.multiply(r, a), a),
        ).tobytes()

        w, h = rgba.size
        bmi = self._BITMAPINFOHEADER()
        bmi.biSize = self._ct.sizeof(self._BITMAPINFOHEADER)
        bmi.biWidth = w
        bmi.biHeight = -h  # top-down DIB
        bmi.biPlanes = 1
        bmi.biBitCount = 32

        hdc_scr = self._u.GetDC(0)
        hdc_mem = self._gdi.CreateCompatibleDC(hdc_scr)
        bits = self._ct.c_void_p()
        hbmp = self._gdi.CreateDIBSection(hdc_scr, self._ct.byref(bmi), 0, self._ct.byref(bits), None, 0)
        ok = False
        err = 0
        if hbmp and bits:
            self._ct.memmove(bits, bgra, len(bgra))
            old_bmp = self._gdi.SelectObject(hdc_mem, hbmp)
            sz = self._wt.SIZE(w, h)
            pt_src = self._wt.POINT(0, 0)
            pt_dst = self._wt.POINT(screen_xy[0], screen_xy[1]) if screen_xy else None
            bf = self._BLENDFUNCTION(0, 0, 255, 1)  # AC_SRC_OVER, AC_SRC_ALPHA
            self._ct.set_last_error(0)
            ok = bool(self._u.UpdateLayeredWindow(
                self._child_hwnd,
                hdc_scr,
                self._ct.byref(pt_dst) if pt_dst is not None else None,
                self._ct.byref(sz),
                hdc_mem,
                self._ct.byref(pt_src),
                0,
                self._ct.byref(bf),
                2,
            ))
            err = self._ct.get_last_error() if not ok else 0
            self._gdi.SelectObject(hdc_mem, old_bmp)
        else:
            err = self._ct.get_last_error()
        if hbmp:
            self._gdi.DeleteObject(hbmp)
        if hdc_mem:
            self._gdi.DeleteDC(hdc_mem)
        if hdc_scr:
            self._u.ReleaseDC(0, hdc_scr)
        if not ok:
            log.warning("codex sidebar card: UpdateLayeredWindow failed hwnd=%s err=%s", self._child_hwnd, err)
        return ok

    def _hide_card(self):
        if self._child_hwnd and self._u.IsWindow(self._child_hwnd):
            self._u.ShowWindow(self._child_hwnd, 0)  # SW_HIDE

    def _detach(self):
        self._unhook_events()
        if self._child_hwnd and self._u.IsWindow(self._child_hwnd):
            self._hide_card()
            self._set_long(self._child_hwnd, -8, 0)  # clear GWLP_HWNDPARENT
        if self._host_hwnd:
            log.info("codex sidebar card: detached old host=%s", self._host_hwnd)
        self._host_hwnd = 0
        self._layout_key = None

    def refresh_now(self):
        if IS_WIN and not self.closed:
            self._render_key = None
            self._tick_once()

    def _tick(self):
        if self.closed:
            return
        try:
            self._tick_once()
        except Exception as exc:  # noqa: BLE001
            log.warning("codex sidebar card tick error: %s", exc)
        if not self.closed:
            # Codex not running (or card disabled): look again far less often.
            idle = self._last_state == "waiting" or not self.app.cfg.get("codex_sidebar_card", True)
            delay = max(self.interval_ms, self.IDLE_INTERVAL_MS) if idle else self.interval_ms
            self._timer_id = self.root.after(delay, self._tick)

    def _tick_once(self):
        if not self.app.cfg.get("codex_sidebar_card", True):
            self._hide_card()
            return

        want_diag = self._last_state != "waiting"
        found = self._find_codex_host(diag=want_diag)
        if not found:
            if want_diag:
                self._last_state = "waiting"
            self._hide_card()
            return

        host_hwnd, (screen_x, screen_y, w_px, h_px, dpi) = found
        self._ensure_window()
        if not self._child_hwnd or not self._u.IsWindow(self._child_hwnd):
            return

        attached_now = False
        owned = int(self._u.GetWindow(self._child_hwnd, 4) or 0) == host_hwnd
        if self._host_hwnd != host_hwnd or not owned:
            self._hide_card()
            owned = self._bind_owner(host_hwnd)
            if not owned:
                if self._last_state != "attach-failed":
                    self._last_state = "attach-failed"
                    log.warning("codex sidebar card: owner bind failed host=%s", host_hwnd)
                self._host_hwnd = 0
                return
            self._hook_host(host_hwnd)
            self._host_hwnd = host_hwnd
            self._layout_key = None
            attached_now = True
            self._last_state = "mounted-owned"

        q: ServiceQuota | None = self.app.quotas.get("codex")
        five_pct = q.outer_pct if (q and q.outer_pct is not None) else None
        week_pct = q.inner_pct if (q and q.inner_pct is not None) else None
        stale = not q or not q.ok or q.status not in ("live", "partial", "demo")
        dpi_scale = dpi / 96.0
        r_key = (
            round(five_pct, 1) if five_pct is not None else None,
            round(week_pct, 1) if week_pct is not None else None,
            stale,
            round(dpi_scale, 3),
        )
        size_updated = False
        if r_key != self._render_key or self._last_rgba is None:
            self._last_rgba = render_codex_sidebar_card(five_pct, week_pct, stale=stale, dpi_scale=dpi_scale, key_for_tk=False)
            self._render_key = r_key
            size_updated = True

        ulw_ok = True
        if size_updated or attached_now:
            ulw_ok = self._update_layered_surface(self._last_rgba, (screen_x, screen_y))

        was_visible = bool(self._u.IsWindowVisible(self._child_hwnd))
        if not was_visible:
            self._u.ShowWindow(self._child_hwnd, 4)  # SW_SHOWNOACTIVATE

        above = self._top_level_above(self._child_hwnd, host_hwnd)
        l_key = (host_hwnd, screen_x, screen_y, w_px, h_px)
        if attached_now or size_updated or (not was_visible) or l_key != self._layout_key or not above:
            self._place_above_host(host_hwnd, screen_x, screen_y, w_px, h_px)
            self._layout_key = l_key
            above = self._top_level_above(self._child_hwnd, host_hwnd)

        if attached_now:
            log.info(
                "codex sidebar card: mounted-owned host=%s screen=(%d,%d,%d,%d) dpi=%d owned=%s above=%s ulw_ok=%s",
                host_hwnd, screen_x, screen_y, w_px, h_px, dpi, owned, above, ulw_ok,
            )

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self._timer_id is not None:
            try:
                self.root.after_cancel(self._timer_id)
            except Exception:  # noqa: BLE001
                pass
        if IS_WIN:
            try:
                self._detach()
            except Exception:  # noqa: BLE001
                pass
            if self._child_hwnd and self._u.IsWindow(self._child_hwnd):
                try:
                    self._u.DestroyWindow(self._child_hwnd)
                except Exception:  # noqa: BLE001
                    pass
                self._child_hwnd = 0
