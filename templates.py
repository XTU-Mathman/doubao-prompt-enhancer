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
    urgent_head = "我现在比较急，请先把立刻要做的第一步放最前面。" if sig["is_urgent"] else ""
    compare_tail = "涉及多个选项时，直接用一张简明对比表列出优缺点。" if sig["is_compare"] else ""

    if scene_id == "health_diet":
        who = f"给{aud}吃，" if aud else ""
        body = (
            f"{who}关于「{cleaned}」，请直接按红绿灯清单给我讲明白（先加一句仅供参考）：\n"
            "🟢 能不能吃 + 每次最多吃多少、什么时间吃最稳妥；\n"
            "🟡 吃的时候有什么搭配讲究；\n"
            "🔴 哪些类似食物要避雷，以及更安全的替代选择。\n"
            "全程大白话、别长篇大论。"
        )

    elif scene_id == "health_report":
        who = f"这是{aud}的情况：" if aud else ""
        body = (
            f"{who}「{cleaned}」。我看不懂专业医学词，请像耐心的门诊医生一样用生活例子打比方告诉我：\n"
            "1. 先给句定心丸：这事大概严不严重，常见是什么原因引起的？\n"
            "2. 接下来该复查还是直接看病？如果要去医院，挂【什么科】最对口？\n"
            "3. 平时饮食和作息最该改掉哪 2~3 个习惯？\n"
            "（开头提示非医疗诊断即可；如果缺具体数值，最后顺便问我一句。）"
        )

    elif scene_id == "health_symptom":
        who = f"{aud}遇到这个情况：" if aud else ""
        body = (
            f"{urgent_head}{who}「{cleaned}」。请按轻重缓急帮我分三档判断（加一句仅供参考）：\n"
            "【居家观察】大概率是什么原因，在家能做哪些安全缓解措施？\n"
            "【尽快门诊】持续多久或什么情况该去医院，直接挂哪个科？\n"
            "【立刻急诊红线】出现哪 2~3 种危险信号必须马上去急诊？\n"
            "重点请加粗，最后可以问我 1~2 个症状细节帮你继续收窄。"
        )

    elif scene_id == "social_reply":
        who = f"对方是{aud}，" if aud else ""
        tone_note = "重点是把面子给足、尽量不伤和气。" if sig["is_gentle"] else "语气要像真人发微信，自然不尴尬。"
        body = (
            f"{who}遇到这事不知道怎么回：「{cleaned}」。{tone_note}\n"
            "别讲大道理，直接给我 3 条能直接复制发微信的短回复：\n"
            "- 一条【温和兜底版】\n"
            "- 一条【礼貌但划清边界版】\n"
            "- 如果对方听完还继续追问，再给一句【顺势收尾话术】。"
        )

    elif scene_id == "practical_doc":
        who = f"这是要发给{aud}的：" if aud else ""
        body = (
            f"{who}帮我写一下「{cleaned}」。\n"
            "直接出 2 份拿来就能用的成品，别写废话：\n"
            "① 【正式书面版】（带称呼与落款，需要我填姓名/日期的地方用【】空出来）；\n"
            "② 【微信精简版】（三五句话说清楚，适合手机直接发）。"
        )

    elif scene_id == "blessing_post":
        who = f"面向{aud}，" if aud else ""
        body = (
            f"{who}想发一段内容：「{cleaned}」。\n"
            "直接给我 4 条拿来就能发的短文案，每条控制在 50 字以内：\n"
            "风格分别覆盖【走心真诚】【轻松俏皮】【大气简短】【带点小幽默】。\n"
            "要求：拒绝烂大街鸡汤和 AI 套话，不需要任何解释，直接列正文。"
        )

    elif scene_id == "process_guide":
        who = f"帮{aud}办这件事：" if aud else ""
        online_tip = "优先告诉我能不能在手机（微信/支付宝/政务小程序）上直接办完，" if sig["is_online"] else "先说能不能手机线上办，"
        body = (
            f"{urgent_head}{who}「{cleaned}」。请直接给一份保姆级办事通关清单：\n"
            f"1. {online_tip}具体搜哪个小程序或去哪个窗口；\n"
            "2. 提前备好哪几样材料（用清单列出来）；\n"
            "3. 一步步操作流程，以及最容易白跑一趟的【避坑提醒】。\n"
            "若各地政策不同，先按全国通用做法讲，最后问我所在城市。"
        )

    elif scene_id == "scam_check":
        who = f"{aud}碰到了这个事：" if aud else ""
        body = (
            f"{urgent_head}{who}「{cleaned}」。请直接从【防骗核查】角度帮我把关：\n"
            "- 第一句先亮明判断：这大概率是正规的、擦边推销，还是典型骗局？\n"
            "- 拆解它最常见的套路或风险点在哪里；\n"
            "- 给 2 条立刻能验证真假的笨办法，以及绝对不能做的底线（比如转账、点链接、给验证码）。"
        )

    elif scene_id == "concept_explain":
        body = (
            f"「{cleaned}」这个我没太搞明白，请别照搬百科，按三步剥洋葱讲透：\n"
            "第一步：用一句大白话翻译，它到底是个啥；\n"
            "第二步：拿日常生活中买菜、存钱之类的小事打个比方；\n"
            "第三步：说清楚它跟我普通人的生活或钱包有什么实际关系。\n"
            f"{compare_tail}"
        ).strip()

    elif scene_id == "shopping_compare":
        who = f"打算给{aud}买，" if aud else ""
        budget_tip = "我比较看重性价比、不想花冤枉钱。" if sig["is_budget"] else ""
        body = (
            f"{who}想搞清楚「{cleaned}」。{budget_tip}\n"
            "请像懂行的朋友一样给我一份避坑导购：\n"
            "1. 挑选时只看哪 2~3 个硬指标就够了，哪些宣传词纯属智商税；\n"
            "2. 按【入门实用 / 主流性价比 / 一步到位】三个档位给选购方向；\n"
            "3. 加粗提醒最容易踩的 2 个坑。\n"
            f"{compare_tail}"
        ).strip()

    elif scene_id == "howto_device":
        who = f"要教{aud}操作，" if aud else ""
        body = (
            f"{urgent_head}{who}遇到了操作/设备问题：「{cleaned}」。\n"
            "请像手把手教家里长辈一样写步骤：\n"
            "- 每一步只写一个动作，点屏幕哪个位置、图标长什么样都写清楚（例如：点右下角【我】→【设置】）；\n"
            "- 如果是设备故障，按从简单到复杂的顺序给 3 个最常见的排查动作，别一上来就让我拆机。"
        )

    elif scene_id == "cooking_recipe":
        who = f"做给{aud}吃，" if aud else ""
        body = (
            f"{who}想做这道菜：「{cleaned}」。别写美食散文，直接给家常厨房速查卡：\n"
            "- 【备料清单】主料和调料精确到“几勺/几克/几片”；\n"
            "- 【实操步骤】写清楚火候大小和大概几分钟；\n"
            "- 【防翻车秘诀】点出最容易做老、做腥或粘锅的那 1 个关键细节。"
        )

    else:
        who = f"这是关于{aud}的问题：" if aud else ""
        budget_tip = "优先给省钱、实惠的做法。" if sig["is_budget"] else ""
        body = (
            f"{urgent_head}{who}「{cleaned}」。{budget_tip}\n"
            "请第一句话直接给核心结论，然后用 1、2、3 分点把具体做法写清楚，重点加粗、全程大白话。\n"
            f"{compare_tail}"
            "如果我没说清前提，先按最常见情况回答，最后再顺口问我 1~2 个补充问题。"
        ).strip()

    style_id, _, _, style_hint = get_style_info(style)
    extra_lines: List[str] = []
    if style_id in ("concise", "detailed"):
        extra_lines.append(style_hint)

    clean_profile = str(user_profile or "").strip()
    if clean_profile:
        compact = "；".join(
            line.strip() for line in clean_profile.splitlines() if line.strip()
        )
        if len(compact) > 120:
            compact = compact[:120].rstrip("；，, ") + "..."
        if compact:
            extra_lines.append(f"补充背景：{compact}（仅与本问题相关时参考）。")

    if extra_lines:
        body = body + "\n" + "\n".join(extra_lines)

    enhanced_text = f"{body}\n{TEMPLATE_MARKER}{cleaned}]"
    return enhanced_text, scene_id, scene_name, list(sig["tags"])
