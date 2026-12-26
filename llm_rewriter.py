"""
云端 LLM 语义改写引擎（v2.5 L1 主引擎）

- 仅依赖标准库 urllib，调用任意 OpenAI 兼容 /chat/completions 接口
- 内置熔断器：连续失败达到阈值后，在冷却期内直接跳过云端，交由本地规则引擎兜底
- v2.5 精简版 SYSTEM_PROMPT（较旧版压缩 >60%），在保留无幻觉/不作答/防串味硬约束前提下降低 Token 与延迟
- 保留 LEGACY_SYSTEM_PROMPT 供 eval/benchmark.py 做同模型 A/B 压缩对比
"""

import json
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

from config import get_style_info, is_local_endpoint, validate_endpoint_security
from pii_guard import mask_pii, restore_pii, summarize_masked_types
from shared_loader import load_shared_prompts

_SHARED_PROMPTS = load_shared_prompts()

# v2.2 旧版冗长提示词（来自 shared/prompts.json，保留仅用于 benchmark --ab-prompt A/B 对比）
LEGACY_SYSTEM_PROMPT: str = str(_SHARED_PROMPTS["legacy_system_prompt"])

# 精简版系统提示词（来自 shared/prompts.json 单事实源，桌面端 / MCP / 浏览器扩展三端共享）
SYSTEM_PROMPT: str = str(_SHARED_PROMPTS["system_prompt"])


class CircuitBreaker:
    """简单熔断器：连续失败 N 次后冷却 T 秒。"""

    def __init__(self, fail_threshold: int, cooldown_sec: float) -> None:
        self.fail_threshold = max(1, int(fail_threshold))
        self.cooldown_sec = float(cooldown_sec)
        self._fails = 0
        self._open_until = 0.0
        self._lock = threading.Lock()

    def allow(self) -> bool:
        with self._lock:
            return time.time() >= self._open_until

    def remaining(self) -> int:
        with self._lock:
            return max(0, int(self._open_until - time.time()))

    def record_success(self) -> None:
        with self._lock:
            self._fails = 0
            self._open_until = 0.0

    def record_failure(self) -> None:
        with self._lock:
            self._fails += 1
            if self._fails >= self.fail_threshold:
                self._open_until = time.time() + self.cooldown_sec
                self._fails = 0


