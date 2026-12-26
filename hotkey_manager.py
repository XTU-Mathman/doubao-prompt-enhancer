"""
Windows 原生全局热键与无钩子组合键发送模块（v3.3）

核心设计：
- 使用 Win32 原生 RegisterHotKey / UnregisterHotKey（而非低级全局键盘钩子 WH_KEYBOARD_LL），
  避免触发 Windows Defender / 杀毒软件误报“键盘记录器”，且不拖慢系统输入响应
- 自带 MOD_NOREPEAT 标志，由操作系统原生防止长按连发抖动
- 独立消息泵线程保障 Win32 线程亲和性（Register/Unregister 均在同一线程完成），支持免重启热更新
- 使用 GetAsyncKeyState 等待修饰键自然松开 + SendInput 原子发送 Ctrl+A/C/V，彻底消除盲等 sleep 与按键粘滞
"""

import ctypes
import logging
import sys
import threading
import time
from ctypes import wintypes
from typing import Callable, Dict, List, Optional, Tuple

logger = logging.getLogger("doubao_enhancer")

# Win32 热键修饰符常量
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

# Win32 消息常量
WM_QUIT = 0x0012
WM_HOTKEY = 0x0312
WM_APP_SYNC = 0x8001
PM_NOREMOVE = 0x0000

# SendInput 常量
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002

# 常用虚拟键码（VK）
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12  # Alt
VK_LWIN = 0x5B
VK_RWIN = 0x5C

MODIFIER_MAP: Dict[str, int] = {
    "alt": MOD_ALT,
    "ctrl": MOD_CONTROL,
    "control": MOD_CONTROL,
    "shift": MOD_SHIFT,
    "win": MOD_WIN,
    "windows": MOD_WIN,
    "super": MOD_WIN,
    "cmd": MOD_WIN,
}

MODIFIER_VK_MAP: Dict[str, Tuple[int, ...]] = {
    "alt": (VK_MENU,),
    "ctrl": (VK_CONTROL,),
    "control": (VK_CONTROL,),
    "shift": (VK_SHIFT,),
    "win": (VK_LWIN, VK_RWIN),
    "windows": (VK_LWIN, VK_RWIN),
    "super": (VK_LWIN, VK_RWIN),
    "cmd": (VK_LWIN, VK_RWIN),
}

SPECIAL_VK_MAP: Dict[str, int] = {
    "space": 0x20,
    "tab": 0x09,
    "enter": 0x0D,
    "return": 0x0D,
    "esc": 0x1B,
    "escape": 0x1B,
    "backspace": 0x08,
    "delete": 0x2E,
    "del": 0x2E,
    "insert": 0x2D,
    "ins": 0x2D,
    "home": 0x24,
    "end": 0x23,
    "page_up": 0x21,
    "pageup": 0x21,
    "page_down": 0x22,
    "pagedown": 0x22,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
    "`": 0xC0,
    "~": 0xC0,
    "-": 0xBD,
    "=": 0xBB,
    "[": 0xDB,
    "]": 0xDD,
    ";": 0xBA,
    "'": 0xDE,
    ",": 0xBC,
    ".": 0xBE,
    "/": 0xBF,
    "\\": 0xDC,
}
for _i in range(1, 25):
    SPECIAL_VK_MAP[f"f{_i}"] = 0x6F + _i  # VK_F1 (0x70) ~ VK_F24 (0x87)

ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _fields_ = [
        ("type", wintypes.DWORD),
        ("union", _INPUT_UNION),
    ]


