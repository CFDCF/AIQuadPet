# -*- coding: utf-8 -*-
"""Quota and balance data providers for Codex, Claude, Antigravity, and DeepSeek.

Security rules:
- Never open Codex auth.json directly.
- Never print or log access tokens, sessionKey cookies, API keys, or local control tokens.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import datetime as dt
import glob
import json
import logging
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import threading
import time
from typing import Any

from config_store import CLAUDE_QUOTA_CACHE_PATH, DEEPSEEK_TRACKER_PATH

log = logging.getLogger("ai_quad_pet")

CREATE_NO_WINDOW = 0x08000000
CHROME_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
)
CLAUDE_OAUTH_URL = "https://api.anthropic.com/api/oauth/usage"
DEEPSEEK_BALANCE_URL = "https://api.deepseek.com/user/balance"

SERVICE_ORDER = ("codex", "claude", "antigravity", "deepseek")
SERVICE_NAMES = {
    "codex": "Codex",
    "claude": "Claude",
    "antigravity": "Antigravity",
    "deepseek": "DeepSeek",
}


class ProviderError(Exception):
    """Readable non-secret error raised by a provider."""


@dataclass
class ServiceQuota:
    """Normalized quota / balance snapshot for one AI provider."""

    key: str
    name: str
    ok: bool = False
    status: str = "offline"  # "live" | "offline" | "unconfigured" | "error" | "demo"
    source: str = ""
    error: str = ""
    outer_pct: float | None = None   # 0..100 remaining (5h额度 / 日余额比例)
    inner_pct: float | None = None   # 0..100 remaining (周额度 / 周余额比例)
    outer_label: str = "5h"
    inner_label: str = "周"
    outer_reset: dt.datetime | None = None
    inner_reset: dt.datetime | None = None
    headline: str = "等待刷新…"
    details: list[str] = field(default_factory=list)
    updated_at: dt.datetime | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def min_pct(self) -> float | None:
        vals = [v for v in (self.outer_pct, self.inner_pct) if v is not None]
        return min(vals) if vals else None


def clamp_pct(value: Any) -> float | None:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if num != num:  # NaN
        return None
    return max(0.0, min(100.0, num))


def parse_time(value: Any) -> dt.datetime | None:
    """Parse ISO string or Unix timestamp (seconds/milliseconds) to UTC datetime."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        ts = float(value)
        if ts <= 0:
            return None
        if ts > 1e12:
            ts /= 1000.0
        try:
            t = dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc)
            return t if t.year >= 2000 else None
        except (OverflowError, OSError, ValueError):
            return None
    try:
        s = str(value).strip()
        if not s:
            return None
        t = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        if t.tzinfo is None:
            t = t.replace(tzinfo=dt.timezone.utc)
        return t if t.year >= 2000 else None
    except ValueError:
        return None


def fmt_reset_hm(t: dt.datetime | None, now: dt.datetime | None = None) -> str:
    """Format local HH:mm reset clock (infer now+5h if unset/expired)."""
    cur = now or dt.datetime.now(dt.timezone.utc)
    if not t or t <= cur:
        t = cur + dt.timedelta(hours=5)
    return t.astimezone().strftime("%H:%M")


def fmt_reset_mdhm(t: dt.datetime | None) -> str:
    """Format local MM/DD HH:mm reset clock."""
    if not t:
        return "--:--"
    return t.astimezone().strftime("%m/%d %H:%M")


def fmt_countdown(
    t: dt.datetime | None,
    with_days: bool = True,
    fallback_days: int | None = None,
    now: dt.datetime | None = None,
) -> str:
    """Format remaining countdown until reset (optionally infer now+fallback_days if unset/expired)."""
    cur = now or dt.datetime.now(dt.timezone.utc)
    if not t or t <= cur:
        if fallback_days is not None:
            t = cur + dt.timedelta(days=fallback_days)
        elif not t:
            return "--"
    secs = max(0, int((t - cur).total_seconds()))
    if secs <= 60:
        return "即将重置"
    mins = secs // 60
    hours, rem_m = divmod(mins, 60)
    if with_days and hours >= 24:
        days, rem_h = divmod(hours, 24)
        return f"{days}天{rem_h}时{rem_m:02d}分"
    if hours > 0:
        return f"{hours}时{rem_m:02d}分"
    return f"{max(1, rem_m)}分"


def fmt_money3(value: float, symbol: str = "¥") -> str:
    """Money in three digits (0.01 / 1.23 / 34.6 / 128), so both bubble columns stay equally wide."""
    v = max(0.0, float(value))
    digits = 2 if v < 9.995 else (1 if v < 99.95 else 0)
    return f"{symbol}{v:.{digits}f}"


_NETWORK_ERROR_HINTS = (
    "connection aborted", "connectionerror", "connection reset", "remotedisconnected", "max retries",
    "timed out", "timeout", "nameresolution", "getaddrinfo", "proxyerror", "sslerror", "eligibility check",
    "network", "econnreset", "etimedout", "enotfound",
)


def is_account_verification_error(text: str) -> bool:
    """Google wants the user to verify the account; agy also words outages as "eligibility check failed"."""
    low = str(text or "").lower()
    return "not eligible for antigravity" in low or "verify your account" in low


def is_network_error(text: str) -> bool:
    if is_account_verification_error(text):
        return False
    low = str(text or "").lower()
    return any(h in low for h in _NETWORK_ERROR_HINTS)


def redact_secrets(text: str) -> str:
    """Mask API keys / bearer tokens before an error message is logged."""
    return re.sub(r"(?i)(bearer\s+|sk-)[\w.\-]+", r"\1***", str(text or ""))


