"""
MCP Server 业务能力处理器（Tools / Resources / Prompts）。

直接复用项目核心模块（config / templates / llm_rewriter / history_store），
保证所有对外返回均严格脱敏（绝不暴露 api_key）。
"""

import json
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from config import STYLE_OPTIONS, VALID_STYLE_IDS, get_style_info, load_config, save_config
from history_store import append_history, load_history, search_history
from llm_rewriter import LLMRewriter
from templates import SCENE_NAMES, build_enhanced_prompt, classify_intent, should_enhance

# ======================================================================
# 1. MCP Tools 定义
# ======================================================================
TOOLS_SCHEMA: List[Dict[str, Any]] = [
    {
        "name": "enhance_prompt",
        "description": (
            "将口语化短句增强为清晰、易懂的高质量提问。支持本地 12 细分场景路由与云端极速 LLM 语义改写，"
            "自动熔断降级、按需融入用户背景记忆，并执行防误触边界校验。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "用户输入的原始口语短句"},
                "style": {
                    "type": "string",
                    "enum": ["plain", "concise", "detailed"],
                    "description": "改写风格：plain(长辈大白话) / concise(精简高效) / detailed(详细步骤)，不传则使用默认配置",
                },
                "engine": {
                    "type": "string",
                    "enum": ["auto", "local", "llm"],
                    "default": "auto",
                    "description": "改写引擎：auto(优先云端失败降级本地) / local(纯本地0ms) / llm(强制云端)",
                },
                "use_profile": {
                    "type": "boolean",
                    "description": "是否按需融入已保存的个人背景记忆，不传则跟随当前配置",
                },
                "save_history": {
                    "type": "boolean",
                    "default": True,
                    "description": "是否写入本地改写历史记录（默认 true）",
                },
            },
            "required": ["text"],
        },
    },
    {
        "name": "classify_intent",
        "description": "纯本地 0ms 意图分类与防误触边界检查，识别 12 类高频生活场景并抽取人群/约束标签。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "待检测与分类的用户文本"},
            },
            "required": ["text"],
        },
    },
    {
        "name": "get_user_profile",
        "description": "获取当前个人背景记忆（User Profile）、默认改写风格及云端引擎配置状态（已脱敏，不含 API Key）。",
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "update_user_profile",
        "description": "更新并持久化个人背景记忆、启用开关或默认改写风格（自动保留原有 DPAPI 加密的 API Key）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "user_profile": {"type": "string", "description": "长期背景偏好文本（最多 300 字）"},
                "profile_enabled": {"type": "boolean", "description": "是否启用背景记忆注入"},
                "style": {
                    "type": "string",
                    "enum": ["plain", "concise", "detailed"],
                    "description": "默认改写风格",
                },
            },
        },
    },
    {
        "name": "search_rewrite_history",
        "description": "按关键词检索本地改写历史记录（最多返回最近 50 条）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "keyword": {"type": "string", "default": "", "description": "搜索关键词（留空返回最新记录）"},
                "limit": {
                    "type": "integer",
                    "default": 10,
                    "minimum": 1,
                    "maximum": 50,
                    "description": "返回最大条数（1~50）",
                },
            },
        },
    },
]

# ======================================================================
# 2. MCP Resources 定义
# ======================================================================
RESOURCES_LIST: List[Dict[str, Any]] = [
    {
        "uri": "doubao-enhancer://profile",
        "name": "User Profile & Preferences",
        "description": "当前脱敏后的用户背景记忆、改写风格与引擎状态",
        "mimeType": "application/json",
    },
    {
        "uri": "doubao-enhancer://scenes",
        "name": "Supported Intent Scenes & Styles",
        "description": "内置 12 类细分生活场景目录与 3 档改写风格说明",
        "mimeType": "application/json",
    },
    {
        "uri": "doubao-enhancer://history/recent",
        "name": "Recent Rewrite History",
        "description": "最近 20 条本地改写历史记录",
        "mimeType": "application/json",
    },
]

# ======================================================================
# 3. MCP Prompts 定义
# ======================================================================
PROMPTS_LIST: List[Dict[str, Any]] = [
    {
        "name": "enhance_for_elders",
        "description": "将口语短句转为面向长辈与泛大众用户的清晰大白话提问",
        "arguments": [
            {"name": "query", "description": "用户的原始口语短句", "required": True},
        ],
    },
    {
        "name": "rewrite_with_style",
        "description": "按指定风格（plain/concise/detailed）将口语短句转为结构化提问",
        "arguments": [
            {"name": "query", "description": "用户的原始口语短句", "required": True},
            {
                "name": "style",
                "description": "目标风格：plain(长辈大白话) / concise(精简高效) / detailed(详细步骤)",
                "required": False,
            },
        ],
    },
]


class InvalidParamsError(ValueError):
    """对应 JSON-RPC -32602 Invalid params。"""


