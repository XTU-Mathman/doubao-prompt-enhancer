"""
Windows DPAPI 本地密钥加密模块（v2.4）

- 使用当前 Windows 登录用户凭据对 API Key 进行本地加密（CryptProtectData / CryptUnprotectData）
- 加密后格式为 `dpapi:<base64>`，避免 config.json 明文落盘敏感密钥
- 仅当前 Windows 用户在当前设备可解密；非 Windows 平台优雅回落
"""

import base64
import ctypes
import logging
import sys
from ctypes import wintypes

DPAPI_PREFIX = "dpapi:"
CRYPTPROTECT_UI_FORBIDDEN = 0x01
_DESCRIPTION = "DoubaoPromptEnhancer"

_logger = logging.getLogger("doubao_enhancer")

if sys.platform == "win32":

    class _DATA_BLOB(ctypes.Structure):
        _fields_ = [
            ("cbData", wintypes.DWORD),
            ("pbData", ctypes.POINTER(ctypes.c_char)),
        ]

    _crypt32 = ctypes.windll.crypt32
    _kernel32 = ctypes.windll.kernel32

    _crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        wintypes.LPCWSTR,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DATA_BLOB),
    ]
    _crypt32.CryptProtectData.restype = wintypes.BOOL

    _crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DATA_BLOB),
    ]
    _crypt32.CryptUnprotectData.restype = wintypes.BOOL

    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    _kernel32.LocalFree.restype = ctypes.c_void_p
else:
    _crypt32 = None
    _kernel32 = None


def is_encrypted(value: str) -> bool:
    """判断字符串是否已为 DPAPI 加密格式。"""
    return isinstance(value, str) and value.startswith(DPAPI_PREFIX)


def protect_secret(plaintext: str) -> str:
    """使用 Windows DPAPI 加密明文密钥，返回 `dpapi:<base64>`。"""
    text = str(plaintext or "").strip()
    if not text:
        return ""
    if is_encrypted(text):
        return text
    if sys.platform != "win32" or _crypt32 is None or _kernel32 is None:
        return text

    try:
        raw = text.encode("utf-8")
        buf = ctypes.create_string_buffer(raw, len(raw))
        blob_in = _DATA_BLOB(len(raw), buf)
        blob_out = _DATA_BLOB()

        ok = _crypt32.CryptProtectData(
            ctypes.byref(blob_in),
            _DESCRIPTION,
            None,
            None,
            None,
            CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(blob_out),
        )
        if not ok or not blob_out.pbData:
            _logger.warning("DPAPI 加密失败，将保留原值。")
            return text

        try:
            encrypted = ctypes.string_at(blob_out.pbData, blob_out.cbData)
        finally:
            _kernel32.LocalFree(blob_out.pbData)
        return DPAPI_PREFIX + base64.b64encode(encrypted).decode("ascii")
    except Exception as exc:
        _logger.warning(f"DPAPI 加密异常：{exc}")
        return text


def unprotect_secret(stored: str) -> str:
    """解密 `dpapi:<base64>` 密文；非密文原样返回；解密失败返回空串以防将密文发出。"""
    text = str(stored or "").strip()
    if not text:
        return ""
    if not is_encrypted(text):
        return text
    if sys.platform != "win32" or _crypt32 is None or _kernel32 is None:
        _logger.warning("当前环境不支持 DPAPI 解密。")
        return ""

    try:
        payload = base64.b64decode(text[len(DPAPI_PREFIX) :])
        if not payload:
            return ""
        buf = ctypes.create_string_buffer(payload, len(payload))
        blob_in = _DATA_BLOB(len(payload), buf)
        blob_out = _DATA_BLOB()

        ok = _crypt32.CryptUnprotectData(
            ctypes.byref(blob_in),
            None,
            None,
            None,
            None,
            CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(blob_out),
        )
        if not ok or not blob_out.pbData:
            _logger.warning("DPAPI 解密失败（可能是从其他设备或账户复制的配置）。")
            return ""

        try:
            decrypted = ctypes.string_at(blob_out.pbData, blob_out.cbData)
        finally:
            _kernel32.LocalFree(blob_out.pbData)
        return decrypted.decode("utf-8").strip()
    except Exception as exc:
        _logger.warning(f"DPAPI 解密异常：{exc}")
        return ""