def friendly_error(text: str) -> str:
    """Short Chinese message for the bubble; raw text stays in the log / second detail line."""
    if "ca certificate bundle" in str(text or "").lower():
        return "程序运行文件缺失，请重启桌宠"
    if is_account_verification_error(text):
        return "CLI 需验证账号，请打开 Antigravity"
    if is_network_error(text):
        return "网络连接失败，稍后自动重试"
    return str(text or "读取失败").strip()[:80]


_HTTP_LOCAL = threading.local()


def _session():
    """Per-thread requests.Session, so repeated polls reuse the TLS connection."""
    sess = getattr(_HTTP_LOCAL, "session", None)
    if sess is None:
        import requests

        sess = requests.Session()
        _HTTP_LOCAL.session = sess
    return sess


def _http_get_with_headers(url: str, headers: dict, timeout: int = 20) -> tuple[int, str, dict[str, str]]:
    resp = _session().get(url, headers=headers, timeout=timeout, allow_redirects=False)
    lower_hdrs = {str(k).lower(): str(v) for k, v in resp.headers.items()}
    return resp.status_code, resp.text, lower_hdrs


def _http_get(url: str, headers: dict, browser_like: bool = False, timeout: int = 20) -> tuple[int, str]:
    if browser_like:
        try:
            from curl_cffi import requests as creq  # type: ignore

            resp = creq.get(url, headers=headers, timeout=timeout, impersonate="chrome")
            return resp.status_code, resp.text
        except ImportError:
            pass
    import requests

    try:
        resp = _session().get(url, headers=headers, timeout=timeout)
    except requests.ConnectionError:
        # A proxy / VPN restart kills pooled keep-alive sockets: drop the pool and retry once.
        _HTTP_LOCAL.session = None
        resp = _session().get(url, headers=headers, timeout=timeout)
    return resp.status_code, resp.text


# ------------------------------------------------------------------ Codex


_CODEX_EXE_CACHE: str | None = None
_AGY_EXE_CACHE: str | None = None


def clear_executable_caches() -> None:
    """Reset cached CLI executable paths (mainly for testing)."""
    global _CODEX_EXE_CACHE, _AGY_EXE_CACHE
    _CODEX_EXE_CACHE = None
    _AGY_EXE_CACHE = None


def find_codex_executable(explicit: str = "") -> str | None:
    """Discover codex.exe / codex.cmd on Windows without scanning user secrets."""
    global _CODEX_EXE_CACHE
    candidates: list[str] = []
    for raw in (explicit, os.environ.get("CODEX_MAID_CODEX_PATH", "")):
        if raw and Path(raw).is_file():
            return str(Path(raw))

    if _CODEX_EXE_CACHE and Path(_CODEX_EXE_CACHE).is_file():
        return _CODEX_EXE_CACHE

    which = shutil.which("codex")
    if which:
        _CODEX_EXE_CACHE = which
        return which

    appdata = os.environ.get("APPDATA", "")
    localapp = os.environ.get("LOCALAPPDATA", "")
    progfiles = os.environ.get("ProgramFiles", r"C:\Program Files")
    userprofile = os.environ.get("USERPROFILE", str(Path.home()))

    candidates.extend([
        os.path.join(appdata, "npm", "codex.cmd"),
        os.path.join(appdata, "npm", "codex.exe"),
        os.path.join(userprofile, ".local", "bin", "codex.exe"),
        os.path.join(localapp, "Programs", "Codex", "codex.exe"),
        os.path.join(localapp, "Programs", "OpenAI Codex", "codex.exe"),
    ])

    for pattern in (
        os.path.join(userprofile, ".vscode", "extensions", "openai.chatgpt-*", "bin", "windows-*", "codex.exe"),
        os.path.join(localapp, "Microsoft", "WindowsApps", "OpenAI.Codex_*", "*.exe"),
        os.path.join(progfiles, "WindowsApps", "OpenAI.Codex_*", "app", "resources", "codex.exe"),
        os.path.join(progfiles, "WindowsApps", "OpenAI.Codex_*", "resources", "codex.exe"),
        os.path.join(progfiles, "WindowsApps", "OpenAI.Codex_*", "codex.exe"),
    ):
        for hit in sorted(glob.glob(pattern), reverse=True):
            if os.path.basename(hit).lower() in ("codex.exe", "codex"):
                candidates.append(hit)

    for cand in candidates:
        if cand and Path(cand).is_file():
            _CODEX_EXE_CACHE = cand
            return cand

    # Check Windows Store Appx install location for Codex desktop app
    try:
        ps = (
            "Get-AppxPackage -Name '*Codex*' -ErrorAction SilentlyContinue | "
            "ForEach-Object { if ($_.InstallLocation) { $_.InstallLocation } }"
        )
        res = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=12, creationflags=CREATE_NO_WINDOW,
        )
        for line in res.stdout.splitlines():
            loc = line.strip()
            if not loc:
                continue
            for sub in ("codex.exe", os.path.join("app", "resources", "codex.exe"), os.path.join("resources", "codex.exe")):
                p = Path(loc) / sub
                if p.is_file():
                    _CODEX_EXE_CACHE = str(p)
                    return _CODEX_EXE_CACHE
    except Exception:  # noqa: BLE001
        pass
    return None


def _pick_codex_windows(bucket: dict) -> tuple[dict | None, dict | None]:
    """Match 5h (300m) and weekly (10080m) windows regardless of array/field order."""
    windows = [w for w in (bucket.get("primary"), bucket.get("secondary")) if isinstance(w, dict)]
    five = next((w for w in windows if w.get("windowDurationMins") == 300), None)
    week = next((w for w in windows if w.get("windowDurationMins") == 10080), None)
    if five is None and len(windows) >= 1:
        five = windows[0]
    if week is None and len(windows) >= 2:
        week = windows[1] if windows[1] is not five else windows[0]
    return five, week


