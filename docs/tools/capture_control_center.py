"""Screenshot the real Control Center window with demo data (Windows only).

Usage (from the project root):
    python docs/tools/capture_control_center.py

Opens the Control Center on its own (the desktop pet is not started, so a
running AIQuadPet.exe is left alone), captures each tab and writes
docs/images/control_<tab>.png.
"""
from __future__ import annotations

import ctypes
import datetime as dt
import sys
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass

import tkinter as tk  # noqa: E402

from PIL import ImageGrab  # noqa: E402

from config_store import ASSETS_DIR, DEFAULT_CONFIG  # noqa: E402
from gallery_window import GalleryWindow  # noqa: E402
from pet_window import PetWindow  # noqa: E402
from providers import make_demo_quotas  # noqa: E402
from renderer import load_cutouts  # noqa: E402

OUT = ROOT / "docs" / "images"


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    root = tk.Tk()
    root.withdraw()
    cv = tk.Canvas(root, width=PetWindow.W, height=PetWindow.H)
    cfg = dict(DEFAULT_CONFIG)
    cfg.update(layout_style="dock", idle_pose="chin", deepseek_api_key="")
    app = SimpleNamespace(cfg=cfg, demo_mode=True, last_updated=dt.datetime.now(), quotas=make_demo_quotas())

    noop = lambda *a, **k: None  # noqa: E731
    pw = SimpleNamespace(
        app=app, root=root, cv=cv, s=1.0,
        W=PetWindow.W, BW=PetWindow.BW, BH=PetWindow.BH, FONT=PetWindow.FONT,
        expanded=False, flash_text="", flash_until=0.0, _card_box=None,
        cutouts=load_cutouts(ASSETS_DIR),
        _active_sprite_key=lambda: cfg["idle_pose"],
        _set_cfg=noop, _set_gpt_theme=noop, _select_pose=noop, _toggle_pose_cycle=noop,
        _set_pose_interval=noop, _ask_pose_interval=noop, _pick_random_pose=noop, _toggle_auto_mood=noop, _set_claude_source=noop,
        _toggle_bubble_mode=noop, _toggle_cfg=noop, apply_scale=noop, trigger_duang_test=noop,
    )
    pw.P = lambda *c: PetWindow.P(pw, *c)
    pw._round_rect = lambda *a, **k: PetWindow._round_rect(pw, *a, **k)

    gw = GalleryWindow(pw)
    for tab in ("overview", "layouts", "poses", "settings"):
        gw.show(tab=tab)
        win = gw._win
        win.attributes("-topmost", True)
        win.geometry("+120+80")
        for _ in range(30):
            root.update()
            time.sleep(0.03)
        x, y = win.winfo_rootx(), win.winfo_rooty()
        w, h = win.winfo_width(), win.winfo_height()
        ImageGrab.grab(bbox=(x, y, x + w, y + h), all_screens=True).save(OUT / f"control_{tab}.png", optimize=True)
        print(tab, w, h)
    root.destroy()


if __name__ == "__main__":
    main()