if sys.platform == "win32":
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    _user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
    _user32.RegisterHotKey.restype = wintypes.BOOL
    _user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.UnregisterHotKey.restype = wintypes.BOOL
    _user32.PeekMessageW.argtypes = [
        ctypes.POINTER(wintypes.MSG),
        wintypes.HWND,
        wintypes.UINT,
        wintypes.UINT,
        wintypes.UINT,
    ]
    _user32.PeekMessageW.restype = wintypes.BOOL
    _user32.GetMessageW.argtypes = [
        ctypes.POINTER(wintypes.MSG),
        wintypes.HWND,
        wintypes.UINT,
        wintypes.UINT,
    ]
    _user32.GetMessageW.restype = wintypes.BOOL
    _user32.PostThreadMessageW.argtypes = [
        wintypes.DWORD,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    _user32.PostThreadMessageW.restype = wintypes.BOOL
    _user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    _user32.GetAsyncKeyState.restype = ctypes.c_short
    _user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    _user32.SendInput.restype = wintypes.UINT

    _kernel32.GetCurrentThreadId.argtypes = []
    _kernel32.GetCurrentThreadId.restype = wintypes.DWORD
else:
    _user32 = None
    _kernel32 = None


def parse_hotkey(spec: str) -> Tuple[int, int]:
    """
    将可读快捷键字符串（如 'alt+q' / 'ctrl+shift+z' / 'f8'）解析为 (fsModifiers, vk)。
    非法格式抛出 ValueError。
    """
    raw = str(spec or "").strip().lower()
    if not raw:
        raise ValueError("快捷键不能为空")

    tokens = [tok.strip() for tok in raw.split("+") if tok.strip()]
    if not tokens:
        raise ValueError(f"无效快捷键格式：{spec}")

    modifiers = 0
    key_tokens: List[str] = []
    for tok in tokens:
        if tok in MODIFIER_MAP:
            modifiers |= MODIFIER_MAP[tok]
        else:
            key_tokens.append(tok)

    if len(key_tokens) != 1:
        raise ValueError(f"快捷键必须且只能包含一个主键（如 alt+q），当前：{spec}")

    key = key_tokens[0]
    vk: Optional[int] = None
    if len(key) == 1 and "a" <= key <= "z":
        vk = ord(key.upper())
    elif len(key) == 1 and "0" <= key <= "9":
        vk = ord(key)
    elif key in SPECIAL_VK_MAP:
        vk = SPECIAL_VK_MAP[key]

    if vk is None:
        raise ValueError(f"不支持的按键 `{key}`（支持 A-Z、0-9、F1-F24 及常用功能键）")

    is_function_key = 0x70 <= vk <= 0x87
    if modifiers == 0 and not is_function_key:
        raise ValueError(f"安全限制：快捷键 `{spec}` 必须包含至少一个修饰键（如 alt/ctrl/shift）或使用 F1-F12")

    return modifiers | MOD_NOREPEAT, vk


def _make_key_input(vk: int, key_up: bool = False) -> INPUT:
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.union.ki = KEYBDINPUT(
        wVk=vk,
        wScan=0,
        dwFlags=KEYEVENTF_KEYUP if key_up else 0,
        time=0,
        dwExtraInfo=0,
    )
    return inp


def _extract_modifier_vks(hotkey_spec: str) -> List[int]:
    vks: List[int] = []
    for tok in str(hotkey_spec or "").lower().split("+"):
        t = tok.strip()
        if t in MODIFIER_VK_MAP:
            for vk in MODIFIER_VK_MAP[t]:
                if vk not in vks:
                    vks.append(vk)
    return vks


def wait_modifiers_released(
    hotkey_spec: str,
    timeout_sec: float = 0.18,
    poll_interval: float = 0.005,
) -> bool:
    """
    利用 Win32 GetAsyncKeyState 轮询等待触发热键的修饰键自然松开，
    替代固定长 sleep；若超时仍按住则发送保险 keyup 避免组合键粘滞。
    """
    if _user32 is None:
        return True

    vks = _extract_modifier_vks(hotkey_spec)
    if not vks:
        return True

    deadline = time.perf_counter() + max(0.01, float(timeout_sec))
    step = max(0.002, float(poll_interval))
    while time.perf_counter() < deadline:
        still_down = any((_user32.GetAsyncKeyState(vk) & 0x8000) != 0 for vk in vks)
        if not still_down:
            return True
        time.sleep(step)

    # 超时仍有修饰键未松开时，主动补发 KEYUP 避免干扰后续 Ctrl+A/C/V
    up_events = (_make_key_input(vk, key_up=True) for vk in vks)
    arr = (INPUT * len(vks))(*up_events)
    _user32.SendInput(len(vks), arr, ctypes.sizeof(INPUT))
    return False


def send_ctrl_combo(char_key: str) -> bool:
    """通过 Win32 SendInput 原子发送 Ctrl+<字母>（如 'a'/'c'/'v'），零全局钩子。"""
    if _user32 is None:
        return False
    k = str(char_key or "").strip().lower()
    if len(k) != 1 or not ("a" <= k <= "z"):
        raise ValueError(f"仅支持单字母 Ctrl 组合键，收到：{char_key}")

    vk = ord(k.upper())
    inputs = (INPUT * 4)(
        _make_key_input(VK_CONTROL, key_up=False),
        _make_key_input(vk, key_up=False),
        _make_key_input(vk, key_up=True),
        _make_key_input(VK_CONTROL, key_up=True),
    )
    sent = _user32.SendInput(4, inputs, ctypes.sizeof(INPUT))
    return int(sent) == 4


class Win32HotkeyManager:
    """
    基于 Win32 原生 RegisterHotKey 的线程安全全局热键管理器。
    内部独立消息泵线程负责所有 RegisterHotKey / UnregisterHotKey 调用，支持热重载与安全退出。
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._ready = threading.Event()
        self._sync_done = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._thread_id: int = 0
        self._stopped: bool = False

        # 当前生效的绑定：hotkey_id -> (spec, callback)
        self._active: Dict[int, Tuple[str, Callable[[], None]]] = {}
        # 待同步目标配置：List[(spec, callback)]
        self._pending_bindings: List[Tuple[str, Callable[[], None]]] = []
        self._sync_result: Tuple[bool, str] = (True, "")

    def _ensure_started(self) -> bool:
        if _user32 is None or _kernel32 is None:
            return False
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return True
            self._stopped = False
            self._ready.clear()
            self._thread = threading.Thread(
                target=self._message_loop,
                daemon=True,
                name="Win32HotkeyPump",
            )
            self._thread.start()

        return self._ready.wait(timeout=3.0) and self._thread_id != 0

    def _unregister_all_on_pump_thread(self) -> None:
        if _user32 is None:
            return
        for hid in list(self._active.keys()):
            try:
                _user32.UnregisterHotKey(None, hid)
            except Exception:
                pass
        self._active.clear()

    def _apply_pending_on_pump_thread(self) -> None:
        if _user32 is None:
            self._sync_result = (False, "当前非 Windows 平台，不支持 Win32 RegisterHotKey")
            self._sync_done.set()
            return

        with self._lock:
            targets = list(self._pending_bindings)

        # 先校验解析与防重复
        parsed: List[Tuple[int, str, int, int, Callable[[], None]]] = []
        seen_combos = set()
        try:
            for idx, (spec, cb) in enumerate(targets, start=1):
                mods, vk = parse_hotkey(spec)
                combo_key = (mods, vk)
                if combo_key in seen_combos:
                    raise ValueError(f"快捷键 `{spec}` 与另一热键重复")
                seen_combos.add(combo_key)
                parsed.append((idx, spec, mods, vk, cb))
        except ValueError as exc:
            self._sync_result = (False, str(exc))
            self._sync_done.set()
            return

        # 记录旧绑定以便失败回滚
        previous = list(self._active.values())
        self._unregister_all_on_pump_thread()

        registered_ids: List[int] = []
        for hid, spec, mods, vk, cb in parsed:
            ctypes.set_last_error(0)
            ok = bool(_user32.RegisterHotKey(None, hid, mods, vk))
            if not ok:
                err_code = ctypes.get_last_error()
                # 回滚本次已注册项
                for done_id in registered_ids:
                    _user32.UnregisterHotKey(None, done_id)
                self._active.clear()
                # 尽量恢复旧绑定
                for old_idx, (old_spec, old_cb) in enumerate(previous, start=1):
                    try:
                        o_mods, o_vk = parse_hotkey(old_spec)
                        if _user32.RegisterHotKey(None, old_idx, o_mods, o_vk):
                            self._active[old_idx] = (old_spec, old_cb)
                    except Exception:
                        pass
                reason = (
                    f"快捷键 `{spec}` 已被其他程序占用（Win32 错误码 {err_code}）"
                    if err_code == 1409
                    else f"快捷键 `{spec}` 注册失败（Win32 错误码 {err_code}）"
                )
                self._sync_result = (False, reason)
                self._sync_done.set()
                return

            registered_ids.append(hid)
            self._active[hid] = (spec, cb)

        self._sync_result = (True, "")
        self._sync_done.set()

    def _message_loop(self) -> None:
        if _user32 is None or _kernel32 is None:
            self._ready.set()
            return

        self._thread_id = int(_kernel32.GetCurrentThreadId())
        msg = wintypes.MSG()
        # 强制创建当前线程消息队列后再通知外部线程可以 PostThreadMessageW
        _user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_NOREMOVE)
        self._ready.set()

        while True:
            ret = _user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if ret <= 0:
                break

            if msg.message == WM_HOTKEY:
                hid = int(msg.wParam)
                entry = self._active.get(hid)
                if entry is not None:
                    _, callback = entry
                    try:
                        callback()
                    except Exception:
                        logger.exception("[热键] 执行热键回调时发生异常")
            elif msg.message == WM_APP_SYNC:
                self._apply_pending_on_pump_thread()

        self._unregister_all_on_pump_thread()
        self._thread_id = 0

    def register(self, bindings: List[Tuple[str, Callable[[], None]]]) -> Tuple[bool, str]:
        """线程安全地注册或热更新一组热键绑定。"""
        if not self._ensure_started():
            return False, "无法启动 Win32 热键消息线程"

        with self._lock:
            self._pending_bindings = list(bindings)
            self._sync_done.clear()

        if not _user32.PostThreadMessageW(self._thread_id, WM_APP_SYNC, 0, 0):
            return False, "向 Win32 热键线程投递同步消息失败"

        if not self._sync_done.wait(timeout=3.0):
            return False, "等待 Win32 热键注册响应超时"

        return self._sync_result

    def unregister_all(self) -> None:
        """注销当前全部热键（保持消息线程存活以便后续重注册）。"""
        if _user32 is None or not self._thread_id:
            return
        self.register([])

    def stop(self) -> None:
        """注销全部热键并优雅停止后台消息泵线程。"""
        with self._lock:
            self._stopped = True
            tid = self._thread_id
            thread = self._thread

        if _user32 is not None and tid:
            try:
                _user32.PostThreadMessageW(tid, WM_QUIT, 0, 0)
            except Exception:
                pass
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)
