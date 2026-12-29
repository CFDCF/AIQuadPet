# -*- coding: utf-8 -*-
"""Windows integration helpers: multi-monitor work area, fullscreen watcher, process scanner, cursor, single-instance."""
from __future__ import annotations

import logging
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

from PIL import Image, ImageDraw

IS_WIN = sys.platform.startswith("win")
CREATE_NO_WINDOW = 0x08000000
log = logging.getLogger("ai_quad_pet")

OPEN_HAND = """\
.......XX.......
...XX.X..XXX....
..X..XX..X..X...
..X..XX..X..X.X.
...X..X..X..XX.X
...X..X..X..X..X
.XX.X........X.X
X..XX..........X
X...X.........X.
.X............X.
..X...........X.
..X..........X..
...X.........X..
....X.......X...
.....X......X...
.....XXXXXXXX..."""


def _write_cur(img: Image.Image, path: Path, hx: int, hy: int) -> None:
    import struct

    rgba = img.convert("RGBA")
    w, h = rgba.size
    px = rgba.load()
    xor, andm = bytearray(), bytearray()
    row = ((w + 31) // 32) * 4
    for y in range(h - 1, -1, -1):
        bits = bytearray(row)
        for x in range(w):
            r, g, b, a = px[x, y]
            xor += bytes((b, g, r, a))
            if a < 128:
                bits[x // 8] |= 0x80 >> (x % 8)
        andm += bits
    bih = struct.pack("<IiiHHIIiiII", 40, w, h * 2, 1, 32, 0, len(xor) + len(andm), 0, 0, 0, 0)
    data = bih + bytes(xor) + bytes(andm)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        f.write(struct.pack("<HHH", 0, 2, 1))
        f.write(struct.pack("<BBBBHHII", w, h, 0, 0, hx, hy, len(data), 22))
        f.write(data)


def palm_cursor(path: Path) -> str:
    """Create and return Tk cursor path for classic open-hand grab cursor."""
    if not IS_WIN:
        return "hand2"
    try:
        if not path.exists():
            img = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
            px = img.load()
            for y, row in enumerate(OPEN_HAND.splitlines()):
                for x, ch in enumerate(row):
                    if ch == "X":
                        px[x, y] = (0, 0, 0, 255)
            for seed in ((8, 10), (4, 2), (7, 1), (10, 2), (13, 4), (2, 8)):
                if px[seed][3] == 0:
                    ImageDraw.floodfill(img, seed, (255, 255, 255, 255))
            _write_cur(img, path, 8, 8)
        return "@" + str(path).replace("\\", "/")
    except Exception:  # noqa: BLE001
        return "hand2"


def work_area(x: int, y: int, root=None) -> tuple[int, int, int, int]:
    """Return monitor work area (excluding taskbar) for point (x, y); supports negative coords."""
    if IS_WIN:
        try:
            import ctypes
            from ctypes import wintypes

            class MONITORINFO(ctypes.Structure):
                _fields_ = [
                    ("cbSize", wintypes.DWORD),
                    ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT),
                    ("dwFlags", wintypes.DWORD),
                ]

            u = ctypes.WinDLL("user32", use_last_error=True)
            u.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
            u.MonitorFromPoint.restype = wintypes.HMONITOR
            u.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.c_void_p]
            u.GetMonitorInfoW.restype = wintypes.BOOL
            hmon = u.MonitorFromPoint(wintypes.POINT(int(x), int(y)), 2)
            mi = MONITORINFO()
            mi.cbSize = ctypes.sizeof(MONITORINFO)
            if u.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                r = mi.rcWork
                return r.left, r.top, r.right, r.bottom
        except Exception:  # noqa: BLE001
            pass
    if root is not None:
        return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()
    return 0, 0, 1920, 1080


def is_fullscreen_rect(
    cx: int,
    cy: int,
    cw: int,
    ch: int,
    ml: int,
    mt: int,
    mr: int,
    mb: int,
    zoomed: bool,
    style: int,
) -> bool:
    """Universal fullscreen check ported from Codex Maid Widget (`edge-fullscreen.cjs`).

    Compares foreground window CLIENT area against full monitor bounds with 2px tolerance,
    while excluding ordinary maximized windows that retain native caption/resize borders.
    """
    if zoomed and (style & 0x00C40000) != 0:
        return False
    if cw <= 0 or ch <= 0 or mr <= ml or mb <= mt:
        return False
    return (
        abs(cx - ml) <= 2
        and abs(cy - mt) <= 2
        and abs(cx + cw - mr) <= 2
        and abs(cy + ch - mb) <= 2
    )


