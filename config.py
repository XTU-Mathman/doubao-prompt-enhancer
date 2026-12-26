"""
配置加载与保存模块（v2.4）

- 配置文件 config.json 与 exe / main.py 放在同一目录，首次运行自动生成模板
- 支持任意 OpenAI 兼容接口（阿里云百炼 / 火山方舟豆包 / DeepSeek / 智谱 等）
- api_key 在磁盘上使用 Windows DPAPI 加密存储（`dpapi:...`），自动兼容迁移旧明文配置
- api_key 也可通过环境变量 DOUBAO_ENHANCER_API_KEY 提供（优先级高于文件，且不落盘）
- 支持热保存、字段规范化校验、改写风格预设与个人背景记忆配置
"""

import json
import logging
import os
import sys
from typing import Any, Dict, List, Tuple

from secret_store import is_encrypted, protect_secret, unprotect_secret

_logger = logging.getLogger("doubao_enhancer")

CONFIG_FILENAME = "config.json"

# 常见 OpenAI 兼容厂商预设：(显示名称, base_url, 推荐非思考小模型)
PROVIDER_PRESETS: List[Tuple[str, str, str]] = [
    ("阿里云百炼（通义千问）", "https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen-flash"),
    ("火山方舟（豆包 Lite）", "https://ark.cn-beijing.volces.com/api/v3", "doubao-1-5-lite-32k-250115"),
    ("DeepSeek", "https://api.deepseek.com/v1", "deepseek-chat"),
    ("智谱 AI（GLM Flash）", "https://open.bigmodel.cn/api/paas/v4", "glm-4-flash"),
    ("自定义（OpenAI 兼容）", "", ""),
]

# 改写风格预设（全局单一事实源）：(style_id, 显示名称, 改写时向目标AI提出的要求, 本地规则补充句)
STYLE_OPTIONS: List[Tuple[str, str, str, str]] = [
    (
        "plain",
        "长辈大白话",
        "要求对方大白话、少术语、先给结论",
        "请全程用大白话、先给结论。",
    ),
    (
        "concise",
        "精简高效",
        "要求对方简短精炼、直给要点",
        "请尽量简短精炼、直给要点。",
    ),
    (
        "detailed",
        "详细步骤",
        "要求对方给详细步骤、条件和避坑点",
        "请给出详细分步说明和避坑提醒。",
    ),
]

VALID_STYLE_IDS = {opt[0] for opt in STYLE_OPTIONS}
MAX_PROFILE_LENGTH = 300


def get_style_info(style_id: str) -> Tuple[str, str, str, str]:
    """根据 style_id 返回风格四元组，未命中时回落至 plain（长辈大白话）。"""
    sid = str(style_id or "").strip().lower()
    for opt in STYLE_OPTIONS:
        if opt[0] == sid:
            return opt
    return STYLE_OPTIONS[0]


