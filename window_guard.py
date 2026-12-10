"""
前台窗口检测（v2.0）：仅在目标应用窗口激活时响应热键，杜绝跨软件误触。
"""

import ctypes
import sys
from typing import Iterable


def get_foreground_title() -> str:
    if sys.platform != "win32":
        return ""
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        length = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value
    except Exception:
        return ""


def is_target_window_active(keywords: Iterable[str]) -> bool:
    title = get_foreground_title().lower()
    return any(str(k).lower() in title for k in keywords)
