# -*- coding: utf-8 -*-
"""Automated unit & rendering tests for AI Quad Pet."""
from __future__ import annotations

import datetime as dt
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from codex_sidebar_card import (
    CodexSidebarCardController,
    compute_sidebar_rect,
    render_codex_sidebar_card,
    sidebar_ring_color,
)
from claude_brimdeck import (
    ClaudeQuotaDiskCache,
    RateLimitBackoff,
    fetch_claude_brimdeck,
    parse_claude_desktop_token_cache,
    parse_claude_usage_history,
)
from config_store import ASSETS_DIR, fmt_minutes, load_config, pose_cycle_minutes, redact_config
from pet_window import PetWindow, blend_hex, cubic_bezier, next_weighted_pose, soft_bounce, soft_drawer, soft_out
from styled_menu import MenuItem, StyledContextMenu, clamp_menu_position, get_work_area_for_point
from providers import (
    fmt_countdown,
    fmt_reset_hm,
    make_demo_quotas,
    parse_antigravity_json,
    parse_claude_usage,
    parse_codex_rate_limits,
    fmt_money3,
    parse_deepseek_balance_with_tracker,
    update_deepseek_tracker,
)
from renderer import (
    CODEX_THEMES,
    LAYOUT_STYLES,
    POSE_CHOICES,
    TRANSPARENT_RGB,
    ensure_app_icon,
    load_cutouts,
    make_tray_image,
    render_pet_composite,
    render_service_badge_icon,
    squash_composite_for_tk,
)
from win_utils import FullscreenWatcher, is_fullscreen_rect, work_area


