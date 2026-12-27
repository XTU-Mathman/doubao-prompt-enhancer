"""
本地多形态意图路由 + 动态上下文融合模块（v1.0 深度优化版）

核心设计：
1. 防误触与边界校验：长度校验、代码特征过滤、防重复增强拦截
2. 12 种细分场景 × 差异化提示词骨架：彻底打破单一模板，不同场景拥有完全不同的结构、语气与输出格式
3. 动态上下文自然融入：识别对象（老人/孩子/领导/亲戚等）、紧迫度、省钱偏好、防骗意图、对比句式，动态改写提示词重点
"""

import re
from typing import Dict, List, Tuple

from config import get_style_info
from profile_gate import filter_relevant_profile
from shared_loader import load_shared_rules, load_shared_templates

_RULES = load_shared_rules()
_TEMPLATES = load_shared_templates()
_TEMPLATE_SLOTS: Dict[str, str] = dict(_TEMPLATES["slots"])
_SCENE_TEMPLATES: Dict[str, Dict[str, str]] = dict(_TEMPLATES["scenes"])

# 防重复嵌套的特征标记与边界配置（来自 shared/rules.json 单事实源）
TEMPLATE_MARKER: str = str(_RULES["template_marker"])
MIN_TEXT_LENGTH: int = int(_RULES["min_text_length"])
MAX_TEXT_LENGTH: int = int(_RULES["max_text_length"])
CODE_KEYWORDS: Tuple[str, ...] = tuple(_RULES["code_keywords"])
CODE_PATTERNS = (
    re.compile(r"\{\s*\}|\{[^}\n]{2,}\}"),
    re.compile(r"</?[a-zA-Z][^>\n]*>"),
    re.compile(r"==|!=|=>|->|&&|\|\|"),
)

# 12 大细分场景中文名称与关键词权重表（来自 shared/rules.json）
SCENE_NAMES: Dict[str, str] = dict(_RULES["scene_names"])
SCENE_KEYWORDS: Dict[str, List[Tuple[str, int]]] = {
    sid: [(kw, int(w)) for kw, w in pairs]
    for sid, pairs in _RULES["scene_keywords"].items()
}

# 对象识别与动态上下文信号关键词（来自 shared/rules.json）
AUDIENCE_RULES: List[Tuple[Tuple[str, ...], str, str]] = [
    (tuple(keywords), tag, phrase)
    for keywords, tag, phrase in _RULES["audience_rules"]
]
_SIGNAL_KEYWORDS: Dict[str, Tuple[str, ...]] = {
    key: tuple(vals) for key, vals in _RULES["signal_keywords"].items()
}


def _detect_signals(text: str) -> Dict[str, object]:
    """抽取句中的隐含上下文特征：对象、紧迫感、省钱偏好、对比句式、手机/居家偏好。"""
    audience_tag = ""
    audience_phrase = ""
    for keywords, tag, phrase in AUDIENCE_RULES:
        if any(kw in text for kw in keywords):
            audience_tag = tag
            audience_phrase = phrase
            break

    is_urgent = any(kw in text for kw in _SIGNAL_KEYWORDS["urgent"])
    is_budget = any(kw in text for kw in _SIGNAL_KEYWORDS["budget"])
    is_compare = any(kw in text for kw in _SIGNAL_KEYWORDS["compare"])
    is_online = any(kw in text for kw in _SIGNAL_KEYWORDS["online"])
    is_gentle = any(kw in text for kw in _SIGNAL_KEYWORDS["gentle"])

    tags: List[str] = []
    if audience_tag:
        tags.append(audience_tag)
    if is_urgent:
        tags.append("紧急")
    if is_budget:
        tags.append("看重性价比")
    if is_compare:
        tags.append("对比决策")
    if is_gentle:
        tags.append("委婉体面")

    return {
        "audience_tag": audience_tag,
        "audience_phrase": audience_phrase,
        "is_urgent": is_urgent,
        "is_budget": is_budget,
        "is_compare": is_compare,
        "is_online": is_online,
        "is_gentle": is_gentle,
        "tags": tags,
    }


