# AI Quad Pet (`E:\AIQuadPet`) — Engineering Handoff Document

> Prepared for continuing development in Claude / Claude Code.
> Zero secrets, API keys, tokens, or personal credentials are included in this document.

---

## 1. Project Overview

**AI 四模融合桌面宠物 (`AIQuadPet`)** is a standalone Windows desktop pet application built with Python + Tkinter + Pillow + Win32 ctypes (`--onefile --noconsole` PyInstaller executable `E:\AIQuadPet\AIQuadPet.exe`).

It sits above the Windows taskbar and monitors live remaining quotas / balances across 4 AI platforms simultaneously:
1. **Codex (OpenAI)**: `5h` & `weekly` limits read via local `codex app-server` JSON-RPC (`account/rateLimits/read`), with `~/.codex-maid-widget/control.json` fallback + an OS-owned `34×133` transparent `WS_CHILD` double-ring card embedded directly inside the Codex desktop app sidebar.
2. **Claude (Anthropic)**: `5h`, `weekly`, and Sonnet/Opus sub-pool remaining % read using a BrimDeck-ported 4-tier zero-cookie reader (`claude_brimdeck.py`): Claude Code OAuth -> Claude Desktop Chromium `os_crypt` AES-256-GCM + DPAPI -> per-token 429 exponential backoff + disk cache -> Desktop `plan-usage-history.json` offline fallback.
3. **Antigravity (Google Gemini pool)**: `5h` & `weekly` limits read from the running Antigravity app's loopback service first (`fetch_antigravity_local`: `~/.gemini/antigravity/daemon/hub_*.json` -> `RetrieveUserQuotaSummary`), falling back to `agy usage --json` (filtered strictly to the Gemini group, ignoring 3p Claude/GPT groups).
4. **DeepSeek**: Account balance (`GET https://api.deepseek.com/user/balance`) + local daily (`¥2`) / weekly (`¥14`, Monday reset) spending tracker (`deepseek_tracker.json`). Bubble row: today's spend (left) | balance (right), three digits each via `fmt_money3`; balance turns red at `deepseek_low_balance`.

---

## 2. Environment, Tests & Build Commands

- **Project Root**: `E:\AIQuadPet`
- **Python Interpreter**: `%LOCALAPPDATA%\Python\pythoncore-3.14-64\python.exe` (Python 3.14)
- **Dependencies**: `Pillow`, `requests`, `cryptography`, `pystray`, `pyinstaller` (optional `curl_cffi`)
- **Run Unit Tests (currently 23/23 passing)**:
  ```powershell
  Set-Location 'E:\AIQuadPet'
  python -m unittest discover -s tests -v
  ```
- **Quick Provider CLI Smoke Check (no UI)**:
  ```powershell
  python ai_quad_pet.py --test
  ```
- **Run Demo Mode (offline sample data)**:
  ```powershell
  pythonw ai_quad_pet.py --demo
  ```