class FullscreenWatcher:
    """Detect any foreground fullscreen client on Windows (browser-agnostic, DPI-aware, 2-miss debounce)."""

    SHELL_CLASSES = (
        "Progman",
        "WorkerW",
        "Shell_TrayWnd",
        "Shell_SecondaryTrayWnd",
        "Windows.UI.Core.CoreWindow",
        "XamlExplorerHostIslandWindow",
    )

    def __init__(self):
        import ctypes
        from ctypes import wintypes

        self.ct, self.wt = ctypes, wintypes
        u = ctypes.WinDLL("user32", use_last_error=True)
        u.GetForegroundWindow.restype = wintypes.HWND
        u.GetAncestor.restype = wintypes.HWND
        u.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        u.MonitorFromWindow.restype = wintypes.HMONITOR
        u.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        u.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.c_void_p]
        u.GetMonitorInfoW.restype = wintypes.BOOL
        u.GetWindowLongW.restype = ctypes.c_long
        u.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        for name in ("IsWindow", "IsIconic", "IsZoomed", "IsWindowVisible"):
            getattr(u, name).argtypes = [wintypes.HWND]
        self.u = u
        self.fs_hwnd = None
        self.fs_mon = None
        self.miss = 0

        class MONITORINFO(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD),
            ]

        self.MONITORINFO = MONITORINFO

    def _cls(self, hwnd) -> str:
        buf = self.ct.create_unicode_buffer(256)
        self.u.GetClassNameW(hwnd, buf, 256)
        return buf.value

    def covers_monitor(self, hwnd):
        u = self.u
        if not hwnd or not u.IsWindow(hwnd) or u.IsIconic(hwnd) or not u.IsWindowVisible(hwnd):
            return None
        if self._cls(hwnd) in self.SHELL_CLASSES:
            return None
        cr = self.wt.RECT()
        pt = self.wt.POINT(0, 0)
        if not u.GetClientRect(hwnd, self.ct.byref(cr)):
            return None
        if not u.ClientToScreen(hwnd, self.ct.byref(pt)):
            return None
        mi = self.MONITORINFO()
        mi.cbSize = self.ct.sizeof(self.MONITORINFO)
        if not u.GetMonitorInfoW(u.MonitorFromWindow(hwnd, 2), self.ct.byref(mi)):
            return None
        m = mi.rcMonitor
        style = u.GetWindowLongW(hwnd, -16)
        zoomed = bool(u.IsZoomed(hwnd))
        if is_fullscreen_rect(
            pt.x,
            pt.y,
            cr.right - cr.left,
            cr.bottom - cr.top,
            m.left,
            m.top,
            m.right,
            m.bottom,
            zoomed,
            style,
        ):
            return (m.left, m.top, m.right, m.bottom)
        return None

    def is_app_window(self, hwnd) -> bool:
        u = self.u
        if not hwnd or not u.IsWindowVisible(hwnd):
            return False
        style = u.GetWindowLongW(hwnd, -16)
        exstyle = u.GetWindowLongW(hwnd, -20)
        if exstyle & 0x00000080:
            return False
        return (style & 0x00C00000) == 0x00C00000

    def check(self, own_hwnd):
        u = self.u
        fg = u.GetForegroundWindow()
        owner = u.GetAncestor(fg, 3) if fg else None
        if owner and own_hwnd and int(owner) == int(own_hwnd):
            owner = None
        mon = self.covers_monitor(owner) if owner else None
        if mon:
            self.fs_hwnd, self.fs_mon, self.miss = owner, mon, 0
            return mon
        if self.fs_hwnd:
            still = self.covers_monitor(self.fs_hwnd)
            switched = owner and int(owner) != int(self.fs_hwnd) and self.is_app_window(owner)
            if still and not switched:
                self.miss = 0
                return still
            self.miss += 1
            if self.miss < 2:
                return self.fs_mon
            self.fs_hwnd = self.fs_mon = None
        return None


def running_exe_paths() -> list[str]:
    """Return lowercase full exe paths for visible user processes."""
    if not IS_WIN:
        return []
    import ctypes
    from ctypes import wintypes

    psapi, k32 = ctypes.windll.psapi, ctypes.windll.kernel32
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)
    ]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    n = 4096
    while True:
        arr = (wintypes.DWORD * n)()
        got = wintypes.DWORD()
        if not psapi.EnumProcesses(arr, ctypes.sizeof(arr), ctypes.byref(got)):
            raise OSError("EnumProcesses failed")
        cnt = got.value // ctypes.sizeof(wintypes.DWORD)
        if cnt < n:
            break
        n *= 2
    buf = ctypes.create_unicode_buffer(1024)
    paths: list[str] = []
    for pid in arr[:cnt]:
        if not pid:
            continue
        h = k32.OpenProcess(0x1000, False, pid)
        if not h:
            continue
        try:
            size = wintypes.DWORD(1024)
            if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                paths.append(buf.value.lower())
        finally:
            k32.CloseHandle(h)
    return paths


