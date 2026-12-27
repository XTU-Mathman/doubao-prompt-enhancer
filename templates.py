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
from shared_loader import load_shared_rules

_RULES = load_shared_rules()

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
    urgent_head = "我现在比较急，请把立刻要做的放最前面。" if sig["is_urgent"] else ""
    compare_tail = "多选项请用简明对比列出优缺点。" if sig["is_compare"] else ""

    if scene_id == "health_diet":
        who = f"给{aud}吃，" if aud else ""
        body = (
            f"{who}关于「{cleaned}」，请用大白话直接告诉我（仅供参考）："
            "能不能吃、每次最多吃多少、什么搭配要避雷，以及更安全的替代选择。"
        )

    elif scene_id == "health_report":
        who = f"这是{aud}的体检情况：" if aud else ""
        body = (
            f"{who}「{cleaned}」。请用通俗例子讲明白：严不严重、常见原因是什么、"
            "需要复查还是挂【什么科】看医生，以及饮食作息最该改哪 2 点。（提示非医疗诊断即可）"
        )

    elif scene_id == "health_symptom":
        who = f"{aud}遇到：" if aud else ""
        body = (
            f"{urgent_head}{who}「{cleaned}」。请按轻重分三档说清（仅供参考）："
            "居家如何安全缓解、什么情况该去医院挂【什么科】、出现哪几种危险信号必须立刻急诊。"
        )

    elif scene_id == "social_reply":
        who = f"对方是{aud}，" if aud else ""
        tone_note = "把面子给足、不伤和气。" if sig["is_gentle"] else "像真人发微信一样自然。"
        body = (
            f"{who}遇到「{cleaned}」。{tone_note}"
            "别讲道理，直接给 3 条能复制发微信的短回复：温和兜底版、礼貌划边界版、对方追问时的收尾话术。"
        )

    elif scene_id == "practical_doc":
        who = f"发给{aud}，" if aud else ""
        body = (
            f"{who}帮我写「{cleaned}」。直接出 2 份成品："
            "① 正式书面版（姓名/日期用【】留空）；② 微信精简版（三五句话发手机）。"
        )

    elif scene_id == "blessing_post":
        who = f"面向{aud}，" if aud else ""
        body = (
            f"{who}想发「{cleaned}」。直接给 4 条 50 字内不俗气的短文案，"
            "涵盖真诚走心、轻松俏皮、大气简短、微幽默，不要解释直接列正文。"
        )

    elif scene_id == "process_guide":
        who = f"帮{aud}办：" if aud else ""
        online_tip = "优先说清在哪个微信/支付宝政务小程序办，" if sig["is_online"] else "先说能不能手机线上办，"
        body = (
            f"{urgent_head}{who}「{cleaned}」。{online_tip}"
            "列出必备材料清单、一步步办理流程和最容易白跑的避坑点（各地不同先按通用做法讲）。"
        )

    elif scene_id == "scam_check":
        who = f"{aud}碰到：" if aud else ""
        body = (
            f"{urgent_head}{who}「{cleaned}」。请按防骗视角把关："
            "先判正规还是骗局、拆解常见套路风险，并给 2 条立刻能核验真假的办法与绝对底线。"
        )

    elif scene_id == "concept_explain":
        body = (
            f"「{cleaned}」没太搞懂，请别照搬百科：先用一句大白话说清它是啥，"
            f"再拿日常生活打个比方，最后说明跟普通人钱包或生活有什么关系。{compare_tail}"
        ).strip()

    elif scene_id == "shopping_compare":
        who = f"给{aud}买，" if aud else ""
        budget_tip = "看重性价比不想花冤枉钱。" if sig["is_budget"] else ""
        body = (
            f"{who}想搞懂「{cleaned}」。{budget_tip}"
            f"请只说最关键的 2~3 个硬指标、按入门/主流/一步到位分档推荐，并点出最易踩的 2 个坑。{compare_tail}"
        ).strip()

    elif scene_id == "howto_device":
        who = f"教{aud}操作：" if aud else ""
        body = (
            f"{urgent_head}{who}「{cleaned}」。请一步一个动作写清点屏幕哪个位置和图标；"
            "若是设备故障，按由简到繁给 3 个常见排查动作。"
        )

    elif scene_id == "cooking_recipe":
        who = f"做给{aud}吃，" if aud else ""
        body = (
            f"{who}想做「{cleaned}」。直接给厨房速查：主料调料精确到几勺/几克、"
            "火候和大概几分钟，以及防腥防翻车最关键的 1 个细节。"
        )

    else:
        who = f"关于{aud}：" if aud else ""
        budget_tip = "优先给省钱实惠的做法。" if sig["is_budget"] else ""
        body = (
            f"{urgent_head}{who}「{cleaned}」。{budget_tip}"
            f"请第一句先给结论，再用 1、2、3 分点写清具体做法。{compare_tail}"
            "缺前提先按常见情况答，最后可问我 1~2 个补充信息。"
        ).strip()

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