- **Rebuild Single-File Executable (`AIQuadPet.exe`)**:
  - **IMPORTANT**: Stop `AIQuadPet.exe` before overwriting (`Get-Process -Name 'AIQuadPet' -ErrorAction SilentlyContinue | Stop-Process -Force`). **NEVER kill `ChatGPT.exe` or `codex.exe`**.
  - `build_exe.bat` runs:
    ```bat
    "%PY%" -m PyInstaller --noconfirm --clean --noconsole --onefile --runtime-tmpdir "%%LOCALAPPDATA%%\AIQuadPet\runtime" --name AIQuadPet --icon assets\pet.ico --add-data "assets;assets" --hidden-import cryptography.hazmat.primitives.ciphers.aead --hidden-import pystray._win32 ai_quad_pet.py
    ```
  - Keep `--runtime-tmpdir`: in the default `%TEMP%`, disk cleaners delete `certifi/cacert.pem` and assets under a running pet, and every HTTPS poll then fails until restart. `clean_stale_runtime_dirs()` removes leftovers of killed instances.
  - Copy `dist\AIQuadPet.exe` -> `E:\AIQuadPet\AIQuadPet.exe` and clean `build\`, `dist\`, `AIQuadPet.spec`.

---

## 3. Codebase & File Map

| File | Lines | Responsibility |
|---|---:|---|
| `ai_quad_pet.py` | 601 | App orchestrator: PMv2 DPI awareness, single-instance lock, `ThreadPoolExecutor(4)` concurrent `poll_loop`, `merge_quota_update` transient-error grace (`grace=2`), low/reset alerts, system tray (`pystray`), screen-bounds / fullscreen / blocker watchers |
| `providers.py` | 1073 | Data models (`ServiceQuota`), time formatting (`fmt_reset_hm` infers `now+5h` when unused; `fmt_countdown` infers `fallback_days=7`), Codex CLI RPC + cached exe discovery (`_CODEX_EXE_CACHE`), Claude delegator, Antigravity `agy` Gemini parser + `_AGY_EXE_CACHE`, DeepSeek balance & local rollover tracker |
| `claude_brimdeck.py` | 796 | Port of `MoFeng2223/BrimDeck` 4-tier Claude quota reader (`Local State` DPAPI + `v10` AES-GCM decryption, `RateLimitBackoff`, `ClaudeQuotaDiskCache`, `plan-usage-history.json` fallback) |
| `renderer.py` | ~880 | Supersampled (`2×` / `4×`) Pillow compositor: `LAYOUT_STYLES` (8 ring layouts), `POSE_CHOICES` (28 half-body chibi poses) + `POSE_GROUPS` (5 groups: Classic / DeepSeek / Gemini / Claude / GPT), `draw_double_ring_jewel`, official DeepSeek `#4D6BFE` SVG path polygonizer (`render_service_badge_icon`), tray icon generator |
| `pet_window.py` | ~1045 | Frameless `#ff00fe` chromakey Tk window: 120fps `duangduang` cubic-bezier squash physics (`8ms` busy / `100ms` idle), BrimDeck Dynamic Island spring morph bubble (`soft_out`, `soft_bounce`, `#141926` RGB `blend_hex` fade), timed weighted random pose cycle (`next_weighted_pose`), grouped pose submenus from `POSE_GROUPS` (5 submenus), live `apply_scale`, right-click & gallery launch |
| `gallery_window.py` | ~755 | Single-instance `880×640` dark-glass Control Center (`ControlCenterWindow` = `GalleryWindow`) with 4 canvas-drawn tabs: `overview` (live 2×2 dashboard + per-model refresh + quick actions), `layouts` (4×2 live ring style previews), `poses` (Pose Studio with `POSE_GROUPS` category filter pills and dynamic 7×4 / 4×1 grid), `settings` (2×2 live-saving settings cards) |
| `styled_menu.py` | 571 | Custom dark-glass `#141926` cascading right-click context menu with monitor work-area clamping/flipping, color swatches, vector radio dots, in-place live toggle pills, and Win32 click-outside dismissal |
| `codex_sidebar_card.py` | 805 | Native Win32 `WS_CHILD` / owned-layered (`UpdateLayeredWindow` `AC_SRC_ALPHA`) `34×133` card tracking `ChatGPT.exe` / `Codex.exe` sidebar height & DPI (`outer=5h`, `inner=weekly`) |
| `config_store.py` | 167 | Runtime paths (`BASE_DIR` vs `_MEIPASS`), `DEFAULT_CONFIG`, UTF-8 BOM-safe `load_config` / atomic `save_config`, `redact_config`, rotating log (`256KB × 2`), HKCU `Run` autostart |
| `win_utils.py` | 341 | Isolated `WinDLL("user32")` work-area lookup, client-rect DPI-aware `FullscreenWatcher`, `running_blocker`, `.cur` generator, `kill_other_instances` |
| `tests/test_core.py` | ~900 | 23 unit & headless Tkinter/Win32 integration tests across providers, renderer, gallery, menu, sidebar card, physics, and work-area |

### Assets & Runtime State
- `assets/cutout_*.png`: **28 transparent RGBA chibi stickers** + `assets/pet.ico` + `assets/open_hand.cur`.
- Runtime user files in `E:\AIQuadPet\` (**NEVER overwrite or commit with secrets**):
  - `config.json`: Live user config (contains `deepseek_api_key`). Schema matches `config.example.json`.
  - `deepseek_tracker.json`: Local daily/weekly spend accumulator.
  - `claude_quota_cache.json`: Hash-keyed Claude fallback quota cache (no OAuth tokens stored).
  - `ai_quad_pet.log` (+ `.1`, `.2`): Rotating UTF-8 logs.

---

## 4. Visual Roster (8 Layouts · 28 Half-Body Poses)

### 8 Ring Layouts (`renderer.LAYOUT_STYLES`)
All constrained cleanly within `PetWindow.CW` (`248`) × `PetWindow.CH` (`252`) at default `pet_size = 190`:
- `dock` (白瓷四联底座), `dark_dock` (暗夜玻璃底座 `#141926`), `brooch` (星环徽章下弧), `arc` (纯净下弧四环), `wings` (左右双翼悬浮), `orbit` (四角星轨环绕), `crown` (头顶星冠拱环), `sidebar_r` (右侧竖排挂件).

