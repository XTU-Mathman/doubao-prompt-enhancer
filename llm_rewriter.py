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
from output_guard import build_correction_hint, validate_rewrite
from pii_guard import mask_pii, restore_pii, summarize_masked_types
from profile_gate import filter_relevant_profile
from shared_loader import load_shared_prompts, load_shared_rules

_SHARED_PROMPTS = load_shared_prompts()
_SHARED_RULES = load_shared_rules()

# v2.2 旧版冗长提示词（来自 shared/prompts.json，保留仅用于 benchmark --ab-prompt A/B 对比）
LEGACY_SYSTEM_PROMPT: str = str(_SHARED_PROMPTS["legacy_system_prompt"])

# 精简版系统提示词（来自 shared/prompts.json 单事实源，桌面端 / MCP / 浏览器扩展三端共享）
SYSTEM_PROMPT: str = str(_SHARED_PROMPTS["system_prompt"])

# 12 场景差异化输出侧重指令（去口癖复读）
SCENE_DIRECTIVES: Dict[str, str] = dict(_SHARED_PROMPTS.get("scene_directives", {}))
_NAME_TO_SCENE_ID: Dict[str, str] = {
    v: k for k, v in _SHARED_RULES.get("scene_names", {}).items()
}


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
        scene_id: str = "",
        correction_hint: str = "",
    ) -> str:
        parts: List[str] = []

        resolved_sid = scene_id or _NAME_TO_SCENE_ID.get(scene_name, "")
        hints: List[str] = []
        if scene_name and scene_name != "日常贴心解答":
            hints.append(scene_name)
        if tags:
            hints.append("、".join(tags))
        if hints:
            parts.append(f"提示:{'；'.join(hints)}")

        directive = SCENE_DIRECTIVES.get(resolved_sid, "")
        if directive:
            parts.append(f"建议侧重:{directive}")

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

        if correction_hint:
            parts.append(f"纠偏要求:{correction_hint}")

        parts.append(f"原句:{text}")
        return "\n".join(parts)

    def _invoke_once(
        self,
        url: str,
        headers: Dict[str, str],
        sys_prompt: str,
        user_content: str,
        temperature: float,
    ) -> Tuple[str, float, int, int, int]:
        payload = {
            "model": self.config["model"],
            "messages": [
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": user_content},
            ],
            "temperature": temperature,
            "max_tokens": int(self.config.get("max_tokens", 400)),
            "stream": False,
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        started = time.perf_counter()
        with urllib.request.urlopen(req, timeout=float(self.config.get("timeout_sec", 4.0))) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        latency_ms = (time.perf_counter() - started) * 1000.0
        result = data["choices"][0]["message"]["content"].strip()
        result = result.strip("\"'“”「」").strip()
        if not result:
            raise ValueError("模型返回内容为空")

        usage = data.get("usage") or {}
        prompt_tokens = int(usage.get("prompt_tokens") or 0)
        completion_tokens = int(usage.get("completion_tokens") or 0)
        total_tokens = int(usage.get("total_tokens") or (prompt_tokens + completion_tokens))
        return result, latency_ms, prompt_tokens, completion_tokens, total_tokens

    def rewrite_with_meta(
        self,
        text: str,
        scene_name: str = "",
        tags: Optional[List[str]] = None,
        style: Optional[str] = None,
        user_profile: Optional[str] = None,
        system_prompt: Optional[str] = None,
        context: str = "",
        scene_id: str = "",
        enable_guard_retry: bool = True,
    ) -> Tuple[str, Dict[str, Any]]:
        """
        调用云端模型改写，返回 (改写文本, 元数据字典)。
        内置：
        - 6.2 非 HTTPS 远端地址安全拦截
        - 2.3 结构化画像前置相关性门控（过滤无关背景防串味）
        - 6.1 PII 本地脱敏与返回后无损还原
        - 2.1 输出后置校验器（发现代答/丢主语自动触发一次低温纠偏重试）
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
            raw_profile = user_profile
        else:
            raw_profile = (
                str(self.config.get("user_profile", ""))
                if self.config.get("profile_enabled", False)
                else ""
            )

        resolved_sid = scene_id or _NAME_TO_SCENE_ID.get(scene_name, "general")
        # 2.3 画像前置相关性门控：无关背景直接物理过滤，绝不送入模型
        gated_profile, kept_items, dropped_items = filter_relevant_profile(
            raw_profile, resolved_sid, text
        )

        # 6.1 发往模型前本地自动脱敏 PII（身份证/银行卡/手机号/邮箱），返回后无损还原
        masked_text, pii_map = mask_pii(text)
        masked_context, pii_map = mask_pii(context, pii_map) if context else ("", pii_map)
        masked_profile, pii_map = mask_pii(gated_profile, pii_map) if gated_profile else ("", pii_map)

        sys_prompt = system_prompt if system_prompt is not None else SYSTEM_PROMPT
        url = base_url.rstrip("/") + "/chat/completions"
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        base_temp = float(self.config.get("temperature", 0.7))
        user_msg = self._build_user_message(
            masked_text,
            scene_name,
            tags or [],
            eff_style,
            masked_profile,
            context=masked_context,
            scene_id=resolved_sid,
        )

        try:
            raw_out, latency_ms, p_tok, c_tok, t_tok = self._invoke_once(
                url, headers, sys_prompt, user_msg, base_temp
            )
            restored_result = restore_pii(raw_out, pii_map)

            # 2.1 输出后置校验与低温纠偏重试
            guard_ok, guard_issues = validate_rewrite(text, restored_result)
            guard_retried = False
            if not guard_ok and enable_guard_retry:
                guard_retried = True
                retry_msg = self._build_user_message(
                    masked_text,
                    scene_name,
                    tags or [],
                    eff_style,
                    masked_profile,
                    context=masked_context,
                    scene_id=resolved_sid,
                    correction_hint=build_correction_hint(guard_issues),
                )
                try:
                    raw_retry, lat2, p2, c2, t2 = self._invoke_once(
                        url, headers, sys_prompt, retry_msg, min(base_temp, 0.2)
                    )
                    latency_ms += lat2
                    p_tok += p2
                    c_tok += c2
                    t_tok += t2
                    cand_retry = restore_pii(raw_retry, pii_map)
                    ok2, issues2 = validate_rewrite(text, cand_retry)
                    if ok2 or len(issues2) < len(guard_issues):
                        restored_result = cand_retry
                        guard_ok, guard_issues = ok2, issues2
                except Exception:
                    # 纠偏重试网络失败时保留首次结果并交由调用方决策
                    pass

            meta: Dict[str, Any] = {
                "latency_ms": round(latency_ms, 1),
                "prompt_tokens": p_tok,
                "completion_tokens": c_tok,
                "total_tokens": t_tok,
                "model": str(self.config.get("model", "")),
                "style": eff_style,
                "pii_masked_count": len(pii_map),
                "pii_types": summarize_masked_types(pii_map),
                "guard_passed": guard_ok,
                "guard_retried": guard_retried,
                "guard_issues": guard_issues,
                "profile_kept_count": len(kept_items),
                "profile_dropped_count": len(dropped_items),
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
        scene_id: str = "",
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
            scene_id=scene_id,
        )
        return result
