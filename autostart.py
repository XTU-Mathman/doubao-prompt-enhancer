"""
Windows 开机自启动管理模块（v2.2）

- 操作 HKEY_CURRENT_USER\\Software\\Microsoft\\Windows\\CurrentVersion\\Run（无需管理员权限）
- 打包环境写入 exe 路径；源码环境优先使用 pythonw.exe 实现无黑框静默启动
"""

import os
import sys
from typing import Tuple

RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_VALUE_NAME = "DoubaoPromptEnhancer"


def get_autostart_command() -> str:
    """生成写入注册表的启动命令行。"""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'

    exe_dir = os.path.dirname(sys.executable)
    pythonw = os.path.join(exe_dir, "pythonw.exe")
    interpreter = pythonw if os.path.exists(pythonw) else sys.executable
    main_py = os.path.join(os.path.dirname(os.path.abspath(__file__)), "main.py")
    return f'"{interpreter}" "{main_py}"'


def is_autostart_enabled() -> bool:
    """检查当前用户注册表是否已配置开机自启动。"""
    if sys.platform != "win32":
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_READ) as key:
            value, _ = winreg.QueryValueEx(key, APP_VALUE_NAME)
            return bool(str(value).strip())
    except OSError:
        return False


def set_autostart(enabled: bool) -> Tuple[bool, str]:
    """开启或关闭开机自启动。返回 (是否成功, 错误说明)。"""
    if sys.platform != "win32":
        return False, "当前系统不支持 Windows 注册表自启动。"
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, APP_VALUE_NAME, 0, winreg.REG_SZ, get_autostart_command())
            else:
                try:
                    winreg.DeleteValue(key, APP_VALUE_NAME)
                except FileNotFoundError:
                    pass
        return True, ""
    except OSError as exc:
        return False, f"设置开机自启动失败：{exc}"
