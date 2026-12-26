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
from urllib.parse import urlparse

from secret_store import is_encrypted, protect_secret, unprotect_secret
from shared_loader import load_shared_prompts

_logger = logging.getLogger("doubao_enhancer")

CONFIG_FILENAME = "config.json"

_SHARED_PROMPTS = load_shared_prompts()

# 常见 OpenAI 兼容厂商预设（来自 shared/prompts.json 单事实源）：(显示名称, base_url, 推荐非思考小模型)
PROVIDER_PRESETS: List[Tuple[str, str, str]] = [
    (item["name"], item["base_url"], item["model"])
    for item in _SHARED_PROMPTS["provider_presets"]
]

# 改写风格预设（来自 shared/prompts.json 单事实源）：(style_id, 显示名称, 改写时向目标AI提出的要求, 本地规则补充句)
STYLE_OPTIONS: List[Tuple[str, str, str, str]] = [
    (item["id"], item["label"], item["llm_desc"], item["local_hint"])
    for item in _SHARED_PROMPTS["style_options"]
]

VALID_STYLE_IDS = {opt[0] for opt in STYLE_OPTIONS}
MAX_PROFILE_LENGTH = 300


def is_local_endpoint(base_url: str) -> bool:
    """判断接口地址是否为本机回环（例如本地 Ollama）。"""
    raw = str(base_url or "").strip()
    if not raw:
        return False
    try:
        parsed = urlparse(raw)
        host = (parsed.hostname or "").lower()
        return parsed.scheme in ("http", "https") and host in ("localhost", "127.0.0.1", "::1")
    except Exception:
        return False


def validate_endpoint_security(base_url: str, api_key: str = "") -> Tuple[bool, str]:
    """
    6.2 传输安全审计：
    - 允许任意 https:// 接口
    - 允许本机 http://localhost / 127.0.0.1 / [::1]（如本地 Ollama）
    - 禁止向非本机明文 http:// 远端地址发送 API Key，防止中间人/抓包泄露密钥
    """
    raw = str(base_url or "").strip()
    if not raw:
        return False, "Base URL 不能为空"
    try:
        parsed = urlparse(raw)
    except Exception:
        return False, "Base URL 格式无效"

    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    if scheme not in ("http", "https") or not host:
        return False, "Base URL 必须为有效的 http(s):// 地址"

    if scheme == "http" and host not in ("localhost", "127.0.0.1", "::1"):
        if str(api_key or "").strip():
            return (
                False,
                f"安全拦截：禁止通过非 HTTPS 明文地址（{host}）发送 API Key，请改用 https:// 或本机 localhost",
            )
        return False, f"安全拦截：远端接口 {host} 必须使用 HTTPS 加密传输"

    return True, ""


def describe_privacy_mode(cfg: Dict[str, Any]) -> Tuple[str, str]:
    """
    返回当前配置的隐私与数据去向审计摘要：(level, message)。
    level 取值：'local' | 'ollama' | 'cloud' | 'warn'
    """
    llm_enabled = bool(cfg.get("llm_enabled", True))
    api_key = str(cfg.get("api_key", "")).strip()
    base_url = str(cfg.get("base_url", "")).strip()

    if not llm_enabled or (not api_key and not is_local_endpoint(base_url)):
        return "local", "🔒 当前模式：纯本地离线规则 · 零数据外发"

    ok, err = validate_endpoint_security(base_url, api_key)
    if not ok:
        return "warn", f"⚠️ {err}"

    if is_local_endpoint(base_url):
        return "ollama", "🏠 当前模式：本机 Ollama（localhost）· 数据不出本机"

    host = urlparse(base_url).hostname or base_url
    return "cloud", f"🛡️ 当前模式：PII 本地脱敏后经 HTTPS 发往 {host}"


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
