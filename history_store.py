"""
改写历史记录本地存储模块（v2.4）

- 线程安全 JSON 存储，默认路径为 <app_dir>/history.json
- 按时间倒序保留最近 MAX_HISTORY_ITEMS 条（默认 50 条）
- 所有函数支持可选 path 参数，便于单元测试使用临时文件隔离
"""

import json
import os
import threading
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

from config import get_app_dir

HISTORY_FILENAME = "history.json"
MAX_HISTORY_ITEMS = 50

_lock = threading.Lock()


def get_history_path() -> str:
    return os.path.join(get_app_dir(), HISTORY_FILENAME)


def _resolve_path(path: Optional[str]) -> str:
    return path if path is not None else get_history_path()


def _read_unlocked(target_path: str) -> List[Dict[str, Any]]:
    if not os.path.exists(target_path):
        return []
    try:
        with open(target_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def _write_unlocked(target_path: str, items: List[Dict[str, Any]]) -> None:
    parent = os.path.dirname(target_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(target_path, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)


def load_history(path: Optional[str] = None) -> List[Dict[str, Any]]:
    """读取全部历史记录（最新在前）。"""
    with _lock:
        return list(_read_unlocked(_resolve_path(path)))


def append_history(
    original: str,
    enhanced: str,
    scene_name: str,
    engine: str,
    style_label: str,
    channel: str = "",
    path: Optional[str] = None,
) -> Dict[str, Any]:
    """追加一条改写记录并自动截断至 MAX_HISTORY_ITEMS。"""
    entry: Dict[str, Any] = {
        "id": uuid.uuid4().hex[:12],
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "original": str(original or "").strip(),
        "enhanced": str(enhanced or "").strip(),
        "scene_name": str(scene_name or ""),
        "engine": str(engine or ""),
        "style_label": str(style_label or ""),
        "channel": str(channel or ""),
    }
    target = _resolve_path(path)
    with _lock:
        items = _read_unlocked(target)
        items.insert(0, entry)
        items = items[:MAX_HISTORY_ITEMS]
        _write_unlocked(target, items)
    return entry


def search_history(keyword: str, path: Optional[str] = None) -> List[Dict[str, Any]]:
    """按关键词过滤历史记录（匹配原话、改写结果、场景或引擎）。"""
    kw = str(keyword or "").strip().lower()
    items = load_history(path=path)
    if not kw:
        return items
    return [
        item
        for item in items
        if kw in str(item.get("original", "")).lower()
        or kw in str(item.get("enhanced", "")).lower()
        or kw in str(item.get("scene_name", "")).lower()
        or kw in str(item.get("engine", "")).lower()
    ]


def delete_history_item(item_id: str, path: Optional[str] = None) -> bool:
    """删除指定 ID 的历史记录。返回是否实际删除。"""
    target = _resolve_path(path)
    with _lock:
        items = _read_unlocked(target)
        new_items = [item for item in items if item.get("id") != item_id]
        if len(new_items) == len(items):
            return False
        _write_unlocked(target, new_items)
        return True


def clear_history(path: Optional[str] = None) -> None:
    """清空全部历史记录。"""
    target = _resolve_path(path)
    with _lock:
        _write_unlocked(target, [])
