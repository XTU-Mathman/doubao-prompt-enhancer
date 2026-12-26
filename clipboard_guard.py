"""
Windows 全格式无损剪贴板快照保护模块（v2.3）

- 严格声明 64 位安全的 Win32 user32 / kernel32 ctypes 签名
- 仅拷贝安全可复制的 HGLOBAL 格式白名单（纯文本、截图 DIB/DIBV5/PNG、文件列表 HDROP、
  HTML / RTF 富文本等），规避盲目复制 GDI 句柄或跨进程私有对象导致的崩溃
- 解决 pyperclip 仅支持纯文本、会覆盖用户截图/文件/富文本的痛点
- 非 Windows 平台自动回落至 pyperclip
"""

import ctypes
import sys
import time
from ctypes import wintypes
from typing import List, Optional, Tuple

import pyperclip

# Windows 标准剪贴板格式常量
CF_TEXT = 1
CF_OEMTEXT = 7
CF_DIB = 8
CF_UNICODETEXT = 13
CF_HDROP = 15
CF_LOCALE = 16
CF_DIBV5 = 17

SAFE_STD_FORMATS = frozenset(
    {CF_TEXT, CF_OEMTEXT, CF_DIB, CF_UNICODETEXT, CF_HDROP, CF_LOCALE, CF_DIBV5}
)
SAFE_REGISTERED_NAMES = frozenset(
    {
        "PNG",
        "HTML Format",
        "Rich Text Format",
        "Preferred DropEffect",
        "UniformResourceLocatorW",
    }
)

GMEM_MOVEABLE = 0x0002
MAX_FORMAT_BYTES = 32 * 1024 * 1024  # 单格式上限 32 MB，防止异常大对象 OOM