def _window_remaining(win: dict | None) -> tuple[float | None, dt.datetime | None]:
    if not isinstance(win, dict):
        return None, None
    rem = clamp_pct(win.get("remainingPercent"))
    if rem is None:
        used = clamp_pct(win.get("usedPercent"))
        rem = None if used is None else max(0.0, min(100.0, 100.0 - used))
    reset = parse_time(win.get("resetsAt"))
    return rem, reset


def parse_codex_rate_limits(result: dict, source: str = "Codex CLI") -> ServiceQuota:
    """Normalize either app-server `account/rateLimits/read` or widget `/status` buckets."""
    now = dt.datetime.now(dt.timezone.utc)
    buckets: list[dict] = []
    if isinstance(result.get("buckets"), list):
        buckets = [b for b in result["buckets"] if isinstance(b, dict)]
    elif isinstance(result.get("rateLimitsByLimitId"), dict):
        buckets = [v for v in result["rateLimitsByLimitId"].values() if isinstance(v, dict)]
    elif isinstance(result.get("rateLimits"), dict):
        buckets = [result["rateLimits"]]

    if not buckets:
        raise ProviderError("Codex 未返回额度窗口")

    primary_bucket = next(
        (b for b in buckets if "codex" in str(b.get("limitId") or b.get("id") or b.get("name") or "").lower()),
        buckets[0],
    )
    five_win, week_win = _pick_codex_windows(primary_bucket)
    five_rem, five_reset = _window_remaining(five_win)
    week_rem, week_reset = _window_remaining(week_win)

    parts = []
    if five_rem is not None:
        parts.append(f"5h {five_rem:.0f}%")
    if week_rem is not None:
        parts.append(f"周 {week_rem:.0f}%")

    details: list[str] = []
    if five_rem is not None:
        details.append(f"5h 剩余 {five_rem:.0f}% · 重置 {fmt_reset_hm(five_reset)}")
    if week_rem is not None:
        details.append(f"周 剩余 {week_rem:.0f}% · 重置 {fmt_reset_mdhm(week_reset)}")
    for b in buckets[1:]:
        b_name = str(b.get("name") or b.get("limitName") or b.get("id") or "附加")
        bf, bw = _pick_codex_windows(b)
        bf_rem, _ = _window_remaining(bf)
        bw_rem, _ = _window_remaining(bw)
        sub = " / ".join(
            x for x in (
                f"5h {bf_rem:.0f}%" if bf_rem is not None else "",
                f"周 {bw_rem:.0f}%" if bw_rem is not None else "",
            ) if x
        )
        if sub:
            details.append(f"{b_name}: {sub}")

    return ServiceQuota(
        key="codex",
        name="Codex",
        ok=True,
        status="live",
        source=source,
        outer_pct=five_rem if five_rem is not None else week_rem,
        inner_pct=week_rem,
        outer_label="5h",
        inner_label="周",
        outer_reset=five_reset,
        inner_reset=week_reset,
        headline=" · ".join(parts) or "已连接",
        details=details,
        updated_at=now,
    )


