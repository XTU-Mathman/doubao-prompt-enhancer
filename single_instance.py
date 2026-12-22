"""
Windows 单实例互斥锁模块（v2.4）

- 使用 Win32 CreateMutexW 防止双击多次启动导致多个托盘图标与全局热键冲突
- 非 Windows 平台默认放行
"""

import ctypes
import sys
from ctypes import wintypes
from typing import Optional

ERROR_ALREADY_EXISTS = 183
DEFAULT_MUTEX_NAME = "Local\\DoubaoPromptEnhancer_SingleInstance_Mutex"
MB_OK = 0x00000000
MB_ICONINFORMATION = 0x00000040

if sys.platform == "win32":
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    _kernel32.CreateMutexW.restype = wintypes.HANDLE
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _user32.MessageBoxW.argtypes = [
        wintypes.HWND,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.UINT,
    ]
    _user32.MessageBoxW.restype = ctypes.c_int
else:
    _kernel32 = None
    _user32 = None


class SingleInstanceGuard:
    """基于命名互斥量的进程级单实例守卫。"""

    def __init__(self, mutex_name: str = DEFAULT_MUTEX_NAME) -> None:
        self.mutex_name = mutex_name
        self._handle: Optional[int] = None

    def acquire(self) -> bool:
        """尝试获取单实例锁。若已有实例在运行，返回 False。"""
        if sys.platform != "win32" or _kernel32 is None:
            return True

        ctypes.set_last_error(0)
        handle = _kernel32.CreateMutexW(None, False, self.mutex_name)
        last_error = ctypes.get_last_error()
        if not handle:
            # 异常情况下不阻断主程序启动
            return True

        if last_error == ERROR_ALREADY_EXISTS:
            _kernel32.CloseHandle(handle)
            return False

        self._handle = handle
        return True

    def release(self) -> None:
        """释放持有的互斥量句柄。"""
        if self._handle and _kernel32 is not None:
            try:
                _kernel32.CloseHandle(self._handle)
            except Exception:
                pass
            self._handle = None


def notify_already_running() -> None:
    """向用户友好提示程序已在后台运行。"""
    if sys.platform != "win32" or _user32 is None:
        return
    try:
        _user32.MessageBoxW(
            None,
            "豆包意图增强器已在后台运行，请在任务栏右下角系统托盘中查看。",
            "豆包意图增强器",
            MB_OK | MB_ICONINFORMATION,
        )
    except Exception:
        pass