def running_exe_names() -> set[str]:
    """Return lowercase exe basenames of all running processes.

    Uses a single Toolhelp snapshot instead of opening every process, so it is
    ~10x cheaper than running_exe_paths() and fine to call every few seconds.
    """
    if not IS_WIN:
        return set()
    import ctypes
    from ctypes import wintypes

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]

    snap = k32.CreateToolhelp32Snapshot(0x00000002, 0)  # TH32CS_SNAPPROCESS
    if not snap or snap == wintypes.HANDLE(-1).value:
        raise OSError("CreateToolhelp32Snapshot failed")
    names: set[str] = set()
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = k32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            names.add(entry.szExeFile.lower())
            ok = k32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        k32.CloseHandle(snap)
    return names


def running_blocker(names: list[str]) -> str | None:
    """Return blocking executable basename if any configured blocker (e.g. PotPlayer) is running."""
    if not IS_WIN or not names:
        return None
    targets = {str(x).lower() for x in names if x}
    try:
        hits = targets & running_exe_names()
    except OSError:
        return None
    return min(hits) if hits else None


def kill_other_instances(script_name: str = "ai_quad_pet.py") -> None:
    """Ensure only one desktop pet instance runs at a time."""
    if not IS_WIN:
        return
    me = os.getpid()
    ppid = os.getppid()
    if getattr(sys, "frozen", False):
        cond = f"$_.Name -eq '{Path(sys.executable).name}'"
    else:
        cond = f"$_.Name -like 'python*' -and $_.CommandLine -like '*{script_name}*'"
    ps = (
        "Get-CimInstance Win32_Process | Where-Object { "
        + cond
        + f" -and $_.ProcessId -ne {me} -and $_.ProcessId -ne {ppid} -and $_.ParentProcessId -ne {me} }} | "
        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue; $_.ProcessId }"
    )
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
            capture_output=True, text=True, timeout=12, creationflags=CREATE_NO_WINDOW,
        )
        killed = [x for x in res.stdout.split() if x.isdigit()]
        if killed:
            log.info("closed older instances: %s", killed)
    except Exception:  # noqa: BLE001
        pass


def clean_stale_runtime_dirs(bundle_dir: str | None = None, min_age_s: float = 600.0) -> int:
    """Delete unpacked-exe folders left behind by killed instances; returns how many.

    Only touches `_MEI*` siblings of our own bundle inside AIQuadPet\\runtime, never the
    shared Temp folder. Windows refuses to rename a folder whose DLLs are loaded, so a
    running instance is never damaged.
    """
    bundle_dir = bundle_dir or getattr(sys, "_MEIPASS", None)
    if not bundle_dir:
        return 0
    own = Path(bundle_dir)
    root = own.parent
    if (root.name.lower(), root.parent.name.lower()) != ("runtime", "aiquadpet"):
        return 0
    removed = 0
    for d in root.glob("_MEI*"):
        try:
            if d == own or not d.is_dir() or time.time() - d.stat().st_mtime < min_age_s:
                continue
            trash = d if d.name.endswith(".old") else d.rename(d.with_name(d.name + ".old"))
            shutil.rmtree(trash)
            removed += 1
        except OSError:
            continue
    return removed


def listening_tcp_ports(pid: int) -> set[int]:
    """Return the IPv4 TCP ports that process ``pid`` is listening on (empty on failure)."""
    if not sys.platform.startswith("win"):
        return set()
    try:
        import ctypes

        fn = ctypes.windll.iphlpapi.GetExtendedTcpTable
        size = ctypes.c_ulong(0)
        for _ in range(4):  # the table may grow between the size query and the read
            buf = ctypes.create_string_buffer(size.value or 4)
            # AF_INET = 2, TCP_TABLE_OWNER_PID_LISTENER = 3
            rc = fn(buf, ctypes.byref(size), False, 2, 3, 0)
            if rc == 0:
                break
            if rc != 122:  # ERROR_INSUFFICIENT_BUFFER
                return set()
        else:
            return set()
        count = int.from_bytes(buf.raw[:4], "little")
        ports: set[int] = set()
        for i in range(count):
            # MIB_TCPROW_OWNER_PID: state, localAddr, localPort (network order), remoteAddr, remotePort, pid
            row = buf.raw[4 + i * 24:28 + i * 24]
            if int.from_bytes(row[20:24], "little") == pid:
                ports.add(int.from_bytes(row[8:10], "big"))
        return ports
    except Exception:  # noqa: BLE001
        return set()
