"""
Windows 原生 UI Automation (UIA) 直读直写桥接模块（v2.3）

- 零第三方依赖：基于 Python 标准库 ctypes 直接调用 UIAutomationCore COM 接口
- 优先通过 ValuePattern（读写 + 写后读回校验）与 TextPattern（只读回退）直接操作焦点编辑框
- 若目标控件不支持（如部分 Electron / WebView 自绘富文本输入框），静默返回 False/空，
  交由主流程无缝回落到全格式无损剪贴板保护链路
- 所有 COM 指针与 BSTR 均在 finally 中严格释放，防止内存/句柄泄漏
"""

import ctypes
import sys
import uuid
from ctypes import wintypes
from typing import Optional, Tuple

# UIA 允许直读直写的控件类型：Edit (50004) / Document (50030)
ALLOWED_CONTROL_TYPES = frozenset({50004, 50030})
UIA_ValuePatternId = 10002
UIA_TextPatternId = 10014

COINIT_MULTITHREADED = 0x0
CLSCTX_INPROC_SERVER = 0x1
RPC_E_CHANGED_MODE = 0x80010106


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_str(cls, s: str) -> "_GUID":
        return cls.from_buffer_copy(uuid.UUID(s).bytes_le)


if sys.platform == "win32":
    _ole32 = ctypes.windll.ole32
    _oleaut32 = ctypes.windll.oleaut32

    _ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    _ole32.CoInitializeEx.restype = ctypes.c_long
    _ole32.CoCreateInstance.argtypes = [
        ctypes.POINTER(_GUID),
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_GUID),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    _ole32.CoCreateInstance.restype = ctypes.c_long
    _oleaut32.SysAllocString.argtypes = [wintypes.LPCWSTR]
    _oleaut32.SysAllocString.restype = ctypes.c_void_p
    _oleaut32.SysFreeString.argtypes = [ctypes.c_void_p]
    _oleaut32.SysFreeString.restype = None

    _CLSID_CUIAutomation = _GUID.from_str("{ff48dba4-60ef-4201-aa87-54103eef594e}")
    _IID_IUIAutomation = _GUID.from_str("{30cbe57d-d9d0-452a-ab13-7ac5ac4825ee}")
    _IID_IUIAutomationValuePattern = _GUID.from_str("{a94cd8b1-0844-4cd6-9d2d-640537ab39e9}")
    _IID_IUIAutomationTextPattern = _GUID.from_str("{32eba289-3583-42c9-9c59-3b6d9a1e9b6a}")
else:
    _ole32 = None
    _oleaut32 = None


def _com_call(ptr: ctypes.c_void_p, slot: int, restype, *argtypes):
    vtable = ctypes.cast(ptr, ctypes.POINTER(ctypes.c_void_p))[0]
    fn_addr = ctypes.cast(vtable, ctypes.POINTER(ctypes.c_void_p))[slot]
    proto = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    return proto(fn_addr)


def _release(ptr: Optional[ctypes.c_void_p]) -> None:
    if ptr is not None and ptr.value:
        try:
            _com_call(ptr, 2, ctypes.c_ulong)(ptr)
        except Exception:
            pass
        ptr.value = None


def _read_bstr(bstr: ctypes.c_void_p) -> str:
    if not bstr.value:
        return ""
    try:
        return ctypes.wstring_at(bstr.value) or ""
    finally:
        _oleaut32.SysFreeString(bstr)


def _create_uia() -> Optional[ctypes.c_void_p]:
    if _ole32 is None:
        return None
    hr_init = _ole32.CoInitializeEx(None, COINIT_MULTITHREADED) & 0xFFFFFFFF
    # 允许 S_OK (0), S_FALSE (1), 以及 RPC_E_CHANGED_MODE（当前线程已用其他套间初始化）
    if hr_init not in (0, 1, RPC_E_CHANGED_MODE):
        return None
    uia = ctypes.c_void_p()
    hr = _ole32.CoCreateInstance(
        ctypes.byref(_CLSID_CUIAutomation),
        None,
        CLSCTX_INPROC_SERVER,
        ctypes.byref(_IID_IUIAutomation),
        ctypes.byref(uia),
    )
    if hr != 0 or not uia.value:
        return None
    return uia


def _get_control_type(elem: ctypes.c_void_p) -> int:
    ctype = ctypes.c_int()
    hr = _com_call(elem, 21, ctypes.c_long, ctypes.POINTER(ctypes.c_int))(
        elem, ctypes.byref(ctype)
    )
    return ctype.value if hr == 0 else -1


def _read_from_element(elem: ctypes.c_void_p) -> Tuple[bool, str]:
    ctype = _get_control_type(elem)
    if ctype not in ALLOWED_CONTROL_TYPES:
        return False, ""

    # 1. 优先 ValuePattern（要求非只读）
    vp = ctypes.c_void_p()
    try:
        hr = _com_call(
            elem, 14, ctypes.c_long, ctypes.c_int, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)
        )(elem, UIA_ValuePatternId, ctypes.byref(_IID_IUIAutomationValuePattern), ctypes.byref(vp))
        if hr == 0 and vp.value:
            ro = wintypes.BOOL()
            hr_ro = _com_call(vp, 5, ctypes.c_long, ctypes.POINTER(wintypes.BOOL))(
                vp, ctypes.byref(ro)
            )
            if hr_ro == 0 and not ro.value:
                bstr = ctypes.c_void_p()
                hr_val = _com_call(vp, 4, ctypes.c_long, ctypes.POINTER(ctypes.c_void_p))(
                    vp, ctypes.byref(bstr)
                )
                if hr_val == 0:
                    return True, _read_bstr(bstr)
    finally:
        _release(vp)

    # 2. 回退 TextPattern.DocumentRange.GetText(-1)（只读读取）
    tp = ctypes.c_void_p()
    dr = ctypes.c_void_p()
    try:
        hr = _com_call(
            elem, 14, ctypes.c_long, ctypes.c_int, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)
        )(elem, UIA_TextPatternId, ctypes.byref(_IID_IUIAutomationTextPattern), ctypes.byref(tp))
        if hr == 0 and tp.value:
            hr_dr = _com_call(tp, 7, ctypes.c_long, ctypes.POINTER(ctypes.c_void_p))(
                tp, ctypes.byref(dr)
            )
            if hr_dr == 0 and dr.value:
                bstr = ctypes.c_void_p()
                hr_gt = _com_call(
                    dr, 12, ctypes.c_long, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)
                )(dr, -1, ctypes.byref(bstr))
                if hr_gt == 0:
                    return True, _read_bstr(bstr)
    finally:
        _release(dr)
        _release(tp)

    return False, ""