class TestProviders(unittest.TestCase):
    def test_codex_window_matching_order_independent(self):
        payload = {
            "rateLimits": {
                "limitId": "codex",
                "primary": {"usedPercent": 22, "windowDurationMins": 10080, "resetsAt": 1900000000},
                "secondary": {"usedPercent": 45, "windowDurationMins": 300, "resetsAt": 1800000000},
            }
        }
        q = parse_codex_rate_limits(payload)
        self.assertTrue(q.ok)
        self.assertAlmostEqual(q.outer_pct, 55.0)
        self.assertAlmostEqual(q.inner_pct, 78.0)

        widget_payload = {
            "buckets": [
                {
                    "id": "codex",
                    "primary": {"remainingPercent": 62.0, "windowDurationMins": 300},
                    "secondary": {"remainingPercent": 88.0, "windowDurationMins": 10080},
                }
            ]
        }
        q2 = parse_codex_rate_limits(widget_payload, source="Codex Widget")
        self.assertAlmostEqual(q2.outer_pct, 62.0)
        self.assertAlmostEqual(q2.inner_pct, 88.0)

    def test_claude_usage_variants(self):
        payload = {
            "five_hour": {"utilization": 39.0, "resets_at": "2026-12-06T23:10:00Z"},
            "seven_day": {"utilization": 9.0, "resets_at": "2026-12-11T12:00:00Z"},
            "seven_day_sonnet": {"utilization": 15.0},
        }
        q = parse_claude_usage(payload)
        self.assertAlmostEqual(q.outer_pct, 61.0)
        self.assertAlmostEqual(q.inner_pct, 91.0)
        self.assertTrue(any("Sonnet" in d for d in q.details))

        q_null = parse_claude_usage({"five_hour": None, "seven_day": {"utilization": 20.0}})
        self.assertAlmostEqual(q_null.outer_pct, 100.0)
        self.assertAlmostEqual(q_null.inner_pct, 80.0)

        q_lim = parse_claude_usage({"limits": [{"kind": "five_hour", "percent": 25}, {"kind": "seven_day", "percent": 40}]})
        self.assertAlmostEqual(q_lim.outer_pct, 75.0)
        self.assertAlmostEqual(q_lim.inner_pct, 60.0)

    def test_antigravity_gemini_only_5h_outer_weekly_inner(self):
        # Include 3p-models (Claude/GPT) with lower values to prove non-Gemini pools are ignored!
        raw = """INFO starting client
{"type":"status","msg":"ok"}
{"command":{"data":{"groups":[
  {"groupId":"3p-models","displayName":"Claude and GPT models","buckets":[
    {"bucketId":"3p-5h","window":"5h","remainingFraction":0.10,"resetTime":"2026-12-06T22:00:00Z"},
    {"bucketId":"3p-weekly","window":"weekly","remainingFraction":0.05,"resetTime":"2026-12-10T00:00:00Z"}
  ]},
  {"groupId":"gemini-models","displayName":"Gemini Models","buckets":[
    {"bucketId":"gemini-5h","window":"5h","remainingFraction":0.82,"resetTime":"2026-12-06T22:00:00Z"},
    {"bucketId":"gemini-weekly","window":"weekly","remainingFraction":0.64,"resetTime":"1970-01-01T00:00:00Z"}
  ]}
]}}}"""
        q = parse_antigravity_json(raw)
        self.assertTrue(q.ok)
        self.assertEqual(q.headline, "5h 82% · 周 64%")
        self.assertAlmostEqual(q.outer_pct, 82.0)  # outer = 5h
        self.assertAlmostEqual(q.inner_pct, 64.0)  # inner = weekly
        self.assertIsNotNone(q.outer_reset)
        self.assertIsNone(q.inner_reset)  # epoch 1970 placeholder ignored

        # Also test snake_case legacy group without explicit window field
        raw_snake = '{"command":{"data":{"groups":[{"name":"Gemini","buckets":[{"id":"gemini-5h","remaining_fraction":0.70,"reset_time":"2026-12-06T23:00:00Z"},{"id":"gemini-weekly","remaining_fraction":0.45,"reset_time":"2026-12-11T10:00:00Z"}]}]}}}'
        q2 = parse_antigravity_json(raw_snake)
        self.assertAlmostEqual(q2.outer_pct, 70.0)
        self.assertAlmostEqual(q2.inner_pct, 45.0)

    def test_money_three_digits(self):
        for v, want in ((0, "¥0.00"), (0.01, "¥0.01"), (1.234, "¥1.23"), (9.996, "¥10.0"), (34.56, "¥34.6"),
                        (99.96, "¥100"), (1234.5, "¥1234")):
            self.assertEqual(fmt_money3(v), want)

    def test_deepseek_daily_2_weekly_14_tracker_and_rollover(self):
        tz = dt.timezone(dt.timedelta(hours=1))
        mon = dt.datetime(2026, 12, 7, 10, 0, tzinfo=tz)  # Monday
        data_init = {"is_available": True, "balance_infos": [{"currency": "CNY", "total_balance": "40.00", "granted_balance": "0.00", "topped_up_balance": "40.00"}]}
        q0, st0 = parse_deepseek_balance_with_tracker(data_init, daily_budget=2.0, weekly_budget=14.0, tracker_state=None, now_local=mon)
        self.assertAlmostEqual(q0.outer_pct, 100.0)
        self.assertAlmostEqual(q0.inner_pct, 100.0)
        self.assertEqual(q0.headline, "¥40.00")

        # Spend ¥0.50 -> daily remaining ¥1.50/2 (75%), weekly remaining ¥13.50/14 (~96.43%)
        data_spend = {"is_available": True, "balance_infos": [{"currency": "CNY", "total_balance": "39.50", "granted_balance": "0.00", "topped_up_balance": "39.50"}]}
        q1, st1 = parse_deepseek_balance_with_tracker(data_spend, daily_budget=2.0, weekly_budget=14.0, tracker_state=st0, now_local=mon)
        self.assertAlmostEqual(q1.outer_pct, 75.0, places=2)
        self.assertAlmostEqual(q1.inner_pct, (13.5 / 14.0) * 100.0, places=2)

        # Top-up +¥10.00 -> total ¥49.50, spend must remain ¥0.50!
        st_top, d_sp, w_sp = update_deepseek_tracker(st1, 49.50, "CNY", mon)
        self.assertAlmostEqual(d_sp, 0.50, places=4)
        self.assertAlmostEqual(w_sp, 0.50, places=4)

        # Tuesday rollover -> daily resets to ¥0 spend (100%), weekly keeps ¥0.50 spend!
        tue = dt.datetime(2026, 12, 8, 9, 0, tzinfo=tz)
        st_tue, d_sp2, w_sp2 = update_deepseek_tracker(st_top, 49.50, "CNY", tue)
        self.assertAlmostEqual(d_sp2, 0.0, places=4)
        self.assertAlmostEqual(w_sp2, 0.50, places=4)

        # Next Monday rollover -> both daily & weekly reset to ¥0 spend!
        next_mon = dt.datetime(2026, 12, 14, 9, 0, tzinfo=tz)
        _st_nm, d_sp3, w_sp3 = update_deepseek_tracker(st_tue, 49.50, "CNY", next_mon)
        self.assertAlmostEqual(d_sp3, 0.0, places=4)
        self.assertAlmostEqual(w_sp3, 0.0, places=4)

    def test_inferred_reset_times_when_unused(self):
        six_am = dt.datetime(2026, 12, 7, 6, 0, tzinfo=dt.datetime.now().astimezone().tzinfo)
        self.assertEqual(fmt_reset_hm(None, now=six_am), "11:00")
        self.assertEqual(fmt_countdown(None, with_days=True, fallback_days=7, now=six_am), "7天0时00分")
        expired = six_am - dt.timedelta(minutes=1)
        self.assertEqual(fmt_reset_hm(expired, now=six_am), "11:00")
        self.assertEqual(fmt_countdown(expired, with_days=True, fallback_days=7, now=six_am), "7天0时00分")

    def test_brimdeck_claude_desktop_token_cache_and_history(self):
        now = dt.datetime(2026, 12, 7, 10, 0, tzinfo=dt.timezone.utc)
        fut = (now + dt.timedelta(hours=2)).timestamp() * 1000.0
        past = (now - dt.timedelta(minutes=5)).timestamp() * 1000.0
        cache = {
            "acct:acct-1|client:org-team:https://api.anthropic.com:user:profile user:inference": {"token": "tok-broad", "expiresAt": fut},
            "acct:acct-1|client:org-personal:https://api.anthropic.com:user:profile": {"token": "tok-narrow", "expiresAt": fut},
            "acct:acct-1|client:org-expired:https://api.anthropic.com:user:profile": {"token": "tok-exp", "expiresAt": past},
            "acct:acct-2|client:org-other:https://api.anthropic.com:user:profile": {"token": "tok-other-acct", "expiresAt": fut},
            "acct:acct-1|client:org-noprofile:https://api.anthropic.com:user:inference": {"token": "tok-noprofile", "expiresAt": fut},
        }
        creds = parse_claude_desktop_token_cache(cache, account_uuid="acct-1", now=now)
        self.assertEqual([c.token for c in creds], ["tok-narrow", "tok-broad"])
        self.assertEqual([c.organization for c in creds], ["org-personal", "org-team"])

        hist_doc = {
            "samples": [
                {"t": int((now - dt.timedelta(minutes=30)).timestamp() * 1000), "org": "org-personal", "u": {"fh": 18, "sd": 9}},
                {"t": int((now - dt.timedelta(minutes=5)).timestamp() * 1000), "org": "org-personal", "u": {"fh": 24, "sd": 12}},
                {"t": int(now.timestamp() * 1000), "org": "org-other", "u": {"fh": 99, "sd": 99}},
            ]
        }
        s = parse_claude_usage_history(hist_doc, organization="org-personal")
        self.assertIsNotNone(s)
        self.assertEqual((s.five_hour_used, s.seven_day_used), (24.0, 12.0))

    def test_brimdeck_claude_backoff_cache_and_fallback(self):
        now = dt.datetime(2026, 12, 7, 10, 0, tzinfo=dt.timezone.utc)
        backoff = RateLimitBackoff()
        # Retry-After > 7 days must be ignored in favor of exponential 2m
        nxt1 = backoff.record_429("k", retry_after_header="9999999", now=now, jitter_fn=lambda: 0.0)
        self.assertEqual(nxt1, now + dt.timedelta(minutes=2))
        nxt2 = backoff.record_429("k", retry_after_header="90", now=now, jitter_fn=lambda: 0.0)
        self.assertEqual(nxt2, now + dt.timedelta(seconds=90))
        backoff.reset("k")
        self.assertIsNone(backoff.retry_at("k", now))

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            claude_home = td_path / ".claude"
            claude_home.mkdir()
            (claude_home / ".claude.json").write_text(
                '{"oauthAccount":{"accountUuid":"acct-1","organizationUuid":"org-1"}}', encoding="utf-8"
            )
            (claude_home / ".credentials.json").write_text(
                f'{{"claudeAiOauth":{{"accessToken":"secret-oauth-tok","expiresAt":{int((now + dt.timedelta(hours=1)).timestamp() * 1000)}}}}}',
                encoding="utf-8",
            )
            cache_file = td_path / "claude_quota_cache.json"

            # First call succeeds (200) -> writes disk cache without token
            calls = {"n": 0}
            reset_fut = (now + dt.timedelta(hours=3)).isoformat()

            def ok_http(url, hdrs, timeout):
                calls["n"] += 1
                return 200, f'{{"five_hour":{{"utilization":20.0,"resets_at":"{reset_fut}"}},"seven_day":{{"utilization":10.0}}}}', {}

            q_ok = fetch_claude_brimdeck(
                {"claude_source": "claude_code"},
                ok_http,
                parse_claude_usage,
                cache_path=cache_file,
                now=now,
                backoff=backoff,
                claude_home=claude_home,
                desktop_profiles=[],
            )
            self.assertTrue(q_ok.ok)
            self.assertAlmostEqual(q_ok.outer_pct, 80.0)
            self.assertNotIn("secret-oauth-tok", cache_file.read_text(encoding="utf-8"))

            # Next call hits 429 -> falls back to disk cache, and subsequent call inside backoff skips network
            def rate_http(url, hdrs, timeout):
                calls["n"] += 1
                return 429, "{}", {"retry-after": "300"}

            q_fb1 = fetch_claude_brimdeck(
                {"claude_source": "auto"},
                rate_http,
                parse_claude_usage,
                cache_path=cache_file,
                now=now + dt.timedelta(minutes=1),
                backoff=backoff,
                claude_home=claude_home,
                desktop_profiles=[],
            )
            self.assertTrue(q_fb1.ok)
            self.assertEqual(q_fb1.status, "partial")
            self.assertAlmostEqual(q_fb1.outer_pct, 80.0)
            n_after_429 = calls["n"]

            q_fb2 = fetch_claude_brimdeck(
                {"claude_source": "auto"},
                rate_http,
                parse_claude_usage,
                cache_path=cache_file,
                now=now + dt.timedelta(minutes=2),
                backoff=backoff,
                claude_home=claude_home,
                desktop_profiles=[],
            )
            self.assertTrue(q_fb2.ok)
            self.assertEqual(calls["n"], n_after_429)  # Rate-limit cooldown respected, zero extra HTTP calls!


