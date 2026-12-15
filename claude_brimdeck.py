# -*- coding: utf-8 -*-
"""BrimDeck-style multi-tier Claude quota reader (no web sessionKey cookies needed).

Ported from MoFeng2223/BrimDeck (C#) to Python:
1. Claude Code OAuth (~/.claude/.credentials.json & ~/.claude.json).
2. Claude Desktop OAuth (%APPDATA%\\Claude, MSIX LocalCache, %LOCALAPPDATA%\\Claude-Data\\*),
   decrypting Chromium os_crypt (`Local State` DPAPI + AES-256-GCM `v10` tokenCacheV2/tokenCache).
3. Per-token 429 Retry-After / exponential backoff (2->4->8->16->30m) + disk quota cache
   (`claude_quota_cache.json`, keyed by SHA-256 account/org hashes, never storing tokens).
4. Offline fallback to Claude Desktop's `plan-usage-history.json`, carrying over future resets.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass
import datetime as dt
from email.utils import parsedate_to_datetime
import glob
import hashlib
import json
import os
from pathlib import Path
import random
import sys
import threading
import time
from typing import Any, Callable

IS_WIN = sys.platform.startswith("win")
CLAUDE_OAUTH_URL = "https://api.anthropic.com/api/oauth/usage"


@dataclass
class ClaudeCredential:
    token: str
    sign_in: str  # "Claude Code" | "Claude Desktop"
    account: str = ""
    organization: str = ""

    def __repr__(self) -> str:
        return f"ClaudeCredential(sign_in={self.sign_in!r}, has_org={bool(self.organization)})"


@dataclass
class ClaudeUsageSample:
    time: dt.datetime
    five_hour_used: float
    seven_day_used: float
    organization: str = ""


# ------------------------------------------------------------------ Win32 DPAPI + Chromium os_crypt


def _dpapi_unprotect(blob: bytes) -> bytes:
    """Unprotect a Windows DPAPI blob for the current user."""
    if not IS_WIN:
        raise RuntimeError("DPAPI unprotect is Windows-only")
    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]

    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(DATA_BLOB),
        ctypes.c_void_p,
        ctypes.POINTER(DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(DATA_BLOB),
    ]
    crypt32.CryptUnprotectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]

    in_buf = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
    in_blob = DATA_BLOB(len(blob), in_buf)
    out_blob = DATA_BLOB()
    if not crypt32.CryptUnprotectData(ctypes.byref(in_blob), None, None, None, None, 0, ctypes.byref(out_blob)):
        err = ctypes.get_last_error()
        raise OSError(f"CryptUnprotectData failed err={err}")
    try:
        return bytes(ctypes.string_at(out_blob.pbData, out_blob.cbData))
    finally:
        if out_blob.pbData:
            kernel32.LocalFree(out_blob.pbData)


def decrypt_chromium_secret(local_state_path: Path, b64_cipher: str) -> str:
    """Decrypt a Chromium os_crypt (`v10` + 12B nonce + AES-256-GCM ciphertext + 16B tag) value."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    ls_data = json.loads(local_state_path.read_text(encoding="utf-8-sig"))
    enc_key_b64 = ((ls_data.get("os_crypt") or {}).get("encrypted_key")) or ""
    wrapped = base64.b64decode(enc_key_b64)
    if not wrapped.startswith(b"DPAPI"):
        raise ValueError("Local State key missing DPAPI prefix")
    aes_key = _dpapi_unprotect(wrapped[5:])
    raw = base64.b64decode(b64_cipher)
    if len(raw) < 31 or not raw.startswith(b"v10"):
        raise ValueError("Unsupported Chromium secret format (expected v10)")
    nonce, ct = raw[3:15], raw[15:]
    plain = AESGCM(aes_key).decrypt(nonce, ct, None)
    return plain.decode("utf-8")


# ------------------------------------------------------------------ Profile & Credential Discovery


def _has_config(profile: Path) -> bool:
    return (profile / "config.json").is_file()


def _profile_left(profile: Path) -> bool:
    try:
        return any(profile.glob(".user-data-left.*"))
    except OSError:
        return False