def should_enhance(text: str) -> Tuple[bool, str]:
    """防误触与工程边界校验。"""
    if not text or not text.strip():
        return False, "输入框为空或未抓取到有效文本"

    cleaned = text.strip()

    if TEMPLATE_MARKER in cleaned or "【我的原始需求】" in cleaned or "（原始问题：" in cleaned:
        return False, "检测到内容已增强过，防止重复套娃"

    if not re.search(r"[\u4e00-\u9fffA-Za-z0-9]", cleaned):
        return False, "仅包含标点或符号，无有效文本内容，跳过增强"

    length = len(cleaned)
    if length < MIN_TEXT_LENGTH:
        return False, f"文本过短（{length} 字 < {MIN_TEXT_LENGTH} 字），跳过增强"
    if length > MAX_TEXT_LENGTH:
        return False, f"文本过长（{length} 字 > {MAX_TEXT_LENGTH} 字，疑似长文或完整指令），跳过增强"

    lower_text = cleaned.lower()
    for kw in CODE_KEYWORDS:
        if kw in lower_text:
            return False, f"检测到代码关键字 `{kw.strip()}`，跳过增强以防破坏代码"

    for pattern in CODE_PATTERNS:
        if pattern.search(cleaned):
            return False, "检测到编程符号/标签特征，跳过增强以防破坏代码"

    return True, ""


def classify_intent(text: str) -> Tuple[str, str, int]:
    """基于关键词权重的 12 细分场景本地意图路由。"""
    cleaned = text.strip()
    scores: Dict[str, int] = {scene_id: 0 for scene_id in SCENE_KEYWORDS}

    for scene_id, keyword_weights in SCENE_KEYWORDS.items():
        for keyword, weight in keyword_weights:
            if keyword in cleaned:
                scores[scene_id] += weight

    best_scene = max(scores, key=lambda k: scores[k])
    best_score = scores[best_scene]

    if best_score <= 0:
        return "general", SCENE_NAMES["general"], 0

    return best_scene, SCENE_NAMES[best_scene], best_score


def build_enhanced_prompt(
    text: str, style: str = "plain", user_profile: str = ""
) -> Tuple[str, str, str, List[str]]:
    """
    为不同场景生成形态、语气、输出格式完全差异化的提示词。

    返回:
        (enhanced_text, scene_id, scene_name, context_tags)
    """
    cleaned = text.strip()
    scene_id, scene_name, _ = classify_intent(cleaned)
    sig = _detect_signals(cleaned)

    aud = str(sig["audience_phrase"])
    tpl = _SCENE_TEMPLATES.get(scene_id) or _SCENE_TEMPLATES["general"]
    who_tpl = tpl.get("who_template", "")
    who = who_tpl.format(aud=aud) if (aud and who_tpl) else ""

    ctx_vars = {
        "who": who,
        "text": cleaned,
        "urgent_head": _TEMPLATE_SLOTS["urgent_head"] if sig["is_urgent"] else "",
        "compare_tail": _TEMPLATE_SLOTS["compare_tail"] if sig["is_compare"] else "",
        "tone_note": _TEMPLATE_SLOTS["tone_gentle"] if sig["is_gentle"] else _TEMPLATE_SLOTS["tone_default"],
        "online_tip": _TEMPLATE_SLOTS["online_yes"] if sig["is_online"] else _TEMPLATE_SLOTS["online_no"],
        "budget_tip": (
            (_TEMPLATE_SLOTS["budget_shopping"] if scene_id == "shopping_compare" else _TEMPLATE_SLOTS["budget_general"])
            if sig["is_budget"]
            else ""
        ),
    }
    body = tpl["body"].format(**ctx_vars).strip()

    style_id, _, _, style_hint = get_style_info(style)
    extra_lines: List[str] = []
    if style_id in ("concise", "detailed"):
        extra_lines.append(style_hint)

    filtered_profile, _, _ = filter_relevant_profile(user_profile, scene_id, cleaned)
    if filtered_profile:
        compact = filtered_profile[:120].rstrip("；，, ") + ("..." if len(filtered_profile) > 120 else "")
        extra_lines.append(f"补充背景：{compact}。")

    if extra_lines:
        body = body + "\n" + "\n".join(extra_lines)

    enhanced_text = f"{body}\n{TEMPLATE_MARKER}{cleaned}]"
    return enhanced_text, scene_id, scene_name, list(sig["tags"])