class TestWindowsAndPhysics(unittest.TestCase):
    def test_fullscreen_geometry_rules(self):
        self.assertTrue(is_fullscreen_rect(0, 0, 1920, 1080, 0, 0, 1920, 1080, False, 0x16000000))
        self.assertTrue(is_fullscreen_rect(-1920, 0, 1920, 1080, -1919, 0, 0, 1080, True, 0x16000000))
        self.assertFalse(is_fullscreen_rect(0, 0, 1920, 1080, 0, 0, 1920, 1080, True, 0x16CF0000))
        self.assertFalse(is_fullscreen_rect(100, 100, 1280, 720, 0, 0, 1920, 1080, False, 0x16CF0000))

    def test_cubic_bezier_overshoot(self):
        self.assertEqual(cubic_bezier(0.0), 0.0)
        self.assertEqual(cubic_bezier(1.0), 1.0)
        self.assertGreater(cubic_bezier(0.55), 1.0)

    def test_config_redaction_and_new_defaults(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "cfg.json"
            cfg = load_config(p)
            self.assertEqual(cfg["refresh_seconds"], 30)
            self.assertEqual(cfg["claude_refresh_seconds"], 120)
            self.assertEqual(cfg["codex_color_theme"], "mono")
            self.assertEqual(cfg["deepseek_daily_budget"], 2.0)
            self.assertEqual(cfg["deepseek_weekly_budget"], 14.0)
            self.assertEqual(cfg["bubble_hide_delay"], 1.0)
            self.assertEqual(PetWindow.W, PetWindow.CW)
            self.assertLess(PetWindow.BW, PetWindow.W)
            self.assertEqual(PetWindow.H, PetWindow.BH + PetWindow.CH)
            cfg["deepseek_api_key"] = "sk-secret-value-1234"
            cfg["claude_session_key"] = "sk-ant-sid01-secret"
            safe = redact_config(cfg)
            self.assertNotIn("secret", safe["deepseek_api_key"])
            self.assertNotIn("secret", safe["claude_session_key"])

    @unittest.skipUnless(sys.platform.startswith("win"), "Win32-only work area test")
    def test_work_area_and_styled_menu_no_ctypes_collision(self):
        import ctypes
        from ctypes import wintypes
        import tkinter as tk

        root = tk.Tk()
        root.withdraw()
        try:
            r = wintypes.RECT()
            self.assertTrue(bool(ctypes.windll.user32.SystemParametersInfoW(48, 0, ctypes.byref(r), 0)))
            expected = (int(r.left), int(r.top), int(r.right), int(r.bottom))

            wa_menu1 = get_work_area_for_point(root, 100, 100)
            wa_menu2 = get_work_area_for_point(root, 100, 100)
            wa_win = work_area(100, 100, root)
            self.assertEqual(wa_menu1, expected)
            self.assertEqual(wa_menu2, expected)
            self.assertEqual(wa_win, expected)

            fw = FullscreenWatcher()
            self.assertIsNone(fw.covers_monitor(0))
        finally:
            root.destroy()


class TestRenderer(unittest.TestCase):
    def test_white_rings_all_gpt_themes_and_fast_squash(self):
        cutouts = load_cutouts(ASSETS_DIR)
        self.assertEqual(len(cutouts), 28)
        quotas = make_demo_quotas()

        for theme in CODEX_THEMES:
            dock_keyed, meta_dock = render_pet_composite(
                cutouts["chin"], quotas, layout_style="dock", pet_size=190, codex_theme=theme, key_for_tk=True
            )
            self.assertGreater(meta_dock["width"], 150)
            self.assertEqual(dock_keyed.getpixel((0, 0)), TRANSPARENT_RGB)

        base_dock, _meta_dock_rgba = render_pet_composite(
            cutouts["chin"], quotas, layout_style="dock", pet_size=190, codex_theme="mono", key_for_tk=False
        )
        base_rgba, meta_brooch = render_pet_composite(
            cutouts["chin"], quotas, layout_style="brooch", pet_size=190, codex_theme="pink", key_for_tk=False
        )
        base_arc, meta_arc = render_pet_composite(
            cutouts["chin"], quotas, layout_style="arc", pet_size=190, codex_theme="pink", key_for_tk=False
        )
        self.assertEqual(base_rgba.size, base_arc.size)
        self.assertEqual(meta_brooch["height"], meta_arc["height"])
        # Confirm arc removes the big upper halo ring present in brooch
        from PIL import ImageChops
        diff_bbox = ImageChops.difference(base_rgba, base_arc).getbbox()
        self.assertIsNotNone(diff_bbox)
        self.assertLess(diff_bbox[1], 40)

        for img in (base_dock, base_rgba, base_arc):
            w, h = img.size
            self.assertTrue(all(img.getpixel((x, 0))[3] == 0 for x in range(w)))
            self.assertTrue(all(img.getpixel((x, h - 1))[3] == 0 for x in range(w)))
            self.assertTrue(all(img.getpixel((0, y))[3] == 0 for y in range(h)))
            self.assertTrue(all(img.getpixel((w - 1, y))[3] == 0 for y in range(h)))

        self.assertGreater(meta_brooch["height"], 180)
        squashed = squash_composite_for_tk(base_rgba, 1.06, 0.87)
        self.assertEqual(squashed.getpixel((0, 0)), TRANSPARENT_RGB)
        self.assertEqual(squashed.width, round(base_rgba.width * 1.06))
        self.assertEqual(squashed.height, round(base_rgba.height * 0.87))

        tray = make_tray_image(quotas, codex_theme="pink")
        self.assertEqual(tray.size, (64, 64))

        with tempfile.TemporaryDirectory() as td:
            ico = Path(td) / "pet.ico"
            ensure_app_icon(ASSETS_DIR / "cutout_chin_idle.png", ico)
            self.assertTrue(ico.is_file())

    def test_codex_sidebar_card_placement_colors_and_render(self):
        # 100% DPI (96)
        self.assertEqual(compute_sidebar_rect(1200, 800, 96), (9, 545, 34, 133))
        # 125% DPI (120)
        self.assertEqual(compute_sidebar_rect(1500, 1000, 120), (11, 681, 42, 166))
        # Host too small (<340x240 DIP)
        self.assertIsNone(compute_sidebar_rect(300, 800, 96))
        self.assertIsNone(compute_sidebar_rect(800, 200, 96))

        self.assertEqual(sidebar_ring_color(70.0), (72, 183, 139))
        self.assertEqual(sidebar_ring_color(45.0), (230, 182, 66))
        self.assertEqual(sidebar_ring_color(15.0), (228, 108, 100))

        card_1x = render_codex_sidebar_card(70.0, 15.0, stale=False, dpi_scale=1.0, key_for_tk=True)
        self.assertEqual(card_1x.size, (34, 133))
        self.assertEqual(card_1x.getpixel((0, 0)), TRANSPARENT_RGB)

        # Match WindowsApps OpenAI.Codex ChatGPT.exe & reject unrelated / sandbox processes
        self.assertTrue(CodexSidebarCardController._is_codex_desktop_exe(
            r"c:\program files\windowsapps\openai.codex_26.1201.5006.0_x64__2p2nqsd0c76g0\app\chatgpt.exe"
        ))
        self.assertFalse(CodexSidebarCardController._is_codex_desktop_exe(
            r"c:\program files\windowsapps\openai.codex_26.1201.5006.0_x64__2p2nqsd0c76g0\app\resources\codex-windows-sandbox-service.exe"
        ))
        self.assertFalse(CodexSidebarCardController._is_codex_desktop_exe(
            r"c:\program files\google\chrome\application\chrome.exe"
        ))

    @unittest.skipUnless(sys.platform.startswith("win"), "Win32-only integration test")
    def test_win32_child_attach_layered_paint_and_recreate(self):
        import ctypes
        from ctypes import wintypes
        import tkinter as tk
        from types import SimpleNamespace

        root = tk.Tk()
        root.withdraw()
        host = tk.Toplevel(root)
        host.geometry("500x400+40+40")
        host.update()

        u = ctypes.WinDLL("user32", use_last_error=True)
        u.GetAncestor.restype = wintypes.HWND
        u.GetParent.restype = wintypes.HWND
        u.GetWindow.restype = wintypes.HWND
        u.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        u.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
        u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]

        host_hwnd = int(u.GetAncestor(int(host.winfo_id()), 2) or host.winfo_id())
        app = SimpleNamespace(cfg={"codex_sidebar_card": True}, quotas=make_demo_quotas())
        ctrl = CodexSidebarCardController(app, root, interval_ms=60000)
        try:
            if ctrl._timer_id is not None:
                root.after_cancel(ctrl._timer_id)
                ctrl._timer_id = None

            cr = wintypes.RECT()
            self.assertTrue(bool(u.GetClientRect(host_hwnd, ctypes.byref(cr))))
            origin = wintypes.POINT(0, 0)
            self.assertTrue(bool(u.ClientToScreen(host_hwnd, ctypes.byref(origin))))
            dpi = int(u.GetDpiForWindow(host_hwnd) or 96)
            rect = compute_sidebar_rect(cr.right - cr.left, cr.bottom - cr.top, dpi)
            self.assertIsNotNone(rect)
            rel_x, rel_y, w_px, h_px = rect
            sx, sy = int(origin.x) + rel_x, int(origin.y) + rel_y

            ctrl._find_codex_host = lambda diag=False: (host_hwnd, (sx, sy, w_px, h_px, dpi))
            ctrl._host_screen_rect = lambda h: (sx, sy, w_px, h_px, dpi) if h == host_hwnd else None
            ctrl._tick_once()
            root.update_idletasks()

            card = ctrl._child_hwnd
            self.assertTrue(card and bool(u.IsWindow(card)))
            self.assertEqual(int(u.GetWindow(card, 4) or 0), host_hwnd)  # GW_OWNER == host_hwnd
            self.assertEqual(ctrl._get_long(card, -20) & 0x8, 0)  # never WS_EX_TOPMOST
            self.assertTrue(bool(u.IsWindowVisible(card)))
            self.assertTrue(ctrl._top_level_above(card, host_hwnd))
            self.assertEqual(ctrl._last_state, "mounted-owned")
            self.assertIsNotNone(ctrl._render_key)

            wr = wintypes.RECT()
            self.assertTrue(bool(u.GetWindowRect(card, ctypes.byref(wr))))
            self.assertEqual((wr.left, wr.top, wr.right - wr.left, wr.bottom - wr.top), (sx, sy, w_px, h_px))

            # Simulate card destruction, then recreating & repainting on next tick.
            self.assertTrue(bool(u.DestroyWindow(card)))
            ctrl._tick_once()
            root.update_idletasks()
            card2 = ctrl._child_hwnd
            self.assertTrue(card2 and card2 != card and bool(u.IsWindow(card2)))
            self.assertEqual(int(u.GetWindow(card2, 4) or 0), host_hwnd)
            self.assertEqual(ctrl._get_long(card2, -20) & 0x8, 0)
            self.assertTrue(bool(u.IsWindowVisible(card2)))
            self.assertTrue(ctrl._top_level_above(card2, host_hwnd))
            self.assertIsNotNone(ctrl._render_key)
        finally:
            ctrl.close()
            host.destroy()
            root.destroy()

    def test_brimdeck_bubble_easing_and_color_blend(self):
        for fn in (soft_out, soft_drawer, soft_bounce):
            self.assertEqual(fn(0.0), 0.0)
            self.assertEqual(fn(1.0), 1.0)

        # Open spring curve overshoots slightly (>1.0); drawer curve stays monotonic (<=1.0)
        bounce_samples = [soft_bounce(i / 20.0) for i in range(1, 20)]
        drawer_samples = [soft_drawer(i / 20.0) for i in range(1, 20)]
        self.assertGreater(max(bounce_samples), 1.0)
        self.assertLessEqual(max(drawer_samples), 1.0)
        self.assertEqual(drawer_samples, sorted(drawer_samples))

        # Linear hex blending inside card background #141926
        self.assertEqual(blend_hex("#141926", "#F8FAFC", 0.0), "#141926")
        self.assertEqual(blend_hex("#141926", "#F8FAFC", 1.0), "#F8FAFC")
        mid = blend_hex("#141926", "#F8FAFC", 0.5)
        self.assertRegex(mid, r"^#[0-9a-f]{6}$")
        self.assertNotIn(mid.lower(), ("#141926", "#f8fafc"))

    def test_styled_context_menu_layout_clamp_and_render(self):
        wa = (0, 0, 1920, 1032)
        # Near bottom-right corner flips cleanly inside work area
        rx, ry = clamp_menu_position(1900, 1010, 220, 300, wa)
        self.assertLessEqual(rx + 220, wa[2])
        self.assertLessEqual(ry + 300, wa[3])
        self.assertGreaterEqual(rx, wa[0])
        self.assertGreaterEqual(ry, wa[1])

        # Submenu near right edge flips to left of anchor rect
        sx, sy = clamp_menu_position(1890, 200, 210, 160, wa, anchor_rect=(1680, 180, 1895, 212))
        self.assertLess(sx, 1680)
        self.assertLessEqual(sx + 210, 1680 + 4)

        import tkinter as tk
        from types import SimpleNamespace

        root = tk.Tk()
        root.withdraw()
        flag = {"on": False}
        menu = StyledContextMenu(
            root,
            [
                MenuItem(kind="command", icon="⟳", label="立即刷新全部额度"),
                MenuItem(kind="submenu", icon="◐", label="GPT 圆环配色", children=[
                    MenuItem(kind="radio", label="经典黑灰", swatch="#E2E8F0", checked=True),
                    MenuItem(kind="radio", label="樱花粉", swatch="#F472B6", checked=False),
                ]),
                MenuItem(kind="separator"),
                MenuItem(
                    kind="check", icon="📌", label="常驻显示详情卡",
                    checked=lambda: flag["on"],
                    command=lambda: flag.__setitem__("on", not flag["on"]),
                ),
                MenuItem(kind="command", icon="✕", label="退出", danger=True),
            ],
            scale=1.0,
            title="AI 四模桌宠",
        )
        try:
            menu.popup(200, 200)
            root.update_idletasks()
            self.assertTrue(menu.is_open)
            self.assertGreater(len(menu._cv.find_all()), 10)

            # Hover check row and toggle live without closing
            chk_box = menu._row_boxes[3]
            menu._on_motion(SimpleNamespace(x=chk_box[1] + 20, y=(chk_box[2] + chk_box[4]) * 0.5))
            menu._on_click(SimpleNamespace(x=chk_box[1] + 20, y=(chk_box[2] + chk_box[4]) * 0.5))
            self.assertTrue(flag["on"])
            self.assertTrue(menu.is_open)

            # Open cascade submenu
            menu._open_submenu(1)
            root.update_idletasks()
            self.assertIsNotNone(menu._child)
            self.assertTrue(menu._child.is_open)

            menu.close()
            root.update_idletasks()
            self.assertFalse(menu.is_open)
        finally:
            if menu.is_open:
                menu.close()
            root.destroy()

    def test_all_eight_ring_layouts_fit_pet_window(self):
        import hashlib

        cutouts = load_cutouts(ASSETS_DIR)
        chibi = cutouts["chin"]
        quotas = make_demo_quotas()
        self.assertEqual(len(LAYOUT_STYLES), 8)
        hashes: set[str] = set()
        for style, _label in LAYOUT_STYLES:
            img, _meta = render_pet_composite(
                chibi, quotas, layout_style=style, pet_size=190, supersample=1, key_for_tk=False,
            )
            self.assertEqual(img.mode, "RGBA")
            self.assertLessEqual(img.width, PetWindow.CW, f"{style} width {img.width} > CW {PetWindow.CW}")
            self.assertLessEqual(img.height, PetWindow.CH, f"{style} height {img.height} > CH {PetWindow.CH}")
            hashes.add(hashlib.md5(img.tobytes()).hexdigest())
        self.assertEqual(len(hashes), 8)

    def test_antigravity_local_service(self):
        import json
        import os
        import threading
        from http.server import BaseHTTPRequestHandler, HTTPServer

        import providers

        summary = {"response": {"groups": [
            {"displayName": "Gemini Models", "buckets": [
                {"bucketId": "gemini-weekly", "window": "weekly", "remainingFraction": 0.84, "resetTime": "2027-01-01T00:54:04Z"},
                {"bucketId": "gemini-5h", "window": "5h", "remainingFraction": 0.5, "resetTime": "2026-12-29T16:52:22Z"}]},
            {"displayName": "Claude and GPT models", "buckets": [{"bucketId": "3p-5h", "window": "5h", "remainingFraction": 1}]}]}}
        seen = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                seen.append((self.path.rsplit("/", 1)[-1], self.headers.get("x-codeium-csrf-token")))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(summary).encode())

            def log_message(self, *a):
                pass

        srv = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        port = srv.server_address[1]
        try:
            with tempfile.TemporaryDirectory() as td:
                folder = Path(td)
                (folder / "hub_1.json").write_text(json.dumps({"pid": os.getpid(), "httpPort": port, "httpsPort": 0, "csrfToken": "t"}))
                # Leftover files: wrong process for the port, port not open, broken JSON
                (folder / "hub_2.json").write_text(json.dumps({"pid": 4, "httpPort": port, "csrfToken": "leak"}))
                (folder / "hub_3.json").write_text(json.dumps({"pid": os.getpid(), "httpPort": 1, "csrfToken": "leak"}))
                (folder / "hub_4.json").write_text("{")
                eps = providers.antigravity_local_endpoints(folder)
            self.assertEqual(eps, [(f"http://127.0.0.1:{port}", "t")])
            with mock.patch("providers.antigravity_local_endpoints", return_value=eps), \
                    mock.patch("providers.subprocess.run", side_effect=AssertionError("CLI must not run")):
                q = providers.fetch_antigravity({})
        finally:
            srv.shutdown()
            srv.server_close()
        self.assertEqual((q.ok, q.outer_pct, q.inner_pct), (True, 50.0, 84.0))
        self.assertEqual(seen, [("RetrieveUserQuotaSummary", "t")])

        # App not running or its service broken: fall back to the CLI
        with mock.patch("providers.antigravity_local_endpoints", return_value=[("http://127.0.0.1:1", "t")]), \
                mock.patch("providers.find_antigravity_executable", return_value="agy"), \
                mock.patch("providers.subprocess.run", return_value=mock.Mock(stdout=json.dumps(summary), stderr="")) as run:
            self.assertTrue(providers.fetch_antigravity({}).ok)
        self.assertEqual(run.call_count, 1)

    def test_account_verification_is_not_a_network_error(self):
        from providers import friendly_error, is_network_error

        msg = ("Error: Eligibility check failed: Your current account is not eligible for Antigravity. "
               "Verify your account to continue.")
        self.assertFalse(is_network_error(msg))
        self.assertIn("验证账号", friendly_error(msg))
        self.assertTrue(is_network_error("Eligibility check failed: dial tcp: i/o timeout"))

    def test_weighted_random_pose_prefers_unseen(self):
        import random

        poses = [k for k, _lbl in POSE_CHOICES]
        self.assertEqual(len(poses), 28)
        cutouts = load_cutouts(ASSETS_DIR)
        self.assertEqual(set(cutouts.keys()), set(poses))
        for k, im in cutouts.items():
            self.assertEqual(im.mode, "RGBA", k)
            self.assertGreater(im.height, 200, k)

        # Drawn pose resets to 0, all others grow by 1, current pose is never repeated
        cur, misses = "chin", {}
        rng = random.Random(7)
        last_seen: dict[str, int] = {}
        gaps: list[int] = []
        for i in range(5000):
            before = dict(misses)
            nxt, misses = next_weighted_pose(poses, cur, misses, rng=rng)
            self.assertNotEqual(nxt, cur)
            self.assertEqual(misses[nxt], 0)
            if before:
                self.assertTrue(all(misses[p] == before[p] + 1 for p in poses if p != nxt))
            if nxt in last_seen:
                gaps.append(i - last_seen[nxt])
            last_seen[nxt] = i
            cur = nxt
        self.assertEqual(set(last_seen), set(poses))
        # Uniform random would repeat within 5 draws ~14% of the time
        self.assertLess(sum(g <= 5 for g in gaps) / len(gaps), 0.01)
        self.assertLess(max(gaps), 28 * 4)

        # A long-unseen pose dominates; unknown (new) poses start level with the longest-unseen
        hits = sum(next_weighted_pose(["a", "b", "c"], "a", {"a": 0, "b": 1, "c": 20}, rng=rng)[0] == "c" for _ in range(300))
        self.assertGreater(hits, 290)
        _, m = next_weighted_pose(["a", "b", "new"], "a", {"a": 0, "b": 9}, rng=random.Random(1))
        self.assertIn(m["new"], (0, 10))

        # Broken or empty input never raises
        self.assertEqual(next_weighted_pose([]), ("chin", {}))
        self.assertEqual(next_weighted_pose(["a"], "a")[0], "a")
        self.assertIn(next_weighted_pose(["a", "b"], "a", {"b": "x", "gone": 5})[0], ("b",))

    def test_pose_cycle_interval_and_bag_migration(self):
        from types import SimpleNamespace

        for raw, want in ((None, 30), ("abc", 30), (0, 30), (-5, 1), (7, 7), (99999, 1440)):
            self.assertEqual(pose_cycle_minutes({"pose_cycle_minutes": raw}), want)
        self.assertEqual([fmt_minutes(m) for m in (5, 60, 90, 120)], ["5分", "1时", "90分", "2时"])

        # Changing the interval restarts the countdown instead of switching immediately
        cfg = {"pose_cycle_last_at": 1.0}
        pet = SimpleNamespace(app=SimpleNamespace(cfg=cfg), _set_cfg=lambda k, v: cfg.__setitem__(k, v))
        PetWindow._set_pose_interval(pet, 5)
        self.assertEqual(cfg["pose_cycle_minutes"], 5)
        self.assertGreater(cfg["pose_cycle_last_at"], 1000.0)

        # The old shuffle bag's unseen poses carry over with a high weight
        poses = [k for k, _lbl in POSE_CHOICES]
        cfg = {"pose_cycle_bag": ["tea", "wink"], "pose_cycle_misses": {}}
        pet = SimpleNamespace(
            app=SimpleNamespace(cfg=cfg), cutouts=dict.fromkeys(poses), jump=0.0, _gallery_win=None,
            _active_sprite_key=lambda: "chin", invalidate_cache=lambda: None,
        )
        with mock.patch("pet_window.save_config"):
            PetWindow._advance_pose_cycle(pet, now=5.0)
        self.assertNotIn("pose_cycle_bag", cfg)
        self.assertEqual(cfg["pose_cycle_misses"][cfg["idle_pose"]], 0)
        self.assertTrue({cfg["pose_cycle_misses"][p] for p in ("tea", "wink")} <= {0, 29})
        self.assertTrue(all(cfg["pose_cycle_misses"][p] in (0, 2) for p in poses if p not in ("tea", "wink")))

    def test_gallery_window_tabs_and_bubble_inline_labels(self):
        import tkinter as tk
        from types import SimpleNamespace
        from gallery_window import GalleryWindow

        root = tk.Tk()
        root.withdraw()
        cv = tk.Canvas(root, width=PetWindow.W, height=PetWindow.H)
        cutouts = load_cutouts(ASSETS_DIR)
        cfg = {
            "layout_style": "dock",
            "codex_color_theme": "mono",
            "idle_pose": "chin",
            "auto_mood": False,
            "pose_cycle_enabled": False,
            "ring_mode": "remaining",
        }
        quotas = make_demo_quotas()
        app = SimpleNamespace(cfg=cfg, demo_mode=False, last_updated=dt.datetime.now(), quotas=quotas)

        pw = SimpleNamespace(
            app=app,
            root=root,
            cv=cv,
            s=1.0,
            W=PetWindow.W,
            BW=PetWindow.BW,
            BH=PetWindow.BH,
            FONT=PetWindow.FONT,
            expanded=False,
            flash_text="",
            flash_until=0.0,
            _card_box=None,
            cutouts=cutouts,
            _active_sprite_key=lambda: cfg["idle_pose"],
            _set_cfg=lambda k, v: cfg.__setitem__(k, v),
            _set_gpt_theme=lambda t: cfg.__setitem__("codex_color_theme", t),
            _select_pose=lambda k: cfg.__setitem__("idle_pose", k),
            _toggle_pose_cycle=lambda: cfg.__setitem__("pose_cycle_enabled", not cfg["pose_cycle_enabled"]),
            _set_pose_interval=lambda m: cfg.__setitem__("pose_cycle_minutes", m),
            _ask_pose_interval=lambda: None,
            _pick_random_pose=lambda: cfg.__setitem__("idle_pose", "wink"),
            _toggle_auto_mood=lambda: cfg.__setitem__("auto_mood", not cfg["auto_mood"]),
            _set_claude_source=lambda s: cfg.__setitem__("claude_source", s),
            _toggle_bubble_mode=lambda: cfg.__setitem__("bubble_mode", "hover" if cfg.get("bubble_mode") == "always" else "always"),
            _toggle_cfg=lambda k: cfg.__setitem__(k, not bool(cfg.get(k, True))),
            apply_scale=lambda sc: cfg.__setitem__("pet_scale", sc),
            trigger_duang_test=lambda: None,
        )
        pw.P = lambda *c: PetWindow.P(pw, *c)
        pw._round_rect = lambda *a, **k: PetWindow._round_rect(pw, *a, **k)

        gw = GalleryWindow(pw)
        try:
            # Verify inline "5h ..." and "周 ..." bubble labels, 4 brand badge icons, and larger % font
            for svc in ("codex", "claude", "antigravity", "deepseek"):
                badge = render_service_badge_icon(svc, size_px=14)
                self.assertEqual((badge.mode, badge.size), ("RGB", (14, 14)))
                self.assertNotEqual(badge.tobytes(), bytes((20, 25, 38)) * (14 * 14))

            PetWindow._draw_card(pw, 1000.0, anim_p=1.0, anim_dir="open")
            texts = [cv.itemcget(it, "text") for it in cv.find_all() if cv.type(it) == "text"]
            badge_imgs = [it for it in cv.find_all() if cv.type(it) == "image"]
            self.assertEqual(len(badge_imgs), 4)
            self.assertNotIn("5h", texts)
            self.assertNotIn("周", texts)
            self.assertTrue(any(t.startswith("5h ") for t in texts))
            self.assertTrue(any(t.startswith("周 ") for t in texts))
            pct_fonts = [cv.itemcget(it, "font") for it in cv.find_all() if cv.type(it) == "text" and cv.itemcget(it, "text") == "55%"]
            self.assertTrue(pct_fonts and "20" in pct_fonts[0])
            # DeepSeek row: today's spend on the left, balance on the right, three digits each
            for t in ("¥0.50", "今日消耗", "¥40.1", "总余额"):
                self.assertIn(t, texts)

            # Expanded bubble includes DeepSeek spend details
            cv.delete("all")
            pw.expanded = True
            PetWindow._draw_card(pw, 1000.0, anim_p=1.0, anim_dir="open")
            exp_texts = [cv.itemcget(it, "text") for it in cv.find_all() if cv.type(it) == "text"]
            self.assertTrue(any("本周已花" in t for t in exp_texts))

            # Verify all 4 Control Center tabs ("overview", "layouts", "poses", "settings")
            gw.show(tab="overview")
            root.update_idletasks()
            self.assertTrue(gw.is_open)
            self.assertTrue(any(r[0] == "ov_ref_codex" for r in gw._regions))

            gw._switch_tab("layouts")
            gw.refresh()
            root.update_idletasks()
            layout_cards = [r for r in gw._regions if r[0].startswith("layout_")]
            self.assertEqual(len(layout_cards), 8)

            gw._switch_tab("poses")
            gw.refresh()
            root.update_idletasks()
            pose_cards = [r for r in gw._regions if r[0].startswith("pose_") and not r[0].startswith("pose_grp_")]
            self.assertEqual(len(pose_cards), 28)
            for grp_id, exp_prefix in (("deepseek", "pose_ds_"), ("claude", "pose_claude_"), ("gpt", "pose_gpt_")):
                grp_pill = next((r for r in gw._regions if r[0] == f"pose_grp_{grp_id}"), None)
                self.assertIsNotNone(grp_pill)
                grp_pill[5]()
                root.update_idletasks()
                grp_cards = [r for r in gw._regions if r[0].startswith("pose_") and not r[0].startswith("pose_grp_")]
                self.assertEqual(len(grp_cards), 4)
                self.assertTrue(all(r[0].startswith(exp_prefix) for r in grp_cards))
            all_pill = next((r for r in gw._regions if r[0] == "pose_grp_all"), None)
            self.assertIsNotNone(all_pill)
            all_pill[5]()
            root.update_idletasks()
            pose_cards = [r for r in gw._regions if r[0].startswith("pose_") and not r[0].startswith("pose_grp_")]
            self.assertEqual(len(pose_cards), 28)
            pose_cards[4][5]()
            self.assertEqual(cfg["idle_pose"], pose_cards[4][0].replace("pose_", ""))

            gw._switch_tab("settings")
            gw.refresh()
            root.update_idletasks()
            ref_60 = next((r for r in gw._regions if r[0] == "set_ref_60"), None)
            self.assertIsNotNone(ref_60)
            ref_60[5]()
            self.assertEqual(cfg["refresh_seconds"], 60)

            gw.close()
            root.update_idletasks()
            self.assertFalse(gw.is_open)
        finally:
            gw.close()
            root.destroy()

    def test_transient_error_grace_and_antigravity_no_timeout_fallback(self):
        import subprocess
        from unittest import mock
        from ai_quad_pet import merge_quota_update
        from providers import ServiceQuota, fetch_antigravity

        good = ServiceQuota(key="antigravity", name="Antigravity", ok=True, status="live", outer_pct=82.0, inner_pct=64.0, headline="5h 82% · 周 64%", source="agy CLI")
        err = ServiceQuota(key="antigravity", name="Antigravity", ok=False, status="error", error="agy usage 读取超时 (28s)", headline="读取失败")

        q1, s1 = merge_quota_update(good, err, 0, grace=2)
        self.assertTrue(q1.ok)
        self.assertEqual(q1.status, "partial")
        self.assertEqual(s1, 1)

        q2, s2 = merge_quota_update(q1, err, s1, grace=2)
        self.assertTrue(q2.ok)
        self.assertEqual(s2, 2)

        q3, s3 = merge_quota_update(q2, err, s2, grace=2)
        self.assertFalse(q3.ok)
        self.assertEqual(q3.status, "error")
        self.assertEqual(s3, 3)

        q_rec, s_rec = merge_quota_update(q3, good, s3, grace=2)
        self.assertTrue(q_rec.ok)
        self.assertEqual(q_rec.status, "live")
        self.assertEqual(s_rec, 0)

        # Transient status="offline" ("未找到 codex CLI") must also keep last live quota, while "unconfigured" applies immediately
        off = ServiceQuota(key="codex", name="Codex", ok=False, status="offline", error="未找到 codex CLI", headline="未检测到 Codex")
        q_off1, s_off1 = merge_quota_update(good, off, 0, grace=2)
        self.assertTrue(q_off1.ok)
        self.assertEqual(q_off1.status, "partial")
        self.assertEqual(s_off1, 1)
        unconf = ServiceQuota(key="codex", name="Codex", ok=False, status="unconfigured", headline="已关闭")
        q_unconf, _ = merge_quota_update(good, unconf, 0, grace=2)
        self.assertFalse(q_unconf.ok)
        self.assertEqual(q_unconf.status, "unconfigured")

        # find_codex_executable caches discovered path and avoids repeated PowerShell Appx spawns
        from providers import clear_executable_caches, find_codex_executable

        clear_executable_caches()
        with tempfile.TemporaryDirectory() as td:
            fake_exe = Path(td) / "codex.exe"
            fake_exe.write_bytes(b"")
            ps_calls = []

            def fake_ps(*a, **k):
                ps_calls.append(a)
                return mock.MagicMock(stdout=str(td) + "\n")

            with (
                mock.patch("providers.shutil.which", return_value=None),
                mock.patch("providers.glob.glob", return_value=[]),
                mock.patch.dict("os.environ", {"APPDATA": td + "_no", "LOCALAPPDATA": td + "_no", "ProgramFiles": td + "_no", "USERPROFILE": td + "_no", "CODEX_MAID_CODEX_PATH": ""}, clear=False),
                mock.patch("providers.subprocess.run", side_effect=fake_ps),
            ):
                p1 = find_codex_executable("")
                p2 = find_codex_executable("")
                self.assertEqual(p1, str(fake_exe))
                self.assertEqual(p2, str(fake_exe))
                self.assertEqual(len(ps_calls), 1)
        clear_executable_caches()

        # fetch_antigravity must stop immediately on primary timeout instead of running `-p /usage`
        calls = []

        def fake_run(cmd, **kwargs):
            calls.append(cmd)
            raise subprocess.TimeoutExpired(cmd=cmd, timeout=28)

        with mock.patch("providers.fetch_antigravity_local", return_value=None), \
                mock.patch("providers.find_antigravity_executable", return_value="C:\\fake\\agy.exe"), mock.patch("providers.subprocess.run", side_effect=fake_run):
            res = fetch_antigravity({"antigravity_enabled": True})
        self.assertFalse(res.ok)
        self.assertEqual(len(calls), 1)
        self.assertIn("28s", res.error)

    def test_network_outage_keeps_last_quota_with_age(self):
        import datetime as dt
        from ai_quad_pet import merge_quota_update
        from providers import ServiceQuota

        t0 = dt.datetime(2026, 12, 17, 22, 0, tzinfo=dt.timezone.utc)
        good = ServiceQuota(key="deepseek", name="DeepSeek", ok=True, status="live", headline="¥35.03",
                            details=["日余 ¥1.99/2"], updated_at=t0)
        net = ServiceQuota(key="deepseek", name="DeepSeek", ok=False, status="error", headline="读取失败",
                           error="('Connection aborted.', ConnectionResetError(10054))")
        q, streak = good, 0
        for _ in range(5):  # well past the 2-poll grace
            q, streak = merge_quota_update(q, net, streak, now=t0 + dt.timedelta(minutes=10))
        self.assertTrue(q.ok)
        self.assertEqual(q.headline, "¥35.03")
        self.assertEqual(q.details[0], "网络异常 · 显示 10 分钟前的数据")
        self.assertEqual(q.details.count("日余 ¥1.99/2"), 1)
        # too old: surface the failure
        q_old, _ = merge_quota_update(q, net, streak, now=t0 + dt.timedelta(minutes=31))
        self.assertFalse(q_old.ok)
        # a real (non-network) error still surfaces after the short grace
        bad_key = ServiceQuota(key="deepseek", name="DeepSeek", ok=False, status="error", headline="读取失败",
                               error="DeepSeek API Key 无效 (401)")
        q2, s2 = good, 0
        for _ in range(3):
            q2, s2 = merge_quota_update(q2, bad_key, s2, now=t0 + dt.timedelta(minutes=1))
        self.assertFalse(q2.ok)

    def test_missing_ca_bundle_message_and_log_redaction(self):
        import providers

        raw = "Could not find a suitable TLS CA certificate bundle, invalid path: C:/x/cacert.pem"
        self.assertEqual(providers.friendly_error(raw), "程序运行文件缺失，请重启桌宠")
        masked = providers.redact_secrets("Invalid header value b'Bearer sk-abc123' and sk-zzz999")
        self.assertNotIn("abc123", masked)
        self.assertNotIn("zzz999", masked)

    def test_clean_stale_runtime_dirs_only_touches_own_folder(self):
        import os
        from win_utils import clean_stale_runtime_dirs

        with tempfile.TemporaryDirectory() as td:
            for root, expected in ((Path(td) / "AIQuadPet" / "runtime", 1), (Path(td) / "Temp", 0)):
                own, stale, fresh, other = (root / n for n in ("_MEI1", "_MEI2", "_MEI3", "keep"))
                for d in (own, stale, fresh, other):
                    d.mkdir(parents=True)
                    (d / "f").write_text("x")
                for d in (own, stale, other):
                    os.utime(d, (1, 1))
                self.assertEqual(clean_stale_runtime_dirs(str(own)), expected)
                self.assertEqual(stale.exists(), expected == 0)
                self.assertTrue(own.exists() and fresh.exists() and other.exists())

    def test_friendly_error_and_http_retry_after_dropped_connection(self):
        import requests
        import providers

        self.assertEqual(providers.friendly_error("Error: Eligibility check failed"), "网络连接失败，稍后自动重试")
        self.assertEqual(providers.friendly_error("DeepSeek API Key 无效 (401)"), "DeepSeek API Key 无效 (401)")

        calls = []

        class FakeSession:
            def get(self, url, **kw):
                calls.append(self)
                if len(calls) == 1:
                    raise requests.ConnectionError("('Connection aborted.', RemoteDisconnected())")
                return mock.Mock(status_code=200, text="{}")

        providers._HTTP_LOCAL.session = None
        with mock.patch("requests.Session", FakeSession):
            code, _ = providers._http_get("https://example.invalid", {})
        self.assertEqual(code, 200)
        self.assertEqual(len(calls), 2)
        self.assertIsNot(calls[0], calls[1])  # retried on a fresh session
        providers._HTTP_LOCAL.session = None

    def test_codex_cli_hang_is_killed_at_deadline(self):
        import time
        import providers

        # A CLI that never prints anything: without the watchdog readline() would block forever.
        hang = [sys.executable, "-c", "import time; time.sleep(30)"]
        real_popen = providers.subprocess.Popen

        def fake_popen(cmd, **kw):
            return real_popen(hang, **kw)

        with mock.patch.object(providers.subprocess, "Popen", side_effect=fake_popen):
            t0 = time.monotonic()
            with self.assertRaises(providers.ProviderError):
                providers._fetch_codex_via_cli("codex.exe", timeout=1.5)
            self.assertLess(time.monotonic() - t0, 8.0)

    def test_running_blocker_uses_process_snapshot(self):
        from win_utils import running_blocker, running_exe_names

        if not sys.platform.startswith("win"):
            self.skipTest("Windows only")
        names = running_exe_names()
        me = Path(sys.executable).name.lower()
        self.assertIn(me, names)
        self.assertEqual(running_blocker([me.upper(), "definitely-not-running.exe"]), me)
        self.assertIsNone(running_blocker(["definitely-not-running.exe"]))
        self.assertIsNone(running_blocker([]))

    def test_poll_loop_slow_provider_does_not_block_others_and_single_poller(self):
        import threading
        import time
        from types import SimpleNamespace

        import ai_quad_pet
        from providers import ServiceQuota

        calls: dict[str, int] = {"codex": 0, "claude": 0, "antigravity": 0, "deepseek": 0}
        release_slow = threading.Event()

        def make_fetch(key, slow=False):
            def fetch(_cfg):
                calls[key] += 1
                if slow:
                    release_slow.wait(10)
                return ServiceQuota(key=key, name=key, ok=True, status="live", outer_pct=50.0, inner_pct=50.0, headline="ok")
            return fetch

        app = SimpleNamespace(
            cfg={"refresh_seconds": 30, "claude_refresh_seconds": 120},
            demo_mode=False, q=__import__("queue").Queue(),
            stop_event=threading.Event(), refresh_event=threading.Event(),
            quotas={}, _last_logged={}, _next_poll={k: 0.0 for k in calls},
        )
        app._next_reset_wakeup = lambda key, d: 0.3  # re-poll fast so we can count rounds
        app._finish_poll = lambda key, fut: ai_quad_pet.App._finish_poll(app, key, fut)
        app.poll_loop = lambda: ai_quad_pet.App.poll_loop(app)
        app._ensure_poller = lambda: ai_quad_pet.App._ensure_poller(app)

        patches = [
            mock.patch.object(ai_quad_pet, "fetch_codex", make_fetch("codex")),
            mock.patch.object(ai_quad_pet, "fetch_claude", make_fetch("claude")),
            mock.patch.object(ai_quad_pet, "fetch_antigravity", make_fetch("antigravity", slow=True)),
            mock.patch.object(ai_quad_pet, "fetch_deepseek", make_fetch("deepseek")),
        ]
        for p in patches:
            p.start()
        try:
            app._ensure_poller()
            first = app._poll_thread
            app._ensure_poller()
            self.assertIs(app._poll_thread, first)  # no second poll thread
            time.sleep(1.5)
            # While antigravity is stuck, the others keep polling on their own schedule.
            self.assertEqual(calls["antigravity"], 1)
            self.assertGreaterEqual(calls["codex"], 3)
            self.assertGreaterEqual(calls["deepseek"], 3)
        finally:
            release_slow.set()
            app.stop_event.set()
            app.refresh_event.set()
            for p in patches:
                p.stop()
            app._poll_thread.join(5)


if __name__ == "__main__":
    unittest.main()