if sys.platform == "win32":
    _user32 = ctypes.windll.user32
    _kernel32 = ctypes.windll.kernel32

    _user32.OpenClipboard.argtypes = [wintypes.HWND]
    _user32.OpenClipboard.restype = wintypes.BOOL
    _user32.CloseClipboard.argtypes = []
    _user32.CloseClipboard.restype = wintypes.BOOL
    _user32.EmptyClipboard.argtypes = []
    _user32.EmptyClipboard.restype = wintypes.BOOL
    _user32.EnumClipboardFormats.argtypes = [wintypes.UINT]
    _user32.EnumClipboardFormats.restype = wintypes.UINT
    _user32.GetClipboardData.argtypes = [wintypes.UINT]
    _user32.GetClipboardData.restype = ctypes.c_void_p
    _user32.SetClipboardData.argtypes = [wintypes.UINT, ctypes.c_void_p]
    _user32.SetClipboardData.restype = ctypes.c_void_p
    _user32.GetClipboardFormatNameW.argtypes = [wintypes.UINT, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetClipboardFormatNameW.restype = ctypes.c_int
    _user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
    _user32.RegisterClipboardFormatW.restype = wintypes.UINT
    _user32.GetClipboardSequenceNumber.argtypes = []
    _user32.GetClipboardSequenceNumber.restype = wintypes.DWORD

    _kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    _kernel32.GlobalAlloc.restype = ctypes.c_void_p
    _kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    _kernel32.GlobalLock.restype = ctypes.c_void_p
    _kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    _kernel32.GlobalUnlock.restype = wintypes.BOOL
    _kernel32.GlobalSize.argtypes = [ctypes.c_void_p]
    _kernel32.GlobalSize.restype = ctypes.c_size_t
    _kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
    _kernel32.GlobalFree.restype = ctypes.c_void_p
else:
    _user32 = None
    _kernel32 = None


def _open_clipboard_with_retry(retries: int = 8, delay: float = 0.02) -> bool:
    """带重试地打开 Windows 剪贴板，规避与其他进程短暂竞态占用。"""
    if _user32 is None:
        return False
    for _ in range(max(1, retries)):
        if _user32.OpenClipboard(None):
            return True
        time.sleep(delay)
    return False


def _get_format_name(fmt: int) -> str:
    if _user32 is None or fmt < 0xC000:
        return ""
    buf = ctypes.create_unicode_buffer(256)
    length = _user32.GetClipboardFormatNameW(fmt, buf, 256)
    return buf.value if length > 0 else ""


def _is_safe_format(fmt: int) -> bool:
    if fmt in SAFE_STD_FORMATS:
        return True
    if fmt >= 0xC000:
        return _get_format_name(fmt) in SAFE_REGISTERED_NAMES
    return False


def _write_hglobal_format(fmt: int, data: bytes) -> bool:
    """将原始字节写入剪贴板指定格式。SetClipboardData 成功则所有权移交系统。"""
    if _user32 is None or _kernel32 is None:
        return False
    size = max(1, len(data))
    hmem = _kernel32.GlobalAlloc(GMEM_MOVEABLE, size)
    if not hmem:
        return False
    ptr = _kernel32.GlobalLock(hmem)
    if not ptr:
        _kernel32.GlobalFree(hmem)
        return False
    try:
        if data:
            ctypes.memmove(ptr, data, len(data))
        else:
            ctypes.memset(ptr, 0, size)
    finally:
        _kernel32.GlobalUnlock(hmem)

    if not _user32.SetClipboardData(fmt, hmem):
        _kernel32.GlobalFree(hmem)
        return False
    return True


class ClipboardSnapshot:
    """剪贴板全格式快照：支持无损备份与恢复文本、截图、文件列表及富文本。"""

    def __init__(
        self,
        formats: Optional[List[Tuple[int, bytes]]] = None,
        non_text_count: int = 0,
        fallback_text: Optional[str] = None,
        captured_win32: bool = False,
    ) -> None:
        self.formats: List[Tuple[int, bytes]] = formats if formats is not None else []
        self.non_text_count: int = non_text_count
        self._fallback_text: Optional[str] = fallback_text
        self._captured_win32: bool = captured_win32

    @classmethod
    def capture(cls) -> "ClipboardSnapshot":
        """捕获当前系统剪贴板的安全白名单全格式快照。"""
        if _user32 is None or _kernel32 is None:
            try:
                return cls(fallback_text=pyperclip.paste(), captured_win32=False)
            except Exception:
                return cls(fallback_text=None, captured_win32=False)

        formats: List[Tuple[int, bytes]] = []
        non_text_count = 0

        if not _open_clipboard_with_retry():
            # 极罕见：连续重试仍被占用，退回 pyperclip 纯文本备份
            try:
                return cls(fallback_text=pyperclip.paste(), captured_win32=False)
            except Exception:
                return cls(fallback_text=None, captured_win32=False)

        try:
            fmt = 0
            while True:
                fmt = _user32.EnumClipboardFormats(fmt)
                if not fmt:
                    break
                if not _is_safe_format(fmt):
                    continue
                handle = _user32.GetClipboardData(fmt)
                if not handle:
                    continue
                size = _kernel32.GlobalSize(handle)
                if size == 0 or size > MAX_FORMAT_BYTES:
                    continue
                ptr = _kernel32.GlobalLock(handle)
                if not ptr:
                    continue
                try:
                    raw = ctypes.string_at(ptr, size)
                finally:
                    _kernel32.GlobalUnlock(handle)
                formats.append((fmt, raw))
                if fmt not in (CF_TEXT, CF_OEMTEXT, CF_UNICODETEXT, CF_LOCALE):
                    non_text_count += 1
        finally:
            _user32.CloseClipboard()

        return cls(formats=formats, non_text_count=non_text_count, captured_win32=True)

    def restore(self) -> bool:
        """无损恢复捕获时的剪贴板内容。"""
        if not self._captured_win32:
            if self._fallback_text is None:
                return False
            try:
                pyperclip.copy(self._fallback_text)
                return True
            except Exception:
                return False

        if not _open_clipboard_with_retry():
            return False

        restored_any = False
        try:
            if not _user32.EmptyClipboard():
                return False
            if not self.formats:
                return True
            for fmt, raw in self.formats:
                if _write_hglobal_format(fmt, raw):
                    restored_any = True
        finally:
            _user32.CloseClipboard()

        return restored_any


def get_clipboard_sequence_number() -> int:
    """返回当前 Windows 剪贴板全局序列号（每次剪贴板变更递增）；不可用时返回 0。"""
    if _user32 is None:
        return 0
    try:
        return int(_user32.GetClipboardSequenceNumber())
    except Exception:
        return 0


def wait_for_clipboard_change(
    prev_seq: int,
    timeout_sec: float = 0.25,
    poll_interval: float = 0.008,
) -> bool:
    """
    基于 GetClipboardSequenceNumber() 事件等待剪贴板更新，取代固定长 sleep。
    一旦检测到序列号变化立即返回 True；超时返回 False。
    """
    if _user32 is None or prev_seq <= 0:
        time.sleep(min(0.08, max(0.01, timeout_sec)))
        return False

    deadline = time.perf_counter() + max(0.01, float(timeout_sec))
    step = max(0.002, float(poll_interval))
    while time.perf_counter() < deadline:
        cur = get_clipboard_sequence_number()
        if cur != 0 and cur != prev_seq:
            return True
        time.sleep(step)
    return False


def clear_clipboard() -> bool:
    """清空剪贴板（带重试）。"""
    if _user32 is None:
        try:
            pyperclip.copy("")
            return True
        except Exception:
            return False
    if not _open_clipboard_with_retry():
        return False
    try:
        return bool(_user32.EmptyClipboard())
    finally:
        _user32.CloseClipboard()


def get_clipboard_text() -> str:
    """读取剪贴板中的 Unicode 纯文本（带重试，无文本返回空字符串）。"""
    if _user32 is None or _kernel32 is None:
        try:
            return pyperclip.paste() or ""
        except Exception:
            return ""
    if not _open_clipboard_with_retry():
        return ""
    try:
        handle = _user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        ptr = _kernel32.GlobalLock(handle)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr) or ""
        finally:
            _kernel32.GlobalUnlock(handle)
    finally:
        _user32.CloseClipboard()


def set_clipboard_text(text: str) -> bool:
    """写入 Unicode 纯文本至剪贴板（带重试）。"""
    if _user32 is None or _kernel32 is None:
        try:
            pyperclip.copy(text)
            return True
        except Exception:
            return False
    encoded = (text + "\x00").encode("utf-16-le")
    if not _open_clipboard_with_retry():
        return False
    try:
        if not _user32.EmptyClipboard():
            return False
        return _write_hglobal_format(CF_UNICODETEXT, encoded)
    finally:
        _user32.CloseClipboard()
