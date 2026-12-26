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

from config import get_style_info

# v2.2 旧版冗长提示词（保留仅用于 benchmark --ab-prompt A/B 对比）
LEGACY_SYSTEM_PROMPT = (
    "你是“提示词改写助手”。用户会给你一句发给 AI 聊天助手的口语化短问题，"
    "你的任务是把它改写成一条更清晰、更完整、更容易得到好回答的提问，然后只输出改写后的提问本身。\n"
    "规则：\n"
    "1. 你的输出必须是一条“向 AI 发出的提问”，绝对不要自己给出问题的答案、建议或科普解释，也不要打比方解答！不要加引号、标题或“改写后：”前缀；\n"
    "2. 严禁编造或添加用户原话里没有的任何事实、处境、情绪或细节（例如“手头紧”“最近”“其实”之类的臆测）；"
    "只能使用用户原话已有的信息，缺少的背景用“请先按最常见情况回答”处理；\n"
    "3. 用第一人称、自然口语，像用户自己把话说清楚了，不要写成“角色设定+条目要求”的八股模板；\n"
    "4. 根据问题类型自行决定最合适的回答形式要求（例如：给明确结论、分步骤、给可直接复制的文案、"
    "对比表格、风险提醒等），不同问题的要求要有明显差别，只提 1~3 条最关键的；\n"
    "5. 如果提供了【本地识别提示】，把对象、紧迫度等信息自然融入，但不要生硬复述标签；\n"
    "6. 如果提供了【用户固定背景】，仅当背景信息与当前问题直接相关时才自然融入提问；与当前问题无关的背景一律忽略，严禁生硬塞入；\n"
    "7. 【偏好风格】是让你转述给下游 AI 的回答要求，而不是让你自己照做；总长度控制在原话长度的 3 倍以内且不超过 120 字；宁可简短，也不要啰嗦堆砌。"
)

# v2.5 精简版系统提示词（较旧版压缩 ~55%，同时保留对象忠实/禁代答/逐项相关性判断）
SYSTEM_PROMPT = (
    "你是提问改写器，不是问答助手。只输出改写后的第一人称提问，绝不输出答案、步骤、建议或解释：\n"
    "1. 完整保留原句中的人物、症状、物体和核心疑问，严禁擅自臆测病因或编造细节；缺信息则写“请先按常见情况回答”；\n"
    "2. 自然口语、禁用八股模板，按题型只提1~2条给目标AI的输出要求（如先给结论/分步骤/给文案）；\n"
    "3. 风格要求仅转述给目标AI；背景中的每一项单独判断，仅当与本问题直接相关时才融入，无关项严禁带入；\n"
    "4. 长度不超过原句3倍且不超过120字，不加引号或前缀。"
)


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
        return bool(self.config.get("llm_enabled", True)) and bool(self.config.get("api_key"))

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

        eff_style = style if style is not None else str(self.config.get("style", "plain"))
        if user_profile is not None:
            eff_profile = user_profile
        else:
            eff_profile = (
                str(self.config.get("user_profile", ""))
                if self.config.get("profile_enabled", False)
                else ""
            )

        sys_prompt = system_prompt if system_prompt is not None else SYSTEM_PROMPT
        url = str(self.config["base_url"]).rstrip("/") + "/chat/completions"
        payload = {
            "model": self.config["model"],
            "messages": [
                {"role": "system", "content": sys_prompt},
                {
                    "role": "user",
                    "content": self._build_user_message(
                        text, scene_name, tags or [], eff_style, eff_profile, context=context
                    ),
                },
            ],
            "temperature": float(self.config.get("temperature", 0.7)),
            "max_tokens": int(self.config.get("max_tokens", 400)),
            "stream": False,
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.config['api_key']}",
            },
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
            }
            self.breaker.record_success()
            return result, meta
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