def _fetch_codex_via_cli(exe: str, timeout: float = 15.0) -> dict:
    cmd = [exe, "app-server", "--listen", "stdio://", "-c", "analytics.enabled=false"]
    if exe.lower().endswith((".cmd", ".bat")):
        cmd = ["cmd.exe", "/c", *cmd]
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        creationflags=CREATE_NO_WINDOW,
    )
    # readline() blocks, so the deadline checks below cannot fire if the CLI hangs without
    # printing anything. Killing the process at the deadline unblocks readline with EOF.
    watchdog = threading.Timer(timeout, proc.kill)
    watchdog.daemon = True
    watchdog.start()
    try:
        assert proc.stdin is not None and proc.stdout is not None
        req1 = {"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "ai_quad_pet", "title": "AI Quad Pet", "version": "1.0.0"}}}
        req2 = {"method": "initialized", "params": {}}
        req3 = {"id": 2, "method": "account/rateLimits/read", "params": {}}
        proc.stdin.write(json.dumps(req1) + "\n")
        proc.stdin.flush()

        deadline = time.monotonic() + timeout
        init_ok = False
        while time.monotonic() < deadline:
            line = proc.stdout.readline()
            if not line:
                break
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            if msg.get("id") == 1:
                if msg.get("error"):
                    raise ProviderError(msg["error"].get("message") or "Codex 初始化失败")
                init_ok = True
                break
        if not init_ok:
            raise ProviderError("Codex CLI 初始化超时")

        proc.stdin.write(json.dumps(req2) + "\n")
        proc.stdin.write(json.dumps(req3) + "\n")
        proc.stdin.flush()

        while time.monotonic() < deadline:
            line = proc.stdout.readline()
            if not line:
                break
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            if msg.get("id") == 2:
                if msg.get("error"):
                    raise ProviderError(msg["error"].get("message") or "Codex 额度读取失败")
                return msg.get("result") or {}
        raise ProviderError("读取 Codex 额度超时")
    finally:
        watchdog.cancel()
        try:
            proc.kill()
        except Exception:  # noqa: BLE001
            pass
        # Reap the process and close the pipes so a poll every 30 s doesn't leak handles.
        try:
            proc.communicate(timeout=3)
        except Exception:  # noqa: BLE001
            pass


def _fetch_codex_via_local_widget() -> dict | None:
    """Read-only local fallback from ~/.codex-maid-widget/control.json if running."""
    ctrl_path = Path.home() / ".codex-maid-widget" / "control.json"
    if not ctrl_path.is_file():
        return None
    try:
        ctrl = json.loads(ctrl_path.read_text(encoding="utf-8-sig"))
        port = int(ctrl["port"])
        token = str(ctrl["token"])
    except Exception:  # noqa: BLE001
        return None
    try:
        code, body = _http_get(
            f"http://127.0.0.1:{port}/status",
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            timeout=4,
        )
        if code == 200:
            data = json.loads(body)
            if isinstance(data, dict) and data.get("buckets"):
                return data
    except Exception:  # noqa: BLE001
        return None
    return None


def fetch_codex(cfg: dict) -> ServiceQuota:
    if not cfg.get("codex_enabled", True):
        return ServiceQuota(key="codex", name="Codex", status="unconfigured", headline="已关闭")

    errors: list[str] = []
    exe = find_codex_executable(str(cfg.get("codex_path") or ""))
    if exe:
        try:
            res = _fetch_codex_via_cli(exe)
            return parse_codex_rate_limits(res, source="Codex CLI")
        except Exception as exc:  # noqa: BLE001
            errors.append(str(exc))
    else:
        errors.append("未找到 codex CLI")

    if cfg.get("codex_fallback_local_widget", True):
        widget_data = _fetch_codex_via_local_widget()
        if widget_data:
            return parse_codex_rate_limits(widget_data, source="Codex Widget")

    return ServiceQuota(
        key="codex",
        name="Codex",
        ok=False,
        status="offline",
        error=errors[0] if errors else "无法连接 Codex",
        headline="未检测到 Codex",
        details=["可在 config.json 配置 codex_path，或保持 Codex Maid Widget 运行。"],
        updated_at=dt.datetime.now(dt.timezone.utc),
    )


# ------------------------------------------------------------------ Claude


def claude_cred_path() -> Path:
    base = os.environ.get("CLAUDE_CONFIG_DIR")
    return (Path(base) if base else Path.home() / ".claude") / ".credentials.json"


def parse_claude_usage(data: dict, source: str = "Claude Code") -> ServiceQuota:
    """Normalize Claude OAuth/Web usage into remaining % (100 - utilization)."""
    now = dt.datetime.now(dt.timezone.utc)
    five_used, five_reset = None, None
    week_used, week_reset = None, None
    extras: list[str] = []

    if isinstance(data.get("five_hour"), dict) and data["five_hour"].get("utilization") is not None:
        five_used = clamp_pct(data["five_hour"]["utilization"])
        five_reset = parse_time(data["five_hour"].get("resets_at"))
    elif "five_hour" in data:
        five_used = 0.0

    if isinstance(data.get("seven_day"), dict) and data["seven_day"].get("utilization") is not None:
        week_used = clamp_pct(data["seven_day"]["utilization"])
        week_reset = parse_time(data["seven_day"].get("resets_at"))

    for key, label in (("seven_day_sonnet", "Sonnet 周"), ("seven_day_opus", "Opus 周")):
        obj = data.get(key)
        if isinstance(obj, dict) and obj.get("utilization") is not None:
            u = clamp_pct(obj["utilization"])
            if u is not None:
                extras.append(f"{label} 剩余 {100.0 - u:.0f}%")

    if five_used is None and week_used is None and isinstance(data.get("limits"), list):
        for lim in data["limits"]:
            if not isinstance(lim, dict):
                continue
            p = clamp_pct(lim.get("percent", lim.get("utilization")))
            if p is None:
                continue
            kind = str(lim.get("kind") or "")
            if "five" in kind or "5" in kind:
                five_used = p
                five_reset = parse_time(lim.get("resets_at"))
            elif "seven" in kind or "week" in kind:
                week_used = p
                week_reset = parse_time(lim.get("resets_at"))

    if five_used is None and week_used is None:
        raise ProviderError("Claude 接口未返回额度字段")

    five_rem = None if five_used is None else max(0.0, min(100.0, 100.0 - five_used))
    week_rem = None if week_used is None else max(0.0, min(100.0, 100.0 - week_used))

    parts = []
    if five_rem is not None:
        parts.append(f"5h {five_rem:.0f}%")
    if week_rem is not None:
        parts.append(f"周 {week_rem:.0f}%")

    details = []
    if five_rem is not None:
        details.append(f"5h 剩余 {five_rem:.0f}% · 重置 {fmt_reset_hm(five_reset)}")
    if week_rem is not None:
        details.append(f"周 剩余 {week_rem:.0f}% · 剩余 {fmt_countdown(week_reset, with_days=True)}")
    details.extend(extras)

    return ServiceQuota(
        key="claude",
        name="Claude",
        ok=True,
        status="live",
        source=source,
        outer_pct=five_rem if five_rem is not None else week_rem,
        inner_pct=week_rem,
        outer_label="5h",
        inner_label="周",
        outer_reset=five_reset,
        inner_reset=week_reset,
        headline=" · ".join(parts),
        details=details,
        updated_at=now,
    )


def fetch_claude(cfg: dict) -> ServiceQuota:
    if not cfg.get("claude_enabled", True):
        return ServiceQuota(key="claude", name="Claude", status="unconfigured", headline="已关闭")

    from claude_brimdeck import fetch_claude_brimdeck

    return fetch_claude_brimdeck(
        cfg,
        http_get_fn=_http_get_with_headers,
        parse_usage_fn=parse_claude_usage,
        cache_path=CLAUDE_QUOTA_CACHE_PATH,
    )


# ------------------------------------------------------------------ Antigravity


def find_antigravity_executable(explicit: str = "") -> str | None:
    global _AGY_EXE_CACHE
    if explicit and Path(explicit).is_file():
        return str(Path(explicit))
    if _AGY_EXE_CACHE and Path(_AGY_EXE_CACHE).is_file():
        return _AGY_EXE_CACHE
    which = shutil.which("agy")
    if which:
        _AGY_EXE_CACHE = which
        return which
    localapp = os.environ.get("LOCALAPPDATA", "")
    for pat in (
        os.path.join(localapp, "Microsoft", "WinGet", "Packages", "Google.AntigravityCLI*", "agy.exe"),
        os.path.join(localapp, "Programs", "Antigravity*", "agy.exe"),
    ):
        hits = sorted(glob.glob(pat), reverse=True)
        if hits:
            _AGY_EXE_CACHE = hits[0]
            return _AGY_EXE_CACHE
    return None


def _extract_json_objects(raw_text: str) -> list[dict]:
    """Extract all top-level JSON objects from single-line, multi-line, or NDJSON output."""
    objs: list[dict] = []
    text = raw_text.strip()
    if not text:
        return objs
    dec = json.JSONDecoder()
    idx = 0
    n = len(text)
    while idx < n:
        pos = text.find("{", idx)
        if pos < 0:
            break
        try:
            obj, end = dec.raw_decode(text, pos)
            if isinstance(obj, dict):
                objs.append(obj)
            idx = max(pos + 1, end)
        except json.JSONDecodeError:
            idx = pos + 1
    return objs


def _is_gemini_group(grp: dict) -> bool:
    blob = " ".join(
        str(grp.get(k) or "") for k in ("groupId", "id", "displayName", "name", "description")
    ).lower()
    return "gemini" in blob


def _is_non_gemini_group(grp: dict) -> bool:
    blob = " ".join(
        str(grp.get(k) or "") for k in ("groupId", "id", "displayName", "name", "description")
    ).lower()
    return any(tok in blob for tok in ("claude", "gpt", "3p", "third"))


def parse_antigravity_json(raw_text: str, source: str = "agy CLI") -> ServiceQuota:
    """Parse `agy usage --json` (Gemini-only: outer = 5h, inner = weekly)."""
    now = dt.datetime.now(dt.timezone.utc)
    objs = _extract_json_objects(raw_text)
    if not objs:
        raise ProviderError("Antigravity 未返回有效 JSON")

    groups: list[dict] = []
    direct_buckets: list[dict] = []
    for obj in reversed(objs):
        if isinstance(obj.get("response"), dict):
            obj = obj["response"]  # local service wraps the summary
        cmd_data = (obj.get("command") or {}).get("data") if isinstance(obj.get("command"), dict) else None
        data = obj.get("data") if isinstance(obj.get("data"), dict) else None
        for container in (cmd_data, data, obj):
            if not isinstance(container, dict):
                continue
            if isinstance(container.get("groups"), list) and container["groups"]:
                groups = [g for g in container["groups"] if isinstance(g, dict)]
                break
            if isinstance(container.get("buckets"), list) and container["buckets"]:
                direct_buckets = [b for b in container["buckets"] if isinstance(b, dict)]
                break
        if groups or direct_buckets:
            break

    all_buckets: list[dict] = []
    if groups:
        gemini_groups = [g for g in groups if _is_gemini_group(g)]
        if not gemini_groups:
            gemini_groups = [g for g in groups if not _is_non_gemini_group(g)]
        target_group = gemini_groups[0] if gemini_groups else groups[0]
        all_buckets = [b for b in (target_group.get("buckets") or []) if isinstance(b, dict)]
    elif direct_buckets:
        gem_direct = [
            b for b in direct_buckets
            if "gemini" in str(b.get("bucketId") or b.get("id") or b.get("group_name") or b.get("label") or "").lower()
        ]
        all_buckets = gem_direct or direct_buckets

    if not all_buckets:
        raise ProviderError("Antigravity 未返回 Gemini 额度数据")

    parsed_items: list[tuple[str, str, float, dt.datetime | None]] = []
    for b in all_buckets:
        bid = str(b.get("bucketId") or b.get("id") or b.get("label") or "gemini")
        win = str(b.get("window") or b.get("period") or "").lower()
        frac = b.get("remainingFraction")
        if frac is None:
            frac = b.get("remaining_fraction")
        if frac is not None:
            try:
                pct = max(0.0, min(100.0, float(frac) * 100.0))
            except (TypeError, ValueError):
                continue
        else:
            pct = clamp_pct(b.get("remainingPercent", b.get("remaining_percent")))
            if pct is None:
                continue
        reset = parse_time(b.get("resetTime") or b.get("reset_time") or b.get("resetsAt") or b.get("resets_at"))
        parsed_items.append((bid, win, pct, reset))

    if not parsed_items:
        raise ProviderError("无法解析 Antigravity Gemini 剩余比例")

    five_item = next(
        (it for it in parsed_items if any(t in (it[1] + " " + it[0].lower()) for t in ("5h", "five", "hour", "short", "primary"))),
        None,
    )
    week_item = next(
        (it for it in parsed_items if it is not five_item and any(t in (it[1] + " " + it[0].lower()) for t in ("week", "7d", "seven", "long", "secondary"))),
        None,
    )
    if five_item is None and len(parsed_items) >= 2:
        # Sooner reset (or first) = 5h, later = weekly
        ordered = sorted(parsed_items, key=lambda it: (it[3] is None, it[3].timestamp() if it[3] else 0.0))
        five_item = ordered[0]
        week_item = week_item or ordered[1]
    elif five_item is None:
        five_item = parsed_items[0]
    if week_item is None and len(parsed_items) >= 2:
        week_item = next((it for it in parsed_items if it is not five_item), None)

    five_pct, five_reset = five_item[2], five_item[3]
    week_pct, week_reset = (week_item[2], week_item[3]) if week_item else (None, None)

    headline = f"5h {five_pct:.0f}%"
    if week_pct is not None:
        headline += f" · 周 {week_pct:.0f}%"

    details = [f"Gemini 5h 剩余 {five_pct:.0f}% · 重置 {fmt_reset_hm(five_reset)}"]
    if week_pct is not None:
        details.append(f"Gemini 周 剩余 {week_pct:.0f}% · 剩余 {fmt_countdown(week_reset, with_days=True)}")

    return ServiceQuota(
        key="antigravity",
        name="Antigravity",
        ok=True,
        status="live",
        source=source,
        outer_pct=five_pct,
        inner_pct=week_pct,
        outer_label="5h",
        inner_label="周",
        outer_reset=five_reset,
        inner_reset=week_reset,
        headline=headline,
        details=details,
        updated_at=now,
    )


def antigravity_local_endpoints(folder: Path | None = None) -> list[tuple[str, str]]:
    """Find running Antigravity app/IDE services as (base_url, token).

    Each service writes ~/.gemini/antigravity/daemon/hub_<port>.json. Files of ended services stay
    behind, so one is used only while its own process still listens on the port it names; the token
    is therefore never sent to an unrelated program.
    """
    from win_utils import listening_tcp_ports

    folder = folder or Path.home() / ".gemini" / "antigravity" / "daemon"
    found: list[tuple[str, str]] = []
    for path in folder.glob("hub_*.json"):
        try:
            info = json.loads(path.read_text(encoding="utf-8-sig"))
            pid, token = int(info["pid"]), str(info["csrfToken"])
            ports = {s: int(info.get(f"{s}Port") or 0) for s in ("http", "https")}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
        if pid <= 0 or not token:
            continue
        open_ports = listening_tcp_ports(pid)
        found += [(f"{s}://127.0.0.1:{p}", token) for s, p in ports.items() if p in open_ports]
    return found


def fetch_antigravity_local() -> ServiceQuota | None:
    """Read the quota from the running Antigravity app (approach from BrimDeck); None if unavailable."""
    import requests

    for base, token in antigravity_local_endpoints():
        try:
            with requests.Session() as sess:
                sess.trust_env = False  # loopback only: never through a system proxy
                resp = sess.post(
                    f"{base}/exa.language_server_pb.LanguageServerService/RetrieveUserQuotaSummary",
                    json={}, headers={"x-codeium-csrf-token": token},
                    timeout=8, allow_redirects=False,
                    verify=False,  # the service uses a self-signed certificate on 127.0.0.1
                )
            if resp.status_code == 200:
                return parse_antigravity_json(resp.content.decode("utf-8", "replace"), source="Antigravity 应用")
            log.info("antigravity local service: HTTP %s", resp.status_code)
        except (requests.RequestException, ProviderError) as exc:
            log.info("antigravity local service: %s", type(exc).__name__)
    return None


def fetch_antigravity(cfg: dict) -> ServiceQuota:
    if not cfg.get("antigravity_enabled", True):
        return ServiceQuota(key="antigravity", name="Antigravity", status="unconfigured", headline="已关闭")

    custom_cmd = str(cfg.get("antigravity_command") or "").strip()
    if not custom_cmd:
        local = fetch_antigravity_local()
        if local is not None:
            return local

    cmds: list[list[str]] = []
    if custom_cmd:
        cmds.append(shlex.split(custom_cmd, posix=False))
    else:
        exe = find_antigravity_executable(str(cfg.get("antigravity_path") or ""))
        if not exe:
            return ServiceQuota(
                key="antigravity", name="Antigravity", status="offline",
                error="未找到 agy CLI", headline="未找到 agy",
                details=["请安装 Antigravity CLI 或在 config.json 设置 antigravity_path"],
                updated_at=dt.datetime.now(dt.timezone.utc),
            )
        cmds.append([exe, "usage", "--json"])
        cmds.append([exe, "-p", "/usage", "--output-format", "json"])

    # The CLI's background updater can open Windows Terminal during a quota refresh.
    env = os.environ.copy()
    env["AGY_CLI_DISABLE_AUTO_UPDATE"] = "true"

    errors: list[str] = []
    for idx, cmd in enumerate(cmds):
        try:
            res = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=28,
                creationflags=CREATE_NO_WINDOW,
                env=env,
            )
            combined = (res.stdout or "") + "\n" + (res.stderr or "")
            if "{" in combined:
                return parse_antigravity_json(combined, source="agy CLI")
            errors.append((res.stderr or res.stdout or f"exit {res.returncode}").strip()[:140])
        except subprocess.TimeoutExpired:
            errors.append("agy usage 读取超时 (28s)")
            if idx == 0 and not custom_cmd:
                break
        except Exception as exc:  # noqa: BLE001
            errors.append(str(exc))

    return ServiceQuota(
        key="antigravity",
        name="Antigravity",
        ok=False,
        status="error",
        error=errors[0] if errors else "agy 读取失败",
        headline="读取失败",
        details=[friendly_error(e) for e in errors[:1]] or ["agy 读取失败"],
        updated_at=dt.datetime.now(dt.timezone.utc),
    )