def find_claude_desktop_profiles(
    roaming: Path | None = None,
    local: Path | None = None,
) -> list[Path]:
    """Locate Claude Desktop profiles matching BrimDeck `DataLocations.ClaudeDesktopProfiles()`."""
    roaming_dir = roaming or Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
    local_dir = local or Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))

    candidates: list[Path] = [roaming_dir / "Claude"]
    pkg_dir = local_dir / "Packages"
    if pkg_dir.is_dir():
        for pat in ("Claude_*", "AnthropicPBC.Claude_*"):
            for m in glob.glob(str(pkg_dir / pat)):
                candidates.append(Path(m) / "LocalCache" / "Roaming" / "Claude")

    claude_data = local_dir / "Claude-Data"
    if claude_data.is_dir():
        try:
            for child in claude_data.iterdir():
                if child.is_dir() and _has_config(child):
                    candidates.append(child)
        except OSError:
            pass

    seen: set[str] = set()
    kept: list[Path] = []
    for p in candidates:
        if not p.is_dir():
            continue
        if not (_has_config(p) or not _profile_left(p)):
            continue
        norm = os.path.normcase(os.path.abspath(str(p)))
        if norm not in seen:
            seen.add(norm)
            kept.append(p)

    def _mtime(p: Path) -> float:
        cfg_file = p / "config.json"
        try:
            return cfg_file.stat().st_mtime if cfg_file.is_file() else 0.0
        except OSError:
            return 0.0

    kept.sort(key=_mtime, reverse=True)
    return kept


def read_claude_code_profile(claude_home: Path | None = None) -> tuple[str, str]:
    """Read (accountUuid, organizationUuid) from Claude Code's `.claude.json`."""
    home = claude_home or Path(os.environ.get("CLAUDE_CONFIG_DIR") or (Path.home() / ".claude"))
    p = home / ".claude.json"
    if not p.is_file() and os.path.normcase(os.path.abspath(str(home))) == os.path.normcase(
        os.path.abspath(str(Path.home() / ".claude"))
    ):
        p = Path.home() / ".claude.json"
    if not p.is_file():
        return "", ""
    try:
        doc = json.loads(p.read_text(encoding="utf-8-sig"))
        acct = doc.get("oauthAccount") if isinstance(doc, dict) else None
        if isinstance(acct, dict):
            return str(acct.get("accountUuid") or ""), str(acct.get("organizationUuid") or "")
    except Exception:  # noqa: BLE001
        pass
    return "", ""


def read_claude_code_credential(
    claude_home: Path | None = None,
    now: dt.datetime | None = None,
) -> ClaudeCredential | None:
    """Read unexpired OAuth accessToken from `~/.claude/.credentials.json`."""
    home = claude_home or Path(os.environ.get("CLAUDE_CONFIG_DIR") or (Path.home() / ".claude"))
    p = home / ".credentials.json"
    if not p.is_file():
        return None
    doc = json.loads(p.read_text(encoding="utf-8-sig"))
    oauth = (doc.get("claudeAiOauth") or {}) if isinstance(doc, dict) else {}
    token = str(oauth.get("accessToken") or "").strip()
    if not token:
        return None
    exp = oauth.get("expiresAt")
    cur_ms = (now or dt.datetime.now(dt.timezone.utc)).timestamp() * 1000.0
    if exp is not None:
        try:
            if float(exp) <= cur_ms:
                return None
        except (TypeError, ValueError):
            pass
    acct, org = read_claude_code_profile(home)
    return ClaudeCredential(token=token, sign_in="Claude Code", account=acct, organization=org)


