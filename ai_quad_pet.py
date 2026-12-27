# -*- coding: utf-8 -*-
"""AI Quad Pet — Windows desktop pet monitoring Codex, Claude, Antigravity, and DeepSeek quotas.

Usage:
  pythonw ai_quad_pet.py          Launch desktop pet + system tray icon
  python  ai_quad_pet.py --test   Run all 4 providers once and print sanitized status summary
  pythonw ai_quad_pet.py --demo   Launch offline demo mode with sample 8-ring data
"""
from __future__ import annotations

import concurrent.futures
from dataclasses import replace
import datetime as dt
import logging
import os
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import simpledialog

try:
    import pystray
except ImportError:
    pystray = None

from codex_sidebar_card import CodexSidebarCardController
from config_store import (
    APP_ICON_PATH,
    ASSETS_DIR,
    CONFIG_PATH,
    IS_WIN,
    LOG_PATH,
    autostart_enabled,
    load_config,
    save_config,
    set_autostart,
    setup_logging,
)
from pet_window import PetWindow
from providers import (
    SERVICE_NAMES,
    SERVICE_ORDER,
    ServiceQuota,
    fetch_antigravity,
    fetch_claude,
    fetch_codex,
    fetch_deepseek,
    make_demo_quotas,
    friendly_error,
    is_network_error,
    redact_secrets,
    reset_deepseek_tracker,
)
from renderer import LAYOUT_STYLES, ensure_app_icon, make_tray_image
from win_utils import FullscreenWatcher, clean_stale_runtime_dirs, kill_other_instances, running_blocker, work_area

log = logging.getLogger("ai_quad_pet")


def merge_quota_update(
    prev: ServiceQuota | None,
    incoming: ServiceQuota,
    fail_streak: int,
    grace: int = 2,
    max_stale_s: float = 1800.0,
    now: dt.datetime | None = None,
) -> tuple[ServiceQuota, int]:
    """Keep the last live quota while a provider fails transiently.

    Any error/offline result is absorbed for `grace` polls. Network failures (proxy or VPN
    restart, Wi-Fi drop) are absorbed for up to `max_stale_s` after the last success, showing
    how old the numbers are instead of wiping them out.
    """
    if incoming.ok:
        return incoming, 0
    new_streak = int(fail_streak) + 1
    if incoming.status not in ("error", "offline") or prev is None or not prev.ok:
        return incoming, new_streak
    raw = incoming.error or incoming.headline or "瞬时波动"
    age_s = None
    if prev.updated_at is not None:
        age_s = ((now or dt.datetime.now(dt.timezone.utc)) - prev.updated_at).total_seconds()
    network = incoming.status == "error" and is_network_error(raw)
    if new_streak <= grace:
        note = f"瞬时重连中 ({new_streak}/{grace}) · {friendly_error(raw)[:40]}"
    elif network and age_s is not None and age_s <= max_stale_s:
        note = f"网络异常 · 显示 {max(1, int(age_s // 60))} 分钟前的数据"
    else:
        return incoming, new_streak
    kept = replace(
        prev,
        status="partial",
        source=f"{prev.source} (暂保留)" if "(暂保留)" not in prev.source else prev.source,
        details=[note] + [d for d in prev.details if not d.startswith(("瞬时重连中", "网络异常"))][:2],
    )
    return kept, new_streak


