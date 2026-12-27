"""
核心提示词增强业务流水线模块（v3.5，从 main.py 彻底解耦）

职责单一、零 GUI 依赖、可直接单元测试：
  输入校验 -> 防重复校验 -> 本地意图路由 -> (L1 云端/Ollama + PII 本地脱敏还原) -> L2 本地规则降级 -> 结构化结果
"""

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from config import get_style_info
from llm_rewriter import LLMRewriter
from pii_guard import mask_pii
from templates import build_enhanced_prompt, should_enhance

logger = logging.getLogger("doubao_enhancer")


@dataclass
class EnhanceResult:
    ok: bool
    skipped: bool = False
    skip_reason: str = ""
    original_text: str = ""
    safe_original_preview: str = ""
    enhanced_text: str = ""
    engine: str = "本地规则"
    scene_id: str = "general"
    scene_name: str = "日常贴心解答"
    style_label: str = "长辈大白话"
    tags: List[str] = field(default_factory=list)
    latency_sec: float = 0.0
    cost_info: str = ""
    pii_masked_count: int = 0
    pii_types: List[str] = field(default_factory=list)
    profile_used: bool = False
    fallback_error: str = ""


class EnhancerPipeline:
    """无 GUI 依赖的端云协同提示词增强核心流水线。"""

    def __init__(self, config: Dict[str, Any], llm_rewriter: Optional[LLMRewriter] = None) -> None:
        self._config = dict(config)
        self._llm = llm_rewriter if llm_rewriter is not None else LLMRewriter(self._config)

    @property
    def llm(self) -> LLMRewriter:
        return self._llm

    def update_config(self, new_config: Dict[str, Any]) -> None:
        self._config = dict(new_config)
        self._llm = LLMRewriter(self._config)

    def process(
        self,
        raw_text: str,
        last_output: str = "",
        context: str = "",
        on_llm_start: Optional[Callable[[], None]] = None,
    ) -> EnhanceResult:
        allowed, reason = should_enhance(raw_text)
        if not allowed:
            return EnhanceResult(ok=False, skipped=True, skip_reason=reason)

        cleaned = raw_text.strip()
        if last_output and cleaned == last_output.strip():
            return EnhanceResult(
                ok=False,
                skipped=True,
                skip_reason="内容为上一次增强结果，防止重复增强",
            )

        # 生成绝不含明文敏感信息的日志预览文本
        masked_preview, _ = mask_pii(cleaned)
        safe_preview = masked_preview.replace("\n", " ")[:28]

        style = str(self._config.get("style", "plain"))
        _, style_label, _, _ = get_style_info(style)
        active_profile = (
            str(self._config.get("user_profile", ""))
            if self._config.get("profile_enabled", False)
            else ""
        )

        local_text, scene_id, scene_name, tags = build_enhanced_prompt(
            cleaned, style=style, user_profile=active_profile
        )
        enhanced_text = local_text
        engine = "本地规则"
        latency_sec = 0.0
        cost_info = ""
        pii_masked_count = 0
        pii_types: List[str] = []
        fallback_error = ""

        if self._llm.configured:
            if on_llm_start is not None:
                on_llm_start()
            started = time.time()
            try:
                ai_text, meta = self._llm.rewrite_with_meta(
                    cleaned,
                    scene_name,
                    tags,
                    style=style,
                    user_profile=active_profile,
                    context=context,
                    scene_id=scene_id,
                )
                latency_sec = time.time() - started
                if not meta.get("guard_passed", True) and "self_answer" in meta.get("guard_issues", []):
                    fallback_error = "AI 输出触发代答红线拦截，已安全回退本地精简规则"
                    engine = "本地规则（校验兜底）"
                    logger.warning(f"[校验兜底] {fallback_error}")
                else:
                    enhanced_text = ai_text
                    engine = "AI 改写"
                    cost_info = f" ({latency_sec:.1f}s)"
                    pii_masked_count = int(meta.get("pii_masked_count", 0))
                    pii_types = list(meta.get("pii_types", []))
            except Exception as exc:
                fallback_error = str(exc)
                engine = "本地规则（AI 降级）"
                logger.warning(f"[降级] 云端改写失败，已切换本地规则: {exc}")

        return EnhanceResult(
            ok=True,
            original_text=cleaned,
            safe_original_preview=safe_preview,
            enhanced_text=enhanced_text,
            engine=engine,
            scene_id=scene_id,
            scene_name=scene_name,
            style_label=style_label,
            tags=list(tags),
            latency_sec=latency_sec,
            cost_info=cost_info,
            pii_masked_count=pii_masked_count,
            pii_types=pii_types,
            profile_used=bool(active_profile.strip()),
            fallback_error=fallback_error,
        )