### 28 Half-Body Chibi Poses (`renderer.POSE_CHOICES` & `renderer.POSE_GROUPS`)
All 16 new character sprites follow consistent chest/waist-up 2-head-tall big-head chibi framing matching `cutout_chin_idle.png`, faithfully cutout from `#00FF00` to `768px`-tall transparent RGBA PNGs:
- **经典合体 (12)**: `chin`, `standing`, `wink`, `sleepy`, `tea`, `coding`, `heart`, `peace`, `happy`, `worried`, `pinch`, `bonk`.
- **DeepSeek 蓝鲸女仆 (4)**:
  - `ds_bust_smile` (`cutout_ds_bust_smile.png`, DeepSeek · 托腮笑)
  - `ds_bust_wink` (`cutout_ds_bust_wink.png`, DeepSeek · 眨眼比心)
  - `ds_bust_peace` (`cutout_ds_bust_peace.png`, DeepSeek · 元气比耶)
  - `ds_bust_shy` (`cutout_ds_bust_shy.png`, DeepSeek · 抱鲸乖巧)
- **Gemini 双子星辰猫娘 (4)**:
  - `gemini_bust_chin` (`cutout_gemini_bust_chin.png`, Gemini · 托腮星眸)
  - `gemini_bust_peace` (`cutout_gemini_bust_peace.png`, Gemini · 元气比耶)
  - `gemini_bust_star` (`cutout_gemini_bust_star.png`, Gemini · 捧水晶星)
  - `gemini_bust_wink` (`cutout_gemini_bust_wink.png`, Gemini · 眨眼招手)
- **Claude 克洛德 (4)**:
  - `claude_bust_book` (`cutout_claude_bust_book.png`, Claude · 抱书微笑)
  - `claude_bust_think` (`cutout_claude_bust_think.png`, Claude · 托腮思考)
  - `claude_bust_tea` (`cutout_claude_bust_tea.png`, Claude · 捧茶悠闲)
  - `claude_bust_wave` (`cutout_claude_bust_wave.png`, Claude · 温柔挥手)
- **GPT 小吉龙娘 (4)**:
  - `gpt_bust_hug` (`cutout_gpt_bust_hug.png`, GPT · 伸手抱抱)
  - `gpt_bust_wink` (`cutout_gpt_bust_wink.png`, GPT · 眨眼托腮)
  - `gpt_bust_peace` (`cutout_gpt_bust_peace.png`, GPT · 元气比耶)
  - `gpt_bust_cheer` (`cutout_gpt_bust_cheer.png`, GPT · 开心挥手)
- **UI Grouping & Random Shuffle**:
  - `GalleryWindow` (`poses` tab) renders all 5 category filter pills from `POSE_GROUPS` (`全部 28` 7×4 grid + per-character 4-card large preview).
  - `PetWindow.on_menu` groups the right-click pose selector into 5 cascading submenus from `POSE_GROUPS`.
  - Supports **weighted random pose cycle** (`next_weighted_pose`, `secrets.SystemRandom`): weight = (draws since last shown)^3, the drawn pose resets to 0, the current pose is never drawn twice in a row. Counters persist in config as `pose_cycle_misses`; the old `pose_cycle_bag` is migrated on the first draw. Interval `pose_cycle_minutes` (1-1440) has presets plus custom input in both the right-click menu and the Control Center.

---

## 5. Critical Invariants & Resolved Pitfalls (Do Not Regress!)

1. **Unified Ring Semantics (`outer = short window`, `inner = weekly`)**:
   - `Codex`, `Claude`, `Antigravity`: `outer_pct/outer_reset` = **5h**, `inner_pct/inner_reset` = **weekly** (DeepSeek: `outer` = ¥2/day, `inner` = ¥14/week).
   - `codex_sidebar_card.py` also reads `five_pct = q.outer_pct`, `week_pct = q.inner_pct`.
