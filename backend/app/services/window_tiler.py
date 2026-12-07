import sys
import time
import asyncio
from typing import Tuple, Dict, Any, List, Optional
from app.core.logging import logger

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32

    class RECT(ctypes.Structure):
        _fields_ = [
            ('left', wintypes.LONG),
            ('top', wintypes.LONG),
            ('right', wintypes.LONG),
            ('bottom', wintypes.LONG)
        ]

    class MONITORINFOEX(ctypes.Structure):
        _fields_ = [
            ('cbSize', wintypes.DWORD),
            ('rcMonitor', RECT),
            ('rcWork', RECT),
            ('dwFlags', wintypes.DWORD),
            ('szDevice', wintypes.WCHAR * 32)
        ]
else:
    user32 = None


def get_all_monitors() -> List[Dict[str, Any]]:
    """
    Detects all active physical/virtual monitors connected to the Windows system.
    Returns list of dicts with work area, monitor bounds, and primary flag.
    """
    if sys.platform != "win32" or not user32:
        return [{"index": 0, "device": "DISPLAY1", "is_primary": True, "left": 0, "top": 0, "width": 1920, "height": 1032}]

    monitors: List[Dict[str, Any]] = []

    def monitor_enum_proc(hMonitor, hdcMonitor, lprcMonitor, dwData):
        mi = MONITORINFOEX()
        mi.cbSize = ctypes.sizeof(MONITORINFOEX)
        if user32.GetMonitorInfoW(hMonitor, ctypes.byref(mi)):
            is_primary = bool(mi.dwFlags & 1)
            w = mi.rcWork.right - mi.rcWork.left
            h = mi.rcWork.bottom - mi.rcWork.top
            monitors.append({
                "index": len(monitors),
                "device": str(mi.szDevice),
                "is_primary": is_primary,
                "left": int(mi.rcWork.left),
                "top": int(mi.rcWork.top),
                "width": int(w),
                "height": int(h),
                "monitor_rect": (int(mi.rcMonitor.left), int(mi.rcMonitor.top), int(mi.rcMonitor.right), int(mi.rcMonitor.bottom)),
                "work_rect": (int(mi.rcWork.left), int(mi.rcWork.top), int(mi.rcWork.right), int(mi.rcWork.bottom))
            })
        return True

    MONITORENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(RECT), wintypes.LPARAM)
    try:
        user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(monitor_enum_proc), 0)
    except Exception as e:
        logger.warning(f"Lỗi EnumDisplayMonitors: {e}")

    if not monitors:
        return [{"index": 0, "device": "DISPLAY1", "is_primary": True, "left": 0, "top": 0, "width": 1920, "height": 1032}]

    return monitors


def get_screen_work_area(
    monitor: str = "primary",
    prefer_secondary: Optional[bool] = None
) -> Tuple[int, int, int, int]:
    """
    Returns (left, top, usable_width, usable_height) of Windows work area.
    monitor can be:
    - 'primary': guarantees placement on the primary monitor (X >= 0, in front of user)
    - 'secondary': uses secondary monitor if connected, falls back to primary
    - 'auto': uses secondary if available, else primary
    """
    monitors = get_all_monitors()
    target_secondary = prefer_secondary is True or monitor in ["secondary", "auto"]

    if target_secondary and len(monitors) > 1:
        # Tìm màn hình phụ (is_primary == False)
        for m in monitors:
            if not m["is_primary"]:
                logger.info(f"Đã chọn MÀN HÌNH PHỤ: {m['device']} tại ({m['left']}, {m['top']}), kích thước {m['width']}x{m['height']}")
                return (m["left"], m["top"], m["width"], m["height"])

    # Mặc định luôn ưu tiên MÀN HÌNH CHÍNH (đảm bảo cửa sổ luôn hiện trước mắt người dùng)
    for m in monitors:
        if m["is_primary"]:
            logger.info(f"Đã chọn MÀN HÌNH CHÍNH: {m['device']} tại ({m['left']}, {m['top']}), kích thước {m['width']}x{m['height']}")
            return (m["left"], m["top"], m["width"], m["height"])

    return (monitors[0]["left"], monitors[0]["top"], monitors[0]["width"], monitors[0]["height"])