def _sanitize_profile(cfg: Dict[str, Any]) -> Dict[str, Any]:
    style_id, style_label, _, _ = get_style_info(str(cfg.get("style", "plain")))
    return {
        "profile_enabled": bool(cfg.get("profile_enabled", False)),
        "user_profile": str(cfg.get("user_profile", "")),
        "style": style_id,
        "style_label": style_label,
        "llm_configured": bool(cfg.get("llm_enabled", True)) and bool(str(cfg.get("api_key", "")).strip()),
        "model": str(cfg.get("model", "")),
    }


def _json_tool_result(payload: Dict[str, Any], is_error: bool = False) -> Dict[str, Any]:
    return {
        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}],
        "isError": is_error,
    }


class MCPHandlers:
    """可注入配置/历史依赖的 MCP 业务处理器，便于单元测试完全隔离磁盘。"""

    def __init__(
        self,
        config_loader: Callable[[], Dict[str, Any]] = load_config,
        config_saver: Callable[[Dict[str, Any]], Dict[str, Any]] = save_config,
        history_path: Optional[str] = None,
        rewriter_factory: Callable[[Dict[str, Any]], LLMRewriter] = LLMRewriter,
    ) -> None:
        self._load_config = config_loader
        self._save_config = config_saver
        self._history_path = history_path
        self._rewriter_factory = rewriter_factory

    # ------------------------------------------------------------------
    # Tools
    # ------------------------------------------------------------------
    def call_tool(self, name: str, arguments: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        args = arguments if isinstance(arguments, dict) else {}

        if name == "enhance_prompt":
            return self._tool_enhance_prompt(args)
        if name == "classify_intent":
            return self._tool_classify_intent(args)
        if name == "get_user_profile":
            return self._tool_get_user_profile()
        if name == "update_user_profile":
            return self._tool_update_user_profile(args)
        if name == "search_rewrite_history":
            return self._tool_search_history(args)

        raise InvalidParamsError(f"未知工具：{name}")

    def _tool_enhance_prompt(self, args: Dict[str, Any]) -> Dict[str, Any]:
        text = args.get("text")
        if not isinstance(text, str):
            raise InvalidParamsError("参数 `text` 必填且必须为字符串")

        engine = str(args.get("engine", "auto")).strip().lower()
        if engine not in ("auto", "local", "llm"):
            raise InvalidParamsError("参数 `engine` 只能为 auto / local / llm")

        cfg = self._load_config()
        style_raw = args.get("style")
        if style_raw is not None:
            style_id = str(style_raw).strip().lower()
            if style_id not in VALID_STYLE_IDS:
                raise InvalidParamsError("参数 `style` 只能为 plain / concise / detailed")
        else:
            style_id = str(cfg.get("style", "plain"))
        style_id, style_label, _, _ = get_style_info(style_id)

        use_profile = args.get("use_profile")
        if use_profile is None:
            use_profile = bool(cfg.get("profile_enabled", False))
        active_profile = str(cfg.get("user_profile", "")) if use_profile else ""
        save_hist = bool(args.get("save_history", True))

        allowed, skip_reason = should_enhance(text)
        if not allowed:
            return _json_tool_result(
                {
                    "skipped": True,
                    "skip_reason": skip_reason,
                    "original_text": text,
                    "enhanced_text": text,
                    "engine_used": "none",
                }
            )

        cleaned = text.strip()
        t0 = time.perf_counter()
        local_text, scene_id, scene_name, tags = build_enhanced_prompt(
            cleaned, style=style_id, user_profile=active_profile
        )
        local_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        enhanced_text = local_text
        engine_used = "local"
        latency_ms = local_ms
        tokens = 0
        fallback_reason = ""

        if engine in ("auto", "llm"):
            rewriter = self._rewriter_factory(cfg)
            if not rewriter.configured:
                if engine == "llm":
                    return _json_tool_result(
                        {"error": "未配置云端 API Key，无法以 llm 模式运行（可改用 engine='local' 或 'auto'）"},
                        is_error=True,
                    )
                fallback_reason = "未配置 api_key，已自动使用本地规则"
            else:
                try:
                    enhanced_text, meta = rewriter.rewrite_with_meta(
                        cleaned,
                        scene_name=scene_name,
                        tags=tags,
                        style=style_id,
                        user_profile=active_profile,
                    )
                    engine_used = f"llm:{meta.get('model') or cfg.get('model', '')}"
                    latency_ms = float(meta.get("latency_ms", 0.0))
                    tokens = int(meta.get("total_tokens", 0))
                except Exception as exc:
                    if engine == "llm":
                        return _json_tool_result({"error": f"云端改写失败：{exc}"}, is_error=True)
                    engine_used = "local_fallback"
                    fallback_reason = str(exc)

        if save_hist:
            try:
                append_history(
                    cleaned,
                    enhanced_text,
                    scene_name,
                    engine_used,
                    style_label,
                    channel="MCP",
                    path=self._history_path,
                )
            except OSError:
                pass

        return _json_tool_result(
            {
                "skipped": False,
                "original_text": cleaned,
                "enhanced_text": enhanced_text,
                "scene_id": scene_id,
                "scene_name": scene_name,
                "tags": tags,
                "style": style_id,
                "style_label": style_label,
                "engine_used": engine_used,
                "latency_ms": latency_ms,
                "tokens": tokens,
                "fallback_reason": fallback_reason,
            }
        )

    def _tool_classify_intent(self, args: Dict[str, Any]) -> Dict[str, Any]:
        text = args.get("text")
        if not isinstance(text, str):
            raise InvalidParamsError("参数 `text` 必填且必须为字符串")

        allowed, skip_reason = should_enhance(text)
        if not allowed:
            return _json_tool_result(
                {
                    "should_enhance": False,
                    "skip_reason": skip_reason,
                    "scene_id": None,
                    "scene_name": None,
                    "score": 0,
                    "tags": [],
                }
            )

        cleaned = text.strip()
        scene_id, scene_name, score = classify_intent(cleaned)
        _, _, _, tags = build_enhanced_prompt(cleaned)
        return _json_tool_result(
            {
                "should_enhance": True,
                "skip_reason": "",
                "scene_id": scene_id,
                "scene_name": scene_name,
                "score": score,
                "tags": tags,
            }
        )

    def _tool_get_user_profile(self) -> Dict[str, Any]:
        cfg = self._load_config()
        return _json_tool_result(_sanitize_profile(cfg))

    def _tool_update_user_profile(self, args: Dict[str, Any]) -> Dict[str, Any]:
        has_any = any(k in args for k in ("user_profile", "profile_enabled", "style"))
        if not has_any:
            raise InvalidParamsError("至少需要提供 user_profile、profile_enabled 或 style 之一")

        cfg = dict(self._load_config())
        if "user_profile" in args:
            if not isinstance(args["user_profile"], str):
                raise InvalidParamsError("参数 `user_profile` 必须为字符串")
            cfg["user_profile"] = args["user_profile"]
        if "profile_enabled" in args:
            if not isinstance(args["profile_enabled"], bool):
                raise InvalidParamsError("参数 `profile_enabled` 必须为布尔值")
            cfg["profile_enabled"] = args["profile_enabled"]
        if "style" in args:
            style_id = str(args["style"]).strip().lower()
            if style_id not in VALID_STYLE_IDS:
                raise InvalidParamsError("参数 `style` 只能为 plain / concise / detailed")
            cfg["style"] = style_id

        saved = self._save_config(cfg)
        return _json_tool_result({"updated": True, **_sanitize_profile(saved)})

    def _tool_search_history(self, args: Dict[str, Any]) -> Dict[str, Any]:
        keyword = str(args.get("keyword", "") or "")
        limit_raw = args.get("limit", 10)
        try:
            limit = max(1, min(50, int(limit_raw)))
        except (TypeError, ValueError) as exc:
            raise InvalidParamsError("参数 `limit` 必须为整数") from exc

        items = search_history(keyword, path=self._history_path)
        return _json_tool_result({"total": len(items), "items": items[:limit]})

    # ------------------------------------------------------------------
    # Resources
    # ------------------------------------------------------------------
    def read_resource(self, uri: str) -> Dict[str, Any]:
        if not isinstance(uri, str) or not uri.strip():
            raise InvalidParamsError("参数 `uri` 必填且必须为字符串")

        if uri == "doubao-enhancer://profile":
            data = _sanitize_profile(self._load_config())
        elif uri == "doubao-enhancer://scenes":
            data = {
                "scenes": [{"id": sid, "name": sname} for sid, sname in SCENE_NAMES.items()],
                "styles": [
                    {"id": sid, "label": label, "description": desc}
                    for sid, label, desc, _ in STYLE_OPTIONS
                ],
            }
        elif uri == "doubao-enhancer://history/recent":
            items = load_history(path=self._history_path)[:20]
            data = {"count": len(items), "items": items}
        else:
            raise InvalidParamsError(f"未知资源 URI：{uri}")

        return {
            "contents": [
                {
                    "uri": uri,
                    "mimeType": "application/json",
                    "text": json.dumps(data, ensure_ascii=False, indent=2),
                }
            ]
        }

    # ------------------------------------------------------------------
    # Prompts
    # ------------------------------------------------------------------
    def get_prompt(self, name: str, arguments: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        args = arguments if isinstance(arguments, dict) else {}
        query = args.get("query")
        if not isinstance(query, str) or not query.strip():
            raise InvalidParamsError("Prompt 参数 `query` 必填且不能为空")

        if name == "enhance_for_elders":
            style_id = "plain"
        elif name == "rewrite_with_style":
            style_raw = str(args.get("style", "plain") or "plain").strip().lower()
            if style_raw not in VALID_STYLE_IDS:
                raise InvalidParamsError("Prompt 参数 `style` 只能为 plain / concise / detailed")
            style_id = style_raw
        else:
            raise InvalidParamsError(f"未知 Prompt：{name}")

        cfg = self._load_config()
        active_profile = (
            str(cfg.get("user_profile", "")) if cfg.get("profile_enabled", False) else ""
        )
        enhanced, _, scene_name, _ = build_enhanced_prompt(
            query.strip(), style=style_id, user_profile=active_profile
        )
        return {
            "description": f"场景【{scene_name}】结构化增强提问（风格：{style_id}）",
            "messages": [
                {
                    "role": "user",
                    "content": {"type": "text", "text": enhanced},
                }
            ],
        }