2. **Win32 Chromakey (`#ff00fe`) Transparency**:
   - `PetWindow` and `StyledContextMenu` use `-transparentcolor "#ff00fe"`.
   - NEVER alpha-blend card backgrounds against `#ff00fe` (causes pink fringes).
   - Pillow sprites must matte semi-transparent border pixels against `MATTE_RGB = (68, 58, 62)` with hard alpha cutoff (`>= 90`) in `rgba_to_tk_keyed`.
   - Inside `#141926` cards, fade text/borders/dots via `blend_hex("#141926", fg, alpha)` (zero scaling on text).
   - Corner rounding uses explicit 12-segment circular arcs (`_round_rect`), NOT Tk `smooth=True` B-splines (which halve radius).
3. **`ctypes.windll.user32` Isolation**:
   - Always instantiate `ctypes.WinDLL("user32", use_last_error=True)` inside helpers (`win_utils.work_area`, `FullscreenWatcher`) and pass `ctypes.c_void_p` for `GetMonitorInfoW` pointers. Mutating shared `ctypes.windll.user32.GetMonitorInfoW.argtypes` breaks other modules' `MONITORINFO` structs and causes `work_area()` to fall back to `1080` instead of `1032` (making the pet overlap the taskbar).
4. **Executable Caching & Transient Offline Protection**:
   - `find_codex_executable` caches `_CODEX_EXE_CACHE` (12s PS timeout only on cold start); otherwise MSIX `Get-AppxPackage` stalls occasionally caused 30s cycles to drop to `offline`.
   - `fetch_antigravity` uses 28s timeout and stops on `TimeoutExpired` without running legacy `-p /usage`.
   - `merge_quota_update` preserves last live reading across up to `2` consecutive `error` / `offline` polls (`status="partial"`), while applying `unconfigured` immediately.
5. **PyInstaller Hidden Import**:
   - `claude_brimdeck.py` imports `AESGCM` inside a function, so `--hidden-import cryptography.hazmat.primitives.ciphers.aead` is mandatory when bundling.
6. **Idle CPU budget (measured ~2% of one core with live polling, was ~4%)**:
   - 1 ms timer resolution (`timeBeginPeriod`) is held **only while the pet animates** (`pet_window.set_hires_timer`, driven from `animate()`); never call it globally at startup again.
   - `PetWindow.draw()` re-sets the canvas image / coords only when they actually change; re-setting the same image repaints the whole layered window every 100 ms.
   - `CodexSidebarCardController` keeps a pid→exe cache across ticks (`PID_CACHE_TTL` 30 s) and ticks every `IDLE_INTERVAL_MS` (1.5 s) instead of 250 ms while Codex is not running or the card is off.
   - `running_blocker` uses one Toolhelp snapshot (`win_utils.running_exe_names`) instead of opening every process.
7. **Polling robustness**:
   - `poll_loop` keeps per-provider in-flight futures: a slow provider (agy up to 28 s) never delays the others. Start it only through `App._ensure_poller()` (single thread, also when leaving demo mode).
   - `_fetch_codex_via_cli` has a kill watchdog at the deadline; `readline()` would otherwise block forever if the CLI hangs silently.
   - HTTP calls reuse a per-thread `requests.Session` (`providers._session`).
8. **Current Polling & Config Values (`config.json` defaults)**:
   - `refresh_seconds = 30`, `claude_refresh_seconds = 120` (both floor-clamped at `>= 30s`), `bubble_hide_delay = 1.0`, `bubble_mode = "hover"`.

---

## 6. Suggested Next Steps for Claude

1. **Interactive Numeric / API Key Inputs in Control Center Settings Tab**: Add inline/dialog custom input pills for arbitrary `refresh_seconds`, `pet_size`, and DeepSeek budget values, plus an in-app Antigravity/Codex CLI path picker.
2. **DeepSeek Daily/Weekly Chart or Usage Sparkline**: `deepseek_tracker.json` could log daily history points and plot a 7-day mini spend bar chart inside the Overview card.
3. **Mouse-Interaction Animations & Reset Celebrations**: Match pet celebration pose to whichever model just reset, or auto-switch to DeepSeek / Gemini / Claude / GPT avatar when clicking a specific provider's ring.
4. **Auto-Updater / Portable Config Export**: Add backup/restore of non-secret layout preferences from the Settings tab (`redact_config` helper already exists in `config_store.py`).
5. **Antigravity Direct IPC**: done via the app's local service; the 28s `agy usage --json` call remains only as the fallback when the app is closed.