DEFAULT_CONFIG: Dict[str, Any] = {
    "_说明": "填写 api_key 后即启用 AI 改写（保存后自动使用 Windows DPAPI 本地加密）；留空则使用本地规则引擎。",
    "llm_enabled": True,
    "api_key": "",
    "base_url": "https://ark.cn-beijing.volces.com/api/v3",
    "model": "doubao-1-5-lite-32k-250115",
    "timeout_sec": 4.0,
    "max_tokens": 400,
    "temperature": 0.7,
    "hotkey": "alt+q",
    "undo_hotkey": "alt+z",
    "style": "plain",
    "profile_enabled": False,
    "user_profile": "",
    "auto_start": False,
    "prefer_uia": True,
    "onboarding_completed": False,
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


def _normalize_config(raw: Dict[str, Any]) -> Dict[str, Any]:
    """补齐缺失字段并规范化类型，防止手工误改导致运行异常。"""
    cfg = dict(DEFAULT_CONFIG)
    if isinstance(raw, dict):
        cfg.update(raw)

    cfg["llm_enabled"] = bool(cfg.get("llm_enabled", True))
    cfg["api_key"] = str(cfg.get("api_key", "")).strip()
    cfg["base_url"] = str(cfg.get("base_url", DEFAULT_CONFIG["base_url"])).strip()
    cfg["model"] = str(cfg.get("model", DEFAULT_CONFIG["model"])).strip()

    try:
        cfg["timeout_sec"] = max(1.0, min(30.0, float(cfg.get("timeout_sec", 4.0))))
    except (TypeError, ValueError):
        cfg["timeout_sec"] = 4.0

    hotkey = str(cfg.get("hotkey", "alt+q")).strip().lower()
    cfg["hotkey"] = hotkey if hotkey else "alt+q"

    undo_hotkey = str(cfg.get("undo_hotkey", "alt+z")).strip().lower()
    cfg["undo_hotkey"] = undo_hotkey if undo_hotkey else "alt+z"

    style = str(cfg.get("style", "plain")).strip().lower()
    cfg["style"] = style if style in VALID_STYLE_IDS else "plain"

    cfg["profile_enabled"] = bool(cfg.get("profile_enabled", False))
    cfg["user_profile"] = str(cfg.get("user_profile", "")).strip()[:MAX_PROFILE_LENGTH]
    cfg["auto_start"] = bool(cfg.get("auto_start", False))
    cfg["prefer_uia"] = bool(cfg.get("prefer_uia", True))
    cfg["onboarding_completed"] = bool(cfg.get("onboarding_completed", False))

    cfg["only_doubao_window"] = bool(cfg.get("only_doubao_window", False))
    kw = cfg.get("window_title_keywords", ["豆包", "Doubao"])
    if isinstance(kw, str):
        kw_list = [x.strip() for x in kw.replace("，", ",").split(",") if x.strip()]
    elif isinstance(kw, list):
        kw_list = [str(x).strip() for x in kw if str(x).strip()]
    else:
        kw_list = ["豆包", "Doubao"]
    cfg["window_title_keywords"] = kw_list or ["豆包", "Doubao"]

    return cfg


def load_config() -> Dict[str, Any]:
    """读取配置；自动解密 DPAPI 密钥并静默迁移旧版明文密钥。"""
    path = get_config_path()
    raw: Dict[str, Any] = {}
    need_migrate = False

    if not os.path.exists(path):
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(DEFAULT_CONFIG, f, ensure_ascii=False, indent=2)
            _logger.info(f"[配置] 已生成配置模板：{path}")
        except OSError as exc:
            _logger.warning(f"[配置] 无法生成配置模板: {exc}")
    else:
        try:
            with open(path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                raw = loaded
        except (OSError, json.JSONDecodeError) as exc:
            _logger.warning(f"[配置] 配置文件读取失败，使用默认配置: {exc}")

    stored_key = str(raw.get("api_key", "")).strip()
    if stored_key:
        if is_encrypted(stored_key):
            raw["api_key"] = unprotect_secret(stored_key)
        else:
            # 检测到旧版明文密钥，加载时自动静默迁移为 DPAPI 密文
            need_migrate = True

    # 兼容老用户已有配置文件：若旧 config.json 未显式记录 onboarding_completed 且已有 API Key，则不打扰老用户
    if "onboarding_completed" not in raw and stored_key:
        raw["onboarding_completed"] = True

    config = _normalize_config(raw)

    if need_migrate and config["api_key"]:
        try:
            save_config(config)
            _logger.info("[安全] 已自动将 config.json 中的明文 API Key 迁移为 Windows DPAPI 加密存储。")
        except OSError as exc:
            _logger.warning(f"[安全] 迁移加密 API Key 失败（不影响本次运行）: {exc}")

    # 环境变量优先级高于文件且不落盘
    env_key = os.environ.get("DOUBAO_ENHANCER_API_KEY", "").strip()
    if env_key:
        config["api_key"] = env_key

    return config


def save_config(new_config: Dict[str, Any]) -> Dict[str, Any]:
    """规范化并写入 config.json（api_key 自动 DPAPI 加密落盘），返回含明文 Key 的内存生效配置。"""
    normalized = _normalize_config(new_config)
    disk_copy = dict(normalized)
    if disk_copy["api_key"]:
        disk_copy["api_key"] = protect_secret(disk_copy["api_key"])

    path = get_config_path()
    with open(path, "w", encoding="utf-8") as f:
        json.dump(disk_copy, f, ensure_ascii=False, indent=2)
    return normalized