def calculate_10_grid_bounds(
    index: int = 0,
    total: int = 10,
    cols: int = 5,
    rows: int = 2,
    monitor: str = "primary",
    prefer_secondary: Optional[bool] = None,
    account_id: Optional[int] = None,
) -> Dict[str, int]:
    """
    Calculates exact (x, y, width, height) to tile up to 10 windows
    evenly across the selected monitor (primary or secondary).
    Default 5 columns x 2 rows = 10 slots cleanly filling the screen.
    When account_id is provided, maps 1-10 and 11-20 (and so on) to fixed slots 0-9.
    """
    left_offset, top_offset, screen_w, screen_h = get_screen_work_area(
        monitor=monitor,
        prefer_secondary=prefer_secondary
    )

    col_count = max(1, cols)
    row_count = max(1, rows)

    win_w = screen_w // col_count
    win_h = screen_h // row_count

    effective_index = ((account_id - 1) % (col_count * row_count)) if (account_id and account_id >= 1) else index
    col = effective_index % col_count
    row = (effective_index // col_count) % row_count

    x = left_offset + (col * win_w)
    y = top_offset + (row * win_h)

    return {
        "x": x,
        "y": y,
        "width": win_w,
        "height": win_h,
        "col": col,
        "row": row
    }


def find_and_tile_window(
    title_keyword: str,
    x: int,
    y: int,
    width: int,
    height: int,
    username: Optional[str] = None,
    maximize: bool = False
) -> bool:
    """
    Locates top-level visible window containing title_keyword or username and positions/sizes it.
    If maximize is True or dimensions match full screen, native Windows SW_MAXIMIZE is used.
    """
    if sys.platform != "win32" or not user32:
        return False

    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    found_hwnds: List[int] = []

    def enum_callback(hwnd, lparam):
        if user32.IsWindowVisible(hwnd):
            length = user32.GetWindowTextLengthW(hwnd)
            if length > 0:
                buff = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buff, length + 1)
                val = buff.value.lower()
                matched = False
                if title_keyword and title_keyword.lower() in val:
                    matched = True
                elif username and username.lower() in val:
                    matched = True
                if matched:
                    found_hwnds.append(hwnd)
        return True

    user32.EnumWindows(WNDENUMPROC(enum_callback), 0)

    # SWP_SHOWWINDOW = 0x0040
    flags = 0x0040
    _, _, screen_w, screen_h = get_screen_work_area()
    should_maximize = maximize or (width >= screen_w - 60 and height >= screen_h - 100)

    for hwnd in found_hwnds:
        try:
            if should_maximize:
                # Di chuyển tới đúng màn hình (x, y) TRƯỚC khi phóng to (SW_MAXIMIZE = 3) để không nhầm màn chính
                user32.ShowWindow(hwnd, 9)
                user32.SetWindowPos(hwnd, 0, x, y, width, height, flags)
                user32.ShowWindow(hwnd, 3)
            else:
                # SW_RESTORE = 9
                user32.ShowWindow(hwnd, 9)
                user32.SetWindowPos(hwnd, 0, x, y, width, height, flags)
            # Luôn đưa cửa sổ lên mặt tiền màn hình
            user32.SetForegroundWindow(hwnd)
        except Exception:
            pass

    return len(found_hwnds) > 0


async def async_tile_account_window(
    account_id: int,
    bounds: Dict[str, int],
    username: Optional[str] = None,
    max_retries: int = 10,
    delay: float = 0.5
) -> bool:
    """
    Tries repeatedly to position the browser window for the specified account ID.
    Window title is expected to contain `[Acc #{account_id}]` or `@username`.
    """
    if sys.platform != "win32":
        return False

    title_key = f"[Acc #{account_id}]"
    clean_username = username.lstrip("@").strip() if username else None
    maximize = bool(bounds.get("maximize", False))

    for _ in range(max_retries):
        await asyncio.sleep(delay)
        if find_and_tile_window(
            title_keyword=title_key,
            x=bounds.get("x", 0),
            y=bounds.get("y", 0),
            width=bounds.get("width", 1920),
            height=bounds.get("height", 1080),
            username=clean_username,
            maximize=maximize
        ):
            mode_str = "MAXIMIZED" if (maximize or bounds.get("width", 0) >= 1800) else f"{bounds.get('width')}x{bounds.get('height')}"
            logger.info(f"Đã định vị cửa sổ Acc #{account_id} ({mode_str}) tại ({bounds.get('x')}, {bounds.get('y')})")
            return True

    return False