def parse_claude_desktop_token_cache(
    cache: Any,
    account_uuid: str = "",
    now: dt.datetime | None = None,
) -> list[ClaudeCredential]:
    """Select unexpired `user:profile` tokens from Claude Desktop's decrypted tokenCache."""
    if not isinstance(cache, dict):
        return []
    now_ms = (now or dt.datetime.now(dt.timezone.utc)).timestamp() * 1000.0
    host = ":https://api.anthropic.com:"
    picked: list[tuple[int, ClaudeCredential]] = []

    for key, val in cache.items():
        if not isinstance(key, str) or not isinstance(val, dict):
            continue
        if key.startswith("acct:"):
            if account_uuid and not key.startswith(f"acct:{account_uuid}|"):
                continue
        idx = key.find(host)
        if idx < 0:
            continue
        scopes = [s for s in key[idx + len(host) :].split(" ") if s]
        if "user:profile" not in scopes:
            continue
        owner = key[:idx]
        parts = owner[owner.find("|") + 1 :].split(":")
        org = parts[-1] if len(parts) >= 2 else ""
        token = str(val.get("token") or "").strip()
        exp = val.get("expiresAt")
        try:
            exp_val = float(exp) if exp is not None else None
        except (TypeError, ValueError):
            exp_val = None
        if not token or exp_val is None or exp_val <= now_ms:
            continue
        picked.append((len(scopes), ClaudeCredential(token=token, sign_in="Claude Desktop", account=account_uuid, organization=org)))

    picked.sort(key=lambda item: item[0])
    out: list[ClaudeCredential] = []
    seen_tokens: set[str] = set()
    for _, cred in picked:
        if cred.token not in seen_tokens:
            seen_tokens.add(cred.token)
            out.append(cred)
    return out


def read_claude_desktop_credentials(
    profiles: list[Path] | None = None,
    now: dt.datetime | None = None,
) -> tuple[bool, list[ClaudeCredential], bool]:
    """Return (detected, credentials, read_failed) across discovered Claude Desktop profiles."""
    prof_list = find_claude_desktop_profiles() if profiles is None else profiles
    failed = False
    for prof in prof_list:
        cfg_path = prof / "config.json"
        ls_path = prof / "Local State"
        if not cfg_path.is_file():
            continue
        try:
            doc = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
            if not isinstance(doc, dict):
                continue
            # oauth:tokenCacheV2 is authoritative if present (including cleared entries on sign-out)
            enc = doc["oauth:tokenCacheV2"] if "oauth:tokenCacheV2" in doc else doc.get("oauth:tokenCache")
            if not isinstance(enc, str) or not enc:
                continue
            if not ls_path.is_file():
                continue
            plain_json = decrypt_chromium_secret(ls_path, enc)
            cache_obj = json.loads(plain_json)
            acct_uuid = str(doc.get("lastKnownAccountUuid") or "")
            creds = parse_claude_desktop_token_cache(cache_obj, account_uuid=acct_uuid, now=now)
            if creds:
                return True, creds, False
        except Exception:  # noqa: BLE001
            failed = True
    return len(prof_list) > 0, [], failed


# ------------------------------------------------------------------ Usage History + Cache + 429 Backoff


def _parse_iso_or_ms(val: Any) -> dt.datetime | None:
    if val is None or val == "":
        return None
    if isinstance(val, (int, float)):
        ts = float(val)
        if ts <= 0:
            return None
        if ts > 1e12:
            ts /= 1000.0
        try:
            t = dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc)
            return t if t.year >= 2000 else None
        except (OSError, OverflowError, ValueError):
            return None
    try:
        t = dt.datetime.fromisoformat(str(val).strip().replace("Z", "+00:00"))
        if t.tzinfo is None:
            t = t.replace(tzinfo=dt.timezone.utc)
        return t if t.year >= 2000 else None
    except ValueError:
        return None


def parse_claude_usage_history(root: Any, organization: str = "") -> ClaudeUsageSample | None:
    """Parse Claude Desktop's `plan-usage-history.json` and return newest sample."""
    if not isinstance(root, dict):
        return None
    samples = root.get("samples")
    if not isinstance(samples, list):
        return None
    latest: ClaudeUsageSample | None = None
    org_low = organization.lower()
    for item in samples:
        if not isinstance(item, dict):
            continue
        org = str(item.get("org") or "")
        if org_low and org and org.lower() != org_low:
            continue
        t = _parse_iso_or_ms(item.get("t"))
        u = item.get("u")
        if not t or not isinstance(u, dict):
            continue
        fh = u.get("fh")
        sd = u.get("sd")
        if fh is None or sd is None:
            continue
        try:
            fh_v = max(0.0, min(100.0, float(fh)))
            sd_v = max(0.0, min(100.0, float(sd)))
        except (TypeError, ValueError):
            continue
        if latest is None or t > latest.time:
            latest = ClaudeUsageSample(time=t, five_hour_used=fh_v, seven_day_used=sd_v, organization=org)
    return latest