# ------------------------------------------------------------------ DeepSeek


def update_deepseek_tracker(
    state: dict | None,
    current_balance: float,
    currency: str,
    now_local: dt.datetime,
) -> tuple[dict, float, float]:
    """Track daily (00:00 reset) and weekly (Monday 00:00 reset) DeepSeek spend with top-up protection."""
    day_key = now_local.strftime("%Y-%m-%d")
    iso_year, iso_week, _ = now_local.isocalendar()
    week_key = f"{iso_year}-W{iso_week:02d}"

    cur_bal = max(0.0, float(current_balance))
    prev = state if isinstance(state, dict) else {}
    same_currency = str(prev.get("currency") or "").upper() == currency.upper()

    if not prev or not same_currency or "last_balance" not in prev:
        new_state = {
            "currency": currency.upper(),
            "day_key": day_key,
            "week_key": week_key,
            "day_start_balance": cur_bal,
            "week_start_balance": cur_bal,
            "last_balance": cur_bal,
        }
        return new_state, 0.0, 0.0

    last_bal = float(prev.get("last_balance") or cur_bal)
    day_start = float(prev.get("day_start_balance") or cur_bal)
    week_start = float(prev.get("week_start_balance") or cur_bal)

    if prev.get("day_key") != day_key:
        day_start = cur_bal
    if prev.get("week_key") != week_key:
        week_start = cur_bal

    # Top-up protection: if balance increased within same day/week, adjust baseline by delta
    if cur_bal > last_bal + 1e-6:
        delta = cur_bal - last_bal
        if prev.get("day_key") == day_key:
            day_start += delta
        if prev.get("week_key") == week_key:
            week_start += delta

    today_spent = max(0.0, day_start - cur_bal)
    week_spent = max(0.0, week_start - cur_bal)
    new_state = {
        "currency": currency.upper(),
        "day_key": day_key,
        "week_key": week_key,
        "day_start_balance": round(day_start, 6),
        "week_start_balance": round(week_start, 6),
        "last_balance": round(cur_bal, 6),
    }
    return new_state, today_spent, week_spent