class App:
    """Coordinates independent provider pollers, reset-boundary wakeups, tray icon, and Tk UI."""

    def __init__(self, demo_mode: bool = False):
        self.cfg = load_config()
        self.demo_mode = demo_mode
        self.q: queue.Queue = queue.Queue()
        self.stop_event = threading.Event()
        self.refresh_event = threading.Event()
        self.quotas: dict[str, ServiceQuota] = (
            make_demo_quotas()
            if demo_mode
            else {k: ServiceQuota(key=k, name=SERVICE_NAMES[k], headline="读取中…") for k in SERVICE_ORDER}
        )
        self.last_updated: dt.datetime | None = dt.datetime.now() if demo_mode else None
        self._last_alert_pct: dict[str, float] = {}
        self._fail_streak: dict[str, int] = {k: 0 for k in SERVICE_ORDER}
        self._last_logged: dict[str, tuple] = {}
        self._next_poll: dict[str, float] = {k: 0.0 for k in SERVICE_ORDER}
        self._last_manual_refresh = 0.0
        self._last_single_refresh: dict[str, float] = {}

        self.pet_visible = True
        self.fullscreen_hidden = False
        self.blocker: str | None = running_blocker(self.cfg.get("hide_when_running") or [])
        self._own_hwnd = 0
        self._fs = None
        self.tray = None

        ensure_app_icon(ASSETS_DIR / "cutout_chin_idle.png", APP_ICON_PATH)

        self.root = tk.Tk()
        self.root.title("AI 四模额度桌宠")
        if IS_WIN and APP_ICON_PATH.exists():
            try:
                self.root.iconbitmap(default=str(APP_ICON_PATH))
            except tk.TclError:
                pass

        self.pet = PetWindow(self, self.root)
        self.codex_card = CodexSidebarCardController(self, self.root)
        if self.blocker:
            self.root.withdraw()

        if pystray is not None:
            self.start_tray()

        if not self.demo_mode:
            self._ensure_poller()

        self.root.after(200, self.process_queue)
        self.root.after(1200, self.check_fullscreen)
        self.root.after(3000, self.check_blockers)
        self.root.after(5000, self.check_screen_bounds)

    # ------------------------------------------------------------------ Tray

    def start_tray(self):
        layout_submenu = pystray.Menu(
            *[
                pystray.MenuItem(
                    lbl,
                    (lambda k=st: lambda *_: self.q.put(("cmd", ("set_layout", k))))(),
                    checked=(lambda k=st: lambda _i: str(self.cfg.get("layout_style") or "dock") == k)(),
                )
                for st, lbl in LAYOUT_STYLES
            ]
        )
        menu = pystray.Menu(
            pystray.MenuItem("显示桌面宠物", lambda *_: self.q.put(("cmd", "toggle_pet")), checked=lambda _i: self.pet_visible, default=True),
            pystray.MenuItem("打开控制中心（设置与预览）", lambda *_: self.q.put(("cmd", "open_center"))),
            pystray.MenuItem("立即刷新全部", lambda *_: self.q.put(("cmd", "manual_refresh"))),
            pystray.MenuItem("切换圆环样式", layout_submenu),
            pystray.MenuItem("Codex 侧栏内嵌圆环", lambda *_: self.q.put(("cmd", "toggle_sidebar_card")), checked=lambda _i: bool(self.cfg.get("codex_sidebar_card", True))),
            pystray.MenuItem("演示数据模式", lambda *_: self.q.put(("cmd", "toggle_demo")), checked=lambda _i: self.demo_mode),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("设置 DeepSeek API Key…", lambda *_: self.q.put(("cmd", "ask_deepseek"))),
            pystray.MenuItem("打开配置文件", lambda *_: self.q.put(("cmd", "open_config"))),
            pystray.MenuItem("查看运行日志", lambda *_: self.q.put(("cmd", "open_log"))),
            pystray.MenuItem("开机自启", lambda *_: self.q.put(("cmd", "toggle_autostart")), checked=lambda _i: autostart_enabled(), visible=IS_WIN),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出", lambda *_: self.q.put(("cmd", "quit"))),
        )
        self.tray = pystray.Icon(
            "ai_quad_pet",
            make_tray_image(self.quotas, codex_theme=str(self.cfg.get("codex_color_theme") or "mono")),
            self.tooltip(),
            menu,
        )
        self.tray.run_detached()

    def tooltip(self) -> str:
        lines = ["AI 四模额度桌宠" + (" (演示)" if self.demo_mode else "")]
        for k in SERVICE_ORDER:
            q = self.quotas.get(k)
            if q:
                lines.append(f"{q.name}: {q.headline}")
        text = "\n".join(lines)
        return text if len(text) <= 127 else text[:126] + "…"

    def update_tray(self):
        if not self.tray:
            return
        try:
            self.tray.icon = make_tray_image(
                self.quotas, codex_theme=str(self.cfg.get("codex_color_theme") or "mono")
            )
            self.tray.title = self.tooltip()
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------ Polling & Reset Sync

    def request_refresh(self, manual: bool = False, service_key: str | None = None):
        if self.demo_mode:
            self.pet.trigger_duang_test()
            return
        now = time.monotonic()
        if service_key in SERVICE_ORDER:
            if manual and (now - self._last_single_refresh.get(service_key, 0.0)) < 3.0:
                return
            if manual:
                self._last_single_refresh[service_key] = now
            self._next_poll[service_key] = 0.0
            self.refresh_event.set()
            return
        throttle = max(10, int(self.cfg.get("manual_throttle_seconds") or 10))
        if manual and (now - self._last_manual_refresh) < throttle:
            return
        if manual:
            self._last_manual_refresh = now
        for k in SERVICE_ORDER:
            self._next_poll[k] = 0.0
        self.refresh_event.set()

    def _next_reset_wakeup(self, key: str, default_interval: float) -> float:
        """Schedule slightly after earliest reset boundary (inspired by Codex Maid Widget quota-reset-sync)."""
        q = self.quotas.get(key)
        if not q or not q.ok:
            return default_interval
        now_utc = dt.datetime.now(dt.timezone.utc)
        resets = [r for r in (q.inner_reset, q.outer_reset) if r and r > now_utc]
        if not resets:
            return default_interval
        earliest = min(resets)
        delta = (earliest - now_utc).total_seconds() + 2.0
        if key == "claude":
            return max(30.0, min(default_interval, delta))
        return max(15.0, min(default_interval, delta))

    def poll_loop(self):
        fetchers = {
            "codex": fetch_codex,
            "claude": fetch_claude,
            "antigravity": fetch_antigravity,
            "deepseek": fetch_deepseek,
        }
        # Each provider runs on its own schedule: a slow one (agy can take up to 28 s) never
        # delays the others, because finished futures are collected as soon as they complete.
        in_flight: dict[concurrent.futures.Future, str] = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=4, thread_name_prefix="poll") as pool:
            while not self.stop_event.is_set():
                if self.demo_mode:
                    self.refresh_event.wait(5.0)
                    self.refresh_event.clear()
                    continue

                for fut in [f for f in in_flight if f.done()]:
                    self._finish_poll(in_flight.pop(fut), fut)

                now_m = time.monotonic()
                busy = set(in_flight.values())
                due = [k for k in SERVICE_ORDER if k not in busy and now_m >= self._next_poll.get(k, 0.0)]
                if due:
                    cfg_snap = dict(self.cfg)
                    for k in due:
                        fut = pool.submit(fetchers[k], cfg_snap)
                        fut.add_done_callback(lambda _f: self.refresh_event.set())
                        in_flight[fut] = k

                idle_keys = [k for k in SERVICE_ORDER if k not in in_flight.values()]
                soonest = min((self._next_poll[k] for k in idle_keys), default=now_m + 15.0) - time.monotonic()
                self.refresh_event.wait(max(0.2, min(15.0, soonest)))
                self.refresh_event.clear()

    def _finish_poll(self, key: str, fut: concurrent.futures.Future) -> None:
        try:
            q = fut.result()
            sig = (q.ok, q.status, q.headline)
            if (not q.ok) or sig != self._last_logged.get(key):
                why = "" if q.ok else f" error={redact_secrets(q.error)[:300]}"
                log.info("poll %s: ok=%s status=%s headline=%s%s", key, q.ok, q.status, q.headline, why)
                self._last_logged[key] = sig
            else:
                log.debug("poll %s: ok=%s status=%s headline=%s", key, q.ok, q.status, q.headline)
            self.q.put(("quota", key, q))
        except Exception as exc:  # noqa: BLE001
            log.warning("poll %s error: %s", key, exc)
            self.q.put(("quota", key, ServiceQuota(
                key=key, name=SERVICE_NAMES[key], ok=False, status="error",
                error=str(exc), headline="读取失败",
                updated_at=dt.datetime.now(dt.timezone.utc),
            )))
        base_wait = (
            max(30, int(self.cfg.get("claude_refresh_seconds") or 120))
            if key == "claude"
            else max(30, int(self.cfg.get("refresh_seconds") or 30))
        )
        self._next_poll[key] = time.monotonic() + self._next_reset_wakeup(key, float(base_wait))

    def _ensure_poller(self) -> None:
        """Start the single background poll thread if it is not already running."""
        t = getattr(self, "_poll_thread", None)
        if t is None or not t.is_alive():
            self._poll_thread = threading.Thread(target=self.poll_loop, name="poll-loop", daemon=True)
            self._poll_thread.start()

    def process_queue(self):
        try:
            while True:
                msg = self.q.get_nowait()
                kind = msg[0]
                if kind == "quota":
                    _, key, raw_q = msg
                    if not self.demo_mode:
                        prev_q = self.quotas.get(key)
                        q, streak = merge_quota_update(prev_q, raw_q, self._fail_streak.get(key, 0), grace=2)
                        self._fail_streak[key] = streak
                        self.quotas[key] = q
                        self.last_updated = dt.datetime.now()
                        if raw_q.ok:
                            self._check_alerts(q)
                        self.pet.invalidate_cache()
                        if key == "codex":
                            self.codex_card.refresh_now()
                        self.update_tray()
                elif kind == "cmd":
                    self._handle_cmd(msg[1])
        except queue.Empty:
            pass
        except Exception as exc:  # noqa: BLE001
            log.error("process_queue error: %s", exc, exc_info=True)
        if not self.stop_event.is_set():
            self.root.after(200, self.process_queue)

    def _handle_cmd(self, cmd):
        if isinstance(cmd, tuple) and cmd[0] == "set_layout":
            self.pet._set_cfg("layout_style", cmd[1])
            if self.tray:
                self.tray.update_menu()
            return
        if cmd == "toggle_pet":
            self.toggle_pet()
        elif cmd == "open_center":
            self.pet.open_control_center("overview")
        elif cmd == "manual_refresh":
            self.request_refresh(manual=True)
        elif cmd == "toggle_sidebar_card":
            self.pet._toggle_sidebar_card()
            if self.tray:
                self.tray.update_menu()
        elif cmd == "toggle_demo":
            self.toggle_demo_mode()
        elif cmd == "ask_deepseek":
            self.ask_deepseek_key()
        elif cmd == "open_config":
            self.open_config()
        elif cmd == "open_log":
            self.open_log()
        elif cmd == "toggle_autostart":
            self.toggle_autostart()
        elif cmd == "quit":
            self.quit()

    def _check_alerts(self, q: ServiceQuota):
        if not q.ok:
            return
        pct = q.min_pct()
        if pct is None:
            return
        prev = self._last_alert_pct.get(q.key)
        ths = sorted((self.cfg.get("notify_low_thresholds") or [20, 5]), reverse=True)
        if prev is None:
            if ths and pct <= ths[-1]:
                self.notify(f"{q.name} 额度告急", f"当前剩余 {q.headline}")
        else:
            for th in ths:
                if prev > th >= pct:
                    self.notify(f"{q.name} 剩余不足 {th}%", f"当前：{q.headline}")
                    break
            if self.cfg.get("notify_on_reset", True) and prev <= 25.0 and pct >= prev + 35.0:
                self.notify(f"{q.name} 额度已重置", f"恢复可用：{q.headline}")
                self.pet.jump = max(self.pet.jump, 0.55)
        self._last_alert_pct[q.key] = pct

    def notify(self, title: str, message: str):
        if self.tray:
            try:
                self.tray.notify(message, title)
            except Exception:  # noqa: BLE001
                pass
        if self.pet_visible:
            self.pet.flash(f"{title}\n{message}", 6.5)

    # ------------------------------------------------------------------ Visibility & Watchers

    def apply_visibility(self):
        show = self.pet_visible and not self.fullscreen_hidden and not self.blocker
        try:
            if show:
                if self.root.state() == "withdrawn":
                    self.root.deiconify()
                self.root.attributes("-topmost", True)
            elif self.root.state() != "withdrawn":
                self.root.withdraw()
        except tk.TclError:
            pass

    def check_blockers(self):
        try:
            if self.cfg.get("hide_on_fullscreen", True):
                cur = running_blocker(self.cfg.get("hide_when_running") or [])
                if bool(cur) != bool(self.blocker):
                    self.blocker = cur
                    self.apply_visibility()
            elif self.blocker:
                self.blocker = None
                self.apply_visibility()
        except Exception:  # noqa: BLE001
            pass
        if not self.stop_event.is_set():
            self.root.after(3000, self.check_blockers)

    def check_fullscreen(self):
        try:
            if self.cfg.get("hide_on_fullscreen", True) and IS_WIN:
                if not self._own_hwnd:
                    import ctypes
                    from ctypes import wintypes

                    ga = ctypes.windll.user32.GetAncestor
                    ga.restype, ga.argtypes = wintypes.HWND, [wintypes.HWND, wintypes.UINT]
                    self._own_hwnd = ga(self.root.winfo_id(), 2) or 0
                if self._fs is None:
                    self._fs = FullscreenWatcher()
                mon = self._fs.check(self._own_hwnd)
                if mon and not self.fullscreen_hidden:
                    px = self.root.winfo_x() + int(self.pet.W * self.pet.s) - 100
                    py = self.root.winfo_y() + int(self.pet.H * self.pet.s) // 2
                    if mon[0] <= px < mon[2] and mon[1] <= py < mon[3]:
                        self.fullscreen_hidden = True
                        self.apply_visibility()
                elif not mon and self.fullscreen_hidden:
                    self.fullscreen_hidden = False
                    self.apply_visibility()
        except Exception:  # noqa: BLE001
            pass
        if not self.stop_event.is_set():
            self.root.after(1000, self.check_fullscreen)

    def check_screen_bounds(self):
        try:
            if self.pet_visible and not self.fullscreen_hidden and not self.blocker and self.pet._drag is None:
                x, y = self.root.winfo_x(), self.root.winfo_y()
                w, h = int(self.pet.W * self.pet.s), int(self.pet.H * self.pet.s)
                left, top, right, bottom = work_area(x + w // 2, y + h // 2, self.root)
                if (x + w < left + 24) or (x > right - 24) or (y < top - 24) or (y + h > bottom + 4):
                    self.pet._snap_and_save_startup()
        except Exception:  # noqa: BLE001
            pass
        if not self.stop_event.is_set():
            self.root.after(5000, self.check_screen_bounds)

    # ------------------------------------------------------------------ Menu Actions

    def toggle_pet(self):
        self.pet_visible = not self.pet_visible
        self.apply_visibility()
        if self.tray:
            self.tray.update_menu()

    def toggle_demo_mode(self):
        self.demo_mode = not self.demo_mode
        if self.demo_mode:
            self.quotas = make_demo_quotas()
            self.last_updated = dt.datetime.now()
            self.pet.invalidate_cache()
            self.codex_card.refresh_now()
            self.update_tray()
            self.pet.flash("已开启演示数据模式", 3.5)
        else:
            self.quotas = {k: ServiceQuota(key=k, name=SERVICE_NAMES[k], headline="读取中…") for k in SERVICE_ORDER}
            self.pet.invalidate_cache()
            self._ensure_poller()
            self.request_refresh(manual=False)
        if self.tray:
            self.tray.update_menu()

    def toggle_autostart(self):
        try:
            on = not autostart_enabled()
            set_autostart(on)
            self.cfg["autostart"] = on
            save_config(self.cfg)
        except Exception as exc:  # noqa: BLE001
            self.notify("开机自启设置失败", str(exc))
        if self.tray:
            self.tray.update_menu()

    def ask_deepseek_key(self):
        val = simpledialog.askstring(
            "设置 DeepSeek API Key",
            "粘贴你的 DeepSeek API Key（sk-...）：\n仅保存在本地 config.json，用于查询余额接口",
            show="*",
            parent=self.root,
        )
        if not val:
            return
        self.cfg["deepseek_api_key"] = val.strip()
        save_config(self.cfg)
        if self.demo_mode:
            # Leave demo mode properly: reset sample data and make sure the poller is running.
            self.toggle_demo_mode()
        else:
            self.request_refresh(manual=True)

    def reset_deepseek_stats(self):
        reset_deepseek_tracker()
        self.pet.flash("已重置 DeepSeek 今日/本周消费统计", 3.5)
        self.request_refresh(manual=False)

    def open_config(self):
        if not CONFIG_PATH.exists():
            save_config(self.cfg)
        if IS_WIN:
            os.startfile(CONFIG_PATH)  # type: ignore[attr-defined]

    def open_log(self):
        if not LOG_PATH.exists():
            setup_logging()
            LOG_PATH.touch(exist_ok=True)
        if IS_WIN:
            os.startfile(LOG_PATH)  # type: ignore[attr-defined]

    def quit(self):
        self.stop_event.set()
        self.refresh_event.set()
        try:
            self.codex_card.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.root.withdraw()
        except Exception:  # noqa: BLE001
            pass
        if self.tray:
            try:
                self.tray.visible = False
                threading.Thread(target=self.tray.stop, daemon=True).start()
            except Exception:  # noqa: BLE001
                pass
        try:
            self.root.destroy()
        except Exception:  # noqa: BLE001
            pass
        threading.Timer(1.2, lambda: os._exit(0)).start()

    def run(self):
        self.root.mainloop()


def run_test() -> int:
    """Query all 4 providers once and print sanitized status (never prints secrets)."""
    cfg = load_config()
    print("配置文件:", CONFIG_PATH)
    for name, fn in (
        ("Codex", fetch_codex),
        ("Claude", fetch_claude),
        ("Antigravity", fetch_antigravity),
        ("DeepSeek", fetch_deepseek),
    ):
        q = fn(cfg)
        mark = "✓" if q.ok else "!"
        print(f"  {mark} {name:<12} [{q.status:<12}] {q.headline}")
        for line in q.details[:3]:
            print(f"      - {line}")
    return 0


def main() -> int:
    if "--test" in sys.argv:
        return run_test()

    dpi_info = "default"
    if IS_WIN:
        try:
            import ctypes

            u32 = ctypes.windll.user32
            u32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
            u32.SetProcessDpiAwarenessContext.restype = ctypes.c_bool
            ok_pmv2 = bool(u32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)))
            dpi_info = f"PMv2={ok_pmv2}"
        except Exception:  # noqa: BLE001
            try:
                import ctypes

                ctypes.windll.shcore.SetProcessDpiAwareness(2)
                dpi_info = "PerMonitor"
            except Exception:  # noqa: BLE001
                try:
                    import ctypes

                    ctypes.windll.shcore.SetProcessDpiAwareness(1)
                    dpi_info = "SystemAware"
                except Exception:  # noqa: BLE001
                    dpi_info = "fallback"
        # 1 ms timer resolution is requested by PetWindow only while it animates (see set_hires_timer).

    setup_logging()
    log.info("start pid=%s ppid=%s demo=%s dpi=%s", os.getpid(), os.getppid(), "--demo" in sys.argv, dpi_info)
    kill_other_instances("ai_quad_pet.py")
    clean_stale_runtime_dirs()

    try:
        app = App(demo_mode=("--demo" in sys.argv))
        app.run()
    except Exception:  # noqa: BLE001
        log.critical("crash", exc_info=True)
        raise
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
