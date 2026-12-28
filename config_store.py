# -*- coding: utf-8 -*-
"""Configuration, rotating logging, and Windows autostart helpers for AI Quad Pet."""
from __future__ import annotations

import json
import logging
from logging.handlers import RotatingFileHandler
import sys
from pathlib import Path

IS_WIN = sys.platform.startswith("win")
FROZEN = getattr(sys, "frozen", False)
BASE_DIR = Path(sys.executable).parent if FROZEN else Path(__file__).resolve().parent
BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", BASE_DIR))
ASSETS_DIR = (BASE_DIR / "assets") if (BASE_DIR / "assets").is_dir() else (BUNDLE_DIR / "assets")
CONFIG_PATH = BASE_DIR / "config.json"
DEEPSEEK_TRACKER_PATH = BASE_DIR / "deepseek_tracker.json"
CLAUDE_QUOTA_CACHE_PATH = BASE_DIR / "claude_quota_cache.json"
LOG_PATH = BASE_DIR / "ai_quad_pet.log"
APP_ICON_PATH = ASSETS_DIR / "pet.ico"
CURSOR_PATH = BASE_DIR / "open_hand.cur"

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "AIQuadPet"
SECRET_KEYS = ("claude_session_key", "deepseek_api_key")

DEFAULT_CONFIG: dict = {
    "layout_style": "dock",          # "dock" | "dark_dock" | "brooch" | "arc" | "wings" | "orbit" | "crown" | "sidebar_r"
    "codex_color_theme": "mono",     # "mono" (经典黑灰) | "pink" (樱花粉) | "gold" (琥珀金) | "crimson" (曜石红)
    "idle_pose": "chin",             # "chin" | "standing" | "wink" | "happy" | "worried" | "pinch" | "bonk"
    "auto_mood": True,               # True = 低额(<20%)切换委屈表情，全部充足切换开心
    "pose_cycle_enabled": False,     # True = 定时随机切换立绘，越久没出现权重越高
    "pose_cycle_minutes": 30,        # 1 - 1440
    "pose_cycle_misses": {},         # 立绘 -> 已连续多少次没被抽到
    "pose_cycle_last_at": 0.0,
    "pet_scale": 1.0,
    "pet_size": 190,
    "pet_position": None,
    "bubble_mode": "hover",          # "hover" | "always"
    "bubble_hide_delay": 1.0,
    "ring_mode": "remaining",        # "remaining" | "used"
    "snap_to_taskbar": True,
    "snap_distance": 80,
    "hide_on_fullscreen": True,
    "hide_when_running": [
        "PotPlayerMini64.exe",
        "PotPlayerMini.exe",
        "PotPlayer64.exe",
        "PotPlayer.exe",
    ],
    "autostart": False,
    "refresh_seconds": 30,
    "claude_refresh_seconds": 120,   # min 30s; 120s avoids 429 cooldown
    "manual_throttle_seconds": 10,
    "notify_low_thresholds": [20, 5],
    "notify_on_reset": True,
    "codex_enabled": True,
    "codex_path": "",
    "codex_fallback_local_widget": True,
    "codex_sidebar_card": True,
    "claude_enabled": True,
    "claude_source": "auto",         # "auto" | "claude_code" | "claude_desktop" | "local_only"
    "claude_code_user_agent": "claude-code/2.1.0",
    "antigravity_enabled": True,
    "antigravity_path": "",
    "antigravity_command": "",
    "deepseek_enabled": True,
    "deepseek_api_key": "",
    "deepseek_currency": "CNY",
    "deepseek_daily_budget": 2.0,
    "deepseek_weekly_budget": 14.0,
    "deepseek_budget": 50.0,
    "deepseek_low_balance": 5.0,
}

# Preset intervals (minutes) offered for the random pose cycle; any other value can be typed in.
POSE_CYCLE_CHOICES = (5, 10, 15, 30, 60, 120)
POSE_CYCLE_MAX_MINUTES = 1440

log = logging.getLogger("ai_quad_pet")


def setup_logging() -> None:
    """Configure UTF-8 rotating file logging (256 KB x 2 backups)."""
    if log.handlers:
        return
    try:
        handler = RotatingFileHandler(
            LOG_PATH, maxBytes=262_144, backupCount=2, encoding="utf-8"
        )
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        log.addHandler(handler)
        log.setLevel(logging.INFO)
    except Exception:  # noqa: BLE001
        pass


def load_config(path: Path | None = None) -> dict:
    """Load config.json (UTF-8 BOM safe), filling missing defaults."""
    target = path or CONFIG_PATH
    cfg = dict(DEFAULT_CONFIG)
    if target.exists():
        try:
            loaded = json.loads(target.read_text(encoding="utf-8-sig"))
            if isinstance(loaded, dict):
                cfg.update(loaded)
        except Exception as exc:  # noqa: BLE001
            log.warning("config load failed: %s", exc)
    else:
        save_config(cfg, target)
    cfg["claude_refresh_seconds"] = max(30, int(cfg.get("claude_refresh_seconds") or 120))
    cfg["refresh_seconds"] = max(30, int(cfg.get("refresh_seconds") or 30))
    cfg["manual_throttle_seconds"] = max(10, int(cfg.get("manual_throttle_seconds") or 10))
    return cfg


def save_config(cfg: dict, path: Path | None = None) -> None:
    """Persist config.json atomically."""
    target = path or CONFIG_PATH
    try:
        target.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        log.warning("config save failed: %s", exc)


def pose_cycle_minutes(cfg: dict) -> int:
    """Return the configured cycle interval as whole minutes within 1..1440 (default 30)."""
    try:
        val = int(float(cfg.get("pose_cycle_minutes") or 30))
    except (TypeError, ValueError, OverflowError):
        val = 30
    return max(1, min(POSE_CYCLE_MAX_MINUTES, val))


def fmt_minutes(minutes: int) -> str:
    """Format a cycle interval: 45 -> 45分, 120 -> 2时, 90 -> 90分."""
    return f"{minutes // 60}时" if minutes >= 60 and minutes % 60 == 0 else f"{minutes}分"


def redact_config(cfg: dict) -> dict:
    """Return a copy of config with sensitive tokens masked for diagnostics."""
    safe = dict(cfg)
    for key in SECRET_KEYS:
        val = str(safe.get(key) or "")
        safe[key] = f"***({len(val)} chars)" if val else ""
    return safe


def autostart_command() -> str:
    """Return the Windows Run command using pythonw.exe when running from source."""
    if FROZEN:
        return f'"{sys.executable}"'
    pyw = Path(sys.executable).with_name("pythonw.exe")
    exe = pyw if pyw.exists() else Path(sys.executable)
    entry = BASE_DIR / "ai_quad_pet.py"
    return f'"{exe}" "{entry}"'


def autostart_enabled() -> bool:
    """Return True if HKCU Run entry exists."""
    if not IS_WIN:
        return False
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.QueryValueEx(key, RUN_NAME)
            return True
    except OSError:
        return False


def set_autostart(enabled: bool) -> None:
    """Enable or disable HKCU Windows autostart entry."""
    if not IS_WIN:
        return
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, autostart_command())
        else:
            try:
                winreg.DeleteValue(key, RUN_NAME)
            except OSError:
                pass