def _write_to_element(elem: ctypes.c_void_p, text: str) -> bool:
    ctype = _get_control_type(elem)
    if ctype not in ALLOWED_CONTROL_TYPES:
        return False

    vp = ctypes.c_void_p()
    try:
        hr = _com_call(
            elem, 14, ctypes.c_long, ctypes.c_int, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)
        )(elem, UIA_ValuePatternId, ctypes.byref(_IID_IUIAutomationValuePattern), ctypes.byref(vp))
        if hr != 0 or not vp.value:
            return False

        ro = wintypes.BOOL()
        hr_ro = _com_call(vp, 5, ctypes.c_long, ctypes.POINTER(wintypes.BOOL))(
            vp, ctypes.byref(ro)
        )
        if hr_ro != 0 or ro.value:
            return False

        bstr_new = _oleaut32.SysAllocString(text)
        if not bstr_new:
            return False
        try:
            hr_set = _com_call(vp, 3, ctypes.c_long, ctypes.c_void_p)(vp, bstr_new)
        finally:
            _oleaut32.SysFreeString(bstr_new)
        if hr_set != 0:
            return False

        # 写后立即读回校验，避免部分 WebView/Electron 假成功（SetValue 返回 0 但 DOM 未更新）
        bstr_check = ctypes.c_void_p()
        hr_val = _com_call(vp, 4, ctypes.c_long, ctypes.POINTER(ctypes.c_void_p))(
            vp, ctypes.byref(bstr_check)
        )
        if hr_val != 0:
            return False
        read_back = _read_bstr(bstr_check)
        # 兼容 Win32 控件将 \n 规范化为 \r\n 的情况
        norm_expected = text.replace("\r\n", "\n").strip()
        norm_actual = read_back.replace("\r\n", "\n").strip()
        return norm_actual == norm_expected
    finally:
        _release(vp)


def try_read_focused_text() -> Tuple[bool, str]:
    """尝试通过 UIA 直接读取当前焦点可编辑控件文本。"""
    if sys.platform != "win32":
        return False, ""
    uia = None
    elem = ctypes.c_void_p()
    try:
        uia = _create_uia()
        if not uia:
            return False, ""
        # IUIAutomation::GetFocusedElement (slot 8)
        hr = _com_call(uia, 8, ctypes.c_long, ctypes.POINTER(ctypes.c_void_p))(
            uia, ctypes.byref(elem)
        )
        if hr != 0 or not elem.value:
            return False, ""
        return _read_from_element(elem)
    except Exception:
        return False, ""
    finally:
        _release(elem)
        _release(uia)


def try_write_focused_text(text: str) -> bool:
    """尝试通过 UIA 直接写入当前焦点可编辑控件（含写后读回校验）。"""
    if sys.platform != "win32":
        return False
    uia = None
    elem = ctypes.c_void_p()
    try:
        uia = _create_uia()
        if not uia:
            return False
        hr = _com_call(uia, 8, ctypes.c_long, ctypes.POINTER(ctypes.c_void_p))(
            uia, ctypes.byref(elem)
        )
        if hr != 0 or not elem.value:
            return False
        return _write_to_element(elem, text)
    except Exception:
        return False
    finally:
        _release(elem)
        _release(uia)


def try_read_hwnd_text(hwnd: int) -> Tuple[bool, str]:
    """通过窗口句柄 HWND 直接读取文本（供测试或指定控件直读）。"""
    if sys.platform != "win32" or not hwnd or hwnd <= 0:
        return False, ""
    uia = None
    elem = ctypes.c_void_p()
    try:
        uia = _create_uia()
        if not uia:
            return False, ""
        # IUIAutomation::ElementFromHandle (slot 6)
        hr = _com_call(uia, 6, ctypes.c_long, wintypes.HWND, ctypes.POINTER(ctypes.c_void_p))(
            uia, wintypes.HWND(hwnd), ctypes.byref(elem)
        )
        if hr != 0 or not elem.value:
            return False, ""
        return _read_from_element(elem)
    except Exception:
        return False, ""
    finally:
        _release(elem)
        _release(uia)


def try_write_hwnd_text(hwnd: int, text: str) -> bool:
    """通过窗口句柄 HWND 直接写入文本并读回校验。"""
    if sys.platform != "win32" or not hwnd or hwnd <= 0:
        return False
    uia = None
    elem = ctypes.c_void_p()
    try:
        uia = _create_uia()
        if not uia:
            return False
        hr = _com_call(uia, 6, ctypes.c_long, wintypes.HWND, ctypes.POINTER(ctypes.c_void_p))(
            uia, wintypes.HWND(hwnd), ctypes.byref(elem)
        )
        if hr != 0 or not elem.value:
            return False
        return _write_to_element(elem, text)
    except Exception:
        return False
    finally:
        _release(elem)
        _release(uia)