def reset_deepseek_tracker(tracker_path: Path | None = None) -> None:
    target = tracker_path or DEEPSEEK_TRACKER_PATH
    try:
        if target.exists():
            target.unlink()
    except OSError:
        pass


def parse_deepseek_balance_with_tracker(
    data: dict,
    preferred_currency: str = "CNY",
    daily_budget: float = 2.0,
    weekly_budget: float = 14.0,
    tracker_state: dict | None = None,
    now_local: dt.datetime | None = None,
) -> tuple[ServiceQuota, dict]:
    """Parse GET https://api.deepseek.com/user/balance JSON with daily/weekly spending rings."""
    now_utc = dt.datetime.now(dt.timezone.utc)
    local_now = now_local or dt.datetime.now().astimezone()
    infos = data.get("balance_infos")
    if not isinstance(infos, list) or not infos:
        raise ProviderError("DeepSeek 未返回 balance_infos")

    pref = preferred_currency.upper().strip() or "CNY"
    picked = (
        next((b for b in infos if str(b.get("currency", "")).upper() == pref), None)
        or next((b for b in infos if float(b.get("total_balance") or 0) > 0), None)
        or infos[0]
    )

    currency = str(picked.get("currency") or pref).upper()
    symbol = "¥" if currency == "CNY" else ("$" if currency == "USD" else f"{currency} ")
    total = max(0.0, float(picked.get("total_balance") or 0.0))
    granted = max(0.0, float(picked.get("granted_balance") or 0.0))
    topped_up = max(0.0, float(picked.get("topped_up_balance") or 0.0))
    is_avail = bool(data.get("is_available", total > 0))

    new_state, today_spent, week_spent = update_deepseek_tracker(tracker_state, total, currency, local_now)

    d_budget = max(float(daily_budget or 2.0), 0.01)
    w_budget = max(float(weekly_budget or 14.0), 0.01)
    day_rem = max(0.0, d_budget - today_spent)
    week_rem = max(0.0, w_budget - week_spent)

    outer_pct = max(0.0, min(100.0, (day_rem / d_budget) * 100.0))
    inner_pct = max(0.0, min(100.0, (week_rem / w_budget) * 100.0))
    if not is_avail or total <= 0.0:
        outer_pct = 0.0
        inner_pct = 0.0

    # Reset clocks: daily at local 00:00, weekly at next Monday local 00:00
    today_midnight = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    next_day_utc = (today_midnight + dt.timedelta(days=1)).astimezone(dt.timezone.utc)
    days_to_monday = 7 - local_now.weekday()
    next_week_utc = (today_midnight + dt.timedelta(days=days_to_monday)).astimezone(dt.timezone.utc)

    details = [
        f"日余 {symbol}{day_rem:.2f}/{d_budget:g} · 周余 {symbol}{week_rem:.2f}/{w_budget:g}",
        f"今日已花 {symbol}{today_spent:.2f} · 本周已花 {symbol}{week_spent:.2f}",
        f"充值 {symbol}{topped_up:.2f} · 赠送 {symbol}{granted:.2f}",
    ]
    q = ServiceQuota(
        key="deepseek",
        name="DeepSeek",
        ok=True,
        status="live",
        source="DeepSeek API",
        outer_pct=outer_pct,
        inner_pct=inner_pct,
        outer_label=f"日{d_budget:g}元",
        inner_label=f"周{w_budget:g}元",
        outer_reset=next_day_utc,
        inner_reset=next_week_utc,
        headline=f"{symbol}{total:.2f}",
        details=details,
        updated_at=now_utc,
        extra={
            "currency": currency,
            "symbol": symbol,
            "total": total,
            "granted": granted,
            "topped_up": topped_up,
            "today_spent": today_spent,
            "week_spent": week_spent,
            "day_rem": day_rem,
            "week_rem": week_rem,
        },
    )
    return q, new_state


