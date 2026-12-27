"""
跨端单事实源加载器（兼容源码运行与 PyInstaller --onefile 打包态 sys._MEIPASS）。
"""

import json
import os
import sys
from functools import lru_cache
from typing import Any, Dict


def get_shared_dir() -> str:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        candidate = os.path.join(getattr(sys, "_MEIPASS"), "shared")
        if os.path.isdir(candidate):
            return candidate
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "shared")


@lru_cache(maxsize=2)
def load_shared_rules() -> Dict[str, Any]:
    path = os.path.join(get_shared_dir(), "rules.json")
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


@lru_cache(maxsize=3)
def load_shared_prompts() -> Dict[str, Any]:
    path = os.path.join(get_shared_dir(), "prompts.json")
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


@lru_cache(maxsize=3)
def load_shared_templates() -> Dict[str, Any]:
    path = os.path.join(get_shared_dir(), "templates.json")
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)
