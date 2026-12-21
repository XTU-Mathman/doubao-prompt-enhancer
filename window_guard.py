"""
前台窗口检测与切窗防误贴模块（v2.3）

- 显式声明 64 位安全的 Win32 user32 函数签名
- 支持检测目标应用窗口标题关键词（防止跨软件误触）
- 支持记录触发时 HWND 并在回填前比对，防止等待 AI 改写期间用户切窗导致贴错
"""

import ctypes
import sys
from ctypes import wintypes
from typing import Iterable

if sys.platform == "win32":
    _user32 = ctypes.windll.user32
    _user32.GetForegroundWindow.argtypes = []
    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    _user32.GetWindowTextLengthW.restype = ctypes.c_int
    _user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetWindowTextW.restype = ctypes.c_int
else:
    _user32 = None


def get_foreground_hwnd() -> int:
    """返回当前前台窗口句柄 HWND；非 Win32 或失败时返回 0。"""
    if _user32 is None:
        return 0
    try:
        hwnd = _user32.GetForegroundWindow()
        return int(hwnd) if hwnd else 0
    except Exception:
        return 0


def get_window_title(hwnd: int) -> str:
    """读取指定 HWND 的窗口标题。"""
    if _user32 is None or not hwnd or hwnd <= 0:
        return ""
    try:
        h = wintypes.HWND(hwnd)
        length = _user32.GetWindowTextLengthW(h)
        buf = ctypes.create_unicode_buffer(length + 1)
        _user32.GetWindowTextW(h, buf, length + 1)
        return buf.value
    except Exception:
        return ""


def get_foreground_title() -> str:
    return get_window_title(get_foreground_hwnd())


def is_same_foreground_window(expected_hwnd: int) -> bool:
    """校验当前前台窗口是否仍为触发时的窗口。若未记录到有效句柄则默认放行。"""
    if not expected_hwnd or expected_hwnd <= 0:
        return True
    return get_foreground_hwnd() == expected_hwnd


def is_target_window_active(keywords: Iterable[str]) -> bool:
    title = get_foreground_title().lower()
    return any(str(k).lower() in title for k in keywords)