def parse_deepseek_balance(
    data: dict,
    preferred_currency: str = "CNY",
    daily_budget: float = 2.0,
    weekly_budget: float = 14.0,
    tracker_state: dict | None = None,
    now_local: dt.datetime | None = None,
) -> ServiceQuota:
    quota, _ = parse_deepseek_balance_with_tracker(
        data,
        preferred_currency=preferred_currency,
        daily_budget=daily_budget,
        weekly_budget=weekly_budget,
        tracker_state=tracker_state,
        now_local=now_local,
    )
    return quota


def fetch_deepseek(cfg: dict) -> ServiceQuota:
    if not cfg.get("deepseek_enabled", True):
        return ServiceQuota(key="deepseek", name="DeepSeek", status="unconfigured", headline="已关闭")

    api_key = str(cfg.get("deepseek_api_key") or os.environ.get("DEEPSEEK_API_KEY") or "").strip()
    if not api_key:
        return ServiceQuota(
            key="deepseek",
            name="DeepSeek",
            ok=False,
            status="unconfigured",
            headline="未配置 API Key",
            details=["右键宠物 →「设置 DeepSeek API Key…」即可实时读取余额"],
            updated_at=dt.datetime.now(dt.timezone.utc),
        )
    try:
        code, body = _http_get(
            DEEPSEEK_BALANCE_URL,
            headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"},
            timeout=15,
        )
        if code == 401:
            raise ProviderError("DeepSeek API Key 无效 (401)")
        if code >= 400:
            raise ProviderError(f"DeepSeek 接口 HTTP {code}")
        data = json.loads(body)

        tracker_state = None
        if DEEPSEEK_TRACKER_PATH.is_file():
            try:
                tracker_state = json.loads(DEEPSEEK_TRACKER_PATH.read_text(encoding="utf-8-sig"))
            except Exception:  # noqa: BLE001
                tracker_state = None

        quota, new_state = parse_deepseek_balance_with_tracker(
            data,
            preferred_currency=str(cfg.get("deepseek_currency") or "CNY"),
            daily_budget=float(cfg.get("deepseek_daily_budget") or 2.0),
            weekly_budget=float(cfg.get("deepseek_weekly_budget") or 14.0),
            tracker_state=tracker_state,
        )
        try:
            DEEPSEEK_TRACKER_PATH.write_text(json.dumps(new_state, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass
        return quota
    except Exception as exc:  # noqa: BLE001
        return ServiceQuota(
            key="deepseek",
            name="DeepSeek",
            ok=False,
            status="error",
            error=str(exc),
            headline="读取失败",
            details=[friendly_error(str(exc))],
            updated_at=dt.datetime.now(dt.timezone.utc),
        )


def make_demo_quotas() -> dict[str, ServiceQuota]:
    """Sample quotas for `--demo` offline visual & bounce testing."""
    now = dt.datetime.now(dt.timezone.utc)
    local_now = dt.datetime.now().astimezone()
    midnight = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    next_day = (midnight + dt.timedelta(days=1)).astimezone(dt.timezone.utc)
    next_mon = (midnight + dt.timedelta(days=7 - local_now.weekday())).astimezone(dt.timezone.utc)
    return {
        "codex": ServiceQuota(
            key="codex", name="Codex", ok=True, status="demo", source="Demo",
            outer_pct=55.0, inner_pct=78.0,
            outer_reset=now + dt.timedelta(hours=2, minutes=40),
            inner_reset=now + dt.timedelta(days=3, hours=6),
            headline="5h 55% · 周 78%",
            details=["5h 剩余 55% · 重置 " + fmt_reset_hm(now + dt.timedelta(hours=2, minutes=40)), "周 剩余 78% · 3天06时"],
            updated_at=now,
        ),
        "claude": ServiceQuota(
            key="claude", name="Claude", ok=True, status="demo", source="Demo",
            outer_pct=61.0, inner_pct=91.0,
            outer_reset=now + dt.timedelta(hours=3, minutes=15),
            inner_reset=now + dt.timedelta(days=4, hours=17),
            headline="5h 61% · 周 91%",
            details=["5h 剩余 61% · 重置 " + fmt_reset_hm(now + dt.timedelta(hours=3, minutes=15)), "周 剩余 91% · 4天17时"],
            updated_at=now,
        ),
        "antigravity": ServiceQuota(
            key="antigravity", name="Antigravity", ok=True, status="demo", source="Demo",
            outer_pct=82.0, inner_pct=64.0,
            outer_label="5h", inner_label="周",
            outer_reset=now + dt.timedelta(hours=4, minutes=5),
            inner_reset=now + dt.timedelta(days=2, hours=11),
            headline="5h 82% · 周 64%",
            details=[
                "Gemini 5h 剩余 82% · 重置 " + fmt_reset_hm(now + dt.timedelta(hours=4, minutes=5)),
                "Gemini 周 剩余 64% · 剩余 2天11时",
            ],
            updated_at=now,
        ),
        "deepseek": ServiceQuota(
            key="deepseek", name="DeepSeek", ok=True, status="demo", source="Demo",
            outer_pct=75.0, inner_pct=68.0,
            outer_label="日2元", inner_label="周14元",
            outer_reset=next_day, inner_reset=next_mon,
            headline="¥40.09",
            details=["日余 ¥1.50/2 · 周余 ¥9.52/14", "今日已花 ¥0.50 · 本周已花 ¥4.48", "充值 ¥40.09 · 赠送 ¥0.00"],
            updated_at=now,
            extra={"currency": "CNY", "symbol": "¥", "total": 40.09, "granted": 0.0, "topped_up": 40.09,
                   "today_spent": 0.50, "week_spent": 4.48, "day_rem": 1.50, "week_rem": 9.52},
        ),
    }