class LLMRewriter:
    def __init__(self, config: Dict[str, Any]) -> None:
        self.config = config
        self.breaker = CircuitBreaker(
            config.get("breaker_fail_threshold", 3),
            config.get("breaker_cooldown_sec", 60),
        )

    @property
    def configured(self) -> bool:
        if not bool(self.config.get("llm_enabled", True)):
            return False
        base_url = str(self.config.get("base_url", "")).strip()
        return bool(self.config.get("api_key")) or is_local_endpoint(base_url)

    def _build_user_message(
        self,
        text: str,
        scene_name: str,
        tags: List[str],
        style: str = "plain",
        user_profile: str = "",
        context: str = "",
    ) -> str:
        parts: List[str] = []

        hints: List[str] = []
        if scene_name and scene_name != "日常贴心解答":
            hints.append(scene_name)
        if tags:
            hints.append("、".join(tags))
        if hints:
            parts.append(f"提示:{'；'.join(hints)}")

        _, style_label, style_desc, _ = get_style_info(style)
        parts.append(f"风格:{style_label}({style_desc})")

        clean_profile = str(user_profile or "").strip()
        if clean_profile:
            compact_profile = "；".join(
                line.strip() for line in clean_profile.splitlines() if line.strip()
            )
            parts.append(f"背景(仅相关时融入):{compact_profile}")

        clean_context = str(context or "").strip()
        if clean_context:
            compact_ctx = " ".join(clean_context.split())[:140]
            parts.append(f"上文(仅补全代词指代，勿复述回答):{compact_ctx}")

        parts.append(f"原句:{text}")
        return "\n".join(parts)

    def rewrite_with_meta(
        self,
        text: str,
        scene_name: str = "",
        tags: Optional[List[str]] = None,
        style: Optional[str] = None,
        user_profile: Optional[str] = None,
        system_prompt: Optional[str] = None,
        context: str = "",
    ) -> Tuple[str, Dict[str, Any]]:
        """
        调用云端模型改写，返回 (改写文本, 元数据字典)。
        元数据包含：latency_ms, prompt_tokens, completion_tokens, total_tokens, model, style。
        失败时抛出异常，由调用方降级到本地引擎。
        """
        if not self.configured:
            raise RuntimeError("未配置 api_key")
        if not self.breaker.allow():
            raise RuntimeError(f"熔断冷却中（剩余 {self.breaker.remaining()}s）")

        base_url = str(self.config.get("base_url", "")).strip()
        api_key = str(self.config.get("api_key", "")).strip()
        sec_ok, sec_err = validate_endpoint_security(base_url, api_key)
        if not sec_ok:
            raise RuntimeError(sec_err)

        eff_style = style if style is not None else str(self.config.get("style", "plain"))
        if user_profile is not None:
            eff_profile = user_profile
        else:
            eff_profile = (
                str(self.config.get("user_profile", ""))
                if self.config.get("profile_enabled", False)
                else ""
            )

        # 6.1 发往模型前本地自动脱敏 PII（身份证/银行卡/手机号/邮箱），返回后无损还原
        masked_text, pii_map = mask_pii(text)
        masked_context, pii_map = mask_pii(context, pii_map) if context else ("", pii_map)
        masked_profile, pii_map = mask_pii(eff_profile, pii_map) if eff_profile else ("", pii_map)

        sys_prompt = system_prompt if system_prompt is not None else SYSTEM_PROMPT
        url = base_url.rstrip("/") + "/chat/completions"
        payload = {
            "model": self.config["model"],
            "messages": [
                {"role": "system", "content": sys_prompt},
                {
                    "role": "user",
                    "content": self._build_user_message(
                        masked_text,
                        scene_name,
                        tags or [],
                        eff_style,
                        masked_profile,
                        context=masked_context,
                    ),
                },
            ],
            "temperature": float(self.config.get("temperature", 0.7)),
            "max_tokens": int(self.config.get("max_tokens", 400)),
            "stream": False,
        }
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )

        started = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=float(self.config.get("timeout_sec", 4.0))) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            latency_ms = (time.perf_counter() - started) * 1000.0
            result = data["choices"][0]["message"]["content"].strip()
            result = result.strip("\"'“”「」").strip()
            if not result:
                raise ValueError("模型返回内容为空")

            restored_result = restore_pii(result, pii_map)

            usage = data.get("usage") or {}
            prompt_tokens = int(usage.get("prompt_tokens") or 0)
            completion_tokens = int(usage.get("completion_tokens") or 0)
            total_tokens = int(usage.get("total_tokens") or (prompt_tokens + completion_tokens))

            meta: Dict[str, Any] = {
                "latency_ms": round(latency_ms, 1),
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": total_tokens,
                "model": str(self.config.get("model", "")),
                "style": eff_style,
                "pii_masked_count": len(pii_map),
                "pii_types": summarize_masked_types(pii_map),
            }
            self.breaker.record_success()
            return restored_result, meta
        except urllib.error.HTTPError as exc:
            self.breaker.record_failure()
            raise RuntimeError(f"HTTP {exc.code}（请检查 api_key / model / base_url）") from exc
        except Exception:
            self.breaker.record_failure()
            raise

    def rewrite(
        self,
        text: str,
        scene_name: str = "",
        tags: Optional[List[str]] = None,
        style: Optional[str] = None,
        user_profile: Optional[str] = None,
        system_prompt: Optional[str] = None,
        context: str = "",
    ) -> str:
        """调用云端模型改写，返回改写文本（向后兼容旧签名）。"""
        result, _ = self.rewrite_with_meta(
            text,
            scene_name=scene_name,
            tags=tags,
            style=style,
            user_profile=user_profile,
            system_prompt=system_prompt,
            context=context,
        )
        return result
