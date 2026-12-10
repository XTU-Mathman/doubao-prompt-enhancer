"""
配置加载模块（v2.0）

- 配置文件 config.json 与 exe / main.py 放在同一目录，首次运行自动生成模板
- 支持任意 OpenAI 兼容接口（火山方舟豆包 / DeepSeek / 通义千问 / 智谱 等）
- api_key 也可通过环境变量 DOUBAO_ENHANCER_API_KEY 提供（优先级高于文件）
"""

import json
import os
import sys
from typing import Any, Dict

CONFIG_FILENAME = "config.json"

DEFAULT_CONFIG: Dict[str, Any] = {
    "_说明": "填写 api_key 后即启用 AI 改写；留空则自动使用本地规则引擎。base_url 与 model 按所用厂商修改。",
    "llm_enabled": True,
    "api_key": "",
    "base_url": "https://ark.cn-beijing.volces.com/api/v3",
    "model": "doubao-1-5-lite-32k-250115",
    "timeout_sec": 4.0,
    "max_tokens": 400,
    "temperature": 0.7,
    "only_doubao_window": False,
    "window_title_keywords": ["豆包", "Doubao"],
    "breaker_fail_threshold": 3,
    "breaker_cooldown_sec": 60,
}


def get_app_dir() -> str:
    """打包后返回 exe 所在目录，源码运行返回脚本目录。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def get_config_path() -> str:
    return os.path.join(get_app_dir(), CONFIG_FILENAME)


def load_config() -> Dict[str, Any]:
    """读取配置；文件缺失则生成模板；字段缺失用默认值补全。"""
    path = get_config_path()
    config = dict(DEFAULT_CONFIG)

    if not os.path.exists(path):
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(DEFAULT_CONFIG, f, ensure_ascii=False, indent=2)
            print(f"[配置] 已生成配置模板：{path}")
        except OSError as exc:
            print(f"[警告] 无法生成配置模板: {exc}")
    else:
        try:
            with open(path, "r", encoding="utf-8") as f:
                user_cfg = json.load(f)
            if isinstance(user_cfg, dict):
                config.update(user_cfg)
        except (OSError, json.JSONDecodeError) as exc:
            print(f"[警告] 配置文件读取失败，使用默认配置: {exc}")

    env_key = os.environ.get("DOUBAO_ENHANCER_API_KEY", "").strip()
    if env_key:
        config["api_key"] = env_key

    config["api_key"] = str(config.get("api_key", "")).strip()
    return config