def latest_claude_usage_history(
    profiles: list[Path] | None = None,
    organization: str = "",
) -> ClaudeUsageSample | None:
    """Return newest sample from `plan-usage-history.json` across Claude Desktop profiles."""
    prof_list = find_claude_desktop_profiles() if profiles is None else profiles
    best: ClaudeUsageSample | None = None
    for prof in prof_list:
        hp = prof / "plan-usage-history.json"
        if not hp.is_file():
            continue
        try:
            doc = json.loads(hp.read_text(encoding="utf-8-sig"))
            s = parse_claude_usage_history(doc, organization=organization)
            if s and (best is None or s.time > best.time):
                best = s
        except Exception:  # noqa: BLE001
            continue
    return best


def _hash_id(purpose: str, raw_id: str) -> str:
    cleaned = raw_id.strip().lower()
    if not cleaned:
        return ""
    return hashlib.sha256(f"{purpose}{cleaned}".encode("utf-8")).hexdigest()[:32]


def _token_fingerprint(cred: ClaudeCredential) -> str:
    th = hashlib.sha256(cred.token.encode("utf-8")).hexdigest()[:24]
    ah = _hash_id("BrimDeck Claude account ", cred.account)
    return f"{cred.sign_in}|{ah}|{th}"


class RateLimitBackoff:
    """Per-token 429 backoff (Retry-After up to 7d, or 2->4->8->16->30 min with jitter)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._state: dict[str, tuple[int, dt.datetime]] = {}  # key -> (failures, retry_at)

    def retry_at(self, key: str, now: dt.datetime | None = None) -> dt.datetime | None:
        cur = now or dt.datetime.now(dt.timezone.utc)
        with self._lock:
            entry = self._state.get(key)
            if not entry:
                return None
            if cur >= entry[1]:
                return None
            return entry[1]

    def reset(self, key: str) -> None:
        with self._lock:
            self._state.pop(key, None)

    @staticmethod
    def parse_retry_after(header_val: str | None, now: dt.datetime) -> dt.timedelta | None:
        if not header_val:
            return None
        s = header_val.strip()
        if not s:
            return None
        delay: dt.timedelta | None = None
        if s.isdigit():
            delay = dt.timedelta(seconds=int(s))
        else:
            try:
                target = parsedate_to_datetime(s)
                if target.tzinfo is None:
                    target = target.replace(tzinfo=dt.timezone.utc)
                delay = target - now
            except (TypeError, ValueError, OverflowError):
                return None
        if delay <= dt.timedelta(0) or delay > dt.timedelta(days=7):
            return None
        return delay

    def record_429(
        self,
        key: str,
        retry_after_header: str | None = None,
        now: dt.datetime | None = None,
        jitter_fn: Callable[[], float] | None = None,
    ) -> dt.datetime:
        cur = now or dt.datetime.now(dt.timezone.utc)
        jf = jitter_fn or random.random
        with self._lock:
            prev_fails = self._state[key][0] if key in self._state else 0
            fails = prev_fails + 1
            parsed = self.parse_retry_after(retry_after_header, cur)
            if parsed is not None:
                delay = parsed
            else:
                mins = min(30, 2 ** min(5, fails))  # 2, 4, 8, 16, 30
                extra = 1.0 + max(0.0, min(1.0, float(jf()))) * 0.12
                delay = dt.timedelta(seconds=mins * 60.0 * extra)
            nxt = cur + delay
            self._state[key] = (fails, nxt)
            return nxt


class ClaudeQuotaDiskCache:
    """Persistent last-good Claude quota cache (stores SHA-256 account/org hashes, never tokens)."""

    MAX_AGE = dt.timedelta(days=7)

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()

    def _read_entries(self) -> list[dict]:
        if not self.path.is_file():
            return []
        try:
            doc = json.loads(self.path.read_text(encoding="utf-8-sig"))
            return [e for e in doc if isinstance(e, dict)] if isinstance(doc, list) else []
        except Exception:  # noqa: BLE001
            return []

    def _write_entries(self, entries: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(entries, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def load(
        self,
        now: dt.datetime,
        account: str,
        organization: str = "",
    ) -> dict | None:
        ah = _hash_id("BrimDeck Claude account ", account)
        oh = _hash_id("BrimDeck Claude organization ", organization)
        with self._lock:
            entries = self._read_entries()
        # Match same account (or unkeyed "" if account is unknown locally), matching org first
        match = None
        for e in entries:
            if (e.get("account_hash") or "") == ah and (e.get("org_hash") or "") == oh:
                match = e
                break
        if match is None and ah:
            return None
        if match is None:
            match = entries[0] if entries else None
        if not match:
            return None
        saved_at = _parse_iso_or_ms(match.get("saved_at"))
        if not saved_at or saved_at > now + dt.timedelta(minutes=5) or (now - saved_at) > self.MAX_AGE:
            return None
        five_reset = _parse_iso_or_ms(match.get("five_reset"))
        week_reset = _parse_iso_or_ms(match.get("week_reset"))
        five_rem = match.get("five_rem") if (five_reset is None or five_reset > now) else None
        week_rem = match.get("week_rem") if (week_reset is None or week_reset > now) else None
        if five_rem is None and week_rem is None:
            return None
        return {
            "saved_at": saved_at,
            "source": str(match.get("source") or "Claude 缓存"),
            "five_rem": five_rem,
            "week_rem": week_rem,
            "five_reset": five_reset if five_rem is not None else None,
            "week_reset": week_reset if week_rem is not None else None,
        }

    def save(
        self,
        now: dt.datetime,
        account: str,
        organization: str,
        source: str,
        five_rem: float | None,
        week_rem: float | None,
        five_reset: dt.datetime | None,
        week_reset: dt.datetime | None,
    ) -> None:
        ah = _hash_id("BrimDeck Claude account ", account)
        oh = _hash_id("BrimDeck Claude organization ", organization)
        entry = {
            "account_hash": ah,
            "org_hash": oh,
            "saved_at": now.isoformat(),
            "source": source,
            "five_rem": five_rem,
            "week_rem": week_rem,
            "five_reset": five_reset.isoformat() if five_reset else None,
            "week_reset": week_reset.isoformat() if week_reset else None,
        }
        with self._lock:
            entries = [
                e for e in self._read_entries()
                if (e.get("account_hash") or "") == ah
                and (e.get("org_hash") or "") != oh
                and ((_parse_iso_or_ms(e.get("saved_at")) or now) >= now - self.MAX_AGE)
            ]
            entries.append(entry)
            try:
                self._write_entries(entries)
            except Exception:  # noqa: BLE001
                pass

    def delete(self, account: str = "", organization: str = "") -> None:
        ah = _hash_id("BrimDeck Claude account ", account)
        oh = _hash_id("BrimDeck Claude organization ", organization)
        with self._lock:
            entries = [
                e for e in self._read_entries()
                if not ((e.get("account_hash") or "") == ah and (not oh or (e.get("org_hash") or "") == oh))
            ]
            try:
                if not entries and self.path.is_file():
                    self.path.unlink()
                elif entries:
                    self._write_entries(entries)
            except Exception:  # noqa: BLE001
                pass


_BACKOFF = RateLimitBackoff()


def _fallback_quota(
    now: dt.datetime,
    disk_entry: dict | None,
    history_sample: ClaudeUsageSample | None,
    note: str,
) -> Any | None:
    """Return freshest available fallback reading (disk cache vs plan-usage-history.json)."""
    from providers import ServiceQuota, fmt_countdown, fmt_reset_hm

    use_hist = False
    if history_sample and history_sample.time <= now + dt.timedelta(minutes=5):
        if disk_entry is None or history_sample.time > disk_entry["saved_at"]:
            use_hist = True

    if use_hist and history_sample is not None:
        five_rem = max(0.0, min(100.0, 100.0 - history_sample.five_hour_used))
        week_rem = max(0.0, min(100.0, 100.0 - history_sample.seven_day_used))
        five_reset = disk_entry["five_reset"] if (disk_entry and disk_entry.get("five_reset") and disk_entry["five_reset"] > history_sample.time) else None
        week_reset = disk_entry["week_reset"] if (disk_entry and disk_entry.get("week_reset") and disk_entry["week_reset"] > history_sample.time) else None
        stamp = history_sample.time.astimezone().strftime("%H:%M")
        return ServiceQuota(
            key="claude",
            name="Claude",
            ok=True,
            status="partial",
            source=f"Claude 桌面版 · 本地记录 {stamp}",
            outer_pct=five_rem,
            inner_pct=week_rem,
            outer_label="5h",
            inner_label="周",
            outer_reset=five_reset,
            inner_reset=week_reset,
            headline=f"5h {five_rem:.0f}% · 周 {week_rem:.0f}%",
            details=[f"本地记录 ({stamp}) · {note}", f"5h {fmt_reset_hm(five_reset)} · 周 {fmt_countdown(week_reset, True, fallback_days=7)}"],
            updated_at=history_sample.time,
        )

    if disk_entry is not None:
        five_rem = disk_entry.get("five_rem")
        week_rem = disk_entry.get("week_rem")
        five_reset = disk_entry.get("five_reset")
        week_reset = disk_entry.get("week_reset")
        parts = []
        if five_rem is not None:
            parts.append(f"5h {five_rem:.0f}%")
        if week_rem is not None:
            parts.append(f"周 {week_rem:.0f}%")
        stamp = disk_entry["saved_at"].astimezone().strftime("%H:%M")
        return ServiceQuota(
            key="claude",
            name="Claude",
            ok=True,
            status="partial",
            source=f"Claude 缓存 · {stamp}",
            outer_pct=five_rem if five_rem is not None else week_rem,
            inner_pct=week_rem,
            outer_label="5h",
            inner_label="周",
            outer_reset=five_reset,
            inner_reset=week_reset,
            headline=" · ".join(parts) or "已缓存",
            details=[f"上次读数 ({stamp}) · {note}"],
            updated_at=disk_entry["saved_at"],
        )

    return None


def fetch_claude_brimdeck(
    cfg: dict,
    http_get_fn: Callable[[str, dict, int], tuple[int, str, dict[str, str]]],
    parse_usage_fn: Callable[[dict, str], Any],
    cache_path: Path,
    now: dt.datetime | None = None,
    backoff: RateLimitBackoff | None = None,
    claude_home: Path | None = None,
    desktop_profiles: list[Path] | None = None,
) -> Any:
    """Fetch Claude quota via BrimDeck's 4-layer pipeline (no sessionKey cookies)."""
    from providers import ProviderError, ServiceQuota

    cur = now or dt.datetime.now(dt.timezone.utc)
    src = str(cfg.get("claude_source") or "auto").lower()
    if src == "web":
        src = "auto"

    code_acct, code_org = read_claude_code_profile(claude_home)
    disk_cache = ClaudeQuotaDiskCache(cache_path)
    lim = backoff or _BACKOFF

    # Offline-only mode reads `plan-usage-history.json` directly with zero network calls
    if src == "local_only":
        hist = latest_claude_usage_history(desktop_profiles, organization=code_org)
        disk_entry = disk_cache.load(cur, code_acct, code_org)
        fb = _fallback_quota(cur, disk_entry, hist, "仅使用本地记录")
        if fb is not None:
            return fb
        return ServiceQuota(
            key="claude", name="Claude", ok=False, status="offline",
            error="Claude 桌面版尚未生成本地额度记录", headline="无本地记录",
            details=["请打开 Claude 桌面版或切回自动读取"], updated_at=cur,
        )

    candidates: list[ClaudeCredential] = []
    if src in ("auto", "claude_code"):
        c_code = read_claude_code_credential(claude_home, now=cur)
        if c_code is not None:
            candidates.append(c_code)

    desktop_detected = False
    desktop_failed = False
    if src in ("auto", "claude_desktop"):
        desktop_detected, d_creds, desktop_failed = read_claude_desktop_credentials(desktop_profiles, now=cur)
        if code_org:
            same = [c for c in d_creds if c.organization.lower() == code_org.lower()]
            others = [c for c in d_creds if c.organization.lower() != code_org.lower()]
            d_creds = same + others
        candidates.extend(d_creds)

    ua = str(cfg.get("claude_code_user_agent") or "claude-code/2.1.0")
    errors: list[str] = []
    auth_rejected = False
    rate_limit_until: dt.datetime | None = None

    for cred in candidates:
        fp = _token_fingerprint(cred)
        wait_until = lim.retry_at(fp, cur)
        if wait_until is not None:
            rate_limit_until = wait_until
            errors.append(f"429 冷却中至 {wait_until.astimezone().strftime('%H:%M')}")
            if cred.sign_in == "Claude Desktop":
                break
            continue

        try:
            code, body, resp_hdrs = http_get_fn(
                CLAUDE_OAUTH_URL,
                {
                    "Authorization": f"Bearer {cred.token}",
                    "anthropic-beta": "oauth-2025-04-20",
                    "User-Agent": ua,
                    "Accept": "application/json",
                },
                20,
            )
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{cred.sign_in} 网络异常: {exc}")
            if cred.sign_in == "Claude Desktop":
                break
            continue

        if code == 200:
            try:
                raw = json.loads(body)
                q = parse_usage_fn(raw, cred.sign_in)
                lim.reset(fp)
                acct_id = cred.account or code_acct
                org_id = cred.organization or code_org
                disk_cache.save(
                    cur, acct_id, org_id, cred.sign_in,
                    q.outer_pct, q.inner_pct, q.outer_reset, q.inner_reset,
                )
                return q
            except (json.JSONDecodeError, ProviderError) as exc:
                errors.append(f"{cred.sign_in} 解析失败: {exc}")
                continue

        if code == 429:
            nxt = lim.record_429(fp, resp_hdrs.get("retry-after"), now=cur)
            rate_limit_until = nxt
            errors.append(f"请求频繁 (429)，{nxt.astimezone().strftime('%H:%M')} 后重试")
            if cred.sign_in == "Claude Desktop":
                break
            continue

        if code in (401, 403):
            auth_rejected = True
            errors.append(f"{cred.sign_in} 令牌失效 (HTTP {code})")
            continue

        errors.append(f"{cred.sign_in} HTTP {code}")
        if cred.sign_in == "Claude Desktop":
            break

    # If auth explicitly rejected all tokens and no transient error occurred, purge stale disk cache
    if candidates and auth_rejected and rate_limit_until is None and not any("网络" in e for e in errors):
        acct_for_del = candidates[0].account or code_acct
        org_for_del = candidates[0].organization or code_org
        disk_cache.delete(acct_for_del, org_for_del)
    else:
        acct_id = (candidates[0].account if candidates else "") or code_acct
        org_id = (candidates[0].organization if candidates else "") or code_org
        disk_entry = disk_cache.load(cur, acct_id, org_id)
        hist = latest_claude_usage_history(desktop_profiles, organization=org_id)
        if src in ("auto", "claude_desktop") or disk_entry is not None:
            note = errors[0] if errors else "离线使用本地数据"
            fb = _fallback_quota(cur, disk_entry, hist, note)
            if fb is not None:
                return fb

    if not candidates:
        if desktop_failed:
            err = "已发现 Claude 桌面版，暂时无法解密本地凭据"
        elif desktop_detected:
            err = "请在 Claude Code 或 Claude 桌面版中登录账号"
        else:
            err = "未检测到 Claude Code 或 Claude 桌面版登录"
    else:
        err = errors[0] if errors else "无法读取 Claude 额度"

    return ServiceQuota(
        key="claude",
        name="Claude",
        ok=False,
        status="offline",
        error=err,
        headline="待登录" if not candidates else "读取失败",
        details=errors or [err],
        updated_at=cur,
    )
