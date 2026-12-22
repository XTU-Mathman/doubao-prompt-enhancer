"""
持久化滚动日志模块（v2.4）

- 解决 PyInstaller --noconsole 打包后 print() 输出不可见、难以排查故障的问题
- 默认写入 <app_dir>/logs/app.log（若目录不可写则回落 %LOCALAPPDATA%/DoubaoPromptEnhancer/logs）
- 单文件上限 2 MB，保留 3 个历史备份；自动捕获未处理的全局异常与子线程异常
"""

import logging
import os
import sys
import threading
from logging.handlers import RotatingFileHandler
from typing import Optional

LOGGER_NAME = "doubao_enhancer"
LOG_FILENAME = "app.log"
MAX_BYTES = 2 * 1024 * 1024
BACKUP_COUNT = 3

_current_log_dir: Optional[str] = None


def _get_app_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def _ensure_writable_dir(path: str) -> bool:
    try:
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, ".write_test")
        with open(probe, "w", encoding="utf-8") as f:
            f.write("")
        os.remove(probe)
        return True
    except OSError:
        return False


def get_log_dir() -> str:
    """返回当前日志目录（优先程序同级 logs/，不可写时回落 LOCALAPPDATA）。"""
    global _current_log_dir
    if _current_log_dir:
        os.makedirs(_current_log_dir, exist_ok=True)
        return _current_log_dir

    preferred = os.path.join(_get_app_dir(), "logs")
    if _ensure_writable_dir(preferred):
        _current_log_dir = preferred
        return preferred

    local_appdata = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    fallback = os.path.join(local_appdata, "DoubaoPromptEnhancer", "logs")
    os.makedirs(fallback, exist_ok=True)
    _current_log_dir = fallback
    return fallback


def setup_logging(log_dir: Optional[str] = None) -> logging.Logger:
    """初始化滚动文件日志与可选控制台输出，并注册未捕获异常钩子。"""
    global _current_log_dir
    target_dir = log_dir if log_dir is not None else get_log_dir()
    os.makedirs(target_dir, exist_ok=True)
    _current_log_dir = target_dir

    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(logging.INFO)
    logger.propagate = False

    # 避免重复初始化时叠加 handler
    for existing in list(logger.handlers):
        try:
            existing.close()
        except Exception:
            pass
        logger.removeHandler(existing)

    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] [%(threadName)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    log_path = os.path.join(target_dir, LOG_FILENAME)
    file_handler = RotatingFileHandler(
        log_path,
        maxBytes=MAX_BYTES,
        backupCount=BACKUP_COUNT,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    # 仅在存在标准输出时挂载控制台 handler（兼容 --noconsole 模式）
    if sys.stdout is not None:
        stream_handler = logging.StreamHandler(sys.stdout)
        stream_handler.setFormatter(formatter)
        logger.addHandler(stream_handler)

    # 注册全局与子线程未捕获异常钩子
    def _sys_excepthook(exc_type, exc_value, exc_tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        logger.critical("未捕获的主线程异常", exc_info=(exc_type, exc_value, exc_tb))

    def _thread_excepthook(args: threading.ExceptHookArgs) -> None:
        if args.exc_type is not None and issubclass(args.exc_type, KeyboardInterrupt):
            return
        logger.error(
            f"未捕获的子线程异常 (thread={getattr(args.thread, 'name', 'unknown')})",
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
        )

    sys.excepthook = _sys_excepthook
    threading.excepthook = _thread_excepthook
    return logger


def get_logger(name: str = LOGGER_NAME) -> logging.Logger:
    return logging.getLogger(name)
